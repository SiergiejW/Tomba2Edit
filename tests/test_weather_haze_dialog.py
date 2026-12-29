import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QCheckBox, QDialog, QWidget
from game.visuals import depth_cue
from gui.i18n import tr
from gui.level.level_panel import LevelEditorPanel

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


@unittest.skipUnless((ROOT / 'BIN/A04.BIN').exists(), 'Local retail required')
class WeatherHazeDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def check_dialog(self, area, stopped):
        filename = 'A0K.BIN' if area == 20 else f'A{area:02X}.BIN'
        source = (ROOT / 'BIN' / filename).read_bytes()
        with TemporaryDirectory() as directory:
            path = Path(directory) / filename
            path.write_bytes(source)
            panel = QWidget()
            self.addCleanup(panel.close)
            panel.scene = SimpleNamespace(
                area_index=area,
                progress='stopped' if stopped else 'fresh',
                overlay_path=str(path),
                overlay_data=source,
            )
            action = QAction(panel)
            action.setCheckable(True)
            panel.viewer = SimpleNamespace(animate_action=action, update=MagicMock())
            # A pending object edit made during Apply must survive the haze edit.
            latest = source[:-1] + bytes((source[-1] ^ 1,))

            def apply():
                path.write_bytes(latest)
                return True

            panel.apply_changes = apply
            panel._write_placement_files = MagicMock()
            panel._sync_motion_animation = MagicMock()
            panel._placement_files = {}
            panel._scene_memory_cache = {}

            def accept(dialog):
                boxes = {box.text(): box for box in dialog.findChildren(QCheckBox)}
                name = tr('Black distance haze') if stopped else tr('Distance haze')
                self.assertIn(name, boxes)
                self.assertTrue(boxes[name].isChecked())
                boxes[name].setChecked(False)
                if area == 4:
                    self.assertTrue(boxes[tr('Blowing snow clouds')].isChecked())
                return QDialog.DialogCode.Accepted

            with patch.object(QDialog, 'exec', accept):
                LevelEditorPanel._native_weather_dialog(panel, source)
            expected = depth_cue.edit(latest, area, False, stopped)
            self.assertEqual(panel.scene.overlay_data, expected)
            panel._write_placement_files.assert_called_once_with({str(path): expected})
            panel.viewer.update.assert_called_once()

    def test_ranch_haze_checkbox_preserves_snow_clouds_and_pending_edits(self):
        self.check_dialog(4, False)

    def test_stopped_time_checkbox_edits_black_haze(self):
        for area in depth_cue.BLACK:
            with self.subTest(area=area):
                self.check_dialog(area, True)

    def test_other_native_drawers(self):
        for area in (1, 3, 5, 20):
            with self.subTest(area=area):
                self.check_dialog(area, False)


if __name__ == '__main__':
    unittest.main()
