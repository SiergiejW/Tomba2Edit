"""A pair of warp posts: using one moves Tomba to the other.

Each post is a signpost record with its own small routine in the area's NPC region. When Tomba uses
it (byte +0x2B of the actor reads 3), it asks for a change to the area he is already in, with the
"put Tomba back where he was saved" switch set to the other post. Otherwise it runs the signpost
handler, which draws it.

The posts can also stand in different levels. Each then has the other's area and arrival, and its
page if that level was added by the project (game/levels/new_levels.py).
"""

from collections import namedtuple
import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import object_copy, placement, signs
from gui.i18n import tr as _tr

MARK = b"T2WARP1\0"
LEVEL_MARK = b"T2WARP2\0"  # the other post is in another level
MARK_AT, DATA_AT = 0xC0, 0xD0  # x, height, depth <<16, plane, partner handler; arrival, area, page
LANDING = 140  # arrivals stand this far above the floor
AREAS = 9  # the areas the switch works in

Link = namedtuple('Link', 'area arrival page handler')  # page 0: the game's own level


def _stub(address, far=False):
    from game.levels import new_levels
    from psx import mips

    where = (
        [
            "lbu v1, 22(t0)",
            "lhu v0, 20(t0)",
            *([f"sb v1, {game_build.reach(new_levels.INSIDE)}(t1)"] if new_levels.available() else []),
        ]
        if far
        else [
            "lbu v0, at@800BF870(t1)",
            "lbu v1, at@800BF871(t1)",  # this area, arrival
            "sll v0, v0, 8",
            "or v0, v0, v1",
        ]
    )
    data = address + DATA_AT
    high = (data + 0x8000) >> 16
    use, pass_on = address, None
    rows = [
        "lbu v0, 4(a0)",
        "addiu v1, zero, 1",
        "bne v0, v1, PASS",
        "nop",
        "lbu v0, 0x2b(a0)",
        "addiu v1, zero, 3",
        "bne v0, v1, PASS",
        "nop",
        "sb zero, 0x2b(a0)",
        f"lui t0, {high:#x}",
        f"addiu t0, t0, {data - (high << 16)}",
        "lui t1, 0x800c",
        "lw v0, 0(t0)",
        "lw v1, 4(t0)",
        "lw a1, 8(t0)",
        "lbu a2, 12(t0)",
        "sw v0, at@800BF890(t1)",  # 0x800BF890 saved x
        "sw v1, at@800BF894(t1)",  #            saved height
        "sw a1, at@800BF898(t1)",  #            saved depth
        "sb a2, at@800BFE38(t1)",  # 0x800BFE38 saved collision plane
        "lui t2, 0x1f80",
        "addiu v0, zero, 1",
        "sb v0, 0x134(t2)",  # arrive at the saved position
        "sb v0, at@800BF839(t1)",  # 0x800BF839 area change wanted
        "addiu v0, zero, 2",
        "sb v0, at@800BF80F(t1)",  # 0x800BF80F fade
        *where,
        "sh v0, at@800BF83A(t1)",  # 0x800BF83A destination
        "jr ra",
        "nop",
        f"j {signs.HANDLER:#x}",
        "nop",
    ]
    pass_on = address + 4 * (len(rows) - 2)
    assert len(rows) * 4 <= MARK_AT
    words = [
        mips.assemble(game_build.localize(row.replace("PASS", hex(pass_on))), use + 4 * n)
        for n, row in enumerate(rows)
    ]
    return struct.pack(f"<{len(words)}I", *words)


def _marked(overlay, handler, mark):
    """The overlay offset of the post's block, or None."""
    at = handler - new_npc.BASE
    if at < new_npc.BLOCKS_AT or at + new_npc.BLOCK > min(len(overlay), new_npc.REGION_END):
        return None
    return at if overlay[at + MARK_AT : at + MARK_AT + len(mark)] == mark else None


def partner(overlay, handler):
    """The handler of the other post in this level, or None if `handler` is not such a post."""
    at = _marked(overlay, handler, MARK)
    return None if at is None else struct.unpack_from("<I", overlay, at + DATA_AT + 16)[0]


def link(overlay, handler):
    """The Link of a post whose other post is in another level, or None."""
    at = _marked(overlay, handler, LEVEL_MARK)
    if at is None:
        return None
    other, arrival, area, page = struct.unpack_from("<I3B", overlay, at + DATA_AT + 16)
    return Link(area, arrival, page & 0x7F, other)


def is_post(overlay, handler):
    return partner(overlay, handler) is not None or link(overlay, handler) is not None


def _data(position, plane):
    x, y, z = (int(round(v)) for v in position)
    if not all(-32768 <= value <= 32767 for value in (x, y, y - LANDING, z)):
        raise ValueError(_tr("The warp landing is outside the playable coordinate range."))
    return struct.pack("<3iB3x", x << 16, (y - LANDING) << 16, z << 16, plane & 0x7F)


def add_pair(overlay, exe, source, first, second, record=None):
    """(overlay, MAIN.EXE) with two linked posts. `first` and `second` are
    (native position, collision plane); `source` is the overlay offset of one of
    the area's signpost records, or a table without one with the `record` to use."""
    out = new_npc._editable_overlay(overlay)
    free = [n for n in range(new_npc.MAX_NPCS) if n not in new_npc.used_blocks(out)]
    if len(free) < 2:
        raise ValueError(_tr("There is no space for another pair of warp posts in this area."))
    ats = [new_npc.BLOCKS_AT + n * new_npc.BLOCK for n in free[:2]]
    handlers = [new_npc.BASE + at for at in ats]
    for n, (at, handler) in enumerate(zip(ats, handlers)):
        block = bytearray(new_npc.BLOCK)
        code = _stub(handler)
        block[: len(code)] = code
        block[MARK_AT : MARK_AT + len(MARK)] = MARK
        block[DATA_AT : DATA_AT + 16] = _data(*(second, first)[n])
        struct.pack_into("<I", block, DATA_AT + 16, handlers[1 - n])
        out[at : at + new_npc.BLOCK] = block
    out = bytes(out)
    for handler, (position, _plane) in zip(handlers, (first, second)):
        out, exe = object_copy.copy_placement(
            out, exe, source, position, slot=signs.OWN_SLOT, handler=handler, record=record
        )
        # The table may have moved, so the next record is copied from its new position.
        source = object_copy.find(out, exe, handler)
    return out, exe


def free_handler(overlay):
    """The handler the next post of this level gets."""
    out = new_npc._editable_overlay(overlay)
    free = next((n for n in range(new_npc.MAX_NPCS) if n not in new_npc.used_blocks(out)), None)
    if free is None:
        raise ValueError(_tr("There is no space for another pair of warp posts in this area."))
    return new_npc.BASE + new_npc.BLOCKS_AT + free * new_npc.BLOCK


def _far(target, landing):
    from game.levels import new_levels

    if target.page >= new_levels.FORCED:
        raise ValueError(_tr("The project has too many levels for a warp post to lead to this one."))
    return _data(*landing) + struct.pack(
        "<I3Bx", target.handler, target.arrival, target.area, new_levels.FORCED | target.page
    )


def add_link(overlay, exe, source, position, target, landing, record=None):
    """(overlay, MAIN.EXE) with one post leading to `target` (a Link) in another level,
    where Tomba lands at `landing` (position, plane). `source` and `record` as in add_pair."""
    handler = free_handler(overlay)
    out = new_npc._editable_overlay(overlay)
    block = bytearray(new_npc.BLOCK)
    code = _stub(handler, True)
    block[: len(code)] = code
    block[MARK_AT : MARK_AT + len(LEVEL_MARK)] = LEVEL_MARK
    block[DATA_AT : DATA_AT + 24] = _far(target, landing)
    at = handler - new_npc.BASE
    out[at : at + new_npc.BLOCK] = block
    return object_copy.copy_placement(
        bytes(out), exe, source, position, slot=signs.OWN_SLOT, handler=handler, record=record
    )


def aim(overlay, handler, here, landing):
    """The overlay with its far post `handler` landing where its other one now stands.
    `here` is the Link to that other one; a post that leads elsewhere is of another pair."""
    target = link(overlay, handler)
    if target is None or target._replace(arrival=here.arrival) != here:
        return overlay
    out = bytearray(overlay)
    at = handler - new_npc.BASE + DATA_AT
    out[at : at + 24] = _far(here, landing)
    return bytes(out)


def renumber(overlay, gone):
    """The overlay once the level on page `gone` is removed: later pages move down one, and a post
    that led there leads to the game's own level of that area."""
    out = bytearray(overlay)
    for block in new_npc.used_blocks(overlay):
        at = new_npc.BLOCKS_AT + block * new_npc.BLOCK
        target = link(overlay, new_npc.BASE + at)
        if target is None or target.page < gone:
            continue
        if target.page == gone:
            struct.pack_into("<I", out, at + DATA_AT + 16, 0)
        out[at + DATA_AT + 22] -= target.page if target.page == gone else 1
    return bytes(out)


def mirror_table_move(sibling, previous, edited):
    """The original and clone share MAIN's pointer but each owns its records."""
    out = bytearray(sibling)
    before = object_copy._references(previous)
    after = object_copy._references(edited)
    moves = {
        (old - new_npc.BASE, new - new_npc.BASE): number
        for number, ((old, _), (new, _)) in enumerate(zip(before, after))
        if old != new
    }
    for (source, target), number in moves.items():
        table = object_copy._rows(sibling, source)
        end = target + object_copy.slot_bytes(number)
        if (
            sibling[source + len(table) * placement.RECORD_SIZE] != placement.END
            or end > len(out)
            or any(out[target:end])
            or len(table) > object_copy.capacity(number)
        ):
            raise ValueError(_tr("The linked level has no space for its object table."))
        size = len(table) * placement.RECORD_SIZE + 1
        out[target : target + size] = sibling[source : source + size]
    return bytes(out)


def refresh(overlay, placements, plane_of):
    """The overlay with every post aimed at where its partner now stands.
    `plane_of(position)` gives the collision plane there."""
    out = bytearray(overlay)
    for record in placements:
        other = partner(out, record.handler)
        if other is None:
            continue
        if other == record.handler or partner(out, other) != record.handler:
            raise ValueError(_tr("This warp post has a broken return link."))
        at = other - new_npc.BASE + DATA_AT
        out[at : at + 16] = _data(record.position, plane_of(record.position))
    return bytes(out)
