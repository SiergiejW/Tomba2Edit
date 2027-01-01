"""The two views of the collision editor: the level itself, and the picked path from its side.

Both show gui/level/collision/collision_doc.py's Doc and work on it alike: what is drawn on a path is points of
(s, height), which the 3D view gets from where the pointer meets the upright plane over the path.
"""

import math
from dataclasses import replace

import numpy as np
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QMenu, QWidget

from formats.level_collision import surfaces
from formats.level_collision.scld_edit import CollisionError, Strip, Switch, Wall, _height
from formats.level_collision.scld_geometry import CEILING, FLOOR
from gui.i18n import tr as _tr
from gui.level.collision.collision_doc import REACH, Doc, Spot
from gui.level.level_viewer import UNIT_SCALE, LevelViewer
from gui.level.drawing.translation_gizmo import SQUARE, TranslationGizmo, arrow_mesh, square_mesh
from gui.widgets import collision_overlay
from gui.widgets.camera_controls import CONTROLS_HINT, navigating
from gui.widgets.collision_overlay import rgb_of

NEAR = 10  # pixels round what a click still means
ARROW, (LOW, HIGH) = 72, SQUARE  # pixels: a handle's arrows; the squares between them, of their length
ALONG, UP, ACROSS = QColor("#ef6262"), QColor("#6fcf78"), QColor("#64a7ff")
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, -1.0, 0.0), "z": (0.0, 0.0, 1.0)}  # the game's own; its y runs down
ARROWS = (("along", ALONG), ("across", ACROSS), ("up", UP), ("x", ALONG), ("z", ACROSS), ("y", UP))
PICKED, KNOT, DRAFT = QColor(255, 255, 255), QColor(255, 214, 64), QColor(120, 220, 255)
# X runs along the path and Z crosses it, as in the level editor (gui/level/drawing/translation_gizmo.py).
SQUARES = (
    ("xy", (("along", "x"), ("up", "y")), ACROSS),
    ("free", (("along", "x"), ("across", "z")), UP),
    ("zy", (("across", "z"), ("up", "y")), ALONG),
)
SIDES = {"xy": ("along", "up"), "free": ("along", "across"), "zy": ("across", "up")}
UPRIGHT = ("up", "y", "xy", "zy")  # what is pulled by these is not put on the ground
START = QColor(120, 255, 140)
ON_PATH = ("floor", "ceiling", "wall", "layer")  # tools that draw on the picked path


def _off(p, a, b):
    """How far a point is from a line between two others."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ((dx * dx + dy * dy) or 1)))
    return math.hypot(p[0] - a[0] - dx * t, p[1] - a[1] - dy * t)


class Tools:
    """What both views do with the mouse on the picked path. The view gives `spot_at` and `on_screen`."""

    doc: Doc
    _drag = None

    def press_path(self, s, y, reach):
        """A click of a tool that draws on the path."""
        doc = self.doc
        tool, draft = doc.tool, doc.draft
        point = (
            doc.fit(s, y, reach) if tool != "ceiling" else (max(0.0, min(doc.plane.length, s)), int(round(y)))
        )
        point = doc.plane.stop_near(point[0]), point[1]
        if tool == "layer":
            point = point[0], int(round(y))
        if not draft:
            doc.draft = [point]
            doc.picked.emit()
            return
        if tool == "wall":
            doc.draft = None
            low, high = draft[0][1], int(round(y))
            if abs(low - high) >= 8:
                doc.draw_wall(draft[0][0], low, high)
            else:
                doc.picked.emit()
        elif abs(point[0] - draft[-1][0]) > 1:
            if tool == "layer":
                doc.draft = None
                doc.draw_layer(draft[0], point)
            else:
                doc.draft = None
                kind = doc.surface.top | FLOOR if tool == "floor" else CEILING
                if doc.draw_strip([draft[-1], point], kind):
                    doc.draft = [point]  # adds the next segment
                    doc.picked.emit()

    def finish(self):
        """Stop drawing. A path that was drawn gets its handles."""
        doc = self.doc
        if doc.draft is None:
            return False
        made = (
            doc.tool == "path"
            and isinstance(doc.draft, Spot)
            and doc.draft.number == doc.number
            and doc.plane is not None
        )
        doc.draft = None
        if made:
            doc.use("select")
        else:
            doc.picked.emit()
        return True

    def grab(self, thing, knot=None):
        """A click on something of the picked path; the drag that may follow moves it."""
        self.doc.pick(self.doc.number, thing, knot)
        self._drag = (thing, knot) if not isinstance(thing, Switch) else None

    def drag_path(self, s, y, reach):
        """The pointer has moved to (s, y) with something in hand."""
        doc, (thing, knot) = self.doc, self._drag
        if isinstance(thing, Strip) and knot is not None:
            if doc.snap and thing.role == "floor" and not surfaces.passes(thing.kind):
                found = doc.ground.at(*doc.plane.at(max(0.0, min(doc.plane.length, s))), y, reach)
                y = y if found is None else found
            doc.live = "strip", thing, doc.set_knot(thing, knot, s, y)
        elif isinstance(thing, Wall):
            if knot is None:
                doc.live = "wall", thing, {"s": doc.plane.stop_near(s), "low": thing.low, "high": thing.high}
            else:
                y = int(round(y))
                now = {"s": thing.s, "low": thing.low, "high": thing.high, "low" if knot == 0 else "high": y}
                if now["low"] - now["high"] >= 8:
                    doc.live = "wall", thing, now

    def drop(self):
        doc, self._drag = self.doc, None
        live, doc.live = doc.live, None
        if live is None:
            return
        what, thing, new = live
        if what == "strip":
            if new != thing.knots:
                doc.thing = Strip(thing.kind, new, thing.parts)
                spot = new[doc.knot] if doc.knot is not None else None
                if doc.reshape(thing, new) and spot and isinstance(doc.thing, Strip):
                    doc.knot = min(
                        range(len(doc.thing.knots)), key=lambda n: math.dist(doc.thing.knots[n], spot)
                    )
                    doc.picked.emit()
        elif what == "wall" and any(getattr(thing, k) != v for k, v in new.items()):
            doc.change(lambda: doc.plane.change_wall(thing, **new))
        elif what == "handle":
            doc.place(*thing, new)

    def shown_strips(self):
        """[(strip, points)] of the picked path, with what is dragged where it is dragged."""
        live = self.doc.live
        thing = self.doc.thing
        strips = list(self.doc.things()[0])
        if isinstance(thing, Strip) and not any(
            thing is s for s in strips
        ):  # with a point more than the path has yet
            strips = [
                s
                for s in strips
                if s.parts is not thing.parts
                and not (s.parts and thing.parts and s.parts[0] == thing.parts[0])
            ] + [thing]
        return [(s, live[2] if live and live[0] == "strip" and live[1] is s else s.knots) for s in strips]

    def shown_walls(self):
        live = self.doc.live
        return [
            (
                w,
                (
                    (live[2]["s"], live[2]["low"], live[2]["high"])
                    if live and live[0] == "wall" and live[1] is w
                    else (w.s, w.low, w.high)
                ),
            )
            for w in self.doc.things()[1]
        ]

    def hit_path(self, p):
        """(thing, knot) of the picked path under a pixel, or None."""
        doc, best = self.doc, (NEAR, None)
        if doc.plane is None:
            return None
        if isinstance(doc.thing, Wall):
            for n, y in enumerate((doc.thing.low, doc.thing.high)):
                at = self.on_screen(doc.thing.s, y)
                if at and math.dist(p, at) < best[0]:
                    best = math.dist(p, at), (doc.thing, n)
        for strip, knots in self.shown_strips():
            for n, k in enumerate(knots):
                at = self.on_screen(*k)
                d = math.dist(p, at) - 3 * (strip is doc.thing) if at else NEAR
                if d < best[0]:
                    best = d, (strip, n)
        if best[1]:
            return best[1]
        best, nearest = (NEAR * 0.8, None), (math.inf, None)
        for switch in doc.things()[2]:
            y = doc.y_at(doc.number, switch.s, switch.height)
            at = self.on_screen(switch.s, (y or 0) - 60)
            d = math.dist(p, (at[0], at[1] + APART.get(switch.way, 0))) if at else NEAR * 1.4
            if d < NEAR * 1.4 and d < nearest[0]:
                nearest = d, (switch, None)
        if nearest[1]:
            return nearest[1]
        for wall, (s, low, high) in self.shown_walls():
            a, b = self.on_screen(s, low), self.on_screen(s, high)
            if a and b and _off(p, a, b) < best[0]:
                best = _off(p, a, b), (wall, None)
        for strip, knots in self.shown_strips():
            for one, two in zip(knots, knots[1:]):
                a, b = self.on_screen(*one), self.on_screen(*two)
                if a and b and _off(p, a, b) < best[0]:
                    best = _off(p, a, b), (strip, None)
        return best[1]


APART = {"up": -9, "down": 9}  # pixels: a crossroad has both marks at one place


def _switch_mark(painter, at, way, picked):
    """A triangle the way it is pressed, a double one for a turn he takes by himself."""
    x, y = at
    color = (
        QColor(255, 150, 220)
        if way == "down"
        else QColor(90, 235, 255) if way == "up" else QColor(190, 150, 255)
    )
    painter.setPen(QPen(PICKED if picked else QColor(0, 0, 0, 160), 2 if picked else 1))
    painter.setBrush(color)
    if way == "auto":
        painter.drawEllipse(QPointF(x, y), 6, 6)
    else:
        d = 1 if way == "down" else -1
        y += APART[way]
        painter.drawPolygon(
            QPolygonF([QPointF(x - 7, y - 5 * d), QPointF(x + 7, y - 5 * d), QPointF(x, y + 7 * d)])
        )
    painter.setBrush(Qt.BrushStyle.NoBrush)


class _Sheet(QWidget):
    """What the 3D view draws in pixels over the level. Only repainted when it changes, or the GL view under
    it would be drawn again for every paint of this."""

    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.shapes = []

    def sync(self, shapes):
        size = self.parentWidget().size()
        if shapes != self.shapes or self.size() != size:
            self.shapes = shapes
            self.resize(size)
            self.show()
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for shape in self.shapes:
            what, points, color, size = shape[:4]
            color = QColor.fromRgba(color)
            if what == "line":
                painter.setPen(
                    QPen(color, size, Qt.PenStyle.DashLine if len(shape) > 4 else Qt.PenStyle.SolidLine)
                )
                painter.drawPolyline(QPolygonF([QPointF(*p) for p in points]))
            elif what == "dot":
                painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
                painter.setBrush(color)
                for p in points:
                    painter.drawEllipse(QPointF(*p), size, size)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            elif what == "box":
                painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
                painter.setBrush(color)
                for p in points:
                    painter.drawRect(QRectF(p[0] - size, p[1] - size, 2 * size, 2 * size))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            elif what == "arrow":
                (x0, y0), (x1, y1) = points
                far = math.dist(*points) or 1
                ux, uy = (x1 - x0) / far, (y1 - y0) / far
                neck = x1 - ux * 13, y1 - uy * 13
                painter.setPen(QPen(QColor(0, 0, 0, 150), size + 2))
                painter.drawLine(QPointF(x0, y0), QPointF(*neck))
                painter.setPen(QPen(color, size))
                painter.drawLine(QPointF(x0, y0), QPointF(*neck))
                painter.setPen(QPen(QColor(0, 0, 0, 150), 1))
                painter.setBrush(color)
                painter.drawPolygon(
                    QPolygonF(
                        [
                            QPointF(x1, y1),
                            QPointF(neck[0] - uy * 6, neck[1] + ux * 6),
                            QPointF(neck[0] + uy * 6, neck[1] - ux * 6),
                        ]
                    )
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
            elif what == "area":
                painter.setPen(QPen(QColor(0, 0, 0, 120), 1))
                painter.setBrush(color)
                painter.drawPolygon(QPolygonF([QPointF(*p) for p in points]))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            elif what == "plus":
                x, y = points[0]
                painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
                painter.setBrush(color)
                painter.drawEllipse(QPointF(x, y), size, size)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(20, 24, 30), 2.4))
                painter.drawLine(QPointF(x - size * 0.55, y), QPointF(x + size * 0.55, y))
                painter.drawLine(QPointF(x, y - size * 0.55), QPointF(x, y + size * 0.55))
            elif what == "letter":
                painter.setFont(self.font())
                painter.setPen(color)
                painter.drawText(QPointF(*points[0]), shape[4])
            elif what == "switch":
                _switch_mark(painter, points[0], shape[4], bool(size))
            elif what == "text":
                font = painter.font()
                font.setPixelSize(size)
                painter.setFont(font)
                width = painter.fontMetrics().horizontalAdvance(shape[4]) + 8
                box = QRectF(points[0][0] - width / 2, points[0][1] - size / 2 - 3, width, size + 6)
                painter.fillRect(box, QColor(0, 0, 0, 170))
                painter.setPen(color)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, shape[4])


class _Arrows(TranslationGizmo):
    """The handles' arrows and squares, drawn as the level editor's gizmo is; the board has the mouse."""

    def sync(self):
        board = self.viewer
        board._clip = np.array(board._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
        board._shown_handles = [] if board.views.quad else board._handles()
        solid = [] if board.views.quad else board._solid
        self.mesh = tuple(np.concatenate(part) for part in zip(*solid)) if solid else None


class Board(LevelViewer):
    """The level with something drawn over it, and arrows for moving it. `_shapes` returns what is
    drawn, `_held` the positions of the arrows, and `_pull` is the arrow being dragged.
    """

    IDS_BY_VIEW = False  # the editor has a separate checkbox for this

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.mode_bar.hide()
        self.loading = True  # no object menu under the right button
        self.setAcceptDrops(False)
        self.sheet = _Sheet(self)
        self.translation_gizmo.deleteLater()
        self.translation_gizmo = _Arrows(self)
        self._solid, self._shown_handles = [], []
        self.controls_label.setText(_tr(CONTROLS_HINT))
        self._pointer = None  # where the mouse is, for the line that follows it
        self._pull = None  # (key, part, where it was, what is held) of a handle in hand
        self._over = None  # the handle part under the pointer
        self._pressed = None  # where the button went down
        self._still = None
        self._clip = None
        if not self.show_collision:
            self.collision_action.blockSignals(True)
            self.collision_action.setChecked(True)
            self.collision_action.blockSignals(False)
            self.show_collision = True
        doc.changed.connect(self._changed)
        doc.picked.connect(self.update)

    def _changed(self):
        self._rebuild_collision()
        self.update()

    def _shapes(self):
        return []

    def _held(self):
        """[(key, (x, y, z), direction on the map, parts)] of what has handles now."""
        return []

    def paintGL(self):
        super().paintGL()
        self.sheet.sync(self._shapes() if not self.views.quad else [])

    def _pixels(self, x, y, z):
        """Where a point of the game is in the widget, or None behind the camera."""
        if self._clip is None:
            return None
        cx, cy, _cz, w = self._clip @ (z / UNIT_SCALE, -y / UNIT_SCALE, x / UNIT_SCALE, 1.0)
        if w < 1e-3:
            return None
        px, py = (cx / w + 1) / 2 * self.width(), (1 - cy / w) / 2 * self.height()
        return (px, py) if abs(px) < 20000 and abs(py) < 20000 else None

    def _line(self, out, points, color, width, dashed=False):
        run = []
        for p in [*points, None]:
            if p is None:
                if len(run) > 1:
                    out.append(("line", run, color.rgba(), width) + ((True,) if dashed else ()))
                run = []
            else:
                run.append(p)

    # --- handles -----------------------------------------------------------

    def _handle_shapes(self, out):
        shown = self._shown_handles
        for key, part, points, color, extra in shown:
            if part in ("whole", "add"):
                over = (key, part) in (self._over, self._pull and self._pull[:2])
                out.append(
                    ("plus" if part == "add" else "dot", points, (PICKED if over else color).rgba(), extra)
                )
            elif len(points) == 2 and sum(k == key and len(p) == 2 for k, _part, p, _c, _s in shown) > 1:
                (x0, y0), (x1, y1) = points
                far = math.dist(*points) or 1
                letter = {"along": "X", "up": "Y", "across": "Z"}.get(part, part.upper())
                out.append(
                    (
                        "letter",
                        [(x1 - (y1 - y0) / far * 10, y1 + (x1 - x0) / far * 10)],
                        color.rgba(),
                        0,
                        letter,
                    )
                )

    def _directions(self, along):
        """{part: unit vector in the game's axes}."""
        hx, hz = along
        return {"along": (hx, 0.0, hz), "up": (0.0, -1.0, 0.0), "across": (-hz, 0.0, hx), **AXES}

    def _handles(self):
        """[(key, part, points on the screen, colour, size)], what is drawn last being on top. The arrows and squares
        are left in `_solid` too, the way the level editor's gizmo draws them."""
        out, self._solid = [], []
        for key, at, along, parts in self._held():
            here = self._pixels(*at)
            if here is None:
                continue
            ways = self._directions(along)
            step = lambda way, far: tuple(a + b * far for a, b in zip(at, way))
            ends = {part: self._pixels(*step(way, 100)) for part, way in ways.items()}
            if not all(ends.values()):
                continue
            size = max(math.dist(here, p) for p in ends.values())
            if size < 0.05:
                continue
            unit = 100 / size  # units per pixel here
            if "whole" in parts:
                out.append((key, "whole", [here], PICKED, 7))
                if "add" in parts:
                    out.append((key, "add", [(here[0], here[1] - 24)], KNOT, 8))
                continue
            lit = lambda part, color: (
                color.lighter(155) if (key, part) in (self._over, self._pull and self._pull[:2]) else color
            )
            view = lambda p: (p[2], -p[1], p[0])
            for part, color in ARROWS:
                tip = self._pixels(*step(ways[part], ARROW * unit)) if part in parts else None
                if tip and math.dist(here, ends[part]) >= 1:
                    color = lit(part, color)
                    self._solid.append(arrow_mesh(view(at), view(ways[part]), ARROW * unit, color.name()))
                    out.append((key, part, [here, tip], color, 3))
            for part, pair, color in SQUARES:
                pair = [next((n for n in names if n in parts), None) for names in pair]
                if not all(pair):
                    continue
                one, two = (ways[n] for n in pair)
                spots = [
                    step(tuple(p * a + q * b for p, q in zip(one, two)), ARROW * unit)
                    for a, b in ((LOW, LOW), (HIGH, LOW), (HIGH, HIGH), (LOW, HIGH))
                ]
                corners = [self._pixels(*p) for p in spots]
                if (
                    all(corners)
                    and abs(
                        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(corners, corners[1:] + corners[:1]))
                    )
                    >= 60
                ):
                    color = lit(part, color)
                    self._solid.append(square_mesh([view(p) for p in spots], color.name()))
                    out.append((key, part, corners, color, 0))
            if "add" in parts and key[1] == "middle":
                tips = [points[1] for k, _part, points, _c, _s in out if k == key and len(points) == 2]
                around = [
                    (here[0] + 38 * math.cos(n * math.pi / 8), here[1] + 38 * math.sin(n * math.pi / 8))
                    for n in range(16)
                ]
                out.append(
                    (
                        key,
                        "add",
                        [max(around, key=lambda p: min((_off(p, here, t) for t in tips), default=0))],
                        KNOT,
                        8,
                    )
                )
            elif "add" in parts:
                full = "across" in parts
                far = -40 if full and key[1] == "start" else ARROW + (36 if full else 20)
                tip = self._pixels(*step(ways["along"], far * unit))
                if tip:
                    if math.dist(here, tip) < 34:  # it points at the viewer
                        tip = here[0] + 40, here[1] - 40
                    out.append((key, "add", [tip], KNOT, 8))
        return out

    def _handle_at(self, x, y):
        """(key, part) under a pixel, or None."""
        found = None, None, NEAR
        for key, part, points, _color, size in self._handles():
            if part in ("whole", "add"):
                off = math.dist(points[0], (x, y)) - size - 3
                off = 0 if off < 0 else NEAR
            elif part in SIDES:
                area = QPolygonF([QPointF(*p) for p in points])
                off = 0.5 if area.containsPoint(QPointF(x, y), Qt.FillRule.OddEvenFill) else NEAR
            else:
                a, b = points
                near = a[0] + (b[0] - a[0]) * 0.15, a[1] + (b[1] - a[1]) * 0.15
                off = max(1, _off((x, y), near, b))
            if off < found[2] or off == found[2] == 0:
                found = key, part, off
        return found[:2] if found[0] else None

    def _along_axis(self, x, y, at, way):
        """How far from `at` along `way` the pointer is."""
        ray = self._ray(x, y)
        if ray is None:
            return None
        axis = np.array((way[2], -way[1], way[0]))
        origin, direction = ray
        b = float(np.dot(axis, direction))
        if 1 - b * b < 1e-4:
            return None
        offset = origin - np.array((at[2], -at[1], at[0])) / UNIT_SCALE
        return float((np.dot(axis, offset) - b * np.dot(direction, offset)) / (1 - b * b)) * UNIT_SCALE

    def _take(self, key, part, x, y):
        """Get hold of a part of a handle."""
        at, along = next((a, w) for k, a, w, _parts in self._held() if k == key)
        ways = self._directions(along)
        way, pair = ways.get(part), None
        if way is not None:
            grip = self._along_axis(x, y, at, way) or 0.0
        else:
            one, two = SIDES.get(part, SIDES["free"])
            pair = ways[one], ways[two]
            point = self._on_square(x, y, at, pair)
            grip = (
                tuple(a - b for a, b in zip(point, at))
                if point is not None and part in SIDES
                else (0.0, 0.0, 0.0)
            )
        self._pull = key, part, at, (way, grip, pair)
        self._pressed = x, y

    def _on_square(self, x, y, at, pair):
        """The point (x, y, z) under a pixel, in the plane through `at` with two directions."""
        normal = np.cross(*[(w[2], -w[1], w[0]) for w in pair])
        point = self._plane_point(x, y, (at[2], -at[1], at[0]), normal)
        return None if point is None else (float(point[2]), -float(point[1]), float(point[0]))

    def _pulled_to(self, x, y):
        """Where what is in hand goes along its arrow, or in its square, with the pointer here."""
        _key, _part, at, (way, grip, pair) = self._pull
        if way is None:
            point = self._on_square(x, y, at, pair)
            return point and tuple(a - b for a, b in zip(point, grip))
        far = self._along_axis(x, y, at, way)
        return None if far is None else tuple(a + b * (far - grip) for a, b in zip(at, way))

    def _hover(self, buttons):
        """Light up the handle under the pointer."""
        over = self._handle_at(*self._pointer) if not buttons else None
        if over != self._over:
            self._over = over
            self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
            self.update()

    def _update_stats_label(self):
        self._set_stats_text(self.camera_controls.status_text())

    # A level's own selection has no place here.
    def pick(self, x, y):
        return None

    def select(self, index):
        self.selected = None


class CollisionView(Tools, Board):
    """The level with its collision, drawn on."""

    def __init__(self, doc, parent=None):
        super().__init__(doc, parent)
        self._joining = None

    # --- drawing ----------------------------------------------------------

    def _rebuild_collision(self):
        if self.scene is None or "doc" not in self.__dict__:
            return
        lines = collision_overlay.Lines()
        try:
            collision_overlay.add_scld(
                lines,
                self.doc.collision.entries(),
                area=self.doc.area,
                style=replace(self.collision_options.style, numbers=True, kinds=True),
            )
        except (CollisionError, ValueError, IndexError) as exc:
            self.doc.said.emit(str(exc))
        self.collision.set(lines, UNIT_SCALE)
        self._collision_lines = lines

    def on_screen(self, s, y, number=None):
        plane = self.doc.collision.planes[(number or self.doc.number) - 1]
        x, z = plane.at(s)
        return self._pixels(x, y, z)

    def _shapes(self):
        doc, out = self.doc, []
        shown = doc.collision.shown()
        for number, plane in shown:
            if number == doc.number:
                continue
            ends = [
                p
                for p in (
                    self._pixels(s.x, s.y, s.z)
                    for s in (doc.end_spot(number, "start"), doc.end_spot(number, "end"))
                )
                if p
            ]
            if doc.tool in ("path", "join"):
                out.append(("box", ends, QColor(200, 200, 210, 190).rgba(), 3))
        if doc.start and doc.start[0] <= len(doc.collision.planes):
            number, s = doc.start
            y = doc.y_at(number, s)
            at = y is not None and self.on_screen(s, y, number)
            top = y is not None and self.on_screen(s, y - 280, number)
            if at and top:
                out += [("line", [at, top], START.rgba(), 3), ("text", [top], START.rgba(), 12, _tr("Start"))]
        if doc.plane is not None:
            self._picked_shapes(out)
        self._draft_shapes(out)
        self._handle_shapes(out)
        return out

    # --- handles -----------------------------------------------------------
    #
    # The selection (a point, a surface, a wall, an end or the whole path) has three axis arrows
    # with squares between them. The other ends of the path have an arrow for extending it and a +
    # for adding a segment. The first point of a new path has all the arrows.

    def _held(self):
        doc, axes = self.doc, ("along", "across", "up")
        if doc.tool == "path" and isinstance(doc.draft, Spot):
            spot = doc.draft
            if spot.end in ("start", "end") and spot.number == doc.number and doc.plane is not None:
                hx, hz = doc.plane.heading
                return [((spot.number, spot.end), self._now(spot), (hx, hz), axes)]
            return [((0, "draft"), self._now(spot), (1.0, 0.0), axes)] if not spot.number else []
        if doc.tool != "select" or doc.plane is None or self._drag is not None:
            return []
        hx, hz = doc.plane.heading
        out = [
            (
                (doc.number, end),
                self._now(doc.end_spot(doc.number, end)),
                (hx, hz) if doc.end == end else (hx * side, hz * side),
                (*(axes if doc.end == end else ("along",)), "add"),
            )
            for end, side in (("start", -1), ("end", 1))
        ]
        whole = doc.thing is None and doc.end is None
        out.append(
            (
                (doc.number, "middle"),
                self._now(doc.middle(doc.number)),
                (hx, hz),
                (*axes, "add") if whole else ("whole", "add"),
            )
        )
        at = self._thing_at()
        if at is not None:
            # across the path it cannot go, unless it takes the path with it
            free = (
                isinstance(doc.thing, Strip)
                and doc.knot is None
                and doc.thing.knots[0][0] < 2
                and (doc.thing.knots[-1][0] > doc.plane.length - 2)
            )
            out.append(((0, "thing"), at, (hx, hz), axes if free else ("along", "up")))
        return out

    def _thing_at(self):
        """Position of the picked point, surface or wall while it is dragged; None for anything
        else.
        """
        doc, thing, live = self.doc, self.doc.thing, self.doc.live
        if isinstance(thing, Strip):
            knots = live[2] if live and live[0] == "strip" else thing.knots
            if doc.knot is not None and doc.knot < len(knots):
                s, y = knots[doc.knot]
            else:
                s = (knots[0][0] + knots[-1][0]) / 2
                y = _height(knots, s)
        elif isinstance(thing, Wall):
            wall = (
                live[2]
                if live and live[0] == "wall"
                else {"s": thing.s, "low": thing.low, "high": thing.high}
            )
            s, y = wall["s"], (
                (wall["low"] + wall["high"]) / 2 if doc.knot is None else wall["high" if doc.knot else "low"]
            )
        else:
            return None
        x, z = doc.plane.at(s)
        if live and live[0] == "handle":
            middle = doc.middle(doc.number)
            return x + live[2][0] - middle.x, y + live[2][1] - middle.y, z + live[2][2] - middle.z
        return x, y, z

    def _now(self, spot):
        """Where a spot is on the screen: what is in hand is where the pointer took it."""
        live, key = self.doc.live, (spot.number, spot.end)
        if live and live[0] == "handle":
            number, end = live[1]
            if key == (number, end):
                return live[2]
            if end == "middle" and number == spot.number:
                middle = self.doc.middle(number)
                return (
                    spot.x + live[2][0] - middle.x,
                    spot.y + live[2][1] - middle.y,
                    spot.z + live[2][2] - middle.z,
                )
            if spot.end == "middle" and number == spot.number:
                old = self.doc.end_spot(number, end)
                return tuple(
                    a + (b - c) / 2
                    for a, b, c in zip((spot.x, spot.y, spot.z), live[2], (old.x, old.y, old.z))
                )
        return spot.x, spot.y, spot.z

    def _pulled(self, x, y):
        """The new position (x, y, z) of the dragged handle for this pointer position, or None."""
        (number, end), part, at, (way, grip, _pair) = self._pull
        doc, snap = self.doc, self.doc.snap
        if part in ("up", "y") or part == "whole" and self._straight:
            way, grip = (0.0, -1.0, 0.0), None if part == "whole" else grip
            far = self._along_axis(x, y, at, way)
            if grip is None:
                held = self._along_axis(*self._pressed, at, way)
                far, grip = far, held
            return None if far is None or grip is None else (at[0], at[1] - (far - grip), at[2])
        to = self._pulled_to(x, y)
        if to is None:
            return None
        gx, gy, gz = to
        if self._straight and number and end in ("start", "end"):
            other = doc.end_spot(number, "end" if end == "start" else "start")
            dx, dz = gx - other.x, gz - other.z
            turn = round(math.atan2(dz, dx) / (math.pi / 4)) * math.pi / 4
            far = dx * math.cos(turn) + dz * math.sin(turn)
            gx, gz = other.x + far * math.cos(turn), other.z + far * math.sin(turn)
        found = (
            doc.ground.at(gx, gz, at[1], REACH / 2)
            if snap and end != "thing" and part not in UPRIGHT
            else None
        )
        return gx, gy if found is None else found, gz

    def _go_on(self, key, at):
        """The menu of a +."""
        doc, (number, end) = self.doc, key
        menu = QMenu(self)
        rows = []
        if end != "middle":
            rows.append((menu.addAction(_tr("Next segment")), 0))
            rows[0][0].setEnabled(not getattr(doc.collision.planes[number - 1], end))
        rows += [
            (menu.addAction(_tr("Fork into the picture")), -1),
            (menu.addAction(_tr("Fork towards the viewer")), 1),
        ]
        picked = menu.exec(self.mapToGlobal(QPoint(int(at[0]) + 8, int(at[1]) + 8)))
        fork = next((f for action, f in rows if action is picked), None)
        if fork is not None:
            if doc.tool != "select":
                doc.use("select")
            doc.extend(number, end, fork)

    def _picked_shapes(self, out):
        doc, plane = self.doc, self.doc.plane
        for strip, knots in self.shown_strips():
            points = [self.on_screen(*k) for k in knots]
            self._line(out, points, PICKED, 5 if strip is doc.thing else 3)
            if strip is doc.thing:
                out.append(("dot", [p for p in points if p], KNOT.rgba(), 4))
                if doc.knot is not None and doc.knot < len(points) and points[doc.knot]:
                    out.append(("dot", [points[doc.knot]], PICKED.rgba(), 6))
        for wall, (s, low, high) in self.shown_walls():
            a, b = self.on_screen(s, low), self.on_screen(s, high)
            if a and b:
                out.append(("line", [a, b], PICKED.rgba(), 5 if wall is doc.thing else 3))
                if wall is doc.thing:
                    out.append(("dot", [a, b], KNOT.rgba(), 4))
        for switch in doc.things()[2]:
            y = doc.y_at(doc.number, switch.s, switch.height)
            at = self.on_screen(switch.s, (y or 0) - 60)
            if at:
                out.append(("switch", [at], 0, int(switch is doc.thing), switch.way))
        # An arrow the way it runs: right on the screen for whoever plays.
        if doc.live and doc.live[0] == "handle":
            for line in doc.moved_shapes(*doc.live[1], doc.live[2]):
                self._line(out, [self._pixels(*p) for p in line], DRAFT, 3)
        middle = plane.length / 2
        y = (doc.y_at(doc.number, middle) or doc.end_spot(doc.number, "start").y) - 40
        a, b = self.on_screen(middle - 60, y), self.on_screen(middle + 60, y)
        if a and b and math.dist(a, b) > 6:
            ux, uy = (b[0] - a[0]) / math.dist(a, b), (b[1] - a[1]) / math.dist(a, b)
            head = [
                (b[0] - 9 * ux + 5 * uy, b[1] - 9 * uy - 5 * ux),
                b,
                (b[0] - 9 * ux - 5 * uy, b[1] - 9 * uy + 5 * ux),
            ]
            out += [("line", [a, b], PICKED.rgba(), 2), ("line", head, PICKED.rgba(), 2)]

    def _draft_shapes(self, out):
        doc, pointer = self.doc, self._pointer
        if doc.tool == "path":
            spot = self.spot_at(*pointer) if pointer and not self._pull and not self._over else None
            if doc.draft is None:
                if spot:
                    self._spot_shape(out, spot)
                return
            first = self._pixels(doc.draft.x, doc.draft.y, doc.draft.z)
            if first:
                out.append(("dot", [first], KNOT.rgba(), 6))
            if spot is None:
                return
            try:
                plane, _forward, knots = doc.plan(doc.draft, spot, self.eye())
            except CollisionError:
                return
            points = [self._pixels(plane.at(s)[0], y, plane.at(s)[1]) for s, y in knots]
            self._line(out, points, DRAFT, 3)
            out.append(("dot", [p for p in points if p], DRAFT.rgba(), 4))
            self._spot_shape(out, spot)
            if points[-1] and points[0]:
                x, y = pointer
                out.append(
                    (
                        "text",
                        [(x + 60, y - 18)],
                        PICKED.rgba(),
                        12,
                        _tr("{0} long, {1} points").format(round(plane.length), len(knots)),
                    )
                )
        elif doc.tool in ON_PATH and doc.plane is not None:
            here = self.on_path(*pointer) if pointer else None
            if doc.draft:
                points = [self.on_screen(*k) for k in doc.draft]
                if here:
                    s, y = here
                    points.append(
                        self.on_screen(
                            doc.draft[-1][0] if doc.tool == "wall" else s,
                            doc.draft[-1][1] if doc.tool == "layer" else y,
                        )
                    )
                self._line(out, points, DRAFT, 3, True)
                out.append(("dot", [p for p in points if p], DRAFT.rgba(), 4))
        elif doc.tool == "join" and self._joining:
            number, s = self._joining
            if number <= len(doc.collision.planes):
                at = self.on_screen(s, doc.y_at(number, s) or 0, number)
                if at:
                    out.append(("dot", [at], KNOT.rgba(), 7))
                    if pointer:
                        out.append(("line", [at, pointer], KNOT.rgba(), 2, True))

    def _spot_shape(self, out, spot):
        at = self._pixels(spot.x, spot.y, spot.z)
        if at:
            out.append(("dot", [at], (KNOT if spot.number else DRAFT).rgba(), 7 if spot.number else 4))
            if spot.number:
                out.append(
                    (
                        "text",
                        [(at[0], at[1] - 20)],
                        KNOT.rgba(),
                        12,
                        (
                            _tr("Path {0}").format(spot.number)
                            if spot.end == "middle"
                            else _tr("End of path {0}").format(spot.number)
                        ),
                    )
                )

    # --- from the pointer --------------------------------------------------

    def eye(self):
        """(x, z) of the camera in the game's axes; far off in a flat view."""
        ray = self._ray(self.width() / 2, self.height() / 2)
        if ray is None:
            return None
        origin, direction = ray
        at = origin * UNIT_SCALE - (direction * 1e6 if self.views.ortho else 0)
        return float(at[2]), float(at[0])

    def on_path(self, x, y):
        """(s, height) on the picked path's upright plane under a pixel."""
        plane = self.doc.plane
        hx, hz = plane.heading
        spot = self.doc.end_spot(self.doc.number, "start")
        normal = np.array([hx, 0.0, -hz])  # across the path, in the viewer's axes (z, up, x)
        ray = self._ray(x, y)
        if ray is None:
            return None
        if abs(float(np.dot(ray[1], normal))) < 0.05:  # seen from its end: only the height can be told
            flat = np.array([ray[1][0], 0.0, ray[1][2]])
            normal = flat / (np.linalg.norm(flat) or 1)
        point = self._plane_point(x, y, (spot.z, -spot.y, spot.x), normal)
        if point is None:
            return None
        s, height = plane.s_of(point[2], point[0]), -point[1]
        if self._drag and abs(float(np.dot(ray[1], np.array([hx, 0.0, -hz])))) < 0.05:
            thing, knot = self._drag
            s = (
                thing.knots[knot][0]
                if isinstance(thing, Strip) and knot is not None
                else getattr(thing, "s", s)
            )
        return max(-500.0, min(plane.length + 500, s)), height

    def _reach(self, s, y):
        """How many units NEAR pixels are at a point of the path: closer than that is on the ground."""
        a, b = self.on_screen(s, y), self.on_screen(s, y - 100)
        pixels = math.dist(a, b) if a and b else 10
        return max(24, min(400, 100 * NEAR * 1.5 / max(pixels, 1)))

    def spot_at(self, x, y):
        """Where a click of the path tool goes: an end or a floor of a path near the pointer, else the ground."""
        doc, best = self.doc, (NEAR * 1.3, None)
        for number, _plane in doc.collision.shown():
            for end in ("start", "end"):
                spot = doc.end_spot(number, end)
                at = self._pixels(spot.x, spot.y, spot.z)
                if at and math.dist(at, (x, y)) < best[0]:
                    best = math.dist(at, (x, y)), spot
        if best[1] is not None and not (isinstance(doc.draft, Spot) and best[1] == doc.draft):
            return best[1]
        found = self.path_at(x, y)
        if found and not (isinstance(doc.draft, Spot) and doc.draft.number == found[0]):
            number, s, height = found
            px, pz = doc.collision.planes[number - 1].at(s)
            return Spot(px, height, pz, number, "middle")
        point = self.surface_point(x, y)
        if point is None:
            anchor = (
                (doc.draft.z, -doc.draft.y, doc.draft.x) if isinstance(doc.draft, Spot) else self._middle()
            )
            point = self._plane_point(x, y, anchor, (0.0, 1.0, 0.0))
            if point is None:
                return None
        gx, gy, gz = float(point[2]), -float(point[1]), float(point[0])
        if isinstance(doc.draft, Spot) and self._straight:
            dx, dz = gx - doc.draft.x, gz - doc.draft.z
            turn = round(math.atan2(dz, dx) / (math.pi / 4)) * math.pi / 4
            far = dx * math.cos(turn) + dz * math.sin(turn)
            gx, gz = doc.draft.x + far * math.cos(turn), doc.draft.z + far * math.sin(turn)
            found = doc.ground.at(gx, gz, gy, 400)
            gy = gy if found is None else found
        return Spot(gx, gy, gz)

    _straight = False

    def _middle(self):
        """A height to draw at where there is no mesh: that of the last path, else the middle of the level."""
        shown = self.doc.collision.shown()
        if shown:
            spot = self.doc.end_spot(shown[-1][0], "end")
            return spot.z, -spot.y, spot.x
        points = self._positions()
        return tuple((points.min(axis=0) + points.max(axis=0)) / 2 * UNIT_SCALE) if len(points) else (0, 0, 0)

    def path_at(self, x, y):
        """(path, s, height) of the floor drawn nearest a pixel, or None."""
        doc, best = self.doc, (NEAR * 0.9, None)
        for number, plane in doc.collision.shown():
            for strip in doc.things(number)[0]:
                for (sa, ya), (sb, yb) in zip(strip.knots, strip.knots[1:]):
                    a, b = self.on_screen(sa, ya, number), self.on_screen(sb, yb, number)
                    if not a or not b:
                        continue
                    off = _off((x, y), a, b) + (0 if strip.role == "floor" else 2)
                    if off < best[0]:
                        (dx, dy), length = (b[0] - a[0], b[1] - a[1]), math.dist(a, b) or 1
                        t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / length**2))
                        best = off, (number, sa + (sb - sa) * t, ya + (yb - ya) * t)
            for wall in doc.things(number)[1]:
                a, b = self.on_screen(wall.s, wall.low, number), self.on_screen(wall.s, wall.high, number)
                if a and b and _off((x, y), a, b) + 1 < best[0]:
                    best = _off((x, y), a, b) + 1, (number, wall.s, wall.low)
        return best[1]

    # --- the mouse ----------------------------------------------------------

    def mousePressEvent(self, event):
        p = event.position()
        x, y = p.x(), p.y()
        if event.button() == Qt.MouseButton.RightButton:
            self._still = self.camera_controls.status_text()
        if event.button() != Qt.MouseButton.LeftButton or navigating(event):
            if self.views.focus(x, y) and event.button() in (
                Qt.MouseButton.MiddleButton,
                Qt.MouseButton.RightButton,
            ):
                self.views.pan = p
                event.accept()
                return
            super(LevelViewer, self).mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.views.focus(x, y)
        doc = self.doc
        self._straight = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._pressed = None
        held = self._handle_at(x, y)
        if held:
            key, part = held
            if part == "add":
                self._go_on(key, (x, y))
            else:
                self._take(key, part, x, y)
        else:
            self._press(x, y)
        event.accept()

    def _press(self, x, y):
        """A click on the level itself."""
        doc = self.doc
        if doc.tool == "path":
            spot = self.spot_at(x, y)
            if spot is None:
                doc.said.emit(_tr("Point at the level."))
            elif doc.draft is None:
                doc.draft, self._pressed = spot, (x, y)
                doc.picked.emit()
            else:
                doc.draft = doc.add_path(doc.draft, spot, self.eye()) or doc.draft
                doc.picked.emit()
        elif doc.tool == "join":
            found = self.path_at(x, y)
            if found is None:
                doc.said.emit(_tr("Point at a path."))
            elif self._joining is None:
                self._joining = found[:2]
                doc.pick(found[0])
            else:
                first, self._joining = self._joining, None
                doc.connect(first, found[:2])
        elif doc.tool == "start":
            found = self.path_at(x, y)
            if found is None:
                doc.said.emit(_tr("Point at a path."))
            else:
                number, s = found[:2]
                doc.change(lambda: setattr(doc, "start", (number, s)) or setattr(doc, "start_changed", True))
                doc.use("select")
        elif doc.tool in ON_PATH:
            if doc.plane is None:
                found = self.path_at(x, y)
                doc.said.emit(_tr("Select the path to draw on first."))
                if found:
                    doc.pick(found[0])
                return
            at = self.on_path(x, y)
            if at:
                self.press_path(*at, self._reach(*at))
        else:
            self._select(x, y)

    def _select(self, x, y):
        doc = self.doc
        if doc.plane is not None:
            for end in ("start", "end"):
                spot = doc.end_spot(doc.number, end)
                at = self._pixels(spot.x, spot.y, spot.z)
                if at and max(abs(at[0] - x), abs(at[1] - y)) <= 9:
                    doc.pick(doc.number, end=end)
                    self._take((doc.number, end), "free", x, y)
                    return
            found = self.hit_path((x, y))
            if found:
                self.grab(*found)
                return
        found = self.path_at(x, y)
        doc.pick(found[0] if found else 0)
        if found:
            thing = self.hit_path((x, y))
            if thing:
                doc.pick(found[0], thing[0])

    def mouseMoveEvent(self, event):
        p = event.position()
        self._pointer = p.x(), p.y()
        self._straight = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        doc = self.doc
        if self._pull is not None and event.buttons() & Qt.MouseButton.LeftButton:
            key = self._pull[0]
            to = (
                self._pulled(*self._pointer)
                if doc.live or math.dist(self._pointer, self._pressed) > 3
                else None
            )
            if to is not None and all(abs(v) < 32000 for v in to):
                if key[1] == "thing":
                    away = [round(b - a, 3) for a, b in zip(self._pull[2], to)]
                    doc.live = doc.carried(*away, snap=doc.snap and self._pull[1] not in UPRIGHT) or doc.live
                elif key[0]:
                    doc.live = "handle", key, to
                else:
                    doc.draft = Spot(*to)
            doc.picked.emit()
            event.accept()
            return
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            at = self.on_path(*self._pointer)
            if at:
                self.drag_path(*at, self._reach(*at) / 2)
            doc.picked.emit()
            event.accept()
            return
        if self.views.pan is not None:
            LevelViewer.mouseMoveEvent(self, event)
            return
        super(LevelViewer, self).mouseMoveEvent(event)
        self._hover(event.buttons())
        if doc.tool != "select":
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pull is not None:
            (number, end), self._pull, live = self._pull[0], None, self.doc.live
            p = event.position()
            if not live and self.doc.tool == "path" and math.dist(self._pressed, (p.x(), p.y())) <= 3:
                self._pressed = None
                self._press(p.x(), p.y())  # a click, not a pull: the segment ends here
                event.accept()
                return
            self.drop()
            if live and self.doc.tool == "path" and number:
                self.doc.draft = self.doc.end_spot(number, end)
                self.doc.picked.emit()
            self.update()
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._pressed
            and self.doc.tool == "path"
            and isinstance(self.doc.draft, Spot)
        ):
            # A path pulled out in one go instead of two clicks.
            start, self._pressed = self._pressed, None
            p = event.position()
            spot = self.spot_at(p.x(), p.y()) if math.dist(start, (p.x(), p.y())) > 24 else None
            if spot is not None:
                self.doc.draft = self.doc.add_path(self.doc.draft, spot, self.eye()) or self.doc.draft
                self.doc.picked.emit()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag is not None:
            self.drop()
            event.accept()
            return
        if self.views.pan is not None:
            self.views.pan = None
        super(LevelViewer, self).mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.RightButton and self._still == self.camera_controls.status_text():
            self.finish()
            self._joining = None
            self.update()

    def mouseDoubleClickEvent(self, event):
        found = (
            self.hit_path((event.position().x(), event.position().y())) if self.doc.tool == "select" else None
        )
        if (
            event.button() == Qt.MouseButton.LeftButton
            and found
            and isinstance(found[0], Strip)
            and found[1] is None
        ):
            at = self.on_path(event.position().x(), event.position().y())
            if at and self.doc.add_knot(found[0], at[0]):
                self._drag = self.doc.thing, self.doc.knot
            return
        self.mousePressEvent(event)

    def leaveEvent(self, event):
        self._pointer = None
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F and not event.isAutoRepeat():
            self.frame_path()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape, Qt.Key.Key_Delete) or (
            Qt.Key.Key_1 <= event.key() <= Qt.Key.Key_9
            and not event.modifiers() & Qt.KeyboardModifier.KeypadModifier
        ):
            event.ignore()  # the window's
        else:
            super().keyPressEvent(event)

    def frame_path(self):
        """The camera to the picked path, on the side it is seen from."""
        doc = self.doc
        if doc.plane is None:
            return
        a, b = doc.end_spot(doc.number, "start"), doc.end_spot(doc.number, "end")
        centre = (a.z + b.z) / 2 / UNIT_SCALE, -(a.y + b.y) / 2 / UNIT_SCALE, (a.x + b.x) / 2 / UNIT_SCALE
        radius = max(300.0, math.dist((a.x, a.y, a.z), (b.x, b.y, b.z)) / 2) / UNIT_SCALE
        self.views.frame(centre, radius * 1.25)
        extent = self.camera_controls.scene_extent
        self.camera_controls.frame(
            centre, radius, math.degrees(math.atan2(*doc.plane.heading)), 12.0, margin=1.4
        )
        self.camera_controls.set_scene_radius(radius, extent)
        self.update()


class ProfileView(Tools, QWidget):
    """The picked path from its side: distance along it across, height up."""

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.setMinimumHeight(140)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.centre, self.scale = (0.0, 0.0), 0.2  # (s, y) in the middle, pixels per unit
        self._shown = self._slice_key = None
        self._slice, self._pan, self._pointer = [], None, None
        doc.changed.connect(self.update)
        doc.picked.connect(self._picked)

    def _picked(self):
        plane = self.doc.plane
        key = plane and (self.doc.number, plane.x1, plane.z1, plane.x2, plane.z2)
        if key != self._shown:
            self._shown = key
            self.fit_view()
        self.update()

    def fit_view(self):
        plane = self.doc.plane
        if plane is None:
            return
        strips, walls, _switches = self.doc.things()
        heights = [k[1] for s in strips for k in s.knots] + [y for w in walls for y in (w.low, w.high)] or [
            self.doc.end_spot(self.doc.number, "start").y
        ]
        low, high = max(heights) + 150, min(heights) - 350
        self.scale = max(
            0.004, min(2.0, (self.width() - 60) / max(plane.length, 200), (self.height() - 30) / (low - high))
        )
        self.centre = plane.length / 2, (low + high) / 2
        self.update()

    def on_screen(self, s, y, _number=None):
        return (
            (s - self.centre[0]) * self.scale + self.width() / 2,
            (y - self.centre[1]) * self.scale + self.height() / 2,
        )

    def spot(self, p):
        return (
            (p[0] - self.width() / 2) / self.scale + self.centre[0],
            (p[1] - self.height() / 2) / self.scale + self.centre[1],
        )

    def _ground(self):
        plane = self.doc.plane
        key = plane.x1, plane.z1, plane.x2, plane.z2
        if key != self._slice_key:
            self._slice_key, self._slice = key, self.doc.ground.slice(*key)
        return self._slice

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(27, 31, 38))
        doc, plane = self.doc, self.doc.plane
        painter.setPen(QColor(150, 155, 165))
        if plane is None:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _tr("Side view of the selected path"))
            return
        # Metres of nothing are hard to judge: a line every 256 units, brighter every 1024.
        step = 256 if self.scale > 0.04 else 1024
        for axis, length in ((0, self.width()), (1, self.height())):
            first, last = self.spot((0, 0))[axis], self.spot((self.width(), self.height()))[axis]
            n = math.ceil(first / step)
            while n * step < last:
                at = self.on_screen(n * step, n * step)[axis]
                painter.setPen(QColor(255, 255, 255, 26 if (n * step) % 1024 == 0 else 12))
                painter.drawLine(
                    QPointF(at, 0) if axis == 0 else QPointF(0, at),
                    QPointF(at, length if axis == 0 else at) if axis == 0 else QPointF(self.width(), at),
                )
                n += 1
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(120, 126, 138), 1))
        for a, b in self._ground():
            painter.drawLine(QPointF(*self.on_screen(*a)), QPointF(*self.on_screen(*b)))
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1, Qt.PenStyle.DashLine))
        for s in (0, plane.length):
            x = self.on_screen(s, 0)[0]
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        for end, other in (("start", plane.start), ("end", plane.end)):
            if not 0 < other <= len(doc.collision.planes):
                continue
            next_plane = doc.collision.planes[other - 1]
            shift = -next_plane.length if end == "start" else plane.length
            painter.setPen(QPen(QColor(120, 220, 140, 110), 2))
            for strip in doc.things(other)[0]:
                painter.drawPolyline(
                    QPolygonF([QPointF(*self.on_screen(s + shift, y)) for s, y in strip.knots])
                )
            at = self.on_screen(
                (
                    shift + next_plane.length / 2
                    if abs(next_plane.length * self.scale) < 200
                    else (-60 / self.scale if end == "start" else plane.length + 60 / self.scale)
                ),
                0,
            )[0]
            painter.setPen(QColor(150, 200, 160))
            painter.drawText(QPointF(at - 15, self.height() - 8), _tr("Path {0}").format(other))
        for strip, knots in self.shown_strips():
            color = QColor.fromRgbF(*rgb_of(strip.kind))
            picked = strip is doc.thing
            points = [QPointF(*self.on_screen(*k)) for k in knots]
            painter.setPen(QPen(PICKED if picked else color, 4 if picked else 3))
            painter.drawPolyline(QPolygonF(points))
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            for n, p in enumerate(points):
                painter.setBrush(PICKED if picked and n == doc.knot else KNOT if picked else color)
                size = 6 if picked and n == doc.knot else 4 if picked else 3
                painter.drawEllipse(p, size, size)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        for wall, (s, low, high) in self.shown_walls():
            color, picked = QColor.fromRgbF(*rgb_of(wall.kind)), wall is doc.thing
            a, b = QPointF(*self.on_screen(s, low)), QPointF(*self.on_screen(s, high))
            painter.setPen(QPen(PICKED if picked else color, 4 if picked else 3))
            painter.drawLine(a, b)
            # Small arrows: who it stops.
            painter.setPen(QPen(color, 1.5))
            for t in (0.25, 0.5, 0.75) if abs(a.y() - b.y()) > 24 else (0.5,):
                y = a.y() + (b.y() - a.y()) * t
                tip, back = a.x() - 2 * wall.against, a.x() - 11 * wall.against
                painter.drawLine(QPointF(back, y), QPointF(tip, y))
                painter.drawLine(QPointF(tip, y), QPointF(tip - 4 * wall.against, y - 3))
                painter.drawLine(QPointF(tip, y), QPointF(tip - 4 * wall.against, y + 3))
            if picked:
                painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
                painter.setBrush(KNOT)
                painter.drawEllipse(a, 4, 4)
                painter.drawEllipse(b, 4, 4)
                painter.setBrush(Qt.BrushStyle.NoBrush)
        font = QFont(painter.font())
        font.setPixelSize(11)
        painter.setFont(font)
        for switch in doc.things()[2]:
            y = doc.y_at(doc.number, switch.s, switch.height)
            at = self.on_screen(switch.s, (y or 0) - 60)
            _switch_mark(painter, at, switch.way, switch is doc.thing)
            painter.setPen(QColor(230, 230, 235))
            painter.drawText(QPointF(at[0] + 10, at[1] + 4 + APART.get(switch.way, 0)), str(switch.dest))
        if doc.start and doc.start[0] == doc.number:
            y = doc.y_at(doc.number, doc.start[1])
            if y is not None:
                a, b = self.on_screen(doc.start[1], y), self.on_screen(doc.start[1], y - 280)
                painter.setPen(QPen(START, 2))
                painter.drawLine(QPointF(*a), QPointF(*b))
                painter.drawText(QPointF(b[0] + 5, b[1] + 8), _tr("Start"))
        if doc.tool in ON_PATH and self._pointer:
            s, y = self.spot(self._pointer)
            s = max(0.0, min(plane.length, s))
            painter.setPen(QPen(DRAFT, 2, Qt.PenStyle.DashLine))
            points = list(doc.draft or [])
            if points:
                points.append(
                    (points[-1][0], y)
                    if doc.tool == "wall"
                    else (s, points[-1][1]) if doc.tool == "layer" else (s, y)
                )
                painter.drawPolyline(QPolygonF([QPointF(*self.on_screen(*k)) for k in points]))
            painter.drawEllipse(QPointF(*self.on_screen(plane.stop_near(s), y)), 4, 4)

    # --- the mouse ----------------------------------------------------------

    def mousePressEvent(self, event):
        p = event.position().x(), event.position().y()
        doc = self.doc
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan = p, self.centre, False
            return
        if doc.plane is None or event.button() != Qt.MouseButton.LeftButton:
            return
        s, y = self.spot(p)
        if doc.tool in ON_PATH:
            self.press_path(s, y, max(8, NEAR * 1.5 / self.scale))
            return
        if doc.tool == "start":
            number, s = doc.number, max(0.0, min(doc.plane.length, s))
            doc.change(lambda: setattr(doc, "start", (number, s)) or setattr(doc, "start_changed", True))
            doc.use("select")
            return
        found = self.hit_path(p)
        self.grab(*found) if found else doc.pick(doc.number)

    def mouseMoveEvent(self, event):
        p = self._pointer = event.position().x(), event.position().y()
        if self._pan is not None:
            start, centre, _moved = self._pan
            moved = _moved or math.dist(start, p) > 4
            self._pan = start, centre, moved
            if moved:
                self.centre = (
                    centre[0] - (p[0] - start[0]) / self.scale,
                    centre[1] - (p[1] - start[1]) / self.scale,
                )
            self.update()
            return
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.drag_path(*self.spot(p), max(6, NEAR * 0.7 / self.scale))
            self.doc.picked.emit()
            return
        self.update()

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            moved, self._pan = self._pan[2], None
            if not moved and event.button() == Qt.MouseButton.RightButton:
                self.finish()
        elif self._drag is not None:
            self.drop()

    def mouseDoubleClickEvent(self, event):
        p = event.position().x(), event.position().y()
        found = self.hit_path(p) if self.doc.plane is not None and self.doc.tool == "select" else None
        if (
            event.button() == Qt.MouseButton.LeftButton
            and found
            and isinstance(found[0], Strip)
            and found[1] is None
        ):
            if self.doc.add_knot(found[0], self.spot(p)[0]):
                self._drag = self.doc.thing, self.doc.knot
            return
        self.mousePressEvent(event)

    def wheelEvent(self, event):
        p = event.position().x(), event.position().y()
        s, y = self.spot(p)
        self.scale = max(0.004, min(4.0, self.scale * 1.2 ** (event.angleDelta().y() / 120)))
        self.centre = s - (p[0] - self.width() / 2) / self.scale, y - (p[1] - self.height() / 2) / self.scale
        self.update()

    def leaveEvent(self, _event):
        self._pointer = None
        self.update()
