"""Update check against the GitHub releases, DuckStation style.

On start (unless turned off) and from Settings > Check for Updates, the
releases list is fetched; every release newer than this build goes into
one changelog. The dialog offers Download and Install, Skip This Update
(remembered per version, startup check only) and Remind Me Later.

Installing replaces the running exe: Windows lets a running exe be
renamed, not deleted, so it becomes <name>.old, the download takes its
name, and the new one is started once this one has quit. The .old is
removed on the next start. From source, or with no exe asset to fetch,
the button opens the release page instead.

HTTPS goes through QtNetwork (schannel on Windows), not Python's ssl:
the build leaves out libssl/libcrypto - see main.spec.
"""
import os
import re
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import (QNetworkAccessManager, QNetworkReply,
                             QNetworkRequest, QSslSocket)
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QHBoxLayout,
                             QLabel, QMessageBox, QProgressBar, QPushButton,
                             QTextBrowser, QVBoxLayout)

from gui.i18n import tr as _tr

REPO = "SiergiejW/Tomba2Edit"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
STARTUP_KEY = "updater/check_on_startup"
SKIPPED_KEY = "updater/skipped_version"
STARTUP_DELAY_MS = 2000


def _settings():
    return QSettings("Tomba2Edit", "Tomba2Edit")


def check_on_startup_enabled():
    return _settings().value(STARTUP_KEY, True, bool)


def set_check_on_startup(enabled):
    _settings().setValue(STARTUP_KEY, bool(enabled))


def parse_version(text):
    """'v0.5.1' -> (0, 5, 1); None when there are no numbers."""
    numbers = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in numbers) if numbers else None


def newer_releases(releases, current):
    """Published, non-prerelease releases above current, newest first."""
    mine = parse_version(current) or ()
    found = []
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        number = parse_version(release.get("tag_name"))
        if number and number > mine:
            found.append((number, release))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [release for _, release in found]


def _exe_asset(release):
    if sys.platform != "win32":
        return None
    for asset in release.get("assets", []):
        if asset.get("name", "").lower().endswith(".exe"):
            return asset
    return None


def _installed_exe():
    """The exe this build runs from, when it can be replaced in place."""
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return None
    exe = Path(sys.executable)
    return exe if os.access(exe.parent, os.W_OK) else None


def _request(url):
    request = QNetworkRequest(QUrl(url))
    # GitHub refuses API calls without a User-Agent.
    request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader,
                      "Tomba2Edit-updater")
    request.setRawHeader(b"Accept", b"application/vnd.github+json")
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
    # Abort after this long with no data, instead of hanging forever.
    request.setTransferTimeout(30000)
    return request


def _prefer_system_tls():
    # Same backend from source and from the exe, which has no OpenSSL.
    if sys.platform == "win32" and "schannel" in QSslSocket.availableBackends():
        QSslSocket.setActiveBackend("schannel")


class UpdateChecker(QObject):
    """One fetch of the releases list."""
    finished = pyqtSignal(list)   # newer releases, newest first
    failed = pyqtSignal(str)

    def __init__(self, current, parent=None):
        super().__init__(parent)
        self.current = current
        self._network = QNetworkAccessManager(self)

    def start(self):
        _prefer_system_tls()
        reply = self._network.get(_request(RELEASES_API))
        reply.finished.connect(lambda: self._done(reply))

    def _done(self, reply):
        import json
        reply.deleteLater()
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self.failed.emit(reply.errorString())
            return
        try:
            releases = json.loads(bytes(reply.readAll()).decode("utf-8"))
        except ValueError as e:
            self.failed.emit(str(e))
            return
        if not isinstance(releases, list):
            self.failed.emit(_tr("Unexpected answer from GitHub"))
            return
        self.finished.emit(newer_releases(releases, self.current))


def changelog_markdown(releases):
    parts = []
    for release in releases:
        tag = release.get("tag_name", "")
        name = (release.get("name") or "").strip()
        date = (release.get("published_at") or "")[:10]
        heading = name if name.startswith(tag) else f"{tag} - {name}" if name else tag
        body = (release.get("body") or "").replace("\r\n", "\n").strip()
        parts.append(f"## {heading}\n\n*{date}*\n\n{body or _tr('(no notes)')}")
    return "\n\n".join(parts)


class UpdateDialog(QDialog):
    def __init__(self, current, releases, parent=None):
        super().__init__(parent)
        self.current = current
        self.latest = releases[0]
        self.asset = _exe_asset(self.latest)
        self.target = _installed_exe() if self.asset else None
        self._network = QNetworkAccessManager(self)
        self._reply = None
        self._file = None

        self.setWindowTitle(_tr("Automatic Updater"))
        self.resize(640, 520)
        layout = QVBoxLayout(self)

        heading = QLabel(_tr("Update Available"))
        font = heading.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setBold(True)
        heading.setFont(font)
        layout.addWidget(heading)

        date = (self.latest.get("published_at") or "")[:10]
        layout.addWidget(QLabel(_tr("Current Version: {0}").format(current)))
        layout.addWidget(QLabel(_tr("New Version: {0} ({1})").format(
            self.latest.get("tag_name", ""), date)))
        if self.asset:
            size = self.asset.get("size", 0) / (1024 * 1024)
            layout.addWidget(QLabel(_tr("Download Size: {0:.1f} MB").format(size)))
        if len(releases) > 1:
            layout.addWidget(QLabel(_tr("{0} releases since your version").format(
                len(releases))))

        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(changelog_markdown(releases))
        layout.addWidget(notes, 1)

        self.status = QLabel()
        self.progress = QProgressBar()
        self.cancel_button = QPushButton(_tr("Cancel"))
        self.cancel_button.clicked.connect(self._cancel_download)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.cancel_button)
        layout.addWidget(self.status)
        layout.addLayout(progress_row)

        self.startup_box = QCheckBox(_tr("Check for updates at startup"))
        self.startup_box.setChecked(check_on_startup_enabled())
        self.startup_box.toggled.connect(set_check_on_startup)
        layout.addWidget(self.startup_box)

        buttons = QHBoxLayout()
        self.install_button = QPushButton(
            _tr("Download and Install...") if self.target
            else _tr("Open Download Page"))
        self.install_button.setDefault(True)
        self.install_button.clicked.connect(self._install_clicked)
        self.skip_button = QPushButton(_tr("Skip This Update"))
        self.skip_button.clicked.connect(self._skip_clicked)
        self.later_button = QPushButton(_tr("Remind Me Later"))
        self.later_button.clicked.connect(self.reject)
        buttons.addWidget(self.install_button)
        buttons.addStretch(1)
        buttons.addWidget(self.skip_button)
        buttons.addWidget(self.later_button)
        layout.addLayout(buttons)

        self._show_download(False)

    def _show_download(self, visible):
        for widget in (self.status, self.progress, self.cancel_button):
            widget.setVisible(visible)
        for widget in (self.install_button, self.skip_button, self.later_button):
            widget.setEnabled(not visible)

    def _skip_clicked(self):
        _settings().setValue(SKIPPED_KEY, self.latest.get("tag_name", ""))
        self.reject()

    def _install_clicked(self):
        if not self.target:
            url = self.latest.get("html_url") or RELEASES_PAGE
            QDesktopServices.openUrl(QUrl(url))
            self.accept()
            return
        self._start_download()

    # download

    def _part_path(self):
        return self.target.with_name(self.target.name + ".new")

    def _start_download(self):
        part = self._part_path()
        try:
            self._file = open(part, "wb")
        except OSError as e:
            self._fail(str(e))
            return
        self._show_download(True)
        self.status.setText(_tr("Downloading update..."))
        self.progress.setRange(0, 0)
        _prefer_system_tls()
        request = _request(self.asset["browser_download_url"])
        request.setRawHeader(b"Accept", b"application/octet-stream")
        self._reply = self._network.get(request)
        self._reply.readyRead.connect(self._write_chunk)
        self._reply.downloadProgress.connect(self._on_progress)
        self._reply.finished.connect(self._download_done)

    def _write_chunk(self):
        if self._file and self._reply:
            self._file.write(bytes(self._reply.readAll()))

    def _on_progress(self, received, total):
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(received)
            self.status.setText(_tr("Downloading update... {0:.1f} / {1:.1f} MB").format(
                received / 1048576, total / 1048576))

    def _cancel_download(self):
        if self._reply:
            self._reply.abort()

    def _close_part(self):
        if self._file:
            self._file.close()
            self._file = None

    def _download_done(self):
        reply, self._reply = self._reply, None
        self._write_chunk_from(reply)
        self._close_part()
        reply.deleteLater()
        part = self._part_path()
        if reply.error() == QNetworkReply.NetworkError.OperationCanceledError:
            part.unlink(missing_ok=True)
            self._show_download(False)
            return
        if reply.error() != QNetworkReply.NetworkError.NoError:
            part.unlink(missing_ok=True)
            self._fail(reply.errorString())
            return
        expected = self.asset.get("size")
        got = part.stat().st_size
        if expected and got != expected:
            part.unlink(missing_ok=True)
            self._fail(_tr("The download is incomplete ({0} of {1} bytes).").format(
                got, expected))
            return
        self.status.setText(_tr("Installing update..."))
        self._install(part)

    def _write_chunk_from(self, reply):
        if self._file:
            self._file.write(bytes(reply.readAll()))

    def _fail(self, message):
        self._close_part()
        self._show_download(False)
        _report_error(self, message)

    # install

    def _install(self, part):
        exe = self.target
        old = exe.with_name(exe.name + ".old")
        try:
            old.unlink(missing_ok=True)
            exe.rename(old)
        except OSError as e:
            part.unlink(missing_ok=True)
            self._fail(str(e))
            return
        try:
            part.rename(exe)
        except OSError as e:
            old.rename(exe)  # put this build back
            part.unlink(missing_ok=True)
            self._fail(str(e))
            return
        self.accept()
        _restart_into(exe, self.parent())


def _restart_into(exe, window):
    """Quit through the window (so unsaved work is asked about), then start exe."""
    import subprocess
    app = QApplication.instance()

    def launch():
        # Without the reset the new onefile exe takes itself for a child of
        # this one and reuses its unpack folder, which is about to be deleted.
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen([str(exe)], env=env, cwd=str(exe.parent),
                         creationflags=flags, close_fds=True)

    app.aboutToQuit.connect(launch)
    if window is None or window.close():
        app.quit()
        return
    # Closing was cancelled: keep running; the new version starts next time.
    app.aboutToQuit.disconnect(launch)
    QMessageBox.information(
        window, _tr("Automatic Updater"),
        _tr("The update is installed. It will start the next time you open Tomba2Edit."))


def _report_error(parent, message):
    box = QMessageBox(QMessageBox.Icon.Critical, _tr("Updater Error"),
                      _tr("Failed to check for or download the update:\n\n{0}\n\n"
                          "You can download it by hand from the releases page.").format(message),
                      parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    page = box.addButton(_tr("Open Download Page"), QMessageBox.ButtonRole.ActionRole)
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    if box.clickedButton() is page:
        QDesktopServices.openUrl(QUrl(RELEASES_PAGE))


def remove_leftovers():
    """Delete the .old exe a previous update left. It may still be running
    for a moment after the new one starts, so retry a few times."""
    if not getattr(sys, "frozen", False):
        return
    exe = Path(sys.executable)
    leftovers = [exe.with_name(exe.name + ".old"), exe.with_name(exe.name + ".new")]

    def attempt(tries_left):
        remaining = False
        for path in leftovers:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                remaining = True
        if remaining and tries_left:
            QTimer.singleShot(2000, lambda: attempt(tries_left - 1))

    attempt(10)


def check(window, current, manual):
    """Fetch the releases; show the dialog if there is something newer.
    manual: from the menu - also reports 'up to date' and errors, and
    ignores a skipped version."""
    checker = UpdateChecker(current, window)

    def found(releases):
        checker.deleteLater()
        if not releases:
            if manual:
                QMessageBox.information(window, _tr("Automatic Updater"),
                                        _tr("You are using the latest version ({0}).").format(current))
            return
        if not manual and releases[0].get("tag_name") == _settings().value(SKIPPED_KEY, "", str):
            return
        UpdateDialog(current, releases, window).exec()

    def failed(message):
        checker.deleteLater()
        if manual:
            _report_error(window, message)
        else:
            print(f"Update check failed: {message}")

    checker.finished.connect(found)
    checker.failed.connect(failed)
    checker.start()


def schedule_startup_check(window, current):
    remove_leftovers()
    if check_on_startup_enabled():
        QTimer.singleShot(STARTUP_DELAY_MS, lambda: check(window, current, manual=False))
