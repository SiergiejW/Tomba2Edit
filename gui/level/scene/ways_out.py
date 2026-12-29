"""Doors, passages and exits that lead to another level."""

import struct

import numpy as np

from game.objects import warp_doors
from game.simulation import actor_sim
from gui.i18n import tr as _tr
from gui.level.scene import addresses
from gui.level.scene.axes import view_point
from gui.level.scene.constants import COMPLETE, EVENTS_DONE, FIRST_AREA_CHUNK, TYPICAL
from gui.level.scene.instance import Instance


class WaysOutMixin:
    """The ways out of a LevelScene."""

    def _find_spawners(self, instances):
        """Which code makes the objects of each event and room."""
        # The worker serialises scenes without their emulated RAM. Retain
        # explicit native handler identities for the Events inspector.
        self.event_handlers = {}
        if self.world is not None:
            actors = [*self.world.actors]
            for room in self.world.rooms.values():
                actors.extend(room)
            for instance in instances:
                names = instance.label + ' ' + (instance.note or '')
                found = {a.handler for a in actors if self.handler_name(a.handler) in names}
                if len(found) == 1:
                    self.event_handlers[instance.index] = found.pop()
            # The scene-record variant byte (actor +0x03) each NPC was born with: the
            # shared handler's tests on it are what tell one NPC's pages from another's.
            self.event_variants = {}
            for instance in instances:
                handler = self.event_handlers.get(instance.index)
                if not handler:
                    continue
                if instance.placement is not None:
                    self.event_variants[instance.index] = instance.placement.slot
                    continue
                try:
                    here = np.array(instance.game_position, dtype=float)
                except (AttributeError, TypeError, ValueError):
                    continue
                near = [
                    a
                    for a in actors
                    if (a.born[0] if a.born else a.handler) == handler
                    and a.born is not None
                    and a.position is not None
                ]
                if not near:
                    continue
                best = min(
                    near, key=lambda a: float(np.linalg.norm(np.asarray(a.position, dtype=float) - here))
                )
                if (
                    len(near) == 1
                    or float(np.linalg.norm(np.asarray(best.position, dtype=float) - here)) <= 256
                ):
                    self.event_variants[instance.index] = best.born[1]
            # Only expose authored scene-table positions when the initialised
            # actor still stands at that record. Script-controlled positions
            # and ambiguous duplicate records remain immovable.
            spawner = self._scene_spawner()
            used = set()
            if spawner:
                tables = self.world._scene_tables(spawner)
                for instance in instances:
                    handler = self.event_handlers.get(instance.index)
                    if not handler or instance.placement is not None:
                        continue
                    scene = instance.scene or 0
                    candidates = []
                    for table in tables:
                        pointer = self.world.mem.read(table + scene * 4, 4)
                        rows = self.world._records_at(pointer)
                        if rows is None:
                            continue
                        for n, row in enumerate(rows):
                            if row[-1] != handler:
                                continue
                            offset = pointer + n * actor_sim.SCENE_RECORD - actor_sim.OVERLAY_BASE
                            if offset in used:
                                continue
                            distance = np.linalg.norm(np.array(instance.game_position) - np.array(row[4:7]))
                            if distance <= 128:
                                candidates.append((distance, offset, tuple(row[4:7])))
                    candidates = sorted(set(candidates))
                    if candidates and (len(candidates) == 1 or candidates[1][0] - candidates[0][0] > 1):
                        instance.native_scene_offset = candidates[0][1]
                        used.add(candidates[0][1])
                        instance.scene_shift = tuple(
                            int(round(a)) - b for a, b in zip(instance.game_position, candidates[0][2])
                        )

    def _add_ways_out(self, instances, numbers):
        """Doors, passages and exits that lead to another level."""
        # Departure labels come from native transition writes, independently of
        # the arrival markers above. Never infer a departure from proximity.
        if self.world is not None:
            from game.levels import new_levels, town_clone
            from game.objects import doors, warps, warp_posts

            try:
                from pathlib import Path

                exe = Path(self.exe_path).read_bytes()
                overlay = Path(self.overlay_path).read_bytes()
                # A02's walking exit is tested by the area update and has no actor. The boundary is
                # x > 10000, depth < 2800 (FUN_A02__801122a4 and its actor equivalents).
                if self.area_index == 2 and not self.grows:
                    from game.levels.area_settings import town_exit

                    target = town_exit(overlay)
                    editable_exit = target is not None
                    linked = town_clone.side(overlay)
                    if linked is not None:
                        target = (
                            2 if linked else town_clone.CHUNK - FIRST_AREA_CHUNK,
                            town_clone.linked_arrival(overlay),
                        )
                    if target is None and any(
                        d[:3] == ('area', 1, 2) for d in warps.destinations(exe, overlay, addresses.TOWN_WALK)
                    ):
                        target = (1, 2)
                    if target is not None:
                        clone_name = town_clone.TEMPLATES[town_clone.template_area(overlay)] + " (clone)"
                        destination = (
                            'area',
                            *target,
                            clone_name if linked == 0 else warps.area_name(target[0]),
                        )
                        label = warps.destination_label(destination)
                        instances.append(
                            Instance(
                                index=len(instances),
                                role='spawned',
                                label=label,
                                x=2799.0,
                                y=2000.0,
                                z=10573.0,
                                marker=True,
                                warp_labels=(label,),
                                warp_destinations=(destination,),
                                name='walking area exit',
                                editable_town_exit=editable_exit,
                                linked_clone_exit=linked is not None,
                                note=_tr(
                                    "Exit reached on foot: game x > 10000 and depth < 2800. The "
                                    "marker is at one point of that region, at the height of "
                                    "arrival #0. Destination arrival #{0}."
                                ).format(target[1]),
                            )
                        )
                # Ways out that are a region of the map: no door, no actor.
                # Every run finds the same ones; one that only feeds All leaves them to the first.
                merged_away = self.grows or self.fast and self.progress in (TYPICAL, COMPLETE, EVENTS_DONE)
                shown = {
                    d[:3]
                    for i in instances
                    for d in (i.warp_destinations or ())
                    if i.name == 'walking area exit'
                }
                for way in (
                    warps.boundary_exits(exe, overlay, self.area_index)
                    if self.area_index < warps.AREAS and not merged_away
                    else ()
                ):
                    target, arrival, bounds, plane, tests = way[:5]
                    found = warps.exit_point(exe, self.area_index, way)
                    if found is None or ('area', target, arrival) in shown:
                        continue
                    point, room = found
                    inside = target == self.area_index
                    rows = warps.spawns(exe, target)
                    if arrival < len(rows) and rows[arrival][5]:
                        warps.SECTIONS[target, arrival] = rows[arrival][5]
                    destination = (
                        self._section_destination(exe, arrival, way.came, room)
                        if inside
                        else ('area', target, arrival, warps.area_name(target))
                    )
                    label = warps.destination_label(destination)
                    region = ', '.join(
                        (
                            f'{axis} {low}..{high}'
                            if None not in (low, high)
                            else f'{axis} >= {low}' if low is not None else f'{axis} <= {high}'
                        )
                        for axis, (low, high) in bounds.items()
                        if (low, high) != (None, None)
                    )
                    vx, vy, vz = view_point(point)
                    instances.append(
                        Instance(
                            index=len(instances),
                            role='spawned',
                            marker=True,
                            label=label,
                            x=vx,
                            y=vy,
                            z=vz,
                            name='section passage' if inside else 'walking area exit',
                            scene=None if room is None else room + 1,
                            came=way.came,
                            linked_clone_exit=(
                                self.chunk_index == town_clone.CHUNK
                                and self.area_index == 1
                                and plane == 16
                                and target == 2
                                and town_clone.side(overlay) == 1
                            ),
                            warp_labels=(label,),
                            warp_destinations=(destination,),
                            note=(
                                _tr('To another section of this area: game {0}')
                                if inside
                                else _tr('Leaving the area: game {0}')
                            ).format(region)
                            + (_tr(', on plane {0}').format(plane) if plane is not None else '')
                            + _tr(". The marker is at one point of that region. All its tests: ")
                            + '; '.join(tests)
                            + '.',
                        )
                    )
                resolved = {}
                door_links = {}
                hints = None
                try:
                    from formats.text import system_messages

                    idx = getattr(self, 'idx_path', None) or str(Path(self.dat_path).with_name('TOMBA2.IDX'))
                    hints = system_messages.load_hints(self.dat_path, idx)
                except (OSError, ValueError, struct.error, KeyError):
                    pass
                actors = [(a, None) for a in self.world.actors]
                for room_number, room_actors in self.world.rooms.items():
                    actors.extend((a, room_number) for a in room_actors)
                return_markers = []
                posts = {
                    item.placement.handler: item
                    for item in instances
                    if item.placement is not None
                    and item.follow is None
                    and warp_posts.partner(overlay, item.placement.handler) is not None
                }
                numbers = {handler: number for number, handler in enumerate(sorted(posts), 1)}
                house = {
                    key: (item, number)
                    for number, (key, item) in enumerate(
                        sorted(
                            ((i.placement.handler, i.placement.slot), i)
                            for i in instances
                            if i.door is not None and i.follow is None
                        ),
                        1,
                    )
                }
                made = new_levels.levels(exe)
                for instance in list(instances):
                    if instance.pickup is not None or instance.follow is not None:
                        continue
                    handler = (
                        instance.placement.handler
                        if instance.placement is not None
                        else self.event_handlers.get(instance.index)
                    )
                    if not handler:
                        continue
                    if (
                        handler == doors.HANDLER
                        and instance.placement is not None
                        and self.area_index == doors.AREA
                    ):
                        instance.label = doors.name(instance.placement.slot) or instance.label
                    if instance.tunnel is not None:
                        instance.label = _tr('Minitta tunnel')
                        continue
                    if instance.door is not None:
                        self._name_door(
                            instance, warp_doors.link(overlay, handler, instance.placement.slot), house, made
                        )
                        continue
                    far = warp_posts.link(overlay, handler)
                    if far is not None:
                        level = made.get(far.page)
                        name = level.name if level is not None else warps.area_name(far.area)
                        destination = ('level', far.page or far.area + FIRST_AREA_CHUNK, far.handler, name)
                        instance.label = _tr('Warp post to {0}').format(name)
                        instance.warp_destinations = (destination,)
                        instance.warp_labels = (warps.destination_label(destination),)
                        continue
                    if handler in posts:
                        other = warp_posts.partner(overlay, handler)
                        if (
                            other in posts
                            and warp_posts.partner(overlay, other) == handler
                            and other != handler
                        ):
                            destination = ('post', posts[other].index, numbers[other], '')
                            instance.label = _tr('Warp post {0}').format(numbers[handler])
                            instance.warp_destinations = (destination,)
                            instance.warp_labels = (warps.destination_label(destination),)
                        continue
                    matches = [
                        a
                        for a, room_number in actors
                        if room_number == instance.scene
                        and a.handler == handler
                        and a.position is not None
                        and np.linalg.norm(np.asarray(a.position) - instance.game_position) < 1
                    ]
                    interior = (
                        matches[0].reward
                        if len(matches) == 1
                        else instance.placement.slot if instance.placement is not None else None
                    )
                    # Actor +3: one controller runs several kinds of prop, and only some of them lead anywhere.
                    slot = instance.placement.slot if instance.placement is not None else interior
                    # What the door's own fields hold, for one that keeps its destination there.
                    own = (
                        matches
                        if len(matches) == 1
                        else [
                            a
                            for a in self.world.actors
                            if instance.placement is not None
                            and a.record is not None
                            and getattr(a.record, 'offset', None) == instance.placement.offset
                        ]
                    )
                    live = (
                        None
                        if len(own) != 1
                        else (lambda offset, at=own[0].address: self.world.mem.read(at + offset, 2))
                    )
                    key = handler, interior, instance.scene, slot
                    if key not in resolved:
                        resolved[key] = warps.destinations(
                            exe,
                            overlay,
                            handler,
                            interior,
                            area=self.area_index,
                            scene=instance.scene,
                            slot=slot,
                            hints=hints,
                            read=live,
                        )
                    destinations = list(resolved[key])
                    destinations += self._linked_door_destinations(
                        exe, overlay, handler, instance, matches, interior, door_links
                    )
                    for d in destinations:
                        if d[0] == 'interior' and d[3]:
                            self.room_names.setdefault(d[1], d[3])
                    instance.warp_destinations = tuple(destinations)
                    instance.warp_labels = tuple(
                        dict.fromkeys(warps.destination_label(d) for d in destinations)
                    )
                    if instance.scene is None:
                        for destination in destinations:
                            if destination[0] != 'interior':
                                continue
                            room = destination[1]
                            if room + 1 not in self.world.rooms:
                                continue
                            return_destination = warps.destinations(
                                exe, overlay, handler, interior, area=self.area_index, scene=room + 1
                            )
                            # Walking out of a room puts Tomba back at the door he came in by. The shared
                            # controller's other area writes belong to other doors, not to this exit.
                            return_destination = [
                                d
                                for d in return_destination
                                if d[0] == 'area' and d[1] == self.area_index and d[2] == -1
                            ]
                            if not return_destination:
                                continue
                            position = list(instance.game_position)
                            # A08's shared controller explicitly shifts these
                            # doorway origins on the room side.
                            if self.area_index == 8 and handler == addresses.A08_DOORS:
                                dx, dz = {0: (0x163, 0xB2), 1: (-0x54, 0xAB), 7: (0, 0x100)}.get(room, (0, 0))
                                position[0] += dx
                                position[2] += dz
                                if room == 9:
                                    position[0], position[2] = 0x3312, 0x1CA4
                            vx, vy, vz = view_point(position)
                            return_markers.append(
                                Instance(
                                    index=-1,
                                    role='spawned',
                                    marker=True,
                                    scene=room + 1,
                                    label=_tr('warp: return to main area'),
                                    name=_tr('room exit'),
                                    x=vx,
                                    y=vy,
                                    z=vz,
                                    warp_return_position=(instance.x, instance.y, instance.z),
                                    warp_destinations=tuple(return_destination),
                                    warp_labels=tuple(warps.destination_label(d) for d in return_destination),
                                    note=_tr(
                                        "The way back through this entrance, shown inside the "
                                        "room. Tomba returns to the door he entered by, at "
                                        "({0:.0f}, {1:.0f}, {2:.0f}) in the main area."
                                    ).format(instance.x, instance.y, instance.z),
                                )
                            )
                    if destinations:
                        detail = '<br>'.join(
                            warps.destination_label(d)
                            + (
                                _tr(' (arrival #{0}; conditional native path)').format(d[2])
                                if d[0] == 'area'
                                else ''
                            )
                            for d in destinations
                        )
                        instance.note += '<br>' + detail
                        if self.area_index == 6 and handler == addresses.LOCKED_DOOR and interior == 12:
                            instance.note += _tr(
                                "<br>Leads to Large Mine Underground arrival #28 when that area "
                                "is purified (src_PurifiedAreas bit 1). Otherwise shows the "
                                "locked-door message."
                            )
                shown = {d[:3] for i in instances for d in (i.warp_destinations or ())}
                for destination, point in (
                    warps.listed_exits(exe, overlay, self.area_index)
                    if self.area_index < warps.AREAS and not merged_away
                    else ()
                ):
                    if destination[:3] in shown:
                        continue
                    vx, vy, vz = view_point(point)
                    label = warps.destination_label(destination)
                    instances.append(
                        Instance(
                            index=len(instances),
                            role='spawned',
                            marker=True,
                            label=label,
                            x=vx,
                            y=vy,
                            z=vz,
                            name='walking area exit',
                            warp_labels=(label,),
                            warp_destinations=(destination,),
                            note=_tr(
                                "A door that only exists while Tomba is in this section of the "
                                "area."
                            ),
                        )
                    )
                return_markers += self._other_doorways(return_markers)
                for marker in return_markers:
                    if any(
                        i.scene == marker.scene
                        and i.warp_destinations == marker.warp_destinations
                        and np.linalg.norm(np.array(i.game_position) - marker.game_position) < 200
                        for i in instances
                    ):
                        continue
                    marker.index = len(instances)
                    instances.append(marker)
            except (OSError, ValueError, struct.error) as error:
                self.notes.append(_tr('Warp destination analysis failed: {0}').format(error))
