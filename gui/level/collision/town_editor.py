"""The collision of a town: a window over the level where the ground, walls and doors are moved and drawn.

gui/level/collision/town_doc.py has the work, formats/level_collision/town_edit.py what is written. The paths of every other
level are gui/level/collision/collision_editor.py's.
"""

import math
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QColor, QKeySequence, QPolygonF, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from formats.level_collision import town_collision, town_edit
from formats.level_collision.town_edit import FENCE, FENCED, WALL, TownError
from game.levels import new_levels
from gui.i18n import tr as _tr, N_
from gui.level.collision.collision_doc import Ground
from gui.level.collision.collision_views import DRAFT, KNOT, NEAR, PICKED, START, Board
from gui.level.level_viewer import UNIT_SCALE, LevelViewer
from gui.level.collision.town_doc import RISE, TownDoc
from gui.widgets import collision_overlay
from gui.widgets.camera_controls import navigating

TOOLS = (
    (
        "select",
        N_("Select"),
        N_(
            "Click an area to select it. The arrows move it, a dot moves a corner and a square "
            "moves a side. Click a square for arrows that stretch and tilt the area; + adds "
            "another area next to it. Click again to select what is below. Delete removes it."
        ),
    ),
    (
        "path",
        N_("Walkable path"),
        N_(
            "Click points along Tomba's path, then right-click or press Enter. The width of the "
            "floor is set in the box above, and walls are added at its edges."
        ),
    ),
    (
        "floor",
        N_("Walkable area"),
        N_("Drag a rectangle, or click two of its corners. The corners can be moved later."),
    ),
    ("wall", N_("Wall"), N_("Click along the wall, then right-click or Enter.")),
    ("block", N_("Blocked area"), N_("Drag a rectangle that Tomba cannot enter: a house, a well, "
                                     "a stall.")),
)
START_HINT = N_("Click Tomba's starting position on a floor.")
KINDS = {
    "floor": N_("Floor"),
    "stairs": N_("Stairs"),
    "wall": N_("Wall"),
    "door": N_("Door"),
    "zone": N_("Camera area"),
    "ladder": N_("Ladder"),
    "net": N_("Net"),
}
COLORS = {
    "floor": (0.3, 0.9, 0.4),
    "stairs": (0.45, 0.85, 0.9),
    "wall": (1.0, 0.35, 0.3),
    "door": (1.0, 0.85, 0.2),
    "zone": (0.6, 0.6, 0.65),
    "ladder": (0.3, 0.7, 1.0),
    "net": (0.7, 0.5, 1.0),
}
OPEN = QColor("#ff9a3c")  # an edge he can fall off
DRAWN_LINES = ("path", "wall")
DRAWN_BOXES = ("floor", "block")


def door_name(flags):
    way = flags >> 5 & 7
    room = _tr("Door of room {0}").format(flags & 31)
    return room if not way else f"{room} ({way + 1})"


class TownView(Board):
    """The level with its town planes, drawn on."""

    _straight = False

    # --- drawing -----------------------------------------------------------

    def _rebuild_collision(self):
        if self.scene is None or "doc" not in self.__dict__:
            return
        lines = collision_overlay.Lines()
        view = lambda p: (p[2], -p[1], p[0])
        for shape in self.doc.shapes:
            rgb = COLORS[shape.kind]
            if shape.flags & FENCE:
                rgb = tuple(c * 0.7 for c in rgb)
            corners = [view(p) for p in shape.outline()]
            for k in range(4):
                lines.line(corners[k], corners[(k + 1) % 4], rgb)
            if shape.kind != "floor":
                for k in (1, 2):
                    lines.fills.extend((corners[0], corners[k], corners[k + 1]))
                    lines.fill_colors.extend((rgb,) * 3)
        self.collision.set(lines, UNIT_SCALE)
        self._collision_lines = lines

    def _outline(self, points):
        found = [self._pixels(*p) for p in points]
        return found if all(found) else None

    def _shapes(self):
        doc, out = self.doc, []
        for shape, k, a, b in doc.open_edges():
            p, q = shape.outline()[k], shape.outline()[(k + 1) % 4]
            ends = [self._pixels(*(u + (v - u) * t for u, v in zip(p, q))) for t in (a, b)]
            self._line(out, ends, OPEN, 3)
        if doc.start:
            at, top = self._pixels(*doc.start), self._pixels(doc.start[0], doc.start[1] - 280, doc.start[2])
            if at and top:
                out += [("line", [at, top], START.rgba(), 3), ("text", [top], START.rgba(), 12, _tr("Start"))]
        if doc.shape is not None:
            self._picked_shape(out)
        self._draft_shape(out)
        self._handle_shapes(out)
        return out

    def _picked_shape(self, out):
        doc = self.doc
        shape, points = doc.shape, doc.live or doc.shape.outline()
        seen = self._outline(points)
        if seen is None:
            return
        fill = QColor.fromRgbF(*COLORS[shape.kind], 0.22)
        out.append(("area", seen, fill.rgba(), 0))
        self._line(out, [*seen, seen[0]], PICKED, 2)
        if doc.tool != "select":
            return
        for k in range(4):
            (ax, ay), (bx, by) = seen[k], seen[(k + 1) % 4]
            middle = (ax + bx) / 2, (ay + by) / 2
            if shape.flags & WALL and k in shape.sides and doc.live is None:
                (ex, ez), at = doc.outward(k), doc.at(("side", k))
                tip = self._pixels(at[0] + ex * 90, at[1], at[2] + ez * 90)
                if tip and math.dist(tip, middle) > 14:
                    out.append(("arrow", [middle, tip], QColor.fromRgbF(*COLORS["wall"]).rgba(), 2))
            on = doc.part == ("side", k)
            out.append(("box", [middle], (KNOT if on else PICKED).rgba(), 5 if on else 4))
            if shape.flags & WALL:
                out.append(("text", [(middle[0], middle[1] - 15)], PICKED.rgba(), 11, str(k + 1)))
            out.append(("dot", [seen[k]], (KNOT if doc.part == ("corner", k) else PICKED).rgba(), 5))

    def _draft_shape(self, out):
        doc = self.doc
        points, spot = list(doc.draft), None
        if self._pointer and doc.tool != "select" and not self._pull:
            spot = self.spot(*self._pointer)
        if spot:
            points.append(spot)
        if doc.tool in DRAWN_BOXES and len(points) == 2:
            quads = [self.box(*points)]
        elif doc.tool in DRAWN_LINES and len(points) > 1:
            try:
                quads = town_edit.ribbon(points, doc.width if doc.tool == "path" else doc.depth)
            except TownError:
                quads = []
        else:
            quads = []
        for quad in quads:
            seen = [self._pixels(*p) for p in quad]
            self._line(out, [*seen, seen[0]], DRAFT, 2)
        if quads and spot and doc.draft:
            seen = self._pixels(*spot)
            if seen:
                size = (
                    f"{abs(points[1][0] - points[0][0]):.0f} x {abs(points[1][2] - points[0][2]):.0f}"
                    if doc.tool in DRAWN_BOXES
                    else f"{math.dist((points[-2][0], points[-2][2]), (spot[0], spot[2])):.0f}"
                )
                out.append(("text", [(seen[0], seen[1] - 18)], PICKED.rgba(), 12, size))
        for p in points:
            seen = self._pixels(*p)
            if seen:
                out.append(("dot", [seen], DRAFT.rgba(), 4))

    # --- the arrows ----------------------------------------------------------

    def _held(self):
        doc = self.doc
        if doc.tool != "select" or doc.shape is None:
            return []
        what, k = doc.part
        if what == "side":
            return [
                (doc.part, doc.at(), doc.outward(k), ("along", "y") + (("add",) if doc.shape.stands else ()))
            ]
        return [(doc.part, doc.at(), (1.0, 0.0), ("x", "z", "free") + (("y",) if what == "whole" else ()))]

    def _pulled(self, x, y):
        """The new position of the dragged handle for this pointer position."""
        part, what, at, _held = self._pull
        to = self._pulled_to(x, y)
        if to is None:
            return None
        doc = self.doc
        if doc.snap and part[0] == "corner":
            x_, z_ = doc.near_corner(to[0], to[2], to[1])
            to = x_, to[1], z_
        if self._straight and what in ("along", "x", "y", "z", "free", "xy", "zy"):
            to = tuple(round(v / 64) * 64 if abs(v - a) > 1e-6 else v for v, a in zip(to, at))
        return to

    # --- the mouse --------------------------------------------------------------

    def spot(self, x, y):
        """(x, y, z) on the level under a pixel, on a corner when one is close."""
        doc, last = self.doc, self.doc.draft[-1] if self.doc.draft else None
        if last and doc.tool in DRAWN_BOXES:
            point = self._plane_point(x, y, (last[2], -last[1], last[0]), (0.0, 1.0, 0.0))
        else:
            point = self.surface_point(x, y)
            if point is None:
                near = last or (doc.at() if doc.shape is not None else self._middle())
                point = self._plane_point(x, y, (near[2], -near[1], near[0]), (0.0, 1.0, 0.0))
        if point is None:
            return None
        gx, gy, gz = float(point[2]), -float(point[1]), float(point[0])
        if last and self._straight and doc.tool in DRAWN_LINES:
            if abs(gx - last[0]) > abs(gz - last[2]):
                gz = last[2]
            else:
                gx = last[0]
            gy = doc.height(gx, gz, last[1])
        elif doc.snap:
            for shape in doc.shapes:
                for cx, cz in () if shape.flags & FENCE else shape.corners:
                    at = self._pixels(cx, shape.height(cx, cz), cz)
                    if at and math.dist(at, (x, y)) < NEAR and abs(shape.height(cx, cz) - gy) < 200:
                        return float(cx), gy, float(cz)
        return gx, gy, gz

    @staticmethod
    def box(a, b):
        return [(a[0], a[1], a[2]), (b[0], a[1], a[2]), (b[0], a[1], b[2]), (a[0], a[1], b[2])]

    def _middle(self):
        """A height to draw at where there is no mesh."""
        for shape in reversed(self.doc.shapes):
            if shape.stands:
                return shape.middle()
        points = self._positions()
        z, y, x = (points.min(axis=0) + points.max(axis=0)) / 2 * UNIT_SCALE if len(points) else (0, 0, 0)
        return x, -y, z

    def under(self, x, y):
        """The planes drawn under a pixel, the smallest on the screen first."""
        found = []
        for n, shape in enumerate(self.doc.shapes):
            seen = self._outline(shape.outline())
            if seen and QPolygonF([QPointF(*p) for p in seen]).containsPoint(
                QPointF(x, y), Qt.FillRule.OddEvenFill
            ):
                found.append((abs(town_edit.area(seen)), n))
        return [n for _size, n in sorted(found)]

    def part_at(self, x, y):
        """The corner or side mark of the picked plane under a pixel, or None."""
        seen = self._outline(self.doc.shape.outline()) if self.doc.shape is not None else None
        if seen is None:
            return None
        marks = [("corner", k, seen[k]) for k in range(4)] + [
            ("side", k, ((seen[k][0] + seen[(k + 1) % 4][0]) / 2, (seen[k][1] + seen[(k + 1) % 4][1]) / 2))
            for k in range(4)
        ]
        what, k, at = min(marks, key=lambda m: math.dist(m[2], (x, y)))
        return (what, k) if math.dist(at, (x, y)) <= 9 else None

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
        doc, self._pointer = self.doc, (x, y)
        self._straight = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._pressed = x, y
        event.accept()
        if doc.tool == "start":
            spot = self.spot(x, y)
            height = doc.floor_at(spot[0], spot[2], spot[1]) if spot else None
            if height is None:
                doc.said.emit(_tr("Point at a floor."))
                return
            doc.change(lambda: setattr(doc, "start", (round(spot[0]), round(height), round(spot[2]))))
            doc.use("select")
        elif doc.tool != "select":
            spot = self.spot(x, y)
            if spot is None:
                doc.said.emit(_tr("Point at the level."))
            elif doc.tool in DRAWN_BOXES and doc.draft:
                self._end_box(spot)
            else:
                doc.draft = [*doc.draft, spot]
                doc.picked.emit()
        else:
            held, mark = self._handle_at(x, y), self.part_at(x, y)
            if mark and mark != doc.part and not (held and held[1] == "add"):
                doc.pick(doc.index, mark)
                held = None
                self._take(mark, "along" if mark[0] == "side" else "free", x, y)
            elif held and held[1] == "add":
                self._go_on(held[0][1], (x, y))
            elif held:
                self._take(*held, x, y)
            else:
                found = self.under(x, y)
                again = doc.index in found
                doc.pick(
                    found[(found.index(doc.index) + 1) % len(found)] if again else found[0] if found else None
                )

    def _end_box(self, spot):
        doc = self.doc
        a, doc.draft = doc.draft[0], []
        if abs(spot[0] - a[0]) < 8 or abs(spot[2] - a[2]) < 8:
            doc.picked.emit()
            return
        made = (doc.add_floor if doc.tool == "floor" else doc.add_block)(self.box(a, spot))
        if made:
            doc.use("select")

    def mouseMoveEvent(self, event):
        p, doc = event.position(), self.doc
        self._pointer = p.x(), p.y()
        self._straight = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if self._pull is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if doc.live or math.dist(self._pointer, self._pressed) > 3:
                to = self._pulled(*self._pointer)
                if to is not None and all(abs(v) < 32000 for v in to):
                    doc.live = doc.taken(self._pull[0], to)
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
        doc, p = self.doc, event.position()
        if event.button() == Qt.MouseButton.LeftButton:
            if self._pull is not None:
                points, self._pull, doc.live = doc.live, None, None
                if points:
                    doc.reshape(points)
                self.update()
            elif (
                doc.tool in DRAWN_BOXES
                and len(doc.draft) == 1
                and self._pressed
                and math.dist(self._pressed, (p.x(), p.y())) > 8
            ):
                spot = self.spot(p.x(), p.y())
                if spot:
                    self._end_box(spot)
            event.accept()
            return
        if self.views.pan is not None:
            self.views.pan = None
        super(LevelViewer, self).mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.RightButton and self._still == self.camera_controls.status_text():
            self.finish()

    def mouseDoubleClickEvent(self, event):
        if self.doc.tool in DRAWN_LINES and event.button() == Qt.MouseButton.LeftButton:
            self.finish()
        else:
            self.mousePressEvent(event)

    def finish(self):
        """Make what is being drawn. True when there was something."""
        doc = self.doc
        if not doc.draft:
            return False
        points, doc.draft = doc.draft, []
        if doc.tool in DRAWN_LINES and len(points) > 1:
            if (doc.add_path if doc.tool == "path" else doc.add_wall)(points):
                doc.use("select")
        doc.picked.emit()
        return True

    def _go_on(self, side, at):
        """The menu of a side's +."""
        doc, menu = self.doc, QMenu(self)
        rows = [
            (menu.addAction(_tr("Floor from here")), lambda: doc.extend(side)),
            (menu.addAction(_tr("Stairs up")), lambda: doc.extend(side, RISE)),
            (menu.addAction(_tr("Stairs down")), lambda: doc.extend(side, -RISE)),
            (menu.addAction(_tr("Wall on this side")), lambda: doc.close(side)),
        ]
        picked = menu.exec(self.mapToGlobal(QPoint(int(at[0]) + 8, int(at[1]) + 8)))
        next((work for action, work in rows if action is picked), lambda: None)()

    # --- the camera ----------------------------------------------------------------

    def frame_path(self, above=False):
        """The camera to what is picked, or all of the set."""
        doc = self.doc
        shapes = [doc.shape] if doc.shape is not None else doc.shapes
        if not shapes:
            return self.frame_level()
        points = np.array([p for s in shapes for p in s.outline()], dtype=float)
        low, high = points.min(axis=0), points.max(axis=0)
        x, y, z = (low + high) / 2 / UNIT_SCALE
        radius = max(400.0, float(np.linalg.norm(high - low)) / 2) / UNIT_SCALE
        camera, extent = self.camera_controls, self.camera_controls.scene_extent
        heading = camera.camera_angle_h if doc.shape is not None else -90.0
        self.views.frame((z, -y, x), radius * 1.25)
        camera.frame((z, -y, x), radius, heading, 89.0 if above else 45.0, margin=1.15 if above else 1.4)
        camera.set_scene_radius(radius, extent)
        self.update()


def open_editor(panel):
    """The window for the town on screen; the one already open for it comes to the front."""
    title = _tr("Town collision editor")
    old = getattr(panel, "_collision_editor", None)
    if old is not None:
        if old.chunk == panel.chunk:
            old.raise_()
            old.activateWindow()
            return old
        if not old.close():
            return None
    try:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            window = TownEditor(panel)
        finally:
            QApplication.restoreOverrideCursor()
    except (ValueError, OSError, IndexError) as exc:
        QMessageBox.warning(panel, title, str(exc))
        return None
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    panel._collision_editor = window
    window.show()
    return window


class TownEditor(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel, self.chunk, self.scene = panel, panel.chunk, panel.scene
        self.title = panel.level_label.text() or f"AREA_{panel.chunk:02X}"
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.level = panel.new_levels.get(self.chunk)
        self.path, self.exe_path = self.scene.overlay_path, panel.exe_path
        viewer = panel.viewer
        self._mesh = viewer._positions() * UNIT_SCALE, np.asarray(viewer.model_data["faces"], dtype=np.int64)
        self.doc = TownDoc(
            Path(self.path).read_bytes(),
            Path(self.exe_path).read_bytes(),
            self._ground,
            self.level is not None,
        )

        self.view = TownView(self.doc, self)
        self.view.set_vram(viewer.vram_raw_bytes, viewer.vram_qimage)
        self.view.load_scene(panel.scene, frame=False)
        camera, seen = self.view.camera_controls, viewer.camera_controls
        camera.set_scene_radius(seen.scene_radius, seen.scene_extent)
        for name in (
            "camera_x",
            "camera_y",
            "camera_z",
            "camera_angle_h",
            "camera_angle_v",
            "orbit_distance",
        ):
            setattr(camera, name, getattr(seen, name))
        self.view.collision_edit_action.setVisible(False)

        self._filling = False
        self._build()
        self.doc.changed.connect(self._changed)
        self.doc.picked.connect(self._picked)
        self.doc.said.connect(self.say)
        self._show_set()
        self._changed()
        self._picked()
        self.resize(1380, 860)
        settings = QSettings("Tomba2Edit", "Tomba2Edit")
        if settings.value("collisionEditor/geometry"):
            self.restoreGeometry(settings.value("collisionEditor/geometry"))
        if not self.doc.shapes:
            self.doc.use("path")

    def _of_set(self, instance, number):
        """Whether a piece of the level is where a set of planes is. A room is made of objects, like all in it."""
        if not number:
            return instance.scene is None
        return (
            instance.scene is not None
            and town_collision.room_dataset(self.scene.area_index, instance.scene - 1) == number
        )

    def _ground(self, number):
        viewer_instances, (points, faces) = self.panel.viewer.instances, self._mesh
        rooms = [
            i
            for i in viewer_instances
            if (number or i.role == "room") and i.face_count and self._of_set(i, number)
        ]
        chosen = [faces[i.first_face : i.first_face + i.face_count] for i in rooms]
        return Ground(points, np.concatenate(chosen) if chosen else np.zeros((0, 3), dtype=np.int64))

    def _show_set(self):
        number = self.doc.number
        objects = self.objects.isChecked() or number > 0
        self.objects.setEnabled(not number)
        self.view.set_hidden_groups(
            {
                i.index
                for i in self.scene.instances
                if not self._of_set(i, number) or not objects and i.role != "room"
            }
        )
        self.view.update()

    # --- the window ------------------------------------------------------------------

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)

        def button(text, work, tip=""):
            made = QPushButton(text)
            made.setAutoDefault(False)
            made.setToolTip(tip)
            made.clicked.connect(lambda: work())
            return made

        def spin(low, high, work):
            box = QSpinBox()
            box.setRange(low, high)
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda v: self._filling or work(v))
            return box

        bar, tools = QHBoxLayout(), QToolBar(self)
        tools.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        group, self.tools = QActionGroup(self), {}
        for n, (key, name, hint) in enumerate(TOOLS, 1):
            action = QAction(_tr(name), self, checkable=True)
            action.setToolTip(f"{_tr(hint)}  ({n})")
            action.triggered.connect(lambda _=False, k=key: self._use(k))
            group.addAction(action)
            tools.addAction(action)
            self.tools[key] = action
        bar.addWidget(tools)
        bar.addStretch(1)
        self.undo_button = button(_tr("Undo"), self.doc.undo)
        self.redo_button = button(_tr("Redo"), self.doc.redo)
        self.save_button = button(
            _tr("Apply to level"),
            self.save,
            _tr("Apply the collision to the level. Save Project saves it, Test run lets you try "
                "it."),
        )
        for made in (self.undo_button, self.redo_button, self.save_button):
            bar.addWidget(made)
        outer.addLayout(bar)

        options = QHBoxLayout()
        self.set_box = QComboBox()
        for number in range(len(self.doc.sets)):
            self.set_box.addItem(
                (
                    _tr("Streets")
                    if not number
                    else _tr("Rooms") if number == 1 else _tr("Rooms {0}").format(number)
                ),
                number,
            )
        self.set_box.setToolTip(_tr("The game has separate collision for the outside and the "
                                    "inside of houses."))
        self.set_box.currentIndexChanged.connect(self._set_changed)
        options.addWidget(self.set_box)
        options.addWidget(button(_tr("From above"), lambda: self._above(), _tr("Look straight down on it.")))
        options.addWidget(
            button(_tr("Show"), lambda: self.view.frame_path(), _tr("Move the camera to it (F)."))
        )
        self.width_box = spin(48, 4000, lambda v: setattr(self.doc, "width", v))
        self.width_box.setValue(self.doc.width)
        self.depth_box = spin(32, 2000, lambda v: setattr(self.doc, "depth", v))
        self.depth_box.setValue(self.doc.depth)
        self.fence = QCheckBox(_tr("Walls at its open edges"))
        self.fence.setChecked(True)
        self.fence.setToolTip(
            _tr(
                "Edges of a new floor without a neighbour get walls, so that Tomba can't fall "
                "off. The walls move with the floor and are removed where another floor meets it."
            )
        )
        self.fence.toggled.connect(lambda on: setattr(self.doc, "fence", on))
        self.option_rows = []
        for keys, label, widget in (
            (("path",), _tr("Width:"), self.width_box),
            (("wall",), _tr("Thickness:"), self.depth_box),
            (("path", "floor"), None, self.fence),
        ):
            name = QLabel(label or "")
            name.setVisible(False)
            options.addWidget(name)
            options.addWidget(widget)
            self.option_rows.append((keys, name if label else None, widget))
        self.snap = QCheckBox(_tr("Snap to geometry"))
        self.snap.setChecked(True)
        self.snap.setToolTip(_tr("New points snap to the level's mesh, and corners snap to each "
                                 "other."))
        self.snap.toggled.connect(lambda on: setattr(self.doc, "snap", on))
        options.addWidget(self.snap)
        options.addStretch(1)
        self.objects = QCheckBox(_tr("Show objects"))
        self.objects.toggled.connect(lambda _on: self._show_set())
        options.addWidget(self.objects)
        self.room = QLabel()
        options.addWidget(self.room)
        outer.addLayout(options)

        middle = QSplitter(Qt.Orientation.Horizontal)
        middle.addWidget(self.view)
        side = QWidget()
        column = QVBoxLayout(side)
        column.setContentsMargins(4, 0, 4, 0)
        self.group = QGroupBox(_tr("Picked area"))
        form = QFormLayout(self.group)
        self.kind_box = QComboBox()
        self.kind_box.currentIndexChanged.connect(
            lambda n: self._filling or self._kind(self.kind_box.itemData(n))
        )
        form.addRow(_tr("Is a:"), self.kind_box)
        self.place = [spin(-32000 if n == 1 else 0, 32000, lambda _v: self._place()) for n in range(3)]
        for box, axis in zip(self.place, "XYZ"):
            box.setPrefix(axis + "  ")
        row = QHBoxLayout()
        for n in (0, 2, 1):
            row.addWidget(self.place[n])
        self.place_label = QLabel()
        form.addRow(self.place_label)
        form.addRow(row)
        self.closed = QCheckBox(_tr("Walls at its open edges"))
        self.closed.setToolTip(self.fence.toolTip())
        self.closed.toggled.connect(
            lambda on: self._filling
            or self.doc.set_flags(self.doc.shape.flags & ~FENCED | (FENCED if on else 0))
        )
        form.addRow(self.closed)
        self.sides_label = QLabel(_tr("Pushes him out through side:"))
        self.sides_label.setToolTip(
            _tr(
                "Tomba is pushed out of the wall through the nearest of these sides. The view "
                "shows their numbers."
            )
        )
        form.addRow(self.sides_label)
        self.sides, row = [], QHBoxLayout()
        for k in range(4):
            check = QCheckBox(str(k + 1))
            check.toggled.connect(lambda on, n=k: self._filling or self.doc.set_side(n, on))
            self.sides.append(check)
            row.addWidget(check)
        form.addRow(row)
        row = QGridLayout()
        for n, made in enumerate(
            (
                button(_tr("Onto geometry"), self.doc.to_ground, _tr("Place its corners on the level's mesh.")),
                button(_tr("Duplicate"), self.doc.duplicate),
                button(_tr("Delete"), self.doc.remove),
            )
        ):
            row.addWidget(made, n // 2, n % 2)
        form.addRow(row)
        column.addWidget(self.group)
        self.start_button = button(_tr("Level starts here…"), lambda: self.doc.use("start"), _tr(START_HINT))
        self.start_button.setVisible(self.level is not None)
        column.addWidget(self.start_button)
        self.clear_button = button(_tr("Remove all collision"), self._clear, _tr("Start from nothing."))
        column.addWidget(self.clear_button)
        self.open_label = QLabel()
        self.open_label.setWordWrap(True)
        self.open_label.setStyleSheet("color: #d08030")
        column.addWidget(self.open_label)
        column.addStretch(1)
        side.setMinimumWidth(290)
        middle.addWidget(side)
        middle.setStretchFactor(0, 1)
        middle.setSizes([1080, 290])
        outer.addWidget(middle, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        outer.addWidget(self.hint)
        self._quiet = QTimer(self, singleShot=True)
        self._quiet.timeout.connect(self._show_hint)

        def key(sequence, work):
            QShortcut(QKeySequence(sequence), self, activated=work)

        key("Ctrl+Z", self.doc.undo)
        key("Ctrl+Y", self.doc.redo)
        key("Ctrl+Shift+Z", self.doc.redo)
        key("Delete", self.doc.remove)
        key("Ctrl+D", self.doc.duplicate)
        key("Return", self._stop)
        key("Enter", self._stop)
        key("Ctrl+S", self.save)

    # --- what the panel does -------------------------------------------------------------

    def _use(self, tool):
        self.doc.use(tool)
        self.view.setFocus()

    def _stop(self):
        if not self.view.finish():
            self._use("select")

    def _above(self):
        index, self.doc.index = self.doc.index, None
        self.view.frame_path(above=True)
        self.doc.index = index

    def keyPressEvent(self, event):
        number = event.key() - Qt.Key.Key_1  # not the number pad's, which turns the view
        if 0 <= number < len(TOOLS) and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self._use(TOOLS[number][0])
        else:
            super().keyPressEvent(event)

    def reject(self):
        """Escape: first what is being drawn, then the tool, never the window."""
        if self.doc.draft:
            self.doc.draft = []
            self.doc.picked.emit()
        elif self.doc.tool != "select":
            self._use("select")
        elif self.doc.index is not None:
            self.doc.pick(None)

    def say(self, text):
        self.hint.setText(text)
        self.hint.setStyleSheet("font-weight: bold")
        self._quiet.start(6000)

    def _show_hint(self):
        self.hint.setStyleSheet("")
        self.hint.setText(_tr(next((h for k, _n, h in TOOLS if k == self.doc.tool), START_HINT)))

    def _set_changed(self, n):
        if not self._filling:
            self.doc.show_set(self.set_box.itemData(n))
            self._show_set()
            self.view.frame_path()

    def _kind(self, flags):
        if flags is not None:
            self.doc.turn_into(flags)

    def _place(self):
        doc, to = self.doc, tuple(box.value() for box in self.place)
        if doc.part[0] == "corner":
            to = to[0], doc.at()[1], to[2]
        doc.reshape(doc.taken(doc.part, to))

    def _clear(self):
        if (
            QMessageBox.question(
                self,
                self.windowTitle(),
                _tr(
                    "Remove every floor, wall and door area of this set? Without its door areas "
                    "a house can't be entered."
                ),
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.doc.clear()
            self.doc.use("path")

    # --- showing the state ------------------------------------------------------------------

    def _changed(self):
        doc = self.doc
        self.setWindowTitle(_tr("Town collision editor") + " - " + self.title + (" *" if doc.dirty else ""))
        self.undo_button.setEnabled(bool(doc.done))
        self.redo_button.setEnabled(bool(doc.undone))
        self.save_button.setEnabled(doc.dirty)
        self._filling = True
        self.set_box.setCurrentIndex(doc.number)
        self._filling = False
        try:
            size, limit = doc.room()
            self.room.setText(_tr("{0:,} of {1:,} bytes").format(size, limit))
            self.room.setStyleSheet("color: #d04040" if size > limit else "")
        except TownError as exc:
            self.room.setText(str(exc))
        self.open_label.setText(
            _tr("Orange edges are open: Tomba falls out of the level there.") if doc.open_edges() else ""
        )

    def _picked(self):
        doc, shape = self.doc, self.doc.shape
        if doc.live is not None:
            self._fill_place()
            return
        if doc.tool in self.tools:
            self.tools[doc.tool].setChecked(True)
        for keys, label, widget in self.option_rows:
            widget.setVisible(doc.tool in keys)
            if label:
                label.setVisible(doc.tool in keys)
        self.group.setVisible(shape is not None)
        self.start_button.setEnabled(any(s.stands for s in doc.sets[0]) and doc.number == 0)
        if shape is not None:
            self._filling = True
            try:
                self._fill(shape)
            finally:
                self._filling = False
        if not self._quiet.isActive():
            self._show_hint()

    def _fill(self, shape):
        box, wall = self.kind_box, bool(shape.flags & WALL)
        box.clear()
        for name, flags in (
            (_tr("Floor"), 0),
            (_tr("Wall"), WALL),
            *((door_name(f), f) for f in self.doc.doors),
        ):
            box.addItem(name, flags)
        low = shape.flags & 0xFFFF
        if wall:
            box.setCurrentIndex(1)
        elif shape.kind in ("floor", "stairs"):
            box.setItemText(0, _tr(KINDS[shape.kind]))
            box.setCurrentIndex(0)
        elif low in self.doc.doors:
            box.setCurrentIndex(box.findData(low))
        else:
            box.addItem(_tr(KINDS[shape.kind]), None)
            box.setCurrentIndex(box.count() - 1)
        floor = shape.kind in ("floor", "stairs")
        self.closed.setVisible(floor)
        self.closed.setChecked(bool(shape.flags & FENCED))
        self.sides_label.setVisible(wall)
        for k, check in enumerate(self.sides):
            check.setVisible(wall)
            check.setChecked(wall and k in shape.sides)
        self._fill_place()

    def _fill_place(self):
        filling, self._filling = self._filling, True
        what, k = self.doc.part
        self.place_label.setText(
            _tr("Its middle:")
            if what == "whole"
            else (
                _tr("Middle of side {0}:").format(k + 1)
                if what == "side"
                else _tr("Corner {0}:").format(k + 1)
            )
        )
        for box, value in zip(self.place, self.doc.at()):
            box.setValue(round(value))
        self.place[1].setEnabled(what != "corner")
        self._filling = filling

    # --- saving ---------------------------------------------------------------------------------

    def save(self):
        """Put it in the level. True when it is there."""
        panel, doc, title = self.panel, self.doc, _tr("Town collision editor")
        if not doc.dirty:
            return True
        try:
            if panel._loading:
                raise ValueError(_tr("Wait until the level is loaded."))
            if panel.chunk != self.chunk or panel.scene is None or not panel.apply_changes():
                raise ValueError(_tr("Open this window's level first."))
            path, exe_path = panel.scene.overlay_path, panel.exe_path
            exe = Path(exe_path).read_bytes()
            now = Path(path).read_bytes()
            if town_edit.read(now) != town_edit.read(doc.overlay):
                raise ValueError(
                    _tr(
                        "The level's files changed after this window was opened, so its "
                        "collision can't be applied."
                    )
                )
            overlay = town_edit.write(now, doc.sets, doc.whole, exe)
            if doc.start:
                numbers = sorted(self.level.arrivals) or [self._first_arrival(exe)]
                x, y, z = doc.start
                overlay = new_levels.with_start(overlay, exe, numbers, (x, y - 140, z), 0)
            panel._placement_files.update(panel._write_placement_files({path: overlay}))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, title, str(exc))
            return False
        panel._scene_memory_cache.clear()
        panel.load_area(panel.chunk, keep_camera=True, keep_view=None)
        doc.kept(overlay, exe)
        self._changed()
        self.say(_tr("The collision was applied to the level. Save Project to keep it."))
        return True

    def _first_arrival(self, exe):
        """The entrance a test run opens a level with that nothing leads to."""
        from game.playtest import level_run
        from game.playtest.level_run import SCRIPTED

        area = self.scene.area_index
        return next(
            (r[0] for r in level_run.arrivals_for(exe, area) if r[0] not in SCRIPTED.get(area, ())), 0
        )

    def closeEvent(self, event: QEvent):
        if self.doc.dirty:
            answer = QMessageBox.question(
                self,
                _tr("Town collision editor"),
                _tr("Apply the changes to the level before closing?"),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if (
                answer == QMessageBox.StandardButton.Cancel
                or answer == QMessageBox.StandardButton.Yes
                and not self.save()
            ):
                event.ignore()
                return
        QSettings("Tomba2Edit", "Tomba2Edit").setValue("collisionEditor/geometry", self.saveGeometry())
        if getattr(self.panel, "_collision_editor", None) is self:
            self.panel._collision_editor = None
        event.accept()
