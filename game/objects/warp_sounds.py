"""The voices of the laughing and crying doors and the sounds of the Minitta tunnel, in any level.

A level only hears its own sound bank, and only two levels have these sounds. So their samples are
added to the bank of a level that needs them, as four tones of a program no bank uses. A short
routine under the area's NPC region plays them by lending the game's player a table of just these
four.
"""

import struct

from formats.audio.sounds import sfx, spu_tables, vag
from game.builds import game_build
from game.characters import new_npc
from game.objects import pickup_edit

LAUGH, CRY, GROW, SHRINK = range(4)
# level, its tone, the note it plays and how loud: the game's sounds 0x84, 0x85 of Donglin Forest and 0x89, 0x8A of the Water Temple
SOURCES = ((6, 4, 0x40, 0x5A), (6, 5, 0x41, 0x4B), (8, 9, 0x45, 0x64), (8, 10, 0x46, 0x64))
PROGRAM = 2
TABLES, AREA, PLAY = 0x800A4EF8, 0x800BF870, 0x80074590
_BUILD = game_build.Addresses(globals(), main=("TABLES", "AREA", "PLAY"))
MARK = b"T2SOUND1"
SIZE = pickup_edit.SOUNDS_SIZE
SPU_BYTES = (
    0x80000 - 0x1010 - 2 * spu_tables.REVERB_BUFFER - 0x100
)  # what the banks share, with a little to spare
SECTOR = 0x800


def address():
    return new_npc.BASE + new_npc.REGION - SIZE


def _code():
    from game.objects.warp_doors import _raw

    at = address()
    rows = b"".join(
        struct.pack("<8B", 0, 1, PROGRAM, tone, note, 0, volume, 0)
        for tone, (_area, _tone, note, volume) in enumerate(SOURCES)
    )
    table = at + SIZE - len(MARK) - len(rows)
    (high, low), (own, down) = (
        ((a + 0x8000) >> 16, (a & 0xFFFF) - (a & 0x8000) * 2) for a in (TABLES, table)
    )
    code = _raw(
        at,
        (
            "addiu sp, sp, -0x20",
            "sw ra, 0x10(sp)",
            "lui t0, hi@800BF870",
            "lbu t0, lo@800BF870(t0)",
            f"lui t1, {high:#x}",
            "sll t0, t0, 2",
            "addu t1, t1, t0",
            f"lw t2, {low}(t1)",
            "sw t1, 0x14(sp)",
            "sw t2, 0x18(sp)",
            f"lui t3, {own:#x}",
            f"addiu t3, t3, {down}",
            f"sw t3, {low}(t1)",
            "addu a1, zero, zero",
            "jal @80074590",
            "addu a2, zero, zero",
            "lw t1, 0x14(sp)",
            "lw t2, 0x18(sp)",
            "lw ra, 0x10(sp)",
            f"sw t2, {low}(t1)",
            "jr ra",
            "addiu sp, sp, 0x20",
        ),
    )
    assert len(code) <= SIZE - len(MARK) - len(rows)
    return code.ljust(SIZE - len(MARK) - len(rows), b"\0") + rows + MARK


def install(overlay):
    """Whether the bytearray `overlay` has the routine now; False where older edits fill its place."""
    at = new_npc.REGION - SIZE
    if not all((TABLES, AREA, PLAY)) or len(overlay) < at + SIZE:
        return False
    if any(overlay[at : at + SIZE]) and overlay[at + SIZE - len(MARK) : at + SIZE] != MARK:
        return False
    overlay[at : at + SIZE] = _code()
    return True


def _tones(snd, bank, program):
    return bank["offset"] + sfx.HEADER + sfx.PROGRAM_TABLE + program * sfx.TONE_TABLE


def _fitted(sounds, room):
    """[(samples' bytes, semitones they are lower by)] of [(bytes, Hz)], as good as `room` lets them be."""
    lower = [0] * len(sounds)

    def size(n):
        blocks = -(
            -round(len(sounds[n][0]) // sfx.BLOCK * sfx.BLOCK_SAMPLES * 2 ** (-lower[n] / 12))
            // sfx.BLOCK_SAMPLES
        )
        return (blocks + 1) * sfx.BLOCK if lower[n] else len(sounds[n][0])

    while sum(map(size, range(len(sounds)))) > room:
        n = max(range(len(sounds)), key=lambda n: sounds[n][1] * 2 ** (-lower[n] / 12))
        lower[n] += 1
        if lower[n] > 48:
            return None
    out = []
    for (data, hz), steps in zip(sounds, lower):
        if steps:
            samples = sfx.decode(data, 0, len(data))
            data = vag.encode(vag.resample_voice(samples, hz, round(hz * 2 ** (-steps / 12))))
        out.append((data, steps))
    return out


def add(snd, wanted):
    """TOMBA2.SND with the sounds {area: {LAUGH, ...}} in those areas' banks."""
    banks, waves = sfx.find_banks(snd), sfx.samples(snd)
    if len(banks) < sfx.AREA_BANK_BASE + 9:
        return snd
    resident = sum(size for bank, _i, _at, size in waves if bank < sfx.AREA_BANK_BASE)
    spans = list(struct.unpack_from(f"<{len(banks) - sfx.AREA_BANK_BASE + 1}H", snd))
    pieces = [bytearray(snd[: spans[0] * SECTOR])]
    for area, (start, end) in enumerate(zip(spans, spans[1:])):
        piece = snd[start * SECTOR : end * SECTOR]
        if wanted.get(area):
            piece = _with(snd, banks, waves, area, piece, sorted(wanted[area]), SPU_BYTES - resident)
        pieces.append(piece)
    at = spans[0]
    for n, piece in enumerate(pieces[1:], 1):
        at += len(piece) // SECTOR
        struct.pack_into("<H", pieces[0], 2 * n, at)
    return b"".join(pieces) + snd[spans[-1] * SECTOR :]


def _with(snd, banks, waves, area, piece, wanted, spu):
    number = sfx.AREA_BANK_BASE + area
    bank = banks[number]
    own = [(at, size) for b, _i, at, size in waves if b == number]
    head = bytearray(snd[bank["offset"] : bank["end"]])
    if head[sfx.HEADER + 16 * PROGRAM]:
        return piece
    body = b"".join(snd[at : at + size] for at, size in own)
    tones, new = bytearray(sfx.TONE_TABLE), []
    for n in wanted:
        source, tone, note, _volume = SOURCES[n]
        at = _tones(snd, banks[sfx.AREA_BANK_BASE + source], 0) + 32 * tone
        attributes = bytearray(snd[at : at + 32])
        index = struct.unpack_from("<h", attributes, 22)[0]
        struct.pack_into("<h", attributes, 20, PROGRAM)
        if source != area:
            place = next((a, s) for b, i, a, s in waves if (b, i) == (sfx.AREA_BANK_BASE + source, index))
            hz = sfx.effect_rate(note, 0, attributes[4], attributes[5])
            new.append((n, snd[place[0] : sum(place)], hz))
        tones[32 * n : 32 * n + 32] = attributes
    fitted = _fitted([(data, hz) for _n, data, hz in new], spu - len(body))
    if fitted is None:
        return piece
    lengths = []
    for (n, _data, _hz), (data, steps) in zip(new, fitted):
        tones[32 * n + 4] = min(127, tones[32 * n + 4] + steps)
        lengths.append(len(data) // 8)
        struct.pack_into("<h", tones, 32 * n + 22, bank["vags"] + len(lengths))
        body += data
    program = bytearray(head[sfx.HEADER : sfx.HEADER + 16])
    program[0] = len(SOURCES)
    head[sfx.HEADER + 16 * PROGRAM : sfx.HEADER + 16 * PROGRAM + 16] = program
    sizes = sfx.HEADER + sfx.PROGRAM_TABLE + bank["programs"] * sfx.TONE_TABLE
    struct.pack_into(f"<{len(lengths)}H", head, sizes + 2 * (bank["vags"] + 1), *lengths)
    head[sizes:sizes] = tones
    count = struct.unpack_from("<3H", head, 18)
    struct.pack_into("<3H", head, 18, count[0] + 1, count[1] + len(SOURCES), count[2] + len(lengths))
    struct.pack_into("<I", head, 12, len(head) + len(body))
    footer = bytearray(piece[-SECTOR:])
    struct.pack_into("<2I", footer, 0, 0, len(head))
    data = bytes(head) + body
    return data + bytes(-len(data) % SECTOR) + bytes(footer)


def uses(overlay):
    """Which of the sounds the doors and tunnels of this overlay play."""
    from game.objects import warp_doors

    out = set()
    for block in range(new_npc.MAX_NPCS - 1):
        handler = new_npc.BASE + new_npc.BLOCKS_AT + block * new_npc.BLOCK
        doors = (warp_doors.read(overlay, handler, n) for n in range(warp_doors.ROWS))
        out |= {
            LAUGH if door.condition == warp_doors.LAUGHING else CRY
            for door in doors
            if door and door.condition in (warp_doors.LAUGHING, warp_doors.CRYING)
        }
        if any(warp_doors.tunnel(overlay, handler, n) for n in range(warp_doors.TUNNEL_ROWS)):
            out |= {GROW, SHRINK}
    return out


def finish(files, source):
    """The disc files `files` {name: bytes} with these sounds in: doors of older projects are brought up to
    date and TOMBA2.SND is added when a level needs it. `source(name)` reads the disc's own file."""
    from game.levels import new_levels
    from game.objects import warp_doors

    if "MAIN.EXE" not in files or not all((TABLES, AREA, PLAY)):
        return files
    out, wanted = dict(files), {}

    def note(overlay, area):
        found = uses(overlay)
        if found:
            wanted.setdefault(area, set()).update(found)
            overlay = warp_doors.renew(overlay)
        return overlay

    for area in range(9):
        name = new_levels.overlay_name(area)
        if name in out:
            out[name] = note(out[name], area)
    known = new_levels.levels(out["MAIN.EXE"])
    if known:
        dat, idx = (out[name] if name in out else source(name) for name in ("TOMBA2.DAT", "TOMBA2.IDX"))
        changed = bytearray(dat)
        for chunk, level in known.items():
            start, end = new_levels.overlay_range(idx, chunk)
            changed[start:end] = note(dat[start:end], level.area)
        if changed != dat:
            out["TOMBA2.DAT"] = bytes(changed)
    if wanted:
        snd = out["TOMBA2.SND"] if "TOMBA2.SND" in out else source("TOMBA2.SND")
        if snd:
            out["TOMBA2.SND"] = add(snd, wanted)
    return out
