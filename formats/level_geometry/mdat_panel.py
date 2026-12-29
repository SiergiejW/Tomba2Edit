"""The list beside a level's 3D view: the drawmap's entries and the polygons in each.

The selection is outlined in yellow in the 3D view. A selected polygon also shows its palette and
its texture page with its UVs marked.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from psx import vram as psx_vram
from gui.widgets.texture_panel import TexturePanel
from gui.i18n import tr as _tr, N_

COLUMNS = [N_("Item"), N_("Cell"), N_("Tris"), N_("Quads"), N_("Size"), N_("Page"), N_("CLUT"), N_("Address")]

# Contents of a row's UserRole: ("entry", index) or ("polygon", index).
ROLE = Qt.ItemDataRole.UserRole

# PSX draw modes, by the record's type byte. Only the modes used on the disc have names; others are
# shown as numbers.
BLEND_NAMES = {0: "half", 1: "add", 2: "subtract", 3: "quarter"}


class MDATPanel(QWidget):
    """Entry list, selection details and the 3D view, side by side."""

    def __init__(self, viewer, parent=None):
        super().__init__(parent)
        self.viewer = viewer
        self.stage_edit = None
        self._syncing = False

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels([_tr(c) for c in COLUMNS])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setRootIsDecorated(True)
        self.tree.itemSelectionChanged.connect(self._on_selection)
        self.tree.itemExpanded.connect(self._on_expanded)

        self.summary = QLabel(_tr("No MDAT loaded"), self)
        self.summary.setWordWrap(True)

        self.details = QLabel(_tr("Ctrl+click a polygon in the view, or pick one " "from the list."), self)
        self.details.setWordWrap(True)
        self.details.setMinimumHeight(78)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.texture = TexturePanel(viewer, stem=self._stem, parent=self)

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.summary)
        left_layout.addWidget(self.tree, 1)
        left_layout.addWidget(self.details)
        # The handle above the texture drags, so its page can be as tall as it needs to be.
        column = QSplitter(Qt.Orientation.Vertical, self)
        column.addWidget(left)
        column.addWidget(self.texture)
        column.setChildrenCollapsible(False)
        column.setStretchFactor(0, 1)
        column.setStretchFactor(1, 0)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(column)
        splitter.addWidget(self.viewer)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 780])

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        viewer.selection_changed.connect(self._on_viewer_selection)
        from gui.dialogs.geometry_exchange import install_exchange

        install_exchange(self, "MDAT")

    def refresh_if_showing(self, address, blob):
        if not self.viewer.source or self.viewer.source[1] != address or self.viewer.blob == blob:
            return False
        self.viewer.show_blob(blob)
        self.populate()
        return True

    def apply_geometry(self, result):
        self.viewer.show_blob(result.data)
        self.populate()
        self.stage_edit(result.data, _tr("Blender MDAT geometry"))
        if getattr(self, "stage_mask", None):
            self.stage_mask(result.new_cells)
        self.details.setText(result.note + _tr(" Staged; export the disc/files to save."))

    # --- filling ------------------------------------------------------

    def populate(self):
        """Rebuild from whatever the viewer has loaded."""
        self._syncing = True
        self.tree.clear()
        model = self.viewer.model_data or {}
        entries = model.get("entries") or ()
        polygons = model.get("polygons") or ()
        rows, columns = model.get("drawmap") or (0, 0)
        self.summary.setText(
            _tr(
                'Drawmap {0} x {1} cells, {2} in all, {3} of them pointing at an entry.\n{4} triangles and {5} quads - {6} polygons, {7} drawn triangles.'
            ).format(
                columns,
                rows,
                rows * columns,
                len(entries),
                model.get('tri_count', 0),
                model.get('quad_count', 0),
                len(polygons),
                len(model.get('faces') or ()),
            )
        )

        for entry in entries:
            item = QTreeWidgetItem(self.tree)
            item.setText(0, _tr('Entry {0}').format(entry['index']))
            item.setText(1, f"{entry['cell']}  ({entry['col']}, {entry['row']})")
            item.setText(2, str(entry["tris"]))
            item.setText(3, str(entry["quads"]))
            item.setText(4, str(entry["size"]))
            span = polygons[entry["first_polygon"] : entry["first_polygon"] + entry["polygon_count"]]
            item.setText(5, _distinct(p["page"] for p in span))
            item.setText(6, _distinct(f"0x{p['clut']:06X}" for p in span))
            item.setText(7, f"0x{entry['address']:X}")
            item.setData(0, ROLE, ("entry", entry["index"]))
            if entry["polygon_count"]:
                item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        for column in range(len(COLUMNS)):
            self.tree.resizeColumnToContents(column)
        self._syncing = False
        self._show_details(None, None)

    def _on_expanded(self, item):
        """Fill an entry's polygons the first time it is opened. A level
        has thousands of them and only a handful are ever looked at."""
        if item.childCount() or item.data(0, ROLE) is None:
            return
        kind, index = item.data(0, ROLE)
        if kind != "entry":
            return
        model = self.viewer.model_data or {}
        entry = (model.get("entries") or ())[index]
        polygons = model.get("polygons") or ()
        self._syncing = True
        for i in range(entry["first_polygon"], entry["first_polygon"] + entry["polygon_count"]):
            polygon = polygons[i]
            child = QTreeWidgetItem(item)
            child.setText(0, f"{polygon['kind']} {polygon['slot']}")
            child.setText(4, "36" if polygon["kind"] == "tri" else "44")
            child.setText(5, str(polygon["page"]))
            child.setText(6, f"0x{polygon['clut']:06X}")
            child.setText(7, f"0x{polygon['address']:X}")
            child.setData(0, ROLE, ("polygon", i))
        self._syncing = False
        self.tree.resizeColumnToContents(0)

    # --- selection ----------------------------------------------------

    def _on_selection(self):
        if self._syncing:
            return
        items = self.tree.selectedItems()
        if not items:
            self.viewer.select()
            return
        data = items[0].data(0, ROLE)
        if data is None:
            return
        kind, index = data
        if kind == "entry":
            self.viewer.select(entry=index)
            self._print_entry(index)
        else:
            self.viewer.select(polygon=index)
            line = self.viewer.describe_selection()
            print(f"selected: {line}" if line else "selected: nothing")

    def _print_entry(self, index):
        """Name a drawmap entry by its cell and its address."""
        entries = (self.viewer.model_data or {}).get("entries") or ()
        if index is None or index >= len(entries):
            return
        e = entries[index]
        print(
            f"selected: MDAT entry {e['index']} @ 0x{e['address']:X}  "
            f"cell {e['cell']} (col {e['col']}, row {e['row']})  "
            f"pointer {e['pointer']} -> +0x{e['offset']:X}  "
            f"{e['tris']} tris  {e['quads']} quads  {e['size']} bytes"
        )

    def _on_viewer_selection(self, entry, polygon):
        """Follow a pick made in the 3D view."""
        self._show_details(entry, polygon)
        if self._syncing:
            return
        self._syncing = True
        try:
            item = self._entry_item(entry)
            if item is not None and polygon is not None:
                item.setExpanded(True)
                self._on_expanded(item)
                for row in range(item.childCount()):
                    child = item.child(row)
                    if child.data(0, ROLE) == ("polygon", polygon):
                        item = child
                        break
            self.tree.clearSelection()
            if item is not None:
                item.setSelected(True)
                self.tree.scrollToItem(item)
        finally:
            self._syncing = False

    def _entry_item(self, entry):
        if entry is None:
            return None
        for row in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(row)
            if item.data(0, ROLE) == ("entry", entry):
                return item
        return None

    # --- what the selection is drawn with ------------------------------

    def _show_details(self, entry_index, polygon_index):
        model = self.viewer.model_data or {}
        entries = model.get("entries") or ()
        polygons = model.get("polygons") or ()
        if polygon_index is not None and polygon_index < len(polygons):
            polygon = polygons[polygon_index]
            entry = entries[polygon["entry"]]
            x, y = psx_vram.clut_address_xy(polygon["clut"])
            self.details.setText(
                _tr(
                    '<b>{0} {1}</b> of entry {2} (cell {3}, col {4}, row {5})<br>record at <b>0x{6:X}</b>, draw type {7} ({8}, {9})<br>texture page <b>{10}</b>, CLUT <b>0x{11:06X}</b> at ({12}, {13})<br>UVs '
                ).format(
                    polygon['kind'],
                    polygon['slot'],
                    entry['index'],
                    entry['cell'],
                    entry['col'],
                    entry['row'],
                    polygon['address'],
                    polygon['type'],
                    'semi-transparent' if polygon['transparent'] else 'opaque',
                    BLEND_NAMES.get(polygon['blend'], polygon['blend']),
                    polygon['page'],
                    polygon['clut'],
                    x,
                    y,
                )
                + ", ".join(f"({u},{v})" for u, v in polygon["texels"])
            )
            self._show_texture(polygon)
            return
        if entry_index is not None and entry_index < len(entries):
            entry = entries[entry_index]
            self.details.setText(
                _tr(
                    '<b>Entry {0}</b> - cell {1} (col {2}, row {3}), pointer {4} -> +0x{5:X}<br>{6} triangles and {7} quads, {8} bytes at <b>0x{9:X}</b>'
                ).format(
                    entry['index'],
                    entry['cell'],
                    entry['col'],
                    entry['row'],
                    entry['pointer'],
                    entry['offset'],
                    entry['tris'],
                    entry['quads'],
                    entry['size'],
                    entry['address'],
                )
            )
        else:
            self.details.setText(_tr("Ctrl+click a polygon in the view, or pick " "one from the list."))
        self._show_texture(None)

    # The texture preview itself is gui/widgets/texture_panel.py, shared
    # with the SMST view - see its header.

    def _show_texture(self, polygon):
        self.texture.show_polygon(polygon)

    def _stem(self, polygon):
        """File name for an exported page or GIF: the drawmap entry the polygon belongs to."""
        entry = (self.viewer.model_data["entries"])[polygon["entry"]]
        return (
            f"page{polygon['page']}_clut{polygon['clut']:06X}"
            f"_entry{entry['index']}_{polygon['kind']}{polygon['slot']}"
        )


def _distinct(values):
    """"9" for one value, "3 x" for several. An entry usually uses one page and one palette."""
    seen = sorted({str(v) for v in values})
    if not seen:
        return ""
    return seen[0] if len(seen) == 1 else f"{len(seen)} x"
