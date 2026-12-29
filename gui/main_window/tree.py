"""The file tree down the left, and its context menu.
"""
from PyQt6.QtCore import QItemSelectionModel, QTimer, Qt
from PyQt6.QtGui import QStandardItemModel
from PyQt6.QtWidgets import QAbstractItemView, QMenu
from formats.images.texture_users_dialog import TextureUsersDialog
from formats.archive.idx_parser import LabelNameDelegate, row_label_data, area_index_of
from gui.i18n import tr as _tr
from gui.widgets import polygon_pick


class TreeMixin:
    """The file tree down the left, and its context menu.

    Mixed into MainWindow; every method here reaches the rest of
    the window through self.
    """

    def _filter_tree(self, text):
        """Hide every row whose own text doesn't contain `text`, folders
        included whenever something under them matches.

        Matches by plain substring against the row's displayed text,
        case-insensitive - which is deliberately the same text a rename
        writes, offset and all ("82F000-832F2C Tomba model.SMST" keeps
        its address after being named), so a search for either a name or
        a raw offset works today and keeps working after a rename,
        without needing two different matching rules.

        Rows are hidden in place with setRowHidden rather than through a
        filter proxy model: several other places read tree_view.model()
        expecting the real QStandardItemModel and its own row/column
        indices directly (_smst_candidates, on_tree_selection_changed,
        the labels code...), and a proxy would put a second index space
        between them and it for no benefit this search needs."""
        needle = text.strip().lower()
        model = self.tree_view.model()
        if model is None:
            return
        root = model.invisibleRootItem()

        def visit(item, parent_index, ancestor_matched):
            any_visible = False
            for row in range(item.rowCount()):
                child = item.child(row)
                child_index = model.index(row, 0, parent_index)
                self_matched = ancestor_matched or not needle or \
                    needle in child.text().lower()
                if child.hasChildren():
                    # A matching folder (an area, or an id-named group
                    # like AREA_0C's own name) shows everything under
                    # it, same as a matching leaf shows its own row.
                    matched = visit(child, child_index, self_matched) or self_matched
                else:
                    matched = self_matched
                self.tree_view.setRowHidden(row, parent_index, not matched)
                any_visible = any_visible or matched
            return any_visible

        visit(root, self.tree_view.rootIndex(), False)
        if needle:
            self.tree_view.expandAll()

    def _filter_dat_view(self, text):
        """The Data View's search: same matching rule as _filter_tree,
        simpler to apply since it has no folders - every row is a
        top-level one."""
        needle = text.strip().lower()
        model = self.dat_view.model()
        if model is None:
            return
        root = model.invisibleRootItem()
        for row in range(root.rowCount()):
            matched = not needle or needle in root.child(row).text().lower()
            self.dat_view.setRowHidden(row, self.dat_view.rootIndex(), not matched)

    def _open_from_dat_view(self, index):
        """A Data View row was double-clicked: show that same file in
        the Indexed View, which is what actually knows how to preview
        and edit each type - the Data View is a way to find a file by
        address, not a second copy of the viewer machinery."""
        item = self.dat_view.model().itemFromIndex(index)
        data = row_label_data(item) if item else None
        if not data:
            return
        self.reveal_address(data[2])

    def reveal_address(self, address, prefer=None):
        """Select the Indexed View row for a DAT address and open it.

        `prefer` is a (chunk, file) location: one address can be several
        areas' rows, and a caller standing in one area wants its own.
        Returns whether a row was found."""
        target = None
        if prefer is not None:
            target = getattr(self, "txtd_item_lookup", {}).get(tuple(prefer))
        if target is None:
            target = self.address_item.get(address)
        tree_model = self.tree_view.model()
        if target is None or tree_model is None:
            return False

        return self._reveal_idx_item(target)

    def reveal_texture_clut(self, chunk, x, y, address, colours):
        """Select the actual .VRAM row, including when revisiting the same area."""
        model = self.tree_view.model()
        if model is None:
            return
        for i in range(model.rowCount()):
            area = model.item(i)
            for j in range(area.rowCount()):
                item = area.child(j)
                data = item.data(Qt.ItemDataRole.UserRole)
                if not isinstance(data, (tuple, list)) or tuple(data[:2]) != ('vram_uncompressed', chunk):
                    continue
                already_selected = self.tree_view.selectionModel().isSelected(item.index())
                if not self._reveal_idx_item(item):
                    return
                if already_selected:
                    self.on_tree_selection_changed()
                if self.widgets_area.currentWidget() == self.vram_viewer:
                    self.vram_viewer.show_texture_clut(x, y, address, colours)
                return

    def _user_row(self, user):
        """The Indexed View row of a file that draws a texture, in the area it draws it in if it is there."""
        rows = self.address_rows.get(user.address, ())
        return next((r for r in rows if self._area_chunk_index(r) == user.chunk), rows[0] if rows else None)

    def show_texture_users(self, users):
        """The files drawing a texel of the IMG view: a list to go from, or straight there when it is one."""
        if getattr(self, "_users_dialog", None) is not None:
            self._users_dialog.close()
        files = {}
        for user in users:
            if self._user_row(user) is not None:
                files.setdefault(user.address, []).append(user)
        if not files:
            return
        if len(files) == 1 and len(users) == 1:
            self.reveal_texture_user(users[0])
            return
        names, listed = self._area_names(), []
        for own in files.values():
            row = self._user_row(own[0])
            listed.append((f"{names.get(self._area_chunk_index(row), '')} · {row.text()}", row.icon(), own))
        dialog = self._users_dialog = TextureUsersDialog(listed, self)
        dialog.chosen.connect(self.reveal_texture_user)
        dialog.destroyed.connect(lambda _=None, d=dialog: self._users_dialog_gone(d))
        dialog.show()

    def _users_dialog_gone(self, dialog):
        if getattr(self, "_users_dialog", None) is dialog:
            self._users_dialog = None

    def reveal_texture_user(self, user):
        """Open a file in the Indexed View with the part of it that draws a texture picked, as if clicked."""
        row = self._user_row(user)
        if row is None or not self._reveal_idx_item(row):
            return
        shown = self.widgets_area.currentWidget()
        if shown is not self.widgets.get(user.kind):
            return
        if user.kind == "SPRT":
            self.sprt_viewer.select_piece(*user.ref)
        elif user.kind == "BGMP":
            self.bgmp_viewer.select_tile(*user.ref)
        else:
            viewer = self.mdat_viewer if user.kind == "MDAT" else self.smst_viewer
            if user.kind == "MDAT":
                self.mdat_tabs.setCurrentWidget(self.mdat_panel)
            elif user.owner in viewer.hidden_groups:
                self.smst_panel._show_all()
            viewer.select(polygon=user.ref)
            # After the layout: a view shown for the first time has no size yet.
            QTimer.singleShot(0, lambda: polygon_pick.look_at(viewer, user.ref))

    def _reveal_idx_item(self, target):
        target_index = self.tree_view.model().indexFromItem(target)
        if not target_index.isValid():
            return False

        self.tree_search.clear()      # fires _filter_tree("") - unhides everything
        walked = target_index.parent()
        while walked.isValid():
            self.tree_view.expand(walked)
            walked = walked.parent()

        self.main_tabs.setCurrentWidget(self.splitter)
        self.tree_view.selectionModel().setCurrentIndex(
            target_index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows)
        self.tree_view.scrollTo(target_index)
        return True

    def _show_txtd_entry(self, area, address, master, entry):
        """Open a TXTD file in the Indexed View on one entry - the
        Dialogues tab's button for the line being spoken."""
        prefer = next((tuple(l) for l in self.address_locations.get(address, ())
                       if tuple(l)[0] == area), None)
        if not self.reveal_address(address, prefer):
            return
        QTimer.singleShot(
            0, lambda: self.txtd_viewer.select_entry(master, entry))

    def count_items(self, item):
        count = 0
        for i in range(item.rowCount()):
            child = item.child(i)
            if child.hasChildren():
                count += self.count_items(child)
            else:
                count += 1
        return count

    def update_folder_name(self, item):
        if item.hasChildren():
            count = self.count_items(item)
            item.setText(f"{item.text()} ({count})")

    def tuplify(self, item):
        dat_id = item >> 24
        dat_ptr = item & 0x00FFFFFF
        return (dat_id, dat_ptr)

    def setup_tree_view(self):
        self.tree_view.setModel(QStandardItemModel())
        self.tree_view.setHeaderHidden(False)
        # Renaming a row edits only the name part of it - the address and
        # the type aren't anyone's to change (see LabelNameDelegate).
        self.tree_view.setItemDelegate(LabelNameDelegate(self.rename_row, self))
        # F2 only. Qt's default triggers include DoubleClicked and
        # SelectedClicked, and this tree is browsed by clicking - double
        # click is how a folder opens and how a file gets looked at, so
        # either of those would put a text box where the user wanted the
        # thing they clicked on. Right-click offers Rename as well, since
        # a keyboard shortcut on its own is undiscoverable.
        self.tree_view.setEditTriggers(
            QAbstractItemView.EditTrigger.EditKeyPressed)
        self.install_file_menu(self.tree_view)

    def install_file_menu(self, view):
        """Give a view the right-click menu for a file row.

        Both views get the same one. They are two ways of listing the
        same disc - one row per area that reaches a file, or one row per
        file - and a file's bytes are the file's bytes whichever way you
        arrived at them."""
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(
            lambda position, which=view: self._file_context_menu(which, position))

    def _file_context_menu(self, view, position):
        """Rename, export, replace and swap, for whatever was clicked."""
        index = view.indexAt(position)
        if not index.isValid():
            return
        item = view.model().itemFromIndex(index)
        if item is None:
            return

        menu = QMenu(self)
        renameable = bool(item.flags() & Qt.ItemFlag.ItemIsEditable)
        rename = menu.addAction(_tr("Rename\tF2"))
        rename.setEnabled(renameable)
        rename.triggered.connect(lambda _checked=False: view.edit(index))
        if not renameable:
            rename.setToolTip(
                _tr("Only AREA folders and the files in them carry names"))

        area_item = item
        while area_item.parent() is not None:
            area_item = area_item.parent()
        npc_chunk = area_index_of(area_item)
        if npc_chunk is None:
            location = item.data(Qt.ItemDataRole.UserRole + 2)
            npc_chunk = location[0] if location else None
        if npc_chunk is not None and 4 <= npc_chunk < 26:
            row = row_label_data(item)
            if area_index_of(item) is not None or (row and row[1] == 'SMST'):
                menu.addSeparator()
                npcs = menu.addAction(_tr('NPC models / Import NPC…'))
                preferred = self._entry_bytes(item) if row and row[1] == 'SMST' else None
                npcs.triggered.connect(
                    lambda _checked=False, chunk=npc_chunk, data=preferred:
                    self.open_npc_catalogue(chunk, preferred_data=data))

        if item.data(Qt.ItemDataRole.UserRole):
            menu.addSeparator()
            export = menu.addAction(_tr("Export File..."))
            export.triggered.connect(
                lambda _checked=False: self.export_selected_bytes(item))
            entry = self._entry_of(item)
            if entry is not None:
                replace = menu.addAction(_tr("Replace File..."))
                replace.setToolTip(
                    _tr("Put the bytes of a file from disk here. Staged like a "
                    "text edit - exporting rebuilds the DAT and IDX around "
                    "whatever size it is."))
                replace.triggered.connect(
                    lambda _checked=False: self.import_selected_bytes(item))
                swap = menu.addAction(_tr("Swap With..."))
                swap.setToolTip(
                    _tr("Put another entry of the same type here - one model "
                    "where another was."))
                swap.triggered.connect(
                    lambda _checked=False: self.swap_selected_bytes(item))
                if entry["key"] in self.pending_file_edits:
                    revert = menu.addAction(_tr("Undo Replacement"))
                    revert.triggered.connect(
                        lambda _checked=False: self._revert_file_edit(item))

        menu.exec(view.viewport().mapToGlobal(position))
