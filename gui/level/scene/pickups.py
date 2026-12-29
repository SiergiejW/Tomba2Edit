"""Pickups, crystals and chests of a level."""

import copy
import math

import numpy as np

from game.objects import placement as placement_module
from gui.i18n import tr as _tr
from gui.level.scene.axes import plane_heading, view_point
from gui.level.scene.constants import (
    APPLE_HOVER,
    CHEST_AUTHORED,
    CHEST_CONTENTS_LIFT,
    CRYSTAL_HOVER,
    INTERIOR_FLAG,
    PLANE_BASE,
    PLANE_SLACK,
    PLATFORM,
)
from gui.level.scene.instance import Instance


class PickupsMixin:
    """The pickups of a LevelScene."""

    def chest_heading(self, record):
        """The angle of a chest, from its collision plane.

        If a record's `plane` is 0 or past the end of the area's planes, the plane whose box
        contains the chest is used, as in the game.
        """
        if self.can_rotate_pickup(record):
            return (record.plane & 0xFF) * 360.0 / 256.0
        at = record.plane - PLANE_BASE
        if not 0 <= at < len(self.planes):
            at = self._plane_containing(record.x, record.z)
        if at is None:
            return 0.0
        return plane_heading(self.planes[at])

    def _plane_containing(self, x, z, slack=PLANE_SLACK):
        """Which plane's box a world point falls in, or None."""
        for at, entry in enumerate(self.planes):
            x0, x1 = sorted((entry.xxx1, entry.xxx2))
            z0, z1 = sorted((entry.yyy1, entry.yyy2))
            if x0 - slack <= x <= x1 + slack and z0 - slack <= z <= z1 + slack:
                return at
        return None

    # --- editable persistent pickups ---------------------------------

    @staticmethod
    def can_rotate_pickup(record):
        """Mode 4 alone stores a chest's authored yaw in its plane byte.

        FUN_8003fc78 sets actor yaw to plane << 4. All ordinary outdoor
        chests derive their heading from collision instead.
        """
        return bool(record is not None and record.chest and record.behaviour == CHEST_AUTHORED)

    def rotate_pickup(self, instance, angle):
        if not self.can_rotate_pickup(instance.pickup):
            raise placement_module.PlacementError(_tr("This pickup takes its orientation from collision."))
        instance.pickup.plane = int(round(float(angle) * 256.0 / 360.0)) & 0xFF
        instance.angle = self.chest_heading(instance.pickup)
        self.__dict__.pop("_built_model", None)
        return instance.angle

    @staticmethod
    def _pickup_view(view):
        if isinstance(view, tuple) and len(view) == 2 and view[0] == "room":
            return view[1]
        if isinstance(view, tuple) and view[:1] == ("part",):
            return None  # a part of the area, not a room
        return None if view in (None, "all", "area") else view

    def _given_tables(self):
        """The pickup tables that may be empty: those a level added in the editor got, and emptied ones."""
        from pathlib import Path
        from game.levels import new_levels
        from game.objects import pickup_edit

        if not self.overlay_data:
            return []
        emptied = (
            pickup_edit.emptied_tables(self.overlay_data, Path(self.exe_path).read_bytes())
            if self.exe_path
            else {}
        )
        return sorted({*new_levels.own_tables(self.overlay_data).values(), *emptied.values()})

    def pickup_table_for_view(self, view=None):
        """A native selector already called by this area's overlay.

        An interior chest may share an outdoor table; the actor's interior
        flag gates visibility. Do not invent a selector for an area without
        a native pickup table, because nothing would call it in the game.
        """
        room = self._pickup_view(view)
        given = self._given_tables()
        if not self.pickups and given:
            return given[0]
        matches = [
            r
            for r in self.pickups
            if bool(r.type & INTERIOR_FLAG) == (room is not None)
            and (room is None or r.persist == int(room) - 1)
        ]
        if not matches:
            matches = [r for r in self.pickups if not r.type & INTERIOR_FLAG]
        if not matches:
            matches = list(self.pickups)
        if not matches:
            raise placement_module.PlacementError(_tr("This area has no native pickup table to extend."))
        return matches[0].table

    def pickup_position(self, point, plane=0, *, snap_ground=False, view=None, locked_plane=False):
        """(view point, native plane) suitable for a persistent pickup.

        Outdoors the point is projected onto actual SCLD cells. Towns use
        their overlay floor polygons and keep free X/Z. Height stays
        editable unless the caller explicitly requests a floor snap.
        """
        native = view_point(point)
        if not all(math.isfinite(v) for v in native):
            raise placement_module.PlacementError(_tr("The pickup position must be finite."))
        if not self.planes:
            floor = self._town_floor(native, view)
            if floor is None:
                raise placement_module.PlacementError(
                    _tr("There is no decoded collision floor at this position.")
                )
            x, y, z = native
            if snap_ground:
                y = floor
            result, number = (x, y, z), plane
        else:
            candidates = []
            for at, entry in enumerate(self.planes):
                number = entry.index + PLANE_BASE
                if locked_plane and number != plane:
                    continue
                projected = self._scld_project(entry, native)
                if projected is None:
                    continue
                pos, floor = projected
                if snap_ground and floor is None:
                    continue
                dx, dz = pos[0] - native[0], pos[2] - native[2]
                # At overlapping collision lanes, vertical distance to the
                # actual floor resolves the ambiguity before plane ordering.
                distance = dx * dx + dz * dz
                if floor is not None:
                    distance += min(abs(floor - native[1]), 512.0) ** 2 * 0.01
                if number == plane:
                    distance -= 0.01
                candidates.append((distance, number, pos, floor))
            if not candidates:
                raise placement_module.PlacementError(
                    _tr("No concrete collision cell supports this pickup position.")
                )
            _distance, number, result, floor = min(candidates, key=lambda c: c[0])
            if snap_ground:
                result = (result[0], floor, result[2])
        native = tuple(int(round(v)) for v in result)
        if any(v < -32768 or v > 32767 for v in native):
            raise placement_module.PlacementError(
                _tr("The pickup position exceeds the game's signed 16-bit coordinates.")
            )
        return view_point(native), number

    def add_pickup(self, record, point=None, view=None):
        """Append a native pickup and its visual without rerunning actors."""
        if not self.overlay_path or not self.exe_path:
            raise placement_module.PlacementError(
                _tr("An extracted overlay and MAIN.EXE are required to add pickups.")
            )
        known_tables = {p.table for p in self.pickups}.union(self._given_tables())
        if record.table not in known_tables:
            raise placement_module.PlacementError(
                _tr("This area's native spawner does not call that pickup table.")
            )
        room = self._pickup_view(view)
        if room is not None and not record.chest:
            raise placement_module.PlacementError(
                _tr(
                    "The native table spawner assigns an interior only to chests; place other "
                    "pickups in the Area view."
                )
            )
        if point is None:
            point = view_point(record.position)
        old_record = copy.copy(record)
        try:
            if room is not None:
                record.type |= INTERIOR_FLAG
                record.persist = int(room) - 1
            else:
                record.type &= ~INTERIOR_FLAG
            if record.chest and not self.planes:
                record.behaviour = CHEST_AUTHORED
                record.plane = 0
            snap = record.chest or record.apple
            pos, plane = self.pickup_position(point, record.plane, snap_ground=snap, view=view)
            record.x, record.y, record.z = (int(round(v)) for v in view_point(pos))
            if not self.can_rotate_pickup(record):
                record.plane = plane
        except Exception:
            record.__dict__.update(old_record.__dict__)
            raise
        self.pickups.append(record)
        instance = Instance(
            index=len(self.instances), role="pickup", label="", pickup=record, x=pos[0], y=pos[1], z=pos[2]
        )
        instance.area_part = self._part_at(pos)
        self.instances.append(instance)
        self.refresh_pickup(instance)
        return instance

    def move_pickup(self, instance, point=None, axis="free", snap_ground=False):
        record = instance.pickup
        if record is None:
            raise placement_module.PlacementError(_tr("This instance has no pickup record."))
        if point is None:
            point = (instance.x, instance.y, instance.z)
        point = tuple(float(v) for v in point)
        if axis == "vertical":
            point = (instance.x, point[1], instance.z)
        elif axis == "horizontal":
            point = (point[0], instance.y, point[2])
        elif axis != "free":
            raise placement_module.PlacementError(_tr('Unknown movement axis: {0}').format(axis))
        view = instance.scene
        if axis == "vertical":
            # A vertical edit must never choose another lane or alter X/Z.
            if not math.isfinite(point[1]) or not -32767 <= point[1] <= 32768:
                raise placement_module.PlacementError(
                    _tr("The pickup height exceeds the game's signed 16-bit coordinates.")
                )
            pos, plane = point, record.plane
        else:
            pos, plane = self.pickup_position(
                point, record.plane, snap_ground=snap_ground, view=view, locked_plane=axis == "horizontal"
            )
        instance.x, instance.y, instance.z = pos
        instance.to_record()
        if not self.can_rotate_pickup(record):
            record.plane = plane
        if record.chest:
            instance.angle = self.chest_heading(record)
        self._move_pickup_contents(instance)
        self.__dict__.pop("_built_model", None)
        return instance

    def ground_drop(self, instance):
        """How far down (view units, negative: up) `instance` goes to stand on the ground, or a
        platform, straight under it; the nearest above when nothing is. None: no ground there.
        A crystal or apple stays as far off the ground as the game's lowest ones."""
        model = self.build()
        points, faces = self.positions(model), np.asarray(model["faces"], int)
        own = points[faces[instance.first_face : instance.first_face + instance.face_count]].reshape(-1, 3)
        base, sunk = instance.y, 16.0
        if len(own):
            base = float(own[:, 1].min())
            sunk = min(max(np.ptp(own[:, 1]) / 2, sunk), 96.0)  # one a little into its floor stands on it
        elif instance.pickup is not None and not instance.pickup.chest:
            base -= APPLE_HOVER if instance.pickup.apple else CRYSTAL_HOVER
        room = instance.scene or 0
        heights = []
        for level in self.instances:
            if (
                level is instance
                or level.role not in ("room", "scenery", "object")
                or (level.scene or 0) != room
                or not level.face_count
            ):
                continue
            mesh = points[faces[level.first_face : level.first_face + level.face_count]]
            if level.role == "object" and np.ptp(mesh.reshape(-1, 3), axis=0)[[0, 2]].min() < PLATFORM:
                continue
            a, b, c = mesh.transpose(1, 0, 2)
            u, v = b - a, c - a
            dx, dz = instance.x - a[:, 0], instance.z - a[:, 2]
            area = u[:, 0] * v[:, 2] - u[:, 2] * v[:, 0]
            with np.errstate(divide="ignore", invalid="ignore"):
                s, t = (dx * v[:, 2] - dz * v[:, 0]) / area, (u[:, 0] * dz - u[:, 2] * dx) / area
                hit = (abs(area) > 1e-3) & (s >= 0) & (t >= 0) & (s + t <= 1)
            heights.append(a[hit, 1] + s[hit] * u[hit, 1] + t[hit] * v[hit, 1])
        heights = np.concatenate(heights) if heights else np.empty(0)
        native = tuple(round(v) for v in view_point((instance.x, instance.y, instance.z)))
        for entry in self.planes:
            projected = self._scld_project(entry, native)
            if (
                projected
                and projected[1] is not None
                and max(abs(projected[0][0] - native[0]), abs(projected[0][2] - native[2])) <= 2
            ):
                heights = np.append(heights, -projected[1])
        if not self.planes and self.area_index in (2, 7):
            floor = self._town_floor(native, instance.scene)
            if floor is not None:
                heights = np.append(heights, -floor)
        if not len(heights):
            return None
        under = heights[heights <= base + sunk]
        return float(base - (under.max() if len(under) else heights.min()))

    def companions(self, instance):
        """The other rows of the same thing, which go where it goes: its idle loop's frames, a
        sprite beside its model, and how it looks after other events - one record places them all."""

        def same(other):
            return (
                other.flip is not None
                and other.flip[0] == instance.index
                or instance.placement is not None
                and other.placement is instance.placement
                or instance.pickup is not None
                and other.pickup is instance.pickup
                or instance.native_scene_offset is not None
                and other.native_scene_offset == instance.native_scene_offset
            )

        return [
            other
            for other in self.instances
            if other is not instance and other.follow is None and same(other)
        ]

    def _move_pickup_contents(self, instance):
        for child in self.instances:
            if child.pickup_parent == instance.index:
                child.x, child.y, child.z = (instance.x, instance.y + CHEST_CONTENTS_LIFT, instance.z)
                child.scene, child.area_part = instance.scene, instance.area_part

    def refresh_pickup(self, instance):
        """Refresh one editable pickup after changing its native fields."""
        record = instance.pickup
        if record is None:
            return instance
        art = self.reward_art.get(record.contents if record.chest else record.art_reward)
        instance.art = art
        instance.label = record.name(art)
        instance.scene = record.persist + 1 if record.type & INTERIOR_FLAG else None
        instance.assembly = None
        instance.authored = False
        instance.sources = ()
        instance.offsets = ()
        instance.tris = instance.quads = 0
        if record.chest:
            instance.sources = tuple(self.chest_models.get(record.art_reward, ()))
            instance.offsets = self.chest_offsets
            instance.angle = self.chest_heading(record)
        elif record.type & placement_module.TYPE_MASK:
            # Model-backed pickups use palette as file and sequence as group.
            source = (art.clut & 0x7FFF, art.sequence) if art is not None else None
            if source and self.group(source)[1] is not None:
                instance.sources = (source,)
                instance.art = None
        children = [i for i in self.instances if i.pickup_parent == instance.index]
        contents = _tr('{0}: contents').format(instance.label)
        if record.chest and art is not None and not children:
            child = Instance(
                index=len(self.instances), role="spawned", label=contents, pickup_parent=instance.index
            )
            self.instances.append(child)
            children.append(child)
        for child in children:
            child.pickup_parent = instance.index
            child.label = contents
            child.sources, child.art = (), None
            child.assembly = None
            child.tris = child.quads = 0
            if record.chest and art is not None:
                source = (art.clut & 0x7FFF, art.sequence)
                if record.reward & 0x80 and self.group(source)[1] is not None:
                    child.sources = (source,)
                else:
                    child.art = art
            child.note = _tr("reward {0}, the contents of the chest").format(record.contents)
        self._move_pickup_contents(instance)
        self.__dict__.pop("_built_model", None)
        return instance
