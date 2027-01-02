"""Sets up the OpenGL context for each platform.

Windows and Linux keep Qt's default, a compatibility context, which runs the `#version 330 core`
shaders and the 1D textures used for palettes. On macOS that default is a 2.1 context, where the
shaders do not compile and the 3D views stay empty. There a 3.3 core profile is requested, and macOS
provides 4.1 core.

A core profile may only allow lines one pixel wide (macOS does), and asking for more raises an error
that would close the program. So every glLineWidth goes through set_line_width(), which uses the
widest line the driver takes.
"""

import sys

import OpenGL

# Otherwise PyOpenGL asks the driver for an error after every call, and each question waits until the
# driver has caught up. On a busy computer that made a frame take 100 ms. gl_draw.check_errors() still
# asks once per pass. This has to be set before OpenGL.GL is imported, so main.py imports this file first.
OpenGL.ERROR_CHECKING = False

from OpenGL import GL
from PyQt6.QtGui import QSurfaceFormat

# What the shaders are written for: `#version 330 core` in
# formats/level_geometry/mdat_viewer.py, formats/models/smst_viewer.py,
# formats/level_collision/scld_viewer.py and gui/level/level_viewer.py.
GL_VERSION = (3, 3)

# The only platform whose default context cannot compile these shaders - see the module docstring.
WANTS_CORE_PROFILE = sys.platform == "darwin"


def surface_format(alpha_buffer_size=None):
    """The format a 3D view is built with. It starts from the application's default, because a bare
    QSurfaceFormat() would reset the OpenGL version, and shaders would fail on macOS.

    `alpha_buffer_size` is for the SMST view, whose GIF export needs a transparent background.
    """
    fmt = QSurfaceFormat.defaultFormat()
    if WANTS_CORE_PROFILE:
        fmt.setVersion(*GL_VERSION)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    if alpha_buffer_size is not None:
        fmt.setAlphaBufferSize(alpha_buffer_size)
    return fmt


def install_default_format():
    """Make sure Qt builds the 3D views with a context they can use.

    Has to run before the QApplication is constructed: the viewers are
    made in the window's constructor, and every widget keeps whatever
    default was in place when it was created. A no-op on every platform
    but macOS."""
    if not WANTS_CORE_PROFILE:
        return
    fmt = surface_format()
    fmt.setDepthBufferSize(24)
    fmt.setStencilBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)


def set_line_width(width):
    """glLineWidth, limited to the widest line the driver supports.

    Called from paintGL, so it must not raise. If the driver rejects the width it reports, one pixel
    is used.
    """
    try:
        low, high = GL.glGetFloatv(GL.GL_ALIASED_LINE_WIDTH_RANGE)
    except Exception:
        low, high = 1.0, 1.0
    try:
        GL.glLineWidth(min(max(float(width), float(low)), float(high)))
        if WANTS_CORE_PROFILE and GL.glGetError() != GL.GL_NO_ERROR:
            raise ValueError("line width")
    except Exception:
        # Some drivers reject even the width they report. One pixel is tried then, and if that fails
        # too, the current width stays. An exception in paintGL would close the program.
        try:
            GL.glLineWidth(1.0)
            GL.glGetError()  # so that the next check does not find this one
        except Exception:
            pass
