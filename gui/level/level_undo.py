"""Undo and redo for the Level Editor.

A snapshot holds what an edit can change: which instances and pickups exist, their fields, and the
model bindings. Objects are restored in place, so references to them stay valid.

Deleting an object, and adding most of them, changes the level's files instead, and the level is
read again. Such a step holds the files themselves (FileStep).
"""

import copy
from contextlib import contextmanager
from pathlib import Path
import time

import numpy as np

from gui.i18n import tr as _tr

LIMIT = 100
# Edits to one box within this long are one step, not one per keystroke.
COALESCE = 1.5


def _state(obj):
    if hasattr(obj, "__dict__"):
        return dict(obj.__dict__)
    return {name: getattr(obj, name) for name in getattr(obj, "__slots__", ())}


def _put(obj, state):
    if hasattr(obj, "__dict__"):
        obj.__dict__.clear()
        obj.__dict__.update(state)
    else:
        for name, value in state.items():
            setattr(obj, name, value)


class FileStep:
    """What an edit changed in the working files: {path: bytes} before and after it."""

    def __init__(self, before, after):
        self.before, self.after = before, after

    def at(self, moved):
        """The same step where the files are now: {old path: new path}."""
        return FileStep(
            *(
                {moved.get(path, path): data for path, data in files.items()}
                for files in (self.before, self.after)
            )
        )

    def flipped(self):
        return FileStep(self.after, self.before)

    def undone(self):
        """{path: bytes} with the edit taken back and anything written elsewhere since kept."""
        out = {}
        for path, want in self.before.items():
            have, now = self.after[path], Path(path).read_bytes()
            if now != have:
                if not len(want) == len(have) == len(now):
                    raise ValueError(
                        _tr("The level's files have changed since, so this step can't be taken back.")
                    )
                old, new, live = (np.frombuffer(data, np.uint8) for data in (want, have, now))
                touched = old != new
                if (live[touched] != new[touched]).any():
                    raise ValueError(
                        _tr("The level's files have changed since, so this step can't be taken back.")
                    )
                want = np.where(touched, old, live).tobytes()
            out[path] = want
        return out


def _tail(stack):
    """The file steps on top of `stack`. A snapshot under them belongs to a scene since reloaded."""
    at = len(stack)
    while at and isinstance(stack[at - 1], FileStep):
        at -= 1
    return stack[at:]


class LevelUndo:
    def __init__(self, panel):
        self.panel = panel
        self.undo_stack, self.redo_stack = [], []
        self._last = (None, 0.0)
        self._base = None  # the files before the oldest snapshot
        self.rebuilt = 0  # how often the project was read anew
        self._edit = None  # [the steps so far, the files after them] while files() runs
        self.changed = None  # callable, told when the stacks change
        self._held = False  # inside as_one()

    def clear(self):
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._last = (None, 0.0)
        self._base = None
        self._notify()

    def snapshot(self):
        scene = self.panel.scene
        return {
            "instances": list(scene.instances),
            "instance_state": [(i, _state(i)) for i in scene.instances],
            "pickups": list(scene.pickups),
            "pickup_state": [(r, _state(r)) for r in scene.pickups],
            "placement_state": [(r, _state(r)) for r in scene.placements],
            "bindings": copy.copy(scene.bindings),
            "selected": self.panel.viewer.selected,
        }

    def remember(self, key=None):
        """Call before an edit. `key` merges quick repeats (one box)."""
        if self.panel.scene is None or self._held:
            return
        now = time.monotonic()
        if key is not None and key == self._last[0] and now - self._last[1] < COALESCE:
            self._last = (key, now)
            return
        self._last = (key, now)
        if self._base is None:
            self._base = self.panel.working_files()
        self.undo_stack.append(self.snapshot())
        del self.undo_stack[:-LIMIT]
        self.redo_stack.clear()
        self._notify()

    def forget_last(self):
        """A drag that was cancelled changed nothing."""
        if self._held:
            return
        if self.undo_stack:
            self.undo_stack.pop()
        self._last = (None, 0.0)
        self._notify()

    @contextmanager
    def as_one(self):
        """Several edits of the scene as one step. An error takes all of them back."""
        self.remember()
        self._held = True
        try:
            yield
        except (ValueError, OSError):
            self._held = False
            self.restore(self.undo_stack.pop())
            self._notify()
            raise
        finally:
            self._held = False

    def undo(self):
        self._step(self.undo_stack, self.redo_stack)

    def redo(self):
        self._step(self.redo_stack, self.undo_stack)

    def settled(self):
        """The steps that outlive a reload: the edits applied since the last file step become one."""
        steps = [s for s in self.undo_stack if isinstance(s, FileStep)]
        if len(steps) < len(self.undo_stack) and self._base:
            now = {path: Path(path).read_bytes() for path in self._base}
            if now != self._base:
                steps.append(FileStep(self._base, now))
        return steps

    @contextmanager
    def files(self):
        """Round an edit that writes the level's files and reads it again: it becomes one step, and those before it
        stay."""
        panel = self.panel
        if (
            self._edit is not None
            or panel.scene is None
            or panel._loading
            or not panel.scene.overlay_path
            or not panel.apply_changes()
        ):
            yield
            return
        self._edit, rebuilt, count = [self.settled(), self._read()], self.rebuilt, len(self.undo_stack)
        settled = len(self._edit[0])
        try:
            yield
            changed = self._note() or len(self._edit[0]) != settled or len(self.undo_stack) != count
        finally:
            (steps, _before), self._edit = self._edit, None
        if changed and self.rebuilt == rebuilt:
            self.keep(steps)

    @contextmanager
    def archives(self):
        """Round a rewrite of the whole project inside files(): its files can be others after it, with other edits
        worked into them. A project read anew outside of this leaves no steps."""
        if self._edit is None:
            yield
            return
        self._note()
        old, rebuilt = self._paths(), self.rebuilt
        yield
        if self.rebuilt != rebuilt:
            new = self._paths()
            moved = {path: new[name] for name, path in old.items() if name in new}
            self._edit[0] = [step.at(moved) for step in self._edit[0]]
            self.rebuilt = rebuilt
        self._edit[1] = self._read()

    def _paths(self):
        """{name: path} of MAIN.EXE and every level's overlay: a pair can stand in two levels."""
        from game.levels import level_files

        panel = self.panel
        found = {
            "main": level_files.main_of(panel.exe_path),
            **{chunk: panel.overlay_for_area(chunk) for chunk, _version in panel.levels},
        }
        return {name: str(path) for name, path in found.items() if path and Path(path).is_file()}

    def _read(self):
        return {path: Path(path).read_bytes() for path in set(self._paths().values())}

    def _note(self):
        """Make a step of what the files have changed by. Whether they had."""
        steps, before = self._edit
        now = {path: data for path, data in self._read().items() if data != before.get(path, data)}
        if now:
            steps.append(FileStep({path: before[path] for path in now}, now))
        return bool(now)

    def keep(self, steps, redo=()):
        """The stacks after a reload emptied them."""
        self.undo_stack[:], self.redo_stack[:] = steps[-LIMIT:], redo
        self._notify()

    def _file_step(self, source, target):
        panel = self.panel
        if panel._loading:
            panel.viewer.show_status(_tr("Wait until the level has finished loading."))
            return
        if not panel.apply_changes():
            return
        try:
            files = source[-1].undone()
            panel.write_files(files)
        except (ValueError, OSError) as exc:
            panel.viewer.show_status(str(exc))
            return
        target.append(source.pop().flipped())
        undo, redo = _tail(self.undo_stack), _tail(self.redo_stack)
        panel.reload_files()
        self.keep(undo, redo)

    def _step(self, source, target):
        if not source or self.panel.scene is None:
            return
        if isinstance(source[-1], FileStep):
            return self._file_step(source, target)
        target.append(self.snapshot())
        self.restore(source.pop())
        self._last = (None, 0.0)
        self._notify()

    def restore(self, snap):
        panel = self.panel
        scene = panel.scene
        panel.stop_event_preview()
        scene.instances[:] = snap["instances"]
        for obj, state in snap["instance_state"]:
            _put(obj, state)
        scene.pickups[:] = snap["pickups"]
        for obj, state in snap["pickup_state"] + snap["placement_state"]:
            _put(obj, state)
        scene.bindings.clear()
        scene.bindings.update(snap["bindings"])
        # Staged files may hold the undone state: the next apply restages.
        panel._placement_dirty = True
        selected = snap["selected"]
        if selected is not None and not 0 <= selected < len(scene.instances):
            selected = None
        panel._refresh_edited_scene(selected)

    def _notify(self):
        if self.changed:
            self.changed()
