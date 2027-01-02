"""Launch the current level from a temporary build of the open project."""

import os
import configparser
import shutil
import struct
import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QPoint, pyqtSignal
from PyQt6.QtGui import QVector3D
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from game.levels import town_clone
from game.objects import stopped_time
from game.playtest import test_state
from game.builds.run_layouts import SERIALS
from game.playtest.typical_state import typical
from game.playtest.level_run import (
    BOSSES,
    EXPERIMENTAL_STOPPED,
    INTRO,
    OUTRO,
    SCRIPTED,
    LevelRun,
    arrivals_for,
    outdoor_arrival,
    room_arrival,
    versions_for,
)
from gui.i18n import tr as _tr
from gui.level.playtest import quick_start
from gui.level.playtest import playtest_state
from gui.level.drawing.view_constants import UNIT_SCALE
from gui.level.scene.axes import view_point
from gui.level.scene.constants import TIME_STOPPED
from gui.level.playtest.start_picker import Figure, StartPicker

PICK = 2  # the window's result when it closes for a click in the level
CLICK_REACH = 400  # how far a clicked point may be from the floor it stands for, game units
_LAST = [test_state.State()]  # the last choice, kept for the session


class Choices(QWidget):
    """A few options in sight at once: radio buttons in a row, used the way a combo box is."""

    currentIndexChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._data = []
        self._group = QButtonGroup(self)
        self._group.idToggled.connect(lambda index, on: on and self.currentIndexChanged.emit(index))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(14)
        layout.addStretch()

    def addItem(self, text, data=None, about=''):
        button = QRadioButton(text.replace('&', '&&'), self)
        button.setToolTip(about)
        self._group.addButton(button, len(self._data))
        self._data.append(data)
        self.layout().insertWidget(len(self._data) - 1, button)
        if len(self._data) == 1:
            button.setChecked(True)

    def clear(self):
        for button in self._group.buttons():
            self._group.removeButton(button)
            button.setParent(None)
            button.deleteLater()
        self._data = []

    def currentIndex(self):
        return self._group.checkedId()

    def currentData(self):
        return self._data[self.currentIndex()] if self.currentIndex() >= 0 else None

    def currentText(self):
        button = self._group.checkedButton()
        return button.text().replace('&&', '&') if button else ''

    def setCurrentIndex(self, index):
        if self._group.button(index):
            self._group.button(index).setChecked(True)

    def findData(self, data):
        return self._data.index(data) if data in self._data else -1

    def count(self):
        return len(self._data)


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
        dx, dz = x - point[0], z - point[2]
        if max(abs(dx), abs(dz)) > reach:
            continue
        number = entry.index + 1
        score = dx * dx + dz * dz + (height - point[1] - 140) ** 2 * 0.1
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
        return (13495, -12236, 16336), 0x30A
    if scene.area_index == 8 and room == 10:
        return (12604, -8972, 6391), 0x15
    if scene.area_index == 6 and room == 10:
        return (16256, -1432, 7680), 0x183
    if native and scene.area_index in (2, 7):
        return native, flags
    seeds = [(r[1:4], r[4] & 0x7FF) for r in entries if r[4] & 0x800 and r[4] >> 12 == room - 1]
    seeds.extend(
        (tuple(round(v) for v in i.game_position), flags)
        for i in scene.instances
        if i.scene == room and i.role != 'room' and not i.marker
    )
    if native:
        seeds.append((native, flags))
    solids = [
        tuple(i.game_position)
        for i in scene.instances
        if i.scene == room and i.role != 'room' and not i.marker
    ]

    def clear(p):
        return min((max(abs(p[0] - s[0]), abs(p[2] - s[2])) for s in solids), default=9999)

    for seed, facing in seeds:
        # An object seed is inside that object (a chest blocks the player), so the nearest floor
        # cell without objects is used.
        best = None
        for dx, dz in [(0, 0)] + [
            (a * r, b * r)
            for r in (256, 384, 512)
            for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1))
        ]:
            floor = _floor(scene, (seed[0] + dx, seed[1], seed[2] + dz), room, 128, facing & 127)
            if not floor:
                continue
            (x, height, z), plane = floor
            if abs(height - seed[1]) > 700:
                continue
            score = (clear((x, height, z)) < 220, abs(dx) + abs(dz))
            if best is None or score < best[0]:
                best = score, (x, height - 140, z), plane
        if best:
            return best[1], (facing & 0x780) | best[2]
    for row in entries:
        if row[4] & 0x800 and row[4] >> 12 == room - 1:
            return row[1:4], row[4] & 0x7FF
    return None, flags


def clicked_start(scene, point, room=None):
    """Tomba's position on the floor nearest to a clicked point (game axes)."""
    if not scene.planes and scene.area_index not in (2, 7):
        return point[0], point[1] - 140, point[2]
    floor = _floor(scene, (point[0], point[1] - 140, point[2]), room, CLICK_REACH)
    if floor is None or abs(floor[0][1] - point[1]) > CLICK_REACH:
        raise ValueError(_tr('No walkable floor near this point. Choose a point on the collision surface.'))
    x, height, z = floor[0]
    return x, height - 140, z


def _table(scene, point, part=None):
    """The placement table of the section `point` (game axes) is in, or None."""
    find = getattr(scene, 'placement_table_at', None)
    table = find(np.array(view_point(point), dtype=float), part) if find is not None else None
    if table is not None and scene.progress == TIME_STOPPED:
        if not stopped_time.record_used(scene.area_index, table):
            raise ValueError(_tr('This part of the level is closed while time is stopped.'))
    return table


def custom_start(scene, entries, point, room, flags=0, plane=None, part=None):
    """Resolve the same coordinates, room and collision for dialog and F5. `part`: the part of the
    Area view they are in, if known."""
    floor = _floor(scene, point, room, preferred=plane)
    if floor:
        (x, height, z), lane = floor
        point = (x, point[1] if point[1] < height else height - 140, z)
        plane = lane or None
    elif scene.planes or scene.area_index in (2, 7):
        raise ValueError(_tr('No walkable floor near this point. Choose a point on the collision surface.'))
    if room is not None:
        return (
            room_arrival(entries, scene.area_index, room, point),
            point,
            None,
            (flags & 0x780) | (plane or 0),
        )
    table = _table(scene, point, part)
    return outdoor_arrival(entries, scene.area_index, point, plane, table), point, plane, None


def object_start(scene, selected, entries):
    point = tuple(round(v) for v in selected.game_position)
    if isinstance(getattr(selected, 'scene', None), int) and selected.scene > 0:
        arrival = room_arrival(entries, scene.area_index, selected.scene, point)
        return arrival, point, None
    record = selected.pickup
    plane = None
    if scene.planes and record is not None and not scene.can_rotate_pickup(record):
        if 1 <= record.plane <= 127:
            plane = record.plane
    plane = plane or collision_plane(scene, point)
    table = _table(scene, point, getattr(selected, 'area_part', None))
    return outdoor_arrival(entries, scene.area_index, point, plane, table), point, plane


def options(panel):
    """Ask how to run the level: (DuckStation, LevelRun), or None."""
    figure = Figure(panel.viewer) if hasattr(panel.viewer, 'surface_point') else None
    try:
        return _options(panel, figure)
    finally:
        if figure is not None:
            figure.remove()


def _beside(dialog, viewer, position):
    """Move the window to the side where it does not cover Tomba, if there is one."""
    point = QVector3D(*view_point(position)) / UNIT_SCALE
    at = viewer._model_view_projection().map(point)
    spot = viewer.mapToGlobal(
        QPoint(round((at.x() + 1) / 2 * viewer.width()), round((1 - at.y()) / 2 * viewer.height()))
    )
    frame = dialog.frameGeometry()
    if not frame.adjusted(-60, -60, 60, 60).contains(spot):
        return
    screen = viewer.screen().availableGeometry()
    left = spot.x() - screen.left() > screen.right() - spot.x()
    dialog.move(screen.left() if left else screen.right() - frame.width(), frame.top())


def _options(panel, figure):
    scene = panel.scene
    area = scene.area_index
    build = scene.build_name
    if not versions_for(area, build):
        raise ValueError(_tr('This level is not available for testing on this disc.'))
    entries = arrivals_for(Path(panel.exe_path).read_bytes(), area)
    clone = panel.chunk == panel.linked_clone
    made = None if clone else panel.new_levels.get(panel.chunk)
    settings = panel.window()._theme_settings
    prefix = 'playtest' if build == 'us-retail' else f'playtest/{build}'
    key = f'{prefix}/{panel.chunk}/{area}/arrival'
    dialog = QDialog(panel)
    dialog.setWindowTitle(_tr('Test run'))
    outer = QVBoxLayout(dialog)
    columns = QHBoxLayout()
    outer.addLayout(columns, 1)
    options_side = QWidget()
    form = QFormLayout(options_side)
    columns.addWidget(options_side)
    form.addRow(_tr('Disc'), QLabel(SERIALS[build]))
    version = panel.level_version
    level = panel.levels[panel.chunk, version]
    form.addRow(_tr('Level'), QLabel(level))
    form.addRow(QLabel(_tr('Press F5 in this level to run again with your latest edits.')))
    path = QLineEdit(settings.value('playtest/duckstation', '', str))
    path.setMinimumWidth(310)
    browse = QPushButton(_tr('Browse…'))

    def choose():
        selected, _ = QFileDialog.getOpenFileName(
            dialog, _tr('Locate DuckStation'), path.text(), _tr('Executable (*.exe);;All files (*)')
        )
        if selected:
            path.setText(selected)

    browse.clicked.connect(choose)
    location = QHBoxLayout()
    location.addWidget(path)
    location.addWidget(browse)
    form.addRow('DuckStation', location)
    if quick_start.AVAILABLE:
        quick = QCheckBox(_tr('Quick start • accelerated disc reads'))
        quick.setChecked(settings.value('playtest/quick', True, bool))
        form.addRow(quick)
        remember_video = QCheckBox(_tr('Remember graphics changes between test runs'))
        remember_video.setChecked(settings.value('playtest/rememberVideo', True, bool))
        remember_video.setEnabled(quick.isChecked())
        quick.toggled.connect(remember_video.setEnabled)
        remember_video.setToolTip(_tr("Untick and run once to use your DuckStation graphics "
                                      "settings again."))
        form.addRow(remember_video)
        info = QLabel(
            _tr(
                'Quick start uses your DuckStation and Tomba 2 graphics settings. '
                'Test changes stay separate and memory cards are off.'
            )
        )
        info.setWordWrap(True)
        form.addRow(info)
    arrival = QComboBox()
    for number, x, y, z, flags, name in entries:
        arrival.addItem(f'#{number}  {name}  ({x}, {y}, {z})')
    if not entries:
        arrival.addItem(_tr('Scripted entrance'))
    default = town_clone.linked_arrival(Path(panel.overlay_for_area(6)).read_bytes()) if clone else 0
    if made:
        # A scripted entrance may need a door or a cart the level does not have.
        plain = [e[0] for e in entries if e[0] not in SCRIPTED.get(area, ())]
        default = min(made.arrivals, default=plain[0] if plain else 0)
    if version == 2 and area in EXPERIMENTAL_STOPPED:
        key += '_experimental'
        default = EXPERIMENTAL_STOPPED[area]
        form.addRow(QLabel(_tr('Forced time stop. Some effects and characters may remain active.')))
    elif version == 2 and not made and area in stopped_time.ENTRANCES:
        key += '_stopped'
        default = stopped_time.ENTRANCES[area]
        for number, *_ in entries:
            arrival.model().item(number).setEnabled(stopped_time.arrival_used(area, number))
    saved = settings.value(key, default, int)
    current_view = panel.view_box.currentData()
    room = current_view if isinstance(current_view, int) else None
    part = current_view[1] if isinstance(current_view, tuple) and current_view[0] == 'part' else None
    if room is not None:
        form.addRow(_tr("Current interior"), QLabel(panel.view_box.currentText()))
    arrival.setCurrentIndex(saved if 0 <= saved < arrival.count() else default)
    original = arrival.currentIndex()
    selected = panel._instance(panel.viewer.selected)
    mode = Choices()
    mode.addItem(_tr('Arrival point'), 'entry')
    room_point, room_flags = interior_start(scene, room, entries) if room is not None else (None, 0)
    if room is not None:
        if not entries:
            raise ValueError(_tr('This room has no playable arrival table.'))
        mode.clear()
        if room_point:
            mode.addItem(_tr('Current interior'), 'interior')
    if (
        selected
        and selected.role != 'room'
        and entries
        and (
            (room is None and selected.scene is None and any(not r[4] & 0x800 for r in entries))
            or (room is not None and selected.scene == room)
        )
    ):
        mode.addItem(_tr('Selected object'), 'object', selected.label)
    if entries:
        mode.addItem(_tr('Custom coordinates'), 'manual')
        form.addRow(_tr('Start at'), mode)
    form.addRow(_tr('Arrival point:'), arrival)
    layout = QHBoxLayout()
    boxes = []
    for axis in 'XYZ':
        box = QSpinBox()
        box.setRange(-32768, 32767)
        box.setPrefix(axis + '  ')
        box.setEnabled(False)
        layout.addWidget(box)
        boxes.append(box)
    if figure is not None and entries:
        pick = QPushButton(_tr('Pick in the level'))
        pick.setToolTip(_tr('Click the place in the level where Tomba should start.'))
        pick.setAutoDefault(False)  # Enter in a box is not a click on it
        pick.clicked.connect(lambda: dialog.done(PICK))
        layout.addWidget(pick)
    manual = None  # the custom coordinates, kept while another start is chosen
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
            number, point, *_ = custom_start(scene, entries, point, room, room_flags, part=part)
        except ValueError:
            if figure is not None:
                figure.remove()
            return
        arrival.setCurrentIndex(number)
        if figure is not None:
            figure.show(point, room)

    def keep_manual():
        nonlocal manual
        if mode.currentData() == 'manual':
            manual = tuple(box.value() for box in boxes)

    def place(clicked):
        """A click in the level: the custom coordinates become the floor there."""
        point = clicked_start(scene, clicked, room)
        custom_start(scene, entries, point, room, room_flags, part=part)
        show_point(point)
        manual_plane()

    def start_changed():
        kind = mode.currentData()
        arrival.setEnabled(bool(entries) and kind == 'entry')
        # Show only the section when the spawn coordinates come from the object.
        for i, (number, x, y, z, flags, name) in enumerate(entries):
            suffix = '' if kind != 'entry' else f'  ({x}, {y}, {z})'
            arrival.setItemText(i, f'#{number}  {name}{suffix}')
        for box in boxes:
            box.setEnabled(kind == 'manual')
        if figure is not None and kind != 'manual':
            figure.remove()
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
            if manual is not None:
                show_point(manual)
            manual_plane()

    for box in boxes:
        box.valueChanged.connect(keep_manual)
        box.editingFinished.connect(manual_plane)
    mode.currentIndexChanged.connect(start_changed)
    arrival.currentIndexChanged.connect(entry_changed)
    start_changed()
    if room is not None and not room_point:
        hint = QLabel(
            _tr(
                'No automatic starting point for this interior. Select an object or enter coordinates on the floor.'
            )
        )
        hint.setWordWrap(True)
        form.addRow(hint)
    elif entries and room is None:
        hint = QLabel(
            _tr(
                'For outdoor starts, the editor matches the entrance to the collision plane of the object or coordinates.'
            )
        )
        hint.setWordWrap(True)
        hint.setVisible(bool(scene.planes))
        form.addRow(hint)
    elif area in (INTRO, OUTRO):
        form.addRow(QLabel(_tr('This scene follows the original game script.')))
    skip_boss = None
    if area in BOSSES:
        skip_boss = QCheckBox(_tr("Skip the boss's intro dialogue"))
        skip_boss.setChecked(settings.value('playtest/skipBossIntro', False, bool))
        skip_boss.setToolTip(
            _tr('The fight starts at once, as when Tomba comes back after losing it. '
                'The Pig Bag of this boss is already used.')
        )
        form.addRow(skip_boss)
    tomba = _LAST[0] if test_state.supported() else test_state.State()
    state_panel = None
    if area != INTRO and test_state.supported():
        # Next to the options, not in a separate window.
        state_panel = playtest_state.StatePanel(panel.exe_path, tomba, typical(area, version))
        state_panel.setMinimumWidth(380)
        columns.addWidget(state_panel, 1)
    elif area != INTRO:
        form.addRow(_tr('Tomba state'), QLabel(_tr('Default for this disc')))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    buttons.addButton(_tr('Test run'), QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    outer.addWidget(buttons)
    if state_panel is not None:
        dialog.resize(940, 680)
    while code := dialog.exec():
        if code == PICK:
            mode.setCurrentIndex(mode.findData('manual'))
            StartPicker(panel.viewer, place).run()
            if manual is not None:
                _beside(dialog, panel.viewer, manual)
            continue
        executable = Path(path.text().strip().strip('"'))
        if not executable.is_file() or (os.name == 'nt' and executable.suffix.lower() != '.exe'):
            QMessageBox.information(panel, dialog.windowTitle(), _tr('Choose the DuckStation executable.'))
            continue
        settings.setValue('playtest/duckstation', str(executable.resolve()))
        if quick_start.AVAILABLE:
            settings.setValue('playtest/quick', quick.isChecked())
            settings.setValue('playtest/rememberVideo', remember_video.isChecked())
        if skip_boss is not None:
            settings.setValue('playtest/skipBossIntro', skip_boss.isChecked())
        kind = mode.currentData()
        number, plane = arrival.currentIndex(), None
        position = tuple(box.value() for box in boxes) if kind != 'entry' else None
        interior_flags = room_flags if room is not None else None
        if kind in ('manual', 'object'):
            preferred = object_start(scene, selected, entries)[2] if kind == 'object' else None
            try:
                number, position, plane, interior_flags = custom_start(
                    scene, entries, position, room, room_flags, preferred,
                    getattr(selected, 'area_part', None) if kind == 'object' else part,
                )
            except ValueError as exc:
                QMessageBox.warning(dialog, _tr('Test run'), str(exc))
                continue
        settings.setValue(key, original if mode.currentData() != 'entry' else arrival.currentIndex())
        if state_panel is not None:
            tomba = _LAST[0] = state_panel.result()
        dialog.deleteLater()
        interior = room - 1 if room is not None else None
        panel._last_test_run = None
        panel._test_view = current_view
        panel._test_object = selected if mode.currentData() == 'object' else None
        return executable.resolve(), LevelRun(
            area,
            number,
            version,
            clone,
            position,
            tomba if area != INTRO else None,
            plane,
            interior,
            interior_flags,
            panel.chunk if made else None,
            skip_boss is not None and skip_boss.isChecked(),
        )
    dialog.deleteLater()


def _cleanup(process, work, video=None, disc=None):
    process.wait()
    if disc is not None:
        disc.close()  # an open view of the file would keep the folder
    try:
        if video is not None:
            from PyQt6.QtCore import QSettings

            video.save(Path(work.name) / quick_start.FOLDER, QSettings('Tomba2Edit', 'Tomba2Edit'))
    except (OSError, configparser.Error, ValueError) as exc:
        print(f'Could not remember test graphics: {exc}')
    finally:
        work.cleanup()


class _Folder:
    """A temporary folder. Python's own tries again and again while the emulator still has a file of it open."""

    def __init__(self):
        self.name = tempfile.mkdtemp(prefix='Tomba2Test-')

    def cleanup(self):
        shutil.rmtree(self.name, ignore_errors=True)


def live_reload(panel):
    """Update the running test, or start one if there is none."""
    if not panel.scene or panel._loading:
        QMessageBox.information(panel, _tr('Live Reload'), _tr('Load a level in the Level Editor first.'))
        return
    if not panel.viewer.test_action.isEnabled():
        return
    session = getattr(panel, '_live_session', None)
    if session and session.alive() and session.project == str(panel.window().dat_file):
        update(panel, session)
        return
    process = getattr(panel, '_test_process', None)
    if process is not None and process.poll() is None:
        QMessageBox.information(
            panel, _tr('Live Reload'),
            _tr('This test is not linked to the open project. Live Reload needs a test started with Quick start.'),
        )
        return
    launch(panel, repeat=True)


def update(panel, session):
    """Put the project's changes into the running test."""
    from gui.level.playtest import live

    window = panel.window()
    result = problem = None

    def compare(files, source, voice):
        nonlocal result, problem
        try:
            if os.path.normcase(source) != os.path.normcase(session.source):
                raise live.NeedsRestart(_tr('The test was made from another disc.'))
            result = session.update(dict(files), _sectors(voice), dict(window.movie_panel.replaced))
        except (OSError, ValueError, struct.error) as error:
            problem = error
        return True

    panel.viewer.test_action.setEnabled(False)
    work = _Folder()
    try:
        target = str(Path(work.name) / 'Playtest.bin')
        window.export_bin(test_run=session.selection[1], target=target, test_ready=compare)
    finally:
        work.cleanup()
        panel.viewer.test_action.setEnabled(bool(panel.scene and not panel._loading))
    if result is not None:
        window.statusBar().showMessage(result.message(), 10000)
        panel.viewer.show_status(result.message(), done=True)
    elif isinstance(problem, live.Busy):
        QMessageBox.information(panel, _tr('Live Reload'), str(problem))
    elif problem is not None:
        text = _tr('The running test was not changed. F5 starts a new test with all changes.')
        QMessageBox.warning(panel, _tr('Live Reload'), f'{problem}\n\n{text}')


def _sectors(voice):
    return dict(voice.sectors) if voice else {}


def launch(panel, *, repeat=False):
    from gui.level.playtest import live, live_disc

    window = panel.window()
    work = disc = None
    built = {}
    quick = quick_start.AVAILABLE and window._theme_settings.value('playtest/quick', True, bool)

    def prepare_test(files, source, voice):
        built.update(files=dict(files), source=source, sectors=_sectors(voice))
        if quick:
            live.prepare(files, selection[1], lambda name: live_disc.read_file(source, name))
        return False

    try:
        selection = getattr(panel, '_last_test_run', None) if repeat else None
        if selection and getattr(panel, '_test_view', None) != panel.view_box.currentData():
            selection = None
        selected = getattr(panel, '_test_object', None)
        if selection and selected is not None:
            if panel._instance(selected.index) is selected:
                from dataclasses import replace

                executable, previous = selection
                entries = arrivals_for(Path(panel.exe_path).read_bytes(), previous.area)
                number, point, plane = object_start(panel.scene, selected, entries)
                room = previous.interior + 1 if previous.interior is not None else None
                number, point, plane, flags = custom_start(
                    panel.scene, entries, point, room, previous.interior_flags or 0, plane,
                    getattr(selected, 'area_part', None),
                )
                selection = executable, replace(
                    previous, arrival=number, position=point, plane=plane, interior_flags=flags
                )
            else:
                selection = None
        if not selection or not selection[0].is_file():
            selection = options(panel)
        if not selection:
            return
        executable, run = selection
        panel.viewer.test_action.setEnabled(False)
        work = _Folder()
        target = str(Path(work.name) / 'Playtest.bin')
        cue = window.export_bin(test_run=run, target=target, test_ready=prepare_test)
        if not cue:
            work.cleanup()
            return
        extra = []
        video = None
        port = None
        if quick:
            try:
                video = quick_start.VideoPreferences(
                    executable,
                    window._theme_settings.value('playtest/rememberVideo', True, bool),
                    panel.scene.build_name,
                )
                port = live.local_port()
                executable, extra = quick_start.prepare(executable, cue, video, live_port=port)
            except (OSError, ValueError, configparser.Error) as exc:
                port = None
                video = None
                message = _tr(
                    'Quick start is unavailable. Use your regular DuckStation settings and memory cards?'
                )
                if (
                    QMessageBox.question(
                        panel,
                        _tr('Test run'),
                        f'{exc}\n\n{message}',
                        defaultButton=QMessageBox.StandardButton.No,
                    )
                    != QMessageBox.StandardButton.Yes
                ):
                    work.cleanup()
                    return
        if not extra:
            extra = quick_start.boot_program(cue, panel.scene.build_name)
        if port:
            disc = live_disc.Disc(Path(cue).with_suffix('.bin'))
            session = live.Session(
                None, port, str(window.dat_file), built['source'], selection, built['files'],
                built['sectors'], dict(window.movie_panel.replaced), disc,
            )
        process = subprocess.Popen(
            [str(executable), '-batch', '-fastboot', *extra, cue],
            cwd=executable.parent,
            env=quick_start.environment(cue) if port else None,
        )
        panel._last_test_run = selection
        panel._test_process = process
        panel._live_session = None
        if port:
            session.process = process
            panel._live_session = session
        threading.Thread(target=_cleanup, args=(process, work, video, disc), daemon=True).start()
        panel.viewer.show_status(_tr('Test run started in DuckStation.'), done=True)
    except (ValueError, OSError) as exc:
        if disc is not None:
            disc.close()
        if work is not None:
            work.cleanup()
        QMessageBox.warning(panel, _tr('Test run'), str(exc))
    finally:
        panel.viewer.test_action.setEnabled(bool(panel.scene and not panel._loading))
