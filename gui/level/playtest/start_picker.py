"""Choosing the start of a test run with a click in the level, and the Tomba shown standing there."""

from PyQt6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QWidget

from game.events.event_preview import tomba_frames, tomba_pieces
from gui.i18n import tr as _tr
from gui.level.drawing.view_constants import UNIT_SCALE
from gui.level.events.viewport_preview import add_stand_in, rebuild_geometry, yaw_toward
from gui.level.scene.axes import view_point
from gui.level.scene.instance import Instance
from gui.widgets.camera_controls import navigating

IDLE = 2  # Tomba's animation
STANDING = 140  # his position is this far above his feet
SEEN_MS = 700  # how long he is in sight before the window comes back

_PRESSES = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
_INPUT = _PRESSES + (
    QEvent.Type.MouseButtonRelease,
    QEvent.Type.Wheel,
    QEvent.Type.KeyPress,
    QEvent.Type.ContextMenu,
)


class Figure(QObject):
    """Tomba standing in the level view. Not part of the level: remove() takes him out again."""

    def __init__(self, viewer):
        super().__init__()
        self.viewer = viewer
        self.scene = viewer.scene
        self.instance = self.frames = None
        self.tick = 0
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._step)

    def show(self, position, room=None):
        """At `position` (game axes, as the game stores it), turned to the camera."""
        if self.frames is None:
            try:
                self.frames = tomba_frames(self.scene, IDLE)
            except (ValueError, OSError):
                self.frames = {}  # a build whose animations are not known: only the coordinates
        if not self.frames:
            return
        self.position = position[0], position[1] + STANDING, position[2]
        eye = [v * UNIT_SCALE for v in self.viewer.camera_controls._eye()]
        self.yaw = yaw_toward(self.position, (eye[2], 0, eye[0]))
        if self.instance is None:
            x, y, z = view_point(self.position)
            blank = Instance(0, 'object', '', x=x, y=y, z=z, scene=room)
            self.instance = add_stand_in(self.scene, self.frames, blank, _tr('Tomba'))
            self._pose()
            rebuild_geometry(self.viewer)
            self.timer.start()
        self._draw()

    def remove(self):
        self.timer.stop()
        instance, self.instance = self.instance, None
        if instance is not None and instance in self.scene.instances:
            self.scene.instances.remove(instance)
            rebuild_geometry(self.viewer)

    def _step(self):
        self.tick += 1
        if self.tick >= len(self.frames['frames']):
            self.tick = self.frames['loop'] or 0
        self._draw()

    def _pose(self):
        self.instance.assembly.pieces_now = tomba_pieces(
            self.frames, self.tick, self.position, self.yaw, -self.frames['feet']
        )

    def _draw(self):
        self._pose()
        self.viewer.refresh_moving([self.instance.index])


class StartPicker(QObject):
    """Waits for a click on the level. The camera works meanwhile, the rest of the window does not."""

    def __init__(self, viewer, place):
        """`place(point)`: takes a clicked point in game axes, raises ValueError where there is no floor."""
        super().__init__()
        self.viewer, self.place = viewer, place
        self.loop = QEventLoop(self)
        self.pressed = False
        self.done = QTimer(self)
        self.done.setSingleShot(True)
        self.done.setInterval(SEEN_MS)
        self.done.timeout.connect(self.loop.quit)

    def run(self):
        app, cursor = QApplication.instance(), self.viewer.cursor()
        self.viewer.show_status(_tr('Click where Tomba should start. Esc goes back to the options.'))
        self.viewer.setCursor(Qt.CursorShape.CrossCursor)
        self.viewer.setFocus()
        app.installEventFilter(self)
        try:
            self.loop.exec()
        finally:
            app.removeEventFilter(self)
            self.done.stop()
            self.viewer.setCursor(cursor)
            self.viewer.status.settle()

    def eventFilter(self, target, event):
        kind = event.type()
        if kind == QEvent.Type.Shortcut:
            return True
        if not isinstance(target, QWidget):
            return False
        if kind == QEvent.Type.Close:
            event.ignore()
            self.loop.quit()
            return True
        if kind not in _INPUT:
            return False
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.loop.quit()
            return True
        gizmo = target is self.viewer.translation_gizmo
        if target is not self.viewer and not gizmo:
            return True
        if kind == QEvent.Type.KeyPress:
            return event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)  # Enter goes through a warp
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            was, self.pressed = self.pressed, False
            return was
        if kind in _PRESSES and event.button() == Qt.MouseButton.LeftButton and not navigating(event):
            self.pressed = True
            self._click(target.mapTo(self.viewer, event.position()) if gizmo else event.position())
            return True
        if kind in _PRESSES and event.button() == Qt.MouseButton.RightButton and not gizmo:
            # Straight to the camera: the view would open an object's menu.
            if self.viewer.views.focus(event.position().x(), event.position().y()):
                self.viewer.views.pan = event.position()
            else:
                self.viewer.camera_controls.mousePressEvent(event)
            return True
        return False

    def _click(self, at):
        point = self.viewer.surface_point(at.x(), at.y())
        try:
            if point is None:
                raise ValueError(_tr('There is no level geometry here.'))
            self.place((round(float(point[2])), round(float(-point[1])), round(float(point[0]))))
        except ValueError as error:
            self.viewer.show_status(str(error))
            return
        self.viewer.status.settle()
        self.done.start()
