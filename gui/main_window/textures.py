"""Offers to move a model's textures to where every area can use them.

A model whose textures belong to one level draws wrong everywhere else. This notices it and asks;
game/levels/texture_migrate.py does the work.
"""

import os

from PyQt6.QtWidgets import QMessageBox
from formats.textures.img_viewer import chunk_bounds as img_browser_bounds
from psx import vram as psx_vram
from psx.vram_viewer import decode_vram_bytes
from gui.i18n import tr as _tr


class TextureMigrationMixin:
    """Moves a model's art to VRAM that is available in every area.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _prepare_geometry_textures(self, item, source, vram, part, kept=None):
        from game.levels.geometry_textures import prepare
        from gui.dialogs.import_worker import run_import

        entry = self._entry_of(item)
        if not entry:
            raise ValueError(_tr('Select a model from the loaded disc first.'))
        cd = os.path.dirname(self.dat_file)
        edits = self._pack_pending_file_edits()
        if entry['kind'] == 'trail':
            pages = self._pages_of(entry)
            if len(pages) == 1:  # no other model uses these textures
                entry = dict(entry, area=pages[0], trail_slot=self._place_of(entry)[2])
        overlay = self.overlay_for_area(entry['area']) if entry.get('area') is not None else None
        return run_import(
            lambda progress, cancelled: prepare(
                cd,
                entry,
                edits,
                source,
                vram,
                part=part,
                overlay=overlay,
                kept=kept,
                progress=progress,
                cancelled=cancelled,
            ),
            self,
            reporting=True,
        )

    def _commit_geometry_textures(self, prepared):
        from game.levels.geometry_textures import commit

        commit(prepared)
        self._chunk_vram_cache = {}
        self._note_img_written()

    def _chunk_vram(self, area):
        """One area's IMG chunk, decompressed. Cached, because a check reads several areas and
        decompressing is slow.
        """
        cache = getattr(self, "_chunk_vram_cache", None)
        if cache is None:
            cache = self._chunk_vram_cache = {}
        if area not in cache:
            cd = os.path.dirname(self.dat_file)
            try:
                start, end = img_browser_bounds(os.path.join(cd, "TOMBA2.IDX"), area)
                if end <= start:
                    cache[area] = None
                else:
                    with open(os.path.join(cd, "TOMBA2.IMG"), "rb") as f:
                        f.seek(start)
                        cache[area] = decode_vram_bytes(f.read(end - start))
            except Exception:
                cache[area] = None
        return cache[area]

    def _offer_texture_migration(self, item, data, source_item):
        """After an SMST is swapped in, check whether its textures came with it. A model only
        contains page numbers and palette addresses, and the new area may have something else
        there.
        """
        from game.levels import texture_migrate
        from psx import vram_map
        from formats.archive.format_detect import FormatError, smst_groups

        try:
            smst_groups(data)
        except (FormatError, ValueError):
            return  # not a model, so no check is needed
        entry = self._entry_of(item)
        source_entry = self._entry_of(source_item)
        if entry is None or source_entry is None or not self.dat_file:
            return
        destinations = self._areas_reaching(entry)
        sources = self._areas_reaching(source_entry)
        if not destinations or not sources:
            print(
                "[textures] couldn't tell which areas these files belong " "to, so the swap was not checked."
            )
            return
        try:
            cd = os.path.dirname(self.dat_file)
            shards = vram_map.chunk_shards(os.path.join(cd, "TOMBA2.IDX"), os.path.join(cd, "TOMBA2.IMG"))
            boxes, cluts = texture_migrate.survey(data)
            # The area with the model's art. A trail file is used by many areas, but its textures
            # are only in one of them, so the area with most of the used texels is chosen.
            came_from, source_vram, best = None, None, -1
            for area in sources:
                vram = vram_map.loaded_vram(shards, self._chunk_vram, area)
                present = sum(1 for page in boxes if any(vram[at] for at in range(*self._page_span(page))))
                if present > best:
                    came_from, source_vram, best = area, vram, present
            # Missing in any area that uses the destination, because the model has to be drawn
            # correctly in all of them.
            keep_pages, keep_cluts = texture_migrate.needed_for(
                data, source_vram, [vram_map.loaded_vram(shards, self._chunk_vram, a) for a in destinations]
            )
        except Exception as e:
            print(f"[textures] couldn't check the swap: {e}")
            return

        missing_pages = sorted(set(boxes) - keep_pages)
        missing_cluts = sorted(set(cluts) - keep_cluts)
        where = (
            _tr('all {0} areas').format(len(destinations))
            if len(destinations) > 8
            else "AREA_" + ", AREA_".join(f"{a:02X}" for a in destinations)
        )
        if not missing_pages and not missing_cluts:
            print(
                f"[textures] {item.text()}: every page and palette it "
                f"samples is already loaded in all {len(destinations)} "
                f"area(s) that use it ({where}) - no migration needed."
            )
            return

        answer = QMessageBox.question(
            self,
            _tr("The textures were not copied with it"),
            _tr('{0} draws from ').format(item.text())
            + (
                _tr('texture page(s) {0}').format(', '.join(str(p) for p in missing_pages))
                if missing_pages
                else ""
            )
            + (_tr(" and ") if missing_pages and missing_cluts else "")
            + (_tr('{0} palette(s)').format(len(missing_cluts)) if missing_cluts else "")
            + _tr(
                " that at least one of the {0} area(s) using this file does not load.\n\nThis file "
                "is used by {1}, and the art is in AREA_{2:02X}.\n\nUntil it is copied to a place "
                "that all of them load, the model has wrong textures in some areas.\n\nCopy it now?"
            ).format(len(destinations), where, came_from),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            print(
                f"[textures] {item.text()} still points at page(s) "
                f"{missing_pages} and {len(missing_cluts)} palette(s) that "
                f"not every area using it loads."
            )
            return
        self.open_texture_migration(item, data, source_vram, preselect=destinations)

    @staticmethod
    def _page_span(page):
        """(first byte, last byte) of a texture page's first row - enough
        to tell whether an area has anything there at all."""
        column = (page % 16) * psx_vram.PAGE_BYTES
        row = (page // 16) * psx_vram.PAGE_ROWS
        at = row * psx_vram.VRAM_STRIDE + column
        return at, at + psx_vram.PAGE_BYTES

    def _areas_reaching(self, entry):
        """The areas that can load a file, lowest first.

        An SDAT file belongs to one area. A TRAIL file, such as Tomba's own models, is stored after
        all chunks and is used by every area with a pointer to it, as listed in area_membership.
        """
        if entry.get("area") is not None:
            return [entry["area"]]
        membership = getattr(self, "area_membership", None) or {}
        return sorted(membership.get(entry["address"], ()))

    def open_texture_migration(self, item, data, source_vram, preselect=()):
        """The placement dialog, staging whatever it decides on `item`."""
        from formats.models.migrate_dialog import MigrateDialog

        dialog = MigrateDialog(data, source_vram, os.path.dirname(self.dat_file), item.text(), self)
        # Every area that reaches this file starts ticked: those are the
        # ones it has to draw correctly in, and for a trail model that
        # is most of the disc.
        dialog.tick_areas(preselect if isinstance(preselect, (list, tuple, set)) else [preselect])
        if dialog.exec() and dialog.new_blob is not None:
            self._stage_file_edit(
                item, dialog.new_blob, _tr('{0} with migrated textures').format(item.text())
            )
            self._chunk_vram_cache = {}
            # The dialog wrote TOMBA2.IMG and TOMBA2.IDX on disc. Without
            # this an export ships the ORIGINAL IMG beside the rewritten
            # IDX, which points every chunk at the wrong offset - see
            # img_dirty.
            self.img_dirty = True
            self._refresh_edit_status()
            print(
                f"[textures] {item.text()}: UVs rewritten and staged; "
                f"TOMBA2.IMG and TOMBA2.IDX will be shipped with it."
            )
