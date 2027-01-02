"""The C of an overlay's routines, with what each one is connected to:
the assets it names, the routines it calls and the ones that call it."""

from html import escape, unescape
from pathlib import Path
import re

from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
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

from game.builds import game_build
from game.native_code import code_index, data_pages, descriptions, game_names, routine_cases, routine_groups, routine_users
from gui.i18n import tr as _tr
from gui.level.events import c_syntax

NAME, KIND = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1
LINE, ASSET = Qt.ItemDataRole.UserRole + 2, Qt.ItemDataRole.UserRole + 3
OPENED = {'Sound effect', 'Tomba animation', 'Animation', 'Model', 'Animation file', 'Effect', 'Pickup table', 'Music',
          'Song', 'Voice line', 'Item', 'Event', 'Message', 'Level', 'Level file'}  # kinds with a tab of their own
# ITEM_21 /* 0x15 */, wherever it is in the code
KINDS = {'SFX': 'Sound effect', 'TOMBA_ANIM': 'Tomba animation', 'ANIM': 'Animation', 'EFFECT': 'Effect', 'ITEM': 'Item',
         'EVENT': 'Event', 'MESSAGE': 'Message', 'MUSIC': 'Music', 'SONG': 'Song', 'AREA': 'Level'}
CONSTANT = re.compile(rf"\b({'|'.join(KINDS)})_\w+ /\* (0x[0-9a-f]+|\d+) \*/")
LABEL = re.compile(r'(\w+)(?: /\*.*?\*/)?:\s*$')  # a place that goto leads to
USES, PREVIEW = 2, 3  # columns
DATA, TYPE, LINE_OF = 'Data', 'Type', 'Line'  # kinds of targets that stay in this view
GROUPED = 'binsCode/grouped'  # the setting


class RoutineItem(QTreeWidgetItem):
    def __lt__(self, other):
        """Uses is sorted as a number."""
        column = self.treeWidget().sortColumn()
        if isinstance(self, GroupItem) and isinstance(other, GroupItem):  # always from A to Z
            descending = self.treeWidget().header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
            return (self.place < other.place) != descending
        mine, others = self.text(column), other.text(column)
        if column == USES:
            return int(mine or 0) < int(others or 0)
        return mine < others


class GroupItem(RoutineItem):
    """A group of routines. `last` puts it under the others."""

    def __init__(self, name, last):
        super().__init__([name])
        self.name, self.place = name, (last, name.casefold())
        self.setFlags(Qt.ItemFlag.ItemIsEnabled)
        font = self.font(0)
        font.setBold(True)
        self.setFont(0, font)

    def count(self):
        """The routines in it that the filter lets through. Hides the group when there are none."""
        found = 0
        for child in map(self.child, range(self.childCount())):
            found += child.count() if isinstance(child, GroupItem) else not child.isHidden()
        self.setText(0, f'{self.name} ({found})')
        self.setHidden(not found)
        return found


def _number_in_code(number):
    """A pattern for all the ways in which decompiled code writes a number."""
    size, sign = abs(number), '-' if number < 0 else ''
    return (rf"\b[A-Za-z]\w* /\* {sign}(?:0x0*{size:x}|{size}) \*/|(?<![\w-]){sign}(?:0x0*{size:x}|{size})\b|'\\x0*{number & 255:x}'|'\\{number & 255:o}'"
            rf"|\bg_AreaFile0*{size}\b")


class CodeText(QPlainTextEdit):
    """Code in which the parts that open something are bold."""

    followed = pyqtSignal(object)  # the target of the link that was clicked

    def __init__(self):
        super().__init__()
        self.highlighter = c_syntax.CHighlighter(self)
        self._pressed = None
        self.viewport().setMouseTracking(True)

    def show_code(self, text, links):
        """`links`: {line: [(start, end, target)]}."""
        self.highlighter.links = links
        self.setPlainText(text)

    def link_at(self, point):
        """(line, start, end, target) of the link under a point, or None."""
        cursor = self.cursorForPosition(point)
        block, line = cursor.block(), cursor.blockNumber()
        for start, end, target in self.highlighter.links.get(line, ()):
            cursor.setPosition(block.position() + start)
            left = self.cursorRect(cursor)
            cursor.setPosition(block.position() + end)
            right = self.cursorRect(cursor)
            if left.left() <= point.x() <= right.left() and left.top() <= point.y() <= left.bottom():
                return line, start, end, target
        return None

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        left = event.button() == Qt.MouseButton.LeftButton
        self._pressed = self.link_at(event.position().toPoint()) if left else None

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        shape = Qt.CursorShape.PointingHandCursor if self.link_at(event.position().toPoint()) else Qt.CursorShape.IBeamCursor
        self.viewport().setCursor(shape)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        pressed, self._pressed = self._pressed, None
        # Text that was selected by dragging is not a click.
        if pressed and not self.textCursor().hasSelection() and pressed == self.link_at(event.position().toPoint()):
            self.followed.emit(pressed[-1])


class BinsCodeView(QWidget):
    find_actor = pyqtSignal(str, str)  # image, routine
    play_routine = pyqtSignal(str, str)
    open_asset = pyqtSignal(str, str, str, int, int)  # image, routine, kind, number, part of a model or -1
    play_case = pyqtSignal(int)  # the line of the case in the routine that is shown
    routine_shown = pyqtSignal(str, str)  # the routine is '' when none is selected

    def __init__(self):
        super().__init__()
        self.tag = None
        self.labeler = None  # (kind, number) -> a name, or None
        self._history = []  # names of routines, and (DATA, name)
        self._shown_names = None
        self.file_of = None  # the path of the file of an image, set by the window
        self._current = None
        self._items = {}  # {routine: its row}

        self.filter = QLineEdit()
        self.filter.setPlaceholderText(_tr('Filter routines'))
        self.filter.textChanged.connect(self._filter)
        self.grouped = QCheckBox(_tr('Group by subject'))
        self.grouped.setChecked(QSettings('Tomba2Edit', 'Tomba2Edit').value(GROUPED, True, type=bool))
        self.grouped.toggled.connect(self._group)
        self.list = QTreeWidget()
        self.list.setHeaderLabels([_tr('Routine'), _tr('Address'), _tr('Uses'), '▶'])
        self.list.headerItem().setToolTip(PREVIEW, _tr('Preview'))
        self.list.headerItem().setTextAlignment(PREVIEW, Qt.AlignmentFlag.AlignCenter)
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.list.setExpandsOnDoubleClick(False)  # a click opens a group
        self.list.itemClicked.connect(lambda item, _: isinstance(item, GroupItem) and item.setExpanded(not item.isExpanded()))
        self.list.setUniformRowHeights(True)
        self.list.setSortingEnabled(True)
        self.list.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self.list.currentItemChanged.connect(lambda item, _: item and item.data(0, NAME) and self.show_routine(item.data(0, NAME)))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(lambda at: self._menu(self.list, at))
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.filter)
        ll.addWidget(self.grouped)
        ll.addWidget(self.list)

        self.back = QPushButton(_tr('Back'))
        self.back.clicked.connect(self._go_back)
        self.title = QLineEdit()
        self.title.setReadOnly(True)
        bar = QHBoxLayout()
        bar.addWidget(self.back)
        bar.addWidget(self.title, 1)
        self.about = QLabel()
        self.about.setWordWrap(True)
        self.about.setTextFormat(Qt.TextFormat.PlainText)
        self.about.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.about.hide()
        self.code = CodeText()
        self.code.followed.connect(self._follow_link)
        self.code.setReadOnly(True)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont('Consolas')
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.code.setFont(font)
        self.code.cursorPositionChanged.connect(self._mark_assets)
        self.links = QTreeWidget()
        self.links.setHeaderLabels([_tr('Connected to'), _tr('Label'), _tr('Line')])
        self.links.itemClicked.connect(self._show_line)
        self.links.itemActivated.connect(self._follow)
        self.links.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.links.customContextMenuRequested.connect(lambda at: self._menu(self.links, at))
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(bar)
        rl.addWidget(self.about)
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
        self.show_routine(name)

    def _mark(self, name):
        """Mark a routine in the list. One of MAIN.EXE is not in the list of an overlay."""
        item = self._items.get(name)
        if item is self.list.currentItem():
            return
        self.list.blockSignals(True)
        if item:
            item.setHidden(False)
            self._count()
        self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if item:
            self.list.scrollToItem(item)

    def image_of(self, name):
        """The program a routine is in: the one of the list, or MAIN.EXE for the others."""
        return self.tag if name in self._items else 'MAIN'

    def load(self, tag):
        """Fill the list with the routines of image `tag` ('A02', 'MAIN'); False when there are none."""
        self.tag, self._shown_names = tag, None
        self.list.clear()
        self._items = {}
        self._history.clear()
        self._current = None
        self.back.setEnabled(False)
        rows = [row for row in code_index.routines(tag) if row[0] not in code_index.ends_only(tag)]
        callers = code_index.callers(tag) if rows else {}
        self.list.setSortingEnabled(False)
        for name, address in rows:
            used = len(code_index.assets(name, tag))
            item = RoutineItem([game_names.shown(name, tag), f'{address:08X}' if address else '', str(used) if used else ''])
            item.setData(0, NAME, name)
            about = descriptions.describe(name, tag)
            called = _tr('Called by {0}').format(len(callers.get(name, ())))
            item.setToolTip(0, f'<p>{escape(unescape(about))}</p><p>{escape(called)}</p>' if about else called)
            self._items[name] = item
        self.mark_previews()
        self._arrange()
        for column in (1, 2, PREVIEW):
            self.list.resizeColumnToContents(column)
        self.list.setColumnWidth(1, self.list.columnWidth(1) + 24)  # the sort arrow
        self.code.clear()
        self.links.clear()
        self.title.clear()
        self.about.hide()
        self.routine_shown.emit(tag, '')
        return bool(rows)

    def mark_previews(self):
        """Mark the routines that have a preview in the release in use."""
        playable = routine_users.playable()
        for name, item in self._items.items():
            way = playable.get((self.tag, name))
            item.setText(PREVIEW, {None: '', 'asset': '▷'}.get(way, '▶'))
            item.setToolTip(PREVIEW, '' if not way else _tr('Play Routine can show an asset that it names') if way == 'asset'
                            else _tr('Play Routine can show it'))
            item.setTextAlignment(PREVIEW, Qt.AlignmentFlag.AlignCenter)

    def _menu(self, tree, at):
        item = tree.itemAt(at)
        name = item and item.data(0, NAME)
        asset = item and item.data(0, ASSET)
        if asset and asset[0] in OPENED:
            menu = QMenu(self)
            menu.addAction(_tr('Open')).triggered.connect(lambda: self._open(*asset, item.data(0, LINE)))
            menu.addAction(_tr('Show in the code')).triggered.connect(lambda: self._show_line(item))
            menu.exec(tree.viewport().mapToGlobal(at))
        elif name:
            menu = QMenu(self)
            action = menu.addAction(_tr('Find Actor in Level Editor'))
            action.triggered.connect(lambda: self.find_actor.emit(self.image_of(name), name))
            action = menu.addAction(_tr('Play Routine'))
            action.triggered.connect(lambda: self.play_routine.emit(self.image_of(name), name))
            menu.exec(tree.viewport().mapToGlobal(at))

    def _filter(self, text):
        text = text.strip().lower()
        for item in self._items.values():
            # by the name shown, by Ghidra's own (FUN_...), or by address
            found = any(text in part.lower() for part in (item.text(0), item.data(0, NAME), item.text(1)))
            item.setHidden(not found)
        self._count()
        if text:
            self.list.expandAll()
        else:
            self.list.collapseAll()
            if self.list.currentItem():
                self.list.scrollToItem(self.list.currentItem())

    def _group(self, on):
        QSettings('Tomba2Edit', 'Tomba2Edit').setValue(GROUPED, on)
        current = self.list.currentItem()
        self.list.blockSignals(True)
        self._arrange()
        self._filter(self.filter.text())
        self.list.setCurrentItem(current)
        self.list.blockSignals(False)
        if current:
            self.list.scrollToItem(current)

    def _arrange(self):
        """Put the rows in the list: in their groups, or in one long list."""
        self.list.setSortingEnabled(False)
        for item in self._items.values():  # a row survives the removal of its group only outside of it
            if item.parent():
                item.parent().removeChild(item)
            elif item.treeWidget():
                self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(item))
        self.list.clear()
        self.list.setRootIsDecorated(self.grouped.isChecked())
        if self.grouped.isChecked():
            groups, rows = {}, {}
            for name, item in self._items.items():
                rows.setdefault(routine_groups.group(name, self.tag), []).append(item)
            for path, items in rows.items():
                for depth in range(1, len(path) + 1):
                    if path[:depth] not in groups:
                        part = path[depth - 1]
                        last = (routine_groups.OTHER, routine_groups.LIBRARY).index(part) + 1 if part in (
                            routine_groups.OTHER, routine_groups.LIBRARY) else 0
                        group = groups[path[:depth]] = GroupItem(_tr(part), last)
                        above = groups.get(path[:depth - 1])
                        above.addChild(group) if above else self.list.addTopLevelItem(group)
                groups[path].addChildren(items)
            self._count()
        else:
            self.list.addTopLevelItems(list(self._items.values()))
        self.list.setSortingEnabled(True)

    def _count(self):
        for item in map(self.list.topLevelItem, range(self.list.topLevelItemCount())):
            if isinstance(item, GroupItem):
                item.count()

    def _label(self, kind, number):
        name = self.labeler(kind, number) if self.labeler else None
        return name or ''

    def _remember(self, page, remember):
        if remember and self._current and self._current != page:
            self._history.append(self._current)
        self._current = page
        self.back.setEnabled(bool(self._history))

    def _bytes_at(self, address, size):
        """(the bytes that the opened file has at an address of the US release, the name of the file, offset)."""
        overlay = game_names.OVERLAY <= address and self.tag != 'MAIN'
        image = self.tag if overlay else 'MAIN'
        path = self.file_of(image) if self.file_of else None
        try:
            there = game_build.current().address(address, image)
        except ValueError:
            there = None
        if not path or not there:
            return b'', '', 0
        data = Path(path).read_bytes()
        at = there - game_build.current().overlay_base if overlay else there - game_build.current().exe_base + 0x800
        return (data[at : at + size], Path(path).name, at) if 0 <= at < len(data) else (b'', '', 0)

    def show_data(self, word, remember=True):
        """A page on data that the code names: its bytes, and the routines that use it."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            address = data_pages.address_of(word, self.tag)
            users = data_pages.users(address or word, self.tag)
            data, file, at = self._bytes_at(address, data_pages.size(address, self.tag)) if address else (b'', '', 0)
            lines, links = data_pages.listing(address, self.tag, data) if data else ([], {})
        finally:
            QApplication.restoreOverrideCursor()
        self._remember((DATA, word), remember)
        self.title.setText(data_pages.name_of(address, self.tag) if address else word.lstrip('_'))
        place = f'0x{address:08X}. ' if address else ''
        if data:
            self.about.setText(place + _tr('{0}, offset 0x{1:X}, {2} bytes.').format(file, at, len(data)))
        elif address:
            self.about.setText(place + _tr('The game sets it while it runs, so no file has its value.'))
        else:
            self.about.setText(_tr('The address of this variable is not known.'))
        self.about.show()
        self.code.show_code('\n'.join(lines), {n: [(start, end, self._data_target(to)) for start, end, to in found]
                                               for n, found in links.items()})
        self._list_users(users)

    def show_type(self, name, offset=None, remember=True):
        """A page on a structure, at the field that is at `offset`."""
        lines, links, places = data_pages.structure_listing(name)
        self._remember((TYPE, name, offset), remember)
        self.title.setText(name)
        self.about.setText(_tr('A structure of {0} bytes. The numbers are the offsets of its fields.').format(data_pages.size_of(name)))
        self.about.show()
        self.code.show_code('\n'.join(lines), {n: [(start, end, (TYPE, to, None)) for start, end, to in found]
                                               for n, found in links.items()})
        self._list_users(data_pages.structure_users(name, self.tag))
        if offset in places:
            self._go_to(places[offset])

    def _list_users(self, users):
        self.links.clear()
        if users:
            top = QTreeWidgetItem([_tr('Used by')])
            for other in users:
                row = QTreeWidgetItem([game_names.shown(other, self.tag)])
                row.setData(0, NAME, other)
                top.addChild(row)
            self.links.addTopLevelItem(top)
        self.links.expandAll()
        self.links.resizeColumnToContents(0)
        self.routine_shown.emit(self.tag, '')

    def _data_target(self, to):
        return to if isinstance(to, str) else (DATA, data_pages.name_of(to, self.tag))

    def show_routine(self, name, remember=True):
        body = code_index.text(name, self.tag)
        if body is None:
            return
        self._remember(name, remember)
        self.title.setText(game_names.shown(name, self.tag))
        about = descriptions.describe(name, self.image_of(name))
        self.about.setText(unescape(about or ''))
        self.about.setVisible(bool(about))
        self._mark(name)
        text = game_names.shown(body, self.tag, self.labeler)
        self.code.show_code(text, self._links_in(text, name))
        self.links.clear()
        used = code_index.assets(name, self.tag, each=True)
        if used:
            top = QTreeWidgetItem([_tr('Uses')])
            for kind, number, line in used:
                row = QTreeWidgetItem([f'{_tr(kind)} 0x{number:X}', self._label(kind, number), str(line + 1)])
                row.setData(0, LINE, line)
                row.setData(0, ASSET, (kind, number))
                if kind in OPENED:
                    row.setToolTip(0, _tr('Double-click to open it'))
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
                row = QTreeWidgetItem([label, f'{address:08X}'])
                row.setData(0, KIND, label)
                row.setToolTip(0, _tr('Double-click to open it'))
                top.addChild(row)
            self.links.addTopLevelItem(top)
        self.links.expandAll()
        self.links.resizeColumnToContents(0)
        self.routine_shown.emit(self.image_of(name), name)

    def _follow(self, item, _column=0):
        name = item.data(0, NAME)
        if name:
            self.show_routine(name)
        elif item.data(0, KIND):
            self.show_data(item.data(0, KIND))
        elif item.data(0, ASSET):
            self._show_line(item)
            self._open(*item.data(0, ASSET), item.data(0, LINE))

    def _mark_assets(self):
        """Select the assets under Uses that the line with the cursor mentions."""
        line, top = self.code.textCursor().blockNumber(), self.links.topLevelItem(0)
        rows = [top.child(n) for n in range(top.childCount())] if top else []
        found = [row for row in rows if row.data(0, ASSET) and row.data(0, LINE) == line]
        if found and self.links.currentItem() not in found:
            self.links.setCurrentItem(found[0])
            self.links.scrollToItem(found[0])

    def _open(self, kind, number, line):
        """Open an asset in the tab that shows it."""
        if kind in OPENED:
            name = self._current
            part = (code_index.part_of_model(name, self.tag, line, number if kind == 'Level file' else None)
                    if kind in ('Model', 'Level file') else None)
            self.open_asset.emit(self.image_of(name), name, kind, number, -1 if part is None else part)

    def _links_in(self, text, name):
        """{line: [(start, end, target)]} of the called routines and the assets with a tab of their own. A
        target is the name of a routine, or (kind, number, line)."""
        out, called = {}, {game_names.shown(other, self.tag): other for other in code_index.callees(name, self.tag)}
        lines = text.split('\n')
        jumps = {found[1]: n for n, line in enumerate(lines) if (found := LABEL.match(line))}
        for n, line in enumerate(lines):
            for start, end, word in self._words(line) if n else ():
                to = called.get(word) or self._pointed(word)
                if word in jumps and n != jumps[word]:
                    to = LINE_OF, jumps[word]
                if to:
                    out.setdefault(n, []).append((start, end, to))
        for n, line in enumerate(lines):
            for found in CONSTANT.finditer(line):
                kind, number = KINDS[found[1]], int(found[2], 0)
                if number not in code_index.NO_ASSET.get(kind, ()):
                    out.setdefault(n, []).append((*found.span(), (kind, number, n)))
        used = [each for each in code_index.assets(name, self.tag, each=True) if each[0] in OPENED and each[2] < len(lines)]
        for kind, number, n in used:
            if kind != 'Level' or 'src_WarpDestination' not in lines[n]:
                pattern = (rf'\bAREA_{number}\b(?: /\*.*?\*/)?' if kind == 'Level' else
                           rf'\bg_AreaFile0*{number}\b' if kind == 'Level file' else _number_in_code(number))
                for found in re.finditer(pattern, lines[n], re.IGNORECASE):
                    if not any(start < found.end() and found.start() < end for start, end, _to in out.get(n, ())):
                        out.setdefault(n, []).append((*found.span(), (kind, number, n)))
            else:
                found = re.search(r'src_WarpDestination = ([^;]+);', lines[n])
                if found:
                    out.setdefault(n, []).append((*found.span(1), (kind, number, n)))
        self._link_cases(out, lines, name, used)
        for n, line in enumerate(lines):
            for start, end, word in self._words(line):
                to = (TYPE, word, None) if data_pages.is_structure(word) else (DATA, word) if data_pages.is_data(word, self.tag) else None
                if to and not any(a < end and start < b for a, b, _to in out.get(n, ())):
                    out.setdefault(n, []).append((start, end, to))
        for n, found in data_pages.field_links(lines).items():
            for start, end, kind, at in found:
                if not any(a < end and start < b for a, b, _to in out.get(n, ())):
                    out.setdefault(n, []).append((start, end, (TYPE, kind, at)))
        return out

    @staticmethod
    def _words(line):
        """[(start, end, word)] of the names in a line of code, without comments, texts and fields."""
        other = [(start, end) for start, end, kind in c_syntax.spans(line)[0]
                 if kind in ('comment', 'string', 'number', 'keyword', 'field')]
        return [(*word.span(), word[0]) for word in re.finditer(r'\b[A-Za-z_]\w*', line)
                if not any(start < word.end() and word.start() < end for start, end in other)]

    def _pointed(self, word):
        """The routine that a word names without a call, as in `actor->callback = f_DrawFireTrail`."""
        if self._shown_names is None:
            self._shown_names = {game_names.shown(name, self.tag): name for image in dict.fromkeys(('MAIN', self.tag))
                                 for name, _at in code_index.routines(image) if name not in code_index.ends_only(image)}
        return self._shown_names.get(word)

    def _link_cases(self, out, lines, name, used):
        """A case opens the music that its code plays, or the level it is for. Others play in the preview, or
        open the first thing that their code names when the routine has none."""
        targets, image = {}, self.image_of(name)
        if routine_users.runs(image, name):
            cases = routine_cases.cases(name, image)
            targets = {case.line: case.line for case in cases if not case.call}
            for case in cases:
                if case.under is not None:
                    targets.setdefault(case.under, case.line)
        for n, area in routine_cases.areas(name, image).items():
            targets[n] = 'Level', area, n
        for n, line in enumerate(lines):
            if re.match(r'\s*case ', line):
                inside = routine_cases.body(lines, n)
                named = [each for each in used if each[2] in inside]
                music = [each for each in named if each[0] in ('Music', 'Song')]
                if music or named and n not in targets:
                    targets[n] = (music or named)[0]
        for n, target in targets.items():
            span = routine_cases.span(lines[n]) if n < len(lines) else None
            if span and not any(start < span[1] and span[0] < end for start, end, _to in out.get(n, ())):
                out.setdefault(n, []).append((*span, target))

    def _follow_link(self, target):
        if isinstance(target, str):
            self.show_routine(target)
        elif isinstance(target, int):
            self.play_case.emit(target)
        elif target[0] == DATA:
            self.show_data(target[1])
        elif target[0] == TYPE:
            self.show_type(*target[1:])
        elif target[0] == LINE_OF:
            self._go_to(target[1])
        else:
            self._open(*target)

    def _show_line(self, item, _column=0):
        line = item.data(0, LINE)
        if line is not None:
            self._go_to(line)

    def _go_to(self, line):
        cursor = self.code.textCursor()
        cursor.setPosition(self.code.document().findBlockByNumber(line).position())
        self.code.setTextCursor(cursor)
        self.code.centerCursor()

    def _go_back(self):
        if self._history:
            page = self._history.pop()
            kind, *what = (None, page) if isinstance(page, str) else page
            {None: self.show_routine, DATA: self.show_data, TYPE: self.show_type}[kind](*what, remember=False)
            self.back.setEnabled(bool(self._history))
