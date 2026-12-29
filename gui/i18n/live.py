"""Re-render text already on screen when the language changes.

Widgets only keep the finished string, so each one is matched back to its
catalog entry: exactly, or against the entry's {0} template for filled-in ones.
"""

import re
import string
import traceback

from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtGui import QAction, QStandardItemModel, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QSpinBox,
    QTableWidget,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItemIterator,
    QWidget,
)

# What the app puts around a name: unsaved/playing marks, level numbers, counts.
_WRAP = re.compile(
    r"^(\s*(?:⧖ |• )?"
    r"(?:\d+-[0-9A-F]+ |\d+\.\d+ |AREA_[0-9A-F]{2} )?)(.*?)"
    r"((?: \(\d+\))?(?: \*| ♫|\*|♫)?(?:\.[A-Z]{3,5})?\*?\s*)$",
    re.S,
)
_SPLIT = re.compile(r"(<br>|\n| {2,})")
# tried in turn, so "chest: contents" stays whole inside a comma list
_LISTS = (re.compile(r"( - )"), re.compile(r"(, | \| )"), re.compile(r"( \(|\))"), re.compile(r"(: (?=\D))"))
_ROLES = (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.StatusTipRole)

# translation -> catalog key it was made from, so a round trip is exact
_made = {}
# the same for whole strings: what was on screen -> its English
_origin = {}


def _english(key):
    return key[1] if isinstance(key, tuple) else key


def _fields(template):
    return list(string.Formatter().parse(template))


class Translator:
    """Turns text shown in the old language into the new one."""

    def __init__(self, old, new):
        self.exact, self.patterns, self.cache = {}, [], {}
        pairs = []
        # plain entries last, so they win over context ones
        for key in sorted(set(old) | set(new), key=lambda k: isinstance(k, str)):
            shown = old.get(key, _english(key))
            wanted = new.get(key, _english(key))
            self.exact[shown] = wanted, key
            pairs.append((key, shown, wanted))
        for shown, key in _made.items():
            if old.get(key, _english(key)) == shown:
                self.exact[shown] = new.get(key, _english(key)), key
                pairs.append((key, shown, self.exact[shown][0]))
        for key, shown, wanted in pairs:
            if "{" in shown:
                self._pattern(shown, wanted)
        # longest first, so a sentence goes before the words inside it
        self.fragments = sorted(
            (
                shown
                for shown, (wanted, key) in self.exact.items()
                # short phrases turn up inside untranslated prose
                if shown != wanted and " " in shown
                # judged on the English, so both directions agree
                and (len(_english(key)) >= 16 or not shown[0].isalnum()) and "{" not in shown
            ),
            key=len,
            reverse=True,
        )
        # most literal text first: the most specific template wins
        self.patterns.sort(key=lambda p: -p[0])

    def _pattern(self, shown, wanted):
        try:
            parts, target = _fields(shown), _fields(wanted)
        except ValueError:
            return
        regex, names, anchor, size, auto = "", [], "", 0, 0
        for literal, name, spec, _conv in parts:
            regex += re.escape(literal)
            size += len(literal)
            if len(literal) > len(anchor):
                anchor = literal
            if name is None:
                continue
            if name == "":
                name, auto = str(auto), auto + 1
            if name in names:
                regex += "(?P=f%d)" % names.index(name)
            else:
                # a numeric format only ever printed a number
                numeric = spec and spec[-1] in ",dfXx%"
                regex += "(?P<f%d>%s)" % (len(names), r"[-+0-9A-Fa-f,. %]*?" if numeric else ".*?")
                names.append(name)
        # "{0}: {1}" and the like would match anything
        if names and sum(c.isalpha() for c in re.sub(r"\{[^}]*\}", "", shown)) >= 2:
            self.patterns.append((size, anchor, re.compile(regex, re.S), names, target))

    def __call__(self, text):
        if not text:
            return text
        found = self.cache.get(text)
        if found is None:
            found = self.cache[text] = self._translate(text)
        return found

    def _known(self, text):
        """An exact entry, remembering which one it was."""
        if text not in self.exact:
            return None
        wanted, key = self.exact[text]
        if wanted != text:
            _made[wanted] = key
        return wanted

    def _translate(self, text):
        found = self._known(text)
        if found is not None:
            return found
        head, core, tail = _WRAP.match(text).groups()
        if core != text and core in self.exact:
            return head + self._known(core) + tail
        # several whole entries joined together beat one loose template
        parts = _SPLIT.split(text)
        if len(parts) > 1 and all(
            p in self.exact or _SPLIT.fullmatch(p) or not any(c.isalpha() for c in p) for p in parts
        ):
            return "".join(self.exact[p][0] if p in self.exact else p for p in parts)
        for size, anchor, regex, names, target in self.patterns:
            if anchor not in text:
                continue
            match = regex.fullmatch(text)
            # a field spanning lines, or a long one in a thin template, is
            # prose that merely contains the words
            if (
                match
                and not any("\n" in g or (size < 6 and len(g) > 60) for g in match.groups())
                and not (regex.pattern.endswith(".*?)") and match.groups() and " - " in match.groups()[-1])
            ):
                return self._fill(match, names, target)
        # before splitting: some entries begin with a newline or ". "
        glued = self._pieces(text)
        parts = _SPLIT.split(glued)
        if len(parts) > 1:
            return "".join(p if _SPLIT.fullmatch(p) else self(p) for p in parts)
        for lists in _LISTS:
            parts = lists.split(glued)
            if len(parts) > 1:
                return "".join(p if lists.fullmatch(p) else self(p) for p in parts)
        return glued

    def _pieces(self, text):
        """Text glued together from several entries: swap each one found."""
        if " " not in text:
            return text
        for shown in self.fragments:
            if shown in text:
                wanted = self._known(shown)
                # whole words only, where the entry starts or ends with one
                before = r"(?<!\w)" if shown[0].isalnum() else ""
                after = r"(?!\w)" if shown[-1].isalnum() else ""
                text = re.sub(before + re.escape(shown) + after, lambda _m: wanted, text)
        for size, anchor, regex, names, target in self.patterns:
            # only templates closed by words on both ends can be found mid-text
            if (
                size >= 6
                and anchor in text
                and not regex.pattern.startswith("(?P<")
                and not regex.pattern.endswith(".*?)")
            ):
                text = regex.sub(lambda m: self._fill(m, names, target), text)
        return text

    def _fill(self, match, names, target):
        out, auto = "", 0
        for literal, name, spec, _conv in target:
            out += literal
            if name is None:
                continue
            if name == "":
                name, auto = str(auto), auto + 1
            if name in names and spec != ".0":  # .0 drops a plural ending
                out += self(match.group("f%d" % names.index(name)))
        return out


def _put(tr, get, put):
    old = get()
    new = tr(old)
    if new != old:
        put(new)


def _item_data(tr, item_get, item_set):
    for role in _ROLES:
        value = item_get(role)
        if isinstance(value, str) and tr(value) != value:
            item_set(role, tr(value))


def _items(tr, view):
    """Rows of a tree, table or list. Cells the user types in are left alone."""
    editable = Qt.ItemFlag.ItemIsEditable
    if isinstance(view, QTreeWidget):
        rows = QTreeWidgetItemIterator(view)
        header = view.headerItem()
        todo = [header] if header else []
        while rows.value():
            todo.append(rows.value())
            rows += 1
        for item in todo:
            for c in range(view.columnCount()):
                _item_data(tr, lambda r: item.data(c, r), lambda r, v: item.setData(c, r, v))
    elif isinstance(view, QTableWidget):
        todo = [view.horizontalHeaderItem(c) for c in range(view.columnCount())]
        todo += [view.verticalHeaderItem(r) for r in range(view.rowCount())]
        todo += [view.item(r, c) for r in range(view.rowCount()) for c in range(view.columnCount())]
        for item in todo:
            if item is not None:
                _item_data(tr, item.data, item.setData)
    elif isinstance(view, QListWidget):
        for i in range(view.count()):
            item = view.item(i)
            if not item.flags() & editable:
                _item_data(tr, item.data, item.setData)
    elif isinstance(view.model(), QStandardItemModel):
        model = view.model()
        game = view.property("game_text")  # only folders and headers are ours
        todo = [model.invisibleRootItem()]
        while todo:
            parent = todo.pop()
            for r in range(parent.rowCount()):
                for c in range(parent.columnCount()):
                    item = parent.child(r, c)
                    if item is not None and not (game and not item.hasChildren()):
                        _item_data(tr, item.data, lambda r, v: item.setData(v, r))
                        todo.append(item)
        for c in range(model.columnCount()):
            _item_data(
                tr,
                lambda r: model.headerData(c, Qt.Orientation.Horizontal, r),
                lambda r, v: model.setHeaderData(c, Qt.Orientation.Horizontal, v, r),
            )


def _widget(tr, w):
    for get, put in (
        ("toolTip", "setToolTip"),
        ("statusTip", "setStatusTip"),
        ("whatsThis", "setWhatsThis"),
        ("accessibleName", "setAccessibleName"),
    ):
        _put(tr, getattr(w, get), getattr(w, put))
    if w.isWindow():
        _put(tr, w.windowTitle, w.setWindowTitle)
    if isinstance(w, (QAbstractButton, QLabel)):
        _put(tr, w.text, w.setText)
    if isinstance(w, (QMenu, QGroupBox)):
        _put(tr, w.title, w.setTitle)
    if isinstance(w, QDockWidget):
        _put(tr, w.windowTitle, w.setWindowTitle)
    if isinstance(w, QLineEdit):
        _put(tr, w.placeholderText, w.setPlaceholderText)
        if w.isReadOnly():
            _put(tr, w.text, w.setText)
    if isinstance(w, (QSpinBox, QDoubleSpinBox)):
        _put(tr, w.prefix, w.setPrefix)
        _put(tr, w.suffix, w.setSuffix)
    if isinstance(w, QAbstractSpinBox):
        _put(tr, w.specialValueText, w.setSpecialValueText)
    if isinstance(w, QProgressBar):
        _put(tr, w.format, w.setFormat)
    if isinstance(w, (QPlainTextEdit, QTextEdit)):
        _put(tr, w.placeholderText, w.setPlaceholderText)
        # read-only panels only: never touch what the user is editing
        if w.isReadOnly():
            lines = w.toPlainText().split("\n")
            new = [tr(line) for line in lines]
            if new != lines:
                at = w.verticalScrollBar().value()
                w.setPlainText("\n".join(new))
                w.moveCursor(QTextCursor.MoveOperation.Start)
                w.verticalScrollBar().setValue(at)
    if isinstance(w, QTabWidget):
        for i in range(w.count()):
            _put(tr, lambda: w.tabText(i), lambda t: w.setTabText(i, t))
            _put(tr, lambda: w.tabToolTip(i), lambda t: w.setTabToolTip(i, t))
    if isinstance(w, QComboBox):
        for i in range(w.count()):
            _item_data(tr, lambda r: w.itemData(i, r), lambda r, v: w.setItemData(i, v, r))
        if w.isEditable():
            _put(tr, w.lineEdit().placeholderText, w.lineEdit().setPlaceholderText)
        else:
            _put(tr, w.placeholderText, w.setPlaceholderText)
    # a drop-down's popup shows the combo's own items, done above
    popup = w.parentWidget() and isinstance(w.parentWidget().parentWidget(), QComboBox)
    if isinstance(w, QAbstractItemView) and not popup:
        _items(tr, w)


def _switcher(old, new):
    """old -> new for text on screen. What we rendered from English is rendered
    from that English again, not guessed back from the translation."""
    from_old, from_english = Translator(old, new), Translator({}, new)

    def tr(text):
        english = _origin.get(text)
        if english is None:
            if not old:
                english = text
            else:
                return from_old(text)
        elif not old and new.get(english) != text and from_english(english) == text:
            return text  # already rendered, leave it
        result = from_english(english) if new else english
        if result != text:
            _origin[result] = english
        return result

    return tr


def relabel(app, old, new):
    tr = _switcher(old, new)
    objects = {}
    for top in app.topLevelWidgets():
        for obj in [top] + top.findChildren(QWidget) + top.findChildren(QAction):
            objects[id(obj)] = obj
    for obj in objects.values():
        # quiet: a retitled combo entry or cell is not an edit
        block = QSignalBlocker(obj) if not isinstance(obj, QAction) else None
        # an exception escaping a Qt callback closes the whole app
        try:
            if isinstance(obj, QAction):
                for get, put in (
                    ("text", "setText"),
                    ("iconText", "setIconText"),
                    ("toolTip", "setToolTip"),
                    ("statusTip", "setStatusTip"),
                ):
                    _put(tr, getattr(obj, get), getattr(obj, put))
            else:
                _widget(tr, obj)
        except Exception:
            traceback.print_exc()
        del block
    # panels with their own text, and everything painted by hand
    for obj in objects.values():
        if isinstance(obj, QWidget):
            if hasattr(obj, "retranslate"):
                try:
                    obj.retranslate(tr)
                except Exception:
                    traceback.print_exc()
            obj.update()
