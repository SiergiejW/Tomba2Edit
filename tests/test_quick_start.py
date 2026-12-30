import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import QSettings
from gui.level.playtest import quick_start as q


class QuickStartTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.exe = root / 'duckstation.exe'
        (root / 'portable.txt').touch()
        (root / 'bios').mkdir()
        (root / 'custom').mkdir()
        self.global_ini = root / 'settings.ini'
        self.global_ini.write_text(
            '[Main]\nSettingsVersion=3\nApplyGameSettings=true\n'
            '[CDROM]\nReadSpeedup=1\n[Folders]\nGameSettings=custom\n'
            '[GPU]\nResolutionScale=1\nRenderer=Vulkan\n[Display]\nAspectRatio=Auto\n'
            '[MemoryCards]\nCard1Type=Shared\n[Debug]\nLogToFile=true\n'
        )
        self.game = root / 'custom' / q.GAME_INI
        self.game.write_text(
            '[GPU]\nResolutionScale=9\n[Display]\nAspectRatio=16:9\n'
            '[Cheats]\nEnable=true\n[PostProcessing/Stage1]\nShader=CRT\n'
        )
        windows = mock.patch.object(q, 'LINUX', False)
        windows.start()
        self.addCleanup(windows.stop)
        self.store = QSettings(str(root / 'editor.ini'), QSettings.Format.IniFormat)
        self.folder = root / 'run'
        self.folder.mkdir()

    def start(self, remember=True):
        config = q._settings(self.exe)
        self.video = q.VideoPreferences(self.exe, remember)
        self.video.restore(config, self.store)
        return config

    def finish(self, config):
        with (self.folder / 'settings.ini').open('w') as stream:
            config.write(stream)
        self.video.save(self.folder, self.store)

    def test_linux_settings_folder(self):
        with mock.patch.object(q, 'LINUX', True):
            with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.folder)}):
                self.assertEqual(q._profile(self.exe), self.folder / 'duckstation')
            with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': ''}):
                self.assertEqual(q._profile(self.exe), Path.home() / '.local' / 'share' / 'duckstation')
            used = q.environment(self.folder / 'Playtest.cue')
            self.assertEqual(used['XDG_CONFIG_HOME'], str(self.folder))
        self.assertIsNone(q.environment(self.folder / 'Playtest.cue'))

    def test_graphics_only(self):
        config = self.start()
        self.assertEqual(config['GPU']['ResolutionScale'], '9')
        self.assertEqual(config['GPU']['Renderer'], 'Vulkan')
        self.assertEqual(config['Display']['AspectRatio'], '16:9')
        self.assertEqual(config['Display']['OSDWarningDuration'], '0')
        self.assertEqual(config['PostProcessing/Stage1']['Shader'], 'CRT')
        self.assertEqual(config['MemoryCards']['Card1Type'], 'None')
        self.assertNotIn('Cheats', config)
        self.assertNotIn('Debug', config)
        self.global_ini.write_text(
            self.global_ini.read_text().replace('ApplyGameSettings=true', 'ApplyGameSettings=false')
        )
        self.assertEqual(self.start()['GPU']['ResolutionScale'], '1')

    def test_local_changes_and_upstream_updates(self):
        config = self.start()
        config['GPU']['ResolutionScale'] = '6'
        games = self.folder / 'gamesettings'
        games.mkdir()
        (games / q.GAME_INI).write_text('[Display]\nAspectRatio=4:3\n')
        self.finish(config)
        self.assertEqual(self.start()['GPU']['ResolutionScale'], '6')
        self.assertEqual(q._settings(self.exe)['GPU']['ResolutionScale'], '9')
        self.game.write_text(self.game.read_text().replace('Scale=9', 'Scale=7'))
        config = self.start()
        self.assertEqual(config['GPU']['ResolutionScale'], '7')
        self.assertEqual(config['Display']['AspectRatio'], '4:3')
        self.finish(self.start(False))
        self.assertEqual(self.start()['Display']['AspectRatio'], '16:9')

    def test_invalid_preferences(self):
        self.start()
        for value in ('{', 'null', '[["Cheats","Enable",null,"true"],42]'):
            self.store.setValue(self.video.key, value)
            self.assertNotIn('Cheats', self.start())
