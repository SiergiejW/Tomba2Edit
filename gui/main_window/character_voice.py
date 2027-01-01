"""Plays the recording of a line, or the sound of an action, clicked in the Characters tab."""

from pathlib import Path

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QObject
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

from formats.text import txtd
from gui.i18n import tr as _tr
from gui.level.events.decoders import VoiceDecode


def sound_source(owner):
    """Snapshot pending edits on the GUI thread. Unmodified banks can be read in the worker."""
    edits = owner.snd_edits
    if edits.loaded():
        return edits.rebuild()
    beside = Path(owner.dat_file).with_name('TOMBA2.SND')
    if beside.is_file():
        return beside
    image = owner.voice_image_path()
    if not image:
        raise ValueError(_tr('TOMBA2.SND was not found; attach the source disc to preview audio.'))
    return str(image)


def read_snd(source):
    if isinstance(source, Path):
        return source.read_bytes()
    if isinstance(source, str):
        from formats.audio.voices.voice import extract_file
        return extract_file(source, 'TOMBA2.SND')
    return source


def soundtrack(source, exe, overlay, area, events, ticks):
    """Stereo PCM, with the game's calls mixed at exact tick boundaries, including overlaps."""
    import numpy as np
    from game.events.event_preview import sound_samples

    snd, exe = read_snd(source), exe.read_bytes()
    mix = np.zeros((ticks * 1470, 2), dtype=np.int32)  # 44100 / 30
    clips = {}
    for tick, number, pitch, volume in events:
        key = number, pitch, volume
        if key not in clips:
            try:
                clips[key] = sound_samples(exe, overlay, snd, area, *key)[0]
            except ValueError:  # this level has no such sound: the game plays nothing either
                clips[key] = np.zeros((0, 2), dtype=np.int32)
        samples = clips[key]
        start = tick * 1470
        if getattr(samples, 'forever', False) and len(samples):
            samples = np.resize(samples, mix[start:].shape)
        target = mix[start:start + len(samples)]
        target += samples[:len(target)]
    return np.clip(mix, -32768, 32767).astype('<i2').tobytes()


class LineDecode(VoiceDecode):
    def __init__(self, image, overlay, edits, dat, bank, line, parent):
        QObject.__init__(self, parent)
        self.args, self.worker = (image, overlay, edits, dat, bank, line), None
        self.links = parent.links

    def run(self):
        image, overlay, edits, dat, bank, (_, address, master, entry) = self.args
        try:
            from formats.audio.voices.voice_link import VoiceLink

            key = str(image), str(overlay), Path(overlay).stat().st_mtime_ns if overlay else 0
            link = self.links.get(key)
            if link is None:
                link = VoiceLink()
                error = link.set_image(image)
                if error:
                    raise ValueError(error)
                link.set_overlay(overlay)
                self.links[key] = link
            link.set_edit_store(edits)
            if bank is None:
                bank = txtd.preview(dat, address, verbose=False)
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
            result = sound_samples(exe, overlay, read_snd(snd), area, action.sound, action.pitch)
        except Exception as error:
            result = None, 0, str(error)
        self.emit_result(result)


class LineVoice(QObject):
    """One player for a list of lines. `show` receives the text for the user."""

    def __init__(self, owner, show, parent, present=None):
        """`present`(line, samples or None, rate), if given, plays a decoded line instead of this player."""
        super().__init__(parent)
        self.owner, self.show, self.present = owner, show, present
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
            if self.present:
                self.present(line, None, 0)
            return
        self.show(_tr('Decoding the linked voice…'))
        self.job = job
        self.job.line = line
        self.job.decoded.connect(self._ready)
        self.job.start()

    def _decoder(self, line):
        image = self.owner.voice_image_path()
        if not image:
            raise ValueError(_tr('Attach the source disc to preview this voice line.'))
        edit = self.owner.pending_txtd_edits.get(line[1])
        bank = edit['data'] if edit and edit['kind'] == 'txtd' else None
        return LineDecode(image, self.owner.overlay_for_area(line[0]), self.owner.voice_edits,
                          str(self.owner.dat_file), bank, line, self)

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
        if self.present:
            self.present(line, samples, rate)
            return
        if samples is None:
            return
        previous = self.buffer
        self.buffer = QBuffer(self)
        self.buffer.setData(QByteArray(self._wave(samples, rate)))
        self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.buffer)
        if previous is not None:
            previous.deleteLater()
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
        return SoundDecode((Path(main).read_bytes(), Path(overlay).read_bytes(), sound_source(self.owner)), line, self)

    def _wave(self, samples, rate):
        from formats.audio.xa import wav_bytes_raw

        return wav_bytes_raw(samples.tobytes(), rate, 2)
