"""The mouse field of the Kujara Ranch and the trolley track with its seeds."""

import struct

from game.simulation import trolley_seeds
from gui.i18n import tr as _tr
from gui.level.scene.axes import view_point
from gui.level.scene.constants import FIELD_EDGE, FIELD_FLOOR, FIELD_NET, FIELD_WALL, MOUSE_AREA, TRACK_NAMED
from gui.level.scene.instance import Instance
from gui.level.scene.shapes import captured_blend


class FieldMixin:
    """The mouse field and the trolley track of a LevelScene."""

    def _mouse_field(self, instances):
        """A0K: the Berry Nuts field - its one MDAT and the berries interior 0
        spawns over it - and the mouse house that the area's own table stands
        on the field's corner. Two parts of the area, not Area and Room 0."""
        if self.area_index != MOUSE_AREA or len(self.rooms) != 1:
            return False
        berries = [
            i
            for i in instances
            if i.scene is not None and not i.sources and i.index in self.captured_billboards
        ]
        if not berries:
            return False
        own = {i.index for i in berries}
        field = _tr('Berry Nuts field')
        self.area_parts = [field, _tr("Tiny Mouses' house")]
        for instance in berries:
            instance.scene = None
            instance.label = instance.name = _tr('{0}: projected effect').format(field)
        for instance in instances:
            if instance.scene is None:
                instance.area_part = 0 if instance.role == "room" or instance.index in own else 1
        return True

    def _add_trolley_seeds(self, instances, drew, clips):
        """A03's five Seeds of Strength, a movable row each, drawn with the
        picture their actor drew (game/simulation/trolley_seeds.py). Returns `clips`,
        the recorded effects, without them."""
        self.trolley_track = None
        if self.area_index != 3 or not self.overlay_data:
            return clips
        try:
            track = trolley_seeds.nodes(self.overlay_data)
            seeds = trolley_seeds.read(self.overlay_data)
        except (ValueError, struct.error) as error:
            self.notes.append(_tr('Seeds of Strength: {0}').format(error))
            return clips
        self.trolley_track = track
        actors = [
            a
            for a in (self.world.actors if self.world is not None else ())
            if a.polys and a.position is not None and not (a.dead or a.discarded)
        ]
        own = set()
        for number, (node, offset) in enumerate(seeds):
            at = trolley_seeds.position(track, node, offset)
            actor = next(
                (
                    a
                    for a in actors
                    if id(a) not in drew and tuple(int(round(float(v))) for v in a.position) == at
                ),
                None,
            )
            x, y, z = view_point(at)
            index = len(instances)
            label = _tr('Seed of Strength {0}').format(number + 1)
            instances.append(
                Instance(
                    index=index,
                    role="spawned",
                    label=label,
                    name=label,
                    x=x,
                    y=y,
                    z=z,
                    seed=(number, node),
                    marker=actor is None,
                )
            )
            if actor is not None:
                drew.add(id(actor))
                # Its own recorded loop; a still picture if none was kept.
                clip = getattr(self.world, "member_clips", {}).get(actor.address)
                frames = tuple(tuple(f) for f in clip) if clip else (tuple(actor.polys),)
                own.update(repr(polygon) for frame in frames for polygon in frame)
                self.captured_billboards[index] = frames
                blend = captured_blend(frames)
                if blend is not None:
                    self.captured_billboard_blends[index] = blend
        # Others share their recording: left in it, a moved seed kept a picture where it was.
        return (
            {
                family: [tuple(p for p in frame if repr(p) not in own) for frame in clip]
                for family, clip in clips.items()
            }
            if own
            else clips
        )

    def _field_edge(self, lines, style):
        """The Berry Nuts field's collision: a square Tomba can't leave."""
        from gui.widgets import collision_overlay as overlay

        style = style or overlay.CollisionStyle()
        low, high = FIELD_EDGE
        ground = [(low, low), (high, low), (high, high), (low, high)]
        for k, a in enumerate(ground):
            b = ground[(k + 1) % 4]
            feet = [view_point((x, FIELD_FLOOR, z)) for x, z in (a, b)]
            heads = [view_point((x, FIELD_FLOOR - FIELD_WALL, z)) for x, z in (b, a)]
            if style.floors:
                lines.line(*feet, overlay.PLAIN_SURFACE)
                for at in range(low + FIELD_NET, high, FIELD_NET) if k < 2 else ():
                    ends = ((at, low), (at, high)) if k else ((low, at), (high, at))
                    lines.faint.extend(view_point((x, FIELD_FLOOR, z)) for x, z in ends)
                    lines.faint_colors.extend((overlay.PLAIN_SURFACE,) * 2)
            if style.walls:
                corners = feet + heads
                for n, corner in enumerate(corners):
                    lines.line(corner, corners[(n + 1) % 4], overlay.PLAIN_WALL, vertical=True)
                if style.fill:
                    lines.fills.extend(corners[n] for n in (0, 1, 2, 0, 2, 3))
                    lines.fill_colors.extend((overlay.PLAIN_WALL,) * 6)

    def _trolley_track(self, lines, style):
        """All the trolley race has for collision: the points its trolley goes through, and how each is banked."""
        from game.simulation import trolley_seeds
        from gui.widgets import collision_overlay as overlay

        if style is not None and not style.floors:
            return
        try:
            track = trolley_seeds.nodes(self.overlay_data)
        except (ValueError, struct.error):
            return
        last = None
        for n, (at, turn) in enumerate(track):
            ends = [
                view_point(tuple(at[k] + side * turn[k][0] / 4096 for k in range(3)))
                for side in (-trolley_seeds.REACH, trolley_seeds.REACH)
            ]
            point = view_point(at)
            lines.line(*ends, overlay.PLAIN_SURFACE)
            if last is not None:
                lines.line(last, point, overlay.PLAIN_SURFACE)
            if n % TRACK_NAMED == 0:
                lines.labels.append((point, f"T{n}", overlay.PLAIN_SURFACE))
            last = point
