import unittest
from unittest.mock import patch
from OpenGL import error
from gui import gl_draw


class DrawDiagnosticsTests(unittest.TestCase):
    def test_pass_boundary_keeps_driver_error_reporting(self):
        with patch.object(gl_draw.GL, 'glGetError', return_value=gl_draw.GL.GL_INVALID_OPERATION):
            with self.assertRaises(error.GLError):
                gl_draw.check_errors()

    def test_clean_pass(self):
        with patch.object(gl_draw.GL, 'glGetError', return_value=gl_draw.GL.GL_NO_ERROR):
            gl_draw.check_errors()


if __name__ == '__main__':
    unittest.main()
