"""3D preview of the character selected in the Characters tab, with its animations."""

import os
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from game.builds import game_build
from game.characters import portrait
from gui.i18n import tr as _tr
from gui.level.events.decoders import VoiceDecode


class Reader:
    """The areas and textures already read, shared by the three lists."""

    def __init__(self):
        self.stamp = None
        self.stages = None
        self.vram = {}  # {chunk: (bytes, index image)}
        self.busy = False

    def read(self, files, name, number, member=0, action=None):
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
        if action and action.start:
            frames, loop = stage.act(actor, action.start, portrait.PREPARE.get(name, ((), 0))), 0
        else:
            frames, loop = stage.frames(actor, number)
        model, poses, pivots, hidden = stage.model(actor, frames)
        if action and action.start:
            poses = portrait.from_the_side(poses)
        elif motion:
            poses, hidden = portrait.moved(poses, hidden, loop, motion)
            loop = 0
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
        )


class ReadJob(VoiceDecode):
    def __init__(self, reader, files, name, number, member, action, parent):
        QObject.__init__(self, parent)
        self.args, self.worker = (reader, files, name, number, member, action), None

    def run(self):
        reader, *request = self.args
        try:
            result = reader.read(*request)
        except Exception as error:
            result = str(error)
        reader.busy = False
        self.emit_result(result)


class CharacterPreview(QWidget):
    TICK_MS = 33

    def __init__(self, owner, reader):
        super().__init__()
        self.owner, self.reader = owner, reader
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(260)
        self.member_box = QComboBox()
        self.member_box.currentIndexChanged.connect(self._pick_member)
        layout.addWidget(self.member_box)
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(_tr('Animation')))
        self.clip_box = QComboBox()
        self.clip_box.currentIndexChanged.connect(self._pick)
        row.addWidget(self.clip_box, 1)
        self.play = QCheckBox(_tr('Play', 'animation preview'))
        self.play.setChecked(True)
        self.play.toggled.connect(self._sync_timer)
        row.addWidget(self.play)
        layout.addWidget(self.bar)
        from formats.models.smst_viewer import SMSTViewer

        self.view = SMSTViewer(self)
        self.view.spread_action.setVisible(False)
        self.view.setMinimumSize(260, 260)
        layout.addWidget(self.view, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addStretch()
        self.timer = QTimer(self)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self._step)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(60)
        self.retry.timeout.connect(self._start)
        self.name = self.wanted = self.shown = None  # (name, animation number, member, action)
        self.job = self.result = None
        self.tick = 0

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

    def _member(self):
        return max(0, self.member_box.currentIndex())

    def refresh(self):
        """Read the character again, after its files changed."""
        if self.name:
            self._ask(self.clip_box.currentData())

    def _clear(self):
        self.timer.stop()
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
            self._ask(number)

    def show_action(self, action):
        """Play a `sounds.Action`, with its movement."""
        if action.start and self.name:
            self.play.setChecked(True)
            if self._member():
                self.member_box.setCurrentIndex(0)  # the actions are read from the first version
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
        self.reader.busy = True
        self.job = ReadJob(self.reader, files, name, number, member, action, self)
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
        if self.wanted or (name, member) != (self.name, self._member()):
            return  # something else was selected meanwhile
        if isinstance(result, str):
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
        view.set_vram(*result['vram'])
        view.model_data = result['model']
        view.hidden_groups = set(result['hidden'][0])
        view.pose_first_group, view.pose_spares, view.pose = 0, {}, None
        view.pose_pivots = result['pivots']
        view.prepare_buffers()
        view.set_pose(result['poses'][0], result['pivots'])
        if reframe:
            self._frame(action and (action.start or action.motion))
        self.tick = 0
        area = self.owner._area_names().get(result['chunk'], f"AREA_{result['chunk']:02X}")
        self.note.setText(
            _tr('{0} · {1} parts').format(area, len(result['poses'][0]))
            + ('' if result['clips'] else ' · ' + _tr('This model has no animation table.'))
        )
        self._sync_timer()

    def _frame(self, moves):
        """Point the camera at the character, or at the whole way it moves."""
        from gui.widgets.camera_controls import scene_of

        view, poses = self.view, self.result['poses']
        view.frame_model()
        if not moves:
            return
        points = []
        for tick in {round(n * (len(poses) - 1) / 11) for n in range(12)}:
            view.set_pose(poses[tick], self.result['pivots'])
            points.extend(view._positions())
        view.set_pose(poses[0], self.result['pivots'])
        view.camera_controls.glide_frame(*scene_of(points), heading=0.0, pitch=0.0)

    def _sync_timer(self, *_):
        if self.result and len(self.result['poses']) > 1 and self.play.isChecked() and self.isVisible():
            self.timer.start()
        else:
            self.timer.stop()

    def _step(self):
        poses = self.result['poses']
        self.tick += 1
        if self.tick >= len(poses):
            self.tick = self.result['loop'] or 0
        self.view.hidden_groups = set(self.result['hidden'][self.tick])
        self.view.set_pose(poses[self.tick], self.result['pivots'])

    def showEvent(self, event):
        super().showEvent(event)
        self._start()
        self._sync_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()
        self.retry.stop()
