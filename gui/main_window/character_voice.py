"""Plays the recording of a line, or the sound of an action, clicked in the Characters tab."""

from pathlib import Path

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QObject
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

from formats.text import txtd
from gui.i18n import tr as _tr
from gui.level.events.decoders import VoiceDecode


class LineDecode(VoiceDecode):
    def __init__(self, link, bank, line, parent):
        QObject.__init__(self, parent)
        self.args, self.worker = (link, bank, line), None

    def run(self):
        link, bank, (chunk, _address, master, entry) = self.args
        try:
            link.set_masters(bank['entries'])
            result = link.clip_for(bank['entries'][master]['entries'][entry], master)
        except Exception as error:
            result = None, 0, str(error)
        self.emit_result(result)


class SoundDecode(VoiceDecode):
    def __init__(self, files, line, parent):
        QObject.__init__(self, parent)
        self.args, self.worker = (files, line), None

    def run(self):
        from game.events.event_preview import sound_samples

        (exe, overlay, snd), (area, action) = self.args
        try:
            result = sound_samples(exe, overlay, snd, area, action.sound, action.pitch)
        except Exception as error:
            result = None, 0, str(error)
        self.emit_result(result)


class LineVoice(QObject):
    """One player for a list of lines. `show` receives the text for the user."""

    def __init__(self, owner, show, parent):
        super().__init__(parent)
        self.owner, self.show = owner, show
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.links = {}  # {(disc, overlay, its time): VoiceLink}
        self.buffer = self.job = self.wanted = None

    def play(self, line):
        """`line` is (chunk, address, master, entry). The last line asked for is the one played."""
        self.stop()
        self.wanted = line
        if self.job is None:
            self._start()

    def stop(self):
        self.wanted = None
        self.player.stop()

    def _start(self):
        line = self.wanted
        try:
            job = self._decoder(line)
        except (OSError, ValueError, KeyError, IndexError) as error:
            self.wanted = None
            self.show(str(error))
            return
        self.show(_tr('Decoding the linked voice…'))
        self.job = job
        self.job.line = line
        self.job.decoded.connect(self._ready)
        self.job.start()

    def _decoder(self, line):
        return LineDecode(self._link(line[0]), self._bank(line[1]), line, self)

    def _bank(self, address):
        edit = self.owner.pending_txtd_edits.get(address)
        if edit and edit['kind'] == 'txtd':
            return edit['data']
        return txtd.preview(str(self.owner.dat_file), address, verbose=False)

    def _link(self, chunk):
        from formats.audio.voices.voice_link import VoiceLink

        image = self.owner.voice_image_path()
        if not image:
            raise ValueError(_tr('Attach the source disc to preview this voice line.'))
        overlay = self.owner.overlay_for_area(chunk)
        key = str(image), str(overlay), Path(overlay).stat().st_mtime_ns if overlay else 0
        if key not in self.links:
            link = VoiceLink()
            link.set_edit_store(self.owner.voice_edits)
            error = link.set_image(image)
            if error:
                raise ValueError(error)
            link.set_overlay(overlay)
            self.links[key] = link
        return self.links[key]

    def _ready(self, result):
        line = self.job.line
        self.job.deleteLater()
        self.job = None
        if self.wanted is None:
            self.show('')
            return
        if line != self.wanted:
            self._start()
            return
        samples, rate, note = result
        self.show(note)
        if samples is None:
            return
        self.buffer = QBuffer(self)
        self.buffer.setData(QByteArray(self._wave(samples, rate)))
        self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.buffer)
        self.player.play()

    def _wave(self, samples, rate):
        from formats.audio.xa import wav_bytes

        return wav_bytes(samples, rate, 1)


class ActionSound(LineVoice):
    """The same for sounds. `play` takes (area, Action)."""

    def _decoder(self, line):
        from game.builds import game_build

        main = self.owner.level_panel.main_path
        overlay = self.owner.bin_file_path(game_build.area_image(line[0]) + '.BIN')
        if not main or not overlay:
            raise ValueError(_tr('Open a game or project first.'))
        return SoundDecode((Path(main).read_bytes(), Path(overlay).read_bytes(), self._snd()), line, self)

    def _snd(self):
        """TOMBA2.SND with the changes made in the SFX tab, or the one of the project or disc."""
        edits = self.owner.snd_edits
        if edits.loaded():
            return edits.rebuild()
        beside = Path(self.owner.dat_file).with_name('TOMBA2.SND')
        if beside.is_file():
            return beside.read_bytes()
        image = self.owner.voice_image_path()
        if not image:
            raise ValueError(_tr('TOMBA2.SND was not found; attach the source disc to preview audio.'))
        from formats.audio.voices.voice import extract_file

        return extract_file(image, 'TOMBA2.SND')

    def _wave(self, samples, rate):
        from formats.audio.xa import wav_bytes_raw

        return wav_bytes_raw(samples.tobytes(), rate, 2)
