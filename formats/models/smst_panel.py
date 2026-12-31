"""The part list beside the SMST view."""

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from formats.models import smst_edit
from formats.models.smst_viewer import BLEND_NAMES, SMSTViewer
from game import labels
from game.objects import placement
from gui.i18n import tr as _tr
from gui.widgets.row_hover import whole_rows
from gui.widgets.texture_panel import TexturePanel
from psx import vram as psx_vram

# The columns of the part table with the user's name and the checkbox that shows or hides a part.
# The name is first and the part number is next to it.
NAME_COLUMN = 0
PART_COLUMN = 1


class SMSTPanel(QWidget):
    """Part list beside the 3D view.

    The file has no names for parts, so the columns show what can be measured: number of polygons,
    size, and offset in the blob. Unticking a row hides the part and selecting it draws a line around
    it, which is how to find out what it is.
    """

    def __init__(self, viewer: SMSTViewer, parent=None):
        super().__init__(parent)
        self.viewer = viewer
        self._filling = False

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            [_tr("Name"), _tr("Part"), _tr("Tris"), _tr("Quads"), _tr("Size"), _tr("Offset"), _tr("Extent")]
        )
        self.table.setToolTip(
            _tr(
                "Double-click a Name to rename the part.\n\nNames are stored for the file's "
                "contents and not for its id, so a model used in several areas is named once - "
                "see game/objects/placement.py. The Level Editor uses the same names."
            )
        )
        whole_rows(self.table)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # Double-click (or F2) to rename a part - NoEditTriggers here
        # left the tooltip's own instructions unreachable: nothing could
        # ever open the Name column's editor. Only that column is
        # actually editable (see populate_table), so this doesn't open
        # the Part column's checkbox cell up to being retyped too.
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._part_menu)
        self.viewer.selection_changed.connect(self._on_viewer_pick)
        self.table.installEventFilter(self)
        # Set by MainWindow to stage the rebuilt blob as a file edit. If it is None, paste shows a
        # message that nothing was saved.
        self.stage_edit = None
        from gui.dialogs.geometry_exchange import install_exchange

        install_exchange(self, "SMST")
        # The disc's CD folder, set by MainWindow. The IMG and IDX are needed to find free space for
        # a texture.
        self.cd_folder = None
        # Called after the migration dialog has written the IMG, so that MainWindow includes it in
        # the export.
        self.img_written = None

        # Both change only which parts are visible, and are off when they would do nothing.
        self.show_all = QPushButton(_tr("Show all"), self)
        self.show_all.clicked.connect(self._show_all)
        self.isolate = QPushButton(_tr("Isolate selected"), self)
        self.isolate.clicked.connect(self._isolate_selected)
        self.migrate = QPushButton(_tr("Textures..."), self)
        self.migrate.setToolTip(
            _tr(
                "Shows where this model's textures are stored and whether other areas can use "
                "them.\n\nA model with textures in one level's own IMG chunk is drawn wrong in "
                "other areas. This copies the missing textures to the resident chunk and updates "
                "the model's UVs."
            )
        )
        self.migrate.clicked.connect(self._open_migrate)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.show_all)
        buttons.addWidget(self.isolate)
        buttons.addWidget(self.migrate)

        self.details = QLabel(_tr("Click a polygon in the view."), self)
        self.details.setWordWrap(True)
        self.details.setMinimumHeight(66)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        # The same texture view the MDAT panel has - palette strip, the
        # page with this polygon's UVs ringed on it, and the two exports.
        self.texture = TexturePanel(viewer, stem=self._stem, parent=self)

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.table, 1)
        left_layout.addLayout(buttons)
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
        splitter.setSizes([300, 800])

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    def eventFilter(self, target, event):
        """F frames the part whose row was just clicked, instead of looking for a name with an F."""
        if (
            target is self.table
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_F
            and not event.modifiers()
        ):
            if not event.isAutoRepeat():
                self.viewer.frame_selection()
            return True
        return super().eventFilter(target, event)

    def populate_table(self):
        self._filling = True
        groups = self.viewer.groups
        # A column that fits its contents measures every row again for each item that is set.
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.setRowCount(len(groups))
        for row, group in enumerate(groups):
            part = QTableWidgetItem(f"{group.index}" + ("  (empty)" if group.empty else ""))
            # Checkable but not editable: a double-click shows or hides the part (see
            # _on_item_changed). Only the Name column can be edited.
            part.setFlags((part.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
            part.setCheckState(Qt.CheckState.Checked)
            part.setData(Qt.ItemDataRole.UserRole, group.index)
            self.table.setItem(row, PART_COLUMN, part)
            named = QTableWidgetItem(self._name_of(group.index))
            named.setFlags(named.flags() | Qt.ItemFlag.ItemIsEditable)
            named.setData(Qt.ItemDataRole.UserRole, group.index)
            self.table.setItem(row, NAME_COLUMN, named)
            self.table.setItem(row, 2, QTableWidgetItem(str(group.tris)))
            self.table.setItem(row, 3, QTableWidgetItem(str(group.quads)))
            self.table.setItem(row, 4, QTableWidgetItem(str(group.size)))
            self.table.setItem(row, 5, QTableWidgetItem(f"0x{group.offset:X}"))
            if group.bounds:
                x0, x1, y0, y1, z0, z1 = group.bounds
                extent = f"{x1 - x0} x {y1 - y0} x {z1 - z0}"
            else:
                extent = "-"
            self.table.setItem(row, 6, QTableWidgetItem(extent))
            for column in range(2, 7):  # read from the file
                cell = self.table.item(row, column)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._filling = False
        self.table.clearSelection()
        self.viewer.set_hidden_groups(())
        self.viewer.set_highlighted_group(None)
        self._show_polygon(None)
        self._update_buttons()

    def _on_item_changed(self, item):
        if self._filling:
            return
        if item.column() == NAME_COLUMN:
            self._rename(item.data(Qt.ItemDataRole.UserRole), item.text())
            return
        if item.column() != PART_COLUMN:
            return
        self.viewer.set_group_hidden(
            item.data(Qt.ItemDataRole.UserRole), item.checkState() != Qt.CheckState.Checked
        )
        self._update_buttons()

    def _update_buttons(self):
        hidden, part = self.viewer.hidden_groups, self.viewer.highlighted_group
        others = {group.index for group in self.viewer.groups} - {part}
        self.show_all.setEnabled(bool(hidden))
        self.isolate.setEnabled(part is not None and hidden != others)

    def _content(self):
        """The identity of the model on screen: a hash of its bytes, used as the key for part names.
        Empty when no model is loaded or it has no source bytes.
        """
        blob = getattr(self.viewer, "blob", None)
        return labels.content_key(blob) if blob else ""

    def _name_of(self, group):
        content = self._content()
        if not content:
            return ""
        return placement.model_name(placement.load_model_names(), content, group)

    def _rename(self, group, text):
        """Write one part's name out, or clear it."""
        content = self._content()
        if not content or group is None:
            return
        names = placement.load_model_names()
        key = placement.name_key(content, group)
        text = (text or "").strip()
        if text:
            names[key] = text
        else:
            names.pop(key, None)
        placement.save_model_names(names)

    def _on_selection_changed(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.viewer.set_highlighted_group(None)
            self._update_buttons()
            return
        item = self.table.item(rows[0].row(), PART_COLUMN)
        index = item.data(Qt.ItemDataRole.UserRole)
        self.viewer.set_highlighted_group(index)
        self._update_buttons()
        polygon = self.viewer.picked_polygon()
        if polygon is not None and polygon["group"] != index:
            self.viewer.drop_polygon()
            self._show_polygon(None)
        if not self._filling:
            print(f"selected: {self._describe_group(index)}")

    def _part_label(self, index):
        """ "part 3", or "part 3 (\"Left Leg\")" once it has a name. Used by every message and menu."""
        name = self._name_of(index)
        return _tr('part {0} ("{1}")').format(index, name) if name else _tr('part {0}').format(index)

    def _describe_group(self, index):
        """One addressable line for a part: where it starts in the DAT,
        and what it holds."""
        model = self.viewer.model_data
        if not model:
            return _tr('SMST group {0}').format(index)
        group = model["groups"][index]
        return _tr('SMST @ 0x{0:X}  {1} @ 0x{2:X} (+0x{3:X})  {4} tris  {5} quads  size 0x{6:X}').format(
            model['address'],
            self._part_label(index),
            model['address'] + group.offset,
            group.offset,
            group.tris,
            group.quads,
            group.size,
        )

    # --- copy and paste a part ----------------------------------------

    def _part_menu(self, position):
        """Right-click a part to copy it or to paste over it.

        The clipboard is shared by the module, so a part can be pasted into another model.
        """
        row = self.table.rowAt(position.y())
        if row < 0 or not self.viewer.blob:
            return
        index = self.table.item(row, PART_COLUMN).data(Qt.ItemDataRole.UserRole)
        label = self._part_label(index)
        menu = QMenu(self)
        copy = menu.addAction(_tr('Copy {0}').format(label))
        copy.triggered.connect(lambda: self._copy_part(index))
        clip = smst_edit.clipboard()
        if clip is None:
            paste = menu.addAction(_tr("Paste over this part"))
            paste.setEnabled(False)
        else:
            clip_name = f'"{clip["name"]}", ' if clip.get("name") else ""
            paste = menu.addAction(
                _tr('Paste the copied part ({0}{1} tris, {2} quads) over {3}').format(
                    clip_name, clip['tris'], clip['quads'], label
                )
            )
            paste.triggered.connect(lambda: self._paste_part(index))
        menu.addSeparator()
        clear = menu.addAction(_tr('Clear {0} (make it empty)').format(label))
        clear.setEnabled(not self.viewer.groups[index].empty if index < len(self.viewer.groups) else False)
        clear.triggered.connect(lambda: self._clear_part(index))
        menu.exec(self.table.viewport().mapToGlobal(position))

    def _open_migrate(self):
        """Plan a texture migration for the whole model."""
        from formats.models.migrate_dialog import MigrateDialog

        if not self.viewer.blob:
            return
        folder = self.cd_folder
        if not folder:
            QMessageBox.information(
                self,
                _tr("No disc open"),
                _tr(
                    "The IMG and IDX are needed to find free space for the textures. Open a disc "
                    "first."
                ),
            )
            return
        if not self.viewer.vram_raw_bytes:
            QMessageBox.information(
                self,
                _tr("No VRAM"),
                _tr("This model has no VRAM loaded, so its textures cannot be read."),
            )
            return
        dialog = MigrateDialog(
            self.viewer.blob, self.viewer.vram_raw_bytes, folder, self.viewer.export_name or "model", self
        )
        if dialog.exec() and dialog.new_blob is not None:
            self._apply_edit(
                dialog.new_blob,
                _tr("the model now uses the migrated textures."),
                _tr("Textures migrated"),
                _tr("migrated the model's textures"),
            )
            # The dialog wrote TOMBA2.IMG and TOMBA2.IDX, and an export
            # has to be told or it ships the original IMG beside the
            # rewritten IDX - see MainWindow.img_dirty.
            if self.img_written is not None:
                self.img_written()

    def _copy_part(self, index):
        try:
            clip = smst_edit.copy_group(self.viewer.blob, index)
        except Exception as e:
            QMessageBox.critical(self, _tr("Copy failed"), str(e))
            return
        model = self.viewer.model_data
        name = self._name_of(index)
        clip["name"] = name
        clip["from"] = f"SMST @ 0x{model['address']:X} {self._part_label(index)}"
        smst_edit.set_clipboard(clip)
        print(
            f"copied: {clip['from']}  {clip['tris']} tris  "
            f"{clip['quads']} quads  {len(clip['bytes'])} bytes"
        )

    def _paste_part(self, index):
        clip = smst_edit.clipboard()
        if clip is None or not self.viewer.blob:
            return
        try:
            blob, note = smst_edit.paste_group(self.viewer.blob, index, clip)
        except Exception as e:
            QMessageBox.critical(self, _tr("Paste failed"), str(e))
            return
        label = self._part_label(index)
        self._apply_edit(
            blob,
            note,
            _tr('Pasted over {0}').format(label),
            _tr('pasted a part over {0}').format(label),
            extra=f"{clip['from']} -> {label}. ",
        )

    def _clear_part(self, index):
        if not self.viewer.blob:
            return
        try:
            blob, note = smst_edit.clear_group(self.viewer.blob, index)
        except Exception as e:
            QMessageBox.critical(self, _tr("Clear failed"), str(e))
            return
        label = self._part_label(index)
        self._apply_edit(blob, note, _tr('Cleared {0}').format(label), _tr('cleared {0}').format(label))

    def _refresh_view(self, blob):
        """Show `blob` and update the part list, for an edit made here or elsewhere
        (refresh_if_showing()). Hidden parts stay hidden.
        """
        hidden = set(self.viewer.hidden_groups)
        if not self.viewer.show_blob(blob):
            return False
        self.populate_table()
        if hidden:
            self._set_checks(
                lambda row: self.table.item(row, PART_COLUMN).data(Qt.ItemDataRole.UserRole) not in hidden
            )
        return True

    def refresh_if_showing(self, address, blob):
        """Redraw if this tab has the model at `address` open and is not showing `blob` already.

        MainWindow calls this after every staged edit, so changes made outside this tab show up too.
        """
        model = self.viewer.model_data
        if not model or model.get("address") != address:
            return False
        if self.viewer.blob == blob:
            return False
        return self._refresh_view(blob)

    def _apply_edit(self, blob, note, heading, label, extra=""):
        """Show the rebuilt model, refresh the list and stage the bytes.

        There is no confirmation dialog, because the disc does not change until the ISO or the files
        are saved.
        """
        if not self._refresh_view(blob):
            QMessageBox.critical(
                self, _tr("Edit failed"), _tr("The rebuilt model could not be read, so nothing "
                                              "was changed.")
            )
            return
        if self.stage_edit is not None:
            self.stage_edit(blob, label)
            staged = _tr("staged - save the ISO or the files to keep it")
        else:
            staged = _tr("NOT staged: this SMST wasn't opened from a disc row, so the change is "
                         "only visible here")
        print(f"{label}: {extra}{note} ({staged})")
        self.details.setText(_tr('<b>{0}</b><br>{1}<br><i>{2}</i>').format(heading, note, staged))

    def _stem(self, polygon):
        """File name for an exported page or GIF: the part the polygon belongs to."""
        return (
            f"page{polygon['page']}_clut{polygon['clut']:06X}"
            f"_group{polygon['group']}_{polygon['kind']}{polygon['slot']}"
        )

    def _on_viewer_pick(self, group, polygon_index):
        """After a pick in the 3D view, select the row of that part. It is not printed again,
        because the viewer already did that.
        """
        self._show_polygon(polygon_index)
        if group is None:
            self.table.clearSelection()
            return
        self._filling = True
        for row in range(self.table.rowCount()):
            item = self.table.item(row, PART_COLUMN)
            if item.data(Qt.ItemDataRole.UserRole) == group:
                self.table.selectRow(row)
                break
        self._filling = False

    def select_part(self, index):
        """Mark one part in the list and the view."""
        for row in range(self.table.rowCount()):
            if self.table.item(row, PART_COLUMN).data(Qt.ItemDataRole.UserRole) == index:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, PART_COLUMN))
                return

    def _show_polygon(self, index):
        """Spell out what a picked polygon is, and show its texture."""
        polygons = self.viewer.polygons
        if index is None or index >= len(polygons):
            self.details.setText(_tr("Click a polygon in the view."))
            self.texture.show_polygon(None)
            return
        polygon = polygons[index]
        model = self.viewer.model_data
        x, y = psx_vram.clut_address_xy(polygon["clut"])
        self.details.setText(
            _tr(
                '<b>{0} {1}</b> of {2}<br>packet at <b>0x{3:X}</b>, draw type {4} ({5}, {6})<br>texture page <b>{7}</b>, CLUT <b>0x{8:06X}</b> at ({9}, {10})<br>UVs '
            ).format(
                polygon['kind'],
                polygon['slot'],
                self._part_label(polygon['group']),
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
        self.texture.show_polygon(polygon)

    def _show_all(self):
        """Tick every part. The selection stays."""
        self._set_checks(lambda _row: True)

    def _isolate_selected(self):
        rows = {index.row() for index in self.table.selectionModel().selectedRows()}
        if not rows:
            return
        self._set_checks(lambda row: row in rows)

    def _set_checks(self, keep):
        self._filling = True
        hidden = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, PART_COLUMN)
            visible = keep(row)
            item.setCheckState(Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)
            if not visible:
                hidden.add(item.data(Qt.ItemDataRole.UserRole))
        self._filling = False
        self.viewer.set_hidden_groups(hidden)
        self._update_buttons()
