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


if __name__ == '__main__':
    unittest.main()
