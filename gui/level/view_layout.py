"""Four cameras sharing the level's buffers and selection in one GL widget."""

import math

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import QAction, QActionGroup, QMatrix4x4
from PyQt6.QtWidgets import QComboBox, QLabel

from gui.i18n import tr as _tr
from gui.widgets.halo import Halo

# The indexes are also the numpad shortcuts. The perspective camera stays in the upper right, even
# when the other panes are zoomed.
AXES = {7: ((1, 0, 0), (0, 0, -1)), 8: ((1, 0, 0), (0, 1, 0)), 9: ((0, 0, -1), (0, 1, 0))}

# What each view turns on: textures, vertex colours, wireframe, collider IDs.
LOOKS = {
    0: (True, True, False, False),
    1: (True, False, True, False),
    2: (False, True, False, False),
    5: (True, True, False, True),
    **dict.fromkeys((4, 6), (True, True, False, False)),
    **dict.fromkeys((3, 7, 8, 9), (False, False, True, False)),
}

# Range of a flat view in both directions at any zoom. A level's coordinates are 16-bit, so nothing
# is further away.
DEPTH = 70.0


class ViewLayout:
    def __init__(self, viewer):
        self.viewer = viewer
        self.mode = self.active = 5
        self.drawing = None
        self.pan = None
        self.looks = {}  # {pane of a quad: the Num view it is drawn as}
        self.frame((0, 0, 0), 5)
        # Not shown: View > View layout and the Num keys drive it.
        self.box = QComboBox(viewer)
        self.box.hide()
        self.box.setAccessibleName(_tr("View layout"))
        names = (
            _tr("Quad · textured perspective"),
            _tr("Perspective · textures and wireframe"),
            _tr("Perspective · vertex colours"),
            _tr("Quad · wireframe level"),
            _tr("Quad · textured level"),
            _tr("Perspective · edit"),
            _tr("Perspective · clean"),
            _tr("Top"),
            _tr("Front"),
            _tr("Side"),
        )
        for key, name in enumerate(names):
            self.box.addItem(f"Num {key}   {name}")
        self.names = names
        self.box.setCurrentIndex(5)
        self.box.currentIndexChanged.connect(self.change)
        self.group = QActionGroup(viewer)
        self.actions = []
        for key, name in enumerate(names):
            action = QAction(f"Num {key}   {name}", viewer)
            action.setCheckable(True)
            action.setChecked(key == 5)
            action.triggered.connect(lambda _=False, k=key: self.choose(k))
            self.group.addAction(action)
            self.actions.append(action)
        self.box.currentIndexChanged.connect(lambda k: self.actions[k].setChecked(True))
        self.labels = {}
        for key in (7, 5, 8, 9):
            label = QLabel(_tr("Perspective") if key == 5 else names[key], viewer)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setObjectName("viewerOverlay")
            Halo(label)
            label.adjustSize()
            label.hide()
            self.labels[key] = label

    def show_info(self):
        """The two boxes along the bottom: in every single view but the clean one (Num 6),
        unless View turns them off."""
        v = self.viewer
        for label in (v.stats_label, v.controls_label):
            label.setVisible(v.info_action.isChecked() and not self.quad and self.mode != 6)
        v._place_labels()

    @property
    def dragging(self):
        """Whether the mouse is moving a camera now."""
        camera = self.viewer.camera_controls
        return self.pan is not None or camera.camera_mode or camera.orbit_mode is not None

    def choose(self, mode):
        """What Num `mode` does. While a view is dragged only its look changes, never the layout."""
        if self.dragging or self.viewer._context_press is not None:
            if self.quad:
                self.looks[self.active] = mode
                self.viewer.update()
                return
            if self.ortho or mode in AXES or mode in (0, 3, 4):
                self._tick(mode)
                return
        if mode == self.box.currentIndex():
            self.change(mode)  # back to its own look
        else:
            self.box.setCurrentIndex(mode)

    def _tick(self, mode):
        v = self.viewer
        for action, on in zip(
            (v.texture_mode_action, v.colours_action, v.wireframe_action, v.collider_ids_action), LOOKS[mode]
        ):
            if action is not v.collider_ids_action or v.IDS_BY_VIEW:
                action.setChecked(on)

    def follow_ticks(self):
        """A Rendering tick was changed: it goes for every pane."""
        self.looks.clear()
        self.viewer.update()

    def change(self, mode):
        self.mode = mode
        self.looks.clear()
        self.active = mode if mode in AXES else 5
        self.pan = None
        v = self.viewer
        v.translation_gizmo._sync_key = None
        v._warp_depth_key = None
        self._tick(mode)
        self.show_info()
        for label in self.labels.values():
            label.adjustSize()
            label.setVisible(self.quad)
        v.setFocus()
        v.update()

    def frame(self, centre, radius):
        self.centres = {key: np.array(centre, dtype=float) for key in AXES}
        self.spans = {key: max(0.1, radius * 1.08) for key in AXES}

    @property
    def quad(self):
        return self.mode in (0, 3, 4)

    @property
    def pane(self):
        return self.active if self.drawing is None else self.drawing

    @property
    def ortho(self):
        return self.pane in AXES

    @property
    def shown(self):
        """The Num view this pane is drawn as."""
        return self.looks.get(self.pane, self.mode)

    @property
    def look(self):
        """(textures, vertex colours, wireframe) of this pane."""
        if self.pane in self.looks:
            return LOOKS[self.shown][:3]
        v = self.viewer
        return tuple(a.isChecked() for a in (v.texture_mode_action, v.colours_action, v.wireframe_action))

    @property
    def wire(self):
        """Whether the level is its lines alone."""
        return (self.shown == 0 and self.ortho) or self.look == (False, False, True)

    @property
    def weather(self):
        """Where rain, snow and blowing clouds show: the textured perspective, alone or in a quad. None in
        a wireframe view or one of the vertex colours."""
        return self.rect(5) if self.looks.get(5, self.mode) in (0, 4, 5, 6) else None

    def draw_pane(self, key, draw):
        """Run `draw` with the camera and the GL viewport of one pane."""
        v = self.viewer
        x, y, w, h = map(int, GL.glGetIntegerv(GL.GL_VIEWPORT))
        sx, sy = w / max(1, v.width()), h / max(1, v.height())
        r = self.rect(key)
        bounds = (
            x + round(r.x() * sx),
            y + h - round((r.bottom() + 1) * sy),
            round(r.width() * sx),
            round(r.height() * sy),
        )
        before, self.drawing = self.drawing, key
        GL.glEnable(GL.GL_SCISSOR_TEST)
        try:
            GL.glScissor(*bounds)
            GL.glViewport(*bounds)
            draw()
        finally:
            self.drawing = before
            GL.glViewport(x, y, w, h)
            GL.glDisable(GL.GL_SCISSOR_TEST)

    def rect(self, key):
        v = self.viewer
        if not self.quad:
            return v.rect()
        top = 0
        x, y = v.width() // 2, (v.height() + top) // 2
        left = key in (7, 8)
        upper = key in (5, 7)
        return QRect(
            0 if left else x + 1,
            top if upper else y + 1,
            max(1, x if left else v.width() - x - 1),
            max(1, y - top if upper else v.height() - y - 1),
        )

    def focus(self, x, y):
        if self.viewer.translation_gizmo.drag is not None or self.viewer._moving is not None or self.dragging:
            return self.ortho
        if self.quad:
            for key in self.labels:
                if self.rect(key).contains(int(x), int(y)):
                    if self.active != key:
                        self.active = key
                        self.viewer.update()
                    break
        return self.ortho

    def scale(self):
        r = self.rect(self.pane)
        return 2 * self.spans[self.pane] / max(1, min(r.width(), r.height()))

    def shift(self, dx, dy):
        right, up = np.array(AXES[self.pane])
        self.centres[self.pane] += (dy * up - dx * right) * self.scale()
        self.viewer.update()

    def zoom(self, point, steps):
        r = self.rect(self.pane)
        old = self.scale()
        key = self.pane
        self.spans[key] = min(500.0, max(0.025, self.spans[key] * 0.8 ** max(-20, min(20, steps))))
        factor = 1 - old / self.scale()
        self.shift(
            (point.x() - r.x() - r.width() / 2) * factor, (point.y() - r.y() - r.height() / 2) * factor
        )

    def matrix(self, perspective):
        key = self.pane
        r = self.rect(key)
        if self.ortho:
            dx, dy = r.width() * self.scale() / 2, r.height() * self.scale() / 2
            camera = QMatrix4x4()
            camera.ortho(-dx, dx, -dy, dy, -DEPTH, DEPTH)
            if key == 7:
                camera.rotate(90, 1, 0, 0)
            elif key == 9:
                camera.rotate(-90, 0, 1, 0)
            camera.translate(*(-self.centres[key]))
        else:
            camera = perspective
            if self.quad:
                # Scale the whole first row, including rotated/translated views.
                for col in range(4):
                    camera[0, col] *= (
                        self.viewer.width() / max(self.viewer.height(), 1) * r.height() / r.width()
                    )
        if self.drawing is not None or not self.quad:
            return camera
        # Input, overlays and gizmos use widget pixels, GL uses pane pixels.
        w, h = max(1, self.viewer.width()), max(1, self.viewer.height())
        remap = QMatrix4x4()
        remap.translate((2 * r.x() + r.width()) / w - 1, 1 - (2 * r.y() + r.height()) / h, 0.0)
        remap.scale(r.width() / w, r.height() / h, 1.0)
        return remap * camera

    def grid(self):
        """Clear thin lines behind the scene. The spacing tracks world units."""
        x, y, w, h = map(int, GL.glGetIntegerv(GL.GL_VIEWPORT))
        ratio = h / max(1, self.rect(self.pane).height())
        pixel = self.scale() / ratio
        step = 2.0 ** math.ceil(math.log2(18 * ratio * pixel))
        origin = np.array(AXES[self.pane]) @ self.centres[self.pane]
        scoped = GL.glIsEnabled(GL.GL_SCISSOR_TEST)
        GL.glEnable(GL.GL_SCISSOR_TEST)
        GL.glScissor(x, y, w, h)
        GL.glClearColor(0.105, 0.122, 0.147, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        for axis, length in enumerate((w, h)):
            centre = origin[axis]
            first = math.ceil((centre - length * pixel / 2) / step)
            for i in range(first, first + 2 + int(length * pixel / step)):
                at = round(length / 2 + (i * step - centre) / pixel)
                if 0 <= at < length:
                    value = 0.93 if i == 0 else 0.52 if i % 4 == 0 else 0.29
                    GL.glClearColor(value, value, value, 1.0)
                    GL.glScissor(*((x, y + at, w, 1) if axis else (x + at, y, 1, h)))
                    GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glScissor(x, y, w, h)
        if not scoped:
            GL.glDisable(GL.GL_SCISSOR_TEST)

    def paint(self):
        v = self.viewer
        if not self.quad:
            v._paint_level()
            return
        GL.glClearColor(0.75, 0.75, 0.75, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        for key, label in self.labels.items():
            r = self.rect(key)
            label.move(r.x() + 5, r.y() + 4)
            self.draw_pane(key, v._paint_level)
