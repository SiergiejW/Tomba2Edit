"""Listen to a background-music track from a dialog's picker: the BGM.XA piece
the combo box names, decoded by the Music tab's own machinery."""
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PyQt6.QtGui import QIcon
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from formats.audio import transport_icons
from gui.i18n import tr as _tr
from gui.level import pixel_icons


class TrackListener:
    def __init__(self, panel, dialog):
        self.panel = panel
        self.dialog = dialog
        self.player = QMediaPlayer(dialog)
        self.audio = QAudioOutput(dialog)
        self.player.setAudioOutput(self.audio)
        self.status = QLabel(dialog)
        self.status.setWordWrap(True)
        self._job = None
        self._buffer = None
        dialog.finished.connect(lambda _: self.stop())

    def row(self, box, default):
        """The combo box with a speaker, Play and Stop beside it."""
        speaker = QLabel()
        speaker.setPixmap(pixel_icons.pixmap('speaker', 16))
        play = QPushButton()
        stop = QPushButton()
        for button, glyph, tip in ((play, 'play', _tr('Listen to this track')), (stop, 'stop', _tr('Stop'))):
            button.setFixedSize(26, 22)
            transport_icons.set_glyph(button, glyph, tip)
        play.clicked.connect(lambda: self.play(box.currentData(), default))
        stop.clicked.connect(self.stop)
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(box, 1)
        layout.addWidget(speaker)
        layout.addWidget(play)
        layout.addWidget(stop)
        return holder

    def play(self, number, default):
        number = default if number is None or number < 0 else number
        key = f'BGM.XA:{number // 8}:{number % 8 + 1}'
        music = getattr(self.panel.window(), 'music_panel', None)
        piece = music._pieces.get(key) if music is not None else None
        if piece is None:
            self.status.setText(_tr('This track is not on the open disc image. Open the disc in the Music tab to listen.'))
            return
        self.stop()
        cached = music._cache.get(key)
        if cached is not None:
            self._start(cached)
            return
        from formats.audio.music_panel import _Decode
        lba, entry = piece
        overrides = dict(music._overrides() or {}) or None
        self.status.setText(_tr('Decoding...'))
        job = self._job = _Decode(key, music.image, lba, music._plays(lba, entry), overrides)
        job.done.connect(lambda k, wav, note: self._decoded(music, job, k, wav, note))
        job.start()

    def _decoded(self, music, job, key, wav, note):
        if job is not self._job:
            return                                  # another track was asked for meanwhile
        if wav is None:
            self.status.setText(_tr('Could not decode that channel: {0}').format(note))
            return
        music._cache[key] = wav
        self._start(wav)

    def _start(self, wav):
        self.status.setText(_tr('Playing.'))
        self._buffer = QBuffer(self.dialog)
        self._buffer.setData(QByteArray(wav))
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.audio.setVolume(1.0)
        self.player.setSourceDevice(self._buffer)
        self.player.play()

    def stop(self):
        self._job = None
        self.player.stop()
        self.status.setText('')
