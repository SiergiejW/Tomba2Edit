"""Copies an object the area already has: an enemy, a prop, a villager.

The copy goes in the same list as the original:

    placement table   20-byte records that MAIN.EXE points at (placement.py). A longer
                      table moves to free memory and the pointer follows
    scene list        16-byte records in the overlay, used by NPCs (new_npc.py)

It keeps the whole record except the position, so it behaves like the original and shares its save
flags.
"""

import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import pickup_edit, placement
from game.builds.build_layouts import NATIVE_OBJECTS, SPARE_OBJECTS
from gui.i18n import tr as _tr

CAPACITY = 128  # records a moved placement table holds at most


def capacity(number):
    """Records the table `number` in _references() may hold once moved."""
    spare = SPARE_OBJECTS.get(game_build.current().name)
    return CAPACITY if spare is None else min(CAPACITY, NATIVE_OBJECTS[number] + spare)


def slot_bytes(number):
    """The window space of that table once moved."""
    return (capacity(number) + 1) * placement.RECORD_SIZE


def table_number(exe, site):
    """Which of _references() the MAIN.EXE word at `site` names a table for."""
    return _sites(exe).index(site)


# The walker (0x80072A78) reads the array only where an area has one table;
# sections of areas 1, 5, 6, 8 and 21 are lui/addiu immediates in its code.
WALKER, WALKER_SIZE = 0x80072A78, 0x1E8
_BUILD = game_build.Addresses(globals(), main=("WALKER",))


def _sites(exe):
    """[address of the word, or of the `lui` of the pair, ...] _references() found."""
    return [site for site, _address, _write in _named_tables(exe)]


def _references(exe):
    """[(address, writer), ...] for every place MAIN.EXE names a placement
    table; writer(exe, new_address) repoints it."""
    return [(address, write) for _site, address, write in _named_tables(exe)]


def _named_tables(exe):
    if not WALKER or not placement.AREA_TABLES:
        raise placement.PlacementError(_tr("The game's pointer to this object's table was not found."))
    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]

    def where(address):
        return address - base + placement.EXE_TEXT

    def word(address):
        return struct.unpack_from("<I", exe, where(address))[0]

    refs = []
    for area in range(placement.AREA_COUNT):
        at = placement.AREA_TABLES + area * 4
        refs.append((at, word(at), lambda out, new, at=at: struct.pack_into("<I", out, where(at), new)))
    upper = None
    for at in range(WALKER, WALKER + WALKER_SIZE, 4):
        ins = word(at)
        if ins >> 16 == 0x3C02:  # lui v0
            upper = at
        elif ins >> 16 == 0x2442 and upper:  # addiu v0,v0
            low = (ins & 0xFFFF) - (0x10000 if ins & 0x8000 else 0)
            address = ((word(upper) & 0xFFFF) << 16) + low

            def write(out, new, hi=upper, lo=at):
                struct.pack_into("<H", out, where(hi), (new + 0x8000) >> 16)
                struct.pack_into("<H", out, where(lo), new & 0xFFFF)

            refs.append((upper, address, write))
            upper = None
    return refs


def find(overlay, exe, handler, slot=None):
    """Overlay offset of the first object MAIN.EXE's tables place with `handler` (and `slot`), or None."""
    for address, _write in _references(exe):
        at = address - placement.OVERLAY_BASE
        while at >= 0 and (record := placement._record(overlay, at)) is not None:
            if record.handler == handler and slot in (None, record.slot):
                return at
            at += placement.RECORD_SIZE
    return None


def moved_slots(exe):
    """[(start, end), ...] overlay offsets the moved tables hold in the window."""
    out = set()
    for number, (address, _write) in enumerate(_references(exe)):
        at = address - placement.OVERLAY_BASE
        if pickup_edit.TABLES_OFFSET <= at < pickup_edit.WINDOW_LIMIT:
            out.add((at, at + slot_bytes(number)))
    return sorted(out)


def free_from(exe, overlay):
    """Overlay offset behind the last table any level has in the free memory."""
    from formats.level_collision import town_collision
    from game.levels import new_levels
    from game.objects import pickup_tables

    # A bare level's sentinel is in its header, outside the table window.
    pickups = [
        a - placement.OVERLAY_BASE + pickup_edit.TABLE_CAPACITY
        for a in pickup_edit._exe_table(exe)[1]
        if a and a != new_levels.EMPTY
    ]
    ends = [
        pickup_edit.TABLES_OFFSET,
        (town_collision.window(overlay) or (0, 0))[1],
        *(end for _start, end in moved_slots(exe)),
        *(end for _start, end in pickup_tables.spans(overlay)),
    ]
    return max(ends + [e for e in pickups if e > pickup_edit.TABLES_OFFSET]) + 15 & ~15


def _free_slot(exe, size, overlay=b""):
    from game.objects import guests, pickup_tables
    from formats.level_collision import town_collision

    pickups = pickup_edit._exe_table(exe)[1]
    taken = [
        (a - placement.OVERLAY_BASE, a - placement.OVERLAY_BASE + pickup_edit.TABLE_CAPACITY)
        for a in pickups
        if a
    ]
    taken += [
        (pickup_edit.CUSTOM_OFFSET, pickup_edit.TABLES_OFFSET),
        town_collision.window(overlay) or (0, 0),
    ] + moved_slots(exe)

    def slot(hosted):
        at = pickup_edit.TABLES_OFFSET
        while over := [end for start, end in taken + hosted if at < end and at + size > start]:
            at = (max(over) + 0xF) & ~0xF
        return None if at + size > pickup_edit.tables_limit(exe) else at

    taken += pickup_tables.spans(overlay)
    at = slot(guests.spans(overlay))
    if at is None:
        raise placement.PlacementError(guests.no_room(overlay, lambda left: slot(left) is not None))
    return at


def _rows(overlay, start):
    out = []
    while (
        start >= 0
        and (record := placement._record(overlay, start + len(out) * placement.RECORD_SIZE)) is not None
    ):
        out.append(record)
    return out


def section_table(overlay, exe, source, position):
    """Overlay offset of the object table in force at `position`, for the area whose tables hold `source`.
    An area has one per section and loads only that, so the game's nearest own object tells which."""
    from game.levels import new_levels

    for area in range(placement.AREA_COUNT):
        starts = [address - placement.OVERLAY_BASE for address, _sites in new_levels.object_tables(exe, area)]
        tables = [(start, _rows(overlay, start)) for start in dict.fromkeys(starts)]
        if len(tables) < 2 or not any(
            start <= source < start + max(len(rows), 1) * placement.RECORD_SIZE for start, rows in tables
        ):
            continue
        near = [
            (sum((a - b) ** 2 for a, b in zip(row.position, position)), start != source, start)
            for start, rows in tables
            for row in rows
        ]
        return min(near)[2] if near else None
    return None


def copy_placement(overlay, exe, source, position, slot=None, handler=None, record=None):
    """(overlay, MAIN.EXE) with a copy of the placement record at overlay
    offset `source` standing at `position`, in the table its section of the area uses. `slot` and
    `handler` replace the original's. With `record` (bytes) that one is added
    instead; `source` may then be a table's start, and the table empty."""
    if not pickup_edit.window_supported():
        raise placement.PlacementError(
            _tr(
                "Adding objects is not supported in this version of the game, because its free "
                "RAM is not known."
            )
        )
    size = placement.RECORD_SIZE
    table = section_table(overlay, exe, source, position)
    if table is not None:
        record, source = record or overlay[source : source + size], table
    references = _references(exe)
    for number, (address, _write) in enumerate(references):
        start = address - placement.OVERLAY_BASE
        if 0 <= start <= source and not (source - start) % size:
            count = _length(overlay, start)
            if source < start + max(count, record is not None) * size:
                break
    else:
        raise placement.PlacementError(_tr("The game's pointer to this object's table was not found."))
    record = bytearray(record or overlay[source : source + size])
    struct.pack_into("<3h", record, placement.POSITION_AT, *(int(round(v)) for v in position))
    if slot is not None:
        record[9] = slot
    if handler is not None:
        struct.pack_into("<I", record, size - 4, handler)
    return _add(overlay, exe, number, bytes(record))


def _length(overlay, start):
    count, size = 0, placement.RECORD_SIZE
    while placement._record(overlay, start + count * size) is not None:
        count += 1
    return count if count and overlay[start + count * size] == placement.END else 0


def _add(overlay, exe, number, record):
    """(overlay, MAIN.EXE) with `record` at the end of the table `number` in _references(). A level
    without a table gets one."""
    out, exe, size = bytearray(overlay), bytearray(exe), placement.RECORD_SIZE
    references = _references(exe)
    address, own = references[number]
    start = address - placement.OVERLAY_BASE
    count = _length(overlay, start) if address else 0
    if count >= capacity(number):
        raise placement.PlacementError(
            _tr('The placement table is full ({0} objects).').format(capacity(number))
        )
    size_here = slot_bytes(number)
    payload = (bytes(overlay[start : start + count * size]) if count else b"") + record + bytes([placement.END])
    if start >= pickup_edit.TABLES_OFFSET:  # already moved: grows in place
        target = start
    else:
        target = _free_slot(exe, size_here, overlay)
        for original, write in references if address else [(address, own)]:
            if original == address:
                write(exe, placement.OVERLAY_BASE + target)
    if len(out) < target + size_here:
        out.extend(bytes(target + size_here - len(out)))
    out[target : target + size_here] = payload.ljust(size_here, b"\0")
    return bytes(out), bytes(exe)


def add_everywhere(overlay, exe, area, record):
    """(overlay, MAIN.EXE) with `record` in every object table of the area."""
    from game.levels import new_levels

    done = set()
    for n, (_address, sites) in enumerate(new_levels.object_tables(exe, area)):
        address = new_levels.object_tables(exe, area)[n][0]  # an earlier one may have moved it
        if address not in done:
            overlay, exe = _add(overlay, exe, table_number(exe, sites[0]), record)
            done.add(new_levels.object_tables(exe, area)[n][0])
    return overlay, exe


def moved_records(overlay, before, after, area):
    """{old overlay offset: new one} of the area's object records whose table moved between two MAIN.EXE."""
    from game.levels import new_levels

    out = {}
    for (old, _sites), (new, _same) in zip(
        new_levels.object_tables(before, area), new_levels.object_tables(after, area)
    ):
        if old and new != old:
            start, target = old - placement.OVERLAY_BASE, new - placement.OVERLAY_BASE
            for at in range(0, _length(overlay, start) * placement.RECORD_SIZE, placement.RECORD_SIZE):
                out[start + at] = target + at
    return out


def copy_scene_record(overlay, table_at, source, position):
    """The overlay with a copy of the scene record at offset `source` standing
    at `position`, appended to the area's own list (scene 0)."""
    return add_scene_record(overlay, table_at, overlay[source : source + new_npc.RECORD], position)


def add_scene_record(overlay, table_at, record, position):
    """The overlay with the 16-byte scene `record` standing at `position` in the area's own list."""
    record = bytearray(record)
    struct.pack_into("<3h", record, 4, *(int(round(v)) for v in position))
    out = new_npc._editable_overlay(overlay)
    new_npc.append_record(out, table_at, 0, bytes(record))
    return bytes(out)
