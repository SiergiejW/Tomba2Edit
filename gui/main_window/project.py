"""A session saved to disk and opened again.

A project is the game's data files plus everything the tool
worked out about them - see formats/archive/project_file.py for
the container.
"""

import json
import os
import shutil
import tempfile
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog, QMessageBox
from disc import source_disc
from formats.archive import project_file
from formats.archive.idx_parser import apply_labels, parse_idx_file
from formats.audio.sounds import snd_edit
from formats.executable.mainbin_editor import repack_pool as mainbin_repack_pool
from formats.executable.sop_editor import repack_pool as sop_repack_pool
from game import labels as labels_module
from gui.i18n import tr as _tr
from gui.main_window import recent


def _replace(source, destination, tries=40):
    """os.replace that retries if Windows has the file open for a moment, for example because of a
    virus scanner or the indexer.
    """
    import time

    for attempt in range(tries):
        try:
            return os.replace(source, destination)
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.25)


class ProjectMixin:
    """Saves a session to disk and opens it again.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _translation_project_state(self):
        """What the packed files do not show: which rows are orange or green and which have an
        asterisk. It is saved with the project, as JSON.
        """
        text_files = {}
        for kind, viewer in (("txtd", self.txtd_viewer), ("txt2", self.txt2_viewer)):
            for location, cached in viewer._file_state_cache.items():
                item = self.txtd_item_lookup.get(location)
                data = item.data(Qt.ItemDataRole.UserRole) if item else None
                if not data or not isinstance(data[0], int):
                    continue
                _id, dat_start, offset, _size = data
                address = dat_start + offset

                def locations(name):
                    return [
                        list(value) if isinstance(value, tuple) else value
                        for value in sorted(cached.get(name, ()))
                    ]

                record = text_files.setdefault(str(address), {"kind": kind, "edited": [], "exported": []})
                record["edited"] = locations("edited_locations")
                record["exported"] = locations("exported_locations")

        tree_files = {}
        for address, rows in self.address_rows.items():
            states = {self.txtd_file_states.get(id(row)) for row in rows}
            state = "edited" if "edited" in states else ("exported" if "exported" in states else None)
            if state:
                tree_files[str(address)] = state

        return {
            "text_files": text_files,
            "tree_files": tree_files,
            "pending_replacements": [
                {"address": info["address"], "label": info.get("label", "")}
                for info in self.pending_file_edits.values()
            ],
            "main_exe": self.mainexe_viewer.project_state(),
            "sop": self.bins_viewer.sop_viewer.project_state(),
            "img_dirty": bool(self.img_dirty),
            "info": self.project_info,
        }

    def _restore_translation_project_state(self, state):
        """Restore saved colors, stars and pending-work semantics."""
        state = state or {}
        self.project_info = dict(state.get("info") or {})
        for address_text, record in state.get("text_files", {}).items():
            try:
                address = int(address_text)
            except (TypeError, ValueError):
                continue
            locations = self.address_locations.get(address, ())
            if not locations:
                continue
            chunk_index, file_index = locations[0]
            item = self.txtd_item_lookup.get((chunk_index, file_index))
            data = item.data(Qt.ItemDataRole.UserRole) if item else None
            if not data:
                continue
            id_val, dat_start, offset, size = data
            kind = record.get("kind")
            viewer = self.txt2_viewer if kind == "txt2" else self.txtd_viewer
            if kind == "txt2":
                cached = viewer.file_state(
                    chunk_index, file_index, self.dat_file, dat_start, offset, size, id_val
                )
                decode = lambda value: int(value)
            else:
                cached = viewer.file_state(chunk_index, file_index, self.dat_file, dat_start, offset)
                decode = lambda value: tuple(int(part) for part in value)
            cached["edited_locations"].update(decode(value) for value in record.get("edited", ()))
            cached["exported_locations"].update(decode(value) for value in record.get("exported", ()))
            cached["exported_locations"] -= cached["edited_locations"]
            if cached["edited_locations"]:
                self.pending_txtd_edits[address] = {
                    "kind": kind or "txtd",
                    "id": id_val,
                    "dat_start": dat_start,
                    "offset": offset,
                    "data": cached["data"],
                    "locations": list(locations),
                }

        for address_text, visual in state.get("tree_files", {}).items():
            try:
                self._colour_address(int(address_text), visual)
            except (TypeError, ValueError):
                pass

        for saved in state.get("pending_replacements", ()):
            item = self.address_item.get(saved.get("address"))
            entry = self._entry_of(item)
            if entry is None:
                continue
            with open(self.dat_file, "rb") as source:
                source.seek(entry["address"])
                payload = source.read(entry["size"])
            self.pending_file_edits[entry["key"]] = dict(entry, data=payload, label=saved.get("label", ""))
            self._colour_address(entry["address"], "edited")

        self.mainexe_viewer.restore_project_state(state.get("main_exe"))
        self.bins_viewer.sop_viewer.restore_project_state(state.get("sop"))
        self.bins_viewer._refresh_sop_item_color()
        self.img_dirty = bool(state.get("img_dirty"))
        self._refresh_edit_status()

    def save_translation_project(self, project_dir=None, announce=True, snapshot_only=False, beside=None):
        """Save the work into a project folder that can be opened again.

        `project_dir` is the folder to write, or None to ask. Saving a .t2p writes such a folder and
        then packs it (see save_project_file()); `beside` is then the folder the .t2p goes in, from
        which the disc is found.

        It holds the game's files, not the 400 MB disc image:

            project/\n
                tomba2project.json\n
                Tomba 2 Game Files/TOMBA2.DAT, TOMBA2.IDX,
                    TOMBA2.IMG, tombadict.json\n
                MAIN.EXE   (when this disc has one)
                BIN/SOP.BIN (when story text is available)

        Saving into the open project writes the files first and then reopens the editor from them,
        so a later save cannot apply the same edits twice.
        """
        if not getattr(self, "dat_file", None):
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a Tomba! 2 disc first."))
            return False

        if not self.level_panel.apply_changes():
            return False

        if project_dir is None:
            project_dir = QFileDialog.getExistingDirectory(
                self, _tr("Choose an empty or existing project folder")
            )
        if not project_dir:
            return False
        game_folder_name = "Tomba 2 Game Files"
        manifest_path = os.path.join(project_dir, "tomba2project.json")
        # Version-1 projects keep their CD folder, so that Save does not create a second one. New
        # projects use a more descriptive name.
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, encoding="utf-8") as source:
                    old_manifest = json.load(source)
                game_folder_name = old_manifest.get("cd_folder") or game_folder_name
            except (OSError, ValueError, TypeError):
                pass
        cd_dir = os.path.join(project_dir, game_folder_name)
        try:
            os.makedirs(cd_dir, exist_ok=True)
        except OSError as exc:
            self._show_save_error(_tr("Project save failed"), str(exc))
            return False

        edits = self._pack_pending_txtd_edits()
        if edits is None:
            return False
        edits += self._pack_pending_file_edits()
        source_cd = os.path.dirname(self.dat_file)
        source_idx = os.path.join(source_cd, "TOMBA2.IDX")
        mainexe_edits = self.mainexe_viewer.all_edits()
        sop_path = self.bins_viewer.sop_viewer.sop_path
        sop_edits = self.bins_viewer.all_edits()
        project_state = self._translation_project_state()
        window_state = self._window_state()
        overlay_sources = {}  # {name: path}: each file is added once
        for path in (
            *(self.overlay_for_area(chunk) for chunk in range(4, 26)),
            *self.mod_overlay_files(),
        ):  # files a boot mod patched (gui/main_window/skip_intro.py)
            if path:
                overlay_sources.setdefault(os.path.basename(path).upper(), path)
        # Include non-area overlays too (intro, ending, demos). Prefer the
        # project's edited copy over recovered source data.
        from game.builds.game_build import OVERLAYS

        for name in OVERLAYS:
            if name == 'SOP' and sop_path:
                continue  # Repacked separately, including pending story edits.
            path = self.bin_file_path(name + '.BIN')
            if path:
                overlay_sources.setdefault(name + '.BIN', path)
        boot_exe = self.mod_boot_exe()
        in_place = os.path.normcase(os.path.abspath(source_cd)) == os.path.normcase(os.path.abspath(cd_dir))

        try:
            from formats.archive.repacker import repack_files

            output_dat = os.path.join(cd_dir, "TOMBA2.DAT")
            output_idx = os.path.join(cd_dir, "TOMBA2.IDX")
            output_img = os.path.join(cd_dir, "TOMBA2.IMG")
            exe_path = self.mainexe_viewer.exe_path
            output_exe = os.path.join(project_dir, "MAIN.EXE") if exe_path else None
            output_sop = os.path.join(project_dir, "BIN", "SOP.BIN") if sop_path else None

            # Always write a complete snapshot somewhere separate first.
            # Besides avoiding half-written projects, this makes source ==
            # destination safe on Windows (shutil.copy2 otherwise raises
            # SameFileError for an already-open project).
            with tempfile.TemporaryDirectory(prefix=".tomba2project-", dir=project_dir) as stage:
                stage_cd = os.path.join(stage, game_folder_name)
                os.makedirs(stage_cd)
                stage_dat = os.path.join(stage_cd, "TOMBA2.DAT")
                stage_idx = os.path.join(stage_cd, "TOMBA2.IDX")
                stage_img = os.path.join(stage_cd, "TOMBA2.IMG")

                if edits:
                    repack_files(self.dat_file, source_idx, edits, stage_dat, stage_idx)
                else:
                    shutil.copy2(self.dat_file, stage_dat)
                    shutil.copy2(source_idx, stage_idx)

                img = self._edited_img()
                if img is None:
                    shutil.copy2(os.path.join(source_cd, "TOMBA2.IMG"), stage_img)
                else:
                    with open(stage_img, "wb") as f:
                        f.write(img)

                stage_exe = None
                if exe_path:
                    stage_exe = os.path.join(stage, "MAIN.EXE")
                    if mainexe_edits:
                        mainbin_repack_pool(exe_path, self.mainexe_viewer.entries, mainexe_edits, stage_exe)
                    else:
                        shutil.copy2(exe_path, stage_exe)

                stage_sop = None
                stage_overlays = []
                if overlay_sources:
                    stage_bin = os.path.join(stage, "BIN")
                    os.makedirs(stage_bin, exist_ok=True)
                    for source_overlay in overlay_sources.values():
                        relative = "BIN/" + os.path.basename(source_overlay)
                        destination = os.path.join(stage_bin, os.path.basename(source_overlay))
                        shutil.copy2(source_overlay, destination)
                        stage_overlays.append((destination, relative))
                    staged = {os.path.basename(path).upper(): path for path, _ in stage_overlays}

                    def staged_bytes(name):
                        with open(staged[name.upper()], "rb") as f:
                            return f.read()

                    try:
                        music = self.snd_edits.patch_overlays({}, staged_bytes)
                    except (KeyError, snd_edit.SndEditError) as exc:
                        raise RuntimeError(_tr("The music couldn't be written: {0}").format(exc)) from exc
                    for name, data in music.items():
                        with open(staged[name.upper()], "wb") as f:
                            f.write(data)
                if sop_path:
                    stage_bin = os.path.join(stage, "BIN")
                    os.makedirs(stage_bin, exist_ok=True)
                    stage_sop = os.path.join(stage_bin, "SOP.BIN")
                    if sop_edits:
                        sop_repack_pool(sop_path, self.bins_viewer.sop_viewer.entries, sop_edits, stage_sop)
                    else:
                        shutil.copy2(sop_path, stage_sop)

                stage_boot = None
                if boot_exe:
                    stage_boot = os.path.join(stage, os.path.basename(boot_exe))
                    shutil.copy2(boot_exe, stage_boot)

                from formats.text import translation

                translation.save(stage_cd, translation.active())

                # Edits to the DAT and IMG are already in the files written above. The names in the
                # tree and staged voice clips are not in any of them, so they are saved here. Music
                # and sound effects are saved whole, so a project can be edited without the disc.
                stage_snd = None
                if self.snd_edits.loaded():
                    stage_snd = os.path.join(stage, "TOMBA2.SND")
                    try:
                        with open(stage_snd, "wb") as f:
                            f.write(self.snd_edits.rebuild())
                    except (OSError, snd_edit.SndEditError) as exc:
                        raise RuntimeError(_tr("The music couldn't be written: {0}").format(exc)) from exc

                stage_labels = None
                if self.labels is not None:
                    stage_labels = os.path.join(stage, "labels.json")
                    try:
                        labels_module.save(self.labels, stage_labels)
                    except (OSError, ValueError):
                        stage_labels = None

                stage_voice_index = stage_voice_blob = None
                if self.voice_edits.count():
                    voice_dir = os.path.join(stage, "voice")
                    os.makedirs(voice_dir, exist_ok=True)
                    stage_voice_index = os.path.join(voice_dir, "edits.json")
                    stage_voice_blob = os.path.join(voice_dir, "edits.bin")
                    try:
                        self.voice_edits.to_files(
                            stage_voice_index, stage_voice_blob, (self.source_disc or {}).get("digest")
                        )
                    except OSError:
                        stage_voice_index = stage_voice_blob = None

                movies = sorted(self.movie_panel.replaced)
                for name in movies:
                    os.makedirs(os.path.join(stage, "movies"), exist_ok=True)
                    shutil.copyfile(self.movie_panel.replaced[name], os.path.join(stage, "movies", name))

                manifest = {
                    "format": "tomba2edit-translation-project",
                    "version": 3,
                    "cd_folder": game_folder_name,
                    "main_exe": "MAIN.EXE" if exe_path else None,
                    "sop_bin": "BIN/SOP.BIN" if sop_path else None,
                    "overlays": [relative for _, relative in stage_overlays],
                    "snd": "TOMBA2.SND" if stage_snd else None,
                    "boot_exe": os.path.basename(stage_boot) if stage_boot else None,
                    "labels": "labels.json" if stage_labels else None,
                    "voice_index": ("voice/edits.json" if stage_voice_index else None),
                    "voice_blob": ("voice/edits.bin" if stage_voice_blob else None),
                    "movies": movies,
                    "source_image": self.current_iso_path,
                    # What the disc is, not only where it was. An
                    # absolute path alone died the moment the project or
                    # the disc moved, and took Build Disc and the spoken
                    # dialogue with it - see disc/source_disc.
                    "source_disc": source_disc.beside(self.source_disc, beside or project_dir),
                    "editor_state": project_state,
                    "window": window_state,
                }
                stage_manifest = os.path.join(stage, "tomba2project.json")
                with open(stage_manifest, "w", encoding="utf-8") as f:
                    json.dump(manifest, f, ensure_ascii=False, indent=2)

                _replace(stage_dat, output_dat)
                _replace(stage_idx, output_idx)
                _replace(stage_img, output_img)
                _replace(os.path.join(stage_cd, "tombadict.json"), os.path.join(cd_dir, "tombadict.json"))
                if stage_exe:
                    _replace(stage_exe, output_exe)
                if stage_sop:
                    os.makedirs(os.path.dirname(output_sop), exist_ok=True)
                    _replace(stage_sop, output_sop)
                for staged_overlay, relative in stage_overlays:
                    destination = os.path.join(project_dir, relative)
                    os.makedirs(os.path.dirname(destination), exist_ok=True)
                    _replace(staged_overlay, destination)
                if stage_boot:
                    _replace(stage_boot, os.path.join(project_dir, os.path.basename(stage_boot)))
                if stage_snd:
                    _replace(stage_snd, os.path.join(project_dir, "TOMBA2.SND"))
                if stage_labels:
                    _replace(stage_labels, os.path.join(project_dir, "labels.json"))
                if stage_voice_index:
                    out_voice = os.path.join(project_dir, "voice")
                    os.makedirs(out_voice, exist_ok=True)
                    _replace(stage_voice_index, os.path.join(out_voice, "edits.json"))
                    _replace(stage_voice_blob, os.path.join(out_voice, "edits.bin"))
                for name in movies:
                    os.makedirs(os.path.join(project_dir, "movies"), exist_ok=True)
                    _replace(os.path.join(stage, "movies", name), os.path.join(project_dir, "movies", name))
                _replace(stage_manifest, os.path.join(project_dir, "tomba2project.json"))

        except Exception as exc:
            self._show_save_error(_tr("Project save failed"), str(exc))
            return False

        if in_place:
            # The source files were just replaced. Clear the old edits and reopen the saved files,
            # otherwise the next save would apply the same edits again.
            self.pending_txtd_edits.clear()
            self.pending_file_edits.clear()
            self.txtd_file_states.clear()
            self.txtd_viewer.clear_cache()
            self.txt2_viewer.clear_cache()
            self.bins_viewer.clear_cache()
            self.dat_file = output_dat
            parse_idx_file(self, cd_dir)
            self._load_mainexe(output_exe)
            self._load_bins(
                ([{"name": "SOP.BIN", "size": os.path.getsize(output_sop)}] if output_sop else [])
                + [
                    {
                        "name": os.path.basename(relative),
                        "size": os.path.getsize(os.path.join(project_dir, relative)),
                    }
                    for _, relative in stage_overlays
                ],
                output_sop,
            )
            self._restore_translation_project_state(project_state)
            self._restore_trees(window_state["trees"])
            self.load_translation_tab(cd_dir)
            self.mainexe_viewer.reload_preview_font(cd_dir, self.preview_glyph_top())

        if snapshot_only:
            return True
        self._project_snapshot_path = project_dir
        self.level_panel.mark_saved()
        if not announce:
            return True
        self.mark_work_saved()
        self.autosave.discard()
        recent.remember(self._theme_settings, recent.PROJECTS, project_dir)
        QMessageBox.information(
            self,
            _tr("Project saved"),
            _tr(
                "The working folder contains everything needed for this project:\n\n    {0}\n\nTo "
                "continue later, choose File > Open Project Folder / Game Folder and select this "
                "folder. It includes the character table and the font page, so no separate "
                "letters.json is needed."
            ).format(project_dir),
        )
        return True

    def _project_is_scratch(self):
        """Whether the open project is only in the temporary working folder and was not saved yet."""
        return bool(
            self._project_work
            and self._project_snapshot_path
            and not self._project_file_path
            and os.path.normcase(os.path.abspath(self._project_snapshot_path))
            == os.path.normcase(os.path.abspath(self._project_work))
        )

    def _confirm_project_before_close(self, event):
        """Return False when the user cancels a close of temporary work."""
        editor = getattr(self.level_panel, "_collision_editor", None)
        if editor is not None and not editor.close():
            return False
        if (
            self.current_iso_path and not self._project_snapshot_path and not self._project_file_path
        ) or self._project_is_scratch():
            from formats.text import translation

            has_work = (
                self.img_dirty
                or self.pending_txtd_edits
                or self.pending_file_edits
                or self.mainexe_viewer.has_pending_edits()
                or self.bins_viewer.has_pending_edits()
                or translation.active().chars
                or self.level_panel.has_unsaved_changes()
                or self._restored_work
            )
            if has_work:
                answer = QMessageBox.question(
                    self,
                    _tr("Save the project first?"),
                    _tr(
                        "This disc was opened from an image, so its extracted files are "
                        "temporary. If you close now, unsaved changes to the font page, "
                        "character assignments and text are lost.\n\nYes - save a project now\nNo - "
                        "close and discard the temporary files\nCancel - stay in the editor"
                    ),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No
                    | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Yes,
                )
                if answer == QMessageBox.StandardButton.Yes:
                    if not self.save_project():
                        return False
                elif answer != QMessageBox.StandardButton.No:
                    return False
        elif (self._project_file_path or self._project_snapshot_path) and self.has_unsaved_work():
            name = os.path.basename(self._project_file_path or self._project_snapshot_path)
            answer = QMessageBox.question(
                self,
                _tr("Save the project first?"),
                _tr("{0} has changes that are not saved.").format(name),
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if answer == QMessageBox.StandardButton.Save:
                return bool(self.save_project())
            return answer == QMessageBox.StandardButton.Discard
        return True

    # ------------------------------------------------------------------ A project as one file
    # ------------------------------------------------------------------
    #
    # A .t2p is a zip of the project folder. Opening unpacks it into a working folder and opens
    # that; saving writes the folder and packs it.

    def _restore_project_audio(self, project_root, manifest):
        relative = manifest.get("snd")
        if relative:
            path = os.path.join(project_root, relative)
            if os.path.isfile(path):
                try:
                    with open(path, "rb") as f:
                        self.snd_edits.set_source(f.read(), from_project=True)
                except OSError:
                    pass

    def _restore_project_extras(self, project_root, manifest):
        """Restore the parts of a project that are not disc files.

        Replaced models and textures are already in the project's TOMBA2.DAT. The tree's names and
        staged voices are stored as separate files.
        """
        relative = manifest.get("labels")
        if relative:
            path = os.path.join(project_root, relative)
            if os.path.isfile(path):
                try:
                    self.labels = labels_module.load(path)
                    self.labels_override = self.labels
                    apply_labels(self)
                except (OSError, ValueError, labels_module.LabelError):
                    pass

        paths = {
            os.path.basename(name): os.path.join(project_root, "movies", os.path.basename(name))
            for name in manifest.get("movies") or ()
        }
        self.movie_panel.set_replaced({name: path for name, path in paths.items() if os.path.isfile(path)})

        index = manifest.get("voice_index")
        blob = manifest.get("voice_blob")
        if not (index and blob):
            return
        index_path = os.path.join(project_root, index)
        blob_path = os.path.join(project_root, blob)
        if not (os.path.isfile(index_path) and os.path.isfile(blob_path)):
            return
        loaded, refused = self.voice_edits.from_files(
            index_path,
            blob_path,
            image=self.current_iso_path,
            disc_digest=(self.source_disc or {}).get("digest"),
        )
        if refused:
            QMessageBox.warning(
                self,
                _tr("Staged voice not restored"),
                _tr(
                    "This project has replaced dialogue audio, but {0}.\n\nEverything else opened "
                    "normally. The voice edits are still in the project file and are loaded when "
                    "the project is opened with its original disc."
                ).format(refused),
            )
        elif loaded:
            self.statusBar().showMessage(_tr('{0} staged voice sector(s) restored.').format(loaded), 8000)
        self._refresh_edit_status()

    def _keep_work_dirs(self):
        """Mark this window's folders as used, so that no other window sweeps them."""
        for path in (self._project_work, self.iso_handler and self.iso_handler.get_temp_dir()):
            if path:
                try:
                    os.utime(path)
                except OSError:
                    pass

    @classmethod
    def _sweep_stale_work_dirs(cls, older_than_hours=12):
        """Delete temporary copies left by earlier runs. A window cannot always remove its own,
        because the game's files are still open when it closes. Only those older than half a day,
        because a newer one may belong to another open window.
        """
        root = tempfile.gettempdir()
        cutoff = time.time() - older_than_hours * 3600
        try:
            names = os.listdir(root)
        except OSError:
            return
        for name in names:
            if not name.startswith((cls.WORK_PREFIX, *cls.TEMP_PREFIXES)):
                continue
            path = os.path.join(root, name)
            try:
                if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                    os.rename(path, path + "-old")  # Windows does not allow this while a file in it is open
                    shutil.rmtree(path + "-old", ignore_errors=True)
            except OSError:
                continue

    def _project_work_dir(self):
        """The folder where an open .t2p is unpacked, created on first use.

        One per window, so that opening a second project does not leave the files of the first one
        (32 MB). unpack() empties it each time.
        """
        if self._project_work is None:
            self._project_work = tempfile.mkdtemp(prefix=self.WORK_PREFIX)
        return self._project_work

    def open_project_file(self, path=None):
        """Open a .t2p, asking for one if none was named."""
        if path is None:
            start = self._theme_settings.value(self.PROJECT_SETTING, "", str)
            path, _ = QFileDialog.getOpenFileName(
                self, _tr("Open a project"), start, _tr('{0};;All files (*)').format(_tr(project_file.FILTER))
            )
        if not path:
            return False
        try:
            manifest = project_file.read_manifest(path)
        except project_file.ProjectFileError as exc:
            QMessageBox.critical(self, _tr("Couldn't open that project"), str(exc))
            return False
        if manifest.get("format") != project_file.FORMAT:
            QMessageBox.critical(
                self,
                _tr("Couldn't open that project"),
                _tr("{0} is not a Tomba 2 project.").format(os.path.basename(path)),
            )
            return False
        # Asked before unpacking, which empties the folder of the project still open.
        if not self._confirm_discard_session("project"):
            return False
        work = self._project_work_dir()
        try:
            project_file.unpack(path, work)
        except project_file.ProjectFileError as exc:
            QMessageBox.critical(self, _tr("Couldn't open that project"), str(exc))
            return False
        self._project_file_path = path
        self._theme_settings.setValue(self.PROJECT_SETTING, path)
        recent.remember(self._theme_settings, recent.PROJECTS, path)
        self.open_folder_dialog(work, confirmed=True)
        # open_folder_dialog shows the working directory, which is a temporary path. Show the
        # project's name instead.
        self.folder_info_label.setText(_tr('Loaded project: {0}').format(path))
        return True

    def save_project_file(self, path=None):
        """Save to a .t2p, asking where if it isn't already known."""
        if not getattr(self, "dat_file", None):
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a Tomba! 2 disc first."))
            return False
        if path is None:
            start = self._project_file_path or self._theme_settings.value(self.PROJECT_SETTING, "", str)
            path, _ = QFileDialog.getSaveFileName(
                self, _tr("Save project"), start, _tr('{0};;All files (*)').format(_tr(project_file.FILTER))
            )
            if not path:
                return False
            if not path.lower().endswith(project_file.EXTENSION):
                path += project_file.EXTENSION

        # Written as a folder into the working directory first, which also moves the editor to the
        # saved files, like a folder project. The folder is then zipped.
        work = self._project_work_dir()
        if not self.save_translation_project(
            work, announce=False, beside=os.path.dirname(os.path.abspath(path))
        ):
            return False
        try:
            project_file.pack(work, path)
        except project_file.ProjectFileError as exc:
            QMessageBox.critical(self, _tr("Project save failed"), str(exc))
            return False

        self._project_file_path = path
        self.mark_work_saved()
        self.autosave.discard()
        self._theme_settings.setValue(self.PROJECT_SETTING, path)
        recent.remember(self._theme_settings, recent.PROJECTS, path)
        size = os.path.getsize(path) / (1024 * 1024)
        self.folder_info_label.setText(_tr('Loaded project: {0}').format(path))
        self.statusBar().showMessage(_tr('Saved {0} ({1:.0f} MB)').format(os.path.basename(path), size), 8000)
        return True

    def save_project(self):
        """Save over whatever this project already is."""
        if self._project_file_path:
            return self.save_project_file(self._project_file_path)
        if self._project_snapshot_path and not self._project_is_scratch():
            return self.save_translation_project(self._project_snapshot_path)
        return self.save_project_file()
