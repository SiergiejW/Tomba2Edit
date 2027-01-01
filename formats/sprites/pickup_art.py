"""What a crystal, an apple or another pickup looks like, read from MAIN.EXE.

A pickup's record only has the reward number: 0 is the one-heart apple, 4 the hundred-AP orange
crystal. Two tables give the rest.

Rewards, at 0x800A29CC, eight bytes each:

    i16 sequence          which animation to play, an index into the table below
    u16 clut              the palette. 1 means the picture is in the area's own sprites
    u8  width, height     the pickup's box, in world units
    i16 item              the inventory item it gives, -1 for health and AP

Animations, at 0x80017334: a pointer per sequence to four-byte steps:

    u16 frame             which sprite to show
    u16 control           the low 14 bits are how many ticks to wait, the top two what
                          comes next:
                            0x0000  the next step
                            0x4000  jump to the address in the next word
                            0x8000  stop here
                            0xC000  jump, and take that step as the current one

Rewards with a clut of 1 take their frames from the area's SPRT (SDAT file 10) and their sequences
from the overlay's table at 0x800A58FC[area]. All others use the sprites at the front of the DAT,
which every area shares.
"""

import struct
from dataclasses import dataclass

from game.builds import game_build
from psx import vram as psx_vram
from gui.i18n import tr as _tr, N_

# The PS-EXE header holds the load address at 0x18 and the image from
# 0x800 - the same two numbers game/objects/placement.py reads.
EXE_MAGIC = b"PS-X EXE"
EXE_BASE_AT = 0x18
EXE_TEXT = 0x800

REWARD_TABLE = 0x800A29CC
REWARD = struct.Struct("<hHBBh")
REWARD_SIZE = REWARD.size  # 8
# The demos use a ten-byte record: it also stores the box's doubled width and height, followed by
# the item. f_InitializeSpriteGroundPickupFromRewardSelector reads +4..+7 and +8 there, where US
# retail reads +4, +5 and +6.
DEMO_REWARD = struct.Struct("<hHBBBBh")

# The table has no terminator, so a fixed length is used. Entry 50 is invalid (it has sprite 2912,
# and the bank has a few hundred), and the highest reward used on the disc is 37.
REWARD_COUNT = 51

# A reward's top bit is not part of its number. The spawner stores it as a separate flag and masks
# the reward to seven bits before the lookup.
REWARD_MASK = 0x7F

SEQUENCE_TABLE = 0x80017334

# The other bank: a pointer per area into the area's overlay, and the SDAT id of its sprites.
AREA_SEQUENCES = 0x800A58FC
AREA_SEQUENCE_COUNT = 22
AREA_BANK_FILE = 10

# Where an overlay lands, for reading a per-area sequence out of one.
OVERLAY_BASE = 0x80108F9C
STEP = struct.Struct("<HH")
STEP_SIZE = 8  # a jump step also has its target

# What the top two bits of a step's control word say to do.
GO_ON, JUMP, STOP, JUMP_RELOAD = 0x0000, 0x4000, 0x8000, 0xC000
OPCODE, TICKS = 0xC000, 0x3FFF

# Two values of the clut field are not palettes. 1 means the pickup is not a resident sprite. 0
# means it is drawn with the sprite's own palette (the routine sets `field_0x5c = 0`). Any other
# value replaces the sprite's palette.
AREA_BANK = 1
OWN_PALETTE = 0

# How far to walk a sequence before calling it runaway. The longest on
# the disc is ten steps.
MAX_STEPS = 64


# What a reward actually gives, from the switch the pickup runs when it
# is touched. Everything not listed grants the inventory item the reward
# table names, so it is described by that instead.
GRANTS = {
    0: "+1 heart",
    1: "+2 hearts",
    4: "100 AP",
    5: "200 AP",
    6: "500 AP",
    7: "1,000 AP",
    8: "5,000 AP",
    9: "10,000 AP",
    10: "20,000 AP",
    11: "100,000 AP",
    17: N_("magic gauge"),
}


# Chests are models and not sprites. The routine at 0x80040410 builds one from two parts of file 1,
# a body and a lid, with both group numbers from this table, indexed by the type of chest. Red and
# green are confirmed from savestates; 2 and 3 are the other two colours, in an unverified order.
CHEST_MODELS = 0x800A3B28
CHEST_KIND_COUNT = 4
CHEST_PARTS = 2
CHEST_FILE = 1

# Position of the two parts relative to the chest's origin, six bytes each (x, y, z). The body is at
# the origin and the lid is above it.
CHEST_OFFSETS = 0x800A3B1C
OFFSET = struct.Struct("<hhh")

# The item names. Twelve bytes each, the last eight being pointers to the name and the description.
# On the retail disc those strings are in MAIN.EXE, so the names can be read directly.
ITEM_TABLE = 0x800A2BE8
ITEM = struct.Struct("<BBBBII")
ITEM_COUNT = 0xA8

# US retail's; another build's while it is open (game/builds/game_build.py).
_BUILD = game_build.Addresses(
    globals(),
    main=(
        "REWARD_TABLE",
        "SEQUENCE_TABLE",
        "AREA_SEQUENCES",
        "OVERLAY_BASE",
        "CHEST_MODELS",
        "CHEST_OFFSETS",
        "ITEM_TABLE",
    ),
    slots=("AREA_BANK_FILE", "CHEST_FILE"),
)

# A name ends at a nul and breaks over a newline in the menus.
NUL = b"\x00"
BREAK = "\n"


class PickupArtError(ValueError):
    """Raised when MAIN.EXE can't be read for any of this."""


@dataclass
class Frame:
    """One step of an animation."""

    frame: int  # which sprite of the bank
    ticks: int  # how long it stays up


@dataclass
class RewardArt:
    """The game's data for drawing one reward."""

    reward: int
    width: int
    height: int
    item: int  # -1 when it grants health or AP, not a thing
    sequence: int
    clut: int
    frames: tuple = ()  # the sequence, expanded
    loops: bool = False  # whether it runs forever or stops on the last
    name: str = ""  # what the item it grants is called, if any
    semi_transparent: bool = False

    @property
    def bank(self):
        """Which sprite bank its frames are numbered in."""
        return "resident" if self.resident else "area"

    @property
    def resident(self):
        """Whether it is from the shared sprite bank. A few are from their area's bank."""
        return self.clut != AREA_BANK

    @property
    def recolored(self):
        """Whether the reward overrides the sprite's own palette. Seven
        rewards share one crystal and differ only here."""
        return self.clut not in (AREA_BANK, OWN_PALETTE)

    @property
    def clut_xy(self):
        """VRAM position of its palette, in halfword coordinates, or None when it uses the sprite's
        own.
        """
        return psx_vram.clut_xy(self.clut) if self.recolored else None

    @property
    def still(self):
        return len(self.frames) <= 1

    @property
    def grants(self):
        """What touching it gives, in words."""
        if self.name:
            return self.name
        if self.reward in GRANTS:
            return _tr(GRANTS[self.reward])
        return _tr('item {0}').format(self.item) if self.item >= 0 else "something"

    def label(self):
        """Short enough for a row in the Level Editor's list."""
        return f"{self.grants}{'' if self.still else ', animated'}"

    def describe(self):
        frames = "/".join(str(f.frame) for f in self.frames) or "none"
        where = self.clut_xy
        if where:
            palette = _tr('recoloured from VRAM {0}').format(where)
        elif self.resident:
            palette = _tr("the sprite's own palette")
        else:
            palette = _tr("drawn from the area's bank")
        return _tr('reward {0}: {1}x{2}, frames {3}{4}, {5}').format(
            self.reward, self.width, self.height, frames, ' looping' if self.loops else '', palette
        )


def _image(exe_path):
    try:
        with open(exe_path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise PickupArtError(str(e)) from e
    if len(data) < EXE_TEXT or data[:8] != EXE_MAGIC:
        raise PickupArtError(_tr("that isn't a PS-EXE"))
    return data, struct.unpack_from("<I", data, EXE_BASE_AT)[0]


def _at(data, base, address, size=1):
    at = address - base + EXE_TEXT
    if at < 0 or at + size > len(data):
        raise PickupArtError(_tr('0x{0:08X} is outside MAIN.EXE').format(address))
    return at


def read_sequence(exe_path, index):
    """(frames, loops) for one animation, walked from its first step.

    A sequence that jumps back on itself is cut where it repeats: the
    frames up to that point are the whole of what it shows."""
    data, base = _image(exe_path)
    return _sequence(data, base, index)


def _sequence(data, base, index):
    at = _at(data, base, SEQUENCE_TABLE + index * 4, 4)
    address = struct.unpack_from("<I", data, at)[0]
    frames, seen = [], set()
    while len(frames) < MAX_STEPS:
        if address in seen:
            return tuple(frames), True
        seen.add(address)
        at = _at(data, base, address, STEP_SIZE if len(data) else 4)
        frame, control = STEP.unpack_from(data, at)
        frames.append(Frame(frame=frame, ticks=control & TICKS))
        opcode = control & OPCODE
        if opcode == STOP:
            return tuple(frames), False
        if opcode in (JUMP, JUMP_RELOAD):
            address = struct.unpack_from("<I", data, at + 4)[0]
        elif opcode == GO_ON:
            address += 4
        else:
            return tuple(frames), False
    return tuple(frames), False


def chest_models(exe_path):
    """{chest kind: ((file, group), (file, group))} - the body and lid
    each kind of chest is built from.

    Unlike everything else here these are real models out of the DAT, so
    the Level Editor can draw a chest without being taught anything."""
    data, base = _image(exe_path)
    out = {}
    for kind in range(CHEST_KIND_COUNT):
        at = _at(data, base, CHEST_MODELS + kind * CHEST_PARTS * 2, CHEST_PARTS * 2)
        groups = struct.unpack_from(f"<{CHEST_PARTS}H", data, at)
        out[kind] = tuple((CHEST_FILE, group) for group in groups)
    return out


def exe_text(raw):
    """A MAIN.EXE string as the open build writes them: the Japanese ones and the Chinese translation
    as byte Shift-JIS, the European ones' accents as Latin-1 (0xE1 is the Spanish a-acute)."""
    if not game_build.current().japanese:
        return raw.decode("latin-1")
    from formats.text import jptext

    out, at = [], 0
    while at < len(raw):
        char = jptext.char_for(raw[at] << 8 | raw[at + 1]) if at + 1 < len(raw) else None
        out.append(char or bytes(raw[at : at + 1]).decode("shift_jis", "replace"))
        at += 2 if char else 1
    return "".join(out)


def item_name_offset(exe_path, item):
    """Where the name of an item is in the file MAIN.EXE, or None."""
    data, base = _image(exe_path)
    try:
        return _at(data, base, ITEM.unpack_from(data, _at(data, base, ITEM_TABLE + item * ITEM.size, ITEM.size))[4])
    except PickupArtError:
        return None


def item_names(exe_path):
    """{item id: name} out of MAIN.EXE.

    A name is stored as a pointer, so this follows it; the newline the
    game breaks the name over in a menu is turned back into a space."""
    data, base = _image(exe_path)
    out = {}
    from formats.text import jptext

    if jptext.chinese() and game_build.current().japanese:
        return out  # numbers of glyphs the translators drew themselves, not characters
    for item in range(ITEM_COUNT):
        try:
            at = _at(data, base, ITEM_TABLE + item * ITEM.size, ITEM.size)
        except PickupArtError:
            break
        pointer = ITEM.unpack_from(data, at)[4]
        try:
            first = _at(data, base, pointer)
        except PickupArtError:
            continue
        last = data.find(NUL, first)
        text = data[first : last if last >= 0 else first]
        if text:
            out[item] = exe_text(text).replace(BREAK, " ")
    return out


UNUSED_ITEMS = (13, 85)  # "(empty)" and "(not use1)" in the item table of every full release


def item_choices(exe_path):
    """item_names() to pick from, numbered where the names can't be read (the Chinese translation)."""
    return item_names(exe_path) or {i: _tr('item {0}').format(i) for i in range(ITEM_COUNT)}


def unused_items(exe_path):
    """The items the game never gives, named in brackets in its own table."""
    return {i for i, name in item_names(exe_path).items() if name.strip()[:1] in ('(', '\uff08')} or set(
        UNUSED_ITEMS
    )


def chest_offsets(exe_path):
    """((x, y, z), ...) for a chest's parts, in the game's axes.

    The same for every kind of chest; only the models differ.
    """
    data, base = _image(exe_path)
    at = _at(data, base, CHEST_OFFSETS, CHEST_PARTS * OFFSET.size)
    return tuple(OFFSET.unpack_from(data, at + i * OFFSET.size) for i in range(CHEST_PARTS))


def _area_sequence(exe, exe_base, overlay, area, index):
    """(frames, loops) for a sequence from one area's own table.

    Same steps as the resident sequences, but the pointer table and the steps are in the overlay, so
    the overlay's bytes and load address are used.
    """
    at = _at(exe, exe_base, AREA_SEQUENCES + area * 4, 4)
    table = struct.unpack_from("<I", exe, at)[0]
    if not table:
        return (), False

    def word(address):
        off = address - OVERLAY_BASE
        if off < 0 or off + 4 > len(overlay):
            raise PickupArtError(_tr('0x{0:08X} is outside the overlay').format(address))
        return struct.unpack_from("<I", overlay, off)[0]

    address, frames, seen = word(table + index * 4), [], set()
    while len(frames) < MAX_STEPS:
        if address in seen:
            return tuple(frames), True
        seen.add(address)
        off = address - OVERLAY_BASE
        if off < 0 or off + 4 > len(overlay):
            raise PickupArtError(_tr('0x{0:08X} is outside the overlay').format(address))
        frame, control = STEP.unpack_from(overlay, off)
        frames.append(Frame(frame=frame, ticks=control & TICKS))
        opcode = control & OPCODE
        if opcode == STOP:
            return tuple(frames), False
        if opcode in (JUMP, JUMP_RELOAD):
            address = word(address + 4)
        elif opcode == GO_ON:
            address += 4
        else:
            return tuple(frames), False
    return tuple(frames), False


def _reward(record, data, at):
    """(sequence, clut, width, height, item) out of either record."""
    fields = record.unpack_from(data, at)
    if record is REWARD:
        return fields
    sequence, clut, width, _doubled, height, _doubled_too, item = fields
    return sequence, clut, width, height, item


def reward_art(exe_path, count=REWARD_COUNT, overlay=None, area=None):
    """{reward: RewardArt} for every reward in MAIN.EXE.

    `overlay` and `area` are only needed for the few rewards drawn from the area's bank. Without
    them those have no frames.
    """
    data, base = _image(exe_path)
    names = item_names(exe_path)
    record = DEMO_REWARD if game_build.current().demo else REWARD
    out = {}
    for reward in range(count):
        at = _at(data, base, REWARD_TABLE + reward * record.size, record.size)
        sequence, clut, width, height, item = _reward(record, data, at)
        art = RewardArt(
            reward=reward,
            width=width,
            height=height,
            item=item,
            sequence=sequence,
            clut=clut,
            name=names.get(item, ""),
        )
        try:
            if art.resident:
                art.frames, art.loops = _sequence(data, base, sequence)
            elif overlay and area is not None and 0 <= area < AREA_SEQUENCE_COUNT:
                art.frames, art.loops = _area_sequence(data, base, overlay, area, sequence)
        except PickupArtError:
            art.frames, art.loops = (), False
        out[reward] = art
    # The editor's extra rewards are stored in the same reserved overlay window in every area and
    # read through patched instructions in MAIN.EXE. The original definitions do not change.
    if overlay:
        from game.objects.pickup_edit import custom_reward_records

        for reward, fields in custom_reward_records(data, overlay).items():
            sequence, clut, width, height, item = fields
            art = RewardArt(
                reward=reward,
                width=width,
                height=height,
                item=item,
                sequence=sequence,
                clut=clut,
                name=names.get(item, _tr('item {0}').format(item)),
            )
            try:
                if art.resident:
                    art.frames, art.loops = _sequence(data, base, sequence)
                elif area is not None and 0 <= area < AREA_SEQUENCE_COUNT:
                    art.frames, art.loops = _area_sequence(data, base, overlay, area, sequence)
            except PickupArtError:
                pass
            out[reward] = art
    return out


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print(__doc__)
        print("usage: python -m formats.sprites.pickup_art <MAIN.EXE>")
        raise SystemExit(2)
    for reward, art in sorted(reward_art(sys.argv[1]).items()):
        print(art.describe())
