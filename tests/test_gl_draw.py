import unittest
import numpy as np
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from OpenGL import error
from gui import gl_draw


class DrawDiagnosticsTests(unittest.TestCase):
    def test_palette_atlas_respects_index_order_and_falls_back_on_conflict(self):
        from formats.models.smst_viewer import _palette_layout

        ranges = [(0, 40, 0, 3, False, 0), (0, 80, 12, 3, False, 0)]
        indices = np.array([3, 4, 5, 0, 1, 2], dtype=np.uint32)
        offsets, bases = _palette_layout([40, 80], ranges, indices, 6, 32)
        self.assertEqual(offsets, {40: 0, 80: 16})
        np.testing.assert_array_equal(bases, [16, 16, 16, 0, 0, 0])
        self.assertIsNone(_palette_layout([40, 80], ranges, indices, 6, 16))
        indices[-1] = 4
        self.assertIsNone(_palette_layout([40, 80], ranges, indices, 6, 32))

    def test_batch_keeps_gaps_uv_offsets_and_blend_order(self):
        from formats.models.smst_viewer import SMSTViewer, ORDERED

        viewer = SimpleNamespace(
            shared_palettes=True, shader_program=Mock(), hidden_groups={2}, highlighted_group=None,
            carries={}, clut_map={40: 1, 80: 1}, uv_offsets={4: (1.0, 0.0)},
            _set_blend=Mock(),
            draw_ranges=[(n, 40 if n % 2 else 80, n * 12, 3, True, int(n >= 6)) for n in range(8)],
        )
        viewer.uv_offset_for = lambda group, clut: viewer.uv_offsets.get(group, (0.0, 0.0))
        with (
            patch.object(gl_draw.GL, 'glActiveTexture'),
            patch.object(gl_draw, 'bind_texture') as bind,
            patch.object(gl_draw, 'check_errors'),
            patch.object(gl_draw, 'draw_elements') as draw,
        ):
            SMSTViewer._draw_pass(viewer, True, ORDERED)
        self.assertEqual(bind.call_count, 1)
        self.assertEqual(viewer._set_blend.call_args_list, [call(0), call(1)])
        self.assertEqual(
            [(c.args[3].value or 0, c.args[1]) for c in draw.call_args_list],
            [(0, 6), (36, 3), (48, 3), (60, 3), (72, 6)],
        )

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
            uv_offsets={},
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
