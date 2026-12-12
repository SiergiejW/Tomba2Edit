"""Launch the current level from a temporary build of the open project."""
import os
import configparser
import subprocess
import tempfile
import threading
from pathlib import Path

from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QPushButton, QSpinBox)
from game import test_state, town_clone
from game.level_run import LevelRun, arrivals_for, versions_for, INTRO, OUTRO
from gui.i18n import tr as _tr
from gui.level import playtest_state
from gui.level.level_scene import PURIFIED_CHUNKS, TIME_STOPPED

_LAST = [test_state.State()]     # the last choice, kept for the session


def version(panel):
    allowed = versions_for(panel.scene.area_index)
    if panel.progress_box.currentData() == TIME_STOPPED and 2 in allowed:
        return 2
    if panel.chunk == town_clone.CHUNK:
        return int(getattr(panel, '_clone_version', 0) == 1)
    return int(panel.chunk in PURIFIED_CHUNKS)


def versions():
    return [_tr('Cursed'), _tr('Uncursed'), _tr('Time stopped')]


def choices(area):
    allowed = versions_for(area)
    names = versions()
    if 1 not in allowed:
        names[0] = _tr('Normal')
    return [(v, names[v]) for v in allowed]


def version_menu(panel, menu):
    menu.clear()
    menu.setEnabled(False)
    if not panel.scene or panel._loading or panel.scene.build_name != 'us-retail':
        return
    area = panel.scene.area_index
    menu.setEnabled(bool(versions_for(area)))
    for value, label in choices(area):
        action = menu.addAction(label)
        if panel.chunk != town_clone.CHUNK and value == 1:
            from gui.level.level_scene import PURIFIED_OFFSET
            action.setEnabled(panel.area_box.findData(4 + area + PURIFIED_OFFSET) >= 0)
        action.setCheckable(True)
        action.setChecked(value == version(panel))
        action.triggered.connect(lambda checked=False, v=value: change_version(panel, v))


def change_version(panel, value):
    from gui.level.level_scene import BOTH, PURIFIED_OFFSET
    if panel._loading or not panel.apply_changes():
        return
    target = panel.chunk
    if target == town_clone.CHUNK:
        panel._clone_version = value
    else:
        target = 4 + panel.scene.area_index + (PURIFIED_OFFSET if value == 1 else 0)
    index = panel.area_box.findData(target)
    if index < 0:
        QMessageBox.warning(panel, _tr('Level version'), _tr('This version is missing from the project.'))
        return
    progress = panel.progress_box.currentData()
    panel._filling = True
    try:
        if value == 2 or progress == TIME_STOPPED:
            panel.progress_box.setCurrentIndex(panel.progress_box.findData(TIME_STOPPED if value == 2 else BOTH))
        panel.area_box.setCurrentIndex(index)
    finally:
        panel._filling = False
    panel.load_area(target, keep_camera=True, keep_view=panel.view_box.currentData())


def options(panel):
    scene = panel.scene
    area = scene.area_index
    if scene.build_name != 'us-retail' or not versions_for(area):
        raise ValueError(_tr('Test run requires a US retail level.'))
    entries = arrivals_for(Path(panel.exe_path).read_bytes(), area)
    clone = panel.chunk == town_clone.CHUNK
    settings = panel.window()._theme_settings
    key = f'playtest/{panel.chunk}/{area}/arrival'
    dialog = QDialog(panel)
    dialog.setWindowTitle(_tr('Test run'))
    form = QFormLayout(dialog)
    form.addRow(_tr('Level'), QLabel(panel.area_box.currentText()))
    form.addRow(QLabel(_tr('Press F5 in this level to run again with your latest edits.')))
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
    if os.name == 'nt':
        quick = QCheckBox(_tr('Quick start • accelerated disc reads'))
        quick.setChecked(settings.value('playtest/quick', True, bool))
        form.addRow(quick)
        form.addRow(QLabel(_tr('Uses a temporary DuckStation profile with memory cards off.')))
    state = QComboBox()
    for value, label in choices(area):
        state.addItem(label, value)
    state.setCurrentIndex(state.findData(version(panel)))
    state.setEnabled(state.count() > 1)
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
    if entries:
        form.addRow(QLabel(_tr('Choose an arrival in the same section as your starting position.')))
    elif area in (INTRO, OUTRO):
        form.addRow(QLabel(_tr('This scene follows the original game script.')))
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
    if area != INTRO:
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
        if os.name == 'nt':
            settings.setValue('playtest/quick', quick.isChecked())
        settings.setValue(key, arrival.currentIndex())
        _LAST[0] = tomba
        dialog.deleteLater()
        position = tuple(box.value() for box in boxes) if custom.isChecked() else None
        return executable.resolve(), LevelRun(area, arrival.currentIndex(), state.currentData(), clone,
                                              position, tomba if area != INTRO else None)
    dialog.deleteLater()


def _cleanup(process, work):
    process.wait()
    work.cleanup()


def launch(panel, *, repeat=False):
    window = panel.window()
    work = None
    try:
        selection = getattr(panel, '_last_test_run', None) if repeat else None
        if not selection or not selection[0].is_file():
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
        extra = []
        if os.name == 'nt' and window._theme_settings.value('playtest/quick', True, bool):
            from gui.level import quick_start
            try:
                executable, extra = quick_start.prepare(executable, cue)
            except (OSError, ValueError, configparser.Error) as exc:
                message = _tr('Quick start is unavailable. Use your regular DuckStation settings and memory cards?')
                if QMessageBox.question(panel, _tr('Test run'), f'{exc}\n\n{message}',
                                        defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    work.cleanup()
                    return
        process = subprocess.Popen([str(executable), '-batch', '-fastboot', '-nofullscreen', *extra, cue],
                                   cwd=executable.parent)
        panel._last_test_run = selection
        threading.Thread(target=_cleanup, args=(process, work), daemon=True).start()
        panel.viewer.show_status(_tr('Test run started in DuckStation.'), done=True)
    except (ValueError, OSError) as exc:
        if work is not None:
            work.cleanup()
        QMessageBox.warning(panel, _tr('Test run'), str(exc))
    finally:
        panel.viewer.test_action.setEnabled(bool(panel.scene and not panel._loading))
