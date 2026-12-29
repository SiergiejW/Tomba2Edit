import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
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

    def test_shared_palette_uniform_is_set_once_per_pass(self):
        from formats.models.smst_viewer import SMSTViewer

        shader = Mock()
        viewer = SimpleNamespace(
            shared_palettes=True,
            shader_program=shader,
            hidden_groups=set(),
            highlighted_group=None,
            carries={},
            clut_map={},
            uv_offset_for=lambda *_: (0.0, 0.0),
            draw_ranges=[(n, 0, n * 12, 3, n % 2 == 0, 0) for n in range(100)],
        )
        with (
            patch.object(gl_draw.GL, 'glActiveTexture'),
            patch.object(gl_draw, 'check_errors'),
            patch.object(gl_draw, 'draw_elements') as draw,
        ):
            SMSTViewer._draw_pass(viewer, False)
            SMSTViewer._draw_pass(viewer, True)
        self.assertEqual(draw.call_count, 100)
        self.assertEqual(
            [c for c in shader.setUniformValue.call_args_list if c.args[0] == 'stpOpaque'],
            [call('stpOpaque', True), call('stpOpaque', False)],
        )


if __name__ == '__main__':
    unittest.main()
