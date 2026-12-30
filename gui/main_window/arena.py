"""The stage of the Characters previews: the shadow, the silhouette of Tomba and the effects.

The flat cards of an effect turn with the camera, as in the game.
"""
import ctypes

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import Qt

from formats.models.smst_viewer import SMSTViewer, UNIT_SCALE
from gui.widgets.camera_controls import view_rotation


class Arena(SMSTViewer):
    ghost = frozenset()
    shadow = None  # see Mist.draw()
    cards = {}  # {group: the point each of its vertices turns about, nan for a solid shape}
    _faced = None  # what the cards were last turned for

    def __init__(self, parent):
        super().__init__(parent)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.stats_label.hide()
        self.controls_label.hide()
        self.setToolTip(self.controls_label.text())

    def backdrop(self):
        return dict(super().backdrop(), shadow=self.shadow)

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
        self.hidden_groups = mask | self.ghost
        try:
            super()._draw_pass(transparent, blend)
        finally:
            self.hidden_groups = mask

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

