"""Crash reports: what they contain and when they are offered."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PyQt6.QtCore import QSettings, QUrlQuery
from PyQt6.QtWidgets import QApplication

from gui import crash_report as cr

TRACE = '''Traceback (most recent call last):
  File "{root}/gui/main_window/disc.py", line 5, in open_it
    read(path)
  File "C:\\\\Users\\\\Ann Smith\\\\AppData\\\\Local\\\\Python\\\\json.py", line 2, in read
FileNotFoundError: [Errno 2] No such file: 'D:\\\\Ann Smith\\\\My Game\\\\TOMBA2.DAT'
'''


class Text(unittest.TestCase):
    def test_folders_and_names_are_removed(self):
        root = Path(cr.__file__).resolve().parents[1]
        text = cr.clean(TRACE.format(root=root.as_posix()) + f'{Path.home()}\\secret\\a.bin\n/home/ann/games/b.bin')
        for word in ('Ann', 'ann/', 'secret', 'My Game', str(root), str(Path.home())):
            self.assertNotIn(word, text)
        for word in ('gui/main_window/disc.py", line 5', 'json.py", line 2', 'TOMBA2.DAT', 'a.bin', 'b.bin'):
            self.assertIn(word, text)

    def test_user_name_alone(self):
        with mock.patch.dict(os.environ, {'USERNAME': 'annsmith'}):
            self.assertEqual(cr.clean('KeyError: annsmith'), 'KeyError: <user>')

    def test_ordinary_text_is_kept(self):
        for text in ("ValueError: 'and/or' is not a number", 'ratio 1/2 at 0x80010000', "KeyError: 'a'"):
            self.assertEqual(cr.clean(text), text)

    def test_title(self):
        self.assertEqual(cr.summary(TRACE).split(':')[0], 'FileNotFoundError')
        self.assertEqual(cr.summary('Timeout (0:00:08)!\nThread 1'), 'Freeze')
        self.assertEqual(cr.summary('Windows fatal exception: access violation\n'),
                         'Windows fatal exception: access violation')

    def test_long_report_fits_the_address(self):
        title, text = cr.build('Traceback (most recent call last):\n' + 'ż&#\n' * 5000 + 'ValueError: end', '1.0')
        url = cr.issue_url(title, text, 'ż' * 5000)
        self.assertLessEqual(url.toEncoded().size(), cr.MAX_URL)

    def test_address_keeps_special_characters(self):
        url = cr.issue_url('Crash: a & b', 'x + y = 100% #1', 'one')
        body = QUrlQuery(url).queryItemValue('body', cr.QUrl.ComponentFormattingOption.FullyDecoded)
        self.assertIn('x + y = 100% #1', body)


class Log(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = os.path.join(folder.name, 'crash.log')
        self.settings = QSettings(os.path.join(folder.name, 's.ini'), QSettings.Format.IniFormat)
        for name, value in (('_settings', lambda: self.settings), ('ReportDialog', mock.Mock()), ('_send', mock.Mock())):
            patch = mock.patch.object(cr, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, text):
        with open(self.log, 'a', encoding='utf-8') as file:
            file.write(text)

    def offered(self):
        cr.ReportDialog.reset_mock()
        cr.offer_last(None, self.log, '1.0')
        return cr.ReportDialog.called

    def test_only_new_errors_are_offered_once(self):
        self.write(TRACE)
        self.assertFalse(self.offered())  # from before this feature
        self.write('Windows fatal exception: access violation\n\nThread 1\n')
        self.assertTrue(self.offered())
        self.assertFalse(self.offered())

    def test_nothing_after_a_normal_close(self):
        self.assertFalse(self.offered())
        self.write('Timeout (0:00:08)!\nThread 1\n')
        cr.mark_seen(self.log)
        self.assertFalse(self.offered())

    def test_last_error_with_its_cause(self):
        self.write('Timeout (0:00:08)!\nThread 1\n' + TRACE +
                   '\nDuring handling of the above exception, another exception occurred:\n\n' + TRACE)
        self.assertEqual(cr.last_error(self.log).count('Traceback'), 2)
        self.assertNotIn('Timeout', cr.last_error(self.log))

    def test_automatic_sending_needs_the_service_and_consent(self):
        self.settings.setValue(cr.AUTOMATIC_KEY, True)
        self.assertFalse(cr.automatic())
        with mock.patch.object(cr, 'SERVICE', 'https://example.test'):
            self.assertTrue(cr.automatic())
            self.offered()
            self.write(TRACE)
            self.assertFalse(self.offered())
            cr._send.assert_called_once()
            self.settings.setValue(cr.AUTOMATIC_KEY, False)
            self.assertFalse(cr.automatic())


if __name__ == '__main__':
    unittest.main()
