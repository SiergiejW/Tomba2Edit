"""Edits a town's collision (read by formats/level_collision/town_collision.py).

What the game does with a plane (A02 0x801258A4 and 0x80125C5C, and the same in A07):

    floor   without bits 0x8000 and 0x800: Tomba stands on the highest one at or under
            his feet
    door 0x2000 + the door's number: a floor where Up opens that door. It has priority over
            the floors around it
    zone 0x800: not a floor; used by the camera and by jumps
    wall    0x8000: anyone inside it with his feet at most 128 above it is pushed out
            through the nearest side named by bits 0-3, or any side if none is

Over an empty grid cell the game uses a height of its own, so every cell built here gets a list,
even an empty one.

Planes and lists reuse the memory of the originals. What does not fit goes to the free window after
the overlay (game/objects/pickup_edit.py), from its end down, with TAG in front of the addresses of
the sets.
"""

import math
import struct
from dataclasses import dataclass, field, replace

from formats.level_collision import town_collision
from formats.level_collision.town_collision import CELL, EMPTY, GRID, ONE, PLANE_SIZE
from gui.i18n import tr as _tr

WALL, STAIRS, DOOR, ZONE = 0x8000, 0x4000, 0x2000, 0x800
# The game keeps the low half of the flags. A floor whose open edges get walls of their own, and one of those:
FENCED, FENCE = 0x10000, 0x20000
FENCE_DEPTH = 96  # as thin as the thinnest walls of the towns; there is no jumping in towns
INSET = 8  # how far a wall reaches onto its floor: whole-number corners leave gaps on a slant
MORE = (FENCE_DEPTH, 48, 24, 12)
DEPTHS = sorted(
    ((a, b) for a in (96, 72, 48, 36) for b in (96, 72, 48, 36)), key=lambda d: -sum(d)
)  # he walks 34 a frame
STEP = 64  # a floor this much higher or lower is walked onto
SIDES = 15
WALL_DROP = 48  # a wall is this much below the floor it stands on (16 and 64 in the two towns)
WALL_REACH = 128  # feet higher than this over it pass
UNIT = 256  # length of a side's normal
LIMIT = 32000


class TownError(ValueError):
    pass


@dataclass
class Shape:
    """One plane, its corners in the order the file has them: sides are from each to the next."""

    flags: int
    corners: list  # four (x, z)
    normal: tuple = (0, -ONE, 0)
    d: int = 0
    name: int = 0  # address of its name in the overlay
    label: str = ""
    raw: bytes = field(default=b"", compare=False)  # as on the disc, until it is changed

    @property
    def kind(self):
        return (
            "wall"
            if self.flags & WALL
            else (
                "door"
                if self.flags & DOOR
                else (
                    "zone"
                    if self.flags & ZONE
                    else (
                        "ladder"
                        if self.flags & 0x200
                        else (
                            "net"
                            if self.flags & 0x400
                            else "stairs" if self.normal[0] or self.normal[2] else "floor"
                        )
                    )
                )
            )
        )

    @property
    def stands(self):
        """Whether Tomba can stand on it."""
        return not self.flags & (WALL | ZONE)

    @property
    def sides(self):
        """Which of its four sides a wall puts him out through."""
        return [k for k in range(4) if self.flags >> k & 1] or [0, 1, 2, 3]

    def height(self, x, z):
        nx, ny, nz = self.normal
        return -(nx * x + nz * z + self.d * ONE) / ny

    def outline(self):
        return [(x, self.height(x, z), z) for x, z in self.corners]

    def middle(self):
        x, z = (sum(c[k] for c in self.corners) / 4 for k in (0, 1))
        return x, self.height(x, z), z

    def holds(self, x, z):
        return all(
            (x - cx) * ex + (z - cz) * ez <= 0
            for (cx, cz), (ex, ez) in zip(self.corners, sides_of(self.corners))
        )


def shape_of(plane, data=b""):
    """A Shape from a town_collision.Plane."""
    at = plane.address - town_collision.OVERLAY_BASE
    raw = bytes(data[at : at + PLANE_SIZE])
    name = struct.unpack_from("<I", raw)[0] if raw else 0
    return Shape(plane.flags, list(plane.corners), plane.normal, plane.d, name, plane.name, raw)


def sides_of(corners):
    """The four outward normals, UNIT long."""
    out = []
    for (x0, z0), (x1, z1) in zip(corners, [*corners[1:], corners[0]]):
        far = math.hypot(x1 - x0, z1 - z0) or 1.0
        out.append((round((z1 - z0) / far * UNIT), round((x0 - x1) / far * UNIT)))
    return out


def _turn(corners, k):
    (ax, az), (bx, bz), (cx, cz) = corners[k - 1], corners[k], corners[(k + 1) % 4]
    return (bx - ax) * (cz - bz) - (bz - az) * (cx - bx)


def convex(corners):
    turns = [_turn(corners, k) for k in range(4)]
    return all(t >= 0 for t in turns) or all(t <= 0 for t in turns)


def area(corners):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(corners, [*corners[1:], corners[0]])) / 2


def make(flags, points, **more):
    """A Shape through four (x, y, z). Their heights are met as nearly as one flat plane can."""
    points = [tuple(p) for p in points]
    corners = [(int(round(x)), int(round(z))) for x, _y, z in points]
    if not all(0 <= v < LIMIT for c in corners for v in c):
        raise TownError(_tr("That is outside the area that collision can cover."))
    if area(corners) < 0:  # sides 0 1 2 3 become 2 1 0 3
        points, corners = points[::-1], corners[::-1]
        if flags & WALL:
            flags = flags & ~SIDES | (flags >> 2 & 1) | (flags & 2) | (flags & 1) << 2 | (flags & 8)
    if not convex(corners) or area(corners) < 64:
        raise TownError(_tr("The four corners must form a convex shape."))
    normal, d = _plane_of([(x, y, z) for (x, z), (_x, y, _z) in zip(corners, points)])
    return Shape(flags, corners, normal, d, **more)


def _plane_of(points):
    """((nx, ny, nz), d) nearest four points."""
    if len({round(p[1]) for p in points}) == 1:
        return (0, -ONE, 0), round(points[0][1])
    import numpy as np

    p = np.array(points, dtype=float)
    middle = p.mean(axis=0)
    (gx, gz), *_ = np.linalg.lstsq(p[:, (0, 2)] - middle[[0, 2]], p[:, 1] - middle[1], rcond=None)
    if math.hypot(gx, gz) > 4:
        raise TownError(_tr("That is too steep to walk on: make it a wall."))
    far = math.sqrt(1 + gx * gx + gz * gz)
    normal = round(gx / far * ONE), round(-ONE / far), round(gz / far * ONE)
    d = -(normal[0] * middle[0] + normal[1] * middle[1] + normal[2] * middle[2]) / ONE
    return normal, round(d)


def moved(shape, points, flags=None):
    """The same plane through other points."""
    return make(shape.flags if flags is None else flags, points, name=shape.name, label=shape.label)


# --- reading and writing -----------------------------------------------------


def read(overlay):
    """[[Shape]] of every set of a town's overlay, [] for a level that is no town."""
    return [[shape_of(p, overlay) for p in dataset.planes] for dataset in town_collision.find(overlay)]


def cells_of(shape):
    """The grid cells a plane is in: all with a whole unit of it."""
    xs, zs = [c[0] for c in shape.corners], [c[1] for c in shape.corners]
    sides = sides_of(shape.corners)
    for row in range(max(0, min(zs) // CELL), min(GRID - 1, max(zs) // CELL) + 1):
        for column in range(max(0, min(xs) // CELL), min(GRID - 1, max(xs) // CELL) + 1):
            x, z = column * CELL, row * CELL
            box = (x, z), (x + CELL - 1, z), (x, z + CELL - 1), (x + CELL - 1, z + CELL - 1)
            if not any(
                all((bx - cx) * ex + (bz - cz) * ez > 0 for bx, bz in box)
                for (cx, cz), (ex, ez) in zip(shape.corners, sides)
            ):
                yield row * GRID + column


def _record(shape):
    if shape.raw:
        return shape.raw
    return struct.pack(
        "<IIhhhh8h8h",
        shape.name,
        shape.flags,
        *shape.normal,
        shape.d,
        *(v for c in shape.corners for v in c),
        *(v for e in sides_of(shape.corners) for v in e),
    )


def pack(shapes, everywhere=False):
    """(stream, grid, planes) bytes of a set. `everywhere`: no cell is left without a list."""
    lists = {}
    for index, shape in enumerate(shapes):
        for cell in cells_of(shape):
            lists.setdefault(cell, []).append(index)
    if everywhere:
        for cell in range(GRID * GRID):
            lists.setdefault(cell, [])
    stream, starts = [], {}
    for run in sorted({tuple(v) for v in lists.values()}, key=len, reverse=True):
        if run not in starts:
            for k in range(len(run) + 1):  # the end of a longer list is a list too
                starts.setdefault(run[k:], len(stream) + k)
            stream += [*run, EMPTY]
    grid = [starts[tuple(lists[c])] if c in lists else EMPTY for c in range(GRID * GRID)]
    return (
        struct.pack(f"<{len(stream)}H", *stream),
        struct.pack(f"<{len(grid)}H", *grid),
        b"".join(map(_record, shapes)),
    )


def home(overlay):
    """(start, end) overlay offsets the disc keeps this town's collision in, with the triples' offsets."""
    datasets = town_collision.find(overlay)
    if not datasets:
        raise TownError(_tr("This level is not a town."))
    tag = town_collision.tagged(overlay)
    if tag:
        return tag.start, tag.end, tag.triples
    base = town_collision.OVERLAY_BASE
    start = min(d.stream for d in datasets) - base
    end = max(d.at + PLANE_SIZE * len(d.planes) for d in datasets) - base
    return start, end, [town_collision.triple_at(overlay, d) for d in datasets]


def write(overlay, sets, everywhere=None, exe=None):
    """The overlay with these [[Shape]] as its sets. `everywhere`: the sets no cell of which is left out, by
    default what each was. `exe` is MAIN.EXE, for the room left over the overlay."""
    base = town_collision.OVERLAY_BASE
    start, end, triples = home(overlay)
    old = town_collision.find(overlay)
    if len(sets) != len(old):
        raise TownError(_tr("This level is not a town."))
    everywhere = [town_collision.whole(overlay, d) for d in old] if everywhere is None else everywhere
    out, window = bytearray(overlay), town_collision.window(overlay)
    if window:
        out[window[0] : window[1]] = bytes(window[1] - window[0])
    out[start:end] = bytes(end - start)
    parts = [pack(shapes, full) for shapes, full in zip(sets, everywhere)]
    blocks = [(n, k, part) for n, three in enumerate(parts) for k, part in enumerate(three)]
    here = end - start - town_collision.TAG_SIZE
    low, top = _gap(overlay, exe)
    limit = top - low
    over = _split([_room(part) for _n, _k, part in blocks], here, limit)
    if over is None:
        raise TownError(
            _tr("There is no memory left for this much collision: {0:,} bytes, and {1:,} fit.").format(
                sum(_room(part) for _n, _k, part in blocks), here + limit
            )
        )
    late = sum(_room(part) for number, (_n, _k, part) in enumerate(blocks) if number in over)
    span = (top - late, top) if late else (0, 0)
    if late:
        if len(out) < top:
            out.extend(bytes(top - len(out)))
        if any(out[span[0] : top]):
            raise TownError(_tr("The free memory after this level's code is already used."))
    at = [start + town_collision.TAG_SIZE, span[0]]
    places = {}
    for number, (n, k, part) in enumerate(blocks):
        there = number in over
        out[at[there] : at[there] + len(part)], places[n, k] = part, at[there]
        at[there] += _room(part)
    for n, at in enumerate(triples):
        struct.pack_into("<3I", out, at, *(places[n, k] + base for k in range(3)))
    out[start : start + town_collision.TAG_SIZE] = town_collision.tag(end, span, triples, sets)
    return bytes(out)


def _room(part):
    return (len(part) + 3) & ~3


def _split(sizes, here, there):
    """The numbers of the blocks that go to the free window, as little as will do; None when nothing does."""
    best = None
    for pick in range(1 << len(sizes)):
        over = [k for k in range(len(sizes)) if pick >> k & 1]
        late = sum(sizes[k] for k in over)
        if late <= there and sum(sizes) - late <= here and (best is None or late < best[0]):
            best = late, set(over)
    return best and best[1]


def _gap(overlay, exe):
    """(start, end) overlay offsets of the longest free piece of the window; (0, 0) when there is none."""
    from game.levels import clone_environment
    from game.objects import object_copy, pickup_edit, pickup_tables, placement

    if exe is None or not pickup_edit.window_supported():
        return 0, 0
    used = object_copy.moved_slots(exe) + pickup_tables.spans(overlay)
    for address in pickup_edit._exe_table(exe)[1]:
        at = address - placement.OVERLAY_BASE
        if pickup_edit.TABLES_OFFSET <= at < pickup_edit.WINDOW_LIMIT:
            used.append((at, at + pickup_edit.TABLE_CAPACITY))
    # what a new level made from this town keeps for itself stays free
    top = min(pickup_edit.tables_limit(exe), clone_environment.START - placement.OVERLAY_BASE) & ~3
    best, at = (0, 0), pickup_edit.TABLES_OFFSET
    for start, end in [*sorted(used), (top, top)]:
        if min(start, top) - at > best[1] - best[0]:
            best = at, min(start, top)
        at = max(at, (end + 3) & ~3)
    return best


def room_left(overlay, sets, everywhere=None, exe=None):
    """[(shape, side, from, to)]: the parts of floors' sides, 0 to 1 along each, without a floor
    within one step and without a wall.
    """
    start, end, _triples = home(overlay)
    old = town_collision.find(overlay)
    everywhere = [town_collision.whole(overlay, d) for d in old] if everywhere is None else everywhere
    size = sum(len(part) for shapes, full in zip(sets, everywhere) for part in pack(shapes, full))
    low, top = _gap(overlay, exe)
    return size, end - start - town_collision.TAG_SIZE + top - low


# --- drawing whole things ------------------------------------------------------


def ribbon(points, width):
    """[[(x, y, z)] * 4] along a line of points, each piece meeting the next at a slant."""
    flat = [(p[0], p[2]) for p in points]
    ways = []
    for (ax, az), (bx, bz) in zip(flat, flat[1:]):
        far = math.hypot(bx - ax, bz - az)
        if far < 1:
            raise TownError(_tr("Two points are at the same position."))
        ways.append(((bx - ax) / far, (bz - az) / far))
    rims = []
    for k, (x, y, z) in enumerate(points):
        before, after = ways[max(0, k - 1)], ways[min(len(ways) - 1, k)]
        nx, nz = -(before[1] + after[1]), before[0] + after[0]
        far = math.hypot(nx, nz)
        if far < 0.4:  # it turns back on itself
            nx, nz, far = -after[1], after[0], 1.0
        nx, nz = nx / far, nz / far
        reach = width / 2 / max(0.4, nx * -after[1] + nz * after[0])
        rims.append(((x + nx * reach, y, z + nz * reach), (x - nx * reach, y, z - nz * reach)))
    return [[a[0], b[0], b[1], a[1]] for a, b in zip(rims, rims[1:])]


def _covers(shapes, x, z, y, low, high):
    """For arrays of points: whether any of the shapes is there, at most `low` over and `high` under y."""
    import numpy as np

    out = np.zeros(len(x), dtype=bool)
    for shape in shapes:
        on = np.ones(len(x), dtype=bool)
        for (cx, cz), (ex, ez) in zip(shape.corners, sides_of(shape.corners)):
            on &= (x - cx) * ex + (z - cz) * ez <= 0
        if on.any():
            off = shape.height(x, z) - y
            out |= on & (off >= -low) & (off <= high)
    return out


def free_edges(shapes, chosen=None):
    """[(shape, side, from, to)]: the parts of floors' sides, 0 to 1 along each, past which there is nothing to
    stand on within a step and no wall."""
    import numpy as np

    floors, walls, out = [s for s in shapes if s.stands], [s for s in shapes if s.flags & WALL], []
    for shape in floors if chosen is None else chosen:
        if not shape.stands or shape.flags & DOOR:
            continue
        near_floors = [s for s in floors if s is not shape and _near(s, shape, 16)]
        near_walls = [s for s in walls if _near(s, shape, 16)]
        for k, (ex, ez) in enumerate(sides_of(shape.corners)):
            (ax, az), (bx, bz) = shape.corners[k], shape.corners[(k + 1) % 4]
            steps = max(1, round(math.hypot(bx - ax, bz - az) / 32))
            t = (np.arange(steps) + 0.5) / steps
            x, z = ax + (bx - ax) * t, az + (bz - az) * t
            y = shape.height(x, z)
            x, z = x + ex / UNIT * 12, z + ez / UNIT * 12
            open_ = ~(_covers(near_floors, x, z, y, STEP, STEP) | _covers(near_walls, x, z, y, 0, WALL_REACH))
            run = None
            for n, free in enumerate([*open_, False]):
                if free and run is None:
                    run = n
                elif not free and run is not None:
                    out.append((shape, k, run / steps, n / steps))
                    run = None
    return out


def _near(a, b, reach):
    return all(
        min(c[k] for c in a.corners) <= max(c[k] for c in b.corners) + reach
        and max(c[k] for c in a.corners) >= min(c[k] for c in b.corners) - reach
        for k in (0, 1)
    )


def _beside(shape, side, start, end, depths, more=(0, 0)):
    """The four (x, y, z) of a strip outside part of a side: its width at the start and end, and how
    far it extends past them.
    """
    (ax, az), (bx, bz) = shape.corners[side], shape.corners[(side + 1) % 4]
    far = math.hypot(bx - ax, bz - az) or 1.0
    ux, uz = (bx - ax) / far, (bz - az) / far
    ex, ez = (v / UNIT for v in sides_of(shape.corners)[side])
    inner = [
        (ax + ux * t - ex * INSET, az + uz * t - ez * INSET)
        for t in (start * far - more[0], end * far + more[1])
    ]
    outer = [(x + ex * (d + INSET), z + ez * (d + INSET)) for (x, z), d in zip(inner, depths)][::-1]
    keep = lambda v: min(LIMIT - 1, max(0, v))
    return [
        (keep(x), shape.height(*inner[k if k < 2 else 3 - k]), keep(z))
        for k, (x, z) in enumerate([*inner, *outer])
    ]


def wall_on(shape, side, start, end, depths, more=(0, 0)):
    """A wall outside part of one side of a floor, putting him back onto it."""
    ex, ez = sides_of(shape.corners)[side]
    made = make(WALL, [(x, y + WALL_DROP, z) for x, y, z in _beside(shape, side, start, end, depths, more)])
    sides = sides_of(made.corners)
    back = min(range(4), key=lambda k: sides[k][0] * ex + sides[k][1] * ez)
    return replace(made, flags=WALL | 1 << back)


def _meet(points, shape):
    """Whether a wall over these points would hold somebody who stands on a floor."""
    a, b = [(p[0], p[2]) for p in points], shape.corners
    for one, other in ((a, b), (b, a)):
        turned = 1 if area(one) > 0 else -1
        for (cx, cz), (ex, ez) in zip(one, sides_of(one)):
            if all(((x - cx) * ex + (z - cz) * ez) * turned >= -(INSET + 2) * UNIT for x, z in other):
                return False
    high, low = min(p[1] for p in points), max(p[1] for p in points)
    heights = [y for _x, y, _z in shape.outline()]
    return min(heights) <= low + WALL_DROP and max(heights) >= high + WALL_DROP - WALL_REACH


def _parts(shape, side, start, end, others, far, cuts=3):
    """[(from, to, depths)] of a fence: cut where another floor leaves room for a thin one only."""
    deep = next(
        (d for d in DEPTHS if not any(_meet(_beside(shape, side, start, end, d), s) for s in others)),
        DEPTHS[-1],
    )
    if not cuts or min(deep) >= FENCE_DEPTH / 2 or (end - start) * far < 128:
        return [(start, end, deep)]
    half = (start + end) / 2
    parts = [
        p for a, b in ((start, half), (half, end)) for p in _parts(shape, side, a, b, others, far, cuts - 1)
    ]
    if max(sum(p[2]) for p in parts) <= sum(deep):
        return [(start, end, deep)]
    joined = parts[:1]
    for part in parts[1:]:
        if len({*joined[-1][2], *part[2]}) == 1:
            joined[-1] = joined[-1][0], part[1], part[2]
        else:
            joined.append(part)
    return joined


def fenced(shapes):
    """The shapes with walls around the open edges of the floors that have FENCED. They replace the
    previous walls.
    """
    shapes = [s for s in shapes if not s.flags & FENCE]
    walls = []
    for shape, k, a, b in free_edges(shapes, [s for s in shapes if s.flags & FENCED and s.stands]):
        others = [s for s in shapes if s.stands and s is not shape and _near(s, shape, 2 * FENCE_DEPTH)]
        far = math.dist(shape.corners[k], shape.corners[(k + 1) % 4])
        parts = _parts(shape, k, a, b, others, far)
        for n, (start, end, depths) in enumerate(parts):
            past = lambda at, depth, more: not any(
                _meet(_beside(shape, k, at, at, (depth, depth), more), s) for s in others
            )
            before = 0 if n else next((m for m in MORE if past(start, depths[0], (m, 0))), 0)
            after = 0 if n + 1 < len(parts) else next((m for m in MORE if past(end, depths[1], (0, m))), 0)
            made = wall_on(shape, k, start, end, depths, (before, after))
            walls.append(replace(made, flags=made.flags | FENCE))
    return shapes + walls


def names(sets):
    """{kind: (address, text)} of the names the town's own planes have."""
    out = {}
    for shape in (s for shapes in sets for s in shapes):
        if shape.name and shape.label:
            out.setdefault(shape.kind, (shape.name, shape.label))
    return out


def named(shape, known):
    """With one of the names from the overlay."""
    if shape.name:
        return shape
    address, text = known.get(shape.kind) or known.get("floor") or (0, "")
    return replace(shape, name=address, label=text)


def doors(sets):
    """The door flags used by the town's planes. Each one is a door supported by the game's code."""
    return sorted(
        {s.flags & 0xFFFF for shapes in sets for s in shapes if s.flags & DOOR and not s.flags & WALL}
    )
