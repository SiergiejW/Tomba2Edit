"""Crash reports: what is in one, the "Report" window and automatic sending.

main.py writes every error to crash.log. A report has the last error of that log, the program's
version, the system and the game release. Folder names are cut from it, because they can contain the
user's name.

A report goes to GitHub as a new issue that the user reads and submits in the browser. If SERVICE is
set, it can also be sent to that address without the browser, but only after the user turned it on.
scripts/crash_service.js is the other end.
"""

import json
import os
import platform
import re
import sys
import zlib
from pathlib import Path

from PyQt6.QtCore import QObject, QSettings, QUrl, QUrlQuery
from PyQt6.QtGui import QDesktopServices, QGuiApplication
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from gui.i18n import tr as _tr
from gui.updater import REPO, _prefer_system_tls

SERVICE = ""  # https address of the service in scripts/crash_service.js; empty: no automatic sending
AUTOMATIC_KEY = "crash/send_automatically"
SEEN_KEY = "crash/log_seen"  # length of crash.log that was already offered
MAX_TRACE = 6000
MAX_URL = 7500  # GitHub refuses longer addresses
TAIL = 200_000
STARTS = ("Traceback (most recent call last):", "Fatal Python error:", "Windows fatal exception:",
          "Timeout (")


def _settings():
    return QSettings("Tomba2Edit", "Tomba2Edit")


def automatic():
    return bool(SERVICE) and _settings().value(AUTOMATIC_KEY, False, bool)


def set_automatic(on):
    _settings().setValue(AUTOMATIC_KEY, bool(on))


def clean(text):
    """`text` without the folders of quoted and bare paths, and without the user's name."""
    root = str(Path(__file__).resolve().parents[1])
    for form in {root, root.replace("\\", "/")}:
        text = re.sub(re.escape(form) + r"[\\/]", "", text, flags=re.IGNORECASE)
    home = str(Path.home())
    for form in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = re.sub(re.escape(form), "~", text, flags=re.IGNORECASE)

    def quoted(match):
        path = match[2]
        parts = re.split(r"[\\/]+", path)
        absolute = re.match(r"[A-Za-z]:[\\/]|[\\/~]", path)
        return match[1] + (".../" + parts[-1] if absolute and len(parts) > 1 else path) + match[1]

    text = re.sub(r"(['\"])([^'\"\n]*[\\/][^'\"\n]*)\1", quoted, text)
    text = re.sub(r"(?<![\w.'\"])(?:[A-Za-z]:[\\/]|~[\\/]|/(?:home|Users)/)(?:[^\\/\n:'\"]+[\\/]+)*", ".../", text)
    name = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(name) > 2:
        text = re.sub(rf"\b{re.escape(name)}\b", "<user>", text, flags=re.IGNORECASE)
    return text


def last_error(log, start=0):
    """The last error of the log file after byte `start`, or ''."""
    try:
        size = os.path.getsize(log)
        with open(log, "rb") as file:
            file.seek(max(start if start <= size else 0, size - TAIL))
            text = file.read().decode("utf-8", "replace").replace("\r\n", "\n")
    except OSError:
        return ""
    found = [m.start() for word in STARTS for m in re.finditer("^" + re.escape(word), text, re.MULTILINE)]
    if not found:
        return ""
    last = max(found)
    # A chained error has several tracebacks. They belong together.
    joined = "During handling of the above exception", "The above exception was the direct cause"
    while any(j in text[max(0, last - 200) : last] for j in joined):
        earlier = [f for f in found if f < last]
        if not earlier:
            break
        last = max(earlier)
    return text[last:].strip()


def summary(trace):
    """One line for the title."""
    lines = [line for line in trace.splitlines() if line.strip()]
    if not lines:
        return "Crash"
    if lines[0].startswith("Traceback"):
        plain = [line for line in lines if not line.startswith((" ", "Traceback"))]
        return (plain or lines)[-1][:120]
    if lines[0].startswith("Timeout"):
        return "Freeze"
    return lines[0][:120]


def build(trace, version, release=""):
    """(title, text) of the report."""
    trace = clean(trace)
    if len(trace) > MAX_TRACE:
        trace = trace[: MAX_TRACE // 3] + "\n[...]\n" + trace[-MAX_TRACE * 2 // 3 :]
    kind = "program" if getattr(sys, "frozen", False) else "source"
    facts = [
        f"Tomba2Edit {version} ({kind})",
        f"{platform.system()} {platform.release()} {platform.machine()}, Python {platform.python_version()}",
    ]
    if release:
        facts.append(f"Game: {release}")
    return f"Crash: {summary(trace)}", "\n".join(facts) + "\n\n```\n" + trace + "\n```\n"


def issue_url(title, text, steps=""):
    """The address of a new GitHub issue with the report filled in, cut to what GitHub accepts."""
    head = "What were you doing?\n" + (steps.strip() or "...") + "\n\n"
    while True:
        query = QUrlQuery()
        for key, value in (("title", title), ("body", head + text)):
            query.addQueryItem(key, bytes(QUrl.toPercentEncoding(value)).decode("ascii"))
        url = QUrl(f"https://github.com/{REPO}/issues/new")
        url.setQuery(query)
        if url.toEncoded().size() <= MAX_URL:
            return url
        # The end of the trace says the most.
        if len(text) > 600:
            text = text[:250] + "\n[...]\n" + text[250:][len(text) // 5 :]
        else:
            head = head[: len(head) // 2] + "\n\n"


class Sender(QObject):
    """Sends one report to SERVICE. `done` receives '' or what went wrong."""

    def __init__(self, done=None, parent=None):
        super().__init__(parent)
        self.done, self.network = done, QNetworkAccessManager(self)

    def send(self, title, text):
        _prefer_system_tls()
        request = QNetworkRequest(QUrl(SERVICE))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, "Tomba2Edit-crash-report")
        request.setTransferTimeout(15000)
        reply = self.network.post(request, json.dumps({"title": title, "body": text}).encode("utf-8"))
        reply.finished.connect(lambda: self._finished(reply))

    def _finished(self, reply):
        problem = "" if reply.error() == QNetworkReply.NetworkError.NoError else reply.errorString()
        reply.deleteLater()
        if self.done:
            self.done(problem)


class ReportDialog(QDialog):
    def __init__(self, title, text, heading, parent=None):
        super().__init__(parent)
        self.title = title
        self.setWindowTitle(_tr("Report a crash"))
        self.resize(640, 520)
        layout = QVBoxLayout(self)
        label = QLabel(heading)
        label.setWordWrap(True)
        layout.addWidget(label)
        layout.addWidget(QLabel(_tr("What were you doing? (optional)")))
        self.steps = QPlainTextEdit()
        self.steps.setMaximumHeight(80)
        layout.addWidget(self.steps)
        layout.addWidget(QLabel(_tr("This is the whole report. You can change it:")))
        self.text = QPlainTextEdit(text)
        layout.addWidget(self.text, 1)
        note = QLabel(
            _tr("Report on GitHub opens your browser with the report filled in. It is public, and nothing "
                "is sent until you submit it there.")
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.automatic = QCheckBox(_tr("Send reports automatically from now on"))
        self.automatic.setChecked(automatic())
        self.automatic.setVisible(bool(SERVICE))
        self.automatic.toggled.connect(set_automatic)
        layout.addWidget(self.automatic)
        row = QHBoxLayout()
        report = QPushButton(_tr("Report on GitHub"))
        report.setDefault(True)
        report.clicked.connect(self.report)
        copy = QPushButton(_tr("Copy"))
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        close = QPushButton(_tr("Close"))
        close.clicked.connect(self.reject)
        row.addWidget(report)
        row.addWidget(copy)
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)

    def report(self):
        QDesktopServices.openUrl(issue_url(self.title, self.text.toPlainText(), self.steps.toPlainText()))
        self.accept()


def _release():
    """The open game's release, or ''."""
    try:
        from game.builds import game_build

        build = game_build.current()
        return build.name if build else ""
    except Exception:
        return ""


def log_size(log):
    try:
        return os.path.getsize(log)
    except OSError:
        return 0


def _seen_key(log):
    # The exe and a run from source have their own logs.
    return f"{SEEN_KEY}_{zlib.crc32(os.path.abspath(log).encode('utf-8')):08x}"


def mark_seen(log):
    _settings().setValue(_seen_key(log), log_size(log))


_sent = set()  # titles sent in this session: an error can repeat with every repaint
_senders = []


def _send(title, text):
    if title not in _sent:
        _sent.add(title)
        _senders.append(Sender())
        _senders[-1].send(title, text)


def show_error(log, trace, version, heading, parent=None):
    """The window for an error that just happened."""
    title, text = build(trace, version, _release())
    mark_seen(log)
    if automatic():
        _send(title, text)
        QMessageBox.critical(parent, _tr("Tomba2Edit hit a bug"), heading)
        return
    ReportDialog(title, text, heading, parent).exec()


def offer_last(window, log, version):
    """At startup: a crash or freeze of the last session. main.py marks the log as seen when the
    program closes normally, so a slow moment that passed is not reported."""
    settings = _settings()
    size = log_size(log)
    seen = settings.value(_seen_key(log), -1, int)
    settings.setValue(_seen_key(log), size)
    if seen < 0 or size == seen:  # the first start with this feature does not bring up old errors
        return
    trace = last_error(log, seen if seen <= size else 0)
    if not trace:
        return
    title, text = build(trace, version)
    if automatic():
        _send(title, text)
        return
    ReportDialog(title, text, _tr("Tomba2Edit crashed or stopped responding last time."), window).exec()
