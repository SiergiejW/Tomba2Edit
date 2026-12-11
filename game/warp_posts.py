"""A pair of warp posts: use one and Tomba comes out at the other.

Each post is a signpost record whose handler is a small stub in the area's NPC
region. When Tomba uses it (the sign handler's interaction byte, actor +0x2B,
reads 3) the stub asks for a change to the area he is already in, with the
game's "put Tomba back where he was saved" switch set to the other post.
Otherwise it runs the signpost handler, which draws the post.
"""
import struct

from game import new_npc, object_copy, placement, signs
from gui.i18n import tr as _tr

MARK = b"T2WARP1\0"
MARK_AT, DATA_AT = 0xC0, 0xD0       # x, height, depth <<16, plane, partner handler
LANDING = 140                       # arrivals stand this far above the floor


def _stub(address):
    from psx import mips
    data = address + DATA_AT
    high = (data + 0x8000) >> 16
    use, pass_on = address, None
    rows = [
        "lbu v0, 4(a0)", _tr("addiu v1, zero, 1"), "bne v0, v1, PASS", "nop",
        "lbu v0, 0x2b(a0)", _tr("addiu v1, zero, 3"), "bne v0, v1, PASS", "nop",
        _tr("sb zero, 0x2b(a0)"),
        f"lui t0, {high:#x}", f"addiu t0, t0, {data - (high << 16)}",
        "lui t1, 0x800c",
        "lw v0, 0(t0)", "lw v1, 4(t0)", "lw a1, 8(t0)", "lbu a2, 12(t0)",
        "sw v0, -0x770(t1)",        # 0x800BF890 saved x
        "sw v1, -0x76c(t1)",        #            saved height
        "sw a1, -0x768(t1)",        #            saved depth
        "sb a2, -0x1c8(t1)",        # 0x800BFE38 saved collision plane
        "lui t2, 0x1f80", _tr("addiu v0, zero, 1"),
        "sb v0, 0x134(t2)",         # arrive at the saved position
        "sb v0, -0x7c7(t1)",        # 0x800BF839 area change wanted
        _tr("addiu v0, zero, 2"),
        "sb v0, -0x7f1(t1)",        # 0x800BF80F fade
        "lbu v0, -0x790(t1)", "lbu v1, -0x78f(t1)",    # this area, arrival
        "sll v0, v0, 8", "or v0, v0, v1",
        "sh v0, -0x7c6(t1)",        # 0x800BF83A destination
        _tr("jr ra"), "nop",
        f"j {signs.HANDLER:#x}", "nop",
    ]
    pass_on = address + 4 * (len(rows) - 2)
    assert len(rows) * 4 <= MARK_AT
    words = [mips.assemble(row.replace("PASS", hex(pass_on)), use + 4 * n)
             for n, row in enumerate(rows)]
    return struct.pack(f"<{len(words)}I", *words)


def partner(overlay, handler):
    """The other post's handler, or None if `handler` is not a warp post."""
    at = handler - new_npc.BASE
    if at < new_npc.BLOCKS_AT or at + new_npc.BLOCK > min(len(overlay), new_npc.REGION_END):
        return None
    if overlay[at + MARK_AT:at + MARK_AT + len(MARK)] != MARK:
        return None
    return struct.unpack_from("<I", overlay, at + DATA_AT + 16)[0]


def _data(position, plane):
    x, y, z = (int(round(v)) for v in position)
    return struct.pack("<3iB3x", x << 16, (y - LANDING) << 16, z << 16, plane & 0x7F)


def add_pair(overlay, exe, source, first, second):
    """(overlay, MAIN.EXE) with two linked posts. `first` and `second` are
    (native position, collision plane); `source` is the overlay offset of one of
    the area's signpost records."""
    out = new_npc._editable_overlay(overlay)
    free = [n for n in range(new_npc.MAX_NPCS) if n not in new_npc.used_blocks(out)]
    if len(free) < 2:
        raise ValueError(_tr("This area has no room for another pair of warp posts."))
    ats = [new_npc.BLOCKS_AT + n * new_npc.BLOCK for n in free[:2]]
    handlers = [new_npc.BASE + at for at in ats]
    for n, (at, handler) in enumerate(zip(ats, handlers)):
        block = bytearray(new_npc.BLOCK)
        code = _stub(handler)
        block[:len(code)] = code
        block[MARK_AT:MARK_AT + len(MARK)] = MARK
        block[DATA_AT:DATA_AT + 16] = _data(*(second, first)[n])
        struct.pack_into("<I", block, DATA_AT + 16, handlers[1 - n])
        out[at:at + new_npc.BLOCK] = block
    out = bytes(out)
    for handler, (position, _plane) in zip(handlers, (first, second)):
        out, exe = object_copy.copy_placement(out, exe, source, position,
                                              slot=signs.OWN_SLOT, handler=handler)
        # The table may just have moved: copy the next one from inside it.
        source = next(r.offset for table in placement.find_tables(out) for r in table
                      if r.handler == handler)
    return out, exe


def refresh(overlay, placements, plane_of):
    """The overlay with every post aimed at where its partner now stands.
    `plane_of(position)` gives the collision plane there."""
    out = bytearray(overlay)
    for record in placements:
        other = partner(out, record.handler)
        if other is None or partner(out, other) is None:
            continue
        at = other - new_npc.BASE + DATA_AT
        out[at:at + 16] = _data(record.position, plane_of(record.position))
    return bytes(out)
