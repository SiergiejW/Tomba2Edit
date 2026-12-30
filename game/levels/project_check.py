"""Finds problems in a project before a disc image is built: doors and warps that lead nowhere, new
floors without collision, texts that do not fit and letters that are not drawn, and full memory.

Everything the original game has too is left out where the original disc is available.
"""

from dataclasses import dataclass, field
import struct

import numpy as np
from formats.archive import format_detect
from formats.level_collision import scld_geometry, scld_parser, town_collision
from formats.level_geometry import mdat
from game.levels import new_levels
from game.objects import placement, warp_doors, warp_posts, warps
from gui.i18n import tr as _tr

FIRST_AREA_CHUNK = 4
ERROR, WARNING = "error", "warning"

FLAT = 0.7  # the least upward part of a floor's normal
SMALLEST_FLOOR = 128 * 128  # game units
REACH, HEIGHT = 128, 384  # how far beside and above or below a floor its collision may be


@dataclass
class Problem:
    level: str  # ERROR stops the game or the build; WARNING may be intended
    group: str
    text: str
    chunk: int = None
    # what to show: ("object", placement), ("point", game position), ("text", id), ("tab", name),
    # ("level",) or None
    place: tuple = None


@dataclass
class LevelFiles:
    """One level as the check needs it."""

    chunk: int
    area: int
    exe: bytes  # as this level sees it
    overlay: bytes
    files: list = field(default_factory=list)  # [(id, bytes)]


# --- doors and warps -----------------------------------------------------------


def _records(overlay):
    try:
        return placement.records(overlay)
    except (ValueError, IndexError, struct.error):
        return []


def own_programs(levels):
    """The levels without those that share the program of an earlier one (cursed and purified)."""
    seen = {}
    for level in levels.values():
        seen.setdefault((level.area, level.overlay), level)
    return list(seen.values())


def link_problems(levels):
    """Problems of the warp posts and doors made in the editor. levels: {chunk: LevelFiles}."""
    out = []
    group = _tr("Doors and warps")
    for level in own_programs(levels):
        records = _records(level.overlay)
        placed = {r.handler for r in records} | {(r.handler, r.slot) for r in records}
        for record in records:
            key = record.handler, record.slot
            post = warp_posts.partner(level.overlay, record.handler)
            far = warp_posts.link(level.overlay, record.handler)
            door = warp_doors.link(level.overlay, *key)
            text = None
            if post is not None:
                if post not in placed:
                    text = _tr("The other warp post of this pair is missing.")
            elif far is not None or door is not None and door.area is not None:
                target = far or door
                chunk = target.page or target.area + FIRST_AREA_CHUNK
                there = levels.get(chunk)
                if there is None:
                    text = _tr("Leads to a level that is not in the project.")
                else:
                    other = _records(there.overlay)
                    wanted = target.handler if far else (target.handler, target.slot)
                    if wanted not in {r.handler if far else (r.handler, r.slot) for r in other}:
                        text = _tr("The other end, in another level, is missing.")
            elif door is not None and (door.handler, door.slot) not in placed:
                text = _tr("The other door of this pair is missing.")
            if text:
                out.append(Problem(ERROR, group, text, level.chunk, ("object", record)))
    return out


def exits(level):
    """[(placement, area, arrival)] of the objects whose code takes Tomba to another area."""
    out = []
    for record in _records(level.overlay):
        try:
            found = warps.destinations(
                level.exe, level.overlay, record.handler, area=level.area, slot=record.slot
            )
        except (ValueError, IndexError, KeyError, struct.error):
            continue
        out += [(record, number, arrival) for kind, number, arrival, _name in found if kind == "area"]
    return out


def exit_problems(level, original=None):
    """Exits to an arrival point the game does not have. original: the level on the original disc."""
    known = {(r.handler, r.slot, *to) for r, *to in exits(original)} if original else set()
    out = []
    for record, number, arrival in exits(level):
        if (record.handler, record.slot, number, arrival) in known or arrival < 0:
            continue
        points = warps.spawns(level.exe, number)
        if number < warps.AREAS and arrival not in {row[0] for row in points}:
            text = _tr("Leads to arrival point {0} of {1}, which does not exist.").format(
                arrival, warps.area_name(number)
            )
            out.append(Problem(ERROR, _tr("Doors and warps"), text, level.chunk, ("object", record)))
    return out


def unreachable(exe, levels):
    """New levels that no exit, post or door leads to."""
    reached = set()
    for level in levels.values():
        for record in _records(level.overlay):
            for link in (
                warp_posts.link(level.overlay, record.handler),
                warp_doors.link(level.overlay, record.handler, record.slot),
            ):
                if link is not None and link.area is not None and level.chunk != link.page:
                    reached.add(link.page)
    return [
        Problem(
            WARNING,
            _tr("Doors and warps"),
            _tr("Nothing leads to the level {0}.").format(made.name),
            chunk,
            ("level",),
        )
        for chunk, made in new_levels.levels(exe).items()
        if not made.arrivals and chunk not in reached
    ]


# --- geometry without collision -------------------------------------------------


def _floors(data):
    """{corners: (centre, low, high)} in game units of the upward faces of an MDAT."""
    try:
        model = mdat.parse_mdat(data)
    except (ValueError, IndexError, KeyError, struct.error):
        return {}
    if not model["faces"]:
        return {}
    points = np.array(model["vertices"], dtype=float)[np.array(model["faces"])]  # (n, 3, 3)
    normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    sizes = np.linalg.norm(normals, axis=1)
    flat = (sizes / 2 >= SMALLEST_FLOOR) & (np.abs(normals[:, 1]) >= FLAT * np.maximum(sizes, 1e-9))
    out = {}
    for corners in points[flat]:
        key = tuple(sorted(map(tuple, corners.tolist())))
        # the model has the viewers' axes: (z, -y, x)
        game = np.stack((corners[:, 2], -corners[:, 1], corners[:, 0]), axis=1)
        out[key] = game.mean(axis=0), game.min(axis=0), game.max(axis=0)
    return out


def _collision_boxes(level):
    """(lows, highs) in game units of the collision floors of a level, or None without any."""
    boxes = []
    for identity, data in level.files:
        if format_detect.best(data) is None or format_detect.best(data).kind != "SCLD":
            continue
        for entry in scld_parser.parse_scld(data).entries:
            for piece in scld_geometry.geometry(entry).segments:
                if piece.role != "ceiling":
                    boxes.append((np.minimum(piece.a, piece.b), np.maximum(piece.a, piece.b)))
    for dataset in town_collision.find(level.overlay) or ():
        for plane in dataset.planes:
            corners = np.array(plane.outline(), dtype=float)
            boxes.append((corners.min(axis=0), corners.max(axis=0)))
    if not boxes:
        return None
    lows, highs = (np.array(side, dtype=float) for side in zip(*boxes))
    return lows, highs


def geometry_problems(level, original):
    """New floors that no collision goes over."""
    old = {bytes(data) for _id, data in original.files} if original else set()
    changed = [d for _i, d in level.files if d not in old and (k := format_detect.best(d)) and k.kind == "MDAT"]
    if not changed:
        return []
    before = {}
    for _identity, data in original.files if original else ():
        if (found := format_detect.best(data)) and found.kind == "MDAT":
            before.update(_floors(data))
    new = [v for data in changed for k, v in _floors(data).items() if k not in before]
    boxes = _collision_boxes(level)
    if not new or boxes is None:
        return []
    lows, highs = boxes
    margin = np.array((REACH, HEIGHT, REACH), dtype=float)
    bare = [
        (centre, low, high)
        for centre, low, high in new
        if not ((highs >= low - margin) & (lows <= high + margin)).all(axis=1).any()
    ]
    if not bare:
        return []
    largest = max(bare, key=lambda f: (f[2] - f[1])[0] * (f[2] - f[1])[2])
    text = _tr(
        "{0} of {1} new floor faces have no collision. Tomba falls through them. This is no problem "
        "for scenery he never reaches."
    ).format(len(bare), len(new))
    return [
        Problem(
            WARNING,
            _tr("Geometry without collision"),
            text,
            level.chunk,
            ("point", tuple(float(v) for v in largest[0])),
        )
    ]


# --- memory ---------------------------------------------------------------------


def memory_problems(chunk, rooms):
    out = []
    for room in rooms:
        if room.used > room.size:
            text = _tr("{0}: {1:,} used, but there is space for only {2:,}.").format(
                _tr(room.label), room.used, room.size
            )
            out.append(Problem(ERROR, _tr("Memory"), text, chunk, ("level",)))
    return out
