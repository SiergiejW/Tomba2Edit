"""The SFX tab: lists, plays and names the waveforms read by formats/audio/sounds/sfx.py. They are
short, so a whole bank is decoded when the disc is opened.
"""

import os
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from formats.audio import audio_export
from formats.audio.sounds import sfx
from formats.audio.music import seq
from formats.audio.sounds import sfx_uses
from formats.audio.voices import voice
from formats.audio import xa
from gui.widgets.waveform import peaks
from gui.widgets import mascot
from formats.audio.audio_transport import AudioTransport, FlagDelegate, FlagItem, KEY
from gui.widgets.name_store import NameStore
from gui.i18n import tr as _tr, N_
from gui.widgets.row_hover import RowHoverDelegate


def seconds(samples, rate):
    """A sound effect's length. Most are a fraction of a second, so the
    m:ss the other panels use would read 0:00 for nearly all of them."""
    value = samples / rate
    return f"{value:4.1f}s" if value >= 10 else f"{value:4.2f}s"


class SoundNameDelegate(RowHoverDelegate):
    def __init__(self, table, edited_keys):
        super().__init__(table)
        self.edited_keys = edited_keys

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(KEY) in self.edited_keys:
            option.text += " *"


class UsesJob(QThread):
    """sfx_uses.collect reads every overlay and script: seconds, so off the UI."""

    found = pyqtSignal(object, object)

    def __init__(self, exe, data, overlays, parent=None):
        super().__init__(parent)
        self.args = (exe, data, overlays)

    def run(self):
        setups = {}
        try:
            uses = sfx_uses.collect(*self.args, setups)
        except Exception as exc:  # a modded disc the tables don't fit
            print(f"sound uses: {exc}")
            return
        self.found.emit(uses, setups)


class SfxPanel(QWidget):
    # Raised when a sound is swapped, so the window can put the
    # pending-edit count and the tab's "*" back in step.
    edits_changed = pyqtSignal()

    """Browse, play and name the sound effects."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self._by_key = {}  # "bank:index" -> (offset, length, loops)
        self._snd = None
        self._source_rates = {}
        self._rates = {}  # "bank:index" -> Hz, from MAIN.EXE's sound table
        self._uses = None  # "bank:index" -> {Hz: [where]}, US retail only
        self._setups = {}  # "bank:index" -> {Hz: how the game plays it}
        self._exe, self._overlays, self._job = b"", {}, None
        self._reverbed = {}
        QApplication.instance().aboutToQuit.connect(self._join_jobs)
        self._cache = {}
        self.names = NameStore("sfx")

        self.pick = QPushButton(_tr("Open ROM..."))
        self.pick.setToolTip(
            _tr(
                "Only needed if the disc was opened as a folder. Opening a BIN sets this "
                "automatically."
            )
        )
        self.pick.clicked.connect(self._browse)

        self.transport = AudioTransport(
            source="SFX",
            previews=True,
            columns=[
                N_("Index"),
                N_("Bank"),
                N_("Slot"),
                N_("Length"),
                N_("Loop"),
                N_("Rate"),
                N_("Reverb"),
                N_("Volume"),
                N_("Ends"),
                N_("Uses"),
            ],
            pitch=True,
        )
        # Thumbnails are used here and not in Music, because the waveforms are already in memory
        # once TOMBA2.SND is open. They are decoded one at a time in a worker thread, only for
        # visible rows.
        table = self.transport.list
        self._edited_keys = set()
        table.setItemDelegateForColumn(table.name_col, SoundNameDelegate(table, self._edited_keys))
        table.setItemDelegateForColumn(
            table.name_col + 1 + table.columns.index("Reverb"), FlagDelegate(table)
        )
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._sound_menu)
        self.transport.enable_previews(self._preview)
        self.transport.wanted.connect(self._wanted)
        self.transport.renamed.connect(self._renamed)
        self.transport.save_requested.connect(self._save_one)

        # Replacing a sound. MainWindow sets snd_edits to the store that holds TOMBA2.SND, so that a
        # replaced sound is saved with the project and written to the disc.
        self.snd_edits = None
        self.replace_btn = QPushButton(_tr("Replace with WAV..."))
        self.replace_btn.setToolTip(
            _tr(
                "Replace the selected sound with a WAV. It is resampled to the rate used by the "
                "game and encoded to the SPU's ADPCM. The bank's waveforms share a fixed area, "
                "so the number of bytes used is shown after every replacement."
            )
        )
        self.replace_btn.clicked.connect(self._replace)
        self.replace_btn.setEnabled(False)

        self.export_all = QPushButton(_tr("Save all as WAV..."))
        self.export_all.setToolTip(_tr("Save all waveforms to a folder, using the names from "
                                       "this list"))
        self.export_all.clicked.connect(self._save_all)
        self.export_all.setEnabled(False)

        self.in_game = QCheckBox(_tr("As in game"))
        self.in_game.setChecked(True)
        self.in_game.setToolTip(
            _tr(
                "Play and save sounds with the game's volume, envelope and reverb. Untick for "
                "the raw waveform, for example to edit it and import it again"
            )
        )
        self.reverb = QCheckBox(_tr("Reverb"))
        self.reverb.setChecked(True)
        self.reverb.setToolTip(
            _tr(
                "Play and save sounds marked in the Reverb column with the game's reverb. Untick "
                "for the sound without reverb."
            )
        )
        self.transport.add_control(self.reverb)
        self.in_game.toggled.connect(self.reverb.setEnabled)  # the raw waveform has none
        for box in (self.in_game, self.reverb):
            box.toggled.connect(self._heard_differently)

        self.status = QLabel(_tr("No disc open. The sound effects are stored in TOMBA2.SND on "
                                 "the disc."))
        self.status.setWordWrap(True)

        # The buttons for single sounds come first and "Save all" is last, in one row.
        top = QHBoxLayout()
        top.addWidget(self.pick)
        top.addStretch(1)
        top.addWidget(self.in_game)
        top.addWidget(self.replace_btn)
        top.addWidget(self.transport.save_wav)
        top.addWidget(self.transport.save_mp3)
        top.addWidget(self.export_all)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.transport, 1)
        layout.addWidget(mascot.beside(self.status))

    # --- opening ------------------------------------------------------

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Open the disc's data track"), "", _tr("Disc image (*.bin *.img *.iso);;All files (*)")
        )
        if path:
            self.set_image(path)

    def set_image(self, path):
        """Read the sound banks off the disc and list every waveform."""
        self.reset_bank()
        try:
            data = voice.extract_file(path, "TOMBA2.SND")
        except Exception as exc:
            self.status.setText(_tr('Could not read the disc: {0}').format(exc))
            return
        if not data:
            self.status.setText(_tr("{0} has no TOMBA2.SND.").format(os.path.basename(path)))
            self.transport.set_entries([])
            return
        # A project's edited copy has priority over the disc's, so replaced sounds are listed and
        # played.
        original = data
        if self.snd_edits is not None and self.snd_edits.loaded():
            try:
                data = self.snd_edits.rebuild()
            except Exception as exc:
                self.status.setText(_tr('Could not load the edited sound bank: {0}').format(exc))
                return
        elif self.snd_edits is not None:
            self.snd_edits.set_source(data)
        self._snd = data
        try:
            exe = voice.extract_file(path, "MAIN.EXE")
            # The area sounds are defined in each area's overlay.
            overlays = {}
            for area, name in enumerate(sfx.OVERLAYS):
                blob = voice.extract_file(path, name)
                if blob:
                    overlays[area] = blob
            self._rates = sfx.default_rates(exe, data, overlays) if exe else {}
            self._source_rates = sfx.default_rates(exe, original, overlays) if exe else {}
            self._find_uses(exe, data, overlays)
        except Exception:
            self._rates = {}
        self._show_bank(data, original, path, os.path.basename(path))

    def reset_bank(self):
        self.transport.stop()
        self.transport.clear_wave()
        self.transport.set_entries([])
        self._cache.clear()
        self._by_key.clear()
        self._edited_keys.clear()
        self._snd = self.image = None
        self._rates = {}
        self._uses = self._job = None
        self._setups, self._exe, self._overlays = {}, b"", {}
        self._source_rates.clear()
        self.export_all.setEnabled(False)
        self.replace_btn.setEnabled(False)
        self.status.setText(_tr("Open a sound bank from a project or disc."))

    def set_project_bank(self, exe_path, bin_dir, track):
        self.reset_bank()
        data = self.snd_edits.rebuild()
        overlays = {}
        if bin_dir:
            for area, name in enumerate(sfx.OVERLAYS):
                overlay = Path(bin_dir) / name
                if overlay.is_file():
                    overlays[area] = overlay.read_bytes()
        if exe_path:
            exe = Path(exe_path).read_bytes()
            self._rates = sfx.default_rates(exe, data, overlays)
            self._find_uses(exe, data, overlays)
        original = voice.extract_file(track, "TOMBA2.SND") if track else None
        if original and exe_path:
            self._source_rates = sfx.default_rates(Path(exe_path).read_bytes(), original, overlays)
        self._show_bank(data, original, track, "Project TOMBA2.SND")

    def _find_uses(self, exe, data, overlays):
        """Start looking for every pitch each waveform is keyed on at."""
        self._uses = self._job = None
        self._setups, self._exe, self._overlays = {}, exe, overlays
        if not exe:
            return
        self._job = UsesJob(exe, data, overlays, self)
        self._job.found.connect(self._uses_found)
        self._job.start()

    def _join_jobs(self):
        # A QThread destroyed while running takes the program with it.
        for job in self.findChildren(UsesJob):
            job.wait()

    def _uses_found(self, uses, setups):
        if self.sender() is not self._job:
            return  # another bank was opened meanwhile
        self._uses, self._setups = uses, setups
        table = self.transport.list
        column = table.name_col + 1 + table.columns.index("Rate")
        for key, found in uses.items():
            rate = sfx_uses.main_rate(found)
            if rate and key not in self._edited_keys:
                self._rates[key] = rate
        for row in range(table.rowCount()):
            table.item(row, column).setText(self._rate_text(table.item(row, table.name_col).data(KEY)))
        self._cache.clear()
        self._rate_tooltips()
        self._show_traits()

    def _widen(self, table):
        """Every data column wide enough for its header (with the sort arrow) and its text; the pane
        scrolls horizontally if needed.
        """
        table.auto_columns = False
        for column in range(table.name_col + 1, table.columnCount()):
            table.resizeColumnToContents(column)
            table.setColumnWidth(column, table.columnWidth(column) + 10)

    def _traits(self, key):
        """(reverb, volume, how it ends) for how the game plays a waveform, or None."""
        from game.events.event_preview import sound_definition
        from formats.audio.sounds import spu

        found = self._setups.get(key)
        if not found:
            return None
        how = found.get(self._rates.get(key)) or next(iter(found.values()))
        if how[0] == "note":
            bank = how[1]
            if bank not in self._reverbed:
                self._reverbed[bank] = seq._reverb_tones(self._snd, bank)
            reverb = int(key.split(":")[1]) in self._reverbed[bank]
            return reverb, "", _tr("music")
        _kind, sound, area, pitch = how
        d = sound_definition(self._exe, self._overlays.get(area, b""), self._snd, area or 0, sound, pitch)
        left, right = spu.effect_volumes(
            spu.definition_volume(d["volume"]), d["vab_volume"], d["program"], d["tone"]
        )
        offset, size = d["sample"]
        if d["partition"] == spu.TIMED_PARTITION:
            ends = _tr("timed 8.5 s")
        elif not spu.loops(self._snd, offset, size):
            ends = _tr("once")
        elif d["adsr"][1] & 0x4000 and (d["adsr"][1] >> 6) & 0x7F != 0x7F:
            ends = _tr("fades out")
        else:
            ends = _tr("until stopped")
        return d["reverb"], f"{max(left, right) * 100 // 0x4000}%", ends

    def _show_traits(self):
        """Fill the Reverb, Volume, Ends and Uses columns once the uses are known."""
        table = self.transport.list
        first = table.name_col + 1 + table.columns.index("Reverb")
        self._reverbed = {}
        table.setSortingEnabled(False)  # a sort by one of these would move rows mid-way
        for row in range(table.rowCount()):
            key = table.item(row, table.name_col).data(KEY)
            try:
                traits = self._traits(key)
            except Exception:
                traits = None
            uses = sum(len(w) for w in (self._uses or {}).get(key, {}).values())
            values = (
                ("", "", str(uses) if uses else "") if traits is None else (traits[1], traits[2], str(uses))
            )
            table.setItem(row, first, FlagItem(None if traits is None else bool(traits[0])))
            for column, value in enumerate(values, first + 1):
                table.item(row, column).setText(value)
        table.setSortingEnabled(True)
        self._widen(table)
        self.transport.column_tip(
            "Volume",
            _tr(
                "The volume used by the game, relative to the chip's maximum. Empty for music "
                "instruments, whose volume depends on the notes."
            ),
        )
        self.transport.column_tip(
            "Ends",
            _tr(
                "How playback ends: played once, stopped by the game, fades out by itself, or "
                "cut off after 8.5 s."
            ),
        )

    def _rate_text(self, key):
        rate = self._rates.get(key)
        if self._uses is None:
            return f"{rate} Hz" if rate else ""
        if key not in self._uses:
            return _tr("never played")
        if not rate:
            return _tr("set while playing")
        others = len([r for r in self._uses[key] if r not in (None, rate)])
        return f"{rate} Hz (+{others})" if others else f"{rate} Hz"

    def _rate_tooltips(self):
        """Where each rate of a waveform comes from, on its Rate cell."""
        table = self.transport.list
        column = table.name_col + 1 + table.columns.index("Rate")
        for row in range(table.rowCount()):
            found = (self._uses or {}).get(table.item(row, table.name_col).data(KEY))
            if not found:
                continue
            lines = []
            for rate, where in sorted(found.items(), key=lambda item: item[0] or 0):
                more = f" (+{len(where) - 4})" if len(where) > 4 else ""
                head = f"{rate} Hz" if rate else _tr("set while playing")
                lines.append(f"{head}: {'; '.join(where[:4])}{more}")
            if len(lines) > 20:
                lines = lines[:20] + [f"(+{len(lines) - 20})"]
            table.item(row, column).setToolTip("\n".join(lines))

    def _show_bank(self, data, original, path, label):
        self._snd = data
        slots = sfx.samples(data)
        self._edited_keys.clear()
        if original and data != original:
            source = {(b, i): original[o : o + n] for b, i, o, n in sfx.samples(original)}
            self._edited_keys.update(
                f"{b}:{i}" for b, i, o, n in slots if data[o : o + n] != source.get((b, i))
            )
        self.image = path
        disc = self.names.load(path)

        self._by_key = {}
        entries = []
        for number, (bank, index, offset, size) in enumerate(slots, 1):
            held = sfx.loops(data, offset, size)
            key = f"{bank}:{index}"
            self._by_key[key] = (offset, size, held)
            rate = self._rates.get(key)
            entries.append(
                (
                    key,
                    f"SFX {number}",
                    (
                        number,
                        bank,
                        index,
                        seconds(sfx.length(size), rate or sfx.RATE),
                        "loop" if held else "",
                        self._rate_text(key),
                        "",
                        "",
                        "",
                        "",
                    ),
                    held,
                )
            )
        self.transport.set_entries(entries, self.names.names())
        self._rate_tooltips()
        self.export_all.setEnabled(True)
        self.replace_btn.setEnabled(self.snd_edits is not None)
        named = len(self.names.names())
        self.status.setText(
            _tr('{0}: {1} waveforms in {2} banks').format(label, len(slots), 1 + max(s[0] for s in slots))
            + (_tr(', {0} named ({1}).').format(named, disc) if disc else ".")
            + _tr(
                " Select one and press F2, or Rename, to name it. A looping sound repeats until "
                "you play another one."
            )
        )

    # --- playing ------------------------------------------------------

    def ready(self):
        """Whether a sound bank is open."""
        return self._snd is not None

    def show_sound(self, exe, overlay, area, number, pitch=0):
        """Select the sample behind a sound number of the game. Returns its key; ValueError if it
        has none."""
        from game.events.event_preview import sound_definition

        if not self.ready():
            raise ValueError(_tr('TOMBA2.SND was not found; attach the source disc to preview audio.'))
        found = sound_definition(exe, overlay, bytes(self._snd), area, number, pitch)
        for key, (offset, _size, _held) in self._by_key.items():
            if offset == found['sample'][0] and self.transport.select_key(key) >= 0:
                return key
        raise ValueError(_tr('The sound’s waveform is unresolved.'))

    def _heard_differently(self):
        """Render sounds anew; one that is playing starts over that way."""
        self._cache.clear()
        state = self.transport.player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.transport.play_row(self.transport.current_row())
        elif state == QMediaPlayer.PlaybackState.PausedState:
            self.transport.stop()

    def _wav(self, key):
        """(WAV bytes, endless) of one sound, made once and kept."""
        if key not in self._cache:
            made = None
            if self.in_game.isChecked():
                try:
                    made = self._as_in_game(key)
                except Exception as exc:
                    print(f"sound {key}: {exc}")
            if made is None:
                offset, length, _loops = self._by_key[key]
                samples = sfx.decode(self._snd, offset, length)
                # At the rate the game's own sound table plays it, where one
                # names it; the reference rate otherwise.
                made = xa.wav_bytes(samples, self._rates.get(key, sfx.RATE), 1), False
            self._cache[key] = made
        return self._cache[key]

    def _as_in_game(self, key):
        """The sound through the game's own volume, envelope and reverb, or
        None where nothing is known to play it."""
        found = self._setups.get(key)
        if not found:
            return None
        how = found.get(self._rates.get(key)) or next(iter(found.values()))
        if how[0] == "sound":
            from game.events.event_preview import sound_samples

            _kind, sound, area, pitch = how
            clip, rate, _note = sound_samples(
                self._exe,
                self._overlays.get(area, b""),
                self._snd,
                area or 0,
                sound,
                pitch,
                reverb=self.reverb.isChecked(),
            )
            return xa.wav_bytes_raw(clip.tobytes(), rate, 2), clip.forever
        _kind, bank, note = how
        stereo, _used = seq.render(
            None, None, self._snd, bank, [note], int(key.split(":")[1]), self.reverb.isChecked()
        )
        return xa.wav_bytes_raw(seq.pcm(stereo), seq.RATE, 2), False

    def _preview(self, key):
        """This waveform's envelope, for the thumbnail column."""
        if key not in self._by_key or self._snd is None:
            return None
        # Thumbnail workers must never populate the playback cache after
        # switching projects, since both projects use the same slot keys.
        data = self._snd
        offset, length, _ = self._by_key[key]
        return peaks(xa.wav_bytes(sfx.decode(data, offset, length), self._rates.get(key, sfx.RATE), 1))

    def _wanted(self, key):
        if key not in self._by_key or self._snd is None:
            return
        wav, forever = self._wav(key)
        self.transport.show_wave(wav, self._caption(key))
        self.transport.play_bytes(wav, forever)

    def _caption(self, key):
        name = self.names.get(key) if self.names else ""
        return name or _tr('Sound {0}').format(key)

    # --- naming and saving --------------------------------------------

    def _renamed(self, key, name):
        path = self.names.rename(key, name)
        self.status.setText(
            (_tr('Named {0}.').format(key) if name else _tr('Cleared the name for {0}.').format(key))
            + (
                _tr(' Saved to {0}.').format(os.path.basename(path))
                if path
                else _tr(" No disc serial found, so the name was not saved.")
            )
        )

    def _save_one(self, key, path):
        if key not in self._by_key:
            return
        try:
            audio_export.save(path, self._wav(key)[0])
        except Exception as exc:
            self.status.setText(_tr('Could not save: {0}').format(exc))
            return
        self.status.setText(_tr('Wrote {0}.').format(os.path.basename(path)))

    def _sound_menu(self, pos):
        table = self.transport.list
        row = table.rowAt(pos.y())
        if row < 0:
            return
        table.setCurrentCell(row, table.name_col)
        menu = QMenu(self)
        replace = menu.addAction(self.replace_btn.text())
        replace.setEnabled(self.replace_btn.isEnabled())
        if menu.exec(table.viewport().mapToGlobal(pos)) is replace:
            self._replace()

    def _replace(self):
        """Swap the selected waveform for a WAV file."""
        from formats.audio.sounds import snd_edit
        from formats.audio.sounds import vag

        key = self.transport.current_key()
        if key not in self._by_key:
            self.status.setText(_tr("Select a sound in the list first."))
            return
        if self.snd_edits is None or not self.snd_edits.loaded():
            self.status.setText(
                _tr(
                    "The sound file isn't loaded, so a sound cannot be replaced. Open the disc "
                    "or a project first."
                )
            )
            return
        bank, index = (int(part) for part in key.split(":"))
        offset, size, held = self._by_key[key]

        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Replace this sound with a WAV"), "", _tr("WAV audio (*.wav);;All files (*)")
        )
        if not path:
            return
        try:
            with open(path, "rb") as f:
                samples, rate = vag.from_wav(f.read())
        except (OSError, ValueError) as exc:
            self.status.setText(_tr("Couldn't use that WAV: {0}").format(exc))
            return

        # Resampled to the rate at which the game plays this slot, so the replacement has the
        # correct pitch and length.
        target = self._rates.get(key) or sfx.RATE
        # Undo a previous full-length rate reduction before sizing a new take.
        # The source disc also recovers the normal rate in older saved projects.
        import math

        current = target
        baseline = self._source_rates.get(key, target)
        restore = round(12 * math.log2(baseline / current))
        lower_by = -restore if restore > 0 else 0
        if lower_by:
            target = baseline
        original = samples
        samples = vag.resample_voice(samples, rate, target)
        blob = vag.encode(samples, loop_start=0 if held else None, repeat=held)

        # Too long for the room the bank has? Offer to cut it rather
        # than just saying no. A sound that is too SHORT needs nothing
        # asked: it already fits, and the bytes left over at the end of
        # the bank are zero-filled by the repack.
        room = self._room_for(bank, index)
        if len(blob) > room:
            kept = (room // sfx.BLOCK) * sfx.BLOCK_SAMPLES
            if kept <= 0:
                self.status.setText(
                    _tr(
                        "There is no space for sound {0}: the other waveforms in bank {1} "
                        "already use all of it."
                    ).format(key, bank)
                )
                return
            lost = (len(samples) - kept) / float(target)
            ask = QMessageBox(self)
            ask.setIcon(QMessageBox.Icon.Question)
            ask.setWindowTitle(_tr("Longer than the slot"))
            ask.setText(
                _tr('That sound is {0:,} byte(s) too big for bank {1}.').format(len(blob) - room, bank)
            )
            fit = (
                self.snd_edits.full_length_rate(
                    bank, index, target, rate, len(original), room, initial_shift=lower_by
                )
                if key in self._rates
                else None
            )
            detail = (
                _tr(
                    'Keep the entire recording at {0:,} Hz with reduced high frequencies, or trim it at the current rate. '
                ).format(fit[0])
                if fit
                else ""
            )
            ask.setInformativeText(
                detail
                + _tr('Trimming keeps {0:.2f} seconds and removes {1:.2f} seconds from the end.').format(
                    kept / target, lost
                )
            )
            full = ask.addButton(_tr("Keep full length"), QMessageBox.ButtonRole.AcceptRole) if fit else None
            cut = ask.addButton(_tr("Cut it to fit"), QMessageBox.ButtonRole.AcceptRole)
            ask.addButton(QMessageBox.StandardButton.Cancel)
            ask.setDefaultButton(full or cut)
            ask.exec()
            if full is not None and ask.clickedButton() is full:
                target, steps = fit
                lower_by += steps
                samples = vag.resample_voice(original, rate, target)
            elif ask.clickedButton() is cut:
                samples = samples[:kept]
            else:
                return
            blob = vag.encode(samples, loop_start=0 if held else None, repeat=held)
            trimmed = ask.clickedButton() is cut
        else:
            trimmed = False

        try:
            state = self.snd_edits.stage_sound(bank, index, blob, lower_by=lower_by)
        except snd_edit.SndEditError as exc:
            self.status.setText(str(exc))
            return
        self.edits_changed.emit()

        self.transport.stop()
        self._snd = self.snd_edits.rebuild()
        for b, i, at, length in sfx.samples(self._snd):
            slot = f"{b}:{i}"
            self._by_key[slot] = (at, length, self._by_key[slot][2])
        self._source_rates.setdefault(key, current)
        self._rates[key] = target
        self._cache.pop(key, None)
        self._edited_keys.add(key)
        table = self.transport.list
        if target != current:
            table.item(table.currentRow(), table.name_col + 1 + table.columns.index('Rate')).setText(
                _tr('{0} Hz').format(target)
            )
        table.item(table.currentRow(), table.name_col + 4).setText(seconds(sfx.length(len(blob)), target))
        wav = self._wav(key)[0]
        self.transport.show_wave(wav, self._caption(key))
        self.transport.set_preview(key, peaks(wav))
        self.status.setText(
            _tr('Sound {0} replaced from {1} - {2:,} samples at {3} Hz').format(
                key, os.path.basename(path), len(samples), target
            )
            + (_tr(" (cut to fit)") if trimmed else "")
            + (_tr(", looping.") if held else ".")
            + _tr(
                ' Bank {0} now uses {1:,} of {2:,} bytes - {3:,} free. Save the project to keep it.'
            ).format(bank, state['used'], state['capacity'], state['free'])
        )

    def _room_for(self, bank, index):
        """How many bytes this one waveform is allowed to take.

        The bank's whole area, less what every OTHER sound in it needs -
        so it counts against the replacements already staged, not
        against what the disc shipped."""
        state = self.snd_edits.compute_sounds(bank)
        held_now = self.snd_edits.sound(bank, index)
        return state["capacity"] - (state["used"] - len(held_now or b""))

    def _save_all(self):
        folder = QFileDialog.getExistingDirectory(self, _tr("Save all waveforms to..."))
        if not folder:
            return
        written = 0
        for row, key in enumerate(self._by_key):
            name = self.names.get(key)
            bank, index = key.split(":")
            stem = audio_export.safe_name(f"{row:03d}_{bank}-{index}" + (f"_{name}" if name else ""))
            try:
                self.status.setText(stem)
                QApplication.processEvents()
                audio_export.save(os.path.join(folder, f"{stem}.wav"), self._wav(key)[0])
                written += 1
            except Exception as exc:
                self.status.setText(_tr('Stopped at {0}: {1}').format(stem, exc))
                return
        self.status.setText(_tr('Wrote {0} waveforms into {1}.').format(written, folder))

    def closeEvent(self, event):
        self._join_jobs()
        self.transport.stop()
        super().closeEvent(event)
