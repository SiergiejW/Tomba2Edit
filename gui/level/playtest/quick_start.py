"""Temporary DuckStation profile for fast CD access during Windows Test runs."""

import configparser
import hashlib
import json
import mmap
import os
from pathlib import Path
import shutil
import sys

from PyQt6.QtCore import QSettings, QStandardPaths

from disc.iso_handler import _game_folder
from disc.iso9660 import ISO9660Reader
from game.builds import game_build
from game.builds.run_layouts import SERIALS
from gui.i18n import tr as _tr

# Direct boot can change the detected serial. Resolve graphics before launch.
GAME_INI = SERIALS['us-retail'] + '.ini'
GRAPHICS = ('GPU', 'Display', 'PostProcessing', 'InternalPostProcessing')
MAIN_VIDEO = ('DisableAllEnhancements', 'SyncToHostRefreshRate', 'StartFullscreen')


LINUX = sys.platform.startswith('linux')
AVAILABLE = LINUX or sys.platform == 'win32'
FOLDER = 'duckstation' if LINUX else 'DuckStation'  # the test's own settings, beside its disc


def _read(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=('=',))
    parser.optionxform = str
    with path.open(encoding='utf-8-sig') as stream:
        parser.read_file(stream)
    return parser


def _video_key(section, key):
    return section.split('/')[0] in GRAPHICS or (section == 'Main' and key in MAIN_VIDEO)


def _graphics(config):
    """Keep only video settings, including individual shader stages."""
    return {
        (section, key): value
        for section in config.sections()
        for key, value in config[section].items()
        if _video_key(section, key)
    }


def _apply(config, graphics):
    for (section, key), value in graphics.items():
        if not config.has_section(section):
            config.add_section(section)
        config.set(section, key, value)


def _profile(executable):
    """The folder with the user's DuckStation settings."""
    if LINUX:
        home = os.environ.get('XDG_CONFIG_HOME', '')
        return (Path(home) if os.path.isabs(home) else Path.home() / '.local' / 'share') / 'duckstation'
    root = executable.parent
    if not (root / 'portable.txt').is_file():
        places = QStandardPaths.StandardLocation
        root = Path(QStandardPaths.writableLocation(places.DocumentsLocation)) / 'DuckStation'
        if not root.is_dir():  # newer versions
            root = Path(QStandardPaths.writableLocation(places.GenericDataLocation)) / 'DuckStation'
    return root


def _settings(executable, game_ini=GAME_INI):
    root = _profile(executable)
    source = _read(root / 'settings.ini')
    if not source.has_option('CDROM', 'ReadSpeedup') or not source.has_option('Main', 'SettingsVersion'):
        raise ValueError(_tr('Unrecognized DuckStation settings.'))

    # Copy only the options needed to play. Keep accounts, debug settings,
    # cheats, memory cards and save states out of the test profile.
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    for section in ('Audio', 'InputSources', 'ControllerPorts', 'Hotkeys', *(f'Pad{i}' for i in range(1, 9))):
        if section in source:
            config[section] = dict(source[section])
    bios = root / source.get('BIOS', 'SearchDirectory', fallback='bios')
    if not bios.is_dir():
        raise ValueError(_tr('DuckStation BIOS folder unavailable.'))
    config['Main'] = dict(
        SettingsVersion=source['Main']['SettingsVersion'],
        SetupWizardIncomplete='false',
        SaveStateOnExit='false',
        EmulationSpeed='1',
        AutoLoadCheats='false',
        Language=source.get('Main', 'Language', fallback='en'),
    )
    config['BIOS'] = {
        **(dict(source['BIOS']) if 'BIOS' in source else {}),
        'SearchDirectory': str(bios.resolve()),
        'FastForwardBoot': 'true',
        'PatchFastBoot': 'true',
    }
    # The Japanese game loses sectors at 10x and rereads them forever; US and
    # European ones start no sooner at 10x than at 4x.
    config['CDROM'] = dict(ReadSpeedup='4', SeekSpeedup='0')
    config['MemoryCards'] = {f'Card{i}Type': 'None' for i in range(1, 9)}
    _apply(config, _graphics(source))
    games = root / source.get('Folders', 'GameSettings', fallback='gamesettings')
    if source.getboolean('Main', 'ApplyGameSettings', fallback=True) and (games / game_ini).is_file():
        _apply(config, _graphics(_read(games / game_ini)))
    # The disc speedup above is ours: no warning about it at every start.
    if 'Display' not in config:
        config['Display'] = {}
    config['Display']['OSDWarningDuration'] = '0'
    return config


class VideoPreferences:
    """Remember test-only adjustments until the upstream value changes."""

    def __init__(self, executable, remember, build='us-retail'):
        profile = str(_profile(executable).resolve()).casefold()
        self.build = build
        self.game_ini = GAME_INI
        if build in SERIALS and build != 'us-retail':
            self.game_ini = SERIALS[build] + '.ini'
            profile += '/' + self.game_ini
        self.key = 'playtest/video/' + hashlib.sha256(profile.encode()).hexdigest()
        self.remember = remember

    def restore(self, config, settings):
        self.base = _graphics(config)
        if self.remember:
            overrides = {}
            try:
                saved = json.loads(settings.value(self.key, '[]', str))
            except (TypeError, ValueError):
                saved = []
            for row in saved if isinstance(saved, list) else ():
                if not isinstance(row, list) or len(row) != 4:
                    continue
                section, key, previous, value = row
                if not all(
                    isinstance(s, str) and '\n' not in s and '\r' not in s for s in (section, key, value)
                ) or not _video_key(section, key):
                    continue
                pair = section, key
                if self.base.get(pair) == previous:
                    overrides[pair] = value
            _apply(config, overrides)
        self.initial = _graphics(config)

    def save(self, folder, settings):
        if not self.remember:
            settings.remove(self.key)
            return
        final = _graphics(_read(folder / 'settings.ini'))
        # Game Properties edits are separate from Settings in DuckStation.
        games = folder / 'gamesettings'
        paths = list(games.glob('*.ini'))
        game = games / self.game_ini
        if not game.exists() and len(paths) == 1:
            game = paths[0]  # Direct boot can generate a different game ID.
        game_video = _graphics(_read(game)) if game.is_file() else {}
        final.update(game_video)
        changes = [
            [section, key, self.base.get((section, key)), value]
            for (section, key), value in final.items()
            if self.base.get((section, key)) != value
            and (
                (section, key) in self.initial
                or (section, key) in game_video
                or section.startswith(('PostProcessing/', 'InternalPostProcessing/'))
            )
        ]
        settings.setValue(self.key, json.dumps(changes))
        settings.sync()


def boot_program(cue, build):
    """Use the game directory, since US demo's root MAIN.EXE is a menu."""
    program = Path(cue).parent / 'MAIN.EXE'
    with (
        Path(cue).with_suffix('.bin').open('rb') as stream,
        mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        reader = ISO9660Reader(data)
        home = _game_folder(reader)
        location = home and reader.find_files(*home, {'MAIN.EXE'}).get('MAIN.EXE')
        main = reader.read_file(*location) if location else b''
    if game_build.layout_name(main) != build:
        raise ValueError(_tr('The test program does not match the selected disc.'))
    program.write_bytes(main)
    return ['-exe', str(program)]


def prepare(executable, cue, video=None, *, live_port=None):
    """Build a throwaway portable instance beside the temporary test image. On Linux, only its
    settings: see environment()."""
    root = executable.parent
    portable = (root / 'portable.txt').is_file() or (root / 'settings.ini').is_file()
    if LINUX and (not executable.name.lower().startswith('duckstation') or portable):
        raise ValueError(_tr('Quick start needs the DuckStation AppImage, not in portable mode.'))
    if not LINUX and (
        not executable.name.lower().startswith('duckstation') or not (root / 'resources').is_dir()
    ):
        raise ValueError(_tr('Quick start needs a DuckStation Windows installation.'))
    config = _settings(executable, video.game_ini if video else GAME_INI)
    if live_port:
        config['Debug'] = {'EnableGDBServer': 'true', 'GDBServerPort': str(live_port)}
        config['CDROM']['LoadImageToRAM'] = 'true'  # Live Reload changes this copy of the image
    if video is not None:
        video.restore(config, QSettings('Tomba2Edit', 'Tomba2Edit'))
    destination = Path(cue).parent / FOLDER
    destination.mkdir()
    with (destination / 'settings.ini').open('w', encoding='utf-8') as stream:
        config.write(stream)
    if not LINUX:
        (destination / 'portable.txt').touch()
        for path in (executable, *root.glob('*.dll'), root / 'qt.conf'):
            if path.is_file():
                shutil.copyfile(path, destination / path.name)
        for folder in ('QtPlugins', 'resources', 'translations'):
            if (root / folder).is_dir():
                shutil.copytree(root / folder, destination / folder)
    profile = _profile(executable)
    shaders = profile / _read(profile / 'settings.ini').get('Folders', 'Shaders', fallback='shaders')
    if shaders.is_dir() and any(
        config.getint(section, 'StageCount', fallback=0)
        for section in ('InternalPostProcessing', 'PostProcessing')
    ):
        shutil.copytree(shaders, destination / 'shaders')
    program = executable if LINUX else destination / executable.name
    return program, boot_program(cue, video.build if video else 'us-retail')


def environment(cue):
    """The environment variables of a quick start, or None for the usual ones."""
    return {**os.environ, 'XDG_CONFIG_HOME': str(Path(cue).parent)} if LINUX else None
