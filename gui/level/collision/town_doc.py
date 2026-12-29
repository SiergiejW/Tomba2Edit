"""The town collision editor's work: the planes being edited, what is picked, undo, and the ground.

No widgets here. gui/level/collision/town_editor.py draws this and sends it what the mouse does, in the terms of
formats/level_collision/town_edit.py.
"""

import math
from dataclasses import replace

from PyQt6.QtCore import QObject, pyqtSignal

from formats.level_collision import town_collision, town_edit
from formats.level_collision.town_edit import DOOR, FENCE, FENCED, STAIRS, WALL, WALL_DROP, TownError
from gui.i18n import tr as _tr

UNDO = 100
NEAR = 40  # a corner this close to another goes onto it
REACH = 600  # how long what a + adds is
RISE = 300  # and how high its stairs go
GROUND = 200  # how far up or down a new point finds ground


class TownDoc(QObject):
    changed = pyqtSignal()
    picked = pyqtSignal()
    said = pyqtSignal(str)

    def __init__(self, overlay, exe, ground_of, new=False):
        """`ground_of(set)` is the level's mesh there, a gui.level.collision.collision_doc.Ground."""
        super().__init__()
        self.overlay, self.exe, self._ground_of, self.new = overlay, exe, ground_of, new
        self.sets = town_edit.read(overlay)
        self.whole = [town_collision.whole(overlay, d) for d in town_collision.find(overlay)]
        self.names, self.doors = town_edit.names(self.sets), town_edit.doors(self.sets)
        self.number = 0  # the set on screen: the streets, or the rooms
        self.index = None  # the plane that is picked
        self.part = "whole", 0  # or ("side", k), ("corner", k): what of it the arrows move
        self.tool, self.draft = "select", []
        self.width, self.depth, self.fence, self.snap = 320, 96, True, True
        self.start = None  # (x, y, z) Tomba stands at when a new level opens
        self.live = None  # points of the picked plane while it is dragged
        self.done, self.undone = [], []
        self._grounds, self._open = {}, None
        self.saved = self._state()

    # --- what there is -------------------------------------------------------

    @property
    def shapes(self):
        return self.sets[self.number]

    @property
    def shape(self):
        return self.shapes[self.index] if self.index is not None and self.index < len(self.shapes) else None

    @property
    def ground(self):
        if self.number not in self._grounds:
            self._grounds[self.number] = self._ground_of(self.number)
        return self._grounds[self.number]

    @property
    def dirty(self):
        return self._state() != self.saved

    def _state(self):
        return [list(shapes) for shapes in self.sets], list(self.whole), self.start

    def open_edges(self):
        """The edges of floors made here that he can walk off into nothing."""
        if self._open is None:
            self._open = town_edit.free_edges(self.shapes, [s for s in self.shapes if not s.raw])
        return self._open

    def height(self, x, z, near):
        """The mesh there, if some is close to `near`."""
        found = self.ground.at(x, z, near, GROUND) if self.snap else None
        return near if found is None else found

    # --- changing it -----------------------------------------------------------

    def pick(self, index, part=("whole", 0)):
        self.index, self.part, self.live = index, part, None
        self.picked.emit()

    def use(self, tool):
        self.tool, self.draft, self.live = tool, [], None
        self.picked.emit()

    def show_set(self, number):
        if number != self.number and 0 <= number < len(self.sets):
            self.number, self.index, self.draft, self.live, self._open = number, None, [], None, None
            self.changed.emit()
            self.picked.emit()

    def change(self, work):
        """Do something as one step of undo. What `work` returns, or None when it can't be done."""
        before, kept = self._state(), (self.number, self.index, self.part)
        mark = self.shape
        self.live = None
        try:
            found = work()
            mark = self.shape
            self.sets[self.number] = town_edit.fenced(self.shapes)
            for shapes in self.sets:
                if any(not s.name for s in shapes):
                    shapes[:] = [town_edit.named(s, self.names) for s in shapes]
        except TownError as exc:
            self.sets, self.whole, self.start = [list(s) for s in before[0]], before[1], before[2]
            self.number, self.index, self.part = kept
            self.said.emit(str(exc))
            self.picked.emit()
            return None
        if mark is not None:  # the fences made anew moved what is behind them
            self.index = next(
                (
                    k
                    for k, s in enumerate(self.shapes)
                    if s.corners == mark.corners and s.d == mark.d and s.flags == mark.flags
                ),
                None,
            )
        if self._state() != before:
            self.done = [*self.done, (before, kept)][-UNDO:]
            self.undone.clear()
        self._open = None
        self.changed.emit()
        self.picked.emit()
        return True if found is None else found

    def _go(self, one, other):
        if one:
            state, (number, index, part) = one.pop()
            other.append((self._state(), (self.number, self.index, self.part)))
            self.sets, self.whole, self.start = [list(s) for s in state[0]], list(state[1]), state[2]
            self.number, self.index, self.part, self.live, self.draft, self._open = (
                number,
                index,
                part,
                None,
                [],
                None,
            )
            if self.index is not None and self.index >= len(self.shapes):
                self.index = None
            self.changed.emit()
            self.picked.emit()

    def undo(self):
        self._go(self.done, self.undone)

    def redo(self):
        self._go(self.undone, self.done)

    def _put(self, shape):
        """The picked plane becomes this one; a fence that is moved is the user's own from then on."""
        self.shapes[self.index] = replace(shape, flags=shape.flags & ~FENCE)

    def _add(self, shapes, pick=0):
        """Put new planes in and pick one of them."""
        first = len(self.shapes)
        self.shapes.extend(shapes)
        self.index = first + pick

    # --- moving ------------------------------------------------------------------

    def at(self, part=None):
        """Where a part of the picked plane is: (x, y, z)."""
        what, k = part or self.part
        points = self.live or self.shape.outline()
        if what == "corner":
            return points[k]
        chosen = points if what == "whole" else (points[k], points[(k + 1) % 4])
        return tuple(sum(p[n] for p in chosen) / len(chosen) for n in range(3))

    def outward(self, side):
        ex, ez = town_edit.sides_of(self.shape.corners)[side]
        far = math.hypot(ex, ez) or 1.0
        return ex / far, ez / far

    def taken(self, part, to):
        """The picked plane's points with `part` at (x, y, z)."""
        (what, k), points = part, self.shape.outline()
        old = self.at_rest(part)
        shift = [b - a for a, b in zip(old, to)]
        moving = {"whole": (0, 1, 2, 3), "side": (k, (k + 1) % 4), "corner": (k,)}[what]
        points = [tuple(a + b for a, b in zip(p, shift)) if n in moving else p for n, p in enumerate(points)]
        if what == "corner":  # it stays on the plane
            x, _y, z = points[k]
            points[k] = x, self.shape.height(x, z), z
        return points

    def at_rest(self, part):
        live, self.live = self.live, None
        try:
            return self.at(part)
        finally:
            self.live = live

    def near_corner(self, x, z, y):
        """The corner of another plane close to a point, or the point itself."""
        best = NEAR, (x, z)
        for n, shape in enumerate(self.shapes):
            if n == self.index or shape.flags & FENCE:
                continue
            for cx, cz in shape.corners:
                off = math.dist((cx, cz), (x, z))
                if off < best[0] and abs(shape.height(cx, cz) - y) < GROUND:
                    best = off, (cx, cz)
        return best[1]

    def reshape(self, points):
        """The picked plane goes through these points."""
        old = self.shape

        def work():
            flags = old.flags & ~STAIRS
            made = town_edit.moved(old, points, flags)
            if made.stands and not made.flags & DOOR and (made.normal[0] or made.normal[2]):
                made.flags |= STAIRS
            self._put(made)

        return self.change(work)

    # --- making ---------------------------------------------------------------------

    def _floor(self, points):
        made = town_edit.make(FENCED if self.fence else 0, points)
        return replace(made, flags=made.flags | STAIRS) if made.normal[0] or made.normal[2] else made

    def add_floor(self, points):
        return self.change(lambda: self._add([self._floor(points)]))

    def add_block(self, points):
        """What he can't walk into, put out of all four sides."""
        return self.change(
            lambda: self._add([town_edit.make(WALL, [(x, y + WALL_DROP, z) for x, y, z in points])])
        )

    def add_path(self, points):
        """Floors along a line of points; the last one's far side is picked, to go on from."""

        def work():
            pieces = [self._floor(quad) for quad in town_edit.ribbon(points, self.width)]
            self._add(pieces, len(pieces) - 1)
            x, _y, z = points[-1]
            self.part = "side", self._side_at(pieces[-1], x, z)

        return self.change(work)

    @staticmethod
    def _side_at(shape, x, z):
        c = shape.corners
        return min(
            range(4),
            key=lambda k: math.dist(
                ((c[k][0] + c[(k + 1) % 4][0]) / 2, (c[k][1] + c[(k + 1) % 4][1]) / 2), (x, z)
            ),
        )

    def add_wall(self, points):
        """A thin wall along a line of points that puts him out on the side he is on."""
        return self.change(
            lambda: self._add(
                [
                    town_edit.make(WALL, [(x, y + WALL_DROP, z) for x, y, z in quad])
                    for quad in town_edit.ribbon(points, self.depth)
                ]
            )
        )

    def extend(self, side, rise=0):
        """A new floor from a side of the picked one, `rise` higher at its far end."""
        shape, (ex, ez) = self.shape, self.outward(side)
        a, b = shape.outline()[side], shape.outline()[(side + 1) % 4]
        y = (a[1] + b[1]) / 2

        def work():
            far = [(p[0] + ex * REACH, p[1] - rise, p[2] + ez * REACH) for p in (b, a)]
            if not rise:
                there = self.height((far[0][0] + far[1][0]) / 2, (far[0][2] + far[1][2]) / 2, y)
                far = [(p[0], p[1] + there - y, p[2]) for p in far]
            made = self._floor([a, b, *far])
            self._add([made])
            self.part = "side", self._side_at(made, *[(far[0][n] + far[1][n]) / 2 for n in (0, 2)])

        return self.change(work)

    def close(self, side):
        """A wall on a side of the picked floor."""
        return self.change(
            lambda: self._add([town_edit.wall_on(self.shape, side, 0, 1, (self.depth, self.depth))])
        )

    # --- the rest ----------------------------------------------------------------------

    def remove(self):
        if self.shape is None:
            return None

        def work():
            del self.shapes[self.index]
            self.index, self.part = None, ("whole", 0)

        return self.change(work)

    def duplicate(self):
        shape = self.shape
        if shape is None:
            return None
        points = [(x + 128, y, z + 128) for x, y, z in shape.outline()]
        return self.change(
            lambda: self._add([replace(town_edit.moved(shape, points), flags=shape.flags & ~FENCE)])
        )

    def turn_into(self, flags):
        """The picked plane becomes another kind: 0 a floor, WALL, or a door's flags."""
        old = self.shape

        def work():
            drop = WALL_DROP * (bool(flags & WALL) - bool(old.flags & WALL))
            made = town_edit.make(flags, [(x, y + drop, z) for x, y, z in old.outline()])
            if not flags and (made.normal[0] or made.normal[2]):
                made.flags |= STAIRS
            self._put(made)

        return self.change(work)

    def set_flags(self, flags):
        """The plane's other bits are kept."""
        old = self.shape
        return self.change(lambda: self._put(replace(old, flags=flags, raw=b"")))

    def set_side(self, side, on):
        """Whether a wall puts him out through one of its sides."""
        sides = set(self.shape.sides) | {side} if on else set(self.shape.sides) - {side}
        if not sides:
            return self.said.emit(_tr("A wall needs a side through which Tomba is pushed out.")) or self.picked.emit()
        bits = sum(1 << k for k in sides) if len(sides) < 4 else 0
        return self.set_flags(self.shape.flags & ~town_edit.SIDES | bits)

    def set_height(self, y):
        """Everything at one height, or with the same slope and its middle at that height."""
        x, old, z = self.at_rest(("whole", 0))
        return self.reshape(self.taken(("whole", 0), (x, y, z))) if round(old) != round(y) else None

    def to_ground(self):
        """The picked plane onto the mesh under it."""
        drop = WALL_DROP if self.shape.flags & WALL else 0
        points = []
        for x, y, z in self.shape.outline():
            mx, _my, mz = self.at_rest(("whole", 0))
            x_, z_ = x + (mx - x) * 0.02, z + (mz - z) * 0.02  # just inside, where there is still floor
            found = self.ground.at(x_, z_, y, 600)
            points.append((x, (y if found is None else found + drop), z))
        return self.reshape(points)

    def clear(self):
        """No planes in this set, and no height of the level's own where there is none."""

        def work():
            self.sets[self.number] = []
            self.whole[self.number], self.index, self.part = True, None, ("whole", 0)

        return self.change(work)

    def floor_at(self, x, z, near=None):
        """The height of the floor at a map point nearest `near`, or None."""
        found = [s.height(x, z) for s in self.shapes if s.stands and s.holds(x, z)]
        return min(found, key=lambda y: abs(y - near) if near is not None else y) if found else None

    # --- saving -----------------------------------------------------------------------------

    def data(self):
        """The overlay with it all in."""
        return town_edit.write(self.overlay, self.sets, self.whole, self.exe)

    def room(self):
        """(bytes taken, bytes there are)."""
        return town_edit.room_left(self.overlay, self.sets, self.whole, self.exe)

    def kept(self, overlay, exe):
        """It is in the level now."""
        self.overlay, self.exe, self.saved = overlay, exe, self._state()
