"""Takes an object out of a level.

Its record leaves its table and the ones behind it move up, so MAIN.EXE's pointers stay as they are.
Anything the editor made for that object goes too: the handler of an NPC, signpost or warp post, or
the row of a prop or door. Nothing in the game refers to a record by its number.
"""

import struct

from game.characters import new_npc
from game.levels import new_levels
from game.objects import machines, object_copy, pickup_edit, placement, props, warp_doors, warp_posts
from gui.i18n import tr as _tr


def _close_up(out, at, size):
    """Drop the `size`-byte record at `at` of its table."""
    end = at
    while end < len(out) and out[end] != placement.END:
        end += size
    if end >= len(out) or end == at:
        raise ValueError(_tr("The list with this object could not be read."))
    out[at:end] = out[at + size : end] + bytes([placement.END]) + bytes(size - 1)
    # The old end byte stays: another, empty table may start right on it.


def _starts(overlay, exe, offset, area=None):
    """Offsets of the area's object tables if the record at `offset` is in one, else []."""
    if not placement.AREA_TABLES:
        return []
    for area in range(placement.AREA_COUNT) if area is None else (area,):
        starts = list(
            dict.fromkeys(
                address - placement.OVERLAY_BASE
                for address, _sites in new_levels.object_tables(exe, area)
                if address
            )
        )
        if any(row.offset == offset for start in starts for row in object_copy._rows(overlay, start)):
            return starts
    return []


def _forget_original(out, exe, offset):
    """A table moved to the window leaves its old self behind, told by holding the same objects.
    Those are about to differ, so wipe it."""
    named = {address - placement.OVERLAY_BASE for address, _write in object_copy._references(exe)}
    start = next((start for start, end in object_copy.moved_slots(exe) if start <= offset < end), None)
    if start is None:
        return
    same = lambda a, b: (a.object_flags, a.alloc, a.kind, a.slot, a.handler) == (
        b.object_flags,
        b.alloc,
        b.kind,
        b.slot,
        b.handler,
    )
    moved = object_copy._rows(out, start)
    for table in placement.find_tables(bytes(out)):
        first = table[0].offset
        if (
            first < pickup_edit.TABLES_OFFSET
            and first not in named
            and len(table) <= len(moved)
            and all(map(same, table, moved))
        ):
            out[first : first + len(table) * placement.RECORD_SIZE] = bytes(
                len(table) * placement.RECORD_SIZE
            )


def placed(overlay, exe, offset, area=None):
    """The overlay without the placement record at `offset`."""
    out, size = bytearray(overlay), placement.RECORD_SIZE
    record = placement._record(overlay, offset)
    if record is None:
        raise ValueError(_tr("The list with this object could not be read."))
    starts, data = _starts(overlay, exe, offset, area), bytes(overlay[offset : offset + size])
    if starts:
        _forget_original(out, exe, offset)
    else:
        _keep_readable(
            next((len(t) for t in placement.find_tables(overlay) if any(r.offset == offset for r in t)), 0)
        )
    _close_up(out, offset, size)
    # Sections that both show the object each list it.
    for start in starts:
        rows = object_copy._rows(overlay, start)
        if any(row.offset == offset for row in rows):
            continue
        twin = next((row.offset for row in rows if overlay[row.offset : row.offset + size] == data), None)
        if twin is not None:
            _close_up(out, twin, size)
    return _release(out, record.handler, record.slot)


def _keep_readable(count):
    """Where MAIN.EXE names no tables they are found by shape, which takes two records."""
    if count == 2:
        raise ValueError(
            _tr(
                "In this version of the game a list with one object is not supported, so the "
                "last two cannot be deleted."
            )
        )


def scene_record(overlay, offset):
    """The overlay without the scene record at `offset`, in every section's copy of the list."""
    out, size = bytearray(overlay), new_npc.RECORD
    data = bytes(overlay[offset : offset + size])
    if len(data) < size or data[0] == placement.END:
        raise ValueError(_tr("The NPC scene record is outside the area file."))
    lists = {a - new_npc.BASE: new_npc.read_list(overlay, a) for a in new_npc.direct_lists(bytes(overlay))}
    _close_up(out, offset, size)
    for start, rows in lists.items():
        if not start <= offset < start + len(rows) * size and data in rows:
            _close_up(out, start + rows.index(data) * size, size)
    return _release(out, struct.unpack_from("<I", data, 12)[0])


def pickup(overlay, exe, record):
    """The overlay without the pickup `record`."""
    out, size = bytearray(overlay), placement.PICKUP_SIZE
    found = placement._pickup(overlay, record.offset)
    if found is None or (found.bit, found.apple) != (record.bit, record.apple):
        raise ValueError(_tr("The list with this object could not be read."))
    try:
        rows = next(t for t in new_levels.pickups(overlay, exe) if any(r.offset == record.offset for r in t))
    except (StopIteration, TypeError, struct.error):
        rows = next(
            (t for t in placement.scan_pickups(overlay) if any(r.offset == record.offset for r in t)), []
        )
        _keep_readable(len(rows))
    _close_up(out, record.offset, size)
    if len(rows) == 1:
        mark = pickup_edit.EMPTIED[pickup_edit.table_kind(rows)]
        out[record.offset : record.offset + len(mark)] = mark
    return bytes(out)


def _release(out, handler, slot=None):
    """Give back what the editor made for `handler`, once no record is left that runs it."""
    at = handler - new_npc.BASE
    if machines.read(out, handler) is not None:
        if out.find(struct.pack("<I", handler)) < 0:
            machines.clear(out, handler)
        return bytes(out)
    if new_npc._block_index(handler) not in new_npc.used_blocks(out):
        return bytes(out)
    size = warp_doors.span(out, handler) or new_npc.BLOCK
    word, left, spot = struct.pack("<I", handler), [], -1
    while (spot := out.find(word, spot + 1)) >= 0:
        if not spot % 2 and not at <= spot < at + size:
            left.append(spot)
    if size != new_npc.BLOCK:
        if slot not in {out[where - placement.RECORD_SIZE + 4 + 9] for where in left}:
            warp_doors.clear(out, handler, slot)
    if props.is_prop(out, handler):
        slots = {out[where - placement.RECORD_SIZE + 4 + 9] for where in left}
        if slot not in slots:
            row = at + props.ROWS_AT + slot * props.ROW.size
            out[row : row + props.ROW.size] = bytes(props.ROW.size)
    other = warp_posts.partner(out, handler)
    left = [
        where for where in left if other is None or not 0 <= where - (other - new_npc.BASE) < new_npc.BLOCK
    ]
    if not left:
        out[at : at + size] = bytes(size)
    return bytes(out)


def with_handler(overlay, exe, handler, slot=None):
    """The overlay without the first object MAIN.EXE's tables place with `handler` (and `slot`), or None."""
    at = object_copy.find(overlay, exe, handler, slot)
    return None if at is None else placed(overlay, exe, at)
