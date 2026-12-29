"""Listening to the voice track, a channel at a time.

VOICE.XA interleaves 32 channels of spoken dialogue (see formats/audio/xa).
Each is listed here and played whole, with a seek bar, so a channel can
be scrubbed through to find a line.

Nothing is cut up. Where a clip starts and ends is not something the
audio itself says - it comes from the clip table in the area's overlay,
which the TXTD viewer's Play button uses to speak one chosen line (see
formats/text/voice_link.py). Guessing the boundaries from silence, as this
panel used to, put them in roughly the right places and confidently
wrong ones.

Two sources work: a raw disc track, and a VOICE.XA extracted properly -
which "Extract VOICE.XA..." writes, so a CD folder can carry working
audio. A VOICE.XA copied as an ordinary file cannot be used: that takes
2048 bytes of each sector where the format holds 2324, losing 12% of the
audio for good.
"""
import os
from queue import Empty, Queue
from threading import Event, Thread

from PyQt6.QtCore import QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QComboBox, QFileDialog,
                             QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QVBoxLayout, QWidget)

from formats.audio import audio_export
from formats.archive import bin_writer
from disc import disc_library
from formats.audio import voice, voice_worker
from formats.audio import xa
from formats.text import voice_link
from formats.audio.voice_edit import VoiceEditStore
from formats.audio.audio_transport import AudioTransport, KEY, clock
from gui.widgets.name_store import NameStore
from formats.audio.voice_import import confirm_length
from gui.i18n import tr as _tr, N_, label_compound


class _Decode(QThread):
    """Decoding a channel, off the GUI thread.

    A whole channel is a couple of seconds of work - short, but long
    enough to freeze the window. Left unparented deliberately: a QThread
    owned by a widget is destroyed with it, and destroying one that is
    still running takes the process down."""

    done = pyqtSignal(int, object, int)

    def __init__(self, image, lba, sectors, channel, overrides=None):
        super().__init__()
        self.args = (image, lba, sectors, channel)
        self.channel = channel
        # A snapshot, not a live reference - see VoicePanel._request's
        # own note on why this has to be taken before the thread starts
        # rather than read from inside run().
        self.overrides = overrides

    def run(self):
        image, lba, sectors, channel = self.args
        try:
            frame = xa.framing(image) or xa.RAW
            with open(image, "rb") as f:
                chans = xa.channel_map(f, lba, sectors, frame)
                key = next((k for k in chans if k[1] == channel), None)
                if key is None:
                    self.done.emit(channel, None, 0)
                    return
                samples, rate, speakers = xa.decode_channel(
                    f, lba, chans[key], frame=frame, overrides=self.overrides)
            self.done.emit(channel,
                           xa.wav_bytes(samples, rate, speakers), rate)
        except Exception:
            self.done.emit(channel, None, 0)


class VoicePanel(QWidget):
    """Browse and play VOICE.XA's channels."""

    # Emitted when a data track is opened, so anything else that wants
    # the voice track - the TXTD viewer's Play button - can pick it up
    # whichever order the user does things in.
    image_opened = pyqtSignal(str)
    txtd_requested = pyqtSignal(int, int, int, int)   # area, address, master, entry

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self.lba = self.sectors = 0
        self._by_key = {}           # key -> sector count
        self._decode = None
        self._cache = {}            # channel -> wav bytes
        self._pending_save = None   # (key, path) waiting on a decode
        self._area_results = Queue()
        self._area_timer = QTimer(self)
        self._area_timer.setInterval(100)
        self._area_timer.timeout.connect(self._poll_areas)
        self._generation = 0
        self._decodes = []
        self._text_cancel = None
        self._text_thread = None
        self._area_labels = {}
        self._area_bin = {}
        self._dispatch_areas = {}
        self._caption_areas = {}
        self._text_dat = None
        self._text_catalog = ()
        self._text_index_signature = None
        self._text_indexing = False
        self._text_error = ""
        self._text_results = Queue()
        self._text_timer = QTimer(self)
        self._text_timer.setInterval(100)
        self._text_timer.timeout.connect(self._poll_text_index)
        self.names = NameStore("dialogue")
        self._edits = VoiceEditStore()

        self.pick = QPushButton(_tr("Open ROM..."))
        self.pick.setToolTip(
            _tr("Only needed for a disc opened as a folder - opening a BIN "
            "normally sets this up on its own"))
        self.pick.clicked.connect(self._browse)
        self.known = QComboBox()
        self.known.addItem(_tr("Known discs (iso/)..."))
        for label, path in disc_library.find_discs():
            self.known.addItem(label, path)
        self.known.setEnabled(self.known.count() > 1)
        self.known.setToolTip(
            _tr("Data tracks already found under the project's iso/ folder"))
        self.known.activated.connect(self._open_known)
        self.extract = QPushButton(_tr("Extract VOICE.XA..."))
        self.extract.setToolTip(
            _tr("Write a VOICE.XA that actually works into a CD folder - the "
            "Form 2 payloads, 2324 bytes a sector, which an ordinary file "
            "copy truncates to 2048"))
        self.extract.clicked.connect(self._extract)
        self.extract.setEnabled(False)

        self.transport = AudioTransport(
            source=_tr("Dialogues"),
            columns=[N_("Index"), N_("Channel"), N_("Sectors"), N_("Length"), N_("Heard in")])
        # Index/Channel/Length are compact; the final descriptive column
        # absorbs the spare width whenever this tab is resized.
        self.transport.list.fill_last_column = True
        self.transport.list.horizontalHeader().setStretchLastSection(True)
        self.transport.wanted.connect(self._wanted)
        self.transport.renamed.connect(self._renamed)
        self.transport.save_requested.connect(self._save)
        self.transport.set_timeline_text_provider(self._text_at)
        self.transport.set_timeline_target_provider(self._target_at)
        self.transport.timeline_link_requested.connect(
            lambda target: self.txtd_requested.emit(*target))

        self.export_all = QPushButton(_tr("Save all as WAV..."))
        self.export_all.setToolTip(_tr("Write every channel into a folder, "
                                   "using the names given here"))
        self.export_all.clicked.connect(self._save_all)
        self.export_all.setEnabled(False)

        self.import_btn = QPushButton(_tr("Import WAV into selected..."))
        self.import_btn.setToolTip(
            _tr("Replace the selected channel's own sectors with a WAV - "
            "staged in memory until Export patched BIN writes it out"))
        self.import_btn.clicked.connect(self._import_selected)
        self.import_btn.setEnabled(False)

        self.export_patched = QPushButton(_tr("Export patched BIN..."))
        self.export_patched.setToolTip(
            _tr("Write every staged edit (from here and the TXTD tab) into a "
            "copy of the data track"))
        self.export_patched.clicked.connect(self._export_patched)
        self.export_patched.setEnabled(False)

        self.status = QLabel(_tr("No disc open - the voice track needs a raw "
                             "2352-byte data track, not a CD folder or ISO."))
        self.status.setWordWrap(True)

        top = QHBoxLayout()
        top.addWidget(self.pick)
        top.addWidget(self.known)
        top.addWidget(self.extract)
        top.addStretch(1)

        saving = QHBoxLayout()
        saving.addWidget(self.transport.save_wav)
        saving.addWidget(self.transport.save_mp3)
        saving.addWidget(self.export_all)
        saving.addStretch(1)

        bottom = QHBoxLayout()
        bottom.addWidget(self.import_btn)
        bottom.addWidget(self.export_patched)
        bottom.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(saving)
        layout.addWidget(self.transport, 1)
        layout.addLayout(bottom)
        layout.addWidget(self.status)
        # This is the last part of the Dialogues tab, below the status.
        caption = self.transport.timeline_caption
        self.transport.layout().removeWidget(caption)
        caption.setParent(self)
        caption.setMinimumHeight(132)
        layout.addWidget(caption)
        caption.show()

    def set_text_catalog(self, dat_file, catalog):
        """IDX entries to reverse-link to voice; called after the tree loads."""
        self._text_dat = dat_file
        self._text_catalog = tuple(catalog)
        self._area_bin = {area: bin_name for area, _address, bin_name,
                          _label in self._text_catalog if bin_name}
        self._text_index_signature = None
        self._start_text_index()

    def _start_text_index(self):
        if not self.image or not self._text_dat or not self._text_catalog:
            return
        signature = (self.image, self._text_dat, self._text_catalog)
        if signature == self._text_index_signature:
            return
        if self._text_cancel is not None:
            self._text_cancel.set()
        cancel = Event()
        self._text_cancel = cancel
        generation = self._generation
        self._text_index_signature = signature
        self._text_indexing = True
        self._text_error = ""
        results = self._text_results
        image, dat_file, catalog = self.image, self._text_dat, self._text_catalog

        def build():
            try:
                rows = voice_link.build_transcripts(
                    dat_file, image, catalog, cancelled=cancel.is_set,
                    channel_resolver=voice_worker.resolve_channels,
                    on_partial=lambda partial: results.put(
                        (generation, image, dat_file, dict(partial), "", False)))
                results.put((generation, image, dat_file, rows, "", True))
            except Exception as exc:
                if not cancel.is_set():
                    results.put((generation, image, dat_file, {}, str(exc), True))

        worker = Thread(target=build, name=_tr("TXTD voice index"), daemon=True)
        self._text_thread = worker
        worker.start()
        self._text_timer.start()

    def _poll_text_index(self):
        while True:
            try:
                generation, image, dat_file, rows, error, finished = self._text_results.get_nowait()
            except Empty:
                break
            if (generation != self._generation or image != self.image
                    or dat_file != self._text_dat):
                continue
            self._text_indexing = not finished
            self._text_error = error if finished else ""
            if not error:
                voice_link.set_transcripts(image, rows)
                caption_areas = {}
                for (area, _address), timed in rows.items():
                    bin_name = self._area_bin.get(area)
                    if bin_name:
                        for _label, channel, *_ in timed:
                            caption_areas.setdefault(channel, set()).add(bin_name)
                self._caption_areas = caption_areas
                self._refresh_heard_in()
            self.transport._update_timeline_text(self.transport.wave.position)
        if not self._text_indexing:
            self._text_timer.stop()

    def set_edit_store(self, store):
        """Share one VoiceEditStore with the TXTD tab, so a per-line
        import there and a per-channel one here both end up in the same
        Export patched BIN. Keeps whatever is already staged in it."""
        self._edits = store
        if self.image:
            self._edits.set_image(self.image)
        self.export_patched.setEnabled(self._edits.count() > 0)

    def _open_known(self, index):
        path = self.known.itemData(index)
        if path:
            self.set_image(path)

    # --- opening ------------------------------------------------------

    def _browse(self):
        # A cue sheet is what a rip is actually called, and picking one
        # of the two .bin files beside it is a coin toss - so take the
        # cue and resolve it to the data track ourselves.
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Open the disc's data track"), "",
            _tr("Disc (*.cue *.bin *.img);;Extracted voice (*.XA);;"
            "All files (*)"))
        if path:
            self.set_image(path)

    def _areas(self):
        """{channel: [area, ...]}, from whatever has been resolved.

        Reads the store fresh each time the list is built: opening an
        area's TXTD and playing a line is what works its channels out,
        so this fills in as the disc is explored rather than being
        fixed when the tab first loads."""
        try:
            return voice_link.cached_areas()
        except Exception:
            return {}

    def set_area_labels(self, labels):
        self._area_labels = {name.upper(): label
                             for name, label in (labels or {}).items()}
        self._refresh_heard_in()

    def _heard_in(self, channel):
        names = set(self._dispatch_areas.get(channel, ()))
        names.update(self._caption_areas.get(channel, ()))
        if not names:
            names.update(self._areas().get(channel, ()))
        return ", ".join(
            f"{name} ({label_compound(self._area_labels[name])})"
            if self._area_labels.get(name) else name
            for name in sorted(names)) or "-"

    def _refresh_heard_in(self):
        table = self.transport.list if hasattr(self, "transport") else None
        if table is None:
            return
        try:
            column = table.name_col + 1 + table.columns.index("Heard in")
        except ValueError:
            return
        for row in range(table.rowCount()):
            item = table.item(row, table.name_col)
            cell = table.item(row, column)
            if item is None or cell is None:
                continue
            channel = self._channel_of(item.data(KEY))
            label = self._heard_in(channel)
            cell.setText(label)
            cell.setToolTip(label)

    def _scan_areas(self):
        image, generation = self.image, self._generation
        def scan():
            try:
                areas = voice.dispatch_channels(image)
            except Exception:
                areas = {}
            self._area_results.put((generation, image, areas))
        Thread(target=scan, name=_tr("Voice area scan"), daemon=True).start()
        self._area_timer.start()

    def _poll_areas(self):
        while True:
            try:
                generation, image, areas = self._area_results.get_nowait()
            except Empty:
                self._area_timer.stop()
                return
            if generation == self._generation and image == self.image:
                self._dispatch_areas = areas
                self._refresh_heard_in()

    def reset_disc(self):
        """Forget the previous disc before its temporary files are removed."""
        self._generation += 1
        if self._text_cancel is not None:
            self._text_cancel.set()
        if self._text_thread is not None and self._text_thread.is_alive():
            # The index may have an extracted BIN open; let cancellation
            # release it before ISOHandler removes the old temp folder.
            self._text_thread.join(timeout=2)
        self._text_cancel = None
        self._text_thread = None
        self._text_timer.stop()
        self._area_timer.stop()
        self.transport.stop()
        self.transport.set_entries([])
        self.transport.clear_wave()
        self._decode = None  # old worker results are ignored by _decoded
        self._pending_save = None
        self.image = None
        self.lba = self.sectors = 0
        self._by_key.clear()
        self._cache.clear()
        self._area_labels.clear()
        self._area_bin.clear()
        self._dispatch_areas.clear()
        self._caption_areas.clear()
        self._text_dat = None
        self._text_catalog = ()
        self._text_index_signature = None
        self._text_indexing = False
        self._text_error = ""
        self.extract.setEnabled(False)
        self.export_all.setEnabled(False)
        self.import_btn.setEnabled(False)
        self.export_patched.setEnabled(False)
        self.status.setText(_tr("No voice track loaded for this disc."))

    def set_image(self, path):
        """Point the panel at a disc track, or a good VOICE.XA.

        A cue sheet is resolved to the data track it names first, so
        handing this the file a rip is actually called works."""
        from disc import source_disc

        if self.image is not None:
            self.reset_disc()

        try:
            path = source_disc.data_track(path)
        except source_disc.SourceDiscError as exc:
            self.status.setText(str(exc))
            return
        try:
            self.lba, self.sectors = voice.find_track(path)
        except Exception as exc:
            # The commonest reason by far is a 2048-byte image, where
            # there is no voice to find and never will be - say that
            # instead of repeating a lookup failure the user can't act
            # on. See formats/audio/voice's own note on why.
            if not source_disc.is_raw_track(path):
                self.status.setText(
                    _tr("{0} has 2048-byte sectors, so the spoken dialogue isn't in it - extracting a disc that way drops 12% of every audio sector. Open the disc's .cue or its Track 1 .bin instead.").format(os.path.basename(path)))
                return
            self.status.setText(str(exc))
            return
        self.image = path
        self._dispatch_areas = {}
        self._caption_areas = {}
        self._text_index_signature = None
        self._cache.clear()
        self._edits.set_image(path)
        self.export_patched.setEnabled(self._edits.count() > 0)
        self.import_btn.setEnabled((xa.framing(path) or xa.RAW) == xa.RAW)
        channels = voice.channels(path, self.lba, self.sectors)
        per_sector = xa.SAMPLES_PER_SECTOR
        disc = self.names.load(path)
        areas = self._areas()

        self._by_key = {}
        entries = []
        for number, (channel, count) in enumerate(channels, 1):
            key = f"VOICE.XA:{channel}"
            self._by_key[key] = count
            entries.append((
                key, _tr('Channel {0}').format(channel),
                (number, channel, f"{count:,}",
                 clock(count * per_sector * 1000 // 18900),
                 self._heard_in(channel)),
            ))
        self.transport.set_entries(entries, self.names.names())
        self.transport.column_tip(
            _tr("Heard in"), _tr("Which area's dialogue speaks through this "
            "channel. The area's BIN dispatch is read from the open "
            "disc. A dash means no dispatch has named it yet."))
        self.status.setText(
            _tr('{0}: {1} channels, {2:,} sectors').format(os.path.basename(path), len(entries), self.sectors)
            + (_tr(', {0} named ({1}).').format(len(self.names.names()), disc) if disc else ".")
            + _tr(" Pick one to decode and play it whole - the seek bar scrubs "
            "through it, and F2 names it."))
        self.extract.setEnabled(True)
        self.export_all.setEnabled(True)
        self.image_opened.emit(path)
        self._scan_areas()
        # Disc opening still has other synchronous audio/browser work to do.
        # Start the costly fallback matcher only after that work yields to
        # the event loop, or it competes with opening the same disc.
        QTimer.singleShot(0, self._start_text_index)

    def _extract(self):
        """Write a usable VOICE.XA next to a CD folder's other files."""
        if not self.image:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Write VOICE.XA"), "VOICE.XA", "XA audio (*.XA)")
        if not path:
            return
        self.status.setText(_tr("Extracting..."))
        try:
            voice.extract_voice(self.image, path)
        except Exception as exc:
            self.status.setText(_tr('Could not extract: {0}').format(exc))
            return
        self.status.setText(
            _tr('Wrote {0} - {1:,} bytes. That copy opens on its own, so a CD folder can carry working audio.').format(os.path.basename(path), os.path.getsize(path)))

    # --- playing ------------------------------------------------------

    @staticmethod
    def _channel_of(key):
        return int(key.rsplit(":", 1)[1])

    def _text_at(self, fraction):
        """TXTD prose at the waveform cursor, from the IDX reverse map."""
        key = self.transport.current_key()
        if key not in self._by_key:
            return ""
        channel = self._channel_of(key)
        block = int(max(0.0, min(1.0, fraction)) * self._by_key[key])
        area, text = voice_link.transcript_at(self.image, channel, block)
        if text:
            return area, text
        if self._text_indexing:
            return "", _tr("Indexing TXTD dialogue…")
        if self._text_error:
            return "", _tr('Could not index TXTD: {0}').format(self._text_error)
        if not self._text_catalog:
            return "", _tr("Open a disc with TOMBA2.DAT and TOMBA2.IDX to show dialogue text.")
        return "", _tr("No TXTD line at this point.")

    def _target_at(self, fraction):
        """(area, address, master, entry) of the line under the cursor."""
        key = self.transport.current_key()
        if key not in self._by_key:
            return None
        block = int(max(0.0, min(1.0, fraction)) * self._by_key[key])
        return voice_link.transcript_target_at(
            self.image, self._channel_of(key), block)

    def _wanted(self, key):
        """The transport asked for a key; decode it if it is not cached."""
        self._request(key, play=True)

    def _request(self, key, play):
        if key not in self._by_key or not self.image:
            return
        channel = self._channel_of(key)
        cached = self._cache.get(channel)
        if cached is not None:
            self._ready(key, cached, play)
            return
        self._stop_decode()
        self.status.setText(_tr('Decoding channel {0}...').format(channel))
        # Taken now rather than read inside the thread: self._edits.sectors
        # could gain a new import while this decode is still running, and
        # a dict read concurrently with a write from the GUI thread is
        # exactly the kind of thing to not do across threads. A snapshot
        # is safe either way - it can only ever be a moment stale, and
        # the cache is cleared on import besides (see _import_selected),
        # so the next request starts a fresh decode with a fresh snapshot.
        overrides = (dict(self._edits.sectors)
                    if self._edits.image == self.image else None)
        self._decode = _Decode(self.image, self.lba, self.sectors, channel,
                               overrides=overrides)
        self._decode.done.connect(self._decoded)
        worker = self._decode
        self._decodes.append(worker)
        worker.finished.connect(lambda w=worker: self._decodes.remove(w)
                                if w in self._decodes else None)
        self._decode.start()

    def _decoded(self, channel, wav, rate):
        if self.sender() is not self._decode or not self.image:
            return
        key = f"VOICE.XA:{channel}"
        if wav is None:
            self.status.setText(_tr('Could not decode channel {0}.').format(channel))
            self._pending_save = None
            return
        self._cache[channel] = wav
        self.status.setText(
            _tr('Channel {0} at {1} Hz - decoded once and kept, so coming back to it is instant.').format(channel, rate))
        self._ready(key, wav, play=self.transport.current_key() == key)

    def _decode_channel(self, channel):
        """A channel's WAV, with its own file handle so this is safe to
        call from a worker thread."""
        if not self.image:
            return None
        overrides = (dict(self._edits.sectors)
                     if self._edits.image == self.image else None)
        with open(self.image, "rb") as f:
            frame = xa.framing(self.image) or xa.RAW
            chans = xa.channel_map(f, self.lba, self.sectors, frame)
            found = next((k for k in chans if k[1] == channel), None)
            if found is None:
                return None
            samples, rate, speakers = xa.decode_channel(
                f, self.lba, chans[found], frame=frame, overrides=overrides)
        return xa.wav_bytes(samples, rate, speakers)

    def _ready(self, key, wav, play):
        if self._pending_save and self._pending_save[0] == key:
            _key, path = self._pending_save
            self._pending_save = None
            self._write(path, wav)
        elif play:
            # The big view was saying "nothing playing" through a whole
            # line, because nothing ever handed it the audio.
            channel = self._channel_of(key)
            name = self.names.get(key) if self.names else ""
            self.transport.show_wave(wav, name or _tr('Channel {0}').format(channel))
            self.transport.play_bytes(wav)

    # --- naming and saving --------------------------------------------

    def _renamed(self, key, name):
        path = self.names.rename(key, name)
        self.status.setText(
            (_tr('Named {0}.').format(key) if name else _tr('Cleared the name for {0}.').format(key))
            + (_tr(' Saved to {0}.').format(os.path.basename(path)) if path else
               _tr(" No disc serial found, so the name was not saved.")))

    def _save(self, key, path):
        """Write a channel out. A channel takes a few seconds to decode,
        so if it is not in hand the write waits on the worker."""
        if key not in self._by_key:
            return
        cached = self._cache.get(self._channel_of(key))
        if cached is not None:
            self._write(path, cached)
            return
        self._pending_save = (key, path)
        self._request(key, play=False)

    def _save_all(self):
        """Write every channel into a folder, decoding as it goes."""
        folder = QFileDialog.getExistingDirectory(
            self, _tr("Write every channel into..."))
        if not folder:
            return
        self._stop_decode()
        total = len(self._by_key)
        for row, key in enumerate(self._by_key, 1):
            channel = self._channel_of(key)
            name = self.names.get(key)
            stem = audio_export.safe_name(
                f"{row:02d}_channel_{channel}" + (f"_{name}" if name else ""))
            self.status.setText(_tr('Saving {0}/{1}: {2}...').format(row, total, stem))
            QApplication.processEvents()
            try:
                wav = self._cache.get(channel)
                if wav is None:
                    overrides = (self._edits.sectors
                                if self._edits.image == self.image else None)
                    with open(self.image, "rb") as f:
                        frame = xa.framing(self.image) or xa.RAW
                        chans = xa.channel_map(f, self.lba, self.sectors, frame)
                        found = next((k for k in chans if k[1] == channel), None)
                        samples, rate, speakers = xa.decode_channel(
                            f, self.lba, chans[found], frame=frame,
                            overrides=overrides)
                    wav = xa.wav_bytes(samples, rate, speakers)
                    self._cache[channel] = wav
                audio_export.save(os.path.join(folder, f"{stem}.wav"), wav)
            except Exception as exc:
                self.status.setText(_tr('Stopped at {0}: {1}').format(stem, exc))
                return
        self.status.setText(_tr('Wrote {0} channel(s) into {1}.').format(total, folder))

    # --- importing ------------------------------------------------------

    def _import_selected(self):
        key = self.transport.current_key()
        if not key or key not in self._by_key:
            QMessageBox.information(self, _tr("Import"),
                                    _tr("Select a channel first."))
            return
        frame = xa.framing(self.image) or xa.RAW
        if frame != xa.RAW:
            QMessageBox.warning(
                self, _tr("Import"), _tr("Importing needs a raw disc track "
                "(BIN/IMG) opened, not an extracted VOICE.XA - the "
                "original sectors have to be there to patch."))
            return
        channel = self._channel_of(key)
        path, _ = QFileDialog.getOpenFileName(
            self, _tr('Replace channel {0} with...').format(channel), "",
            "WAV audio (*.wav)")
        if not path:
            return
        try:
            pcm, rate, channels = audio_export.load_wav(path)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"),
                                 _tr('Could not read that WAV: {0}').format(exc))
            return
        samples = audio_export.resample(
            audio_export.to_mono(pcm, channels), rate, 18900)

        with open(self.image, "rb") as f:
            chans = xa.channel_map(f, self.lba, self.sectors, frame)
        found = next((k for k in chans if k[1] == channel), None)
        if found is None:
            QMessageBox.warning(self, _tr("Import"),
                                _tr("That channel isn't in this track anymore."))
            return
        abs_indices = [self.lba + i for i in chans[found]]
        needed = len(abs_indices) * xa.SAMPLES_PER_SECTOR
        if not confirm_length(self, len(samples), needed):
            return
        try:
            count = self._edits.stage_clip(self.image, abs_indices, samples)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"),
                                 _tr('Could not stage that: {0}').format(exc))
            return
        self._cache.pop(channel, None)
        self.export_patched.setEnabled(True)
        self.status.setText(
            _tr('Staged channel {0} ({1} sector(s)) - {2} sector(s) staged in all. Export patched BIN... writes them out.').format(channel, count, self._edits.count()))

    def _export_patched(self):
        if not self._edits.count():
            QMessageBox.information(self, _tr("Export"), _tr("No edits staged yet."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Write the patched data track"), "",
            _tr("Disc track (*.bin *.img)"))
        if not path:
            return
        self.status.setText(_tr("Writing patched track..."))
        QApplication.processEvents()
        try:
            n = self._edits.export(path)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Export"), _tr('Could not write: {0}').format(exc))
            return
        # Without this, the patched Track 1 is orphaned: nothing that
        # reads bin/cue discs (most emulators included) will touch a
        # bare .bin with no .cue naming it, and a bin/cue disc's music
        # lives in a whole separate Track 2 file the copy above never
        # touched - silently dropping it would leave a disc that opens
        # but plays no music at all.
        try:
            note = bin_writer.copy_audio_track(self._edits.image, path)
        except Exception as exc:
            note = _tr('Wrote the track, but could not write its cue: {0}').format(exc)
        self.status.setText(
            _tr('Wrote {0} with {1} patched sector(s). {2} Open the .cue in your emulator - not the .bin directly - in place of the original disc.').format(os.path.basename(path), n, note))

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
        self._decode = None

    def closeEvent(self, event):
        self.transport.stop()
        self._stop_decode()
        if self._text_cancel is not None:
            self._text_cancel.set()
        for worker in tuple(self._decodes):
            if worker.isRunning():
                worker.wait()
        super().closeEvent(event)
