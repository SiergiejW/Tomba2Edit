"""The two text blocks along the bottom of every 3D view: longest line at the bottom, never overlapping."""

import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from gui.i18n import set_language, tr
from gui.widgets import camera_controls as cc

app = QApplication.instance() or QApplication([])


def widths(label):
    return [label.fontMetrics().horizontalAdvance(line) for line in label.text().split('\n')]


class ViewInfoTest(unittest.TestCase):
    def setUp(self):
        self.box = QWidget()
        self.stats, self.hint = QLabel(self.box), QLabel(self.box)
        self.stats.setText(
            'Objects: 82/142 placed\nAREA_04 quad #1373 in file 18  clut 0x6EEE0\n'
            'Camera: -7.40, -4.42, -20.97\nRotation: h 299.9'
        )

    def test_longest_at_the_bottom(self):
        for language in ('en', 'pl', 'de', 'ja'):
            with self.subTest(language=language):
                set_language(language)
                self.addCleanup(set_language, 'en')
                self.hint.setText(tr(cc.CONTROLS_HINT))
                for width in (1700, 900, 640, 420):
                    cc.place_info(self.stats, self.hint, width, 700)
                    if not self.hint.wordWrap():
                        self.assertEqual(widths(self.hint), sorted(widths(self.hint)))
                    self.assertFalse(self.stats.geometry().intersects(self.hint.geometry()))
                cc.place_info(self.stats, self.hint, 1700, 700)
                self.assertEqual(
                    sorted(self.hint.text().split('\n')), sorted(tr(cc.CONTROLS_HINT).split('\n'))
                )
        self.assertEqual(widths(self.stats), sorted(widths(self.stats)))

    def test_numbers_do_not_swap_lines(self):
        self.hint.setText('F: frame')
        orders = set()
        for n in range(8, 13):
            self.stats.setText(f'Camera: {n}.00, 1.00, 1.00\nRotation: h {20 - n}.0, v 1.0, 1')
            cc.place_info(self.stats, self.hint, 1000, 500)
            orders.add(self.stats.text()[0])
        self.assertEqual(len(orders), 1)

    def test_new_text_replaces_the_old(self):
        self.hint.setText('bbbb\na')
        cc.place_info(self.stats, self.hint, 1000, 500)
        self.assertEqual(self.hint.text(), 'a\nbbbb')
        self.hint.setText('cc\nd\neeeeee')
        cc.place_info(self.stats, self.hint, 1000, 500)
        self.assertEqual(self.hint.text(), 'd\ncc\neeeeee')

    def test_level_camera_text_is_live_without_relaying_out_the_editor(self):
        from gui.level.level_viewer import LevelViewer

        view = LevelViewer(self.box)
        # Match the transparent background of QLabel#viewerOverlay in gui/theme.py.
        view.setStyleSheet('QLabel#viewerOverlay { background-color: transparent; }')
        view.resize(1500, 800)
        view.info_action.setChecked(True)
        view.views.choose(5)
        stats, hint = view.stats_label, view.controls_label
        # A hidden child of the main window still prepares the editor's layout
        # on grab(). Only the layout window should own the rasterized labels.
        for label in (stats, hint):
            self.assertIsNot(label.window(), view.window())
            self.assertTrue(label.window().isHidden())
            self.assertFalse(label.isHidden())
        view._update_stats_label()
        first = stats.graphicsEffect().pixmap()
        controls = hint.graphicsEffect().pixmap()
        self.assertFalse(first.isNull())
        view.camera_controls.camera_angle_h += 12
        view._update_stats_label()
        self.assertNotEqual(first.toImage(), stats.graphicsEffect().pixmap().toImage())
        self.assertEqual(controls.cacheKey(), hint.graphicsEffect().pixmap().cacheKey())
        for mode in (6, 0, 5):
            view.views.choose(mode)
            self.assertEqual(stats.isHidden(), mode != 5)
            self.assertEqual(hint.isHidden(), mode != 5)


if __name__ == '__main__':
    unittest.main()
