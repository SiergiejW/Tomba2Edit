"""Gameplay editors backed by the working project files."""
from pathlib import Path
import struct

from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from formats.archive import repacker
from game import character_swap as swap, gameplay_settings as settings
from gui.i18n import tr as _tr


GAMES = (
    ('Trolley', settings.TROLLEY, 'Targets are in seconds. The first target applies to new games. '
     'Speed and braking use game units. Seed positions are relative to the selected track node.'),
    ('Kujara Washing', settings.KUJARA, 'From level 2 onward the movement rate uses the level index '
     'plus this bonus. Higher values move faster. Level 1 stays stationary.'),
    ('Berry Nuts Harvest', settings.BERRY, 'The score target applies to the Tiny Mouse quest. '
     'Free play continues until time runs out.'),
)
PLAYER = ('Movement', settings.MOVEMENT, 'Pants and temporary status effects determine movement. '
          'Higher jump power increases launch speed. Suits can modify the result.')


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
        box = QSpinBox()
        box.setRange(field.low, field.high)
        box.setValue(value)
        box.setAccessibleName(_tr(field.name))
        box.setToolTip(_tr('Default') + f'  {field.default}')
        boxes.append(box)

    def form(container, count):
        rows = QFormLayout()
        for field, box in zip(fields[:count], boxes):
            rows.addRow(_tr(field.name), box)
        container.addLayout(rows)

    def grid(container, columns, rows, start):
        table = QGridLayout()
        for j, name in enumerate(columns, 1):
            table.addWidget(QLabel(_tr(name)), 0, j)
        for i, name in enumerate(rows, 1):
            table.addWidget(QLabel(_tr(name)), i, 0)
            for j in range(1, len(columns)+1):
                table.addWidget(boxes[start], i, j)
                start += 1
        container.addLayout(table)

    if fields == settings.TROLLEY:
        tabs = QTabWidget()
        layout.addWidget(tabs)
        race, seeds = QWidget(), QWidget()
        tabs.addTab(race, _tr('Race'))
        tabs.addTab(seeds, _tr('Seeds of Strength'))
        form(QVBoxLayout(race), 6)
        grid(QVBoxLayout(seeds), ('Track node', 'X', 'Y', 'Z'), [f'Seed {i}' for i in range(1, 6)], 6)
    elif fields == settings.MOVEMENT:
        grid(layout, ('Acceleration', 'Max speed', 'Braking', 'Jump power'), settings.PROFILES, 0)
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
    dialog.setMinimumWidth(420)
    if dialog.exec():
        return [box.value() for box in boxes]


def edit(window, spec):
    title, fields, _ = spec
    panel = window.level_panel
    try:
        if not window.dat_file or not panel.exe_path:
            raise ValueError(_tr('Open a game or project first.'))
        paths = {settings.MAIN: Path(panel.exe_path)}
        for name in {field.file for field in fields} - paths.keys():
            path = window.bin_file_path(name)
            if not path:
                raise ValueError(f'{name} is missing.')
            paths[name] = Path(path)
        files = {name: path.read_bytes() for name, path in paths.items()}
        before = settings.read(fields, files)
        values = settings_dialog(window, spec, before)
        if values is None or before == values or not panel.apply_changes():
            return
        files = {name: path.read_bytes() for name, path in paths.items()}
        if settings.read(fields, files) != before:
            raise ValueError(_tr('Settings changed. Reopen this dialog.'))
        changed = settings.patch(fields, files, values)
        panel._write_placement_files({str(paths[n]): data for n,data in changed.items()})
        panel._placement_files.update(changed)
        panel._scene_memory_cache.clear()
        window.statusBar().showMessage(_tr('Gameplay settings applied. Save the project to keep them.'), 10000)
    except (ValueError, OSError, struct.error) as error:
        QMessageBox.warning(window, _tr(title), str(error))


class MainCharacter(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for title, action in [('Swap character…', owner.open_character_swap),
                              ('Movement…', lambda: edit(owner, PLAYER)), ('Refresh', self.refresh)]:
            button = QPushButton(_tr(title))
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch()
        self.status = QLabel()
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_tr(n) for n in ('Appearance', 'Installed model', 'Skeleton', 'Changes')])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 2)
        self.details = QTableWidget(0, 6)
        self.details.setHorizontalHeaderLabels([_tr(n) for n in ('Model group', 'Bone', 'Parent', 'X', 'Y', 'Z')])
        self.details.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.details.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.details.verticalHeader().hide()
        layout.addWidget(self.details)
        self.bones = {}
        self.table.currentCellChanged.connect(self.show_bones)

    def show_bones(self, slot, *_):
        self.details.setRowCount(0)
        if slot not in self.bones:
            return
        for index, row in enumerate(self.bones[slot]):
            self.details.insertRow(index)
            group = swap.COSTUMES[slot].group_of(index)
            for column, value in enumerate((group, index, *row)):
                self.details.setItem(index, column, QTableWidgetItem(str(value)))

    def refresh(self):
        selected = self.table.currentRow()
        self.bones.clear()
        self.table.setRowCount(0)
        try:
            paths = self.owner._swap_paths()
            exe = paths['exe'].read_bytes()
            ranges = repacker.parse_idx_bytes(paths['idx'].read_bytes())[swap.SYSTEM_CHUNK]['trail_ranges']
            self.status.setText(_tr('Compared with US retail. Select an appearance to inspect its bones. Shared skeletons change together.'))
            tree = swap.skeleton_tree
            with paths['dat'].open('rb') as dat:
                for costume in swap.COSTUMES:
                    slot = costume.slot
                    start, end = ranges[slot]
                    dat.seek(start)
                    model = dat.read(end-start)
                    offset = tree.exe_offset(costume.table)
                    bones = tree.read_table(exe, offset, costume.bones)
                    changes = []
                    self.bones[slot] = bones
                    body, skeleton = settings.costume_changes(slot, model, exe[offset:offset+tree.RECORD*costume.bones])
                    if body:
                        changes.append(_tr('Model'))
                    if skeleton:
                        changes.append(_tr('Skeleton'))
                    self.table.insertRow(slot)
                    row = (_tr(costume.name), f'{len(model):,} bytes', f'{len(bones)} bones · {costume.table:08X}',
                           ', '.join(changes) or _tr('Original'))
                    for column, value in enumerate(row):
                        self.table.setItem(slot, column, QTableWidgetItem(value))
            self.table.setCurrentCell(max(0, selected), 0)
        except (ValueError, OSError, IndexError, KeyError, struct.error) as error:
            self.status.setText(str(error))
