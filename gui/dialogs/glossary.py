"""Translation > Glossary: the fixed translations of names and items, saved with the project."""

import os
import tempfile

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from gui.i18n import tr as _tr


class Glossary(QDialog):
    def __init__(self, window, parent):
        super().__init__(parent)
        self.window_ = window
        self.setWindowTitle(_tr("Glossary"))
        self.resize(640, 480)
        note = QLabel(
            _tr(
                "Find and Replace can list the texts that contain a word from the first column but not its "
                "translation. Separate several forms with ; and for a word that changes its ending enter "
                "only the part that stays the same."
            )
        )
        note.setWordWrap(True)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_tr("Original"), _tr("Translation"), _tr("Note")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        for row in window.project_info.get("glossary", ()):
            self._add(*row)

        buttons = QHBoxLayout()
        for label, slot in (
            (_tr("Add"), self._new),
            (_tr("Delete"), self._delete),
            (_tr("Add Characters and Items"), self._add_names),
        ):
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked, run=slot: run())
            buttons.addWidget(button)
        buttons.addStretch(1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)
        layout.addWidget(box)

    def _add(self, *cells):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, text in enumerate(cells):
            self.table.setItem(row, column, QTableWidgetItem(text))

    def _new(self):
        self._add("", "", "")
        self.table.setCurrentCell(self.table.rowCount() - 1, 0)
        self.table.editItem(self.table.currentItem())

    def _delete(self):
        for row in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def _add_names(self):
        """The characters' names and the original item names, without a translation yet."""
        from formats.audio.voices import voice
        from formats.sprites import pickup_art
        from game.characters import dialogues

        names = {name.split(" · ")[0] for area in dialogues.ACTORS.values() for name in area}
        try:
            image = self.window_.require_source_disc(_tr("read the original names"))
            if image:
                with tempfile.TemporaryDirectory(prefix="tomba2bin_") as work:
                    path = os.path.join(work, "MAIN.EXE")
                    with open(path, "wb") as f:
                        f.write(voice.extract_file(image, "MAIN.EXE") or b"")
                    items = pickup_art.item_names(path)
                names.update(" ".join(name.split()) for name in items.values())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
        known = {word.casefold() for word, *_rest in self.terms()}
        for name in sorted(names):
            if name and name[0] != "(" and name.casefold() not in known:
                self._add(name, "", "")

    def terms(self):
        rows = []
        for row in range(self.table.rowCount()):
            cells = [self.table.item(row, column) for column in range(3)]
            cells = [cell.text().strip() if cell else "" for cell in cells]
            if cells[0]:
                rows.append(cells)
        return rows
