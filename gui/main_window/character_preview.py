"""3D preview of the character selected in the Characters tab, with its animations."""

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from PyQt6.QtCore import QBuffer, QIODevice, QObject, QTimer, Qt, QSignalBlocker
from PyQt6.QtMultimedia import QAudioFormat, QAudioSink
from PyQt6.QtWidgets import (QComboBox, QMenu, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
                             QSlider, QSpinBox, QToolButton)

from game.builds import game_build
from formats.audio import transport_icons
from game.characters import dialogues, portrait, screens, showcase, stats
from gui.main_window.character_voice import sound_source, soundtrack
from gui.i18n import label_compound
from gui.i18n import tr as _tr
from gui.main_window.load_sign import LoadSign
from gui.level.events.decoders import VoiceDecode
from gui.level.scene.constants import PURIFIED_CHUNKS

SOUND_BUFFER = 44100 * 4 * 3 // 10  # 0.3 s: the window's thread fills it, and drawing holds that up
PATIENCE = 25  # looks, 60 ms apart, for the sign to be painted
REST = 30  # ticks a still character is shown after a line; only these repeat


@dataclass(frozen=True)
class Speech:
    """A line said by the character, in the place of a `sounds.Action`."""

    key: tuple  # (chunk, address, master, entry)
    acting: dialogues.Acting
    samples: object = field(default=None, compare=False, repr=False)
    rate: int = field(default=0, compare=False)
    start = motion = clip = None

    def label(self, _tr=str):
        return f'TXTD {self.key[2]}.{self.key[3]}'

    def ticks(self):
        return 0 if self.samples is None else math.ceil(len(self.samples) * 30 / self.rate)

    def pcm(self):
        """Stereo, at the rate of the sounds."""
        if self.samples is None:
            return None
        import numpy as np

        samples = np.asarray(self.samples, dtype=float)
        count = int(len(samples) * 44100 / self.rate)
        mono = np.interp(np.arange(count) * self.rate / 44100, np.arange(len(samples)), samples)
        return np.repeat(np.clip(mono, -32768, 32767).astype('<i2'), 2).tobytes()


class Reader:
    """The areas and textures already read, shared by the three lists."""

    def __init__(self):
        self.stamp = None
        self.stages = None
        self.vram = {}  # {(chunk, whether the font and menus are in it): (bytes, index image)}
        self.busy = False

    def _changed(self, files):
        """Whether a file is not the one read before. What was read from the old one is dropped."""
        stamp = {
            path: (os.stat(path).st_mtime_ns, os.stat(path).st_size)
            for paths in files.values()
            for path in (*paths, paths[2].with_name('TOMBA2.IMG'))
        }
        changed = self.stamp is None or any(self.stamp.get(p, s) != s for p, s in stamp.items())
        if changed:
            self.stages, self.vram, self.stamp = portrait.Stages(None), {}, {}
        self.stamp.update(stamp)
        self.stages.files = files.__getitem__
        return changed

    def read(self, files, name, number, member=0, action=None, source=None):
        """`files` is {area: (MAIN.EXE, overlay, TOMBA2.DAT, TOMBA2.IDX)}."""
        self._changed(files)
        speech = action if isinstance(action, Speech) else None
        if name == dialogues.STICKER:
            return self._sticker(files, member, speech)
        if speech:
            purified = speech.key[0] in PURIFIED_CHUNKS
            stage, actor, acting = self.stages.speaker(name, speech.acting, purified, files, member)
        else:
            stage, actor = self.stages.find(name, files, member)
        clips = stage.clips(actor)
        if number is None and clips:
            number = clips[0][0]
        motion = action and action.motion
        boss = name in stats.BOSSES
        take = showcase.Take(action, boss)
        if speech:
            frames, loop = stage.speak(actor, acting, speech.ticks())
            number = acting.clip
            if loop is None:
                frames, loop = [*frames, *frames[-1:] * REST], len(frames)
        elif action and action.start:
            frames, loop = stage.act(actor, action.start, portrait.PREPARE.get(name, ((), 0)), take,
                                     portrait.battle(name, stage.area)), 0
        else:
            frames, loop = stage.frames(actor, number)
        if not motion and not (action and action.start):
            take.stand(stage, actor)
        return self._packed(files, stage, actor, take, frames, loop, clips, number, source, motion, speech)

    def _packed(self, files, stage, actor, take, frames, loop, clips=(), number=None, source=None, motion=None,
                speech=None):
        """What CharacterPreview shows, from the parts of each tick and the effects of a Take."""
        ghost = set()
        if take.hold:
            addresses = take.hold.parts
            keys = dict.fromkeys((p.address, p.source) for parts in frames for p in parts)
            ghost = {i for i, (address, _) in enumerate(keys) if address in addresses}
        model, poses, pivots, hidden, fades = stage.model(actor, frames, empty=take.draws)
        for i in ghost:
            group = model['groups'][i]
            for v in range(group.first_vertex, group.first_vertex + group.vertex_count):
                model['vertex_colors'][v] = [1., .49, .73]
        cards = take.add_effects(model, hidden)
        if motion:
            poses, hidden = portrait.moved(poses, hidden, loop, motion)
            fades = [{}] * len(poses)
            loop = 0
        pcm, error = speech and speech.pcm(), ''
        if take.events and source is not None:
            try:
                pcm = soundtrack(source, files[stage.area][0], stage.overlay, stage.area, take.events, len(poses))
            except Exception as exc:
                error = str(exc)
        chunk = stage.chunk
        return dict(
            model=model, poses=poses, pivots=pivots, hidden=hidden, fades=fades, loop=loop, clips=clips,
            number=number, vram=self._textures(files[stage.area], chunk, take.flat), chunk=chunk, flat=take.flat,
            playing=take.playing or stage.playing(actor, number), animations=take.animations,
            ghost=ghost, cards=cards, floor=take.floor, events=take.events, impacts=take.impacts, pcm=pcm, audio_error=error,
        )


    def _textures(self, files, chunk, menus=False):
        if (chunk, menus) not in self.vram:
            from gui.level.loading.load_worker import load_vram
            from psx.vram_viewer import vram_index_image

            _exe, _overlay, dat, idx = files
            data = load_vram(str(dat), str(idx), chunk, (1, 0) if menus else (1,))
            self.vram = {(chunk, menus): (data, vram_index_image(data))}
        return self.vram[chunk, menus]

    def _sticker(self, files, member, speech):
        """The picture of a ghost. It does not move, also while a line is said."""
        import numpy as np

        area = portrait.STICKERS[member][1]
        model, chunk = portrait.sticker(files[area], area, member)
        said = speech.ticks() if speech else 0
        ticks = said + REST if speech else 1
        return dict(
            model=model, poses=[[(np.eye(3), np.zeros(3))]] * ticks, pivots=np.zeros((1, 3)),
            hidden=[set()] * ticks, fades=[{}] * ticks, loop=said, clips=[], number=None,
            vram=self._textures(files[area], chunk), chunk=chunk, playing=(None, None, None), ghost=set(),
            cards={}, floor=None, events=(), impacts=(), pcm=speech and speech.pcm(), audio_error='',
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
    def __init__(self, owner, reader, enemy=False, sign=None):
        """`sign`: the LoadSign of the window around it, instead of its own."""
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
        for widget in (back, self.play, self.stop_button, ahead):
            controls.addWidget(widget)
        controls.addWidget(self.slider, 1)
        controls.addWidget(self.frame)
        layout.addWidget(self.timeline)
        self.timeline.hide()
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.sign = sign or LoadSign()
        text = QHBoxLayout()
        if sign is None:
            text.addWidget(self.sign, 0, Qt.AlignmentFlag.AlignTop)
        text.addWidget(self.note, 1)
        layout.addLayout(text)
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
        self.patience = 0
        self.tick = 0
        self.then = None  # called with the next result that is shown
        self.heard = {}  # {(character, action): [(sound, pitch)] in the order they were played}
        self.danced = {}  # {(character, action): [what Stage.playing() gives] in the order they were played}

    def show_character(self, name):
        if name == self.name and self.result:
            return
        self.name = name
        names = portrait.members(name) if name else []
        self.member_box.blockSignals(True)
        self.member_box.clear()
        self.member_box.addItems([label_compound(each) if name == dialogues.STICKER else _tr(each) for each in names])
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
            self.go_to_animation(wanted=self.clip_box.currentData())

    def sounds_of(self, action):
        """[(sound, pitch)] an action has played here, or None before it was shown."""
        return self.heard.get((self.name, action))

    def animations_of(self, action):
        """The numbers of the animations an action has played here, or [] before it was shown."""
        return [number for _address, number, _step in self.danced.get((self.name, action), ())]

    def go_to_animation(self, action=None, wanted=None):
        """Open the animation of an action, or of the clip in the list, in the Indexed View. An action can
        play more than one: `wanted` is the number of one of them."""
        def go(result):
            entries = [result['playing'], *(playing for _tick, playing in result['animations'])]
            address, _number, step = next((entry for entry in entries if entry[1] == wanted), entries[0])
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
            action = (self.wanted or self.shown or (None,) * 4)[3]
            self._ask(self.clip_box.currentData(), None if isinstance(action, Speech) else action)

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
        self.sign.show_state(LoadSign.IDLE)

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
            acting = portrait.ACTING.get(self.name, 0)
            if self.member_box.count() and self._member() != acting:
                self.member_box.setCurrentIndex(acting)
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

    def say(self, key, acting, samples, rate):
        """Say a line, with the gesture its script starts for it."""
        if self.name:
            self.play.setChecked(True)
            self._ask(self.clip_box.currentData(), Speech(key, acting, samples, rate))

    def speaking(self):
        return bool(self.shown and isinstance(self.shown[3], Speech))

    def _ask(self, number, action=None):
        if not self.name:
            return
        self.timer.stop()
        self._stop_sound()
        self.wanted = self.name, number, self._member(), action
        self.note.setText(_tr('Reading the model…'))
        self.sign.show_state(LoadSign.READING)
        self.patience = PATIENCE
        self._start()

    def _start(self):
        """Start on the newest request. Only one runs at a time, and only for a visible preview."""
        if self.wanted is None or not self.isVisible():
            return
        self.patience -= 1
        # The sign is painted first: the reader leaves the window little time.
        if self.reader.busy or not self.sign.painted and self.patience > 0:
            self.retry.start()
            return
        (name, number, member, action), self.wanted = self.wanted, None
        try:
            files = self._files(name, member, action.acting.area if isinstance(action, Speech) else None)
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

    def _files(self, name, member, also=None):
        panel, window = self.owner.level_panel, self.owner
        if not window.dat_file or not panel.main_path:
            raise ValueError(_tr('Open a game or project first.'))
        dat, files = Path(window.dat_file), {}
        game_build.use(str(panel.main_path))
        areas = [place[0] for place in portrait.places(name, member)]
        for area in (*areas, *(() if also is None else (also,))):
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
            self.sign.show_state(LoadSign.IDLE)
            if action and self.result:
                self.note.setText(result)
            else:
                self._fail(result)
            return
        self.sign.show_state(LoadSign.DONE)
        first = self.result is None
        speech = isinstance(action, Speech)
        # The camera stays from one line to the next.
        reframe = first or action != self.shown[3] and not (speech and (self.speaking() or not self.enemy))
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
        view.flat = result.get('flat', False)
        view.set_vram(*result['vram'])
        view.model_data = result['model']
        view.hidden_groups = set(result['hidden'][0])
        view.fades = result['fades'][0]
        view.pose_first_group, view.pose_spares, view.pose = 0, {}, None
        view.pose_pivots = result['pivots']
        view.cards = result['cards']
        view.prepare_buffers()
        view.set_pose(result['poses'][0], result['pivots'])
        if reframe or self.enemy and not speech:
            self._frame(action and (action.start or action.motion))
        self.tick = 0
        end = len(result['poses']) - 1
        for control in (self.slider, self.frame):
            with QSignalBlocker(control):
                control.setRange(0, end)
                control.setValue(0)
        self.frame.setSuffix(f' / {end}')
        self.timeline.setVisible(end > 0)
        self._follow(0)
        if action and not speech:
            self.heard[self.name, action] = [(n, pitch) for _tick, n, pitch, _volume in result['events']]
            self.danced[self.name, action] = list(dict.fromkeys(playing for _tick, playing in result['animations']))
        cues = [f'{t} · 0x{n:02X}' for t, n, *_ in result['events']]
        self.slider.setToolTip('\n'.join(cues))
        area = self.owner._area_names().get(result['chunk'], f"AREA_{result['chunk']:02X}")
        self.note.setText(
            _tr('{0} · {1} parts').format(area, len(result['poses'][0]))
            + ('' if result['clips'] or name == dialogues.STICKER else
               ' · ' + _tr('This model has no animation table.'))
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
        facts = [name, action.label(str) if action else 'preview', area]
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

    def _frame(self, moves):
        """Use a fixed viewing angle and fit the whole action before the first frame."""
        import numpy as np
        from formats.models.smst_viewer import UNIT_SCALE
        from gui.widgets.camera_controls import scene_of

        view, poses = self.view, self.result['poses']
        if view.flat:
            view.camera_controls.stop_glide()
            shape = screens.WIDTH / screens.HEIGHT / max(view.width() / max(view.height(), 1), .1)
            radius = screens.HEIGHT / 2 * screens.UNIT / UNIT_SCALE * max(1, shape)
            view.camera_controls.frame((0, 0, 0), radius, 0., 0., margin=2.1)
            view.update()
            return
        if not self.enemy:
            if not moves:
                view.frame_model()
                view.stand_on(view._positions())
                return
            points = []
            for tick in {round(n * (len(poses) - 1) / 11) for n in range(12)}:
                view.set_pose(poses[tick], self.result['pivots'])
                points.extend(view._positions())
            view.set_pose(poses[0], self.result['pivots'])
            view.camera_controls.glide_frame(*scene_of(points), heading=0., pitch=0.)
            view.stand_on(points)
            return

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
        floor = self.result['floor']
        # Just under the shadow, which is a part of the scene.
        view.floor_y = low[1] - .045 if floor is None else -floor / UNIT_SCALE - .01
        view.grid_size = max(.55, (high[1] - low[1]) * .31)
        view.stand_middle = tuple((low[::2] + high[::2]) / 2)
        fx = [v for v in groups[len(poses[0]):] if len(v)]
        if fx:
            particles = np.vstack(fx) / UNIT_SCALE
            far = np.percentile(particles, (2, 98), axis=0)
            if self.result['impacts']:
                far = np.vstack((far, [point / UNIT_SCALE for _, point in self.result['impacts']]))
            # A shot can leave the picture: the character must not become tiny. With Tomba in it, the effects
            # surround the two of them. The attacks of a boss cross its whole arena.
            room = (.3 if self.result['ghost'] else 1.8 if floor is None else 2.7) * (high - low).max()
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

    def _stop_sound(self):
        if self.sink is not None:
            self.sink.reset()
        if self.audio_buffer is not None:
            self.audio_buffer.close()
            self.audio_buffer.deleteLater()
            self.audio_buffer = None

    def _start_sound(self):
        self._stop_sound()
        pcm = (self.result['pcm'] or b'')[self.tick * 1470 * 4:]
        if not pcm:
            return
        if self.sink is None:
            fmt = QAudioFormat()
            fmt.setSampleRate(44100)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            self.sink = QAudioSink(fmt, self)
            self.sink.setBufferSize(SOUND_BUFFER)
        self.audio_buffer = QBuffer(self)
        self.audio_buffer.setData(pcm)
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
        self.view.fades = self.result['fades'][tick]
        self.view.set_pose(self.result['poses'][tick], self.result['pivots'])
        self._follow(tick)

    def _follow(self, tick):
        """The list shows the animation an action plays at this tick."""
        number = next((p[1] for first, p in reversed(self.result['animations']) if first <= tick), None)
        at = -1 if number is None else self.clip_box.findData(number)
        if at >= 0 and not self.clip_box.view().isVisible():
            with QSignalBlocker(self.clip_box):
                self.clip_box.setCurrentIndex(at)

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
