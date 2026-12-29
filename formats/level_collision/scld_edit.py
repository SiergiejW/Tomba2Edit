"""Edits an SCLD: adds planes, floors, ceilings and walls, and changes existing ones.

scld_parser.py describes the file and scld_geometry.py what it means. A plane is a straight line
seen from above, and a point on it is (s, y): the distance along the line and the height, y down.
This module cuts shapes into the plane's 64-unit cells and writes the file back. A plane nobody
touched keeps its bytes.

What the game's code needs:

    order     a cell's records go from the lowest up, because the search stops at the
              first one whose bottom is over the probe
    walls     stand on the side of the cell the walker comes from, and continue through
              the next two cells for someone already inside. Those two have bit 0x20;
              on the first cell it would remove the contact
    normals   the direction of the surface along the plane, 64 long; walls (0, -64, 0)
    gradient  2.14 fixed point, truncated. Every cell the projection can land in must
              exist

A path is seen from its right side: walking from p1 to p2 goes right on the screen. So Up leads to
paths on its left and Down to those on its right.
"""

from dataclasses import dataclass, field
import math
import struct

from formats.level_collision import scld_parser
from formats.level_collision.scld_geometry import (
    CEILING,
    EXIT_EDGE,
    FLOOR,
    LINK_AUTO,
    LINK_DOWN,
    LINK_GATED,
    LINK_UP,
    LINKS,
    REDIRECT,
    STEP,
    WALL_A,
    WALL_B,
    geometry,
)
from formats.level_collision.scld_parser import CELL
from gui.i18n import tr as _tr

TURN, TURN_FORWARD, TURN_HOP = (
    0x10,
    0x20,
    0x40,
)  # on a floor: Tomba continues automatically, towards p2, with a jump
HOPS = {"walk": 8, "jump": 4, "hop": 2}  # how a switch is taken: its mode nibble
BACK = 0x20  # on a wall: the push also applies in the cell before it
DEPTH = 3  # cells a wall is thick, as most of the game's are
ROLES = {"floor": FLOOR, "ceiling": CEILING, "wall": WALL_A}
MAX_PLANES = 127  # an arrival has seven bits for its plane
SHORTEST = 16
FAR = 32000  # position of the stub of a removed plane, which cannot be reached


class CollisionError(ValueError):
    pass


@dataclass(eq=False)
class Rec:
    """One surface in one cell: a table3 record."""

    kind: int
    pos: int
    rise: int
    normal: tuple

    @property
    def bottom(self):
        return max(self.pos, self.pos + self.rise)


@dataclass(eq=False)
class Cell:
    col: int
    row: int
    flags: int
    profile: int
    records: list = field(default_factory=list)  # the surfaces of a cell with any
    raw: tuple = (0, 0)  # (first, count) of one that only points elsewhere
    link: tuple = None  # a lane switch: (flags, profile) of the cell, table2 rows after its own

    @property
    def holds(self):
        return not self.flags & (STEP | REDIRECT)


@dataclass
class Wall:
    """An upright at `s` from `low` up to `high` (y down, so low > high), against walkers going `against`:
    1 towards the plane's end, -1 towards its start."""

    s: float
    low: int
    high: int
    against: int
    kind: int
    recs: list = field(default_factory=list)  # from the side the walker comes from


@dataclass
class Switch:
    """The way from a path onto another: "up" / "down" when that is pressed, "auto" for whoever walks into it."""

    s: float
    way: str
    dest: int
    how: str
    height: int = None  # with a floor above or below it: the floor it belongs to
    cells: list = field(default_factory=list)


@dataclass
class Strip:
    """A floor, ceiling or sloped face, drawn as a line through `knots` [(s, y), ...]."""

    kind: int
    knots: list
    parts: list = field(default_factory=list)  # its (cell, record) pairs as they are in the plane

    @property
    def role(self):
        return "floor" if self.kind & FLOOR else "ceiling" if self.kind & CEILING else "slope"


def gradient(x1, z1, x2, z2):
    """(whether x is the longer axis, the 2.14 gradient along it)."""
    along, across = (x2 - x1, z2 - z1) if abs(x2 - x1) >= abs(z2 - z1) else (z2 - z1, x2 - x1)
    return abs(x2 - x1) >= abs(z2 - z1), int(across * 16384 / along) if along else 0


def raster(x1, z1, x2, z2):
    """[(col, row, flags, profile)] of every cell the game's projection onto the line can land in."""
    by_x, slope = gradient(x1, z1, x2, z2)
    a1, b1, a2, b2 = (x1, z1, x2, z2) if by_x else (z1, x1, z2, x2)
    low, high, side = min(a1, a2), max(a1, a2), min(b1, b2)
    visits = {}
    for a in range(low, high + 1):
        b = b1 + ((a - a1) * slope >> 14)
        key = (a - low) // CELL, (b - side) // CELL
        first = visits.setdefault(key, [a, a])
        first[1] = a
    out, m = [], slope / 16384.0
    for (n, k), (start, end) in visits.items():
        cell, floor = low + CELL * n, side + CELL * k
        across = lambda local: b1 + (cell + local - a1) * m - floor
        u0, u1 = start - cell, end - cell
        flags = 0 if by_x else 4
        turn_along, turn_across = (2, 1) if by_x else (1, 2)
        v = across
        if m < 0:  # drawn rising, turned over
            flags |= turn_across
            v = lambda local: 63 - across(local)
        enters_side = u0 > 0  # over the edge next to it, not the one before it
        leaves_side = u1 < 63 and end < high
        clamp = lambda value, top=63: max(0, min(top, int(round(value))))
        if enters_side or not leaves_side and clamp(v(0)) == 0:
            lo, hi = min(u0, 62) if enters_side else 0, clamp(v(63))
        elif leaves_side:
            flags |= turn_along | turn_across if m >= 0 else turn_along
            if m < 0:
                flags &= ~turn_across
            lo, hi = min(63 - u1, 62), clamp(63 - v(0))
        else:
            flags |= 8
            lo, hi = clamp(v(0)), clamp(v(64))
        out.append((*((n, k) if by_x else (k, n)), flags, lo | hi << 8))
    return out


def _tangent(ds, dy, heading):
    """A surface's normal record: its direction, 64 long."""
    length = math.hypot(ds, dy) or 1.0
    flat = 64 * ds / length
    return tuple(int(v) for v in (heading[0] * flat, 64 * dy / length, heading[1] * flat))


class Plane:
    """One plane, open for changes."""

    def __init__(self, x1, z1, x2, z2, start=0, end=0):
        self.x1, self.z1, self.x2, self.z2 = (int(v) for v in (x1, z1, x2, z2))
        self.start, self.end = start, end  # the planes past its ends, 0 = none
        self.cells, self.raw = [], None
        self._places = None

    # --- reading ---------------------------------------------------------

    @classmethod
    def read(cls, blob, entry):
        plane = cls(entry.xxx1, entry.yyy1, entry.xxx2, entry.yyy2, entry.ls, entry.le)
        plane.slope = entry.unkn
        normal = lambda n: (
            struct.unpack_from("<3b", entry.tail, 3 * n) if 3 * n + 3 <= len(entry.tail) else (0, -64, 0)
        )
        take = lambda first, count: [
            Rec(p.kind, p.pos, p.elevation, normal(p.normal)) for p in entry.path[first : first + count]
        ]
        for c in entry.cells():
            cell = Cell(c.col, c.row, c.flags, c.profile, raw=(c.first, c.count))
            if c.flags & LINKS == LINKS:
                rows = entry.objects[c.first : c.first + c.count]
                cell.link = (c.flags, c.profile, rows[1:])
                if rows and not rows[0][0] & LINKS:
                    cell.flags, first, count, cell.profile = rows[0]
                    cell.records = take(first, count)
                else:
                    cell.link = (c.flags, c.profile, rows)
            elif cell.holds:
                cell.records = take(c.first, c.count)
            plane.cells.append(cell)
        plane.raw = bytes(blob)
        return plane

    @classmethod
    def new(cls, x1, z1, x2, z2, start=0, end=0):
        plane = cls(x1, z1, x2, z2, start, end)
        if (
            min(plane.x1, plane.z1, plane.x2, plane.z2) < 0
            or max(plane.x1, plane.z1, plane.x2, plane.z2) > 0x7FFF
        ):
            raise CollisionError(
                _tr("The game has collision only where both map coordinates are from 0 to 32767.")
            )
        if plane.length < SHORTEST:
            raise CollisionError(_tr("This segment is too short."))
        plane.slope = gradient(plane.x1, plane.z1, plane.x2, plane.z2)[1] & 0xFFFF
        plane.cells = [Cell(*row) for row in raster(plane.x1, plane.z1, plane.x2, plane.z2)]
        plane.cells.sort(key=lambda c: (c.col, c.row))
        return plane

    # --- where things are ------------------------------------------------

    @property
    def length(self):
        return math.hypot(self.x2 - self.x1, self.z2 - self.z1)

    @property
    def heading(self):
        length = self.length
        return ((self.x2 - self.x1) / length, (self.z2 - self.z1) / length) if length else (1.0, 0.0)

    def at(self, s):
        """(x, z) of the point `s` along."""
        hx, hz = self.heading
        return self.x1 + hx * s, self.z1 + hz * s

    def s_of(self, x, z):
        hx, hz = self.heading
        return (x - self.x1) * hx + (z - self.z1) * hz

    @property
    def switches(self):
        return any(c.link for c in self.cells)

    def places(self):
        """{id of a cell with surfaces: (s where its line starts, s where it ends)}, the way it is written."""
        if self._places is None:
            ox, oz = min(self.x1, self.x2), min(self.z1, self.z2)
            self._places = {}
            for c in self.cells:
                if not c.holds:
                    continue
                lo, hi = c.profile & 0xFF, c.profile >> 8
                ends = ((0, lo), (64, hi)) if c.flags & 8 else ((lo, 0), (63, hi))
                spots = []
                for along, across in ends:
                    x, z = (across, along) if c.flags & 4 else (along, across)
                    x, z = 63 - x if c.flags & 2 else x, 63 - z if c.flags & 1 else z
                    spots.append(self.s_of(ox + CELL * c.col + x, oz + CELL * c.row + z))
                self._places[id(c)] = tuple(spots)
        return self._places

    def stops(self):
        """The places a surface can bend and a wall can stand: where the line goes from cell to cell."""
        edges = sorted(min(p) for p in self.places().values())
        out = [0.0]
        for s in edges[1:]:
            if s - out[-1] > 2:
                out.append(s)
        return out + [self.length]

    def stop_near(self, s):
        return min(self.stops(), key=lambda at: abs(at - s))

    # --- what is on it ---------------------------------------------------

    def strips(self):
        """Its surfaces, neighbours of one kind that meet joined into one line."""
        places, pieces = self.places(), []
        for cell in self.cells:
            if not cell.holds:
                continue
            a, b = places[id(cell)]
            for rec in cell.records:
                if rec.kind & (WALL_A | WALL_B) and not rec.kind & 0x80 or not rec.kind & 0x8F:
                    continue
                ends = [(a, rec.pos), (b, rec.pos + rec.rise)]
                pieces.append((*sorted(ends, key=lambda p: p[0]), cell, rec))
        pieces.sort(key=lambda p: p[0][0])
        done, open_ = [], []
        for low, high, cell, rec in pieces:
            fits = [
                s
                for s in open_
                if s.kind == rec.kind & ~_marks(rec.kind)
                and abs(s.knots[-1][0] - low[0]) <= 3
                and abs(s.knots[-1][1] - low[1]) <= 3
            ]
            if fits:
                strip = min(fits, key=lambda s: abs(s.knots[-1][1] - low[1]))
                strip.knots.append(high)
            else:
                strip = Strip(rec.kind & ~_marks(rec.kind), [low, high])
                done.append(strip)
                open_.append(strip)
            strip.parts.append((cell, rec))
            open_ = [s for s in open_ if s.knots[-1][0] >= low[0] - 3]
        for strip in done:
            strip.knots = _bends(strip.knots)
        return done

    def walls(self):
        out = []
        for against, bit in ((1, WALL_A), (-1, WALL_B)):
            open_ = []
            for cell, _near in self._facing(against):
                still = []
                for rec in cell.records:
                    if not rec.kind & bit or rec.kind & 0x83:
                        continue
                    low, high = rec.bottom, min(rec.pos, rec.pos + rec.rise)
                    wall = next(
                        (
                            w
                            for w in open_
                            if rec.kind & BACK
                            and (w.low, w.high) == (low, high)
                            and w.kind & 0xF10 == rec.kind & 0xF10
                        ),
                        None,
                    )
                    if wall is None:
                        a, b = self.places()[id(cell)]
                        wall = Wall(b if rec.kind & EXIT_EDGE else a, low, high, against, rec.kind)
                        out.append(wall)
                    wall.recs.append(rec)
                    still.append(wall)
                open_ = still
        return sorted(out, key=lambda w: w.s)

    def _facing(self, against):
        """[(cell, its side towards the walker)] in the order somebody going `against` comes to them."""
        near = min if against > 0 else max
        found = [(c, near(self.places()[id(c)])) for c in self.cells if id(c) in self.places()]
        return sorted(found, key=lambda f: f[1] * against)

    def switch_list(self):
        """Its switches, cells side by side with the same one as one."""
        places, out = self.places(), []
        for cell in sorted((c for c in self.cells if c.link), key=lambda c: sum(places.get(id(c), (0, 0)))):
            flags, profile, rows = cell.link
            own = 0 if cell.flags & LINKS == LINKS else 1
            for way, bit, at, mode in (
                ("up", LINK_UP, profile & 0xFF, flags >> 4),
                ("auto", LINK_AUTO, profile & 0xFF, flags >> 4),
                ("down", LINK_DOWN, profile >> 8, flags >> 8),
            ):
                if not flags & bit or not own <= at < len(rows) + own:
                    continue
                row = rows[at - own]
                a, b = places.get(id(cell), (0.0, 0.0))
                how = next((k for k, v in HOPS.items() if mode & v), "hop")
                height = (row[2] ^ 0x8000) - 0x8000 + 128 if flags & LINK_GATED else None
                last = next((s for s in reversed(out) if s.way == way), None)
                if (
                    last
                    and (last.dest, last.how, last.height) == (row[0] & 0xFF, how, height)
                    and min(a, b) - last.ends <= 8
                ):
                    last.cells.append(cell)
                else:
                    last = Switch(min(a, b), way, row[0] & 0xFF, how, height, [cell])
                    out.append(last)
                last.ends = max(a, b)
        for s in out:
            s.s = (s.s + s.ends) / 2
        return out

    # --- changing it -----------------------------------------------------

    def side_of(self, x, z):
        """ "up" when a point is on the side Up leads to, else "down"."""
        hx, hz = self.heading
        return "up" if hx * (z - self.z1) - hz * (x - self.x1) > 0 else "down"

    def add_switch(self, s, way, number, dest, how="walk", height=None, width=2):
        """A switch at `s` to path `number`, which is the plane `dest`. `height` is the height of
        its floor.
        """
        places = self.places()
        near = sorted(
            (c for c in self.cells if id(c) in places and abs(places[id(c)][1] - places[id(c)][0]) > 4),
            key=lambda c: abs(sum(places[id(c)]) / 2 - s),
        )[:width]
        if not near:
            raise CollisionError(_tr("This segment is too short."))
        low, high = min(min(places[id(c)]) for c in near), max(max(places[id(c)]) for c in near)
        near = [
            c
            for c in self.cells
            if id(c) in places and low - 1 <= min(places[id(c)]) and max(places[id(c)]) <= high + 1
        ]
        self.touch()
        for cell in near:
            self._link(cell, way, number, dest, how, height)
        return Switch(s, way, number, how, height, near)

    def _link(self, cell, way, number, dest, how, height):
        flags, profile, rows = cell.link or (LINKS, 0, [])
        ups = (
            {}
            if cell.link is None
            else {
                k: rows[at - 1]
                for k, bit, at in (
                    ("up", LINK_UP | LINK_AUTO, profile & 0xFF),
                    ("down", LINK_DOWN, profile >> 8),
                )
                if flags & bit and 0 < at <= len(rows)
            }
        )
        slot = "down" if way == "down" else "up"
        ups.pop(slot, None)
        keep = LINKS | flags & (0xF10 | LINK_DOWN if slot == "up" else 0xF0 | 0x10 | LINK_UP | LINK_AUTO)
        if number:
            x, z = self.at(sum(self.places()[id(cell)]) / 2)
            forward = math.dist((x, z), (dest.x1, dest.z1)) <= math.dist((x, z), (dest.x2, dest.z2))
            keep |= {"up": LINK_UP, "down": LINK_DOWN, "auto": LINK_AUTO}[way] | HOPS[how] << (
                8 if slot == "down" else 4
            )
            keep = keep & ~0x10 | (
                0x10 if forward == (slot == "up") else 0
            )  # he turns in the direction of the path
            floors = [r for r in cell.records if r.kind & FLOOR]
            if height is None and len(floors) > 1:
                height = min(floors, key=lambda r: r.pos).pos
            gate = (0, 0) if height is None else (height - 128 & 0xFFFF, 400)
            ups[slot] = (REDIRECT | number, 0, *gate)
        rows = [ups[k] for k in ("up", "down") if k in ups]
        if not rows:
            cell.link = None
            return
        if any(row[3] for row in rows):
            keep |= LINK_GATED
        order = [k for k in ("up", "down") if k in ups]
        cell.link = (keep, sum(order.index(k) + 1 << (0 if k == "up" else 8) for k in order), rows)

    def drop_switch(self, switch):
        self.touch()
        for cell in switch.cells:
            if cell.link and cell.flags & LINKS != LINKS:
                self._link(cell, switch.way, 0, None, None, None)

    def turn(self, end, number, dest, cells=3, hop=False):
        """After the "start" or "end" Tomba continues automatically along path `number`: marks the
        floor there.
        """
        self.no_turn(end)
        at, places = (0.0 if end == "start" else self.length), self.places()
        near = sorted(
            (c for c in self.cells if id(c) in places), key=lambda c: abs(sum(places[id(c)]) / 2 - at)
        )
        for cell in near[:cells]:
            for rec in cell.records:
                if rec.kind & FLOOR:
                    rec.kind = (
                        rec.kind & ~0x70
                        | TURN
                        | (TURN_FORWARD if end == "end" else 0)
                        | (TURN_HOP if hop else 0)
                    )
        self.touch()
        for cell in near[:2]:
            self._link(cell, "auto", number, dest, "walk", None)

    def no_turn(self, end):
        """Take the marks of turn() off one end."""
        self.touch()
        ahead, places = end == "end", self.places()
        for cell in self.cells:
            if id(cell) not in places or (sum(places[id(cell)]) / 2 > self.length / 2) != ahead:
                continue
            for rec in cell.records:
                if rec.kind & FLOOR and rec.kind & TURN and bool(rec.kind & TURN_FORWARD) == ahead:
                    rec.kind &= ~0x70
            if cell.link and cell.link[0] & LINK_AUTO and cell.flags & LINKS != LINKS:
                self._link(cell, "auto", 0, None, None, None)

    def turns(self):
        """{"start" or "end": the path on which he continues automatically}."""
        half = self.length / 2
        return {"end" if s.s > half else "start": s.dest for s in self.switch_list() if s.way == "auto"}

    def touch(self):
        self.raw = None

    def _add(self, cell, rec):
        self.touch()
        at = next(
            (
                n
                for n, other in enumerate(cell.records)
                if (other.bottom, _rank(other)) < (rec.bottom, _rank(rec))
            ),
            len(cell.records),
        )
        cell.records.insert(at, rec)

    def drop(self, rec):
        """Take one record out."""
        self.touch()
        for cell in self.cells:
            cell.records = [r for r in cell.records if r is not rec]

    def remove(self, thing):
        """Take a strip or a wall out."""
        for rec in thing.recs if isinstance(thing, Wall) else [rec for _cell, rec in thing.parts]:
            self.drop(rec)

    def add_strip(self, kind, knots):
        """A floor or ceiling through `knots`. Between cell edges it is straight, so a bend moves to the nearest one."""
        knots = sorted((max(0.0, min(self.length, s)), y) for s, y in knots)
        if len(knots) < 2 or knots[-1][0] - knots[0][0] < 1:
            raise CollisionError(_tr("This segment is too short."))
        places, strip = self.places(), Strip(kind, knots)
        for cell in self.cells:
            if id(cell) not in places:
                continue
            a, b = places[id(cell)]
            low, high = min(a, b), max(a, b)
            middle = (max(low, 0) + min(high, self.length)) / 2
            if not knots[0][0] <= middle <= knots[-1][0] or high - low < 0.5:
                continue
            ya, yb = _height(knots, a), _height(knots, b)
            rise, forward = yb - ya, 1 if b > a else -1
            rec = Rec(kind & ~_marks(kind), ya, rise, _tangent(abs(b - a), rise * forward, self.heading))
            self._add(cell, rec)
            strip.parts.append((cell, rec))
        if not strip.parts:
            raise CollisionError(_tr("This segment is too short."))
        return strip

    def change_strip(self, strip, kind=None, knots=None):
        """The same strip with another kind or through other points."""
        kind = strip.kind if kind is None else kind
        if knots is None:
            self.touch()
            for _cell, rec in strip.parts:
                rec.kind = kind & ~_marks(kind) | rec.kind & _marks(kind) & _marks(rec.kind)
            return Strip(kind, strip.knots, strip.parts)
        marks = {id(cell): rec.kind & _marks(rec.kind) for cell, rec in strip.parts}
        self.remove(strip)
        strip = self.add_strip(kind, knots)
        for cell, rec in strip.parts:
            rec.kind |= marks.get(id(cell), 0) & _marks(kind)
        return strip

    def add_wall(self, s, low, high, against, kind=0, depth=DEPTH):
        """A wall at the cell edge nearest `s`. `kind` adds its class and grip bits."""
        low, high = max(int(low), int(high)), min(int(low), int(high))
        if low - high < 1:
            raise CollisionError(_tr("A wall needs some height."))
        cells = self._facing(against)
        wide = [
            n
            for n, (c, _edge) in enumerate(cells)
            if abs(self.places()[id(c)][1] - self.places()[id(c)][0]) > 4
        ]
        first = min(
            wide or range(len(cells)), key=lambda n: abs(cells[n][1] - s)
        )  # not a corner the line only clips
        wall = Wall(cells[first][1], low, high, against, 0)
        for n, (cell, edge) in enumerate(cells[first : first + depth]):
            bits = (
                kind & ~(0x8F | EXIT_EDGE | (BACK if not n else 0))
                | (WALL_A if against > 0 else WALL_B)
                | (EXIT_EDGE if edge == self.places()[id(cell)][1] else 0)
                | (BACK if n else kind & BACK)
            )
            rec = Rec(bits, low, high - low, (0, -64, 0))
            self._add(cell, rec)
            wall.recs.append(rec)
        wall.kind = wall.recs[0].kind
        return wall

    def change_wall(self, wall, **changes):
        now = {
            "s": wall.s,
            "low": wall.low,
            "high": wall.high,
            "against": wall.against,
            "kind": wall.kind,
            "depth": len(wall.recs),
            **changes,
        }
        self.remove(wall)
        return self.add_wall(**now)

    def moved(self, x1, z1, x2, z2, planes=(), lift=(0, 0), floor=None):
        """The same surfaces on another line; those along it stretch with it. Its switches keep to their place on
        the map. `planes` are all of the level's, for the paths they lead to; `lift` is how much its start and its
        end go down, `floor` other points for the one surface it has."""
        plane = Plane.new(x1, z1, x2, z2, self.start, self.end)
        scale = plane.length / (self.length or 1.0)
        down = lambda s: int(round(lift[0] + (lift[1] - lift[0]) * s / (self.length or 1.0)))
        for strip in self.strips():
            plane.add_strip(strip.kind, floor or [(s * scale, y + down(s)) for s, y in strip.knots])
        for wall in self.walls():
            plane.add_wall(
                wall.s * scale,
                wall.low + down(wall.s),
                wall.high + down(wall.s),
                wall.against,
                wall.kind,
                len(wall.recs),
            )
        for s in self.switch_list():
            if s.way != "auto" and 0 < s.dest <= len(planes):
                at = max(0.0, min(plane.length, plane.s_of(*self.at(s.s))))
                plane.add_switch(
                    at,
                    s.way,
                    s.dest,
                    planes[s.dest - 1],
                    s.how,
                    s.height if s.height is None else s.height + down(s.s),
                    len(s.cells),
                )
        for end, dest in self.turns().items():
            if 0 < dest <= len(planes):
                plane.turn(end, dest, planes[dest - 1])
        return plane

    def reversed(self, planes=()):
        """The same path seen from its other side: its ends change places."""
        plane, length = Plane.new(self.x2, self.z2, self.x1, self.z1, self.end, self.start), self.length
        for strip in self.strips():
            plane.add_strip(strip.kind, [(length - s, y) for s, y in reversed(strip.knots)])
        for wall in self.walls():
            plane.add_wall(length - wall.s, wall.low, wall.high, -wall.against, wall.kind, len(wall.recs))
        for s in self.switch_list():
            if s.way != "auto" and 0 < s.dest <= len(planes):
                plane.add_switch(
                    length - s.s,
                    "down" if s.way == "up" else "up",
                    s.dest,
                    planes[s.dest - 1],
                    s.how,
                    s.height,
                    len(s.cells),
                )
        for end, dest in self.turns().items():
            if 0 < dest <= len(planes):
                plane.turn("start" if end == "end" else "end", dest, planes[dest - 1])
        return plane

    # --- writing ---------------------------------------------------------

    def data(self):
        if self.raw is not None:
            return self.raw
        width = (abs(self.x2 - self.x1) >> 6) + 1
        cells = sorted(self.cells, key=lambda c: (c.col, c.row))
        index, table1, table2, table3, normals = [], b"", b"", b"", {}
        records = 0

        def surfaces(rows):
            nonlocal table3, records
            first, records = records, records + len(rows)
            for r in rows:
                n = normals.setdefault(tuple(r.normal), len(normals))
                table3 += struct.pack("<HhhH", r.kind, r.pos, r.rise, n)
            return first, len(rows)

        at = 0
        for col in range(width):
            mine = [c for c in cells if c.col == col]
            index += [mine[0].row if mine else 0, at]  # a last column the truncated gradient stops short of
            at += len(mine)
            for c in mine:
                if c.link:
                    flags, profile, rows = c.link
                    first = len(table2) // 8
                    if c.flags & LINKS != LINKS:
                        table2 += struct.pack("<4H", c.flags, *surfaces(c.records), c.profile)
                    table2 += b"".join(struct.pack("<4H", *row) for row in rows)
                    table1 += struct.pack("<4H", flags, first, len(table2) // 8 - first, profile)
                else:
                    table1 += struct.pack(
                        "<4H", c.flags, *(surfaces(c.records) if c.holds else c.raw), c.profile
                    )
        if self.x1 != self.x2:
            index += [0xFFFF, at]
        tail = b"".join(struct.pack("<3b", *n) for n in normals)
        p1 = 10 + len(index)
        p2 = p1 + len(table1) // 2
        p3 = p2 + len(table2) // 2
        p4 = p3 + len(table3) // 2
        if p4 > 0xFFFF:
            raise CollisionError(_tr("This path is too long. Split it."))
        return (
            struct.pack(
                "<4hHBB4H",
                self.x1,
                self.x2,
                self.z1,
                self.z2,
                self.slope & 0xFFFF,
                self.start,
                self.end,
                p1,
                p2,
                p3,
                p4,
            )
            + struct.pack(f"<{len(index)}H", *index)
            + table1
            + table2
            + table3
            + tail
            + bytes(len(tail) & 1)
        )


def _marks(kind):
    """The bits that say something about one cell and not the surface: where Tomba turns off a floor by himself."""
    return TURN | TURN_FORWARD | TURN_HOP if kind & FLOOR else EXIT_EDGE


def _rank(rec):
    """Of records that start level: floors and ceilings before walls."""
    return 0 if rec.kind & (WALL_A | WALL_B) else 1


def _height(knots, s):
    for (sa, ya), (sb, yb) in zip(knots, knots[1:]):
        if s <= sb or (sb, yb) == knots[-1]:
            break
    y = ya + (yb - ya) * (min(max(s, sa), sb) - sa) / (sb - sa) if sb > sa else yb
    return max(-32000, min(32000, int(round(y))))


def _bends(points, slack=1.5):
    """The points a line needs to stay within `slack` of all of them."""
    keep, stack = {0, len(points) - 1}, [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (sa, ya), (sb, yb) = points[a], points[b]
        off = [abs(y - (ya + (yb - ya) * (s - sa) / ((sb - sa) or 1))) for s, y in points[a + 1 : b]]
        if off and max(off) > slack:
            n = a + 1 + off.index(max(off))
            keep.add(n)
            stack += [(a, n), (n, b)]
    return [(float(s), int(y)) for s, y in (points[n] for n in sorted(keep))]


class Collision:
    """A whole SCLD, open for changes. Planes are numbered from 1, as the game does."""

    def __init__(self, blob=b""):
        self.planes, self.tail = [], b""
        if not blob:
            return
        parsed = scld_parser.parse_scld(blob)
        starts = [p * 2 for p in parsed.pointers[: parsed.entry_count]]
        for entry in parsed.entries:
            end = min((s for s in starts if s > entry.base), default=len(blob))
            normals = 1 + max((r.normal for r in entry.path), default=-1)
            used = entry.ptr4 + 3 * normals + 3 & ~3
            if not any(blob[used:end]):  # what an edited level's data was filled up to a sector with
                end = min(end, used)
            self.planes.append(Plane.read(blob[entry.base : end], entry))
        if len(self.planes) != parsed.entry_count:
            raise CollisionError(_tr("This level's collision could not be read."))

    def data(self):
        """The file. At least one plane: the game loads the first without asking."""
        if not self.planes:
            raise CollisionError(_tr("The game needs at least one path in a level."))
        if len(self.planes) > MAX_PLANES:
            raise CollisionError(_tr("A level can have at most {0} paths.").format(MAX_PLANES))
        at, pointers, body = 2 + 2 * len(self.planes) + 3 & ~3, [], b""
        for plane in self.planes:
            pointers.append((at + len(body)) // 2)
            body += plane.data()
        if (at + len(body)) // 2 > 0xFFFF:
            raise CollisionError(_tr("This level does not have enough space for this much "
                                     "collision."))
        body += bytes(-len(body) % 4)  # the files of a level start on whole words
        return struct.pack(f"<{len(pointers) + 1}H", len(self.planes), *pointers).ljust(at, b"\0") + body

    def copy(self):
        """Another one to try things on."""
        out = Collision()
        for p in self.planes:
            twin = Plane(p.x1, p.z1, p.x2, p.z2, p.start, p.end)
            twin.slope, twin.raw = p.slope, p.raw
            twin.cells = [
                Cell(
                    c.col,
                    c.row,
                    c.flags,
                    c.profile,
                    [Rec(r.kind, r.pos, r.rise, r.normal) for r in c.records],
                    c.raw,
                    c.link,
                )
                for c in p.cells
            ]
            out.planes.append(twin)
        return out

    def add(self, plane):
        """Its number."""
        free = next((n for n, p in enumerate(self.planes) if p.x1 == FAR), None)
        if free is not None:
            self.planes[free] = plane
            return free + 1
        if len(self.planes) >= MAX_PLANES:
            raise CollisionError(_tr("A level can have at most {0} paths.").format(MAX_PLANES))
        self.planes.append(plane)
        return len(self.planes)

    def used_by_switches(self, number):
        """The planes with a switch or a step onto plane `number`."""
        return [
            n
            for n, p in enumerate(self.planes, 1)
            if n != number
            and any(
                c.flags & LINKS == REDIRECT
                and c.flags & 0xFF == number
                or c.link
                and any(row[0] & 0xFF == number for row in c.link[2])
                for c in p.cells
            )
        ]

    def remove(self, number):
        """Take a plane out, and the ways onto it. The rest keep their numbers, which arrivals and objects refer to."""
        for p in self.planes:
            for switch in [s for s in p.switch_list() if s.dest == number]:
                if switch.way == "auto":
                    p.no_turn("end" if switch.s > p.length / 2 else "start")
                else:
                    p.drop_switch(switch)
            for end in ("start", "end"):
                if getattr(p, end) == number:
                    self.set_link(p, end, 0)
        if number == len(self.planes):
            self.planes.pop()
            while self.planes and self.planes[-1].x1 == FAR:
                self.planes.pop()
        else:
            self.planes[number - 1] = Plane.new(FAR, FAR, FAR + 64, FAR)

    def join(self, number, end, other, press=True, back=True, how="walk"):
        """The "start" or "end" of path `number` meets path `other` somewhere along it: Up or Down there leads
        onto `number` (`press`), and walking off `number` leads back (`back`)."""
        plane, main = self.planes[number - 1], self.planes[other - 1]
        x, z = (plane.x1, plane.z1) if end == "start" else (plane.x2, plane.z2)
        s = main.s_of(x, z)
        if not -64 < s < main.length + 64 or math.dist(main.at(s), (x, z)) > 200:
            raise CollisionError(_tr("The two paths don't meet at this point."))
        if press:
            y = next(
                (
                    k[1]
                    for strip in plane.strips()
                    if strip.role == "floor"
                    for k in (strip.knots[0 if end == "start" else -1],)
                ),
                None,
            )
            away = main.side_of(*plane.at(plane.length / 2))
            floors = [
                _height(f.knots, s)
                for f in main.strips()
                if f.role == "floor" and f.knots[0][0] <= s <= f.knots[-1][0]
            ]
            height = min(floors, key=lambda f: abs(f - y)) if y is not None and len(floors) > 1 else None
            main.add_switch(s, away, number, plane, how, height)
        if back:
            plane.turn(end, other, main)

    @staticmethod
    def set_link(plane, end, number):
        """What is past the "start" or "end" of a plane; 0 stops the walker there."""
        if getattr(plane, end) == number:
            return
        setattr(plane, end, number)
        if plane.raw is not None:  # two bytes of the header, the rest can stay
            raw = bytearray(plane.raw)
            raw[10], raw[11] = plane.start, plane.end
            plane.raw = bytes(raw)

    def shown(self):
        """[(number, plane)] without the stubs of removed ones."""
        return [(n, p) for n, p in enumerate(self.planes, 1) if p.x1 != FAR]

    def entries(self):
        """What scld_parser makes of it, for the views that draw collision."""
        return (
            [e for e in scld_parser.parse_scld(self.data()).entries if e.xxx1 != FAR] if self.planes else []
        )


def check(blob):
    """Read a file back the way the game walks it: [] or what is wrong with it."""
    wrong = []
    for entry in scld_parser.parse_scld(blob).entries:
        cells = {(c.col, c.row) for c in entry.cells()}
        by_x, _slope = gradient(entry.xxx1, entry.yyy1, entry.xxx2, entry.yyy2)
        slope = entry.unkn - 0x10000 if entry.unkn & 0x8000 else entry.unkn
        a1, a2, b1 = (entry.xxx1, entry.xxx2, entry.yyy1) if by_x else (entry.yyy1, entry.yyy2, entry.xxx1)
        ox, oz = entry.origin
        for a in range(min(a1, a2), max(a1, a2) + 1):
            b = b1 + ((a - a1) * slope >> 14)
            x, z = (a, b) if by_x else (b, a)
            if ((x - ox) >> 6, (z - oz) >> 6) not in cells:
                wrong.append(f"plane {entry.index + 1}: no cell at {x}, {z}")
                break
        for slot in geometry(entry).slots:
            rows = [entry.path[r] for r in range(slot.first, slot.first + slot.count)]
            bottoms = [max(r.pos, r.pos + r.elevation) for r in rows]
            if bottoms != sorted(bottoms, reverse=True):
                wrong.append(f"plane {entry.index + 1}: cell {slot.col},{slot.row} out of order")
            if not slot.flags & 8 and slot.profile & 0xFF == 63:
                wrong.append(f"plane {entry.index + 1}: cell {slot.col},{slot.row} divides by zero")
    return wrong
