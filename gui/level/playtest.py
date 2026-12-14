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
from game.run_layouts import LAYOUTS
from game.level_run import LevelRun, arrivals_for, outdoor_arrival, room_arrival, view_arrival, versions_for, INTRO, OUTRO
from gui.i18n import tr as _tr
from gui.level import playtest_state
from gui.level.level_scene import PURIFIED_CHUNKS, TIME_STOPPED

_LAST = [test_state.State()]     # the last choice, kept for the session


def version(panel):
    allowed = versions_for(panel.scene.area_index, panel.scene.build_name)
    if panel.progress_box.currentData() == TIME_STOPPED and 2 in allowed:
        return 2
    if panel.chunk == town_clone.CHUNK:
        return int(getattr(panel, '_clone_version', 0) == 1)
    return int(panel.chunk in PURIFIED_CHUNKS)


def versions():
    return [_tr('Cursed'), _tr('Uncursed'), _tr('Time stopped')]


def choices(area, build='us-retail'):
    allowed = versions_for(area, build)
    names = versions()
    if 1 not in allowed:
        names[0] = _tr('Normal')
    return [(v, names[v]) for v in allowed]


def version_menu(panel, menu):
    menu.clear()
    menu.setEnabled(False)
    if not panel.scene or panel._loading:
        return
    area = panel.scene.area_index
    menu.setEnabled(bool(versions_for(area, panel.scene.build_name)))
    for value, label in choices(area, panel.scene.build_name):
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


def _floor(scene, point, room=None, reach=128, preferred=None):
    """Choose a concrete cell near the target without crossing to another lane."""
    if not scene.planes:
        if scene.area_index in (2, 7):
            height = scene._town_floor(point, room)
            if height is not None:
                return (point[0], round(height), point[2]), 0
        return None
    choices = []
    for entry in scene.planes:
        if entry.index >= 127:
            continue
        result = scene._scld_project(entry, point)
        if result is None or result[1] is None:
            continue
        (x, _, z), height = result
        dx, dz = x-point[0], z-point[2]
        if max(abs(dx), abs(dz)) > reach:
            continue
        number = entry.index + 1
        score = dx*dx + dz*dz + (height-point[1]-140)**2 * 0.1
        choices.append((number != preferred, score, number, (x, round(height), z)))
    if choices:
        _, _, number, pos = min(choices)
        return pos, number


def interior_start(scene, room, entries, selected=None):
    """A native room spawn or a floor under a room actor, in game units."""
    native = scene.room_entry.get(room)
    flags = scene.room_entry_flags.get(room, 0)
    # The Windmill's door walk otherwise ends in the warp to the mine.
    if scene.area_index == 0 and room == 3:
        return (20224, -3772, 5600), 0x132
    # These two doorways feed directly into a scripted movement. Start
    # at its landing instead of placing the player in the trigger.
    if scene.area_index == 5 and room == 3:
        return (13495, -12236, 16336), 0x30a
    if scene.area_index == 8 and room == 10:
        return (12604, -8972, 6391), 0x15
    if scene.area_index == 6 and room == 10:
        return (16256, -1432, 7680), 0x183
    if native and scene.area_index in (2, 7):
        return native, flags
    seeds = [(r[1:4], r[4] & 0x7ff) for r in entries
             if r[4] & 0x800 and r[4] >> 12 == room-1]
    seeds.extend((tuple(round(v) for v in i.game_position), flags)
                 for i in scene.instances if i.scene == room and i.role != 'room' and not i.marker)
    if native:
        seeds.append((native, flags))
    solids = [tuple(i.game_position) for i in scene.instances
              if i.scene == room and i.role != 'room' and not i.marker]

    def clear(p):
        return min((max(abs(p[0]-s[0]), abs(p[2]-s[2])) for s in solids), default=9999)

    for seed, facing in seeds:
        # An object seed sits inside that object (a chest pins the player).
        # Take the nearest floor cell that is clear of every object.
        best = None
        for dx, dz in [(0, 0)] + [(a*r, b*r) for r in (256, 384, 512)
                                  for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1),
                                               (1, 1), (-1, 1), (1, -1), (-1, -1))]:
            floor = _floor(scene, (seed[0]+dx, seed[1], seed[2]+dz), room, 128, facing & 127)
            if not floor:
                continue
            (x, height, z), plane = floor
            if abs(height-seed[1]) > 700:
                continue
            score = (clear((x, height, z)) < 220, abs(dx)+abs(dz))
            if best is None or score < best[0]:
                best = score, (x, height-140, z), plane
        if best:
            return best[1], (facing & 0x780) | best[2]
    for row in entries:
        if row[4] & 0x800 and row[4] >> 12 == room-1:
            return row[1:4], row[4] & 0x7ff
    return None, flags


def custom_start(scene, entries, point, room, flags=0, plane=None):
    """Resolve the same coordinates, room and collision for dialog and F5."""
    floor = _floor(scene, point, room, preferred=plane)
    if floor:
        (x, height, z), lane = floor
        point = (x, point[1] if point[1] < height else height-140, z)
        plane = lane or None
    elif scene.planes or scene.area_index in (2, 7):
        raise ValueError(_tr('No walkable floor near this point. Choose a point on the collision surface.'))
    if room is not None:
        return room_arrival(entries, scene.area_index, room, point), point, None, (flags & 0x780) | (plane or 0)
    return outdoor_arrival(entries, scene.area_index, point, plane), point, plane, None


def object_start(scene, selected, entries):
    point = tuple(round(v) for v in selected.game_position)
    if isinstance(getattr(selected,'scene',None),int) and selected.scene > 0:
        arrival = room_arrival(entries, scene.area_index, selected.scene, point)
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
    build = scene.build_name
    if not versions_for(area, build):
        raise ValueError(_tr('This level is not available for testing on this disc.'))
    entries = arrivals_for(Path(panel.exe_path).read_bytes(), area)
    clone = panel.chunk == town_clone.CHUNK
    settings = panel.window()._theme_settings
    prefix = 'playtest' if build == 'us-retail' else f'playtest/{build}'
    key = f'{prefix}/{panel.chunk}/{area}/arrival'
    dialog = QDialog(panel)
    dialog.setWindowTitle(_tr('Test run'))
    form = QFormLayout(dialog)
    if build in LAYOUTS:
        form.addRow(_tr('Disc'), QLabel(LAYOUTS[build].serial))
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
    for value, label in choices(area, build):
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
    room = current_view if isinstance(current_view, int) else None
    if room is not None:
        form.addRow(_tr("Current interior"), QLabel(panel.view_box.currentText()))
    arrival.setCurrentIndex(saved if 0 <= saved < arrival.count() else default)
    original = arrival.currentIndex()
    selected = panel._instance(panel.viewer.selected)
    mode = QComboBox()
    mode.addItem(_tr('Arrival point'), 'entry')
    room_point, room_flags = (interior_start(scene, room, entries)
                              if room is not None else (None, 0))
    if room is not None:
        if not entries:
            raise ValueError(_tr('This room has no playable arrival table.'))
        mode.clear()
        if room_point:
            mode.addItem(_tr('Current interior'), 'interior')
    if (selected and selected.role != 'room' and entries and
            ((room is None and selected.scene is None and any(not r[4] & 0x800 for r in entries))
             or (room is not None and selected.scene == room))):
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
        if mode.currentData() != 'manual':
            return
        point = tuple(box.value() for box in boxes)
        try:
            number, *_ = custom_start(scene, entries, point, room, room_flags)
        except ValueError:
            return
        arrival.setCurrentIndex(number)

    def start_changed():
        kind = mode.currentData()
        arrival.setEnabled(bool(entries) and kind == 'entry')
        # Show only the section when the spawn coordinates come from the object.
        for i, (number, x, y, z, flags, name) in enumerate(entries):
            suffix = '' if kind != 'entry' else f'  ({x}, {y}, {z})'
            arrival.setItemText(i, f'#{number}  {name}{suffix}')
        for box in boxes:
            box.setEnabled(kind == 'manual')
        if kind == 'object':
            number, point, _ = object_start(scene, selected, entries)
            arrival.setCurrentIndex(number)
            show_point(point)
        elif kind == 'interior':
            arrival.setCurrentIndex(room_arrival(entries, area, room, room_point))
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
    if room is not None and not room_point:
        hint = QLabel(_tr('No automatic starting point for this interior. Select an object or enter coordinates on the floor.'))
        hint.setWordWrap(True)
        form.addRow(hint)
    elif entries and room is None:
        hint = QLabel(_tr('For outdoor starts, the editor matches the entrance to the collision plane of the object or coordinates.'))
        hint.setWordWrap(True)
        hint.setVisible(bool(scene.planes))
        form.addRow(hint)
    elif area in (INTRO, OUTRO):
        form.addRow(QLabel(_tr('This scene follows the original game script.')))
    tomba = _LAST[0] if build == 'us-retail' else test_state.State()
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
    if area != INTRO and build == 'us-retail':
        form.addRow(_tr('Tomba state'), line)
    elif area != INTRO:
        form.addRow(_tr('Tomba state'), QLabel(_tr('Default for this disc')))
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
        kind = mode.currentData()
        number, plane = arrival.currentIndex(), None
        position = tuple(box.value() for box in boxes) if kind != 'entry' else None
        interior_flags = room_flags if room is not None else None
        if kind in ('manual', 'object'):
            preferred = object_start(scene, selected, entries)[2] if kind == 'object' else None
            try:
                number, position, plane, interior_flags = custom_start(
                    scene, entries, position, room, room_flags, preferred)
            except ValueError as exc:
                QMessageBox.warning(dialog, _tr('Test run'), str(exc))
                continue
        settings.setValue(key, original if mode.currentData() != 'entry' else arrival.currentIndex())
        if build == 'us-retail':
            _LAST[0] = tomba
        dialog.deleteLater()
        interior = room-1 if room is not None else None
        panel._last_test_run = None
        panel._test_view = current_view
        panel._test_object = selected if mode.currentData() == 'object' else None
        return executable.resolve(), LevelRun(area, number, state.currentData(), clone,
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
                room = previous.interior+1 if previous.interior is not None else None
                number, point, plane, flags = custom_start(
                    panel.scene, entries, point, room, previous.interior_flags or 0, plane)
                selection = executable, replace(previous, arrival=number, position=point,
                                                plane=plane, interior_flags=flags)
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
        from gui.level import quick_start
        if os.name == 'nt' and window._theme_settings.value('playtest/quick', True, bool):
            try:
                video = quick_start.VideoPreferences(
                    executable, window._theme_settings.value('playtest/rememberVideo', True, bool),
                    panel.scene.build_name)
                executable, extra = quick_start.prepare(executable, cue, video)
            except (OSError, ValueError, configparser.Error) as exc:
                video = None
                message = _tr('Quick start is unavailable. Use your regular DuckStation settings and memory cards?')
                if QMessageBox.question(panel, _tr('Test run'), f'{exc}\n\n{message}',
                                        defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    work.cleanup()
                    return
        if not extra and panel.scene.build_name in LAYOUTS:
            extra = quick_start.boot_program(cue, panel.scene.build_name)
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
