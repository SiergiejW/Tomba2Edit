"""Typed bulk drawing calls, checking driver errors at the end of each pass.

PyOpenGL's general array conversion and per-call glGetError dominate scenes
with hundreds of tiny PSX draw ranges. These entry points accept only native
buffer offsets/IDs; resource upload and the rest of the app keep their checks.
"""

import ctypes
from OpenGL import GL, error, platform
from PyQt6.QtOpenGL import QOpenGLShaderProgram


class ShaderProgram(QOpenGLShaderProgram):
    """Resolve each uniform name once per link, using Qt's fast integer overload."""

    def __init__(self):
        super().__init__()
        self._locations = {}

    def link(self):
        self._locations.clear()
        return super().link()

    def setUniformValue(self, name, *values):
        if isinstance(name, str):
            location = self._locations.get(name)
            if location is None:
                location = self._locations[name] = self.uniformLocation(name)
            name = location
        super().setUniformValue(name, *values)


def _entry(name, types):
    try:
        return platform.PLATFORM.createBaseFunction(
            name,
            platform.PLATFORM.GL,
            resultType=None,
            argTypes=types,
            extension='GL_VERSION_GL_1_1',
            error_checker=None,
        )
    except (AttributeError, TypeError):
        return getattr(GL, name)


draw_elements = _entry('glDrawElements', (ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p))
bind_texture = _entry('glBindTexture', (ctypes.c_uint, ctypes.c_uint))
draw_arrays = _entry('glDrawArrays', (ctypes.c_uint, ctypes.c_int, ctypes.c_int))


def check_errors():
    code = GL.glGetError()
    if code != GL.GL_NO_ERROR:
        raise error.GLError(err=code, description='Mesh draw pass')
