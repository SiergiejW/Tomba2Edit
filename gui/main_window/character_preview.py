"""3D preview of the character selected in the Characters tab, with its animations."""

import os
from pathlib import Path
from time import monotonic

from PyQt6.QtCore import QBuffer, QIODevice, QObject, QTimer, Qt, QSignalBlocker
from PyQt6.QtMultimedia import QAudioFormat, QAudioSink
from PyQt6.QtWidgets import (QComboBox, QMenu, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
                             QSlider, QSpinBox, QToolButton)

from game.builds import game_build
from formats.audio import transport_icons
from game.characters import portrait, showcase, sounds, stats
from gui.main_window.character_voice import sound_source, soundtrack
from gui.i18n import tr as _tr
from gui.level.events.decoders import VoiceDecode


class Reader:
    """The areas and textures already read, shared by the three lists."""

    def __init__(self):
        self.stamp = None
        self.stages = None
        self.vram = {}  # {chunk: (bytes, index image)}
        self.busy = False

    def read(self, files, name, number, member=0, action=None, source=None):
        """`files` is {area: (MAIN.EXE, overlay, TOMBA2.DAT, TOMBA2.IDX)}."""
        stamp = {
            path: (os.stat(path).st_mtime_ns, os.stat(path).st_size)
            for paths in files.values()
            for path in (*paths, paths[2].with_name('TOMBA2.IMG'))
        }
        if self.stamp is None or any(self.stamp.get(p, s) != s for p, s in stamp.items()):
            self.stages, self.vram, self.stamp = portrait.Stages(None), {}, {}
        self.stamp.update(stamp)
        self.stages.files = files.__getitem__
        stage, actor = self.stages.find(name, files, member)
        clips = stage.clips(actor)
        if number is None and clips:
            number = clips[0][0]
        motion = action and action.motion
        boss = name in stats.BOSSES
        take = showcase.Take(action, boss)
        if action and action.start:
            frames, loop = stage.act(actor, action.start, portrait.PREPARE.get(name, ((), 0)), take,
                                     portrait.battle(name, stage.area)), 0
        else:
            frames, loop = stage.frames(actor, number)
        ghost = set()
        if action and action.name == sounds.GRABBED:
            if action.start:
                addresses = take.hold.parts
            else:
                frames = [frames[n % len(frames)] for n in range(60)]
                loop = 0
                addresses = showcase.add_ghost(stage, actor, frames)
            keys = dict.fromkeys((p.address, p.source) for parts in frames for p in parts)
            ghost = {i for i, (address, _) in enumerate(keys) if address in addresses}
        model, poses, pivots, hidden = stage.model(actor, frames)
        for i in ghost:
            group = model['groups'][i]
            for v in range(group.first_vertex, group.first_vertex + group.vertex_count):
                model['vertex_colors'][v] = [1., .49, .73]
        take.add_effects(model, hidden)
        if motion:
            poses, hidden = portrait.moved(poses, hidden, loop, motion)
            loop = 0
        pcm, error = None, ''
        if take.events and source is not None:
            try:
                pcm = soundtrack(source, files[stage.area][0], stage.overlay, stage.area, take.events, len(poses))
            except Exception as exc:
                error = str(exc)
        chunk = stage.chunk
        if chunk not in self.vram:
            from gui.level.loading.load_worker import load_vram
            from psx.vram_viewer import vram_index_image

            _exe, _overlay, dat, idx = files[stage.area]
            data = load_vram(str(dat), str(idx), chunk)
            self.vram = {chunk: (data, vram_index_image(data))}
        return dict(
            model=model, poses=poses, pivots=pivots, hidden=hidden, loop=loop, clips=clips,
            number=number, vram=self.vram[chunk], chunk=chunk,
            playing=take.playing or stage.playing(actor, number), shadows=take.shadows, turn=take.turn,
            ghost=ghost, events=take.events, impacts=take.impacts, pcm=pcm, audio_error=error,
        )


class ReadJob(VoiceDecode):
    def __init__(self, reader, files, name, number, member, action, source, parent):
        QObject.__init__(self, parent)
        self.args, self.worker = (reader, files, name, number, member, action, source), None

    def run(self):
        reader, *request = self.args
        try:
            result = reader.read(*request)
        except Exception as error:
            result = str(error)
        reader.busy = False
        self.emit_result(result)


class CharacterPreview(QWidget):
    def __init__(self, owner, reader, enemy=False):
        super().__init__()
        self.owner, self.reader, self.enemy = owner, reader, enemy
        self.sink = self.audio_buffer = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(260)
        self.member_box = QComboBox()
        self.member_box.currentIndexChanged.connect(self._pick_member)
        self.member_box.activated.connect(lambda _: self._log(self.member_box.currentText()))
        layout.addWidget(self.member_box)
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(_tr('Animation')))
        self.clip_box = QComboBox()
        self.clip_box.currentIndexChanged.connect(self._pick)
        self.clip_box.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.clip_box.customContextMenuRequested.connect(self._clip_menu)
        row.addWidget(self.clip_box, 1)
        layout.addWidget(self.bar)
        from gui.main_window.arena import Arena

        self.view = Arena(self)
        self.view.spread_action.setVisible(False)
        self.view.setMinimumSize(260, 260)
        layout.addWidget(self.view, 1)
        self.timeline = QWidget()
        controls = QHBoxLayout(self.timeline)
        controls.setContentsMargins(0, 0, 0, 0)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.frame = QSpinBox()
        self.frame.setKeyboardTracking(False)
        self.slider.valueChanged.connect(self.seek)
        self.slider.sliderPressed.connect(lambda: self.play.setChecked(False))
        self.frame.valueChanged.connect(self.seek)
        self.play = QToolButton()
        self.play.setCheckable(True)
        self.play.setChecked(True)
        self.play.toggled.connect(self._sync_timer)
        self.stop_button, back, ahead = QToolButton(), QToolButton(), QToolButton()
        self.stop_button.clicked.connect(lambda: self.seek(0))
        for button, glyph in ((self.play, 'pause'), (self.stop_button, 'stop'),
                              (back, 'step_back'), (ahead, 'step_forward')):
            transport_icons.set_glyph(button, glyph)
        for button, step in ((back, -1), (ahead, 1)):
            button.setAutoRepeat(True)
            button.clicked.connect(lambda _, delta=step: self.seek(self.tick + delta))
        for widget in (self.play, self.stop_button, back):
            controls.addWidget(widget)
        controls.addWidget(self.slider, 1)
        controls.addWidget(ahead)
        controls.addWidget(self.frame)
        layout.addWidget(self.timeline)
        self.timeline.hide()
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._step)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(60)
        self.retry.timeout.connect(self._start)
        self.name = self.wanted = self.shown = None  # (name, animation number, member, action)
        self.job = self.result = None
        self.tick = 0
        self.then = None  # called with the next result that is shown

    def show_character(self, name):
        if name == self.name and self.result:
            return
        self.name = name
        names = portrait.members(name) if name else []
        self.member_box.blockSignals(True)
        self.member_box.clear()
        self.member_box.addItems([_tr(each) for each in names])
        self.member_box.blockSignals(False)
        self.member_box.setVisible(bool(names))
        self._pick_member()

    def _pick_member(self, *_):
        self._clear()
        self.clip_box.clear()
        self._ask(None)

    def _log(self, *what):
        print(' | '.join((f'selected: {self.name}', *what)))

    def _clip_menu(self, point):
        if not self.result or self.clip_box.currentData() is None:
            return
        menu = QMenu(self)
        menu.addAction(_tr('Go to animation in IDX'))
        if menu.exec(self.clip_box.mapToGlobal(point)):
            self.go_to_animation()

    def go_to_animation(self, action=None):
        """Open the animation of an action, or of the clip in the list, in the Indexed View."""
        def go(result):
            address, _number, step = result['playing']
            if address is None or not self.owner.show_animation(result['chunk'], address, step):
                self.note.setText(_tr('The file of this animation is not known.'))

        self.then = go
        if action is not None and (not self.shown or self.shown[3] != action):
            self.show_action(action)
        elif self.result and not self.wanted and not self.reader.busy:
            self._then()

    def _then(self):
        then, self.then = self.then, None
        if then:
            then(self.result)

    def _member(self):
        return max(0, self.member_box.currentIndex())

    def refresh(self):
        """Read the character again, after its files changed."""
        if self.name:
            self._ask(self.clip_box.currentData())

    def _clear(self):
        self.timer.stop()
        self._stop_sound()
        self.timeline.hide()
        self.retry.stop()
        self.wanted = self.then = None
        self.result = self.shown = None
        self.view.model_data = None
        self.view.prepare_buffers()
        self.view.update()
        self.note.clear()

    def _fail(self, text):
        """Show only `text`: an empty viewer would look like a fault."""
        self._clear()
        self._show_view(False)
        self.note.setText(text)

    def _show_view(self, on):
        self.bar.setVisible(on)
        self.view.setVisible(on)

    def _pick(self, *_):
        number = self.clip_box.currentData()
        if number is not None and (self.name, number, self._member(), None) != self.shown:
            self._log(f'animation {number}', self.clip_box.currentText())
            self._ask(number)

    def show_action(self, action):
        """Play a `sounds.Action`, with its movement."""
        if action.start and self.name:
            self.play.setChecked(True)
            if self._member():
                self.member_box.setCurrentIndex(0)  # the actions are read from the first version
            self._ask(self.clip_box.currentData(), action)
            return
        if action.clip is None and action.name == sounds.GRABBED and self.name:
            self.play.setChecked(True)
            self._ask(self.clip_box.currentData(), action)
            return
        if action.clip is None or not self.name:
            return
        self.play.setChecked(True)
        at = self.clip_box.findData(action.clip)
        if at >= 0:
            self.clip_box.blockSignals(True)
            self.clip_box.setCurrentIndex(at)
            self.clip_box.blockSignals(False)
        self._ask(action.clip, action)

    def _ask(self, number, action=None):
        if not self.name:
            return
        self.timer.stop()
        self._stop_sound()
        self.wanted = self.name, number, self._member(), action
        if not self.result:
            self.note.setText(_tr('Reading the model…'))
        self._start()

    def _start(self):
        """Start on the newest request. Only one runs at a time, and only for a visible preview."""
        if self.wanted is None or not self.isVisible():
            return
        if self.reader.busy:
            self.retry.start()
            return
        (name, number, member, action), self.wanted = self.wanted, None
        try:
            files = self._files(name, member)
        except (OSError, ValueError) as error:
            self._fail(str(error))
            return
        source = None
        if self.enemy and action and action.start:
            try:
                source = sound_source(self.owner)
            except (OSError, ValueError) as error:
                self.note.setText(str(error))
        self.reader.busy = True
        self.job = ReadJob(self.reader, files, name, number, member, action, source, self)
        self.job.shown = name, member, action
        self.job.decoded.connect(self._ready)
        self.job.decoded.connect(self.job.deleteLater)
        self.job.start()

    def _files(self, name, member):
        panel, window = self.owner.level_panel, self.owner
        if not window.dat_file or not panel.main_path:
            raise ValueError(_tr('Open a game or project first.'))
        dat, files = Path(window.dat_file), {}
        game_build.use(str(panel.main_path))
        for area, _handler, _slot in portrait.places(name, member):
            overlay = window.bin_file_path(game_build.area_image(area) + '.BIN')
            if overlay and Path(overlay).is_file():
                files[area] = Path(panel.main_path), Path(overlay), dat, dat.with_name('TOMBA2.IDX')
        if not files:
            raise ValueError(_tr('No model could be read for this character.'))
        return files

    def _ready(self, result):
        name, member, action = self.sender().shown
        if self.sender() is not self.job or self.wanted or (name, member) != (self.name, self._member()):
            return  # something else was selected meanwhile
        if isinstance(result, str):
            self.then = None
            if action and self.result:
                self.note.setText(result)
            else:
                self._fail(result)
            return
        first = self.result is None
        reframe = first or action != self.shown[3]
        self.result = result
        self.shown = name, result['number'], member, action
        self._show_view(True)
        if first:
            self.clip_box.blockSignals(True)
            self.clip_box.clear()
            for number, ticks in result['clips']:
                self.clip_box.addItem(_tr('{0} - {1} ticks').format(number, ticks), number)
            self.clip_box.setCurrentIndex(self.clip_box.findData(result['number']))
            self.clip_box.blockSignals(False)
        self.clip_box.setEnabled(bool(result['clips']))
        view = self.view
        view.ghost = result['ghost']
        view.set_vram(*result['vram'])
        view.model_data = result['model']
        view.hidden_groups = set(result['hidden'][0])
        view.pose_first_group, view.pose_spares, view.pose = 0, {}, None
        view.pose_pivots = result['pivots']
        view.prepare_buffers()
        view.set_pose(result['poses'][0], result['pivots'])
        if reframe or self.enemy:
            self._frame(action and (action.start or action.motion))
        self.tick = 0
        self._drop_shadow()
        end = len(result['poses']) - 1
        for control in (self.slider, self.frame):
            with QSignalBlocker(control):
                control.setRange(0, end)
                control.setValue(0)
        self.frame.setSuffix(f' / {end}')
        self.timeline.setVisible(end > 0)
        cues = [f'{t} · 0x{n:02X}' for t, n, *_ in result['events']]
        self.slider.setToolTip('\n'.join(cues))
        area = self.owner._area_names().get(result['chunk'], f"AREA_{result['chunk']:02X}")
        self.note.setText(
            _tr('{0} · {1} parts').format(area, len(result['poses'][0]))
            + ('' if result['clips'] else ' · ' + _tr('This model has no animation table.'))
            + (' · ' + _tr('Simulation preview') if action else '')
            + (' · ' + result['audio_error'] if result['audio_error'] else '')
        )
        self._report(name, action, area)
        self._sync_timer()
        self._then()

    def _report(self, name, action, area):
        """What the preview shows now, for the console."""
        result = self.result
        address, number, step = result['playing']
        facts = [name, action.name if action else 'preview', area]
        if address is not None:
            facts.append(f'ANMP 0x{address:06X}')
        if number is not None or result['number'] is not None and not action:
            facts.append(f"animation {result['number'] if number is None else number}")
        if step is not None:
            facts.append(f'step 0x{step:08X}')
        facts.append(f"{len(result['poses'])} ticks")
        if result['events']:
            facts.append('sounds ' + ', '.join(f'0x{n:02X}@{t}' for t, n, *_ in result['events']))
        print('loaded: ' + ' | '.join(facts))

    def _drop_shadow(self):
        """The shadow of this tick, on the floor of the stage."""
        from formats.models.smst_viewer import UNIT_SCALE

        shadows = self.result['shadows']
        now = shadows[self.tick] if self.tick < len(shadows) else None
        if now is None:
            self.view.shadow = None
            return
        x, _y, z, wide, deep, dark = now
        turn = self.result['turn'][[0, 2]][:, [0, 2]]
        # Into the axes of the level, where the shadow does not turn with the character.
        self.view.shadow = (*(v / UNIT_SCALE for v in (x, z, wide, deep)), dark * .62, turn.T)

    def _frame(self, moves):
        """Use a fixed viewing angle and fit the whole action before the first frame."""
        import numpy as np
        from gui.widgets.camera_controls import scene_of

        view, poses = self.view, self.result['poses']
        if not self.enemy:
            if not moves:
                view.frame_model()
                self._stand_on(view._positions())
                return
            points = []
            for tick in {round(n * (len(poses) - 1) / 11) for n in range(12)}:
                view.set_pose(poses[tick], self.result['pivots'])
                points.extend(view._positions())
            view.set_pose(poses[0], self.result['pivots'])
            view.camera_controls.glide_frame(*scene_of(points), heading=0., pitch=0.)
            self._stand_on(points)
            return

        from formats.models.smst_viewer import UNIT_SCALE
        from game.simulation.actor_assembly import rot_y
        vertices = np.asarray(view.model_data['vertices'], dtype=float)
        groups = [vertices[g.first_vertex:g.first_vertex + g.vertex_count] for g in view.groups]
        # Frame the meshes that really exist on each tick. Hidden replacements at the origin
        # and particles far beyond the model must not move the camera.
        points = []
        for tick, pose in enumerate(poses):
            if tick % 4 and tick != len(poses)-1:
                continue
            for i, (rot, offset) in enumerate(pose):
                if i not in self.result['hidden'][tick] and len(groups[i]):
                    parts = groups[i] @ rot.T + offset
                    points.extend((parts.min(axis=0), parts.max(axis=0)))
        if not points:
            return
        coords = np.array(points) / UNIT_SCALE
        low, high = coords.min(axis=0), coords.max(axis=0)
        view.floor_y = low[1] - .045
        view.grid_size = max(.55, (high[1] - low[1]) * .31)
        fx = [v for v in groups[len(poses[0]):] if len(v)]
        if fx:
            particles = np.vstack(fx) / UNIT_SCALE
            far = np.percentile(particles, (2, 98), axis=0)
            if self.result['impacts']:
                far = np.vstack((far, [point / UNIT_SCALE for _, point in self.result['impacts']]))
            # A shot can leave the picture: the character must not become tiny.
            room = 1.8 * (high - low).max()
            coords = np.vstack((coords, np.clip(far, low - room, high + room)))
        heading, pitch = 31., 10.
        rotation = rot_y(heading * 4096 / 360.)
        oriented = coords @ rotation.T
        low, high = oriented.min(axis=0), oriented.max(axis=0)
        centre = rotation.T @ ((high + low) * .5)
        width, height, depth = high - low
        aspect = max(.25, view.width() / max(view.height(), 1))
        radius = max(.4, height * .58, width * .54 / aspect) + depth * .16
        view.scene_radius = radius
        view.camera_controls.stop_glide()
        view.camera_controls.frame(centre, radius, heading, pitch, margin=2.55, lift=.065)
        view.update()

    def _stand_on(self, points):
        """Put the floor under what is shown."""
        import numpy as np

        heights = np.asarray(points, dtype=float).reshape(-1, 3)[:, 1]
        if len(heights):
            self.view.floor_y = heights.min() - .02
            self.view.grid_size = max(.55, np.ptp(heights) * .31)

    def _stop_sound(self):
        if self.sink is not None:
            self.sink.reset()
        if self.audio_buffer is not None:
            self.audio_buffer.close()
            self.audio_buffer.deleteLater()
            self.audio_buffer = None

    def _start_sound(self):
        self._stop_sound()
        if not self.result['pcm']:
            return
        if self.sink is None:
            fmt = QAudioFormat()
            fmt.setSampleRate(44100)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            self.sink = QAudioSink(fmt, self)
            self.sink.setBufferSize(1470 * 4)
        self.audio_buffer = QBuffer(self)
        self.audio_buffer.setData(self.result['pcm'][self.tick * 1470 * 4:])
        self.audio_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.sink.start(self.audio_buffer)

    def _sync_timer(self, *_):
        self.timer.stop()
        transport_icons.set_glyph(self.play, 'pause' if self.play.isChecked() else 'play')
        self._stop_sound()
        if self.result and len(self.result['poses']) > 1 and self.play.isChecked() and self.isVisible():
            self._start_sound()
            self.epoch = monotonic() - self.tick / 30
            self.timer.start()

    def seek(self, frame):
        if not self.result:
            return
        self.play.setChecked(False)
        self._display(max(0, min(frame, len(self.result['poses'])-1)))

    def _display(self, tick):
        self.tick = tick
        for control in (self.slider, self.frame):
            with QSignalBlocker(control):
                control.setValue(tick)
        self.view.hidden_groups = set(self.result['hidden'][tick])
        self._drop_shadow()
        self.view.set_pose(self.result['poses'][tick], self.result['pivots'])

    def _step(self):
        tick = int((monotonic() - self.epoch) * 30)
        if tick >= len(self.result['poses']):
            self._display(self.result['loop'] or 0)
            self._sync_timer()
        elif tick != self.tick:
            self._display(tick)

    def showEvent(self, event):
        super().showEvent(event)
        self._start()
        self._sync_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()
        self._stop_sound()
        self.retry.stop()
