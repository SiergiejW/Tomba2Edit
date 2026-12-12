"""Temporary DuckStation profile for fast CD access during Windows Test runs."""
import configparser
from pathlib import Path
import shutil

from PyQt6.QtCore import QStandardPaths

from formats.audio.voice import extract_file
from gui.i18n import tr as _tr


def _settings(executable):
    root = executable.parent
    if not (root / 'portable.txt').is_file():
        docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        root = Path(docs) / 'DuckStation'
    source = configparser.ConfigParser(interpolation=None, strict=False, delimiters=('=',))
    source.optionxform = str
    with (root / 'settings.ini').open(encoding='utf-8-sig') as stream:
        source.read_file(stream)
    if not source.has_option('CDROM', 'ReadSpeedup') or not source.has_option('Main', 'SettingsVersion'):
        raise ValueError(_tr('Unrecognized DuckStation settings.'))

    # Copy only the options needed to play. Keep accounts, debug settings,
    # per-game overrides, memory cards and save states out of the test profile.
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    for section in ('Display', 'GPU', 'Audio', 'InputSources', 'ControllerPorts',
                    'Hotkeys', *(f'Pad{i}' for i in range(1, 9))):
        if section in source:
            config[section] = dict(source[section])
    bios = root / source.get('BIOS', 'SearchDirectory', fallback='bios')
    if not bios.is_dir():
        raise ValueError(_tr('DuckStation BIOS folder unavailable.'))
    config['Main'] = dict(SettingsVersion=source['Main']['SettingsVersion'],
                          SetupWizardIncomplete='false', SaveStateOnExit='false',
                          EmulationSpeed='1', AutoLoadCheats='false',
                          Language=source.get('Main', 'Language', fallback='en'))
    config['BIOS'] = {**(dict(source['BIOS']) if 'BIOS' in source else {}),
                      'SearchDirectory': str(bios.resolve()), 'FastForwardBoot': 'true',
                      'PatchFastBoot': 'true'}
    config['CDROM'] = dict(ReadSpeedup='10', SeekSpeedup='0')
    config['MemoryCards'] = {f'Card{i}Type': 'None' for i in range(1, 9)}
    return config


def prepare(executable, cue):
    """Build a throwaway portable instance beside the temporary test image."""
    root = executable.parent
    if not executable.name.lower().startswith('duckstation') or not (root / 'resources').is_dir():
        raise ValueError(_tr('Quick start needs a DuckStation Windows installation.'))
    config = _settings(executable)
    destination = Path(cue).parent / 'DuckStation'
    destination.mkdir()
    (destination / 'portable.txt').touch()
    with (destination / 'settings.ini').open('w', encoding='utf-8') as stream:
        config.write(stream)
    for path in (executable, *root.glob('*.dll'), root / 'qt.conf'):
        if path.is_file():
            shutil.copyfile(path, destination / path.name)
    for folder in ('QtPlugins', 'resources', 'translations'):
        if (root / folder).is_dir():
            shutil.copytree(root / folder, destination / folder)
    # Read the final edited program, including any changed arrival coordinates.
    main = extract_file(str(Path(cue).with_suffix('.bin')), 'MAIN.EXE')
    if not main or not main.startswith(b'PS-X EXE'):
        raise ValueError(_tr('The test disc has no PlayStation program.'))
    program = destination.parent / 'MAIN.EXE'
    program.write_bytes(main)
    return destination / executable.name, ['-exe', str(program)]
