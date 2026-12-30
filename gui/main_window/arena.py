"""The stage of the Characters previews: a floor grid, the shadow and the silhouette of Tomba.

The grid is a plane in the world, so it follows orbit and zoom.
"""
import ctypes

from OpenGL import GL
from PyQt6.QtCore import Qt

from formats.models.smst_viewer import SMSTViewer


class Arena(SMSTViewer):
    ghost = frozenset()
    floor_y = None
    grid_size = 1.
    shadow = None  # see Mist.draw()

    def __init__(self, parent):
        super().__init__(parent)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.stats_label.hide()
        self.controls_label.hide()
        self.setToolTip(self.controls_label.text())

    def backdrop(self):
        return dict(floor=self.floor_y, size=self.grid_size, shadow=self.shadow)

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

