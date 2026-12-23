"""
GUI section listing every .BIN overlay file found alongside MAIN.EXE
(BIN/A00.BIN..A0L.BIN, CRD.BIN, DEMO.BIN, GAME.BIN, OPN.BIN, SOP.BIN,
START.BIN). Only SOP.BIN - the intro story-crawl overlay, see
formats/executable/sop_editor.py - has text to edit, on a tab of its own;
the others show their code only.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QStandardItem, QStandardItemModel, QBrush, QColor
from PyQt6.QtWidgets import (QTreeView, QWidget, QVBoxLayout, QSplitter, QLabel, QStackedWidget,
                             QTabWidget)

from formats.executable.bins_code_view import BinsCodeView
from formats.executable.sop_viewer import SopViewer
from formats.text.txtd_viewer import EDITED_ENTRY_COLOR, EXPORTED_ENTRY_COLOR
from gui.widgets import panel_title
from gui.i18n import tr as _tr

BIN_LOCATION_ROLE = Qt.ItemDataRole.UserRole + 1
TEXT, CODE = 0, 1           # the tabs


class BinsViewer(QWidget):
    content_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.sop_path = None
        self._overlays = []
        self._sop_item = None

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal)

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

        self.stack = QStackedWidget()
        self.placeholder = QLabel()
        self._intro = (
            _tr("Select SOP.BIN (the intro story text) to view or edit it.\n\n"
            "Select an overlay to read its decompiled C and see which assets it uses "
            "and what calls what. Overlays aren't editable.")
        )
        self.placeholder.setText(self._intro)
        self.placeholder.setWordWrap(True)
        self.placeholder.setStyleSheet("color: gray; padding: 16px;")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.sop_viewer = SopViewer()
        self.sop_viewer.content_changed.connect(self.content_changed.emit)
        self.sop_viewer.content_changed.connect(self._refresh_sop_item_color)

        self.code_view = BinsCodeView()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.sop_viewer, _tr("Text"))
        self.tabs.addTab(self.code_view, _tr("Code"))
        self.stack.addWidget(self.placeholder)
        self.stack.addWidget(self.tabs)

        splitter.addWidget(tree_panel)
        splitter.addWidget(self.stack)
        splitter.setSizes([350, 700])
        layout.addWidget(splitter)
        self.setLayout(layout)

        self.tree.selectionModel().selectionChanged.connect(self._on_tree_selection_changed)

    def set_font_source(self, cd_folder, glyph_top=None):
        """Point the SOP preview at the open disc's font page.

        glyph_top says where that build's dialogue grid starts - see
        MainWindow.preview_glyph_top()."""
        self.sop_viewer.preview.set_source(cd_folder, glyph_top)

    def load_overlays(self, overlays, sop_path, descriptions=None):
        """overlays: [{"name": str, "size": int}, ...] as found on the
        disc (see ISOHandler.bin_overlays). sop_path: extracted SOP.BIN
        path, or None if it wasn't found. descriptions: {filename: what
        it is} out of the open labels file, since an overlay called
        A0F.BIN says nothing on its own. Listed flat, matching how they
        actually sit loose in the disc's BIN/ folder - no synthetic
        grouping."""
        self.clear_cache()
        self._overlays = overlays
        self.sop_path = sop_path
        descriptions = descriptions or {}

        root = self.tree_model.invisibleRootItem()
        for o in sorted(overlays, key=lambda o: o["name"]):
            item = self._make_item(o, descriptions.get(o["name"].upper(), ""))
            if o["name"].upper() == "SOP.BIN":
                self._sop_item = item
            root.appendRow(item)

        if sop_path:
            self.sop_viewer.load_sop(sop_path)
        self._refresh_sop_item_color()

    def set_descriptions(self, descriptions):
        """Relabel the overlays already listed, from a labels file's
        "bins" section.

        Separate from load_overlays because loading a different labels
        file must not reload SOP.BIN along with it: the path it was read
        from belongs to whichever disc was open at the time, and that
        can be a temp directory that has since been cleaned up."""
        descriptions = descriptions or {}
        by_name = {o["name"]: o for o in self._overlays}
        root = self.tree_model.invisibleRootItem()
        for row in range(root.rowCount()):
            item = root.child(row)
            overlay = by_name.get(item.data(BIN_LOCATION_ROLE))
            if overlay is not None:
                item.setText(self._item_text(
                    overlay, descriptions.get(overlay["name"].upper(), "")))

    @staticmethod
    def _item_text(overlay, description=""):
        # The opaque filename is the identifier; the area/boss name is
        # the useful part.  Keep it immediately beside the name, with the
        # byte count deliberately secondary.
        label = overlay["name"] + (f" ({description})" if description else "")
        return _tr('{0} - {1} bytes').format(label, overlay['size'])

    @classmethod
    def _make_item(cls, overlay, description=""):
        item = QStandardItem(cls._item_text(overlay, description))
        item.setData(overlay["name"], BIN_LOCATION_ROLE)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        if overlay["name"].upper() != "SOP.BIN":
            item.setForeground(QBrush(QColor("gray")))
        return item

    def _on_tree_selection_changed(self):
        selected = self.tree.selectionModel().selectedIndexes()
        if not selected:
            return
        item = self.tree_model.itemFromIndex(selected[0])
        name = item.data(BIN_LOCATION_ROLE)
        if not name:
            return
        text = name.upper() == "SOP.BIN" and bool(self.sop_path)
        code = self._show_code(name)
        if not text and not code:
            self.placeholder.setText(_tr("There is no decompiled code for {0}.").format(name))
            self.stack.setCurrentWidget(self.placeholder)
            return
        self.tabs.setTabVisible(TEXT, text)
        self.tabs.setTabVisible(CODE, code)
        self.tabs.tabBar().setVisible(text and code)        # one page needs no tabs
        self.tabs.setCurrentIndex(TEXT if text else CODE)
        self.stack.setCurrentWidget(self.tabs)

    def _show_code(self, name):
        """The overlay's routines, when there is any C of them."""
        tag = name.rsplit('.', 1)[0].upper()
        if self.code_view.tag == tag and self.code_view.list.topLevelItemCount():
            return True
        return self.code_view.load(tag)

    def set_asset_labeler(self, function):
        """function(kind, number) -> a name or None, for the assets a routine uses."""
        self.code_view.labeler = function

    def _refresh_sop_item_color(self):
        """Colors SOP.BIN's own row in this tree - orange while it has
        pending edits, green once exported - mirroring how TXTD/TXT2
        files are colored in the main disc tree (see
        SopViewer.pending_state())."""
        if self._sop_item is None:
            return
        state = self.sop_viewer.pending_state()
        if state == "edited":
            self._sop_item.setForeground(QBrush(QColor(EDITED_ENTRY_COLOR)))
        elif state == "exported":
            self._sop_item.setForeground(QBrush(QColor(EXPORTED_ENTRY_COLOR)))
        else:
            self._sop_item.setData(None, Qt.ItemDataRole.ForegroundRole)

    def has_pending_edits(self):
        return self.sop_viewer.has_pending_edits()

    def pending_edits(self):
        return self.sop_viewer.pending_edits()

    def all_edits(self):
        return self.sop_viewer.all_edits()

    def pool_overflowing(self):
        return self.sop_viewer.pool_overflowing()

    def mark_exported(self):
        self.sop_viewer.mark_exported()
        self._refresh_sop_item_color()

    def clear_cache(self):
        self.sop_path = None
        self._overlays = []
        self._sop_item = None
        self.tree_model.clear()
        self.sop_viewer.clear_cache()
        self.placeholder.setText(self._intro)
        self.stack.setCurrentWidget(self.placeholder)
