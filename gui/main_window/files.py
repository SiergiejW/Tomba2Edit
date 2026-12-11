"""Replacing, exporting and staging the bytes of one DAT entry.

Every edit anywhere in the tool arrives here in the end: staged
against its entry, checked against what else points at those
bytes, and held until a repack writes them.
"""
import os
import struct

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog, QMessageBox
from gui.widgets.entry_picker import EntryPicker
from gui.i18n import tr as _tr


class FileEditsMixin:
    """Replacing, exporting and staging the bytes of one DAT entry.

    Mixed into MainWindow; every method here reaches the rest of
    the window through self.
    """

    # --- replacing a whole file's bytes ---------------------------------

    def _geometry_cell_size(self, item):
        """US retail's culler uses 0x400 for AREA_07, 0x280 elsewhere.

        This comes from the renderer, independent of a replacement mesh's
        shape. Inferring spacing from a nearly flat new model is unreliable.
        Other builds retain the exchange module's measured-layout check.
        """
        from game import game_build
        entry = self._entry_of(item)
        if entry and entry['kind'] == 'sdat' and game_build.current().name == 'us-retail':
            return 1024 if entry['area'] == 7 else 640
        return None

    def _geometry_growth_budget(self, item):
        """Bound US Town of Fishermen's pool below the 0x801FD000 scratch area.

        The retail loader reads SDAT at 0x8018A000. The existing repacker adds
        sector padding after EACH edit, so sum rounded deltas, not raw bytes.
        Unknown layouts and trail allocations default to no growth.
        """
        from game import game_build
        entry = self._entry_of(item)
        if not entry or entry['kind'] != 'sdat' or entry['area'] != 4 or game_build.current().name != 'us-retail':
            return 0
        idx = os.path.join(os.path.dirname(self.dat_file), 'TOMBA2.IDX')
        with open(idx, 'rb') as stream:
            stream.seek(4 * 0x800 + 8)
            start, end = struct.unpack('<II', stream.read(8))
        available = 0x73000 - (end - start)
        current_size = entry['size']
        for edit in self.pending_file_edits.values():
            if edit.get('area') == 4:
                if edit['key'] == entry['key']:
                    current_size = len(edit['data'])
                    continue
                delta = len(edit['data']) - edit['size']
                available -= (delta + 0x7ff) // 0x800 * 0x800
        return max(0, entry['size'] + available // 0x800 * 0x800 - current_size)

    def _entry_of(self, item):
        """What a tree row's file is, as a dict the replace/swap code
        can act on, or None for a row that is not one.

        Two kinds, because the disc has two. A file in an AREA's data
        folder is a slot in that chunk's pointer table, and is named by
        (area, file index). A file in its TRAIL folder is named by the
        DAT address it starts at - the trail sits past every chunk and
        is shared between areas, which is where Tomba's own models live.
        Both go to formats/archive/repacker.py, which has a path for each."""
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not data:
            return None
        if data[0] == "trail":
            _tag, address, size, _dat_start = data
            return {"kind": "trail", "trail": address,
                    "address": address, "size": size, "key": ("trail", address)}
        where = item.data(Qt.ItemDataRole.UserRole + 2)
        if not where or not isinstance(data[0], int):
            return None
        _id, dat_start, offset, size = data
        chunk_index, file_index = where
        return {"kind": "sdat", "area": chunk_index, "file_idx": file_index,
                "address": dat_start + offset, "size": size,
                "key": (chunk_index, file_index)}

    def _entry_bytes(self, item):
        """What a tree row's file currently holds - the staged
        replacement if it has one, otherwise what is on the disc."""
        entry = self._entry_of(item)
        if entry is None or not self.dat_file:
            return None
        staged = self.pending_file_edits.get(entry["key"])
        if staged is not None:
            return staged["data"]
        with open(self.dat_file, "rb") as f:
            f.seek(entry["address"])
            return f.read(entry["size"])

    def _stage_file_edit(self, item, data, label):
        """Stage a whole-file replacement, or clear it when the bytes
        are what the disc already has."""
        entry = self._entry_of(item)
        if entry is None:
            return
        self._stage_entry_edit(entry, data, label)

    def _town_mask(self, item):
        """(entry, bytes) of the disc's own DRWB beside a US Town MDAT,
        or None - the one mask whose bits are decoded."""
        from formats.archive.format_detect import best
        from formats.archive.repacker import parse_idx
        from formats.drawmaps.drwb_parser import DISC_SIZE
        from game import game_build
        entry = self._entry_of(item)
        if (not entry or entry["kind"] != "sdat" or entry["area"] != 4
                or game_build.current().name != "us-retail"):
            return None
        idx = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
        chunk = parse_idx(idx)[entry["area"]]
        pointers = chunk["sdat_pointers"]
        with open(self.dat_file, "rb") as f:
            for slot, (_id, offset) in enumerate(pointers):
                end = pointers[slot + 1][1] if slot + 1 < len(pointers) else chunk["dat_end"] - chunk["dat_start"]
                if end - offset != DISC_SIZE:
                    continue
                f.seek(chunk["dat_start"] + offset)
                original = f.read(DISC_SIZE)
                match = best(original)
                if match is None or match.kind != "DRWB":
                    continue
                return ({"kind": "sdat", "area": entry["area"], "file_idx": slot,
                         "address": chunk["dat_start"] + offset, "size": DISC_SIZE,
                         "key": (entry["area"], slot)}, original)
        return None

    def _stage_drawmap_mask(self, item, new_cells):
        """Open Town's DRWB for the cells an imported MDAT added.

        The DRWB says which regions each drawmap cell is drawn from (see
        formats/drawmaps/drwb_parser.py). Geometry the level never had
        lands in cells it masks out, and vanishes depending on where
        Tomba stands. Rebuilt from the disc's own DRWB every time, so
        importing the original back clears it. US Town only."""
        from formats.drawmaps.drwb_parser import reveal
        found = self._town_mask(item)
        if found:
            self._stage_entry_edit(found[0], reveal(found[1], new_cells),
                                   "DRWB opened for the imported MDAT")

    def _geometry_frame_forecast(self, item, result):
        """What an imported Town MDAT needs of the frame's primitive
        buffer (game/frame_budget.py), or None where no frames are on
        record."""
        from formats.drawmaps.drwb_parser import reveal
        from game import frame_budget
        found = self._town_mask(item)
        if not found or not frame_budget.VIEWS.is_file():
            return None
        return frame_budget.forecast_both(result.data, reveal(found[1], result.new_cells),
                                          objects=result.objects)

    def _stage_entry_edit(self, entry, data, label):
        with open(self.dat_file, "rb") as f:
            f.seek(entry["address"])
            original = f.read(entry["size"])
        key = entry["key"]
        if data == original:
            self.pending_file_edits.pop(key, None)
        else:
            self.pending_file_edits[key] = dict(entry, data=data, label=label)
        self._colour_address(entry["address"],
                             "edited" if key in self.pending_file_edits else None)
        self._refresh_edit_status()
        self._refresh_open_model_views(entry["address"], data)

    def _refresh_open_model_views(self, address, data):
        """Redraw any 3D view already open on the model at `address`,
        for a staged edit that may have reached it from outside that
        view itself - a swap, an imported replacement, a texture
        migration. A paste or a clear made from inside the SMST tab
        already shows itself the moment it happens; this is what stops
        every OTHER way of changing the same bytes from leaving that
        tab (or the ANMP tab, which can embed the same model) showing a
        model that is no longer what is actually staged."""
        if self.smst_panel.refresh_if_showing(address, data):
            print(f"SMST: refreshed the model at 0x{address:X} with the edit")
        if self.mdat_panel.refresh_if_showing(address, data):
            print(f"MDAT: refreshed the model at 0x{address:X} with the edit")
        if self.drwa_viewer.drwa and self.drwa_viewer.drwa.address == address:
            path, start, offset, chunk = self.drwa_viewer._source
            self.drwa_viewer.load_drwa_data(path, start, offset, len(data), chunk_index=chunk)
        if self.anmp_viewer.reload_model(address):
            print(f"ANMP: reloaded the model at 0x{address:X} with the edit")

    def _confirm_replacement(self, item, data, source):
        """Ask before staging, saying what changes. A different size is
        the thing worth stopping on: the repacker will resize the DAT
        and move every pointer after it, which is fine for the disc, but
        the game may still expect the file it was built with."""
        entry = self._entry_of(item)
        size = entry["size"]
        difference = len(data) - size
        note = ("the same size" if not difference
                else f"{abs(difference)} byte(s) "
                     f"{'larger' if difference > 0 else 'smaller'}")
        warning = ""
        if entry["kind"] == "trail":
            where = f"TRAIL, 0x{entry['address']:X}, {size} bytes"
            shared = self._areas_using_trail(entry["address"])
            if len(shared) > 1:
                warning = (f"\n\nThis is a TRAIL file, and {len(shared)} areas "
                           f"share it ({', '.join(shared[:6])}"
                           f"{', ...' if len(shared) > 6 else ''}) - replacing "
                           f"it changes it in every one of them.")
        else:
            where = (f"AREA_{entry['area']:02X}, slot {entry['file_idx']}, "
                     f"{size} bytes")
        answer = QMessageBox.question(
            self, _tr("Replace this file?"),
            _tr('Replace the bytes of\n\n    {0}\n\n({1})\n\nwith {2} - {3}.{4}\n\nNothing is written to the disc until you export; this is staged like a text edit, and exporting rebuilds TOMBA2.DAT and TOMBA2.IDX around the new size.').format(item.text(), where, source, note, warning))
        return answer == QMessageBox.StandardButton.Yes

    def _areas_using_trail(self, address):
        """Which areas list a trail file. The trail is shared - 13 of
        the retail disc's 53 files are in more than one area's trailer -
        so replacing one reaches every area that uses it."""
        from gui.level.level_scene import trail_files
        idx_path = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
        out = []
        try:
            for chunk in range(os.path.getsize(idx_path) // 0x800):
                if any(start == address
                       for start, _size in trail_files(idx_path, chunk)):
                    out.append(f"AREA_{chunk:02X}")
        except OSError:
            pass
        return out

    def import_selected_bytes(self, item=None):
        """Replace a file's bytes from a file on disk."""
        item = item if item is not None else self._selected_tree_item()
        if self._entry_of(item) is None:
            QMessageBox.warning(self, _tr("Nothing to replace"),
                                _tr("Pick a file inside an AREA's data folder."))
            return
        path, _ = QFileDialog.getOpenFileName(
            self, _tr('Bytes to put in {0}').format(item.text()), "",
            "Binary files (*.bin);;All files (*)")
        if not path:
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            QMessageBox.critical(self, _tr("Couldn't read that"), str(e))
            return
        if self._confirm_replacement(item, data, os.path.basename(path)):
            self._stage_file_edit(item, data, os.path.basename(path))

    def swap_selected_bytes(self, item=None):
        """Replace a file with another entry's bytes.

        What a swap on this disc has to be. An IDX pointer is an offset
        inside its own AREA's chunk, so an entry cannot be pointed at
        another area's file - but its bytes can be copied over, and the
        repacker resizes the chunk around them. Which is how Tomba's
        second suit ends up where his first one was."""
        item = item if item is not None else self._selected_tree_item()
        entry = self._entry_of(item)
        if entry is None:
            QMessageBox.warning(self, _tr("Nothing to replace"),
                                _tr("Pick a file inside an AREA's data folder."))
            return
        kind = item.text().rsplit(".", 1)[-1].upper()
        choices = self._entries_of_type(kind, exclude=entry["key"])
        if not choices:
            QMessageBox.information(
                self, _tr("Nothing to swap with"),
                _tr('This disc holds no other {0} to put here.').format(kind))
            return
        source = EntryPicker.ask(
            self, "Swap in another file",
            f"Put the bytes of which {kind} into {item.text()}?", choices)
        if source is None:
            return
        chosen = source.text()
        data = self._entry_bytes(source)
        if data is None:
            QMessageBox.critical(self, _tr("Couldn't read that"),
                                 _tr("That entry's bytes could not be read."))
            return
        if self._confirm_replacement(item, data, chosen):
            self._stage_file_edit(item, data, chosen)
            self._offer_texture_migration(item, data, source)

    # --- textures after a swap ------------------------------------------

    def _img_idx_problems(self, replacements):
        """Whether the IDX and IMG about to be written agree.

        Either may be coming from `replacements` or from the working
        folder, so both are resolved the same way before checking."""
        from formats.images import img_writer
        cd = os.path.dirname(self.dat_file) if self.dat_file else None
        if not cd:
            return []

        def resolve(name):
            if name in replacements:
                return replacements[name]
            path = os.path.join(cd, name)
            if not os.path.exists(path):
                return None
            with open(path, "rb") as f:
                return f.read()

        idx, img = resolve("TOMBA2.IDX"), resolve("TOMBA2.IMG")
        if idx is None or img is None:
            return []
        return img_writer.check(idx, img)

    def _note_img_written(self):
        """The working TOMBA2.IMG has been rewritten by something other
        than a font page save - see img_dirty."""
        self.img_dirty = True
        self._chunk_vram_cache = {}
        self._area_vram_cache = {}
        self._refresh_edit_status()

    def _entries_of_type(self, kind, exclude=None):
        """[(row name, item), ...] - what a swap can choose from, listed
        the way the Data View lists the disc rather than the way the
        Indexed View does.

        One row per distinct FILE, not one per area that reaches one. An
        area's own SDAT carries its own full copy of a character it
        reuses, so the Indexed View shows the same model twenty-two
        times over and a list built from it is mostly the same file
        again and again. content_item is already keyed by what a file's
        bytes ARE (see formats/archive/idx_parser.build_dat_view), so this is
        the same group-by that view does, filtered to one type."""
        out = []
        for _content, item in self.content_item.items():
            entry = self._entry_of(item)
            if entry is None or entry["key"] == exclude:
                continue
            if item.text().rsplit(".", 1)[-1].upper() != kind:
                continue
            out.append((item.text(), entry["address"], entry["size"], item))
        # First-seen address order, the same as the Data View's - a hash
        # has no meaningful order and the address is what the disc reads
        # in.
        out.sort(key=lambda row: row[1])
        return [(f"{name}  ({size} bytes)", item)
                for name, _address, size, item in out]

    def _selected_tree_item(self):
        """Whatever is picked in whichever view is on screen.

        The toolbar's Export acts on the tab being looked at rather than
        always on the Indexed View - only one of the two is ever
        visible, so that is the whole test."""
        for view in (self.dat_view, self.tree_view):
            model = view.model()
            if model is None or not view.isVisible():
                continue
            selected = view.selectionModel().selectedIndexes()
            if selected:
                return model.itemFromIndex(selected[0])
        return None

    def _revert_file_edit(self, item):
        """Put a staged replacement back to what the disc holds."""
        entry = self._entry_of(item)
        if entry is None:
            return
        self.pending_file_edits.pop(entry["key"], None)
        self._colour_address(entry["address"], None)
        self._refresh_edit_status()

    def _pack_pending_file_edits(self):
        """self.pending_file_edits as the `edits` list repack_files()
        wants. Nothing to pack - the staged bytes are the file."""
        out = []
        for info in self.pending_file_edits.values():
            if info["kind"] == "trail":
                out.append({"trail": info["trail"], "data": info["data"]})
            else:
                out.append({"area": info["area"], "file_idx": info["file_idx"],
                            "data": info["data"]})
        cached = getattr(self, "_town_clone_file", None)
        if cached is not None:
            from pathlib import Path
            from game import town_clone
            dat = Path(self.dat_file)
            record = town_clone.clone_record(dat.with_suffix(".IDX").read_bytes())
            if record:
                with dat.open("rb") as stream:
                    stream.seek(record[0])
                    stored = stream.read(record[1] - record[0])
                edited = cached.read_bytes()
                if edited != stored:
                    out.append({"trail": record[0], "data": edited})
        return out

    def export_selected_bytes(self, item=None):
        selected_item = item if item is not None else self._selected_tree_item()
        if selected_item is None:
            QMessageBox.warning(self, _tr("Warning"), _tr("No item selected."))
            return

        additional_data = selected_item.data(Qt.ItemDataRole.UserRole)
        chunk_file_info = selected_item.data(Qt.ItemDataRole.UserRole + 2)  # NEW
        if not additional_data:
            QMessageBox.warning(self, _tr("Warning"), _tr("Selected item does not contain exportable data."))
            return

        try:
            if additional_data[0] == "trail":
                # TRAIL export
                _, offset, size, _ = additional_data
                if chunk_file_info:
                    chunk_index, trail_index = chunk_file_info
                else:
                    chunk_index, trail_index = (0, 0)

                with open(self.dat_file, "rb") as f:
                    f.seek(offset)
                    data = f.read(size)

                save_path, _ = QFileDialog.getSaveFileName(
                    self,
                    _tr("Save Trail Bytes"),
                    'AREA_{0:02X}_TRAIL_{1:02X}_OFFSET_{2:08X}.bin'.format(chunk_index, trail_index, offset),
                    "Binary Files (*.bin)"
                )

            elif additional_data[0] in ("vram_compressed", "vram_uncompressed"):
                # VRAM handling (no change)
                # (you can leave this part same as before)
                pass

            else:
                # Normal SDAT export
                id, dat_start, offset, size = additional_data
                if chunk_file_info:
                    chunk_index, file_index = chunk_file_info
                else:
                    chunk_index, file_index = (0, 0)

                with open(self.dat_file, "rb") as f:
                    f.seek(dat_start + offset)
                    data = f.read(size)

                save_path, _ = QFileDialog.getSaveFileName(
                    self,
                    _tr("Save Exported Bytes"),
                    'AREA_{0:02X}_FILE_{1:02X}_ID_{2:X}_OFFSET_{3:08X}.bin'.format(chunk_index, file_index, id, dat_start + offset),
                    "Binary Files (*.bin)"
                )

            if save_path:
                with open(save_path, "wb") as out_file:
                    out_file.write(data)
                QMessageBox.information(self, _tr("Success"), _tr('Exported bytes to {0}').format(save_path))

        except Exception as e:
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to export bytes: {0}').format(e))
