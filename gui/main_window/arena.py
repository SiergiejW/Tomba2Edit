"""The stage of the Characters previews: the silhouette of Tomba and the effects.

The flat cards of an effect turn with the camera, as in the game.
"""
import ctypes

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QMatrix4x4

from formats.models.smst_viewer import HALF, MODEL_HEADING, MODEL_PITCH, PART_OUTLINE, SMSTViewer, UNIT_SCALE, WEIGHTS
from game.characters import screens
from gui.widgets.busy_ring import BusyRing
from gui.widgets.camera_controls import view_rotation


class Arena(SMSTViewer):
    shared_palettes = True  # a part that fades is drawn solid and see-through with one palette
    ghost = frozenset()
    cards = {}  # {group: the point each of its vertices turns about, nan for a solid shape}
    fades = {}  # {group: the colour the game draws it in while it appears or vanishes}
    without_texts = True  # too small for the camera's numbers and the list of its controls
    marked = None  # [(left, top, right, bottom)] of the line around a part of a flat picture, in its pixels
    _fading = None  # that of the group being drawn
    _faced = None  # what the cards were last turned for

    def __init__(self, parent):
        self._flat = False
        super().__init__(parent)
        self.busy_ring = BusyRing(self)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._place_labels()

    def _place_labels(self):
        self.stats_label.hide()
        self.controls_label.hide()
        if hasattr(self, 'busy_ring'):
            self.busy_ring.place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_labels()

    @property
    def flat(self):
        """Whether a picture of the screen is shown: no perspective, no floor, and the camera does not turn."""
        return self._flat

    @flat.setter
    def flat(self, on):
        self._flat = on
        self.camera_controls.turns = not on
        for action in (self.orbit_action, self.orbit_view_action, self.camera_action):
            action.setVisible(not on)

    def frame_model(self, heading=MODEL_HEADING, pitch=MODEL_PITCH):
        if not self.flat:
            super().frame_model(heading, pitch)
            return
        camera = self.camera_controls
        camera.stop_glide()
        shape = screens.WIDTH / screens.HEIGHT / max(self.width() / max(self.height(), 1), .1)
        radius = screens.HEIGHT / 2 * screens.UNIT / UNIT_SCALE * max(1, shape)
        camera.frame((0, 0, 0), radius, 0., 0., margin=2.1)
        self.update()

    def frame_selection(self):
        if self.flat:
            self.frame_model()
        else:
            super().frame_selection()

    def sight_distance(self, eye, forward):
        return abs(eye[2]) if self.flat else super().sight_distance(eye, forward)

    def refresh_positions(self):
        # The ticks of a flat picture differ only in the parts that are shown.
        if not self.flat or self._arrays is None:
            super().refresh_positions()

    def mark(self, line):
        self.marked = line
        self._build_outline()

    def _build_outline(self):
        super()._build_outline()
        if self.outline_runs or self.marked is None or not len(self.marked):
            return
        left, top, right, bottom = np.asarray(self.marked, np.float32).T
        x = lambda at: (at - screens.WIDTH / 2) * screens.UNIT / UNIT_SCALE
        y = lambda at: (screens.HEIGHT / 2 - at) * screens.UNIT / UNIT_SCALE
        a, b, c, d = ((x(h), y(v), 0 * h) for h, v in ((left, top), (right, top), (left, bottom), (right, bottom)))
        points = np.array((a, b, c, b, d, c), np.float32).transpose(2, 0, 1).reshape(-1)
        count = len(points) // 3
        self._outline_arrays = points, np.tile(np.array(PART_OUTLINE, np.float32), count)
        self.outline_runs = (GL.GL_TRIANGLES, 0, count, 1.0),

    def _model_view_projection(self):
        if not self.flat:
            return super()._model_view_projection()
        camera, aspect = self.camera_controls, self.width() / max(self.height(), 1)
        away = max(abs(camera.camera_z), .01)
        high = away * np.tan(np.radians(22.5))  # as large as with the perspective
        matrix = QMatrix4x4()
        matrix.ortho(-high * aspect, high * aspect, -high, high, .01, away * 2 + 1)
        matrix.rotate(camera.camera_angle_v, 1., 0., 0.)
        matrix.rotate(camera.camera_angle_h, 0., 1., 0.)
        matrix.translate(camera.camera_x, camera.camera_y, camera.camera_z)
        return matrix

    def draw_backdrop(self):
        if not self.flat:
            super().draw_backdrop()

    def _positions(self):
        self._faced = None
        return super()._positions()

    def _face_camera(self):
        """Turn the visible cards to the camera."""
        if self.flat:
            return
        shown = [g for g in self.groups if g.index in self.cards and g.index not in self.hidden_groups]
        camera = self.camera_controls
        angles = camera.camera_angle_h, camera.camera_angle_v
        state = *angles, tuple(g.index for g in shown)
        if not shown or self._arrays is None or state == self._faced:
            return
        turn = view_rotation(*angles)
        positions = self._arrays[0].reshape(-1, 3)
        vertices = np.asarray(self.model_data['vertices'])
        for group in shown:
            centres = self.cards[group.index]
            card = ~np.isnan(centres[:, 0])
            rows = np.arange(group.first_vertex, group.first_vertex + group.vertex_count)[card]
            centres = centres[card]
            positions[rows] = (centres + (vertices[rows] - centres) @ turn) / UNIT_SCALE
        self._faced = state
        self._positions_dirty = True

    def _sync_gl(self):
        self._face_camera()
        super()._sync_gl()

    def _draw_pass(self, transparent, blend=None):
        mask = self.hidden_groups
        self.hidden_groups = mask | self.ghost | self.fades.keys()
        try:
            super()._draw_pass(transparent, blend)
            if transparent:
                self._draw_fading(mask, blend)
        finally:
            self.hidden_groups, self._fading = mask, None

    def _draw_fading(self, mask, blend):
        colours = {colour for group, colour in self.fades.items() if group not in mask}
        everything = {group.index for group in self.groups}
        for colour in colours:
            self.hidden_groups = everything - {group for group, own in self.fades.items() if own == colour} | mask
            self._fading = colour
            if blend is None:  # the texels that are never see-through
                if not self.texture_mode_enabled:
                    continue  # without a texture they are all see-through
                GL.glBlendColor(*colour, 1.)
                GL.glBlendFuncSeparate(GL.GL_CONSTANT_COLOR, GL.GL_ZERO, GL.GL_ONE, GL.GL_ZERO)
            super()._draw_pass(True, blend)
            GL.glBlendEquation(GL.GL_FUNC_ADD)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

    def _set_blend(self, mode):
        super()._set_blend(mode)
        if self._fading:
            behind = GL.GL_ONE_MINUS_SRC_ALPHA if mode == HALF else GL.GL_ONE
            GL.glBlendColor(*(c * WEIGHTS[mode] for c in self._fading), 1.)
            GL.glBlendFuncSeparate(GL.GL_CONSTANT_COLOR, behind, GL.GL_ZERO, GL.GL_ONE)

    def _draw_between_passes(self):
        if not self.ghost:
            return
        program = self.shader_program
        program.setUniformValue('useTextures', False)
        program.setUniformValue('alpha', .34)
        GL.glDepthFunc(GL.GL_LEQUAL)
        # Fill the depth buffer first. Otherwise layers of hair and clothing
        # accumulate and make the translucent silhouette nearly opaque.
        for color in (False, True):
            GL.glColorMask(color, color, color, color)
            for group, _, offset, count, *_ in self.draw_ranges:
                if group in self.ghost and group not in self.hidden_groups:
                    GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(offset))
        GL.glDepthFunc(GL.GL_LESS)
        program.setUniformValue('useTextures', self.texture_mode_enabled and bool(self.vram_raw_bytes))
        program.setUniformValue('alpha', 1.)

