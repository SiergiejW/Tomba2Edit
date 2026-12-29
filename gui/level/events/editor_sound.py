"""Music, sound effects and voices of an event."""

from copy import deepcopy
from pathlib import Path

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

from game.events import event_script as script
from gui.i18n import tr as _tr
from gui.level.events.decoders import MusicDecode, ResidentVoiceDecode, VoiceDecode


class SoundMixin:
    """The sound buttons and the music window of the EventEditor."""

    def open_music_player(self):
        """A little player over the conversation cues the game has (1-8): each one's sound and SEQ slot, which ones this
        area can actually play, and the cue this NPC starts marked. Play renders the SEQ the way the game would.
        """
        from PyQt6.QtWidgets import QListWidget, QListWidgetItem

        try:
            sites = (
                script.native_music_sites(self.exe, self.overlay, self.native_handler)
                if self.native_handler
                else []
            )
        except Exception:
            sites = []
        default = sites[0][1] if sites else None
        try:
            from formats.audio.music import seq

            have = dict(
                (k, v)
                for k, v in seq.overlay(Path(self.panel.scene.overlay_path).stem, self.overlay)
                if k is not None
            )
        except Exception:
            have = {}
        dialog = getattr(self, '_music_dialog', None)
        if dialog is not None:
            dialog.close()
        dialog = self._music_dialog = QDialog(self)
        dialog.setWindowTitle(_tr('Conversation music'))
        dialog.resize(380, 300)
        layout = QVBoxLayout(dialog)
        note = QLabel(
            _tr('This NPC starts ')
            + (
                _tr('cue {0}.').format(default)
                if default
                else _tr('no fixed cue (its page can start one with “Start conversation music”).')
            )
            + _tr('  Cues that open an empty SEQ slot play nothing in this area.')
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        listing = QListWidget()
        layout.addWidget(listing, 1)
        for cue in range(1, 9):
            sound = script.music_sound(cue)
            slot = script.music_slot(sound) if sound is not None else None
            playable = slot is not None and (slot < 10 or slot in have)
            text = (
                _tr('Cue {0}   sound 0x{1:02X}  SEQ slot {2}').format(cue, sound, slot)
                + ('   ★' if cue == default else '')
                + ('' if playable else _tr('   (empty here)'))
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, cue)
            if not playable:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            if cue == default:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            listing.addItem(item)
        if default:
            listing.setCurrentRow(default - 1)
        status = QLabel('')
        layout.addWidget(status)
        row = QHBoxLayout()
        play = QPushButton(_tr('Play'))
        stop = QPushButton(_tr('Stop'))
        close = QPushButton(_tr('Close'))
        for b in (play, stop, close):
            row.addWidget(b)
        layout.addLayout(row)
        use = QHBoxLayout()
        this = QPushButton(_tr('Use for this NPC…'))
        every = QPushButton(_tr('Use for every NPC here…'))
        this.setToolTip(
            _tr(
                "Use the selected cue as the start music of this NPC. Other NPCs with the same "
                "handler change too."
            )
        )
        every.setToolTip(_tr("Use the selected cue as the conversation music of every NPC in "
                             "this area."))
        use.addWidget(this)
        use.addWidget(every)
        layout.addLayout(use)

        def chosen():
            item = listing.currentItem()
            return None if item is None else item.data(Qt.ItemDataRole.UserRole)

        this.clicked.connect(lambda: self._apply_cue(chosen(), False, dialog))
        every.clicked.connect(lambda: self._apply_cue(chosen(), True, dialog))
        cache = self.__dict__.setdefault('_cue_wavs', {})

        def start():
            item = listing.currentItem()
            if item is None:
                return
            cue = item.data(Qt.ItemDataRole.UserRole)
            if cue in cache:
                self._play_wav(cache[cue])
                status.setText(_tr('Playing cue {0}.').format(cue))
                return
            try:
                snd = self._snd()
            except Exception as exc:
                status.setText(str(exc))
                return
            status.setText(_tr('Rendering cue {0}…').format(cue))
            play.setEnabled(False)
            job = MusicDecode(snd, Path(self.panel.scene.overlay_path).stem, self.overlay, cue, self)
            job.key = cue

            def done(result, job=job):
                play.setEnabled(True)
                wav, why = result
                status.setText(why)
                if wav is not None:
                    cache[job.key] = wav
                    if (
                        listing.currentItem() is not None
                        and listing.currentItem().data(Qt.ItemDataRole.UserRole) == job.key
                    ):
                        self._play_wav(wav)

            self._cue_job = job
            job.decoded.connect(done)
            job.start()

        play.clicked.connect(start)
        listing.itemDoubleClicked.connect(lambda _: start())
        stop.clicked.connect(lambda: (self.player.stop(), status.setText(_tr('Stopped.'))))
        close.clicked.connect(dialog.close)
        dialog.finished.connect(lambda _: self.player.stop())
        dialog.show()

    def _apply_cue(self, cue, everyone, dialog):
        """Rewrite the cue number the NPC code passes to f_BeginScriptedInteractionAudio: this handler's, or every handler in the area."""
        if cue is None:
            return
        handlers = [self.native_handler] if self.native_handler else []
        if everyone:
            from game.native_code import item_scan

            tag = Path(self.panel.scene.overlay_path).stem
            try:
                handlers = list(
                    item_scan.handlers_of(tag, self.panel.scene.overlay_path, item_scan._symbols(tag))
                )
            except Exception:
                pass
        changes = {}
        touched = 0
        for handler in handlers:
            try:
                sites = script.native_music_sites(self.exe, self.overlay, handler)
            except Exception:
                continue
            if any(old != cue for _a, old in sites):
                touched += 1
            for address, _old in sites:
                changes[address] = 0x24050000 | cue  # addiu a1, zero, cue
        if not changes:
            QMessageBox.information(
                dialog,
                _tr('Conversation music'),
                _tr(
                    "No NPC code here starts music with a fixed cue that can be changed. Insert "
                    "“Start conversation music” in a page instead."
                ),
            )
            return
        who = (
            _tr('every NPC in this area ({0} handler(s))').format(touched)
            if everyone
            else _tr('this NPC and the others using handler 0x{0:08X}').format(self.native_handler)
        )
        if (
            QMessageBox.question(
                dialog,
                _tr('Conversation music'),
                _tr(
                    'Make cue {0} the conversation music for {1}? ({2} instruction(s) in the area file.)'
                ).format(cue, who, len(changes)),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if not self._apply_code(changes):
            return
        self._music_text = False
        self.page_fields['music'].setText(self.native_music_text() or _tr('None'))
        self.music_player_button.setEnabled(bool(self.native_music_text()))
        self.status.setText(_tr('Conversation music cue is now {0} for {1}.').format(cue, who))
        dialog.close()

    def _play_wav(self, wav):
        self.audio.setVolume(1.0)
        self.player.setLoops(1)
        self.voice_buffer = QBuffer(self)
        self.voice_buffer.setData(QByteArray(wav))
        self.voice_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.voice_buffer)
        self.player.play()

    def change_music(self):
        """Pick another conversation-music cue for this NPC: rewrites the cue
        number its native code passes to f_BeginScriptedInteractionAudio."""
        from PyQt6.QtWidgets import QInputDialog

        try:
            sites = (
                script.native_music_sites(self.exe, self.overlay, self.native_handler)
                if self.native_handler
                else []
            )
        except Exception:
            sites = []
        if not sites:
            QMessageBox.information(
                self,
                _tr('Conversation music'),
                _tr(
                    "This NPC’s code starts no music with a fixed cue that can be changed here. "
                    "To add music, insert “Start conversation music” in the Sound tab; it plays "
                    "from that row."
                ),
            )
            return
        current = sites[0][1]
        names = []
        for cue in range(1, 9):
            sound = script.music_sound(cue)
            slot = script.music_slot(sound) if sound is not None else None
            names.append(
                _tr('{0}  (sound 0x{1:02X}, SEQ slot {2})').format(cue, sound, slot)
                if slot is not None
                else str(cue)
            )
        chosen, ok = QInputDialog.getItem(
            self,
            _tr('Conversation music'),
            _tr(
                'Cue played when this NPC starts talking. It is shared by every NPC that uses this handler (0x{0:08X}).'
            ).format(self.native_handler),
            names,
            max(0, min(7, current - 1)),
            False,
        )
        if not ok:
            return
        cue = int(chosen.split()[0])
        if cue == current:
            return

        changes = {}
        for address, _old in sites:
            changes[address] = 0x24050000 | cue  # addiu a1, zero, cue
        if not changes:
            return
        if (
            QMessageBox.question(
                self,
                _tr('Conversation music'),
                _tr(
                    'Change cue {0} to {1} for every NPC using handler 0x{2:08X}? ({3} instruction(s) in the area file.)'
                ).format(current, cue, self.native_handler, len(changes)),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if not self._apply_code(changes):
            return
        self._music_text = False
        self.page_fields['music'].setText(self.native_music_text() or _tr('None'))
        self.music_player_button.setEnabled(bool(self.native_music_text()))
        self.status.setText(_tr('Conversation music cue is now {0}.').format(cue))

    def _sound_buttons(self):
        # The dispatcher's listing under a native call is not the block's own code.
        self._code_calls = script.sound_calls(self.code_preview.toPlainText().split('- dispatcher -')[0])
        while self.code_sounds.count():
            self.code_sounds.takeAt(0).widget().deleteLater()
        for call in self._code_calls:
            button = QPushButton(_tr('▶ Sound 0x{0:02X}').format(call[0]))
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, c=call: self.play_call(c))
            self.code_sounds.addWidget(button)

    def play_call(self, call):
        """Play one (sound ID, pitch, volume) requested by a routine."""
        try:
            from game.events.event_preview import sound_samples

            samples, rate, note = sound_samples(
                self.exe, self.overlay, self._snd(), self.panel.scene.area_index, *call
            )
            self.audio.setVolume(1.0)
            self.voice_ready((samples, rate, note))
        except Exception as exc:
            QMessageBox.information(self, _tr('Sound'), str(exc))

    def open_sound(self, row):
        """ "Play sound" needs no previews: a list of sounds and a Play button."""
        from gui.level.events.sound_picker import SoundDialog

        o = self.drafts[self.active][row].operands
        dialog = SoundDialog(self, o[0], o[1], o[2])
        if not dialog.exec() or dialog.number() is None:
            return
        for box, value in zip(
            self.fields, ((o[0] & ~255) | dialog.number(), dialog.pitch.value(), dialog.volume.value())
        ):
            box.setValue(value)
        self.store_operands()
        self.selected = None
        self.populate(row)

    def _snd(self):
        """TOMBA2.SND: edited if the SFX tab has it, else beside TOMBA2.DAT
        (an opened game folder), else out of the attached disc."""
        window = self.panel.window()
        store = getattr(window, 'snd_edits', None)
        if store and store.loaded():
            return store.rebuild()
        beside = Path(self.panel.scene.dat_path).with_name('TOMBA2.SND')
        if beside.is_file():
            return beside.read_bytes()
        image = getattr(window, 'current_iso_path', None)
        if not image:
            raise ValueError(_tr('TOMBA2.SND was not found; attach the source disc to preview audio.'))
        from formats.audio.voices.voice import extract_file

        return extract_file(image, 'TOMBA2.SND')

    def play_music(self):
        if self.selected is None:
            return
        self.store_operands()
        c = self.drafts[self.active][self.selected]
        if c.opcode != 11 or not c.operands[0]:
            return
        if getattr(self, 'music_job', None) and self.music_job.isRunning():
            return
        try:
            snd = self._snd()
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.status.setText(_tr('Rendering the music cue…'))
        self.music_button.setEnabled(False)
        job = MusicDecode(snd, Path(self.panel.scene.overlay_path).stem, self.overlay, c.operands[1], self)
        job.key = (self.active, self.selected)
        self.music_job = job
        job.decoded.connect(self._music_decoded)
        job.start()

    def _music_decoded(self, result):
        wav, note = result
        self.music_button.setEnabled(True)
        self.status.setText(note)
        if wav is None or getattr(self.music_job, 'key', None) != (self.active, self.selected):
            return
        self.audio.setVolume(1.0)
        self.player.setLoops(1)
        self.voice_buffer = QBuffer(self)
        self.voice_buffer.setData(QByteArray(wav))
        self.voice_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.voice_buffer)
        self.player.play()

    def decode_voice(self):
        if self.voice_job and self.voice_job.isRunning():
            return
        self.store_operands()
        command = self.drafts[self.active][self.selected] if self.selected is not None else None
        resident = command is not None and command.opcode == 47
        if self.linked_entry is None and not resident:
            return
        image = getattr(self.panel.window(), 'current_iso_path', None)
        if not image:
            self.status.setText(_tr('Attach the source disc to preview this voice line.'))
            return
        self.play_voice.setEnabled(False)
        self.status.setText(_tr('Decoding the linked voice…'))
        self.audio.setVolume(1.0)
        job = (
            ResidentVoiceDecode(self.exe, image, command.operands[1], self.panel)
            if resident
            else VoiceDecode(
                image,
                self.panel.scene.overlay_path,
                self.bank['entries'],
                self.linked_master,
                deepcopy(self.linked_entry),
                self.panel,
            )
        )
        generation = self.preview_generation
        # A bound slot, not a lambda: Qt drops it if this window is gone
        # by the time the decode finishes.
        job.generation = generation
        self.voice_job = job
        job.decoded.connect(self._voice_decoded)
        job.start()

    def _voice_decoded(self, result):
        job = self.voice_job
        self.voice_ready(result, getattr(job, 'generation', None))

    def voice_ready(self, result, generation=None):
        if generation is not None and generation != self.preview_generation:
            return
        if not self.isVisible():
            return
        samples, rate, note = result
        self.status.setText(note)
        self.play_voice.setEnabled(self.linked_entry is not None)
        if samples is None:
            return
        from formats.audio.xa import wav_bytes, wav_bytes_raw

        # Sound effects arrive as a stereo (n, 2) array, voices as a list.
        data = (
            wav_bytes_raw(samples.tobytes(), rate, 2)
            if getattr(samples, 'ndim', 1) == 2
            else wav_bytes(samples, rate, 1)
        )
        # An endless sound is a seamless loop: repeat it until something else.
        self.player.setLoops(QMediaPlayer.Loops.Infinite if getattr(samples, 'forever', False) else 1)
        self.voice_buffer = QBuffer(self)
        self.voice_buffer.setData(QByteArray(data))
        self.voice_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.voice_buffer)
        self.player.play()

    def play_sound(self):
        if self.selected is None:
            return
        self.store_operands()
        c = self.drafts[self.active][self.selected]
        try:
            from game.events.event_preview import sound_samples

            snd = self._snd()
            samples, rate, note = sound_samples(
                self.exe, self.overlay, snd, self.panel.scene.area_index, *c.operands[:3]
            )
            self.audio.setVolume(1.0)
            self.voice_ready((samples, rate, note))
        except Exception as exc:
            self.status.setText(str(exc))
