"""Save points that look like those of another level.

The resident handler shows the model a table of MAIN.EXE names for the level it runs in. A block of the
area's NPC region stands before it: while a save point is set up it puts another model's number into that
table, and the level's own back. One block per look, for all save points that have it.
"""

import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import object_copy, placement
from game.objects.door_models import Model
from gui.i18n import N_, tr as _tr

HANDLER, MODELS, AREA = 0x800739AC, 0x800A4C80, 0x800BF870  # AREA: the number of the level that runs
_BUILD = game_build.Addresses(globals(), main=("HANDLER", "MODELS", "AREA"))

MARK = b"T2SAVES\0"
MARK_AT = 0x100  # then the number of the look and that of the model
# all of one shape, in four paints: the models of file 12 they are taken from
LOOKS = (
    Model("save_wood", N_("Wooden"), 4, 61),
    Model("save_metal", N_("Metal"), 5, 10),
    Model("save_snow", N_("Snowy"), 8, 14),
    Model("save_moss", N_("Mossy"), 10, 0),
)


def _stub(address, group):
    from psx import mips

    split = lambda a: ((a + 0x8000) >> 16, (a & 0xFFFF) - ((a & 0x8000) << 1))
    (area_high, area_low), (models_high, models_low) = split(AREA), split(MODELS)
    rows = (
        "lbu v0, 4(a0)",
        "nop",
        f"bne v0, zero, {address + 24 * 4:#x}",
        "addiu sp, sp, -0x20",
        "sw ra, 0x10(sp)",
        f"lui t0, {area_high:#x}",
        f"lbu t0, {area_low}(t0)",
        f"lui t1, {models_high:#x}",
        f"addiu t1, t1, {models_low}",
        "sll t0, t0, 1",
        "addu t1, t1, t0",
        "lhu t2, 0(t1)",
        "sw t1, 0x14(sp)",
        "sw t2, 0x18(sp)",
        f"addiu t3, zero, {group}",
        f"jal {HANDLER:#x}",
        "sh t3, 0(t1)",
        "lw t1, 0x14(sp)",
        "lw t2, 0x18(sp)",
        "lw ra, 0x10(sp)",
        "nop",
        "sh t2, 0(t1)",
        "jr ra",
        "addiu sp, sp, 0x20",
        f"j {HANDLER:#x}",
        "addiu sp, sp, 0x20",
    )
    return struct.pack(f"<{len(rows)}I", *(mips.assemble(row, address + 4 * n) for n, row in enumerate(rows)))


def _block(overlay, handler):
    index = new_npc._block_index(handler)
    if index is None:
        return None
    at = handler - new_npc.BASE
    return at if overlay[at + MARK_AT : at + MARK_AT + len(MARK)] == MARK else None


def look(overlay, handler):
    """(number in LOOKS, model of file 12) of the save points with this handler; None for the level's own look."""
    at = _block(overlay, handler)
    return None if at is None else tuple(overlay[at + MARK_AT + len(MARK) :][:2])


def is_save(overlay, handler):
    return bool(HANDLER) and (handler == HANDLER or _block(overlay, handler) is not None)


def restyle(overlay, exe, offset, number=None, group=0):
    """(overlay, handler) with the save point whose record is at `offset` looking like LOOKS[number], which is model
    `group` of file 12 here; None: like the level's own."""
    from game.objects import removal

    record = placement._record(overlay, offset)
    if record is None or not is_save(overlay, record.handler):
        raise ValueError(_tr("This object is not a save point."))
    out, handler = bytearray(overlay), HANDLER
    if number is not None:
        if not (MODELS and AREA):
            raise ValueError(_tr("This version of the game cannot show other save points."))
        out = new_npc._editable_overlay(overlay)
        blocks = [new_npc.BASE + new_npc.BLOCKS_AT + n * new_npc.BLOCK for n in range(new_npc.MAX_NPCS)]
        handler = next((h for h in blocks if look(out, h) == (number, group)), None)
        if handler is None:
            used = set(new_npc.used_blocks(out))
            handler = next((h for n, h in enumerate(blocks) if n not in used), None)
            if handler is None:
                raise ValueError(_tr("There is no space for another kind of save point in this "
                                     "area."))
            at, code = handler - new_npc.BASE, _stub(handler, group)
            out[at : at + new_npc.BLOCK] = bytes(new_npc.BLOCK)
            out[at : at + len(code)] = code
            tail = MARK + bytes((number, group))
            out[at + MARK_AT : at + MARK_AT + len(tail)] = tail
    out, size = bytearray(out), placement.RECORD_SIZE
    starts, data = removal._starts(overlay, exe, offset), overlay[offset : offset + size]
    if starts:
        removal._forget_original(out, exe, offset)
    # sections that both show it each list it
    twins = {
        row.offset
        for start in starts
        for row in object_copy._rows(overlay, start)
        if overlay[row.offset : row.offset + size] == data
    }
    for at in {offset, *twins}:
        struct.pack_into("<I", out, at + size - 4, handler)
    return removal._release(out, record.handler, record.slot), handler
