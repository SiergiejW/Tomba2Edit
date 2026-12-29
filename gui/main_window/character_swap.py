"""Play as another character (game/characters/character_swap.py) from the main window."""

from pathlib import Path

from PyQt6.QtWidgets import QMessageBox

from game.builds import game_build
from game.characters import character_swap
from game.levels import texture_migrate
from gui.main_window.npcs import remap_project_state
from gui.i18n import tr as _tr
from game.characters import body_import, body_parts, costume_originals, costumes, npc_swap


class CharacterSwapMixin:
    def _swap_paths(self):
        if not self.dat_file:
            raise ValueError(_tr("Open a game or project first."))
        exe = getattr(self.mainexe_viewer, "exe_path", None)
        if not exe:
            raise ValueError(_tr("Playing as another character needs MAIN.EXE next to the game "
                                 "files."))
        if game_build.use(exe).demo:
            raise ValueError(
                _tr("Playing as another character needs a full version of the game, not a demo.")
            )
        cd = Path(self.dat_file).parent
        a0f = self.overlay_for_area(0x13)
        return dict(
            exe=Path(exe),
            dat=cd / "TOMBA2.DAT",
            idx=cd / "TOMBA2.IDX",
            img=cd / "TOMBA2.IMG",
            a0f=Path(a0f) if a0f else None,
        )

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
                _tr("read Tomba's, the costumes' and Tabby's original models and art"), ask=True
            )
        if not image:
            return None
        cached = getattr(self, "_swap_originals_cache", None)
        if cached and cached[0] == image:
            return cached[1]
        try:
            originals = costume_originals.Originals(image)
        except (OSError, costumes.SwapError) as error:
            print(f"Source disc unusable for originals: {error}")
            return None
        self._swap_originals_cache = (image, originals)
        return originals

    def open_tomba_animations(self):
        """Open Tomba's TANP (chunk 1 file 4) in the animation viewer and its
        Replace animation dialog, the model and skeleton picked as usual."""
        from PyQt6.QtCore import QTimer

        if not self.dat_file:
            QMessageBox.information(self, _tr("Animation"), _tr("Open a game or project first."))
            return
        from formats.archive import repacker

        address = None
        try:
            idx = Path(self.dat_file).with_suffix(".IDX").read_bytes()
            chunk = repacker.parse_idx_bytes(idx)[costumes.SYSTEM_CHUNK]
            offset = next(o for fid, o in chunk['sdat_pointers'] if fid == 4)  # runtime id 4: TANP
            address = chunk['dat_start'] + offset
        except (OSError, ValueError, IndexError, StopIteration):
            pass
        if address is None or not self.reveal_address(address):
            QMessageBox.warning(
                self,
                _tr("Animation"),
                _tr("Tomba's animation file (AREA_01, file 4) is not in the Indexed View."),
            )
            return

        def replace():
            viewer = self.anmp_viewer
            if viewer.replace_button.isEnabled():
                viewer._replace_animation()

        QTimer.singleShot(0, replace)

    def open_character_swap(self):
        from gui.dialogs.character_swap_dialog import CharacterSwapDialog

        try:
            self._swap_paths()
            # Work on the project's own files, never the source disc.
            if self._npc_materialize_session() is None:
                return
            paths = self._swap_paths()
            dat, idx = paths["dat"].read_bytes(), paths["idx"].read_bytes()
            exe = paths["exe"].read_bytes()
            originals = self.swap_originals(ask=False)
            current = body_parts.installed(exe, dat, idx, 0)
            current.name = _tr("Tomba slot as installed")
            sources = [current]
            # every retail costume rig, its model as the reference: from the
            # source disc once an install has replaced them here
            skeletons = (
                originals.skeletons() if originals is not None else costumes.costume_skeletons(exe, dat, idx)
            )
            if originals is not None and current.model != originals.costume_model(0):
                sources.append(originals.tomba())
            tabby = None
            if paths["a0f"] is not None and paths["a0f"].name.upper() == "A0F.BIN":
                try:
                    tabby = costume_originals.tabby(dat, idx, paths["a0f"].read_bytes())
                except costumes.SwapError as error:
                    print(f"Tabby unavailable here: {error}")
            if originals is not None and (
                tabby is None or tabby.model != originals.tabby().model or self._tabby_art_changed(originals)
            ):
                tabby = originals.tabby()
            if tabby is not None:
                sources.append(tabby)
                skeletons.append(costumes.skeleton_of(tabby))
            if current.bones != skeletons[0].bones:  # a swapped body's own rig
                skeletons.append(costumes.skeleton_of(current))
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
        reader = body_parts._vram_reader(paths["idx"].read_bytes(), paths["img"].read_bytes())
        here = bytes(vram_map.loaded_vram(shards, reader, 0x13))
        model = originals.model(0x13, 20)
        return bool(texture_migrate.verify(model, model, originals.area_vram(0x13), here)[1])

    def npc_targets_retail(self, originals):
        """Whether every Tabby target is identical to the retail disc."""
        paths = self._swap_paths()
        dat, idx = paths["dat"].read_bytes(), paths["idx"].read_bytes()
        from formats.archive import repacker

        chunks = repacker.parse_idx_bytes(idx)
        for t in npc_swap.TABBY_TARGETS:
            try:
                here = body_parts._trim(body_parts._chunk_file(dat, chunks, t.chunk, t.file_id))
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
        except Exception as error:  # cancelled or unreadable: open without them
            print(f"Character search: {error}")
            return [], []
        self._swap_catalogue_cache = (key, result)
        return result

    def install_character_swap(
        self,
        prepared,
        npc_source=None,
        npc_restore=False,
        npc_bodies=None,
        npc_back=(),
        details=body_import.DETAILS,
    ):
        """Write a prepared swap into the project and reopen it from there. `prepared` may be None
        when only other characters change.

            npc_source    a body that replaces Tabby wherever she is
            npc_restore   put Tabby back from the source disc
            npc_bodies    {NpcTarget: Source, or a function of texture detail that makes one},
                          bodies for other characters, at the finest of `details` that fits
            npc_back      targets put back as on the retail disc
        """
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
            bodies.update({t: npc_source for t in npc_swap.TABBY_TARGETS})
        back = list(npc_back) + (list(npc_swap.TABBY_TARGETS) if npc_restore else [])
        npcs = self._install_npc_swap(bodies, back, details) if bodies or back else None
        # Trail files moved; edit markers follow their files.
        state = remap_project_state(state, before_idx, idx.read_bytes())
        state["img_dirty"] = True
        manifest = self._npc_write_manifest(root, state)
        self._npc_reload_project(root, manifest, state, active)
        self._mark_swapped(idx, prepared, npcs)
        self.main_character.refresh()
        self._npc_write_manifest(root, self._translation_project_state())
        self.statusBar().showMessage(
            _tr("Character swap installed in the working project. Save the project to keep it."), 15000
        )

    def check_npc_bodies(self, bodies, details=body_import.DETAILS):
        """What installing `bodies` would do, as text; nothing is written."""
        from gui.dialogs.import_worker import run_import

        paths, overlays, originals = self._npc_files(bodies)
        done = run_import(self._npc_task(bodies, details, paths, overlays, originals), self, reporting=True)
        return done.report

    def _npc_files(self, targets, need_originals=False):
        """(paths, {overlay name: path}, originals or None) for changing `targets`."""
        paths = self._swap_paths()
        sop = getattr(self.bins_viewer.sop_viewer, "sop_path", None)
        overlays = {
            "SOP.BIN": sop,
            "A0F.BIN": self.overlay_for_area(0x13),
            "A0L.BIN": self.overlay_for_area(0x19),
        }
        needed = {t.overlay for t in targets}
        missing = [n for n in needed if not overlays.get(n)]
        if missing:
            raise ValueError(
                _tr('Changing those characters needs {0} in this project.').format(', '.join(sorted(missing)))
            )
        overlays = {n: Path(p) for n, p in overlays.items() if p}
        originals = self.swap_originals(ask=need_originals)
        if need_originals and originals is None:
            raise ValueError(_tr("Restoring characters needs the original disc image."))
        return paths, overlays, originals

    @staticmethod
    def _npc_task(bodies, details, paths, overlays, originals):
        """A run_import task preparing `bodies` at the finest detail that fits."""
        exe, dat, idx, img = paths["exe"], paths["dat"], paths["idx"], paths["img"]

        def task(progress, cancelled):
            def attempt(detail):
                if cancelled():
                    raise ValueError(_tr("Cancelled."))
                made = {t: b(detail) if callable(b) else b for t, b in bodies.items()}
                return npc_swap.prepare_npcs(
                    exe, dat, idx, img, overlays, made, progress=progress, originals=originals
                )

            if not any(callable(b) for b in bodies.values()):
                return attempt(None)
            done, detail = body_import.finest_fit(attempt, details, progress)
            done.report += "\n" + _tr('Texture detail: {0}.').format(detail)
            return done

        return task

    def _install_npc_swap(self, bodies, back=(), details=body_import.DETAILS):
        """character_swap.prepare_npcs for `bodies` {NpcTarget: Source or
        function of detail}, then restore_npcs for `back`, on the project's
        files as they are now, each committed. Returns the targets changed."""
        from gui.dialogs.import_worker import run_import

        paths, overlays, originals = self._npc_files(list(bodies) + list(back), need_originals=bool(back))
        dat, idx, img = paths["dat"], paths["idx"], paths["img"]
        for job in ("bodies", "back"):
            if not (bodies if job == "bodies" else back):
                continue

            if job == "bodies":
                task = self._npc_task(bodies, details, paths, overlays, originals)
            else:

                def task(progress, cancelled):
                    return npc_swap.restore_npcs(
                        dat, idx, img, overlays, originals, targets=list(back), progress=progress
                    )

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
        trail = chunks[costumes.SYSTEM_CHUNK]["trail_ranges"]
        marks = [
            (trail[slot][0], _tr('{0} (swapped body)').format(costumes.COSTUMES[slot].name))
            for slot in (prepared.models if prepared is not None else ())
        ]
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
