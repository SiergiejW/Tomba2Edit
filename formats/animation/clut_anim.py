"""Animated palettes: flowing water, waterfalls, fires.

The textures do not change. Each frame the game copies a new 16-colour palette over the one in VRAM,
and every face using it changes colour. The tables are in the area's overlay (Axx.BIN), and an
overlay can have more than one: A06 has separate ones for the cursed and the purified level.

    record, 12 bytes:
        u32 script   where this animation's step list starts
        u32 frames   where its palettes start
        u16 x, y     the palette's place in VRAM, as psx_vram.clut_xy() gives it

    script: pairs of bytes, `frame` then `ticks`. A frame byte of 0xFF ends it, and the
        byte after it says how many bytes to jump back.

    frames: the palettes, 16 BGR555 halfwords each, indexed by the script's frame byte.

The number of records is a constant in the game's code, so the end of the table is found from the
records themselves.
"""

import os
import struct
from dataclasses import dataclass, field

from psx import vram as psx_vram

RECORD = struct.Struct("<IIHH")
RECORD_SIZE = RECORD.size

PALETTE_BYTES = 32  # 16 entries, one halfword each
END = 0xFF  # the script's terminator, in the frame byte

# Where an overlay's own RAM addresses can point. The overlays load just
# past MAIN.EXE, around 0x80108000 on every retail build, and the largest
# is under 0x46000 long.
RAM_LOW = 0x80010000
RAM_HIGH = 0x801FFFFF

# A frame byte at or above this ends the parse. Real scripts use small numbers (the longest palette
# array on the disc has 16), so a higher value is other data.
MAX_FRAME = 0x40
MAX_STEPS = 256

# How many consecutive records a run needs before its addresses are used to calculate where the
# overlay loads. Three makes a false positive very unlikely, and every overlay with a real table has
# at least one such run.
ANCHOR_RECORDS = 3


class ClutAnimError(ValueError):
    """Raised when an overlay can't be read for animations."""


@dataclass
class ClutAnimation:
    """One animated palette: where it goes, and what goes there."""

    x: int
    y: int
    steps: list  # [(frame index, ticks), ...]
    loop_start: int  # the step the terminator jumps back to
    frames: list = field(default_factory=list)  # 32 raw bytes each
    record_offset: int = 0  # where its record is in the overlay

    @property
    def address(self):
        """Byte address of this palette in VRAM - the same value as in an MDAT face's texture_info."""
        return self.x * 2 + self.y * psx_vram.VRAM_STRIDE

    @property
    def intro_ticks(self):
        """Ticks before the loop starts. 0 on every script on the disc."""
        return sum(t for _f, t in self.steps[: self.loop_start])

    @property
    def loop_ticks(self):
        return sum(t for _f, t in self.steps[self.loop_start :])

    def frame_at(self, tick):
        """Which frame is standing at `tick`, counting from the start."""
        if tick < self.intro_ticks:
            start, at = 0, tick
        else:
            at = (tick - self.intro_ticks) % self.loop_ticks
            start = self.loop_start
        for frame, ticks in self.steps[start:]:
            if at < ticks:
                return frame
            at -= ticks
        return self.steps[-1][0]

    def palette_at(self, tick):
        """The 32 palette bytes at `tick`, in the format used in VRAM."""
        return self.frames[self.frame_at(tick)]


def _record_shape(data, offset):
    """The record at `offset` as (script, frames, x, y), checked without the overlay's load address,
    or None.
    """
    if offset + RECORD_SIZE > len(data):
        return None
    script, frames, x, y = RECORD.unpack_from(data, offset)
    if not (RAM_LOW <= script <= RAM_HIGH and RAM_LOW <= frames <= RAM_HIGH):
        return None
    if script & 1 or frames & 3:
        return None
    if x >= psx_vram.VRAM_STRIDE // 2 or x % 16 or y >= psx_vram.VRAM_ROWS:
        return None
    return script, frames, x, y


def _read_script(data, at):
    """(steps, rewind) from the script at file offset `at`, or None if
    what's there doesn't read as one."""
    steps = []
    while at + 1 < len(data) and len(steps) <= MAX_STEPS:
        frame, ticks = data[at], data[at + 1]
        if frame == END:
            return steps, ticks
        if not ticks or frame >= MAX_FRAME:
            return None
        steps.append((frame, ticks))
        at += 2
    return None


def _read_record(data, base, offset):
    """The record at `offset` as a ClutAnimation, or None if it doesn't
    hold up once `base` is applied."""
    shape = _record_shape(data, offset)
    if shape is None:
        return None
    script, frames, x, y = shape
    script_at, frames_at = script - base, frames - base
    if not 0 <= script_at < len(data) or not 0 <= frames_at < len(data):
        return None
    read = _read_script(data, script_at)
    if read is None:
        return None
    steps, rewind = read
    if not steps or not rewind or rewind > 2 * len(steps) or rewind % 2:
        return None
    count = max(f for f, _t in steps) + 1
    end = frames_at + count * PALETTE_BYTES
    if end > len(data):
        return None
    return ClutAnimation(
        x=x,
        y=y,
        steps=steps,
        loop_start=len(steps) - rewind // 2,
        frames=[
            data[frames_at + i * PALETTE_BYTES : frames_at + (i + 1) * PALETTE_BYTES] for i in range(count)
        ],
        record_offset=offset,
    )


def _table_at(data, base, offset):
    """Every record from `offset` on, until one stops reading as one."""
    out = []
    while (record := _read_record(data, base, offset)) is not None:
        out.append(record)
        offset += RECORD_SIZE
    return out


def _shape_runs(data):
    """[(offset, [shape, ...]), ...] for every run of at least
    ANCHOR_RECORDS record-shaped rows, base not yet known."""
    runs, at = [], 0
    while at + RECORD_SIZE <= len(data):
        shape = _record_shape(data, at)
        if shape is None:
            at += 4
            continue
        run, end = [], at
        while (shape := _record_shape(data, end)) is not None:
            run.append(shape)
            end += RECORD_SIZE
        if len(run) >= ANCHOR_RECORDS:
            runs.append((at, run))
        at = end
    return runs


def overlay_base(data):
    """Where this overlay is loaded in RAM, worked out from its animation table, or None if the
    table is too short to say.

    The frame arrays lie in record order and end where the table begins. So the table's address is
    the last array's start plus its length, and taking away the table's offset gives the base. Each
    possible length of the last array is tried, and the base that lets the most records parse wins.
    A wrong base can pass for a few records (A0F.BIN has one), but never for all.
    """
    best = None
    for offset, run in _shape_runs(data):
        last_frames = run[-1][1]
        for count in range(1, 512):
            base = last_frames + count * PALETTE_BYTES - offset
            if not 0 <= run[0][0] - base < len(data):
                continue
            score = len(_table_at(data, base, offset))
            if score < ANCHOR_RECORDS:
                continue
            if best is None or score > best[1]:
                best = (base, score)
            if score == len(run):
                break
    return best[0] if best else None


def find_animations(data, base=None):
    """(base, [ClutAnimation]) for one overlay's bytes, or (None, []) if it has none, like most
    areas.

    `base` is where the overlay loads in RAM. Without it, it is worked out from a table of at least
    ANCHOR_RECORDS records; for a shorter table take it from folder_base().
    """
    if base is None:
        base = overlay_base(data)
    if base is None:
        return None, []
    found, at = [], 0
    while at + RECORD_SIZE <= len(data):
        table = _table_at(data, base, at)
        if not table:
            at += 4
            continue
        found.extend(table)
        at += len(table) * RECORD_SIZE
    return base, found


# US A04, f_UpdateKujaraRanchAmbientAnimation at 0x801168A4.
# The PurifiedAreas & 0x10 branch selects two records at 0x80140BAC
# or one at 0x8014097C. Check the actual selector before using its
# addresses, since other builds can move the tables.
_RANCH_SELECTOR = struct.unpack(
    "<10I",
    bytes.fromhex(
        "10004230 05004010 1800b0af 02001324 1480023c 335a0408 " "ac0b5124 01001324 1480023c 7c095124"
    ),
)


def load_animations(overlay_path, base=None, *, chunk_index=None):
    """find_animations() for a path.

    The base comes from the whole BIN folder (see folder_base()), which also covers overlays with
    only one or two animations. Without a chunk, every record is returned.
    """
    with open(overlay_path, "rb") as f:
        data = f.read()
    if base is None:
        base = folder_base(os.path.dirname(overlay_path)) or overlay_base(data)
    base, found = find_animations(data, base)
    from game.builds import game_build

    build = game_build.current()
    selector, purified, cursed = (build.overlay("A04", at) for at in (0x801168A4, 0x80140BAC, 0x8014097C))
    if (
        chunk_index in (0x08, 0x1E)
        and base == build.overlay_base
        and selector
        and purified
        and cursed
        and game_build.same_code(data, base, selector, _RANCH_SELECTOR)
    ):
        # Exclude only the inactive ambient table. Independent actors
        # have their own streams in this overlay.
        inactive = (purified, purified + RECORD_SIZE) if chunk_index == 0x08 else (cursed,)
        found = [a for a in found if base + a.record_offset not in inactive]
    return base, found


_folder_bases = {}


def folder_base(folder):
    """Where the overlays in `folder` load, by majority vote of those that can say.

    All overlays on a disc load at the same address (0x80108F9C on the retail discs). The result is
    cached, because this reads the whole folder.
    """
    if folder in _folder_bases:
        return _folder_bases[folder]
    from game.builds import game_build
    from game.levels import new_levels

    votes, known = {}, game_build.current().overlay_base
    try:
        names = sorted(n for n in os.listdir(folder) if n.upper().endswith(".BIN"))
    except OSError:
        names = []
    for name in names:
        try:
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
        except OSError:
            continue
        found = overlay_base(data)
        if found is None and new_levels.is_level(data):  # alone in its folder, with no sibling to ask
            found = new_levels.BASE
        if found == known:  # prefer the run that contains the address from the build's own map
            _folder_bases[folder] = found
            return found
        if found is not None:
            votes[found] = votes.get(found, 0) + 1
    base = max(votes, key=votes.get) if votes else None
    _folder_bases[folder] = base
    return base
