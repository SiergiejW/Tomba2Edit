"""Play as another character (game/character_swap.py) from the main window."""
from pathlib import Path

from PyQt6.QtWidgets import QMessageBox

from game import character_swap, game_build, texture_migrate
from gui.main_window.npcs import remap_project_state
from gui.i18n import tr as _tr


class CharacterSwapMixin:
    def _swap_paths(self):
        if not self.dat_file:
            raise ValueError(_tr("Open a game or project first."))
        exe = getattr(self.mainexe_viewer, "exe_path", None)
        if not exe:
            raise ValueError(_tr("Playing as another character needs MAIN.EXE beside the game files."))
        if game_build.use(exe).name != "us-retail":
            raise ValueError(_tr("Playing as another character currently requires the US retail game."))
        cd = Path(self.dat_file).parent
        a0f = self.overlay_for_area(0x13)
        return dict(exe=Path(exe), dat=cd / "TOMBA2.DAT", idx=cd / "TOMBA2.IDX",
                    img=cd / "TOMBA2.IMG", a0f=Path(a0f) if a0f else None)

    def swap_originals(self, ask=True):
        """The retail files from the disc this project was made from
        (character_swap.Originals), or None without one."""
        # Found, not attached: attaching restarts the music and voice loaders,
        # and an install's project reload then pulls the disc image away from
        # the voice thread mid-read (an access violation).
        import os
        from disc import source_disc
        image = getattr(self, "current_iso_path", None)
        if not (image and os.path.exists(image)):
            image = source_disc.locate(self.source_disc, self._disc_hints()) if self.source_disc else None
        if not image and ask:
            image = self.require_source_disc(
                _tr("read Tomba's, the costumes' and Tabby's original models and art"), ask=True)
        if not image:
            return None
        cached = getattr(self, "_swap_originals_cache", None)
        if cached and cached[0] == image:
            return cached[1]
        try:
            originals = character_swap.Originals(image)
        except (OSError, character_swap.SwapError) as error:
            print(f"Source disc unusable for originals: {error}")
            return None
        self._swap_originals_cache = (image, originals)
        return originals

    def open_character_swap(self):
        from gui.widgets.character_swap_dialog import CharacterSwapDialog
        try:
            self._swap_paths()
            # Work on the project's own files, never the source disc.
            if self._npc_materialize_session() is None:
                return
            paths = self._swap_paths()
            dat, idx = paths["dat"].read_bytes(), paths["idx"].read_bytes()
            exe = paths["exe"].read_bytes()
            originals = self.swap_originals(ask=False)
            current = character_swap.installed(exe, dat, idx, 0)
            current.name = _tr("Tomba slot as installed")
            sources = [current]
            # every retail costume rig, its model as the reference: from the
            # source disc once an install has replaced them here
            skeletons = (originals.skeletons() if originals is not None
                         else character_swap.costume_skeletons(exe, dat, idx))
            if originals is not None and current.model != originals.costume_model(0):
                sources.append(originals.tomba())
            tabby = None
            if paths["a0f"] is not None and paths["a0f"].name.upper() == "A0F.BIN":
                try:
                    tabby = character_swap.tabby(dat, idx, paths["a0f"].read_bytes())
                except character_swap.SwapError as error:
                    print(f"Tabby unavailable here: {error}")
            if originals is not None and (tabby is None or tabby.model != originals.tabby().model
                                          or self._tabby_art_changed(originals)):
                tabby = originals.tabby()
            if tabby is not None:
                sources.append(tabby)
                skeletons.append(character_swap.skeleton_of(tabby))
            if current.bones != skeletons[0].bones:     # a swapped body's own rig
                skeletons.append(character_swap.skeleton_of(current))
            dialog = CharacterSwapDialog(self, paths, sources, skeletons, originals=originals)
            found, failed = self._swap_catalogue()
            added = sum(dialog._add_recipes(recipes) for _chunk, recipes in found)
            if found or failed:
                note = _tr('{0} character(s) found in {1} area(s).').format(added, len(found))
                if failed:
                    note += _tr(" Skipped: ") + "; ".join(f"AREA_{c:02X}" for c, _e in failed) + "."
                dialog.source_note.setText(note)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, _tr("Play as another character"), str(error))
            return
        dialog.exec()

    def _tabby_art_changed(self, originals):
        """Whether chunk 0x13's art under Tabby is no longer the retail one."""
        from psx import vram_map
        paths = self._swap_paths()
        shards = vram_map.chunk_shards(str(paths["idx"]), str(paths["img"]))
        reader = character_swap._vram_reader(paths["idx"].read_bytes(), paths["img"].read_bytes())
        here = bytes(vram_map.loaded_vram(shards, reader, 0x13))
        model = originals.model(0x13, 20)
        return bool(texture_migrate.verify(model, model, originals.area_vram(0x13), here)[1])

    def npc_targets_retail(self, originals):
        """Whether every Tabby target is still exactly as the retail disc has it."""
        paths = self._swap_paths()
        dat, idx = paths["dat"].read_bytes(), paths["idx"].read_bytes()
        from formats.archive import repacker
        chunks = repacker.parse_idx_bytes(idx)
        for t in character_swap.TABBY_TARGETS:
            try:
                here = character_swap._trim(character_swap._chunk_file(dat, chunks, t.chunk, t.file_id))
            except Exception:
                return False
            if here != originals.model(t.chunk, t.file_id):
                return False
        return True

    def _swap_catalogue(self):
        """Every area's characters, searched once per opened game/project."""
        key = str(self.dat_file)
        cached = getattr(self, "_swap_catalogue_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        chunks = [c for c in range(4, 26) if self.overlay_for_area(c)]
        try:
            result = self.npc_catalogue_all(chunks)
        except Exception as error:          # cancelled or unreadable: open without them
            print(f"Character search: {error}")
            return [], []
        self._swap_catalogue_cache = (key, result)
        return result

    def install_character_swap(self, prepared, npc_source=None, npc_restore=False, npc_bodies=None,
                               npc_back=()):
        """Write a prepared swap into the working project and rebase on it.
        With `npc_source` (Tomba, captured with his art before the costumes
        painted over it) that body then replaces Tabby wherever she is; with
        `npc_restore` Tabby is put back from the source disc. `npc_bodies`
        {NpcTarget: Source} puts bodies on other characters (the outro's
        tuxedo Tomba) in the same pass; `npc_back` are targets put back as the
        retail disc has them. `prepared` may be None for character changes alone."""
        paths = self._swap_paths()
        idx = paths["idx"]
        state = self._translation_project_state()
        before_idx = prepared.originals[idx] if prepared is not None else idx.read_bytes()
        active = getattr(self.level_panel, "chunk", None)
        root = self._npc_project_root()
        if prepared is not None:
            character_swap.commit(prepared)
        bodies = dict(npc_bodies or {})
        if npc_source is not None:
            bodies.update({t: npc_source for t in character_swap.TABBY_TARGETS})
        back = list(npc_back) + (list(character_swap.TABBY_TARGETS) if npc_restore else [])
        npcs = self._install_npc_swap(bodies, back) if bodies or back else None
        # Trail files moved; edit markers follow their files.
        state = remap_project_state(state, before_idx, idx.read_bytes())
        state["img_dirty"] = True
        manifest = self._npc_write_manifest(root, state)
        self._npc_reload_project(root, manifest, state, active)
        self._mark_swapped(idx, prepared, npcs)
        self.main_character.refresh()
        self._npc_write_manifest(root, self._translation_project_state())
        self.statusBar().showMessage(
            _tr("Character swap installed in the working project. Save the project to keep it."), 15000)

    def _install_npc_swap(self, bodies, back=()):
        """character_swap.prepare_npcs for `bodies` {NpcTarget: Source}, then
        restore_npcs for `back`, on the project's files as they are now, each
        committed. Returns the targets changed."""
        from gui.widgets.import_worker import run_import
        paths = self._swap_paths()
        exe, dat, idx, img = paths["exe"], paths["dat"], paths["idx"], paths["img"]
        sop = getattr(self.bins_viewer.sop_viewer, "sop_path", None)
        overlays = {"SOP.BIN": sop, "A0F.BIN": self.overlay_for_area(0x13),
                    "A0L.BIN": self.overlay_for_area(0x19)}
        needed = {t.overlay for t in list(bodies) + list(back)}
        missing = [n for n in needed if not overlays.get(n)]
        if missing:
            raise ValueError(_tr('Changing those characters needs {0} in this project.').format(', '.join(sorted(missing))))
        overlays = {n: Path(p) for n, p in overlays.items() if p}
        originals = self.swap_originals(ask=bool(back))
        if back and originals is None:
            raise ValueError(_tr("Putting characters back needs the original disc image."))
        for job in ("bodies", "back"):
            if not (bodies if job == "bodies" else back):
                continue

            def task(progress, cancelled, job=job):
                if job == "back":
                    return character_swap.restore_npcs(dat, idx, img, overlays, originals, targets=list(back),
                                                       progress=progress)
                return character_swap.prepare_npcs(exe, dat, idx, img, overlays, bodies, progress=progress,
                                                   originals=originals)
            done = run_import(task, self, reporting=True)
            character_swap.commit(done)
            print(done.report)
        return list(bodies) + list(back)

    def _mark_swapped(self, idx, prepared, npcs=None):
        """Stage the new costume files (and NPC models) as edits, so Build
        Disc ships this DAT/IDX, and flag the IMG - neither goes out otherwise.
        Overlays need nothing: a project's BIN folder always ships."""
        from formats.archive import repacker
        chunks = repacker.parse_idx_bytes(idx.read_bytes())
        trail = chunks[character_swap.SYSTEM_CHUNK]["trail_ranges"]
        marks = [(trail[slot][0], _tr('{0} (swapped body)').format(character_swap.COSTUMES[slot].name))
                 for slot in (prepared.models if prepared is not None else ())]
        for t in npcs or ():
            c = chunks[t.chunk]
            for fid, off in c["sdat_pointers"]:
                if fid == t.file_id:
                    marks.append((c["dat_start"] + off, f"{_tr(t.name)} (changed)"))
        for start, label in marks:
            item = self.address_item.get(start)
            entry = self._entry_of(item)
            if entry is None:
                continue
            self.pending_file_edits[entry["key"]] = dict(entry, data=self._entry_bytes(item), label=label)
            self._colour_address(start, "edited")
        self.img_dirty = True
        self._refresh_edit_status()
