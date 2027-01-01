"""The Music tab.

    BGM.XA, DEMO.XA   streamed CD-XA: 8 interleaved channels of stereo ADPCM at 37800 Hz,
                      cut into tracks by formats/audio/music/bgm.py
    Track 2           an ordinary CD audio track, 44.1 kHz stereo PCM

The list and player are in formats/audio/audio_transport.py. Decoding a channel takes a few seconds,
so it runs on a worker thread and the result is kept.
"""

import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from formats.audio import audio_export
from formats.audio import audio_import
from formats.audio.music import bgm
from formats.audio.music import music_edit
from formats.audio.music import seq
from formats.audio.music import seq_notes
from formats.audio.voices import voice
from formats.audio import xa
from gui.widgets import mascot
from formats.audio.audio_transport import AudioTransport, clock
from gui.widgets.name_store import NameStore
from gui.widgets.waveform import Notes
from gui.i18n import tr as _tr, N_, label_compound

# The streamed music files, in the order they are listed.
STREAMS = ("BGM.XA", "DEMO.XA")

# Redbook audio: 44.1 kHz, 16-bit, stereo, and a 2-second pregap of
# silence at the front that the cue sheet accounts for.
CDDA_RATE = 44100
CDDA_BYTES_PER_SECOND = CDDA_RATE * 2 * 2
CDDA_PREGAP = 150 * 2352


class _Decode(QThread):
    """Decodes one track off the GUI thread.

    It uses the track's key and not its row, because sorting can move the row.
    """

    done = pyqtSignal(str, object, str)

    def __init__(self, key, image, lba, indices, overrides=None):
        super().__init__()
        self.key = key
        self.args = (image, lba, indices, overrides)

    def run(self):
        image, lba, indices, overrides = self.args
        try:
            with open(image, "rb") as f:
                samples, rate, speakers = xa.decode_channel(f, lba, indices, overrides=overrides)
            self.done.emit(
                self.key,
                xa.wav_bytes(samples, rate, speakers),
                f"{rate} Hz " f"{'stereo' if speakers == 2 else 'mono'}",
            )
        except Exception as exc:
            self.done.emit(self.key, None, str(exc))


class _Encode(QThread):
    """A replacement resampled, coded and staged, off the GUI thread."""

    progress = pyqtSignal(int)
    done = pyqtSignal(object, str)  # (sectors, was cut, seconds) or None, why not

    def __init__(self, store, image, lba, piece, frames, rate):
        super().__init__()
        self.args = (store, image, lba, piece, frames, rate)

    def run(self):
        store, image, lba, piece, frames, rate = self.args
        try:
            ready = music_edit.conform(frames, rate)
            ready, cut = music_edit.fit(ready, piece)
            used = music_edit.stage(
                store,
                image,
                lba,
                piece,
                ready,
                progress=lambda done, total: self.progress.emit(done * 100 // max(total, 1)),
            )
            self.done.emit((used, cut, len(ready) / music_edit.RATE), "")
        except Exception as exc:
            self.done.emit(None, str(exc))


class _Render(QThread):
    """One SEQ played on its VAB's instruments, off the GUI thread."""

    done = pyqtSignal(str, object, str)

    def __init__(self, key, data, at, snd, bank):
        super().__init__()
        self.key = key
        self.args = (data, at, snd, bank)

    def run(self):
        try:
            stereo, _used = seq.render(*self.args)
            self.done.emit(
                self.key,
                xa.wav_bytes_raw(seq.pcm(stereo), seq.RATE, 2),
                _tr("{0} Hz stereo, played with its sound bank").format(seq.RATE),
            )
        except Exception as exc:
            self.done.emit(self.key, None, str(exc))


class MusicPanel(QWidget):
    # Raised when a sequence is staged - see SfxPanel.edits_changed.
    edits_changed = pyqtSignal()

    """Play the music that is on the disc."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self._by_key = {}  # key -> (kind, payload)
        self._cache = {}
        self._decode = None
        self._pending_save = None  # (key, path) waiting on a decode
        self.names = NameStore("music")

        self.pick = QPushButton(_tr("Open ROM..."))
        self.pick.setToolTip(
            _tr(
                "Only needed if the disc was opened as a folder. Opening a BIN sets this "
                "automatically."
            )
        )
        self.pick.clicked.connect(self._browse)

        # Replacing a BGM track - formats/audio/music/music_edit.py. MainWindow sets the store for
        # staged disc sectors.
        self.edits = None
        self._pieces = {}  # key -> (lba, piece) for the streamed tracks
        self._encode = None
        self.replace = QPushButton(_tr("Replace Music..."))
        self.replace.setToolTip(
            _tr(
                "Replace the selected BGM track with an MP3 or WAV. The track's length is "
                "changed too, so it loops at its own end."
            )
        )
        self.replace.clicked.connect(self._replace)
        self.replace.setEnabled(False)
        self.restore = QPushButton(_tr("Restore Original"))
        self.restore.setToolTip(_tr("Restore the original music of the selected track"))
        self.restore.clicked.connect(self._restore)
        self.restore.setEnabled(False)
        self.transport = AudioTransport(
            source=_tr("Music"),
            columns=[N_("Index"), N_("Length"), N_("Stream"), N_("Channel"), N_("Track")],
            # Every piece of music can repeat, and Loop wins over going on to the next song. The
            # checkbox only means "when this song ends, play the next one". Selecting a row never
            # starts music (select_plays=False).
            autoplay_default=False,
            always_loopable=True,
            loop_beats_autoplay=True,
            select_plays=False,
            autoplay_label=_tr("Auto-advance"),
        )
        self.transport.wanted.connect(self._wanted)
        self.transport.renamed.connect(self._renamed)
        self.transport.save_requested.connect(self._save)

        # The sequenced music: SEQs played on the sound banks' instruments -
        # event jingles, loading, and what dialogue scripts start
        # (formats/audio/music/seq.py).
        self._snd = None
        self._seqs = {}  # key -> (data, offset, bank)
        self._seq_cache = {}
        self._render = None
        self.seq_names = NameStore("sequence")
        self.sfx_names = NameStore("sfx")
        # A second list on the same player; keys tell the two apart.
        self.sequence_list = self.transport.add_list(
            columns=[N_("Index"), N_("Length"), N_("Slot"), N_("From"), N_("Use"), N_("Instruments")],
            source=_tr("Sequences"),
            previews=True,
        )
        # A double click opens the piano roll here; Return and the button still play.
        self.sequence_list.cellDoubleClicked.disconnect()
        self.sequence_list.cellDoubleClicked.connect(lambda *_: self._edit_notes())
        # Only sequences get a thumbnail, because drawing their notes is fast. A track's thumbnail
        # would need XA decoding from the disc for every row. The big view above the seek bar shows
        # the track that is playing.
        self.transport.enable_previews(self._preview)

        self.export_all = QPushButton(_tr("Save all as WAV..."))
        self.export_all.setToolTip(
            _tr("Save all music tracks to a folder, using the names from this list")
        )
        self.export_all.clicked.connect(self._save_all)
        self.export_all.setEnabled(False)

        # Sequences are exported as MIDI, edited in any sequencer and imported back. MainWindow sets
        # snd_edits to the store that holds TOMBA2.SND, so that an imported sequence is saved with
        # the project.
        self.snd_edits = None
        self.read_overlay = None  # name -> bytes of the open game's or project's BIN file
        self._area_labels = {}
        self._seq_entries = []
        self.export_midi = QPushButton(_tr("Export MIDI..."))
        self.export_midi.setToolTip(
            _tr(
                "Export the selected sequence as a .mid. The note timing is exact, but the "
                "instruments are in the game's own sound bank, so it will sound different in "
                "other programs."
            )
        )
        self.export_midi.clicked.connect(self._export_midi)
        self.export_midi.setEnabled(False)

        self.edit_notes = QPushButton(_tr("Edit notes..."))
        self.edit_notes.setToolTip(
            _tr(
                "Open the selected sequence in a piano roll, where you can move and draw notes "
                "and see how much of the space shared by the ten sequences is used"
            )
        )
        self.edit_notes.clicked.connect(self._edit_notes)
        self.edit_notes.setEnabled(False)

        self.import_midi = QPushButton(_tr("Import MIDI..."))
        self.import_midi.setToolTip(
            _tr(
                "Replace the selected sequence with an edited .mid. The space for it on the disc "
                "is fixed, so the number of bytes used is shown after every import."
            )
        )
        self.import_midi.clicked.connect(self._import_midi)
        self.import_midi.setEnabled(False)

        self.status = QLabel(
            _tr(
                "No disc open. The music is streamed CD-XA audio, which is only in a raw data "
                "track, not in a CD folder or an ISO."
            )
        )
        self.status.setWordWrap(True)

        top = QHBoxLayout()
        top.addWidget(self.pick)
        top.addWidget(self.replace)
        top.addWidget(self.restore)
        top.addStretch(1)
        top.addWidget(self.edit_notes)
        top.addWidget(self.export_midi)
        top.addWidget(self.import_midi)
        top.addWidget(self.transport.save_wav)
        top.addWidget(self.transport.save_mp3)
        top.addWidget(self.export_all)

        def column(title, table):
            holder = QWidget()
            inner = QVBoxLayout(holder)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.addWidget(QLabel(_tr('<b>{0}</b>').format(title)))
            inner.addWidget(table, 1)
            return holder

        # Two lists, one player: the controls under them play from
        # whichever list was picked from last.
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(column("BGM", self.transport.lists[0]))
        split.addWidget(column(_tr("Sequences"), self.sequence_list))
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(split, 1)
        layout.addWidget(self.transport)
        layout.addWidget(mascot.beside(self.status))

    # --- opening ------------------------------------------------------

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Open the disc's data track"), "", _tr("Disc track (*.bin *.img);;All files (*)")
        )
        if path:
            self.set_image(path)

    def set_edit_store(self, store):
        """The store for staged disc sectors, shared by replaced music and replaced dialogue."""
        self.edits = store

    def replaced(self):
        """How many pieces of music are waiting to be written."""
        return music_edit.count(self.edits)

    def set_image(self, path):
        """List all music on the disc."""
        self.transport.stop()
        self._cache.clear()
        self._by_key = {}
        self._pieces = {}
        self._load_sequences(path)
        try:
            exe = voice.extract_file(path, "MAIN.EXE")
            for name in STREAMS:
                where = voice.find_file(path, name)
                if not where:
                    continue
                lba, sectors = where
                with open(path, "rb") as f:
                    found = bgm.pieces(f, lba, sectors, exe)
                per_channel = {}
                for piece in found:
                    per_channel[piece["channel"]] = per_channel.get(piece["channel"], 0) + 1
                for piece in found:
                    piece["of"] = per_channel[piece["channel"]]
                    self._pieces[f"{name}:{piece['channel']}:{piece['ordinal'] + 1}"] = (lba, piece)
        except Exception as exc:
            self.status.setText(_tr('Could not read the disc: {0}').format(exc))
            return
        if not self._pieces:
            self.status.setText(
                _tr("{0} has no streamed music. An ISO or a CD folder cannot contain it.").format(
                    os.path.basename(path)
                )
            )
            self.transport.set_entries([])
            self.export_all.setEnabled(False)
            self.replace.setEnabled(False)
            self.restore.setEnabled(False)
            return
        self.image = path
        disc = self.names.load(path)
        count = self._fill()
        self.export_all.setEnabled(True)
        self.replace.setEnabled(self.edits is not None)
        self.restore.setEnabled(self.edits is not None)
        self.status.setText(
            _tr("{0}: {1} music track(s)").format(os.path.basename(path), count)
            + (_tr(', {0} named ({1}).').format(len(self.names.names()), disc) if disc else ".")
            + _tr(
                " Decoding a track takes a few seconds the first time. Select one and press F2, "
                "or Rename, to name it."
            )
        )

    def _overrides(self):
        """Staged sectors, if they are this disc's."""
        if self.edits is not None and self.edits.image == self.image and self.edits.sectors:
            return self.edits.sectors
        return None

    def _plays(self, lba, piece):
        """The sectors a piece plays: its own length if it was replaced."""
        length = music_edit.staged_length(self.edits, piece) if self._overrides() else None
        return piece["room"][:length] if length else piece["indices"]

    def _fill(self, select=None):
        """The BGM list from the pieces in hand. Returns how many rows."""
        entries = []
        self._by_key = {}
        for key, (lba, piece) in self._pieces.items():
            stem = key.split(".")[0]
            indices = self._plays(lba, piece)
            self._by_key[key] = ("xa", (lba, indices))
            swapped = self._overrides() is not None and music_edit.staged(self.edits, lba, piece)
            track = f"{piece['ordinal'] + 1} of {piece['of']}" if piece["of"] > 1 else ""
            entries.append(
                (
                    key,
                    f"{stem} {len(entries) + 1}",
                    (
                        len(entries) + 1,
                        clock(len(indices) * music_edit.FRAMES * 1000 // music_edit.RATE),
                        stem + (" (replaced)" if swapped else ""),
                        piece["channel"],
                        track,
                    ),
                )
            )
        audio = self._audio_track(self.image)
        if audio:
            size = os.path.getsize(audio) - CDDA_PREGAP
            self._by_key["TRACK2"] = ("cdda", audio)
            entries.append(
                (
                    "TRACK2",
                    "Track 2",
                    (len(entries) + 1, clock(size * 1000 // CDDA_BYTES_PER_SECOND), "CD audio", "", ""),
                )
            )
        self.transport.set_entries(entries, self.names.names())
        if select is not None:
            self._select(select)
        return len(entries)

    def _select(self, key):
        table = self.transport.lists[0]
        for row in range(table.rowCount()):
            table.setCurrentCell(row, table.name_col)
            if self.transport.key_in(table) == key:
                return
        if table.rowCount():
            table.setCurrentCell(0, table.name_col)

    # --- music of the user's own ---------------------------------------

    def _selected_piece(self):
        """(key, lba, piece) for the BGM list's row, or None, with the reason in the status line."""
        key = self.transport.key_in(self.transport.lists[0])
        if key == "TRACK2":
            self.status.setText(
                _tr(
                    "Track 2 is plain CD audio in a separate file next to the data track. It "
                    "cannot be replaced here."
                )
            )
            return None
        if key not in self._pieces:
            self.status.setText(_tr("Select a track in the BGM list on the left first."))
            return None
        lba, piece = self._pieces[key]
        if piece["entry"] is None:
            self.status.setText(
                _tr(
                    "MAIN.EXE has no track table entry for {0}, so its length cannot be changed. "
                    "Only BGM.XA's tracks can be replaced."
                ).format(key.split(':')[0])
            )
            return None
        if self.edits is None:
            self.status.setText(
                _tr("Open the disc or a project first, so that the replacement can be saved.")
            )
            return None
        return key, lba, piece

    def _replace(self):
        chosen = self._selected_piece()
        if chosen is None:
            return
        key, lba, piece = chosen
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Replace {0} with...").format(self._caption(key)), "", _tr(audio_import.FILTER)
        )
        if not path:
            return
        self.transport.stop()
        self.status.setText(_tr('Reading {0}...').format(os.path.basename(path)))
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            frames, rate = audio_import.load(path)
            sounding = audio_import.trim_end(frames)
        except audio_import.AudioImportError as exc:
            self.status.setText(str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        if not len(sounding):
            self.status.setText(_tr("{0} is completely silent.").format(os.path.basename(path)))
            return
        name = os.path.basename(path)
        length, holds = len(sounding) / rate, music_edit.seconds(piece)
        if (
            length > holds
            and QMessageBox.question(
                self,
                _tr("Longer than the slot"),
                _tr(
                    "{0} is {1} long. The space for this track on the disc is {2} long, and the "
                    "next track starts right after it. A different audio quality does not change "
                    "this.\n\nCut it to {3}, with a fade-out over the last second? It will loop "
                    "from there to the start."
                ).format(name, clock(int(length * 1000)), clock(int(holds * 1000)), clock(int(holds * 1000))),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            != QMessageBox.StandardButton.Yes
        ):
            self.status.setText(_tr("Nothing was replaced."))
            return
        self._stop_decode()
        self.replace.setEnabled(False)
        self.restore.setEnabled(False)
        self._encode = _Encode(self.edits, self.image, lba, piece, frames, rate)
        self._encode.progress.connect(
            lambda percent: self.status.setText(_tr("Encoding {0} for the disc... {1}%").format(name, percent))
        )
        self._encode.done.connect(lambda result, why: self._replaced(key, piece, name, result, why))
        self.status.setText(_tr('Resampling {0} to {1} Hz...').format(name, music_edit.RATE))
        self._encode.start()

    def _replaced(self, key, piece, name, result, why):
        self.replace.setEnabled(True)
        self.restore.setEnabled(True)
        if result is None:
            self.status.setText(_tr('Could not replace it: {0}').format(why))
            return
        used, cut, length = result
        self._cache.pop(key, None)
        self._fill(select=key)
        self.edits_changed.emit()
        self.status.setText(
            _tr('{0} is now {1}, {2}').format(self._caption(key), name, clock(int(length * 1000)))
            + (_tr(" - shortened, with a fade-out") if cut else "")
            + _tr(
                ". It loops at its own end: the track's length goes from {0} to {1} sectors in "
                "MAIN.EXE when the ROM is built. Preview plays the encoded audio; the game also "
                "applies its Music volume and mixer attenuation. Save the project to keep it, or "
                "use Build ROM to write it to the disc."
            ).format(len(piece['indices']), used + 1)
        )

    def _restore(self):
        chosen = self._selected_piece()
        if chosen is None:
            return
        key, lba, piece = chosen
        if not music_edit.staged(self.edits, lba, piece):
            self.status.setText(_tr("{0} already has the disc's original music.").format(self._caption(key)))
            return
        self.transport.stop()
        music_edit.unstage(self.edits, lba, piece)
        self._cache.pop(key, None)
        self._fill(select=key)
        self.edits_changed.emit()
        self.status.setText(_tr("{0} has the disc's original music again.").format(self._caption(key)))

    @staticmethod
    def _audio_track(path):
        """The second track of the bin/cue, if it is in the same folder as the first."""
        folder, stem = os.path.dirname(path), os.path.basename(path)
        if "Track 1" not in stem:
            return None
        candidate = os.path.join(folder, stem.replace("Track 1", "Track 2"))
        return candidate if os.path.exists(candidate) else None

    # --- playing ------------------------------------------------------

    def play_sequence(self, slot, overlay):
        """Select and play the sequence that the game keeps under a number. `overlay`: the program it is
        looked for first, such as 'A05'. Returns whether there is one."""
        found = [key for key, (_data, _at, _bank, number, _origin) in self._seqs.items() if number == slot]
        found.sort(key=lambda key: self._seqs[key][4] != overlay)
        return bool(found) and self._go(found[0])

    def play_song(self, number):
        """Select and play a streamed song by the game's number for it."""
        ending = f":{number >> 3 & 7}:{(number & 7) + 1}"
        key = next((key for key in self._by_key if key.endswith(ending)), None)
        return bool(key) and self._go(key)

    def _go(self, key):
        if self.transport.select_key(key) < 0:
            return False
        self._wanted(key)
        return True

    def _wanted(self, key):
        if key in self._seqs:
            self._seq_wanted(key)
        else:
            self._request(key, play=True)

    def _request(self, key, play):
        """Make sure `key` is decoded, then play or save it.

        Track 2 is already PCM, so it does not go through the worker.
        """
        if key not in self._by_key:
            return
        cached = self._cache.get(key)
        if cached is not None:
            self._ready(key, cached, play)
            return
        kind, payload = self._by_key[key]
        if kind == "cdda":
            # The pregap is dropped so it starts on the music rather
            # than on two seconds of silence.
            with open(payload, "rb") as f:
                f.seek(CDDA_PREGAP)
                wav = xa.wav_bytes_raw(f.read(), CDDA_RATE, 2)
            self._cache[key] = wav
            self.status.setText(_tr("Track 2: CD audio, 44100 Hz stereo."))
            self._ready(key, wav, play)
            return
        lba, indices = payload
        self._stop_decode()
        self.status.setText(_tr("Decoding...") if play else _tr("Decoding to save..."))
        # A copy of what is staged: a replacement can be coded while this runs.
        overrides = dict(self._overrides() or {}) or None
        self._decode = _Decode(key, self.image, lba, indices, overrides)
        self._decode.done.connect(self._decoded)
        self._decode.start()

    def _decoded(self, key, wav, note):
        if wav is None:
            self.status.setText(_tr('Could not decode that channel: {0}').format(note))
            self._pending_save = None
            return
        self._cache[key] = wav
        self.status.setText(_tr("{0} - decoded and cached.").format(note))
        self._ready(key, wav, play=self.transport.current_key() == key)

    def _ready(self, key, wav, play):
        """A track's audio is in hand: play it, and write it if one was
        asked for while it was still decoding."""
        if self._pending_save and self._pending_save[0] == key:
            _key, path = self._pending_save
            self._pending_save = None
            self._write(path, wav)
        elif play:
            self.transport.show_wave(wav, self._caption(key))
            self.transport.play_bytes(wav)

    def _caption(self, key):
        name = self.names.get(key) or self.seq_names.get(key) or ""
        return name or key

    # --- the previews -------------------------------------------------

    def _preview(self, key):
        """What the thumbnail column draws for `key` - sequences only.

        Cheap by construction: reading a SEQ's events is a parse, with
        nothing decoded and no disc touched."""
        return self._sequence_notes(key) if key in self._seqs else None

    def _sequence_notes(self, key):
        """A sequence as notes, without rendering a note of audio."""
        held = self._seqs.get(key)
        if held is None:
            return None
        data, at, _bank, _slot, _origin = held
        try:
            notes, others = seq_notes.to_notes(seq.events(data, at))
        except Exception:
            return None
        return Notes([(n.tick, n.length, n.channel, n.key) for n in notes], seq_notes.span(notes, others))

    # --- naming and saving --------------------------------------------

    def _renamed(self, key, name):
        store = self.seq_names if key in self._seqs else self.names
        path = store.rename(key, name)
        self.status.setText(
            (_tr('Named {0}.').format(key) if name else _tr('Cleared the name for {0}.').format(key))
            + (
                _tr(' Saved to {0}.').format(os.path.basename(path))
                if path
                else _tr(" No disc serial found, so the name was not saved.")
            )
        )

    def _save(self, key, path):
        """Save a piece of music. If it is not decoded yet, the worker decodes it first, which takes
        a few seconds.
        """
        if key in self._seqs:
            self._seq_save(key, path)
            return
        cached = self._cache.get(key)
        if cached is not None:
            self._write(path, cached)
            return
        self._pending_save = (key, path)
        self._request(key, play=False)

    def _save_all(self):
        """Write every piece of music into a folder. Decodes each one
        that isn't already cached in turn, which for the streamed
        channels can take a while - the status line tracks progress."""
        folder = QFileDialog.getExistingDirectory(self, _tr("Save all music to..."))
        if not folder:
            return
        self._stop_decode()
        total = len(self._by_key)
        for row, key in enumerate(self._by_key, 1):
            name = self.names.get(key)
            stem = audio_export.safe_name(f"{row:02d}_{key}" + (f"_{name}" if name else ""))
            self.status.setText(_tr('Saving {0}/{1}: {2}...').format(row, total, stem))
            # This decodes on the GUI thread, one track after another -
            # pump the event loop so the status line above actually
            # updates and the window doesn't read as hung while it does.
            QApplication.processEvents()
            try:
                wav = self._decode_sync(key)
                audio_export.save(os.path.join(folder, f"{stem}.wav"), wav)
            except Exception as exc:
                self.status.setText(_tr('Stopped at {0}: {1}').format(stem, exc))
                return
        self.status.setText(_tr("Wrote {0} music track(s) to {1}.").format(total, folder))

    def _decode_sync(self, key):
        """The bytes for `key`, decoded and cached right here instead of in the worker thread. Only
        for _save_all().
        """
        if key in self._cache:
            return self._cache[key]
        kind, payload = self._by_key[key]
        if kind == "cdda":
            with open(payload, "rb") as f:
                f.seek(CDDA_PREGAP)
                wav = xa.wav_bytes_raw(f.read(), CDDA_RATE, 2)
        else:
            lba, indices = payload
            with open(self.image, "rb") as f:
                samples, rate, speakers = xa.decode_channel(f, lba, indices, overrides=self._overrides())
            wav = xa.wav_bytes(samples, rate, speakers)
        self._cache[key] = wav
        return wav

    def _write(self, path, wav):
        try:
            audio_export.save(path, wav)
        except Exception as exc:
            self.status.setText(_tr('Could not save: {0}').format(exc))
            return
        self.status.setText(_tr('Wrote {0}.').format(os.path.basename(path)))

    def _stop_decode(self):
        if self._decode is not None and self._decode.isRunning():
            self._decode.requestInterruption()
            self._decode.wait(8000)
        self._decode = None

    # --- sequenced music ----------------------------------------------

    def set_area_labels(self, labels):
        """{"A05.BIN": the level it is of}, shown beside where a sequence comes from."""
        self._area_labels = {name.upper(): label for name, label in (labels or {}).items()}
        self._fill_sequences()

    def _fill_sequences(self):
        def named(origin):
            label = self._area_labels.get(f"{origin}.BIN")
            return f"{origin} ({label_compound(label)})" if label else origin

        self.transport.set_entries(
            [
                (key, text, (*values[:3], named(values[3]), *values[4:]))
                for key, text, values in self._seq_entries
            ],
            self.seq_names.names(),
            table=self.sequence_list,
        )

    def _overlay_bytes(self, path, name):
        """An area's BIN file with its staged sequences: the open project's before the disc's."""
        try:
            data = self.read_overlay(f"{name}.BIN") if self.read_overlay else None
        except OSError:
            data = None
        data = data or voice.extract_file(path, f"{name}.BIN")
        return self.snd_edits.overlay(name, data) if self.snd_edits is not None else data

    def _stage(self, chosen, blob):
        """Stage a replacement for a sequence in TOMBA2.SND or in an overlay. Returns its byte
        budget.
        """
        _key, data, at, _bank, slot, origin = chosen
        if origin == "TOMBA2.SND":
            return self.snd_edits.stage_sequence(slot, blob)
        return self.snd_edits.stage_overlay(origin, data, at, blob)

    def _load_sequences(self, path):
        """List every SEQ: TOMBA2.SND's ten, then the overlays' own."""
        self._seqs, self._seq_cache = {}, {}
        # The edited TOMBA2.SND when there is one, so an imported
        # sequence plays back straight away and the list shows its new
        # length - the disc's own copy is only the starting point.
        snd = None
        if self.snd_edits is not None and self.snd_edits.loaded():
            try:
                snd = self.snd_edits.rebuild()
            except Exception:
                snd = None
        if snd is None:
            try:
                snd = voice.extract_file(path, "TOMBA2.SND")
            except Exception:
                snd = None
            if snd and self.snd_edits is not None:
                self.snd_edits.set_source(snd)
        self._snd = snd
        if not snd:
            self._seq_entries = []
            self.transport.set_entries([], table=self.sequence_list)
            return
        self.sfx_names.load(path)
        instruments = self.sfx_names.names()
        found = [
            (slot, "TOMBA2.SND", snd, at, seq.MUSIC_BANK, _tr(seq.RESIDENT_USES.get(slot, "")))
            for slot, at in seq.resident(snd)
        ]
        for name in seq.OVERLAY_SLOTS:
            try:
                data = self._overlay_bytes(path, name)
            except Exception:
                data = None
            for slot, at in seq.overlay(name, data or b""):
                found.append((slot, name, data, at, seq.bank_for(name), _tr(seq.AREA_USES.get(slot, ""))))
        entries = []
        for number, (slot, origin, data, at, bank, use) in enumerate(found, 1):
            key = f"{origin}:{at:X}"
            # The slot and the source file are included, because importing needs them.
            self._seqs[key] = (data, at, bank, slot, origin)
            try:
                _notes, length = seq.perform(data, at)
                used = seq.played(data, at, snd, bank)
            except Exception:
                length, used = 0.0, set()
            named = sorted({instruments.get(f"{b}:{v}", "") for b, v in used} - {""})
            entries.append(
                (
                    key,
                    f"SEQ {number}",
                    (
                        number,
                        clock(int(length * 1000)),
                        "" if slot is None else slot,
                        origin,
                        use,
                        ", ".join(named),
                    ),
                )
            )
        self.seq_names.load(path)
        self._seq_entries = entries
        self._fill_sequences()
        # Enabled as soon as the list has any sequences. The list has no signal for a changed
        # selection.
        self.export_midi.setEnabled(bool(self._seqs))
        self.edit_notes.setEnabled(bool(self._seqs) and self.snd_edits is not None)
        self.import_midi.setEnabled(bool(self._seqs) and self.snd_edits is not None)

    # --- sequences out as MIDI, and back ------------------------------

    def _selected_sequence(self):
        """(key, data, at, bank, slot, origin) for the picked sequence.

        Reads the sequence list directly, because the transport may be connected to the BGM list.
        """
        key = self.transport.key_in(self.sequence_list)
        if key in self._seqs:
            return (key,) + self._seqs[key]
        return None

    def _export_midi(self):
        """Export through a dialog that plays the result first.

        A SEQ's program numbers refer to the game's sound bank, so the .mid sounds different in
        other programs. The dialog lets the user hear this before saving - see
        formats.audio.music.midi_export.
        """
        from formats.audio.music.midi_export import MidiExportDialog

        chosen = self._selected_sequence()
        if chosen is None:
            self.status.setText(_tr("Select a sequence on the right first."))
            return
        key, data, at, _bank, slot, origin = chosen
        name = self.seq_names.names().get(key) or (
            _tr('{0} slot {1}').format(origin, slot) if slot is not None else f"{origin} {at:X}"
        )
        suggested = "".join(c for c in name if c.isalnum() or c in " -_") + ".mid"
        try:
            dialog = MidiExportDialog(data, at, suggested, parent=self)
        except (ValueError, OSError) as exc:
            self.status.setText(_tr('Could not read that sequence: {0}').format(exc))
            return
        if not dialog.exec() or not dialog.saved_path:
            return
        resolution, _tempo = seq.header(data, at)
        extra = (
            _tr(" Its sound was saved next to it as {0}.").format(os.path.basename(dialog.saved_audio))
            if dialog.saved_audio
            else ""
        )
        self.status.setText(
            _tr(
                "Wrote {0} - {1} ticks per beat.{2} Keep this division and a single track when "
                "you save the edited file, because a SEQ does not support anything else."
            ).format(os.path.basename(dialog.saved_path), resolution, extra)
        )

    def _edit_notes(self):
        """Open the piano roll on the selected sequence."""
        from formats.audio.sounds import snd_edit
        from formats.audio.music.seq_editor import SequenceEditor

        chosen = self._selected_sequence()
        if chosen is None:
            self.status.setText(_tr("Select a sequence on the right first."))
            return
        key, data, at, _bank, slot, origin = chosen
        if self.snd_edits is None or not self.snd_edits.loaded():
            self.status.setText(
                _tr(
                    "The music file isn't loaded, so the sequence cannot be edited. Open the "
                    "disc or a project first."
                )
            )
            return
        shared = origin == "TOMBA2.SND"

        def budget(blob):
            state = (
                self.snd_edits.would_fit(slot, blob)
                if shared
                else self.snd_edits.fits_overlay(data, at, blob)
            )
            fits = state["free"] >= 0
            if shared:
                text = (
                    _tr('{0} of {1} bytes used across all ten - {2} free.')
                    if fits
                    else _tr("{0} bytes too big for the {1} shared by the ten sequences.")
                )
            else:
                text = (
                    _tr("{0} of its {1} bytes in {3} used - {2} free.")
                    if fits
                    else _tr("{0} bytes too big for its {1} bytes in {2}.")
                )
            if fits:
                return text.format(state['used'], state['capacity'], state['free'], origin), True
            return text.format(-state['free'], state['capacity'], origin), False

        editor = SequenceEditor(
            data,
            at,
            slot if slot is not None else origin,
            budget=budget,
            snd=self._snd,
            bank=_bank,
            instrument_names=self._instrument_names(_bank),
            parent=self,
        )
        if not editor.exec() or editor.result_blob is None:
            return
        try:
            state = self._stage(chosen, editor.result_blob)
        except snd_edit.SndEditError as exc:
            self.status.setText(str(exc))
            return
        self.edits_changed.emit()
        self._seq_cache.pop(key, None)
        self._load_sequences(self.image)
        if not shared:
            self.status.setText(
                _tr(
                    'The sequence in {0} was changed - {1} of its {2} bytes used. Save the project to keep it, or Build ROM to hear it in the game.'
                ).format(origin, state['used'], state['capacity'])
            )
            return
        self.status.setText(
            _tr(
                'Slot {0} edited - sequences now use {1} of {2} bytes, {3} free. Play it to hear it; save the project to keep it.'
            ).format(slot, state['used'], state['capacity'], state['free'])
        )

    def _instrument_names(self, bank):
        """{program: what its samples are called}, where they are named.

        The SFX tab lets waveforms be named and those names are on the
        disc beside it; a program is a handful of waveforms, so the
        names it reaches are the closest thing to an instrument name
        this game has. Unnamed programs simply show their number."""
        try:
            programs = seq.instruments(self._snd, bank)
        except Exception:
            return {}
        known = self.sfx_names.names()
        out = {}
        for program, (_volume, _pan, tones) in programs.items():
            found = []
            for tone in tones:
                name = known.get(f"{bank}:{tone.vag}")
                if name and name not in found:
                    found.append(name)
            if found:
                out[program] = ", ".join(found[:2])
        return out

    def _import_midi(self):
        from formats.audio.music import midi
        from formats.audio.sounds import snd_edit

        chosen = self._selected_sequence()
        if chosen is None:
            self.status.setText(_tr("Select a sequence on the right first."))
            return
        key, data, at, _bank, slot, origin = chosen
        if self.snd_edits is None or not self.snd_edits.loaded():
            self.status.setText(
                _tr(
                    "The music file isn't loaded, so a sequence cannot be imported. Open the "
                    "disc or a project first."
                )
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Import a MIDI over this sequence"), "", _tr("MIDI file (*.mid *.midi);;All files (*)")
        )
        if not path:
            return
        resolution, _tempo = seq.header(data, at)
        try:
            with open(path, "rb") as f:
                blob = midi.to_seq(f.read(), resolution=resolution)
        except (OSError, midi.MidiError, ValueError) as exc:
            self.status.setText(_tr("Couldn't use that MIDI: {0}").format(exc))
            return
        try:
            state = self._stage(chosen, blob)
        except snd_edit.SndEditError as exc:
            self.status.setText(str(exc))
            return
        self.edits_changed.emit()

        self._seq_cache.pop(key, None)
        self._load_sequences(self.image)
        if origin != "TOMBA2.SND":
            self.status.setText(
                _tr(
                    'The sequence in {0} was changed - {1} of its {2} bytes used. Save the project to keep it, or Build ROM to hear it in the game.'
                ).format(origin, state['used'], state['capacity'])
            )
            return
        self.status.setText(
            _tr(
                'Slot {0} replaced from {1}. Sequences now use {2} of {3} bytes - {4} free. Save the project to keep it, or Build ROM to hear it in the game.'
            ).format(slot, os.path.basename(path), state['used'], state['capacity'], state['free'])
        )

    def _seq_wanted(self, key):
        if key not in self._seqs or self._snd is None:
            return
        cached = self._seq_cache.get(key)
        if cached is not None:
            self.transport.play_bytes(cached)
            return
        self._stop_render()
        self.status.setText(_tr("Playing the sequence on its instruments..."))
        data, at, bank, _slot, _origin = self._seqs[key]
        self._render = _Render(key, data, at, self._snd, bank)
        self._render.done.connect(self._seq_rendered)
        self._render.start()

    def _seq_rendered(self, key, wav, note):
        if wav is None:
            self.status.setText(_tr('Could not render that sequence: {0}').format(note))
            return
        self._seq_cache[key] = wav
        self.status.setText(_tr("{0} - rendered and cached.").format(note))
        if self.transport.current_key() == key:
            self._show_sequence(key)
            self.transport.play_bytes(wav)

    def _show_sequence(self, key):
        """Show the sequence's notes in the big view instead of the waveform. The cursor works the
        same way.
        """
        preview = self._sequence_notes(key)
        if preview is None:
            self.transport.clear_wave()
            return
        self.transport.show_sequence(
            preview.notes,
            preview.span,
            _tr('{0}  -  {1} notes').format(self._caption(key), len(preview.notes)),
        )

    def _seq_save(self, key, path):
        if key not in self._seqs or self._snd is None:
            return
        if key not in self._seq_cache:
            data, at, bank, _slot, _origin = self._seqs[key]
            stereo, _used = seq.render(data, at, self._snd, bank)
            self._seq_cache[key] = xa.wav_bytes_raw(seq.pcm(stereo), seq.RATE, 2)
        self._write(path, self._seq_cache[key])

    def _stop_render(self):
        if self._render is not None and self._render.isRunning():
            self._render.wait(10000)
        self._render = None

    def closeEvent(self, event):
        self.transport.stop()
        self._stop_decode()
        self._stop_render()
        if self._encode is not None and self._encode.isRunning():
            self._encode.wait(60000)
        super().closeEvent(event)
