"""How a model or animation viewer draws: textures, vertex colours and wireframe, with the Num keys of the
level view that make sense for one model, and a View menu for both."""

from OpenGL import GL
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QVector3D
from PyQt6.QtWidgets import QMenu, QStyle, QToolButton

from gui.i18n import tr as _tr
from gui.widgets.open_menu import stay_open

# Num key: (textures, vertex colours, wireframe). 0, 3 and 4 are four views at once in the level view.
LOOKS = {
    0: (True, False, False),
    1: (True, True, True),
    2: (False, True, False),
    3: (False, False, True),
    5: (True, True, False),
    6: (True, True, False),  # without the texts over the view
}
CLEAN = 6
SIDES = {7: (0, 89), 8: (0, 0), 9: (90, 0)}  # Num key: heading and pitch of the camera
LINES = 0.8, 0.8, 0.84  # of the wireframe alone


class ModelLooks:
    def __init__(self, viewer):
        self.viewer = viewer
        self.textures = viewer.texture_mode_action
        self.colours = viewer.colours_action
        self.wireframe = viewer.wireframe_action
        self.texts = QAction(_tr("Texts over the view"), viewer, checkable=True, checked=True)
        self.texts.toggled.connect(self._show_texts)
        for action in (self.colours, self.wireframe):
            action.toggled.connect(lambda _on: viewer.update())
        names = {
            0: _tr("Textures only"),
            1: _tr("Textures and wireframe"),
            2: _tr("Vertex colours"),
            3: _tr("Wireframe"),
            5: _tr("Textures and vertex colours"),
            6: _tr("Clean"),
            7: _tr("Top"),
            8: _tr("Front"),
            9: _tr("Side"),
        }
        menu = QMenu(viewer)
        for action in (self.textures, self.colours, self.wireframe, self.texts):
            shown = menu.addAction(action.text())  # the action itself has an icon, which hides the tick
            shown.setCheckable(True)
            shown.setChecked(action.isChecked())
            shown.toggled.connect(action.setChecked)
            action.toggled.connect(shown.setChecked)
        menu.addSeparator()
        for key, name in names.items():
            if key == min(SIDES):
                menu.addSeparator()
            menu.addAction(f"Num {key}   {name}").triggered.connect(lambda _=False, k=key: self.choose(k))
        stay_open(menu)
        self.button = QToolButton(viewer)
        self.button.setText(_tr("Look"))
        self.button.setToolTip(_tr("What the view draws. The keys work after a click in the view."))
        self.button.setIcon(viewer.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogInfoView))
        self.button.setToolButtonStyle(viewer.toolbar.toolButtonStyle())
        viewer.toolbar.toolButtonStyleChanged.connect(self.button.setToolButtonStyle)
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button.setMenu(menu)

    def key(self, event):
        """Whether a key press was one of the Num keys."""
        number = event.key() - Qt.Key.Key_0
        if event.modifiers() != Qt.KeyboardModifier.KeypadModifier or number not in LOOKS | SIDES:
            return False
        self.choose(number)
        event.accept()
        return True

    def choose(self, number):
        if number in SIDES:
            heading, pitch = SIDES[number]
            self.viewer.frame_model(heading, pitch)
            return
        if number != CLEAN:
            for action, on in zip((self.textures, self.colours, self.wireframe), LOOKS[number]):
                action.setChecked(on)
        else:
            self.choose(5)
        self.texts.setChecked(number != CLEAN)

    def _show_texts(self, on):
        for label in (self.viewer.stats_label, self.viewer.controls_label):
            label.setVisible(on and not getattr(self.viewer, 'without_texts', False))

    @property
    def lines_only(self):
        return self.wireframe.isChecked() and not self.textures.isChecked() and not self.colours.isChecked()

    def draw_lines(self):
        """The edges of everything drawn: black over the faces, or light ones alone."""
        viewer, program = self.viewer, self.viewer.shader_program
        program.setUniformValue("useTextures", False)
        program.setUniformValue("useFlat", True)
        program.setUniformValue("flatColor", QVector3D(*(LINES if self.lines_only else (0.0, 0.0, 0.0))))
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
        GL.glEnable(GL.GL_POLYGON_OFFSET_LINE)
        GL.glPolygonOffset(-1.0, -1.0)
        try:
            viewer._draw_pass(transparent=False)
            viewer._draw_pass(transparent=True)
        finally:
            GL.glPolygonOffset(0.0, 0.0)
            GL.glDisable(GL.GL_POLYGON_OFFSET_LINE)
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
            program.setUniformValue("useFlat", False)
