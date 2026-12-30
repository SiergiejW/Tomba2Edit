"""Translation > Find and Replace: searches all dialogue and the texts of MAIN.EXE and SOP.BIN."""

import contextlib
import io
import re

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QTextEdit,
    QVBoxLayout,
)
from formats.text import translation_io
from game import glossary
from gui.i18n import N_, tr as _tr

TAG = re.compile(r"\{[^{}]*\}")
MATCH_COLOR = "#e67e22"

ALL, UNCHANGED, CHANGED, TOO_LONG = "all", "unchanged", "changed", "long"
REVIEW, TERMS = "review", "terms"
NEED_ORIGINALS = (UNCHANGED, CHANGED, TERMS)
FILTERS = (
    (ALL, N_("All texts")),
    (UNCHANGED, N_("Not translated (same as on the original disc)")),
    (CHANGED, N_("Changed")),
    (TOO_LONG, N_("Lines too long for the screen")),
    (REVIEW, N_("Needs review")),
    (TERMS, N_("Glossary word not used")),
)


def pattern(needle, match_case=False, whole_words=False):
    """The search text as a regular expression. A space in it also matches a line break."""
    words = r"\s+".join(re.escape(part) for part in re.split(r"\s+", needle))
    if whole_words:
        words = r"(?<!\w)" + words + r"(?!\w)"
    return re.compile(words, 0 if match_case else re.IGNORECASE)


def matches(expression, text):
    """[(start, end)] of the matches that do not touch a {$TAG}."""
    tags = [m.span() for m in TAG.finditer(text)]
    return [
        m.span()
        for m in expression.finditer(text)
        if m.end() > m.start() and not any(m.start() < b and m.end() > a for a, b in tags)
    ]


def replaced(expression, text, new):
    """(text with every match replaced, how many there were)"""
    spans = matches(expression, text)
    for start, end in reversed(spans):
        text = text[:start] + new + text[end:]
    return text, len(spans)


def has_words(text):
    return any(c.isalpha() for c in TAG.sub("", text))


def longest_line(text):
    from formats.text.txtd_viewer import _visible_length

    return max((_visible_length(line) for line in text.split("\n")), default=0)


class _Rows(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def show(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return (_tr("File"), _tr("Text"))[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        record = self.rows[index.row()]
        if index.column() == 0:
            return record.get("file", "")
        return " ".join(TAG.sub(" ", record["text"]).split())


class ScriptSearch(QDialog):
    """Finds and replaces text in all text files at once. Replacements are pending edits, the same as
    typed ones."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.records, self.originals = [], None  # {id: original line} once a filter needed them
        self.original_texts = set()
        self.setWindowTitle(_tr("Find and Replace in All Texts"))
        self.resize(860, 620)

        self.find_box = QLineEdit()
        self.find_box.setPlaceholderText(_tr("Text to find. Empty lists all texts of the filter"))
        self.find_box.setClearButtonEnabled(True)
        self.replace_box = QLineEdit()
        self.filter_box = QComboBox()
        for key, label in FILTERS:
            self.filter_box.addItem(_tr(label), key)
        self.case_box = QCheckBox(_tr("Match case"))
        self.words_box = QCheckBox(_tr("Whole words"))

        self.model = _Rows(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 200)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.original = QPlainTextEdit()
        self.original.setReadOnly(True)
        self.original.setToolTip(_tr("The original line"))
        self.original.hide()
        self.terms = QLabel()
        self.terms.setWordWrap(True)
        self.terms.hide()
        self.count = QLabel()

        self.replace_button = QPushButton(_tr("Replace in Selected"))
        self.replace_all_button = QPushButton(_tr("Replace All"))
        self.open_button = QPushButton(_tr("Open Entry"))
        self.review_button = QPushButton(_tr("Needs Review"))
        self.review_button.setCheckable(True)
        self.review_button.setToolTip(_tr("Mark the selected texts to look at again. Saved with the project"))
        close = QPushButton(_tr("Close"))

        form = QGridLayout()
        form.addWidget(QLabel(_tr("Find:")), 0, 0)
        form.addWidget(self.find_box, 0, 1)
        form.addWidget(self.case_box, 0, 2)
        form.addWidget(self.words_box, 0, 3)
        form.addWidget(QLabel(_tr("Replace with:")), 1, 0)
        form.addWidget(self.replace_box, 1, 1)
        form.addWidget(QLabel(_tr("Show:")), 2, 0)
        form.addWidget(self.filter_box, 2, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        texts = QSplitter()
        texts.addWidget(self.original)
        texts.addWidget(self.preview)
        split.addWidget(texts)
        split.setSizes([420, 150])
        buttons = QHBoxLayout()
        buttons.addWidget(self.count, 1)
        for button in (self.review_button, self.open_button, self.replace_button, self.replace_all_button, close):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(split, 1)
        layout.addWidget(self.terms)
        layout.addLayout(buttons)

        self.find_box.textChanged.connect(self.refresh)
        self.case_box.toggled.connect(self.refresh)
        self.words_box.toggled.connect(self.refresh)
        self.filter_box.currentIndexChanged.connect(self.refresh)
        self.table.selectionModel().selectionChanged.connect(self._show_entry)
        self.table.doubleClicked.connect(lambda _index: self.open_entry())
        self.open_button.clicked.connect(self.open_entry)
        self.review_button.clicked.connect(self._mark_review)
        self.replace_button.clicked.connect(lambda: self.replace(self._selected()))
        self.replace_all_button.clicked.connect(self.replace_all)
        close.clicked.connect(self.close)

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()
        self.find_box.setFocus()
        self.find_box.selectAll()

    def changeEvent(self, event):
        # Texts may have been edited in the main window in the meantime.
        if event.type() == event.Type.ActivationChange and self.isActiveWindow() and self.records:
            self.reload()
        super().changeEvent(event)

    def reload(self):
        """Read the texts again, with the pending edits."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # the parsers print every entry
                self.records, _failed = self.window_.all_text_records()
        finally:
            QApplication.restoreOverrideCursor()
        self.refresh()

    def _expression(self):
        needle = self.find_box.text()
        if not needle.strip():
            return None
        return pattern(needle, self.case_box.isChecked(), self.words_box.isChecked())

    def _passes(self, record, which):
        text = record["text"]
        if which == TOO_LONG:
            from formats.text.txtd_viewer import SCREEN_CHAR_LIMIT

            return record["id"].startswith("txtd:") and longest_line(text) > SCREEN_CHAR_LIMIT
        if which == REVIEW:
            return record["id"] in self.window_.project_info.get("review", ())
        if which == TERMS:
            return bool(self._unused_terms(record))
        if which in (CHANGED, UNCHANGED):
            if self.originals is None:
                return False
            same = text in self.original_texts
            return has_words(text) and same if which == UNCHANGED else not same
        return True

    def _unused_terms(self, record):
        original = (self.originals or {}).get(record["id"])
        return glossary.missing(self.window_.project_info.get("glossary", ()), original, record["text"]) if original else []

    def _mark_review(self):
        self.window_.set_review([record["id"] for record in self._selected()], self.review_button.isChecked())
        self.refresh()

    def refresh(self):
        which = self.filter_box.currentData()
        if which in NEED_ORIGINALS and self.originals is None:
            self._load_originals()
        expression = self._expression()
        kept = self.table.currentIndex().row()
        rows = [
            r
            for r in self.records
            if (expression is None or matches(expression, r["text"])) and self._passes(r, which)
        ]
        self.model.show(rows)
        if rows:
            self.table.selectRow(min(max(kept, 0), len(rows) - 1))
        self._show_entry()
        self.count.setText(_tr("{0} of {1} texts").format(len(rows), len(self.records)))
        self.replace_button.setEnabled(bool(rows) and expression is not None)
        self.replace_all_button.setEnabled(bool(rows) and expression is not None)
        self.open_button.setEnabled(bool(rows))

    def _load_originals(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                found = self.window_.original_records(_tr("compare the texts with the original"))
                if found is not None:
                    self.originals = {record["id"]: record["text"] for record in found}
                    self.original_texts = set(self.originals.values())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
        finally:
            QApplication.restoreOverrideCursor()
        if self.originals is None:
            self.filter_box.setCurrentIndex(0)

    def _selected(self):
        return [self.model.rows[i.row()] for i in self.table.selectionModel().selectedRows()]

    def _show_entry(self, *_args):
        row = self.table.currentIndex().row()
        record = self.model.rows[row] if 0 <= row < len(self.model.rows) else None
        self.preview.setPlainText(record["text"] if record else "")
        original = (self.originals or {}).get(record["id"]) if record else None
        self.original.setPlainText(original or "")
        self.original.setVisible(original is not None and original != record["text"])
        review = self.window_.project_info.get("review", ())
        self.review_button.setChecked(record is not None and record["id"] in review)
        self.review_button.setEnabled(record is not None)
        unused = self._unused_terms(record) if record else []
        self.terms.setText(
            _tr("Glossary: {0}").format(", ".join(f"{word} = {translation}" for word, translation in unused))
        )
        self.terms.setVisible(bool(unused))
        marks, expression = [], self._expression()
        for start, end in matches(expression, record["text"]) if record and expression else ():
            mark = QTextEdit.ExtraSelection()
            mark.format = QTextCharFormat()
            mark.format.setBackground(QColor(MATCH_COLOR))
            cursor = QTextCursor(self.preview.document())
            cursor.setPosition(_units(record["text"], start))
            cursor.setPosition(_units(record["text"], end), QTextCursor.MoveMode.KeepAnchor)
            mark.cursor = cursor
            marks.append(mark)
        self.preview.setExtraSelections(marks)

    def open_entry(self):
        row = self.table.currentIndex().row()
        if 0 <= row < len(self.model.rows):
            self.window_.show_text_entry(self.model.rows[row]["id"])

    def replace_all(self):
        rows = list(self.model.rows)
        expression = self._expression()
        if not rows or expression is None:
            return
        total = sum(len(matches(expression, r["text"])) for r in rows)
        answer = QMessageBox.question(
            self,
            self.windowTitle(),
            _tr("Replace {0} occurrence(s) in {1} text(s)?").format(total, len(rows)),
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.replace(rows)

    def replace(self, rows):
        expression = self._expression()
        if expression is None:
            return
        changed = []
        for record in rows:
            text, count = replaced(expression, record["text"], self.replace_box.text())
            if count and text != record["text"]:
                changed.append(dict(record, text=text))
        if not changed:
            return
        grouped, _bad = translation_io.group_by_kind(changed)
        if not self.window_._offer_new_characters(grouped):
            return
        report = self.window_._apply_imported(grouped)
        self.reload()
        said = _tr("{0} text(s) changed.").format(report["entries"])
        if report["pinned"]:
            said += " " + _tr("{0} in MAIN.EXE or SOP.BIN can't be changed.").format(report["pinned"])
        self.count.setText(said)


def _units(text, at):
    """A position in `text` in UTF-16 units, which Qt counts."""
    return len(text[:at].encode("utf-16-le")) // 2
