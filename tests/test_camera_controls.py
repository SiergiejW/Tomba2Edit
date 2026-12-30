import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import math
import sys
import unittest
from unittest.mock import patch
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget
from gui.widgets import camera_controls as cc


class CameraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = QWidget()
        self.widget.resize(400, 300)
        self.saved = cc.camera_settings().sensitivity
        cc.camera_settings().sensitivity = 1.0

    def tearDown(self):
        cc.camera_settings().sensitivity = self.saved
        self.widget.close()

    def camera(self):
        c = cc.CameraControls(self.widget, 10.0)
        self.assertFalse(c.key_timer.isActive())
        c.frame((1.0, 2.0, 3.0), 10.0)
        return c

    def test_motion_uses_elapsed_time_and_finishes_a_partial_tick(self):
        c = self.camera()
        c.camera_mode = True
        start = c._eye()
        with patch.object(cc, 'monotonic', return_value=0.0) as clock:
            c.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_W, Qt.KeyboardModifier.NoModifier))
            self.assertTrue(c.key_timer.isActive())
            for clock.return_value in (0.008, 0.015, 0.037):
                c.handle_key_movement()
            clock.return_value = 0.048
            c.keyReleaseEvent(QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_W, Qt.KeyboardModifier.NoModifier))
        self.assertAlmostEqual(math.dist(start, c._eye()), 3 * c.camera_speed)
        self.assertFalse(c.key_timer.isActive())

    def test_glide_keeps_duration_and_yields_to_manual_zoom(self):
        c = self.camera()
        with patch.object(cc, 'monotonic', return_value=0.0) as clock:
            start = c.camera_x
            c.glide_to((3.0, 0.0, 0.0), 2.0, frames=10)
            end = c.place()[0]
            clock.return_value = 0.080
            c._glide_step()
            self.assertAlmostEqual(c.camera_x, (start + end) / 2)
            clock.return_value = 0.210
            c._glide_step()
            self.assertAlmostEqual(c.camera_x, end)
            self.assertFalse(c._glide_timer.isActive())
            c.glide_to((1.0, 0.0, 0.0), 1.0)
            c.zoom_notches(1)
            self.assertFalse(c._glide_timer.isActive())

    def test_orbit_pan_and_zoom_apply_at_once(self):
        c = self.camera()
        c._orbit_pivot = c.orbit_pivot()
        h, x, d = c.camera_angle_h, c.camera_x, c.orbit_distance
        c.orbit(10, 0)
        self.assertAlmostEqual(c.camera_angle_h - h, 10 * c.mouse_sensitivity)
        c.pan(20, 0)
        self.assertNotEqual(c.camera_x, x)
        c.zoom_notches(1)
        self.assertLess(c.orbit_distance, d)

    def test_zoom_stops_short_of_what_is_ahead(self):
        c = self.camera()
        start = c._eye()
        wall = c.orbit_distance
        self.widget.sight_distance = lambda eye, forward: wall - math.dist(start, eye)
        full = c.zoom_step
        c.zoom_notches(1)
        self.assertAlmostEqual(math.dist(start, c._eye()), full, places=6)
        for _ in range(80):
            c.zoom_notches(1)
        left = wall - math.dist(start, c._eye())
        self.assertGreater(left, c.zoom_stop * 0.99)
        self.assertLess(left, c.zoom_stop * 1.2)
        for _ in range(40):
            c.zoom_notches(-1)
        self.assertGreater(wall - math.dist(start, c._eye()), wall / 2)

    def test_zoom_with_nothing_ahead_keeps_its_stride(self):
        c = self.camera()
        start = c._eye()
        for _ in range(50):
            c.zoom_notches(1)
        self.assertAlmostEqual(math.dist(start, c._eye()), 50 * c.zoom_step, places=4)

    def test_zoom_stops_at_what_f_framed(self):
        c = self.camera()
        c.glide_to((0.0, 0.0, 0.0), 0.5)
        c.stop_glide()
        c.look_at((0.0, 0.0, 0.0), 1.5)
        for _ in range(80):
            c.zoom_notches(1)
        self.assertLess(math.dist(c._eye(), (0, 0, 0)), c.zoom_stop * 1.2)
        self.assertGreater(math.dist(c._eye(), (0, 0, 0)), 0)

    def test_look_matches_tombaedit(self):
        if sys.platform != 'darwin':
            self.assertEqual(cc.LOOK_SENSITIVITY, 0.1)

    def test_sensitivity_scales_orbit(self):
        cc.camera_settings().sensitivity = 2.0
        c = self.camera()
        start = c.camera_angle_h
        c._orbit_pivot = c.orbit_pivot()
        c.orbit(10, 0)
        self.assertAlmostEqual(c.camera_angle_h - start, 10 * c.mouse_sensitivity * 2.0)

    def test_orbit_target_is_the_selections_centre(self):
        self.assertIsNone(cc.selection_centre(None))
        self.assertEqual(cc.selection_centre([(0, 0, 0), (2, 4, 6)]), (1.0, 2.0, 3.0))
        c = self.camera()
        c.orbit_target = lambda: (5.0, 0.0, 0.0)
        c.begin_orbit()
        self.assertEqual(c._orbit_pivot, (5.0, 0.0, 0.0))
        self.assertAlmostEqual(math.dist(c._eye(), (5.0, 0.0, 0.0)), c.orbit_distance, places=4)


if __name__ == '__main__':
    unittest.main()
