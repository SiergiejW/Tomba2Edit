"""The coloured line around a selected object, shared by the level editor and the model viewers.

The object is masked into the stencil and drawn again in one colour, moved OUTLINE_WIDTH pixels each
way, outside that mask only.
"""

import math
from contextlib import contextmanager

from OpenGL import GL
from PyQt6.QtGui import QVector2D

OUTLINE_WIDTH = 2.0
OUTLINE_STEPS = 16


def offsets(width, height):
    """The shifts of the shape, in clip space, for a view of this size in pixels."""
    return [
        QVector2D(
            math.cos(step * 2 * math.pi / OUTLINE_STEPS) * distance * 2 / max(width, 1),
            math.sin(step * 2 * math.pi / OUTLINE_STEPS) * distance * 2 / max(height, 1),
        )
        for distance in (OUTLINE_WIDTH * 0.5, OUTLINE_WIDTH)
        for step in range(OUTLINE_STEPS)
    ]


@contextmanager
def stencil():
    """The GL state ring() needs. The previous state is restored afterwards."""
    states = (GL.GL_DEPTH_TEST, GL.GL_CULL_FACE, GL.GL_BLEND)
    before = [GL.glIsEnabled(state) for state in states]
    for state in states:
        GL.glDisable(state)
    GL.glClearStencil(0)
    GL.glStencilMask(0xFF)
    GL.glEnable(GL.GL_STENCIL_TEST)
    try:
        yield
    finally:
        GL.glDisable(GL.GL_STENCIL_TEST)
        for state, on in zip(states, before):
            if on:
                GL.glEnable(state)


def ring(draw):
    """One silhouette. `draw(instanced)` draws the shape in its colour: once, or once per offset."""
    GL.glClear(GL.GL_STENCIL_BUFFER_BIT)
    GL.glStencilFunc(GL.GL_ALWAYS, 1, 0xFF)
    GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_REPLACE)
    GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE)
    draw(False)
    GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
    GL.glStencilFunc(GL.GL_NOTEQUAL, 1, 0xFF)
    GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_KEEP)
    draw(True)
