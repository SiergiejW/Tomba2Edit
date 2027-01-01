"""The stage of the Characters previews: the silhouette of Tomba and the effects.

The flat cards of an effect turn with the camera, as in the game.
"""
import ctypes

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QMatrix4x4

from formats.models.smst_viewer import HALF, SMSTViewer, UNIT_SCALE, WEIGHTS
from gui.widgets.busy_ring import BusyRing
from gui.widgets.camera_controls import view_rotation


class Arena(SMSTViewer):
    shared_palettes = True  # a part that fades is drawn solid and see-through with one palette
    ghost = frozenset()
    cards = {}  # {group: the point each of its vertices turns about, nan for a solid shape}
    fades = {}  # {group: the colour the game draws it in while it appears or vanishes}
    without_texts = True  # too small for the camera's numbers and the list of its controls
    flat = False  # a picture of the screen is shown: no perspective and no floor
    _fading = None  # that of the group being drawn
    _faced = None  # what the cards were last turned for

    def __init__(self, parent):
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

    def _model_view_projection(self):
        if not self.flat:
            return super()._model_view_projection()
        camera, aspect = self.camera_controls, self.width() / max(self.height(), 1)
        away = np.linalg.norm((camera.camera_x, camera.camera_y, camera.camera_z))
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

