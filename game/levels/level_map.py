"""Which level leads to which, read from the programs of all levels.

Doors and warps are placed objects, exits at the edge of a level compare Tomba's position, some doors
stand in the lists of rooms, and bosses, minigames and cutscenes move Tomba from their own code.
"""

import struct
from typing import NamedTuple

from game.levels import project_check
from game.objects import warp_doors, warp_posts, warps
from game.objects.warps import DESTINATION

# The five pig doors, which the game opens from a table: {boss: (level, where Tomba returns)}.
PIG_DOORS = {10: (6, 7), 11: (8, 12), 12: (1, 5), 13: (4, 4), 14: (0, 11)}

OBJECT, EDGE, LISTED, CODE, MADE = "object", "edge", "listed", "code", "made"


class Way(NamedTuple):
    """A way out of the level `chunk` to the level `to`. `place` is what show_problem() opens, or None."""

    chunk: int
    to: int
    arrival: int  # -1 when the code names only the area
    kind: str
    place: tuple


def coded(overlay):
    """{(area, arrival)} the program writes as a fixed number to where Tomba goes next."""
    if not DESTINATION:
        return set()
    out, held, high = set(), {}, {}
    for n in range(len(overlay) // 4):
        word = struct.unpack_from("<I", overlay, 4 * n)[0]
        op, rs, rt, imm = word >> 26, word >> 21 & 31, word >> 16 & 31, word & 0xFFFF
        if op == 0x0F:  # lui
            high[rt] = imm << 16, n
            held.pop(rt, None)
        elif op in (0x09, 0x0D) and rs == 0:  # li
            held[rt] = imm, n
        elif op == 0x29 and rs in high and rt in held:  # sh
            address = high[rs][0] + (imm - 0x10000 if imm & 0x8000 else imm)
            if address & 0xFFFFFFFF == DESTINATION and n - held[rt][1] < 24:
                out.add((held[rt][0] >> 8, held[rt][0] & 0xFF))
        elif op in (0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E) or 0x20 <= op <= 0x26:
            held.pop(rt, None)
            high.pop(rt, None)
        elif op == 0:
            held.pop(word >> 11 & 31, None)
            high.pop(word >> 11 & 31, None)
    return out


def _ways(level):
    """[(area or page, arrival, kind, place)]; the surest sources first."""
    for record in project_check._records(level.overlay):
        for link in (
            warp_posts.link(level.overlay, record.handler),
            warp_doors.link(level.overlay, record.handler, record.slot),
        ):
            if link is not None and link.area is not None:
                yield link.page or link.area + project_check.FIRST_AREA_CHUNK, -1, MADE, ("object", record)
    first = project_check.FIRST_AREA_CHUNK
    for record, area, arrival in project_check.exits(level):
        yield area + first, arrival, OBJECT, ("object", record)
    try:
        for way in warps.boundary_exits(level.exe, level.overlay, level.area):
            point = warps.exit_point(level.exe, level.area, way)
            yield way.area + first, way.arrival, EDGE, ("point", point[0]) if point else None
        for destination, position in warps.listed_exits(level.exe, level.overlay, level.area):
            yield destination[1] + first, destination[2], LISTED, ("point", position)
    except (ValueError, IndexError, KeyError, struct.error):
        pass  # a program this cannot be read from: its objects are still listed
    if level.chunk != level.area + first:
        return  # a new level has none of the bosses' code
    for boss, (area, _arrival) in PIG_DOORS.items():
        if area == level.area:
            yield boss + first, 0, CODE, None
    if level.area in PIG_DOORS:  # all boss levels hold the same list of returns
        area, arrival = PIG_DOORS[level.area]
        yield area + first, arrival, CODE, None
    elif level.area not in range(10, 16):
        for area, arrival in sorted(coded(level.overlay)):
            yield area + first, arrival, CODE, None


def ways(levels, progress=lambda *_: None):
    """[Way] between the levels of {chunk: LevelFiles}. Cursed and purified versions count as one."""
    out, seen, own = [], set(), project_check.own_programs(levels)
    known = {level.chunk for level in own}
    for n, level in enumerate(own):
        progress(n, len(own))
        for to, arrival, kind, place in _ways(level):
            key = level.chunk, to, arrival
            if to == level.chunk or to not in known or key in seen:
                continue
            seen.add(key)
            out.append(Way(level.chunk, to, arrival, kind, place))
    return out


def dead_ends(chunks, found):
    """(levels nothing leads out of, levels nothing leads to)"""
    leaves, reached = {way.chunk for way in found}, {way.to for way in found}
    return [c for c in chunks if c not in leaves], [c for c in chunks if c not in reached]
