"""File > Check Project, and the same check before a disc image is built."""

import contextlib
import io
import os
import struct
import tempfile

from PyQt6.QtWidgets import QDialog, QMessageBox
from formats.archive import project_diff
from game.levels import level_files, project_check
from game.levels.project_check import ERROR, Problem
from gui.dialogs.project_check import CheckDialog
from gui.dialogs.script_search import TAG
from gui.dialogs.task_progress import run_task
from gui.i18n import tr as _tr

MAX_TEXTS = 200


class ProjectCheckMixin:
    """The project check.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _checked_levels(self, game, original):
        """({chunk: LevelFiles} of the open game, the same of the original disc)."""
        panel = self.level_panel
        now, before = {}, {}

        def files(source, chunk):
            if source is None:
                return []
            keys = sorted(k for k in source.parts if k[:2] == ("file", chunk))
            return [source.parts[k] for k in keys]

        for chunk in panel._level_names:
            path = panel.overlay_for_area(chunk)
            if not path:
                continue
            with open(path, "rb") as f:
                overlay = f.read()
            with open(level_files.exe_for(panel.main_path, path), "rb") as f:
                exe = f.read()
            area = panel._area_of(chunk)
            now[chunk] = project_check.LevelFiles(chunk, area, exe, overlay, files(game, chunk))
            name = os.path.basename(path)
            if original is not None and chunk not in panel.new_levels and name in original.files:
                before[chunk] = project_check.LevelFiles(
                    chunk, area, original.files["MAIN.EXE"], original.files[name], files(original, chunk)
                )
        return now, before

    def _text_problems(self):
        """Letters that cannot be drawn and MAIN.EXE or SOP.BIN texts that no longer fit."""
        from formats.text import dicts, translation_io, txtd_packer
        from formats.text.font import font_preview, fontpage

        out = []
        records, _failed = self.all_text_records()
        try:
            known = self.original_texts() if self.require_source_disc("", ask=False) else None
        except (OSError, ValueError):
            known = None
        page, top = None, 0
        if not dicts.japanese_disc():
            try:
                page = fontpage.read_page(os.path.dirname(self.dat_file))
                top = self.preview_glyph_top()
            except (OSError, ValueError):
                page = None

        drawn = {}

        def is_drawn(char):
            if char not in drawn:
                code = font_preview.cell_for(char)
                glyph = fontpage.get_glyph(page, code, top) if code is not None else None
                drawn[char] = glyph is None or any(map(any, glyph))
            return drawn[char]

        small = self._small_font_files()
        for record in records:
            if known is not None and record["text"] in known:
                continue
            kind, address = translation_io.parse_id(record["id"])[:2]
            if kind not in ("txtd", "txt2"):
                continue
            text = record["text"]
            missing = txtd_packer.unencodable(text, cells=address in small)
            blank = []
            if page is not None and kind == "txtd":
                plain = TAG.sub("", text)
                blank = [c for c in dict.fromkeys(plain) if c not in missing and not c.isspace() and not is_drawn(c)]
            for letters, message in (
                (missing, _tr("Letters without a code in the game's character table: {0}")),
                (blank, _tr("Letters that are not drawn in the font: {0}")),
            ):
                if letters:
                    group = _tr("Letters missing from the font")
                    said = message.format(" ".join(letters))
                    out.append((Problem(ERROR, group, said, place=("text", record["id"])), record.get("file", "")))
        if len(out) > MAX_TEXTS:
            more = Problem(ERROR, out[0][0].group, _tr("{0} more texts").format(len(out) - MAX_TEXTS))
            out[MAX_TEXTS:] = [(more, "")]
        for viewer, name in ((self.mainexe_viewer, "MAIN.EXE"), (self.bins_viewer, "SOP.BIN")):
            if viewer.pool_overflowing():
                said = _tr("The texts do not fit. Shorten some of them.")
                out.append((Problem(ERROR, _tr("Memory"), said, place=("tab", name)), name))
        return out

    def check_project(self):
        """([(Problem, where)], [note]) of the open game, or None if it could not be read."""
        panel = self.level_panel
        if not panel.apply_changes():
            return None
        found, notes = [], []
        with tempfile.TemporaryDirectory(prefix="tomba2edit_diff_") as folder:
            try:
                game = self._open_game(folder)
            except RuntimeError as error:  # an edit that cannot be saved
                game = None
                message = str(error).strip()
                found.append((Problem(ERROR, _tr("Edits that cannot be saved"), message), ""))
                notes.append(_tr("Geometry is checked only after the project can be saved."))
        image = self.require_source_disc("", ask=False)
        original = None
        if image:
            names = {
                os.path.basename(p) for p in map(panel.overlay_for_area, panel._level_names) if p
            } | {"MAIN.EXE"}
            original = project_diff.read_disc(image, sorted(names))
        else:
            notes.append(
                _tr("The original disc was not found, so problems of the original game are listed too.")
            )
        with contextlib.redirect_stdout(io.StringIO()):  # the text parsers print every entry
            found += self._text_problems()
        now, before = self._checked_levels(game, original)
        with open(panel.main_path, "rb") as f:
            exe = f.read()
        rooms = {chunk: panel.memory_rooms(chunk) for chunk in now}

        def check(progress):
            out = list(project_check.link_problems(now))
            out += project_check.unreachable(exe, now)
            programs = {level.chunk for level in project_check.own_programs(now)}
            for n, (chunk, level) in enumerate(now.items()):
                progress(n, len(now))
                old = before.get(chunk)
                out += project_check.memory_problems(chunk, rooms[chunk])
                changed = old is None or (level.exe, level.overlay) != (old.exe, old.overlay)
                if changed and chunk in programs:
                    out += project_check.exit_problems(level, old)
                if game is not None and (old is None or level.files != old.files):
                    out += project_check.geometry_problems(level, old)
            return out

        for problem in run_task(self, _tr("Project Check"), _tr("Checking the project..."), check):
            found.append((problem, panel._level_names.get(problem.chunk, "").replace("\n", " ")))
        for text in self._img_idx_problems({}):
            found.append((Problem(ERROR, _tr("Textures"), text), "TOMBA2.IMG"))
        found.sort(key=lambda item: item[0].level != ERROR)
        return found, notes

    def show_level_map(self):
        """File > Level Map."""
        from game.levels import level_map
        from gui.dialogs.level_map import LevelMap

        panel = self.level_panel
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return None
        if not panel.apply_changes():
            return None
        try:
            levels, _before = self._checked_levels(None, None)
            own = {level.chunk for level in project_check.own_programs(levels)}
            ways = run_task(
                self, _tr("Level Map"), _tr("Reading the doors and warps of every level..."),
                lambda progress: level_map.ways(levels, progress),
            )
        except (OSError, ValueError, struct.error) as error:
            QMessageBox.warning(self, _tr("Level Map"), str(error))
            return None
        names = {c: panel._level_names[c].replace("\n", " ") for c in levels if c in own}
        dialog = LevelMap(self, names, ways)
        dialog.show()
        return dialog

    def show_project_check(self):
        """File > Check Project."""
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return None
        try:
            result = self.check_project()
        except (OSError, ValueError, struct.error) as error:
            QMessageBox.warning(self, _tr("Project Check"), str(error))
            return None
        if result is None:
            return None
        dialog = CheckDialog(self, *result)
        dialog.show()
        return dialog

    def check_before_build(self):
        """Whether to build: asks only if there are problems."""
        try:
            result = self.check_project()
        except (OSError, ValueError, struct.error) as error:
            print(f"project check failed: {error}")
            return True  # the build has its own checks
        if result is None:
            return False
        problems, notes = result
        if not problems:
            return True
        return CheckDialog(self, problems, notes, building=True).exec() == QDialog.DialogCode.Accepted

    def show_problem(self, problem):
        """Open what a problem of the check is about."""
        kind, *value = problem.place
        panel = self.level_panel
        if kind == "text":
            self.show_text_entry(value[0])
        elif kind == "tab":
            self.main_tabs.setCurrentWidget(self.mainexe_viewer if value[0] == "MAIN.EXE" else self.bins_viewer)
        elif kind == "object":
            self.main_tabs.setCurrentWidget(panel)
            record = value[0]
            panel.go_to(
                problem.chunk,
                match=lambda i: i.placement is not None
                and i.placement.key() == record.key()
                and i.placement.position == record.position,
            )
        elif kind == "point":
            self.main_tabs.setCurrentWidget(panel)
            panel.go_to(problem.chunk, then=lambda: panel.look_at(value[0]))
        else:
            self.main_tabs.setCurrentWidget(panel)
            panel.go_to(problem.chunk)
