"""Pickup tables a level is given on top of the game's.

MAIN.EXE has 42 pointers to tables of crystals, apples and chests, all in use, and a table holds 32.
An extra one lies in the free memory of the level's overlay, behind a header and its own code:

    +0x00  MARK, its number, its kind (0 chests, 1 crystals and apples)
    +0x10  the code that starts it
    +0x78  the table: 32 records of 16 bytes and the end mark

An object record in every object table of the level runs that code once. It puts the address of the
table in MAIN.EXE's array, runs the game's own routine for a table of that kind, which reads the
array once, and puts the array back.
"""

import struct

from game.objects import placement

MARK = b"T2PICKUPS"
CODE_AT, TABLE_AT = 0x10, 0x78
KINDS = ("chest", "loose")


def _capacity():
    from game.objects import pickup_edit

    return pickup_edit.TABLE_CAPACITY


def size():
    return TABLE_AT + _capacity() + 15 & ~15


def supported():
    """Whether the open build has the code and the memory for them."""
    from game.levels import new_levels
    from game.objects import pickup_edit

    return bool(
        pickup_edit.window_supported()
        and placement.PICKUP_TABLES
        and placement.AREA_TABLES
        and new_levels.MANAGER
        and new_levels.SPAWN
        and new_levels.DESTROY
    )


def _code(start, kind):
    """The code of a block at address `start`."""
    from game.levels import new_levels

    split = lambda a: (hex((a + 0x8000) >> 16), (a & 0xFFFF) - ((a & 0x8000) << 1))
    (word, word_low), (table, table_low) = (
        split(placement.PICKUP_TABLES + 4 * new_levels.SELECTOR),
        split(start + TABLE_AT),
    )
    chests = kind == "chest"
    routine = new_levels.SPAWN if chests else new_levels.MANAGER
    rows = [
        "lbu v0,4(a0)",
        "addiu sp,sp,-32",
        "bne v0,zero,@running",
        "sw ra,16(sp)",
        f"lui t0,{word}",
        f"lw t1,{word_low}(t0)",
        f"lui t2,{table}",
        f"addiu t2,t2,{table_low}",
        f"sw t2,{word_low}(t0)",
        "sw t1,20(sp)",
        "sw a0,24(sp)",
        *(["addu a0,zero,zero", "addu a1,zero,zero"] if chests else []),
        f"jal {routine:#x}",
        "nop",
        f"lui t0,{word}",
        "lw t1,20(sp)",
        "lw a0,24(sp)",
        "lw ra,16(sp)",
        f"sw t1,{word_low}(t0)",
        f"j {new_levels.DESTROY:#x}" if chests else "jr ra",
        "addiu sp,sp,32",
        "running:",
        f"j {(new_levels.DESTROY if chests else routine):#x}",
        "addiu sp,sp,32",
    ]
    code = new_levels._code(start + CODE_AT, rows)
    assert CODE_AT + len(code) <= TABLE_AT
    return code


def blocks(overlay):
    """{table number: (overlay offset of its block, its kind)}."""
    from game.objects import pickup_edit

    out, at = {}, -1
    if overlay.find(MARK) < 0 or not supported():
        return out
    while (at := overlay.find(MARK, at + 1, pickup_edit.WINDOW_LIMIT)) >= 0:
        number, kind = overlay[at + len(MARK) : at + len(MARK) + 2]
        if at < pickup_edit.TABLES_OFFSET or number < placement.PICKUP_TABLE_COUNT or kind >= len(KINDS):
            continue
        code = _code(placement.OVERLAY_BASE + at, KINDS[kind])
        if overlay[at + CODE_AT : at + CODE_AT + len(code)] == code:
            out[number] = at, KINDS[kind]
    return out


def spans(overlay):
    """[(start, end)] overlay offsets they take."""
    return [(at, at + size()) for at, _kind in blocks(overlay).values()]


def handlers(overlay):
    """The code addresses of the object records that start them."""
    return {placement.OVERLAY_BASE + at + CODE_AT for at, _kind in blocks(overlay).values()}


def merged(overlay, tables):
    """The [[Pickup, ...], ...] of MAIN.EXE's tables with this overlay's extra ones."""
    found = blocks(overlay)
    if not found:
        return tables
    taken = spans(overlay)  # where another level's table lies at the same address
    out = [t for t in tables if not any(lo <= t[0].offset < hi for lo, hi in taken)]
    for number, (at, _kind) in sorted(found.items()):
        run, at = [], at + TABLE_AT
        while (record := placement._pickup(overlay, at)) is not None:
            record.index, record.table = len(run), number
            run.append(record)
            at += placement.PICKUP_SIZE
        if run:
            out.append(run)
    return out


def free_number(overlay, pickups):
    """The number of a table that does not exist yet; None where there can't be one."""
    if not supported():
        return None
    used = {placement.PICKUP_TABLE_COUNT - 1, *blocks(overlay), *(r.table for r in pickups)}
    return max(used) + 1 if max(used) < 0xFF else None


def add(overlay, exe, area, number, kind, at):
    """(overlay, MAIN.EXE) with an empty table at overlay offset `at`, started by an object record."""
    from game.levels import new_levels
    from game.objects import object_copy

    out, start = bytearray(overlay), placement.OVERLAY_BASE + at
    out.extend(bytes(max(0, at + size() - len(out))))
    block = (MARK + bytes((number, KINDS.index(kind)))).ljust(CODE_AT, b"\0") + _code(start, kind)
    out[at : at + size()] = (block.ljust(TABLE_AT, b"\0") + bytes([placement.END])).ljust(size(), b"\0")
    return object_copy.add_everywhere(bytes(out), exe, area, new_levels._record(0, start + CODE_AT))


def without(overlay):
    """The overlay with none of them. The records that start them are the caller's to drop."""
    out = bytearray(overlay)
    for start, end in spans(overlay):
        out[start:end] = bytes(end - start)
    return bytes(out)
