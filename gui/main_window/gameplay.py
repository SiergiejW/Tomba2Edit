"""Gameplay editors backed by the working project files."""

from pathlib import Path
import struct

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QValidator
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from formats.archive import repacker
from game.characters import character_swap as swap
from game.levels import minigame_levels
from game.playtest import gameplay_settings as settings
from gui.i18n import N_, tr as _tr
from game.characters import body_parts, costumes

GAMES = (
    (N_('Trolley'), settings.TROLLEY, N_('The trolley race and the five Seeds of Strength along its track.')),
    (
        N_('Kujara Washing'),
        settings.KUJARA,
        N_(
            "Throw all six Kujara into the holes before the machine stops. The washing man's "
            "text still has \"90 Seconds\"; change it in the text editor."
        ),
    ),
    (
        N_('Berry Nuts'),
        settings.BERRY,
        N_(
            "One field with two goals: Tiny Mouse's quest first, then the harvest record. The "
            "mice's text still has the old numbers; change it in the text editor."
        ),
    ),
)
PLAYER = (N_('Movement'), settings.MOVEMENT, settings.PROFILE_ABOUT)


def _note(text):
    """A visible description, quieter than the setting it explains."""
    label = QLabel(text)
    label.setWordWrap(True)
    palette = label.palette()
    ink, paper = palette.windowText().color(), palette.window().color()
    # A style sheet: the themes' own one would win over a palette.
    label.setStyleSheet(
        'color: %s'
        % QColor(*(round(0.62 * a + 0.38 * b) for a, b in zip(ink.getRgb()[:3], paper.getRgb()[:3]))).name()
    )
    return label


class TimeBox(QSpinBox):
    """A time in frames, written the way the game's clock shows it."""

    def __init__(self):
        super().__init__()
        self.setSingleStep(settings.FPS)

    def textFromValue(self, value):
        return settings.time_text(value)

    def valueFromText(self, text):
        frames = settings.time_frames(text)
        return self.value() if frames is None else frames

    def validate(self, text, at):
        frames = settings.time_frames(text)
        good = frames is not None and self.minimum() <= frames <= self.maximum()
        return QValidator.State.Acceptable if good else QValidator.State.Intermediate, text, at


def settings_dialog(parent, spec, values):
    title, fields, hint = spec
    dialog = QDialog(parent)
    dialog.setWindowTitle(_tr(title))
    layout = QVBoxLayout(dialog)
    label = QLabel(_tr(hint))
    label.setWordWrap(True)
    layout.addWidget(label)
    boxes = []
    for field, value in zip(fields, values):
        box = TimeBox() if field.time else QSpinBox()
        box.setRange(field.low, field.high)
        box.setValue(value)
        box.setAccessibleName(_tr(field.name))
        about = f'{_tr(field.about)}\n' if field.about else ''
        box.setToolTip(
            about
            + _tr('Default {0}, from {1} to {2}').format(
                *(settings.time_text(n) if field.time else n for n in (field.default, field.low, field.high))
            )
        )
        boxes.append(box)

    def form(container, count):
        rows = QGridLayout()
        rows.setVerticalSpacing(2)
        rows.setColumnStretch(0, 1)
        for i, (field, box) in enumerate(zip(fields[:count], boxes)):
            name = QLabel(_tr(field.name))
            name.setBuddy(box)
            rows.addWidget(name, 3 * i, 0)
            rows.addWidget(box, 3 * i, 1)
            rows.addWidget(_note(_tr(field.about)), 3 * i + 1, 0, 1, 2)
            rows.setRowMinimumHeight(3 * i + 2, 8)
        container.addLayout(rows)
        container.addStretch()

    def grid(container, columns, rows, start):
        """`columns` are (name, description); the descriptions stand under the table."""
        table = QGridLayout()
        for j, (name, _about) in enumerate(columns, 1):
            table.addWidget(QLabel(_tr(name)), 0, j)
        for i, name in enumerate(rows, 1):
            table.addWidget(QLabel(name), i, 0)
            for j in range(1, len(columns) + 1):
                table.addWidget(boxes[start], i, j)
                start += 1
        container.addLayout(table)
        notes = QGridLayout()
        notes.setColumnStretch(1, 1)
        for i, (name, about) in enumerate(columns):
            notes.addWidget(QLabel(_tr(name)), i, 0, Qt.AlignmentFlag.AlignTop)
            notes.addWidget(_note(_tr(about)), i, 1)
        container.addLayout(notes)
        container.addStretch()

    columns = lambda start, count: [
        (field.name.split(' · ')[-1], field.about) for field in fields[start : start + count]
    ]
    if fields == settings.TROLLEY:
        tabs = QTabWidget()
        layout.addWidget(tabs)
        race, seeds = QWidget(), QWidget()
        tabs.addTab(race, _tr('Race'))
        tabs.addTab(seeds, _tr('Seeds of Strength'))
        form(QVBoxLayout(race), 6)
        grid(QVBoxLayout(seeds), columns(6, 4), [_tr('Seed {0}').format(i) for i in range(1, 6)], 6)
    elif fields == settings.MOVEMENT:
        grid(layout, columns(0, 4), [_tr(name) for name in settings.PROFILES], 0)
    elif fields == settings.KUJARA_LEVELS:
        grid(
            layout,
            columns(0, len(settings.WASHING_COLUMNS)),
            [_tr('Level {0}').format(i) for i in range(1, minigame_levels.LEVELS + 1)],
            0,
        )
    else:
        form(layout, len(fields))
    standard = QDialogButtonBox.StandardButton
    buttons = QDialogButtonBox(standard.Apply | standard.Cancel | standard.RestoreDefaults)
    buttons.button(standard.Apply).clicked.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)

    def reset():
        for box, field in zip(boxes, fields):
            box.setValue(field.default)

    buttons.button(standard.RestoreDefaults).clicked.connect(reset)
    layout.addWidget(buttons)
    dialog.setMinimumWidth(520)
    if dialog.exec():
        return [box.value() for box in boxes]


def edit(window, spec):
    title, fields, hint = spec
    panel = window.level_panel
    try:
        if not window.dat_file or not panel.main_path:
            raise ValueError(_tr('Open a game or project first.'))
        fields = settings.available(fields, Path(panel.main_path).read_bytes())
        paths = {settings.MAIN: Path(panel.main_path)}
        for name in {field.file for field in fields} - paths.keys():
            path = window.bin_file_path(name)
            if not path:
                raise ValueError(f'{name} is missing.')
            paths[name] = Path(path)
        files = {name: path.read_bytes() for name, path in paths.items()}
        before = settings.read(fields, files)
        values = settings_dialog(window, (title, fields, hint), before)
        if values is None or before == values or not panel.apply_changes():
            return
        files = {name: path.read_bytes() for name, path in paths.items()}
        if settings.read(fields, files) != before:
            raise ValueError(_tr('Settings changed. Reopen this dialog.'))
        changed = settings.patch(fields, files, values)
        panel._write_placement_files({str(paths[n]): data for n, data in changed.items()})
        panel._placement_files.update(changed)
        panel._scene_memory_cache.clear()
        window.statusBar().showMessage(
            _tr('Gameplay settings applied. Save the project to keep them.'), 10000
        )
    except (ValueError, OSError, struct.error) as error:
        QMessageBox.warning(window, _tr(title), str(error))


class MainCharacter(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for title, action in [
            ('Swap character…', owner.open_character_swap),
            ('Movement…', lambda: edit(owner, PLAYER)),
            ('Refresh', self.refresh),
        ]:
            button = QPushButton(_tr(title))
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch()
        self.status = QLabel()
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [_tr(n) for n in ('Appearance', 'Installed model', 'Skeleton', 'Changes')]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.details = QTableWidget(0, 6)
        self.details.setHorizontalHeaderLabels(
            [_tr(n) for n in ('Model group', 'Bone', 'Parent', 'X', 'Y', 'Z')]
        )
        self.details.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.details.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.details.verticalHeader().hide()
        left = QSplitter(Qt.Orientation.Vertical)
        left.addWidget(self.table)
        left.addWidget(self.details)
        left.setSizes([400, 300])

        from formats.models.smst_viewer import SMSTViewer

        self.viewer = SMSTViewer(self)
        self.clip_box = QComboBox()
        self.clip_box.currentIndexChanged.connect(lambda *_: self.show_preview(keep_view=True))
        self.play = QCheckBox(_tr('Play', 'animation preview'))
        self.play.setChecked(True)
        self.play.toggled.connect(self._sync_timer)
        controls = QHBoxLayout()
        controls.addWidget(QLabel(_tr('Animation')))
        controls.addWidget(self.clip_box, 1)
        controls.addWidget(self.play)
        self.preview_note = QLabel()
        self.preview_note.setWordWrap(True)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(controls)
        rl.addWidget(self.viewer, 1)
        rl.addWidget(self.preview_note)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([620, 700])
        layout.addWidget(split, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._step)
        self.bones = {}
        self.models = {}
        self._anim = None  # (anmp, bank) of the files last read
        self._vram = None  # (key, bytes, index image)
        self._frames = self._pivots = self._loop = None
        self._tick = 0
        self.table.currentCellChanged.connect(self.show_bones)
        self.table.currentCellChanged.connect(lambda *_: self.show_preview())

    def show_bones(self, slot, *_):
        self.details.setRowCount(0)
        if slot not in self.bones:
            return
        for index, row in enumerate(self.bones[slot]):
            self.details.insertRow(index)
            group = costumes.COSTUMES[slot].group_of(index)
            for column, value in enumerate((group, index, *row)):
                self.details.setItem(index, column, QTableWidgetItem(str(value)))

    # --- 3D preview -----------------------------------------------------

    def _load_art(self, paths):
        """Animations and resident VRAM, read again only when the files change."""
        key = tuple(
            (p.stat().st_mtime_ns, p.stat().st_size) for p in (paths['idx'], paths['dat'], paths['img'])
        )
        if self._vram is None or self._vram[0] != key:
            from psx.vram_viewer import vram_index_image

            vram = bytes(body_parts.resident(paths['idx'], paths['img'], paths['dat'])[0])
            self._vram = (key, vram, vram_index_image(vram))
            exe = paths['exe'].read_bytes()
            self._anim = swap.tomba_animations(exe, paths['dat'].read_bytes(), paths['idx'].read_bytes())
            current = self.clip_box.currentData()
            self.clip_box.blockSignals(True)
            self.clip_box.clear()
            for clip in self._anim[1].clips:
                self.clip_box.addItem(f"0x{clip.id:02X}  {clip.name or ''}".rstrip(), clip.id)
            at = self.clip_box.findData(current if current is not None else 2)
            self.clip_box.setCurrentIndex(max(at, 0))
            self.clip_box.blockSignals(False)
        return self._anim

    def show_preview(self, keep_view=False):
        slot = self.table.currentRow()
        if slot not in self.bones or slot not in self.models:
            return
        try:
            anmp, bank = self._load_art(self.owner._swap_paths())
            clip = next((c for c in bank.clips if c.id == self.clip_box.currentData()), None)
            result = swap.posed(
                self.models[slot], costumes.COSTUMES[slot], [tuple(r) for r in self.bones[slot]], anmp, clip
            )
        except Exception as error:
            self.timer.stop()
            self.preview_note.setText(_tr('Cannot preview this: {0}').format(error))
            return
        viewer = self.viewer
        viewer.set_vram(self._vram[1], self._vram[2])
        first = viewer.model_data is None
        viewer.model_data = result['model']
        viewer.hidden_groups = set(result['hidden'])
        viewer.pose_first_group = 0
        viewer.pose_spares = dict(result['spares'])
        viewer.prepare_buffers()
        viewer.set_pose(result['frames'][0], result['pivots'])
        if first or not keep_view:
            viewer.frame_model()
        self._frames, self._pivots, self._loop = result['frames'], result['pivots'], result['loop']
        self._tick = 0
        self.preview_note.setText(_tr(costumes.COSTUMES[slot].name) + '\n' + self._clip_evidence(clip))
        self._sync_timer()

    @staticmethod
    def _clip_evidence(clip):
        """The game's routines that start this animation with a constant number, listed without
        guessing the animation's name from them.
        """
        from game.native_code import code_index

        who = code_index.tomba_animation_users().get(clip.id if clip else -1)
        if not who:
            return _tr(
                "No routine uses this animation's number as a constant. The game selects it with "
                "a variable or a table."
            )
        named = sorted(n for n in who if not n.startswith('FUN_'))
        unnamed = len(who) - len(named)
        text = _tr('Started by: ') + ', '.join(named[:6]) + (', ...' if len(named) > 6 else '')
        if unnamed:
            text += (
                _tr(' (+{0} unnamed routines)').format(unnamed)
                if named
                else _tr('{0} unnamed routines').format(unnamed)
            )
        return text

    def _sync_timer(self, *_):
        if self.play.isChecked() and self._frames and len(self._frames) > 1 and self.isVisible():
            self.timer.start()
        else:
            self.timer.stop()

    def _step(self):
        self._tick += 1
        if self._tick >= len(self._frames):
            self._tick = self._loop if self._loop is not None else 0
        self.viewer.set_pose(self._frames[self._tick], self._pivots)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def refresh(self):
        selected = self.table.currentRow()
        self.bones.clear()
        self.models.clear()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        try:
            paths = self.owner._swap_paths()
            exe = paths['exe'].read_bytes()
            ranges = repacker.parse_idx_bytes(paths['idx'].read_bytes())[costumes.SYSTEM_CHUNK][
                'trail_ranges'
            ]
            self.status.setText(
                _tr(
                    'Compared with the original game. Select an appearance to inspect its bones. Shared skeletons change together.'
                )
            )
            tree = swap.skeleton_tree
            with paths['dat'].open('rb') as dat:
                for costume in costumes.COSTUMES:
                    slot = costume.slot
                    start, end = ranges[slot]
                    dat.seek(start)
                    model = dat.read(end - start)
                    offset = costumes.exe_at(costume.table)
                    bones = tree.read_table(exe, offset, costume.bones)
                    changes = []
                    self.bones[slot] = bones
                    self.models[slot] = model
                    body, skeleton = settings.costume_changes(
                        slot, model, exe[offset : offset + tree.RECORD * costume.bones]
                    )
                    if body:
                        changes.append(_tr('Model'))
                    if skeleton:
                        changes.append(_tr('Skeleton'))
                    self.table.insertRow(slot)
                    row = (
                        _tr(costume.name),
                        f'{len(model):,} bytes',
                        f'{len(bones)} bones · {costume.table:08X}',
                        ', '.join(changes) or _tr('Original'),
                    )
                    for column, value in enumerate(row):
                        self.table.setItem(slot, column, QTableWidgetItem(value))
            self.table.blockSignals(False)
            self.table.setCurrentCell(max(0, selected), 0)
            self.show_bones(max(0, selected))
            self.show_preview()
        except (ValueError, OSError, IndexError, KeyError, struct.error, costumes.SwapError) as error:
            self.table.blockSignals(False)
            self.status.setText(str(error))
