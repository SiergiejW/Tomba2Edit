"""Finding and moving what is under the mouse in the level view."""

import math

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QVector4D
from PyQt6.QtWidgets import QMenu
import numpy as np

from gui.i18n import tr as _tr
from gui.level.drawing.view_constants import (
    DRAWN_PICK_SLACK,
    MARKER_PICK_PIXELS,
    MARKER_SURFACE_SLACK,
    UNIT_SCALE,
    controls_text,
)
from gui.widgets import collision_overlay, polygon_pick
from gui.widgets.camera_controls import navigating


class PickingMixin:
    """Clicking and dragging in the LevelViewer."""

    # --- picking ------------------------------------------------------

    def _model_view_projection(self):
        return self.views.matrix(super()._model_view_projection())

    def _ray(self, x, y):
        """(origin, unit direction) through a widget point, in GL units,
        or None. Same unprojection MDATViewer.pick does."""
        self.views.focus(x, y)
        inverse, ok = self._model_view_projection().inverted()
        if not ok:
            return None

        def unproject(z):
            point = inverse.map(
                QVector4D(2.0 * x / max(self.width(), 1) - 1.0, 1.0 - 2.0 * y / max(self.height(), 1), z, 1.0)
            )
            if not point.w():
                return None
            return np.array(
                [point.x() / point.w(), point.y() / point.w(), point.z() / point.w()], dtype=np.float64
            )

        near, far = unproject(-1.0), unproject(1.0)
        if near is None or far is None:
            return None
        direction = far - near
        length = np.linalg.norm(direction)
        if length < 1e-9:
            return None
        return near, direction / length

    def _invalidate_pick_cache(self):
        """Clear the face->instance map together with the vertex arrays it was made from, because
        pick() only checks the map to see if they need rebuilding.
        """
        super()._invalidate_pick_cache()
        self._face_instance = None
        self._room_rows = None

    def _build_face_index(self):
        """Which instance each triangle belongs to, and the arrays the
        ray test needs."""
        self._pick_vertices = self._positions().astype(np.float64)
        self._pick_faces = np.array(self.model_data["faces"], dtype=np.int64)
        lookup = np.zeros(len(self._pick_faces), dtype=np.int64)
        for instance in self.instances:
            lookup[instance.first_face : instance.first_face + instance.face_count] = instance.index
        self._face_instance = lookup

    def pick(self, x, y):
        """Which instance is under the widget point, or None. What a machine draws apart from it is that machine."""
        index = self._pick(x, y)
        instance = next((i for i in self.instances if i.index == index), None) if index is not None else None
        rides = getattr(instance, "rides", None)
        return rides[0] if rides else index

    def _pick(self, x, y):
        """The row under the widget point.

        The geometry is tested first, against its triangles. Objects without a model are just a few
        lines, so they are picked by how near the click is to where they stand.
        """
        # Warp text is a visible selection target even when its controller
        # has no geometry, or the label is drawn over nearby scenery.
        self._last_face = None
        warp = self._pick_warp_label(x, y)
        if warp is not None:
            return warp
        if not self.model_data or not self.instances:
            return None
        ray = self._ray(x, y)
        if ray is None:
            return None
        origin, direction = ray

        hit_instance, hit_distance = None, np.inf
        self._last_face = None
        if len(self.model_data.get("faces") or ()):
            if self._face_instance is None or self._pick_vertices is None:
                self._build_face_index()
            vertices, faces = self._walked_vertices(), self._pick_faces
            rows, distances = polygon_pick.ray_hits(
                origin, direction, vertices, faces, mvp=self._model_view_projection()
            )
            owners = self._face_instance[rows]
            hit = np.ones(len(rows), dtype=bool)
            if not self.views.ortho and self._drawmap is not None and not isinstance(self.view, int):
                hit &= ~self._drawmap.faces[rows]
            hidden = self.hidden_groups | self._flip_hidden()
            if hidden:
                hit &= ~np.isin(owners, np.fromiter(hidden, dtype=np.int64))
            if hit.any():
                # A room is picked only when the ray hits no other object, because a ray through an
                # object usually also hits the room's floor or wall.
                rooms = getattr(self, "_room_rows", None)
                if rooms is None:
                    # An interior's shell is a separate actor (A08's
                    # f_UpdateWaterTempleInteriorEnvironmentActor).
                    rooms = self._room_rows = np.fromiter(
                        (
                            i.index
                            for i in self.instances
                            if getattr(i, "role", None) == "room"
                            or "EnvironmentActor" in (getattr(i, "label", "") or "")
                        ),
                        dtype=np.int64,
                    )
                if len(rooms):
                    inside = hit & ~np.isin(owners, rooms)
                    if inside.any():
                        hit = inside
                # Polygons drawn by an actor's routine (glare, flames, a chain's glow) are separate
                # models in front of the real object. If the ray hits one close to a real object's
                # surface, the real object is picked, such as a chest inside its flames.
                drawn = getattr(self, "_drawn_rows", None)
                if drawn is None:
                    from gui.level.scene.constants import DRAWN_ID, DRAWN_END

                    drawn = self._drawn_rows = np.fromiter(
                        (
                            i.index
                            for i in self.instances
                            if i.sources and DRAWN_ID <= i.sources[0][0] < DRAWN_END
                        ),
                        dtype=np.int64,
                    )
                if len(drawn):
                    real = hit & ~np.isin(owners, drawn)
                    if real.any() and (
                        distances[real].min() <= distances[hit].min() + DRAWN_PICK_SLACK
                    ):
                        hit = real
                nearest = int(np.argmin(np.where(hit, distances, np.inf)))
                which = int(rows[nearest])
                hit_instance = int(owners[nearest])
                # A recorded effect's frame is its first frame's row.
                flip = getattr(self.instances[hit_instance], "flip", None)
                if flip is not None:
                    hit_instance, self._last_face = flip[0], None
                hit_distance = float(distances[nearest])
                self._last_face = None if hit_instance in self._walkers else which

        near = None if self.views.mode == 6 else self._pick_marker(x, y, origin, direction)
        if near is not None:
            index, distance = near
            # A marker in front of whatever the ray hit wins; one behind
            # it is something else's, standing further away.
            # (A sign stands against its wall: the wall's face is a hair nearer than the sign's own
            # point, so a marker within a little of the surface still wins.)
            if hit_instance is None or distance < hit_distance + MARKER_SURFACE_SLACK:
                self._last_face = None
                return index
        sprite = self._pick_sprite(x, y, origin, direction)
        if sprite is not None and (hit_instance is None or sprite[1] < hit_distance):
            self._last_face = None
            return sprite[0]
        return hit_instance

    def sight_distance(self, eye, forward):
        """How far off what is straight ahead is, or None: where the wheel stops."""
        if self.scene is None or not self.model_data:
            return None
        seen = self._model_view_projection().map(QVector4D(*(eye + forward), 1.0))
        found = []
        if seen.w() > 0:
            sprite = self._pick_sprite(
                (seen.x() / seen.w() + 1) / 2 * self.width(),
                (1 - seen.y() / seen.w()) / 2 * self.height(),
                eye,
                forward,
            )
            if sprite is not None:
                found.append(sprite[1])
        if len(self.model_data.get("faces") or ()):
            if self._face_instance is None or self._pick_vertices is None:
                self._build_face_index()
            drawn = np.ones(len(self._pick_faces), dtype=bool)
            if self._drawmap is not None and not isinstance(self.view, int):
                drawn &= ~self._drawmap.faces
            hidden = self.hidden_groups | self._flip_hidden()
            if hidden:
                drawn &= ~np.isin(self._face_instance, list(hidden))
            hit = polygon_pick.nearest_face(
                eye,
                forward,
                self._walked_vertices(),
                self._pick_faces,
                drawn,
                mvp=self._model_view_projection(),
            )
            if hit is not None:
                found.append(hit[1])
        return min(found) if found else None

    def _pick_sprite(self, x, y, origin, direction):
        """Pick the visible billboard rectangle under the cursor."""
        if not self._sprite_quads:
            return None
        matrix = self._model_view_projection()
        right, up = (np.asarray(v, dtype=np.float64) for v in self._camera_axes())
        hidden = self.hidden_groups | self._flip_hidden()
        indices = []
        points = np.empty((len(self._sprite_quads), 4, 3), dtype=np.float64)
        billboards, centres, offsets = [], [], []
        for quad in self._sprite_quads:
            if quad.index in hidden or (quad.pickup and not self.show_pickups):
                continue
            placed = quad.frame_now(self._sprite_tick)
            if placed is None:
                continue
            row = len(indices)
            indices.append(quad.index)
            if quad.corners is not None:
                points[row] = self._corners(quad)
            else:
                at = self.instances[quad.index] if 0 <= quad.index < len(self.instances) else quad
                billboards.append(row)
                centres.append((at.x, at.y, at.z))
                units = quad.units / UNIT_SCALE
                left = -placed.origin_x * units
                right_px = (placed.width - placed.origin_x) * units
                top = placed.origin_y * units
                bottom = (placed.origin_y - placed.height) * units
                offsets.append((left, right_px, top, bottom))
        if not indices:
            return None
        if billboards:
            xyz = np.asarray(centres, dtype=np.float64) / UNIT_SCALE
            if self._walkers:
                for i, row in enumerate(billboards):
                    xyz[i] = self._walked(xyz[i], indices[row])
            shifts = np.asarray(offsets)
            points[billboards] = (
                xyz[:, None, :] + shifts[:, [0, 0, 1, 1], None] * right
                + shifts[:, [2, 3, 3, 2], None] * up
            )
        # Cull whole cards in clip space before running the exact Qt pixel
        # test. Leave a margin for float rounding at sprite boundaries.
        points = points[:len(indices)]
        mvp = np.asarray(matrix.data(), dtype=np.float32).reshape(4, 4)
        clip = points.astype(np.float32) @ mvp[:3] + mvp[3]
        cursor = (2 * x / max(1, self.width()) - 1, 1 - 2 * y / max(1, self.height()))
        delta = clip[:, :, :2] - clip[:, :, 3:] * cursor
        margin = 1e-5 * max(1.0, np.abs(points).max() * np.abs(mvp).max())
        keep = (delta.min(axis=1) <= margin) & (delta.max(axis=1) >= -margin)
        best = None
        for row in np.flatnonzero(keep.all(axis=1)):
            corners = points[row]
            screen = []
            for point in corners:
                q = matrix.map(QVector4D(*point, 1.0))
                if q.w() <= 0 or (self.views.ortho and abs(q.z()) > q.w()):
                    screen = []
                    break
                screen.append(
                    ((q.x() / q.w() * 0.5 + 0.5) * self.width(), (0.5 - q.y() / q.w() * 0.5) * self.height())
                )
            if not screen:
                continue
            if not (
                min(p[0] for p in screen) <= x <= max(p[0] for p in screen)
                and min(p[1] for p in screen) <= y <= max(p[1] for p in screen)
            ):
                continue
            centre = np.mean(corners, axis=0)
            distance = float(np.dot(centre - origin, direction))
            if distance > 0 and (best is None or distance < best[1]):
                best = (indices[row], distance)
        return best

    def _pick_marker(self, x, y, origin, direction):
        """(instance, distance along the ray) for the nearest marker the
        click landed on, or None."""
        matrix = self._model_view_projection()
        best = None
        for instance in self.instances:
            if not instance.marked or instance.face_count or instance.index in self.hidden_groups:
                continue
            point = matrix.map(
                QVector4D(instance.x / UNIT_SCALE, instance.y / UNIT_SCALE, instance.z / UNIT_SCALE, 1.0)
            )
            if point.w() <= 0 or (self.views.ortho and abs(point.z()) > point.w()):
                continue
            sx = (point.x() / point.w() * 0.5 + 0.5) * self.width()
            sy = (0.5 - point.y() / point.w() * 0.5) * self.height()
            if math.hypot(sx - x, sy - y) > MARKER_PICK_PIXELS:
                continue
            here = np.array([instance.x, instance.y, instance.z], dtype=np.float64) / UNIT_SCALE
            distance = float(np.dot(here - origin, direction))
            if best is None or distance < best[1]:
                best = (instance.index, distance)
        return best

    # --- moving what is picked ----------------------------------------

    def _plane_point(self, x, y, anchor, normal):
        """Where the ray through a widget point meets a plane through
        `anchor`, in world units, or None."""
        ray = self._ray(x, y)
        if ray is None:
            return None
        origin, direction = ray
        denominator = float(np.dot(direction, normal))
        if abs(denominator) < 1e-6:
            return None
        anchor = np.asarray(anchor, dtype=np.float64) / UNIT_SCALE
        t = float(np.dot(anchor - origin, normal)) / denominator
        if t <= 0:
            return None
        return (origin + direction * t) * UNIT_SCALE

    def surface_point(self, x, y):
        """The point on visible level geometry under the pointer, or None."""
        ray = self._ray(x, y)
        if ray is None or self.scene is None:
            return None
        origin, direction = ray
        if self.model_data and len(self.model_data.get("faces") or ()):
            if self._face_instance is None or self._pick_vertices is None:
                self._build_face_index()
            vertices, faces = self._pick_vertices, self._pick_faces
            a = vertices[faces[:, 0]]
            e1, e2 = vertices[faces[:, 1]] - a, vertices[faces[:, 2]] - a
            cross = np.cross(direction, e2)
            det = np.einsum("ij,ij->i", e1, cross)
            live = np.abs(det) > 1e-12
            inv = np.divide(1.0, det, out=np.zeros_like(det), where=live)
            delta = origin - a
            u = np.einsum("ij,ij->i", delta, cross) * inv
            q = np.cross(delta, e1)
            v = np.einsum("j,ij->i", direction, q) * inv
            t = np.einsum("ij,ij->i", e2, q) * inv
            hit = live & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)
            if not self.views.ortho and self._drawmap is not None and not isinstance(self.view, int):
                hit &= ~self._drawmap.faces
            hidden = self.hidden_groups | self._flip_hidden()
            if hidden:
                hit &= ~np.isin(self._face_instance, list(hidden))
            if hit.any():
                return (origin + direction * float(t[hit].min())) * UNIT_SCALE
        return None

    def placement_point(self, x, y):
        """A point on visible level geometry under a palette drop."""
        point = self.surface_point(x, y)
        if point is not None or self.scene is None:
            return point
        # Dropping into empty space requires a visible object/level anchor;
        # native collision projection then chooses a valid lane or floor.
        visible = [i for i in self.instances if i.index not in self.hidden_groups]
        if not visible:
            return None
        anchor = np.mean([(i.x, i.y, i.z) for i in visible], axis=0)
        right, up = self._camera_axes()
        return self._plane_point(x, y, anchor, np.cross(right, up))

    def _set_edit_mode(self, on):
        self.edit_mode = on
        self.mode_changed.emit(on)

    def dragEnterEvent(self, event):
        from gui.level.placing.placement_palette import MIME

        if (
            event.mimeData().hasFormat(MIME)
            and self.scene is not None
            and self.edit_mode
            and not getattr(self, "loading", False)
        ):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        from gui.level.placing.placement_palette import MIME

        if (
            not event.mimeData().hasFormat(MIME)
            or self.scene is None
            or not self.edit_mode
            or getattr(self, "loading", False)
        ):
            event.ignore()
            return
        kind = bytes(event.mimeData().data(MIME)).decode("ascii", errors="replace")
        from gui.level.placing.placement_palette import PRESETS

        if kind not in {preset[0] for preset in PRESETS}:
            event.ignore()
            return
        p = event.position()
        point = self.placement_point(p.x(), p.y())
        if point is None:
            event.ignore()
            return
        self.pickup_dropped.emit(kind, tuple(point))
        event.acceptProposedAction()

    def begin_move(self, mode="free"):
        instance = next((i for i in self.instances if i.index == self.selected), None)
        if instance is None or not instance.movable or instance.authored or getattr(self, "loading", False):
            return
        from PyQt6.QtGui import QCursor

        cursor = self.mapFromGlobal(QCursor.pos())
        anchor = np.array((instance.x, instance.y, instance.z), dtype=float)
        right, up = self._camera_axes()
        normal = np.cross(right, up)
        start = self._plane_point(cursor.x(), cursor.y(), anchor, normal)
        self.edit_starting.emit()
        self._moving = (
            instance.index,
            mode,
            anchor,
            normal,
            start,
            None if instance.pickup is None else instance.pickup.plane,
        )
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.controls_label.setText(_tr("Move: follow mouse | Left-click: place | Esc/right-click: cancel"))
        self._place_labels()

    def drop_to_ground(self):
        """Put the lowest point of each selected object on the ground straight under it."""
        if getattr(self, "loading", False):
            return
        rows = [self.instances[i] for i in self.chosen()]
        drops = [(i, self.scene.ground_drop(i)) for i in rows if i.movable and not i.authored]
        if not drops:
            return
        drops = [(instance, drop) for instance, drop in drops if drop is not None]
        if not drops:
            self.show_status(_tr("There is no ground under this object."), done=True)
            return
        self.edit_starting.emit()
        self.group_end()
        moved = 0
        for instance, drop in drops:
            try:
                if instance.pickup is not None:
                    self.scene.move_pickup(instance, (instance.x, instance.y - drop, instance.z), axis="vertical")
                else:
                    instance.y -= drop
                    instance.to_record()
            except ValueError as error:
                self.show_status(str(error), done=True)
                continue
            moved += 1
            self.refresh_instance(instance.index)
        if moved:
            self.instance_moved.emit(self.selected)
        else:
            self.edit_cancelled.emit()

    def _finish_move(self, cancel=False):
        if self._moving is None:
            return
        index, mode, anchor, normal, start, plane = self._moving
        self._moving = None
        instance = self.instances[index]
        if cancel:
            self.edit_cancelled.emit()
            instance.x, instance.y, instance.z = anchor
            if plane is not None:
                instance.pickup.plane = plane
                if instance.pickup.chest:
                    instance.angle = self.scene.chest_heading(instance.pickup)
                self.scene._move_pickup_contents(instance)
            instance.to_record()
            self.refresh_instance(index)
            self.group_end()
        else:
            self.instance_moved.emit(index)
        self.unsetCursor()
        self.controls_label.setText(controls_text())
        self._place_labels()

    def mouseMoveEvent(self, event):
        if self.views.pan is not None:
            delta = event.position() - self.views.pan
            self.views.pan = event.position()
            self.views.shift(delta.x(), delta.y())
            event.accept()
            return
        if self._moving is not None:
            index, mode, anchor, normal, start, plane = self._moving
            p = event.position()
            point = self._plane_point(p.x(), p.y(), anchor, normal)
            if point is not None:
                target = anchor + point - (start if start is not None else anchor)
                if mode == "vertical":
                    target[0], target[2] = anchor[0], anchor[2]
                elif mode == "horizontal":
                    target[1] = anchor[1]
                instance = self.instances[index]
                try:
                    if instance.pickup is not None:
                        self.scene.move_pickup(instance, target, axis=mode)
                    else:
                        instance.x, instance.y, instance.z = target
                        instance.to_record()
                    self.refresh_instance(index)
                except ValueError:
                    pass  # Keep the last valid point while outside collision.
            event.accept()
            return
        if self._context_press is not None:
            point, index = self._context_press
            if (event.position().toPoint() - point).manhattanLength() > 6:
                self._context_press = None
                if self.views.ortho:
                    self.views.pan = event.position()
                else:
                    self.camera_controls.begin_look()
            event.accept()
            return
        super().mouseMoveEvent(event)

    # Set by the panel: whether an instance's editor window can open now.
    edit_available = None

    def _can_edit(self):
        check = self.edit_available
        return bool(check and check())

    # Set by the panel: whether an instance has a record to duplicate.
    can_duplicate = None

    def _duplicable(self, instance):
        check = self.can_duplicate
        return bool(check and instance is not None and check(instance))

    def mouseReleaseEvent(self, event):
        if self.views.pan is not None:
            self.views.pan = None
            event.accept()
            return
        if self._context_press is not None and event.button() == Qt.MouseButton.RightButton:
            point, index = self._context_press
            self._context_press = None
            if index not in self.chosen():  # already selected: its picked face stays
                self.select(index)
            menu = QMenu(self)
            instance = self.instances[index]
            if self._can_edit():
                action = menu.addAction(_tr('Edit'))
                action.triggered.connect(lambda checked=False, i=index: self.edit_requested.emit(i))
                menu.addSeparator()
            if not getattr(self, "loading", False) and self.edit_mode:
                menu.addAction(_tr("Copy") + "\tCtrl+C", lambda i=index: self.copy_requested.emit(i))
                here = self.placement_point(point.x(), point.y())
                menu.addAction(_tr("Paste") + "\tCtrl+V", lambda: self.paste_requested.emit(here))
                menu.addAction(_tr("Delete") + "\tDel", lambda i=index: self.delete_requested.emit(i))
                if here is not None:
                    menu.addAction(
                        _tr("Add geometry here…"), lambda: self.geometry_requested.emit(tuple(here))
                    )
                menu.addAction(_tr("Edit collision…"), lambda: self.collision_edit_requested.emit())
                menu.addSeparator()
            if self._duplicable(instance) and not getattr(self, "loading", False) and self.edit_mode:
                action = menu.addAction(_tr("Duplicate") + "\tCtrl+D")
                action.triggered.connect(lambda checked=False, i=index: self.duplicate_requested.emit(i))
                menu.addSeparator()
            destinations = getattr(instance, 'warp_destinations', ())
            if destinations:
                from game.objects.warps import destination_label

                if len(destinations) == 1:
                    action = menu.addAction(_tr('Go to warp destination'))
                    action.triggered.connect(
                        lambda checked=False, d=destinations[0]: self.warp_requested.emit(d)
                    )
                else:
                    submenu = menu.addMenu(_tr('Go to warp destination'))
                    for destination in destinations:
                        action = submenu.addAction(destination_label(destination))
                        action.triggered.connect(
                            lambda checked=False, d=destination: self.warp_requested.emit(d)
                        )
            if instance.movable and not instance.authored:
                for title, mode in (
                    (_tr("Move"), "free"),
                    (_tr("Move vertically"), "vertical"),
                    (_tr("Move horizontally"), "horizontal"),
                ):
                    action = menu.addAction(title)
                    action.triggered.connect(lambda checked=False, m=mode: self.begin_move(m))
                menu.addAction(_tr("Drop to ground"), self.drop_to_ground)
            menu.exec(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mousePressEvent(self, event):
        """Select without moving. A click selects the instance under the cursor, a second click
        selects the part under the cursor, and the next one selects the whole again.

        With the navigation key held the mouse moves the camera (needed on a trackpad), and nothing
        is selected.
        """
        p = event.position()
        if (
            self.views.focus(p.x(), p.y())
            and self._moving is None
            and (event.button() == Qt.MouseButton.MiddleButton or navigating(event))
        ):
            self.views.pan = p
            event.accept()
            return
        if self._moving is not None and event.button() in (
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.RightButton,
        ):
            self._finish_move(cancel=event.button() == Qt.MouseButton.RightButton)
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.RightButton
            and not navigating(event)
            and not getattr(self, "loading", False)
        ):
            p = event.position().toPoint()
            index = self.pick(p.x(), p.y())
            instance = next((i for i in self.instances if i.index == index), None)
            if instance is not None and (
                (instance.movable and not instance.authored)
                or getattr(instance, 'warp_destinations', ())
                or self._can_edit()
                or self._duplicable(instance)
            ):
                self._context_press = (p, index)
                event.accept()
                return
        if self.views.ortho and event.button() == Qt.MouseButton.RightButton:
            self.views.pan = event.position()
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton or navigating(event):
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = event.position().toPoint()
        index = self.pick(point.x(), point.y())
        face = self._last_face
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.toggle(index)
            return
        if index is not None and index == self.selected:
            part = self._part_under(index)
            self.select_part(None if part == self.selected_part else part)
            self._select_face(face)
            return
        self.select(index)
        self._select_face(face)
        if index is None and self.show_collision and getattr(self, "_collision_lines", None):
            hit = collision_overlay.pick_sample(
                self._collision_lines,
                self._model_view_projection(),
                UNIT_SCALE,
                point.x(),
                point.y(),
                self.width(),
                self.height(),
            )
            if hit is not None:
                print(f"selected: {self.export_name or 'area'}  " + collision_overlay.sample_text(*hit))
