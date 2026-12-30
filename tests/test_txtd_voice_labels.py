import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from PyQt6.QtWidgets import QApplication
from formats.text.txtd_viewer import TXTDViewer
from formats.text import txtd


class TextVoiceLabelsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_load_and_select_dialogue_with_and_without_voice_source(self):
        dialog = patch('formats.text.txtd_viewer.QMessageBox.critical')
        error = dialog.start()
        self.addCleanup(dialog.stop)
        data = {
            'master_headers': [{'adr': 0}],
            'entries': [
                {
                    'master_adr': 0,
                    'entry_amount': 2,
                    'entries': [
                        {'adr': 0, 'extra': 0, 'text': 'Hello!{$END}'},
                        {'adr': 0xFFFF, 'extra': 0xFFFF, 'text': 'END!'},
                    ],
                }
            ],
        }
        viewer = TXTDViewer()
        self.addCleanup(viewer.close)
        with patch('formats.text.txtd.preview', return_value=data):
            viewer.load_txtd_data('test.DAT', 0, 0, 9, 13)
            error.assert_not_called()
        self.assertEqual(len(viewer._entry_items), 2)
        self.assertTrue(viewer.select_entry(0, 0))
        self.assertEqual(viewer.text_edit.toPlainText(), 'Hello!{$END}')
        self.assertNotIn('♫', viewer._entry_items[0, 0].text())
        voice = MagicMock()
        voice.resolves.return_value = True
        voice.ready.return_value = True
        voice.channels_known.return_value = True
        viewer._voice = voice
        viewer._refresh_voice_markers()
        with patch('formats.text.txtd_viewer.xa.framing', return_value=None):
            viewer._refresh_voice_button()
        self.assertIn('♫', viewer._entry_items[0, 0].text())
        self.assertNotIn('♫', viewer._entry_items[0, 1].text())
        self.assertTrue(viewer.play_voice_button.isEnabled())
        self.assertTrue(viewer.select_entry(0, 1))
        self.assertFalse(viewer.play_voice_button.isEnabled())
        error.assert_not_called()

    @unittest.skipUnless(Path('tomba2/CD/TOMBA2.DAT').exists(), 'Local retail required')
    def test_screenshot_kujara_dialogue_loads_and_selects(self):
        from gui.level.scene.files import area_files

        start, files = area_files('tomba2/CD/TOMBA2.IDX', 9)
        file_index, _, offset, _ = next(row for row in files if row[1] == 13)
        viewer = TXTDViewer()
        self.addCleanup(viewer.close)
        parse_text = txtd.preview
        with (
            patch('formats.text.txtd_viewer.QMessageBox.critical') as error,
            patch(
                'formats.text.txtd_viewer.txtd.preview',
                side_effect=lambda *args: parse_text(*args, verbose=False),
            ) as parse,
        ):
            viewer.load_txtd_data('tomba2/CD/TOMBA2.DAT', start, offset, 9, file_index)
            self.assertTrue(viewer.select_entry(8, 68))
            self.assertIn('Detective', viewer.text_edit.toPlainText())
            error.assert_not_called()
            parse.assert_called_once()


if __name__ == '__main__':
    unittest.main()
