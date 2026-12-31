"""The C of an overlay's routines, with what each one is connected to:
the assets it names, the routines it calls and the ones that call it."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from game.native_code import code_index, game_names, routine_users
from gui.i18n import tr as _tr
from gui.level.events import c_syntax

NAME, KIND = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1
LINE = Qt.ItemDataRole.UserRole + 2
USES, PREVIEW = 2, 3  # columns


class RoutineItem(QTreeWidgetItem):
    def __lt__(self, other):
        """Uses is sorted as a number."""
        column = self.treeWidget().sortColumn()
        mine, others = self.text(column), other.text(column)
        if column == USES:
            return int(mine or 0) < int(others or 0)
        return mine < others


class BinsCodeView(QWidget):
    find_actor = pyqtSignal(str, str)  # image, routine
    play_routine = pyqtSignal(str, str)
    routine_shown = pyqtSignal(str, str)  # the routine is '' when none is selected

    def __init__(self):
        super().__init__()
        self.tag = None
        self.labeler = None  # (kind, number) -> a name, or None
        self._history = []
        self._current = None

        self.filter = QLineEdit()
        self.filter.setPlaceholderText(_tr('Filter routines'))
        self.filter.textChanged.connect(self._filter)
        self.list = QTreeWidget()
        self.list.setHeaderLabels([_tr('Routine'), _tr('Address'), _tr('Uses'), _tr('Preview')])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setSortingEnabled(True)
        self.list.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self.list.currentItemChanged.connect(lambda item, _: item and self.show_routine(item.data(0, NAME)))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(lambda at: self._menu(self.list, at))
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.filter)
        ll.addWidget(self.list)

        self.back = QPushButton(_tr('Back'))
        self.back.clicked.connect(self._go_back)
        self.title = QLineEdit()
        self.title.setReadOnly(True)
        bar = QHBoxLayout()
        bar.addWidget(self.back)
        bar.addWidget(self.title, 1)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont('Consolas')
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.code.setFont(font)
        c_syntax.CHighlighter(self.code)
        self.links = QTreeWidget()
        self.links.setHeaderLabels([_tr('Connected to'), _tr('Label')])
        self.links.itemActivated.connect(self._follow)
        self.links.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.links.customContextMenuRequested.connect(lambda at: self._menu(self.links, at))
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(bar)
        inner = QSplitter(Qt.Orientation.Vertical)
        inner.addWidget(self.code)
        self.bottom = QSplitter(Qt.Orientation.Horizontal)
        self.bottom.addWidget(self.links)
        inner.addWidget(self.bottom)
        inner.setSizes([440, 360])
        rl.addWidget(inner, 1)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([450, 700])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)

    def set_player(self, widget):
        """Put the player of the routines to the right of the connections."""
        self.bottom.addWidget(widget)
        self.bottom.setSizes([300, 400])

    def select(self, name):
        """Show a routine and mark it in the list."""
        for row in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(row)
            if item.data(0, NAME) == name:
                item.setHidden(False)
                self.list.setCurrentItem(item)
                self.list.scrollToItem(item)
        self.show_routine(name)

    def load(self, tag):
        """Fill the list with the routines of image `tag` ('A02', 'MAIN'); False when there are none."""
        self.tag = tag
        self.list.clear()
        self._history.clear()
        self._current = None
        self.back.setEnabled(False)
        rows = code_index.routines(tag)
        callers = code_index.callers(tag) if rows else {}
        playable = routine_users.playable()
        self.list.setSortingEnabled(False)
        for name, address in rows:
            used = len(code_index.assets(name, tag))
            item = RoutineItem([game_names.shown(name, tag), f'{address:08X}' if address else '', str(used) if used else ''])
            item.setData(0, NAME, name)
            item.setToolTip(0, _tr('Called by {0}').format(len(callers.get(name, ()))))
            if (tag, name) in playable:
                item.setText(PREVIEW, '▶')
                item.setToolTip(PREVIEW, _tr('Play Routine can show it'))
                item.setTextAlignment(PREVIEW, Qt.AlignmentFlag.AlignCenter)
            self.list.addTopLevelItem(item)
        self.list.setSortingEnabled(True)
        for column in (1, 2, PREVIEW):
            self.list.resizeColumnToContents(column)
        self.list.setColumnWidth(0, 230)
        self.list.setColumnWidth(1, self.list.columnWidth(1) + 24)  # the sort arrow
        self.code.clear()
        self.links.clear()
        self.title.clear()
        self.routine_shown.emit(tag, '')
        return bool(rows)

    def _menu(self, tree, at):
        item = tree.itemAt(at)
        name = item and item.data(0, NAME)
        if name:
            menu = QMenu(self)
            action = menu.addAction(_tr('Find Actor in Level Editor'))
            action.triggered.connect(lambda: self.find_actor.emit(self.tag, name))
            action = menu.addAction(_tr('Play Routine'))
            action.triggered.connect(lambda: self.play_routine.emit(self.tag, name))
            menu.exec(tree.viewport().mapToGlobal(at))

    def _filter(self, text):
        text = text.strip().lower()
        for row in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(row)
            # by the name shown, by Ghidra's own (FUN_...), or by address
            found = any(text in part.lower() for part in (item.text(0), item.data(0, NAME), item.text(1)))
            item.setHidden(not found)

    def _label(self, kind, number):
        name = self.labeler(kind, number) if self.labeler else None
        return name or ''

    def show_routine(self, name, remember=True):
        body = code_index.text(name, self.tag)
        if body is None:
            return
        if remember and self._current and self._current != name:
            self._history.append(self._current)
        self._current = name
        self.back.setEnabled(bool(self._history))
        self.title.setText(game_names.shown(name, self.tag))
        self.code.setPlainText(game_names.shown(body, self.tag, self.labeler))
        self.links.clear()
        used = code_index.assets(name, self.tag)
        if used:
            top = QTreeWidgetItem([_tr('Uses')])
            for kind, number, line in used:
                row = QTreeWidgetItem([f'{_tr(kind)} 0x{number:X}', self._label(kind, number)])
                row.setData(0, LINE, line)
                top.addChild(row)
            self.links.addTopLevelItem(top)
        for title, names in (
            (_tr('Calls'), code_index.callees(name, self.tag)),
            (_tr('Called by'), code_index.callers(self.tag).get(name, [])),
        ):
            if names:
                top = QTreeWidgetItem([title])
                for other in names:
                    row = QTreeWidgetItem([game_names.shown(other, self.tag)])
                    row.setData(0, NAME, other)
                    top.addChild(row)
                self.links.addTopLevelItem(top)
        data = game_names.data_names(body, self.tag)
        if data:
            top = QTreeWidgetItem([_tr('Data')])
            for label, address in data:
                top.addChild(QTreeWidgetItem([label, f'{address:08X}']))
            self.links.addTopLevelItem(top)
        self.links.expandAll()
        self.links.resizeColumnToContents(0)
        self.routine_shown.emit(self.tag, name)

    def _follow(self, item, _column=0):
        name = item.data(0, NAME)
        if name:
            self.show_routine(name)
            return
        line = item.data(0, LINE)
        if line is not None:
            cursor = self.code.textCursor()
            cursor.setPosition(self.code.document().findBlockByNumber(line).position())
            self.code.setTextCursor(cursor)
            self.code.centerCursor()

    def _go_back(self):
        if self._history:
            self.show_routine(self._history.pop(), remember=False)
            self.back.setEnabled(bool(self._history))
