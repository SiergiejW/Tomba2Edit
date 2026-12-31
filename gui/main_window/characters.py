"""Character tables, actor dialogue and shortcuts into the existing editors."""
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import struct

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSpinBox, QSplitter,
    QTabWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from formats.audio import transport_icons
from game.builds import game_build
from game.characters import dialogues, portrait, sounds, stats
from game.playtest import gameplay_settings as gs
from gui.i18n import tr as _tr
from gui.main_window.character_preview import CharacterPreview, Reader
from gui.main_window.character_voice import ActionSound, LineVoice
from gui.main_window.gameplay import MainCharacter
from gui.widgets.row_hover import whole_rows

ROLE = Qt.ItemDataRole.UserRole
COPIES = ROLE + 1
ACTING = ROLE + 2
FIGHTERS = 'Enemies', 'Bosses', 'Animals'  # lists with settings and actions
TALKERS = 'NPC', 'Bosses'  # lists with dialogue
SIMULATED = 'Enemies', 'Bosses'  # their actions run in the preview, with the sounds in step
SPEAK = 'characters/playOnClick'
ERRORS = (OSError, ValueError, struct.error, IndexError, KeyError)


class Parameters(QWidget):
    """One guarded edit per committed spin box value, or a single reset."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.boxes = []
        self.paths = {}

    def load(self, actor):
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.boxes = []
        self.paths = {}
        self.actor = actor
        self.volume = stats.VOLUMES.get(actor)
        if not self.volume and actor != 'Tomba':
            return
        try:
            path = getattr(self.owner.level_panel, 'main_path', None)
            if not self.owner.dat_file or not path:
                raise ValueError(_tr('Open a game or project first.'))
            self.paths = {gs.MAIN: Path(path)}
            exe = Path(path).read_bytes()
            if not game_build.layout_name(exe):
                raise ValueError(_tr('Unknown game build.'))
            files = {gs.MAIN: exe}
            if self.volume:
                name = self.volume.file
                source = self.owner.bin_file_path(name)
                if not source:
                    raise ValueError(f'{name} is missing.')
                self.paths[name] = Path(source)
                files[name] = Path(source).read_bytes()
                self.fields = stats.fields_for(self.volume)
                self.before = stats.read_volume(self.volume, files)
                for col, field in enumerate(self.fields):
                    row, column = divmod(col, 4)
                    label = QLabel(' / '.join(_tr(n) for n in field.name.split(' / ')))
                    label.setToolTip(_tr(field.about))
                    self.grid.addWidget(label, 2*row, column)
                    self._add(col, 2*row+1, column)
                self.grid.addWidget(QLabel(_tr('Parameters') + ' · ' + name), 2*row+2, 0, 1, 4)
                last = 4
            else:
                self.fields = gs.MOVEMENT
                self.before = gs.read(self.fields, files)
                count = len(gs.MOVEMENT_ABOUT)
                for col, field in enumerate(self.fields[:count], 1):
                    label = QLabel(_tr(field.name.split(' · ')[-1]))
                    label.setToolTip(_tr(field.about))
                    self.grid.addWidget(label, 0, col)
                for row, name in enumerate(gs.PROFILES, 1):
                    self.grid.addWidget(QLabel(_tr(name)), row, 0)
                    for col in range(count):
                        self._add((row-1)*count+col, row, col+1)
                last = count+1
                try:
                    self.before.extend(gs.read(stats.CLOTHES, files))
                except ERRORS:
                    pass  # The movement table can be present without matching suit code.
                else:
                    self.fields += stats.CLOTHES
                    self.grid.addWidget(QLabel(_tr(stats.CLOTHES[0].name)), 5, 0, 1, 2)
                    self._add(len(self.fields)-1, 5, 2)
                hint = QLabel(_tr(gs.PROFILE_ABOUT))
                hint.setWordWrap(True)
                self.grid.addWidget(hint, 6, 0, 1, last)
            reset = QPushButton(_tr('Restore defaults'))
            reset.clicked.connect(lambda: self.commit([field.default for field in self.fields]))
            self.grid.addWidget(reset, 1, last)
        except ERRORS as error:
            self.grid.addWidget(QLabel(str(error)), 0, 0)

    def _add(self, index, row, col):
        field = self.fields[index]
        box = QSpinBox()
        box.setRange(field.low, field.high)
        box.setValue(self.before[index])
        box.setKeyboardTracking(False)
        box.setAccessibleName(_tr(field.name))
        box.setToolTip((_tr(field.about) + '\n' if field.about else '') +
                       _tr('Default {0}, from {1} to {2}').format(field.default, field.low, field.high))
        self.boxes.append(box)
        self.grid.addWidget(box, row, col)
        box.valueChanged.connect(lambda: self.commit([b.value() for b in self.boxes]))

    def commit(self, values):
        if values == self.before:
            return
        panel = self.owner.level_panel
        try:
            if not panel.main_path or Path(panel.main_path) != self.paths[gs.MAIN]:
                raise ValueError(_tr('Settings changed. Reopen this dialog.'))
            if not panel.apply_changes():
                return
            files = {key: path.read_bytes() for key, path in self.paths.items()}
            if self.volume:
                before = stats.read_volume(self.volume, files)
                changed = stats.patch_volume(self.volume, files, values)
            else:
                count = len(gs.MOVEMENT)
                before = gs.read(gs.MOVEMENT, files)
                if len(values) > count:
                    before.extend(gs.read(stats.CLOTHES, files))
                changed = gs.patch(gs.MOVEMENT, files, values[:count])
                if values[count:] != before[count:]:
                    changed.update(gs.patch(stats.CLOTHES, files | changed, values[count:]))
            if before != self.before:
                raise ValueError(_tr('Settings changed. Reopen this dialog.'))
            written = panel._write_placement_files({str(self.paths[k]): data for k, data in changed.items()})
            panel._placement_files.update(written)
            panel._scene_memory_cache.clear()
            overlay = getattr(panel.scene, 'overlay_path', None)
            if self.volume and overlay and Path(overlay) == self.paths[self.volume.file]:
                panel.scene.overlay_data = changed[self.volume.file]
            for field, old, new in zip(self.fields, self.before, values):
                if old != new:
                    print(f'changed: {self.actor} | {field.name} | {old} -> {new}')
            self.before = values
            self.owner._refresh_edit_status()
            self.owner.statusBar().showMessage(_tr('Gameplay settings applied. Save the project to keep them.'), 8000)
        except ERRORS as error:
            QMessageBox.warning(self, _tr('Characters'), str(error))
        finally:
            for box, value in zip(self.boxes, self.before):
                box.blockSignals(True)
                box.setValue(value)
                box.blockSignals(False)


class Roster(QWidget):
    def __init__(self, owner, category, reader):
        super().__init__()
        self.owner, self.category, self.rows = owner, category, {}
        layout = QHBoxLayout(self)
        split = QSplitter()
        layout.addWidget(split)
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        self.preview = CharacterPreview(owner, reader, enemy=category in SIMULATED)
        self.preview.view.camera_controls.glides = category != 'Animals'
        split.addWidget(self.preview)
        split.setSizes([240, 560, 420])
        a, b = QVBoxLayout(left), QVBoxLayout(right)
        for side in (a, b):
            side.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText(_tr('Search characters…'))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        a.addWidget(self.search)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self.select)
        a.addWidget(self.list)
        self.title = QLabel()
        b.addWidget(self.title)
        self.parameters = Parameters(owner)
        b.addWidget(self.parameters)
        self.voice = self.sample = None
        if category in FIGHTERS:
            note = QLabel(_tr('Linked fields share one value. '
                              'Some actions override the initial values.'))
            note.setWordWrap(True)
            b.addWidget(note)
            self.actions = QTableWidget(0, 2)
            self.actions.setHorizontalHeaderLabels([_tr('Action'), _tr('Sound')])
            self.actions.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            whole_rows(self.actions)
            self.actions.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.actions.verticalHeader().hide()
            self.actions.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            self.actions.itemClicked.connect(self.play_action)
            self.actions.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.actions.customContextMenuRequested.connect(self.preview_sound)
            self.actions.currentCellChanged.connect(self._log_action)
            self.actions.itemClicked.connect(self._print_action)
            b.addWidget(self.actions, 1)
            self.sound_note = QLabel()
            self.sound_note.setWordWrap(True)
            b.addWidget(self.sound_note)
            self.sample = ActionSound(owner, self.sound_note.setText, self)
        if category not in TALKERS:
            return
        actions = QHBoxLayout()
        # A list that also has actions is narrower: its filters get a row of their own.
        filters = QHBoxLayout() if category in FIGHTERS else actions
        self.find = QLineEdit()
        self.find.setMinimumWidth(140)
        self.find.setPlaceholderText(_tr('Search dialogue or area…'))
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self.show_lines)
        actions.addWidget(self.find, 1)
        self.explicit = QCheckBox(_tr('Only gestures, animations and speaker IDs'))
        self.explicit.toggled.connect(self.show_lines)
        filters.addWidget(self.explicit)
        self.speak = QCheckBox(_tr('Play a line when clicked'))
        self.speak.setChecked(True)
        self.speak.toggled.connect(self._set_speak)
        filters.addWidget(self.speak)
        self.open = QPushButton(_tr('Go to TXTD in IDX'))
        self.open.clicked.connect(self.open_line)
        actions.addWidget(self.open)
        b.addLayout(actions)
        if filters is not actions:
            filters.addStretch(1)
            b.addLayout(filters)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_tr(t) for t in ('Area', 'TXTD', 'Speaker source', 'Dialogue')])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        whole_rows(self.table)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(1, 68)
        self.table.setColumnWidth(2, 135)
        self.table.itemDoubleClicked.connect(self.open_line)
        self.table.itemClicked.connect(self.say_line)
        self.table.currentCellChanged.connect(self._log_line)
        self.table.itemClicked.connect(self._print_line)
        b.addWidget(self.table, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        b.addWidget(self.hint)
        self.voice_note = QLabel()
        self.voice_note.setWordWrap(True)
        b.addWidget(self.voice_note)
        self.voice = LineVoice(owner, self.voice_note.setText, self, self.present)

    def populate(self, names, rows, areas):
        current = self.list.currentItem()
        old = current.data(ROLE) if current else None
        self.rows, self.areas = rows, areas
        self.list.blockSignals(True)
        self.list.clear()
        for name in names:
            count = len(dialogues.merged(rows.get(name, ())))
            item = QListWidgetItem(name + (f'  ·  {count}' if count else ''))
            item.setData(ROLE, name)
            self.list.addItem(item)
            if name == old:
                self.list.setCurrentItem(item)
        self.filter()
        self.list.blockSignals(False)
        self.select()

    def filter(self):
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(self.search.text().casefold() not in item.text().casefold())
            if not item.isHidden() and first is None:
                first = item
        if not self.list.currentItem() or self.list.currentItem().isHidden():
            self.list.setCurrentItem(first)

    def select(self, *_):
        self.hush()
        item = self.list.currentItem()
        name = item.data(ROLE) if item else ''
        if name:
            print(f'selected: Characters | {self.category} | {name}')
        self.title.setText(name)
        self.parameters.load(name)
        fresh = name != self.preview.name
        self.preview.show_character(name)
        if self.category in FIGHTERS:
            self.show_actions()
            if fresh:
                self.play_first()
        if self.category in TALKERS:
            self.show_lines()

    def play_first(self):
        """Play the first action that has something to see."""
        for row in range(self.actions.rowCount()):
            item = self.actions.item(row, 0)
            action = item.data(ROLE)
            if action.start or action.clip is not None and not self.silent(action):
                self.actions.setCurrentItem(item)
                self.play_action(item)
                return

    def hush(self):
        for player in (self.voice, self.sample):
            if player:
                player.stop()
        if self.preview.speaking():
            self.preview.play.setChecked(False)

    def show_actions(self):
        self.sample.stop()
        actions = sounds.ACTIONS.get(self.title.text(), ())
        self.actions.setRowCount(len(actions))
        for row, action in enumerate(actions):
            name = action.label(_tr)
            if self.silent(action):
                name += ' · ' + _tr('Sound only')
            if not action.sure:
                name = _tr('{0} (not certain)').format(name)
            for col, text in enumerate((name, '-' if action.sound is None else f'0x{action.sound:02X}')):
                cell = QTableWidgetItem(text)
                cell.setData(ROLE, action)
                if not action.sure:
                    cell.setToolTip(_tr('The code shows when this sound is played, but not clearly what the '
                                        'character does at that moment.'))
                self.actions.setItem(row, col, cell)
        if self.category in SIMULATED and actions:
            self.sound_note.setText(_tr('Sound follows the action. Right-click a row for more.'))
        else:
            self.sound_note.setText(_tr('Click an action to see it and hear its sound.') if actions else
                                    _tr('No actions were found in the code of this character.'))

    def silent(self, action):
        """Whether only the sound of an action is known, not how to run it."""
        return self.category in SIMULATED and not action.start

    def area(self):
        """The area whose code the actions were read from: a sound number means another sound elsewhere."""
        name = self.title.text()
        return portrait.places(name, portrait.ACTING.get(name, 0))[0][0]

    def preview_sound(self, point):
        item = self.actions.itemAt(point)
        if not item:
            return
        action = item.data(ROLE)
        place = self.actions.viewport().mapToGlobal(point)
        if self.category not in SIMULATED or not action.start or self.preview.sounds_of(action) is not None:
            self.action_menu(action, place)
            return
        # Only a run of the action tells all of its sounds.
        self.actions.setCurrentItem(item)
        self.play_action(item)

        def ready(_result):
            if self.actions.currentRow() == row and self.actions.isVisible():
                QTimer.singleShot(0, lambda: self.action_menu(action, place))

        row = item.row()
        self.preview.then = ready

    def sounds_of(self, action):
        """[(number, pitch)] of an action, each once, in the order they are played."""
        first = [] if action.sound is None else [(action.sound, action.pitch)]
        return list(dict.fromkeys(self.preview.sounds_of(action) or first))

    def action_menu(self, action, place):
        menu = QMenu(self)
        animations = {}
        for number, pitch in self.sounds_of(action):
            menu.addAction(self._sound_row(menu, replace(action, sound=number, pitch=pitch)))
        if action.start or action.clip is not None:
            go = _tr('Go to animation in IDX')
            for number in self.preview.animations_of(action):
                animations[menu.addAction(f"{_tr('Animation')} {number} · {go}")] = number
            if not animations:
                animations[menu.addAction(go)] = None
        if menu.isEmpty():
            return
        chosen = menu.exec(place)
        if chosen in animations:
            self.preview.go_to_animation(action, animations[chosen])

    def _sound_row(self, menu, action):
        """One sound in the menu: a button that plays it and leaves the menu open, and the way to it."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(4, 1, 8, 1)
        play, go = QToolButton(), QToolButton()
        transport_icons.set_glyph(play, 'play', 'Play sound')
        play.setFixedSize(24, 24)
        go.setText(f"0x{action.sound:02X} · {_tr('Go to sound in SFX')}")
        go.setAutoRaise(True)
        play.clicked.connect(lambda: self.hear(action))
        go.clicked.connect(lambda: (menu.close(), self.go_to_sound(action)))
        layout.addWidget(play)
        layout.addWidget(go, 1)
        entry = QWidgetAction(menu)
        entry.setDefaultWidget(row)
        return entry

    def hear(self, action):
        self.preview.play.setChecked(False)
        self.sample.play((self.area(), action))

    def go_to_sound(self, action):
        self.sample.stop()
        try:
            self.owner.show_sound(self.area(), action.sound, action.pitch)
        except ERRORS as error:
            self.sound_note.setText(str(error))

    def _log_action(self, row, column, previous, *_):
        item = self.actions.item(row, 0)
        if row != previous and item and self.actions.hasFocus() and not QApplication.mouseButtons():
            self._print_action(item)

    def _print_action(self, item):
        action = item.data(ROLE)
        facts = [self.category, self.title.text(), action.label(str)]
        if action.start:
            facts.append('state ' + '.'.join(map(str, action.start.state)))
        if action.sound is not None:
            facts.append(f'sound 0x{action.sound:02X}' + (f' pitch {action.pitch:+d}' if action.pitch else ''))
        if action.clip is not None:
            facts.append(f'animation {action.clip}')
        if not action.sure:
            facts.append('not certain')
        print('selected: ' + ' | '.join(facts))

    def _log_line(self, row, column, previous, *_):
        item = self.table.item(row, 3)
        if row != previous and item and self.table.hasFocus() and not QApplication.mouseButtons():
            self._print_line(item)

    def _print_line(self, item):
        print(f'selected: {self.category} | {self.title.text()} | ' + item.toolTip().replace('\n', ' | '))

    def play_action(self, item):
        action = item.data(ROLE)
        self.hush()
        if self.silent(action):
            self.preview.play.setChecked(False)
            self.sound_note.setText(_tr('No recorded action. Right-click to audition the sample.'))
            return
        if self.category in SIMULATED:
            self.sound_note.setText(_tr('Sound follows the action. Right-click a row for more.'))
        elif action.sound is not None:
            self.sample.play((self.area(), action))
        self.preview.show_action(action)

    def _set_speak(self, on):
        self.owner._theme_settings.setValue(SPEAK, on)
        if not on:
            self.voice.stop()
            self.voice_note.clear()

    def say_line(self, item):
        self.hush()
        if self.speak.isChecked():
            self.acting = item.data(ACTING)
            self.voice.play(item.data(ROLE))

    def present(self, key, samples, rate):
        """The voice of a line is ready, or it has none."""
        self.preview.say(key, self.acting, samples, rate)

    def showEvent(self, event):
        super().showEvent(event)
        if self.category in TALKERS:
            # The NPC and boss lists share the setting.
            self.speak.setChecked(self.owner._theme_settings.value(SPEAK, True, bool))

    def hideEvent(self, event):
        super().hideEvent(event)
        self.hush()

    def show_lines(self):
        current = self.table.currentItem()
        old = current.data(ROLE) if current else None
        selected = 0
        self.table.setRowCount(0)
        query = self.find.text().casefold()
        lines = dialogues.merged(self.rows.get(self.title.text(), ()))
        for copies in lines:
            line = copies[0]
            if self.explicit.isChecked() and line.evidence not in (
                    dialogues.GESTURE, dialogues.ANIMATION, dialogues.TAG):
                continue
            places = [(self._place(each), (each.chunk, each.address, each.master, each.entry)) for each in copies]
            number = f'{line.master}.{line.entry}' + (f'  +{len(copies) - 1}' if len(copies) > 1 else '')
            cells = (self._area(line), number, _tr(line.evidence), line.text)
            if query not in ' '.join((*cells, *(place for place, _key in places))).casefold():
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            key = places[0][1]
            # A copy of the text can have a gesture where this one has none.
            acting = next((each.acting for each in copies if each.acting and each.acting.clip is not None), line.acting)
            if old == key:
                selected = row
            for col, value in enumerate(cells):
                cell = QTableWidgetItem(value)
                cell.setData(ROLE, key)
                cell.setData(COPIES, places)
                cell.setData(ACTING, acting)
                cell.setToolTip(f'AREA_{line.chunk:02X} · TXTD 0x{line.address:06X} · {line.master}.{line.entry} · {cells[2]}' +
                                (f' · Event Blocks 0x{line.command:08X}' if line.command else '') +
                                '\n' + line.text +
                                ('\n\n' + _tr('The same text is in:') + '\n' + '\n'.join(p for p, _key in places)
                                 if len(places) > 1 else ''))
                self.table.setItem(row, col, cell)
        self.table.resizeRowsToContents()
        self.open.setEnabled(bool(self.table.rowCount()))
        if self.table.rowCount():
            self.table.setCurrentCell(selected, 3)
            self.hint.setText(_tr('Double-click to edit. Scene estimates and runtime selectors can include other speakers.'))
        elif lines:
            self.hint.setText(_tr('No dialogue matches these filters.'))
        else:
            self.hint.setText(_tr('No dialogue could be assigned to this character.'))

    def open_line(self, *_):
        item = self.table.currentItem()
        if not item:
            return
        self.hush()
        places = item.data(COPIES)
        key = places[0][1]
        if len(places) > 1:
            # Each copy is a text of its own: a change in one does not change the others.
            menu = QMenu(self)
            for place, each in places:
                menu.addAction(place).setData(each)
            chosen = menu.exec(QCursor.pos())
            if chosen is None:
                return
            key = chosen.data()
        self.owner._show_txtd_entry(*key)

    def _area(self, line):
        return self.areas.get(line.chunk, f'AREA_{line.chunk:02X}')

    def _place(self, line):
        return f'{self._area(line)} · {line.master}.{line.entry}'


class Characters(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        tools = QWidget()
        header = QHBoxLayout(tools)
        header.setContentsMargins(4, 0, 0, 0)
        for label, fn in [('Refresh', self.refresh), ('Live Reload', self.live)]:
            button = QPushButton(_tr(label))
            if label == 'Live Reload':
                button.setToolTip(owner.level_panel.viewer.live_action.toolTip())
            button.clicked.connect(fn)
            header.addWidget(button)
        self.tabs.setCornerWidget(tools)
        layout.addWidget(self.tabs, 1)
        self.status = QLabel()
        layout.addWidget(self.status)
        tomba = QWidget()
        player = QVBoxLayout(tomba)
        self.movement = Parameters(owner)
        self.appearance = MainCharacter(owner)
        player.addWidget(self.movement)
        player.addWidget(self.appearance, 1)
        self.tabs.addTab(tomba, 'Tomba')
        reader = Reader()
        self.npcs = Roster(owner, 'NPC', reader)
        self.bosses = Roster(owner, 'Bosses', reader)
        self.enemies = Roster(owner, 'Enemies', reader)
        self.animals = Roster(owner, 'Animals', reader)
        for page in (self.npcs, self.bosses, self.enemies, self.animals):
            self.tabs.addTab(page, _tr(page.category))
        self.indexed = False
        self.tabs.currentChanged.connect(self.activate)

    def refresh(self):
        self.indexed = False
        for page in (self.npcs, self.bosses, self.enemies, self.animals):
            page.preview.refresh()
        self.movement.load('Tomba')
        self.appearance.refresh()
        self.activate()

    def activate(self, *_):
        page = self.tabs.currentWidget()
        self.status.setText(_tr('Changes are applied to the working files. Save the project to keep them.'))
        if page == self.enemies:
            self.enemies.populate(stats.ENEMIES, {}, {})
        elif page == self.animals:
            self.animals.populate(stats.ANIMALS, {}, {})
        elif page in (self.npcs, self.bosses):
            if not self.indexed:
                self.scan()
            self.status.setText(self.summary)

    def scan(self):
        from gui.dialogs.task_progress import run_task
        window = self.owner
        rows, areas = defaultdict(list), {}
        try:
            if not window.dat_file or not window.level_panel.main_path:
                raise ValueError(_tr('Open a game or project first.'))
            main = Path(window.level_panel.main_path)
            game_build.use(str(main))
            exe = main.read_bytes()
            dat = str(window.dat_file)
            idx = str(Path(dat).with_name('TOMBA2.IDX'))
            areas = window._area_names()
            overlays = {}
            for area in dialogues.ACTORS:
                path = window.bin_file_path(game_build.area_image(area) + '.BIN')
                if path and Path(path).is_file():
                    overlays[area] = Path(path).read_bytes()
            pending = {key: edit['data'] for key, edit in window.pending_txtd_edits.items()
                       if edit['kind'] == 'txtd'}
            lines, errors = run_task(self, _tr('Characters'), _tr('Reading Event Blocks…'),
                                     lambda progress: dialogues.collect(exe, overlays, dat, idx, pending, progress))
            for line in lines:
                speakers = dialogues.SISTERS if line.evidence == dialogues.SHARED else (line.actor,)
                for speaker in speakers:
                    rows[speaker].append(line)
            self.summary = _tr('{0} dialogue entries, including area variants.').format(len(lines))
            if errors:
                self.summary += '  ' + ', '.join(errors)
        except ERRORS as error:
            self.summary = str(error)
        first = ['Zippo', 'Charles', 'Tabby', 'Kainen']
        names = set(rows).union(*(set(mapping) for mapping in dialogues.ACTORS.values()))
        names.update(('Parrot', 'Yan'))
        self.npcs.populate(first + sorted(names.difference(stats.BOSSES, first)), rows, areas)
        self.bosses.populate(stats.BOSSES, rows, areas)
        self.indexed = True

    def live(self):
        from gui.level.playtest.playtest import live_reload
        live_reload(self.owner.level_panel)
