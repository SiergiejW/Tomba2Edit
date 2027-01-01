"""The original disc of a project: finding it, opening it and writing it.

A project only has the game's files. The CD audio, the XA music and the spoken dialogue are only in
a disc image, so the program stores its path and searches for it when needed.
"""

import json
import mmap
import os
import re
import tempfile

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
from disc import source_disc
from disc.iso_handler import ISOHandler
from formats.archive.idx_parser import parse_idx_file
from formats.audio.sounds import snd_edit
from formats.audio.voices import voice
from formats.executable.mainbin_editor import MainBinEditError, repack_pool as mainbin_repack_pool
from formats.executable.sop_editor import SopEditError, repack_pool as sop_repack_pool
from game.builds import game_build
from game.builds.run_layouts import SERIALS
from gui.i18n import tr as _tr
from gui.main_window import recent as recent_files


class DiscMixin:
    """Finds, opens and writes the original disc of a project.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _disc_hints(self):
        """Folders to search before asking the user for the disc."""
        hints = []

        def add(folder):
            if folder and os.path.isdir(folder) and folder not in hints:
                hints.append(folder)

        # A .t2p is unpacked elsewhere: what counts is where the file itself is.
        beside = (
            os.path.dirname(os.path.abspath(self._project_file_path))
            if self._project_file_path
            else self._project_snapshot_path
        )
        add(source_disc.relative_folder(self.source_disc, beside))
        if self._project_file_path:
            add(beside)
            add(os.path.dirname(beside))
        add(self._project_snapshot_path)
        if self._project_snapshot_path:
            add(os.path.dirname(self._project_snapshot_path))
        if self.dat_file:
            add(os.path.dirname(self.dat_file))
            add(os.path.dirname(os.path.dirname(self.dat_file)))
        recent = self._theme_settings.value(self.DISC_SETTING, "", str)
        if recent:
            add(os.path.dirname(recent))
        return hints

    def attach_source_disc(self, path, quiet=False):
        """Make `path` the disc this session builds and plays from. A cue sheet is accepted and
        leads to its data track. Returns the track's path, or None after showing the reason.
        """
        try:
            record = source_disc.record(path)
        except source_disc.SourceDiscError as exc:
            if not quiet:
                QMessageBox.critical(self, _tr("That isn't a disc image"), str(exc))
            return None

        track = record["path"]
        self.current_iso_path = track
        self.source_disc = record
        self._disc_search_failed = False
        self._theme_settings.setValue(self.DISC_SETTING, path)

        # Everything that plays from the disc gets it here, so attaching it once is enough. A
        # 2048-byte ISO has no usable voice (see formats/audio/voices/voice.py). Music and sound
        # effects are read once and kept, so they can be edited and saved in a project without the
        # disc.
        self._load_snd(track)
        for panel in (self.voice_panel, self.music_panel, self.sfx_panel):
            try:
                panel.set_image(track)
            except Exception:
                pass
        if not self.movie_panel.movies:
            self.movie_panel.set_source(track)
        self._refresh_edit_status()
        if not quiet and not source_disc.is_raw_track(record):
            QMessageBox.information(
                self,
                _tr("Opened, but not a raw track"),
                _tr(
                    "{0} is a {1}-byte sector image.\n\nThe text and graphics work, but the spoken "
                    "dialogue and the CD music are missing: an image with 2048-byte sectors does "
                    "not contain 12% of every audio sector. For the audio, open the disc's .cue "
                    "or its Track 1 .bin instead."
                ).format(os.path.basename(track), record['sector_size']),
            )
        return track

    def _load_snd(self, track):
        """Take TOMBA2.SND off the disc, unless a project brought one.

        A project's own copy wins: it is the one with the edits in it,
        and the disc is only ever the place the first copy came from."""
        if self.snd_edits.from_project or self.snd_edits.count():
            return
        try:
            data = voice.extract_file(track, "TOMBA2.SND")
        except Exception:
            data = None
        if data:
            self.snd_edits.set_source(data)

    def bin_file_bytes(self, name):
        """BIN/`name` of the open game or project, or None."""
        path = self.bin_file_path(name)
        if not path:
            return None
        with open(path, "rb") as f:
            return f.read()

    def _replaced_files(self):
        """{name: bytes} of the level edits, boot mods and overlay music. On an error it shows the
        reason and returns None.
        """
        files = self.level_panel.disc_replacements()
        files.update(self.mod_disc_files())
        try:
            return self.snd_edits.patch_overlays(files, self.bin_file_bytes)
        except (OSError, snd_edit.SndEditError) as exc:
            QMessageBox.critical(
                self, _tr("Save failed"), _tr('Could not rebuild the files: {0}').format(exc)
            )
            return None

    def _with_door_sounds(self, files, image):
        """The disc files with the sounds their doors and tunnels play - game/objects/warp_sounds.py."""
        from game.objects import warp_sounds

        def source(name):
            if name == "TOMBA2.SND" and self.snd_edits.loaded():
                return self.snd_edits.rebuild()
            path = (
                os.path.join(os.path.dirname(self.dat_file), name) if getattr(self, "dat_file", None) else ""
            )
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    return f.read()
            return voice.extract_file(image, name) if image else None

        return warp_sounds.finish(files, source)

    def _recover_project_overlays(self, exe_path):
        """Older projects saved only SOP; recover the omitted native files."""
        self._recovered_overlays = {}
        if not exe_path:
            return
        image = self.require_source_disc('restore level and voice data', ask=False)
        if not image:
            return
        from disc.project_assets import recover_overlays

        work = tempfile.TemporaryDirectory(prefix='tomba-project-overlays-')
        try:
            paths = recover_overlays(image, exe_path, work.name)
        except (OSError, ValueError):
            work.cleanup()
            return
        self._project_overlay_work = work
        self._recovered_overlays = {os.path.basename(p).upper(): p for p in paths}

    def require_source_disc(self, reason, ask=True):
        """The disc's data track: the stored path, the result of a search, or the user's choice.

        `reason` completes the sentence "The original disc is needed to ..." in the dialog. Returns
        None if there is no disc.
        """
        current = getattr(self, "current_iso_path", None)
        if current and os.path.exists(current):
            return current

        # A search lists folders and fingerprints the images in them. The silent caller runs for
        # every line of dialogue, so after a failed search it is not repeated until a disc is
        # attached or a project is opened.
        if not self._disc_search_failed:
            found = source_disc.locate(self.source_disc, self._disc_hints())
            if found:
                return self.attach_source_disc(found, quiet=True)
            self._disc_search_failed = True
        if not ask:
            return None

        wanted = self._wanted_disc()
        known = bool(self.source_disc)
        answer = QMessageBox.question(
            self,
            _tr("Which disc?"),
            _tr('The original disc image is needed to {0}.\n\n').format(reason)
            + (
                _tr("This project was made from {0}, which is no longer at its previous "
                    "location.\n\n").format(wanted)
                if known
                else _tr(
                    "The game's extracted files don't contain the CD audio, the spoken dialogue "
                    "or the disc structure, so the original disc image is needed too.\n\n"
                )
            )
            + _tr("Find it now?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None

        start = next(iter(self._disc_hints()), "")
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Open the disc image this project was made from"), start, _tr(source_disc.FILTER)
        )
        if not path:
            return None

        if not self._right_disc(path):
            return None
        return self.attach_source_disc(path)

    @staticmethod
    def _version_name(exe):
        """The release and serial of a MAIN.EXE's bytes, "" when it is none that is known."""
        name = game_build.layout_name(exe or b"")
        return f"{_tr(game_build.LABELS[name])}, {SERIALS[name]}" if name else ""

    def _project_version(self):
        try:
            with open(self.mainexe_viewer.exe_path or "", "rb") as f:
                return self._version_name(f.read(game_build.EXE_HEADER))
        except OSError:
            return ""

    def _disc_version(self, path):
        try:
            return self._version_name(voice.extract_file(source_disc.data_track(path), "MAIN.EXE"))
        except Exception:  # not a disc: attach_source_disc() shows the message
            return ""

    def _wanted_disc(self):
        """The disc this project needs, with the release it is."""
        return ": ".join(filter(None, (self._project_version(), source_disc.describe(self.source_disc))))

    def _right_disc(self, path):
        """Whether to use the disc at `path`: it is the project's disc, or the user accepted a
        different one.
        """
        if source_disc.matches(path, self.source_disc):
            return True
        try:
            source_disc.fingerprint(path)
        except source_disc.SourceDiscError:
            return True  # attach_source_disc() shows what is wrong with it
        version, needed = self._disc_version(path), self._project_version()
        if not (self.source_disc or {}).get("digest") and (not needed or version == needed):
            return True  # nothing recorded to tell them apart by
        offered = ": ".join(filter(None, (version, os.path.basename(path))))
        return (
            QMessageBox.warning(
                self,
                _tr("That's a different disc"),
                _tr(
                    "{0} isn't the image this project was made from ({1}).\n\nA different region "
                    "or revision has the game's files in different places, so the result can "
                    "contain errors that are hard to notice.\n\nUse it anyway?"
                ).format(offered, self._wanted_disc()),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    @staticmethod
    def _legacy_source_disc(manifest):
        """The disc of an older project, as far as it is known.

        Version 1 and 2 manifests only stored a path, `source_image`. If the file is there it gets a
        fingerprint now. If not, its name is kept, so it can be found beside the project or named
        when asking for it.
        """
        legacy = manifest.get("source_image")
        if not legacy:
            return None
        try:
            return source_disc.record(legacy)
        except source_disc.SourceDiscError:
            return {"name": os.path.basename(legacy), "path": legacy}

    def attach_disc_dialog(self):
        """File > Attach Disc Image. Sets the disc for a session that was started from files."""
        start = next(iter(self._disc_hints()), "")
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Attach the disc image this project was made from"), start, _tr(source_disc.FILTER)
        )
        if not path or (getattr(self, "dat_file", None) and not self._right_disc(path)):
            return
        track = self.attach_source_disc(path)
        if track:
            self.statusBar().showMessage(
                _tr('Disc attached: {0} - voice, music and Build ROM can use it now.').format(
                    os.path.basename(track)
                ),
                8000,
            )

    def voice_image_path(self):
        """The disc for reading voice, or None. It never asks the user, because it is called during
        playback, but it finds a project's stored disc.
        """
        found = self.require_source_disc(_tr("play the spoken dialogue"), ask=False)
        if found:
            return found
        return getattr(self.voice_panel, "image", None)

    def _confirm_discard_session(self, opening):
        """Ask before replacing the session, only if there are unsaved changes, and list them."""
        if not self.has_unsaved_work():
            return True
        unsaved = []
        if self._restored_work:
            unsaved.append(_tr("work restored from the automatic copy"))
        if self.pending_txtd_edits:
            unsaved.append(_tr('{0} TXTD/TXT2 edit(s)').format(len(self.pending_txtd_edits)))
        if self.pending_file_edits:
            unsaved.append(_tr('{0} file edit(s)').format(len(self.pending_file_edits)))
        if self.mainexe_viewer.has_pending_edits():
            unsaved.append(_tr('{0} MAIN.EXE text edit(s)').format(len(self.mainexe_viewer.pending_edits())))
        if self.bins_viewer.has_pending_edits():
            unsaved.append(_tr('{0} SOP.BIN edit(s)').format(len(self.bins_viewer.pending_edits())))
        if self.snd_edits.count():
            unsaved.append(_tr('{0} audio edit(s)').format(self.snd_edits.count()))
        level = self.level_panel.unsaved_summary()
        if level:
            unsaved.append(level)
        if not unsaved:
            return True
        proceed = QMessageBox.question(
            self,
            _tr("Discard unsaved edits?"),
            _tr("Not saved yet:\n\n    ")
            + "\n    ".join(unsaved)
            + _tr('\n\nOpening a new {0} will discard them.\n\nContinue anyway?').format(opening),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return proceed == QMessageBox.StandardButton.Yes

    def export_bin(self, _checked=False, *, test_run=None, target=None, patch=None, test_ready=None):
        """Write the edits into a copy of the disc's data track.

        Unlike Save ISO, this keeps the disc playable: only the sectors of edited files are
        rewritten, so the music and voice stay as they were. The audio track and the cue sheet are
        copied along. With `patch`, the track is temporary and its difference from the original is
        written to that path.
        """
        import tempfile

        from formats.archive import bin_writer

        if not self.level_panel.apply_changes():
            return
        level_replacements = self._replaced_files()
        if level_replacements is None:
            return

        # A project has the game's files but not the disc, so ask for the image.
        source = self.require_source_disc(
            _tr(
                "build a playable disc: the CD audio and the streamed music are only complete in "
                "a copy of the original track"
            )
        )
        if not source:
            return
        if not source_disc.is_raw_track(source):
            QMessageBox.critical(
                self,
                _tr("Not a raw disc track"),
                _tr(
                    "{0} has 2048-byte sectors, so it does not contain the CD audio and the XA "
                    "music.\n\nBuild from the disc's .cue or its Track 1 .bin instead, or use "
                    "Advanced > Save ISO for a data-only image without sound."
                ).format(os.path.basename(source)),
            )
            return
        mainexe_edits = self.mainexe_viewer.all_edits()
        sop_edits = self.bins_viewer.all_edits()
        # A voice edit is only counted if it was staged for this track. Its sector positions are not
        # valid on another disc and would overwrite other data there.
        voice_edits = (
            self.voice_edits if self.voice_edits.image == source and self.voice_edits.count() else None
        )
        voice_mismatch = bool(self.voice_edits.count() and not voice_edits)
        if (
            not self.pending_txtd_edits
            and not self.pending_file_edits
            and not mainexe_edits
            and not sop_edits
            and not self.img_dirty
            and not voice_edits
            and not self.movie_panel.replaced
            and not level_replacements
            # An edited sequence or a replaced sound effect changes TOMBA2.SND, which is written
            # below, so it has to be counted here.
            and not self.snd_edits.needs_export()
            and test_run is None
        ):
            QMessageBox.information(self, _tr("Nothing to save"), _tr("No edits are pending."))
            return
        if test_run is None and not self.check_before_build():
            return
        is_car = os.path.splitext(source)[1].lower() == ".car"
        extension = ".car" if is_car else ".bin"
        default = os.path.splitext(os.path.basename(source))[0] + " (edited)" + extension
        filters = (
            _tr("Special Edition disc (*.car);;Disc track (*.bin)") if is_car else _tr("Disc track (*.bin)")
        )
        if test_run is None and patch is None:
            target, _ = QFileDialog.getSaveFileName(self, _tr("Save patched disc image"), default, filters)
        if not target and not patch:
            return

        edits = self._pack_pending_txtd_edits()
        if edits is None:
            return
        edits += self._pack_pending_file_edits()
        replacements = dict(level_replacements)
        with tempfile.TemporaryDirectory(prefix="tomba2bin_") as work:
            if patch:
                target = os.path.join(work, "patched" + extension)
            try:
                if edits:
                    from formats.archive.repacker import repack_files

                    dat = os.path.join(work, "TOMBA2.DAT")
                    idx = os.path.join(work, "TOMBA2.IDX")
                    repack_files(
                        self.dat_file,
                        os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX"),
                        edits,
                        dat,
                        idx,
                    )
                    replacements["TOMBA2.DAT"] = open(dat, "rb").read()
                    replacements["TOMBA2.IDX"] = open(idx, "rb").read()
                # Reopened projects contain already changed character geometry and textures. Pending
                # edits above have priority over the saved files.
                if self._project_snapshot_path:
                    for name in ("TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG"):
                        if name not in replacements:
                            with open(os.path.join(os.path.dirname(self.dat_file), name), "rb") as f:
                                replacements[name] = f.read()
                img = self._edited_img()
                if img is not None:
                    replacements["TOMBA2.IMG"] = img
                if mainexe_edits:
                    exe = os.path.join(work, "MAIN.EXE")
                    mainbin_repack_pool(
                        self.mainexe_viewer.exe_path, self.mainexe_viewer.entries, mainexe_edits, exe
                    )
                    replacements["MAIN.EXE"] = open(exe, "rb").read()
                if sop_edits:
                    sop = os.path.join(work, "SOP.BIN")
                    sop_repack_pool(
                        self.bins_viewer.sop_viewer.sop_path,
                        self.bins_viewer.sop_viewer.entries,
                        sop_edits,
                        sop,
                    )
                    replacements["SOP.BIN"] = open(sop, "rb").read()
                # The music and sound effects are in TOMBA2.SND and not in the DAT, so an edited
                # sequence is written as a whole file, like MAIN.EXE.
                if self.snd_edits.needs_export():
                    replacements["TOMBA2.SND"] = self.snd_edits.rebuild()
                replacements = self._with_door_sounds(replacements, source)
            except Exception as exc:
                QMessageBox.critical(
                    self, _tr("Save failed"), _tr('Could not rebuild the files: {0}').format(exc)
                )
                return

            # If the IDX offsets do not match the IMG, no chunk can be read, and the error is only
            # visible in the game - see formats/textures/img_writer.check.
            problems = self._img_idx_problems(replacements)
            if problems:
                QMessageBox.critical(
                    self,
                    _tr("Save refused"),
                    _tr(
                        "TOMBA2.IDX and TOMBA2.IMG do not match. With these two files the disc's "
                        "artwork could not be read:\n\n"
                    )
                    + "\n".join(problems[:6]),
                )
                return

            source_idx = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
            if not self._offer_frame_buffer_patch(
                replacements, dat if edits else self.dat_file, idx if edits else source_idx
            ):
                return

            self._make_room_for_objects(replacements, source)

            # Replaced music only plays for its own length if MAIN.EXE's track table has that length
            # - formats/audio/music/music_edit.py.
            from formats.audio.music import music_edit

            music = music_edit.count(voice_edits) if voice_edits else 0
            if music:
                try:
                    exe = replacements.get("MAIN.EXE")
                    if exe is None:
                        with open(self.mainexe_viewer.exe_path, "rb") as f:
                            exe = f.read()
                    replacements["MAIN.EXE"] = music_edit.patch_exe(exe, voice_edits)
                except (OSError, ValueError, TypeError) as exc:
                    QMessageBox.critical(
                        self,
                        _tr("Save failed"),
                        _tr("The replaced music's lengths could not be written into MAIN.EXE: {0}").format(
                            exc
                        ),
                    )
                    return

            self.statusBar().showMessage(_tr("Copying the track..."), 0)
            QApplication.processEvents()
            try:
                if test_run is not None:
                    test_run.patch(replacements, self._mod_source)
                    if test_ready and test_ready(replacements, source, voice_edits):
                        self.statusBar().clearMessage()
                        return
                notes = bin_writer.patch_track(
                    source, target, replacements, quick_test=test_run is not None or patch is not None
                )
                if voice_edits:
                    bin_writer.write_sectors(target, voice_edits.sectors)
                    notes.append(
                        _tr('XA audio: {0} sector(s) patched').format(voice_edits.count())
                        + (
                            _tr(' - {0} replaced music track(s), with their lengths set in MAIN.EXE').format(
                                music
                            )
                            if music
                            else ""
                        )
                    )
                if self.movie_panel.replaced:
                    from formats.movies import movie_import

                    written = movie_import.write_to_disc(target, self.movie_panel.replaced)
                    notes.append(_tr("Movies replaced: {0}").format(", ".join(written)))
            except Exception as exc:
                QMessageBox.critical(self, _tr("Save failed"), str(exc))
                self.statusBar().clearMessage()
                return
            if patch:
                self.statusBar().clearMessage()
                self._write_patch(source, target, patch)
                return

        # The track is already written at this point. An exception that leaves a slot would close
        # the program, because PyQt6 calls qFatal(), so errors are caught here.
        try:
            extra = self._copy_audio_track(source, target)
        except Exception as exc:
            extra = _tr('The track was written, but its audio track and cue sheet were not: {0}').format(exc)
        self.statusBar().clearMessage()
        if test_run is not None:
            cue = os.path.splitext(target)[0] + ".cue"
            if not os.path.isfile(cue):
                raise ValueError(extra)
            return cue
        untouched = (
            _tr(" All other sectors are identical to the original.")
            if voice_edits
            else _tr(
                "\n\nAll other sectors are identical to the original, so the music and voice are "
                "not affected."
            )
        )
        mismatch_note = (
            _tr(
                "\n\nNote: this disc also has voice edits staged, but against "
                "a different data track, so they were NOT included here - "
                "open that disc and Save BIN again to write them."
            )
            if voice_mismatch
            else ""
        )
        QMessageBox.information(
            self,
            _tr("Saved"),
            _tr("Wrote:\n")
            + target
            + "\n\n"
            + "\n".join(notes)
            + ("\n\n" + extra if extra else "")
            + untouched
            + mismatch_note,
        )
        # The edits stay staged, as in "Export patched BIN..." of the Dialogues tab, so that they
        # can be written to a second file. Voice edits have no "exported" state.
        for address, info in self.pending_txtd_edits.items():
            self._set_txtd_tree_item_state(address, "exported")
            # Every area that uses this address, not just one - see the matching loop in
            # export_iso().
            for chunk_index, file_index in info["locations"]:
                if info.get("kind") == "txt2":
                    self.txt2_viewer.mark_exported(chunk_index, file_index)
                else:
                    self.txtd_viewer.mark_exported(chunk_index, file_index)
        self.pending_txtd_edits.clear()
        self.pending_file_edits.clear()
        if mainexe_edits:
            self.mainexe_viewer.mark_exported()
        if sop_edits:
            self.bins_viewer.mark_exported()
        self.img_dirty = False
        self._refresh_edit_status()

    def _offer_frame_buffer_patch(self, replacements, dat, idx):
        """A Town heavier than the frame's primitive buffer freezes the
        game (game/levels/frame_budget.py). Offer primitive_buffer's patch for
        the MAIN.EXE going on the disc. False: the user backed out."""
        from game.levels import frame_budget, primitive_buffer

        exe_path = getattr(self.mainexe_viewer, "exe_path", None)
        if not primitive_buffer.supported() or not exe_path or not frame_budget.VIEWS.is_file():
            return True
        try:
            forecast = frame_budget.forecast_disc(dat, idx)
            exe = replacements.get("MAIN.EXE")
            if exe is None:
                with open(exe_path, "rb") as f:
                    exe = f.read()
            if forecast.safe or primitive_buffer.is_applied(exe):
                return True
            patched = primitive_buffer.apply(exe)
        except (ValueError, OSError, KeyError, IndexError):
            return True  # not a Town this can read: build as asked
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(_tr("Town is too large for the game's frame buffer"))
        box.setText(
            forecast.text()
            + _tr(
                "\n\nThe frame-buffer patch changes MAIN.EXE so that a large frame can use {0:,} "
                "bytes: it waits for the GPU before such a frame, so those views can run slower. "
                "Nothing else changes. Without it the game freezes when a frame is too large."
            ).format(frame_budget.PATCHED)
        )
        add = box.addButton(_tr("Add the patch (recommended)"), QMessageBox.ButtonRole.AcceptRole)
        skip = box.addButton(_tr("Build without it"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is add:
            replacements["MAIN.EXE"] = patched
            return True
        return box.clickedButton() is skip

    def _make_room_for_objects(self, replacements, source):
        """Added objects can draw more than a frame's buffer holds, which freezes the game. An area
        program longer than the disc's own has some: put primitive_buffer's patch into MAIN.EXE."""
        from disc.iso9660 import ISO9660Reader
        from game.levels import clone_environment, primitive_buffer

        if "MAIN.EXE" in replacements:
            replacements["MAIN.EXE"] = clone_environment.upgrade(replacements["MAIN.EXE"])
        areas = {name: data for name, data in replacements.items() if re.fullmatch(r"A0\w\.BIN", name)}
        if not areas or not primitive_buffer.supported():
            return
        with open(source, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as track:
            reader = ISO9660Reader(track)
            sizes = reader.find_files(reader.root_lba, reader.root_size, set(areas))
        if not any(name in sizes and len(data) > sizes[name][1] for name, data in areas.items()):
            return
        exe = replacements.get("MAIN.EXE")
        if exe is None:
            with open(self.mainexe_viewer.exe_path, "rb") as f:
                exe = f.read()
        try:
            replacements["MAIN.EXE"] = primitive_buffer.apply(exe)
        except primitive_buffer.PatchError:
            pass  # a MAIN.EXE changed by something else at the same places

    def _copy_audio_track(self, source, target):
        """Copy the disc's audio track and a cue sheet along; see
        formats.archive.bin_writer.copy_audio_track.
        """
        from formats.archive import bin_writer

        record = self.source_disc or {}
        cue = record.get("cue")
        if cue and os.path.isfile(cue) and source_disc.matches(cue, record):
            source = cue
        return bin_writer.copy_audio_track(source, target)

    def export_all_files(self):
        if not self.level_panel.apply_changes():
            return
        level_replacements = self._replaced_files()
        if level_replacements is None:
            return
        # all_edits(), not pending_edits(): every export starts from the original exe, so it has to
        # apply every change made since loading, including those already exported.
        mainexe_edits = self.mainexe_viewer.all_edits()
        sop_edits = self.bins_viewer.all_edits()
        snd_edited = self.snd_edits.needs_export()
        if (
            not self.pending_txtd_edits
            and not self.pending_file_edits
            and not mainexe_edits
            and not sop_edits
            and not self.img_dirty
            and not snd_edited
            and not level_replacements
        ):
            QMessageBox.information(
                self,
                _tr("Nothing to export"),
                _tr("No text, replaced file, MAIN.EXE, SOP.BIN, music or font " "page edits are pending."),
            )
            return

        if not getattr(self, 'dat_file', None):
            QMessageBox.critical(self, _tr("Error"), _tr("No TOMBA2 ISO is open."))
            return

        out_dir = QFileDialog.getExistingDirectory(
            self, _tr("Choose output folder for the modified DAT + IDX")
        )
        if not out_dir:
            return

        from formats.archive.repacker import repack_files

        edits = self._pack_pending_txtd_edits()
        if edits is None:
            return
        edits += self._pack_pending_file_edits()

        original_dir = os.path.dirname(self.dat_file)
        original_idx = os.path.join(original_dir, "TOMBA2.IDX")
        output_dat = os.path.join(out_dir, "TOMBA2.DAT")
        output_idx = os.path.join(out_dir, "TOMBA2.IDX")

        try:
            repack_files(self.dat_file, original_idx, edits, output_dat, output_idx)
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr('Failed to rebuild DAT/IDX: {0}').format(e))
            return

        output_paths = [output_dat, output_idx]
        for name, payload in level_replacements.items():
            folder = os.path.join(out_dir, "BIN") if name.upper().endswith(".BIN") else out_dir
            os.makedirs(folder, exist_ok=True)
            output = os.path.join(folder, name)
            with open(output, "wb") as f:
                f.write(payload)
            output_paths.append(output)
        img = self._edited_img()
        if img is not None:
            output_img = os.path.join(out_dir, "TOMBA2.IMG")
            with open(output_img, "wb") as f:
                f.write(img)
            output_paths.append(output_img)
        if mainexe_edits:
            output_exe = os.path.join(out_dir, "MAIN.EXE")
            try:
                mainbin_repack_pool(
                    self.mainexe_viewer.exe_path, self.mainexe_viewer.entries, mainexe_edits, output_exe
                )
            except MainBinEditError as e:
                QMessageBox.critical(
                    self, _tr("Export failed"), _tr('Failed to rebuild MAIN.EXE: {0}').format(e)
                )
                return
            output_paths.append(output_exe)

        if snd_edited:
            # The music and the sound effects are written as a whole file, as in Build ROM.
            output_snd = os.path.join(out_dir, "TOMBA2.SND")
            try:
                with open(output_snd, "wb") as f:
                    f.write(self.snd_edits.rebuild())
            except (OSError, snd_edit.SndEditError) as e:
                QMessageBox.critical(
                    self, _tr("Export failed"), _tr('Failed to rebuild TOMBA2.SND: {0}').format(e)
                )
                return
            output_paths.append(output_snd)

        if sop_edits:
            output_sop = os.path.join(out_dir, "SOP.BIN")
            try:
                sop_repack_pool(
                    self.bins_viewer.sop_viewer.sop_path,
                    self.bins_viewer.sop_viewer.entries,
                    sop_edits,
                    output_sop,
                )
            except SopEditError as e:
                QMessageBox.critical(
                    self, _tr("Export failed"), _tr('Failed to rebuild SOP.BIN: {0}').format(e)
                )
                return
            output_paths.append(output_sop)

        try:
            files = {}
            for path in output_paths:
                with open(path, "rb") as f:
                    files[os.path.basename(path)] = f.read()
            for name, payload in self._with_door_sounds(files, self.current_iso_path).items():
                if files.get(name) is not payload:
                    path = next(
                        (p for p in output_paths if os.path.basename(p) == name), os.path.join(out_dir, name)
                    )
                    with open(path, "wb") as f:
                        f.write(payload)
                    if path not in output_paths:
                        output_paths.append(path)
                        snd_edited = True
        except (OSError, ValueError) as e:
            QMessageBox.critical(
                self, _tr("Export failed"), _tr('Failed to rebuild TOMBA2.SND: {0}').format(e)
            )
            return

        extras = []
        if mainexe_edits:
            extras.append("MAIN.EXE")
        if sop_edits:
            extras.append("SOP.BIN")
        if snd_edited:
            extras.append("TOMBA2.SND")
        extras_suffix = "".join(f" + {name}" for name in extras)
        QMessageBox.information(
            self,
            _tr("Export complete"),
            _tr("Wrote:\n")
            + "\n".join(output_paths)
            + _tr(
                "\n\n({0} disc file(s){1} repacked.)\n\nBack up your original CD files, then replace "
                "them with these to test in the game."
            ).format(len(edits), extras_suffix)
            + ("" if img is not None else _tr(" TOMBA2.IMG is unchanged and does not have to be "
                                              "copied.")),
        )
        for address, info in self.pending_txtd_edits.items():
            self._set_txtd_tree_item_state(address, "exported")
            # Every area that uses this address, not just one - see the matching loop in
            # export_iso().
            for chunk_index, file_index in info["locations"]:
                if info.get("kind") == "txt2":
                    self.txt2_viewer.mark_exported(chunk_index, file_index)
                else:
                    self.txtd_viewer.mark_exported(chunk_index, file_index)
        self.pending_txtd_edits.clear()
        self.pending_file_edits.clear()
        if mainexe_edits:
            self.mainexe_viewer.mark_exported()
        if sop_edits:
            self.bins_viewer.mark_exported()
        self._refresh_edit_status()

    def open_iso_dialog(self, _checked=False, iso_only=False, path=None):
        """Extract TOMBA2.DAT/IDX/IMG from a disc image into a temp folder and fill the tree. See
        open_folder_dialog() for an extracted folder.

        `iso_only` is for File > Open ISO; the toolbar asks for a BIN first, because only that has
        the voice track. `path` opens that file without asking.
        """
        # A different disc has a different font page, so the Translation
        # tab has to read it again next time it is looked at.
        self._translation_loaded = False
        if iso_only:
            title = _tr("Select a Tomba! 2 ISO")
            filters = _tr("Disc image (*.iso *.img);;All files (*)")
        else:
            title = _tr("Open a Tomba! 2 disc image or cue sheet")
            filters = _tr(source_disc.FILTER)
        iso_path = path or QFileDialog.getOpenFileName(self, title, "", filters)[0]
        if not iso_path:
            return

        selected_path = iso_path
        try:
            # All code below (audio, movies, extraction and saving) needs the binary image and not
            # the cue sheet.
            iso_path = source_disc.data_track(selected_path)
            disc_record = source_disc.record(selected_path)
        except source_disc.SourceDiscError as exc:
            QMessageBox.critical(self, _tr("Couldn't open that disc"), str(exc))
            return

        if not self._confirm_discard_session("disc"):
            return

        # Starting a fresh ISO always throws away whatever was extracted
        # for the previous one.
        self._recovered_overlays = {}
        self.voice_panel.reset_disc()
        self.sfx_panel.reset_bank()
        self.snd_edits.set_source(None)
        if self.iso_handler:
            self.iso_handler.cleanup()
        self.iso_handler = ISOHandler()
        self.pending_txtd_edits.clear()
        self.pending_file_edits.clear()
        self.txtd_file_states.clear()
        self.project_info = {}
        self.txtd_viewer.clear_cache()
        self.txt2_viewer.clear_cache()
        self.mainexe_viewer.clear_cache()
        self.bins_viewer.clear_cache()
        self.current_iso_path = None
        self._project_snapshot_path = None
        self._project_file_path = None  # or Save would write this disc over that project
        self._refresh_edit_status()

        try:
            self.iso_handler.extract_iso(iso_path)
        except Exception as e:
            self.iso_handler.cleanup()
            self.iso_handler = None
            self.folder_info_label.setText(_tr("Select a Tomba! 2 ISO file to begin"))
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to read ISO:\n\n{0}').format(e))
            return

        extracted_dir = self.iso_handler.get_temp_dir()
        self.apply_build_table(extracted_dir)
        try:
            parse_idx_file(self, extracted_dir)
        except Exception as e:
            self.iso_handler.cleanup()
            self.iso_handler = None
            self.dat_file = None
            self.folder_info_label.setText(_tr("Select a Tomba! 2 ISO file to begin"))
            QMessageBox.critical(
                self, _tr("Error"), _tr('Failed to parse TOMBA2.IDX from this ISO:\n\n{0}').format(e)
            )
            return

        self.movie_panel.set_replaced({})
        self._load_mainexe(self.iso_handler.extracted_files.get("MAIN.EXE"))
        self._load_bins(self.iso_handler.bin_overlays, self.iso_handler.extracted_files.get("SOP.BIN"))

        self.current_iso_path = iso_path
        self.source_disc = disc_record
        self._disc_search_failed = False
        self._theme_settings.setValue(self.DISC_SETTING, selected_path)
        recent_files.remember(self._theme_settings, recent_files.ROMS, selected_path)
        self._load_snd(iso_path)
        self.folder_info_label.setText(_tr('Loaded disc: {0}').format(selected_path))
        # The Dialogues tab reads its audio from the same track, so it is opened here too. A
        # 2048-byte ISO has no voice data, and the panel shows a message about it.
        self._load_level_editor()
        self._load_img_browser()
        self._fill_media_tabs(
            iso_path,
            [
                self.voice_panel.set_image,
                self.music_panel.set_image,
                self.sfx_panel.set_image,
                self.movie_panel.set_source,
            ],
        )
        # If the Translation tab is already visible, load its data now.
        self._tab_changed()
        self.mark_work_saved()
        self.autosave.discard()

    def _fill_media_tabs(self, path, steps):
        """Read the disc's sound and movies one tab at a time, so that the window stays responsive."""

        def go_on():
            if steps and self.current_iso_path == path:
                steps.pop(0)(path)
                QTimer.singleShot(0, go_on)

        QTimer.singleShot(0, go_on)

    def open_folder_dialog(self, folder=None, confirmed=False):
        """Open a project folder or an extracted game-files folder.

        `folder` is the one to open, or None to ask. A .t2p is unpacked first and its folder is
        passed here (see open_project_file()). `confirmed`: the user has already been asked about
        unsaved edits.
        """
        # A different folder can have a different saved translation.
        self._translation_loaded = False
        if folder is None:
            folder = QFileDialog.getExistingDirectory(
                self, _tr("Select a project folder or a Tomba! 2 game-files folder")
            )
        if not folder:
            return

        project_root = None
        manifest = {}
        for possible_root in (folder, os.path.dirname(folder)):
            possible = os.path.join(possible_root, "tomba2project.json")
            if not os.path.isfile(possible):
                continue
            try:
                with open(possible, encoding="utf-8") as source:
                    candidate = json.load(source)
                if candidate.get("format") == "tomba2edit-translation-project":
                    project_root, manifest = possible_root, candidate
                    break
            except (OSError, ValueError, TypeError):
                continue

        required_files = ("TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG")

        def has_required_files(path):
            return all(os.path.exists(os.path.join(path, name)) for name in required_files)

        candidates = []
        if project_root:
            declared = manifest.get("cd_folder")
            if declared:
                candidates.append(os.path.join(project_root, declared))
            candidates.extend(
                (os.path.join(project_root, "Tomba 2 Game Files"), os.path.join(project_root, "CD"))
            )
        candidates.extend((folder, os.path.join(folder, "Tomba 2 Game Files"), os.path.join(folder, "CD")))
        cd_folder = next((path for path in candidates if has_required_files(path)), None)
        if cd_folder is None:
            QMessageBox.critical(
                self,
                _tr("Error"),
                _tr(
                    "Couldn't find TOMBA2.DAT, TOMBA2.IDX and TOMBA2.IMG. "
                    "Select the project folder itself, its 'Tomba 2 Game "
                    "Files' folder, or an extracted game folder."
                ),
            )
            return

        if not confirmed and not self._confirm_discard_session("folder"):
            return

        self.movie_panel.set_replaced({})
        # Extracted files cannot replace the disc image, so export_iso() needs an attached disc.
        self.voice_panel.reset_disc()
        self.sfx_panel.reset_bank()
        self.snd_edits.set_source(None)
        if self.iso_handler:
            self.iso_handler.cleanup()
        self.iso_handler = None
        self.current_iso_path = None
        self._recovered_overlays = {}
        # The disc the project came from. It is kept even if the file is missing, so that
        # require_source_disc() can look for it or name it. A plain game folder has none.
        self.source_disc = manifest.get("source_disc") or self._legacy_source_disc(manifest)
        self._disc_search_failed = False
        self._project_snapshot_path = project_root
        if folder != self._project_work:
            self._project_file_path = None
        if project_root:
            self._restore_project_audio(project_root, manifest)
        self.pending_txtd_edits.clear()
        self.pending_file_edits.clear()
        self.txtd_file_states.clear()
        self.project_info = {}
        self.txtd_viewer.clear_cache()
        self.txt2_viewer.clear_cache()
        self.mainexe_viewer.clear_cache()
        self.bins_viewer.clear_cache()
        self._refresh_edit_status()

        try:
            self.apply_build_table(cd_folder)
            parse_idx_file(self, cd_folder)
        except Exception as e:
            self.dat_file = None
            self.folder_info_label.setText(_tr("Select a Tomba! 2 ISO file to begin"))
            QMessageBox.critical(
                self, _tr("Error"), _tr('Failed to parse TOMBA2.IDX from this folder:\n\n{0}').format(e)
            )
            return

        # MAIN.EXE decoding consults the active character assignment too.
        # Load the project's table before parsing the executable; doing this
        # afterwards left its editor populated with {$89}-style fallbacks
        # until another manual refresh.
        self.load_translation_tab(cd_folder)

        # MAIN.EXE is usually next to the CD folder. If the user selects CD itself, ``folder`` and
        # ``cd_folder`` are the same, so its parent has to be checked too.
        mainexe_path = None
        declared_exe = (
            os.path.join(project_root, manifest.get("main_exe"))
            if project_root and manifest.get("main_exe")
            else None
        )
        exe_candidates = ([declared_exe] if declared_exe else []) + [
            os.path.join(candidate_dir, "MAIN.EXE")
            for candidate_dir in (folder, cd_folder, os.path.dirname(cd_folder))
        ]
        for candidate in exe_candidates:
            if candidate and os.path.exists(candidate):
                mainexe_path = candidate
                break
        self._load_mainexe(mainexe_path)

        self._recover_project_overlays(mainexe_path)

        # BIN/ is next to MAIN.EXE, so the same two locations are checked.
        bin_dir = None
        bin_roots = ([project_root] if project_root else []) + [folder, cd_folder, os.path.dirname(cd_folder)]
        for candidate_dir in bin_roots:
            candidate = os.path.join(candidate_dir, "BIN")
            if os.path.isdir(candidate):
                bin_dir = candidate
                break
        overlays = []
        sop_path = None
        if bin_dir:
            for name in os.listdir(bin_dir):
                full = os.path.join(bin_dir, name)
                if os.path.isfile(full):
                    overlays.append({"name": name.upper(), "size": os.path.getsize(full)})
                    if name.upper() == "SOP.BIN":
                        sop_path = full
        present = {row['name'] for row in overlays}
        for name, path in self._recovered_overlays.items():
            if name not in present:
                overlays.append({'name': name, 'size': os.path.getsize(path)})
                if name == 'SOP.BIN':
                    sop_path = path
        if self.snd_edits.from_project:
            track = self.current_iso_path or (self.source_disc or {}).get("path")
            self.sfx_panel.set_project_bank(
                mainexe_path, bin_dir, track if track and os.path.isfile(track) else None
            )
        self._load_bins(overlays, sop_path)
        window_state = manifest.get("window")
        if not isinstance(window_state, dict):
            window_state = {}
        self.level_panel.come_back_to(window_state.get("level"))
        self._load_level_editor()
        self._load_img_browser()
        # MOVIE is next to the CD folder or inside it, depending on how the disc was extracted.
        for candidate_dir in (folder, cd_folder):
            self.movie_panel.set_source(candidate_dir)
            if self.movie_panel.movies:
                break
        else:
            track = self.current_iso_path or (self.source_disc or {}).get("path")
            if track and os.path.isfile(track):
                self.movie_panel.set_source(track)

        # Load the saved character table and font page now, even if the Translation tab is not open,
        # and then refresh MAIN.EXE's preview, which uses them.
        self.load_translation_tab(cd_folder)
        self.mainexe_viewer.reload_preview_font(cd_folder, self.preview_glyph_top())
        if project_root:
            self._restore_project_extras(project_root, manifest)
            self._restore_translation_project_state(manifest.get("editor_state"))
            self.folder_info_label.setText(_tr('Loaded project: {0}').format(project_root))
            if folder != self._project_work:
                recent_files.remember(self._theme_settings, recent_files.PROJECTS, project_root)
        else:
            self.folder_info_label.setText(_tr('Loaded game files: {0}').format(cd_folder))
        selected = self.tree_view.selectionModel().selectedIndexes()
        if selected:
            self.on_tree_selection_changed()
        self._restore_window_state(window_state)
        self.mark_work_saved()
        self.autosave.discard()
        if project_root:
            from gui.level.placing import renew_guests

            renew_guests.renew(self.level_panel)

    def export_iso(self):
        """Rebuild the currently opened disc as a new .iso with the pending TXTD edits in
        TOMBA2.DAT/IDX. Every other file is copied from the original image, so the result is a
        complete disc image, unlike the two files from 'Export Files'.
        """
        if not self.level_panel.apply_changes():
            return
        level_replacements = self._replaced_files()
        if level_replacements is None:
            return
        if not self.current_iso_path or not self.iso_handler or not getattr(self, 'dat_file', None):
            QMessageBox.critical(self, _tr("Error"), _tr("No TOMBA2 ISO is open."))
            return

        edits = []
        if self.pending_txtd_edits:
            edits = self._pack_pending_txtd_edits()
            if edits is None:
                return
        edits += self._pack_pending_file_edits()
        # all_edits(), not pending_edits() - see export_all_files()'s
        # own comment on this for why.
        mainexe_edits = self.mainexe_viewer.all_edits()
        sop_edits = self.bins_viewer.all_edits()
        has_any_edits = (
            self.snd_edits.needs_export()
            or bool(edits)
            or bool(mainexe_edits)
            or bool(sop_edits)
            or self.img_dirty
            or bool(level_replacements)
        )

        default_name = os.path.splitext(os.path.basename(self.current_iso_path))[0]
        default_name += "_edited.iso" if has_any_edits else "_copy.iso"
        output_path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save rebuilt ISO"), default_name, "ISO Image (*.iso)"
        )
        if not output_path:
            return

        import shutil
        import tempfile
        from formats.archive.repacker import repack_files
        from disc.iso_builder import build_iso

        replacements = dict(level_replacements)
        tmp_repack_dir = None
        try:
            if self.snd_edits.needs_export():
                replacements["TOMBA2.SND"] = self.snd_edits.rebuild()
            if edits or mainexe_edits or sop_edits:
                tmp_repack_dir = tempfile.mkdtemp(prefix="tomba2edit_repack_")

            if edits:
                original_idx = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
                tmp_dat = os.path.join(tmp_repack_dir, "TOMBA2.DAT")
                tmp_idx = os.path.join(tmp_repack_dir, "TOMBA2.IDX")
                repack_files(self.dat_file, original_idx, edits, tmp_dat, tmp_idx)
                with open(tmp_dat, "rb") as f:
                    replacements["TOMBA2.DAT"] = f.read()
                with open(tmp_idx, "rb") as f:
                    replacements["TOMBA2.IDX"] = f.read()

            if mainexe_edits:
                tmp_exe = os.path.join(tmp_repack_dir, "MAIN.EXE")
                try:
                    mainbin_repack_pool(
                        self.mainexe_viewer.exe_path, self.mainexe_viewer.entries, mainexe_edits, tmp_exe
                    )
                except MainBinEditError as e:
                    QMessageBox.critical(
                        self, _tr("Export failed"), _tr('Failed to rebuild MAIN.EXE:\n\n{0}').format(e)
                    )
                    return
                with open(tmp_exe, "rb") as f:
                    replacements["MAIN.EXE"] = f.read()

            if sop_edits:
                tmp_sop = os.path.join(tmp_repack_dir, "SOP.BIN")
                try:
                    sop_repack_pool(
                        self.bins_viewer.sop_viewer.sop_path,
                        self.bins_viewer.sop_viewer.entries,
                        sop_edits,
                        tmp_sop,
                    )
                except SopEditError as e:
                    QMessageBox.critical(
                        self, _tr("Export failed"), _tr('Failed to rebuild SOP.BIN:\n\n{0}').format(e)
                    )
                    return
                with open(tmp_sop, "rb") as f:
                    replacements["SOP.BIN"] = f.read()

            img = self._edited_img()
            if img is not None:
                replacements["TOMBA2.IMG"] = img
            self._make_room_for_objects(replacements, self.current_iso_path)
            replacements = self._with_door_sounds(replacements, self.current_iso_path)
            build_iso(self.current_iso_path, replacements, output_path)
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr('Failed to rebuild ISO:\n\n{0}').format(e))
            return
        finally:
            if tmp_repack_dir:
                shutil.rmtree(tmp_repack_dir, ignore_errors=True)

        extras = []
        if mainexe_edits:
            extras.append("MAIN.EXE")
        if sop_edits:
            extras.append("SOP.BIN")
        extras_suffix = "".join(f" + {name}" for name in extras)
        summary = (
            _tr('({0} disc file(s){1} repacked into it.)').format(len(edits), extras_suffix)
            if has_any_edits
            else _tr("(No pending edits: this is an unmodified copy of the opened disc.)")
        )
        QMessageBox.information(
            self,
            _tr("ISO export complete"),
            _tr(
                "Wrote:\n{0}\n\n{1}\n\nNote: this is a single-track, data-only ISO. If you opened a "
                "multi-track BIN/CUE with CD audio, that audio isn't part of this file - keep "
                "using the BIN/CUE for in-game music, and use this ISO only to check the edits."
            ).format(output_path, summary),
        )
        if edits:
            for address, info in self.pending_txtd_edits.items():
                self._set_txtd_tree_item_state(address, "exported")
                # Every area's occurrence of this address needs marking,
                # not just one: whichever the viewer currently has open
                # updates its visible rows, and every other one lands in
                # its state cache for the next time it's opened (see
                # TXTDViewer.mark_exported).
                for chunk_index, file_index in info["locations"]:
                    if info.get("kind") == "txt2":
                        self.txt2_viewer.mark_exported(chunk_index, file_index)
                    else:
                        self.txtd_viewer.mark_exported(chunk_index, file_index)
            self.pending_txtd_edits.clear()
            self.pending_file_edits.clear()
        self.pending_file_edits.clear()
        if mainexe_edits:
            self.mainexe_viewer.mark_exported()
        if sop_edits:
            self.bins_viewer.mark_exported()
        self._refresh_edit_status()
