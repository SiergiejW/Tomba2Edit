"""Settings of a whole level: weather, haze, music, and copies of the town."""

from pathlib import Path
import json

from PyQt6.QtWidgets import QComboBox, QFileDialog, QFormLayout, QInputDialog, QMessageBox, QPushButton

from game.playtest.level_run import NATIVE_STOPPED
from gui.i18n import tr as _tr
from gui.level.scene.constants import TIME_STOPPED
from gui.level.scene.files import room_entries
from gui.level.scene.constants import PURIFIED_CHUNKS


class AreaOptionsMixin:
    """The level-wide settings of the LevelEditorPanel."""

    def _clone_town(self):
        import tempfile
        from formats.archive import project_file
        from game.levels import town_clone

        choices = list(town_clone.TEMPLATES.values())
        chosen, ok = QInputDialog.getItem(
            self,
            _tr("Clone level and link exits"),
            _tr("Connect Coal Mining Town's walking exit to a copy of:"),
            choices,
            0,
            False,
        )
        if not ok:
            return
        from gui.level.placing import warp_editor

        template = next(area for area, name in town_clone.TEMPLATES.items() if name == chosen)
        try:
            arrivals = warp_editor.arrivals(
                self, Path(self.exe_path).read_bytes(), template, 2 if template == 1 else 0, 0
            )
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr("Town clone"), str(exc))
            return
        if arrivals is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Create linked level project"), chosen + " clone.t2p", project_file.FILTER
        )
        if not path:
            return
        if not path.lower().endswith(".t2p"):
            path += ".t2p"
        window = self.window()
        try:
            with tempfile.TemporaryDirectory() as stage:
                if not window.save_translation_project(stage, announce=False, snapshot_only=True):
                    return
                root = Path(stage)
                manifest = json.loads((root / project_file.MANIFEST).read_text(encoding="utf-8"))
                cd = root / manifest["cd_folder"]
                files = town_clone.build(
                    *[(cd / ("TOMBA2." + ext)).read_bytes() for ext in ("DAT", "IDX", "IMG")],
                    (root / "MAIN.EXE").read_bytes(),
                    (root / "BIN/A02.BIN").read_bytes(),
                    (root / "BIN/A01.BIN").read_bytes() if chosen == town_clone.TEMPLATES[1] else None,
                )
                start, end = town_clone.clone_record(files["TOMBA2.IDX"])
                data = bytearray(files["TOMBA2.DAT"])
                files["A02.BIN"], data[start:end] = town_clone.link_arrivals(
                    files["MAIN.EXE"], files["A02.BIN"], data[start:end], *arrivals
                )
                files["TOMBA2.DAT"] = bytes(data)
                for name, blob in files.items():
                    folder = (
                        cd if name.startswith("TOMBA2.") else root / "BIN" if name.endswith(".BIN") else root
                    )
                    (folder / name).write_bytes(blob)
                project_file.pack(stage, path, manifest)
            if window.open_project_file(path):
                if (town_clone.CHUNK, 0) in self.levels:
                    self.load_area(town_clone.CHUNK)
                    window.main_tabs.setCurrentWidget(self)
        except (ValueError, OSError, project_file.ProjectFileError) as exc:
            QMessageBox.warning(self, _tr("Town clone"), str(exc))

    def _export_level_template(self):
        import tempfile
        from formats.archive import repacker
        from game.levels import level_template

        if self.scene is None or self._loading:
            return
        if not self.scene.overlay_path or not self.exe_path:
            QMessageBox.information(self, _tr("Level template"), _tr("Open a gameplay area first."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            _tr("Export level template"),
            _tr('Level {0} template.zip').format(self.scene.area_index),
            _tr("Level template (*.zip)"),
        )
        if not path or not self.apply_changes():
            return
        window = self.window()
        try:
            edits = window._pack_pending_txtd_edits()
            if edits is None:
                return
            edits += window._pack_pending_file_edits()
            with tempfile.TemporaryDirectory() as stage:
                dat, idx = Path(self.dat_path), Path(self.idx_path)
                if edits:
                    packed_dat, packed_idx = Path(stage) / dat.name, Path(stage) / idx.name
                    repacker.repack_files(dat, idx, edits, packed_dat, packed_idx)
                    dat, idx = packed_dat, packed_idx
                img = window._edited_img()
                if img is None:
                    img = Path(self.dat_path).with_name("TOMBA2.IMG").read_bytes()
                level_template.export(
                    path,
                    dat.read_bytes(),
                    idx.read_bytes(),
                    img,
                    Path(self.scene.overlay_path).read_bytes(),
                    Path(self.exe_path).read_bytes(),
                    self.native_chunk,
                    self.scene.area_index,
                    self.native_chunk in PURIFIED_CHUNKS,
                )
            self.viewer.show_status(_tr('Level template exported to {0}.').format(path), done=True)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr("Level template export failed"), str(exc))

    def can_add_geometry(self):
        from game.builds import game_build

        return bool(
            self.scene
            and not game_build.current().demo
            and room_entries(self.idx_path, self.dat_path, self.scene.chunk_index)
        )

    def _add_geometry(self, point=None):
        from gui.level.placing import add_geometry

        add_geometry.add(self, point)

    def _edit_collision(self):
        from gui.level.collision import collision_editor

        collision_editor.open_editor(self)

    def _undo_geometry(self):
        from gui.level.placing import add_geometry

        if self.added_geometry:
            add_geometry.undo(self)

    def refresh_geometry_actions(self):
        self.undo_geometry_action.setEnabled(bool(self.added_geometry))

    def _open_geometry(self):
        if self.scene is None or self._loading:
            return
        window = self.window()
        entries = room_entries(self.idx_path, self.dat_path, self.scene.chunk_index)
        if not entries:
            QMessageBox.information(self, _tr("Level geometry"), _tr("This area has no indexed level mesh."))
            return
        labels = []
        for n, (address, size, source) in enumerate(entries, 1):
            item = window.address_item.get(address)
            labels.append(f"{n}. {item.text() if item else source}")
        index = 0
        if len(entries) > 1:
            picked, ok = QInputDialog.getItem(
                self, _tr("Level geometry"), _tr("Mesh to edit:"), labels, 0, False
            )
            if not ok:
                return
            index = labels.index(picked)
        address = entries[index][0]
        prefer = next(
            (loc for loc in window.address_locations.get(address, ()) if loc[0] == self.scene.chunk_index),
            None,
        )
        if not window.reveal_address(address, prefer):
            QMessageBox.information(
                self, _tr("Level geometry"), _tr("The mesh could not be located in the Indexed View.")
            )

    def _set_clone_environment(self, track=None, weather=None, controls=None, tracks=None, mask=None, where=None):
        from game.levels import area_settings, clone_environment, town_clone

        path = self.scene.overlay_path
        overlay = Path(path).read_bytes()
        area = self.scene.area_index
        clone = town_clone.side(overlay) == 1
        current, previous, current_mask = clone_environment.settings(overlay, area)
        if tracks is None:
            tracks = current if track is None else (track,) * 3
        if weather is not None and not clone and area + 4 in area_settings.WEATHER:
            overlay = area_settings.set_weather(overlay, area + 4, False)
        weather = previous if weather is None else weather
        intensity, wind = controls or clone_environment.controls(overlay)
        donor = None
        if weather:
            source = self.window().bin_file_path(clone_environment.SOURCES[weather][0])
            if source:
                donor = Path(source).read_bytes()
        main, edited = clone_environment.edit(
            Path(self.exe_path).read_bytes(),
            overlay,
            tracks[0],
            weather,
            donor,
            intensity,
            wind,
            area=None if clone else area,
            tracks=tracks,
            mask=mask or current_mask,
            where=where,
        )
        self._placement_files.update(self._write_placement_files({self.exe_path: main, path: edited}))
        self.scene.overlay_data = edited
        self._scene_memory_cache.clear()
        self._sync_motion_animation(self.viewer.animate_action.isChecked())

    def _choose_haze_range(self):
        scale, ok = QInputDialog.getDouble(
            self,
            _tr("Haze range in preview…"),
            _tr("Distance multiplier (1 = game range)"),
            self.viewer.haze_scale,
            0.1,
            50.0,
            1,
        )
        if ok:
            self.viewer.haze_scale = scale
            self.viewer.update()

    def _choose_area_weather(self):
        if self.scene is None or self._loading:
            return
        try:
            from game.visuals import depth_cue

            overlay = Path(self.scene.overlay_path).read_bytes()
            stopped = (
                getattr(self.scene, 'progress', None) == TIME_STOPPED
                and self.scene.area_index in NATIVE_STOPPED
            )
            native_area = self.scene.area_index == 11 or (
                (stopped or self.native_chunk not in PURIFIED_CHUNKS)
                and bool(depth_cue.sites(self.scene.area_index, stopped))
            )
            if native_area:
                self._native_weather_dialog(overlay)
            else:
                self._clone_weather_dialog(overlay)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr("Level weather"), str(exc))

    def _native_weather_dialog(self, overlay):
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QSpinBox, QCheckBox
        from game.levels import clone_environment
        from game.visuals import weather_effects, depth_cue

        area = self.scene.area_index
        stopped = getattr(self.scene, 'progress', None) == TIME_STOPPED and area in depth_cue.BLACK
        current = weather_effects.settings(overlay, area, stopped)
        dialog = QDialog(self)
        dialog.setWindowTitle(_tr('Weather effects'))
        form = QFormLayout(dialog)
        snow = QCheckBox(_tr('Snow (cursed version)') if area == 4 else _tr('Snow'))
        snow.setChecked(current['snow'])
        if area in (4, 11) and not stopped:
            form.addRow(snow)
        fog = QCheckBox(_tr('Black distance haze') if stopped else _tr('Distance haze'))
        fog.setChecked(current['fog'])
        clouds = QCheckBox(_tr('Blowing snow clouds'))
        clouds.setChecked(current.get('clouds', False))
        if area != 11:
            form.addRow(fog)
        if area == 4 and not stopped:
            form.addRow(clouds)
        if area in (1, 3, 4, 5) and not stopped:
            custom = QPushButton(_tr('Custom snow / rain…'))
            custom.clicked.connect(lambda: (dialog.reject(), self._clone_weather_dialog(overlay)))
            form.addRow(custom)
        elif area == 11:
            count = QSpinBox()
            count.setRange(1, 1024)
            count.setValue(current['count'])
            speed = QSpinBox()
            speed.setRange(0, 127)
            speed.setValue(current['speed'])
            form.addRow(_tr('Snowflakes'), count)
            form.addRow(_tr('Fall speed'), speed)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not dialog.exec() or not self.apply_changes():
            return
        # Applying pending object edits can also rewrite this overlay.
        overlay = Path(self.scene.overlay_path).read_bytes()
        changed = weather_effects.edit(
            overlay,
            area,
            snow=snow.isChecked(),
            fog=fog.isChecked(),
            clouds=clouds.isChecked(),
            stopped=stopped,
            count=count.value() if area == 11 else None,
            speed=speed.value() if area == 11 else None,
        )
        # Native weather replaces a previously installed custom precipitation hook.
        if area == 4 and not stopped:
            _, custom, mask = clone_environment.settings(overlay, area)
            if custom and (snow.isChecked() or clouds.isChecked()):
                self._set_clone_environment(weather=0)
                latest = Path(self.scene.overlay_path).read_bytes()
                changed = weather_effects.edit(
                    latest, area, snow=snow.isChecked(), fog=fog.isChecked(), clouds=clouds.isChecked()
                )
        self._placement_files.update(self._write_placement_files({self.scene.overlay_path: changed}))
        self.scene.overlay_data = changed
        self._scene_memory_cache.clear()
        self._sync_motion_animation(self.viewer.animate_action.isChecked())
        self.viewer.update()

    def _view_middle(self):
        """(x, height, z) of the place the level view looks at, in the game's units."""
        from gui.level.level_viewer import UNIT_SCALE

        camera = self.viewer.camera_controls
        eye, forward = camera._eye(), camera._forward()
        z, height, x = ((e + f * camera.orbit_distance) * UNIT_SCALE for e, f in zip(eye, forward))
        return tuple(max(-30000, min(30000, round(v))) for v in (x, height, z))

    def _clone_weather_dialog(self, overlay):
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QSpinBox
        from gui.level.placing.weather_areas import WeatherAreas
        from game.levels import clone_environment, area_settings

        dialog = QDialog(self)
        dialog.setWindowTitle(self.weather_action.text())
        form = QFormLayout(dialog)
        effect = QComboBox()
        effect.addItems([_tr(name) for name in clone_environment.WEATHER])
        area = self.scene.area_index
        _, active, mask = clone_environment.settings(overlay, area)
        if area_settings.weather_enabled(overlay, area + 4):
            active = 1 if area == 4 else 2
            mask = 1
        effect.setCurrentIndex(active)
        intensity, wind = clone_environment.controls(overlay)
        density = QComboBox()
        density.addItems([_tr('Light'), _tr('Normal'), _tr('Heavy')])
        density.setCurrentIndex(intensity)
        drift = QSpinBox()
        drift.setRange(-40, 40)
        drift.setValue(wind)
        drift.setToolTip(_tr('Extra drift along world X per frame. Zero uses the original direction.'))
        versions = QComboBox()
        versions.addItems([_tr('Cursed'), _tr('Uncursed'), _tr('Cursed and uncursed')])
        versions.setCurrentIndex(mask - 1)
        form.addRow(_tr('Outdoor weather'), effect)
        form.addRow(_tr('Intensity'), density)
        form.addRow(_tr('Wind adjustment'), drift)
        form.addRow(_tr('Version'), versions)
        where = WeatherAreas(*clone_environment.areas(overlay), self._view_middle)
        form.addRow(_tr('Where'), where)
        for control in (density, drift, versions, where):
            control.setEnabled(bool(effect.currentIndex()))
            effect.currentIndexChanged.connect(lambda index, widget=control: widget.setEnabled(bool(index)))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() and self.apply_changes():
            self._set_clone_environment(
                weather=effect.currentIndex(),
                controls=(density.currentIndex(), drift.value()),
                mask=versions.currentIndex() + 1,
                where=where.value() if effect.currentIndex() else (clone_environment.EVERYWHERE, []),
            )
            self.viewer.show_status(_tr('Level weather set to {0}.').format(effect.currentText()), done=True)

    def _choose_area_music(self):
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox
        from formats.audio import audio_names
        from game.levels import area_settings, clone_environment

        if self.scene is None or self._loading:
            return
        try:
            area = self.scene.area_index
            exe = Path(self.exe_path).read_bytes()
            offsets = [area_settings.music_offset(exe, area, purified) for purified in (False, True)]
            defaults = [exe[offset] for offset in offsets] + [area_settings.STOPPED]
            tracks = (-1,) * 3
            if area in range(9):
                tracks = clone_environment.settings(Path(self.scene.overlay_path).read_bytes(), area)[0]
            names = audio_names.load("SCUS_944.54")["music"]
            labels = {}
            for track in area_settings.TRACKS:
                channel, ordinal = divmod(track, 8)
                known = area_settings.SAME_IN_US[track]
                name = names.get(f"BGM.XA:{known // 8}:{known % 8 + 1}", _tr("Unnamed track"))
                labels[track] = _tr('{0}  (channel {1}, track {2})').format(name, channel, ordinal + 1)
            dialog = QDialog(self)
            dialog.setWindowTitle(_tr('Background music'))
            form = QFormLayout(dialog)
            boxes = []
            from gui.level.events.track_listener import TrackListener

            listen = TrackListener(self, dialog)
            names_by_state = (_tr('Cursed'), _tr('Uncursed'), _tr('Time stopped'))
            for state, current, default in zip(names_by_state, tracks, defaults):
                box = QComboBox()
                box.addItem(_tr('Default • {0}').format(labels.get(default, str(default))), -1)
                for number, label in labels.items():
                    box.addItem(label, number)
                box.setCurrentIndex(box.findData(current))
                boxes.append(box)
                form.addRow(state, listen.row(box, default))
            boxes[2].setEnabled(area in range(9))
            form.addRow(listen.status)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            )
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            if not dialog.exec() or not self.apply_changes():
                return
            choices = tuple(box.currentData() for box in boxes)
            if area in range(9):
                self._set_clone_environment(tracks=choices)
            else:
                main = bytearray(Path(self.exe_path).read_bytes())
                for offset, choice in zip(offsets, choices):
                    if choice >= 0:
                        main[offset] = choice
                self._placement_files.update(self._write_placement_files({self.exe_path: main}))
            self.viewer.show_status(_tr('Background music updated.'), done=True)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr("Background music"), str(exc))
