"""The list and player shared by the Music, Dialogues and SFX tabs.

It has play, pause, stop, previous, next, a seek bar, volume, rename and save. Audio is given as WAV
to QMediaPlayer, which handles seeking and position.

Every row has a key such as "BGM.XA:1:2". Names, `wanted` and `save_requested` all use keys rather
than row numbers, because the list can be sorted while something is still decoding.

`columns=` adds columns next to the name. `pitch=True` adds a slider that changes playback speed,
which is how the console changes a sample's pitch.
"""

import os

from PyQt6.QtCore import QBuffer, QByteArray, QEvent, QThread, QTimer, Qt, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStyle,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from formats.audio import audio_export
from formats.audio.transport_icons import set_glyph
from gui.widgets.waveform import WaveDelegate, WaveView, peaks
from gui.i18n import tr as _tr
from gui.i18n import N_, label_compound
from gui.widgets.row_hover import RowHoverDelegate, whole_rows

KEY = Qt.ItemDataRole.UserRole
DESCRIPTION = Qt.ItemDataRole.UserRole + 1
LOOPS = Qt.ItemDataRole.UserRole + 2

# A narrower default than Stretch would give it: with extra columns
# competing for room (SFX's Index/Bank/Slot/Length/Loop), the name does
# not need to eat every pixel that isn't currently used, and the user
# can still drag it wider - see the Interactive resize mode below.
NAME_COLUMN_WIDTH = 220
# The thumbnail column, when a panel asks for one.
WAVE_COLUMN_WIDTH = 110
# Minimum and maximum width of a data column when it is sized to its contents. The maximum is needed
# for the "Instruments" column in Music, which lists every instrument of a sequence and can be wider
# than the window.
MIN_DATA_COLUMN = 44
MAX_DATA_COLUMN = 200
MIN_NAME_COLUMN = 120


def clock(ms):
    """Milliseconds as m:ss."""
    if not ms or ms < 0:
        ms = 0
    seconds = int(ms) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


def precise_clock(ms):
    """m:ss.xx for short clips where a whole-second clock stays at 0:00."""
    centiseconds = max(0, int(ms or 0)) // 10
    return f"{centiseconds // 6000}:" f"{(centiseconds // 100) % 60:02d}.{centiseconds % 100:02d}"


class FlagItem(QTableWidgetItem):
    """A yes/no cell: a tick to read, not to click. None is neither."""

    def __init__(self, on):
        super().__init__()
        self.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        if on is not None:
            self.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            self.setData(Qt.ItemDataRole.AccessibleTextRole, _tr("yes") if on else _tr("no"))

    def _rank(self):
        state = self.data(Qt.ItemDataRole.CheckStateRole)
        return -1 if state is None else int(Qt.CheckState(state) == Qt.CheckState.Checked)

    def __lt__(self, other):
        return self._rank() < other._rank() if isinstance(other, FlagItem) else super().__lt__(other)


class FlagDelegate(RowHoverDelegate):
    """Draws a FlagItem's tick mid-cell, as the theme draws any checkbox."""

    def __init__(self, table):
        super().__init__(table)
        self._box = QCheckBox(table)
        self._box.hide()

    def paint(self, painter, option, index):
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        cell.features &= ~QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        style = self._box.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, cell, painter, option.widget)
        state = index.data(Qt.ItemDataRole.CheckStateRole)
        if state is None:
            return
        tick = QStyleOptionButton()
        tick.initFrom(self._box)
        tick.state = QStyle.StateFlag.State_Enabled | (
            QStyle.StateFlag.State_On
            if Qt.CheckState(state) == Qt.CheckState.Checked
            else QStyle.StateFlag.State_Off
        )
        size = style.subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, tick, self._box).size()
        tick.rect = QStyle.alignedRect(
            Qt.LayoutDirection.LeftToRight, Qt.AlignmentFlag.AlignCenter, size, option.rect
        )
        style.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, tick, painter, self._box)


class _PeakJob(QThread):
    """One row's audio, reduced to an envelope.

    Made one at a time and only for visible rows, because each one needs a disc read and a decode.
    """

    done = pyqtSignal(str, object)

    def __init__(self, key, fetch):
        super().__init__()
        self.key, self.fetch = key, fetch

    def run(self):
        try:
            # The panel returns the finished preview, an envelope or a Notes, because it depends on
            # whether the row is audio or a sequence.
            self.done.emit(self.key, self.fetch(self.key))
        except Exception:
            # A row that cannot be decoded gets no thumbnail. The error is shown when the row is
            # played.
            self.done.emit(self.key, None)


class AudioTransport(QWidget):
    """A playlist with transport controls, renaming and saving.

    The owner supplies the audio: `wanted` carries the KEY of the row, and the owner calls
    play_url() or play_bytes() when the audio is ready, so decoding can run in a separate thread.
    Saving works the same way through `save_requested`.

    The save buttons (`save_wav`/`save_mp3`) are made here, but the owner puts them in its own
    toolbar. "Save all" belongs to the owner too.
    """

    wanted = pyqtSignal(str)
    renamed = pyqtSignal(str, str)  # key, new name ("" clears it)
    save_requested = pyqtSignal(str, str)  # key, path
    timeline_link_requested = pyqtSignal(object)  # the caption's target

    def __init__(
        self,
        parent=None,
        columns=None,
        pitch=False,
        source=N_("Audio"),
        autoplay_default=False,
        always_loopable=False,
        loop_beats_autoplay=False,
        select_plays=True,
        autoplay_label=N_("Autoplay"),
        previews=False,
    ):
        super().__init__(parent)
        # Name of this list (Music, Dialogues or SFX), used when the selection is printed.
        self.source = source
        self._scrubbing = False
        # Cursor position set while nothing was playing. Play starts from it.
        self._start_at = 0.0
        # A new source can reject a seek until its duration is known, so the chosen position is
        # stored and applied again later.
        self._start_pending = False
        self._source_ready = False
        # True while this is moving the slider itself. The slider's
        # valueChanged cannot tell a drag from a programmatic move, and
        # without this the transport's own updates counted as the
        # person dragging - setRange() on a new track reset the value,
        # which overwrote the position they had just chosen with zero,
        # a line before it was going to be used.
        self._syncing = False
        self._timeline_text_provider = None
        self._timeline_target_provider = None
        self._timeline_target = None
        self._buffer = None
        self._current = -1
        self._looping = False
        self._extra_columns = list(columns or [])
        self._has_pitch = pitch
        # SFX marks only some rows as looping (samples that the game sustains), and Loop applies
        # only to those. Music passes True, so every row can loop.
        self._always_loopable = always_loopable
        # For SFX, Autoplay has priority when both are checked, so that stepping through the list
        # does not stop on a looping sample. For Music, Loop has priority: the track repeats until
        # Loop is switched off.
        self._loop_beats_autoplay = loop_beats_autoplay
        self._autoplay_default = autoplay_default
        # With select_plays, choosing a row plays it, which suits browsing SFX and Dialogues. Music
        # does not use it: there the checkbox only means "play the next song after this one", and
        # opening a disc must not start any music.
        self._select_plays = select_plays
        self._autoplay_label = autoplay_label
        # A thumbnail column in front of the name, filled in as rows
        # come into view - see enable_previews().
        self._previews = previews
        self._peak_fetch = None
        self._peak_cache = {}
        self._peak_job = None
        # True while this is setting column widths itself, so its own
        # sectionResized does not read as the person dragging one.
        self._sizing = False
        self._peak_timer = QTimer(self)
        self._peak_timer.setSingleShot(True)
        self._peak_timer.setInterval(30)
        self._peak_timer.timeout.connect(self._next_peak)

        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.output.setVolume(0.8)
        self.player.positionChanged.connect(self._moved)
        self.player.durationChanged.connect(self._sized)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.mediaStatusChanged.connect(self._status_changed)

        # Every list of this transport, and the one used last. See add_list().
        self.lists = []
        self.list = self._make_list(self._extra_columns, source)

        self.play_button = QPushButton()
        set_glyph(self.play_button, "play")
        self.play_button.clicked.connect(self._toggle)
        stop = QPushButton()
        set_glyph(stop, "stop")
        stop.clicked.connect(self.stop)
        previous = QPushButton()
        set_glyph(previous, "previous")
        previous.clicked.connect(lambda: self.step(-1))
        following = QPushButton()
        set_glyph(following, "next")
        following.clicked.connect(lambda: self.step(1))

        rename = QPushButton(_tr("Rename"))
        rename.setToolTip(
            _tr("Rename this entry (F2). Names are saved per disc.")
        )
        rename.clicked.connect(self.rename_current)
        self.autoplay = QCheckBox(self._autoplay_label)
        self.autoplay.setChecked(self._autoplay_default)
        if self._select_plays:
            self.autoplay.setToolTip(
                _tr(
                    "Play an entry as soon as it is selected, not only on double-click or Play, "
                    "and continue with the next one when it ends."
                )
                + (
                    _tr(" On by default.")
                    if self._autoplay_default
                    else _tr(
                        " Off by default, so that browsing the list with the arrow keys does not "
                        "start playback."
                    )
                )
            )
        else:
            self.autoplay.setToolTip(
                _tr(
                    "When a track ends, play the next one. Selecting a row does not start "
                    "playback; use double-click or Play."
                )
                + (_tr(" On by default.") if self._autoplay_default else _tr(" Off by default."))
            )
        self.loop = QCheckBox(_tr("Loop"))
        self.loop.setChecked(False)
        if self._loop_beats_autoplay:
            self.loop.setToolTip(
                _tr(
                    "Repeat the current track. Off by default. If Autoplay is on too, a looping "
                    "track still repeats and does not move on to the next one. After you turn "
                    "this off, the current pass plays to its end, and then Autoplay continues "
                    "with the next entry."
                )
            )
        else:
            self.loop.setToolTip(
                _tr(
                    "Repeat entries that are marked as loops. Off by default. If Autoplay is on "
                    "too, they are played once, so that playback moves on to the next entry. "
                    "Turning this off also stops a loop that is already playing."
                )
            )
        self.loop.toggled.connect(self._loop_toggled)

        self.save_wav = QPushButton(_tr("Save selected to WAV..."))
        self.save_wav.clicked.connect(lambda: self._save("wav"))
        self.save_mp3 = QPushButton(_tr("Save selected to MP3..."))
        self.save_mp3.clicked.connect(lambda: self._save("mp3"))
        if not audio_export.have_mp3():
            self.save_mp3.setToolTip(
                _tr(
                    "No MP3 encoder found. Install one with "
                    "\"pip install lameenc\", or put ffmpeg on PATH."
                )
            )

        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, 0)
        self.position.sliderPressed.connect(self._grab)
        self.position.sliderReleased.connect(self._release)
        # Dragging the slider also moves the wave cursor. The player's position cannot be used here,
        # because it does not change until the drag ends.
        self.position.valueChanged.connect(self._slider_moved)
        self.time = QLabel("0:00.00 / 0:00.00" if source == "SFX" else "0:00 / 0:00")

        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setMaximumWidth(120)
        self.volume.valueChanged.connect(lambda v: self.output.setVolume(v / 100))

        if self._has_pitch:
            # +/-50%, i.e. half speed to one and a half times over -
            # enough range to hear a genuinely different pitch, not so
            # much that "a little up or down" turns into a novelty
            # voice. 0 is the sample's own, unmodified pitch.
            pitch_tip = _tr(
                "Preview this waveform faster or slower, like the SPU when it plays one sample "
                "at different pitches. This does not change the file."
            )
            self.pitch = QSlider(Qt.Orientation.Horizontal)
            self.pitch.setRange(-50, 50)
            self.pitch.setValue(0)
            self.pitch.setMaximumWidth(120)
            self.pitch.setToolTip(pitch_tip)
            # The spin box is for fine steps of 1%, which a slider is too coarse for. The two follow
            # each other, and only the spin box applies the pitch.
            self.pitch_box = QSpinBox()
            self.pitch_box.setRange(-50, 50)
            self.pitch_box.setSuffix("%")
            self.pitch_box.setToolTip(pitch_tip)
            self.pitch.valueChanged.connect(self.pitch_box.setValue)
            self.pitch_box.valueChanged.connect(self.pitch.setValue)
            self.pitch_box.valueChanged.connect(self._pitch_changed)

        # The big preview is directly above the seek bar and shows the same position. Dragging one
        # moves the other.
        self.wave = WaveView()
        self.wave.setToolTip(_tr("The current track. Click or drag to jump to a position."))
        self.wave.scrubbed.connect(self._wave_scrubbed)
        self.wave.link_clicked.connect(
            lambda: self._timeline_target is not None
            and self.timeline_link_requested.emit(self._timeline_target)
        )
        self.timeline_caption = QWidget()
        self.timeline_caption.setStyleSheet("background: #000;")
        caption_layout = QVBoxLayout(self.timeline_caption)
        caption_layout.setContentsMargins(10, 4, 10, 5)
        caption_layout.setSpacing(1)
        self.timeline_area = QLabel()
        self.timeline_area.setStyleSheet("color: #6d6d72; font-style: italic;")
        self.timeline_area.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.timeline_area.setTextFormat(Qt.TextFormat.PlainText)
        self.timeline_text = QLabel()
        self.timeline_text.setWordWrap(True)
        self.timeline_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.timeline_text.setTextFormat(Qt.TextFormat.RichText)
        self.timeline_text.setStyleSheet("color: white; font-size: 20px; font-weight: 700;")
        caption_font = self.timeline_text.font()
        caption_font.setBold(True)
        self.timeline_text.setFont(caption_font)
        # The text changes with every seek; a label's minimum size follows
        # its text, so without this a long line widens the whole window.
        for label in (self.timeline_area, self.timeline_text):
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.timeline_area.setWordWrap(False)
        caption_layout.addWidget(self.timeline_area, 0, Qt.AlignmentFlag.AlignTop)
        caption_layout.addWidget(self.timeline_text, 1)
        self.timeline_caption.hide()

        # Keep the waveform and seek slider the same width. Their
        # cursors represent the same fraction, so neither gets a clock
        # label consuming horizontal space on only one of those rows.
        self.time.setVisible(source in ("Dialogues", "SFX"))
        seek = QHBoxLayout()
        seek.addWidget(self.position, 1)
        row = QHBoxLayout()
        for button in (previous, self.play_button, stop, following):
            row.addWidget(button)
        if source in ("Dialogues", "SFX"):
            self.time.setMinimumWidth(112 if source == "Dialogues" else 126)
            row.addWidget(self.time)
        self._controls = row
        self._control_at = row.count()
        row.addStretch(1)
        if self._has_pitch:
            row.addWidget(QLabel(_tr("Pitch")))
            row.addWidget(self.pitch)
            row.addWidget(self.pitch_box)
        row.addWidget(QLabel(_tr("Volume")))
        row.addWidget(self.volume)
        tools = QHBoxLayout()
        tools.addWidget(rename)
        tools.addWidget(self.autoplay)
        tools.addWidget(self.loop)
        tools.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.timeline_caption)
        layout.addWidget(self.wave)
        layout.addLayout(seek)
        layout.addLayout(row)
        layout.addLayout(tools)

    def add_control(self, widget):
        """Put a control of the owner's beside the play buttons."""
        self._controls.insertWidget(self._control_at, widget)
        self._control_at += 1

    # --- the previews -------------------------------------------------

    def enable_previews(self, fetch):
        """Fill the thumbnail column from `fetch`.

        `fetch(key)` returns an envelope from waveform.peaks(), or a waveform.Notes for a sequence.
        It is called on a worker thread, one key at a time, so it should open its own file handle.
        """
        self._peak_fetch = fetch
        self._want_peaks()

    def _peaks_for(self, key):
        """What the delegate paints, or None while it is being worked
        out. Never computes: a delegate runs inside paint."""
        held = self._peak_cache.get(key)
        return held or None

    def _want_peaks(self, *_args):
        # Asked of the lists, not of the transport: previews are per
        # list, and Music turns them off for its tracks while leaving
        # them on for its sequences.
        if self._peak_fetch is None:
            return
        if any(table.name_col for table in self.lists):
            self._peak_timer.start()

    def _visible_keys(self, table):
        """The keys of the rows on screen, top to bottom."""
        if table.rowCount() == 0:
            return []
        height = table.viewport().height()
        first = max(0, table.rowAt(0))
        last = table.rowAt(max(0, height - 1))
        if last < 0:
            last = table.rowCount() - 1
        out = []
        for row in range(first, min(last + 2, table.rowCount())):
            item = table.item(row, table.name_col)
            if item is not None:
                out.append(item.data(KEY))
        return out

    def _next_peak(self):
        """Start the next thumbnail that a visible row is missing.

        They run one at a time, and the next starts from the last one's finished() signal. Dropping
        a QThread before it has finished would crash the program.
        """
        if self._peak_fetch is None or self._peak_job is not None:
            return
        for table in self.lists:
            if not table.name_col:
                continue
            for key in self._visible_keys(table):
                if key and key not in self._peak_cache:
                    job = _PeakJob(key, self._peak_fetch)
                    job.done.connect(self._got_peak)
                    job.finished.connect(self._peak_finished)
                    self._peak_job = job
                    job.start()
                    return

    def _peak_finished(self):
        job, self._peak_job = self._peak_job, None
        if job is not None:
            job.deleteLater()
        self._peak_timer.start()

    def set_preview(self, key, preview):
        if self._peak_job is not None and self._peak_job.key == key:
            self._peak_job.superseded = True
        self._store_preview(key, preview)

    def _got_peak(self, key, preview):
        if not getattr(self.sender(), "superseded", False):
            self._store_preview(key, preview)

    def _store_preview(self, key, preview):
        # False means it was tried and has no thumbnail, so it is not requested again on every
        # scroll. None means it was not tried yet.
        self._peak_cache[key] = preview or False
        for table in self.lists:
            if table.name_col:
                table.viewport().update()

    # --- the big preview ----------------------------------------------

    def show_wave(self, wav, caption=""):
        """Draw `wav`'s envelope in the big view."""
        self.wave.set_envelope(peaks(wav) if wav else None, caption)

    def show_sequence(self, notes, span, caption=""):
        """Draw a sequence's notes there instead - see WaveView."""
        self.wave.set_sequence(notes, span, caption)

    def clear_wave(self):
        self.wave.clear()

    def set_timeline_text_provider(self, provider):
        """Show context text for the current point in the waveform.

        Dialogues uses this for its TXTD line; other audio surfaces leave
        it unset and retain the compact waveform-only layout.
        """
        self._timeline_text_provider = provider
        self.timeline_caption.setVisible(provider is not None)
        self._update_timeline_text(self.wave.position)

    def set_timeline_target_provider(self, provider):
        """`provider(fraction)` -> whatever the caption's text came from
        (or None). Adds a "TXTD" button in the waveform's corner that
        emits timeline_link_requested with it."""
        self._timeline_target_provider = provider
        self.wave.set_link("TXTD" if provider else None)
        self.wave.setToolTip(
            self.wave.toolTip() + (_tr("\nThe TXTD button opens the current line.") if provider else "")
        )
        self._update_timeline_text(self.wave.position)

    def _update_timeline_text(self, fraction):
        if self._timeline_target_provider is not None:
            try:
                self._timeline_target = self._timeline_target_provider(fraction)
            except Exception:
                self._timeline_target = None
            self.wave.set_link("TXTD", self._timeline_target is not None)
        if self._timeline_text_provider is None:
            return
        try:
            value = self._timeline_text_provider(fraction)
            area, text = value if isinstance(value, tuple) else ("", value)
            area, text = area or "", text or ""
        except Exception:
            area, text = "", ""
        if area != self.timeline_area.text():
            self.timeline_area.setText(area)
        if text != self.timeline_text.text():
            self.timeline_text.setText(text)

    def stop_previews(self):
        """Let a running thumbnail finish before anything goes away.

        Called when the widget is closed: the worker holds a callable
        belonging to the panel, and the panel must not be torn down
        underneath it."""
        self._peak_timer.stop()
        self._peak_fetch = None
        job, self._peak_job = self._peak_job, None
        if job is not None and job.isRunning():
            job.wait(5000)

    def _wave_scrubbed(self, fraction):
        """The big view was dragged; the sound follows it."""
        self._start_at = fraction
        # QMediaPlayer reports its position asynchronously, so the dialogue caption is updated here
        # too while the waveform is dragged.
        self._update_timeline_text(fraction)
        self._start_pending = self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
        length = self.player.duration()
        if length > 0:
            self.player.setPosition(int(fraction * length))

    # --- the list -----------------------------------------------------

    def _make_list(self, columns, source, previews=None):
        # The thumbnail is in front of the name, so code that needs the row's item uses
        # table.name_col instead of column 0. This is set per list, because Music has two lists with
        # different thumbnails.
        lead = 1 if (self._previews if previews is None else previews) else 0
        table = QTableWidget(0, 1 + lead + len(columns))
        table.columns, table.source = list(columns), source
        table.name_col = lead
        whole_rows(table)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().setVisible(False)
        table.setSortingEnabled(True)
        table.setHorizontalHeaderLabels(
            ([_tr("Wave")] if table.name_col else []) + [_tr("Name")] + [_tr(c) for c in table.columns]
        )
        # Every column can be resized by the user. The name column starts at a fixed width and does
        # not stretch.
        header = table.horizontalHeader()
        for i in range(table.columnCount()):
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
        if table.name_col:
            table.setColumnWidth(0, WAVE_COLUMN_WIDTH)
        table.setColumnWidth(table.name_col, NAME_COLUMN_WIDTH)
        # NOT stretchLastSection: with seven columns that pushed the
        # early ones off the left of the pane while the last one grew
        # to fill whatever was left. The slack goes to Name instead,
        # and the data columns are sized to what is in them - see
        # _fit_columns.
        header.setStretchLastSection(False)
        table.auto_columns = True
        header.sectionResized.connect(lambda col, *_a, t=table: self._column_dragged(t, col))
        table.cellClicked.connect(lambda _row, _col, t=table: self._use(t))
        table.cellDoubleClicked.connect(lambda row, _col, t=table: self._play_from(t, row))
        table.currentCellChanged.connect(
            lambda row, col, previous, previous_col, t=table: self._maybe_autoplay(
                t, row, col, previous, previous_col
            )
        )
        # F2 renames. Deliberately not SelectedClicked, which would start
        # an edit whenever a chosen row is clicked again.
        table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        table.itemChanged.connect(self._item_changed)
        # Return plays the highlighted row. Done with an event filter, so that it works for every
        # table given to this transport.
        table.installEventFilter(self)
        if table.name_col:
            table.setItemDelegateForColumn(0, WaveDelegate(self._peaks_for, KEY, table))
            # Thumbnails are only made for visible rows, so scrolling requests more of them.
            table.verticalScrollBar().valueChanged.connect(self._want_peaks)
        self.lists.append(table)
        return table

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.Show
            and watched in self.lists
            and not getattr(watched, "fitted", True)
        ):
            # Filled while its tab was hidden, at a width that was not its own yet.
            watched.fitted = True
            QTimer.singleShot(0, lambda: self._fit_columns(watched))
        if event.type() == QEvent.Type.Resize and watched in self.lists:
            # Column widths are set once, when entries arrive. They are not changed when the window
            # is resized, so widths set by the user are kept.
            self._want_peaks()
            return False
        if (
            event.type() == QEvent.Type.KeyPress
            and watched in self.lists
            # Not while a name is being typed in: Return there
            # means "finish the rename", and the editor is a child
            # of the table, so the table never sees that key.
            and watched.state() != QAbstractItemView.State.EditingState
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            row = watched.currentRow()
            if row >= 0:
                self._play_from(watched, row)
                return True
        return super().eventFilter(watched, event)

    def column_tip(self, name, text, table=None):
        """Explain one of the owner's own columns in its header."""
        table = table or self.lists[0]
        if name not in table.columns:
            return
        item = table.horizontalHeaderItem(table.name_col + 1 + table.columns.index(name))
        if item is not None:
            item.setToolTip(text)

    def add_list(self, columns=None, source=N_("Audio"), previews=None):
        """Another list playing through this same player, for the owner to
        lay out beside the first. The controls serve whichever list was
        picked from last; keys must not repeat across lists."""
        return self._make_list(list(columns or []), source, previews)

    def _column_dragged(self, table, column=None):
        """A column whose width was set by the user is no longer resized.

        All columns can be dragged. After that the automatic width is not used for the column.
        """
        if getattr(table, "fill_last_column", False) and column == table.columnCount() - 1:
            return
        if not self._sizing:
            table.auto_columns = False

    def _fit_columns(self, table):
        """Size the data columns to their contents. Name takes the remaining width.

        Called when a list is filled and whenever it is resized.
        """
        # Re-entrancy is not a nicety here: setting a column width can
        # resize the viewport, the viewport's resize comes back through
        # the event filter, and that called this again - straight down
        # into a stack overflow with no Python traceback to show for it.
        if self._sizing:
            return
        if not getattr(table, "auto_columns", True) or table.columnCount() < 2:
            return
        self._sizing = True
        try:
            if getattr(table, "fill_last_column", False):
                # Dialogues keeps its numeric fields narrow and lets
                # "Heard in" use whatever width the window has left.
                # The header stretches that last section on later
                # window resizes, without moving hand-sized columns.
                for col in range(table.name_col + 1, table.columnCount() - 1):
                    table.resizeColumnToContents(col)
                    table.setColumnWidth(col, max(55, min(table.columnWidth(col) + 8, 150)))
                table.resizeColumnToContents(table.name_col)
                table.setColumnWidth(
                    table.name_col, max(140, min(table.columnWidth(table.name_col) + 12, 260))
                )
                table.setColumnWidth(table.columnCount() - 1, 220)
                return
            for col in range(table.name_col + 1, table.columnCount()):
                table.resizeColumnToContents(col)
                width = table.columnWidth(col) + 10
                table.setColumnWidth(col, max(MIN_DATA_COLUMN, min(width, MAX_DATA_COLUMN)))
            if table.name_col:
                table.setColumnWidth(0, WAVE_COLUMN_WIDTH)
            pane = table.viewport().width() - 2
            data = list(range(table.name_col + 1, table.columnCount()))
            used = sum(table.columnWidth(c) for c in range(table.columnCount()) if c != table.name_col)
            table.setColumnWidth(table.name_col, max(MIN_NAME_COLUMN, pane - used))

            # Name is already at its minimum width and the data columns still do not fit, which
            # happens with seven columns in a narrow pane. Reduce them in proportion, widest first,
            # so that the pane does not need to scroll.
            over = (used + table.columnWidth(table.name_col)) - pane
            while over > 0 and data:
                room = sum(table.columnWidth(c) - MIN_DATA_COLUMN for c in data)
                if room <= 0:
                    break
                taken = 0
                for c in data:
                    spare = table.columnWidth(c) - MIN_DATA_COLUMN
                    if spare <= 0:
                        continue
                    share = min(spare, max(1, round(over * spare / room)))
                    table.setColumnWidth(c, table.columnWidth(c) - share)
                    taken += share
                if not taken:
                    break
                over -= taken
        finally:
            self._sizing = False

    def _use(self, table):
        if table is self.list:
            return
        self.list = table
        # Two lists share one player. The selection in the other list is cleared, because Qt would
        # still show it in a paler colour and it would not be clear which list the buttons use.
        for other in self.lists:
            if other is not table:
                other.blockSignals(True)
                other.clearSelection()
                other.blockSignals(False)

    def key_in(self, table):
        """The key of the current row of `table`.

        current_key() returns the row of the list that the controls are connected to. An owner with
        two lists also needs the row of the other one.
        """
        row = table.currentRow()
        item = table.item(row, table.name_col) if row >= 0 else None
        return item.data(KEY) if item is not None else None

    def _play_from(self, table, row):
        self._use(table)
        self.play_row(row)

    def set_entries(self, entries, names=None, table=None):
        """Fill the list.

        Each entry is (key, description), (key, description, values) or (key, description, values,
        loops). The key names the audio and is what a name is stored under; the description is shown
        when there is no name. `values` has one string per extra column, and `loops` marks a sound
        that repeats.

        Sorting is off while the table is filled. `table` is a list from add_list(), by default the
        first one.
        """
        table = table or self.lists[0]
        names = names or {}
        if table is self.list:
            self.stop()
        table.setSortingEnabled(False)
        table.blockSignals(True)
        table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            key, description, *rest = entry
            values = rest[0] if rest else ()
            loops = rest[1] if len(rest) > 1 else False
            item = QTableWidgetItem()
            item.setData(KEY, key)
            item.setData(DESCRIPTION, description)
            item.setData(LOOPS, bool(loops))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            self._show(item, names.get(key, ""))
            table.setItem(row, table.name_col, item)
            if table.name_col:
                # The thumbnail cell needs its own item with the same key, because a delegate only
                # gets its own index.
                thumb = QTableWidgetItem()
                thumb.setData(KEY, key)
                thumb.setFlags(Qt.ItemFlag.ItemIsEnabled)
                table.setItem(row, 0, thumb)
            for col, value in enumerate(values, start=table.name_col + 1):
                cell = QTableWidgetItem()
                cell.setData(Qt.ItemDataRole.DisplayRole, value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, col, cell)
        table.blockSignals(False)
        table.setSortingEnabled(True)
        self._peak_cache.clear()
        self._want_peaks()
        self._fit_columns(table)
        table.fitted = table.isVisible()
        if table.columns:
            # The first column added by the caller is "Index", the order on the disc. A new list is
            # sorted by it, whatever the previous sorting was.
            table.sortItems(table.name_col + 1, Qt.SortOrder.AscendingOrder)
        if entries:
            table.setCurrentCell(0, table.name_col)

    def apply_names(self, names, table=None):
        """Redraw every row against a fresh set of names."""
        table = table or self.lists[0]
        table.blockSignals(True)
        for row in range(table.rowCount()):
            item = table.item(row, table.name_col)
            self._show(item, names.get(item.data(KEY), ""))
        table.blockSignals(False)

    @staticmethod
    def _show(item, name):
        """A named row shows its name; an unnamed one shows what it is."""
        description = item.data(DESCRIPTION) or ""
        item.setText(label_compound(name) if name else description)
        item.setToolTip(description if name else "")

    def _row_for_key(self, key):
        """The current row of a key. Sorting changes it."""
        for row in range(self.list.rowCount()):
            item = self.list.item(row, self.list.name_col)
            if item is not None and item.data(KEY) == key:
                return row
        return -1

    def key_at(self, row):
        item = self.list.item(row, self.list.name_col)
        return item.data(KEY) if item is not None else None

    def name_at(self, row):
        """The row's own name, or "" when it is showing its description."""
        item = self.list.item(row, self.list.name_col)
        if item is None:
            return ""
        text = item.text()
        return "" if text == item.data(DESCRIPTION) else text

    def current_row(self):
        return self.list.currentRow()

    def current_key(self):
        return self.key_at(self.current_row())

    def set_label(self, row, description):
        """Replace a row's description, keeping any name it has."""
        item = self.list.item(row, self.list.name_col)
        if item is None:
            return
        name = self.name_at(row)
        self.list.blockSignals(True)
        item.setData(DESCRIPTION, description)
        self._show(item, name)
        self.list.blockSignals(False)

    # --- renaming -----------------------------------------------------

    def rename_current(self):
        row = self.list.currentRow()
        if row >= 0:
            self.list.editItem(self.list.item(row, self.list.name_col))

    def _item_changed(self, item):
        """A row was renamed: tell the owner, and show the description again if the name was
        cleared.

        The name is column one in a list with thumbnails and column zero otherwise.
        """
        table = item.tableWidget()
        if item.column() != getattr(table, "name_col", 0):
            return
        key = item.data(KEY)
        name = item.text().strip()
        if name == item.data(DESCRIPTION):
            name = ""
        table.blockSignals(True)
        self._show(item, name)
        table.blockSignals(False)
        if key:
            self.renamed.emit(key, name)

    # --- saving -------------------------------------------------------

    def _save(self, suffix):
        row = self.list.currentRow()
        if row < 0:
            return
        item = self.list.item(row, self.list.name_col)
        key = item.data(KEY)
        stem = audio_export.safe_name(self.name_at(row) or item.data(DESCRIPTION) or "audio")
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            _tr('Save as {0}').format(suffix.upper()),
            f"{stem}.{suffix}",
            _tr('{0} audio (*.{1})').format(suffix.upper(), suffix),
        )
        if not chosen:
            return
        if os.path.splitext(chosen)[1].lower() != f".{suffix}":
            chosen += f".{suffix}"
        self.save_requested.emit(key, chosen)

    # --- playing ------------------------------------------------------

    def play_row(self, row):
        """Ask the owner for row `row`; it calls back with the audio."""
        if 0 <= row < self.list.rowCount():
            key = self.key_at(row)
            self._current = row
            self.list.setCurrentCell(row, self.list.name_col)
            if key:
                self.wanted.emit(key)

    def select_key(self, key):
        """Select a row by key, in either list. Returns the row, or -1."""
        for table in self.lists:
            self._use(table)
            row = self._row_for_key(key)
            if row >= 0:
                table.setCurrentCell(row, table.name_col)
                table.scrollToItem(table.item(row, table.name_col))
                return row
        return -1

    def play_key(self, key):
        """Select and request a row by key, in either list."""
        row = self.select_key(key)
        if row >= 0:
            self.play_row(row)

    def play_url(self, url):
        self.stop()
        self._looping = False
        self.player.setSource(QUrl(url) if isinstance(url, str) else url)
        self.player.play()

    def play_bytes(self, data, forever=False):
        """Play a file held in memory, such as a WAV made from decoded audio.

        The buffer is kept on the instance, because the player reads from it while it plays.

        It loops if the selected row can loop and the Loop checkbox is on. loop_beats_autoplay
        decides what happens when Autoplay is on too: for SFX Autoplay wins, so going through the
        list never gets stuck, and for Music Loop wins.
        """
        self.stop()
        current = self.list.item(self._current, self.list.name_col) if self._current >= 0 else None
        self._looping = self._row_loops(current) and self.loop.isChecked()
        if not self._loop_beats_autoplay:
            self._looping = self._looping and not self.autoplay.isChecked()
        self._looping = self._looping or forever  # a seamless endless sound
        self.player.setLoops(QMediaPlayer.Loops.Infinite if self._looping else 1)
        self._buffer = QBuffer(self)
        self._buffer.setData(QByteArray(data))
        self._buffer.open(QBuffer.OpenModeFlag.ReadOnly)
        self._source_ready = False
        self.player.setSourceDevice(self._buffer)
        self._start_pending = self._start_at > 0
        self.player.play()
        if self._has_pitch:
            self.player.setPlaybackRate(1 + self.pitch.value() / 100)

    def stop(self):
        self.player.stop()
        self._looping = False
        if self._buffer is not None:
            self._buffer.close()
            self._buffer = None

    def step(self, by):
        row = self.list.currentRow() + by
        if 0 <= row < self.list.rowCount():
            self.play_row(row)

    def _toggle(self):
        state = self.player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif state == QMediaPlayer.PlaybackState.PausedState:
            self.player.play()
        else:
            self.play_row(max(self.list.currentRow(), 0))

    # --- signals ------------------------------------------------------

    def _maybe_autoplay(self, table, row, _col, previous_row, _previous_col):
        """Play a row when it is selected, if this list does that (select_plays) and the checkbox is
        on.

        Only for a really new row, because play_row() moves the current cell itself. Without
        select_plays the selection is only printed. Another list takes over only when it has the
        keyboard, not when it is refilled.
        """
        if table is not self.list:
            if not table.hasFocus():
                return
            self._use(table)
        if row >= 0 and row != previous_row:
            # A different entry starts at its own beginning; the
            # cursor position belonged to the one before it.
            self._start_at = 0.0
            self._start_pending = False
            if self.source == "Dialogues":
                # The caption provider reads the selected channel. Keep
                # old channel audio and its waveform from being shown
                # under the new row's TXTD text while changing rows.
                self.stop()
                self.clear_wave()
                self.position.setRange(0, 0)
                total = "0:00"
                if "Length" in self.list.columns:
                    column = self.list.name_col + 1 + self.list.columns.index("Length")
                    cell = self.list.item(row, column)
                    if cell is not None:
                        total = cell.text()
                self.time.setText(f"0:00 / {total}")
                self._update_timeline_text(0.0)
            self._print_selection(row)
        if row >= 0 and row != previous_row and self._select_plays and self.autoplay.isChecked():
            self.play_row(row)

    def _print_selection(self, row):
        """Print the picked entry with its key.

        The label can be renamed by the user. The key is the name used on the disc, and names are
        stored under it. Music, Dialogues and SFX all use this; `source` is the name of the list.
        """
        item = self.list.item(row, self.list.name_col)
        if item is None:
            return
        extras = []
        # The caller's own columns start after the name - which is not
        # column 0 when there is a thumbnail in front of it, so the
        # heading for a cell is looked up from the name column rather
        # than from the cell's absolute position.
        first = self.list.name_col + 1
        for column in range(first, self.list.columnCount()):
            cell = self.list.item(row, column)
            if cell is not None and column - first < len(self.list.columns):
                value = (
                    cell.data(Qt.ItemDataRole.AccessibleTextRole)
                    if isinstance(cell, FlagItem)
                    else cell.data(Qt.ItemDataRole.DisplayRole)
                )
                extras.append(f"{self.list.columns[column - first]} {value or ''}")
        shown = item.text()
        description = item.data(DESCRIPTION)
        print(
            f"selected: {self.list.source}  key {item.data(KEY)}  {description}"
            + (f"  named '{shown}'" if shown and shown != description else "")
            + ("  " + "  ".join(extras) if extras else "")
        )

    def _row_loops(self, item):
        """Whether `item` is loop-eligible at all - every row, for a
        transport built always_loopable (Music), or only rows the
        owner explicitly marked (SFX's own per-row LOOPS flag)."""
        return bool(item and (self._always_loopable or item.data(LOOPS)))

    def _loop_toggled(self, checked):
        """Apply the Loop checkbox to what is playing now. Turning it off lets the current pass
        finish and then stops.
        """
        current = self.list.item(self._current, self.list.name_col) if self._current >= 0 else None
        if not self._row_loops(current):
            return
        if not self._loop_beats_autoplay and self.autoplay.isChecked():
            return
        self._looping = checked
        self.player.setLoops(QMediaPlayer.Loops.Infinite if checked else 1)

    def _pitch_changed(self, value):
        """Applied immediately while something is playing, not only on the next play_bytes()."""
        self.player.setPlaybackRate(1 + value / 100)

    def _slider_moved(self, ms):
        length = self.position.maximum()
        fraction = ms / length if length > 0 else 0.0
        self._set_time(ms, length)
        if not self._syncing:
            self._start_at = fraction
            self._start_pending = self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
        self.wave.set_position(fraction)
        self._update_timeline_text(fraction)

    def _grab(self):
        self._scrubbing = True

    def _release(self):
        self._scrubbing = False
        self.player.setPosition(self.position.value())

    def _moved(self, ms):
        if not self._scrubbing:
            self._syncing = True
            try:
                self.position.setValue(ms)
            finally:
                self._syncing = False
        length = self.player.duration()
        self._set_time(ms, length)
        # The big view's cursor shows the same position as the slider, so both are updated from
        # here.
        if not self._scrubbing:
            self.wave.set_position(ms / length if length > 0 else 0.0)
            self._update_timeline_text(ms / length if length > 0 else 0.0)

    def _apply_start(self):
        if not self._source_ready or not self._start_pending or self._start_at <= 0:
            return
        length = self.player.duration()
        if length > 0:
            self.player.setPosition(int(self._start_at * length))
            self._start_pending = False

    def _sized(self, ms):
        self._syncing = True
        try:
            self.position.setRange(0, ms)
        finally:
            self._syncing = False
        self._apply_start()
        self._set_time(self.player.position(), ms)

    def _set_time(self, position, duration):
        fmt = precise_clock if self.source == "SFX" else clock
        shown = f"{fmt(position)} / {fmt(duration)}"
        self.time.setText(shown)
        self.wave.set_clock(shown)

    def _state_changed(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        set_glyph(self.play_button, "pause" if playing else "play")

    def _status_changed(self, status):
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            # setSourceDevice() discards its old source asynchronously.
            # Until this point duration() can still describe the sound
            # just stopped, so a seek here is the first safe one.
            self._source_ready = True
            self._apply_start()
        # Autoplay also controls whether the next row plays when one finishes. When it is off,
        # playback stops. The repeats of a looping track do not count as finished.
        if status == QMediaPlayer.MediaStatus.EndOfMedia and not self._looping and self.autoplay.isChecked():
            self.step(1)

    def closeEvent(self, event):
        self.stop()
        self.stop_previews()
        super().closeEvent(event)
