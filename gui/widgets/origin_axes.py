"""The world origin, drawn in the 3D views as three lines: X red, Y green, Z blue.

Models, skeletons and collision are all placed around this point, so it shows whether a model is
offset or the camera is. Each line runs both ways, with the negative half dimmed. The axes are the
program's right-handed ones, where a game-space (x, y, z) becomes (z, -y, x); see game_rest.

The viewers use different shaders, but all have position at 0 and colour at 1, so one buffer serves
them all. The caller binds its program and sets the uniforms before draw().
"""

import numpy as np
from OpenGL import GL
from PyQt6.QtOpenGL import QOpenGLBuffer, QOpenGLVertexArrayObject

from gui import gl_profile

# Length of the arms as a fraction of the scene's radius. A model about 1.5 across gets arms of
# about 0.3.
LENGTH = 0.2

# Length factor for the negative half of each axis. It is shorter, so that the direction of the axis
# is visible.
BEHIND = 0.35

AXES = ((1.0, 0.25, 0.25), (0.35, 1.0, 0.35), (0.35, 0.55, 1.0))  # X  # Y  # Z


class OriginAxes:
    """The origin marker's buffers, built once per GL context."""

    def __init__(self):
        self.vao = QOpenGLVertexArrayObject()
        self.positions = QOpenGLBuffer()
        self.colors = QOpenGLBuffer()
        self._built = False
        self._radius = None

    def _build(self, radius):
        """(Re)fill the buffers for a scene this big."""
        arm = max(radius, 1e-6) * LENGTH
        points, shades = [], []
        for axis in range(3):
            bright = AXES[axis]
            dim = tuple(c * BEHIND for c in bright)
            for far, shade in ((arm, bright), (-arm, dim)):
                start = [0.0, 0.0, 0.0]
                end = [0.0, 0.0, 0.0]
                end[axis] = far
                points.extend(start + end)
                shades.extend(list(shade) + list(shade))

        if not self.vao.isCreated():
            self.vao.create()
        self.vao.bind()
        for buffer, data in ((self.positions, points), (self.colors, shades)):
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            block = np.array(data, dtype=np.float32)
            buffer.allocate(block.tobytes(), block.nbytes)
        # Both attributes come off their own buffer, so each is bound
        # again while pointing at it.
        self.positions.bind()
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.colors.bind()
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.vao.release()
        self._built = True
        self._radius = radius

    def draw(self, radius, width=2.0):
        """Draw the marker, sized to a scene of this radius.

        The caller's shader is already bound; nothing here touches a
        uniform, since the three views do not agree on what they have."""
        if not self._built or self._radius != radius:
            self._build(radius)
        self.vao.bind()
        previous = GL.glGetFloatv(GL.GL_LINE_WIDTH)
        gl_profile.set_line_width(width)
        GL.glDrawArrays(GL.GL_LINES, 0, 12)
        gl_profile.set_line_width(previous)
        self.vao.release()
