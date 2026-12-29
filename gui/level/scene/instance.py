"""One thing in a level: the ground, an object, or a line an object draws."""

from dataclasses import dataclass
import colorsys
import math
import re

import numpy as np

from game import labels
from game.builds import game_build
from game.simulation import actor_assembly
from gui.i18n import label as _label_text, tr as _tr
from gui.level.scene import addresses
from gui.level.scene.axes import VIEW_AXES, view_point
from gui.level.scene.constants import DRAWN_END, DRAWN_ID, MARKER_SIZE, PICKUP_HANDLER

_FILE_LABELS = None
_SLOT_LABELS = None


def file_label(content, slot=None):
    """A file's name from data/labels/*.json, without a 'Model(s)' at the end, or "".

    It is looked up by content. `slot`, a (chunk, index), finds it by position when the bytes
    differ, on builds laid out like US retail, which is all but the demos (see
    labels.LabelSet.by_slot).
    """
    global _FILE_LABELS, _SLOT_LABELS
    if _FILE_LABELS is None:
        _FILE_LABELS = {}
        for label_set in labels.builtin():
            for key, entry in label_set.entries.items():
                if entry.name and key not in _FILE_LABELS:
                    _FILE_LABELS[key] = entry.name
        _SLOT_LABELS = [s for s in labels.builtin() if s.build == game_build.REFERENCE]
    name = _FILE_LABELS.get(content or "", "")
    if not name and slot is not None and game_build.current().same_layout:
        for label_set in _SLOT_LABELS:
            entry = label_set.by_slot(*slot)
            if entry is not None and entry.name:
                name = entry.name
                break
    return _label_text(re.sub(r"\s+Models?$", "", name))


def interior_name(scene):
    """A room by the game's interior number (src_Interior), which is its scene index minus one."""
    return _tr('room {0}').format(scene - 1)


@dataclass
class SceneLine:
    """A line an actor's draw routine puts out (actor_sim.capture_lines),
    in view axes."""

    owner: int  # instance index, or None
    scene: int  # room scene, None for the area
    a: tuple
    b: tuple
    color_a: tuple
    color_b: tuple
    blended: bool = False  # semi-transparent: drawn additively
    # Of a recorded clip of lines: shown on this frame of `period`, looping.
    frame: int = None
    period: int = None


# Colours the markers are drawn in: one per object class, so a level's
# eleven signposts read as eleven of the same thing.
GOLDEN_RATIO_CONJUGATE = 0.6180339887498949


def marker_color(kind):
    """A stand-in colour for one object class - the same golden-ratio
    hue walk formats/level_collision/scld_render.py and formats/level_background/bgmp_render.py use, so
    consecutive classes land far apart on the wheel."""
    return colorsys.hsv_to_rgb((kind * GOLDEN_RATIO_CONJUGATE) % 1.0, 0.7, 1.0)


# One colour per group of like things - the list's dot, the view's marker and
# selection box all use it (instance_color). Characters and other actors
# built from their own files keep a hue per class instead.
GROUP_COLORS = {
    "area": (0.75, 0.75, 0.78),
    "chest": (1.0, 0.78, 0.2),  # chests
    "pickup": (0.3, 0.9, 1.0),  # crystals, apples: the pickup table
    "sprite": (1.0, 0.45, 0.78),  # item sprites: contents, hearts, quest items
    "asset": (0.55, 0.88, 0.4),  # parts of the area's SMST asset pack
    "effect": (0.72, 0.52, 1.0),  # geometry the game's code draws
}


def color_group(instance):
    """Which GROUP_COLORS entry an instance takes, or None for a hue per class."""
    if instance.role == "room":
        return "area"
    if instance.pickup is not None:
        return "chest" if instance.pickup.chest else "pickup"
    if instance.drawn_as_sprite:
        return "sprite"
    files = {f for f, _g in instance.sources}
    if files and all(DRAWN_ID <= f < DRAWN_END for f in files):
        return "effect"
    if files == {addresses.ASSET_PACK_ID}:
        return "asset"
    return None


def instance_color(instance):
    """(r, g, b) in 0..1 an instance is marked in, everywhere."""
    group = color_group(instance)
    return GROUP_COLORS[group] if group else marker_color(instance.marker_class)


@dataclass
class Instance:
    """One thing standing in the level.

    The first block is what it is; the second is where its geometry
    landed in the scene's shared arrays, laid out to match
    formats/models/smst_parser.SMSTGroup so the SMST viewer's buffer building
    and part-hiding work on these unchanged."""

    index: int
    role: str  # "room", "object" or "scenery"
    label: str
    # Every (file id, group index) drawn by this object. Usually one. Some objects have several
    # parts at the same position (a pole and its flame). If they are variants of one object, they
    # overlap, which is still better than a marker.
    sources: tuple = ()
    # Position of each source relative to the instance's origin, in view axes. Used for a chest's
    # lid, which is above its body (see formats/sprites/pickup_art.chest_offsets). For other objects
    # all are zero.
    offsets: tuple = ()
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    angle: float = 0.0  # degrees about Y
    placement: object = None  # the Placement record, for an object
    pickup: object = None  # the Pickup record, for a pickup
    art: object = None  # its RewardArt, for a pickup
    room: int = None  # which of the scene's MDATs, for a room
    name: str = ""  # what somebody called this model
    # Whether the geometry is already at its final position - see world_placed(). It is then drawn
    # without a transform.
    authored: bool = False
    # Built by its own code out of several parts, and posed afresh from
    # wherever the instance stands - see game/simulation/actor_assembly.py.
    assembly: object = None
    # (parent instance, which of its sprites) for a pickup riding
    # another instance's assembly.
    follow: tuple = None
    note: str = ""
    native_scene_offset: int = None
    # How far from that record its actor came to rest.
    scene_shift: tuple = (0, 0, 0)
    # Its room, as the scene index used by the area's spawner (interior number = scene - 1), or None
    # for the area itself.
    scene: int = None
    # A sprite object's picture, drawn beside the model its code also built.
    object_sprite: bool = False
    # An actor that draws nothing, marked where it stands so it can be found.
    warp_labels: tuple = ()
    warp_destinations: tuple = ()
    warp_return_position: tuple = None
    editable_town_exit: bool = False
    linked_clone_exit: bool = False
    area_part: int = None
    # A passage between sections: the arrivals (first, last) of the section it starts from.
    came: tuple = None
    marker: bool = False
    # A code-drawn effect played as a flipbook. The first row has every frame's instance, in order
    # (itself first). Each other frame has (head, frame number) and no row of its own - see
    # record_clips.
    flip_frames: tuple = ()
    flip: tuple = None
    # How the pieces of one that goes about move, for each of its flip_frames
    # (game/simulation/walks.py: Walk).
    walk: object = None
    # Four view-space corners of its picture, for a kind-0x14 quad such as a rope that does not face
    # the camera.
    quad: tuple = None
    # A chest's contents preview follows its editable pickup, independently
    # of actor assemblies and the captured simulation.
    pickup_parent: int = None
    # Which runs (FRESH, TYPICAL...) stand this up; None: there in all of them.
    states: frozenset = None
    gone: bool = False  # its own code removed it in the run this is from
    prop: tuple = None  # game/objects/props.py: Prop, for one made in the editor
    door: tuple = None  # game/objects/warp_doors.py: Door, likewise
    tunnel: tuple = None  # and Tunnel
    machine: tuple = None  # game/objects/machines.py: (Machine, Choice), likewise
    # (parent index, its own place, its parent's) of what a machine's code draws apart from it.
    rides: tuple = None
    # (seed number, track node) of a trolley Seed of Strength (game/simulation/trolley_seeds.py).
    seed: tuple = None

    @property
    def timed(self):
        """Gated or waiting on progress: its label or note includes the ⧖."""
        return "⧖" in self.label or "⧖" in (self.note or "")

    # [(first vertex, count, (x, y, z)), ...] for the parts that are not at the instance's origin -
    # filled by build().
    parts: list = None
    # (first vertex, count) or None per source - filled by build().
    spans: list = None

    first_vertex: int = 0
    vertex_count: int = 0
    first_face: int = 0
    face_count: int = 0
    bounds: tuple = ()
    tris: int = 0
    quads: int = 0
    size: int = 0
    offset: int = 0

    @property
    def source(self):
        """The first of this object's models. The panel's model box shows and sets it, and picking
        one there replaces all of them.
        """
        return self.sources[0] if self.sources else None

    @source.setter
    def source(self, value):
        self.sources = (value,) if value else ()
        self.assembly = None

    @property
    def empty(self):
        return not self.face_count

    @property
    def movable(self):
        # Something spawned is where its spawner puts it.
        return (
            self.native_scene_offset is not None
            or self.seed is not None
            or self.role not in ("room", "spawned")
        )

    @property
    def marked(self):
        """Whether it gets a marker when it has no geometry."""
        return self.movable or self.marker

    @property
    def drawn_as_sprite(self):
        """Whether the viewer draws a picture here instead of a model.

        A crystal is a sprite from the shared bank, so it is drawn separately and gets no marker.
        """
        if self.pickup is not None and self.pickup.chest:
            return False
        art = self.art
        return bool(art is not None and art.frames)

    @property
    def marker_class(self):
        """What its marker is coloured by - the object class for an
        object, the reward for a pickup, so a level's crystals read as
        crystals and its apples as apples."""
        if self.placement is not None:
            return self.placement.kind
        if self.pickup is not None:
            return self.pickup.art_reward
        return 0

    @property
    def centre(self):
        if not self.bounds:
            return (self.x, self.y, self.z)
        x0, x1, y0, y1, z0, z1 = self.bounds
        return ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)

    @property
    def radius(self):
        if not self.bounds:
            return MARKER_SIZE
        x0, x1, y0, y1, z0, z1 = self.bounds
        return max(x1 - x0, y1 - y0, z1 - z0) / 2

    def matrix(self):
        """The rotation this instance is drawn with: about Y and, for a few, about Z. The sine's
        sign is the opposite of the game's, because the viewer swaps X with Z (see view_position
        below).
        """
        if self.prop is not None:
            turn = [actor_assembly.degrees_to_units(t) for t in self.prop.turns]
            return VIEW_AXES @ actor_assembly.rot_xyz(turn) @ VIEW_AXES * self.prop.scale
        if self.placement is not None and self.placement.angle2:
            turn = [actor_assembly.degrees_to_units(t) for t in (0, self.angle, self.placement.angle2)]
            return VIEW_AXES @ actor_assembly.rot_xyz(turn) @ VIEW_AXES
        radians = math.radians(self.angle)
        cos, sin = math.cos(radians), math.sin(radians)
        return np.array([[cos, 0.0, -sin], [0.0, 1.0, 0.0], [sin, 0.0, cos]], dtype=np.float64)

    @property
    def game_position(self):
        """(x, y, z) in the game's own axes, as in its records and RAM. Shown in the editor. x/y/z
        are the viewers' axes (view_position).
        """
        return (self.z, -self.y, self.x)

    @game_position.setter
    def game_position(self, point):
        self.x, self.y, self.z = view_point(point)

    def to_record(self):
        """Write this instance's position and angle to its record, in the game's axes. The inverse
        of view_position().
        """
        record = self.placement if self.placement is not None else self.pickup
        if record is None:
            return
        record.x = int(round(self.z))
        record.y = int(round(-self.y))
        record.z = int(round(self.x))
        if self.placement is not None:
            record.angle = int(round(self.angle))
        if self.door is not None:
            self.door = self.door._replace(turn=self.angle)
        if self.tunnel is not None:
            self.tunnel = self.tunnel._replace(turn=self.angle)

    def describe(self):
        where = "({:.0f}, {:.0f}, {:.0f})".format(*self.game_position)
        if self.role == "room":
            return _tr('The room itself - {0} drawn triangles').format(self.face_count)
        files = {f for f, _g in self.sources}
        if len(self.sources) > 2 and len(files) == 1:
            # A whole character uses every group of one file, so the groups are not listed.
            model = _tr('the whole of id {0}, {1} parts').format(self.sources[0][0], len(self.sources))
        else:
            model = ", ".join(_tr('id {0} group {1}').format(f, g) for f, g in self.sources) or _tr(
                "no model known"
            )
        if self.assembly is not None:
            model = _tr('{0} parts').format(len(self.sources))
        if self.name:
            model = f"{self.name} - {model}"
        note = f"{self.note}<br>" if self.note else ""
        if self.role == "spawned":
            what = "a sprite" if self.drawn_as_sprite else model
            return f"{note}{what}, at {where}"
        if self.placement is not None and self.art is not None:
            frames = "/".join(str(f.frame) for f in self.art.frames)
            return _tr(
                "{0}<br>a sprite, not a model: frames {1}{2} of the area's bank, at "
                "{3}<br>record {4} of table {5}, at 0x{6:X} in the overlay"
            ).format(
                self.placement.describe(),
                frames,
                ' looping' if self.art.loops else '',
                where,
                self.placement.index,
                self.placement.table,
                self.placement.offset,
            )
        if self.placement is not None:
            return _tr('{0}<br>{1}, at {2}<br>{3}record {4} of table {5}, at 0x{6:X} in the overlay').format(
                self.placement.describe(),
                model,
                where,
                note,
                self.placement.index,
                self.placement.table,
                self.placement.offset,
            )
        if self.pickup is not None:
            return _tr(
                '{0}<br>{1}, at {2}<br>record {3} of pickup table {4}, at 0x{5:X} in the overlay'
            ).format(
                self.pickup.describe(self.art),
                model,
                where,
                self.pickup.index,
                self.pickup.table,
                self.pickup.offset,
            )
        return f"{model}, at {where}"


def _place(instance):
    return instance.x, instance.y, instance.z


def machine_name(machine, number):
    return f"{_tr(machine.label)} {number}"


def pickup_key(record):
    """What a pickup's model is looked up by."""
    return record.art_reward, int(record.apple), PICKUP_HANDLER


def instance_key(instance):
    """The key for saving an instance's model, or None for instances without a table record: the
    room and the scenery.
    """
    if instance.placement is not None:
        return instance.placement.key()
    if instance.pickup is not None:
        return pickup_key(instance.pickup)
    return None


def game_state(instance):
    """Where an instance stands, the way an actor holds it."""
    roll = instance.placement.angle2 if instance.placement is not None else 0
    return actor_assembly.State(
        np.array([instance.z, -instance.y, instance.x], dtype=np.float64),
        actor_assembly.degrees_to_units(instance.angle),
        actor_assembly.degrees_to_units(roll),
    )
