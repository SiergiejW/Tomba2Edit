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
from game.level_run import LevelRun, arrivals_for, outdoor_arrival, view_arrival, versions_for, INTRO, OUTRO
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


def collision_plane(scene, point):
    """Only infer a lane where a decoded outdoor floor matches X/Z."""
    matches = []
    for entry in scene.planes or ():
        projected = scene._scld_project(entry, point)
        if projected is None or projected[1] is None or entry.index >= 127:
            continue
        (x, _, z), floor = projected
        if abs(x - point[0]) <= 1 and abs(z - point[2]) <= 1:
            matches.append((abs(floor - point[1]), entry.index + 1))
    return min(matches)[1] if matches else None


def interior_start(scene,room,entries,selected=None):
    """Find a standing point in this room on its decoded native collision."""
    from gui.level.level_scene import view_point
    native=getattr(scene,'room_entry',{}).get(room)
    seeds=[]
    if selected is not None and getattr(selected,'scene',None)==room:
        seeds.append(tuple(selected.game_position))
    for row in entries:
        if row[4]&0x800 and row[4]>>12==room-1:
            seeds.append(row[1:4])
    seeds.extend(tuple(i.game_position) for i in getattr(scene,'instances',())
                 if i.scene==room and i.role!='room' and not i.marker)
    if native is not None:seeds.append(native)
    flags=getattr(scene,'room_entry_flags',{}).get(room,0)
    for seed in seeds:
        try:
            if scene.planes:
                floors=[]
                for entry in scene.planes:
                    result=scene._scld_project(entry,seed)
                    if result is None or result[1] is None:continue
                    pos,height=result
                    dx,dz=pos[0]-seed[0],pos[2]-seed[2]
                    if max(abs(dx),abs(dz))<=512 and abs(height-seed[1])<=700:
                        floors.append((dx*dx+dz*dz+(height-seed[1])**2,entry.index+1,(pos[0],height,pos[2])))
                if floors:
                    _,plane,point=min(floors)
                    if plane<=127:return tuple(round(v) for v in point),(flags&0x180)|plane
                continue
            pos,plane=scene.pickup_position(view_point(seed),snap_ground=True,view=room)
            point=tuple(round(v) for v in view_point(pos))
            if max(abs(point[k]-seed[k]) for k in (0,2))<=64 and abs(point[1]-seed[1])<=700:
                return point,(flags&0x180)|(plane&127)
        except (ValueError,AttributeError):continue
    # A retail arrival remains authoritative when this room has no decoded floor.
    for row in entries:
        if row[4]&0x800 and row[4]>>12==room-1:return row[1:4],row[4]&0x7ff
    raise ValueError(_tr('No verified collision floor was found for this interior. Select a standing object in the room.'))


def object_start(scene, selected, entries):
    point = tuple(round(v) for v in selected.game_position)
    if isinstance(getattr(selected,'scene',None),int) and selected.scene > 0:
        try: arrival=view_arrival(entries,selected.scene,point=point)
        except ValueError: arrival=entries[0][0]
        return arrival,point,None
    record = selected.pickup
    plane = None
    if scene.planes and record is not None and not scene.can_rotate_pickup(record):
        if 1 <= record.plane <= 127:
            plane = record.plane
    plane = plane or collision_plane(scene, point)
    return outdoor_arrival(entries, scene.area_index, point, plane), point, plane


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
        remember_video = QCheckBox(_tr('Remember graphics changes between test runs'))
        remember_video.setChecked(settings.value('playtest/rememberVideo', True, bool))
        remember_video.setEnabled(quick.isChecked())
        quick.toggled.connect(remember_video.setEnabled)
        remember_video.setToolTip(_tr('Uncheck and run once to reset to your DuckStation graphics settings.'))
        form.addRow(remember_video)
        info = QLabel(_tr('Quick start uses your DuckStation and Tomba 2 graphics settings. '
                          'Test changes stay separate and memory cards are off.'))
        info.setWordWrap(True)
        form.addRow(info)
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
    current_view = panel.view_box.currentData()
    if isinstance(current_view,int):
        try:saved = view_arrival(entries,current_view,saved)
        except ValueError:pass
    arrival.setCurrentIndex(saved if 0 <= saved < arrival.count() else default)
    original = arrival.currentIndex()
    selected = panel._instance(panel.viewer.selected)
    mode = QComboBox()
    mode.addItem(_tr('Arrival point'), 'entry')
    room_point,room_flags=(interior_start(scene,current_view,entries,selected)
                           if isinstance(current_view,int) else (None,None))
    if isinstance(current_view,int):
        if room_point is None:
            raise ValueError(_tr('This interior has no verified native starting position. Reload the level.'))
        mode.addItem(_tr('Current interior'), 'interior')
        mode.setCurrentIndex(mode.findData('interior'))
    if (selected and selected.role != 'room' and entries and
            ((selected.scene is None and any(not r[4] & 0x800 for r in entries)) or
             (isinstance(current_view,int) and selected.scene==current_view))):
        mode.addItem(_tr('Selected object • {0}').format(selected.label), 'object')
    if entries:
        mode.addItem(_tr('Custom coordinates'), 'manual')
        form.addRow(_tr('Start at'), mode)
    form.addRow(_tr('Arrival point:'), arrival)
    layout = QHBoxLayout()
    boxes = []
    for axis in 'XYZ':
        box = QSpinBox()
        box.setRange(-32768, 32767)
        box.setPrefix(axis+'  ')
        box.setEnabled(False)
        layout.addWidget(box)
        boxes.append(box)
    form.addRow(_tr('Tomba'), layout)

    def show_point(point):
        for box, value in zip(boxes, point):
            box.setValue(value)

    def entry_changed(index):
        nonlocal original
        if entries and mode.currentData() == 'entry':
            original = index
            show_point(entries[index][1:4])

    def manual_plane():
        if isinstance(current_view,int) or mode.currentData() != 'manual' or not scene.planes:
            return None
        flags = entries[arrival.currentIndex()][4]
        if flags & 0x800:
            return None
        point = tuple(box.value() for box in boxes)
        plane = collision_plane(scene, point)
        if plane and (flags & 127) != plane:
            arrival.setCurrentIndex(outdoor_arrival(entries, area, point, plane))
        return plane

    def start_changed():
        kind = mode.currentData()
        arrival.setEnabled(bool(entries) and kind not in ('object','interior'))
        # Show only the section when the spawn coordinates come from the object.
        for i, (number, x, y, z, flags, name) in enumerate(entries):
            suffix = '' if kind == 'object' else f'  ({x}, {y}, {z})'
            arrival.setItemText(i, f'#{number}  {name}{suffix}')
        for box in boxes:
            box.setEnabled(kind == 'manual')
        if kind == 'object':
            number, point, _ = object_start(scene, selected, entries)
            arrival.setCurrentIndex(number)
            show_point(point)
        elif kind == 'interior':
            show_point(room_point)
        elif kind == 'entry':
            arrival.setCurrentIndex(original)
            entry_changed(original)
        else:
            manual_plane()

    for box in boxes:
        box.editingFinished.connect(manual_plane)
    mode.currentIndexChanged.connect(start_changed)
    arrival.currentIndexChanged.connect(entry_changed)
    start_changed()
    if entries:
        hint = QLabel(_tr('For outdoor starts, the editor matches the entrance to the collision plane of the object or coordinates.'))
        hint.setWordWrap(True)
        hint.setVisible(bool(scene.planes))
        form.addRow(hint)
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
            settings.setValue('playtest/rememberVideo', remember_video.isChecked())
        plane = manual_plane()
        settings.setValue(key, original if mode.currentData() != 'entry' else arrival.currentIndex())
        _LAST[0] = tomba
        dialog.deleteLater()
        position = tuple(box.value() for box in boxes) if mode.currentData() != 'entry' else None
        interior=(current_view-1 if isinstance(current_view,int) and mode.currentData()!='entry' else None)
        interior_flags=room_flags if interior is not None else None
        panel._last_test_run = None
        panel._test_view = current_view
        panel._test_object = selected if mode.currentData() == 'object' else None
        if panel._test_object is not None:
            plane = object_start(scene, selected, entries)[2]
        return executable.resolve(), LevelRun(area, arrival.currentIndex(), state.currentData(), clone,
                                              position, tomba if area != INTRO else None, plane,interior,interior_flags)
    dialog.deleteLater()


def _cleanup(process, work, video=None):
    process.wait()
    try:
        if video is not None:
            from PyQt6.QtCore import QSettings
            video.save(Path(work.name) / 'DuckStation', QSettings('Tomba2Edit', 'Tomba2Edit'))
    except (OSError, configparser.Error, ValueError) as exc:
        print(f'Could not remember test graphics: {exc}')
    finally:
        work.cleanup()


def launch(panel, *, repeat=False):
    window = panel.window()
    work = None
    try:
        selection = getattr(panel, '_last_test_run', None) if repeat else None
        if selection and getattr(panel,'_test_view',None) != panel.view_box.currentData():
            selection = None
        selected = getattr(panel, '_test_object', None)
        if selection and selected is not None:
            if panel._instance(selected.index) is selected:
                from dataclasses import replace
                executable, previous = selection
                entries = arrivals_for(Path(panel.exe_path).read_bytes(), previous.area)
                number, point, plane = object_start(panel.scene, selected, entries)
                selection = executable, replace(previous, arrival=number, position=point, plane=plane)
            else:
                selection = None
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
        video = None
        if os.name == 'nt' and window._theme_settings.value('playtest/quick', True, bool):
            from gui.level import quick_start
            try:
                video = quick_start.VideoPreferences(
                    executable, window._theme_settings.value('playtest/rememberVideo', True, bool))
                executable, extra = quick_start.prepare(executable, cue, video)
            except (OSError, ValueError, configparser.Error) as exc:
                video = None
                message = _tr('Quick start is unavailable. Use your regular DuckStation settings and memory cards?')
                if QMessageBox.question(panel, _tr('Test run'), f'{exc}\n\n{message}',
                                        defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    work.cleanup()
                    return
        process = subprocess.Popen([str(executable), '-batch', '-fastboot', *extra, cue],
                                   cwd=executable.parent)
        panel._last_test_run = selection
        threading.Thread(target=_cleanup, args=(process, work, video), daemon=True).start()
        panel.viewer.show_status(_tr('Test run started in DuckStation.'), done=True)
    except (ValueError, OSError) as exc:
        if work is not None:
            work.cleanup()
        QMessageBox.warning(panel, _tr('Test run'), str(exc))
    finally:
        panel.viewer.test_action.setEnabled(bool(panel.scene and not panel._loading))
