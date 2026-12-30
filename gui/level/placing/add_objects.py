"""Adding objects to a level: NPCs, signs, doors, save points, props and pickups."""

from pathlib import Path
from types import SimpleNamespace
import struct

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

from game.objects import placement as placement_module
from gui.i18n import tr as _tr
from gui.level.scene.axes import view_point
from gui.level.scene.constants import FIRST_AREA_CHUNK, SIGN_ASIDE


BESIDE = 300  # game units from the original to its duplicate


class AddObjectsMixin:
    """The add, copy and paste actions of the LevelEditorPanel."""

    def _choose_npc_model(self, title):
        from pathlib import Path
        from PyQt6.QtWidgets import QApplication
        from game.characters import new_npc, npc_resources

        scene = self.scene
        overlay = Path(scene.overlay_path).read_bytes()
        choices = npc_resources.registered_models(overlay)
        labels = [m.describe() + ' - registered' for m in choices]
        spawner = scene._scene_spawner()
        if spawner:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                handlers, _table, _pointer = new_npc.probe(scene, spawner)
                names = {h: scene.handler_name(h) for h in handlers}
                native = new_npc.model_choices(Path(self.exe_path).read_bytes(), overlay, handlers, names)
            finally:
                QApplication.restoreOverrideCursor()
            # Zippo's size in a conversation differs from the one set by his hidden initializer. His
            # registered recipe contains the full setup.
            from game.builds import game_build

            native = [m for m in native if m.handler != game_build.current().main(0x80071A3C)]
            choices.extend(native)
            labels.extend(m.describe() for m in native)
        host = self.window()
        more = _tr('More NPC models / import from IDX…')
        if hasattr(host, 'open_npc_catalogue'):
            labels.append(more)
        if not labels:
            raise ValueError(_tr('No reusable NPC models were found in this area.'))
        label, ok = QInputDialog.getItem(self, title, _tr('NPC model:'), labels, 0, False)
        if not ok:
            return None
        if label == more:
            if self.chunk in self.new_levels:
                raise ValueError(
                    _tr(
                        "Models from other areas can only be brought into the game's own levels. "
                        "Bring this one into the original, then duplicate it."
                    )
                )
            return host.open_npc_catalogue(self.chunk)
        return choices[labels.index(label)]

    def _change_npc_model(self):
        import struct
        from pathlib import Path
        from game.characters import new_npc

        instance = self._instance(self.viewer.selected)
        if instance is None or getattr(instance, 'native_scene_offset', None) is None:
            return
        record_at = instance.native_scene_offset
        try:
            if not self.apply_changes():
                return
            model = self._choose_npc_model(_tr('Change NPC model'))
            if model is None:
                return
            # Importing a recipe can rebuild the level and rebase its files.
            scene = self.scene
            overlay_path = scene.overlay_path
            overlay = Path(overlay_path).read_bytes()
            handler = struct.unpack_from('<I', overlay, record_at + 12)[0]
            if new_npc.is_generated(overlay, handler):
                overlay = new_npc.change_model(Path(self.exe_path).read_bytes(), overlay, handler, model)
                message = _tr("NPC model changed. Its custom event pages were kept.")
            else:
                answer = QMessageBox.question(
                    self,
                    _tr('Convert this story actor to a custom NPC?'),
                    _tr(
                        'Replace this actor with {0} at the same position?\n\nThe original native dialogue, quest behavior and spawn conditions will be replaced by a custom NPC with a new editable event page. Other actors using the original handler keep their behavior.'
                    ).format(model.name),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                overlay, handler, _variant = new_npc.replace_npc(overlay, record_at, model)
                message = _tr('Actor converted to a custom NPC. Open Events to edit its dialogue.')
            self._placement_files.update(self._write_placement_files({overlay_path: overlay}))
            self._scene_memory_cache.clear()
            self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())
            self.viewer.show_status(message, done=True)
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't change the NPC model"), str(exc))

    def _add_npc(self, point):
        """Drop a new NPC: pick one of the area's models, write its handler
        and scene record into the overlay (game/characters/new_npc.py), reload."""
        import struct
        from pathlib import Path
        from PyQt6.QtWidgets import QApplication
        from game.characters import new_npc

        scene = self.scene
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New NPCs go in the Area view, not inside a room."))
            if not scene.overlay_path:
                raise ValueError(_tr("This area has no overlay."))
            if not self.apply_changes():
                return
            model = self._choose_npc_model('New NPC')
            if model is None:
                return
            # The IDX catalogue can import resources and rebuild this scene.
            scene = self.scene
            overlay_path = scene.overlay_path
            exe = Path(self.exe_path).read_bytes()
            overlay = Path(overlay_path).read_bytes()
            spawner = scene._scene_spawner()
            if not spawner:
                raise ValueError(_tr("This area's scene spawner was not found."))
            self.viewer.show_status(_tr("Reading the area's NPC models..."))
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                handlers, table, pointer = new_npc.probe(scene, spawner)
            finally:
                QApplication.restoreOverrideCursor()
            if table is None:
                raise ValueError(_tr("This area's scene record lists were not found."))
            pos, _plane = scene.pickup_position(point, 0, snap_ground=True, view=None)
            position = view_point(pos)
            template = next(
                (
                    r
                    for r in new_npc.read_list(overlay, pointer)
                    if struct.unpack_from("<I", r, 12)[0] == model.handler
                ),
                None,
            )
            overlay, handler, variant = new_npc.add_npc(
                overlay, table - new_npc.BASE, 0, model, position, template=template
            )
            self._placement_files.update(self._write_placement_files({overlay_path: overlay}))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            self.viewer.status.settle()
            QMessageBox.information(self, _tr("Couldn't place an NPC"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())
        self.viewer.show_status(
            _tr('NPC added (variant {0}); select it and open Events to edit its talk.').format(variant),
            done=True,
        )

    def _copyable(self, instance):
        """Whether the area's own lists hold a record to copy for `instance`, pickups aside."""
        return (
            instance is not None
            and instance.scene is None
            and instance.flip is None
            and not (instance.warp_destinations and instance.warp_destinations[0][0] in ('post', 'level'))
            and (instance.placement is not None or getattr(instance, "native_scene_offset", None) is not None)
        )

    def _template_objects(self):
        """[(record, bytes, table offset), ...] a new level can copy from its source level."""
        from game.levels import new_levels

        path = self.overlay_for_area(self.native_chunk)
        if self.chunk not in self.new_levels or self.chunk == self.linked_clone or not path:
            return []
        return new_levels.from_template(
            *(Path(p).read_bytes() for p in (self.scene.overlay_path, self.exe_path, path, self.main_path))
        )

    def _choose_copy(self, category):
        """The object to copy: the selected one for "copy", else picked from a list."""
        selected = self._instance(self.viewer.selected)
        if category == "copy" and self._copyable(selected):
            return selected
        overlay = Path(self.scene.overlay_path).read_bytes()
        choices = {}
        for instance in self.scene.instances:
            if not self._copyable(instance):
                continue
            record = instance.placement
            if record is not None:
                key = record.handler, record.kind, record.slot
            else:
                at = instance.native_scene_offset
                key = overlay[at : at + 4] + overlay[at + 12 : at + 16]
            choices.setdefault(key, [instance, 0])[1] += 1
        for record, data, table in self._template_objects():
            key = record.handler, record.kind, record.slot
            if key not in choices:
                called = self.scene.file_named(self.scene.bindings.get(record.key()))
                record.offset = table
                choices[key] = [
                    SimpleNamespace(
                        label=f"{record.name()} {called}".strip(), placement=record, template=data
                    ),
                    1,
                ]
        if not choices:
            raise ValueError(_tr("This area has no object of this kind to copy."))
        names = {
            f"{n}. {i.label}" + (f"   (x{count})" if count > 1 else ""): i
            for n, (i, count) in enumerate(sorted(choices.values(), key=lambda c: c[0].label), 1)
        }
        name, ok = QInputDialog.getItem(
            self, _tr("Copy an object"), _tr("Another one of:"), list(names), 0, False
        )
        return names[name] if ok else None

    def _duplicate(self, index=None, point=None):
        """Ctrl+D and right-click Duplicate: a copy of the selected objects beside them."""
        from gui.level import clipboard

        kept = self._clip
        try:
            if point is None and (first := next(iter(self._picked(index)), None)) is not None:
                # Along Tomba's path, so that the copies stand on the same floor.
                dx, dz = self.scene.collision_direction(first) or (1.0, 0.0)
                foot = clipboard.foot(self.scene, first)
                point = foot[0] + dz * BESIDE, foot[1], foot[2] + dx * BESIDE  # the view's axes
            if self._copy(index):
                self._paste(point, level=True)
        finally:
            self._clip = kept

    def _copy(self, index=None):
        """Ctrl+C: the selected objects, to paste here or in another level. Whether they were copied."""
        from gui.level import clipboard

        if self.scene is None:
            return False
        self._clip = None
        try:
            if getattr(self, "_loading", False):
                raise ValueError(_tr("Wait until the level has finished loading."))
            self._clip, skipped = clipboard.take_all(self, self._picked(index))
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't copy this"), str(exc))
            return False
        if len(self._clip) == 1 and not skipped:
            said = _tr("Copied {0}. Ctrl+V pastes it at the cursor.").format(self._clip[0].label)
        else:
            said = _tr("Copied {0} objects. Ctrl+V pastes them at the cursor.").format(len(self._clip))
            if skipped:
                said += " " + _tr("{0} cannot be copied.").format(skipped)
        self.viewer.show_status(said, done=True)
        return True

    def _paste(self, point=None, level=False):
        """Ctrl+V: what was copied, under the cursor or in the middle of the view."""
        from PyQt6.QtGui import QCursor
        from gui.level import clipboard

        if self.scene is None:
            return
        try:
            if self._clip is None:
                raise ValueError(_tr("Nothing has been copied yet. Select an object and press Ctrl+C."))
            if getattr(self, "_loading", False):
                raise ValueError(_tr("Wait until the level has finished loading."))
            if not self.viewer.edit_mode:
                raise ValueError(_tr("Turn on Edit mode first."))
            if point is None:
                at = self.viewer.mapFromGlobal(QCursor.pos())
                at = at if self.viewer.rect().contains(at) else self.viewer.rect().center()
                point = self.viewer.placement_point(at.x(), at.y())
            if point is None:
                raise ValueError(_tr("It cannot be placed there."))
            done = clipboard.put_all(self, self._clip, tuple(point), level)
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't paste this"), str(exc))
            return
        if done:
            several = len(self._clip)
            self.viewer.show_status(
                _tr('Pasted {0}.').format(self._clip[0].label)
                if several == 1
                else _tr("Pasted {0} objects.").format(several),
                done=True,
            )

    def _delete(self, index=None):
        """Del: the selected object leaves the level - see gui/level/deletion.py."""
        from gui.level import deletion

        if self.scene is None:
            return
        try:
            if getattr(self, "_loading", False):
                self.viewer.show_status(_tr("Wait until the level has finished loading."))
                return
            if not self.viewer.edit_mode:
                raise ValueError(_tr("Turn on Edit mode first."))
            picked = self._picked(index) or [None]
            said = deletion.delete(self, picked[0]) if len(picked) == 1 else deletion.delete_all(self, picked)
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't delete this"), str(exc))
            return
        if said:
            self.viewer.show_status(said, done=True)

    def _add_copy(self, category, point, source=None):
        """Drop another of one of the area's objects - see game/objects/object_copy.py."""
        from game.characters import new_npc
        from game.objects import object_copy

        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            source = source or self._choose_copy(category)
            if source is None:
                return
            scene = self.scene
            overlay_path = scene.overlay_path
            overlay = Path(overlay_path).read_bytes()
            position = view_point(scene.pickup_position(point, 0, snap_ground=True, view=None)[0])
            files = {}
            if source.placement is not None:
                exe = Path(self.exe_path).read_bytes()
                overlay, exe = object_copy.copy_placement(
                    overlay, exe, source.placement.offset, position, record=getattr(source, 'template', None)
                )
                files[self.exe_path] = exe
            else:
                spawner = scene._scene_spawner()
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    _handlers, table, _pointer = new_npc.probe(scene, spawner)
                finally:
                    QApplication.restoreOverrideCursor()
                if table is None:
                    raise ValueError(_tr("This area's scene record lists were not found."))
                overlay = object_copy.copy_scene_record(
                    overlay, table - new_npc.BASE, source.native_scene_offset, position
                )
            files[overlay_path] = overlay
            self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr('Added another {0}.').format(source.label), done=True)

    def _add_sign(self, point):
        """A new signpost with the user's own text, or new text for the selected
        one that was made here - see game/objects/signs.py."""
        from game.objects import signs

        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            scene = self.scene
            overlay = Path(scene.overlay_path).read_bytes()
            selected = self._instance(self.viewer.selected)
            record = getattr(selected, "placement", None)
            old = None if record is None else signs.custom_text(overlay, record.handler)
            sources = [
                p
                for p in scene.placements
                if p.handler == signs.HANDLER or signs.custom_text(overlay, p.handler) is not None
            ]
            like = sources[0].offset if sources else None
            data = None
            if not sources:
                like, data = next(
                    (
                        (table, data)
                        for record, data, table in self._template_objects()
                        if record.handler == signs.HANDLER
                    ),
                    (None, None),
                )
            if old is None and like is None:
                raise ValueError(_tr("This area has no signpost, which is needed as the base of "
                                     "a new one."))
            text, ok = QInputDialog.getMultiLineText(
                self, _tr("Signpost text"), _tr("What the signpost says:"), old or ""
            )
            if not ok:
                return
            files = {}
            if old is not None:
                files[scene.overlay_path] = signs.set_text(overlay, record.handler, text)
            else:
                position = scene.beside(point, SIGN_ASIDE)
                files[scene.overlay_path], files[self.exe_path] = signs.add_sign(
                    overlay, Path(self.exe_path).read_bytes(), like, position, text, data
                )
            self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the signpost"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr("Signpost text saved."), done=True)

    def _add_house(self, category, point):
        """Drop a door that leads somewhere, the shrinking tunnel or a machine - see door_editor.py, machine_editor.py."""
        from game.objects import machines
        from gui.level.placing import door_editor, machine_editor

        try:
            if category in machines.KEYS:
                machine_editor.add(self, category, point)
            elif category == 'tunnel':
                door_editor.add_tunnel(self, point)
            else:
                door_editor.add(self, category, point)
        except (ValueError, OSError) as exc:
            self._door_first = None
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))

    def _add_save(self, point):
        """Another copy of the area's save point. The game saves Tomba's position and not the save
        point's.
        """
        from game.objects import object_copy, save_points
        from gui.level import clipboard

        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            scene = self.scene
            points = [p for p in scene.placements if save_points.is_save(scene.overlay_data, p.handler)]
            near = min(
                points,
                key=lambda p: sum((a - b) ** 2 for a, b in zip(p.position, view_point(point))),
                default=None,
            )
            data = (
                None
                if near is None
                else bytearray(
                    Path(scene.overlay_path).read_bytes()[
                        near.offset : near.offset + placement_module.RECORD_SIZE
                    ]
                )
            )
            data = data or next(
                (
                    bytearray(data)
                    for record, data, _table in self._template_objects()
                    if save_points.HANDLER and record.handler == save_points.HANDLER
                ),
                None,
            )
            if data is None:
                raise ValueError(_tr("This area has no save point to copy."))
            position = scene.beside(point, SIGN_ASIDE)
            if scene.planes:
                struct.pack_into("<h", data, 10, round((scene.path_at(point)[2] + 180) % 360 - 180))
            overlay, exe = object_copy.copy_placement(
                Path(scene.overlay_path).read_bytes(),
                Path(self.exe_path).read_bytes(),
                clipboard.table_near(self, position),
                position,
                record=bytes(data),
            )
            self._placement_files.update(
                self._write_placement_files({scene.overlay_path: overlay, self.exe_path: exe})
            )
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr("Save point added."), done=True)

    def _add_prop(self, point):
        """Stand any model of the area there - see game/objects/props.py."""
        from game.objects import props
        from gui.level import clipboard
        from gui.level.placing import own_prop
        from gui.level.placing.prop_dialog import PropDialog

        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path:
                raise ValueError(_tr("This area has no overlay."))
            shelf, levels = self._model_shelf()
            dialog = PropDialog(self.scene, self.viewer.vram_raw_bytes, self, shelf, levels)
            if not dialog.exec() or not self.apply_changes():
                return
            scene = self.scene
            position = clipboard.ground(scene, point)
            place = lambda source: props.add(
                Path(scene.overlay_path).read_bytes(),
                Path(self.exe_path).read_bytes(),
                clipboard.table_near(self, position),
                position,
                props.Prop(*source, 1.0, (0.0, 0.0, 0.0)),
            )
            place((0, 0))  # is there room for one more?
            staged = dict(self.window().pending_file_edits)
            if dialog.file:
                source = own_prop.from_file(self, dialog.file, view_point(position))
                if source is None:
                    return
            else:
                source = (
                    dialog.source()
                    if dialog.page() is None
                    else own_prop.of_level(self, dialog.page(), dialog.source()[1])
                )
            brought = self.window().pending_file_edits != staged
            overlay, exe, handler, slot = place(source)
            self._placement_files.update(
                self._write_placement_files({scene.overlay_path: overlay, self.exe_path: exe})
            )
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))
            return
        self._select_when_loaded = (handler, slot)
        if brought:
            from gui.level.placing import new_level

            new_level._rewrite(self, lambda _files: {}, self.chunk, _tr("Couldn't add the object"))
        else:
            self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(
            _tr("Prop added. Its angle, size and model can be changed in Selected."), done=True
        )

    def _model_shelf(self):
        """(bring_model.Shelf, [(name, page), ...] of the levels with models to take); (None, []) where none can be added."""
        from game.builds import game_build
        from gui.level.placing.bring_model import Shelf

        if game_build.current().demo:
            return None, []
        shelf = Shelf(self)
        try:
            own = shelf.pages(self.chunk)
        except ValueError:
            return None, []
        return shelf, [
            (name.replace('\n', ' · '), chunk)
            for (chunk, version), name in self.levels.items()
            if version != 2 and chunk not in own and shelf.pack(chunk)[1]
        ]

    def _sign_source(self, scene):
        """(offset, record bytes or None) of a signpost to model a warp post on."""
        from game.objects import signs

        source = next(((p.offset, None) for p in scene.placements if p.handler == signs.HANDLER), None)
        source = source or next(
            (
                (table, data)
                for record, data, table in self._template_objects()
                if record.handler == signs.HANDLER
            ),
            None,
        )
        if source is None:
            raise ValueError(_tr("This area has no signpost, which is needed as the base of a "
                                 "warp post."))
        return source

    def _warp_levels(self):
        """[(name, (chunk, version)), ...] a post in this level can lead to."""
        from game.objects import warp_posts

        own = self.scene.overlay_path
        return [
            (name.replace('\n', ' · '), key)
            for key, name in self.levels.items()
            if self._area_of(key[0]) in range(warp_posts.AREAS)
            and key[0] != self.linked_clone
            and self.overlay_for_area(key[0]) not in (None, own)
        ]

    def _add_warp(self, point):
        """Two drops make a pair of linked warp posts - see game/objects/warp_posts.py."""
        from game.objects import warp_posts
        from gui.level.placing import warp_editor

        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            scene = self.scene
            if scene.area_index >= warp_posts.AREAS:
                raise ValueError(_tr("Warp posts only work in the nine main areas."))
            source, data = self._sign_source(scene)
            spot = (scene.beside(point, SIGN_ASIDE), scene.path_at(point)[1])
            first = self._warp_first
            if first is not None and first.far and first.chunk != self.chunk:
                self._link_levels(first, spot, source, data)
                self._warp_first = None
            elif first is None or first.far:
                kind = warp_editor.ask_kind(self, self._warp_levels())
                if kind is None:
                    self._warp_first = None
                    return
                self._warp_first = SimpleNamespace(
                    chunk=self.chunk,
                    version=self.level_version,
                    spot=spot,
                    source=source,
                    data=data,
                    far=kind != 'here',
                )
                if kind != 'here':
                    self.load_area(kind[0], version=kind[1], keep_view=None)
                    return
                self.viewer.show_status(
                    _tr("First warp post placed. Now drop Warp pair at the destination."), done=True
                )
                return
            else:
                self._warp_first = None
                spots = warp_editor.posts(self, scene, (first.spot[0], spot[0]))
                if not spots:
                    return
                original = Path(scene.overlay_path).read_bytes()
                previous = Path(self.exe_path).read_bytes()
                overlay, exe = warp_posts.add_pair(original, previous, source, *spots, record=data)
                files = {scene.overlay_path: overlay, self.exe_path: exe}
                from game.levels import town_clone

                if (
                    previous != exe
                    and town_clone.side(original) is not None
                    and scene.area_index == town_clone.template_area(original)
                ):
                    sibling = self.overlay_for_area(
                        4 + scene.area_index if town_clone.side(original) else town_clone.CHUNK
                    )
                    if not sibling:
                        raise ValueError(_tr('The linked clone could not be loaded.'))
                    files[sibling] = warp_posts.mirror_table_move(Path(sibling).read_bytes(), previous, exe)
                self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the warp posts"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr("Added a pair of warp posts."), done=True)

    def _landing(self, overlay_path, area, spot):
        """The arrival whose section contains a post at `spot` (position, plane)."""
        from game.levels import level_files
        from game.objects import warps
        from game.playtest.level_run import outdoor_arrival

        exe = Path(level_files.exe_for(self.main_path, overlay_path)).read_bytes()
        return outdoor_arrival(warps.spawns(exe, area), area, spot[0], spot[1])

    def _link_levels(self, first, spot, source, data):
        """One post in each of two levels, each leading to the other."""
        from game.levels import level_files, new_levels, town_clone
        from game.objects import placement, signs, warp_posts

        far, near = self.overlay_for_area(first.chunk), self.scene.overlay_path
        if far is None or far == near:
            raise ValueError(_tr("Both levels share the same objects. Choose a different one."))
        main = self.main_path
        before = {path: Path(path).read_bytes() for path in (far, near, main)}
        if any(town_clone.side(before[path]) is not None for path in (far, near)):
            raise ValueError(_tr("A linked clone's levels can't have posts to other levels."))
        # The first level may have changed since its post was set.
        found = next((r.offset for r in placement.records(before[far]) if r.handler == signs.HANDLER), None)
        ends = [
            (
                far,
                first.spot,
                *((found, None) if found is not None else (first.source, first.data)),
                first.chunk,
            ),
            (near, spot, source, data, self.chunk),
        ]
        links = []
        for path, at, _source, _data, chunk in ends:
            area = self._area_of(chunk)
            links.append(
                warp_posts.Link(
                    area,
                    self._landing(path, area, at),
                    chunk if chunk in self.new_levels else 0,
                    warp_posts.free_handler(before[path]),
                )
            )
        try:
            if new_levels.installed(before[main]):
                self._placement_files.update(
                    self._write_placement_files({main: new_levels.install(before[main])})
                )
            for n, (path, at, like, record, _chunk) in enumerate(ends):
                exe = level_files.exe_for(main, path)
                overlay, changed = warp_posts.add_link(
                    Path(path).read_bytes(),
                    Path(exe).read_bytes(),
                    like,
                    at[0],
                    links[1 - n],
                    ends[1 - n][1],
                    record,
                )
                self._placement_files.update(self._write_placement_files({path: overlay, exe: changed}))
        except (ValueError, OSError):
            self._placement_files.update(self._write_placement_files(before))
            raise

    def _aim_far_posts(self, overlay, plane_of):
        """{path: bytes} of other levels whose posts lead to one that moved here."""
        from game.objects import warp_posts

        files = {}
        for instance in self.scene.instances:
            if instance.door is not None and instance.follow is None:
                self._aim_far_door(overlay, instance, files)
        for record in self.scene.placements:
            far = warp_posts.link(overlay, record.handler)
            if far is None:
                continue
            path = self.overlay_for_area(far.page or far.area + FIRST_AREA_CHUNK)
            if path is None:
                continue
            old = files.get(path) or Path(path).read_bytes()
            spot = record.position, plane_of(record.position)
            here = warp_posts.Link(
                self.scene.area_index,
                self._landing(self.scene.overlay_path, self.scene.area_index, spot),
                self.chunk if self.chunk in self.new_levels else 0,
                record.handler,
            )
            new = warp_posts.aim(old, far.handler, here, spot)
            if new != old:
                files[path] = new
        return files

    def _aim_far_door(self, overlay, instance, files):
        from game.objects import warp_doors

        record = instance.placement
        far = warp_doors.link(overlay, record.handler, record.slot)
        path = (
            None
            if far is None or far.area is None
            else self.overlay_for_area(far.page or far.area + FIRST_AREA_CHUNK)
        )
        if path is None:
            return
        old = files.get(path) or Path(path).read_bytes()
        back = warp_doors.link(old, far.handler, far.slot)
        area = self.scene.area_index
        if back is None or (back.handler, back.slot, back.area) != (record.handler, record.slot, area):
            return
        spot = self.scene.door_landing(instance)
        here = warp_doors.Link(
            record.handler,
            record.slot,
            area,
            self._landing(self.scene.overlay_path, area, spot),
            self.chunk if self.chunk in self.new_levels else 0,
        )
        new = warp_doors.aim(old, far.handler, far.slot, here, spot)
        if new != old:
            files[path] = new

    def _add_to_files(self, category, point):
        """What is written into the level's files, and read again from there."""
        from game.objects import machines

        if category == "npc":
            return self._add_npc(point)
        if category == "warp":
            return self._add_warp(point)
        if category == "sign":
            return self._add_sign(point)
        if category == "save":
            return self._add_save(point)
        if category in machines.KEYS or category == "tunnel" or category.endswith("_door"):
            return self._add_house(category, point)
        if category == "prop":
            return self._add_prop(point)
        if category == "copy":
            return self._add_copy(category, point)

    def _add_pickup(self, category, point):
        if self.scene is None or not self.viewer.edit_mode or getattr(self, "_loading", False):
            return
        from game.objects import machines

        if (
            category in ("npc", "warp", "sign", "save", "prop", "copy", "tunnel")
            or category in machines.KEYS
            or category.endswith("_door")
        ):
            with self.undo.files():
                return self._add_to_files(category, point)
        from game.objects import pickup_edit

        try:
            overlays = self._all_overlay_paths()
            reward = pickup_edit.default_reward(category, self._catalog())
            # The active scene can contain unsaved additions, so it also
            # participates in native persistence-bit allocation.
            record = pickup_edit.new_pickup(
                category,
                self.scene.pickups,
                self.exe_path,
                overlay_paths=overlays,
                table=self.scene.pickup_table_for_view(self.view_box.currentData()),
                overlay_path=self.scene.overlay_path,
                area=self.scene.area_index,
                reward=4 if reward >= 256 else reward,
            )
            old_instances = len(self.scene.instances)
            self.undo.remember()
            instance = self.scene.add_pickup(record, point=point, view=self.view_box.currentData())
            try:
                resolved = self._resolve_reward(reward)
                if record.chest:
                    record.config = (record.config & ~placement_module.CONTENTS_MASK) | resolved
                else:
                    record.reward = resolved
                self.scene.refresh_pickup(instance)
                self.pickups_fit()
            except (ValueError, OSError):
                self.scene.pickups.remove(record)
                del self.scene.instances[old_instances:]
                self.scene.__dict__.pop("_built_model", None)
                self.undo.forget_last()
                raise
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't place this object"), str(exc))
            return
        self._placement_dirty = True
        self._refresh_edited_scene(instance.index)
        self.viewer.show_status(_tr("Placed. Change its type or contents in Selected."), done=True)
