from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QStandardItem, QStandardItemModel, QFont, QIcon, QBrush, QColor
from PyQt6.QtWidgets import (
    QTreeView, QWidget, QVBoxLayout, QSplitter, QMessageBox,
    QTextEdit, QLabel
)
import formats.text.txt2 as txt2
from formats.text.txtd_viewer import (
    EntryTextHighlighter, EDITED_ENTRY_COLOR, EXPORTED_ENTRY_COLOR, ENTRY_LOCATION_ROLE,
)
from formats.text.txt2_packer import encode_text, TxtdPackError
from gui.widgets import panel_title
from gui import theme
from formats.text.font_preview import FontPreview

from icons.icons import icon_TXT2_entry
from gui.i18n import tr as _tr

NON_TEXT_ENTRY_COLOR = "gray"
STATUS_WARNING_COLOR = "#c0392b"


class TXT2Viewer(QWidget):
    # (chunk_index, file_index, id_val, dat_start, offset, current_data)
    # - same signature as TXTDViewer.content_changed, so MainWindow can
    # handle both with a matching pair of nearly-identical slots.
    content_changed = pyqtSignal(int, int, int, int, int, dict)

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

        # entry_index -> QStandardItem, for quick lookup by mark_exported()
        # below. Reset in load_txt2_data(). (TXTD's equivalent is keyed by
        # (master_index, entry_index); TXT2 has no master layer, so a bare
        # entry_index is enough here.)
        self._entry_items = {}
        # entry indices edited since the current TXT2 file was loaded, not
        # yet exported - rendered EDITED_ENTRY_COLOR (orange) in the tree.
        self._edited_locations = set()
        # entry indices that were edited and have since been successfully
        # exported (see mark_exported()) - rendered EXPORTED_ENTRY_COLOR
        # (green) until touched again, at which point they go back to
        # _edited_locations/orange.
        self._exported_locations = set()

        # (chunk_index, file_index) -> {"data", "edited_locations",
        # "exported_locations"} for every TXT2 file that's been loaded at
        # least once - same caching trick as TXTDViewer, so switching to
        # some other file and back doesn't re-read the original bytes off
        # disk and lose edited text / orange-green coloring. Cleared via
        # clear_cache() whenever a new ISO is opened.
        self._file_state_cache = {}

        # entry_index -> original encoded byte length, for the length-
        # change warning in _entry_length_warning().
        self._original_entry_lengths = {}
        # entry_index -> original text, so edits reverted back to the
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
        tree_panel_layout.addWidget(panel_title.make_panel_title(_tr("Entries window")))
        tree_panel_layout.addWidget(self.tree)
        tree_panel.setLayout(tree_panel_layout)

        right_panel = QWidget()
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(panel_title.make_panel_title(_tr("Editing window")))

        # Create a QTextEdit for text input with larger font
        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText(_tr("Select an entry to view/edit its text"))
        self.text_edit.setReadOnly(True)

        # Configure larger font - matches TXTDViewer exactly.
        font = QFont("Courier New", 12)  # Font family and size (12pt)
        font.setWeight(QFont.Weight.Bold)
        self.text_edit.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.text_edit.setFont(font)
        # A modern theme's stylesheet would otherwise override the
        # font just set - see theme.SCRIPT_EDITOR.
        self.text_edit.setObjectName(theme.SCRIPT_EDITOR)

        # Optional: Increase the minimum width for better readability
        self.text_edit.setMinimumWidth(400)

        # Highlights {$COLOR} tags in the edit box only (see
        # EntryTextHighlighter's own docstring in gui/txtd_viewer.py).
        # Keep a reference so it isn't garbage-collected.
        self._entry_text_highlighter = EntryTextHighlighter(self.text_edit.document())

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: gray;")
        self.status_label.setWordWrap(True)  # keep long warnings from stretching the window
        self.status_label.setMaximumWidth(600)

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
        # raw_cells: an unnamed {$XX} draws grid cell 0xXX directly
        # instead of vanishing - see txtd_viewer.py's own copy of this
        # for where that run of small-font cells actually lives.
        self.preview = FontPreview(big=False, style="notice", raw_cells=True)
        preview_side_layout.addWidget(self.preview)

        edit_split = QSplitter(Qt.Orientation.Vertical)
        edit_split.addWidget(edit_side)
        edit_split.addWidget(preview_side)
        edit_split.setStretchFactor(0, 1)
        edit_split.setStretchFactor(1, 1)
        edit_split.setChildrenCollapsible(False)
        edit_split.setSizes([10000, 10000])
        right_layout.addWidget(edit_split)
        # The budget line stays under both halves, where it reads as
        # belonging to the entry rather than to the edit box.
        right_layout.addWidget(self.status_label)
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

    def _entry_label_parts(self, entry):
        """Returns (address_str, preview, is_sentinel), the shared pieces
        used to build the tree label. Gap entries (real text found
        between the table and entry_root, not addressed by any
        (adr,extra) pair - see txt2.py) have no adr of their own, so
        they get an "Extra text" label instead of "Entry XXXX". This
        text lives entirely inside THIS file; it's never read from
        anywhere else."""
        if entry.get("is_gap"):
            return "Extra text", self._entry_preview_text(entry.get("text") or ""), False

        is_sentinel = (entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF)
        addr_str = _tr('Entry {0:04X}').format(entry['adr'])
        if is_sentinel:
            return addr_str, None, True

        text = entry.get("text") or ""
        return addr_str, self._entry_preview_text(text), False

    def _entry_label(self, entry):
        """Plain-text tree label, e.g.
        'Entry 0000 (Use {$UP} to jump to the back)'.
        END-marker sentinels (no text) get a simpler label, and entries
        txt2.is_probably_text() doesn't trust get a "(?)" flag appended
        so it's obvious at a glance which ones probably aren't real,
        editable dialogue (see that function's docstring)."""
        addr_str, preview, is_sentinel = self._entry_label_parts(entry)
        if is_sentinel:
            return _tr('{0} (END marker)').format(addr_str)
        suspect_flag = "" if txt2.is_probably_text(entry.get("text") or "") else _tr("  [not text?]")
        if preview:
            return f"{addr_str} ({preview}){suspect_flag}"
        return f"{addr_str}{suspect_flag}"

    def _entry_item_color(self, entry, location):
        """The whole-row color for an entry's tree item: orange while it
        has an unexported edit, green if it was edited and has since
        been exported, gray if it's untouched but txt2.is_probably_text()
        doesn't trust its content, or None (normal) otherwise. Edit
        state always wins over the gray "suspect" hint - once you touch
        an entry it's tracked as a real edit like any other, regardless
        of what it looked like before."""
        if location in self._edited_locations:
            return EDITED_ENTRY_COLOR
        if location in self._exported_locations:
            return EXPORTED_ENTRY_COLOR
        is_sentinel = (entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF)
        if not is_sentinel and not txt2.is_probably_text(entry.get("text") or ""):
            return NON_TEXT_ENTRY_COLOR
        return None

    def _set_entry_item_label(self, item, entry, location):
        item.setText(self._entry_label(entry))
        color = self._entry_item_color(entry, location)
        if color:
            item.setForeground(QBrush(QColor(color)))
        else:
            item.setData(None, Qt.ItemDataRole.ForegroundRole)

    @staticmethod
    def _debug_dump_entries(chunk_index, file_index, id_val, entries):
        """Prints every entry (index, raw adr/extra, decoded text) to
        stdout for eyeballing the parsed table. Entries flagged unlikely
        to be real dialogue get a "<-- NOT TEXT?" marker; gap entries
        (see txt2.py) show "adr=GAP" instead of an address."""
        print(f"=== TXT2 entry dump: chunk={chunk_index} file={file_index} "
              f"id={id_val} ({len(entries)} entries) ===")
        for i, entry in enumerate(entries):
            text = entry.get("text", "")
            flag = "" if txt2.is_probably_text(text) else "  <-- NOT TEXT?"
            if entry.get("is_gap"):
                print(f"  [{i:3d}] adr=GAP  extra=GAP  text={text!r}{flag}")
            else:
                adr = entry.get("adr") or 0
                extra = entry.get("extra") or 0
                print(f"  [{i:3d}] adr={adr:04X} extra={extra:04X} text={text!r}{flag}")
        print(f"=== end TXT2 entry dump ({len(entries)} entries) ===")

    def load_txt2_data(self, DAT, datstart, offset, chunk_index=None, file_index=None, id_val=None, size=None):
        """
        chunk_index/file_index/id_val identify which SDAT slot this TXT2
        file came from (AREA index, file index within that area, and its
        type id - 2 or 3). They're needed to export edits back into the
        DAT/IDX later - pass them whenever the caller has them (see
        main_window.py's on_tree_selection_changed).

        size is this chunk's own byte length, needed to keep reads
        bounded to this file (see txt2.preview()).
        """
        self._loading = True
        try:
            cache_key = (chunk_index, file_index) if chunk_index is not None and file_index is not None else None
            cached = self._file_state_cache.get(cache_key) if cache_key is not None else None

            if cached is not None:
                # Seen this file before - reuse its edited text and
                # orange/green state instead of re-reading the original
                # bytes off disk (which would silently discard both).
                print(f"Reusing cached TXT2 data for chunk={chunk_index}, file={file_index}")
                self.current_data = cached["data"]
                self._edited_locations = cached["edited_locations"]
                self._exported_locations = cached["exported_locations"]
                self._original_entry_lengths = cached.get("original_entry_lengths", {})
                self._original_entry_texts = cached.get("original_entry_texts", {})
            else:
                print(f"Loading TXT2 data from DAT file: {DAT}, start: {datstart}, offset: {offset}, size: {size}")
                self.current_data = txt2.preview(DAT, datstart + offset, size=size, id_val=id_val)
                print("TXT2 data loaded successfully.")
                self._edited_locations = set()
                self._exported_locations = set()
                self._original_entry_lengths = {}
                self._original_entry_texts = {}
                for loc, e in enumerate(self.current_data.get("entries", [])):
                    is_sentinel = (e.get("adr") == 0xFFFF and e.get("extra") == 0xFFFF)
                    if is_sentinel:
                        continue  # no text - length tracking is meaningless here
                    self._original_entry_texts[loc] = e["text"]
                    # Only TXT2 (id 3) gap entries are read at a fixed
                    # address outside this file's own table (see
                    # txt2.preview()) - length changes there are risky.
                    # Regular table entries and TXT1 resize safely.
                    if id_val != 3 or not e.get("is_gap"):
                        continue
                    try:
                        self._original_entry_lengths[loc] = len(encode_text(e["text"]))
                    except TxtdPackError as ex:
                        print(f"Could not compute original length for entry {loc}: {ex}")
                if cache_key is not None:
                    self._file_state_cache[cache_key] = {
                        "data": self.current_data,
                        "edited_locations": self._edited_locations,
                        "exported_locations": self._exported_locations,
                        "original_entry_lengths": self._original_entry_lengths,
                        "original_entry_texts": self._original_entry_texts,
                    }

            self.chunk_index = chunk_index
            self.file_index = file_index
            self.id_val = id_val
            self.dat_start = datstart
            self.offset = offset
            self._current_entry_item = None
            self._entry_items = {}

            self.tree_model.clear()
            self.text_edit.clear()
            self.text_edit.setReadOnly(True)
            self.status_label.setStyleSheet("color: gray;")
            self.status_label.setText("")

            if not self.current_data:
                print("No data to display")
                return

            entries = self.current_data.get("entries", [])
            self._debug_dump_entries(chunk_index, file_index, id_val, entries)

            # No master-header grouping layer for TXT2 - every entry is a
            # top-level row in the tree, EXCEPT pure tail-share duplicates:
            # entries whose whole text is just a literal suffix of an
            # earlier entry's text (the retail format's own space-saving
            # trick - one message's bytes double as the tail of another's;
            # see txt2.py's docstring on tail-sharing). Those stay fully
            # real, independently-addressed table slots and are packed
            # exactly as before - only the tree ROW is skipped, so the
            # list reads as complete phrases instead of confusing,
            # truncated-looking fragments like "creased by 1!".
            seen_texts = []
            for e_idx, entry in enumerate(entries):
                location = e_idx
                text = entry.get("text") or ""
                is_sentinel = (entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF)
                is_tail_share = not is_sentinel and text and any(prior.endswith(text) for prior in seen_texts)
                seen_texts.append(text)
                if is_tail_share:
                    continue

                entry_item = QStandardItem(QIcon(icon_TXT2_entry), "")
                self._entry_items[location] = entry_item
                self._set_entry_item_label(entry_item, entry, location)
                entry_item.setFlags(entry_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                entry_item.setData(location, ENTRY_LOCATION_ROLE)
                self.tree_model.appendRow(entry_item)

            print("Tree view populated successfully")

        except Exception as e:
            print(f"Error loading TXT2 data: {e}")
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to load TXT2 data: {0}').format(e))
        finally:
            self._loading = False

    def on_tree_selection_changed(self):
        self._loading = True
        try:
            selected_indexes = self.tree.selectionModel().selectedIndexes()
            if not selected_indexes:
                self._current_entry_item = None
                return

            selected_item = self.tree_model.itemFromIndex(selected_indexes[0])
            location = selected_item.data(ENTRY_LOCATION_ROLE)

            if location is None:
                # Shouldn't normally happen (every row in this tree is an
                # entry row - there's no master-header row to select), but
                # guard anyway rather than assume.
                self._current_entry_item = None
                self.text_edit.setReadOnly(True)
                self.text_edit.clear()
                self.status_label.setText("")
                return

            e_idx = location
            entry = self.current_data["entries"][e_idx]
            is_sentinel = (entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF)

            self._current_entry_item = selected_item
            # "END!" is this tool's own placeholder for a sentinel entry
            # (adr == extra == 0xFFFF) - never text the disc actually
            # carries, so it has no business in the edit box or preview.
            # See formats/text/txtd_viewer.py's own copy of this fix.
            shown_text = "" if is_sentinel else entry["text"]
            self.text_edit.setPlainText(shown_text)
            self.preview.set_text(shown_text)
            self.text_edit.setReadOnly(is_sentinel)
            self.status_label.setStyleSheet("color: gray;")  # clear any warning color from the last entry
            self.status_label.setText(
                _tr("This is an END marker (no text) - not editable.") if is_sentinel else ""
            )
        except Exception as e:
            print(f"Error in on_tree_selection_changed: {e}")
            QMessageBox.critical(self, _tr("Error"), _tr('Failed to handle selection change: {0}').format(e))
        finally:
            self._loading = False

    def _on_text_changed(self):
        """Writes every keystroke straight back into current_data, and
        tells the owning window this TXT2 file now has a pending edit."""
        if self._loading or self._current_entry_item is None:
            return
        location = self._current_entry_item.data(ENTRY_LOCATION_ROLE)
        if location is None:
            return

        e_idx = location
        entry = self.current_data["entries"][e_idx]
        entry["text"] = self.text_edit.toPlainText()
        self.preview.set_text(entry["text"])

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
            warning = self._entry_length_warning(location, entry)
            if warning:
                self.status_label.setStyleSheet(f"color: {STATUS_WARNING_COLOR}; font-weight: bold;")
                self.status_label.setText(warning)
            else:
                self.status_label.setStyleSheet("color: gray;")
                self.status_label.setText(_tr("Edited - will be included in the next Save IDX/DAT."))

    def _entry_length_warning(self, location, entry):
        """Warning string if this TXT2 (id 3) entry's edit is risky, else
        None: gap entries are read at a fixed address outside this
        file's table, so any length change is risky; lead_in_len entries
        additionally break display if shortened to zero real characters
        after their lead-in. Heads-up only, never blocks saving."""
        try:
            current_len = len(encode_text(entry["text"]))
        except TxtdPackError:
            return None

        lead_in_len = entry.get("lead_in_len") or 0
        if lead_in_len > 0 and current_len - lead_in_len <= 1:
            return (
                _tr("Warning: shortening this any further leaves this entry's own "
                "address with zero real characters (just the end marker), which "
                "displays as a stray leftover fragment instead of the full text. "
                "Keep at least one real character after this text's lead-in ends.")
            )

        original_len = self._original_entry_lengths.get(location)
        if original_len is None:
            return None
        if current_len == original_len:
            return None
        delta = current_len - original_len
        return (
            _tr("Warning: this entry's encoded length changed by {0:+d} byte(s) (was {1}, now {2}). TXT2 entries are read at fixed addresses outside this file's own table (unlike TXTD/TXT1), so a length change here risks corrupting this entry, and possibly others, in-game. Keep this edit the same byte length if at all possible.").format(delta, original_len, current_len)
        )

    def mark_exported(self, chunk_index, file_index):
        """Called by the owning window right after a successful export
        (Save IDX/DAT / Save ISO), once per TXT2 file that was actually
        included in it. Every entry that was dirty (orange) for that file
        flips to EXPORTED_ENTRY_COLOR (green) - "edited and saved" - until
        it's edited again, at which point it goes back to orange.

        This updates the file's state whether or not it's the one
        currently displayed: if it *is* currently displayed, the visible
        tree rows are recolored immediately; otherwise the update lands in
        _file_state_cache so the colors are already correct the next time
        that file is loaded (see load_txt2_data())."""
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
            e_idx = location
            entry = self.current_data["entries"][e_idx]
            self._set_entry_item_label(item, entry, location)

    def selected_location(self):
        """The index of the row that is selected, or None."""
        item = self._current_entry_item
        return None if item is None else item.data(ENTRY_LOCATION_ROLE)

    def file_address(self):
        """The DAT address of the file on screen, or None."""
        if self.dat_start is None or self.offset is None:
            return None
        return self.dat_start + self.offset

    def file_state(self, chunk_index, file_index, dat_file, dat_start,
                   offset, size, id_val):
        """One file's parsed data and edit state, reading it if it has
        not been opened yet - the same cache load_txt2_data() fills."""
        key = (chunk_index, file_index)
        cached = self._file_state_cache.get(key)
        if cached is None:
            data = txt2.preview(dat_file, dat_start + offset, size=size,
                                id_val=id_val)
            originals = {}
            lengths = {}
            for loc, entry in enumerate(data.get("entries", [])):
                if entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF:
                    continue
                originals[loc] = entry["text"]
                if id_val != 3 or not entry.get("is_gap"):
                    continue
                try:
                    lengths[loc] = len(encode_text(entry["text"]))
                except TxtdPackError:
                    pass
            cached = {
                "data": data,
                "edited_locations": set(),
                "exported_locations": set(),
                "original_entry_lengths": lengths,
                "original_entry_texts": originals,
            }
            self._file_state_cache[key] = cached
        return cached

    def apply_import(self, chunk_index, file_index, dat_file, dat_start,
                     offset, size, id_val, address, texts):
        """Put imported text into one file, open or not. Returns
        (data, the locations whose text actually differed, whether it
        now has any edits, ids that named nothing in it)."""
        from formats.text import translation_io

        state = self.file_state(chunk_index, file_index, dat_file, dat_start,
                                offset, size, id_val)
        changed, missed = translation_io.apply_txt2(state["data"], address,
                                                    texts)
        originals = state["original_entry_texts"]
        for location in changed:
            entry = state["data"]["entries"][location]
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
        selected entry if it was one of them."""
        for location in changed:
            item = self._entry_items.get(location)
            if item is None:
                continue
            self._set_entry_item_label(
                item, self.current_data["entries"][location], location)
        item = self._current_entry_item
        location = None if item is None else item.data(ENTRY_LOCATION_ROLE)
        if location is None or location not in changed:
            return
        self._loading = True
        try:
            text = self.current_data["entries"][location]["text"]
            self.text_edit.setPlainText(text)
            self.preview.set_text(text)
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
        self._edited_locations = set()
        self._exported_locations = set()
        self._original_entry_lengths = {}
        self._original_entry_texts = {}

        self.tree_model.clear()
        self.text_edit.clear()
        self.text_edit.setReadOnly(True)
        self.status_label.setStyleSheet("color: gray;")
        self.status_label.setText("")