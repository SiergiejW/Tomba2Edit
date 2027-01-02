"""The list of everything in the level, beside the 3D view."""

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHeaderView, QTableWidgetItem
import numpy as np

from gui.i18n import label as label_text, tr as _tr
from gui.level.browser import row_delegate
from gui.level.browser.list_rows import (
    NEST_MAX_SIZE,
    NEST_SLACK,
    PART_STRIDE,
    PartRow,
    ROLE,
    ROOM_NAMES,
    part_key,
    part_of_key,
    room_row_name,
)
from gui.level.scene.instance import instance_color
from gui.widgets.dot_delegate import DOT_COLOR


class ObjectListMixin:
    """The object list of the LevelEditorPanel."""

    # --- the list -----------------------------------------------------

    # --- nesting ------------------------------------------------------

    def _parent_map(self, instances):
        """{index: parent index} for objects listed under another row: a pickup or sprite attached
        to its spawner (follow), a chest's contents (pickup_parent), and a chest on a moving
        object such as a platform, found by position. If it is inside several, the smallest is
        used, so a chest on a lift is listed under the lift and not under the room.
        """
        by_index = {i.index: i for i in instances}
        parents = {}
        for instance in instances:
            link = (
                instance.follow[0]
                if instance.follow
                else instance.rides[0] if instance.rides else instance.pickup_parent
            )
            if link in by_index and link != instance.index:
                parents[instance.index] = link
        carriers = []
        positions = self.viewer._positions()
        for candidate in instances:
            if (
                candidate.role == "room"
                or candidate.assembly is None
                or not candidate.vertex_count
                or candidate.index in parents
            ):
                continue
            box = self.viewer._instance_box(candidate, positions)
            if box is None:
                continue
            x0, x1, y0, y1, z0, z1 = box
            if max(x1 - x0, y1 - y0, z1 - z0) > NEST_MAX_SIZE:
                continue
            carriers.append((candidate, box, (x1 - x0) * (y1 - y0) * (z1 - z0)))
        for instance in instances:
            if (
                instance.index in parents
                or instance.role == "room"
                or not (instance.pickup is not None or "chest" in instance.label.lower())
            ):
                continue
            best = None
            for candidate, box, volume in carriers:
                x0, x1, y0, y1, z0, z1 = box
                if (
                    candidate.index == instance.index
                    or candidate.scene != instance.scene
                    or not x0 <= instance.x <= x1
                    or not z0 <= instance.z <= z1
                    or not y0 - NEST_SLACK <= instance.y <= y1 + NEST_SLACK
                ):
                    continue
                if best is None or volume < best[1]:
                    best = (candidate.index, volume)
            if best is not None:
                parents[instance.index] = best[0]
        # Follow links can loop (A follows B follows A): cut each loop open.
        for start in list(parents):
            seen, at = {start}, parents.get(start)
            while at is not None and at in parents:
                if at in seen:
                    del parents[start]
                    break
                seen.add(at)
                at = parents[at]
        return parents

    def _part_rows(self, instance):
        """Rows for the parts an instance is built from - none unless it has
        several, each with its own span of vertices."""
        spans = instance.spans or ()
        if instance.role == "room" or len(instance.sources) < 2 or len(spans) != len(instance.sources):
            return []
        owners = getattr(instance.assembly, "owners", None) or ()
        rows = []
        for part, span in enumerate(spans):
            if not span or part >= PART_STRIDE:
                continue
            who = f"{owners[part][1]}: " if part < len(owners) else ""
            rows.append(
                PartRow(
                    instance,
                    part,
                    _tr('part {0} - {1}{2}').format(part, who, self._source_text(instance.sources[part])),
                )
            )
        return rows if len(rows) > 1 else []

    def _nest(self, instances):
        """The rows in tree order, each parent followed by its children, with the depth of each one."""
        parents = self._parent_map(instances)
        children = {}
        for index, parent in parents.items():
            children.setdefault(parent, []).append(index)
        by_index = {i.index: i for i in instances}
        # An instance's parts come first under it, before what rests on it.
        for instance in instances:
            rows = self._part_rows(instance)
            for row in rows:
                by_index[row.index] = row
                parents[row.index] = instance.index
            if rows:
                children[instance.index] = [r.index for r in rows] + children.get(instance.index, [])
        self._parents, self._children = parents, children
        ordered, depth, seen = [], {}, set()

        def visit(instance, level):
            if instance.index in seen:
                return
            seen.add(instance.index)
            ordered.append(instance)
            depth[instance.index] = level
            for child in children.get(instance.index, ()):
                visit(by_index[child], level + 1)

        for instance in instances:
            if instance.index not in parents:
                visit(instance, 0)
        for instance in instances:  # a cycle would leave rows out
            visit(instance, 0)
        return ordered, depth

    def _tree_data(self, instance):
        """What the row delegate draws the tree from."""
        index = instance.index
        parent = self._parents.get(index)
        siblings = self._children.get(parent, ())
        # Per ancestor below the top: does its line go on past this row.
        goes_on, above, seen = [], parent, {index}
        while above is not None and above not in seen and self._parents.get(above) is not None:
            seen.add(above)
            up = self._parents[above]
            goes_on.append(self._children[up][-1] != above)
            above = up
        return {
            row_delegate.DEPTH: self._depth.get(index, 0),
            row_delegate.HAS_CHILDREN: bool(self._children.get(index)),
            row_delegate.FOLDED: index in self._collapsed,
            row_delegate.LAST: bool(siblings) and siblings[-1] == index,
            row_delegate.CONTINUES: tuple(reversed(goes_on)),
        }

    def _set_tree_data(self, item, instance):
        for role, value in self._tree_data(instance).items():
            item.setData(role, value)

    def _folded_away(self, index):
        """Whether an ancestor of this row is folded."""
        seen = set()
        parent = self._parents.get(index)
        while parent is not None and parent not in seen:
            if parent in self._collapsed:
                return True
            seen.add(parent)
            parent = self._parents.get(parent)
        return False

    def _apply_folds(self):
        """Hide the rows the chosen view or a folded parent takes out."""
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            index = item.data(ROLE)
            instance = self._instance(index)
            self.table.setRowHidden(
                row,
                index in self._view_hidden
                or (index < 0 and self._parents.get(index) in self._view_hidden)
                or self._folded_away(index)
                or (instance is not None and instance.flip is not None),
            )

    def _set_folded(self, index, folded):
        if not self._children.get(index) or (index in self._collapsed) == folded:
            return
        (self._collapsed.add if folded else self._collapsed.discard)(index)
        row = self._row_of(index)
        if row is not None:
            before, self._filling = self._filling, True
            try:
                self._set_tree_data(self.table.item(row, 0), self._instance(index))
            finally:
                self._filling = before
        self._apply_folds()

    def _reveal(self, index):
        """Unfold whatever hides this row."""
        parent = self._parents.get(index)
        seen = set()
        while parent is not None and parent not in seen:
            seen.add(parent)
            self._set_folded(parent, False)
            parent = self._parents.get(parent)

    def _toggle_fold(self, index):
        self._set_folded(index, index not in self._collapsed)

    def _step_fold(self, fold):
        """Left folds the selected row, or steps to its parent; Right unfolds."""
        index = self.viewer.selected
        if index is None:
            return
        if fold:
            if self._children.get(index) and index not in self._collapsed:
                self._set_folded(index, True)
            elif self._parents.get(index) is not None:
                self.viewer.select(self._parents[index])
        else:
            self._set_folded(index, False)

    def _populate(self):
        self._filling = True
        instances = [i for i in self.scene.instances if i.flip is None] if self.scene else []
        self._collapsed = set()
        self._view_hidden = set()
        self._parents, self._children, self._depth = {}, {}, {}
        if instances:
            instances, self._depth = self._nest(instances)
            # Everything with something under it opens folded.
            self._collapsed = set(self._children)
        # A ResizeToContents column re-measures every row on each setItem:
        # 2.3s of a stalled window for AREA_0A's 329 rows. Measure once.
        header = self.table.horizontalHeader()
        fitted = [
            c
            for c in range(self.table.columnCount())
            if header.sectionResizeMode(c) == QHeaderView.ResizeMode.ResizeToContents
        ]
        for column in fitted:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(instances))
            for row, instance in enumerate(instances):
                if isinstance(instance, PartRow):
                    name = QTableWidgetItem(label_text(instance.label))
                    name.setToolTip(label_text(instance.label))
                    self._set_tree_data(name, instance)
                    name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    name.setCheckState(Qt.CheckState.Checked)
                    name.setData(ROLE, instance.index)
                    name.setData(DOT_COLOR, instance_color(instance.instance))
                    self.table.setItem(row, 0, name)
                    self._fill_part_row(row, instance)
                    continue
                name = QTableWidgetItem(label_text(instance.label))
                name.setToolTip(label_text(instance.label))
                self._set_tree_data(name, instance)
                name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                name.setCheckState(Qt.CheckState.Checked)
                name.setData(ROLE, instance.index)
                # The modern theme's dot: the colour it is marked in in the view.
                name.setData(DOT_COLOR, instance_color(instance))
                self.table.setItem(row, 0, name)
                self._fill_row(row, instance)
        finally:
            for column in fitted:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.table.setUpdatesEnabled(True)
        self._filling = False
        self.table.clearSelection()
        self.viewer.set_hidden_groups(())
        self.model_box.clear()
        self._show_details(None)
        self._fill_views()
        self._apply_view(frame=False)

    # --- area or room -------------------------------------------------

    def _fill_views(self):
        """Area, then every interior by the game's own number (src_Interior, its scene index less
        one). One with a missing or empty scene table, or without visible actors, is listed too,
        with a note.
        """
        # Open the outdoor area by default; progress switches preserve the
        # user's current room choice (see load_area).
        current = getattr(self, "_keep_view", None)
        self._filling_views = True
        self.view_box.clear()
        parts = getattr(self.scene, "area_parts", None) or []
        if parts:
            for part, name in enumerate(parts):
                if not self.scene.part_used(part):
                    continue
                self.view_box.addItem(
                    _tr('Area - {0}').format(name) if name else _tr('Area - Part {0}').format(part + 1),
                    ('part', part),
                )
        else:
            self.view_box.addItem(_tr("Area"), None)
        instances = self.scene.instances if self.scene else []
        tables = getattr(self.scene, "room_tables", {}) or {}
        found = {i.scene for i in instances if i.scene is not None}
        # The gaps between rooms with something in them; an area whose only
        # table is an empty one (the bosses) has no rooms at all.
        last = max(found, default=0)
        scenes = sorted(
            s for s in found | {s for s in tables if s <= last} if not s or self.scene.room_used(s)
        )
        for scene in scenes:
            rows = [i for i in instances if i.scene == scene and i.flip is None]
            names = [label_text(room_row_name(i)) for i in rows]
            if tables.get(scene, 0) is None and not rows:
                what = _tr("no scene table - no door leads here")
            elif tables.get(scene) == 0 and not rows:
                what = _tr("empty scene table")
            else:
                shown = [n for n in dict.fromkeys(names) if n][:ROOM_NAMES]
                more = len(set(names)) - len(shown)
                what = _tr('{0} row(s): {1}').format(len(rows), ", ".join(shown)) + (
                    _tr(' +{0} more').format(more) if more > 0 else ""
                )
            title = getattr(self.scene, "room_names", {}).get(scene - 1)
            self.view_box.addItem(
                _tr('Room {0}').format(scene - 1) + (f" ({title})" if title else "") + f" - {what}", scene
            )
            self.view_box.setItemData(
                self.view_box.count() - 1,
                (f"{title}\n" if title else "") + ("\n".join(sorted(set(names))) or what),
                Qt.ItemDataRole.ToolTipRole,
            )
        if scenes:
            self.view_box.addItem(_tr("Area and every room"), "all")
        for row in range(self.view_box.count()):
            if self.view_box.itemData(row) == current:
                self.view_box.setCurrentIndex(row)
                break
        else:
            self.view_box.setCurrentIndex(0)
        self._filling_views = False

    def _outside_area_view(self):
        """Whether the view shows a room or everything, not the area or a part of it."""
        view = self.view_box.currentData()
        return view is not None and not (isinstance(view, tuple) and view[0] == 'part')

    def _apply_view(self, *_args, frame=True):
        """Hide what is not in the chosen area or room - rows and view both
        - on top of whatever rows are unticked."""
        if self.scene is None or self._filling_views:
            return
        view = self.view_box.currentData()
        filtered = set()
        progress = self.progress_box.currentData()
        if progress not in getattr(self.scene, "held_states", ()):
            progress = None  # All, or a scene that has only one run
        floors = (getattr(self.scene, "room_floors", None) or {}).get(view, ())
        for instance in self.scene.instances:
            if view == "all":
                shown = True
            elif isinstance(view, tuple) and view[0] == 'part':
                shown = instance.scene is None and instance.area_part == view[1]
            elif view is None:
                shown = instance.scene is None
            else:
                shown = instance.scene == view or instance.index in floors
            if shown and instance.scene is None:
                shown = self.scene.part_used(instance.area_part)
            elif shown:
                shown = self.scene.room_used(instance.scene)
            if not shown or (
                progress is not None and instance.states is not None and progress not in instance.states
            ):
                filtered.add(instance.index)
        unchecked = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            if (
                item.data(Qt.ItemDataRole.CheckStateRole) is not None
                and item.data(ROLE) >= 0
                and item.checkState() != Qt.CheckState.Checked
            ):
                unchecked.add(item.data(ROLE))
        # A recorded effect's later frames have no row of their own.
        self._view_hidden = filtered
        self._apply_folds()
        self.viewer.set_view(*((None, view[1]) if isinstance(view, tuple) else (view,)))
        self.viewer.set_hidden_groups(filtered | unchecked)
        self._sync_hidden_parts()
        # Only an interior is framed: it is somewhere else entirely. The area,
        # alone or with its rooms, keeps the shot the user had.
        if frame and view not in (None, "all"):
            from gui.widgets.camera_controls import LEVEL_HEADING

            shot = self._room_shot(view) if isinstance(view, int) else None
            self.viewer.frame_visible(shot[1] if shot else LEVEL_HEADING)

    def _shot_at(self, point, room=None):
        """The game's camera with Tomba on the floor nearest `point` (game units), or None."""
        from game.playtest import level_run
        from game.simulation import entry_camera
        from gui.level.playtest import playtest

        try:
            rows = level_run.arrivals_for(Path(self.exe_path).read_bytes(), self.scene.area_index)
            arrival, start, plane, flags = playtest.custom_start(
                self.scene, rows, tuple(round(v) for v in point), room
            )
        except (OSError, TypeError, ValueError):
            return None
        if flags is None:
            flags = (rows[arrival][4] & 0x780) | (plane or 0)
        elif room is not None:
            flags |= 0x800 | (room - 1) << 12
        return entry_camera.shot(self.scene, arrival, (*start, flags))

    def _room_shot(self, room, door=None):
        """The same position just inside `room`: at `door`, the one outside, or at the start of a
        test run.
        """
        from game.playtest import level_run
        from gui.level.playtest import playtest

        if door is not None:
            here = np.array([door.x, door.y, door.z])
            inside = [
                i for i in self.scene.instances if i.scene == room and i.warp_return_position is not None
            ]
            entry = min(
                inside, key=lambda i: np.linalg.norm(np.array(i.warp_return_position) - here), default=door
            )
            shot = self._shot_at(entry.game_position, room)
            if self._in_room(shot, room):
                return shot
        try:
            rows = level_run.arrivals_for(Path(self.exe_path).read_bytes(), self.scene.area_index)
            point, _flags = playtest.interior_start(self.scene, room, rows)
        except (OSError, TypeError, ValueError):
            return None
        shot = None if point is None else self._shot_at(point, room)
        return shot if self._in_room(shot, room) else None

    def _in_room(self, shot, room):
        """Whether the shot looks at the room itself, not at a doorway far from it."""
        if shot is None:
            return False
        verts = self.viewer._positions()
        walls = [
            verts[i.first_vertex : i.first_vertex + i.vertex_count]
            for i in self.viewer.instances
            if i.scene == room and i.vertex_count
        ]
        if not walls:
            return False
        walls = np.concatenate(walls)
        return bool(np.all(shot[0] >= walls.min(axis=0) - 0.5) and np.all(shot[0] <= walls.max(axis=0) + 0.5))

    def _fly(self, point, shot):
        """To `shot`, or without one close to `point` (view units) from the angle the camera has."""
        if shot is not None:
            self.viewer.fly_to_shot(shot)
        else:
            self.viewer.camera_controls.glide_to(tuple(v / 1000.0 for v in point), 2.0)

    def _sync_part_row(self, index, part):
        """Highlight the row of the part picked in the view."""
        if self._filling or index is None:
            return
        key = index if part is None else part_key(index, part)
        if self._row_of(key) is None:
            key = index
        row = self._row_of(key)
        if row is None:
            return
        self._filling = True
        try:
            self._reveal(key)
            self.table.clearSelection()
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))
        finally:
            self._filling = False

    def _on_part_selected(self, index, part):
        instance = self._instance(index)
        if instance is None:
            return
        self._sync_part_row(index, part)
        self._show_details(index)
        if part is None or not 0 <= part < len(instance.sources):
            return
        file_id, group = instance.sources[part]
        named = self.scene.named(((file_id, group),))
        text = _tr('<b>part {0}</b>: id {1} group {2}').format(part, file_id, group) + (
            f" - {named}" if named else ""
        )
        owners = getattr(instance.assembly, "owners", None) or ()
        if 0 <= part < len(owners):
            # The box is drawn around the whole actor.
            number, handler, position = owners[part]
            members = self.viewer.sub_object(instance, part)
            parts = ", ".join(f"id {f} g{g}" for f, g in (instance.sources[n] for n in members))
            where = ", ".join(f"{v:.0f}" for v in position)
            text = (
                _tr('<b>{0}</b> (actor {1}, at {2}): {3} part(s) - {4}<br>').format(
                    handler, number, where, len(members), parts
                )
                + text
            )
        self.details.setText(text + _tr("<br>") + self.details.text())
        print(
            f"selected part: '{instance.label}' part {part} = id {file_id} "
            f"group {group}" + (f" '{named}'" if named else "")
        )

    def _fill_part_row(self, row, part_row):
        instance, part = part_row.instance, part_row.part
        owners = getattr(instance.assembly, "owners", None) or ()
        where = tuple(f"{v:.0f}" for v in owners[part][2]) if part < len(owners) else ("", "", "")
        for column, text in (
            (1, self._source_text(instance.sources[part])),
            (2, where[0]),
            (3, where[1]),
            (4, where[2]),
            (5, ""),
        ):
            self.table.setItem(row, column, QTableWidgetItem(text))

    def _fill_row(self, row, instance):
        if instance.assembly is not None and len(instance.sources) > 1:
            model = _tr('{0} ({1} parts)').format(instance.name, len(instance.sources))
        elif instance.sources:
            model = " + ".join(self._source_text(s) for s in instance.sources)
        elif instance.drawn_as_sprite:
            model = "sprite"
        else:
            model = "-" if instance.role == "room" else "unknown"
        gx, gy, gz = instance.game_position
        for column, text in (
            (1, model),
            (2, f"{gx:.0f}"),
            (3, f"{gy:.0f}"),
            (4, f"{gz:.0f}"),
            (5, f"{instance.angle:.0f}"),
        ):
            item = self.table.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row, column, item)
            item.setText(text)

    def _row_of(self, index):
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(ROLE) == index:
                return row
        return None

    def _sync_hidden_parts(self):
        """Hand the viewer the parts whose eye is closed."""
        parts = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            key = item.data(ROLE) if item is not None else None
            if key is not None and key < 0 and item.checkState() != Qt.CheckState.Checked:
                parts.add(part_of_key(key))
        self.viewer.set_hidden_parts(parts)

    def _on_item_changed(self, item):
        if self._filling or item.column() != 0:
            return
        if item.data(ROLE) < 0:
            self._sync_hidden_parts()
            return
        self.viewer.set_group_hidden(item.data(ROLE), item.checkState() != Qt.CheckState.Checked)

    def _on_row_selected(self):
        if self._filling:
            return
        rows = self.table.selectionModel().selectedRows()
        index = self.table.item(rows[0].row(), 0).data(ROLE) if rows else None
        if len(rows) > 1:
            picked = [self.table.item(row.row(), 0).data(ROLE) for row in rows]
            picked = [i for i in picked if i is not None and i >= 0 and self._instance(i).role != "room"]
            current = self.table.item(max(self.table.currentRow(), 0), 0).data(ROLE)
            first = current if current in picked else next(iter(picked), None)
            self._filling = True  # the rows are already marked
            try:
                self.viewer.select(first, picked)
            finally:
                self._filling = False
            return
        if index is not None and index < 0:
            # A part row: its instance, then exactly that part.
            owner, part = part_of_key(index)
            self._filling = True
            try:
                if self.viewer.selected != owner:
                    self.viewer.select(owner)
                self.viewer.select_part(part, exact=True)
            finally:
                self._filling = False
            return
        self.viewer.select(index)

    def _on_row_double_clicked(self, item):
        """Frame the row's object, the way F does."""
        index = self.table.item(item.row(), 0).data(ROLE)
        if index is None:
            return
        if index < 0:
            self._on_row_selected()
        else:
            self.viewer.select(index)
        self.viewer.frame_selection()
