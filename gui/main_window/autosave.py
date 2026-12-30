"""Autosave, and restoring the work of a session that did not close normally.

Unsaved work is written every few minutes as a .t2p in the user's data folder, one per open window,
next to a small JSON file that names the project it belongs to. Closing the window or saving the
project deletes it. A copy that is still there at the next start is offered to the user.
"""

import hashlib
import json
import os
import shutil
import tempfile
import time

from PyQt6.QtCore import QLockFile, QStandardPaths, Qt, QThread, QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox
from formats.archive import project_file
from gui.i18n import tr as _tr

ENABLED_KEY = "autosave/enabled"
INTERVAL_MS = 5 * 60 * 1000
RETRY_MS = 20 * 1000


def folder():
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return os.path.join(base or tempfile.gettempdir(), "Tomba2Edit", "autosave")


class _Pack(QThread):
    """Zips a finished project folder and moves it over the previous autosave."""

    def __init__(self, stage, path, info):
        super().__init__()
        self.stage, self.path, self.info, self.error = stage, path, info, None

    def run(self):
        try:
            project_file.pack(self.stage, self.path)
            with open(self.path + ".json", "w", encoding="utf-8") as f:
                json.dump(self.info, f)
        except (OSError, project_file.ProjectFileError) as exc:
            self.error = exc
        finally:
            shutil.rmtree(self.stage, ignore_errors=True)


class Autosave:
    """The autosave of one window."""

    def __init__(self, window):
        self.window = window
        self.path = self.lock = self.worker = None
        self.known = None  # signature of the work that is already saved
        self.timer = QTimer(window)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.run)
        self.timer.start(INTERVAL_MS)

    def enabled(self):
        return self.window._theme_settings.value(ENABLED_KEY, True, bool)

    def set_enabled(self, on):
        self.window._theme_settings.setValue(ENABLED_KEY, bool(on))
        if not on:
            self.discard()

    def _claim(self):
        """Pick this window's file name on first use. The lock file shows other windows that the
        copy belongs to a running program."""
        if self.path:
            return
        os.makedirs(folder(), exist_ok=True)
        path = os.path.join(folder(), f"{os.getpid()}-{time.time_ns():x}{project_file.EXTENSION}")
        lock = QLockFile(path + ".lock")
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise OSError(_tr("The autosave folder can't be written."))
        self.path, self.lock = path, lock

    def _busy(self):
        """Whether the user is in the middle of something that a save would interrupt."""
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return True
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return True
        editor = getattr(self.window.level_panel, "_event_editor", None)
        try:
            return bool(editor and editor.block_player.timer.isActive())
        except (AttributeError, RuntimeError):
            return False

    def run(self):
        """Save now if there is anything new, then wait for the next time."""
        delay = INTERVAL_MS
        try:
            if self.enabled() and self.window.has_unsaved_work():
                if self._busy() or (self.worker and self.worker.isRunning()):
                    delay = RETRY_MS
                elif self.known != self.window.work_signature():
                    self._save()
        except Exception as exc:  # it runs on a timer: an error must not stop the user's work
            print(f"Autosave failed: {exc}")
            self.window.statusBar().showMessage(_tr("Autosave failed: {0}").format(exc), 10000)
        finally:
            self.timer.start(delay)

    def _save(self):
        window = self.window
        self._claim()
        stage = tempfile.mkdtemp(prefix=window.WORK_PREFIX)
        try:
            window.write_snapshot(stage, os.path.dirname(window._project_file_path or "") or None)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        self.known = window.work_signature()
        self.worker = _Pack(stage, self.path, self._info())
        self.worker.finished.connect(self._packed)
        self.worker.start()

    def _info(self):
        window = self.window
        return {
            "project": window._project_file_path
            or (None if window._project_is_scratch() else window._project_snapshot_path),
            "disc": window.current_iso_path,
            "time": time.time(),
        }

    def keep(self, path):
        """Use the project file at `path` as this window's copy."""
        self._claim()
        shutil.copyfile(path, self.path)
        with open(self.path + ".json", "w", encoding="utf-8") as f:
            json.dump(self._info(), f)
        self.known = self.window.work_signature()

    def _packed(self):
        if self.worker is not None and self.worker.error:
            self.known = None
            self.window.statusBar().showMessage(_tr("Autosave failed: {0}").format(self.worker.error), 10000)

    def discard(self):
        """Delete this window's copy: the work is saved or no longer wanted."""
        if self.worker:
            self.worker.wait()
            self.worker = None
        self.known = None
        if self.path:
            _remove(self.path)
            self.lock.unlock()
            self.path = self.lock = None

    def stop(self):
        self.timer.stop()
        self.discard()


def _remove(path):
    for name in (path, path + ".json", path + ".writing"):
        try:
            os.remove(name)
        except OSError:
            pass


def left_behind():
    """[(path, info, lock)] of the copies whose program is no longer running, newest first. The locks
    are held, so that a second window does not offer the same copies."""
    try:
        names = os.listdir(folder())
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(folder(), name)
        if name.endswith(project_file.EXTENSION + ".lock") and not os.path.exists(path[:-5]):
            QLockFile(path).removeStaleLockFile()
        if not name.endswith(project_file.EXTENSION):
            continue
        lock = QLockFile(path + ".lock")
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            continue
        try:
            with open(path + ".json", encoding="utf-8") as f:
                info = json.load(f)
            if not project_file.is_project_file(path):
                raise ValueError
            info["time"] = float(info["time"])
        except (OSError, ValueError, KeyError, TypeError):
            _remove(path)
            lock.unlock()
            continue
        found.append((path, info, lock))
    return sorted(found, key=lambda row: row[1]["time"], reverse=True)


def signature(*parts):
    """A digest of any nested mix of plain values and bytes."""
    digest = hashlib.sha1()

    def add(value):
        if isinstance(value, dict):
            digest.update(b"{")
            for key in sorted(value, key=repr):
                add(key)
                add(value[key])
        elif isinstance(value, (list, tuple)):
            digest.update(b"[")
            for item in value:
                add(item)
        elif isinstance(value, (set, frozenset)):
            add(sorted(value, key=repr))
        elif isinstance(value, (bytes, bytearray, memoryview)):
            digest.update(b"b%d:" % len(value))
            digest.update(value)
        else:
            digest.update(repr(value).encode("utf-8", "replace") + b";")

    add(parts)
    return digest.hexdigest()


class AutosaveMixin:
    """Knows whether the open project has unsaved work, and restores an autosaved copy.

    Mixed into MainWindow and uses its attributes through self.
    """

    def work_signature(self):
        """A digest of everything the user has changed and a project would keep."""
        from formats.text import translation

        panel, snd = self.level_panel, self.snd_edits
        placing = panel._placement_dirty and [
            len(panel.undo.undo_stack),
            [(r.table, r.index, sorted(r.__dict__.items(), key=str)) for r in panel.scene.pickups],
            [i.position for i in panel.scene.instances],
            [repr(p) for p in panel.scene.placements],
        ]
        return signature(
            [(a, i.get("kind"), i["data"]) for a, i in sorted(self.pending_txtd_edits.items())],
            [(str(k), i["data"]) for k, i in self.pending_file_edits.items()],
            self.mainexe_viewer.all_edits(),
            self.bins_viewer.all_edits(),
            [snd.sequences, snd.sounds, snd.tone_shifts, snd.overlays],
            self.voice_edits.sectors,
            sorted(self.movie_panel.replaced.items()),
            translation.active().to_json(),
            self.labels_dirty,
            json.dumps(self.project_info, sort_keys=True),
            self._working_files(),
            panel._placement_files,
            placing,
        )

    def _working_files(self):
        """[(path, size, time)] of the open game files: some edits are written straight to them."""
        cd = os.path.dirname(self.dat_file or "")
        found = []
        for place in dict.fromkeys((cd, os.path.dirname(cd), os.path.join(os.path.dirname(cd), "BIN"))):
            if os.path.isdir(place):
                with os.scandir(place) as entries:
                    for entry in entries:
                        if entry.name.upper().endswith((".DAT", ".IDX", ".IMG", ".EXE", ".BIN")):
                            stat = entry.stat()
                            found.append((entry.path, stat.st_size, stat.st_mtime_ns))
        return sorted(found)

    def mark_work_saved(self):
        """The open files are the same as the saved ones."""
        self._saved_signature = self.work_signature() if self.dat_file else None
        self._restored_work = False

    def has_unsaved_work(self):
        if not getattr(self, "dat_file", None):
            return False
        return self._restored_work or self._saved_signature != self.work_signature()

    def write_snapshot(self, stage, beside=None):
        """Write the current work as a project folder without any dialog. Raises on failure."""
        self._quiet_errors = self.level_panel.quiet_errors = []
        try:
            if not self.save_translation_project(stage, announce=False, snapshot_only=True, beside=beside):
                raise RuntimeError(self._quiet_errors[0] if self._quiet_errors else _tr("Project save failed"))
        finally:
            self._quiet_errors = self.level_panel.quiet_errors = None

    def _show_save_error(self, title, text):
        """An error of a save: a message, or only kept when nobody asked for the save."""
        if self._quiet_errors is not None:
            self._quiet_errors.append(text)
        else:
            QMessageBox.critical(self, title, text)

    def offer_restore(self):
        """At startup: ask about the copies that crashed sessions left."""
        found = left_behind()
        restored = False
        for path, info, lock in found:
            if restored:  # one window can open one of them; the others are offered next time
                lock.unlock()
                continue
            name = info.get("project") or info.get("disc") or _tr("new project")
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(info["time"]))
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(_tr("Restore last session?"))
            box.setText(
                _tr(
                    "Tomba2Edit did not close normally. There is an automatic copy of the unsaved "
                    "work:\n\n{0}\nSaved: {1}\n\nThe project file itself is not changed until you save."
                ).format(os.path.basename(name), when)
            )
            restore = box.addButton(_tr("Restore"), QMessageBox.ButtonRole.AcceptRole)
            delete = box.addButton(_tr("Delete the copy"), QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(_tr("Ask again next time"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(restore)
            box.exec()
            if box.clickedButton() is restore:
                restored = self.restore_copy(path, info)
            elif box.clickedButton() is delete:
                _remove(path)
            lock.unlock()
        return restored

    def restore_copy(self, path, info):
        """Open an autosaved copy as unsaved work of its project."""
        if not self.open_changed_copy(path, info.get("project")):
            return False
        _remove(path)
        return True

    def open_changed_copy(self, path, project=None):
        """Open the .t2p at `path` as unsaved work of the project file `project`, if there is one."""
        work = self._project_work_dir()
        try:
            project_file.unpack(path, work)
        except project_file.ProjectFileError as exc:
            QMessageBox.critical(self, _tr("Couldn't open that project"), str(exc))
            return False
        self._project_file_path = project if project and os.path.isfile(project) else None
        self.open_folder_dialog(work, confirmed=True)
        if not self.dat_file:
            return False
        if self._project_file_path:
            self.folder_info_label.setText(_tr('Loaded project: {0}').format(self._project_file_path))
        self._restored_work = True
        try:
            self.autosave.keep(path)
        except OSError as exc:
            self.statusBar().showMessage(_tr("Autosave failed: {0}").format(exc), 10000)
        return True
