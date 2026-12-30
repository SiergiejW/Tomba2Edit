"""File > Check Project: the problems found, grouped, with a double click that opens the place."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)
from game.levels.project_check import ERROR
from gui.i18n import tr as _tr

PROBLEM = Qt.ItemDataRole.UserRole
ERROR_COLOR = QColor("#e74c3c")


class CheckDialog(QDialog):
    """problems: [(Problem, name of the level)]. With `building`, it asks whether to go on."""

    def __init__(self, window, problems, notes, building=False):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle(_tr("Project Check"))
        self.resize(860, 480)
        errors = sum(p.level == ERROR for p, _name in problems)
        if problems:
            text = _tr("Errors: {0}. Warnings: {1}. Double-click a row to open the place.").format(
                errors, len(problems) - errors
            )
        else:
            text = _tr("No problems were found.")
        summary = QLabel("\n".join([text, *notes]))
        summary.setWordWrap(True)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([_tr("Where"), _tr("Problem")])
        self.tree.setWordWrap(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(0, 260)
        groups = {}
        for problem, name in problems:
            if problem.group not in groups:
                groups[problem.group] = QTreeWidgetItem(self.tree, [problem.group])
                groups[problem.group].setExpanded(True)
            item = QTreeWidgetItem(groups[problem.group], [name, problem.text])
            item.setToolTip(1, problem.text)
            item.setData(0, PROBLEM, problem)
            if problem.level == ERROR:
                item.setForeground(1, ERROR_COLOR)
        self.tree.itemDoubleClicked.connect(lambda *_: self.show_place())
        self.tree.currentItemChanged.connect(lambda *_: self._changed())
        self.go_button = QPushButton(_tr("Open the Place"))
        self.go_button.clicked.connect(self.show_place)
        buttons = QHBoxLayout()
        buttons.addWidget(self.go_button)
        buttons.addStretch(1)
        if building:
            build = QPushButton(_tr("Build Anyway"))
            build.clicked.connect(self.accept)
            buttons.addWidget(build)
        close = QPushButton(_tr("Cancel") if building else _tr("Close"))
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(summary)
        layout.addWidget(self.tree, 1)
        layout.addLayout(buttons)
        self._changed()

    def _problem(self):
        item = self.tree.currentItem()
        return item.data(0, PROBLEM) if item is not None else None

    def _changed(self):
        problem = self._problem()
        self.go_button.setEnabled(bool(problem and problem.place))

    def show_place(self):
        problem = self._problem()
        if problem is None or not problem.place:
            return
        if self.isModal():
            self.reject()  # the build stops: the place is in the main window
        self.window_.show_problem(problem)
