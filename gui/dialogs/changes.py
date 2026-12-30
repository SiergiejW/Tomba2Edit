"""File > Changes and File > Merge Project: lists of the parts that differ, grouped by level."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)
from gui.i18n import tr as _tr

KEY = Qt.ItemDataRole.UserRole
OWN, OTHER = 0, 1


class _PartsDialog(QDialog):
    """A tree of parts with their details below. rows: [(group, key, name, summary)]."""

    def __init__(self, parent, title, text, columns, rows, details):
        super().__init__(parent)
        self.details = details
        self.setWindowTitle(title)
        self.resize(820, 620)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(columns)
        self.tree.setAlternatingRowColors(True)
        self.items = {}
        groups = {}
        for group, key, name, summary in rows:
            if group not in groups:
                groups[group] = QTreeWidgetItem(self.tree, [group])
                groups[group].setExpanded(True)
            item = QTreeWidgetItem(groups[group], [name, summary])
            item.setData(0, KEY, key)
            self.items[key] = item
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(0, 330)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlaceholderText(_tr("Select a row to see what changed in it."))
        self.tree.currentItemChanged.connect(self._show)
        note = QLabel(text)
        note.setWordWrap(True)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tree)
        split.addWidget(self.view)
        split.setSizes([430, 150])
        self.buttons = QHBoxLayout()
        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(split, 1)
        layout.addLayout(self.buttons)

    def add_button(self, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        self.buttons.addWidget(button)
        return button

    def _show(self, item, _previous=None):
        key = item.data(0, KEY) if item is not None else None
        self.view.setPlainText(self.details(key) if key is not None else "")


class ChangesDialog(_PartsDialog):
    """What differs from the original disc, with checkboxes for restoring parts."""

    def __init__(self, parent, rows, details):
        super().__init__(
            parent,
            _tr("Changes in This Project"),
            _tr(
                "Everything that differs from the original disc. Check the parts to restore. The "
                "files of one level depend on each other: if a level has new objects or models, "
                "restore the whole level."
            ),
            [_tr("Part"), _tr("Change")],
            rows,
            details,
        )
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            group.setFlags(group.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
            for row in range(group.childCount()):
                group.child(row).setCheckState(0, Qt.CheckState.Unchecked)
        self.tree.itemChanged.connect(self._count)
        self.count = QLabel()
        self.buttons.addWidget(self.count, 1)
        self.revert_button = self.add_button(_tr("Restore Checked"), self.accept)
        self.add_button(_tr("Close"), self.reject)
        self._count()

    def checked(self):
        return [k for k, item in self.items.items() if item.checkState(0) == Qt.CheckState.Checked]

    def _count(self, *_args):
        number = len(self.checked())
        self.count.setText(_tr("{0} changed, {1} checked").format(len(self.items), number))
        self.revert_button.setEnabled(bool(number))


class MergeDialog(_PartsDialog):
    """What a merge will take from the other project, and a choice for every conflict."""

    def __init__(self, parent, other, rows, conflicts, details):
        super().__init__(
            parent,
            _tr("Merge Project"),
            _tr(
                "Changes from {0}. Parts that both projects changed in the same place are "
                "conflicts: choose which version to keep. Choose the same side for all parts of one "
                "level."
            ).format(other)
            if conflicts
            else _tr("Changes from {0}. There are no conflicts.").format(other),
            [_tr("Part"), _tr("Change"), _tr("Version to keep")],
            rows,
            details,
        )
        self.choices = {}
        for key in conflicts:
            box = QComboBox()
            box.addItems([_tr("This project"), _tr("Other project")])
            self.tree.setItemWidget(self.items[key], 2, box)
            self.choices[key] = box
        self.tree.setColumnWidth(1, 270)
        if conflicts:
            self.add_button(_tr("Keep This Project's"), lambda: self._choose_all(OWN))
            self.add_button(_tr("Use the Other Project's"), lambda: self._choose_all(OTHER))
        self.buttons.addStretch(1)
        self.add_button(_tr("Merge"), self.accept)
        self.add_button(_tr("Cancel"), self.reject)

    def _choose_all(self, side):
        for box in self.choices.values():
            box.setCurrentIndex(side)

    def from_other(self):
        """The conflicts for which the other project's version was chosen."""
        return [key for key, box in self.choices.items() if box.currentIndex() == OTHER]
