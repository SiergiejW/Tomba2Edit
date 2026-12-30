"""The translation side: dialogue, letters and the font page.

TXTD and TXT2 edits, their colour in the tree, importing and
exporting whole scripts, and the character table the text is drawn
with.
"""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
from formats.archive.idx_parser import row_label_data
from formats.text.font import fontpage
from gui.main_window.common import EDITED_TXTD_ITEM_COLOR, EXPORTED_TXTD_ITEM_COLOR
from gui.i18n import tr as _tr


class TextMixin:
    """Text editing and translation: dialogue, letters and the font page.

    Mixed into MainWindow and uses its attributes through self.
    """

    def on_txtd_content_changed(self, chunk_index, file_index, id_val, dat_start, offset, current_data):
        """An entry's text was edited in the TXTDViewer. current_data is the viewer's own dict, so
        only its file has to be remembered.

        The key is the DAT address, because several areas can point at the same file (see
        address_locations in idx_parser.parse_idx_file) and it must be saved only once.
        """
        address = dat_start + offset
        state = self.txtd_viewer.pending_state()
        if state == "edited":
            self.pending_txtd_edits[address] = {
                "kind": "txtd",
                "id": id_val,
                "dat_start": dat_start,
                "offset": offset,
                "data": current_data,
                "locations": self.address_locations.get(address, [(chunk_index, file_index)]),
            }
        else:
            self.pending_txtd_edits.pop(address, None)
        self._set_txtd_tree_item_state(address, state)
        self._refresh_edit_status()

    def on_txt2_content_changed(self, chunk_index, file_index, id_val, dat_start, offset, current_data):
        """Called by TXT2Viewer every time an entry's text is edited. As in
        on_txtd_content_changed(), the edit is stored in self.pending_txtd_edits (see its
        docstring). Its "kind" tells _pack_pending_txtd_edits() which packer to use. Tree colours
        and export counts are the same for both kinds.
        """
        address = dat_start + offset
        state = self.txt2_viewer.pending_state()
        if state == "edited":
            self.pending_txtd_edits[address] = {
                "kind": "txt2",
                "id": id_val,
                "dat_start": dat_start,
                "offset": offset,
                "data": current_data,
                "locations": self.address_locations.get(address, [(chunk_index, file_index)]),
            }
        else:
            self.pending_txtd_edits.pop(address, None)
        self._set_txtd_tree_item_state(address, state)
        self._refresh_edit_status()

    def on_mainexe_content_changed(self):
        """Called by MainExeViewer every time an entry's text is edited.
        Its own pending edits are tracked entirely inside the viewer
        (self.mainexe_viewer.pending_edits()/has_pending_edits())."""
        self._refresh_edit_status()

    def on_bins_content_changed(self):
        """Same as on_mainexe_content_changed, for SOP.BIN's own pending
        edits (self.bins_viewer.pending_edits()/has_pending_edits())."""
        self._refresh_edit_status()

    def _font_page_folder(self):
        """The CD folder of the disc that is open, or None with a note."""
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return None
        return os.path.dirname(self.dat_file)

    def open_font_editor(self):
        """Show the Translation tab, loading the page if needed. Counting which codes the disc's
        text uses takes a while and runs in the background.
        """
        cd_folder = self._font_page_folder()
        if cd_folder is None:
            return
        self.load_translation_tab(cd_folder)
        self.main_tabs.setCurrentWidget(self.translation_tab)

    def _text_files(self):
        """Every TXTD/TXT1/TXT2 file on the disc, once each.

        Keyed by DAT address: the same file is reached from every area
        that uses it, and translating it once is translating it in all
        of them (see idx_parser's address_locations)."""
        from formats.archive import idx_parser

        found = {}
        for (chunk_index, file_index), item in getattr(self, "txtd_item_lookup", {}).items():
            row = idx_parser.row_label_data(item)
            slot = item.data(Qt.ItemDataRole.UserRole)
            if not row or not slot:
                continue
            stem, filetype, address, _detail, _content = row
            if filetype not in ("TXTD", "TXT1", "TXT2") or address in found:
                continue
            id_val, dat_start, offset, size = slot
            found[address] = {
                "kind": filetype,
                "address": address,
                "id": id_val,
                "dat_start": dat_start,
                "offset": offset,
                "size": size,
                "chunk": chunk_index,
                "file": file_index,
                "label": f"{chunk_index:02X}/{stem}.{filetype}",
            }
        return [found[a] for a in sorted(found)]

    def _small_font_files(self):
        """The addresses of the TXT2 files. Only they are written in the cells of the small font; TXT1
        has the same layout with the letters of the dialogue."""
        return {entry["address"] for entry in self._text_files() if entry["kind"] == "TXT2"}

    def _records_for_file(self, entry, only=None):
        """One text file's records, off the viewer's own copy so that
        edits already made go out with the export."""
        from formats.text import translation_io

        if entry["kind"] == "TXTD":
            state = self.txtd_viewer.file_state(
                entry["chunk"], entry["file"], self.dat_file, entry["dat_start"], entry["offset"]
            )
            return translation_io.txtd_records(entry["address"], state["data"], entry["label"], only)
        state = self.txt2_viewer.file_state(
            entry["chunk"],
            entry["file"],
            self.dat_file,
            entry["dat_start"],
            entry["offset"],
            entry["size"],
            entry["id"],
        )
        return translation_io.txt2_records(entry["address"], state["data"], entry["label"], only)

    def _write_text_export(self, records, suggested):
        """Ask for a file name, write the file and show the number of entries."""
        from formats.text import translation_io

        if not records:
            QMessageBox.information(
                self,
                _tr("Nothing to export"),
                _tr("There is no text here to export. Open a text file in the " "DAT Assets tab first."),
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Export text for translating"), suggested, _tr(self.TEXT_FILTER)
        )
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            originals = self.original_records(_tr("export the original lines"))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, _tr("Export failed"), str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        translation_io.set_sources(records, originals or ())
        names, review = self.speaker_names(), set(self.project_info.get("review", ()))
        for record in records:
            if record["id"] in names:
                record["name"] = names[record["id"]]
            record["status"] = translation_io.REVIEW if record["id"] in review else ""
        try:
            translation_io.dump(records, path, build=getattr(self, "build", ""))
        except (OSError, translation_io.TranslationIOError) as exc:
            QMessageBox.critical(self, _tr("Export failed"), str(exc))
            return
        QMessageBox.information(
            self,
            _tr("Text exported"),
            _tr(
                "{0} entr{1} written to {2}.\n\nTranslate the text only and keep every {{$TAG}} "
                "unchanged."
            ).format(len(records), 'y' if len(records) == 1 else 'ies', os.path.basename(path))
            + (
                "\n\n" + _tr("The original disc was not opened, so the original lines are left empty.")
                if originals is None
                else ""
            ),
        )

    def _current_text_viewer(self):
        """(viewer, its file entry) for the text file on screen, or (None, None). Both text viewers
        remember their last file, so the one in front decides.
        """
        viewers = [self.txtd_viewer, self.txt2_viewer]
        on_screen = self.widgets_area.currentWidget()
        if on_screen in viewers:
            viewers.remove(on_screen)
            viewers.insert(0, on_screen)
        for viewer in viewers:
            address = viewer.file_address()
            if address is None:
                continue
            for entry in self._text_files():
                if entry["address"] == address:
                    return viewer, entry
        return None, None

    def export_text_entry(self):
        """The one entry that is selected."""
        viewer, entry = self._current_text_viewer()
        if entry is None:
            QMessageBox.information(
                self,
                _tr("No text file open"),
                _tr("Open a TXTD, TXT1 or TXT2 file in the DAT Assets tab first."),
            )
            return
        location = viewer.selected_location()
        if location is None:
            QMessageBox.information(
                self, _tr("No entry selected"), _tr("Select an entry in the list on the left "
                                                    "first.")
            )
            return
        records = self._records_for_file(entry, only={location})
        self._write_text_export(records, "entry.json")

    def export_text_file(self):
        """Every entry in the text file on screen."""
        _viewer, entry = self._current_text_viewer()
        if entry is None:
            QMessageBox.information(
                self,
                _tr("No text file open"),
                _tr("Open a TXTD, TXT1 or TXT2 file in the DAT Assets tab first."),
            )
            return
        records = self._records_for_file(entry)
        self._write_text_export(records, f"{entry['address']:08X}.json")

    def all_text_records(self):
        """(records, what could not be read) of the whole script: every text file in the DAT, and the
        texts of MAIN.EXE and SOP.BIN."""
        from formats.text import translation_io

        records, failed = [], []
        for entry in self._text_files():
            try:
                records += self._records_for_file(entry)
            except Exception as exc:
                failed.append(f"{entry['label']}: {exc}")
        exe = getattr(self.mainexe_viewer, "entries", None)
        if exe:
            records += translation_io.pool_records("mainexe", exe, "MAIN.EXE")
        sop = getattr(getattr(self.bins_viewer, "sop_viewer", None), "entries", None)
        if sop:
            records += translation_io.pool_records("sop", sop, "SOP.BIN")
        else:
            failed.append(
                _tr("SOP.BIN is not open. Select it in the BINs tab first to include its story text")
            )
        return records, failed

    def speaker_names(self):
        """{record id: who says it}. A name with a question mark is a guess from the scene."""
        from pathlib import Path

        from formats.text import translation_io
        from game.builds import game_build
        from game.characters import dialogues

        overlays = {}
        for area in dialogues.ACTORS:
            path = self.bin_file_path(game_build.area_image(area) + ".BIN")
            if path and os.path.isfile(path):
                overlays[area] = Path(path).read_bytes()
        try:
            exe = Path(self.level_panel.main_path).read_bytes()
            idx = str(Path(self.dat_file).with_name("TOMBA2.IDX"))
            pending = {k: e["data"] for k, e in self.pending_txtd_edits.items() if e["kind"] == "txtd"}
            lines, _errors = dialogues.collect(exe, overlays, str(self.dat_file), idx, pending)
        except (OSError, TypeError, ValueError):  # a demo, or no MAIN.EXE: only the numbers are known
            return {}
        names = {}
        for line in lines:
            if line.actor == dialogues.UNKNOWN:
                continue
            name = line.actor
            if line.evidence == dialogues.SHARED:
                name = " / ".join(dialogues.SISTERS)
            elif line.evidence in (dialogues.ESTIMATE, dialogues.DYNAMIC):
                name += "?"
            names[translation_io.make_id("txtd", line.address, line.master, line.entry)] = name
        return names

    def set_review(self, ids, on):
        """Mark texts as needing review, or not. Saved with the project."""
        marked = set(self.project_info.get("review", ()))
        self.project_info["review"] = sorted(marked | set(ids) if on else marked - set(ids))
        self._refresh_edit_status()

    def _import_review(self, records):
        """Take the review marks of an imported file. Plain text has none, so it changes nothing."""
        from formats.text import translation_io

        told = [r for r in records if "status" in r]
        self.set_review([r["id"] for r in told if r["status"] != translation_io.REVIEW], False)
        self.set_review([r["id"] for r in told if r["status"] == translation_io.REVIEW], True)

    def open_glossary(self, parent=None):
        """Translation > Glossary."""
        from gui.dialogs.glossary import Glossary

        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return
        dialog = Glossary(self, parent or self)
        if dialog.exec():
            self.project_info["glossary"] = dialog.terms()
            self._refresh_edit_status()

    def original_texts(self):
        """Every text of the original disc as a set, or None without the disc."""
        records = self.original_records(_tr("compare the texts with the original"))
        return None if records is None else {record["text"] for record in records}

    def original_records(self, reason):
        """The script of the original disc as translation_io records, with the ids they have in the open
        project; None without the disc."""
        import struct
        import tempfile

        from formats.audio.voices import voice
        from formats.executable.mainbin_editor import _mainbin_entries
        from formats.executable.sop_editor import sop_entries
        from formats.text import translation_io, txt2, txtd

        image = self.require_source_disc(reason)
        if not image:
            return None
        idx = voice.extract_file(image, "TOMBA2.IDX") or b""
        records = []
        with tempfile.TemporaryDirectory(prefix="tomba2bin_") as work:
            dat = os.path.join(work, "TOMBA2.DAT")
            with open(dat, "wb") as f:
                f.write(voice.extract_file(image, "TOMBA2.DAT") or b"")
            for entry in self._text_files():
                at = entry["chunk"] * 0x800
                if at + 0x800 > len(idx):
                    continue
                dat_start, end, count = struct.unpack_from("<3I", idx, at + 8)
                if entry["file"] >= count:
                    continue
                pointer = struct.unpack_from("<I", idx, at + 20 + 4 * entry["file"])[0]
                if pointer >> 24 != entry["id"]:
                    continue
                address = dat_start + (pointer & 0xFFFFFF)
                if entry["kind"] == "TXTD":
                    records += translation_io.txtd_records(
                        entry["address"], txtd.preview(dat, address, verbose=False)
                    )
                else:
                    rest = [end - dat_start]
                    rest += struct.unpack_from(f"<{count}I", idx, at + 20)
                    size = min((p & 0xFFFFFF) - (pointer & 0xFFFFFF) for p in rest if p & 0xFFFFFF > pointer & 0xFFFFFF)
                    records += translation_io.txt2_records(
                        entry["address"], txt2.preview(dat, address, size=size, id_val=entry["id"])
                    )
            for kind, name, parser in (
                ("mainexe", "MAIN.EXE", _mainbin_entries),
                ("sop", "SOP.BIN", sop_entries),
            ):
                path = os.path.join(work, name)
                with open(path, "wb") as f:
                    f.write(voice.extract_file(image, name) or b"")
                try:
                    records += translation_io.pool_records(kind, parser(path))
                except ValueError:
                    pass  # a build whose layout is not known: its texts are not listed either
        return records

    def show_text_entry(self, identifier):
        """Open the entry with a translation_io id in its own tab."""
        from formats.text import translation_io

        kind, address, *rest = translation_io.parse_id(identifier)
        if kind == "mainexe":
            self.main_tabs.setCurrentWidget(self.mainexe_viewer)
            viewer, key = self.mainexe_viewer, address
        elif kind == "sop":
            self.main_tabs.setCurrentWidget(self.bins_viewer)
            row = self.bins_viewer._sop_item
            if row is not None:
                self.bins_viewer.tree.setCurrentIndex(row.index())
            viewer, key = self.bins_viewer.sop_viewer, address
        else:
            if not self.reveal_address(address):
                return
            viewer = self.txtd_viewer if kind == "txtd" else self.txt2_viewer
            key = tuple(rest) if kind == "txtd" else rest[0]
        item = viewer._entry_items.get(key)
        if item is not None:
            viewer.tree.setCurrentIndex(item.index())
            viewer.tree.scrollTo(item.index())

    def open_quests(self):
        """Mods > Quests."""
        from gui.dialogs import quests

        return quests.edit(self)

    def open_script_search(self):
        """Translation > Find and Replace."""
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return
        from gui.dialogs.script_search import ScriptSearch

        if self._script_search is None:
            self._script_search = ScriptSearch(self)
        self._script_search.originals = None  # another disc may have been opened since
        self._script_search.show()
        self._script_search.raise_()
        self._script_search.activateWindow()

    def export_text_all(self):
        """The disc's whole script - every text file in the DAT, plus
        MAIN.EXE's and SOP.BIN's pools where they are readable."""
        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            records, failed = self.all_text_records()
        finally:
            QApplication.restoreOverrideCursor()
        if failed:
            QMessageBox.warning(
                self,
                _tr("Some files could not be read"),
                _tr("Not included in the export:\n\n") + "\n".join(failed[:12]),
            )
        self._write_text_export(records, "tomba2-script.json")

    def import_text(self):
        """Read a translated file back and put it on the disc's text.

        Every entry becomes an unsaved edit, just like typing it. Letters this build has never drawn
        first need a code.
        """
        from formats.text import translation_io

        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return
        path, _ = QFileDialog.getOpenFileName(self, _tr("Import translated text"), "", _tr(self.TEXT_FILTER))
        if not path:
            return
        try:
            meta, records = translation_io.load(path)
        except translation_io.TranslationIOError as exc:
            QMessageBox.critical(self, _tr("Import failed"), str(exc))
            return
        if not self._confirm_import_build(meta, path):
            return
        grouped, bad_ids = translation_io.group_by_kind(records)
        if not grouped:
            QMessageBox.warning(
                self,
                _tr("Nothing to import"),
                _tr("{0} contains {1} entr{2}, but none of the names match the format of this "
                    "tool.").format(
                    os.path.basename(path), len(records), 'y' if len(records) == 1 else 'ies'
                ),
            )
            return
        if not self._offer_new_characters(grouped):
            return
        report = self._apply_imported(grouped)
        report["bad_ids"] = bad_ids
        self._import_review(records)
        self._report_import(os.path.basename(path), report)

    def export_letters(self):
        """Save the cell of each new letter to a file.

        Same format as translation.save(), but with a file name chosen by the user, so that an
        alphabet can be used with another disc or stored with the script.
        """
        import json

        from formats.text import translation

        table = translation.active()
        if not table.chars:
            QMessageBox.information(
                self,
                _tr("Nothing assigned"),
                _tr("No cell has a letter yet. Assign some in the Translation tab first."),
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Export letter assignments"), "letters.json", _tr("JSON (*.json);;All files (*)")
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(table.to_json(), f, ensure_ascii=False, indent=2)
        except OSError as exc:
            QMessageBox.critical(self, _tr("Export failed"), str(exc))
            return
        QMessageBox.information(
            self,
            _tr("Assignments exported"),
            _tr('{0} letter(s) written to {1}.').format(len(table.chars), os.path.basename(path)),
        )

    def import_letters(self):
        """Import saved letter-to-cell assignments.

        They can be merged with this disc's assignments or replace them.
        """
        import json

        from formats.text import translation

        if not self.dat_file:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open an ISO or a CD folder first."))
            return
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Import letter assignments"), "", _tr("JSON (*.json);;All files (*)")
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                incoming = translation.Table.from_json(json.load(f))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.critical(
                self,
                _tr("Import failed"),
                _tr('{0} is not a letter assignment file: {1}').format(os.path.basename(path), exc),
            )
            return
        if not incoming.chars:
            QMessageBox.warning(
                self, _tr("Nothing to import"), _tr('{0} assigns no cells.').format(os.path.basename(path))
            )
            return
        table = translation.active()
        mode = QMessageBox.StandardButton.Yes
        if table.chars:
            mode = QMessageBox.question(
                self,
                _tr("Merge or replace?"),
                _tr(
                    "{0} assigns {1} cell(s). This disc already has {2}.\n\nYes - merge; the file "
                    "has priority where they differ\nNo - replace all assignments of this disc\n"
                ).format(os.path.basename(path), len(incoming.chars), len(table.chars)),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if mode == QMessageBox.StandardButton.Cancel:
                return
        merged = translation.Table(
            incoming.name or table.name,
            dict(table.chars) if mode == QMessageBox.StandardButton.Yes else {},
            incoming.glyph_top if incoming.glyph_top is not None else table.glyph_top,
        )
        clashes = []
        for code, char in incoming.chars.items():
            if code in translation.CONTROL_CODES:
                clashes.append(_tr('{0:#04x} is a control - {1!r} skipped').format(code, char))
                continue
            merged.chars[code] = char
        cd_folder = os.path.dirname(self.dat_file)
        translation.apply(merged)
        try:
            translation.save(cd_folder, merged)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Could not save the table"), str(exc))
            return
        if getattr(self, "_translation_loaded", False):
            self.font_page_view.set_source(cd_folder)
        note = _tr(
            "{0} cell(s) now have letters.\n\nAn assignment does not include the glyph. Draw the "
            "blank cells in the Translation tab."
        ).format(len(merged.chars))
        if clashes:
            note += _tr("\n\nSkipped:\n    ") + "\n    ".join(clashes)
        QMessageBox.information(self, _tr("Assignments imported"), note)

    def _confirm_import_build(self, meta, path):
        """Stop an export from one disc being poured into another."""
        theirs = (meta or {}).get("build")
        mine = getattr(self, "build", "")
        if not theirs or not mine or theirs == mine:
            return True
        answer = QMessageBox.question(
            self,
            _tr("Different build"),
            _tr(
                "{0} was exported from a {1} disc and this one is {2}.\n\nTheir text files have a "
                "different layout, so most entries will not match.\n\nImport it anyway?"
            ).format(os.path.basename(path), theirs, mine),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _import_alphabet_check(self, grouped):
        """(letters the game's table has no code for, letters the MAIN.EXE/SOP pools cannot hold at
        all).

        The DAT's text uses the font page, so a new letter can be drawn there. MAIN.EXE and SOP.BIN
        are Latin-1 text drawn with the console's font, which cannot be extended.
        """
        from formats.text import txtd_packer
        from formats.executable.mainbin_parser import encode_bytes, MainBinParseError

        game, pool = [], []
        small = self._small_font_files()
        for kind, texts in grouped.items():
            for key, text in texts.items():
                if kind in ("txtd", "txt2"):
                    for char in txtd_packer.unencodable(text, cells=key[0] in small):
                        if char not in game:
                            game.append(char)
                else:
                    for char in text:
                        if char in pool or char in "\n":
                            continue
                        try:
                            encode_bytes(char)
                        except MainBinParseError:
                            pool.append(char)
        return game, pool

    def _offer_new_characters(self, grouped):
        """Ask about letters that the build does not have. False to stop.

        Text cannot be packed with a letter that has no code, so a code is assigned here. The cell
        stays blank until a glyph is drawn in the Translation tab.
        """
        from formats.text import dicts
        from formats.text import translation

        game, pool = self._import_alphabet_check(grouped)
        if pool:
            QMessageBox.warning(
                self,
                _tr("Some letters cannot go in MAIN.EXE or SOP.BIN"),
                _tr(
                    "These letters are drawn by the console with a font that is not on the disc, "
                    "so no cell can be assigned to them:\n\n    {0}\n\nThe entries will be imported, "
                    "but they cannot be packed until these letters are removed. Other entries "
                    "are not affected."
                ).format(' '.join(pool)),
            )
        if not game:
            return True
        listed = " ".join(game)
        if dicts.japanese_disc():
            QMessageBox.warning(
                self,
                _tr("New letters on the Japanese disc"),
                _tr(
                    "These letters are not in this disc's alphabet:\n\n    {0}\n\nThe Japanese build "
                    "uses the console's font for its text, so cells cannot be assigned here. The "
                    "entries will be imported, but they cannot be packed."
                ).format(listed),
            )
            return True
        cd_folder = os.path.dirname(self.dat_file)
        answer = QMessageBox.question(
            self,
            _tr("New letters"),
            _tr(
                "This translation uses {0} letter{1} without a code on this disc:\n\n    {2}\n\n"
                "Assign a free cell of the font page to each one now?\n\nThe text can then be "
                "packed, but the cells stay blank until you draw the glyphs in the Translation "
                "tab."
            ).format(len(game), '' if len(game) == 1 else 's', listed),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.No:
            return True
        try:
            page = fontpage.read_page(cd_folder)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Could not read the font page"), str(exc))
            return False
        picked, unplaced = translation.suggest_codes(page, game, top=self.preview_glyph_top())
        table = translation.active()
        try:
            for char, code in picked.items():
                table.claim(code, char)
            translation.apply(table)
            translation.save(cd_folder, table)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Could not claim the cells"), str(exc))
            return False
        if getattr(self, "_translation_loaded", False):
            self.font_page_view.set_source(cd_folder)
        taken = ", ".join(f"{char} = {code:#04x}" for char, code in sorted(picked.items()))
        message = _tr(
            "Assigned {0} cell(s):\n\n    {1}\n\nDraw them in the Translation tab. Until then the "
            "text can be saved, but these letters are blank."
        ).format(len(picked), taken)
        if unplaced:
            message += (
                _tr("\n\nNo room for: ")
                + " ".join(unplaced)
                + _tr(
                    "\nAll other cells on the page are in use. Free some in the Translation tab "
                    "first."
                )
            )
        QMessageBox.information(self, _tr("Cells claimed"), message)
        return True

    def _apply_imported(self, grouped):
        """Put the imported text on the disc's own copies, as pending
        edits. Returns what happened, for _report_import."""
        from formats.text import translation_io

        report = {"files": 0, "entries": 0, "missed": [], "pinned": 0}
        on_disc = {e["address"] for e in self._text_files()}
        for kind in ("txtd", "txt2"):
            for key in grouped.get(kind, {}):
                if key[0] not in on_disc:
                    report["missed"].append(translation_io.make_id(kind, *key))
        for entry in self._text_files():
            kind = "txtd" if entry["kind"] == "TXTD" else "txt2"
            texts = {k: v for k, v in grouped.get(kind, {}).items() if k[0] == entry["address"]}
            if not texts:
                continue
            try:
                if kind == "txtd":
                    data, changed, edited, missed = self.txtd_viewer.apply_import(
                        entry["chunk"],
                        entry["file"],
                        self.dat_file,
                        entry["dat_start"],
                        entry["offset"],
                        entry["address"],
                        texts,
                    )
                else:
                    data, changed, edited, missed = self.txt2_viewer.apply_import(
                        entry["chunk"],
                        entry["file"],
                        self.dat_file,
                        entry["dat_start"],
                        entry["offset"],
                        entry["size"],
                        entry["id"],
                        entry["address"],
                        texts,
                    )
            except Exception as exc:
                report["missed"].append(f"{entry['label']}: {exc}")
                continue
            report["missed"] += missed
            if not changed:
                continue
            report["files"] += 1
            report["entries"] += len(changed)
            self._register_imported_edit(kind, entry, data, edited)
        for kind, viewer, name in (
            ("mainexe", self.mainexe_viewer, "MAIN.EXE"),
            ("sop", getattr(self.bins_viewer, "sop_viewer", None), "SOP.BIN"),
        ):
            texts = grouped.get(kind)
            if not texts or viewer is None or not getattr(viewer, "entries", None):
                continue
            applied, pinned, missed = viewer.apply_import(texts)
            report["files"] += 1 if applied else 0
            report["entries"] += len(applied)
            report["pinned"] += len(pinned)
            report["missed"] += [f"{name} {m}" for m in missed]
        self._refresh_edit_status()
        return report

    def _register_imported_edit(self, kind, entry, data, edited):
        """Mark one imported file as pending, as if it was typed.

        on_txtd_content_changed is not used, because it reads the state of the visible file, and an
        import also changes files that are not open.
        """
        address = entry["address"]
        if edited:
            self.pending_txtd_edits[address] = {
                "kind": kind,
                "id": entry["id"],
                "dat_start": entry["dat_start"],
                "offset": entry["offset"],
                "data": data,
                "locations": self.address_locations.get(address, [(entry["chunk"], entry["file"])]),
            }
        else:
            self.pending_txtd_edits.pop(address, None)
        self._set_txtd_tree_item_state(address, "edited" if edited else None)

    def _report_import(self, name, report):
        lines = [
            _tr('{0} entr{1} changed across {2} file{3}.').format(
                report['entries'],
                'y' if report['entries'] == 1 else 'ies',
                report['files'],
                '' if report['files'] == 1 else 's',
            )
        ]
        if report["pinned"]:
            lines.append(
                _tr("{0} rejected: pinned entries have no reference that the repacker can update.").format(
                    report['pinned']
                )
            )
        if report["bad_ids"]:
            lines.append(
                _tr("{0} id(s) were not in this tool's format and were skipped.").format(
                    len(report['bad_ids'])
                )
            )
        if report["missed"]:
            shown = "\n    ".join(report["missed"][:10])
            more = (
                ""
                if len(report["missed"]) <= 10
                else _tr('\n    ...and {0} more').format(len(report['missed']) - 10)
            )
            lines.append(
                _tr("{0} did not match anything on this disc:\n    {1}{2}").format(len(report['missed']), shown, more)
            )
        lines.append(_tr("Nothing was written to the disc yet. Use Save to write it."))
        QMessageBox.information(self, _tr('Imported {0}').format(name), "\n\n".join(lines))

    def preview_glyph_top(self):
        """Which row of the font page this disc's dialogue grid starts at: 40 on the US disc, 64 on
        the European ones. The previews copy their letters from there.
        """
        from formats.text import dicts

        return dicts.glyph_top(getattr(self, "build", dicts.DEFAULT_BUILD))

    def _edited_img(self):
        """The working TOMBA2.IMG if anything has written to it, else
        None. See img_dirty."""
        if not self.img_dirty or not getattr(self, "dat_file", None):
            return None
        path = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IMG")
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            return f.read()

    def apply_build_table(self, cd_folder):
        """Work out which disc this is and use its character table (see formats/text/dicts.detect).
        Done on opening, because the text viewers need it at once.
        """
        from formats.text import dicts
        from formats.text import translation

        # A project keeps its character assignments beside the extracted
        # CD files. Apply them before TXTD and MAIN.EXE are parsed, as
        # those parsers cache decoded strings for their editors.
        try:
            self.build, why = translation.open_disc(cd_folder)
        except Exception as e:
            print(f"Could not read the font page to identify the build: {e}")
            self.build = dicts.DEFAULT_BUILD
            return
        print(f"Build: {self.build} - {why}")

    def _font_page_saved(self):
        """Reload previews and VRAM views after a font-page save, and mark the IMG for the next
        export (see img_dirty). The font page is chunk 0, AREA_00's VRAM, so those views show an
        old copy.
        """
        self.img_dirty = True
        self._refresh_edit_status()
        self._area_vram_cache = {}
        cd_folder = self._font_page_folder()
        if cd_folder:
            self.mainexe_viewer.reload_preview_font(cd_folder, self.preview_glyph_top())
        selected = self.tree_view.selectionModel().selectedIndexes()
        if selected:
            # Select the row again, which loads its content.
            self.on_tree_selection_changed()

    def load_translation_tab(self, cd_folder=None):
        """Point both halves of the Translation tab at the open disc."""
        if cd_folder is None:
            cd_folder = self._font_page_folder()
        if cd_folder is None:
            return
        self.font_page_view.set_source(cd_folder)
        self._translation_loaded = True

    def export_font_page(self):
        """Write the font/menu page as an indexed PNG.

        The file uses one of the page's own CLUTs, so it looks like the dialogue in the game. The
        pixels are the 4-bit indices.
        """
        cd_folder = self._font_page_folder()
        if cd_folder is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, _tr("Export font page"), "fontpage.png", "PNG (*.png)")
        if not path:
            return
        try:
            cluts = fontpage.read_cluts(cd_folder)
            # The greyscale ramp the dialogue font uses, where there is one.
            clut = next((pal for _row, _slot, pal in cluts if pal[2][:3] == (255, 255, 255)), None)
            fontpage.export_png(cd_folder, path, clut)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Export failed"), str(exc))
            return
        self.statusBar().showMessage(_tr('Font page written to {0}').format(path), 8000)

    def import_font_page(self):
        """Read an edited page back into TOMBA2.IMG. If it no longer fits its place, nothing is
        written.
        """
        cd_folder = self._font_page_folder()
        if cd_folder is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, _tr("Import font page"), "", "PNG (*.png)")
        if not path:
            return
        try:
            # The same palette as in export_font_page, so that a file whose palette was reordered by
            # an image editor is still read correctly.
            cluts = fontpage.read_cluts(cd_folder)
            clut = next((pal for _row, _slot, pal in cluts if pal[2][:3] == (255, 255, 255)), None)
            count = fontpage.import_png(cd_folder, path, clut=clut)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import failed"), str(exc))
            return
        QMessageBox.information(
            self,
            _tr("Font page imported"),
            _tr('Rewrote {0} shard(s) in TOMBA2.IMG.\n\nReopen the disc to see it in the VRAM view.').format(
                count
            ),
        )
        self.statusBar().showMessage(_tr('Font page imported from {0}').format(path), 8000)

    def _set_twin_edits(self, on):
        """Turn following of identical copies on or off, and update the colours.

        A copy of an edited entry is also coloured as edited, so the rows have to be recoloured when
        this changes.
        """
        self.twin_edits = on
        for pending in list(self.pending_txtd_edits):
            self._set_txtd_tree_item_state(pending, "edited")
        if not on:
            for pending in list(self.pending_txtd_edits):
                for twin in self.txtd_twins.get(pending, ()):
                    if twin in self.pending_txtd_edits:
                        continue
                    # Restore the correct colour: green if an earlier export wrote it, otherwise the
                    # default.
                    self._colour_address(twin, "exported" if twin in self.exported_addresses else None)
        self._refresh_edit_status()

    def _twins_of(self, address):
        """Byte-identical copies of this file, if following them is on."""
        if not self.twin_edits:
            return []
        return [twin for twin in self.txtd_twins.get(address, ()) if twin not in self.pending_txtd_edits]

    def _set_txtd_tree_item_state(self, address, state):
        """Colour every row that points at this DAT address: "edited" (orange), "exported" (green,
        saved) or None for normal.

        Several areas can have a row for the same file (see address_locations in
        idx_parser.parse_idx_file), and all of them change, with the NN_DATA and AREA_NN folders
        above them.
        """
        # The twins are shown in the same state, because they are about
        # to be written with the same bytes - see _twins_of.
        for also in [address] + self._twins_of(address):
            self._colour_address(also, state)

    def _colour_address(self, address, state):
        """Colour one address's rows - see _set_txtd_tree_item_state."""
        if state == "exported":
            self.exported_addresses.add(address)
        # Every row with this address, of any type. The dict is keyed by id() because a TRAIL row
        # and an SDAT row can have the same (chunk_index, file_index).
        rows = {id(item): item for item in getattr(self, "address_rows", {}).get(address, ())}
        for location in self.address_locations.get(address, []):
            file_item = self.txtd_item_lookup.get(location)
            if file_item is not None:
                rows.setdefault(id(file_item), file_item)

        for file_item in rows.values():
            if state:
                self.txtd_file_states[id(file_item)] = state
            else:
                self.txtd_file_states.pop(id(file_item), None)

            self._apply_tree_item_state_color(file_item, state)

            sdat_item = file_item.parent()
            if sdat_item is not None:
                self._refresh_folder_state_color(sdat_item)
                area_item = sdat_item.parent()
                if area_item is not None:
                    self._refresh_folder_state_color(area_item)

        # The Data View has one row per address and no folders, so only that row is coloured.
        dat_item = getattr(self, "dat_view_lookup", {}).get(address)
        if dat_item is not None:
            self._apply_tree_item_state_color(dat_item, state)

    @staticmethod
    def _row_name_parts(item):
        """(name without the unsaved mark, its own ".EXT" if it has one). The mark goes before the
        extension, because on_tree_selection_changed picks the viewer by the extension.
        """
        text = item.text()
        ext = ""
        row = row_label_data(item)
        if row:
            suffix = f".{row[1]}"
            if text.endswith(suffix):
                text, ext = text[: -len(suffix)], suffix
        # The mark is just before the extension, so the extension has to be removed first. Otherwise
        # the marks would add up to "**", "***", ...
        if text.endswith("*"):
            text = text[:-1]
        return text, ext

    @staticmethod
    def _apply_tree_item_state_color(item, state):
        """Colour a row or folder, and put a "*" on it while it is "edited". Saved and plain rows
        have no mark, the same as elsewhere in the program.
        """
        base, ext = TextMixin._row_name_parts(item)
        if state == "edited":
            item.setForeground(QBrush(QColor(EDITED_TXTD_ITEM_COLOR)))
            item.setText(f"{base}*{ext}")
        elif state == "exported":
            item.setForeground(QBrush(QColor(EXPORTED_TXTD_ITEM_COLOR)))
            item.setText(f"{base}{ext}")
        else:
            item.setData(None, Qt.ItemDataRole.ForegroundRole)
            item.setText(f"{base}{ext}")

    def _refresh_folder_state_color(self, folder_item):
        """Recomputes an NN_DATA or AREA_NN folder's color by aggregating
        the edit/export state of every file anywhere underneath it -
        TXTD, SMST, trail, any of them: orange if any still has pending
        edits, else green if any has been edited-and-exported, else back
        to the tree's normal color."""
        self._apply_tree_item_state_color(folder_item, self._aggregate_txtd_state(folder_item))

    def _aggregate_txtd_state(self, item):
        """ "edited" if any file at or below `item` has unsaved edits, else "exported" if any was
        saved, else None. Rows are looked up in txtd_file_states by identity (see
        _colour_address).
        """
        saw_exported = False
        for row in range(item.rowCount()):
            child = item.child(row)
            if child is None:
                continue

            state = self.txtd_file_states.get(id(child))
            if state is None and child.hasChildren():
                state = self._aggregate_txtd_state(child)

            if state == "edited":
                return "edited"
            if state == "exported":
                saw_exported = True

        return "exported" if saw_exported else None

    def _pack_pending_txtd_edits(self):
        """Turn self.pending_txtd_edits into the `edits` list for repack_files(), or return None
        after showing an error if an entry cannot be encoded. The "kind" of each edit decides
        which packer is used. Every export goes through here.
        """
        from formats.text import txtd_packer
        from formats.text import txt2_packer

        edits = []
        try:
            for address, info in self.pending_txtd_edits.items():
                if info.get("kind") == "txt2":
                    if info.get("id") == 3:
                        packed_bytes = txt2_packer.pack_txt2_simple(info["data"])
                    else:
                        packed_bytes = txt2_packer.pack_txt2(info["data"])
                else:
                    packed_bytes = txtd_packer.pack_txtd(info["data"])
                # One edit per DAT address, however many areas' rows
                # reach it (see on_txtd_content_changed) - any one of
                # them resolves the same absolute region, so the first
                # is as good as any to hand the repacker.
                chunk_index, file_index = info["locations"][0]
                edits.append({"area": chunk_index, "file_idx": file_index, "data": packed_bytes})
                # The same bytes are written to every identical copy, so that a purified area gets
                # the translation too.
                for twin in self._twins_of(address):
                    where = self.address_locations.get(twin)
                    if not where:
                        continue
                    twin_chunk, twin_file = where[0]
                    edits.append({"area": twin_chunk, "file_idx": twin_file, "data": packed_bytes})
        except txtd_packer.TxtdPackError as e:
            self._show_save_error(
                _tr("Text encoding error"),
                _tr(
                    "Couldn't encode an entry's text:\n\n{0}\n\nFix that entry and try exporting again."
                ).format(e),
            )
            return None
        return edits
