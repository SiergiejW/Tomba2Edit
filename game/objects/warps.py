"""Where Tomba arrives in a level: the game's table of arrival points.

For each of the nine resident areas (0-8) MAIN.EXE has a list of 8-byte records: x, height and depth
as i16, and a flags word whose bits 9-10 pick the named section of the area.
f_InitializeTombaAreaEntryState and f_SnapshotCurrentWarpSpawnForSave read them. The index is byte 1
of src_CurrentArea.

The tables lie end to end, so each one ends where the next begins.
"""

import functools
import struct
from typing import NamedTuple

from game.builds import game_build
from gui.i18n import tr as _tr, label as label_text

POINTERS = 0x800A54A8  # src_PtrWarpSpawnCoordinates: one pointer per area
SECTION_BASE = 0x800A55B0  # g_AreaSectionBaseIndices: a byte per area
SECTION_NAMES = 0x800A2B84  # src_PtrSectionData: string pointers
AREAS = 9
RECORD = 8


def _at(exe, base, address, size):
    off = address - base + 0x800
    return exe[off : off + size] if 0x800 <= off <= len(exe) - size else None


def _string(exe, base, address):
    off = address - base + 0x800
    if not 0x800 <= off < len(exe):
        return ''
    end = exe.find(b'\0', off, off + 64)
    from formats.sprites.pickup_art import exe_text

    return exe_text(exe[off : end if end > 0 else off + 32]).replace('\n', ' ').strip()


def spawns(exe, area):
    """[(index, x, height, depth, flags, section name)] for resident area `area`
    (0-8); [] for any other, or an exe that keeps none."""
    if not 0 <= area < AREAS:
        return []
    base = struct.unpack_from('<I', exe, 24)[0]
    raw = _at(exe, base, POINTERS, 4 * AREAS)
    if raw is None:
        return []
    starts = struct.unpack('<%dI' % AREAS, raw)
    mine = starts[area]
    if not 0x80000000 <= mine < 0x80200000:
        return []
    later = sorted({s for s in starts if s > mine})
    # The last area has no following table that marks its end. Its records look valid well past 16
    # (arrival 0x13 is the Water Temple's deep entry).
    count = (later[0] - mine) // RECORD if later else 40
    out = []
    section_base = (_at(exe, base, SECTION_BASE + area, 1) or b'\0')[0]
    for k in range(min(count, 64)):
        rec = _at(exe, base, mine + k * RECORD, RECORD)
        if rec is None:
            break
        x, height, depth, flags = struct.unpack('<hhhH', rec)
        pointer = struct.unpack(
            '<I', _at(exe, base, SECTION_NAMES + 4 * (section_base + ((flags & 0x600) >> 9)), 4) or bytes(4)
        )[0]
        out.append((k, x, height, depth, flags, _string(exe, base, pointer) if pointer else ''))
    return out


MOVEMENT_HINT = (
    0x8007E038  # f_SpawnMovementHintActor(hint id, mode): what a door shows when Tomba stands at it
)
FIRST_PLACE_NAME = 68  # hint ids from here on are place names ('-' = none)


ENTRANCE_INDICATOR = 0x800735F4  # f_UpdateEntranceContactIndicator(door, hint id): the shared door's hint


def door_hint(exe, overlay, handler, selector, flow=None):
    """The hint id shown by a door for door `selector`, or None if none or several are possible. It
    comes from a table of halfwords in the overlay, or from a constant at the call. The text is
    the name of the room behind the door ('Cafeteria').
    """
    from game.events.event_script import Flow, indexed_load

    if flow is None:
        try:
            flow = Flow(exe, overlay, handler)
        except (ValueError, IndexError, struct.error):
            return None
    found = set()
    for at in sorted(flow.seen):
        image = flow.image(at)
        i = image.at(at) if image is not None else None
        if i is None or i.name != 'jal' or i.target not in (MOVEMENT_HINT, ENTRANCE_INDICATOR):
            continue
        reg = 4 if i.target == MOVEMENT_HINT else 5
        info = indexed_load(image, at, reg)
        if info and info['size'] == 2 and info['stride'] == 2:
            raw = flow.read(info['table'] + 2 * selector, 2) if selector is not None else None
            if raw and len(raw) == 2 and struct.unpack('<H', raw)[0] != 0xFFFF:
                found.add(struct.unpack('<H', raw)[0])
        elif info is None:
            for v in flow.after(reg, at + 4) or []:
                if v is not None and v[1] is None and v[2] is None:
                    found.add(v[0] & 0xFFFF)
    found = {h for h in found if h >= FIRST_PLACE_NAME}
    return found.pop() if len(found) == 1 else None


LINKED_DOOR = 0x800BF854  # src_Area0 door link: a tower door stores the door at which Tomba arrives


def door_link_field(exe, overlay, handler):
    """The actor field that a tower door stores into LINKED_DOOR when it is used: the reward_type of
    the destination door (A0G-A0J's entrance actors are linked in pairs inside one area). None
    for any other handler.
    """
    from game.events.event_script import Flow

    try:
        flow = Flow(exe, overlay, handler)
    except (ValueError, IndexError, struct.error):
        return None
    for at in sorted(flow.seen):
        image = flow.image(at)
        i = image.at(at) if image is not None else None
        if i is None or i.name != 'sw':
            continue
        values = flow.before(i.rs, at, 0, set())
        if not values or any(
            v is None or v[1] is None or (v[0] + i.imm) & 0xFFFFFFFF != LINKED_DOOR for v in values
        ):
            continue
        for back in range(1, 8):
            j = image.at(at - 4 * back) if at - 4 * back in image else None
            if j is not None and j.name in ('lh', 'lhu') and j.rt == i.rt:
                return j.imm & 0xFFFF
    return None


def place_name(hints, hint):
    """The printed name for hint id `hint`, or ''."""
    text = (hints or {}).get(hint, '') if hint is not None else ''
    return '' if text.strip() in ('', '-') else text


SECTIONS = {}  # (area, arrival) -> the section name of that spawn record, noted as destinations are found
DESTINATION = 0x800BF83A  # u16: high byte area, low byte arrival index


def _live_destination(image, at, store, read):
    """What `field + n | constant` stores for the actor whose fields `read(offset)`
    gives, or None if the value is not made that way."""
    constant = change = 0
    register = store.rt
    for back in range(1, 9):
        before = image.at(at - back * 4) if at - back * 4 in image else None
        if before is None:
            return None
        if before.name == 'ori' and before.rt == register:
            constant, register = constant | before.unsigned, before.rs
        elif before.name == 'addiu' and before.rt == register and before.rs == register:
            change += before.imm
        elif before.name in ('lhu', 'lh') and before.rt == register and 0 < before.imm < 0x100:
            return ((read(before.imm) + change) | constant) & 0xFFFF
    return None


def _field_destinations(flow, image, at, store):
    """The values a destination store can write when it is `field | constant`, with the
    field one the (slot-filtered) flow fills with constants; [] if it is not that."""
    constant = None
    field = None
    for back in range(1, 9):
        before = image.at(at - back * 4) if at - back * 4 in image else None
        if before is None:
            break
        if constant is None and before.name == 'ori' and before.rt == store.rt:
            constant = before.unsigned
            source = before.rs
        elif constant is not None and before.name in ('lhu', 'lh', 'lbu') and before.rt == source:
            field = before.imm
            break
    if constant is None or field is None:
        return []
    found = set()
    for place in flow.seen:
        im = flow.image(place)
        i = im.at(place) if im is not None else None
        if i is None or i.name not in ('sh', 'sb') or i.imm != field:
            continue
        values = flow.before(i.rt, place, 0, set()) if i.rt else [(0, None, None)]
        for v in values or []:
            if v is not None and v[1] is None and v[2] is None:
                found.add((v[0] | constant) & 0xFFFF)
    return sorted(found)


@functools.lru_cache(2)
def _bin_names(folder):
    import json
    from pathlib import Path

    return json.loads((Path(folder) / 'us-retail.json').read_text(encoding='utf-8'))['bins']


def area_name(number):
    """The printed name of area `number`, or ''."""
    from game import labels

    names = _bin_names(labels.labels_dir())
    tag = 'A0' + '0123456789ABCDEFGHIJKL'[number] + '.BIN' if 0 <= number < 22 else ''
    return names.get(tag, '')


# Actor fields a boundary test reads: Tomba's position, and the collision plane he is on.
_AXES = {0x2E: 'x', 0x32: 'height', 0x36: 'depth'}
_PLANE = 0x2A
ARRIVED = 0x800BF871  # u8: the number of Tomba's arrival, which identifies the section of an area
INDOORS = 0x800BF816  # u8: nonzero in a room
ROOM = 0x800BF817  # u8: src_Interior, the room (outside, the last one)
LEAVING = 0x800BF839  # u8: a transition is under way; a passage only opens while it is 0
EDGE = 64
ROOM_ENTRY = 0x800  # arrival flag: inside the room in bits 12..15
_EXITS = {}


class Exit(NamedTuple):
    """A way out that is a region of the map: `bounds` {axis: [lowest, highest]}
    (None: open), `tests` the conditions in words, `pin` {axis: value} where the
    routine stands Tomba as he leaves, `came` the arrivals it is watched after,
    `indoors` whether that is in a room (None: not said) and `room` which."""

    area: int
    arrival: int
    bounds: dict
    plane: int
    tests: list
    pin: dict
    came: tuple
    indoors: bool = None
    room: int = None


def _functions(exe, overlay):
    """[(start, end)] of the overlay's routines, by call targets and stack frames."""
    from game.events.event_script import BASE

    end = BASE + len(overlay)
    starts = set()

    def after_return(target):
        """Data reads as calls too, and one of those must not cut a routine in two."""
        at = target - BASE - 4
        while at >= 4 and not any(overlay[at : at + 4]) and overlay[at - 4 : at] != b'\x08\x00\xe0\x03':
            at -= 4
        return at >= 4 and overlay[at - 4 : at] == b'\x08\x00\xe0\x03'  # jr ra, then its delay slot

    for data in (overlay, exe[0x800:]):
        for at in range(0, len(data) - 3, 4):
            word = struct.unpack_from('<I', data, at)[0]
            if word >> 26 == 3:
                target = 0x80000000 | (word & 0x3FFFFFF) << 2
                if BASE <= target < end and target not in starts and after_return(target):
                    starts.add(target)
    for at in range(0, len(overlay) - 3, 4):
        word = struct.unpack_from('<I', overlay, at)[0]
        if word >> 16 == 0x27BD and word & 0x8000:  # addiu sp, sp, -n
            starts.add(BASE + at)
    ordered = sorted(starts)
    return list(zip(ordered, ordered[1:] + [end]))


def _may_leave(overlay, start, end):
    """A cheap look: does this routine read a position and touch the game's state?"""
    from game.events.event_script import BASE

    position = state = False
    for at in range(start - BASE, min(end - BASE, len(overlay) - 3), 4):
        word = struct.unpack_from('<I', overlay, at)[0]
        position = position or (word >> 26 in (0x21, 0x25) and word & 0xFFFF in _AXES)
        state = state or word & 0xFC00FFFF == 0x3C00800C  # lui reg, 0x800C
    return position and state


def _reads(value, address):
    """Whether a decoded value reads the global at `address`."""
    if not isinstance(value, tuple):
        return False
    return value[:2] == ('g', address) or any(_reads(part, address) for part in value)


def _came(conds, low=0, high=255):
    """The arrivals `conds` let through, as (first, last)."""
    for left, op, right in conds:
        if left[:2] != ('g', ARRIVED) or right[0] != 'c':
            continue
        if op in ('<', '<='):
            high = min(high, right[1] - (op == '<'))
        elif op in ('>', '>='):
            low = max(low, right[1] + (op == '>'))
        elif op == '==':
            low = high = right[1]
    return low, high


def _callers(overlay, functions, decode, start):
    """The conditions of every path that calls the routine at `start`."""
    from game.events.event_script import BASE

    call = struct.pack('<I', 0x0C000000 | (start & 0xFFFFFFF) >> 2)
    out = []
    at = overlay.find(call)
    while at >= 0:
        for first, end in functions if not at % 4 else ():
            if first <= BASE + at < end:
                out += [
                    path['conds']
                    for path in decode(first)
                    if any(e[0] == 'call' and e[2] == start for e in path['effects'])
                ]
        at = overlay.find(call, at + 1)
    return out


def _tomba_field(value):
    """(offset, n) for `field + n` of the actor a routine is handed, else (None, 0)."""
    if value[0] == 'f' and value[1] == ('arg',):
        return value[2], 0
    if value[0] == 'op' and value[1] in ('+', '-') and value[3][0] == 'c' and value[2][:2] == ('f', ('arg',)):
        n = value[3][1] - 0x100000000 if value[3][1] >= 0x80000000 else value[3][1]
        return value[2][2], n if value[1] == '+' else -n
    return None, 0


def boundary_exits(exe, overlay, area):
    """[Exit] - the exits of resident area `area` that are a region of the map and not a door: a
    routine writes the destination after comparing Tomba's position. An exit to the same area
    leads to another section of it.
    """
    key = (area, overlay)
    if key in _EXITS:
        return _EXITS[key]
    from game.native_code import native_decode
    from game.events.event_preview import _plain_call
    from game.events.event_script import _global, _symbol

    found = {}
    functions = _functions(exe, overlay)

    def decode(start):
        try:
            return native_decode.structured(exe, overlay, start, _plain_call, _symbol, _global)
        except (ValueError, IndexError, KeyError, TypeError, RecursionError):
            return []

    for start, end in functions:
        if not _may_leave(overlay, start, end):
            continue
        outer = None
        for path in decode(start):
            values = [e[3] for e in path['effects'] if e[0] == 'global' and e[1] == DESTINATION]
            if not values or values[-1][0] != 'c':
                continue
            packed = values[-1][1] & 0xFFFF
            target, arrival = packed >> 8, packed & 0xFF
            if target >= 22 or not area_name(target):
                continue
            if outer is None:
                outer = _callers(overlay, functions, decode, start)
            # Without the test, here or before every call, this is no passage.
            if target == area and not all(
                any(_reads(left, LEAVING) for left, _op, _right in conds + path['conds'])
                for conds in outer or [[]]
            ):
                continue
            # A position the caller tests right before the call.
            around = [conds[-1] for conds in outer if conds and _tomba_field(conds[-1][0])[0] in _AXES][:1]
            if target < AREAS and arrival >= len(spawns(exe, target)):
                continue
            bounds = {axis: [None, None] for axis in _AXES.values()}
            plane = None
            limited = moved = False
            tests = []
            for left, op, right in around + path['conds']:
                tests.append(f'{native_decode.text(left, _global)} {op} {native_decode.text(right, _global)}')
                offset, change = _tomba_field(left)
                if offset is None or right[0] != 'c':
                    continue
                value = (right[1] - 0x100000000 if right[1] >= 0x80000000 else right[1]) - change
                if offset == _PLANE and op == '==':
                    plane = value
                if offset not in _AXES:
                    continue
                low_high = bounds[_AXES[offset]]
                if op in ('>', '>='):
                    low, high = value + (op == '>'), None
                elif op in ('<', '<='):
                    low, high = None, value - (op == '<')
                else:
                    continue
                low = max((v for v in (low, low_high[0]) if v is not None), default=None)
                high = min((v for v in (high, low_high[1]) if v is not None), default=None)
                if low is not None and high is not None and low > high:
                    moved = True  # a later test of a position the routine has since moved
                    continue
                low_high[0], low_high[1] = low, high
                limited = True
            if not limited:
                continue
            pin = {
                _AXES[e[2]]: e[3][1] - 0x100000000 if e[3][1] >= 0x80000000 else e[3][1]
                for e in path['effects']
                if e[0] == 'field' and e[1] == ('arg',) and e[2] in _AXES and e[3][0] == 'c'
            }
            # He is stood at the region's edge; anywhere else is a different test's doing.
            pin = {
                axis: value
                for axis, value in pin.items()
                if (bounds[axis][0] is None or value >= bounds[axis][0] - EDGE)
                and (bounds[axis][1] is None or value <= bounds[axis][1] + EDGE)
            }
            indoors = next(
                (
                    op in ('!=', '>')
                    for left, op, right in path['conds']
                    if left[:2] == ('g', INDOORS) and right == ('c', 0)
                ),
                None,
            )
            room = (
                next(
                    (
                        right[1]
                        for left, op, right in path['conds']
                        if left[:2] == ('g', ROOM) and op == '==' and right[0] == 'c'
                    ),
                    None,
                )
                if indoors
                else None
            )
            spans = [_came(conds) for conds in outer] or [(0, 255)]
            way = Exit(
                target,
                arrival,
                bounds,
                plane,
                tests,
                pin,
                _came(path['conds'], min(s[0] for s in spans), max(s[1] for s in spans)),
                indoors,
                room,
            )
            same = (target, arrival, plane, way.came)
            # Paths to one exit: first the one with its room, then the one that sets Tomba's
            # position.
            rank = moved, room is None, -len(pin)
            if same not in found or found[same][0] > rank:
                found[same] = rank, way
    _EXITS[key] = [way for _rank, way in found.values()]
    return _EXITS[key]


# The Water Temple is four maps, and the game shows the one of the arrival Tomba
# came in by (FUN_A08__80114c20: below 9, 16, 21, or any later one); each has its
# own placement table, in this order. The maps' files are 34, 38, 36 and 40.
TEMPLE = 8
TEMPLE_ARRIVALS = (9, 16, 21)
TEMPLE_MAPS = (0, 2, 1, 3)  # section -> which TRAIL part, in file order


def temple_part(arrival):
    """The Water Temple map (TRAIL part) of an arrival."""
    return TEMPLE_MAPS[sum(arrival >= first for first in TEMPLE_ARRIVALS)]


def placement_table(area, arrival):
    """Which of the overlay's placement tables the game places after `arrival`
    (FUN_80072a78), or None for none."""
    if area == 1:
        return int(arrival >= 15)
    if area == 5:
        return int(1 <= arrival <= 3)
    if area == 6:
        return 0 if arrival < 6 else 1 if arrival >= 9 else None
    if area == TEMPLE:
        return sum(arrival >= first for first in TEMPLE_ARRIVALS)
    return 0


def came_rows(exe, area, came):
    """The arrival records of `area` that a passage watched after `came` belongs to."""
    return [r for r in spawns(exe, area) if came[0] <= r[0] <= came[1]]


def room_of(flags):
    """The room with an arrival record, or None outside."""
    return flags >> 12 if flags & ROOM_ENTRY else None


def listed_exits(exe, overlay, area):
    """[(destination, (x, height, depth))] of the doors to other areas that are
    in a spawner's own list, wherever the game has it: one that belongs to a section Tomba
    has to arrive at is never placed on a plain load of the area."""
    from game.events.event_script import BASE

    out = {}
    words = struct.unpack_from(f'<{len(overlay) // 4}I', overlay)
    end = BASE + len(overlay)
    # {kind family, group, kind, slot, position, two spare, handler}, up to a family of 0xFF
    record = struct.Struct('<4B3hBBI')
    for k, handler in enumerate(words):
        at = 4 * k - 12
        if at < 0 or handler & 3 or not BASE <= handler < end:
            continue
        first = record.unpack_from(overlay, at)
        if first[0] & 0x7F > 3 or first[1] > 8 or not any(first[4:7]):
            continue
        for nxt in range(at + 16, min(at + 16 * 65, len(overlay) - 16), 16):
            if overlay[nxt] == 0xFF:
                break
            row = record.unpack_from(overlay, nxt)
            if row[0] & 0x7F > 3 or row[1] > 8 or row[-1] & 3 or not 0x80010000 <= row[-1] < end:
                break
        if overlay[nxt] != 0xFF:
            continue
        for destination in destinations(exe, overlay, handler, area=area, slot=first[3]):
            if destination[0] == 'area' and destination[1] != area and destination[2] >= 0:
                out.setdefault(destination[:3], (destination, first[4:7]))
    return list(out.values())


def exit_point(exe, area, way):
    """((x, height, depth), room or None), a point just inside an exit's region:
    the nearest arrival record of its section (on the exit's plane, if it names
    one), moved in, and at the spot the routine itself names when it does."""
    bounds, plane, pin = way.bounds, way.plane, way.pin

    def inside(point):
        out = []
        for value, axis in zip(point, ('x', 'height', 'depth')):
            low, high = bounds[axis]
            if low is not None:
                value = max(value, low)
            if high is not None:
                value = min(value, high)
            out.append(pin.get(axis, value) if axis != 'height' else value)
        return tuple(out)

    rows = came_rows(exe, area, way.came) or spawns(exe, area)
    if way.indoors:
        rows = [r for r in rows if room_of(r[4]) is not None and way.room in (None, room_of(r[4]))]
    else:  # a section that is one room, otherwise the objects outside
        rows = [r for r in rows if room_of(r[4]) is None] or rows
    on_plane = [r for r in rows if r[4] & 0x7F == plane]  # bits 7-8: which way he walks in
    if way.area == area and not on_plane and not pin and bounds['x'] == bounds['depth'] == [None, None]:
        # Only a height is checked, so it is a drop, and its position is above the arrival point.
        landing = spawns(exe, area)[way.arrival]
        rows = [min(rows, key=lambda r: (r[1] - landing[1]) ** 2 + (r[3] - landing[3]) ** 2)]
    rows = on_plane or rows
    if not rows:
        return None
    best = min(rows, key=lambda r: sum((a - b) ** 2 for a, b in zip(r[1:4], inside(r[1:4]))))
    return inside(best[1:4]), room_of(best[4])


_DESTINATIONS = {}

ROOM_ENTRANCES = (
    0x800732C0,
    0x80073328,
)  # the shared helper that takes Tomba into a room, and its other form
PASSAGE = 0x80073260  # f_PrepareInteriorTransition: the start those share
A02_DOORS, A06_DOORS, A07_DOORS, TEMPLE_DOORS = 0x8011718C, 0x8011FE54, 0x8011A398, 0x8011F16C
A06_JUMPS = (0x801200A8, 0x801202A8)
_BUILD = game_build.Addresses(
    globals(),
    main=(
        'POINTERS',
        'SECTION_BASE',
        'SECTION_NAMES',
        'MOVEMENT_HINT',
        'ENTRANCE_INDICATOR',
        'LINKED_DOOR',
        'DESTINATION',
        'ARRIVED',
        'INDOORS',
        'ROOM',
        'LEAVING',
        'ROOM_ENTRANCES',
        'PASSAGE',
    ),
    overlay={
        'A02_DOORS': 'A02',
        'A06_DOORS': 'A06',
        'A06_JUMPS': 'A06',
        'A07_DOORS': 'A07',
        'TEMPLE_DOORS': 'A08',
    },
)


def destinations(
    exe, overlay, handler, interior=None, area=None, scene=None, slot=None, hints=None, read=None
):
    """_destinations, kept: a level's scene is built more than once from the same files.
    `read(offset)` is a halfword of the live actor, for one that keeps its destination in a field."""
    key = (overlay, handler, interior, area, scene, slot, bool(hints), len(exe), read is not None)
    # The fields that affected the last result are part of the cache key.
    fields = _DESTINATIONS.get(key, ())
    kept = (key, tuple(read(offset) for offset in fields)) if read else (key, ())
    if key not in _DESTINATIONS or kept not in _DESTINATIONS:
        if len(_DESTINATIONS) > 4096:
            _DESTINATIONS.clear()
        used = {}
        found = _destinations(
            exe,
            overlay,
            handler,
            interior,
            area,
            scene,
            slot,
            hints,
            read and (lambda offset: used.setdefault(offset, read(offset))),
        )
        _DESTINATIONS[key] = tuple(used)
        kept = key, tuple(used.values())
        _DESTINATIONS[kept] = found
    return list(_DESTINATIONS[kept])


def _destinations(exe, overlay, handler, interior, area, scene, slot, hints, read=None):
    """Native destinations on reachable paths; conditions remain alternatives.

    Follow the same bounded control flow as the event inspector. Only literal
    writes to the destination word are accepted, never nearby arrival points.
    """
    # Resident pickup/message/render routines are not entrance controllers.
    # In particular the chest handler can reach unrelated area callbacks.
    if handler < game_build.current().overlay_base and handler not in ROOM_ENTRANCES:
        return []
    from game.events.event_script import Flow

    state = {}

    def room_destination(number):
        if scene is not None:
            return ('area', area, -1, area_name(area))
        # The name the game prints at the door (System hint table), not the door's own number.
        name = ''
        if hints:
            # The slot's own routine first. If the controller's hint call is outside it, the whole
            # controller is read.
            hint = door_hint(exe, overlay, handler, interior, state.get('flow'))
            name = place_name(hints, hint if hint is not None else door_hint(exe, overlay, handler, interior))
        return ('interior', number, 0, name)

    # A08 has fourteen selectors in one handler. Its custom state machines
    # use 0..9 as rooms; 10 is the mine, 11 the pig-nose mechanism,
    # 12 Golden Tower, and 13 the raft to Fishermen's Town.
    if area == 8 and handler == TEMPLE_DOORS:
        if interior is None:
            return []
        selector = 2 if interior == 102 else interior
        if 0 <= selector <= 9:
            return [room_destination(selector)]
        packed = {10: (1, 30), 12: (19, 0), 13: (0, 10)}.get(selector)
        return [('area', packed[0], packed[1], area_name(packed[0]))] if packed else []
    # A07's door actors (FUN_A07__8011a398) have no shared-helper call: the
    # state routine at 0x801199C0 stores actor +3 (the slot) into src_Interior
    # (0x800BF817) and sets src_InteriorTransition. Only slot 4 (0x80119DA0)
    # writes an area change; slots 5 and 12 run their own routines.
    if handler == A07_DOORS and area == 7 and interior is not None:
        if interior in (1, 2, 3, 6, 7, 8, 9, 10, 11):
            return [room_destination(interior)]

    class EntranceFlow(Flow):
        def _table(self, image, at, reg):
            targets = super()._table(image, at, reg)
            # A jump table indexed by the actor's slot (actor +3, perhaps less a
            # constant) is one door's own routine, not every door's.
            if slot is not None and targets:
                lines = [image.at(at - n * 4) for n in range(1, 24) if at - n * 4 in image]
                k = next((n for n, i in enumerate(lines) if i.name == 'lbu' and i.imm == 3), None)
                if k is not None:
                    shift = next(
                        (
                            i.imm
                            for i in reversed(lines[:k])
                            if i.name == 'addiu' and i.rs == lines[k].rt and i.imm < 0
                        ),
                        0,
                    )
                    index = slot + shift
                    return targets[index : index + 1] if 0 <= index < len(targets) else []
            # A06 dispatches all doors through this handler. Following every
            # selector mixes mine/tower warps with unrelated interior doors.
            if area == 6 and handler == A06_DOORS and interior is not None and at in A06_JUMPS:
                return targets[interior : interior + 1] if 0 <= interior < len(targets) else []
            return targets

    flow = EntranceFlow(exe, overlay, handler)
    state['flow'] = flow
    out = set()
    # Coal Mining Town's door controller uses a door selector, NOT the
    # destination interior. FUN_A02__8011718c initializes interior_only;
    # FUN_A02__80116c14 checks it and writes that room to src_Interior.
    # Selector 13 has a separate hint-only path and is not confirmed here.
    if area == 2 and handler == A02_DOORS and interior is not None:
        rooms = {0: 0, 1: 1, 2: 2, 3: 4, 4: 4, 5: 4, 6: 4, 7: 6, 8: 6, 9: 5, 10: 5, 11: 3, 12: 7}
        if interior in rooms:
            out.add(room_destination(rooms[interior]))
    enters_room = starts_passage = False
    pending, sections = [], []
    for at in flow.preds:
        image = flow.image(at)
        if image is None:
            continue
        ins = image.at(at)
        if ins.name == 'sh':
            addresses = flow.before(ins.rs, at, 0, set())
            if not addresses or any(
                v is None or (v[0] + ins.imm) & 0xFFFFFFFF != DESTINATION for v in addresses
            ):
                continue
            values = flow.before(ins.rt, at, 0, set())
            if not values or any(v is None for v in values):
                # `lhu rX, F(actor); ori rt, rX, C; sh rt, destination`: the arrival is a
                # field the slot's own init routine stored (constants), or'd with C.
                values = [(v,) for v in _field_destinations(flow, image, at, ins)]
                if not values and read is not None:
                    live = _live_destination(image, at, ins, read)
                    values = [(live,)] if live is not None else []
                if not values:
                    pending.append((at, None))  # unknown, but a constant just before it is only the default
                    continue
            for value in values:
                packed = value[0] & 0xFFFF
                target_area, arrival = packed >> 8, packed & 255
                from game import labels
                import json
                from pathlib import Path

                names = json.loads(
                    (Path(labels.labels_dir()) / 'us-retail.json').read_text(encoding='utf-8')
                )['bins']
                tag = 'A0' + '0123456789ABCDEFGHIJKL'[target_area] + '.BIN' if target_area < 22 else ''
                if tag not in names:
                    pending.append((at, None))
                    continue
                if target_area < AREAS and arrival >= len(spawns(exe, target_area)):
                    continue
                rows = spawns(exe, target_area) if target_area < AREAS else []
                section = rows[arrival][5] if arrival < len(rows) else ''
                if section:
                    SECTIONS[(target_area, arrival)] = section
                pending.append((at, ('area', target_area, arrival, names[tag])))
        elif ins.name == 'sb' and interior is not None:
            # src_Interior (0x800BF817) is written, so this routine enters a room: the slot's own,
            # because the door controllers store actor +3 there.
            addresses = {
                None if v is None else (v[0] + ins.imm) & 0xFFFFFFFF
                for v in flow.before(ins.rs, at, 0, set()) or [None]
            }
            if addresses == {ROOM}:
                enters_room = True
            elif addresses == {ARRIVED}:
                values = flow.before(ins.rt, at, 0, set())
                if values and all(v is not None and v[1] is None and v[2] is None for v in values):
                    sections += [(at, v[0] & 0xFF) for v in values]
        elif ins.name == 'jal' and interior is not None:
            # Verified shared entry helper.
            if ins.target in ROOM_ENTRANCES:
                out.add(room_destination(interior))
            starts_passage = starts_passage or ins.target == PASSAGE != 0
    # A stored value that is overwritten in the next instructions (a default before the real value)
    # is not a destination.
    out.update(
        d for at, d in pending if d is not None and not any(0 < later - at <= 0x20 for later, _ in pending)
    )
    if enters_room and not (area == 2 and handler == A02_DOORS):
        out.add(room_destination(interior))
        if scene is None:
            # Outside, a same-area arrival is the way back out of that room, not a destination.
            out = {d for d in out if not (d[0] == 'area' and d[1] == area)}
    if starts_passage and not out and len({number for _at, number in sections}) == 2:
        # Donglin's Treasure House: he walks through the wall into another section and back out of it,
        # without a room or a new arrival. The first section it names is the one behind the door.
        number = min(sections)[1]
        rows = spawns(exe, area)
        hint = door_hint(exe, overlay, handler, interior, flow)
        name = place_name(hints, hint) or (rows[number][5] if number < len(rows) else '')
        out.add(('through', area, number, name))
    return sorted(out)


def destination_label(destination):
    kind, number, arrival, name = destination
    name = label_text(name) if name else name
    if kind == 'post':
        return _tr('warp: post {0}').format(arrival)
    if kind == 'door':
        return _tr('warp: through to door {0}').format(arrival) + (f' ({name})' if name else '')
    if kind in ('part', 'through', 'level'):
        return _tr('warp: {0}').format(name)
    if kind == 'interior':
        return _tr('warp: room {0}').format(number) + (f' ({name})' if name else '')
    section = SECTIONS.get((number, arrival))
    return (
        _tr('warp: area {0}, {1}').format(number, name)
        + (f' - {section}' if section and section not in name else '')
        + (_tr(' (arrival {0})').format(arrival) if arrival > 0 and section else '')
        + (_tr(' (main area)') if arrival == -1 else '')
    )


def destination_chunk(area, source_chunk, available):
    """Preserve the loaded scene's purified version where a counterpart exists."""
    base = area + 4
    purified = base + 22
    if 0x1B <= source_chunk <= 0x22 and 1 <= area <= 8 and purified in available:
        return purified
    return base if base in available else None
