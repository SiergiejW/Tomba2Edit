"""Replacing, exporting and staging the bytes of one DAT entry.

All edits in the program use this code: they are staged for their entry, checked against other
entries with the same bytes, and written by the next repack.
"""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog, QMessageBox
from gui.dialogs.entry_picker import EntryPicker
from gui.i18n import tr as _tr

WATER_TEMPLE = (0x0C, 0x22)  # its two pages, cursed and purified
WATER_SECTION = 0x11000  # f_LoadCurrentAreaRuntimeWorker moves file 15 up by this
INTERIOR_TRAIL = 13  # trail files before this one are Tomba's own


class FileEditsMixin:
    """Replaces, exports and stages the bytes of one DAT entry.

    Mixed into MainWindow and uses its attributes through self.
    """

    # --- replacing a whole file's bytes ---------------------------------

    def _native_chunk(self, chunk):
        """The game's own page a level page was made from; itself for the game's own."""
        return self.level_panel.donor(chunk)

    def _pages_of(self, entry):
        """The IDX pages that load this file."""
        if entry['kind'] == 'sdat':
            return [entry['area']]
        from formats.archive.repacker import parse_idx

        idx = os.path.join(os.path.dirname(self.dat_file), 'TOMBA2.IDX')
        return [
            n
            for n, chunk in enumerate(parse_idx(idx))
            if any(start == entry['trail'] for start, _end in chunk['trail_ranges'])
        ]

    def _geometry_cell_size(self, item):
        """How big a drawmap cell is in the renderer: 0x400 for AREA_07, 0x280 elsewhere. Not
        measured from the geometry, because a nearly flat new model would give a wrong size. The
        demos are still measured.
        """
        from game.builds import game_build

        entry = self._entry_of(item)
        if not entry or game_build.current().demo:
            return None
        pages = self._pages_of(entry)
        return (1024 if self._native_chunk(pages[0]) == 7 else 640) if pages else None

    def _geometry_growth_budget(self, item):
        """How many bytes this file may still grow before the game runs out of room for it.

        A level's data is loaded at the build's area base, and the scratch area at 0x801FD000 is the
        limit. An interior's extra models go over file 15 and past its end. The repacker pads EACH
        edit to a sector, so rounded sizes are added up.

        The Water Temple loads one section at a time behind the level's data, and file 15 is moved
        up by WATER_SECTION to make room for the largest.
        """
        from formats.archive import format_detect
        from formats.archive.repacker import parse_idx
        from game.builds import game_build

        entry = self._entry_of(item)
        if not entry or game_build.current().demo:
            return 0
        pages = self._pages_of(entry)
        water = bool(pages) and all(self._native_chunk(page) in WATER_TEMPLE for page in pages)
        staged = self.pending_file_edits.get(entry['key'])
        current_size = len(staged['data']) if staged else entry['size']
        if entry['kind'] == 'trail':
            found = (
                format_detect.identify_at(self.dat_file, entry['address'], entry['size']) if water else None
            )
            return max(0, WATER_SECTION - current_size) if found and found[0].kind == 'MDAT' else 0
        if water:
            return 0
        area = entry['area']
        chunk = parse_idx(os.path.join(os.path.dirname(self.dat_file), 'TOMBA2.IDX'))[area]
        used = chunk['dat_end'] - chunk['dat_start']
        extra = max(
            (
                end - start
                for start, end in chunk['trail_ranges'][INTERIOR_TRAIL:]
                if start
                and (found := format_detect.identify_at(self.dat_file, start, end - start))
                and found[0].kind == 'SMST'
            ),
            default=0,
        )
        room = next((offset for id_, offset in chunk['sdat_pointers'] if id_ == game_build.slot(15)), 0)
        available = 0x801FD000 - game_build.current().area_base - max(used, room + extra)
        for edit in self.pending_file_edits.values():
            if edit.get('area') == area and edit['key'] != entry['key']:
                available -= (len(edit['data']) - edit['size'] + 0x7FF) // 0x800 * 0x800
        return max(0, entry['size'] + available // 0x800 * 0x800 - current_size)

    def _entry_of(self, item):
        """What a tree row's file is, as a dict for replacing or swapping it, or None if the row is
        not a file.

        A file in an AREA is named by (area, file index). One in the TRAIL is named by its DAT
        address, because areas share it; Tomba's own models are there. An entry already looked up
        passes through.
        """
        if isinstance(item, dict):
            return item
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not data:
            return None
        if data[0] == "trail":
            _tag, address, size, _dat_start = data
            return {
                "kind": "trail",
                "trail": address,
                "address": address,
                "size": size,
                "key": ("trail", address),
            }
        where = item.data(Qt.ItemDataRole.UserRole + 2)
        if not where or not isinstance(data[0], int):
            return None
        _id, dat_start, offset, size = data
        chunk_index, file_index = where
        return {
            "kind": "sdat",
            "area": chunk_index,
            "file_idx": file_index,
            "address": dat_start + offset,
            "size": size,
            "key": (chunk_index, file_index),
        }

    def _entry_bytes(self, item):
        """The current contents of a tree row's file: the staged replacement or the data on the
        disc.
        """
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

    def _drawmap_mask(self, item):
        """(entry, bytes, native page) of the disc's own DRWB beside an MDAT, or None."""
        from formats.archive.format_detect import best
        from formats.archive.repacker import parse_idx
        from formats.level_drawmaps.drwb_parser import DISC_SIZE
        from game.builds import game_build

        entry = self._entry_of(item)
        if not entry or entry["kind"] != "sdat" or game_build.current().demo:
            return None
        idx = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
        chunk = parse_idx(idx)[entry["area"]]
        pointers = chunk["sdat_pointers"]
        with open(self.dat_file, "rb") as f:
            for slot, (_id, offset) in enumerate(pointers):
                end = (
                    pointers[slot + 1][1]
                    if slot + 1 < len(pointers)
                    else chunk["dat_end"] - chunk["dat_start"]
                )
                if end - offset != DISC_SIZE:
                    continue
                f.seek(chunk["dat_start"] + offset)
                original = f.read(DISC_SIZE)
                match = best(original)
                if match is None or match.kind != "DRWB":
                    continue
                return (
                    {
                        "kind": "sdat",
                        "area": entry["area"],
                        "file_idx": slot,
                        "address": chunk["dat_start"] + offset,
                        "size": DISC_SIZE,
                        "key": (entry["area"], slot),
                    },
                    original,
                    self._native_chunk(entry["area"]),
                )
        return None

    def _stage_drawmap_mask(self, item, new_cells):
        """Update the area's DRWB for the cells an imported MDAT added.

        The DRWB defines from which regions each drawmap cell is drawn (see
        formats/level_drawmaps/drwb_parser.py), and new geometry in a masked cell would vanish. It
        is made from the disc's own DRWB every time, so importing the original back undoes it.
        """
        from formats.level_drawmaps.drwb_parser import reveal

        found = self._drawmap_mask(item)
        if found:
            self._stage_entry_edit(
                found[0], reveal(found[1], new_cells, found[2]), _tr("DRWB opened for the imported MDAT")
            )

    def _forecasts_frames(self, item):
        """Whether the frames of this MDAT's level are on record: only the Town's are."""
        from game.levels import frame_budget

        found = self._drawmap_mask(item)
        return bool(found and found[2] == 4 and frame_budget.VIEWS.is_file())

    def _geometry_frame_forecast(self, item, result):
        """What an imported Town MDAT needs of the frame's primitive
        buffer (game/levels/frame_budget.py), or None where no frames are on
        record."""
        from formats.level_drawmaps.drwb_parser import reveal
        from game.levels import frame_budget

        if not self._forecasts_frames(item):
            return None
        return frame_budget.forecast_both(
            result.data, reveal(self._drawmap_mask(item)[1], result.new_cells), objects=result.objects
        )

    def stage_added_geometry(self, entry, result):
        """Stage a level mesh with more in it; what restore_added_geometry() needs to take it out again."""
        mask = self._drawmap_mask(entry)
        before = [(self._place_of(e), self._entry_bytes(e)) for e in (entry, mask and mask[0]) if e]
        self._stage_entry_edit(entry, result.data, _tr('Added geometry'))
        self._stage_drawmap_mask(entry, result.new_cells)
        return before

    def restore_added_geometry(self, before):
        from formats.archive.repacker import parse_idx

        chunks = parse_idx(os.path.join(os.path.dirname(self.dat_file), 'TOMBA2.IDX'))
        for (kind, page, slot), data in before:
            chunk = chunks[page]
            if kind == 'trail':
                start, end = chunk['trail_ranges'][slot]
                entry = {
                    'kind': kind,
                    'trail': start,
                    'address': start,
                    'size': end - start,
                    'key': (kind, start),
                }
            else:
                pointers = chunk['sdat_pointers']
                offset = pointers[slot][1]
                end = (
                    pointers[slot + 1][1]
                    if slot + 1 < len(pointers)
                    else chunk['dat_end'] - chunk['dat_start']
                )
                entry = {
                    'kind': kind,
                    'area': page,
                    'file_idx': slot,
                    'address': chunk['dat_start'] + offset,
                    'size': end - offset,
                    'key': (page, slot),
                }
            self._stage_entry_edit(entry, data, _tr('Added geometry'))

    def _place_of(self, entry):
        """(kind, page, slot): the same file after a repack has moved it."""
        if entry['kind'] == 'sdat':
            return 'sdat', entry['area'], entry['file_idx']
        from formats.archive.repacker import parse_idx

        page = self._pages_of(entry)[0]
        ranges = parse_idx(os.path.join(os.path.dirname(self.dat_file), 'TOMBA2.IDX'))[page]['trail_ranges']
        return 'trail', page, next(n for n, (start, _end) in enumerate(ranges) if start == entry['trail'])

    def _stage_entry_edit(self, entry, data, label):
        with open(self.dat_file, "rb") as f:
            f.seek(entry["address"])
            original = f.read(entry["size"])
        key = entry["key"]
        if data == original:
            self.pending_file_edits.pop(key, None)
        else:
            self.pending_file_edits[key] = dict(entry, data=data, label=label)
        self._colour_address(entry["address"], "edited" if key in self.pending_file_edits else None)
        self._refresh_edit_status()
        self._refresh_open_model_views(entry["address"], data)

    def _refresh_open_model_views(self, address, data):
        """Redraw any 3D view that shows the model at `address`, after an edit made outside that
        view: a swap, an import or a texture migration.
        """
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
        """Ask before staging, with a list of the changes. A different size gets a warning: the
        repacker resizes the DAT and moves every pointer after it, but the game may still expect
        the original size.
        """
        entry = self._entry_of(item)
        size = entry["size"]
        difference = len(data) - size
        note = (
            _tr("the same size")
            if not difference
            else _tr('{0} byte(s) {1}').format(abs(difference), 'larger' if difference > 0 else 'smaller')
        )
        warning = ""
        if entry["kind"] == "trail":
            where = _tr('TRAIL, 0x{0:X}, {1} bytes').format(entry['address'], size)
            shared = self._areas_using_trail(entry["address"])
            if len(shared) > 1:
                warning = _tr(
                    "\n\nThis is a TRAIL file, and {0} areas share it ({1}{2}) - the change "
                    "applies to all of them."
                ).format(len(shared), ', '.join(shared[:6]), ', ...' if len(shared) > 6 else '')
        else:
            where = _tr('AREA_{0:02X}, slot {1}, {2} bytes').format(entry['area'], entry['file_idx'], size)
        answer = QMessageBox.question(
            self,
            _tr("Replace this file?"),
            _tr(
                "Replace the bytes of\n\n    {0}\n\n({1})\n\nwith {2} - {3}.{4}\n\nThe change is staged "
                "and written when you export, which rebuilds TOMBA2.DAT and TOMBA2.IDX with the "
                "new size."
            ).format(item.text(), where, source, note, warning),
        )
        return answer == QMessageBox.StandardButton.Yes

    def _areas_using_trail(self, address):
        """Which areas list a trail file. The trail is shared - 13 of
        the retail disc's 53 files are in more than one area's trailer -
        so replacing one reaches every area that uses it."""
        from gui.level.scene.files import trail_files

        idx_path = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
        out = []
        try:
            for chunk in range(os.path.getsize(idx_path) // 0x800):
                if any(start == address for start, _size in trail_files(idx_path, chunk)):
                    out.append(f"AREA_{chunk:02X}")
        except OSError:
            pass
        return out

    def import_selected_bytes(self, item=None):
        """Replace a file's bytes from a file on disk."""
        item = item if item is not None else self._selected_tree_item()
        if self._entry_of(item) is None:
            QMessageBox.warning(
                self, _tr("Nothing to replace"), _tr("Select a file in an AREA's data folder.")
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            _tr('Bytes to put in {0}').format(item.text()),
            "",
            _tr("Binary files (*.bin);;All files (*)"),
        )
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

        An IDX pointer cannot lead to another area's file, so the bytes are copied and the repacker
        resizes the chunk around them.
        """
        item = item if item is not None else self._selected_tree_item()
        entry = self._entry_of(item)
        if entry is None:
            QMessageBox.warning(
                self, _tr("Nothing to replace"), _tr("Select a file in an AREA's data folder.")
            )
            return
        kind = item.text().rsplit(".", 1)[-1].upper()
        choices = self._entries_of_type(kind, exclude=entry["key"])
        if not choices:
            QMessageBox.information(
                self,
                _tr("Nothing to swap with"),
                _tr("There is no other {0} on this disc.").format(kind),
            )
            return
        source = EntryPicker.ask(
            self,
            _tr("Swap in another file"),
            _tr("Which {0} should replace {1}?").format(kind, item.text()),
            choices,
        )
        if source is None:
            return
        chosen = source.text()
        data = self._entry_bytes(source)
        if data is None:
            QMessageBox.critical(
                self, _tr("Couldn't read that"), _tr("That entry's bytes could not be read.")
            )
            return
        if self._confirm_replacement(item, data, chosen):
            self._stage_file_edit(item, data, chosen)
            self._offer_texture_migration(item, data, source)

    # --- textures after a swap ------------------------------------------

    def _img_idx_problems(self, replacements):
        """Whether the IDX and IMG about to be written agree.

        Either may be coming from `replacements` or from the working
        folder, so both are resolved the same way before checking."""
        from formats.textures import img_writer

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
        """[(row name, item), ...] a swap can choose from: one row per distinct FILE, as in the Data
        View. The Indexed View lists a shared model once for every area.
        """
        out = []
        for _content, item in self.content_item.items():
            entry = self._entry_of(item)
            if entry is None or entry["key"] == exclude:
                continue
            if item.text().rsplit(".", 1)[-1].upper() != kind:
                continue
            out.append((item.text(), entry["address"], entry["size"], item))
        # In order of the first address, as in the Data View.
        out.sort(key=lambda row: row[1])
        return [(_tr('{0}  ({1} bytes)').format(name, size), item) for name, _address, size, item in out]

    def _selected_tree_item(self):
        """The selection in the visible view.

        The toolbar's Export uses the tab that is open, the Indexed View or the Data View.
        """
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
        """self.pending_file_edits as the `edits` list for repack_files(). The staged bytes are the
        file, so nothing has to be packed.
        """
        out = []
        for info in self.pending_file_edits.values():
            if info["kind"] == "trail":
                out.append({"trail": info["trail"], "data": info["data"]})
            else:
                out.append({"area": info["area"], "file_idx": info["file_idx"], "data": info["data"]})
        levels = getattr(self, "_level_files", None)
        if levels is not None:
            out += levels.edits()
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
                    _tr("Binary Files (*.bin)"),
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
                    'AREA_{0:02X}_FILE_{1:02X}_ID_{2:X}_OFFSET_{3:08X}.bin'.format(
                        chunk_index, file_index, id, dat_start + offset
                    ),
                    _tr("Binary Files (*.bin)"),
                )

            if save_path:
                with open(save_path, "wb") as out_file:
                    out_file.write(data)
                QMessageBox.information(self, _tr("Success"), _tr('Exported bytes to {0}').format(save_path))

        except Exception as e:
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to export bytes: {0}').format(e))
