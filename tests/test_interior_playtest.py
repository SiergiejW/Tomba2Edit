import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
import unittest
import sys

from game.playtest.level_run import arrivals_for, LevelRun, room_arrival
from gui.level.playtest import playtest

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


@unittest.skipUnless((ROOT / 'BIN/A06.BIN').exists(), 'Local retail required')
class InteriorPlaytestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        from gui.level.level_scene import LevelScene

        cls.app = QApplication.instance() or QApplication([])
        cls.scene = LevelScene().load(
            str(ROOT / 'CD/TOMBA2.DAT'),
            str(ROOT / 'CD/TOMBA2.IDX'),
            0x20,
            overlay_path=str(ROOT / 'BIN/A06.BIN'),
            exe_path=str(ROOT / 'MAIN.EXE'),
            fast=True,
        )
        cls.main = (ROOT / 'MAIN.EXE').read_bytes()
        cls.entries = arrivals_for(cls.main, 6)

    def test_every_donglin_interior_gets_a_floor_and_correct_room_flags(self):
        rooms = sorted({i.scene for i in self.scene.instances if isinstance(i.scene, int)})
        self.assertGreater(len(rooms), 5)
        for room in rooms:
            with self.subTest(room=room):
                point, flags = playtest.interior_start(self.scene, room, self.entries)
                self.assertGreater(flags & 127, 0)
                files = {'MAIN.EXE': self.main}
                LevelRun(6, 0, 1, False, point, interior=room - 1, interior_flags=flags).patch(
                    files, lambda source: (ROOT / source.relative).read_bytes()
                )
                slot = room_arrival(self.entries, 6, room, point)
                updated = arrivals_for(files['MAIN.EXE'], 6)
                row = updated[slot]
                if slot:
                    self.assertEqual(updated[0], self.entries[0])
                self.assertEqual(row[1:4], point)
                self.assertEqual(row[4] >> 12, room - 1)
                self.assertTrue(row[4] & 0x800)

    def panel(self):
        from PyQt6.QtWidgets import QWidget, QComboBox

        panel = QWidget()
        panel.exe_path = str(ROOT / 'MAIN.EXE')
        panel.scene = self.scene
        panel.chunk = 0x20
        panel._theme_settings = SimpleNamespace(
            value=lambda key, default=None, *a: sys.executable if key == 'playtest/duckstation' else default,
            setValue=lambda *a: None,
        )
        panel.view_box = QComboBox()
        panel.view_box.addItem('Room 0', 1)
        panel.levels = {(0x20, 1): 'Donglin'}
        panel.level_version = 1
        panel.viewer = SimpleNamespace(selected=None, test_action=MagicMock())
        panel._instance = lambda _: None
        panel._loading = False
        panel.linked_clone = None
        panel.new_levels = {}
        return panel

    def test_real_dialog_defaults_to_the_current_interior(self):
        from PyQt6.QtWidgets import QDialog, QComboBox

        panel = self.panel()
        self.addCleanup(panel.close)

        def accept(dialog):
            self.assertTrue(any(c.currentData() == 'interior' for c in dialog.findChildren(playtest.Choices)))
            return 1

        with patch.object(QDialog, 'exec', accept):
            _, run = playtest.options(panel)
        self.assertEqual(run.version, 1)
        self.assertEqual(run.interior, 0)
        self.assertEqual(
            (run.position, run.interior_flags), playtest.interior_start(self.scene, 1, self.entries)
        )

    def test_f5_rechecks_the_start_after_changing_room(self):
        panel = self.panel()
        self.addCleanup(panel.close)
        panel._last_test_run = (Path(sys.executable), LevelRun(6, 0, 1, False))
        panel._test_view = None
        with patch.object(playtest, 'options', return_value=None) as options:
            playtest.launch(panel, repeat=True)
        options.assert_called_once_with(panel)

    def test_custom_point_comes_back_and_tomba_leaves_with_the_window(self):
        from PyQt6.QtWidgets import QDialog

        panel, point = self.panel(), playtest.interior_start(self.scene, 1, self.entries)[0]
        self.addCleanup(panel.close)
        panel.viewer.surface_point = None  # as the real view: there is a figure and a button
        figure = MagicMock()

        def accept(dialog):
            if not figure.show.called:
                return playtest.PICK
            mode = dialog.findChild(playtest.Choices)
            boxes = dialog.findChildren(playtest.QSpinBox)[:3]
            kept = tuple(b.value() for b in boxes)
            mode.setCurrentIndex(mode.findData('interior'))
            figure.remove.assert_called()
            mode.setCurrentIndex(mode.findData('manual'))
            self.assertEqual(tuple(b.value() for b in boxes), kept)
            return 1

        class Picker:
            def __init__(self, _viewer, place):
                self.run = lambda: place((point[0], point[1] + 140, point[2]))

        with (
            patch.object(QDialog, 'exec', accept),
            patch.object(playtest, 'Figure', return_value=figure),
            patch.object(playtest, 'StartPicker', Picker),
            patch.object(playtest, '_beside'),
        ):
            _, run = playtest.options(panel)
        self.assertEqual(run.position, point)
        self.assertEqual(run.interior, 0)
        self.assertEqual(figure.mock_calls[-1][0], 'remove')

    def test_click_far_from_any_floor_is_refused(self):
        x, y, z = playtest.interior_start(self.scene, 1, self.entries)[0]
        self.assertEqual(playtest.clicked_start(self.scene, (x, y + 140, z), 1), (x, y, z))
        for far in ((x, y - 3000, z), (32000, y, 32000)):
            with self.assertRaises(ValueError):
                playtest.clicked_start(self.scene, far, 1)


if __name__ == '__main__':
    unittest.main()
