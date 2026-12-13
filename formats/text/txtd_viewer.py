import re

from PyQt6.QtCore import (QBuffer, QByteArray, Qt, QThread, pyqtSignal)
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtGui import (
    QStandardItem, QStandardItemModel, QFont, QIcon, QBrush, QColor,
    QSyntaxHighlighter, QTextCharFormat,
)
from PyQt6.QtWidgets import (
    QTreeView, QWidget, QVBoxLayout, QSplitter, QMessageBox,
    QLabel, QTextEdit, QHBoxLayout, QPushButton, QCheckBox, QComboBox,
    QFileDialog, QSlider,
)
import formats.text.txtd as txtd
from formats.text import voice_link
from formats.audio import audio_export
from disc import disc_library
from formats.audio import xa
from formats.audio.audio_transport import precise_clock
from formats.audio.voice_edit import VoiceEditStore
from gui.widgets.margin_text_edit import MarginTextEdit
from formats.audio.transport_icons import set_glyph
from formats.text.font_preview import FontPreview
from formats.audio.voice_import import confirm_length
from gui.widgets import panel_title
from gui.widgets.waveform import WaveView, peaks
from gui import theme


# Import the necessary icons
from icons.icons import icon_TXTD_master, icon_TXTD_entry
from gui.i18n import tr as _tr

# Custom item-data role used to link a tree row back to its
# (master_index, entry_index) position in self.current_data.
ENTRY_LOCATION_ROLE = Qt.ItemDataRole.UserRole + 10


class _ResolveFallbackChannels(QThread):
    """Decoding every one of an overlay's 32 channels once, to work out
    which one a fallback-matched master actually speaks through (see
    VoiceLink.set_masters / _resolve_fallback_channels).

    Off the GUI thread on purpose: it takes the better part of a minute,
    and running it inline froze the window solid for that whole time on
    a build whose code layout read_dispatch's pattern doesn't match -
    the Japanese retail disc among them. Left unparented deliberately,
    same as voice_panel.py's own _Decode: a QThread owned by a widget is
    destroyed with it, and destroying one still running takes the
    process down."""

    done = pyqtSignal()

    def __init__(self, voice_link):
        super().__init__()
        self.voice_link = voice_link

    def run(self):
        self.voice_link._resolve_fallback_channels()
        self.done.emit()

# --- Entry tree row colors -------------------------------------------------
# Whole-row colors used in the *tree* to flag an entry's edit status. These
# are plain foreground overrides on the QStandardItem (no rich text) - the
# tree only ever shows one of: normal, EDITED (dirty, not yet exported), or
# EXPORTED (was edited and successfully exported at least once since).
EDITED_ENTRY_COLOR = "orange"
EXPORTED_ENTRY_COLOR = "green"

# --- {$COLOR} tag highlighting (edit box only) ------------------------------
# The game's dialogue text embeds control tags like "{$ORANGE}", which set
# the color of everything after them until the next color tag. These only
# get highlighted in the editable text box (self.text_edit) - never in the
# tree previews, which stay plain text.
STATE_DEFAULT = 0  # also what {$WHITE} resets to - left unstyled, since
                    # that's already the edit box's normal text color.
STATE_ORANGE = 1
STATE_BLUE = 2
STATE_PINK = 3
STATE_GREEN = 4

TAG_STATE = {
    "WHITE": STATE_DEFAULT,
    "ORANGE": STATE_ORANGE,
    "BLUE": STATE_BLUE,
    "PINK": STATE_PINK,
    "GREEN": STATE_GREEN,
}
# Colors chosen to read reasonably on both light and dark themes; tweak
# freely if they don't match the actual in-game colors.
STATE_COLOR = {
    STATE_DEFAULT: None,
    STATE_ORANGE: "orange",
    STATE_BLUE: "#3d8bfd",
    STATE_PINK: "#ff69b4",
    STATE_GREEN: "#3ddc84",
}

# Matches specifically the five recognized color/reset tags (these change
# the highlighter's current color state).
_COLOR_TAG_RE = re.compile(r"\{\$(" + "|".join(TAG_STATE) + r")\}")
# Matches ANY {$...} control tag, color-setting or not (e.g. {$END},
# {$FF}) - every one of these always renders gray, regardless of what it
# does. Tokens without the leading "$", like "{TRIANGLE}", are NOT control
# tags and are left as ordinary dialogue text.
_ANY_TAG_RE = re.compile(r"\{\$[^{}]*\}")

# Dim gray used for the literal {$...} tag text itself, so it doesn't
# visually compete with the actual dialogue around it.
TAG_TOKEN_COLOR = "#8a8a8a"

# On-screen width guide, mirroring SopViewer's - NOT yet confirmed by a
# real in-game test the way SOP.BIN's 39-char limit was, so treat this
# as a rough placeholder until it's actually verified. The five color
# tags are zero-width (pure formatting, no glyph of their own). Every
# other bracketed tag - {$END}, {$FF}, and non-"$" icon tags like
# {TRIANGLE} - renders as exactly one glyph on screen, so it counts as
# 1 character, not its own (much longer) text length.
SCREEN_CHAR_LIMIT = 39
STATUS_WARNING_COLOR = "#c0392b"
SCREEN_OVERFLOW_COLOR = "#e67e22"

_ANY_BRACKET_TAG_RE = re.compile(r"\{[^{}]*\}")


def _play_pcm(samples, rate):
    """Play 16-bit mono PCM, returning (sink, buffer).

    Both have to be kept by the caller: the sink reads from the buffer
    for as long as it plays, and letting either go collects it mid-play.

    The bytes go in with setData rather than QBuffer(QByteArray(...)) -
    that constructor keeps a pointer to the array instead of taking it,
    so a temporary passed in is freed while the sink is still reading it,
    which plays noise and then crashes."""
    import array

    from PyQt6.QtCore import QBuffer
    from PyQt6.QtMultimedia import QAudioFormat, QAudioSink

    fmt = QAudioFormat()
    fmt.setSampleRate(rate)
    fmt.setChannelCount(1)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    buffer = QBuffer()
    buffer.setData(array.array("h", samples).tobytes())
    buffer.open(QBuffer.OpenModeFlag.ReadOnly)
    sink = QAudioSink(fmt)
    sink.start(buffer)
    return sink, buffer


def _visible_length(text):
    text = _COLOR_TAG_RE.sub("", text)
    text = _ANY_BRACKET_TAG_RE.sub("X", text)
    return len(text)


class EntryTextHighlighter(QSyntaxHighlighter):
    """Syntax-highlights a TXTD entry's raw text inside the edit box.

    Every {$...} control tag - whether it sets a color (WHITE/ORANGE/
    BLUE/PINK/GREEN) or not (e.g. {$END}, {$FF}) - is always rendered in
    TAG_TOKEN_COLOR (gray), so the tag syntax itself stays out of the way.
    The five color tags additionally change the color of the dialogue
    text that follows them, until the next color tag - including across
    line breaks, since a color can span multiple lines of an entry.
    {$WHITE} (and anything before the first tag) is left unstyled, which
    is already the edit box's normal default text color.

    Only ever attached to self.text_edit's document - the tree previews
    stay plain text, unaffected by any of this.
    """

    def __init__(self, document):
        super().__init__(document)
        self._tag_format = QTextCharFormat()
        self._tag_format.setForeground(QColor(TAG_TOKEN_COLOR))

        self._state_formats = {}
        for state, color in STATE_COLOR.items():
            if color is None:
                continue
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            fmt.setFontWeight(QFont.Weight.Bold)
            self._state_formats[state] = fmt

    def highlightBlock(self, text):
        state = self.previousBlockState()
        if state < 0:
            state = STATE_DEFAULT

        pos = 0
        for m in _ANY_TAG_RE.finditer(text):
            if m.start() > pos:
                self._apply_state(pos, m.start() - pos, state)

            # The tag token itself is always gray, regardless of state.
            self.setFormat(m.start(), len(m.group(0)), self._tag_format)

            color_match = _COLOR_TAG_RE.fullmatch(m.group(0))
            if color_match:
                state = TAG_STATE[color_match.group(1)]

            pos = m.end()

        if pos < len(text):
            self._apply_state(pos, len(text) - pos, state)

        self.setCurrentBlockState(state)

    def _apply_state(self, start, length, state):
        fmt = self._state_formats.get(state)
        if fmt is not None:
            self.setFormat(start, length, fmt)


class TXTDViewer(QWidget):
    """
    Displays a TXTD's master headers/entries and lets the user edit
    entry text in place. Every edit is written straight back into
    self.current_data as it's typed (no separate "save" step to
    remember), and `content_changed` is emitted so the owning window
    can track which TXTD chunks have pending edits ready to export.
    """

    # (chunk_index, file_index, id_val, dat_start, offset, current_data)
    content_changed = pyqtSignal(int, int, int, int, int, dict)
    # Whether an edit should reach byte-identical copies of this file.
    twin_edits_toggled = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.current_data = None
        self.chunk_index = None
        self.file_index = None
        self.id_val = None
        self.dat_start = None
        self.offset = None

        self._current_entry_item = None
        self._loading = False  # guards against textChanged firing during programmatic updates

        # master_index -> its QStandardItem, so a header can take the
        # colour of the entries under it (see _refresh_master_color).
        self._master_items = {}

        # (master_index, entry_index) -> QStandardItem, for quick lookup by
        # mark_exported() below. Reset in load_txtd_data().
        self._entry_items = {}
        # locations edited since the current TXTD was loaded, not yet
        # exported - rendered EDITED_ENTRY_COLOR (orange) in the tree.
        self._edited_locations = set()
        # locations that were edited and have since been successfully
        # exported (see mark_exported()) - rendered EXPORTED_ENTRY_COLOR
        # (green) until touched again, at which point they go back to
        # _edited_locations/orange.
        self._exported_locations = set()

        # (chunk_index, file_index) -> {"data", "edited_locations",
        # "exported_locations"} for every TXTD loaded at least once, so
        # switching away and back preserves edits/coloring instead of
        # re-reading fresh from disk. The *same* dict/set objects are
        # shared between here and the cache entry, so edits and
        # mark_exported() keep it correct with no extra bookkeeping.
        # Cleared via clear_cache() when a new ISO is opened.
        self._file_state_cache = {}

        # location -> original text, so edits reverted back to the
        # original clear the edited/exported marks again.
        self._original_entry_texts = {}

        # Create the main layout
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)

        # Create a splitter to divide tree view and text edit
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Create the tree view
        self.tree = QTreeView()
        self.tree.setProperty("game_text", True)   # never retranslated
        self.tree_model = QStandardItemModel()
        self.tree.setModel(self.tree_model)
        self.tree.setHeaderHidden(True)

        tree_panel = QWidget()
        tree_panel_layout = QVBoxLayout()
        tree_panel_layout.setContentsMargins(0, 0, 0, 0)
        tree_panel_layout.setSpacing(0)
        tree_panel_layout.addWidget(panel_title.make_panel_title(_tr("Master / Header")))
        tree_panel_layout.addWidget(self.tree)
        tree_panel.setLayout(tree_panel_layout)

        right_panel = QWidget()
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(panel_title.make_panel_title(_tr("Editing window")))

        # Create a QTextEdit for text input with larger font
        self.text_edit = MarginTextEdit(SCREEN_CHAR_LIMIT)
        self.text_edit.setPlaceholderText(_tr("Select an entry to view/edit its text"))
        self.text_edit.setReadOnly(True)

        # Configure larger font
        font = QFont("Courier New", 12)  # Font family and size (12pt)
        font.setWeight(QFont.Weight.Bold)
        self.text_edit.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.text_edit.setFont(font)
        # A modern theme's stylesheet would otherwise override the
        # font just set - see theme.SCRIPT_EDITOR.
        self.text_edit.setObjectName(theme.SCRIPT_EDITOR)

        # Optional: Increase the minimum width for better readability
        self.text_edit.setMinimumWidth(400)

        # Highlights {$COLOR} tags in the edit box only (see class docstring).
        # Keep a reference so it isn't garbage-collected.
        self._entry_text_highlighter = EntryTextHighlighter(self.text_edit.document())

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: gray;")

        # Every cursed area has a purified twin holding a byte-identical
        # copy of its text - a separate file, not a second pointer at the
        # same one - so translating one and not the other leaves half the
        # game in the source language. On by default because that is
        # almost always what is meant; off when the two are deliberately
        # being made to differ.
        self.twin_check = QCheckBox(_tr("Edit duplicate twin texts"))
        self.twin_check.setChecked(True)
        self.twin_check.setToolTip(
            _tr("Apply each edit to every other text file whose bytes are "
            "identical to this one - the purified copy of a cursed "
            "area's text, and the like. Only files that hash the same "
            "are touched, so a pair that has already been made to differ "
            "is left alone."))
        self.twin_check.toggled.connect(self.twin_edits_toggled)

        # Raw text on top, the same text as the game draws it below,
        # each taking half the height whatever the window does.
        edit_side = QWidget()
        edit_side_layout = QVBoxLayout(edit_side)
        edit_side_layout.setContentsMargins(0, 0, 0, 0)
        edit_side_layout.addWidget(self.text_edit)

        preview_side = QWidget()
        preview_side_layout = QVBoxLayout(preview_side)
        preview_side_layout.setContentsMargins(0, 0, 0, 0)
        preview_side_layout.addWidget(
            panel_title.make_panel_title(_tr("In-game preview")))
        # raw_cells: an unnamed {$XX} - one with no entry in
        # tombadict.py and no ICONS override - draws grid cell 0xXX
        # directly instead of vanishing, which is where the big grid's
        # own arrow/punctuation run and its mirrored single-cell icons
        # (0x60-0x63 and on) actually live.
        self.preview = FontPreview(big=True, marker=True, raw_cells=True)
        preview_side_layout.addWidget(self.preview)

        # For dialogue the rendering leads and the raw text sits under
        # it, so the eye lands on what the player will see.
        edit_split = QSplitter(Qt.Orientation.Vertical)
        edit_split.addWidget(preview_side)
        edit_split.addWidget(edit_side)
        edit_split.setStretchFactor(0, 1)
        edit_split.setStretchFactor(1, 1)
        edit_split.setChildrenCollapsible(False)
        edit_split.setSizes([10000, 10000])
        right_layout.addWidget(edit_split)
        # Playing the line's voice. Which of the overlay's tables a
        # master uses is not established, so it is a choice here rather
        # than a guess - if a line plays the wrong clip, step the table.
        voice_row = QHBoxLayout()
        self.open_voice_button = QPushButton(_tr("Open BIN/IMG"))
        self.open_voice_button.setToolTip(
            _tr("The disc's data track (Track 1) - the voice track only "
            "survives there, not in a CD folder or an ISO"))
        self.open_voice_button.clicked.connect(self._browse_voice)
        voice_row.addWidget(self.open_voice_button)
        self.known_voice_disc = QComboBox()
        self.known_voice_disc.addItem(_tr("Known discs (iso/)..."))
        for label, path in disc_library.find_discs():
            self.known_voice_disc.addItem(label, path)
        self.known_voice_disc.setEnabled(self.known_voice_disc.count() > 1)
        self.known_voice_disc.setToolTip(
            _tr("Data tracks already found under the project's iso/ folder"))
        # Left to itself a combo is as wide as its longest entry, and
        # these are full disc paths - 700-odd pixels of minimum width,
        # which set the whole window's. Elide instead: the full text is
        # still in the drop-down and in the tooltip.
        self.known_voice_disc.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.known_voice_disc.setMinimumContentsLength(14)
        self.known_voice_disc.setMaximumWidth(240)
        self.known_voice_disc.activated.connect(self._open_known_voice)
        voice_row.addWidget(self.known_voice_disc)
        self.play_voice_button = QPushButton()
        set_glyph(self.play_voice_button, "play", _tr("Play this line's voice"))
        self.play_voice_button.clicked.connect(self._play_voice)
        self.play_voice_button.setEnabled(False)
        self.stop_voice_button = QPushButton()
        set_glyph(self.stop_voice_button, "stop", _tr("Stop"))
        self.stop_voice_button.clicked.connect(self._stop_voice)
        self.stop_voice_button.setEnabled(False)
        self.voice_time = QLabel("0:00.00 / 0:00.00")
        self.voice_time.setToolTip(
            _tr("Clip time, followed by this voice's position on the full "
            "Dialogues channel timeline"))
        self._voice_timeline = None
        self._voice_timeline_rate = 0

        # The line's own sound, drawn, with the cursor running across
        # it - the same view the audio tabs use, and the same seek.
        self.voice_wave = WaveView(height=44)
        self.voice_wave.setToolTip(
            _tr("This line's voice. Click or drag to jump to a moment."))
        self.voice_wave.scrubbed.connect(self._voice_scrubbed)
        self.voice_seek = QSlider(Qt.Orientation.Horizontal)
        self.voice_seek.setRange(0, 0)
        self.voice_seek.setToolTip(_tr("Where the voice has got to"))
        self.voice_seek.sliderPressed.connect(self._voice_grab)
        self.voice_seek.sliderReleased.connect(self._voice_release)
        self.voice_seek.valueChanged.connect(self._voice_slid)
        self._voice_scrubbing = False

        # Played through a media player rather than straight into an
        # audio sink: a sink has no position, no length and no seek, so
        # there would be nothing for a timeline or a cursor to follow.
        self.voice_player = QMediaPlayer(self)
        self.voice_output = QAudioOutput(self)
        self.voice_player.setAudioOutput(self.voice_output)
        self.voice_output.setVolume(0.9)
        self.voice_player.positionChanged.connect(self._voice_moved)
        self.voice_player.durationChanged.connect(self._voice_sized)
        self.voice_player.playbackStateChanged.connect(self._voice_state)
        self._voice_buffer = None
        self.export_voice_button = QPushButton(_tr("Export..."))
        self.export_voice_button.setToolTip(
            _tr("Save this line's own voice clip(s) as a WAV"))
        self.export_voice_button.clicked.connect(self._export_voice_line)
        self.export_voice_button.setEnabled(False)
        self.import_voice_button = QPushButton(_tr("Import..."))
        self.import_voice_button.setToolTip(
            _tr("Replace this line's own sectors with a WAV - staged in "
            "memory until the Dialogues tab's Export patched BIN writes "
            "it out"))
        self.import_voice_button.clicked.connect(self._import_voice_line)
        self.import_voice_button.setEnabled(False)
        self.autoplay_voice = QCheckBox(_tr("Autoplay"))
        self.autoplay_voice.setChecked(True)
        self.autoplay_voice.setToolTip(
            _tr("Play the line's voice as soon as it is selected"))
        self.voice_note = QLabel("")
        self.voice_note.setWordWrap(True)
        voice_row.addWidget(self.export_voice_button)
        voice_row.addWidget(self.import_voice_button)
        voice_row.addWidget(self.autoplay_voice)
        # Play leads the row: it is what this block is for, and it was
        # sitting fourth behind three file pickers. Inserted rather
        # than appended because the buttons are built after the row is
        # started.
        voice_row.insertWidget(0, self.stop_voice_button)
        voice_row.insertWidget(0, self.play_voice_button)
        voice_row.addStretch(1)
        # Zippo stands to the left of the whole voice block - the
        # buttons, and under them whichever master and channel the
        # line turned out to speak through.
        voice_side = QVBoxLayout()
        voice_side.setContentsMargins(0, 0, 0, 0)
        voice_side.setSpacing(2)
        voice_side.addLayout(voice_row)
        # On its own line rather than crammed beside the buttons - a
        # real status ("master 2, channel 9...") or the one-time resolve
        # notice both run long enough to make that row wrap messily.
        voice_side.addWidget(self.voice_wave)
        voice_side.addWidget(self.voice_seek)
        voice_side.addWidget(self.voice_time)
        voice_side.addWidget(self.voice_note)
        voice_block = QHBoxLayout()
        voice_block.setContentsMargins(0, 0, 0, 0)
        voice_block.setSpacing(8)
        voice_block.addLayout(voice_side, 1)
        right_layout.addLayout(voice_block)
        self._edits = VoiceEditStore()
        self._resolve_thread = None
        # The budget line stays under both halves, where it reads as
        # belonging to the entry rather than to the edit box.
        right_layout.addWidget(self.status_label)
        right_layout.addWidget(self.twin_check)
        right_panel.setLayout(right_layout)

        # Add widgets to the splitter
        splitter.addWidget(tree_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([300, 700])

        # Add the splitter to the main layout
        layout.addWidget(splitter)
        self.setLayout(layout)

        # Connect selection change signal
        self.tree.selectionModel().selectionChanged.connect(self.on_tree_selection_changed)
        self.text_edit.textChanged.connect(self._on_text_changed)

    @staticmethod
    def _entry_preview_text(text):
        """Collapse an entry's raw text into a single readable line for the
        tree - whitespace/newlines collapsed to single spaces, but no
        length limit, so the preview always shows the entry's full text
        (tags included; {$COLOR} tags aren't specially rendered here, only
        in the edit box - see EntryTextHighlighter)."""
        if not text:
            return ""
        return " ".join(text.split())

    def _entry_label_parts(self, entry, master_index=None):
        """Returns (address_str, preview, is_sentinel), the shared pieces
        used to build the tree label."""
        is_sentinel = (entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF)
        # extra is this line's own voice-clip index - 0xFFFF (or absent)
        # means the line has no dialogue sound at all. That alone isn't
        # "play ready" though: the marker is meant to mean a Play click
        # would actually work right now, so it also needs a disc open
        # and this master matched to it (dispatch or the fallback) -
        # not shown at all with no disc open, which is what made it
        # read as a claim the app couldn't back up.
        voice = getattr(self, "_voice", None)
        has_voice = (not is_sentinel
                    and voice_link.has_voice(entry)
                    and bool(voice) and voice.resolves(master_index))
        addr_str = f"{entry['adr']:04X}{'♫' if has_voice else ''}"
        if is_sentinel:
            return addr_str, None, True

        text = entry.get("text") or ""
        return addr_str, self._entry_preview_text(text), False

    def _entry_label(self, entry, master_index=None):
        """Plain-text tree label, e.g.
        'Entry 0000 (Hey! You scared me. What are you doing here?)'.
        END-marker sentinels (no text) get a simpler label."""
        addr_str, preview, is_sentinel = self._entry_label_parts(
            entry, master_index)
        if is_sentinel:
            return _tr('{0} (END marker)').format(addr_str)
        if preview:
            return f"{addr_str} ({preview})"
        return addr_str

    def _entry_item_color(self, location):
        """The whole-row color for an entry's tree item: orange while it
        has an unexported edit, green if it was edited and has since been
        exported, or None (normal) if it's never been touched."""
        if location in self._edited_locations:
            return EDITED_ENTRY_COLOR
        if location in self._exported_locations:
            return EXPORTED_ENTRY_COLOR
        return None

    def _set_entry_item_label(self, item, entry, location):
        item.setText(self._entry_label(entry, location[0]))
        color = self._entry_item_color(location)
        if color:
            item.setForeground(QBrush(QColor(color)))
        else:
            item.setData(None, Qt.ItemDataRole.ForegroundRole)
        self._refresh_master_color(location[0])

    def _refresh_master_color(self, master_index):
        """Colour a master header from the entries under it: orange if any
        still has an unexported edit, green if some were edited and all of
        those have been exported, normal if none was ever touched.

        An edit is easy to lose track of with the group collapsed, so the
        header carries the state of its children."""
        item = self._master_items.get(master_index)
        if item is None:
            return
        edited = any(loc[0] == master_index for loc in self._edited_locations)
        exported = any(loc[0] == master_index for loc in self._exported_locations)
        color = (EDITED_ENTRY_COLOR if edited
                 else EXPORTED_ENTRY_COLOR if exported else None)
        if color:
            item.setForeground(QBrush(QColor(color)))
        else:
            item.setData(None, Qt.ItemDataRole.ForegroundRole)

    def stage_external_data(self, DAT, datstart, offset, data, locations, id_val=13):
        """Keep event-editor text edits in the same cache as IDX text edits."""
        original = None
        for location in locations:
            location = tuple(location)
            cached = self._file_state_cache.get(location)
            if cached is not None:
                baseline = dict(cached.get('original_entry_texts', {}))
            else:
                if original is None:
                    original = txtd.preview(DAT, datstart + offset, verbose=False)
                baseline = {(m,e): entry['text']
                            for m,master in enumerate(original.get('entries',()))
                            for e,entry in enumerate(master.get('entries',()))}
            changed = {(m,e) for m,master in enumerate(data.get('entries',()))
                       for e,entry in enumerate(master.get('entries',()))
                       if entry['text'] != baseline.get((m,e))}
            self._file_state_cache[location] = {'data':data,
                'original_entry_texts':baseline, 'edited_locations':changed,
                'exported_locations':set((cached or {}).get('exported_locations',()))-changed}
        if (getattr(self,'dat_start',None) == datstart and getattr(self,'offset',None)==offset
                and (self.chunk_index,self.file_index) in self._file_state_cache):
            self.load_txtd_data(DAT,datstart,offset,self.chunk_index,self.file_index,id_val)

    def load_txtd_data(self, DAT, datstart, offset, chunk_index=None, file_index=None, id_val=None):
        """
        chunk_index/file_index/id_val identify which SDAT slot this
        TXTD came from (AREA index, file index within that area, and
        its type id). They're needed to export edits back into the
        DAT/IDX later - pass them whenever the caller has them (see
        main_window.py's on_tree_selection_changed).
        """
        self._loading = True
        try:
            cache_key = (chunk_index, file_index) if chunk_index is not None and file_index is not None else None
            cached = self._file_state_cache.get(cache_key) if cache_key is not None else None

            if cached is not None:
                # Seen this file before - reuse its edited text and
                # orange/green state instead of re-reading the original
                # bytes off disk (which would silently discard both).
                print(f"Reusing cached TXTD data for chunk={chunk_index}, file={file_index}")
                self.current_data = cached["data"]
                self._edited_locations = cached["edited_locations"]
                self._exported_locations = cached["exported_locations"]
                self._original_entry_texts = cached.get("original_entry_texts", {})
            else:
                print(f"Loading TXTD data from DAT file: {DAT}, start: {datstart}, offset: {offset}")
                self.current_data = txtd.preview(DAT, datstart + offset)
                print("TXTD data loaded successfully.")
                self._edited_locations = set()
                self._exported_locations = set()
                self._original_entry_texts = {}
                for m_idx, group in enumerate(self.current_data.get("entries", [])):
                    for e_idx, e in enumerate(group.get("entries", [])):
                        self._original_entry_texts[(m_idx, e_idx)] = e["text"]
                if cache_key is not None:
                    self._file_state_cache[cache_key] = {
                        "data": self.current_data,
                        "edited_locations": self._edited_locations,
                        "exported_locations": self._exported_locations,
                        "original_entry_texts": self._original_entry_texts,
                    }

            self.chunk_index = chunk_index
            self.file_index = file_index
            self.id_val = id_val
            self.dat_start = datstart
            self.offset = offset
            self._current_entry_item = None
            self._entry_items = {}
            self._master_items = {}

            self.tree_model.clear()
            self.text_edit.clear()
            self.text_edit.setReadOnly(True)
            self.status_label.setText("")

            if not self.current_data:
                print("No data to display")
                return

            master_headers = self.current_data.get("master_headers", [])
            entry_groups = self.current_data.get("entries", [])

            for m_idx, master_header in enumerate(master_headers):
                master_item = QStandardItem(QIcon(icon_TXTD_master), _tr('Master Header {0:04X}').format(master_header['adr']))
                master_item.setFlags(master_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._master_items[m_idx] = master_item
                self.tree_model.appendRow(master_item)

                entry_group = entry_groups[m_idx] if m_idx < len(entry_groups) else None
                if entry_group is not None:
                    master_item.setText(
                        _tr('Master Header {0:04X} ({1} entries)').format(master_header['adr'], entry_group['entry_amount']))

                    for e_idx, entry in enumerate(entry_group.get("entries", [])):
                        location = (m_idx, e_idx)
                        entry_item = QStandardItem(QIcon(icon_TXTD_entry), "")
                        self._entry_items[location] = entry_item
                        self._set_entry_item_label(entry_item, entry, location)
                        entry_item.setFlags(entry_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                        entry_item.setData(location, ENTRY_LOCATION_ROLE)
                        master_item.appendRow(entry_item)
                self._refresh_master_color(m_idx)

            self.tree.expandAll()
            print("Tree view populated successfully")

        except Exception as e:
            print(f"Error loading TXTD data: {e}")
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to load TXTD data: {0}').format(e))
        finally:
            self._loading = False

    def select_entry(self, master_index, entry_index):
        """Select and show one entry - how the event editor's Go to TXTD
        lands on the line an action speaks. Returns whether it exists."""
        item = getattr(self, "_entry_items", {}).get((master_index, entry_index))
        if item is None:
            item = getattr(self, "_master_items", {}).get(master_index)
        if item is None:
            return False
        index = self.tree_model.indexFromItem(item)
        self.tree.setCurrentIndex(index)
        self.tree.scrollTo(index)
        return True

    def on_tree_selection_changed(self):
        self._loading = True
        try:
            self._stop_voice()
            self._voice_timeline = None
            self._voice_timeline_rate = 0
            self.voice_wave.clear()
            self.voice_seek.setRange(0, 0)
            self._show_voice_time(0, 0)
            selected_indexes = self.tree.selectionModel().selectedIndexes()
            if not selected_indexes:
                self._current_entry_item = None
                return

            selected_item = self.tree_model.itemFromIndex(selected_indexes[0])
            location = selected_item.data(ENTRY_LOCATION_ROLE)

            if location is None:
                # A master-header row: show a summary, not editable.
                self._current_entry_item = None
                self.text_edit.setReadOnly(True)
                self.text_edit.setText(_tr('Master Header with {0} entries').format(selected_item.rowCount()))
                self.status_label.setText("")
                return

            m_idx, e_idx = location
            master = self.current_data["entries"][m_idx]
            entry = master["entries"][e_idx]
            is_sentinel = (entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF)
            self._print_selection(m_idx, e_idx, master, entry, is_sentinel)

            self._current_entry_item = selected_item
            # "END!" is this tool's own placeholder for a sentinel entry
            # (adr == extra == 0xFFFF, see txtd.py's prepareText) - never
            # text the disc actually carries, so it has no business in
            # either the edit box or the in-game preview.
            shown_text = "" if is_sentinel else entry["text"]
            self.text_edit.setPlainText(shown_text)
            self.preview.set_text(shown_text)
            self.text_edit.setReadOnly(is_sentinel)
            if is_sentinel:
                self.status_label.setStyleSheet("color: gray;")
                self.status_label.setText(_tr("This is an END marker (no text) - not editable."))
            else:
                self._update_screen_width_status(entry["text"])
            self._refresh_voice_button()
            if self.autoplay_voice.isChecked():
                self._play_voice()
        except Exception as e:
            print(f"Error in on_tree_selection_changed: {e}")
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to handle selection change: {0}').format(e))
        finally:
            self._loading = False

    @staticmethod
    def _print_selection(m_idx, e_idx, master, entry, is_sentinel):
        """Name the selected line by where it lives, not by what it says.

        The text is in the editor already; what is not anywhere is the
        address to point a hex editor at. So: which master and which
        entry inside it, the pointer word that reaches the line, the
        pointer's own value, and where the bytes actually start."""
        bits = [_tr('TXTD master {0} entry {1}').format(m_idx, e_idx),
                _tr('master ptr 0x{0:04X}').format(master['master_adr'])]
        if entry.get("pointer_at") is not None:
            bits.append(_tr('header @ 0x{0:X}').format(entry['pointer_at']))
        bits.append(_tr('adr 0x{0:04X}').format(entry.get('adr', 0)))
        bits.append(_tr('extra 0x{0:04X}').format(entry.get('extra', 0)))
        if is_sentinel:
            bits.append("END marker")
        elif entry.get("real") is not None:
            bits.append(_tr('text @ 0x{0:X}').format(entry['real']))
            bits.append(_tr('{0} chars').format(len(entry.get('text') or '')))
        print("selected: " + "  ".join(bits))

    # --- voice ---------------------------------------------------------

    def _browse_voice(self):
        """Open the data track from here, so the Play button can be set
        up without going to the Voice tab first."""
        from PyQt6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Open the disc's data track (Track 1)"), "",
            _tr("Disc track (*.bin *.img);;All files (*)"))
        if path:
            self.set_voice_source(path, self._voice_overlay)

    def set_voice_source(self, image_path, overlay_path,
                         replace_overlay=False):
        """Point the Play button at the disc's data track and this
        area's overlay. Either may be None, which just disables it.

        Both halves are remembered, so whichever arrives second - a disc
        opened in the Voice tab, or a different area selected - keeps the
        other rather than clearing it."""
        from formats.text import voice_link
        from formats.text.voice_link import VoiceLink

        if getattr(self, "_voice", None) is None:
            self._voice = VoiceLink()
            self._voice.set_edit_store(self._edits)
        if image_path:
            self._voice_image = image_path
        if overlay_path or replace_overlay:
            # replace_overlay means a different area was selected, so an
            # absent overlay has to clear the old one - keeping it would
            # speak the previous area's lines over this one's text.
            self._voice_overlay = overlay_path
        image_path = getattr(self, "_voice_image", None)
        overlay_path = getattr(self, "_voice_overlay", None)
        problem = (self._voice.set_image(image_path) if image_path
                   else _tr("No disc yet - open the data track (Track 1)."))
        count = self._voice.set_overlay(overlay_path) if overlay_path else 0
        # Masters this area's TXTD data names, so a master the overlay's
        # own code didn't give up can still be matched to a clip table by
        # size alone - see VoiceLink.set_masters. A build whose code
        # layout drifted from the one read_dispatch's pattern was proven
        # against can leave every master unplaced that way even though
        # the tables themselves are still there to find.
        total = count
        if overlay_path:
            masters = (self.current_data or {}).get("entries")
            total = self._voice.set_masters(masters)
            voice_link.remember_transcript(
                self._voice, masters, self.chunk_index,
                self.dat_start + self.offset if self.dat_start is not None
                and self.offset is not None else None,
                getattr(self, "_voice_file_label", "TXTD"))
        if problem:
            self._set_voice_note(problem, warn=True)
        elif not total:
            self._set_voice_note(_tr("No clip tables in this area's overlay."),
                                 warn=True)
        else:
            fallback = total - count
            self._set_voice_note(
                _tr("Voice ready - {0} master(s) from the overlay's own code").format(count) + (_tr(', {0} more matched by clip count (no code match).').format(fallback) if fallback else "."))
        self._refresh_voice_button()
        self._refresh_voice_markers()

    def _refresh_voice_markers(self):
        """Re-check every entry's play-ready marker against the voice
        link's current state - needed because the tree is built before
        set_voice_source ever runs (see load_txtd_data), so its first
        pass has no disc to check against yet, and a later disc/area
        change has to update markers that were already drawn."""
        if not self.current_data:
            return
        entry_groups = self.current_data.get("entries", [])
        for (m_idx, e_idx), item in self._entry_items.items():
            group = entry_groups[m_idx] if m_idx < len(entry_groups) else None
            entries = group.get("entries", []) if group else []
            if e_idx < len(entries):
                item.setText(self._entry_label(entries[e_idx], m_idx))

    def _set_voice_note(self, text, warn=False):
        """The voice status line - orange for a warning or a "thinking"
        notice (no disc, no clip tables, the one-time channel resolve),
        the normal text color for an ordinary status like which master/
        channel/clip just played."""
        self.voice_note.setStyleSheet("color: #E08A2E;" if warn else "")
        self.voice_note.setText(text)

    def _refresh_voice_button(self):
        voice = getattr(self, "_voice", None)
        entry = self._selected_entry()
        extra = entry.get("extra") if entry else None
        ready = bool(voice and voice.ready() and voice.channels_known()
                    and entry and voice_link.has_voice(entry))
        self.play_voice_button.setEnabled(ready)
        self.export_voice_button.setEnabled(ready)
        frame = xa.framing(getattr(self, "_voice_image", None) or "") \
            if ready else None
        self.import_voice_button.setEnabled(ready and frame == xa.RAW)

    def set_edit_store(self, store):
        """Share one VoiceEditStore with the Dialogues tab, so a
        per-line import here ends up in the same Export patched BIN as
        a per-channel one there - and so a line just imported plays its
        replacement back immediately, including after navigating away
        and back, rather than the stale audio still on disk."""
        self._edits = store
        if getattr(self, "_voice", None) is not None:
            self._voice.set_edit_store(store)

    def _open_known_voice(self, index):
        path = self.known_voice_disc.itemData(index)
        if path:
            self.set_voice_source(path, self._voice_overlay)

    def _export_voice_line(self):
        entry = self._selected_entry()
        voice = getattr(self, "_voice", None)
        if entry is None or voice is None:
            return
        master_index = self._current_entry_item.data(ENTRY_LOCATION_ROLE)[0]
        self._resolve_then(
            master_index,
            lambda: self._export_voice_line_now(entry, master_index))

    def _export_voice_line_now(self, entry, master_index):
        voice = getattr(self, "_voice", None)
        if voice is None:
            return
        try:
            samples, rate, note = voice.clip_for(entry, master_index)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Export"), _tr("Could not read that line's voice: {0}").format(exc))
            return
        if not samples:
            QMessageBox.information(self, _tr("Export"), note)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save this line's voice"), "", "WAV audio (*.wav)")
        if not path:
            return
        try:
            audio_export.save(path, xa.wav_bytes(samples, rate))
        except Exception as exc:
            QMessageBox.critical(self, _tr("Export"), _tr('Could not save: {0}').format(exc))
            return
        self._set_voice_note(_tr('Wrote {0}. {1}').format(path.split(chr(92))[-1], note))

    def _import_voice_line(self):
        entry = self._selected_entry()
        voice = getattr(self, "_voice", None)
        if entry is None or voice is None:
            return
        frame = xa.framing(self._voice_image) or xa.RAW
        if frame != xa.RAW:
            QMessageBox.warning(
                self, _tr("Import"), _tr("Importing needs a raw disc track "
                "(BIN/IMG) opened, not an extracted VOICE.XA - the "
                "original sectors have to be there to patch."))
            return
        master_index = self._current_entry_item.data(ENTRY_LOCATION_ROLE)[0]
        self._resolve_then(
            master_index,
            lambda: self._import_voice_line_now(entry, master_index))

    def _import_voice_line_now(self, entry, master_index):
        voice = getattr(self, "_voice", None)
        if voice is None:
            return
        try:
            abs_indices, note = voice.sectors_for(entry, master_index)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"),
                                 _tr('Could not locate that line: {0}').format(exc))
            return
        if not abs_indices:
            QMessageBox.information(self, _tr("Import"),
                                    note or _tr("This line has no voice."))
            return
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Replace this line's voice with..."), "",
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
        needed = len(abs_indices) * xa.SAMPLES_PER_SECTOR
        if not confirm_length(self, len(samples), needed):
            return
        try:
            count = self._edits.stage_clip(
                self._voice_image, abs_indices, samples)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"),
                                 _tr('Could not stage that: {0}').format(exc))
            return
        self._set_voice_note(
            _tr("Staged this line ({0} sector(s)) - {1} sector(s) staged in all. Use the Dialogues tab's Export patched BIN... to write them.").format(count, self._edits.count()))

    def _selected_entry(self):
        item = getattr(self, "_current_entry_item", None)
        if item is None or not self.current_data:
            return None
        location = item.data(ENTRY_LOCATION_ROLE)
        if location is None:
            return None
        m_idx, e_idx = location
        try:
            return self.current_data["entries"][m_idx]["entries"][e_idx]
        except (KeyError, IndexError):
            return None

    def _resolve_then(self, master_index, callback):
        """Run a master's one-time fallback channel resolution (see
        VoiceLink.fallback_pending) off the GUI thread before calling
        `callback` - used by Play/Export/Import line so a build with no
        code match for its dispatch doesn't freeze the window solid for
        the better part of a minute. Calls `callback` right away if
        nothing needs resolving, or if one is already running (a second
        line picked mid-resolve is just dropped rather than queued)."""
        voice = getattr(self, "_voice", None)
        if voice is None or not voice.fallback_pending(master_index):
            callback()
            return
        if getattr(self, "_resolve_thread", None) is not None:
            self._set_voice_note(
                _tr("Still working out this area's voice channels - try "
                "again in a moment."), warn=True)
            return
        voice.mark_fallback_resolving()
        self._set_voice_note(
            _tr("Working out this area's voice channels from the audio "
            "itself (no code match for this build) - one-time, can "
            "take about a minute..."), warn=True)
        self.play_voice_button.setEnabled(False)
        self.export_voice_button.setEnabled(False)
        self.import_voice_button.setEnabled(False)
        self._resolve_thread = _ResolveFallbackChannels(voice)
        self._resolve_thread.done.connect(
            lambda: self._resolve_done(callback))
        self._resolve_thread.start()

    def _resolve_done(self, callback):
        self._resolve_thread = None
        self._refresh_voice_button()
        callback()

    def _stop_resolve(self):
        # Same trade-off as voice_panel.py's own _stop_decode: this can't
        # be interrupted mid-decode, so closing doesn't wait for the
        # whole thing out - it gives it a few seconds and then just lets
        # go, same as an unparented QThread is meant to be left.
        thread = getattr(self, "_resolve_thread", None)
        if thread is not None and thread.isRunning():
            thread.wait(5000)
        self._resolve_thread = None

    def _play_voice(self):
        entry = self._selected_entry()
        voice = getattr(self, "_voice", None)
        if entry is None or voice is None:
            return
        # Whatever was playing has to be stopped first: starting a second
        # sink leaves the first one running and reading its own buffer.
        self._stop_voice()
        master_index = self._current_entry_item.data(ENTRY_LOCATION_ROLE)[0]
        self._resolve_then(
            master_index, lambda: self._play_voice_now(entry, master_index))

    def _play_voice_now(self, entry, master_index):
        voice = getattr(self, "_voice", None)
        if voice is None:
            return
        try:
            samples, rate, note = voice.clip_for(entry, master_index)
        except Exception as exc:
            self._set_voice_note(_tr('Could not play that line: {0}').format(exc),
                                 warn=True)
            return
        self._set_voice_note(note, warn=not samples)
        if not samples:
            self._voice_timeline = None
            self._show_voice_time(0)
            self.voice_wave.clear()
            return
        self._voice_timeline = voice.clip_timeline(entry, master_index, rate)
        self._voice_timeline_rate = rate
        self._show_voice_time(0, len(samples) * 1000 // rate)
        wav = xa.wav_bytes(samples, rate, 1)
        self.voice_wave.set_envelope(peaks(wav), f"{len(samples) / rate:.1f}s")
        self._start_voice(wav)

    def _start_voice(self, wav):
        player = self.voice_player
        player.stop()
        # Detached before the old buffer goes: replacing one the player
        # still holds is a use-after-free, and stepping quickly through
        # lines is exactly what invites it.
        player.setSourceDevice(None)
        if self._voice_buffer is not None:
            self._voice_buffer.close()
            self._voice_buffer.deleteLater()
        self._voice_buffer = QBuffer(player)
        self._voice_buffer.setData(QByteArray(wav))
        self._voice_buffer.open(QBuffer.OpenModeFlag.ReadOnly)
        player.setSourceDevice(self._voice_buffer)
        player.play()

    def _stop_voice(self):
        player = getattr(self, "voice_player", None)
        if player is not None:
            player.stop()
        # The old audio-sink path, for anything still holding one.
        playing = getattr(self, "_voice_sink", None)
        if playing:
            sink, buffer = playing
            sink.stop()
            buffer.close()
        self._voice_sink = None

    def _voice_moved(self, ms):
        length = self.voice_player.duration()
        if not self._voice_scrubbing:
            self.voice_seek.setValue(ms)
            self.voice_wave.set_position(ms / length if length > 0 else 0.0)
        self.voice_wave.set_clock(
            f"{ms / 1000:.1f}s / {length / 1000:.1f}s" if length > 0 else "")
        self._show_voice_time(ms, length)

    def _voice_sized(self, ms):
        self.voice_seek.setRange(0, ms)
        self._show_voice_time(self.voice_player.position(), ms)

    def _show_voice_time(self, ms, length=None):
        if length is None:
            length = self.voice_player.duration()
        shown = f"{precise_clock(ms)} / {precise_clock(length)}"
        timeline = self._voice_timeline
        if timeline:
            channel, spans, total = timeline
            current = spans[0]
            for span in spans:
                if ms >= span[0]:
                    current = span
                else:
                    break
            local_start, local_end, channel_start = current
            clip_elapsed = max(0, min(ms - local_start,
                                      local_end - local_start))
            channel_ms = (channel_start + clip_elapsed
                          * self._voice_timeline_rate // 18900)
            shown += (_tr('  ·  Dialogues ch {0} {1} / {2}').format(channel, precise_clock(channel_ms), precise_clock(total)))
        self.voice_time.setText(shown)

    def _voice_state(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.stop_voice_button.setEnabled(playing)

    def _voice_grab(self):
        self._voice_scrubbing = True

    def _voice_release(self):
        self._voice_scrubbing = False
        self.voice_player.setPosition(self.voice_seek.value())

    def _voice_slid(self, ms):
        length = self.voice_seek.maximum()
        self.voice_wave.set_position(ms / length if length > 0 else 0.0)
        self._show_voice_time(ms, length)

    def _voice_scrubbed(self, fraction):
        length = self.voice_player.duration()
        if length > 0:
            position = int(fraction * length)
            self.voice_seek.setValue(position)
            self.voice_player.setPosition(position)

    def closeEvent(self, event):
        self._stop_voice()
        self._stop_resolve()
        super().closeEvent(event)

    def _on_text_changed(self):
        """Writes every keystroke straight back into current_data, and
        tells the owning window this TXTD now has a pending edit."""
        if self._loading or self._current_entry_item is None:
            return
        location = self._current_entry_item.data(ENTRY_LOCATION_ROLE)
        if location is None:
            return

        m_idx, e_idx = location
        entry = self.current_data["entries"][m_idx]["entries"][e_idx]
        entry["text"] = self.text_edit.toPlainText()
        if getattr(self, "_voice", None) is not None:
            from formats.text import voice_link
            voice_link.remember_transcript(
                self._voice, self.current_data.get("entries"),
                self.chunk_index,
                self.dat_start + self.offset if self.dat_start is not None
                and self.offset is not None else None,
                getattr(self, "_voice_file_label", "TXTD"))

        if entry["text"] == self._original_entry_texts.get(location):
            # back to the original text - no longer dirty
            self._edited_locations.discard(location)
            self._exported_locations.discard(location)
        else:
            self._edited_locations.add(location)
            self._exported_locations.discard(location)

        # Keep the tree label in sync live as the user types.
        self._set_entry_item_label(self._current_entry_item, entry, location)

        if None not in (self.chunk_index, self.file_index, self.id_val, self.dat_start, self.offset):
            self.content_changed.emit(
                self.chunk_index, self.file_index, self.id_val,
                self.dat_start, self.offset, self.current_data
            )
        self._update_screen_width_status(entry["text"], edited=True)
        self.preview.set_text(entry["text"])

    def _update_screen_width_status(self, text, edited=False):
        """Warns when any ONE displayed line of text (tags stripped -
        see _visible_length) runs past SCREEN_CHAR_LIMIT - checked per
        line, not the entry's whole combined length, since a multi-line
        entry's total easily exceeds the limit even when every actual
        on-screen line fits fine. TXT1/TXTD only - TXT2 uses a
        different font/width and has its own warnings in TXT2Viewer."""
        visible_len = max((_visible_length(line) for line in text.split("\n")), default=0)
        if visible_len > SCREEN_CHAR_LIMIT:
            self.status_label.setStyleSheet(f"color: {SCREEN_OVERFLOW_COLOR}; font-weight: bold;")
            prefix = _tr("Edited. ") if edited else ""
            self.status_label.setText(
                _tr('{0}longest line is {1} characters (tags excluded) - likely to run off the screen (fits about {2}, past the grey line above).').format(prefix, visible_len, SCREEN_CHAR_LIMIT)
            )
        elif edited:
            self.status_label.setStyleSheet("color: gray;")
            self.status_label.setText(_tr("Edited - will be included in the next Export Files."))
        else:
            self.status_label.setStyleSheet("color: gray;")
            self.status_label.setText("")

    def mark_exported(self, chunk_index, file_index):
        """Called by the owning window right after a successful export
        (Export Files / Export ISO), once per TXTD file that was actually
        included in it. Every entry that was dirty (orange) for that file
        flips to EXPORTED_ENTRY_COLOR (green) - "edited and saved" - until
        it's edited again, at which point it goes back to orange.

        This updates the file's state whether or not it's the one
        currently displayed: if it *is* currently displayed, the visible
        tree rows are recolored immediately; otherwise the update lands in
        _file_state_cache so the colors are already correct the next time
        that file is loaded (see load_txtd_data())."""
        is_current = (self.chunk_index, self.file_index) == (chunk_index, file_index)

        if is_current:
            edited_locations = self._edited_locations
            exported_locations = self._exported_locations
        else:
            cached = self._file_state_cache.get((chunk_index, file_index))
            if cached is None:
                return
            edited_locations = cached["edited_locations"]
            exported_locations = cached["exported_locations"]

        if not edited_locations:
            return

        newly_exported = set(edited_locations)
        edited_locations.clear()
        exported_locations |= newly_exported

        if not is_current:
            return  # that file's tree rows don't exist right now; the
                     # cache update above is picked up on next load.

        for location in newly_exported:
            item = self._entry_items.get(location)
            if item is None:
                continue
            m_idx, e_idx = location
            entry = self.current_data["entries"][m_idx]["entries"][e_idx]
            self._set_entry_item_label(item, entry, location)

    def selected_location(self):
        """(master, entry) of the row that is selected, or None."""
        item = self._current_entry_item
        return None if item is None else item.data(ENTRY_LOCATION_ROLE)

    def file_address(self):
        """The DAT address of the file on screen, or None."""
        if self.dat_start is None or self.offset is None:
            return None
        return self.dat_start + self.offset

    def file_state(self, chunk_index, file_index, dat_file, dat_start, offset):
        """One file's parsed data and edit state, reading it if it has
        not been opened yet.

        The same cache load_txtd_data() fills, so a file an import
        touches without anyone having looked at it is already edited -
        and coloured - the first time it is opened."""
        key = (chunk_index, file_index)
        cached = self._file_state_cache.get(key)
        if cached is None:
            data = txtd.preview(dat_file, dat_start + offset)
            cached = {
                "data": data,
                "edited_locations": set(),
                "exported_locations": set(),
                "original_entry_texts": {
                    (m, e): entry["text"]
                    for m, group in enumerate(data.get("entries", []))
                    for e, entry in enumerate(group.get("entries", []))},
            }
            self._file_state_cache[key] = cached
        return cached

    def apply_import(self, chunk_index, file_index, dat_file, dat_start,
                     offset, address, texts):
        """Put imported text into one file, open or not.

        Returns (data, the locations whose text actually differed,
        whether the file now has any edits at all, ids that named
        nothing in it). `data` is the same dict the viewer edits in
        place, so handing it to the owning window registers a pending
        edit exactly the way typing does."""
        from formats.text import translation_io

        state = self.file_state(chunk_index, file_index, dat_file,
                                dat_start, offset)
        changed, missed = translation_io.apply_txtd(state["data"], address,
                                                    texts)
        originals = state["original_entry_texts"]
        for location in changed:
            m_idx, e_idx = location
            entry = state["data"]["entries"][m_idx]["entries"][e_idx]
            state["exported_locations"].discard(location)
            if entry["text"] == originals.get(location):
                state["edited_locations"].discard(location)
            else:
                state["edited_locations"].add(location)
        if changed and (self.chunk_index, self.file_index) == (chunk_index,
                                                               file_index):
            self._relabel_imported(changed)
        return (state["data"], changed, bool(state["edited_locations"]),
                missed)

    def _relabel_imported(self, changed):
        """Bring the rows an import touched up to date, and re-show the
        selected entry if it was one of them - it is still on screen
        holding the text it had before."""
        for location in changed:
            item = self._entry_items.get(location)
            if item is None:
                continue
            m_idx, e_idx = location
            entry = self.current_data["entries"][m_idx]["entries"][e_idx]
            self._set_entry_item_label(item, entry, location)
        for m_idx in {m for m, _e in changed}:
            self._refresh_master_color(m_idx)
        item = self._current_entry_item
        location = None if item is None else item.data(ENTRY_LOCATION_ROLE)
        if location is None or location not in changed:
            return
        self._loading = True
        try:
            m_idx, e_idx = location
            text = self.current_data["entries"][m_idx]["entries"][e_idx]["text"]
            self.text_edit.setPlainText(text)
            self.preview.set_text(text)
            self._update_screen_width_status(text, edited=True)
        finally:
            self._loading = False

    def pending_state(self):
        """"edited"/"exported"/None for the currently loaded file, based
        on _edited_locations/_exported_locations."""
        if self._edited_locations:
            return "edited"
        if self._exported_locations:
            return "exported"
        return None

    def clear_cache(self):
        """Forgets every cached per-file text/color state and resets the
        viewer to empty. Call this whenever a new ISO is opened - without
        it, (chunk_index, file_index) numbers from the old disc could
        collide with a completely different file on the new one."""
        self._file_state_cache = {}
        self.current_data = None
        self.chunk_index = None
        self.file_index = None
        self.id_val = None
        self.dat_start = None
        self.offset = None
        self._current_entry_item = None
        self._entry_items = {}
        self._master_items = {}
        self._edited_locations = set()
        self._exported_locations = set()
        self._original_entry_texts = {}
        self._stop_voice()
        self._voice_timeline = None
        self._voice_timeline_rate = 0
        self._show_voice_time(0, 0)
        self._voice_image = None
        self._voice_overlay = None
        if getattr(self, "_voice", None) is not None:
            self._voice.image = None
            self._voice.overlay = None

        self.tree_model.clear()
        self.text_edit.clear()
        self.text_edit.setReadOnly(True)
        self.status_label.setText("")
