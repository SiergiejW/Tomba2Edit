"""The collision editor's work: the paths being edited, what is picked, undo, and the level's ground.

No widgets here. The two views of gui/level/collision/collision_views.py draw this and send it what the mouse does,
both in the terms of formats/level_collision/scld_edit.py: a path, how far along it (s) and a height (y down).
"""

from dataclasses import dataclass
import math

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal

from formats.level_collision import surfaces
from formats.level_collision.scld_edit import (
    Collision,
    CollisionError,
    Plane,
    Strip,
    Switch,
    Wall,
    _bends,
    _height,
)
from formats.level_collision.scld_geometry import CEILING, FLOOR
from formats.level_collision.scld_parser import CELL
from gui.i18n import tr as _tr

UNDO = 100
STEP = 160  # a rise the ground may take between two points and still be the same ground
FLAT = 6  # largest distance of the ground from a straight line before another point is added
WALL = 400  # a wall made out of a floor
DEEP = 400  # under a pit or a sea with no bottom: a floor closer than this is in the way
REACH = 700  # a segment made with the + is this long, and its end finds ground this far up or down
CLEAR = 64  # a crossroad keeps this far from other switches: it takes two cells
BLOCK = 192  # a wall for both sides is this thick: the game's walls are three cells deep


@dataclass
class Spot:
    """A place an end of a new path can go: a free point, an `end` of path `number`, or its "middle"."""

    x: float
    y: float
    z: float
    number: int = 0
    end: str = ""


class Ground:
    """The level's mesh, asked for heights."""

    def __init__(self, vertices, faces):
        """`vertices` in the viewer's axes (z, -y, x), in the game's units."""
        v = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
        self.points = np.stack([v[:, 2], -v[:, 1], v[:, 0]], axis=1)[
            np.asarray(faces, dtype=np.int64).reshape(-1, 3)
        ]
        flat = self.points[:, :, (0, 2)]
        self.low, self.high = (
            (flat.min(axis=1), flat.max(axis=1)) if len(flat) else (np.zeros((0, 2)), np.zeros((0, 2)))
        )

    def near(self, x0, z0, x1, z1):
        """Only what is over or under this box."""
        out = Ground.__new__(Ground)
        keep = ((self.high >= (min(x0, x1), min(z0, z1))) & (self.low <= (max(x0, x1), max(z0, z1)))).all(
            axis=1
        )
        out.points, out.low, out.high = self.points[keep], self.low[keep], self.high[keep]
        return out

    def heights(self, x, z):
        """Every y of the mesh at a map point, from the highest."""
        found = self.points[((self.low <= (x, z)) & (self.high >= (x, z))).all(axis=1)]
        if not len(found):
            return []
        a, b, c = found[:, 0], found[:, 1], found[:, 2]
        d = (b[:, 2] - c[:, 2]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 2] - c[:, 2])
        with np.errstate(divide="ignore", invalid="ignore"):
            u = ((b[:, 2] - c[:, 2]) * (x - c[:, 0]) + (c[:, 0] - b[:, 0]) * (z - c[:, 2])) / d
            v = ((c[:, 2] - a[:, 2]) * (x - c[:, 0]) + (a[:, 0] - c[:, 0]) * (z - c[:, 2])) / d
        on = (np.abs(d) > 1e-6) & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        y = u * a[:, 1] + v * b[:, 1] + (1 - u - v) * c[:, 1]
        return sorted(float(h) for h in y[on])

    def at(self, x, z, near, reach=STEP):
        """The height of the ground closest to `near`, or None."""
        found = min(self.heights(x, z), key=lambda y: abs(y - near), default=None)
        return found if found is not None and abs(found - near) <= reach else None

    def follow(self, places, first, last=None):
        """[(s, y)] along `places` [(s, x, z)], keeping to the ground walked on; straight over what has none."""
        if not places:
            return []
        area = self.near(
            min(p[1] for p in places),
            min(p[2] for p in places),
            max(p[1] for p in places),
            max(p[2] for p in places),
        )
        length, now, out = places[-1][0] - places[0][0] or 1, first, []
        for s, x, z in places:
            line = first if last is None else first + (last - first) * (s - places[0][0]) / length
            found = area.heights(x, z)
            best = min(found, key=lambda y: min(abs(y - now), abs(y - line) + STEP / 2), default=None)
            if best is None or abs(best - now) > STEP and abs(best - line) > STEP:
                best = now if last is None else line
            out.append((s, best))
            now = best
        return out

    def slice(self, x1, z1, x2, z2):
        """[((s, y), (s, y))] where the mesh meets the upright plane over a line."""
        length = math.hypot(x2 - x1, z2 - z1)
        if not length or not len(self.points):
            return []
        hx, hz = (x2 - x1) / length, (z2 - z1) / length
        p = self.near(x1, z1, x2, z2).points
        if not len(p):
            return []
        s = (p[:, :, 0] - x1) * hx + (p[:, :, 2] - z1) * hz
        off = (p[:, :, 0] - x1) * -hz + (p[:, :, 2] - z1) * hx
        out = []
        for sides, along, high in zip(off, s, p[:, :, 1]):
            cut = []
            for i, j in ((0, 1), (1, 2), (2, 0)):
                if (sides[i] > 0) != (sides[j] > 0):
                    t = sides[i] / (sides[i] - sides[j])
                    cut.append(
                        (
                            float(along[i] + (along[j] - along[i]) * t),
                            float(high[i] + (high[j] - high[i]) * t),
                        )
                    )
            if len(cut) == 2 and max(cut[0][0], cut[1][0]) >= 0 and min(cut[0][0], cut[1][0]) <= length:
                out.append((cut[0], cut[1]))
        return out


class Doc(QObject):
    changed = pyqtSignal()  # the paths
    picked = pyqtSignal()  # what is picked, the tool, or a line being drawn
    said = pyqtSignal(str)  # something for the status line

    def __init__(self, blob, area, ground, new_level=False):
        super().__init__()
        self.collision, self.area, self.ground, self.new_level = Collision(blob), area, ground, new_level
        self.saved = self.collision.data() if self.collision.planes else b""
        self.number, self.thing, self.knot = 0, None, None
        self.end = None  # "start" or "end" if one end of the path is picked
        self.tool = "select"
        self.snap, self.parts = True, 0  # points per new segment; 0 as many as the ground needs
        self.surface = next(iter(surfaces.known(area)))
        self.layer = next((s for s in surfaces.known(area) if surfaces.passes(s.top | FLOOR)), None)
        self.wall_side, self.how = 0, "walk"  # 0 is a wall for both sides
        self.start = None  # (path, s) where a new level begins
        self.start_changed = False
        self.draft = None  # the first Spot of a path, or [(s, y), ...] on the picked one
        self.live = None  # the dragged object, drawn instead of the original
        self.undone, self.done, self._things = [], [], {}

    # --- looking ----------------------------------------------------------

    @property
    def plane(self):
        planes = self.collision.planes
        return (
            planes[self.number - 1]
            if 0 < self.number <= len(planes)
            and planes[self.number - 1] in [p for _n, p in self.collision.shown()]
            else None
        )

    def things(self, number=None):
        """(strips, walls, switches) of a path."""
        number = number or self.number
        if number not in self._things:
            plane = self.collision.planes[number - 1]
            self._things[number] = plane.strips(), plane.walls(), plane.switch_list()
        return self._things[number]

    @property
    def dirty(self):
        return (
            self.start_changed
            or bool(self.done)
            and (self.collision.data() if self.collision.planes else b"") != self.saved
        )

    def common_ground(self):
        """The kind bits most floors of the level have."""
        count = {}
        for number, _plane in self.collision.shown():
            for strip in self.things(number)[0]:
                if (
                    strip.role == "floor"
                    and not surfaces.passes(strip.kind)
                    and surfaces.find(self.area, strip.kind)
                ):
                    top = strip.kind & surfaces.TOP
                    count[top] = count.get(top, 0) + len(strip.parts)
        return max(count, key=count.get, default=0) if count else 0

    def y_at(self, number, s, near=None):
        """The floor of a path at `s`: the one closest to `near`, else the highest."""
        found = [
            _height(f.knots, s)
            for f in self.things(number)[0]
            if f.role == "floor"
            and not surfaces.passes(f.kind)
            and f.knots[0][0] - 2 <= s <= f.knots[-1][0] + 2
        ]
        return min(found, key=lambda y: abs(y - near) if near is not None else y, default=None)

    def end_spot(self, number, end, near=None):
        plane = self.collision.planes[number - 1]
        s = 0.0 if end == "start" else plane.length
        x, z = (plane.x1, plane.z1) if end == "start" else (plane.x2, plane.z2)
        y = self.y_at(number, s, near)
        if y is None:
            y = min((k[1] for t in self.things(number)[0] for k in t.knots), default=0)
        return Spot(x, y, z, number, end)

    def joint(self, number, end):
        """[(path, end)] of the ends that meet at this one and are linked."""
        plane, out = self.collision.planes[number - 1], [(number, end)]
        other = getattr(plane, end)
        if 0 < other <= len(self.collision.planes):
            back = "end" if end == "start" else "start"
            neighbour, here, there = (
                self.collision.planes[other - 1],
                self.end_spot(number, end),
                self.end_spot(other, back),
            )
            if getattr(neighbour, back) == number and math.dist((here.x, here.z), (there.x, there.z)) <= 4:
                out.append((other, back))
        return out

    def chain(self, number):
        """Every path linked end to end with this one."""
        found, todo = [], [number]
        while todo:
            n = todo.pop()
            if n in found or not 0 < n <= len(self.collision.planes):
                continue
            found.append(n)
            todo += [other for end in ("start", "end") for other, _e in self.joint(n, end)]
        return found

    # --- picking ----------------------------------------------------------

    def pick(self, number, thing=None, knot=None, end=None):
        self.number, self.thing, self.knot, self.end, self.live = number, thing, knot, end, None
        self.picked.emit()

    def use(self, tool):
        self.tool, self.draft, self.live = tool, None, None
        self.picked.emit()

    def _nearest(self, like):
        """What the changed path has where `like` was."""
        if like is None or self.plane is None:
            return None
        strips, walls, switches = self.things()
        if isinstance(like, Strip):
            middle = (like.knots[0][0] + like.knots[-1][0]) / 2
            y = _height(like.knots, middle)
            same = [
                t for t in strips if t.role == like.role and t.knots[0][0] - 2 <= middle <= t.knots[-1][0] + 2
            ]
            return min(
                same,
                key=lambda t: abs(_height(t.knots, middle) - y) + (t.kind != like.kind) * 64,
                default=None,
            )
        if isinstance(like, Wall):
            return min(
                walls,
                key=lambda t: abs(t.s - like.s)
                + abs(t.low - like.low)
                + abs(t.high - like.high)
                + 1000 * (t.against != like.against),
                default=None,
            )
        return min(switches, key=lambda t: abs(t.s - like.s) + 1000 * (t.way != like.way), default=None)

    # --- changing ---------------------------------------------------------

    def change(self, work):
        """Run `work()` as one step to undo. It returns what should be picked, or None for what was."""
        before = self.collision.copy(), self.number, self.start, self.start_changed
        spot = (
            self.thing.knots[self.knot] if self.knot is not None and isinstance(self.thing, Strip) else None
        )
        try:
            made = work()
            if self.collision.planes:
                self.collision.data()
        except CollisionError as exc:
            self.collision, self.number, self.start, self.start_changed = before
            self._things.clear()
            self.thing, self.live = self._nearest(self.thing), None
            self.changed.emit()
            self.said.emit(str(exc))
            return False
        self.done = (self.done + [before])[-UNDO:]
        self.undone.clear()
        self._refresh(made, spot)
        return True

    def _refresh(self, like=None, spot=None):
        self._things.clear()
        self.live = None
        self.thing = self._nearest(like if like is not None else self.thing)
        self.knot = None
        if spot is not None and isinstance(self.thing, Strip):
            self.knot = min(range(len(self.thing.knots)), key=lambda n: math.dist(self.thing.knots[n], spot))
        if self.plane is None:
            self.number = 0
        self.changed.emit()
        self.picked.emit()

    def _swap(self, out, back):
        if not out:
            return
        back.append((self.collision, self.number, self.start, self.start_changed))
        self.collision, self.number, self.start, self.start_changed = out.pop()
        self.draft = None
        self._refresh()

    def undo(self):
        self._swap(self.done, self.undone)

    def redo(self):
        self._swap(self.undone, self.done)

    # --- a new path -------------------------------------------------------

    def heights_for(self, plane, first, last):
        """The points of a new floor from height `first` to `last`, as many as asked for."""
        stops = plane.stops()
        places = [(s, *plane.at(s)) for s in stops]
        line = (
            self.ground.follow(places, first, last)
            if self.snap
            else [(s, first + (last - first) * s / (plane.length or 1)) for s in stops]
        )
        line[0], line[-1] = (0.0, first), (plane.length, last)
        if not self.parts:
            return _bends(line, FLAT)
        wanted = [plane.length * n / self.parts for n in range(self.parts + 1)]
        taken = sorted({min(range(len(line)), key=lambda n: abs(line[n][0] - s)) for s in wanted})
        return [(line[n][0], int(round(line[n][1]))) for n in taken]

    def plan(self, a, b, eye=None):
        """(plane, whether it runs from `a`, its floor's points) of a path between two spots.

        A path is seen from its right, so one that continues another keeps to its direction, and a new one
        turns its right side to `eye`, the (x, z) of the camera."""
        forward = True
        if a.end in ("start", "end"):
            forward = a.end == "end"
        elif b.end in ("start", "end"):
            forward = b.end == "start"
        elif eye is not None:
            forward = (b.x - a.x) * (eye[1] - a.z) - (b.z - a.z) * (eye[0] - a.x) <= 0
        one, two = (a, b) if forward else (b, a)
        plane = Plane.new(*(int(round(v)) for v in (one.x, one.z, two.x, two.z)))
        return plane, forward, self.heights_for(plane, one.y, two.y)

    def add_path(self, a, b, eye=None):
        """The path from Spot `a` to `b`, joined to what they are on. Returns the Spot to go on from, or None."""
        made = []

        def work():
            first = not self.collision.planes
            plane, forward, knots = self.plan(a, b, eye)
            strip = plane.add_strip(self.surface.top | FLOOR, knots)
            number = self.collision.add(plane)
            self._things.clear()
            for spot, end in ((a, "start" if forward else "end"), (b, "end" if forward else "start")):
                self._attach(number, end, spot)
            if self.new_level and (first or self.start is None):
                self.start, self.start_changed = (number, 30.0 if forward else plane.length - 30), True
            made.append((number, "end" if forward else "start"))
            self.number = number
            return strip

        if not self.change(work):
            return None
        return self.end_spot(*made[0], near=b.y)

    def _attach(self, number, end, spot):
        """Join one end of a path to the spot it was drawn on."""
        if not spot.number:
            return
        plane, other = self.collision.planes[number - 1], self.collision.planes[spot.number - 1]
        if spot.end != "middle" and spot.end != end and not getattr(other, spot.end):
            Collision.set_link(plane, end, spot.number)
            Collision.set_link(other, spot.end, number)
        else:
            self.collision.join(number, end, spot.number, how=self.how)

    # --- on the picked path -----------------------------------------------

    def fit(self, s, y, reach=STEP):
        """A point of the picked path, on the ground if that is close."""
        plane = self.plane
        s = max(0.0, min(plane.length, s))
        if self.snap:
            found = self.ground.at(*plane.at(s), y, reach)
            y = y if found is None else found
        return s, int(round(y))

    def draw_strip(self, knots, kind):
        def work():
            if (
                kind & FLOOR
                and self.snap
                and len(knots) == 2
                and not surfaces.passes(kind)
                and self.parts != 1
            ):
                return self.plane.add_strip(kind, self._between(*sorted(knots)))
            return self.plane.add_strip(kind, knots)

        return self.change(work)

    def _between(self, a, b):
        stops = [a[0]] + [s for s in self.plane.stops() if a[0] + 1 < s < b[0] - 1] + [b[0]]
        line = (
            self.ground.follow([(s, *self.plane.at(s)) for s in stops], a[1], b[1])
            if self.snap
            else [(s, a[1] + (b[1] - a[1]) * (s - a[0]) / ((b[0] - a[0]) or 1)) for s in stops]
        )
        line[0], line[-1] = a, b
        if not self.parts:
            return _bends(line, FLAT)
        taken = sorted(
            {
                min(range(len(line)), key=lambda n: abs(line[n][0] - a[0] - (b[0] - a[0]) * k / self.parts))
                for k in range(self.parts + 1)
            }
        )
        return [(line[n][0], int(round(line[n][1]))) for n in taken]

    def draw_wall(self, s, low, high):
        def work():
            walls = [
                self.plane.add_wall(s, low, high, against)
                for against in ((1, -1) if not self.wall_side else (self.wall_side,))
            ]
            if len(walls) > 1:  # a block: the other side of the same cells
                far = min(self.plane.length, walls[0].s + BLOCK)
                walls[1] = self.plane.change_wall(walls[1], s=far)
            return walls[0]

        return self.change(work)

    def draw_layer(self, a, b, layer=None):
        """Water, snow or a pit between two places, level at the first one's height."""
        layer = layer or self.layer
        (s0, y), (s1, _y) = a, b

        def work():
            dug = surfaces.falls_in(layer) and self._dig(min(s0, s1), max(s0, s1), y, layer)
            strip = self.plane.add_strip(layer.top | FLOOR, [(s0, y), (s1, y)])
            if layer.bed is not None and not dug:
                self._beds(strip, layer.bed)
            return strip

        return self.change(work)

    def _dig(self, s0, s1, y, layer):
        """Take away the floor that would keep him from falling into `layer`; water gets a bottom and sides."""
        plane, cut = self.plane, False
        for strip in plane.strips():
            if strip.role != "floor" or surfaces.passes(strip.kind):
                continue
            a, b = max(s0, strip.knots[0][0]), min(s1, strip.knots[-1][0])
            if b - a < 1 or not y - 100 <= _height(strip.knots, (a + b) / 2) < y + (layer.depth or DEEP):
                continue
            knots, kind, cut = strip.knots, strip.kind, True
            plane.remove(strip)
            for lo, hi in ((knots[0][0], a), (b, knots[-1][0])):
                if hi - lo >= 64:
                    inside = [k for k in knots if lo < k[0] < hi]
                    plane.add_strip(kind, [(lo, _height(knots, lo)), *inside, (hi, _height(knots, hi))])
        if not cut:
            return False
        if layer.bed is not None:
            plane.add_strip(layer.bed | FLOOR, [(s0, y + layer.depth), (s1, y + layer.depth)])
            for s, against in ((s0, -1), (s1, 1)):
                if 64 < s < plane.length - 64:
                    plane.add_wall(s, y + layer.depth, y, against)
        self.said.emit(_tr("The floor was opened there. Undo restores it."))
        return True

    def _beds(self, strip, top, only=None):
        """Give the floor right under a layer its kind."""
        for cell, rec in strip.parts:
            under = [
                r
                for r in cell.records
                if r.kind & FLOOR
                and r is not rec
                and not surfaces.passes(r.kind)
                and r.pos + r.rise / 2 >= rec.pos
            ]
            if under:
                bed = min(under, key=lambda r: r.pos)
                if only is None or bed.kind & surfaces.TOP == only:
                    bed.kind = bed.kind & ~surfaces.TOP | top
        self.plane.touch()

    def remove(self):
        """Delete the selection: a point, surface, wall or switch, otherwise the whole path."""
        plane, thing = self.plane, self.thing
        if plane is None:
            return False
        if self.knot is not None and isinstance(thing, Strip) and len(thing.knots) > 2:
            knots = [k for n, k in enumerate(thing.knots) if n != self.knot]
            self.knot = None
            return self.change(lambda: plane.change_strip(thing, knots=knots))

        def work():
            if isinstance(thing, Switch):
                (
                    plane.no_turn("end" if thing.s > plane.length / 2 else "start")
                    if thing.way == "auto"
                    else plane.drop_switch(thing)
                )
            elif thing is not None:
                layer = surfaces.find(self.area, thing.kind) if isinstance(thing, Strip) else None
                if layer and layer.bed is not None:
                    self._beds(thing, self.common_ground(), layer.bed)
                plane.remove(thing)
            else:
                self.collision.remove(self.number)
                if self.start and self.start[0] == self.number:
                    self.start = None
                self.number = 0
            self.thing = self.knot = None

        return self.change(work)

    def clear(self):
        def work():
            self.collision, self.start, self.number, self.thing, self.knot = Collision(), None, 0, None, None

        return self.change(work)

    def set_knot(self, strip, n, s, y):
        """Knot `n` moved. Its neighbours stay, so it cannot pass them."""
        knots = list(strip.knots)
        low = knots[n - 1][0] + 1 if n else 0.0
        high = knots[n + 1][0] - 1 if n + 1 < len(knots) else self.plane.length
        s = max(low, min(high, self.plane.stop_near(s)))
        knots[n] = s, int(round(y))
        return knots

    def carried(self, dx, dy, dz, snap=False):
        """The new value of `live` when the picked point, surface or wall is moved by that much.
        They stay on the path. If the whole path is one surface, the path moves sideways with it.
        """
        thing, plane, (hx, hz) = self.thing, self.plane, self.plane.heading
        # the point of the path at that distance along the pulled axis
        along = (
            dx / hx
            if dx and not dz and abs(hx) > 0.1
            else dz / hz if dz and not dx and abs(hz) > 0.1 else dx * hx + dz * hz
        )
        if isinstance(thing, Wall):
            low, high = thing.low, thing.high
            if self.knot in (None, 0):
                low = int(round(low + dy))
            if self.knot in (None, 1):
                high = int(round(high + dy))
            if low - high < 8:
                return None
            return (
                "wall",
                thing,
                {
                    "s": plane.stop_near(max(0.0, min(plane.length, thing.s + along))),
                    "low": low,
                    "high": high,
                },
            )
        if self.knot is not None:
            s, y = thing.knots[self.knot][0] + along, thing.knots[self.knot][1] + dy
            if snap and thing.role == "floor" and not surfaces.passes(thing.kind):
                found = self.ground.at(*plane.at(max(0.0, min(plane.length, s))), y)
                y = y if found is None else found
            return "strip", thing, self.set_knot(thing, self.knot, s, y)
        first, last = thing.knots[0][0], thing.knots[-1][0]
        if (dx or dz) and first < 2 and last > plane.length - 2:
            middle = self.middle(self.number)
            return "handle", (self.number, "middle"), (middle.x + dx, middle.y + dy, middle.z + dz)
        along = max(-first, min(plane.length - last, along))
        return (
            "strip",
            thing,
            [(plane.stop_near(s + along) if along else s, int(round(y + dy))) for s, y in thing.knots],
        )

    def add_knot(self, strip, s):
        s = self.plane.stop_near(s)
        if any(abs(k[0] - s) < 2 for k in strip.knots):
            return False
        knots = sorted(strip.knots + [(s, _height(strip.knots, s))])
        if self.snap and strip.role == "floor":
            s, y = self.fit(*next(k for k in knots if k[0] == s))
            knots = [(s, y) if k[0] == s else k for k in knots]
        self.thing, self.knot = Strip(strip.kind, knots, strip.parts), next(
            n for n, k in enumerate(knots) if k[0] == s
        )
        self.picked.emit()  # a point on a straight line lasts until it is moved or something else is picked
        return True

    def reshape(self, strip, knots):
        return self.change(lambda: self.plane.change_strip(strip, knots=knots))

    def subdivide(self, strip, parts):
        """Evenly spaced points along a surface, with unchanged heights."""
        a, b = strip.knots[0][0], strip.knots[-1][0]
        places = sorted({a, b, *(self.plane.stop_near(a + (b - a) * n / parts) for n in range(1, parts))})
        knots = [(s, _height(strip.knots, s)) for s in places if a <= s <= b]
        self.thing, self.knot = Strip(strip.kind, knots, strip.parts), None
        self.picked.emit()

    def to_ground(self, strips):
        """Put floors on the level's mesh."""
        plane = self.plane

        def work():
            last = None
            for strip in strips:
                stops = (
                    [strip.knots[0][0]]
                    + [s for s in plane.stops() if strip.knots[0][0] + 1 < s < strip.knots[-1][0] - 1]
                    + [strip.knots[-1][0]]
                )
                line = []
                for s in stops:
                    y = _height(strip.knots, s)
                    found = self.ground.at(*plane.at(s), y, 2 * STEP)
                    line.append((s, y if found is None else found))
                last = plane.change_strip(strip, knots=_bends(line, FLAT))
            return last

        return self.change(work)

    def active_to_ground(self):
        """Put what is picked on the level's mesh: a point, a surface, a wall's foot, an end, or the path's floors."""
        plane, thing, knot = self.plane, self.thing, self.knot
        if plane is None:
            return False
        if isinstance(thing, Strip):
            if thing.role == "slope" or surfaces.passes(thing.kind):
                self.said.emit(_tr("Only floors, ceilings, walls and path ends can be placed on the geometry."))
                return False
            if knot is None:
                return self.to_ground([thing])
            s, y = thing.knots[knot]
        elif isinstance(thing, Wall):
            s, y = thing.s, thing.low
        elif self.end and thing is None:
            s, y = (0.0 if self.end == "start" else plane.length), self.end_spot(self.number, self.end).y
        elif thing is None:
            return self.to_ground(
                [t for t in self.things()[0] if t.role == "floor" and not surfaces.passes(t.kind)]
            )
        else:
            self.said.emit(_tr("Only floors, ceilings, walls and path ends can be placed on the geometry."))
            return False
        x, z = plane.at(s)
        found = self.ground.at(x, z, y, REACH)
        if found is None:
            self.said.emit(_tr("There is no geometry above or below it."))
            return False
        found = int(round(found))
        if isinstance(thing, Strip):
            return self.reshape(thing, [(s, found) if n == knot else k for n, k in enumerate(thing.knots)])
        if isinstance(thing, Wall):
            return self.change(
                lambda: plane.change_wall(thing, low=found, high=thing.high + found - thing.low)
            )
        return self.place(self.number, self.end, (x, found, z))

    def turn_into(self, role):
        """The picked surface or wall as something else."""
        plane, thing = self.plane, self.thing
        bit = {"floor": FLOOR, "ceiling": CEILING}.get(role)

        def work():
            if isinstance(thing, Strip) and bit:
                top = self.common_ground() if role == "floor" else 0
                return plane.change_strip(thing, kind=bit | top)
            if isinstance(thing, Strip):
                s, y = thing.knots[0]
                plane.remove(thing)
                return plane.add_wall(s, y, y - WALL, 1)
            plane.remove(thing)
            far = max(0.0, min(plane.length, thing.s + thing.against * BLOCK))
            y = thing.high if role == "floor" else thing.low
            return plane.add_strip(
                bit | (self.common_ground() if role == "floor" else 0), sorted([(thing.s, y), (far, y)])
            )

        return self.change(work)

    # --- paths and each other ----------------------------------------------

    def middle(self, number):
        """The Spot half way along a path."""
        plane = self.collision.planes[number - 1]
        (x, z), y = plane.at(plane.length / 2), self.y_at(number, plane.length / 2)
        return Spot(x, y if y is not None else self.end_spot(number, "start").y, z, number, "middle")

    def _taken(self, number, end, to):
        """{path: {end: (x, z, how much lower)}} when an end, or the whole path with end "middle",
        is moved to the point `to`. Linked ends move too.
        """
        out, one = {}, self.middle(number) if end == "middle" else self.end_spot(number, end)
        shift = [b - a for a, b in zip((one.x, one.y, one.z), to)]
        for e in ("start", "end") if end == "middle" else (end,):
            for n, f in self.joint(number, e):
                spot = self.end_spot(number, e)
                out.setdefault(n, {})[f] = spot.x + shift[0], spot.z + shift[2], shift[1]
        return out

    def _laid(self, number):
        """Whether a path is still one floor as placed on the ground. Then it also follows the
        ground when it is moved.
        """
        strips, walls, switches = self.things(number)
        if (
            len(strips) != 1
            or strips[0].role != "floor"
            or surfaces.passes(strips[0].kind)
            or walls
            or any(s.way != "auto" for s in switches)
        ):
            return False
        knots, plane = strips[0].knots, self.collision.planes[number - 1]
        return (
            knots[0][0] < 2
            and knots[-1][0] > plane.length - 2
            and (
                len(knots) == 2
                or self.snap
                and [round(s) for s, _y in self.heights_for(plane, knots[0][1], knots[-1][1])]
                == [round(s) for s, _y in knots]
            )
        )

    def _changed_line(self, number, ends):
        """(x1, z1, x2, z2), (lift of the start, of the end), points of its floor if it is laid anew."""
        plane = self.collision.planes[number - 1]
        a, b = ends.get("start", (plane.x1, plane.z1, 0)), ends.get("end", (plane.x2, plane.z2, 0))
        line, floor = [int(round(v)) for v in (*a[:2], *b[:2])], None
        if self._laid(number):
            knots = self.things(number)[0][0].knots
            floor = self.heights_for(
                Plane.new(*line), int(round(knots[0][1] + a[2])), int(round(knots[-1][1] + b[2]))
            )
        return line, (a[2], b[2]), floor

    def moved_shapes(self, number, end, to):
        """[[(x, y, z), ...]] of the floors and ceilings of what `place` would change."""
        out = []
        for n, ends in self._taken(number, end, to).items():
            (x1, z1, x2, z2), lift, floor = self._changed_line(n, ends)
            length = self.collision.planes[n - 1].length or 1
            far = math.dist((x1, z1), (x2, z2)) or 1
            lines = (
                [[(s / far, y) for s, y in floor]]
                if floor
                else [
                    [(s / length, y + lift[0] + (lift[1] - lift[0]) * s / length) for s, y in strip.knots]
                    for strip in self.things(n)[0]
                ]
            )
            out += [[(x1 + (x2 - x1) * t, y, z1 + (z2 - z1) * t) for t, y in line] for line in lines]
        return out

    def place(self, number, end, to):
        """Move an end, or the whole path with end "middle", to the point (x, y, z), together with
        its linked ends.
        """

        def work():
            planes = self.collision.planes
            for n, ends in self._taken(number, end, to).items():
                line, lift, floor = self._changed_line(n, ends)
                old, planes[n - 1] = planes[n - 1], planes[n - 1].moved(*line, planes, lift, floor)
                if self.start and self.start[0] == n:
                    self.start, self.start_changed = (
                        n,
                        self.start[1] * planes[n - 1].length / (old.length or 1),
                    ), True
            if end != "middle":
                self.thing = self.knot = None

        self.end = None if end == "middle" else end
        return self.change(work)

    def move_end(self, number, end, x, z):
        """Take an end somewhere else on the map, with the end linked to it."""
        return self.place(number, end, (x, self.end_spot(number, end).y, z))

    def extend(self, number, end, fork=0):
        """A new path from an end of this one: straight on, or with `fork` 1 towards the viewer and -1 into the
        picture. From its "middle" it is always a fork. Returns the (path, end) to go on from, or None."""
        plane = self.collision.planes[number - 1]
        here = self.middle(number) if end == "middle" else self.end_spot(number, end)
        hx, hz = plane.heading
        if end == "start":
            hx, hz = -hx, -hz
        if fork:
            (rx, rz), turn = (plane.heading[1], -plane.heading[0]), math.sqrt(0.5)
            hx, hz = (hx + rx * fork) * turn, (hz + rz * fork) * turn
        x, z = here.x + hx * REACH, here.z + hz * REACH
        y = self.ground.at(x, z, here.y, REACH / 2) if self.snap else None
        a = Spot(here.x, here.y, here.z, number, "middle" if fork else end)
        # the side a fork is looked at from is the one its path is
        eye = here.x + plane.heading[1] * 1e6, here.z - plane.heading[0] * 1e6
        made = self.add_path(a, Spot(x, here.y if y is None else y, z), eye)
        if made is None:
            return None
        self.pick(made.number)
        return made.number, made.end

    def active_place(self):
        """(s, y) of what is picked on the path: its point, wall, switch or end, else the middle. y may be None."""
        plane, thing = self.plane, self.thing
        near = None
        if isinstance(thing, Strip):
            if self.knot is not None:
                s, near = thing.knots[self.knot]
            else:
                s = (thing.knots[0][0] + thing.knots[-1][0]) / 2
                near = _height(thing.knots, s)
        elif isinstance(thing, Wall):
            s, near = thing.s, thing.low
        elif isinstance(thing, Switch):
            s, near = thing.s, thing.height
        elif self.end:
            s = 0.0 if self.end == "start" else plane.length
        else:
            s = plane.length / 2
        return s, self.y_at(self.number, s, near)

    def crossroad(self):
        """Two new paths that meet the picked one at the active place, one on each side: Up and Down lead to them.

        A cell has one bit for the way he turns, and Down reads it the other way round. So both run in
        the same direction: the one for Up starts at the crossing, the one for Down ends there."""
        main, number = self.plane, self.number
        if main is None:
            return False
        s, y = self.active_place()

        def work():
            if y is None:
                raise CollisionError(_tr("There is no floor at this place of the path."))
            if any(
                min(main.places()[id(c)]) - CLEAR < s < max(main.places()[id(c)]) + CLEAR
                for switch in main.switch_list()
                for c in switch.cells
                if id(c) in main.places()
            ):
                raise CollisionError(_tr("There is already a way to another path here."))
            (x, z), (hx, hz) = main.at(s), main.heading
            here = Spot(x, y, z)
            for side, end in ((1, "start"), (-1, "end")):
                fx, fz = x - hz * REACH * side, z + hx * REACH * side
                fy = self.ground.at(fx, fz, y, REACH / 2) if self.snap else None
                far = Spot(fx, y if fy is None else fy, fz)
                one, two = (here, far) if end == "start" else (far, here)
                plane = Plane.new(*(int(round(v)) for v in (one.x, one.z, two.x, two.z)))
                plane.add_strip(self.surface.top | FLOOR, self.heights_for(plane, one.y, two.y))
                self.collision.join(self.collision.add(plane), end, number, how=self.how)

        return self.change(work)

    def add_segment(self, end):
        """A new segment before ("start") or after ("end") the picked path. At a free end it goes straight on.
        Where another path is linked, that one's near part becomes the new segment."""
        if self.plane is None:
            return False
        joint = self.joint(self.number, end)
        if len(joint) < 2:
            if getattr(self.plane, end):
                self.said.emit(_tr("One of these ends is already connected to another path."))
                return False
            return self.extend(self.number, end) is not None
        (_n, _e), (other, back) = joint

        def work():
            made = self._split(other, back)
            self.number, self.thing, self.knot, self.end = made, None, None, None

        return self.change(work)

    def _split(self, number, end):
        """Cut a path in two. The part at its "start" or "end" gets the new number, which is returned;
        surfaces, walls and switches stay where they are."""
        planes, old = self.collision.planes, self.collision.planes[number - 1]
        size = min(REACH, old.length / 2)
        # only on a line of the old cells, so both parts keep the same cells
        by_x = abs(old.x2 - old.x1) >= abs(old.z2 - old.z1)
        here, there = (old.x1, old.x2) if by_x else (old.z1, old.z2)
        cuts = [
            old.length * abs(line - here) / abs(there - here)
            for line in range(min(here, there) + CELL, max(here, there), CELL)
        ]
        cuts = [s for s in cuts if min(s, old.length - s) >= 128]
        if not cuts:
            raise CollisionError(_tr("The connected path is too short to be divided."))
        target = size if end == "start" else old.length - size
        cut = min(cuts, key=lambda s: abs(s - target))
        x, z = (int(round(v)) for v in old.at(cut))
        first = Plane.new(old.x1, old.z1, x, z, old.start, 0)
        second = Plane.new(x, z, old.x2, old.z2, 0, old.end)
        new = self.collision.add(first if end == "start" else second)
        planes[number - 1] = second if end == "start" else first
        one, two = (new, number) if end == "start" else (number, new)
        Collision.set_link(first, "end", two)
        Collision.set_link(second, "start", one)
        beyond = old.start if end == "start" else old.end
        if 0 < beyond <= len(planes) and getattr(planes[beyond - 1], "end" if end == "start" else "start") == number:
            Collision.set_link(planes[beyond - 1], "end" if end == "start" else "start", new)

        for plane, low, high in ((first, 0.0, cut), (second, cut, old.length)):
            for strip in old.strips():
                a, b = max(low, strip.knots[0][0]), min(high, strip.knots[-1][0])
                if b - a < 32:
                    continue
                inside = [k for k in strip.knots if a < k[0] < b]
                knots = [(a, _height(strip.knots, a)), *inside, (b, _height(strip.knots, b))]
                plane.add_strip(strip.kind, [(s - low, y) for s, y in knots])
            for wall in old.walls():
                if low <= wall.s < high or wall.s >= high == old.length:
                    plane.add_wall(wall.s - low, wall.low, wall.high, wall.against, wall.kind, len(wall.recs))
            for s in old.switch_list():
                if s.way != "auto" and 0 < s.dest <= len(planes) and low <= s.s < high:
                    plane.add_switch(
                        s.s - low, s.way, s.dest, planes[s.dest - 1], s.how, s.height, len(s.cells)
                    )
        for side, dest in old.turns().items():
            if 0 < dest <= len(planes):
                (first if side == "start" else second).turn(side, dest, planes[dest - 1])

        # the ways onto the part with the new number
        part = planes[new - 1]
        for n, p in enumerate(planes, 1):
            for s in p.switch_list():
                at = old.s_of(*p.at(s.s))
                if s.dest != number or n in (new, number) or (at < cut) != (end == "start"):
                    continue
                if s.way == "auto":
                    p.turn("end" if s.s > p.length / 2 else "start", new, part, hop=s.how != "walk")
                else:
                    p.drop_switch(s)
                    p.add_switch(s.s, s.way, new, part, s.how, s.height, len(s.cells))
        if self.start and self.start[0] == number:
            s = self.start[1]
            on = one if s < cut else two
            self.start, self.start_changed = (on, s if s < cut else s - cut), True
        return new

    def reverse(self, number):
        """Reverse a path and all paths connected to it, which shows them from the other side."""

        def work():
            planes = self.collision.planes
            for n in self.chain(number):
                planes[n - 1] = planes[n - 1].reversed(planes)
                if self.start and self.start[0] == n:
                    self.start = n, planes[n - 1].length - self.start[1]
            self.thing = self.knot = None

        return self.change(work)

    def set_link(self, number, end, other):
        """What is past an end, both ways."""

        def work():
            planes, back = self.collision.planes, "end" if end == "start" else "start"
            old = getattr(planes[number - 1], end)
            if 0 < old <= len(planes) and getattr(planes[old - 1], back) == number:
                Collision.set_link(planes[old - 1], back, 0)
            Collision.set_link(planes[number - 1], end, other)
            if other and not getattr(planes[other - 1], back):
                Collision.set_link(planes[other - 1], back, number)

        return self.change(work)

    def connect(self, a, b):
        """Join two places, each (path, s), the way they meet: end to end, an end on a path, or crossing."""
        planes = self.collision.planes
        if a[0] == b[0]:
            self.said.emit(_tr("Select a point on another path."))
            return False

        def end_of(number, s):
            length = planes[number - 1].length
            return "start" if s < min(100, length / 4) else "end" if s > length - min(100, length / 4) else ""

        def work():
            (one, s1), (two, s2) = a, b
            e1, e2 = end_of(one, s1), end_of(two, s2)
            if e1 and e2:
                there = self.end_spot(two, e2)
                here = self.end_spot(one, e1)
                if math.dist((here.x, here.z), (there.x, there.z)) > 600:
                    raise CollisionError(_tr("These ends are too far apart. Drag one onto the other first."))
                if getattr(planes[one - 1], e1) or getattr(planes[two - 1], e2):
                    raise CollisionError(_tr("One of these ends is already connected to another "
                                             "path."))
                if e1 == e2:  # they point at each other: turn the one without another neighbour
                    n = min((one, two), key=lambda n: len(self.chain(n)))
                    for m in self.chain(n):
                        planes[m - 1] = planes[m - 1].reversed(planes)
                    self._things.clear()
                    flip = {"start": "end", "end": "start"}
                    e1, e2 = (flip[e1], e2) if n == one else (e1, flip[e2])
                p = planes[one - 1]
                if (here.x, here.z) != (there.x, there.z):
                    planes[one - 1] = p.moved(
                        *(
                            (there.x, there.z, p.x2, p.z2)
                            if e1 == "start"
                            else (p.x1, p.z1, there.x, there.z)
                        ),
                        planes,
                    )
                Collision.set_link(planes[one - 1], e1, two)
                Collision.set_link(planes[two - 1], e2, one)
            elif e1 or e2:
                (n, e), (main, s) = ((one, e1), (two, s2)) if e1 else ((two, e2), (one, s1))
                self.collision.join(n, e, main, how=self.how)
            else:
                here, there = planes[one - 1].at(s1), planes[two - 1].at(s2)
                if math.dist(here, there) > 200:
                    raise CollisionError(_tr("The two paths don't meet at this point."))
                for n, s, other in ((one, s1, two), (two, s2, one)):
                    p, q = planes[n - 1], planes[other - 1]
                    far = q.at(0 if q.s_of(*p.at(s)) > q.length / 2 else q.length)
                    p.add_switch(s, p.side_of(*far), other, q, self.how)

        return self.change(work)

    def set_switch(self, switch, way=None, dest=None, how=None):
        """The same switch with something about it changed."""
        way, dest, how = way or switch.way, dest or switch.dest, how or switch.how
        planes, plane = self.collision.planes, self.plane

        def work():
            if switch.way == "auto":
                plane.no_turn("end" if switch.s > plane.length / 2 else "start")
            else:
                plane.drop_switch(switch)
            if way == "auto":
                plane.turn(
                    "end" if switch.s > plane.length / 2 else "start",
                    dest,
                    planes[dest - 1],
                    hop=how != "walk",
                )
                return next(s for s in plane.switch_list() if s.way == "auto")
            return plane.add_switch(
                switch.s, way, dest, planes[dest - 1], how, switch.height, max(2, len(switch.cells))
            )

        return self.change(work)
