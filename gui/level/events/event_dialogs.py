"""The dialogs for adding and changing actions, conditions and dialogue."""

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from game.events import event_script as script
from gui.i18n import N_, tr as _tr


class EventCommandDialog(QDialog):
    """RPG Maker's Event Command window: a tab per kind of command, each a
    two-column grid of buttons. Clicking one picks it."""

    GROUPS = (
        (N_('Message'), (0, 1, 40)),
        (N_('Sound'), (46, 47, 11, N_('End conversation music'))),
        (N_('Wait'), (5, 6, 7, 8, 9, 10, N_('Wait: message to close'), N_('Wait: quest display to finish'))),
        (N_('Flow / Progress'), (12, 'If event state…', 'If area progress…')),
        (N_('Animation'), (30,)),
        (N_('Move / Turn'), ('Move / Turn…',)),
        (N_('Camera'), (22, 23, 24)),
    )
    last_tab = 0

    def __init__(self, parent, choices, title=N_('Event Command')):
        super().__init__(parent)
        self.setWindowTitle(_tr(title))
        self.choice = None
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        by_key = {}
        for label, data in choices:
            by_key.setdefault(label if isinstance(data, tuple) else data, (label, data))
        used = set()
        for name, keys in self.GROUPS:
            picked = [by_key[k] for k in keys if k in by_key]
            used.update(k for k in keys if k in by_key)
            if picked:
                self._page(_tr(name), picked)
        rest = [v for k, v in by_key.items() if k not in used]
        if rest:
            self._page(_tr('Other'), rest)
        self.tabs.setCurrentIndex(min(EventCommandDialog.last_tab, self.tabs.count() - 1))
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(_tr('Cancel'))
        cancel.setFixedWidth(88)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        layout.addLayout(row)

    def _page(self, name, picked):
        page = QWidget()
        grid = QGridLayout(page)
        grid.setSpacing(0)
        grid.setContentsMargins(6, 6, 6, 6)
        rows = (len(picked) + 1) // 2
        for n, (label, data) in enumerate(picked):
            b = QPushButton(_tr(label))
            b.setMinimumSize(180, 24)
            b.clicked.connect(lambda _=False, d=data: self.pick(d))
            grid.addWidget(b, n % rows, n // rows)
        grid.setRowStretch(rows, 1)
        self.tabs.addTab(page, name)

    def pick(self, data):
        self.choice = data
        EventCommandDialog.last_tab = self.tabs.currentIndex()
        self.accept()


class MoveTurnDialog(QDialog):
    """The Move / Turn action: who moves or turns, then how."""

    def __init__(self, parent, command=None):
        super().__init__(parent)
        self.setWindowTitle(_tr('Move / Turn'))
        self.choice = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.who = QComboBox()
        self.what = QComboBox()
        for who in dict.fromkeys(w for w, _a, _o, _v in script.MOVE_TURN):
            self.who.addItem(_tr(who), who)
        form.addRow(_tr('Who'), self.who)
        form.addRow(_tr('What'), self.what)
        self.who.currentIndexChanged.connect(self.fill)
        key = script.move_turn_key(command) if command is not None else None
        if key:
            self.who.setCurrentIndex(self.who.findData(key[0]))
        self.fill()
        if key:
            self.what.setCurrentIndex(self.what.findData(key[1]))
        note = QLabel(
            _tr(
                "Only combinations that have a game command are listed. Set positions and angles "
                "afterwards in the command’s parameters."
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        row.addStretch()
        ok = QPushButton(_tr('OK'))
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        layout.addLayout(row)

    def fill(self):
        self.what.clear()
        for who, what, _op, _values in script.MOVE_TURN:
            if who == self.who.currentData():
                self.what.addItem(_tr(what), what)

    def accept(self):
        for who, what, op, values in script.MOVE_TURN:
            if who == self.who.currentData() and what == self.what.currentData():
                self.choice = (op, tuple(values))
                break
        super().accept()


class ConditionEditDialog(QDialog):
    """One page condition, chosen from lists: an item Tomba has (the game's item list), a quest
    event (its title list and a state), a story byte, or which NPC of its kind this is. `.test`
    is the result.
    """

    KINDS = (
        ('item', N_('Tomba carries an item')),
        ('using', N_('Tomba is using an item')),
        ('contact', N_("An item was used on this NPC")),
        ('event', N_('A quest event')),
        ('progress', N_('A story progress byte')),
        ('variant', N_("Variant of this NPC")),
    )
    HOW = (N_('has at least'), N_('has at most'), N_('has exactly'), N_('has none'))
    STATES = (
        N_('is not started'),
        N_('has started'),
        N_('is cleared'),
        N_('is not cleared'),
        N_('is exactly step'),
        N_('is at least step'),
        N_('is at most step'),
    )

    def __init__(self, parent, test=None, kind='item', variant=None):
        super().__init__(parent)
        self.setWindowTitle(_tr('Condition'))
        self.resize(480, 260)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.kind = QComboBox()
        for key, text in self.KINDS:
            self.kind.addItem(_tr(text), key)
        form.addRow(_tr('Condition'), self.kind)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        def page(*rows):
            box = QWidget()
            inner = QFormLayout(box)
            inner.setContentsMargins(0, 0, 0, 0)
            for label, widget in rows:
                inner.addRow(label, widget)
            self.stack.addWidget(box)

        def names_combo(names, count):
            combo = QComboBox()
            combo.setEditable(True)
            combo.setMaxVisibleItems(24)
            combo.setMinimumWidth(320)
            for n, name in (sorted(names.items()) if names else [(n, '') for n in range(count)]):
                combo.addItem(f'{n} - {name}' if name else str(n), n)
            return combo

        spin = lambda low, high, value=0: (lambda b: (b.setRange(low, high), b.setValue(value), b)[2])(
            QSpinBox()
        )
        self.item = names_combo(script._names.get('items', {}), 256)
        self.how = QComboBox()
        self.how.addItems([_tr(t) for t in self.HOW])
        self.count = spin(0, 255, 1)
        page((_tr('Item'), self.item), (_tr('Tomba'), self.how), (_tr('How many'), self.count))
        self.used = names_combo(script._names.get('items', {}), 256)
        self.usedhow = QComboBox()
        self.usedhow.addItems((_tr('is the item he is using'), _tr('is not the item he is using')))
        page((_tr('Item'), self.used), (_tr('This'), self.usedhow))
        self.touch = QComboBox()
        self.touch.addItems((_tr("was used on this NPC"), _tr('has not touched this NPC')))
        page((_tr('A used item'), self.touch))
        self.event = names_combo(script._names.get('events', {}), 139)
        self.state = QComboBox()
        self.state.addItems([_tr(t) for t in self.STATES])
        self.step = spin(1, 254, 1)
        page((_tr('Event'), self.event), (_tr('The event'), self.state), (_tr('Step'), self.step))
        self.byte = spin(0, 255)
        self.rel = QComboBox()
        self.rel.addItems((_tr('equal to'), _tr('not equal to'), _tr('at least'), _tr('at most')))
        self.value = spin(0, 255)
        page(
            (_tr('Progress byte number'), self.byte),
            (_tr('The byte is'), self.rel),
            (_tr('Value'), self.value),
        )
        self.variant = spin(0, 255, variant if variant is not None else 0)
        page((_tr('Scene-record variant'), self.variant))
        self.kind.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.how.currentIndexChanged.connect(lambda i: self.count.setEnabled(i != 3))
        self.state.currentIndexChanged.connect(lambda i: self.step.setEnabled(i >= 4))
        buttons = QHBoxLayout()
        buttons.addStretch()
        ok = QPushButton(_tr('OK'))
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        self._load(test, kind)
        self.step.setEnabled(self.state.currentIndex() >= 4)
        self.count.setEnabled(self.how.currentIndex() != 3)

    def _select(self, combo, number):
        i = combo.findData(number)
        if i >= 0:
            combo.setCurrentIndex(i)
        else:
            combo.setEditText(str(number))

    def _number(self, combo):
        data = (
            combo.itemData(combo.currentIndex())
            if combo.currentText() == combo.itemText(combo.currentIndex())
            else None
        )
        if data is not None:
            return data
        digits = ''.join(ch for ch in combo.currentText().split('-')[0] if ch.isdigit())
        return int(digits) if digits else 0

    def _load(self, test, kind):
        if test is not None:
            kind = test['kind']
        if kind == 'used':
            kind = 'using'
        self.kind.setCurrentIndex(max(0, [k for k, _ in self.KINDS].index(kind)))
        self.stack.setCurrentIndex(self.kind.currentIndex())
        if test is None:
            return
        op, value, index = test['op'], test['value'], test['index']
        if kind == 'item':
            self._select(self.item, index)
            if value == 0 and op in ('le', 'eq'):
                self.how.setCurrentIndex(3)
            else:
                self.how.setCurrentIndex({'ge': 0, 'le': 1, 'eq': 2}.get(op, 2))
                self.count.setValue(value)
        elif kind in ('using', 'used'):
            self._select(self.used, value if test['kind'] == 'used' else 0)
            self.usedhow.setCurrentIndex(1 if (test['kind'] == 'used' and op == 'ne') else 0)
        elif kind == 'contact':
            self.touch.setCurrentIndex(1 if op == 'ne' else 0)
        elif kind == 'event':
            self._select(self.event, index)
            state = {('eq', 0): 0, ('ne', 0): 1, ('eq', 255): 2, ('ne', 255): 3}.get((op, value))
            if state is None:
                state = {'eq': 4, 'ge': 5, 'le': 6}.get(op, 4)
                self.step.setValue(max(1, min(254, value)))
            self.state.setCurrentIndex(state)
        elif kind == 'progress':
            self.byte.setValue(index)
            self.rel.setCurrentIndex({'eq': 0, 'ne': 1, 'ge': 2, 'le': 3}[op])
            self.value.setValue(value)
        else:
            self.variant.setValue(value)

    @property
    def test(self):
        kind = self.kind.currentData()
        if kind == 'using':
            return dict(
                kind='used',
                index=0,
                op=('eq', 'ne')[self.usedhow.currentIndex()],
                value=self._number(self.used),
            )
        if kind == 'contact':
            return dict(kind='contact', index=0, op=('eq', 'ne')[self.touch.currentIndex()], value=2)
        if kind == 'item':
            how = self.how.currentIndex()
            index = self._number(self.item)
            if how == 3:
                return dict(kind='item', index=index, op='eq', value=0)
            return dict(kind='item', index=index, op=('ge', 'le', 'eq')[how], value=self.count.value())
        if kind == 'event':
            state = self.state.currentIndex()
            index = self._number(self.event)
            fixed = (('eq', 0), ('ne', 0), ('eq', 255), ('ne', 255))
            if state < 4:
                return dict(kind='event', index=index, op=fixed[state][0], value=fixed[state][1])
            return dict(kind='event', index=index, op=('eq', 'ge', 'le')[state - 4], value=self.step.value())
        if kind == 'progress':
            return dict(
                kind='progress',
                index=self.byte.value(),
                op=('eq', 'ne', 'ge', 'le')[self.rel.currentIndex()],
                value=self.value.value(),
            )
        return dict(kind='variant', index=0, op='eq', value=self.variant.value())


class PageConditionDialog(QDialog):
    """ "Run this page only if ..." - Tomba has an item, an event is in some state,
    a story byte has a value, the NPC is a given variant. All must hold; when they
    do not, the NPC runs the page it ran before (the Else). With `tests` given it
    changes the conditions of a page already made."""

    def __init__(self, parent, variant=None, tests=None):
        super().__init__(parent)
        self.setWindowTitle(_tr('Page conditions'))
        self.resize(560, 420)
        self.variant = variant
        layout = QVBoxLayout(self)
        editing = tests is not None
        note = QLabel(
            (
                _tr(
                    "This page runs only when ALL of these are true. Otherwise the NPC runs the "
                    "original page (the “Else”). Double-click a condition to change it."
                )
            )
            if editing
            else (
                _tr(
                    "A copy of this page will run only when ALL of these are true. Otherwise the "
                    "NPC runs the original page (the “Else”). You can then edit the copy and the "
                    "original separately."
                )
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        self.list.itemDoubleClicked.connect(lambda _item: self.edit())
        row = QHBoxLayout()
        for text, kind in (
            (_tr('Tomba has item…'), 'item'),
            (_tr('Tomba is using item…'), 'using'),
            (_tr('Item touched this NPC…'), 'contact'),
            (_tr('Event…'), 'event'),
            (_tr('Story progress…'), 'progress'),
            (_tr('This NPC is variant…'), 'variant'),
        ):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, k=kind: self.add(k))
            row.addWidget(b)
        layout.addLayout(row)
        row = QHBoxLayout()
        change = QPushButton(_tr('Change selected…'))
        change.clicked.connect(self.edit)
        row.addWidget(change)
        remove = QPushButton(_tr('Remove selected'))
        remove.clicked.connect(self.remove)
        row.addWidget(remove)
        row.addStretch()
        ok = QPushButton(_tr('OK'))
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        layout.addLayout(row)
        for test in tests or ():
            self._add(test)

    @property
    def tests(self):
        return [self.list.item(n).data(Qt.ItemDataRole.UserRole) for n in range(self.list.count())]

    def _add(self, test):
        item = QListWidgetItem(script.test_text(test))
        item.setData(Qt.ItemDataRole.UserRole, test)
        self.list.addItem(item)

    def remove(self):
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))

    def add(self, kind):
        dialog = ConditionEditDialog(self, kind=kind, variant=self.variant)
        if not dialog.exec():
            return
        test = dialog.test
        # An item id stays in src_LastUsedItem after the item is used: say he is using one right now as well.
        if (
            test['kind'] == 'used'
            and test['op'] == 'eq'
            and not any(t['kind'] == 'using' for t in self.tests)
        ):
            self._add(dict(kind='using', index=0, op='ne', value=0))
        self._add(test)

    def edit(self):
        item = self.list.currentItem()
        if item is None:
            return
        dialog = ConditionEditDialog(self, item.data(Qt.ItemDataRole.UserRole), variant=self.variant)
        if dialog.exec():
            test = dialog.test
            item.setData(Qt.ItemDataRole.UserRole, test)
            item.setText(script.test_text(test))


class LogicDialog(QDialog):
    """The conditions in an NPC's native code, as If / Then: the tests before each page (outermost
    first), merged into a tree, with the page's action at the end. Double-click a page to open
    it.
    """

    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle(_tr("NPC logic - conditions of each page"))
        self.resize(900, 640)
        self.choice = None
        layout = QVBoxLayout(self)
        note = QLabel(
            _tr(
                "Read from this NPC’s native code. Each branch is a test before a page starts; "
                "“?” is a value that the editor could not determine. Pages for other NPCs of the "
                "same handler are included unless hidden."
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([_tr('If … then …'), _tr('Rows')])
        self.tree.setColumnWidth(0, 700)
        layout.addWidget(self.tree, 1)
        self.tree.itemDoubleClicked.connect(self._open)
        close = QPushButton(_tr('Close'))
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        self._build(editor)
        self.tree.expandAll()

    def _gist(self, editor, n, binding):
        try:
            nodes = script.read_graph(script.reader(editor.exe, editor.overlay), binding.script)
        except ValueError:
            return _tr('Page {0}').format(n + 1), 0
        parts = []
        for c in nodes:
            if c.opcode in (0, 1, 62, 18, 19, 40, 41) or (c.opcode in (5, 6, 9, 10, 40) and not parts):
                parts.append(editor.describe(c)[:90])
            if len(parts) >= 3:
                break
        return _tr('Page {0}: ').format(n + 1) + (
            ' / '.join(parts) if parts else editor.describe(nodes[0])[:90] if nodes else ''
        ), len(nodes)

    def _build(self, editor):
        nodes = {}
        for n, binding in enumerate(editor.bindings):
            if binding.table:
                continue
            if n in getattr(editor, '_other_pages', set()) and not editor.show_others.isChecked():
                continue
            path = list(reversed(editor._page_conditions(binding)))
            parent = self.tree.invisibleRootItem()
            key = ()
            for test in path:
                key += (test,)
                if key not in nodes:
                    item = QTreeWidgetItem(parent, ['If ' + script.plain_condition(test), ''])
                    f = item.font(0)
                    f.setBold(True)
                    item.setFont(0, f)
                    nodes[key] = item
                parent = nodes[key]
            text, count = self._gist(editor, n, binding)
            leaf = QTreeWidgetItem(parent, [('→ ' if path else 'Always → ') + text, str(count)])
            leaf.setData(0, Qt.ItemDataRole.UserRole, n)

    def _open(self, item, _column):
        n = item.data(0, Qt.ItemDataRole.UserRole)
        if n is not None:
            self.choice = n
            self.accept()


class DragSpinBox(QSpinBox):
    """A number field you can also drag: press in it and move the mouse up
    (more) or down (less), a step per few pixels - Shift for ten. A click
    without moving edits as usual."""

    PIXELS = 4

    def __init__(self, *args):
        super().__init__(*args)
        self._drag = None
        self.lineEdit().installEventFilter(self)
        self.setToolTip(_tr('Drag up or down to change it (Shift: x10), or type a value.'))

    def eventFilter(self, watched, event):
        from PyQt6.QtCore import QEvent

        kind = event.type()
        if (
            kind == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and self.isEnabled()
        ):
            self._drag = (event.globalPosition().y(), self.value(), False)
        elif kind == QEvent.Type.MouseMove and self._drag is not None:
            y, start, moved = self._drag
            delta = int((y - event.globalPosition().y()) / self.PIXELS)
            if delta or moved:
                step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
                self._drag = (y, start, True)
                self.lineEdit().setCursor(Qt.CursorShape.SizeVerCursor)
                self.setValue(start + delta * step)
                return True
        elif kind == QEvent.Type.MouseButtonRelease and self._drag is not None:
            moved = self._drag[2]
            self._drag = None
            self.lineEdit().unsetCursor()
            if moved:
                return True
        return super().eventFilter(watched, event)


class CommandDialog(QDialog):
    """Editing one command: its parameters, then only the panes it needs
    (the line and its voice, the model and its animation, the path, the
    native code). OK keeps the edits, Cancel puts the command back."""

    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle(_tr('Edit Command'))
        self.resize(980, 700)
        layout = QVBoxLayout(self)
        self.title = QLabel()
        self.title.setWordWrap(True)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        layout.addWidget(self.title)
        self.body = QVBoxLayout()
        layout.addLayout(self.body, 1)
        row = QHBoxLayout()
        row.addStretch()
        ok = QPushButton(_tr('OK'))
        ok.setFixedWidth(88)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.setFixedWidth(88)
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        layout.addLayout(row)

    def showEvent(self, event):
        super().showEvent(event)
        # The model viewers inside are created hidden and shown with the dialog. A GL surface that
        # was not painted yet can show old contents of video memory, so all of them are repainted a
        # moment after the dialog opens and once more later.
        from PyQt6.QtOpenGLWidgets import QOpenGLWidget

        for delay in (0, 60, 250):
            QTimer.singleShot(delay, lambda: [w.update() for w in self.findChildren(QOpenGLWidget)])


class ShowTextDialog(QDialog):
    """RPG Maker's Show Text window: the line itself, edited in place.
    'Choose line…' picks another entry of the area's TXTD."""

    def __init__(self, parent, bank, master, entry, title=N_('Show Text')):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(520, 220)
        self.bank, self.master, self.entry = bank, master, entry
        layout = QVBoxLayout(self)
        self.where = QLabel()
        layout.addWidget(self.where)
        self.text = QPlainTextEdit()
        self.text.setFont(QFont('Consolas', 10))
        layout.addWidget(self.text, 1)
        row = QHBoxLayout()
        pick = QPushButton(_tr('Choose line…'))
        pick.clicked.connect(self.choose)
        row.addWidget(pick)
        row.addStretch()
        ok = QPushButton(_tr('OK'))
        ok.setFixedWidth(88)
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.setFixedWidth(88)
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.show_entry()

    def show_entry(self):
        self.where.setText(
            _tr("Dialogue {0}, entry {1}. Control codes like {{$END}} are shown as written in "
                "the text.").format(
                self.master, self.entry
            )
        )
        self.text.setPlainText(self.bank['entries'][self.master]['entries'][self.entry]['text'])

    def choose(self):
        picker = DialoguePicker(self, self.bank, self.master, self.entry)
        if picker.exec() and picker.chosen() is not None:
            self.master, self.entry = picker.chosen()
            self.show_entry()


class MessagePicker(QDialog):
    """Choose one of the resident System messages (command 40, modes 0/1)."""

    def __init__(self, parent, messages, current=0):
        super().__init__(parent)
        self.setWindowTitle(_tr('Choose system message'))
        self.resize(560, 460)
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        for n, text in enumerate(messages):
            self.list.addItem(f'{n:3d}  ' + plain_line(text))
        if 0 <= current < len(messages):
            self.list.setCurrentRow(current)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        row = QHBoxLayout()
        row.addStretch()
        ok = QPushButton(_tr('OK'))
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        layout.addLayout(row)


class DialoguePicker(QDialog):
    """Choose a dialogue master and entry from the area's TXTD."""

    def __init__(self, parent, bank, master=None, entry=None):
        super().__init__(parent)
        self.setWindowTitle(_tr('Choose dialogue'))
        self.resize(720, 520)
        self.bank = bank
        layout = QVBoxLayout(self)
        self.masters = QComboBox()
        for n, m in enumerate(bank['entries']):
            first = next((plain_line(e['text']) for e in m['entries'] if plain_line(e['text'])), '')
            self.masters.addItem(
                _tr('Dialogue {0} ({1} entries) - {2}').format(n, len(m["entries"]), first[:50]), n
            )
        layout.addWidget(self.masters)
        self.entries = QListWidget()
        layout.addWidget(self.entries, 1)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumHeight(110)
        layout.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch()
        ok = QPushButton(_tr('Use this line'))
        ok.clicked.connect(self.accept)
        cancel = QPushButton(_tr('Cancel'))
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.masters.currentIndexChanged.connect(self.fill)
        self.entries.currentRowChanged.connect(self.show_line)
        self.entries.itemDoubleClicked.connect(lambda *_: self.accept())
        if master is not None and 0 <= master < self.masters.count():
            self.masters.setCurrentIndex(master)
        self.fill(self.masters.currentIndex())
        if entry is not None and 0 <= entry < self.entries.count():
            self.entries.setCurrentRow(entry)

    def fill(self, index):
        self.entries.clear()
        for n, e in enumerate(self.bank['entries'][index]['entries'] if index >= 0 else ()):
            self.entries.addItem(f'{n:3d}  ' + plain_line(e['text']))
        self.entries.setCurrentRow(0)

    def show_line(self, row):
        m = self.masters.currentIndex()
        entries = self.bank['entries'][m]['entries'] if m >= 0 else []
        self.text.setPlainText(entries[row]['text'] if 0 <= row < len(entries) else '')

    def chosen(self):
        if self.masters.currentIndex() < 0 or self.entries.currentRow() < 0:
            return None
        return self.masters.currentData(), self.entries.currentRow()


def plain_line(text):
    """A dialogue entry on one line: control codes ({$...}) and line breaks
    become spaces, so the text after a break is kept, not dropped."""
    import re

    return ' '.join(re.sub(r'\{\$[^}]*\}', ' ', text.replace('\n', ' ')).split())
