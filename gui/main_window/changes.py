"""The list of changes against the original disc, restoring parts of it, and merging two projects."""

import difflib
import json
import os
import struct
import tempfile

import numpy as np
from PyQt6.QtWidgets import QFileDialog, QMessageBox
from formats.archive import idx_parser, project_diff, project_file
from gui.dialogs.changes import ChangesDialog, MergeDialog
from gui.dialogs.task_progress import run_task
from gui.i18n import tr as _tr

MAX_LISTED = 200


def text_changes(before, after):
    """[(old text, new text)], where None is a text that was added or removed."""
    out = []
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    for what, a, b, c, d in matcher.get_opcodes():
        if what != "equal":
            old, new = before[a:b], after[c:d]
            size = max(len(old), len(new))
            out += zip(old + [None] * (size - len(old)), new + [None] * (size - len(new)))
    return out


def changed_places(before, after):
    """(changed bytes, separate places) of two versions of a file. Changes less than 16 bytes apart
    count as one place."""
    size = min(len(before), len(after))
    at = np.flatnonzero(np.frombuffer(before[:size], "u1") != np.frombuffer(after[:size], "u1"))
    longer = abs(len(before) - len(after))
    places = int(at.size > 0) + int((np.diff(at) > 16).sum()) + bool(longer)
    return int(at.size) + longer, places


def object_counts(overlay):
    """({object}, {pickup}) of an overlay, for comparing two versions."""
    from game.objects import placement

    try:
        objects = {(p.kind, p.slot, p.handler, *p.position, p.angle, p.condition) for p in placement.records(overlay)}
        pickups = {(p.x, p.y, p.z, p.type, p.reward) for table in placement.scan_pickups(overlay) for p in table}
    except (ValueError, IndexError, struct.error):
        return set(), set()
    return objects, pickups


class ChangesMixin:
    """The change list and merging.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _open_game(self, folder):
        """The current state with unsaved edits as a project_diff.Game, written to `folder`."""
        self.write_snapshot(folder)
        return project_diff.read_project(folder)

    def _original_game(self, *others):
        image = self.require_source_disc(_tr("compare the project with it"))
        if not image:
            return None
        names = {key[1] for game in others for key in game.parts if key[0] == "program"}
        return project_diff.read_disc(image, sorted(names | {"MAIN.EXE"}))

    def _text_keys(self):
        """Where the text files of the levels are."""
        kinds = ("TXTD", "TXT1", "TXT2")
        keys = set()
        for (chunk, index), item in self.txtd_item_lookup.items():
            row = idx_parser.row_label_data(item)
            if row and row[1] in kinds:
                keys.add(("file", chunk, index))
        return keys

    def _file_name(self, key):
        """The Indexed View's name of a file in the open game, or None."""
        from formats.archive.repacker import parse_idx_bytes

        path = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
        with open(path, "rb") as f:
            chunk = f.read()[key[1] * 0x800 :][:0x800]
        if not chunk:
            return None
        chunk = parse_idx_bytes(chunk)[0]
        rows = chunk["sdat_pointers"] if key[0] == "file" else chunk["trail_ranges"]
        if key[2] >= len(rows):
            return None
        address = chunk["dat_start"] + rows[key[2]][1] if key[0] == "file" else rows[key[2]][0]
        item = self.address_item.get(address)
        return item.text().replace("*", "") if item is not None else None  # * marks an edited file

    def _part_place(self, key, games):
        """(group, name) of a part for the lists."""
        from game.levels import new_levels

        kind = key[0]
        if kind in ("file", "img", "level", "shared", "links"):
            chunk = key[1]
            name = self.labels.area_name(chunk) if self.labels is not None else ""
            for game in games:
                found = new_levels.levels(game.files.get("MAIN.EXE", b"")).get(chunk)
                name = found.name if found is not None else name
            group = _tr("Level {0:02X}").format(chunk) + (f" - {name}" if name else "")
        if kind == "file":
            return group, self._file_name(key) or _tr("File {0}").format(key[2])
        if kind == "img":
            return group, _tr("Textures")
        if kind == "level":
            return group, _tr("New level")
        if kind in ("shared", "links"):
            name = kind == "shared" and self._file_name(key)
            return _tr("Files shared by levels"), name or _tr("Shared file {0} of level {1:02X}").format(
                key[2] if kind == "shared" else "-", key[1]
            )
        if kind == "program":
            for chunk in range(4, 26):
                if self.overlay_name_for_area(chunk) == key[1]:
                    name = self.labels.area_name(chunk) if self.labels is not None else ""
                    return (
                        _tr("Level {0:02X}").format(chunk) + (f" - {name}" if name else ""),
                        _tr("{0}: objects and code").format(key[1]),
                    )
            return _tr("Programs"), key[1]
        name = {
            "sound": _tr("Music and sounds (TOMBA2.SND)"),
            "letters": _tr("Character table"),
            "voice": _tr("Voice, sector {0}").format(key[-1]),
            "movie": _tr("Movie {0}").format(key[-1]),
        }[kind]
        return _tr("Texts, sound and movies"), name

    def _part_texts(self, key, before, after, texts):
        """The changed texts of a part, or None if it has no texts."""
        try:
            if key in texts:
                old, new = (
                    [e["text"] for e in project_diff.text_entries(v[0], project_diff.read_texts(*v))]
                    for v in (before, after)
                )
            elif key[0] == "program" and key[1] in ("MAIN.EXE", "SOP.BIN"):
                old, new = (_program_texts(key[1], v) for v in (before, after))
            else:
                return None
        except (ValueError, IndexError, KeyError, struct.error):
            return None
        return text_changes(old, new)

    def _part_summary(self, key, before, after, texts):
        if key[0] in ("level", "links"):
            return _tr("added") if before is None else _tr("changed")
        if before is None:
            return _tr("added")
        if after is None:
            return _tr("removed")
        if key[0] == "letters":
            return _tr("changed")
        said = []
        changed = self._part_texts(key, before, after, texts)
        if changed:
            said.append(_tr("texts changed: {0}").format(len(changed)))
        old, new = (v[1] if key[0] == "file" else v for v in (before, after))
        if key[0] == "program":
            for label, a, b in zip(
                (_tr("objects"), _tr("chests and pickups")), object_counts(old), object_counts(new)
            ):
                if a != b:
                    said.append(_tr("{0}: {1} new or changed, {2} removed or changed").format(label, len(b - a), len(a - b)))
        if len(old) != len(new):
            said.append(_tr("{0:,} -> {1:,} bytes").format(len(old), len(new)))
        elif not said:
            said.append(_tr("{0:,} bytes in {1} place(s)").format(*changed_places(old, new)))
        return ", ".join(said)

    def _part_details(self, key, before, after, texts):
        if key[0] == "level":
            kinds = [k[0] for k in after or before]
            return _tr("Files: {0}, shared or own files at the end: {1}").format(
                kinds.count("file"), kinds.count("shared")
            )
        if before is None or after is None or key[0] in ("links", "letters", "voice"):
            return self._part_summary(key, before, after, texts)
        lines = []
        for old, new in (self._part_texts(key, before, after, texts) or ())[:MAX_LISTED]:
            lines += [
                "- " + (_tr("(no text)") if old is None else old),
                "+ " + (_tr("(no text)") if new is None else new),
                "",
            ]
        old, new = (v[1] if key[0] == "file" else v for v in (before, after))
        lines.append(_tr("Size: {0:,} -> {1:,} bytes").format(len(old), len(new)))
        lines.append(_tr("Different: {0:,} bytes in {1} place(s)").format(*changed_places(old, new)))
        return "\n".join(lines)

    def _part_rows(self, changes, games, texts):
        rows = []
        for key, (before, after) in changes.items():
            rows.append((*self._part_place(key, games), key, self._part_summary(key, before, after, texts)))
        order = lambda row: (row[2][0] not in ("file", "img", "level", "program"), row[0], str(row[2]))
        return [(group, key, name, summary) for group, name, key, summary in sorted(rows, key=order)]

    def _voice_together(self, changes):
        """The replaced voice sectors as one row, because a clip has hundreds."""
        sectors = [k for k in changes if k[0] == "voice"]
        if len(sectors) < 2:
            return changes, {}
        out = {k: v for k, v in changes.items() if k[0] != "voice"}
        first = sectors[0]
        out[first] = changes[first]
        return out, {first: sectors}

    def show_changes(self):
        """File > Changes in This Project."""
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a Tomba! 2 disc first."))
            return
        with tempfile.TemporaryDirectory(prefix="tomba2diff_") as folder:
            try:
                mine = self._open_game(folder)
                base = self._original_game(mine)
                if base is None:
                    return
                texts = self._text_keys()
                changes, together = self._voice_together(project_diff.differences(base, mine))
                if not changes:
                    QMessageBox.information(
                        self, _tr("Changes in This Project"), _tr("Nothing differs from the original disc.")
                    )
                    return
                rows = run_task(
                    self,
                    _tr("Changes in This Project"),
                    _tr("Comparing with the original disc..."),
                    lambda _progress: self._part_rows(changes, (base, mine), texts),
                )
                dialog = ChangesDialog(
                    self, rows, lambda key: self._part_details(key, *changes[key], texts)
                )
                if not dialog.exec():
                    return
                wanted = [k for key in dialog.checked() for k in together.get(key, [key])]
                self._replace_parts(folder, mine, {key: base.parts.get(key) for key in wanted})
            except (OSError, RuntimeError, ValueError, project_file.ProjectFileError) as exc:
                QMessageBox.critical(self, _tr("Couldn't compare the project"), str(exc))

    def merge_project(self, path=None):
        """File > Merge Project: take the changes of another project into this one."""
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a Tomba! 2 disc first."))
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, _tr("Select the project to merge"), "", _tr(project_file.FILTER)
            )
        if not path:
            return
        with tempfile.TemporaryDirectory(prefix="tomba2diff_") as work:
            try:
                manifest = project_file.unpack(path, os.path.join(work, "theirs"))
                theirs = project_diff.read_project(os.path.join(work, "theirs"))
                folder = os.path.join(work, "mine")
                mine = self._open_game(folder)
                base = self._original_game(mine, theirs)
                if base is None:
                    return
                digest = (manifest.get("source_disc") or {}).get("digest")
                own = (self.source_disc or {}).get("digest")
                if digest and own and digest != own:
                    raise project_diff.DiffError(
                        _tr("The projects were made from different versions of the game and can't be merged.")
                    )
                texts = self._text_keys()
                changes, conflicts = run_task(
                    self,
                    _tr("Merge Project"),
                    _tr("Comparing the projects..."),
                    lambda _progress: project_diff.merge(base, mine, theirs, texts),
                )
                if not changes and not conflicts:
                    QMessageBox.information(
                        self, _tr("Merge Project"), _tr("That project has no changes that this one lacks.")
                    )
                    return
                shown = {k: (mine.parts.get(k, base.parts.get(k)), v) for k, v in changes.items()}
                shown.update(conflicts)
                listed, _together = self._voice_together(shown)
                dialog = MergeDialog(
                    self,
                    os.path.basename(path),
                    self._part_rows(listed, (base, mine, theirs), texts),
                    [key for key in conflicts if key in listed],
                    lambda key: self._part_details(key, *listed[key], texts),
                )
                if not dialog.exec():
                    return
                chosen = set(dialog.from_other())
                voices = any(key[0] == "voice" for key in chosen)
                for key, (_own, value) in conflicts.items():
                    if key in chosen or (voices and key[0] == "voice"):
                        changes[key] = value
                names = self._names_from(os.path.join(work, "theirs"), manifest)
                self._replace_parts(folder, mine, changes, names)
            except (OSError, RuntimeError, ValueError, project_file.ProjectFileError) as exc:
                QMessageBox.critical(self, _tr("Couldn't merge the project"), str(exc))

    @staticmethod
    def _names_from(folder, manifest):
        """The other project's names of files, or None."""
        from game import labels

        try:
            return labels.load(os.path.join(folder, manifest["labels"])) if manifest.get("labels") else None
        except (OSError, labels.LabelError):
            return None

    def _replace_parts(self, folder, mine, changes, names=None):
        """Reopen the project snapshot in `folder` with some parts replaced, as unsaved work."""
        files = project_diff.with_changes(mine, {k: v for k, v in changes.items() if k[0] not in ("letters", "voice", "movie")})
        project_diff.write_files(folder, files)
        path = os.path.join(folder, project_file.MANIFEST)
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        state = manifest.get("editor_state") or {}
        manifest["editor_state"] = dict(state, pending_replacements=[])
        if ("letters",) in changes:
            table = changes["letters",] or {"name": "", "chars": {}}
            with open(os.path.join(folder, manifest["cd_folder"], "tombadict.json"), "w", encoding="utf-8") as f:
                json.dump(table, f, ensure_ascii=False, indent=2)
        voices = {k[1]: v for k, v in changes.items() if k[0] == "voice"}
        if voices:
            sectors = {k[1]: v for k, v in mine.parts.items() if k[0] == "voice"}
            for sector, data in voices.items():
                if data is None:
                    sectors.pop(sector, None)
                else:
                    sectors[sector] = data
            project_diff.write_voice(folder, manifest, sectors, (self.source_disc or {}).get("digest"))
        for name in [k[1] for k in changes if k[0] == "movie"]:
            os.makedirs(os.path.join(folder, "movies"), exist_ok=True)
            manifest["movies"] = sorted({*(manifest.get("movies") or ()), name})
            if changes["movie", name] is None:
                manifest["movies"].remove(name)
            else:
                with open(os.path.join(folder, "movies", name), "wb") as f:
                    f.write(changes["movie", name])
        if names is not None and self.labels is not None:
            project_diff.add_names(self.labels, names)
            manifest["labels"] = "labels.json"
            from game import labels

            labels.save(self.labels, os.path.join(folder, "labels.json"))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        packed = os.path.join(folder, "changed" + project_file.EXTENSION)
        project_file.pack(folder, packed, manifest)
        self.open_changed_copy(packed, self._project_file_path)


def _program_texts(name, data):
    from formats.executable.mainbin_editor import _mainbin_entries
    from formats.executable.sop_editor import sop_entries

    handle, path = tempfile.mkstemp(prefix="tomba2text_")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        return [e["text"] for e in (_mainbin_entries if name == "MAIN.EXE" else sop_entries)(path)]
    finally:
        os.remove(path)
