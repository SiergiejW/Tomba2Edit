"""Writing the changes made in the Level Editor into the project."""

from pathlib import Path
import functools
import json
import os
import struct

from PyQt6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from game.objects import placement as placement_module
from game.simulation import trolley_seeds
from gui.i18n import tr as _tr
from gui.level.scene.instance import instance_key
from gui.level.scene.axes import view_point
from gui.level.scene.constants import FIRST_AREA_CHUNK


class SavingMixin:
    """Saving in the LevelEditorPanel."""

    def pickups_fit(self):
        """Whether the game has memory for all pickups of the scene. Raises ValueError with the
        reason if not.
        """
        from game.objects import pickup_edit

        pickup_edit.stage_pickups(
            Path(self.scene.overlay_path).read_bytes(),
            Path(self.exe_path).read_bytes(),
            self.scene.pickups,
            self.scene.area_index,
        )

    def is_new(self, record):
        """Whether the level's files don't have that pickup yet."""
        from game.objects import pickup_edit

        return record.index >= pickup_edit.written(
            Path(self.scene.overlay_path).read_bytes(), Path(self.exe_path).read_bytes(), record.table
        )

    def take_off(self, record):
        """Take a pickup out of the scene that no file has yet; its label."""
        scene = self.scene
        gone = next(i for i in scene.instances if i.pickup is record)
        kept = [i for i in scene.instances if i is not gone and i.pickup_parent != gone.index]
        number = {i.index: n for n, i in enumerate(kept)}
        for n, instance in enumerate(kept):
            instance.index = n
            if instance.pickup_parent is not None:
                instance.pickup_parent = number.get(instance.pickup_parent)
        scene.instances[:] = kept
        scene.pickups[:] = [r for r in scene.pickups if r is not record]
        for other in scene.pickups:
            if other.table == record.table and other.index > record.index:
                other.index -= 1
        scene.__dict__.pop("_built_model", None)
        self._placement_dirty = True
        return gone.label

    def has_unsaved_changes(self):
        """Level edits that are not in a saved project yet. Staged files stay in _placement_files
        for the whole session, because Build ROM needs them, so they cannot be used for this
        check.
        """
        return bool(self._placement_dirty or self._placement_files != getattr(self, "_saved_files", {}))

    def mark_saved(self):
        self._saved_files = dict(self._placement_files)

    def unsaved_summary(self):
        """'' or a phrase naming the unsaved level files, for a prompt."""
        if not self.has_unsaved_changes():
            return ""
        saved = getattr(self, "_saved_files", {})
        names = sorted(n for n, data in self._placement_files.items() if saved.get(n) != data)
        if self._placement_dirty:
            return _tr("unapplied changes to the current level")
        return _tr('{0} edited level file(s) ({1}{2})').format(
            len(names), ', '.join(names[:4]), '...' if len(names) > 4 else ''
        )

    def _repair_moved_seeds(self):
        """Have the game look for the trolley race's seeds a project moved before it could."""
        path = next(
            (p for p in self._all_overlay_paths() if Path(p).name.upper() == trolley_seeds.IMAGE + ".BIN"),
            None,
        )
        if path is None or not self.exe_path or not os.path.isfile(self.exe_path):
            return
        from game.builds import game_build

        try:
            game_build.use(self.exe_path)
            before = Path(path).read_bytes()
            after = trolley_seeds.refresh(before)
            if after != before:
                self._placement_files.update(self._write_placement_files({path: after}))
        except (ValueError, OSError, struct.error):
            return

    def _repair_legacy_pickups(self):
        """Move a project saved with the first, crashing item layout into
        the free RAM window (game/objects/pickup_edit.py)."""
        if not self.exe_path or not os.path.isfile(self.exe_path):
            return
        from game.objects import pickup_edit

        overlays, read = self._all_overlay_paths(), functools.lru_cache(None)(Path.read_bytes)
        try:
            files = pickup_edit.repair_legacy_layout(self.exe_path, overlays, read)
            if files:
                self._placement_files.update(self._write_placement_files(files))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(
                self,
                _tr("Item placements need attention"),
                _tr(
                    "This project's added items use an old layout that crashes the game, and it couldn't be repaired automatically:\n\n{0}"
                ).format(exc),
            )
            return
        if not files:
            # Older custom tables drew every added item with the shared icon;
            # give it the area's own ground sprite where the area has one.
            try:
                art = pickup_edit.refresh_custom_presentation(self.exe_path, overlays, read)
                if art:
                    self._placement_files.update(self._write_placement_files(art))
            except (ValueError, OSError):
                return
            return
        QMessageBox.information(
            self,
            _tr("Item placements repaired"),
            _tr(
                "This project's added items were stored in RAM the game also uses, which made "
                "levels crash while loading. They have been moved to free memory, and all of "
                "them were kept.\n\nSave the project and rebuild the ROM to use the fix."
            ),
        )

    def _all_overlay_paths(self):
        return list(
            dict.fromkeys(
                filter(
                    None,
                    (
                        self.overlay_for_area(chunk)
                        for chunk in (
                            *range(FIRST_AREA_CHUNK, FIRST_AREA_CHUNK + placement_module.AREA_COUNT),
                            *self.new_levels,
                        )
                    ),
                )
            )
        )

    @staticmethod
    def _write_placement_files(files):
        """Stage every file first and restore originals if a replace fails.
        Returns {name: bytes} as written, for _placement_files."""
        import tempfile
        from game.levels import level_files

        files = level_files.shared(files)
        staged, committed = [], []
        try:
            for path, data in files.items():
                with open(path, "rb") as source:
                    old = source.read()
                with tempfile.NamedTemporaryFile(
                    dir=os.path.dirname(path), prefix=".placement-", delete=False
                ) as output:
                    output.write(data)
                    staged.append((path, output.name, old))
            for path, temporary, old in staged:
                os.replace(temporary, path)
                committed.append((path, old))
        except OSError:
            for path, old in committed:
                with open(path, "wb") as output:
                    output.write(old)
            raise
        finally:
            for path, temporary, old in staged:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return {level_files.key(path): bytes(data) for path, data in files.items()}

    def _resolve_reward(self, reward):
        """Virtual inventory choices become native selectors in a saved bundle."""
        if reward < 256:
            return reward
        from game.objects import pickup_edit
        from formats.sprites import pickup_art

        bundle = pickup_edit.ensure_custom_rewards(
            self.exe_path, self._all_overlay_paths(), item_ids=(reward - 256,)
        )
        self._placement_files.update(self._write_placement_files(bundle.files))
        with open(self.scene.overlay_path, "rb") as source:
            self.scene.overlay_data = source.read()
        self.scene.reward_art = pickup_art.reward_art(
            self.exe_path, overlay=self.scene.overlay_data, area=self.scene.area_index
        )
        self._scene_memory_cache.clear()
        return bundle.item_rewards[reward - 256]

    def disc_replacements(self):
        """Current staged files, including edits restored from a project."""
        from game.levels import level_files

        # A new level's own files are inside TOMBA2.DAT.
        replacements = {name: data for name, data in self._placement_files.items() if '/' not in name}
        # Folder projects hold the full overlay files; their source image
        # still has the unedited originals. Include those files on rebuild.
        if self.dat_path:
            for root in (os.path.dirname(self.dat_path), os.path.dirname(os.path.dirname(self.dat_path))):
                folder = os.path.join(root, "BIN")
                if os.path.isdir(folder):
                    for name in os.listdir(folder):
                        path = os.path.join(folder, name)
                        if name.upper().endswith(".BIN") and os.path.isfile(path):
                            with open(path, "rb") as source:
                                replacements[name] = source.read()
        main = level_files.main_of(self.exe_path)
        if main and os.path.isfile(main):
            with open(main, "rb") as source:
                replacements["MAIN.EXE"] = source.read()
        return replacements

    def apply_changes(self, announce=False):
        """Stage native records before an area switch, project save or export."""
        # A playing event preview has moved an NPC on screen only; put it
        # back before anything reads positions to write them.
        self.stop_event_preview()
        if not self._placement_dirty or self.scene is None:
            return True
        from game.objects import pickup_edit

        try:
            overlay_path = self.scene.overlay_path
            with open(overlay_path, "rb") as source:
                old_overlay = source.read()
            with open(self.exe_path, "rb") as source:
                old_exe = source.read()
            overlay = placement_module.patch(old_overlay, self.scene.placements)
            import struct

            native = bytearray(overlay)
            for instance in self.scene.instances:
                offset = getattr(instance, 'native_scene_offset', None)
                if offset is None:
                    continue
                if offset < 0 or offset + 16 > len(native):
                    raise ValueError(_tr('Scene placement offset is outside the area file.'))
                expected = getattr(self.scene, 'event_handlers', {}).get(instance.index)
                if expected is not None and struct.unpack_from('<I', native, offset + 12)[0] != expected:
                    raise ValueError(
                        _tr('The NPC scene binding changed. Reload the area before applying its position.')
                    )
                struct.pack_into(
                    '<hhh',
                    native,
                    offset + 4,
                    *(int(round(v)) - s for v, s in zip(instance.game_position, instance.scene_shift)),
                )
            from game.characters import new_npc

            native = self._stage_seeds(bytearray(new_npc.follow_sections(old_overlay, bytes(native))))
            from game.objects import machines, object_copy, props, warp_doors, warp_posts

            plane_of = lambda at: self.scene.pickup_position(view_point(at), 0, view=None)[1]
            overlay = warp_posts.refresh(bytes(native), self.scene.placements, plane_of)
            overlay = machines.refresh(
                props.refresh(overlay, self.scene.instances), self.scene.instances, plane_of
            )
            overlay = warp_doors.refresh(overlay, self.scene.instances, self.scene.door_landing)
            aimed = self._aim_far_posts(overlay, plane_of)
            dropped = []
            while True:
                try:
                    staged = pickup_edit.stage_pickups(
                        overlay, old_exe, self.scene.pickups, self.scene.area_index
                    )
                    break
                except pickup_edit.NoRoom as exc:  # what doesn't fit must not keep the rest from being saved
                    fresh = [r for r in self.scene.pickups if r.table == exc.table and self.is_new(r)]
                    if not fresh or self.quiet_errors is not None:
                        raise
                    dropped += [self.take_off(r) for r in fresh]
                    said = str(exc)
            if dropped:
                self.undo.clear()
                self._refresh_edited_scene(None)
                QMessageBox.warning(
                    self,
                    _tr("Couldn't place this object"),
                    _tr("These new items were removed again, because there is not enough memory "
                        "for them: {0}.").format(
                        ", ".join(dropped)
                    )
                    + "\n\n"
                    + said,
                )
            overlay, exe, records = staged
            self._placement_files.update(
                self._write_placement_files({overlay_path: overlay, self.exe_path: exe, **aimed})
            )
            updated = {(r.table, r.index): r for r in records}
            for before in self.scene.pickups:
                before.__dict__.update(updated[before.table, before.index].__dict__)
            self.scene.overlay_data = overlay
            moved = object_copy.moved_records(old_overlay, old_exe, exe, self.scene.area_index)
            for record in self.scene.placements if moved else ():
                record.offset = moved.get(record.offset, record.offset)
            self._placement_dirty = False
            if moved:  # the snapshots name the old places
                self.undo.keep(self.undo.settled())
            self._scene_memory_cache.clear()
            if announce:
                self.viewer.show_status(
                    _tr("Level changes applied. Save Project or Build ROM to keep them."), done=True
                )
        except (ValueError, OSError) as exc:
            if self.quiet_errors is not None:  # an autosave: nobody asked for it, so no message
                self.quiet_errors.append(str(exc))
                return False
            QMessageBox.critical(self, _tr("Couldn't apply level changes"), str(exc))
            return False
        return True

    def _stage_seeds(self, overlay):
        """A03's seed table with every moved Seed of Strength solved onto the
        track; an untouched seed keeps its record byte for byte."""
        track = getattr(self.scene, "trolley_track", None)
        seeds = {i.seed[0]: i for i in self.scene.instances if i.seed is not None}
        if not seeds or not track:
            return overlay
        records = trolley_seeds.read(overlay)
        for number, instance in seeds.items():
            node, offset = records[number]
            at = tuple(int(round(v)) for v in instance.game_position)
            if trolley_seeds.position(track, node, offset) != at:
                records[number] = trolley_seeds.solve(track, at)
        return bytearray(trolley_seeds.write(overlay, records))

    def _keep_models(self):
        """Write the objects' models into data/labels/placements.json.

        Read from the instances and not from `bindings`, because the combo box changes the
        instances.
        """
        if self.scene is None or not self.scene.overlay_path:
            QMessageBox.information(
                self,
                _tr("Nothing to keep"),
                _tr("This area has no overlay, so there are no objects whose models could be "
                    "saved."),
            )
            return
        for instance in self.scene.instances:
            key = instance_key(instance)
            if key is not None:
                self.scene.bindings[key] = instance.sources
        if self._store_bindings():
            name = os.path.basename(self.scene.overlay_path)
            QMessageBox.information(
                self,
                _tr("Kept"),
                _tr('{0} correction(s) for this area are now in data/labels/placements.json.').format(
                    len(placement_module.load_bindings(name, section=placement_module.CORRECTED))
                ),
            )

    def _store_bindings(self):
        """Write this area's models to data/labels/placements.json without changing other areas.
        True if it was written.

        Only models that differ from the code's result are saved, so the file is a list of manual
        corrections.
        """
        name = os.path.basename(self.scene.overlay_path)
        code = getattr(self.scene, "code_bindings", {}) or {}
        path = placement_module.bindings_path()
        corrections = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                for overlay in json.load(f).get(placement_module.CORRECTED) or {}:
                    corrections[overlay] = placement_module.load_bindings(
                        overlay, section=placement_module.CORRECTED
                    )
        except (OSError, ValueError):
            pass
        # One model per record, as in the file. A record that still has several models from the code
        # was not corrected, so it is not written.
        corrections[name] = {
            key: models[0]
            for key, models in self.scene.bindings.items()
            if len(models or ()) == 1 and tuple(code.get(key, ())) != tuple(models)
        }
        try:
            placement_module.save_bindings(corrections, section=placement_module.CORRECTED)
        except OSError as e:
            QMessageBox.warning(
                self,
                _tr("Couldn't write that"),
                _tr("data/labels/placements.json could not be saved:\n\n{0}").format(e),
            )
            return False
        return True

    def _name_model(self):
        """Put a name on what the selected object is drawn with."""
        instance = self._instance(self.viewer.selected)
        if instance is None or not instance.sources:
            QMessageBox.information(
                self,
                _tr("Nothing to name"),
                _tr("Select an object with a model first. A marker has no model to name."),
            )
            return
        file_id, group = instance.sources[0]
        whole = len({f for f, _g in instance.sources}) == 1 and len(instance.sources) > 1
        key = str(file_id) if whole else f"{file_id}:{group}"
        what = (
            _tr('every part of id {0}').format(file_id)
            if whole
            else _tr('id {0} group {1}').format(file_id, group)
        )
        names = placement_module.load_model_names()
        text, ok = QInputDialog.getText(
            self, _tr("Name this model"), _tr('What is {0}?').format(what), text=names.get(key, "")
        )
        if not ok:
            return
        text = text.strip()
        if text:
            names[key] = text
        else:
            names.pop(key, None)
        placement_module.save_model_names(names)
        self.scene.model_names = names
        self._rebuild()

    def _save_overlay(self):
        if self.scene is None or not self.scene.overlay_path:
            QMessageBox.information(self, _tr("No overlay"), _tr("This area has no overlay to write."))
            return
        name = os.path.basename(self.scene.overlay_path)
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save the patched overlay"), name, _tr("Overlay (*.BIN);;All files (*)")
        )
        if not path:
            return
        if not self.apply_changes():
            return
        try:
            with open(self.scene.overlay_path, "rb") as f:
                data = f.read()
            with open(path, "wb") as f:
                f.write(data)
        except OSError as e:
            QMessageBox.critical(self, _tr("Couldn't write it"), str(e))
            return
        QMessageBox.information(
            self,
            _tr("Saved"),
            _tr(
                "Wrote {0} object record(s) and {1} pickup(s) to a copy of {2}. New pickup "
                "tables also need the changed MAIN.EXE. Use Save Project or Build ROM to write "
                "both."
            ).format(len(self.scene.placements), len(self.scene.pickups), name),
        )
