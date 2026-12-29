"""Floors and walls: where they are, what stands on them and where they lead."""

import math

import numpy as np

from formats.level_collision import town_collision
from gui.i18n import tr as _tr
from gui.level.scene.axes import view_point
from gui.level.scene.constants import (
    DOOR_ASIDE,
    DRAWN_END,
    DRAWN_ID,
    FIRST_AREA_CHUNK,
    MOUSE_AREA,
    PLANE_BASE,
    ROOM_REACH,
    TROLLEY_AREA,
)
from gui.level.scene.instance import Instance


class PlanesMixin:
    """The collision of a LevelScene."""

    @staticmethod
    def _load_planes(idx_path, dat_path, chunk_index):
        """The area's SCLD entries, or []. Only needed for the chests' angles."""
        try:
            from formats.level_collision.scld_parser import find_area_scld_location, load_scld

            where = find_area_scld_location(idx_path, chunk_index)
            if not where:
                return []
            return load_scld(dat_path, *where).entries
        except Exception:
            return []

    @staticmethod
    def _inside_polygon(x, z, corners):
        """Boundary-inclusive test for a town collision floor's corners."""
        signs = []
        for (ax, az), (bx, bz) in zip(corners, corners[1:] + corners[:1]):
            cross = (bx - ax) * (z - az) - (bz - az) * (x - ax)
            if abs(cross) > 1e-6:
                signs.append(cross > 0)
        return not signs or all(s == signs[0] for s in signs)

    def _town_floor(self, point, view=None):
        x, y, z = point
        room = self._pickup_view(view)
        datasets = town_collision.find(self.overlay_data) if self.overlay_data else []
        wanted = town_collision.room_dataset(self.area_index, room - 1) if isinstance(room, int) else 0
        floors = []
        for number, dataset in enumerate(datasets):
            if number != wanted:
                continue
            for plane in dataset.planes:
                if plane.kind not in ("floor", "foothold"):
                    continue
                if self._inside_polygon(x, z, plane.corners):
                    floors.append(plane.height(x, z))
        if not floors:
            return None
        # Prefer a floor below the point, so that a bridge does not move a pickup up from the floor
        # under it. Game Y increases downwards.
        beneath = [h for h in floors if h >= y - 0.5]
        return min(beneath) if beneath else min(floors, key=lambda h: abs(h - y))

    @staticmethod
    def _scld_project(entry, point):
        """A point projected onto a plane and its cell, or None. It uses the same whole-number maths
        as f_ProjectActorOntoAreaPlane/f_ComputeAreaPlaneCellCorrection. A lane switch without a
        valid target cell returns None.
        """
        from formats.level_collision.scld_geometry import geometry

        x, y, z = (int(round(v)) for v in point)
        dx, dz = entry.xxx2 - entry.xxx1, entry.yyy2 - entry.yyy1
        gradient = entry.unkn if entry.unkn < 0x8000 else entry.unkn - 0x10000
        if abs(dx) >= abs(dz):
            x = max(min(entry.xxx1, entry.xxx2), min(max(entry.xxx1, entry.xxx2), x))
            z = entry.yyy1 + (((x - entry.xxx1) * gradient) >> 14)
        else:
            z = max(min(entry.yyy1, entry.yyy2), min(max(entry.yyy1, entry.yyy2), z))
            x = entry.xxx1 + (((z - entry.yyy1) * gradient) >> 14)
        ox, oz = entry.origin
        col, row = (x - ox) >> 6, (z - oz) >> 6
        slot = next((s for s in geometry(entry).slots if s.col == col and s.row == row), None)
        if slot is None:
            return None
        lx, lz = (x - ox) & 63, (z - oz) & 63
        if slot.flags & 2:
            lx ^= 63
        if slot.flags & 1:
            lz ^= 63
        if slot.flags & 4:
            lx, lz = lz, lx
        along = lx
        lo, hi = slot.profile & 0xFF, slot.profile >> 8
        if slot.flags & 8:
            lz = lo + (((hi - lo) * lx) >> 6)
        elif lo != 63:
            lz = int(hi * (lx - lo) / (lo ^ 63))
        else:
            return None  # native division would trap
        if slot.flags & 4:
            lx, lz = lz, lx
        if slot.flags & 2:
            lx = 63 - lx
        if slot.flags & 1:
            lz = 63 - lz
        x, z = ox + col * 64 + lx, oz + row * 64 + lz
        floors = []
        for index in slot.records:
            surface = entry.path[index]
            if not surface.kind & 1:
                continue
            if slot.flags & 8:
                height = surface.pos + ((surface.elevation * along) >> 6)
            else:
                height = surface.pos + int(surface.elevation * (along - lo) / (lo ^ 63))
            floors.append(height)
        beneath = [height for height in floors if height >= y - 0.5]
        floor = (
            min(beneath) if beneath else min(floors, key=lambda height: abs(height - y)) if floors else None
        )
        return (x, y, z), floor

    def collision_direction(self, instance, reach=1024.0):
        """(dx, dz), a unit vector in the game's axes along the collision under an instance: its
        path, or the long side of a town's floor. None if there is none.
        """
        x, y, z = instance.game_position
        if self.planes:
            from formats.level_collision.scld_geometry import geometry

            own = instance.pickup.plane - PLANE_BASE if instance.pickup is not None else None
            best = None
            for at, entry in enumerate(self.planes):
                line = geometry(entry)
                if not line.length:
                    continue
                for segment in line.segments:
                    if segment.info.role == "ceiling":
                        continue
                    a, b = np.array(segment.a, dtype=float), np.array(segment.b, dtype=float)
                    run = b[[0, 2]] - a[[0, 2]]
                    t = np.clip(np.dot((x - a[0], z - a[2]), run) / max(np.dot(run, run), 1e-9), 0, 1)
                    near = a + (b - a) * t
                    side = math.hypot(near[0] - x, near[2] - z)
                    if side > reach:
                        continue
                    distance = side + abs(near[1] - y) * 0.5 - (64.0 if at == own else 0.0)
                    if best is None or distance < best[0]:
                        best = distance, line.dir
            if best is None:
                return None
            dx, dz = best[1]
        else:
            datasets = town_collision.find(self.overlay_data) if self.overlay_data else []
            room = self._pickup_view(instance.scene)
            wanted = town_collision.room_dataset(self.area_index, room - 1) if isinstance(room, int) else 0
            floors = [
                p
                for n, d in enumerate(datasets)
                if n == wanted
                for p in d.planes
                if p.kind in ("floor", "foothold") and self._inside_polygon(x, z, p.corners)
            ]
            if not floors:
                return None
            corners = min(floors, key=lambda p: abs(p.height(x, z) - y)).corners
            dx, dz = max(
                ((b[0] - a[0], b[1] - a[1]) for a, b in zip(corners, corners[1:] + corners[:1])),
                key=lambda side: math.hypot(*side),
            )
            length = math.hypot(dx, dz)
            if not length:
                return None
            dx, dz = dx / length, dz / length
        # The way round that is nearest the world's own X (its Z, if square to that).
        return (-dx, -dz) if (dx, dz) < (0.0, 0.0) or dx < -1e-6 else (dx, dz)

    def path_at(self, point):
        """(game position on the path nearest to view `point`, its plane, the angle parallel to it)"""
        position, plane = self.pickup_position(point, 0, snap_ground=True, view=None)
        return view_point(position), plane, self._along(plane)

    def _along(self, plane):
        if not self.planes:
            return 0.0
        entry = self.planes[plane - PLANE_BASE]
        return math.degrees(math.atan2(entry.yyy1 - entry.yyy2, entry.xxx2 - entry.xxx1))

    def beside(self, point, distance):
        """The game position `distance` behind the path at view `point`: Tomba turns to the background to use
        a thing, so one that stands right on his path is out of his reach. In a town, just the floor there."""
        (x, y, z), _plane, along = self.path_at(point)
        if not self.planes:
            return x, y, z
        turn = math.radians(along)
        return round(x + distance * math.sin(turn)), y, round(z + distance * math.cos(turn))

    def door_landing(self, instance):
        """(game position, plane) of Tomba's arrival at a door."""
        at = instance.game_position
        if self.planes:
            position, plane, _along = self.path_at(view_point(at))
            return position, plane
        turn = math.radians(instance.door.turn)
        front = tuple(
            round(v)
            for v in (at[0] - DOOR_ASIDE * math.sin(turn), at[1], at[2] - DOOR_ASIDE * math.cos(turn))
        )
        floor = self._town_floor(front, None)
        return (front if floor is not None and abs(floor - at[1]) < 200 else at), 0

    def _name_door(self, instance, target, house, made):
        """Its label and where it leads; `house` is {(handler, row): (instance, number)} of the area's doors."""
        from game.objects import warps
        from gui.level.placing.door_editor import name

        key = instance.placement.handler, instance.placement.slot
        instance.label = name(instance.door.condition, house[key][1])
        if target is None:
            return
        if target.area is None:
            other = house.get((target.handler, target.slot))
            if other is None:
                return
            destination = ('door', other[0].index, other[1], '')
        else:
            level = made.get(target.page)
            destination = (
                'level',
                target.page or target.area + FIRST_AREA_CHUNK,
                (target.handler, target.slot),
                level.name if level is not None else warps.area_name(target.area),
            )
        instance.warp_destinations = (destination,)
        instance.warp_labels = (warps.destination_label(destination),)

    def collision(self, view=None, rooms=None, style=None, part=None):
        """gui.widgets.collision_overlay.Lines for what `view` shows: None the area, a scene number
        that room, "all" everything. `style` sets how it is drawn
        (collision_overlay.CollisionStyle).

        A SCLD belongs to the area; rooms have none. A town's first dataset is its streets, used
        while src_InsideWeaponlessInterior is 0 (FUN_A02__801258a4, FUN_A07__8012ee08), and the
        others are its rooms, all in one space. Each of their planes belongs to the room whose box
        contains its centre, where `rooms` is {scene: (low, high)} in world units. A plane in no box
        shows only under "all". `part` is the part of the area shown (area_parts), None for all.
        """
        from gui.widgets import collision_overlay as overlay

        lines = overlay.Lines()
        if self.area_index == MOUSE_AREA and self.area_parts and part != 1 and view in (None, "all"):
            self._field_edge(lines, style)
            if part == 0:
                return lines
        if self.area_index == TROLLEY_AREA and view in (None, "all") and self.overlay_data:
            self._trolley_track(lines, style)
        if view in (None, "all"):
            overlay.add_scld(lines, self.planes, style=style, area=self.area_index)
        elif rooms and view in rooms:
            # A room does not load its own collision (its enter routine only fills slot 15), so it
            # uses the area's SCLD at the room's position.
            chosen = self._room_planes(view, rooms[view])
            low, high = rooms[view]
            overlay.add_scld(
                lines,
                chosen,
                style=style,
                all_entries=self.planes,
                area=self.area_index,
                bounds=(low[0] - ROOM_REACH, high[0] + ROOM_REACH, low[2] - ROOM_REACH, high[2] + ROOM_REACH),
            )
        datasets = town_collision.find(self.overlay_data) if self.overlay_data else ()
        inside = ()
        if datasets and rooms and view in rooms:
            number = town_collision.room_dataset(self.area_index, view - 1)
            if number < len(datasets):
                inside = self._room_town_planes(view, datasets[number].planes)
        lines.buried = bool(datasets)
        for number, dataset in enumerate(datasets):
            for plane in dataset.planes:
                if number == 0:
                    shown = view in (None, "all")
                else:
                    shown = view == "all" or plane in inside
                if shown:
                    overlay.add_town(lines, (plane,), view_point, plain=True)
                    middle = np.array(plane.outline(), dtype=float).mean(axis=0)
                    lines.labels.append(
                        (
                            view_point(tuple(middle)),
                            (f"{{0}} {number}.{plane.index}", plane.kind, True),
                            overlay.TOWN_COLORS.get(plane.kind, overlay.TOWN_COLORS["other"]),
                        )
                    )
        return lines

    def _other_doorways(self, markers):
        """Exit markers for a town room's further doorways. A door plane's low
        five flag bits are its room, and the plane with the same flags in the
        streets is where it comes out (Circus Village's Pig Tribe's Hall has a
        door at each end, but one door actor)."""
        from formats.level_collision import town_collision

        datasets = town_collision.find(self.overlay_data) if self.overlay_data else ()
        out = []
        for marker in {m.scene: m for m in markers}.values():
            room = marker.scene - 1
            number = town_collision.room_dataset(self.area_index, room)
            if number >= len(datasets):
                continue
            streets = {p.flags: p for p in datasets[0].planes if p.kind == "door"}
            at = marker.game_position
            doors = [
                (np.mean(p.outline(), axis=0), p)
                for p in datasets[number].planes
                if p.kind == "door" and p.flags & 31 == room and p.flags in streets
            ]
            # The door nearest the actor's own marker is the one already marked.
            doors.sort(key=lambda d: float(np.hypot(d[0][0] - at[0], d[0][2] - at[2])))
            for (x, _y, z), plane in doors[1:]:
                vx, vy, vz = view_point((x, at[1], z))
                came_out = tuple(
                    float(c) for c in view_point(tuple(np.mean(streets[plane.flags].outline(), axis=0)))
                )
                out.append(
                    Instance(
                        index=-1,
                        role='spawned',
                        marker=True,
                        scene=marker.scene,
                        label=marker.label,
                        name=_tr('room exit'),
                        x=vx,
                        y=vy,
                        z=vz,
                        warp_return_position=came_out,
                        warp_destinations=marker.warp_destinations,
                        warp_labels=marker.warp_labels,
                        note=_tr(
                            'A second doorway of this room, read from the town collision: it has no door actor of its own.'
                        ),
                    )
                )
        return out

    def _standing_in(self, room):
        """The room's objects that can stand on its floor. Objects from draw code are excluded,
        because they can be anywhere.
        """
        return [
            i
            for i in self.instances
            if i.scene == room and not (i.sources and DRAWN_ID <= i.sources[0][0] < DRAWN_END)
        ]

    def _room_planes(self, view, box):
        """The SCLD planes with a floor in this room: across its box, and at a
        height something in it stands on. (The door code does not reliably say:
        most rooms set Tomba's plane only once he is walking.)"""
        from formats.level_collision.scld_geometry import geometry

        low, high = (np.asarray(v) for v in box)
        arrivals = self._arrival_planes(view - 1)
        heights = [i.game_position[1] for i in self._standing_in(view)]
        if not heights:
            return [e for e in self.planes if e.index + 1 in arrivals]
        top, bottom = min(heights) - 64, max(heights) + 700  # heights grow downward

        def under(segment):
            if segment.role != "floor":
                return False
            a, b = np.array(segment.a, dtype=float), np.array(segment.b, dtype=float)
            steps = max(2, int(np.linalg.norm(b - a) // 32))
            for point in a + (b - a) * np.linspace(0.0, 1.0, steps)[:, None]:
                at = np.array(view_point(tuple(point)))[[0, 2]]
                if (
                    top <= point[1] <= bottom
                    and np.all(at >= low[[0, 2]] - ROOM_REACH)
                    and np.all(at <= high[[0, 2]] + ROOM_REACH)
                ):
                    return True
            return False

        return [
            e for e in self.planes if e.index + 1 in arrivals or any(under(s) for s in geometry(e).segments)
        ]

    def _arrival_planes(self, room):
        """The planes (one-based) Tomba stands on where he arrives inside `room`, from the game's arrivals."""
        from pathlib import Path
        from game.objects import warps

        if not self.exe_path or not self.area_index < warps.AREAS:
            return set()
        return {
            r[4] & 0x7F
            for r in warps.spawns(Path(self.exe_path).read_bytes(), self.area_index)
            if warps.room_of(r[4]) == room
        }

    def _room_town_planes(self, view, planes):
        """The planes of a room within the set the game loads for it (see
        town_collision.room_dataset - it has no per-room list, so this part is
        by place): the floor under each thing in it and under Tomba as he comes
        in, galleries above those, then the objects on them."""

        def box(plane):
            points = np.array(plane.outline(), dtype=float)
            return points.min(axis=0), points.max(axis=0)

        boxed = [(p, *box(p)) for p in planes]
        floors = [b for b in boxed if b[0].name.lower().startswith(("yuka", "uka"))]

        def standing(room):
            points = [i.game_position for i in self._standing_in(room)]
            if self.room_entry.get(room) is not None:
                points.append(self.room_entry[room])
            found = {}
            for x, y, z in points:
                under = [
                    (low[1] - y, p, low, high)
                    for p, low, high in floors
                    if low[0] - 4 <= x <= high[0] + 4
                    and low[2] - 4 <= z <= high[2] + 4
                    and -64 <= low[1] - y <= 700
                ]  # heights grow downward
                if under:
                    _drop, p, low, high = min(under, key=lambda u: u[0])
                    found[id(p)] = (p, low, high)
            return found

        mine = standing(view)
        # A floor no room stands on is a gallery of the room it hangs over.
        taken = {key for room in {i.scene for i in self.instances if i.scene} for key in standing(room)}
        ground = list(mine.values())
        for p, low, high in floors:
            middle = (low + high) / 2
            if id(p) not in taken and any(
                f_low[0] - 64 <= middle[0] <= f_high[0] + 64
                and f_low[2] - 64 <= middle[2] <= f_high[2] + 64
                and f_low[1] - 1100 <= middle[1] <= f_low[1] + 64
                for _p, f_low, f_high in ground
            ):
                mine[id(p)] = (p, low, high)
        out = [p for p, _low, _high in mine.values()]
        for plane, low, high in boxed:
            if plane.name.lower().startswith(("yuka", "uka")):
                continue
            middle = (low + high) / 2
            # A town wall is stored 64 below its floor's height (86 of 86 in Circus
            # Village), so a storey above never matches. It may reach past the floor's edge.
            if any(
                low[0] < f_high[0]
                and high[0] > f_low[0]
                and low[2] < f_high[2]
                and high[2] > f_low[2]
                and f_low[1] - 4 <= middle[1] <= f_high[1] + 68
                for _p, f_low, f_high in mine.values()
            ):
                out.append(plane)
        return out

    def _linked_door_destinations(self, exe, overlay, handler, instance, matches, selector, cache):
        """Tower doors (A0G) come in pairs inside one area: a door's own field names the reward_type of the
        door Tomba comes out of. [('door', instance index, that number, its label)] for this one."""
        from game.objects import warps

        if handler not in cache:
            cache[handler] = warps.door_link_field(exe, overlay, handler)
        field = cache[handler]
        if field is None or len(matches) != 1 or selector is None:
            return []
        link = self.world.mem.read(matches[0].address + field, 2)
        out = []
        for other in self.instances:
            if other.index == instance.index or other.marker or other.scene != instance.scene:
                continue
            if (
                other.placement.handler
                if other.placement is not None
                else self.event_handlers.get(other.index)
            ) != handler:
                continue
            near = [
                a
                for a in self.world.actors
                if a.handler == handler
                and a.position is not None
                and np.linalg.norm(np.asarray(a.position) - other.game_position) < 1
            ]
            if len(near) == 1 and near[0].reward == link:
                out.append(('door', other.index, link, other.label))
        return out
