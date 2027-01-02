"""Pixel checks against native GTE colour cueing, using an offscreen GL context."""

import ctypes
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QSize
from PyQt6.QtGui import QMatrix4x4, QOpenGLContext, QOffscreenSurface, QSurfaceFormat
from PyQt6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
from PyQt6.QtWidgets import QApplication

from game.visuals import depth_cue
from gui.level.level_viewer import LevelViewer
from psx.cpu import GTE

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


@unittest.skipUnless((ROOT / 'BIN/A04.BIN').exists(), 'Local retail required')
class DepthCueGLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setDepthBufferSize(24)
        cls.app = QApplication.instance() or QApplication([])
        cls.surface = QOffscreenSurface()
        cls.surface.setFormat(fmt)
        cls.surface.create()
        cls.context = QOpenGLContext()
        cls.context.setFormat(fmt)
        if not cls.context.create() or not cls.context.makeCurrent(cls.surface):
            raise unittest.SkipTest('OpenGL 3.3 context unavailable')
        fb = QOpenGLFramebufferObjectFormat()
        fb.setAttachment(QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
        cls.fbo = QOpenGLFramebufferObject(QSize(64, 64), fb)
        cls.viewer = LevelViewer()
        cls.viewer.resize(64, 64)
        cls.viewer.initializeGL()
        if not cls.viewer.shader_program.isLinked():
            raise AssertionError(cls.viewer.shader_program.log())
        if not cls.viewer.sprite_program.isLinked():
            raise AssertionError(cls.viewer.sprite_program.log())
        cls.vao = GL.glGenVertexArrays(1)
        cls.vbo = GL.glGenBuffers(1)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'viewer'):
            cls.context.makeCurrent(cls.surface)
            GL.glDeleteBuffers(1, [cls.vbo])
            GL.glDeleteVertexArrays(1, [cls.vao])
            cls.viewer.close()

    def render(
        self, depth, area=4, stopped=False, on=True, flags=0, view=None, texel=None, scale=1.0, opacity=1.0
    ):
        v = self.viewer
        v.weather_opacity = opacity
        v.haze_scale = scale
        name = 'A0K' if area == 20 else f'A{area:02X}'
        v.scene = SimpleNamespace(
            build_name='us-retail',
            area_index=area,
            chunk_index=area + 4,
            native_chunk=area + 4,
            progress='stopped' if stopped else 'fresh',
            overlay_data=(ROOT / f'BIN/{name}.BIN').read_bytes(),
        )
        v.view = view
        v.show_weather = on
        v.camera_controls.camera_x = v.camera_controls.camera_y = 0.0
        v.camera_controls.camera_z = -depth
        self.fbo.bind()
        GL.glViewport(0, 0, 64, 64)
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)
        GL.glEnable(GL.GL_DEPTH_TEST)
        program = v.shader_program
        self.assertTrue(program.bind())
        matrix = QMatrix4x4()
        matrix.perspective(45.0, 1.0, 0.01, 100.0)
        matrix.translate(0.0, 0.0, -depth)
        program.setUniformValue('modelViewProjection', matrix)
        program.setUniformValue('useTextures', texel is not None)
        program.setUniformValue('indexTexture', 0)
        program.setUniformValue('clutTexture', 1)
        if texel is not None:
            textures = GL.glGenTextures(2)
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, textures[0])
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexImage2D(
                GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, 1, 1, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, bytes(4)
            )
            GL.glActiveTexture(GL.GL_TEXTURE1)
            GL.glBindTexture(GL.GL_TEXTURE_1D, textures[1])
            GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexImage1D(
                GL.GL_TEXTURE_1D, 0, GL.GL_RGBA8, 16, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, bytes(texel) * 16
            )
            GL.glActiveTexture(GL.GL_TEXTURE0)
        program.setUniformValue('useFlat', False)
        program.setUniformValue('alpha', 1.0)
        program.setUniformValue('hiddenCount', 0)
        program.setUniformValue('keepCount', 0)
        v._set_depth_cue(program)
        # All three vertices have the same camera depth. Native triangle
        # average-depth cueing and the editor's vertex cueing must agree.
        extent = depth * 0.1  # fixed screen coverage at every tested distance
        points = np.array([[-extent, -extent, 0.0], [extent, -extent, 0.0], [0.0, extent, 0.0]], np.float32)
        GL.glBindVertexArray(self.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, points.nbytes, points, GL.GL_STATIC_DRAW)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, False, 0, ctypes.c_void_p(0))
        GL.glDisableVertexAttribArray(1)
        GL.glVertexAttrib3f(1, 32 / 144.0, 64 / 144.0, 96 / 144.0)
        if texel is not None:
            GL.glVertexAttrib3f(1, 8 / 9.0, 8 / 9.0, 8 / 9.0)
        GL.glDisableVertexAttribArray(3)
        GL.glVertexAttrib1f(3, flags)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        pixel = np.frombuffer(GL.glReadPixels(32, 32, 1, 1, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE), np.uint8)
        GL.glBindVertexArray(0)
        if texel is not None:
            GL.glDeleteTextures(textures)
        program.release()
        self.assertEqual(GL.glGetError(), GL.GL_NO_ERROR)
        return pixel[:3].astype(int)

    def test_overlay_depth_never_waits_for_a_moving_camera(self):
        v = self.viewer
        self.fbo.bind()
        GL.glDepthMask(GL.GL_TRUE)
        original = v._overlay_gl
        self.addCleanup(setattr, v, '_overlay_gl', original)
        self.addCleanup(v.resize, 64, 64)
        self.addCleanup(GL.glClearDepth, 1.0)

        def sample(value, x, size=64):
            v.resize(size, size)
            GL.glViewport(0, 0, size, size)
            GL.glClearDepth(value)
            GL.glClear(GL.GL_DEPTH_BUFFER_BIT)
            v._label_mvp = np.eye(4)
            v._label_mvp[0, 3] = x
            image = v._read_warp_depth()
            self.assertEqual(image.shape, (size, size))
            self.assertEqual(GL.glGetIntegerv(GL.GL_PIXEL_PACK_BUFFER_BINDING), 0)
            self.assertEqual(GL.glGetIntegerv(GL.GL_DRAW_FRAMEBUFFER_BINDING), self.fbo.handle())
            self.assertEqual(GL.glGetIntegerv(GL.GL_READ_FRAMEBUFFER_BINDING), self.fbo.handle())
            return image

        for gl in (original, GL):
            v._overlay_gl = gl
            v._warp_depth_key = None
            np.testing.assert_allclose(sample(.25, 0), .25, atol=1e-6)
            with patch('gui.level.drawing.view_labels.DEPTH_INTERVAL', 60):
                np.testing.assert_allclose(sample(.4, .5), .25, atol=1e-6)
                self.assertIsNone(v._depth_fence)
                self.assertTrue(v._depth_timer.isActive())
            v._warp_depth_time = 0
            np.testing.assert_allclose(sample(.5, 1), .25, atol=1e-6)
            with patch.object(GL, 'glClientWaitSync', return_value=GL.GL_TIMEOUT_EXPIRED) as poll:
                np.testing.assert_allclose(sample(.75, 2), .25, atol=1e-6)
                self.assertEqual(poll.call_args.args[-1], 0)
            GL.glFinish()
            v._warp_depth_time = 0
            np.testing.assert_allclose(sample(.75, 2), .5, atol=1e-6)
            GL.glFinish()
            np.testing.assert_allclose(sample(.75, 2), .75, atol=1e-6)
            self.assertIsNone(v._depth_fence)
            self.assertFalse(v._depth_timer.isActive())
            v._warp_depth_time = 0
            sample(.5, 3)
            np.testing.assert_allclose(sample(.3, 4, 32), .3, atol=1e-6)
            v._warp_depth_time = 0
            sample(.6, 5, 32)
            v._warp_depth_key = None  # scene change with a transfer in flight
            np.testing.assert_allclose(sample(.8, 6, 32), .8, atol=1e-6)

    def test_gpu_badge_fades_as_one_and_reuses_its_tile(self):
        from gui.level.drawing.label_pass import LabelPass
        from gui.level.drawing.map_symbols import Symbol

        view = self.viewer
        self.fbo.bind()
        GL.glViewport(0, 0, 64, 64)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glClearColor(0, 0, 0, 1)
        self.addCleanup(GL.glClearDepth, 1.0)
        self.addCleanup(setattr, view, '_label_mvp', view._label_mvp)
        view._label_mvp = None
        labels = LabelPass()
        icon = Symbol(view)
        icon.place('timed', 24, 24, 16, 16, .95, 12, None)

        def draw(covered):
            GL.glClearDepth(1)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            GL.glEnable(GL.GL_SCISSOR_TEST)
            try:
                GL.glScissor(24, 24, covered, 16)
                GL.glClearDepth(.9)
                GL.glClear(GL.GL_DEPTH_BUFFER_BIT)
            finally:
                GL.glDisable(GL.GL_SCISSOR_TEST)
            self.assertTrue(labels.draw(view, [icon], [], .22))
            pixels = GL.glReadPixels(24, 24, 16, 16, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
            return np.frombuffer(pixels, np.uint8).reshape(16, 16, 4)[:, :, :3]

        full = draw(6)  # Just the first column of samples is occluded.
        self.assertGreater(full.max(), 200)
        np.testing.assert_allclose(draw(10), full * icon.fade, atol=1)
        self.assertEqual(len(labels.tiles), 1)

    def test_gpu_label_overlap_and_current_frame_depth(self):
        from gui.level.drawing.label_pass import LabelPass

        view = self.viewer
        self.fbo.bind()
        GL.glViewport(0, 0, 64, 64)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glClearColor(0, 0, 0, 1)
        self.addCleanup(GL.glClearDepth, 1.0)
        self.addCleanup(setattr, view, '_label_mvp', view._label_mvp)
        view._label_mvp = np.array([
            [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, -0.02], [0, 0, -1, 0],
        ])
        labels = LabelPass()
        names = [(19, 32, 3, 1, 'AAA', (1, 0, 0)), (44, 32, 4, 1, 'BBB', (0, 1, 0))]

        def draw():
            with patch.object(GL, 'glReadPixels', side_effect=AssertionError("GPU readback")):
                self.assertTrue(labels.draw(view, [], names, 0.22))
            pixels = GL.glReadPixels(0, 0, 64, 64, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
            return np.frombuffer(pixels, np.uint8).reshape(-1, 4).max(axis=0)

        GL.glClearDepth(1)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        red, green, *_ = draw()
        self.assertGreater(red, 100)
        self.assertEqual(green, 0)
        # Cover the front label only. Its neighbour must appear right away.
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glEnable(GL.GL_SCISSOR_TEST)
        try:
            GL.glScissor(0, 0, 32, 64)
            GL.glClearDepth(.99)
            GL.glClear(GL.GL_DEPTH_BUFFER_BIT)
        finally:
            GL.glDisable(GL.GL_SCISSOR_TEST)
        red, green, *_ = draw()
        self.assertEqual(red, 0)
        self.assertGreater(green, 100)

    def test_texture_haze_with_constant_neutral_vertex_colour(self):
        def sample(depth, area=4, alpha=255, flags=depth_cue.PALETTE, on=True):
            return self.render(depth, area, flags=flags, texel=(8, 80, 240, alpha), on=on)

        raw = np.array([1, 10, 30])
        for area, target, mid in ((4, [18, 17, 23], 14), (5, [25, 25, 25], 12)):
            for z, t in ((0.5, 0), (2.56, mid), (4.608, 31)):
                expected = (raw * (32 - t) + np.array(target) * t) // 32
                np.testing.assert_allclose(sample(z, area), expected * 8 * 8 / 9, atol=1)
        for actual in (
            sample(5, on=False),
            sample(5, flags=0),
            sample(5, 5, 254),
            sample(5, flags=depth_cue.PALETTE | depth_cue.INTERIOR),
        ):
            np.testing.assert_allclose(actual, raw * 8 * 8 / 9, atol=1)
        np.testing.assert_array_equal(sample(5, 4, 254), [0, 0, 0])
        np.testing.assert_array_equal(sample(5, 4, 0), [0, 0, 0])

    def test_special_drawers(self):
        np.testing.assert_allclose(self.render(17.0, 1), [142, 0, 0], atol=1)
        self.assertGreater(self.render(12.0, 3).mean(), 50)
        self.assertLess(self.render(12.0, 3, flags=0x200).max(), 2)
        self.assertLess(self.render(1.0, 3, flags=0x200).mean(), self.render(1.0, 3, flags=0x201).mean())
        self.assertGreater(self.render(0.2, 20).mean(), 50)
        self.assertLess(self.render(4.0, 20).max(), 2)

    def test_preview_opacity_blends_complete_weather_result(self):
        for area, kwargs in [
            (4, dict(flags=depth_cue.PALETTE, texel=(8, 80, 240, 255))),
            (1, {}),
        ]:
            clear = self.render(5.0, area, on=False, **kwargs)
            full = self.render(5.0, area, **kwargs)
            preview = self.render(5.0, area, opacity=0.70, **kwargs)
            np.testing.assert_allclose(preview, 0.30 * clear + 0.70 * full, atol=1)

    def test_stopped_preview_is_black_far_away_and_thinned_nearby(self):
        for area in (1, 5, 6, 7, 8):
            clear = self.render(1.0, area, stopped=True, on=False)
            for z in (0.2, 1.0, 1.8, 2.5, 5.0):
                full = self.render(z, area, stopped=True) / clear  # what the game shows
                expected = 1 - (1 - full) * (0.70 + 0.30 * (1 - full))
                got = self.render(z, area, stopped=True, opacity=0.70) / clear
                np.testing.assert_allclose(got, expected, atol=0.03)
            self.assertEqual(self.render(5.0, area, stopped=True, opacity=0.70).max(), 0)

    def test_preview_range_scales_geometry_and_palette_together(self):
        self.assertEqual(depth_cue.PREVIEW_SCALE, 9.0)
        for area, z, kwargs in [
            (1, 5.0, {}),
            (3, 9.0, dict(flags=512)),
            (20, 1.0, {}),
            (6, 1.0, dict(stopped=True)),
            (4, 2.0, {}),
            (4, 2.0, dict(flags=depth_cue.PALETTE, texel=(8, 80, 240, 255))),
            (5, 2.0, dict(flags=depth_cue.PALETTE, texel=(8, 80, 240, 255))),
        ]:
            with self.subTest(area=area):
                np.testing.assert_allclose(
                    self.render(z, area, **kwargs),
                    self.render(9 * z, area, scale=depth_cue.PREVIEW_SCALE, **kwargs),
                    atol=1,
                )

    def test_ranch_backdrop_and_stopped_sky(self):
        from game.visuals import sky_gradient

        self.render(1.0)
        v = self.viewer
        v.scene.exe_path = ROOT / 'MAIN.EXE'
        v._area_clear, v._sky_anchors = sky_gradient.backdrop_data(v.scene)
        self.assertEqual(v._area_clear, (144, 136, 184))
        self.assertTrue(sky_gradient.ranch_gradient((4.142, 8.7, 19.968), v._sky_anchors))
        v.set_background(sky_gradient.image('A04.BIN'))
        try:
            for area, progress, expected in [
                (4, 'fresh', (144, 136, 184)),
                (4, 'stopped', (144, 136, 184)),  # the ranch keeps its clear colour
                (5, 'stopped', (0, 0, 0)),
            ]:
                v.scene.area_index = area
                v.scene.progress = progress
                v.draw_backdrop()
                pixel = GL.glReadPixels(32, 32, 1, 1, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
                self.assertEqual(tuple(pixel[:3]), expected)
        finally:
            v.set_background(None)
            v._area_clear, v._sky_anchors = None, ()

    def test_white_haze_matches_gte_and_gets_brighter_with_camera_distance(self):
        samples = []
        for depth in (0.2, 0.512, 2.56, 4.608):
            actual = self.render(depth)
            gte = GTE()
            gte.c[21:24] = [0x800] * 3
            gte.d[6] = 32 | 64 << 8 | 96 << 16
            gte.d[8] = int(max(0, min(4096, depth * 1000 - 512)))
            gte.command(0x780010)  # DPCS, sf=12
            rgb = gte.d[22]
            expected = np.minimum(255, np.array([(rgb >> s) & 255 for s in (0, 8, 16)]) * 255 / 144.0)
            np.testing.assert_allclose(actual, expected, atol=2.0)
            samples.append(actual.mean())
        self.assertLess(samples[1], samples[2])
        self.assertLess(samples[2], samples[3])

    def test_white_toggle_bypass_faces_and_interiors_keep_original_colour(self):
        original = self.render(3.0, on=False)
        self.assertGreater(self.render(3.0).mean(), original.mean() + 30)
        for flags, view in ((4, None), (depth_cue.INTERIOR, None), (0, 1)):
            np.testing.assert_array_equal(self.render(3.0, flags=flags, view=view), original)

    def test_stopped_time_fades_to_black_and_respects_native_toggle(self):
        near = self.render(0.2, area=6, stopped=True)
        middle = self.render(1.0, area=6, stopped=True)
        far = self.render(3.0, area=6, stopped=True)
        self.assertGreater(near.mean(), middle.mean())
        self.assertGreater(middle.mean(), far.mean())
        self.assertLess(far.max(), 2)
        self.assertGreater(self.render(3.0, area=6, stopped=True, on=False).mean(), 100)

    def test_billboard_shader_fades_rgb_and_preserves_cutout(self):
        # Configure a real stopped-time scene and the same camera as the mesh
        # test, then draw a one-texel billboard through its separate shader.
        self.render(3.0, area=6, stopped=True)
        program = self.viewer.sprite_program
        self.assertTrue(program.bind())
        matrix = QMatrix4x4()
        matrix.perspective(45.0, 1.0, 0.01, 100.0)
        matrix.translate(0.0, 0.0, -3.0)
        from PyQt6.QtGui import QVector3D

        program.setUniformValue('modelViewProjection', matrix)
        program.setUniformValue('right', QVector3D(1.0, 0.0, 0.0))
        program.setUniformValue('up', QVector3D(0.0, 1.0, 0.0))
        program.setUniformValue('atlas', 0)
        program.setUniformValue('blendWeight', 1.0)
        program.setUniformValue('stpPass', 0)
        self.viewer._set_depth_cue(program)
        texture = GL.glGenTextures(1)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        GL.glBindVertexArray(self.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        offsets = np.array([[-0.3, -0.3], [0.3, -0.3], [0.0, 0.3]], np.float32)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, offsets.nbytes, offsets, GL.GL_STATIC_DRAW)
        GL.glDisableVertexAttribArray(0)
        GL.glVertexAttrib3f(0, 0.0, 0.0, 0.0)
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 2, GL.GL_FLOAT, False, 0, ctypes.c_void_p(0))
        GL.glDisableVertexAttribArray(2)
        GL.glVertexAttrib2f(2, 0.5, 0.5)

        def draw(alpha, on):
            self.viewer.show_weather = on
            self.viewer._set_depth_cue(program)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            GL.glTexImage2D(
                GL.GL_TEXTURE_2D,
                0,
                GL.GL_RGBA8,
                1,
                1,
                0,
                GL.GL_RGBA,
                GL.GL_UNSIGNED_BYTE,
                bytes((200, 100, 60, alpha)),
            )
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
            return np.frombuffer(GL.glReadPixels(32, 32, 1, 1, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE), np.uint8)

        try:
            np.testing.assert_array_equal(draw(255, False), (200, 100, 60, 255))
            np.testing.assert_array_equal(draw(255, True), (0, 0, 0, 255))
            np.testing.assert_array_equal(draw(0, True), (0, 0, 0, 0))
            self.assertEqual(GL.glGetError(), GL.GL_NO_ERROR)
        finally:
            GL.glDisableVertexAttribArray(1)
            GL.glDeleteTextures([texture])
            GL.glBindVertexArray(0)
            program.release()


if __name__ == '__main__':
    unittest.main()
