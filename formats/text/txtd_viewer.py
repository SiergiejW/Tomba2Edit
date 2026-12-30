import re

from PyQt6.QtCore import QBuffer, QByteArray, Qt, QThread, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtGui import (
    QStandardItem,
    QStandardItemModel,
    QFont,
    QIcon,
    QBrush,
    QColor,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PyQt6.QtWidgets import (
    QTreeView,
    QWidget,
    QVBoxLayout,
    QSplitter,
    QMessageBox,
    QLabel,
    QTextEdit,
    QHBoxLayout,
    QPushButton,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QSlider,
)
import formats.text.txtd as txtd
from formats.text import txtd_edit
from formats.audio.voices import voice_link
from formats.audio import audio_export
from disc import disc_library
from formats.audio import xa
from formats.audio.audio_transport import precise_clock
from formats.audio.voices.voice_edit import VoiceEditStore
from gui.widgets.margin_text_edit import MarginTextEdit
from formats.audio.transport_icons import set_glyph
from formats.text.font.font_preview import FontPreview
from formats.audio.voices.voice_import import confirm_length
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
    """Finds a master's voice channel by decoding all 32 of them once (see VoiceLink.set_masters /
    _resolve_fallback_channels).

    It takes most of a minute, so it runs in a thread. The thread has no parent, because a QThread
    destroyed while running crashes the program.
    """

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

# How many characters fit on the screen. Taken from SOP.BIN and not tested in the game for dialogue,
# so it is only a guide. Colour tags have no width; every other tag, such as {$END} or {TRIANGLE},
# counts as one character.
SCREEN_CHAR_LIMIT = 39
STATUS_WARNING_COLOR = "#c0392b"
SCREEN_OVERFLOW_COLOR = "#e67e22"

_ANY_BRACKET_TAG_RE = re.compile(r"\{[^{}]*\}")


def _play_pcm(samples, rate):
    """Play 16-bit mono PCM, returning (sink, buffer).

    The caller has to keep both while it plays. The bytes go in through setData, which copies them;
    the QBuffer(QByteArray(...)) constructor would only point at a temporary.
    """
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
    """Colours a TXTD entry's text inside the edit box.

    {$...} tags are gray (TAG_TOKEN_COLOR). The colour tags also colour the text after them, across
    lines, until the next one. {$WHITE} is the edit box's normal colour.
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
    """Shows a TXTD's masters and entries and lets their text be edited. An edit goes into
    self.current_data as it is typed, and `content_changed` tells the window that the file has
    unsaved changes.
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

        # (chunk_index, file_index) -> {"data", "edited_locations", "exported_locations"} for every
        # TXTD opened so far, so edits and colours stay when switching files. The viewer uses the
        # same objects, so nothing has to be copied back. Emptied by clear_cache().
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
        self.tree.setProperty("game_text", True)  # never retranslated
        self.tree_model = QStandardItemModel()
        self.tree.setModel(self.tree_model)
        self.tree.setHeaderHidden(True)

        tree_panel = QWidget()
        tree_panel_layout = QVBoxLayout()
        tree_panel_layout.setContentsMargins(0, 0, 0, 0)
        tree_panel_layout.setSpacing(0)
        tree_panel_layout.addWidget(panel_title.make_panel_title(_tr("Master / Header")))
        tree_panel_layout.addWidget(self.tree)
        entry_row = QHBoxLayout()
        self.add_entry_button = QPushButton(_tr("Add entry"))
        self.add_entry_button.setToolTip(
            _tr("Add an empty text at the end of the selected master. The numbers of the others stay the same.")
        )
        self.add_entry_button.clicked.connect(self.add_entry)
        self.remove_entry_button = QPushButton(_tr("Remove entry"))
        self.remove_entry_button.setToolTip(
            _tr("Remove the last entry of the selected master, if it was added in the editor")
        )
        self.remove_entry_button.clicked.connect(self.remove_entry)
        entry_row.addWidget(self.add_entry_button)
        entry_row.addWidget(self.remove_entry_button)
        tree_panel_layout.addLayout(entry_row)
        self._refresh_entry_buttons()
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
        # Set by name, because a modern theme's stylesheet overrides the font - see
        # theme.SCRIPT_EDITOR.
        self.text_edit.setObjectName(theme.SCRIPT_EDITOR)

        # Optional: Increase the minimum width for better readability
        self.text_edit.setMinimumWidth(400)

        # Highlights {$COLOR} tags in the edit box only (see class docstring).
        # Keep a reference so it isn't garbage-collected.
        self._entry_text_highlighter = EntryTextHighlighter(self.text_edit.document())

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: gray;")

        # Every cursed area has a purified copy with an identical but separate text file, so both
        # have to be translated. On by default; turn it off to make the two different.
        self.twin_check = QCheckBox(_tr("Edit duplicate twin texts"))
        self.twin_check.setChecked(True)
        self.twin_check.setToolTip(
            _tr(
                "Apply each edit to all other text files with the same contents, such as the "
                "purified copy of a cursed area's text. Files that already differ are not "
                "changed."
            )
        )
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
        preview_side_layout.addWidget(panel_title.make_panel_title(_tr("In-game preview")))
        # raw_cells: a {$XX} without an entry in tombadict.py or ICONS draws grid cell 0xXX. The
        # arrows, punctuation and single-cell icons of the large grid (0x60-0x63 and on) are shown
        # this way.
        self.preview = FontPreview(big=True, marker=True, raw_cells=True)
        preview_side_layout.addWidget(self.preview)

        # For dialogue the preview is above the raw text.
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
        self.open_voice_button = QPushButton(_tr("Open ROM"))
        self.open_voice_button.setToolTip(
            _tr(
                "The disc's data track (Track 1). The voice audio is only complete there, not in "
                "a CD folder or an ISO"
            )
        )
        self.open_voice_button.clicked.connect(self._browse_voice)
        voice_row.addWidget(self.open_voice_button)
        self.known_voice_disc = QComboBox()
        self.known_voice_disc.addItem(_tr("Known discs (iso/)..."))
        for label, path in disc_library.find_discs():
            self.known_voice_disc.addItem(label, path)
        self.known_voice_disc.setEnabled(self.known_voice_disc.count() > 1)
        self.known_voice_disc.setToolTip(_tr("Data tracks found in the project's iso/ folder"))
        # Left to itself a combo is as wide as its longest entry, and
        # these are full disc paths - 700-odd pixels of minimum width,
        # which set the whole window's. Elide instead: the full text is
        # still in the drop-down and in the tooltip.
        self.known_voice_disc.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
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
            _tr("Clip time, followed by this voice's position on the full " "Dialogues channel timeline")
        )
        self._voice_timeline = None
        self._voice_timeline_rate = 0

        # The line's voice as a waveform with a cursor, with the same view and seeking as in the
        # audio tabs.
        self.voice_wave = WaveView(height=44)
        self.voice_wave.setToolTip(_tr("This line's voice. Click or drag to jump to a position."))
        self.voice_wave.scrubbed.connect(self._voice_scrubbed)
        self.voice_seek = QSlider(Qt.Orientation.Horizontal)
        self.voice_seek.setRange(0, 0)
        self.voice_seek.setToolTip(_tr("Current playback position"))
        self.voice_seek.sliderPressed.connect(self._voice_grab)
        self.voice_seek.sliderReleased.connect(self._voice_release)
        self.voice_seek.valueChanged.connect(self._voice_slid)
        self._voice_scrubbing = False

        # Uses a media player, because an audio sink has no position, length or seeking for the
        # timeline and the cursor.
        self.voice_player = QMediaPlayer(self)
        self.voice_output = QAudioOutput(self)
        self.voice_player.setAudioOutput(self.voice_output)
        self.voice_output.setVolume(0.9)
        self.voice_player.positionChanged.connect(self._voice_moved)
        self.voice_player.durationChanged.connect(self._voice_sized)
        self.voice_player.playbackStateChanged.connect(self._voice_state)
        self._voice_buffer = None
        self.export_voice_button = QPushButton(_tr("Export..."))
        self.export_voice_button.setToolTip(_tr("Save this line's voice clip(s) as a WAV"))
        self.export_voice_button.clicked.connect(self._export_voice_line)
        self.export_voice_button.setEnabled(False)
        self.import_voice_button = QPushButton(_tr("Import..."))
        self.import_voice_button.setToolTip(
            _tr(
                "Replace this line's voice with a WAV. The change is kept in memory until you "
                "use Export patched BIN in the Dialogues tab."
            )
        )
        self.import_voice_button.clicked.connect(self._import_voice_line)
        self.import_voice_button.setEnabled(False)
        self.autoplay_voice = QCheckBox(_tr("Autoplay"))
        self.autoplay_voice.setChecked(True)
        self.autoplay_voice.setToolTip(_tr("Play the line's voice when it is selected"))
        self.voice_note = QLabel("")
        self.voice_note.setWordWrap(True)
        voice_row.addWidget(self.export_voice_button)
        voice_row.addWidget(self.import_voice_button)
        voice_row.addWidget(self.autoplay_voice)
        # Play is the first button in the row. Inserted at the front, because the buttons are
        # created after the row.
        voice_row.insertWidget(0, self.stop_voice_button)
        voice_row.insertWidget(0, self.play_voice_button)
        voice_row.addStretch(1)
        # Zippo is to the left of the voice buttons and of the line with the master and channel.
        voice_side = QVBoxLayout()
        voice_side.setContentsMargins(0, 0, 0, 0)
        voice_side.setSpacing(2)
        voice_side.addLayout(voice_row)
        # On a separate line, because the status text is long.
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
        # The budget line is under both halves, because it applies to the whole entry.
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

    def _selected_master(self):
        """The number of the master that is selected, or whose entry is; None without one."""
        index = self.tree.currentIndex()
        if not self.current_data or not index.isValid():
            return None
        return index.parent().row() if index.parent().isValid() else index.row()

    def _refresh_entry_buttons(self):
        master = self._selected_master()
        self.add_entry_button.setEnabled(
            master is not None and None not in (self.chunk_index, self.file_index, self.id_val)
        )
        last = None if master is None else txtd_edit.count(self.current_data["entries"][master]) - 1
        self.remove_entry_button.setEnabled(
            last is not None and last >= 0 and self._is_added((master, last))
        )

    def _is_added(self, location):
        """Whether the file on the disc has no text there: nothing, or the END mark."""
        return self._original_entry_texts.get(location, "END!") == "END!"

    def add_entry(self):
        """A new text at the end of the selected master, ready to be typed."""
        master = self._selected_master()
        if master is None:
            return
        group = self.current_data["entries"][master]
        try:
            number = txtd_edit.add_entry(self.current_data, master)
        except ValueError:
            QMessageBox.information(self, _tr("Add entry"), _tr("This master cannot hold any more entries."))
            return
        item = QStandardItem(QIcon(icon_TXTD_entry), "")
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self._master_items[master].insertRow(number, item)
        self._edited_locations.add((master, number))
        self._renumber(master)
        self._set_entry_item_label(item, group["entries"][number], (master, number))
        self._emit_change()
        self.select_entry(master, number)
        self.text_edit.setFocus()

    def remove_entry(self):
        master = self._selected_master()
        if master is None:
            return
        number = txtd_edit.count(self.current_data["entries"][master]) - 1
        if number < 0 or not self._is_added((master, number)):
            return
        if number:
            self.select_entry(master, number - 1)
        else:
            self.tree.setCurrentIndex(self.tree_model.indexFromItem(self._master_items[master]))
        txtd_edit.remove_entry(self.current_data, master)
        self._edited_locations.discard((master, number))
        self._exported_locations.discard((master, number))
        self._master_items[master].removeRow(number)
        self._renumber(master)
        self._refresh_master_color(master)
        self._emit_change()
        self._refresh_entry_buttons()

    def _renumber(self, master):
        """The rows of a master after one came or went."""
        item, group = self._master_items[master], self.current_data["entries"][master]
        for location in [key for key in self._entry_items if key[0] == master]:
            del self._entry_items[location]
        for number in range(item.rowCount()):
            self._entry_items[master, number] = item.child(number)
            item.child(number).setData((master, number), ENTRY_LOCATION_ROLE)
        item.setText(
            _tr('Master Header {0:04X} ({1} entries)').format(
                self.current_data["master_headers"][master]["adr"], group["entry_amount"]
            )
        )

    def _emit_change(self):
        if None not in (self.chunk_index, self.file_index, self.id_val, self.dat_start, self.offset):
            self.content_changed.emit(
                self.chunk_index, self.file_index, self.id_val, self.dat_start, self.offset, self.current_data
            )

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
        is_sentinel = entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF
        # extra is this line's voice clip, and 0xFFFF or none means it has no voice. The marker
        # means Play would work now, so it also needs an open disc and a master that was matched to
        # it.
        voice = getattr(self, "_voice", None)
        has_voice = (
            not is_sentinel and voice_link.has_voice(entry) and bool(voice) and voice.resolves(master_index)
        )
        addr_str = f"{entry['adr']:04X}{'♫' if has_voice else ''}"
        if is_sentinel:
            return addr_str, None, True

        text = entry.get("text") or ""
        return addr_str, self._entry_preview_text(text), False

    def _entry_label(self, entry, master_index=None):
        """Plain-text tree label, e.g.
        'Entry 0000 (Hey! You scared me. What are you doing here?)'.
        END-marker sentinels (no text) get a simpler label."""
        addr_str, preview, is_sentinel = self._entry_label_parts(entry, master_index)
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
        """Colour a master header from the entries under it: orange if any still has an unexported
        edit, green if all edits have been exported, normal if there are none.

        This shows the state of the entries when the group is collapsed.
        """
        item = self._master_items.get(master_index)
        if item is None:
            return
        edited = any(loc[0] == master_index for loc in self._edited_locations)
        exported = any(loc[0] == master_index for loc in self._exported_locations)
        color = EDITED_ENTRY_COLOR if edited else EXPORTED_ENTRY_COLOR if exported else None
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
                baseline = {
                    (m, e): entry['text']
                    for m, master in enumerate(original.get('entries', ()))
                    for e, entry in enumerate(master.get('entries', ()))
                }
            changed = {
                (m, e)
                for m, master in enumerate(data.get('entries', ()))
                for e, entry in enumerate(master.get('entries', ()))
                if entry['text'] != baseline.get((m, e))
            }
            self._file_state_cache[location] = {
                'data': data,
                'original_entry_texts': baseline,
                'edited_locations': changed,
                'exported_locations': set((cached or {}).get('exported_locations', ())) - changed,
            }
        if (
            getattr(self, 'dat_start', None) == datstart
            and getattr(self, 'offset', None) == offset
            and (self.chunk_index, self.file_index) in self._file_state_cache
        ):
            self.load_txtd_data(DAT, datstart, offset, self.chunk_index, self.file_index, id_val)

    def load_txtd_data(self, DAT, datstart, offset, chunk_index=None, file_index=None, id_val=None):
        """Show one TXTD file. chunk_index, file_index and id_val say which SDAT slot it came from
        (area, file and type id), and are needed to save edits.
        """
        self._loading = True
        try:
            cache_key = (
                (chunk_index, file_index) if chunk_index is not None and file_index is not None else None
            )
            cached = self._file_state_cache.get(cache_key) if cache_key is not None else None

            if cached is not None:
                # This file was opened before: use its edited text and its orange or green state
                # instead of the original bytes from the disc.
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
                master_item = QStandardItem(
                    QIcon(icon_TXTD_master), _tr('Master Header {0:04X}').format(master_header['adr'])
                )
                master_item.setFlags(master_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._master_items[m_idx] = master_item
                self.tree_model.appendRow(master_item)

                entry_group = entry_groups[m_idx] if m_idx < len(entry_groups) else None
                if entry_group is not None:
                    master_item.setText(
                        _tr('Master Header {0:04X} ({1} entries)').format(
                            master_header['adr'], entry_group['entry_amount']
                        )
                    )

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
            self._refresh_entry_buttons()
            print("Tree view populated successfully")

        except Exception as e:
            print(f"Error loading TXTD data: {e}")
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to load TXTD data: {0}').format(e))
        finally:
            self._loading = False

    def select_entry(self, master_index, entry_index):
        """Select and show one entry. Used by "Go to TXTD" in the event editor. Returns whether the
        entry exists.
        """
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
            self._refresh_entry_buttons()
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
            is_sentinel = entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF
            self._print_selection(m_idx, e_idx, master, entry, is_sentinel)

            self._current_entry_item = selected_item
            # "END!" is this tool's placeholder for an end marker (adr == extra == 0xFFFF, see
            # txtd.py's prepareText). It is not text from the disc, so it is not shown in the edit
            # box or the preview.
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
        """Print the address of the selected line.

        Prints the master, the entry, the address of the pointer, its value, and the address of the
        text.
        """
        bits = [
            _tr('TXTD master {0} entry {1}').format(m_idx, e_idx),
            _tr('master ptr 0x{0:04X}').format(master['master_adr']),
        ]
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
            self,
            _tr("Open the disc's data track (Track 1)"),
            "",
            _tr("Disc track (*.bin *.img);;All files (*)"),
        )
        if path:
            self.set_voice_source(path, self._voice_overlay)

    def set_voice_source(self, image_path, overlay_path, replace_overlay=False):
        """Set the disc's data track and this area's overlay for the Play button. Either may be
        None, which disables it.

        Both are stored, so changing one keeps the other.
        """
        from formats.audio.voices import voice_link
        from formats.audio.voices.voice_link import VoiceLink

        if getattr(self, "_voice", None) is None:
            self._voice = VoiceLink()
            self._voice.set_edit_store(self._edits)
        if image_path:
            self._voice_image = image_path
        if overlay_path or replace_overlay:
            # replace_overlay means another area was selected. With no overlay the old one has to go
            # too, or its voices would play for this text.
            self._voice_overlay = overlay_path
        image_path = getattr(self, "_voice_image", None)
        overlay_path = getattr(self, "_voice_overlay", None)
        problem = (
            self._voice.set_image(image_path)
            if image_path
            else _tr("No disc open. Open the data track (Track 1).")
        )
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
                self._voice,
                masters,
                self.chunk_index,
                (
                    self.dat_start + self.offset
                    if self.dat_start is not None and self.offset is not None
                    else None
                ),
                getattr(self, "_voice_file_label", "TXTD"),
            )
        if problem:
            self._set_voice_note(problem, warn=True)
        elif not total:
            self._set_voice_note(_tr("No clip tables in this area's overlay."), warn=True)
        else:
            fallback = total - count
            self._set_voice_note(
                _tr("Voice ready - {0} master(s) from the overlay's code").format(count)
                + (
                    _tr(', {0} more matched by clip count (no code match).').format(fallback)
                    if fallback
                    else "."
                )
            )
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
        ready = bool(
            voice and voice.ready() and voice.channels_known() and entry and voice_link.has_voice(entry)
        )
        self.play_voice_button.setEnabled(ready)
        self.export_voice_button.setEnabled(ready)
        frame = xa.framing(getattr(self, "_voice_image", None) or "") if ready else None
        self.import_voice_button.setEnabled(ready and frame == xa.RAW)

    def set_edit_store(self, store):
        """Share one VoiceEditStore with the Dialogues tab, so that imports from both places are in
        the same exported BIN, and an imported line plays its replacement immediately.
        """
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
        self._resolve_then(master_index, lambda: self._export_voice_line_now(entry, master_index))

    def _export_voice_line_now(self, entry, master_index):
        voice = getattr(self, "_voice", None)
        if voice is None:
            return
        try:
            samples, rate, note = voice.clip_for(entry, master_index)
        except Exception as exc:
            QMessageBox.critical(
                self, _tr("Export"), _tr("Could not read that line's voice: {0}").format(exc)
            )
            return
        if not samples:
            QMessageBox.information(self, _tr("Export"), note)
            return
        path, _ = QFileDialog.getSaveFileName(self, _tr("Save this line's voice"), "", "WAV audio (*.wav)")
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
                self,
                _tr("Import"),
                _tr(
                    "Importing needs a raw disc track (BIN/IMG), because the original sectors "
                    "are patched. An extracted VOICE.XA is not enough."
                ),
            )
            return
        master_index = self._current_entry_item.data(ENTRY_LOCATION_ROLE)[0]
        self._resolve_then(master_index, lambda: self._import_voice_line_now(entry, master_index))

    def _import_voice_line_now(self, entry, master_index):
        voice = getattr(self, "_voice", None)
        if voice is None:
            return
        try:
            abs_indices, note = voice.sectors_for(entry, master_index)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"), _tr('Could not locate that line: {0}').format(exc))
            return
        if not abs_indices:
            QMessageBox.information(self, _tr("Import"), note or _tr("This line has no voice."))
            return
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Replace this line's voice with..."), "", "WAV audio (*.wav)"
        )
        if not path:
            return
        try:
            pcm, rate, channels = audio_export.load_wav(path)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"), _tr('Could not read that WAV: {0}').format(exc))
            return
        samples = audio_export.resample(audio_export.to_mono(pcm, channels), rate, 18900)
        needed = len(abs_indices) * xa.SAMPLES_PER_SECTOR
        if not confirm_length(self, len(samples), needed):
            return
        try:
            count = self._edits.stage_clip(self._voice_image, abs_indices, samples)
        except Exception as exc:
            QMessageBox.critical(self, _tr("Import"), _tr('Could not stage that: {0}').format(exc))
            return
        self._set_voice_note(
            _tr(
                "Staged this line ({0} sector(s)) - {1} sector(s) staged in all. Use the Dialogues tab's Export patched BIN... to write them."
            ).format(count, self._edits.count())
        )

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
        """Find a master's channel in the background if that is still needed (see
        VoiceLink.fallback_pending), then call `callback`. Used by Play, Export and Import line.
        Calls it at once when there is nothing to find; a second request during a search is
        dropped.
        """
        voice = getattr(self, "_voice", None)
        if voice is None or not voice.fallback_pending(master_index):
            callback()
            return
        if getattr(self, "_resolve_thread", None) is not None:
            self._set_voice_note(
                _tr("Still searching for this area's voice channels. Try again in a moment."), warn=True
            )
            return
        voice.mark_fallback_resolving()
        self._set_voice_note(
            _tr(
                "Finding this area's voice channels from the audio (this build has no code "
                "match). This is done once and can take about a minute..."
            ),
            warn=True,
        )
        self.play_voice_button.setEnabled(False)
        self.export_voice_button.setEnabled(False)
        self.import_voice_button.setEnabled(False)
        self._resolve_thread = _ResolveFallbackChannels(voice)
        self._resolve_thread.done.connect(lambda: self._resolve_done(callback))
        self._resolve_thread.start()

    def _resolve_done(self, callback):
        self._resolve_thread = None
        self._refresh_voice_button()
        callback()

    def _stop_resolve(self):
        # Like voice_panel.py's _stop_decode: decoding cannot be interrupted, so closing waits a few
        # seconds and then leaves the thread running.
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
        self._resolve_then(master_index, lambda: self._play_voice_now(entry, master_index))

    def _play_voice_now(self, entry, master_index):
        voice = getattr(self, "_voice", None)
        if voice is None:
            return
        try:
            samples, rate, note = voice.clip_for(entry, master_index)
        except Exception as exc:
            self._set_voice_note(_tr('Could not play that line: {0}').format(exc), warn=True)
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
        # Detach before the old buffer is replaced. The player still reads from it, and freeing it
        # would crash the program.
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
        self.voice_wave.set_clock(f"{ms / 1000:.1f}s / {length / 1000:.1f}s" if length > 0 else "")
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
            clip_elapsed = max(0, min(ms - local_start, local_end - local_start))
            channel_ms = channel_start + clip_elapsed * self._voice_timeline_rate // 18900
            shown += _tr('  ·  Dialogues ch {0} {1} / {2}').format(
                channel, precise_clock(channel_ms), precise_clock(total)
            )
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
        """Writes every change to current_data and tells the window that this TXTD file has a
        pending edit.
        """
        if self._loading or self._current_entry_item is None:
            return
        location = self._current_entry_item.data(ENTRY_LOCATION_ROLE)
        if location is None:
            return

        m_idx, e_idx = location
        entry = self.current_data["entries"][m_idx]["entries"][e_idx]
        entry["text"] = self.text_edit.toPlainText()
        if getattr(self, "_voice", None) is not None:
            from formats.audio.voices import voice_link

            voice_link.remember_transcript(
                self._voice,
                self.current_data.get("entries"),
                self.chunk_index,
                (
                    self.dat_start + self.offset
                    if self.dat_start is not None and self.offset is not None
                    else None
                ),
                getattr(self, "_voice_file_label", "TXTD"),
            )

        if entry["text"] == self._original_entry_texts.get(location):
            # back to the original text - no longer dirty
            self._edited_locations.discard(location)
            self._exported_locations.discard(location)
        else:
            self._edited_locations.add(location)
            self._exported_locations.discard(location)

        # Update the tree label while the user types.
        self._set_entry_item_label(self._current_entry_item, entry, location)

        self._emit_change()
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
                _tr(
                    "{0}longest line is {1} characters without tags - probably too long for the "
                    "screen (about {2} fit, up to the grey line above)."
                ).format(prefix, visible_len, SCREEN_CHAR_LIMIT)
            )
        elif edited:
            self.status_label.setStyleSheet("color: gray;")
            self.status_label.setText(_tr("Edited - will be included in the next Export Files."))
        else:
            self.status_label.setStyleSheet("color: gray;")
            self.status_label.setText("")

    def mark_exported(self, chunk_index, file_index):
        """Turn a file's edited entries from orange to green (EXPORTED_ENTRY_COLOR). Called for each
        TXTD file after a successful save. A file that is not on screen gets its colours from
        _file_state_cache when it is shown again.
        """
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
        """One file's parsed data and edit state. Reads the file if it was not opened yet.

        Uses the same cache as load_txtd_data(), so a file changed by an import is already marked as
        edited when it is first opened.
        """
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
                    for e, entry in enumerate(group.get("entries", []))
                },
            }
            self._file_state_cache[key] = cached
        return cached

    def apply_import(self, chunk_index, file_index, dat_file, dat_start, offset, address, texts):
        """Put imported text into one file, open or not.

        Returns (data, the locations whose text changed, whether it has any edits now, ids not found
        in it). `data` is the same dict the viewer edits, so the window can register it like a typed
        edit.
        """
        from formats.text import translation_io

        state = self.file_state(chunk_index, file_index, dat_file, dat_start, offset)
        changed, missed = translation_io.apply_txtd(state["data"], address, texts)
        originals = state["original_entry_texts"]
        for location in changed:
            m_idx, e_idx = location
            entry = state["data"]["entries"][m_idx]["entries"][e_idx]
            state["exported_locations"].discard(location)
            if entry["text"] == originals.get(location):
                state["edited_locations"].discard(location)
            else:
                state["edited_locations"].add(location)
        if changed and (self.chunk_index, self.file_index) == (chunk_index, file_index):
            self._relabel_imported(changed)
        return (state["data"], changed, bool(state["edited_locations"]), missed)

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
        """ "edited"/"exported"/None for the currently loaded file, based
        on _edited_locations/_exported_locations."""
        if self._edited_locations:
            return "edited"
        if self._exported_locations:
            return "exported"
        return None

    def clear_cache(self):
        """Forget all texts and colours and empty the viewer. Call it when another disc is opened,
        so that the old disc's edits are not applied to it.
        """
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
        self._refresh_entry_buttons()
