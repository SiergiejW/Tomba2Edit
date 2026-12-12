"""Launch the current level from a temporary build of the open project."""
import os
import subprocess
import tempfile
import threading
from pathlib import Path

from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QPushButton, QSpinBox)
from game import area_settings, test_state, town_clone, warps
from game.level_run import LevelRun
from gui.i18n import tr as _tr
from gui.level import playtest_state
from gui.level.level_scene import PURIFIED_CHUNKS, TIME_STOPPED

_LAST = [test_state.State()]     # the last choice, kept for the session


def version(panel):
    if panel.progress_box.currentData() == TIME_STOPPED:
        return 2
    return int(panel.chunk in PURIFIED_CHUNKS)


def versions():
    return [_tr('Cursed'), _tr('Uncursed'), _tr('Time stopped')]


def options(panel):
    scene = panel.scene
    area = scene.area_index
    if scene.build_name != 'us-retail' or area not in range(warps.AREAS):
        raise ValueError(_tr('Test run supports the nine US main areas and their linked clones.'))
    entries = area_settings.arrivals(Path(panel.exe_path).read_bytes(), area)
    clone = panel.chunk == town_clone.CHUNK
    settings = panel.window()._theme_settings
    key = f'playtest/{panel.chunk}/{area}/arrival'
    dialog = QDialog(panel)
    dialog.setWindowTitle(_tr('Test run'))
    form = QFormLayout(dialog)
    form.addRow(_tr('Level'), QLabel(panel.area_box.currentText()))
    path = QLineEdit(settings.value('playtest/duckstation', '', str))
    path.setMinimumWidth(310)
    browse = QPushButton(_tr('Browse…'))

    def choose():
        selected, _ = QFileDialog.getOpenFileName(dialog, _tr('Locate DuckStation'), path.text(),
                                                  _tr('Executable (*.exe);;All files (*)'))
        if selected:
            path.setText(selected)

    browse.clicked.connect(choose)
    location = QHBoxLayout()
    location.addWidget(path)
    location.addWidget(browse)
    form.addRow('DuckStation', location)
    state = QComboBox()
    state.addItems(versions())
    state.setCurrentIndex(version(panel))
    form.addRow(_tr('Version'), state)
    arrival = QComboBox()
    for number, x, y, z, flags, name in entries:
        arrival.addItem(f'#{number}  {name}  ({x}, {y}, {z})')
    if not entries:
        arrival.addItem(_tr('Scripted entrance'))
    default = town_clone.linked_arrival(Path(panel.overlay_for_area(6)).read_bytes()) if clone else 0
    saved = settings.value(key, default, int)
    arrival.setCurrentIndex(saved if 0 <= saved < arrival.count() else default)
    form.addRow(_tr('Arrival point:'), arrival)
    custom = QCheckBox(_tr('Override starting coordinates for this run'))
    custom.setEnabled(bool(entries))
    form.addRow(custom)
    layout = QHBoxLayout()
    boxes = []
    for axis in 'XYZ':
        box = QSpinBox()
        box.setRange(-32768, 32767)
        box.setPrefix(axis+'  ')
        box.setEnabled(False)
        custom.toggled.connect(box.setEnabled)
        layout.addWidget(box)
        boxes.append(box)
    form.addRow(_tr('Tomba'), layout)

    def reset():
        if entries:
            for box, value in zip(boxes, entries[arrival.currentIndex()][1:4]):
                box.setValue(value)

    reset()
    arrival.currentIndexChanged.connect(reset)
    selected = panel._instance(panel.viewer.selected)
    if selected and selected.scene is None and selected.role != 'room' and entries:
        use = QPushButton(_tr('Use selected object position'))

        def copy_position():
            custom.setChecked(True)
            for box, value in zip(boxes, selected.game_position):
                box.setValue(round(value))

        use.clicked.connect(copy_position)
        form.addRow(use)
    form.addRow(QLabel(_tr('Choose an arrival in the same section as your starting position.')))
    tomba = _LAST[0]
    chosen = QLabel(playtest_state.summary(tomba))
    change = QPushButton(_tr('Items, events and status…'))

    def choose_state():
        nonlocal tomba
        result = playtest_state.edit(dialog, panel.exe_path, tomba)
        if result is not None:
            tomba = result
            chosen.setText(playtest_state.summary(tomba))

    change.clicked.connect(choose_state)
    line = QHBoxLayout()
    line.addWidget(change)
    line.addWidget(chosen, 1)
    form.addRow(_tr('Tomba state'), line)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    buttons.addButton(_tr('Test run'), QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    while dialog.exec():
        executable = Path(path.text().strip().strip('"'))
        if not executable.is_file() or (os.name == 'nt' and executable.suffix.lower() != '.exe'):
            QMessageBox.information(panel, dialog.windowTitle(), _tr('Choose the DuckStation executable.'))
            continue
        settings.setValue('playtest/duckstation', str(executable.resolve()))
        settings.setValue(key, arrival.currentIndex())
        _LAST[0] = tomba
        position = tuple(box.value() for box in boxes) if custom.isChecked() else None
        return executable.resolve(), LevelRun(area, arrival.currentIndex(), state.currentIndex(), clone, position, tomba)


def _cleanup(process, work):
    process.wait()
    work.cleanup()


def launch(panel):
    window = panel.window()
    try:
        selection = options(panel)
        if not selection:
            return
        executable, run = selection
        panel.viewer.test_action.setEnabled(False)
        work = tempfile.TemporaryDirectory(prefix='Tomba2Test-', ignore_cleanup_errors=True)
        target = str(Path(work.name) / 'Playtest.bin')
        cue = window.export_bin(test_run=run, target=target)
        if not cue:
            work.cleanup()
            return
        process = subprocess.Popen([str(executable), '-batch', '-fastboot', '-nofullscreen', cue],
                                   cwd=executable.parent)
        threading.Thread(target=_cleanup, args=(process, work), daemon=True).start()
        panel.viewer.show_status(_tr('Test run started in DuckStation.'), done=True)
    except (ValueError, OSError) as exc:
        QMessageBox.warning(panel, _tr('Test run'), str(exc))
    finally:
        panel.viewer.test_action.setEnabled(bool(panel.scene and not panel._loading))
