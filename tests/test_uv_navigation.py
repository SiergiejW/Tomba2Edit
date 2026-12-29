import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication, QToolButton
from gui.widgets.texture_panel import TexturePanel
from gui.level.drawing.translation_gizmo import arrow_mesh


class RanchPaletteTests(unittest.TestCase):
    def test_variant_selects_ambient_table(self):
        from formats.animation.clut_animation import prepare_animation_data

        overlay = Path(__file__).resolve().parents[1] / 'tomba2/BIN/A04.BIN'
        if not overlay.exists():
            self.skipTest('Local US retail overlay required')
        # File 12, group 22, quad 1055 uses 0x785E0 on the cursed ranch.
        model = {'texture_info': [(10, addr, False, 0) for addr in (0x785E0, 0x7A5C0, 0x7D7E0, 0x353C0)]}

        def palettes(chunk):
            return prepare_animation_data(None, model, overlay, uv_models=[], chunk_index=chunk)[0]

        cursed, purified = palettes(0x08), palettes(0x1E)
        self.assertEqual(set(cursed), {0x7D7E0, 0x353C0})
        self.assertEqual(set(purified), {0x785E0, 0x7A5C0, 0x353C0})
        self.assertEqual(set(palettes(None)), set(cursed) | set(purified))
        for animation in (cursed[0x7D7E0], purified[0x785E0]):
            self.assertGreater(
                len({animation.frames[animation.frame_at(t)] for t in range(animation.loop_ticks)}), 1
            )


class UVNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        palette = SimpleNamespace(frames=[bytes(32), bytes([0x1F, 0] * 16)], frame_at=lambda tick: tick % 2)
        self.viewer = SimpleNamespace(
            vram_raw_bytes=bytes(1024 * 512 * 2),
            anim_tick=0,
            _sprite_tick=0,
            clut_animations={0: palette},
            uv_animations={},
        )
        self.panel = TexturePanel(self.viewer)
        self.panel.resize(420, 350)
        self.polygon = dict(page=0, clut=0, texels=[(10, 10), (80, 10), (80, 80)])
        self.panel.show_polygon(self.polygon)
        self.panel.show()
        self.app.processEvents()
        self.panel._preview_timer.stop()
        self.canvas = self.panel.uv_canvas
        self.area = self.panel._page_scroll

    def tearDown(self):
        self.panel.close()

    def scroll(self):
        return self.area.horizontalScrollBar().value(), self.area.verticalScrollBar().value()

    def send(self, kind, global_point):
        local = self.canvas.mapFromGlobal(global_point)
        event = QMouseEvent(
            kind,
            QPointF(local),
            QPointF(global_point),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        getattr(
            self.canvas,
            {
                QMouseEvent.Type.MouseButtonPress: 'mousePressEvent',
                QMouseEvent.Type.MouseMove: 'mouseMoveEvent',
                QMouseEvent.Type.MouseButtonRelease: 'mouseReleaseEvent',
            }[kind],
        )(event)

    def test_starts_fitted_and_controls_resize_fit_exactly(self):
        buttons = {b.text(): b for b in self.panel.zoom_buttons.findChildren(QToolButton)}
        self.assertEqual(set(buttons), {'+', '−', 'Fit'})
        self.assertTrue(self.panel._fit_mode)
        self.assertLessEqual(self.canvas.width(), self.area.viewport().width())
        self.assertLessEqual(self.canvas.height(), self.area.viewport().height())
        before = self.canvas.zoom
        buttons['+'].click()
        self.assertGreater(self.canvas.zoom, before)
        self.assertFalse(self.panel._fit_mode)
        buttons['−'].click()
        buttons['Fit'].click()
        self.panel.resize(500, 450)
        self.app.processEvents()
        self.assertTrue(self.panel._fit_mode)
        self.assertEqual(self.scroll(), (0, 0))
        self.assertAlmostEqual(
            self.canvas.zoom,
            min((self.area.viewport().width() - 4) / 256, (self.area.viewport().height() - 4) / 256),
        )

    def test_drag_does_not_feed_back_when_the_canvas_moves_under_cursor(self):
        self.panel.step_zoom(1)
        self.canvas.set_zoom(4)
        self.app.processEvents()
        self.area.horizontalScrollBar().setValue(200)
        self.area.verticalScrollBar().setValue(200)
        start = self.area.viewport().mapToGlobal(QPoint(160, 110))
        self.send(QMouseEvent.Type.MouseButtonPress, start)
        for step in (10, 20, 30, 40):
            point = start - QPoint(step, step)
            self.send(QMouseEvent.Type.MouseMove, point)
            self.app.processEvents()
            self.assertEqual(self.scroll(), (200 + step, 200 + step))
            self.send(QMouseEvent.Type.MouseMove, point)
            self.assertEqual(self.scroll(), (200 + step, 200 + step))
        self.send(QMouseEvent.Type.MouseButtonRelease, point)

    def test_animated_palettes_preserve_geometry_pan_and_zoom_while_dragging(self):
        class UV:
            ticks = 1

            def __len__(self):
                return 2

            def offset_at(self, frame):
                return frame * 8, 0

        self.viewer.uv_animations[0] = UV()
        self.panel.step_zoom(1)
        self.canvas.set_zoom(4)
        self.app.processEvents()
        self.area.horizontalScrollBar().setValue(200)
        self.area.verticalScrollBar().setValue(180)
        start = self.area.viewport().mapToGlobal(QPoint(160, 110))
        self.send(QMouseEvent.Type.MouseButtonPress, start)
        with patch.object(self.canvas, '_resize_to_image', wraps=self.canvas._resize_to_image) as resize:
            for tick in range(1, 21):
                self.viewer.anim_tick = tick
                self.panel._draw_preview()
                self.app.processEvents()
                self.assertEqual(self.scroll(), (200, 180))
                self.assertEqual(self.canvas.zoom, 4)
            resize.assert_not_called()
        point = start - QPoint(30, 20)
        self.send(QMouseEvent.Type.MouseMove, point)
        self.assertEqual(self.scroll(), (230, 200))
        self.send(QMouseEvent.Type.MouseButtonRelease, point)

    def test_zoom_preserves_the_texel_under_the_viewport_center(self):
        self.panel.step_zoom(1)
        self.canvas.set_zoom(4)
        self.app.processEvents()
        self.area.horizontalScrollBar().setValue(200)
        self.area.verticalScrollBar().setValue(180)

        def middle():
            p = self.canvas.mapFrom(self.area.viewport(), self.area.viewport().rect().center())
            return np.array((p.x(), p.y())) / self.canvas.zoom

        before = middle()
        self.panel.step_zoom(1)
        self.app.processEvents()
        np.testing.assert_allclose(middle(), before, atol=0.25)

    def test_ctrl_wheel_leaves_fit_and_anchors_the_cursor(self):
        point = QPoint(160, 110)
        local = self.canvas.mapFrom(self.area.viewport(), point)
        before = np.array((local.x(), local.y())) / self.canvas.zoom
        event = QWheelEvent(
            QPointF(local),
            QPointF(self.canvas.mapToGlobal(local)),
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        self.canvas.wheelEvent(event)
        self.app.processEvents()
        local = self.canvas.mapFrom(self.area.viewport(), point)
        after = np.array((local.x(), local.y())) / self.canvas.zoom
        self.assertFalse(self.panel._fit_mode)
        np.testing.assert_allclose(after, before, atol=1)

    def test_sprite_frame_page_change_preserves_manual_view(self):
        self.panel.step_zoom(1)
        self.canvas.set_zoom(4)
        self.app.processEvents()
        self.area.horizontalScrollBar().setValue(190)
        self.area.verticalScrollBar().setValue(170)
        second = dict(self.polygon, page=1, texels=[(40, 40), (70, 40), (70, 70)])
        self.panel.show_polygon(dict(self.polygon, steps=[(self.polygon, 1), (second, 1)], loops=True))
        for tick in range(12):
            self.viewer._sprite_tick = tick
            self.viewer.anim_tick = tick
            self.panel._draw_preview()
            self.app.processEvents()
            self.assertEqual(self.scroll(), (190, 170))
            self.assertEqual(self.canvas.zoom, 4)


class SolidGizmoTests(unittest.TestCase):
    def test_arrows_are_closed_3d_triangle_meshes_with_shading(self):
        points, colors = arrow_mesh((0, 0, 0), (0, 0, 1), 1000, '#ef6262')
        self.assertEqual(points.shape, colors.shape)
        self.assertEqual(points.dtype, np.float32)
        self.assertEqual(colors.dtype, np.float32)
        self.assertEqual(points.shape[0] % 3, 0)
        self.assertGreater(np.ptp(points[:, 0]), 0.1)
        self.assertGreater(np.ptp(points[:, 1]), 0.1)
        self.assertAlmostEqual(float(points[:, 2].max()), 1)
        self.assertGreater(len(np.unique(colors, axis=0)), 4)
        self.assertTrue(np.isfinite(points).all())


if __name__ == '__main__':
    unittest.main()
