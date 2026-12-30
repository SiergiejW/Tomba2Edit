"""Run a slow function in a thread behind a progress dialog."""

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import QProgressDialog


class _Task(QThread):
    progress = pyqtSignal(int)

    def __init__(self, function):
        super().__init__()
        self.function, self.result, self.error, self._last = function, None, None, -1

    def report(self, done, total):
        percent = int(100 * done / total) if total else 0
        if percent != self._last:
            self._last = percent
            self.progress.emit(percent)

    def run(self):
        try:
            self.result = self.function(self.report)
        except Exception as exc:
            self.error = exc


def run_task(parent, title, text, function):
    """The result of function(progress), where progress is called as progress(done, total). Raises
    what it raised."""
    dialog = QProgressDialog(text, "", 0, 100, parent)
    dialog.setWindowTitle(title)
    dialog.setCancelButton(None)
    dialog.setAutoReset(False)
    dialog.setAutoClose(False)
    dialog.setMinimumDuration(0)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    task = _Task(function)
    task.progress.connect(dialog.setValue)
    task.finished.connect(dialog.accept)
    task.start()
    dialog.exec()
    task.wait()
    dialog.deleteLater()
    if task.error is not None:
        raise task.error
    return task.result
