"""Props: any model of the area at a chosen position, rotated about all three axes.

A prop is a placement record whose slot is a row of a table in the area's NPC region. The block that
holds the table starts with the handler: it sets up that model, turns it, and draws it. It has no
collision.
"""

from collections import namedtuple
import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import object_copy
from gui.i18n import tr as _tr

INIT, QUEUE, POSE, DESTROY = 0x80051B70, 0x8007778C, 0x800518FC, 0x8007A624
_BUILD = game_build.Addresses(globals(), main=("INIT", "QUEUE", "POSE", "DESTROY"))

MARK = b"T2PROPS\0"
MARK_AT, ROWS_AT = 0xE0, 0xE8
ROW = struct.Struct("<BBH3hBx")  # file, group, scale, turns, 1 where used
ROWS = (new_npc.BLOCK - ROWS_AT) // ROW.size
UNIT = 0x1000  # a full turn, and full size
# type, alloc and kind of the records the game stands its signposts up from
RECORD = bytes((1, 4)) + bytes(6) + bytes((15,)) + bytes(11)

Prop = namedtuple("Prop", "file group scale turns")  # scale 1.0 = as made, turns in degrees


def _stub(address):
    from psx import mips

    table = address + ROWS_AT
    high = (table + 0x8000) >> 16
    rows, labels = [], {}
    for line in (
        "addiu sp, sp, -0x20",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        "addu s0, a0, zero",
        "lbu v0, 4(s0)",
        "addiu v1, zero, 1",
        "beq v0, v1, RUN",
        "nop",
        "bne v0, zero, GONE",
        "nop",
        "lbu v0, 3(s0)",
        f"lui t0, {high:#x}",
        f"addiu t0, t0, {table - (high << 16)}",
        "sll v1, v0, 3",
        "sll v0, v0, 2",
        "addu v0, v0, v1",
        "addu t0, t0, v0",
        "sw t0, 0x18(sp)",
        "lbu a1, 0(t0)",
        "lbu a2, 1(t0)",
        f"jal {INIT:#x}",
        "addu a0, s0, zero",
        "bne v0, zero, END",
        "lw t0, 0x18(sp)",
        "sw zero, 0x88(s0)",
        "sh zero, 0x8c(s0)",
        "lhu v0, 2(t0)",
        "lh v1, 4(t0)",
        "sh v0, 0xb8(s0)",
        "sh v0, 0xba(s0)",
        "sh v0, 0xbc(s0)",
        "lh v0, 6(t0)",
        "sh v1, 0x54(s0)",
        "lh v1, 8(t0)",
        "sh v0, 0x56(s0)",
        "sh v1, 0x58(s0)",
        "addiu v0, zero, 1",
        "sb v0, 0(s0)",
        "sb v0, 4(s0)",
        "RUN:",
        f"jal {QUEUE:#x}",
        "addu a0, s0, zero",
        "beq v0, zero, END",
        "nop",
        f"jal {POSE:#x}",
        "addu a0, s0, zero",
        "beq zero, zero, END",
        "nop",
        "GONE:",
        f"jal {DESTROY:#x}",
        "addu a0, s0, zero",
        "END:",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "jr ra",
        "addiu sp, sp, 0x20",
    ):
        if line.endswith(":"):
            labels[line[:-1]] = address + 4 * len(rows)
        else:
            rows.append(line)
    assert 4 * len(rows) <= MARK_AT
    out = []
    for n, row in enumerate(rows):
        for label, at in labels.items():
            row = row.replace(label, hex(at)) if row.startswith("b") else row
        out.append(mips.assemble(row, address + 4 * n))
    return struct.pack(f"<{len(out)}I", *out)


def _block(overlay, handler):
    at = handler - new_npc.BASE
    if at < new_npc.BLOCKS_AT or at + new_npc.BLOCK > min(len(overlay), new_npc.REGION_END):
        return None
    return at if overlay[at + MARK_AT : at + MARK_AT + len(MARK)] == MARK else None


def is_prop(overlay, handler):
    return _block(overlay, handler) is not None


def read(overlay, handler, slot):
    """The Prop a record with this handler and slot shows, or None."""
    at = _block(overlay, handler)
    if at is None or not 0 <= slot < ROWS:
        return None
    file, group, scale, *turns, used = ROW.unpack_from(overlay, at + ROWS_AT + slot * ROW.size)
    return (
        Prop(file, group, scale / UNIT, tuple(round(turn * 360 / UNIT, 1) for turn in turns))
        if used
        else None
    )


def _pack(prop):
    scale = round(prop.scale * UNIT)
    if not 0 < scale <= 0x7FFF:
        raise ValueError(_tr("A prop's size can be from 1% to 799%."))
    turns = [(round(turn * UNIT / 360) + UNIT // 2) % UNIT - UNIT // 2 for turn in prop.turns]
    return ROW.pack(prop.file, prop.group, scale, *turns, 1)


def write(overlay, handler, slot, prop):
    """The overlay with that row showing `prop`."""
    at = _block(overlay, handler)
    if at is None or not 0 <= slot < ROWS:
        raise ValueError(_tr("This object is not a prop."))
    out = bytearray(overlay)
    struct.pack_into(f"<{ROW.size}s", out, at + ROWS_AT + slot * ROW.size, _pack(prop))
    return bytes(out)


def add(overlay, exe, table, position, prop):
    """(overlay, MAIN.EXE, handler, slot) with a new prop at `position`; `table` is the overlay offset
    of the object table it joins, or of a record in it."""
    if not all((INIT, QUEUE, POSE, DESTROY)):
        raise ValueError(_tr("Props are not supported in this version of the game."))
    out = new_npc._editable_overlay(overlay)
    row, spot = _pack(prop), None
    for block in range(new_npc.MAX_NPCS):
        handler = new_npc.BASE + new_npc.BLOCKS_AT + block * new_npc.BLOCK
        if is_prop(out, handler):
            spot = next(((handler, n) for n in range(ROWS) if read(out, handler, n) is None), None)
            if spot:
                break
    if spot is None:
        free = next((n for n in range(new_npc.MAX_NPCS) if n not in new_npc.used_blocks(out)), None)
        if free is None:
            raise ValueError(_tr("There is no space for another prop in this area."))
        at = new_npc.BLOCKS_AT + free * new_npc.BLOCK
        spot = new_npc.BASE + at, 0
        code = _stub(spot[0])
        out[at : at + new_npc.BLOCK] = bytes(new_npc.BLOCK)
        out[at : at + len(code)] = code
        out[at + MARK_AT : at + MARK_AT + len(MARK)] = MARK
    handler, slot = spot
    at = handler - new_npc.BASE + ROWS_AT + slot * ROW.size
    out[at : at + ROW.size] = row
    out, exe = object_copy.copy_placement(
        bytes(out), exe, table, position, slot=slot, handler=handler, record=RECORD
    )
    return out, exe, handler, slot


def refresh(overlay, instances):
    """The overlay with the current row of every prop."""
    for instance in instances:
        record = instance.placement
        if (
            instance.prop is not None
            and record is not None
            and read(overlay, record.handler, record.slot) != instance.prop
        ):
            overlay = write(overlay, record.handler, record.slot, instance.prop)
    return overlay
