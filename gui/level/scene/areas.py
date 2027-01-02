"""Rooms and named parts of an area."""

import math

import numpy as np

from game.objects import stopped_time
from gui.i18n import tr as _tr
from gui.level.scene.constants import (
    FIRST_AREA_CHUNK,
    MOUSE_AREA,
    PURIFIED_CHUNKS,
    PURIFIED_OFFSET,
    ROOM_SLACK,
    TIME_STOPPED,
)
from gui.level.scene.instance import file_label
from gui.level.scene.shapes import _bounds, _mostly_outside


PART_REACH = 500  # how far Tomba stands at most from the nearest vertex of his map, at any arrival


class AreasMixin:
    """The rooms and parts of a LevelScene."""

    @property
    def native_chunk(self):
        """The game's own page this one is or was made from."""
        return self.chunk_index if self._donor is None else self._donor

    @property
    def area_index(self):
        """This area's number in the game, which differs from the IDX number - see FIRST_AREA_CHUNK."""
        chunk = self.native_chunk
        if chunk is None:
            return None
        if chunk in PURIFIED_CHUNKS:
            # The purified copy is the same area to the game (src_CurrentArea):
            # its per-area tables - A04's area-bank Potato sprite - are that one's.
            chunk -= PURIFIED_OFFSET
        return chunk - FIRST_AREA_CHUNK

    def room_bounds(self):
        """The box round every MDAT this area draws, together."""
        return _bounds([v for _where, room in self.rooms for v in room["vertices"]])

    def _mdat_name(self, room):
        """The label of room MDAT `room`, or "" (by its slot, as the tree names it)."""
        address = self.rooms[room][0]
        for index, file_id, offset, _size in self.files:
            if address == f"id {file_id}":
                return file_label(None, (self.native_chunk, index))
        return ""

    def _area_parts(self, instances):
        """Split the Area view where its MDATs are apart: the Water Temple's three TRAIL parts and
        its side wing, A05's washing minigame (id 19) next to the summit, A04's flight. An extra
        MDAT is a separate part if most of its box is outside the main one's. If it is inside, as
        for purified A01's id 32, it is the same place. Rows go to the part with the nearest
        mesh; interiors keep their own views.
        """
        self.area_parts = []
        tables = {}
        if self._mouse_field(instances):
            return
        meshes = [np.asarray(room.get("vertices") or (), dtype=float) for _w, room in self.rooms]
        if self.area_index == 8 and len(self.rooms) >= 3:
            # Three consecutive TRAIL parts, then the side wing as a fourth.
            parts = list(range(min(len(self.rooms), 4)))
            self.area_parts = [None] * len(parts)
            from game.objects import warps

            if len(parts) == 4:
                # Each map has its own placement table.
                tables = dict(enumerate(warps.TEMPLE_MAPS))
        else:
            if len(meshes) < 2 or not len(meshes[0]):
                return
            main = (meshes[0].min(axis=0), meshes[0].max(axis=0))
            parts = [0] + [
                n
                for n in range(1, len(meshes))
                if len(meshes[n]) and _mostly_outside((meshes[n].min(axis=0), meshes[n].max(axis=0)), main)
            ]
            if len(parts) < 2:
                return
            self.area_parts = [self._mdat_name(n) or None for n in parts]
        for instance in instances:
            if instance.scene is not None:
                continue
            if instance.role == "room":
                instance.area_part = parts.index(instance.room) if instance.room in parts else 0
                continue
            if tables and instance.placement is not None and instance.placement.table in tables:
                instance.area_part = tables[instance.placement.table]
                continue
            point = np.array([instance.x, instance.y, instance.z])
            near = range(len(parts))
            if tables and instance.came is not None:
                near = sorted(
                    {warps.temple_part(n) for n in range(instance.came[0], min(instance.came[1], 40) + 1)}
                )
            instance.area_part = min(
                near, key=lambda n: float(np.min(np.sum((meshes[parts[n]] - point) ** 2, axis=1)))
            )

    def _part_at(self, point):
        """Which part of the Area view view-space `point` is in, as _area_parts sorts it; None if it is not split."""
        if not self.area_parts:
            return None
        if self.area_index == MOUSE_AREA:
            return 1
        meshes = [np.asarray(room.get("vertices") or (), dtype=float) for _w, room in self.rooms]
        rooms = {
            i.area_part: i.room
            for i in reversed(self.instances)
            if i.role == "room" and i.area_part is not None
        }
        near = {
            part: np.min(np.sum((meshes[n] - point) ** 2, axis=1))
            for part, n in rooms.items()
            if len(meshes[n])
        }
        return min(near, key=near.get, default=0)

    def part_used(self, part):
        """Whether the game uses part `part` of the Area view in this version of the level."""
        if getattr(self, "progress", None) != TIME_STOPPED:
            return True
        return stopped_time.part_used(self.area_index, part, len(self.area_parts or ()))

    def room_used(self, scene):
        """The same for the interior with scene index `scene`."""
        if getattr(self, "progress", None) != TIME_STOPPED or len(self.area_parts or ()) != 4:
            return True
        return stopped_time.room_used(self.area_index, scene - 1)

    def placement_table_at(self, point, part=None):
        """The placement table of the section that view-space `point` is in, or None if the area
        has only one. Where the Water Temple's maps meet, `part` decides, the one on screen."""
        from game.objects import warps

        if self.area_index == warps.TEMPLE and len(self.area_parts or ()) == 4:
            if part is None and getattr(self, "progress", None) == TIME_STOPPED:
                part = stopped_time.PARTS[warps.TEMPLE][0]
            if part is not None:
                vertices = np.asarray(self.rooms[part][1].get("vertices") or (), dtype=float)
                if np.min(np.linalg.norm(vertices - point, axis=1)) > PART_REACH:
                    part = None
            return warps.TEMPLE_MAPS.index(self._part_at(point) if part is None else part)
        rows = [i for i in self.instances if i.placement is not None and i.scene is None]
        if self.area_index not in (1, 5, 6) or len({i.placement.table for i in rows}) != 2:
            return None
        return min(rows, key=lambda i: math.dist((i.x, i.y, i.z), point)).placement.table

    def arrival_part(self, arrival, point):
        """Which part of the Area view arrival `arrival`, at view `point`, is in; None if it is not split."""
        if not self.area_parts:
            return None
        from game.objects import warps

        if self.area_index == warps.TEMPLE and len(self.area_parts) == 4:
            return warps.temple_part(arrival)
        nearest = min(
            (i for i in self.instances if i.scene is None and i.area_part is not None),
            key=lambda i: np.linalg.norm(np.array([i.x, i.y, i.z]) - point),
            default=None,
        )
        return None if nearest is None else nearest.area_part

    def _section_destination(self, exe, arrival, came, came_room=None):
        """Where a passage to another section of this same area leads."""
        from game.objects import warps

        rows = warps.spawns(exe, self.area_index)
        room = warps.room_of(rows[arrival][4])
        if room is not None:
            return ('interior', room, 0, '')
        name = rows[arrival][5]
        if self.area_index == warps.TEMPLE:
            name = _tr('Part {0}').format(warps.temple_part(arrival) + 1)
        elif came_room is None and name in {r[5] for r in warps.came_rows(exe, self.area_index, came)}:
            warps.SECTIONS[self.area_index, arrival] = name
            return ('area', self.area_index, arrival, warps.area_name(self.area_index))
        return ('part', self.area_index, arrival, name)

    def _room_floors(self, instances):
        """An interior of sprites alone stands on the area's floor (A0K's berry
        harvest, interior 0): its view keeps the MDATs whose box holds it."""
        self.room_floors = {}
        boxes = {}
        for room in (i for i in instances if i.role == "room" and i.scene is None):
            vertices = np.asarray(self.rooms[room.room][1].get("vertices") or (), dtype=float)
            if len(vertices):
                boxes[room.index] = (vertices.min(axis=0) - ROOM_SLACK, vertices.max(axis=0) + ROOM_SLACK)
        for scene in {i.scene for i in instances if i.scene is not None}:
            own = [i for i in instances if i.scene == scene and i.flip is None]
            if any(i.sources or i.role == "room" for i in own):
                continue
            if not any(i.index in self.captured_billboards for i in own):
                continue
            floors = tuple(
                index
                for index, (lo, hi) in boxes.items()
                if all(np.all(lo <= (i.x, i.y, i.z)) and np.all((i.x, i.y, i.z) <= hi) for i in own)
            )
            if floors:
                self.room_floors[scene] = floors
