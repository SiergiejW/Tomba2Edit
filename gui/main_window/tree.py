"""The file tree down the left, and its context menu."""

from PyQt6.QtCore import QItemSelectionModel, QTimer, Qt
from PyQt6.QtGui import QStandardItemModel
from PyQt6.QtWidgets import QAbstractItemView, QMenu
from formats.textures.texture_users_dialog import TextureUsersDialog
from game.builds import game_build
from formats.archive.idx_parser import LabelNameDelegate, row_label_data, area_index_of
from gui.i18n import tr as _tr
from gui.widgets import polygon_pick


class TreeMixin:
    """The file tree on the left, and its context menu.

    Mixed into MainWindow and uses its attributes through self.
    """

    def _filter_tree(self, text):
        """Hide every row whose text does not contain `text`; a folder stays if something in it
        matches.

        It searches the shown text, ignoring case, and that has both the name and the address
        ("82F000-832F2C Tomba model.SMST").

        Rows are hidden with setRowHidden and not with a filter model, because other code uses the
        tree's own model and indexes.
        """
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
                self_matched = ancestor_matched or not needle or needle in child.text().lower()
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
        """A Data View row was double-clicked: show the same file in the Indexed View, which has the
        previews and editors for each type.
        """
        item = self.dat_view.model().itemFromIndex(index)
        data = row_label_data(item) if item else None
        if not data:
            return
        self.reveal_address(data[2])

    def reveal_address(self, address, prefer=None):
        """Select the Indexed View row for a DAT address and open it.

        `prefer` is a (chunk, file) location: one address can have rows in several areas, and this
        selects the one in the caller's area. Returns whether a row was found.
        """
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
        """Open a file in the Indexed View and select its part that uses a texture, as if it was
        clicked.
        """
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

        self.tree_search.clear()  # fires _filter_tree("") - unhides everything
        walked = target_index.parent()
        while walked.isValid():
            self.tree_view.expand(walked)
            walked = walked.parent()

        self.main_tabs.setCurrentWidget(self.splitter)
        self.tree_view.selectionModel().setCurrentIndex(
            target_index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.tree_view.scrollTo(target_index)
        return True

    def _show_txtd_entry(self, area, address, master, entry):
        """Open a TXTD file in the Indexed View at one entry, from the Dialogues tab's button for
        the current line.
        """
        prefer = next(
            (tuple(l) for l in self.address_locations.get(address, ()) if tuple(l)[0] == area), None
        )
        if not self.reveal_address(address, prefer):
            return
        QTimer.singleShot(0, lambda: self.txtd_viewer.select_entry(master, entry))

    def show_animation(self, area, address, step=None):
        """Open an ANMP in the Indexed View, on the clip with the step at this RAM address."""
        prefer = next(
            (tuple(l) for l in self.address_locations.get(address, ()) if tuple(l)[0] == area), None
        )
        if not self.reveal_address(address, prefer):
            return False
        if step:
            QTimer.singleShot(0, lambda: self.anmp_viewer.select_clip(step))
        return True

    def show_sound(self, area, number, pitch=0):
        """Open the SFX tab on the sample that a sound number plays in an area."""
        main = self.level_panel.main_path
        overlay = self.bin_file_path(game_build.area_image(area) + '.BIN')
        if not main or not overlay:
            raise ValueError(_tr('Open a game or project first.'))
        if not self.sfx_panel.ready():
            image = self.voice_image_path()
            if image:
                self.sfx_panel.set_image(str(image))
        with open(main, 'rb') as exe, open(overlay, 'rb') as code:
            key = self.sfx_panel.show_sound(exe.read(), code.read(), area, number, pitch)
        self.main_tabs.setCurrentWidget(self.sfx_panel)
        return key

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
        # Renaming a row only changes its name. The address and the type are fixed (see
        # LabelNameDelegate).
        self.tree_view.setItemDelegate(LabelNameDelegate(self.rename_row, self))
        # F2 only. Qt's default triggers include DoubleClicked and
        # SelectedClicked, and this tree is browsed by clicking - double
        # click is how a folder opens and how a file gets looked at, so
        # either of those would put a text box where the user wanted the
        # thing they clicked on. Right-click offers Rename as well, since
        # a keyboard shortcut on its own is undiscoverable.
        self.tree_view.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.install_file_menu(self.tree_view)

    def install_file_menu(self, view):
        """Add the right-click menu for a file row to a view.

        Both views have the same menu, because they list the same files: one row per area that uses
        a file, or one row per file.
        """
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(
            lambda position, which=view: self._file_context_menu(which, position)
        )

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
            rename.setToolTip(_tr("Only AREA folders and their files can have names"))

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
                    lambda _checked=False, chunk=npc_chunk, data=preferred: self.open_npc_catalogue(
                        chunk, preferred_data=data
                    )
                )

        if item.data(Qt.ItemDataRole.UserRole):
            menu.addSeparator()
            export = menu.addAction(_tr("Export File..."))
            export.triggered.connect(lambda _checked=False: self.export_selected_bytes(item))
            entry = self._entry_of(item)
            if entry is not None:
                replace = menu.addAction(_tr("Replace File..."))
                replace.setToolTip(
                    _tr(
                        "Replace this entry with a file from disk. The change is staged; "
                        "exporting rebuilds the DAT and IDX with the new size."
                    )
                )
                replace.triggered.connect(lambda _checked=False: self.import_selected_bytes(item))
                swap = menu.addAction(_tr("Swap With..."))
                swap.setToolTip(
                    _tr("Replace this entry with another one of the same type, for example a "
                        "different model.")
                )
                swap.triggered.connect(lambda _checked=False: self.swap_selected_bytes(item))
                if entry["key"] in self.pending_file_edits:
                    revert = menu.addAction(_tr("Undo Replacement"))
                    revert.triggered.connect(lambda _checked=False: self._revert_file_edit(item))

        menu.exec(view.viewport().mapToGlobal(position))
