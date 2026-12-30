"""Mods > Quests: names, AP rewards and order of the quests, and the places in the game that start,
complete and check them."""

import os
import struct
from dataclasses import replace

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from game.events import event_script, quests
from gui.i18n import N_, tr as _tr

KINDS = {
    quests.START: N_("Starts it"),
    quests.COMPLETE: N_("Completes it"),
    quests.CHECK: N_("Checks its state"),
}
NUMBER = Qt.ItemDataRole.UserRole
MAX_AMOUNT = 9_999_999


def _item(text, value=None):
    item = QTableWidgetItem(str(text))
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if value is not None:
        item.setData(NUMBER, value)
    return item


def _table(headers, stretch):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return table


class QuestEditor(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.quests, self.saved, self.uses, self.objects = [], None, {}, {}
        self.names = {}  # {text offset in MAIN.EXE: edited text}
        self._filling = False
        self.setWindowTitle(_tr("Quests"))
        self.resize(1120, 720)

        self.search = QLineEdit()
        self.search.setPlaceholderText(_tr("Find a quest by name or number"))
        self.search.setClearButtonEnabled(True)
        self.table = _table(
            [_tr("Number"), _tr("Quest"), _tr("Menu column"), _tr("AP at start"), _tr("AP when completed")], 1
        )
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        self.new_button = QPushButton(_tr("New Quest..."))
        self.new_button.setAutoDefault(False)
        self.new_button.clicked.connect(self.new_quest)
        top.addWidget(self.new_button)
        column.addLayout(top)
        column.addWidget(self.table, 1)

        self.popup_name, self.menu_name = QLineEdit(), QPlainTextEdit()
        self.menu_name.setFixedHeight(56)
        self.menu_name.setToolTip(_tr("At most two lines fit in the pause menu."))
        self.shared = QLabel()
        self.shared.setWordWrap(True)
        self.start_box, self.complete_box, self.side = QComboBox(), QComboBox(), QComboBox()
        self.side.addItems([_tr("Left", "menu column"), _tr("Right", "menu column")])
        self.place = QSpinBox()
        self.place.setRange(1, 256)
        self.place.setToolTip(_tr("The quest's place in its column of the pause menu"))
        form = QFormLayout()
        form.addRow(_tr("Name in the message:"), self.popup_name)
        form.addRow(_tr("Name in the pause menu:"), self.menu_name)
        form.addRow("", self.shared)
        form.addRow(_tr("AP at start:"), self.start_box)
        form.addRow(_tr("AP when completed:"), self.complete_box)
        place = QHBoxLayout()
        place.addWidget(self.side)
        place.addWidget(self.place)
        place.addStretch()
        form.addRow(_tr("Menu column and place:"), place)

        amounts = QGroupBox(_tr("AP amounts (shared by all quests)"))
        grid = QGridLayout(amounts)
        self.amounts = []
        for n in range(quests.AMOUNTS):
            box = QSpinBox()
            box.setRange(0, MAX_AMOUNT)
            box.setSingleStep(1000)
            box.setGroupSeparatorShown(True)
            box.valueChanged.connect(self._amounts_changed)
            grid.addWidget(box, n // 4, n % 4)
            self.amounts.append(box)

        self.use_table = _table([_tr("Level"), _tr("What it does"), _tr("Where"), _tr("Address")], 2)
        self.tests = QLabel()
        self.tests.setWordWrap(True)
        self.tests.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.go_button = QPushButton(_tr("Show in the Level Editor"))
        self.events_button = QPushButton(_tr("Edit the Script..."))
        self.change_button = QPushButton(_tr("Use Another Quest Here..."))
        use_buttons = QHBoxLayout()
        for button in (self.go_button, self.events_button, self.change_button):
            button.setAutoDefault(False)
            use_buttons.addWidget(button)
        use_buttons.addStretch()

        right = QWidget()
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(form)
        column.addWidget(amounts)
        column.addWidget(QLabel(_tr("Where the game uses this quest:")))
        column.addWidget(self.use_table, 1)
        column.addWidget(self.tests)
        column.addLayout(use_buttons)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([560, 560])

        self.apply_button = QPushButton(_tr("Apply"))
        close = QPushButton(_tr("Close"))
        self.status = QLabel()
        buttons = QHBoxLayout()
        buttons.addWidget(self.status, 1)
        for button in (self.apply_button, close):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(split, 1)
        layout.addLayout(buttons)

        self.search.textChanged.connect(self._filter)
        self.table.itemSelectionChanged.connect(self._show_quest)
        self.popup_name.textEdited.connect(lambda text: self._rename("popup_name", text))
        self.menu_name.textChanged.connect(lambda: self._rename("menu_name", self.menu_name.toPlainText()))
        self.start_box.activated.connect(lambda n: self._set(start_tier=n))
        self.complete_box.activated.connect(lambda n: self._set(complete_tier=n))
        self.side.activated.connect(lambda n: self._move(bool(n), None))
        self.place.editingFinished.connect(lambda: self._move(None, self.place.value() - 1))
        self.use_table.itemSelectionChanged.connect(self._show_use)
        self.go_button.clicked.connect(lambda: self._go(False))
        self.events_button.clicked.connect(lambda: self._go(True))
        self.change_button.clicked.connect(self._change_use)
        self.apply_button.clicked.connect(self.apply)
        close.clicked.connect(self.close)

    # --- reading --------------------------------------------------------

    def _overlays(self):
        """{file name: path} of the level programs."""
        return {os.path.basename(p): p for p in self.window_.level_panel._all_overlay_paths()}

    def load(self, number=None):
        """Read the quests of the open game. Raises ValueError for a build without a known table."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.exe = self._read(self.window_.level_panel.main_path)
            self.quests, amounts = quests.read(self.exe)
            self.saved = list(self.quests), list(amounts)
            self.names, self.objects = {}, {}
            self.programs = {name: self._read(path) for name, path in self._overlays().items()}
            self.uses = quests.find_uses(self.exe, self.programs)
        finally:
            QApplication.restoreOverrideCursor()
        self._filling = True
        for box, value in zip(self.amounts, amounts):
            box.setValue(value)
        self._filling = False
        self._fill_amounts()
        self._fill(number or 1)
        self._changed()

    @staticmethod
    def _read(path):
        with open(path, "rb") as f:
            return f.read()

    def _entry(self, address):
        viewer = self.window_.mainexe_viewer
        return getattr(viewer, "_entries_by_offset", {}).get(quests.text_offset(self.exe, address))

    def name(self, quest, field):
        offset = quests.text_offset(self.exe, getattr(quest, field))
        if offset in self.names:
            return self.names[offset]
        entry = self._entry(getattr(quest, field))
        if entry is not None:
            return entry["text"]
        return event_script.event_titles(self.exe).get(quest.number, "")

    def level_name(self, chunk):
        return self.window_.level_panel._level_names.get(chunk, "")

    def _chunk_of(self, image):
        panel = self.window_.level_panel
        for chunk in panel._level_names:
            path = panel.overlay_for_area(chunk)
            if path and os.path.basename(path) == image:
                return chunk
        return None

    # --- the list -------------------------------------------------------

    def _fill(self, number):
        self._filling = True
        self.table.setRowCount(len(self.quests))
        for row, quest in enumerate(self.quests):
            self._fill_row(row, quest)
        self._filling = False
        self.table.selectRow(number - 1)
        self._filter(self.search.text())
        self.new_button.setEnabled(quests.free(self.quests) is not None)
        self.new_button.setToolTip(
            _tr("The game has room for one new quest.")
            if self.new_button.isEnabled()
            else _tr("The game has room for one new quest, and this project already has it.")
        )
        self._show_quest()

    def _fill_row(self, row, quest):
        amounts = [box.value() for box in self.amounts]
        texts = (
            quest.number,
            " ".join(self.name(quest, "popup_name").split()),
            _tr("Right", "menu column") if quest.right_column else _tr("Left", "menu column"),
            f"{amounts[quest.start_tier]:,}",
            f"{amounts[quest.complete_tier]:,}",
        )
        for column, text in enumerate(texts):
            self.table.setItem(row, column, _item(text))

    def _filter(self, text):
        text = text.strip().casefold()
        for row in range(self.table.rowCount()):
            cells = [self.table.item(row, n).text().casefold() for n in (0, 1)]
            self.table.setRowHidden(row, bool(text) and text != cells[0] and text not in cells[1])

    @property
    def row(self):
        return max(self.table.currentRow(), 0)

    def _show_quest(self):
        if self._filling or not self.quests:
            return
        quest = self.quests[self.row]
        self._filling = True
        self.popup_name.setText(self.name(quest, "popup_name").replace("\n", " "))
        self.menu_name.setPlainText(self.name(quest, "menu_name"))
        for box, field in ((self.popup_name, "popup_name"), (self.menu_name, "menu_name")):
            box.setReadOnly(self._entry(getattr(quest, field)) is None)
        both = quest.popup_name == quest.menu_name
        self.shared.setText(_tr("Both names are one text in the game, so they change together.") if both else "")
        self.shared.setVisible(both)
        self.start_box.setCurrentIndex(quest.start_tier)
        self.complete_box.setCurrentIndex(quest.complete_tier)
        self.side.setCurrentIndex(int(quest.right_column))
        self.place.setValue(quest.order + 1)
        self._filling = False
        self._fill_uses(quest)

    def _fill_amounts(self):
        for box in (self.start_box, self.complete_box):
            current = box.currentIndex()
            box.clear()
            box.addItems([f"{amount.value():,}" for amount in self.amounts])
            box.setCurrentIndex(max(current, 0))

    # --- changes --------------------------------------------------------

    def _amounts_changed(self, *_args):
        if self._filling:
            return
        self._fill_amounts()
        for row, quest in enumerate(self.quests):
            self._fill_row(row, quest)
        self._changed()

    def _set(self, **values):
        self.quests[self.row] = replace(self.quests[self.row], **values)
        self._fill_row(self.row, self.quests[self.row])
        self._changed()

    def _rename(self, field, text):
        if self._filling:
            return
        quest = self.quests[self.row]
        if self._entry(getattr(quest, field)) is None:
            return
        self.names[quests.text_offset(self.exe, getattr(quest, field))] = text
        if quest.popup_name == quest.menu_name:
            self._filling = True
            if field == "popup_name":
                self.menu_name.setPlainText(text)
            else:
                self.popup_name.setText(text.replace("\n", " "))
            self._filling = False
        self._fill_row(self.row, quest)
        self._changed()

    def new_quest(self):
        """Make the game's unused record a quest with a name and a place in the pause menu."""
        number = quests.free(self.quests)
        if number is None or self._entry(self.quests[number - 1].popup_name) is None:
            return
        # As long as the game's own names: a longer line runs out of its box in the pause menu.
        fits = max(len(line) for q in self.quests for line in self.name(q, "menu_name").split("\n"))
        dialog = QInputDialog(self)
        dialog.setWindowTitle(_tr("New Quest"))
        dialog.setLabelText(_tr("Name of the quest, up to {0} letters:").format(fits))
        dialog.setTextEchoMode(QLineEdit.EchoMode.Normal)  # makes its text field
        dialog.findChild(QLineEdit).setMaxLength(fits)
        if not dialog.exec():
            return
        name = " ".join(dialog.textValue().split())
        if not name:
            return
        self.quests = quests.with_new(self.quests)
        self.names[quests.text_offset(self.exe, self.quests[number - 1].popup_name)] = name
        self.search.clear()
        self._fill(number)
        self._changed()
        self.tests.setText(
            _tr(
                "Quest {0} is ready. To start and complete it, add the event script commands that start and "
                "complete a quest to a conversation, or use Use Another Quest Here on another quest."
            ).format(number)
        )

    def _move(self, right, place):
        """Put the quest in a column or at a place of it; the others in the column move by one."""
        quest = self.quests[self.row]
        right = quest.right_column if right is None else right
        if self._filling or (right == quest.right_column and place in (None, quest.order)):
            return
        moved = quests.moved(self.quests, quest.number, right, place)
        if moved is None:
            return
        self.quests = moved
        self._fill(quest.number)
        self._changed()

    def _edited(self):
        viewer = self.window_.mainexe_viewer
        names = {at: t for at, t in self.names.items() if viewer._entries_by_offset[at]["text"] != t}
        table = bool(names) or (self.quests, [box.value() for box in self.amounts]) != self.saved
        return table, names

    def _changed(self):
        table, names = self._edited()
        self.apply_button.setEnabled(table or bool(names))
        self.status.setText(_tr("There are changes that have not been applied.") if table or names else "")

    def apply(self):
        """Put the changes in the working MAIN.EXE; names become edits in the MAIN.EXE tab."""
        window, panel = self.window_, self.window_.level_panel
        table, names = self._edited()
        try:
            if table:
                if not panel.apply_changes():
                    return False
                exe = self._read(panel.main_path)
                if quests.read(exe) != self.saved:
                    raise ValueError(_tr("The quests were changed elsewhere. Close this window and open it again."))
                self.quests = [
                    replace(q, two_lines=int("\n" in self.name(q, "menu_name"))) for q in self.quests
                ]
                amounts = [box.value() for box in self.amounts]
                self._write(panel.main_path, quests.write(exe, self.quests, amounts))
                self.saved = list(self.quests), amounts
            if names:
                window.mainexe_viewer.apply_import({(at,): text for at, text in names.items()})
                window._refresh_edit_status()
        except (ValueError, OSError, struct.error) as error:
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return False
        self.names = {}
        self._changed()
        if window.mainexe_viewer.pool_overflowing():
            QMessageBox.warning(
                self,
                self.windowTitle(),
                _tr("The texts of MAIN.EXE no longer fit. Shorten some of them in the MAIN.EXE tab before saving."),
            )
        window.statusBar().showMessage(_tr("Quests applied. Save the project to keep them."), 10000)
        return True

    def _write(self, path, data):
        panel = self.window_.level_panel
        written = panel._write_placement_files({str(path): data})
        panel._placement_files.update({os.path.basename(p): d for p, d in written.items()})
        panel._scene_memory_cache.clear()

    def closeEvent(self, event):
        table, names = self._edited() if self.quests else (False, {})
        if table or names:
            answer = QMessageBox.question(
                self,
                self.windowTitle(),
                _tr("Apply the changes to the quests?"),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel or (
                answer == QMessageBox.StandardButton.Yes and not self.apply()
            ):
                event.ignore()
                return
        super().closeEvent(event)

    # --- where a quest is used ------------------------------------------

    def _fill_uses(self, quest):
        self.shown = self.uses.get(quest.number, [])
        self.use_table.setRowCount(len(self.shown))
        for row, use in enumerate(self.shown):
            chunk = self._chunk_of(use.image)
            level = self.level_name(chunk) if chunk is not None else use.image
            where = _tr("Event script") if use.script else _tr("Program code")
            for column, text in enumerate(
                (level or use.image, _tr(KINDS[use.kind]), where, f"{use.image} 0x{use.address:08X}")
            ):
                self.use_table.setItem(row, column, _item(text))
        if self.shown:
            self.use_table.selectRow(0)
        self._show_use()

    def _use(self):
        row = self.use_table.currentRow()
        return self.shown[row] if 0 <= row < len(self.shown) else None

    def _objects(self, use):
        """[(placement, tests)] of the objects with this use. Worked out once per quest and program."""
        if use.image not in self.programs:
            return []
        key = use.quest, use.image
        if key not in self.objects:
            uses = [u for u in self.shown if u.image == use.image]
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.objects[key] = quests.objects_of(self.exe, self.programs[use.image], uses)
            finally:
                QApplication.restoreOverrideCursor()
        return self.objects[key].get(use.address, [])

    def _in_area_scripts(self, use):
        chunk = self._chunk_of(use.image)
        if not use.script or chunk is None or use.image not in self.programs:
            return False
        area = self.window_.level_panel._area_of(chunk)
        return quests.in_area_scripts(self.exe, self.programs[use.image], area, use)

    def _show_use(self):
        use = self._use()
        objects = self._objects(use) if use else []
        conversation = bool(use and not objects and self._in_area_scripts(use))
        self.go_button.setEnabled(bool(use and self._chunk_of(use.image) is not None))
        self.events_button.setEnabled(bool(use and use.script and (objects or conversation)))
        self.change_button.setEnabled(bool(use and use.offset is not None))
        if use is None:
            text = _tr("No direct use was found. The game may pick this quest's number from a table.")
        elif objects:
            _record, tests = objects[0]
            text = (
                _tr("Only when: {0}").format("; ".join(tests)) if tests else _tr("No conditions were found.")
            )
        elif conversation:
            text = _tr("In a conversation from the level's area scripts.")
        elif use.image == "MAIN.EXE":
            text = _tr("In the code shared by all levels.")
        else:
            text = _tr("In this level's program, but not in the code of an object placed in the level.")
        self.tests.setText(text)

    def _go(self, edit_script):
        use = self._use()
        chunk = self._chunk_of(use.image) if use else None
        if chunk is None:
            return
        objects = self._objects(use)
        record = objects[0][0] if objects else None
        panel = self.window_.level_panel
        self.window_.main_tabs.setCurrentWidget(panel)
        panel.go_to(
            chunk,
            match=record and (lambda i: i.placement is not None and i.placement.key() == record.key()),
            then=(panel._open_events if record else panel._open_area_scripts) if edit_script else None,
        )

    def _change_use(self):
        use = self._use()
        names = [f"{q.number}. {' '.join(self.name(q, 'popup_name').split())}" for q in self.quests]
        choice, accepted = QInputDialog.getItem(
            self,
            self.windowTitle(),
            _tr("Quest used at {0}:").format(f"{use.image} 0x{use.address:08X}"),
            names,
            use.quest - 1,
            False,
        )
        number = names.index(choice) + 1 if accepted else use.quest
        if number != use.quest:
            self.change_use(use, number)

    def change_use(self, use, number):
        panel = self.window_.level_panel
        if self.apply_button.isEnabled() and not self.apply():
            return
        try:
            if not panel.apply_changes():
                return
            path = panel.main_path if use.image == "MAIN.EXE" else self._overlays()[use.image]
            self._write(path, quests.change_use(self._read(path), use, number))
        except (ValueError, OSError, KeyError, struct.error) as error:
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return
        chunk = self._chunk_of(use.image)
        if chunk is not None and chunk == panel.chunk:
            panel.load_area(chunk, panel.level_version, keep_camera=True)  # it has the old program
        self.load(number)


def edit(window):
    """Open the quest editor."""
    if not window.dat_file or not window.level_panel.main_path:
        QMessageBox.information(window, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
        return None
    dialog = QuestEditor(window)
    try:
        dialog.load()
    except (ValueError, OSError, struct.error) as error:
        QMessageBox.warning(window, _tr("Quests"), str(error))
        return None
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.show()
    return dialog
