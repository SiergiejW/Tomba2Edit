"""The program's printed output, shown in a window from Settings > Console."""

from collections import deque
import sys
import threading

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFontDatabase, QTextCursor
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from gui.i18n import tr as _tr

KEPT_WRITES = 20000
KEPT_LINES = 10000

_lock = threading.Lock()
_writes = deque(maxlen=KEPT_WRITES)
_count = 0  # every write since the start, also those no longer kept


class _Copy:
    """A standard stream that also keeps what is written. `stream` is None in the built Windows
    program, which has no console."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        global _count
        with _lock:
            _writes.append(text)
            _count += 1
        if self._stream is not None:
            self._stream.write(text)
        return len(text)

    def flush(self):
        if self._stream is not None:
            self._stream.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self._stream, name)


def capture():
    """Keep everything printed from now on."""
    for name in ("stdout", "stderr"):
        if not isinstance(getattr(sys, name), _Copy):
            setattr(sys, name, _Copy(getattr(sys, name)))


def written_since(seen):
    """(the text written after the first `seen` writes, the number of writes so far)"""
    with _lock:
        new = min(_count - seen, len(_writes))
        return "".join(list(_writes)[len(_writes) - new :]), _count


class ConsoleWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(_tr("Console"))
        self.resize(800, 450)
        self._seen = 0
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setMaximumBlockCount(KEPT_LINES)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        copy = QPushButton(_tr("Copy"))
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        clear = QPushButton(_tr("Clear"))
        clear.clicked.connect(self.text.clear)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(copy)
        buttons.addWidget(clear)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text)
        layout.addLayout(buttons)
        # Other threads print too, so the window reads the text instead of being called by them.
        self._timer = QTimer(self, interval=200)
        self._timer.timeout.connect(self.refresh)

    def refresh(self):
        text, self._seen = written_since(self._seen)
        if not text:
            return
        bar = self.text.verticalScrollBar()
        at_end = bar.value() == bar.maximum()
        cursor = QTextCursor(self.text.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        if at_end:
            bar.setValue(bar.maximum())

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)


def show(window):
    """Open the main window's console, or bring it to the front."""
    if getattr(window, "_console", None) is None:
        window._console = ConsoleWindow(window)
    console = window._console
    console.setWindowState(console.windowState() & ~Qt.WindowState.WindowMinimized)
    console.show()
    console.raise_()
    console.activateWindow()
