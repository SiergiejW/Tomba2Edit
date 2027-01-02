"""Loading a level into the Level Editor tab, stage by stage."""

from math import gcd
import os
import time

from PyQt6.QtCore import QTimer, Qt
import numpy as np

from formats.animation import clut_anim
from formats.animation.clut_animation import TICK_HZ
from formats.level_background import bgmp_render
from formats.level_background.bgmp_parser import PALETTE_STRIDE, load_bgmp
from game.objects import stopped_time
from game.playtest.level_run import NATIVE_STOPPED
from gui import i18n
from gui.i18n import tr as _tr
from gui.level.browser.list_rows import MAX_PHASES, ROLE
from gui.level.level_scene import LevelScene
from gui.level.scene.constants import BOTH, TIME_STOPPED
from gui.level.scene.instance import instance_key
from gui.level.scene import addresses
from gui.level.scene.axes import view_point
from gui.level.scene.constants import PURIFIED_CHUNKS
from gui.level.scene.files import stopped_chunk


class LoadingMixin:
    """Loading of the LevelEditorPanel."""

    def _cancel_load(self):
        self._load_generation = getattr(self, "_load_generation", 0) + 1
        for loader in getattr(self, "_loaders", ()):
            loader.cancel()

    def load_area(self, chunk, version=None, *, keep_camera=False, keep_view=None):
        """Start a cancellable background load; the GUI remains navigable."""
        if self._load_held:  # several objects are being added: one load follows the last
            return
        if (
            not self.idx_path
            or not os.path.exists(self.idx_path)
            or not self.dat_path
            or not os.path.exists(self.dat_path)
        ):
            # No disc, or its files are missing: show a message.
            self.summary.setText(
                _tr(
                    "No disc is open for the Level Editor (TOMBA2.IDX / TOMBA2.DAT not found). "
                    "Open the disc or project again, then pick the area."
                )
            )
            return
        if version is None:
            made = self.new_levels.get(chunk)
            version = 2 if made and made.stopped else int(self.donor(chunk) in PURIFIED_CHUNKS)
            # Following a warp must not turn on an experimental state.
            carry = self.level_version == 2 and chunk - 4 in NATIVE_STOPPED
            if (self.chunk == chunk or carry) and (chunk, self.level_version) in self.levels:
                version = self.level_version
        if (chunk, version) not in self.levels:
            self.summary.setText(_tr('This version is missing from the project.'))
            return
        if not self.apply_changes():
            return
        self._close_events()
        self.undo.clear()
        from gui.level.loading.progressive_load import LevelLoad
        from PyQt6.QtWidgets import QApplication

        self._cancel_load()
        self._stop_cycling()
        self._sprite_timer.stop()
        # The first progressive snapshot intentionally contains only rooms
        # and markers.  It cannot yet list an interior's actors, so its Rooms
        # combo may temporarily fall back to Area.  Keep the user's requested
        # room separately until all later snapshots have had a chance to
        # provide it; never promote that temporary fallback into the request.
        self._requested_view = keep_view
        self._keep_view = keep_view
        # The area of the scene on screen, which can still be the last one just after a switch. With
        # time stopped the purified chunk's data is shown under the cursed area's key.
        data_chunk = self._stage_chunk = stopped_chunk(chunk) if version == 2 else chunk
        same = self.scene is not None and self.scene.chunk_index == data_chunk
        keep_camera = keep_camera and same
        # A Progress switch keeps the current scene and room until the new one is complete.
        self._hold_stages = keep_camera
        self.chunk = chunk
        self._last_test_run = None
        self.level_version = version
        self._show_level_name()
        self.progress_box.setVisible(version != 2)
        self.progress_label.setVisible(version != 2)
        if self._warp_first and not self._warp_first.far and self._warp_first.chunk != chunk:
            self._warp_first = None
        if self._door_first and not self._door_first.far and self._door_first.chunk != chunk:
            self._door_first = None
        self._loading = True
        self._stage_seen = self._hold_stages
        self._stage_keep_camera = keep_camera
        self._stage_overlay = self.overlay_for_area(chunk)
        self._stage_fast = self.viewer.edit_mode
        self._stage_progress = (
            TIME_STOPPED if version == 2 else BOTH if self._stage_fast else self.progress_box.currentData()
        )
        self._stage_started = time.perf_counter()
        generation = self._load_generation
        self._stage_language = i18n.language  # the worker's, too
        self.summary.setText(_tr('AREA_{0:02X}: loading room and background…').format(chunk))
        self.viewer.show_status(_tr('AREA_{0:02X}: loading room and background…').format(chunk))
        # Navigation, room filtering and selection remain available. Editing
        # starts once the authoritative result arrives, so a later stage can
        # never overwrite a user's model/position change.
        self.viewer.loading = True
        self.viewer.busy_ring.set_busy(True)
        self.palette.setEnabled(False)
        self.apply_button.setEnabled(False)
        for button in (self.keep_button, self.name_button, self.save_button, self.gif_button):
            button.setEnabled(False)
        for box in self.boxes.values():
            box.setEnabled(False)
        self.model_box.setEnabled(False)
        cached = self._scene_memory_cache.get(
            (data_chunk, self._stage_progress, self._stage_fast, i18n.language)
        )
        if cached is not None:
            QTimer.singleShot(0, lambda: self._accept_stage(generation, cached))
            return
        loader = LevelLoad(
            (
                self.dat_path,
                self.idx_path,
                data_chunk,
                self._stage_overlay,
                self.exe_path,
                self._stage_progress,
                self._stage_fast,
                getattr(self.scene, 'kept_as', None) if same else None,
            ),
            self,
        )
        if not hasattr(self, "_loaders"):
            self._loaders = []
        self._loaders.append(loader)
        loader.stage.connect(lambda payload, g=generation: self._accept_stage(g, payload))
        loader.status.connect(lambda text, g=generation: self._load_status(g, text))
        loader.failed.connect(lambda error, g=generation: self._load_failed(g, error))
        loader.finished.connect(lambda job=loader: self._release_loader(job))
        if not getattr(self, "_shutdown_hook", False):
            QApplication.instance().aboutToQuit.connect(self.shutdown_loaders)
            self._shutdown_hook = True
        loader.start()

    @staticmethod
    def _first_arrival(scene, level):
        """The arrival whose view opens the level; `level`: one the project adds, or None."""
        if level is not None:
            return min(level.arrivals) if level.arrivals else 0
        if getattr(scene, "progress", None) == TIME_STOPPED:
            return stopped_time.ENTRANCES.get(scene.area_index, 0)
        return 0

    def go_to(self, chunk, version=None, match=None, then=None):
        """Open a level, select its first object that match(instance) accepts, move the camera to it
        and call then()."""
        if self.chunk == chunk and version in (None, self.level_version) and self.scene and not self._loading:
            self._arrive(match, then)
            return
        self._go_when_loaded = chunk, match, then
        self.load_area(chunk, version)

    def look_at(self, point):
        """Move the camera to a point in game units."""
        self._fly(view_point(point), self._shot_at(point))

    def _arrive(self, match, then):
        found = next((i for i in self.scene.instances if match and match(i)), None)
        if found is not None:
            self.viewer.select(found.index)
            self.viewer.frame_selection()
        if then is not None and (found is not None or match is None):
            then()

    def _release_loader(self, loader):
        if loader in self._loaders:
            self._loaders.remove(loader)
        loader.deleteLater()

    def shutdown_loaders(self):
        """Stop the level-load workers and wait for their threads. Qt aborts the program if a
        running QThread is destroyed with the window. Called from closeEvent and aboutToQuit,
        whichever comes first.
        """
        self._cancel_load()
        for loader in list(getattr(self, "_loaders", ())):
            loader.wait()

    def _load_failed(self, generation, error):
        if generation != self._load_generation:
            return
        self._loading = False
        self.viewer.loading = False
        self.viewer.busy_ring.set_busy(False, done=False)
        self.summary.setText(
            _tr("Level loading failed. The last completed stage is still " "available for viewing.\n") + error
        )
        self.viewer.show_status(_tr('AREA_{0:02X}: loading failed').format(self.chunk), done=True)
        print(error, flush=True)

    def _on_view_chosen(self, _row):
        """The user's pick, which later load stages keep."""
        self._requested_view = self._keep_view = self.view_box.currentData()

    def _load_status(self, generation, text):
        if generation == self._load_generation and self._loading:
            self.viewer.show_status(text)

    @staticmethod
    def _stage_key(instance):
        key = instance_key(instance)
        if key is not None:
            return (instance.role, instance.scene, repr(key))
        return (
            instance.role,
            instance.scene,
            instance.label,
            round(instance.x),
            round(instance.y),
            round(instance.z),
        )

    def _accept_stage(self, generation, payload):
        if generation != self._load_generation:
            return
        state, vram, phases, sprites, prepared, title, complete = payload
        if self._hold_stages and not complete:
            return
        # Each stage blocks the UI while it is applied: timed, to see which.
        marks = [("start", time.perf_counter())]
        hidden = set()
        selected = None
        if self._stage_seen and self.scene is not None:
            # The requested room, from load_area or from the list (_on_view_chosen), and not a
            # stage's fallback.
            self._keep_view = self._requested_view
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                old = self._instance(item.data(ROLE)) if item else None
                if old is not None and item.checkState() != Qt.CheckState.Checked:
                    hidden.add(self._stage_key(old))
            old = self._instance(self.viewer.selected)
            if old is not None:
                selected = self._stage_key(old)
        scene = LevelScene()
        scene.__dict__.update(state)
        late = i18n.translator_from(self._stage_language)
        if late:
            for instance in scene.instances:
                instance.note, instance.label = late(instance.note), late(instance.label)
            scene.notes = [late(note) for note in scene.notes]
        self.scene = scene
        self._update_area_scripts()
        # Textured VRAM colours what this stage saw drawn.
        from psx import vram_preview

        vram_preview.publish_level(self.chunk, vram_preview.scene_regions(scene), self.dat_path)
        from psx.vram_viewer import vram_index_image

        if not self._stage_seen or vram != self._shown_vram:
            self._shown_vram = vram
            self.viewer.set_vram(vram, vram_index_image(vram) if vram else None)
            self.viewer.export_name = f"AREA_{self.chunk:02X}"
        target = getattr(self, '_warp_arrival', None)
        level = self.new_levels.get(self.chunk)
        self.viewer.opening = (
            (target[2], True)
            if target is not None
            and target[0] == self.chunk
            and target[1] == scene.area_index
            and target[2] >= 0
            else (self._first_arrival(scene, level), False)
        )
        self.viewer.load_scene(
            scene, frame=not self._stage_seen and not self._stage_keep_camera, prepared=prepared[:4]
        )
        back, self._camera_back = self._camera_back, None
        if back is not None and back[0] == (self.chunk, self.level_version):
            self.viewer.camera_controls.put(back[1])
        marks.append(("scene", time.perf_counter()))
        stopped = getattr(scene, "progress", None) == TIME_STOPPED and scene.area_index in NATIVE_STOPPED
        animations = prepared[4]
        if stopped and animations:
            # The overlay's palette and UV steppers test the time-stopped flag
            # (A01 801112c0, A06 80115bc8, A07/A08 Stream*AnimatedVramTiles):
            # only what actor code stepped with the flag set still moves.
            cluts, uvs, rules = animations
            stepped = set((scene.build().get("uv_frames") or {}))
            animations = ({}, {c: a for c, a in uvs.items() if c in stepped}, rules)
            phases = phases[:1]
        self.viewer.load_animations(self._stage_overlay, prepared=animations, chunk_index=scene.chunk_index)
        self._phases, self._phase = phases, 0
        from formats.models.smst_viewer import grey_palette

        self.viewer.set_palette_filter(grey_palette if stopped else None)
        self.viewer.set_background(
            phases[0][0] if phases else None
        )  # greyed by the viewer while time is stopped
        self.viewer.set_sprites(*sprites)
        marks.append(("animations+sprites", time.perf_counter()))
        self._loading = not complete
        self.viewer.loading = not complete
        self.viewer.busy_ring.set_busy(not complete)
        self._keep_view = getattr(self, "_requested_view", self._keep_view)
        self._populate()
        self._filling = True
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            instance = self._instance(item.data(ROLE))
            if instance is None:
                continue
            key = self._stage_key(instance)
            if key in hidden:
                item.setCheckState(Qt.CheckState.Unchecked)
            if key == selected:
                self.table.selectRow(row)
                self.viewer.select(instance.index)
        self._filling = False
        marks.append(("table", time.perf_counter()))
        self._apply_view(frame=False)
        marks.append(("view", time.perf_counter()))
        print(
            f"stage '{title}' applied in {marks[-1][1] - marks[0][1]:.2f}s: "
            + ", ".join(f"{name} {t - marks[n][1]:.2f}s" for n, (name, t) in enumerate(marks[1:]))
        )
        has_motion = self.viewer.animating or len(phases) > 1 or self.native_chunk in (8, 12, 15, 30)
        self.viewer.animate_action.setEnabled(self.viewer.animate_action.isEnabled() or has_motion)
        if has_motion and self.viewer.animate_wanted:
            self.viewer.animate_action.setChecked(True)
        self._sync_motion_animation(self.viewer.animate_action.isChecked())
        self._stage_seen = True
        count = sum(i.flip is None for i in scene.instances)
        self.summary.setText(
            _tr('AREA_{0:02X}: {1} - {2} objects. ').format(self.chunk, _tr(title), count)
            + (
                _tr('Loaded in {0:.1f}s.').format(time.perf_counter() - self._stage_started)
                if complete
                else _tr("You can explore while loading continues.")
            )
        )
        if complete:
            target = getattr(self, '_warp_arrival', None)
            if target is not None and target[0] == self.chunk:
                self._warp_arrival = None
                self._frame_arrival(target[1], target[2])
            self.palette.setEnabled(self.viewer.edit_mode)
            from gui.level.placing import machine_editor

            self.palette.set_area(
                scene.area_index, machine_editor.welcome(self), machine_editor.outside(self)
            )
            self.apply_button.setEnabled(True)
            self.viewer.show_status(
                _tr('AREA_{0:02X} loaded in {1:.1f}s').format(
                    self.chunk, time.perf_counter() - self._stage_started
                ),
                done=True,
            )
            post, self._warp_post = self._warp_post, None
            if post is not None and post[0] == self.chunk:
                other = next(
                    (
                        i
                        for i in scene.instances
                        if i.placement is not None
                        and i.follow is None
                        and post[1] in (i.placement.handler, (i.placement.handler, i.placement.slot))
                    ),
                    None,
                )
                if other is not None:
                    self.viewer.select(other.index)
                    self._fly((other.x, other.y, other.z), self._shot_at(other.game_position))
            self.show_memory()
            place, self._go_when_loaded = getattr(self, "_go_when_loaded", None), None
            if place is not None and place[0] == self.chunk:
                self._arrive(*place[1:])
            wanted, self._select_when_loaded = self._select_when_loaded, None
            made = next(
                (
                    i
                    for i in scene.instances
                    if wanted
                    and i.placement is not None
                    and (i.placement.handler, i.placement.slot) == wanted
                ),
                None,
            )
            if made is not None:
                self.viewer.select(made.index)
            places, self._select_places = self._select_places, None
            if places:
                from gui.level import clipboard

                clipboard.select_places(self, places)
            if self._warp_first and self._warp_first.far and self._warp_first.chunk != self.chunk:
                self.viewer.show_status(
                    _tr("Now drop Warp pair at the position of the second post."), done=True
                )
            if self._door_first and self._door_first.far and self._door_first.chunk != self.chunk:
                self.viewer.show_status(
                    _tr("Now drop the same door at the position of the second one."), done=True
                )
            self._remember(
                self._scene_memory_cache,
                (self._stage_chunk, self._stage_progress, self._stage_fast, i18n.language),
                payload,
                keep=6,
            )
            for button in (self.keep_button, self.name_button, self.save_button, self.gif_button):
                button.setEnabled(True)
        self._show_details(self.viewer.selected)

    def _load_sprites(self, scene, vram):
        """Cut every frame this level's pickups need and hang them.

        A crystal is a sprite out of the bank every area shares, not a
        model, so it cannot come through the scene's geometry - see
        gui/level/drawing/pickup_sprites.py."""
        self.viewer.set_sprites(None, ())
        self._sprite_timer.stop()
        if not vram:
            return
        cache_key = (scene.chunk_index, scene.progress, id(vram))
        cached = self._sprite_cache.get(cache_key)
        if cached is not None:
            self.viewer.set_sprites(*cached)
            return
        try:
            # Keep captured particles as deduplicated native cards, using
            # the same compact atlas as the progressive area loader.
            from gui.level.loading.load_worker import sprites

            atlas, quads = sprites(scene, vram)
        except Exception as e:
            scene.notes.append(_tr("couldn't cut the pickup sprites: {0}").format(e))
            return
        if atlas is None or not quads:
            return
        self._remember(self._sprite_cache, cache_key, (atlas, quads))
        self.viewer.set_sprites(atlas, quads)

    def _next_sprite_tick(self):
        self.viewer.advance_sprites()

    def set_weather(self, checked):
        self.viewer.show_weather = checked
        self._sync_motion_animation(self.viewer.animate_action.isChecked())

    def _sync_motion_animation(self, checked):
        """Animate is the main switch for all motion in the level, except the weather, which has a
        separate one in View > Show.
        """
        # The cursed areas' own snow and rain - see gui/level/drawing/native_snow.py.
        from gui.level.drawing import native_snow
        from game.levels import area_settings, clone_environment
        from game.visuals import weather_effects, depth_cue

        overlay = getattr(self.scene, "overlay_data", b"")
        clone_weather = 0
        chunk = self.native_chunk
        enabled = area_settings.weather_enabled(overlay, chunk)
        native = None
        stopped = (
            getattr(self.scene, 'progress', None) == TIME_STOPPED and self.scene.area_index in NATIVE_STOPPED
        )
        native_area = self.scene.area_index == 11 or (
            (stopped or chunk not in PURIFIED_CHUNKS)
            and bool(depth_cue.sites(self.scene.area_index, stopped))
        )
        if overlay and native_area:
            try:
                native = weather_effects.settings(overlay, self.scene.area_index, stopped)
            except ValueError:
                pass
        if native is not None:
            enabled = bool(native['snow'] or native.get('clouds', False))
        self.weather_action.setText(_tr('Weather effects…'))
        if overlay and self.scene.area_index in range(9):
            try:
                _, selected, mask = clone_environment.settings(overlay, self.scene.area_index)
                if selected and mask & (2 if chunk in PURIFIED_CHUNKS else 1):
                    clone_weather = (
                        selected,
                        *clone_environment.controls(overlay),
                        clone_environment.areas(overlay),
                    )
            except ValueError:
                clone_weather = 0
            if (enabled is None and native is None) or clone_weather:
                enabled = bool(clone_weather)
        self.weather_action.setVisible(enabled is not None)
        clouds = getattr(self.viewer, 'native_clouds', None)
        if native is not None and native.get('clouds') and clouds is None:
            from gui.level.drawing.native_clouds import CloudSurface

            clouds = self.viewer.native_clouds = CloudSurface(self.viewer, self.view_box.currentData)
        if clouds is not None:
            clouds.configure(
                self.scene,
                bool(
                    native
                    and native.get('clouds')
                    and self.viewer.show_weather
                    and not stopped
                    and not clone_weather
                ),
            )
        weather = getattr(self.viewer, "native_snow", None)
        if weather is None and (clone_weather or chunk in native_snow.EFFECTS):
            weather = self.viewer.native_snow = native_snow.WeatherOverlay(
                self.viewer, self.view_box.currentData
            )
        if weather is not None:
            weather.run(
                chunk,
                self.viewer.show_weather and enabled is not False and not stopped,
                clone_weather,
                (
                    (dict(native, snow=False) if chunk in PURIFIED_CHUNKS and native else native)
                    if not clone_weather
                    else None
                ),
            )
        if checked:
            if self.viewer.animating:
                self._sprite_timer.start(max(20, round(1000 / TICK_HZ)))
            if len(self._phases) > 1:
                hold = self._phases[self._phase][1]
                self._phase_timer.start(max(20, hold))
            return
        self._sprite_timer.stop()
        self._phase_timer.stop()
        self.viewer._sprite_tick = 0
        self.viewer._sprite_dirty = True
        if self._phases:
            self._phase = 0
            self.viewer.set_background(self._phases[0][0])
        self.viewer.update()

    def _load_background(self, scene, vram, overlay):
        """Render the area's BGMP, and every frame of it that moves. What moves is read from the
        overlay's table of animated palettes (see formats/animation/clut_anim.py).
        """
        self._phases = []
        self._phase = 0
        cache_key = (scene.chunk_index, scene.progress, id(vram), overlay)
        cached = self._background_cache.get(cache_key)
        if cached is not None:
            self._phases = cached
            self.viewer.set_background(self._phases[0][0] if self._phases else None)
            if len(self._phases) > 1 and self.viewer.animate_action.isChecked():
                self._phase_timer.start(self._phases[0][1])
            return
        entry = scene.by_id.get(addresses.BACKGROUND_ID)
        if not entry or not entry[1]:
            from game.visuals import sky_gradient

            sky = sky_gradient.image(overlay)
            if sky is not None:
                scene.notes.append(
                    _tr("no background picture: the sky is the gradient ")
                    + sky_gradient.DRAWERS[os.path.basename(overlay)[:3].upper()]
                    + " draws"
                )
                self.viewer.set_background(sky)
                return
            scene.notes.append(
                _tr("this area has no background, for example because it is indoors")
            )
            self.viewer.set_background(None)
            return
        try:
            background = load_bgmp(self.dat_path, scene.dat_start, entry[0], entry[1])
            textures = bgmp_render.BackgroundTextures(vram) if vram else None
            offset = bgmp_render.detect_page_y_offset(background, textures)
            self._phases = self._background_frames(background, vram, offset, overlay, scene.native_chunk)
            if scene.progress == TIME_STOPPED and scene.area_index in NATIVE_STOPPED:
                self._phases = self._phases[:1]  # the palette stepper is gated too
        except Exception as e:
            scene.notes.append(_tr("the background could not be drawn: {0}").format(e))
            self.viewer.set_background(None)
            return
        # An area that draws a sky gradient at the back of the ordering table shows it through every
        # transparent texel of its picture. The water pig boss's picture is completely transparent.
        from game.visuals import sky_gradient

        sky = sky_gradient.image(overlay)
        if sky is not None and self._phases:
            self._phases = [(sky_gradient.under(picture, sky), ms) for picture, ms in self._phases]
        self.viewer.set_background(self._phases[0][0] if self._phases else None)
        self._remember(self._background_cache, cache_key, self._phases)
        if len(self._phases) > 1 and self.viewer.animate_action.isChecked():
            self._phase_timer.start(self._phases[0][1])

    @staticmethod
    def _remember(cache, key, value, keep=8):
        """Small in-session LRU-ish cache; arrays and sprite atlases are big."""
        cache.pop(key, None)
        cache[key] = value
        while len(cache) > keep:
            cache.pop(next(iter(cache)))

    def _background_frames(self, background, vram, offset, overlay, chunk_index=None):
        """[(picture, milliseconds), ...] over one loop of the background; for most areas one still
        frame.

        An animated palette is written into a copy of the area's VRAM before the tiles are cut from
        it, as in the game. Identical frames are held instead of repeated.
        """
        still = [
            (
                np.asarray(
                    bgmp_render.render_background(
                        background, bgmp_render.BackgroundTextures(vram) if vram else None, offset
                    ).convert("RGB"),
                    dtype=np.uint8,
                ),
                0,
            )
        ]
        if not vram or not overlay:
            return still
        try:
            _base, found = clut_anim.load_animations(overlay, chunk_index=chunk_index)
        except Exception:
            return still
        # Only the palettes used by this background.
        wanted = {background.clut_address + index * PALETTE_STRIDE for index in background.palettes_used}
        moving = [a for a in found if a.address in wanted]
        if not moving:
            return still

        period = 1
        for animation in moving:
            period = period * animation.loop_ticks // gcd(period, animation.loop_ticks)
        runs = []
        for tick in range(period):
            state = tuple(a.frame_at(tick) for a in moving)
            if not runs or runs[-1][0] != state:
                if len(runs) >= MAX_PHASES:
                    break
                runs.append([state, 0])
            runs[-1][1] += 1

        frames = []
        for state, ticks in runs:
            patched = bytearray(vram)
            for animation, frame in zip(moving, state):
                at = animation.address
                patched[at : at + len(animation.frames[frame])] = animation.frames[frame]
            picture = bgmp_render.render_background(
                background, bgmp_render.BackgroundTextures(patched), offset
            )
            frames.append(
                (np.asarray(picture.convert("RGB"), dtype=np.uint8), max(20, round(ticks * 1000 / TICK_HZ)))
            )
        return frames

    def _stop_cycling(self):
        self._phase_timer.stop()

    def _next_phase(self):
        if len(self._phases) < 2:
            self._phase_timer.stop()
            return
        self._phase = (self._phase + 1) % len(self._phases)
        picture, hold = self._phases[self._phase]
        self.viewer.set_background(picture)
        self._phase_timer.start(hold)
