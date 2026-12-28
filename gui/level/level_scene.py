"""One area, assembled: the room, its background, and what stands in it.

The three viewers this replaces each show one file. A level is all of
them at once, and the pieces come from three different places:

    the room        the area's MDAT (id 8), already in world
                    coordinates - formats/geometry/mdat.py
    the background  its BGMP (id 11), which is not geometry at all but
                    a picture drawn behind everything - formats/background/
    what stands     parts of its asset-pack SMSTs, each modelled around
    in it           its own origin, put where they belong by the object
                    table in the area's overlay - game/placement.py

An INSTANCE below is one thing on screen: the room, or one part of an
SMST standing at one place. Everything the viewer draws is an instance,
and everything the panel lists is an instance, so selecting, hiding and
moving are the same operation whatever was picked.

WHAT IS PLACED AND WHAT IS NOT

An object record says where and which way round, but not what to draw
with - see game/placement.py. Running the object's own code
supplies that (game/actor_sim.py), with corrections made by eye in
labels/placements.json over it; an object with no model is still shown,
as a marker at its position,
because where a level's objects are is worth seeing whether or not we
know what each one looks like yet.

A handful of an asset pack's parts need no record: they are authored in
room coordinates rather than around their own origin - AREA_04's four
water surfaces, which are the width of the harbour - and those are put
in the scene as they are. `world_placed()` is what tells them apart.
"""
import collections
import copy
import colorsys
import json
import math
import os
import re
import struct
import sys
import time
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

import formats.geometry.mdat as mdat
from formats.archive import format_detect
from game import game_build, depth_cue, trolley_seeds
from game import labels
from game import handler_models
from game import actor_models
from game import actor_assembly
from game import actor_sim, walks
from formats.collision import town_collision
from game import environment_meshes
from formats.sprites import object_sprites
from formats.sprites import pickup_art
from psx import vram as psx_vram
from game import machines, new_npc, props, scene_cache, test_state, typical_state, warp_doors
from game import placement as placement_module
from formats.models.smst_parser import parse_smst
from gui import i18n
from gui.i18n import tr as _tr, N_, label as _label_text

# SDAT ids that are always the same thing in an area, whatever build.
ROOM_ID = 8
BACKGROUND_ID = 11
ASSET_PACK_ID = 12

# The chunk every area keeps loaded, holding what they all share -
# the chests are models out of it.
RESIDENT_CHUNK = 1

# The first chunk that is an area. The game numbers its areas from 0
# while the IDX numbers its chunks from here, and a couple of tables -
# the per-area sprite sequences among them - are indexed the game's way.
FIRST_AREA_CHUNK = 4

# How many drawn parts a file needs before it is worth trying to stand
# up as a character, and how far below its group count a skeleton may
# be - a model can carry a spare part or two its bones do not.
MIN_CHARACTER_PARTS = 3
SKELETON_SLACK = 3

# How many frames each actor's code runs for before its parts are read:
# enough for the update routines to pose them.
# Eight ticks is enough for most outdoor placements, but several purified
# room actors take a second eight-tick state transition before attaching their
# model. At eight, Donglin's six floating ghosts are all falsely reported as
# "draws nothing"; at sixteen they have the same complete six-part models the
# game displays.
SIM_FRAMES = 16

# How far from the actor that spawned it a child may stand and still be
# drawn as part of it; further than this it gets a row of its own - the
# harbour's sea plants belong to a seesaw but stand across the water.
CHILD_REACH = 2500.0
# A spawned child with this many parts, none from its parent's files, is a
# character of its own and gets its own row (SOP's 0x8010B2D4, 12 parts).
CHARACTER_PARTS = 8
CHARACTER_APART = 500.0

# The sprite banks a simulated actor can draw from - see
# gui/level/pickup_sprites.py.
RESIDENT_SPRITES = 0
AREA_SPRITES = 10

# Names for handlers, recovered by game/decomp_symbols.py, if the
# decomp has been run through it.
SYMBOLS = os.path.join(
    getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "decomp", "symbols_us.json")
# What main.py answers as the events-done worker, in a built exe.
DONE_WORKER_FLAG = "--level-done-worker"
FOREST_GHOST_ROCK_CRAB = 0x8012EF54
SIGNPOST = 0x80073CD8
TOWN_WALK = 0x801122A4
A08_DOORS, LOCKED_DOOR = 0x8011F16C, 0x8011FE54
# US retail's; another build's while it is open (game/game_build.py).
_BUILD = game_build.Addresses(
    globals(), main=("SIGNPOST",), overlay={"FOREST_GHOST_ROCK_CRAB": "A06", "TOWN_WALK": "A02", "A08_DOORS": "A08",
                                           "LOCKED_DOOR": "A06"},
    slots=("ROOM_ID", "BACKGROUND_ID", "ASSET_PACK_ID", "RESIDENT_SPRITES",
           "AREA_SPRITES"))

# An overlay's scene spawner, by its decomp name - what fills a room.
SPAWNER = re.compile(r"f_Spawn\w*ActorsFromPlacementTable$")

# A persistent chest's record: orientation mode 4 turns it by the byte the
# parser calls `plane`, shifted left 4 (FUN_8003fc78); an actor class with
# bit 0x80 is only drawn inside the interior its `persist` byte names
# (f_SpawnPersistentPickupPlacementTable, f_HandlePersistentChestActor).
CHEST_AUTHORED = 4
INTERIOR_FLAG = 0x80
# How far over a chest's origin its contents are shown, world units.
CHEST_CONTENTS_LIFT = 170.0

# How far outside the box round a room's instances one of its town
# collision planes may reach, in world units.
ROOM_REACH = 400.0

# A purified area's chunk runs the cursed area's overlay, 22 chunks before,
# with that area's bit set in src_PurifiedAreas.
PURIFIED_CHUNKS = range(0x1B, 0x23)
PURIFIED_OFFSET = 22                # a purified chunk less this is its cursed one
STOPPED_AREAS = (1, 2, 4, 5, 6, 7, 8)  # purified by the time time stops


def stopped_chunk(chunk):
    """The DAT chunk the game loads for this area while time is stopped:
    a real stopped-time save runs a purifiable area's purified chunk."""
    return chunk + PURIFIED_OFFSET if chunk - 4 in STOPPED_AREAS else chunk
# The floor material Tomba's footsteps raise a firefly from, by area number,
# and how far above it (FUN_A04__80115978 spawns 0x28 over the surface).
FIREFLY_MATERIALS = {4: 5, 6: 8}
FIREFLY_LIFT = 0x28
# The snow-depth surface a firefly floor needs in its cell - what
# f_QueryActorTerrainSurface finds over Tomba's feet - by area number.
FIREFLY_DEPTH_MATERIAL = {4: 6}
# A floor Tomba crosses under the game's control (a ladder between planes)
# has this in its kind's low byte; no footstep runs there.
AUTO_FLOOR = 0x10
# The ground firefly's replay: how many spots it rises at in one loop, and
# the frames it stays gone between flights.
FLIGHT_SPOTS = 8
FLIGHT_GAP = 45

# What the actors run from: a fresh game, every event byte done (actor_sim.progress_bytes),
# the save Tomba would arrive with (game/typical_state.py), a 100% save, or the first
# with the others' differences.
FRESH, EVENTS_DONE, BOTH = "fresh", "done", "both"
TYPICAL, COMPLETE = "typical", "complete"
RUN_NAMES = {TYPICAL: N_("typical for this level"), COMPLETE: N_("100% complete")}
# The area run with the game's "time is stopped" flag (src_CurrentArea byte 3): its palettes go grey.
TIME_STOPPED = "stopped"
AFTER_EVENTS = (N_("⧖ only with every event done - each save byte this area's "
                "code reads set to 0xFF (actor_sim.progress_bytes)"))
# actor_sim World.spawn_events; its UNPLACED.
EVENT_REACH = 256
NOT_FRESH = N_("⧖ not there in a fresh game - appears with the save: {0}")
EVENT_NOTE = (N_("⧖ stood up by its code in an event the simulation does not play - "
              "its handler, run alone on a bare record, placed it here"))
# actor_sim Actor.discarded - A05's ice cubes once the ranch is purified.
DISCARDED_NOTE = (N_("its code destroys it before any frame draws it - not in the "
                  "level as it opens, so nothing of it is drawn"))
# Rows of the two runs this close, in world units, are the same row; an
# assembly moved less than MOVED has not moved; a row further than
# MERGE_REACH outside every row of the first run stands nowhere real.
# A load slower than this is worth keeping on disc - see game/scene_cache.py.
CACHE_WORTH = 1.0
# The two runs "Both" needs share nothing, so the events-done one is given a
# process of its own (gui/level/done_worker.py) and the fresh one runs here
# meanwhile. Longer than this and it is built here instead.
DONE_WAIT = 180.0
# How many classes a loading line names before it just counts the rest.
LOG_CLASSES = 6
MERGE_GRID = 16.0
MOVED = 128.0
MERGE_REACH = 2000.0

# CodeModels scans MAIN.EXE plus an overlay's call graph. Fresh and
# events-done scenes use the exact same immutable analysis, as do cursed and
# purified chunks sharing an overlay. Keep it once per process/file version.
_CODE_MODELS = {}


def _code_models(exe_path, overlay_path):
    def stamp(path):
        info = os.stat(path)
        return os.path.normcase(os.path.abspath(path)), info.st_size, info.st_mtime_ns
    key = stamp(exe_path), stamp(overlay_path)
    model = _CODE_MODELS.get(key)
    if model is None:
        model = _CODE_MODELS[key] = handler_models.CodeModels(exe_path,
                                                               overlay_path)
    return model

# Surfaces an environment drawer builds in code (game/environment_meshes
# .py) are models of the scene's own, numbered from here.
ENVIRONMENT_ID = 0x2000
# And what an actor's draw routine put out as textured polygons, from here.
DRAWN_ID, DRAWN_END = 0x3000, 0x4000
# Game frames a second - a recorded effect clip plays a frame each.
CLIP_HZ = 30


_FILE_LABELS = None


_SLOT_LABELS = None


def file_label(content, slot=None):
    """A file's name in the tree's labels (labels/*.json, by content hash),
    less a trailing 'Model(s)' - or "".

    `slot` is (chunk, index in it): a build laid out like US retail - every
    one but the demos (game/game_build.py) - keeps the same files in
    the same places, so a file whose bytes differ is still named by where
    it is, as the tree does (labels.LabelSet.by_slot)."""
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


def _plane_kind(kind):
    return {"wall": _tr("wall", "plane kind"), "door": _tr("door", "plane kind"),
            "floor": _tr("floor", "plane kind"), "ladder": _tr("ladder", "plane kind"),
            "net": _tr("net", "plane kind"), "camera": _tr("camera", "plane kind"),
            "foothold": _tr("foothold", "plane kind"), "ball": _tr("ball", "plane kind"),
            "other": _tr("other", "plane kind")}.get(kind, kind)


def interior_name(scene):
    """A room by the game's own interior number (src_Interior), which is its
    scene index less one."""
    return _tr('room {0}').format(scene - 1)


@dataclass
class SceneLine:
    """A line an actor's draw routine puts out (actor_sim.capture_lines),
    in view axes."""
    owner: int                      # instance index, or None
    scene: int                      # room scene, None for the area
    a: tuple
    b: tuple
    color_a: tuple
    color_b: tuple
    blended: bool = False           # semi-transparent: drawn additively
    # Of a recorded clip of lines: shown on this frame of `period`, looping.
    frame: int = None
    period: int = None

# How much of an IDX chunk the trailer takes, at the end of it.
TRAILER_BYTES = 0x700

# The marker an object with no known model is drawn as, in world units.
MARKER_SIZE = 90.0
# How far past an area MDAT's box an interior may stand on it (_room_floors).
ROOM_SLACK = 512.0

# Colours the markers are drawn in: one per object class, so a level's
# eleven signposts read as eleven of the same thing.
GOLDEN_RATIO_CONJUGATE = 0.6180339887498949


def marker_color(kind):
    """A stand-in colour for one object class - the same golden-ratio
    hue walk formats/collision/scld_render.py and formats/background/bgmp_render.py use, so
    consecutive classes land far apart on the wheel."""
    return colorsys.hsv_to_rgb((kind * GOLDEN_RATIO_CONJUGATE) % 1.0, 0.7, 1.0)


# One colour per group of like things - the list's dot, the view's marker and
# selection box all use it (instance_color). Characters and other actors
# built from their own files keep a hue per class instead.
GROUP_COLORS = {
    "area": (0.75, 0.75, 0.78),
    "chest": (1.0, 0.78, 0.2),        # chests
    "pickup": (0.3, 0.9, 1.0),        # crystals, apples: the pickup table
    "sprite": (1.0, 0.45, 0.78),      # item sprites: contents, hearts, quest items
    "asset": (0.55, 0.88, 0.4),       # parts of the area's SMST asset pack
    "effect": (0.72, 0.52, 1.0),      # geometry the game's code draws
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
    if files == {ASSET_PACK_ID}:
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
    role: str                       # "room", "object" or "scenery"
    label: str
    # Every (file id, group index) this object draws. Usually one, but
    # a class can name several and they are all drawn, at the same
    # place: some objects are built from parts - a pole and its flame -
    # and the ones that are really variations read better overlapping
    # than they would as a bare marker.
    sources: tuple = ()
    # Where each of those sits relative to the instance's own origin, in
    # VIEW axes, one per source. A chest's lid is lifted off its body
    # this way (see formats/sprites/pickup_art.chest_offsets); everything else
    # draws its parts on the spot.
    offsets: tuple = ()
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    angle: float = 0.0              # degrees about Y
    placement: object = None        # the Placement record, for an object
    pickup: object = None           # the Pickup record, for a pickup
    art: object = None              # its RewardArt, for a pickup
    room: int = None                # which of the scene's MDATs, for a room
    name: str = ""                  # what somebody called this model
    # Whether the geometry is already where it belongs - see
    # world_placed(). Such a part is drawn as it is; a transform would
    # move it a second time.
    authored: bool = False
    # Built by its own code out of several parts, and posed afresh from
    # wherever the instance stands - see game/actor_assembly.py.
    assembly: object = None
    # (parent instance, which of its sprites) for a pickup riding
    # another instance's assembly.
    follow: tuple = None
    note: str = ""
    native_scene_offset: int = None
    # How far from that record its actor came to rest.
    scene_shift: tuple = (0, 0, 0)
    # Which room it is in - the scene index its area's spawner filled it
    # from, interior scene - 1 - or None for the area itself.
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
    # A passage between sections: the arrivals (first, last) of the one it leaves.
    came: tuple = None
    marker: bool = False
    # A code-drawn effect played as a flipbook: the head row carries every
    # frame's instance, in order (itself first); each other frame carries
    # (head, frame number) and has no row of its own - see record_clips.
    flip_frames: tuple = ()
    flip: tuple = None
    # How the pieces of one that goes about move, for each of its flip_frames
    # (game/walks.py: Walk).
    walk: object = None
    # Four view-space corners its picture is stretched across instead of
    # facing the camera - a kind-0x14 quad such as a rope.
    quad: tuple = None
    # A chest's contents preview follows its editable pickup, independently
    # of actor assemblies and the captured simulation.
    pickup_parent: int = None
    # Which runs (FRESH, TYPICAL...) stand this up; None: there in all of them.
    states: frozenset = None
    gone: bool = False              # its own code removed it in the run this is from
    prop: tuple = None              # game/props.py: Prop, for one made in the editor
    door: tuple = None              # game/warp_doors.py: Door, likewise
    tunnel: tuple = None            # and Tunnel
    machine: tuple = None           # game/machines.py: (Machine, Choice), likewise
    # (parent index, its own place, its parent's) of what a machine's code draws apart from it.
    rides: tuple = None
    # (seed number, track node) of a trolley Seed of Strength (game/trolley_seeds.py).
    seed: tuple = None

    @property
    def timed(self):
        """Gated or waiting on progress: its label or note carries the ⧖."""
        return "⧖" in self.label or "⧖" in (self.note or "")

    # [(first vertex, count, (x, y, z)), ...] for the parts that sit off
    # the instance's origin - filled by build().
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
        """The first of this object's models - what the panel's model
        box shows and sets, since picking one there means "draw this and
        nothing else"."""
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
        return (self.native_scene_offset is not None or self.seed is not None
                or self.role not in ("room", "spawned"))

    @property
    def marked(self):
        """Whether it gets a marker when it has no geometry."""
        return self.movable or self.marker

    @property
    def drawn_as_sprite(self):
        """Whether the viewer hangs a picture here rather than geometry.

        A crystal has no model to build into the scene's arrays - it is
        a sprite out of the shared bank - so it is drawn its own way and
        must not get a marker on top of it."""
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
        """The rotation this instance is drawn with.

        A record turns it about Y and, a few, about Z. The sine's sign is
        flipped against the game's own matrix because the axes are: a
        packet's three coordinates are read back to front and Y negated
        (see formats/geometry/mdat.py and view_position below), and swapping X
        with Z reverses which way a turn about Y goes."""
        if self.prop is not None:
            turn = [actor_assembly.degrees_to_units(t) for t in self.prop.turns]
            return VIEW_AXES @ actor_assembly.rot_xyz(turn) @ VIEW_AXES * self.prop.scale
        if self.placement is not None and self.placement.angle2:
            turn = [actor_assembly.degrees_to_units(t) for t in (0, self.angle, self.placement.angle2)]
            return VIEW_AXES @ actor_assembly.rot_xyz(turn) @ VIEW_AXES
        radians = math.radians(self.angle)
        cos, sin = math.cos(radians), math.sin(radians)
        return np.array([[cos, 0.0, -sin],
                         [0.0, 1.0, 0.0],
                         [sin, 0.0, cos]], dtype=np.float64)

    @property
    def game_position(self):
        """(x, y, z) in the game's own axes - what its records and RAM hold,
        and so what the editor shows. x/y/z are the viewers' (view_position)."""
        return (self.z, -self.y, self.x)

    @game_position.setter
    def game_position(self, point):
        self.x, self.y, self.z = view_point(point)

    def to_record(self):
        """Write this instance's position and angle back onto its
        record, in the game's own axes - the inverse of
        view_position()."""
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
            # A whole character, which is every group of one file - too
            # many to list, and listing them says nothing anyway.
            model = _tr('the whole of id {0}, {1} parts').format(self.sources[0][0], len(self.sources))
        else:
            model = (", ".join(_tr('id {0} group {1}').format(f, g) for f, g in self.sources)
                     or _tr("no model known"))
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
            return (_tr("{0}<br>a sprite, not a model: frames {1}{2} of the area's own bank, at {3}<br>record {4} of table {5}, at 0x{6:X} in the overlay").format(self.placement.describe(), frames, ' looping' if self.art.loops else '', where, self.placement.index, self.placement.table, self.placement.offset))
        if self.placement is not None:
            return (_tr('{0}<br>{1}, at {2}<br>{3}record {4} of table {5}, at 0x{6:X} in the overlay').format(self.placement.describe(), model, where, note, self.placement.index, self.placement.table, self.placement.offset))
        if self.pickup is not None:
            return (_tr('{0}<br>{1}, at {2}<br>record {3} of pickup table {4}, at 0x{5:X} in the overlay').format(self.pickup.describe(self.art), model, where, self.pickup.index, self.pickup.table, self.pickup.offset))
        return f"{model}, at {where}"


def _place(instance):
    return instance.x, instance.y, instance.z


def machine_name(machine, number):
    return f"{_tr(machine.label)} {number}"


def donor_page(chunk_index, exe_path, overlay_path):
    """The template of a level the project adds, None for the game's own."""
    from game import new_levels
    if chunk_index is None or chunk_index < new_levels.FIRST or not exe_path or not overlay_path:
        return None
    with open(exe_path, "rb") as exe, open(overlay_path, "rb") as overlay:
        return new_levels.donor(chunk_index, exe.read(), overlay.read())


def area_files(idx_path, chunk_index):
    """(dat_start, [(file index, id, offset, size), ...]) for one area.

    The same SDAT walk formats/archive/idx_parser.py does when it builds the
    tree, without building one - the Level Editor is handed an area
    rather than a row."""
    with open(idx_path, "rb") as idx:
        idx.seek(chunk_index * 0x800)
        _img0, _img1, start, end, count = struct.unpack("<5I", idx.read(20))
        if not count or end <= start:
            return start, []
        pointers = struct.unpack(f"<{count}I", idx.read(count * 4))
    entries = [(v >> 24, v & 0xFFFFFF) for v in pointers]
    files = []
    for i, (file_id, offset) in enumerate(entries):
        following = entries[i + 1][1] if i + 1 < len(entries) else end - start
        files.append((i, file_id, offset, following - offset))
    return start, files


def trail_files(idx_path, chunk_index):
    """[(address, size), ...] for every file in an area's trailer.

    The trailer is the last 0x700 bytes of the area's IDX chunk, holding
    start/end pairs of absolute DAT addresses - the same walk
    formats/archive/idx_parser.py does to build the NN_TRAIL folder."""
    with open(idx_path, "rb") as idx:
        idx.seek(chunk_index * 0x800 + (0x800 - TRAILER_BYTES))
        raw = idx.read(TRAILER_BYTES)
    if len(raw) < TRAILER_BYTES:
        return []
    values = struct.unpack(f"<{TRAILER_BYTES // 4}I", raw)
    return [(values[i], values[i + 1] - values[i])
            for i in range(0, len(values) - 1, 2)
            if values[i + 1] > values[i]]


def room_entries(idx_path, dat_path, chunk_index):
    """Every MDAT that makes up this area's level, as
    [(address, size, where it came from), ...].

    All of them, not the first: an area's level is often several MDATs
    that stand together in one world. The Water Temple keeps its rooms
    in the TRAIL rather than in the SDAT at all; the Ranch Area has the
    room and the flight over it; the Ranch Summit has the main level and
    the minigame. They share a SCLD between them, which is what says
    they belong in the same space.

    The SDAT ones come from formats.geometry.mdat.area_mdat_entries, which finds
    them by the 0xFFFF at the head of a drawmap rather than by id -
    theirs is usually 8 but not always. The trailer's have no id at all,
    so they are read the way the tree reads them, out of their own
    bytes."""
    out = []
    try:
        start, files = area_files(idx_path, chunk_index)
        ids = {index: file_id for index, file_id, _o, _s in files}
        found = mdat.area_mdat_entries(idx_path, dat_path, chunk_index)
    except (OSError, ValueError, struct.error):
        return []
    for index, dat_start, offset, size in sorted(
            found, key=lambda e: (ids.get(e[0]) != ROOM_ID, e[0])):
        out.append((dat_start + offset, size, f"id {ids.get(index, '?')}"))
    for address, size in trail_files(idx_path, chunk_index):
        try:
            best = format_detect.identify_at(dat_path, address, size)
        except (OSError, ValueError, struct.error):
            continue
        if best and best[0].kind == "MDAT":
            out.append((address, size, _tr('trail 0x{0:X}').format(address)))
    return out


# A pickup has no handler of its own - one routine draws them all and
# picks the model off the reward - so a binding covers every pickup of
# one reward at once. Keyed in the same shape a placement's is, with a
# handler of 0 to tell the two apart: a real handler is an address.
PICKUP_HANDLER = 0


def pickup_key(record):
    """What a pickup's model is looked up by."""
    return record.art_reward, int(record.apple), PICKUP_HANDLER


def instance_key(instance):
    """What an instance's model is remembered under, or None for the
    ones that aren't placed by a table - the room and the scenery."""
    if instance.placement is not None:
        return instance.placement.key()
    if instance.pickup is not None:
        return pickup_key(instance.pickup)
    return None


# A chest carries no angle of its own. The game projects it onto one of
# the area's collision planes and takes the heading from that plane's
# span - ratan2(z1 - z0, x1 - x0) over the plane descriptor's first four
# halfwords, negated (f_ApplyAreaPlaneDirectionToActor, and the
# `-DAT_1f8001a0` at the end of it). The record's `plane` byte numbers
# the planes from one, so it is one past the SCLD entry it means.
#
# Measured against savestates: exact on all fourteen of AREA_04's chests
# and on every AREA_05 chest whose actor had finished starting up.
PLANE_BASE = 1
DOOR_ASIDE, SIGN_ASIDE = 110, 200       # how far behind the path things to use are put; the game's signs: 170-300

# How far outside its own box a plane still counts as containing a
# point - the slack f_SelectAreaPlaneContainingPosition allows on each
# side when it has to find the plane rather than being told it.
PLANE_SLACK = 0x80


def plane_heading(entry):
    """The heading a plane gives whatever stands on it, in degrees."""
    across = entry.xxx2 - entry.xxx1
    along = entry.yyy2 - entry.yyy1
    if not across and not along:
        return 0.0
    return -math.degrees(math.atan2(along, across)) % 360.0


def view_offset(offset):
    """A displacement in the game's axes, in the viewers'.

    The same swap view_position() does, without the move: X and Z change
    places and Y flips."""
    x, y, z = offset
    return (z, -y, x)


def door_offset(door):
    """How far a door's model is from the place the door stands at."""
    return view_offset((door.hinge[0], -door.lift, door.hinge[1]))


# Game axes to view axes and back - its own inverse.
VIEW_AXES = np.array([[0.0, 0.0, 1.0], [0.0, -1.0, 0.0], [1.0, 0.0, 0.0]])


# How far off the ground the game's lowest crystals and apples are, and the least width
# of an object something can be dropped onto (a bridge, not a villager).
CRYSTAL_HOVER, APPLE_HOVER, PLATFORM = 128, 76, 256


def view_point(point):
    """A world point in the game's axes, in the viewers'."""
    return float(point[2]), float(-point[1]), float(point[0])


def game_state(instance):
    """Where an instance stands, the way an actor holds it."""
    roll = instance.placement.angle2 if instance.placement is not None else 0
    return actor_assembly.State(
        np.array([instance.z, -instance.y, instance.x], dtype=np.float64),
        actor_assembly.degrees_to_units(instance.angle),
        actor_assembly.degrees_to_units(roll))


# How close a spawned actor must stand to a pickup record to be it.
PICKUP_MATCH = 100.0


MOUSE_AREA = 20                 # A0K, the Tiny Mouses' Berry Nuts minigame
# FUN_A0K__8010c674 holds Tomba between these on the field, x and z alike; the
# overlay's planes are the mouse house's (both of its datasets are the same one).
FIELD_EDGE = (6000, 26000)
FIELD_NET = 2000                # its ground is drawn as a net this wide
TROLLEY_AREA, TRACK_NAMED = 3, 10       # A03; every how many of the track's points say their number
FIELD_FLOOR, FIELD_WALL = -1472, 600        # the MDAT's ground; how tall the edge is drawn


def _mostly_outside(box, main):
    """Whether less than half of `box`'s volume lies inside `main`."""
    (lo, hi), (mlo, mhi) = box, main
    size = np.maximum(hi - lo, 1.0)
    shared = np.maximum(np.minimum(hi, mhi) - np.maximum(lo, mlo), 0.0)
    return float(np.prod(shared) / np.prod(size)) < 0.5


def _at_origin(position):
    return position is None or (abs(position[0]) < 1 and abs(position[2]) < 1)


def drawn_model(polys, to_view, uv_frames=None):
    """A one-group model of captured textured polygons (actor_sim
    .textured_primitives), both windings, or None for none. Page and blend
    mode are the packet's own page word; `uv_frames` is actor_sim's
    {CLUT word: steps}, kept by CLUT address."""
    model = {"vertices": [], "vertex_colors": [], "texture_coords": [], "faces": [],
             "texture_info": [], "face_flags": [], "tri_count": 0, "quad_count": 0}
    for corners, uvs, colours, clut, blended, page_word in polys:
        address = (actor_sim.SOLID_CLUT if clut == actor_sim.SOLID_CLUT else
                   environment_meshes.clut_address(clut))
        page, blend = page_word & 0x1F, (page_word >> 5) & 3
        base = len(model["vertices"])
        for point, (u, v), colour in zip(corners, uvs, colours):
            model["vertices"].append(list(to_view(np.asarray(point, dtype=np.float64))))
            model["vertex_colors"].append(list(colour))
            model["texture_coords"].append(psx_vram.atlas_uv(u, v, page))
        info = (page, address, blended, blend)
        # A quad is triangles 0-1-2 and 1-3-2.
        triangles = ((0, 1, 2), (1, 3, 2)) if len(corners) == 4 else ((0, 1, 2),)
        for triangle in triangles:
            for winding in (triangle, triangle[::-1]):
                model["faces"].append([base + t for t in winding])
                model["texture_info"].append(info)
                model["face_flags"].append(0)
        model["quad_count" if len(corners) == 4 else "tri_count"] += 1
    if not model["faces"]:
        return None
    model["uv_frames"] = {environment_meshes.clut_address(clut): steps
                          for clut, steps in (uv_frames or {}).items()}
    model["groups"] = [SimpleNamespace(
        index=0, first_vertex=0, vertex_count=len(model["vertices"]),
        first_face=0, face_count=len(model["faces"]), tris=model["tri_count"],
        quads=model["quad_count"], size=0, offset=0, empty=False)]
    return model


def camera_facing_frames(frames, tolerance=2.0):
    """Whether captured polygons are projected sprite cards.

    Capture uses an identity camera, so a projected sprite is an XY card at
    one depth. World geometry (floors, chains, meshes) has real depth. This
    geometric test recovers fire, glare and steam as billboards without a
    handler-name exception.
    """
    polygons = [poly for frame in frames for poly in frame]
    if not polygons:
        return False
    for corners, _uvs, _colours, _clut, _blended, _page in polygons:
        points = np.asarray(corners, dtype=np.float64)
        if len(points) not in (3, 4) or np.ptp(points[:, 2]) > tolerance:
            return False
        if np.ptp(points[:, 0]) < 1 or np.ptp(points[:, 1]) < 1:
            return False
    return True


def _box(polys):
    points = np.asarray([q for poly in polys for q in poly[0]], dtype=np.float64)
    return (*points[:, :2].min(axis=0), *points[:, :2].max(axis=0))


def _near_groups(boxes, gap):
    """Indices of `boxes` (x0, y0, x1, y1) linked by coming within `gap`."""
    boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
    if not len(boxes):
        return []
    # An animation repeats most boxes frame after frame: flood each once.
    unique, inverse = np.unique(boxes, axis=0, return_inverse=True)

    def near(box, others):
        return ((others[:, 0] <= box[2] + gap) & (others[:, 2] >= box[0] - gap)
                & (others[:, 1] <= box[3] + gap) & (others[:, 3] >= box[1] - gap))

    label = np.zeros(len(unique), dtype=np.int64)
    left = np.arange(len(unique))
    count = 0
    while len(left):
        queue, left = [left[0]], left[1:]
        label[queue[0]] = count
        reach = unique[queue[0]].copy()         # the group's whole extent
        while queue and len(left):
            hit = near(unique[queue.pop()], unique[left])
            found = left[hit]
            if len(found):
                label[found] = count
                queue.extend(found.tolist())
                left = left[~hit]
                reach[:2] = np.minimum(reach[:2], unique[found, :2].min(axis=0))
                reach[2:] = np.maximum(reach[2:], unique[found, 2:].max(axis=0))
            elif not near(reach, unique[left]).any():
                break
        count += 1
    groups = {}
    for i, name in enumerate(label[inverse.reshape(-1)].tolist()):
        groups.setdefault(name, []).append(i)
    return list(groups.values())


def family_groups(polys, families, clips, gap=1024.0):
    """[(still polygons, [family, ...])] - a bucket's still polygons and whole
    clip families, grouped by where they draw. One group if they are close."""
    units = [("poly", poly) for poly in polys] + [
        ("family", family) for family in families
        if any(frame for frame in clips[family])]
    if len(units) < 2:
        return [(polys, families)]
    boxes = [_box([what]) if kind == "poly"
             else _box([p for frame in clips[what] for p in frame])
             for kind, what in units]
    groups = _near_groups(boxes, gap)
    if len(groups) < 2:
        return [(polys, families)]
    return [([units[i][1] for i in group if units[i][0] == "poly"],
             [units[i][1] for i in group if units[i][0] == "family"])
            for group in groups]


def spatial_parts(frames, gap=1024.0):
    """`frames` split into groups whose polygons never come within `gap`
    of each other on screen, over the whole clip; [frames] if one group."""
    boxes, owners = [], []
    for f, frame in enumerate(frames):
        for p, poly in enumerate(frame):
            boxes.append(_box([poly]))
            owners.append((f, p))
    if len(boxes) < 2:
        return [frames]
    groups = _near_groups(boxes, gap)
    if len(groups) < 2:
        return [frames]
    sets = [{owners[i] for i in members} for members in groups]
    return [[[poly for p, poly in enumerate(frame) if (f, p) in members]
             for f, frame in enumerate(frames)]
            for members in sets]


def captured_blend(frames):
    """The PSX blend mode used by a captured sprite, or None."""
    modes = [((page >> 5) & 3) for frame in frames
             for _corners, _uvs, _colours, _clut, blended, page in frame
             if blended]
    return collections.Counter(modes).most_common(1)[0][0] if modes else None


def view_position(record):
    """A placement record's (x, y, z) in the space the viewers draw in.

    The two do not agree, and neither is wrong: a packet holds its
    coordinates in an order formats/geometry/mdat.py reads back to front, with Y
    negated, so a model's X is the game's Z and its Z the game's X. The
    records are in the game's order.

    Measured rather than assumed. Against AREA_04's room, reading the
    records as they stand leaves a third of the level's objects outside
    it and a typical object 5,400 units from the nearest bit of room -
    half the level away. Swapped, 94% are inside it and the typical
    object is 187 units off the geometry, which is under one Tomba. The
    same test on AREA_06 and AREA_08 says the same thing."""
    return float(record.z), float(-record.y), float(record.x)


def world_placed(group, room_bounds):
    """Whether an asset pack's part is already standing where it goes.

    Almost every part of an SMST is modelled around its own origin, and
    something else has to say where it belongs. The exceptions are the
    ones there is only ever one of - a water surface across a whole
    harbour - which are authored in room coordinates instead.

    Which is which is measured, since nothing in the file says: a part
    that straddles the origin is modelled around it, and a part whose
    middle lands inside the room it belongs to, further from the origin
    than it is wide, is where it is because someone put it there."""
    if not group.bounds or not room_bounds:
        return False
    x0, x1, y0, y1, z0, z1 = group.bounds
    rx0, rx1, _ry0, _ry1, rz0, rz1 = room_bounds
    if x0 <= 0 <= x1 and z0 <= 0 <= z1:
        return False
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    if math.hypot(cx, cz) <= max(x1 - x0, z1 - z0) / 2:
        return False
    return rx0 <= cx <= rx1 and rz0 <= cz <= rz1


def _bounds(vertices):
    if not len(vertices):
        return ()
    array = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
    low, high = array.min(axis=0), array.max(axis=0)
    return (low[0], high[0], low[1], high[1], low[2], high[2])


def scene_name(dat_path, idx_path, chunk_index, overlay_path, exe_path, progress, fast=False):
    """The key a scene is kept under in game/scene_cache.py."""
    return scene_cache.key(dat_path, idx_path, chunk_index, overlay_path or "",
                           exe_path or "", progress, i18n.language, "run-states-v2",
                           os.path.join(os.path.dirname(dat_path), "tombadict.json"),
                           *(("fast-static-v5",) if fast else ()))


def _start_run(dat_path, idx_path, chunk_index, overlay_path, exe_path, progress, fast):
    """Start another progress's run beside this one - see gui/level/done_worker.py.
    It leaves its scene in the cache; None if it could not be started."""
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # A built exe has no -m: main.py hands it DONE_WORKER_FLAG instead.
    command = ([sys.executable, DONE_WORKER_FLAG] if getattr(sys, "frozen", False)
               else [sys.executable, "-m", "gui.level.done_worker"])
    try:
        return subprocess.Popen(
            command + [dat_path, idx_path, str(chunk_index), overlay_path, exe_path,
                       progress, str(int(fast)), str(os.getpid())],
            env=dict(os.environ, TOMBA2EDIT_LANGUAGE=i18n.language),
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return None


class LevelScene:
    """Everything one area draws, and the instances it is made of."""

    def __init__(self):
        self.chunk_index = None
        self._donor = None               # a new level's template page
        self.dat_path = None
        self.overlay_path = None
        self.overlay_data = b""
        # Which build the disc is - see game/game_build.py.
        self.build_name = game_build.REFERENCE
        # The area's actors, run - see game/actor_sim.py.
        self.world = None
        self._symbols = None
        self._own_symbols = None
        self.dat_start = 0
        self.dat_end = 0
        self.files = []                 # (index, id, offset, size)
        self.by_id = {}                 # id -> (offset, size)
        # {file id: the parsed SMST}, filled as models are asked for.
        self.models = {}
        # {file id: content hash} - what a name is filed under, since a
        # file id means a different thing in every area.
        self.content = {}
        # Every MDAT this area's level is made of - see room_entries().
        self.rooms = []
        self.placements = []
        self.pickups = []               # the crystals and apples
        # {reward: RewardArt} - what each pickup is and how it is
        # drawn, out of MAIN.EXE. See formats/sprites/pickup_art.py.
        self.reward_art = {}
        # {chest kind: ((file, group), ...)} - a chest's body and lid,
        # which unlike a crystal's sprite are models we can just draw.
        self.chest_models = {}
        # Where a chest's body and lid sit, already in view axes.
        self.chest_offsets = ()
        # The area's collision planes, for the chests' headings.
        self.planes = []
        # {handler: [Sequence, ...]} for the classes that are sprites
        # rather than models - see formats/sprites/object_sprites.py.
        self.sprite_classes = {}
        # MAIN.EXE, kept for the skeletons a character is stood up on.
        self.exe_path = None
        # {file id: ([(file, group), ...], offsets)} - a whole character
        # assembled, or None where the file is not one.
        self._characters = {}
        # {"12:7": name} - what things have been called by hand.
        self.model_names = {}
        # {handler: Build} for the classes the code builds whole - see
        # game/actor_models.py.
        self.actor_builds = {}
        # {file id: (dat_start, (offset, size))} for the resident chunk,
        # which every area keeps loaded - see model().
        self.resident = {}
        # {file id: (chunk, index in it)} - where a name is looked up when
        # this build's bytes differ from the labelled one's (file_label).
        self.slots = {}
        self.bindings = {}
        # Where each binding came from - "code" or "corrected".
        self.binding_source = {}
        self.code = None
        self.instances = []
        self.background = None          # a BGMPFile, or None
        self.notes = []                 # what didn't load, for the panel
        self.progress = FRESH
        # scene -> records in its table, None for no table - see
        # actor_sim.World.run_rooms; rooms with nothing drawn still listed.
        self.room_tables = {}
        self.room_entry = {}        # scene -> where the room's own code puts Tomba
        self.room_entry_flags = {}
        # {room (src_Interior): the name the game prints at its door}, from the System hint table
        self.room_names = {}
        # {drawn model id: the captured polygons it was built from} - what a
        # sprite rip cuts out of VRAM (formats/sprites/sprite_rip.py).
        self.drawn_polys = {}
        # {instance index: polygon frames}. Projected sprites are converted
        # into true camera-facing billboards once the area's VRAM is present.
        self.captured_billboards = {}
        self.captured_billboard_blends = {}
        # {interior scene: room instances drawn under it} - see _room_floors.
        self.room_floors = {}
        # Names of the Area view's parts, None for "Part N" - see _area_parts.
        self.area_parts = []
        # A03's track nodes, for its Seeds of Strength - see game/trolley_seeds.py.
        self.trolley_track = None
        # For gui/level/scene_growth.py: what it was made of, its name in the cache, and whether it is a part of a load.
        self.made, self.kept_as, self.grows = None, None, False

    # --- loading ------------------------------------------------------

    def load(self, dat_path, idx_path, chunk_index, overlay_path=None,
             exe_path=None, progress=FRESH, publish=None, fast=False):
        """Read one area. Never raises for a missing piece - an area
        with no background, no overlay or no asset pack is still worth
        opening, and the notes say what was not there.

        `fast` initialises native actors and interiors without recording
        effects or animation loops. BOTH then holds every run, and each row
        its `states`, so Progress is only a filter in Edit mode."""
        self.__init__()
        self.dat_path = dat_path
        self.chunk_index = chunk_index
        self.overlay_path = overlay_path
        self.exe_path = exe_path
        self._donor = donor_page(chunk_index, exe_path, overlay_path)
        self.progress = progress
        self.fast = fast
        # Every address the loaders know is US retail's until this says
        # which build the disc is.
        self.build_name = game_build.use(exe_path).name

        # The same area, built from the same disc and the same code, is the
        # same scene - game/scene_cache.py keeps it.
        made_of = dat_path, idx_path, chunk_index, overlay_path, exe_path
        name = scene_name(*made_of, progress, fast)
        kept = scene_cache.read(name)
        if kept is not None:
            self.__dict__.update(kept)
            return self
        started = time.perf_counter()
        others, runs = (), []
        if progress == BOTH and overlay_path and exe_path:
            others = [p for p in ((TYPICAL, COMPLETE, EVENTS_DONE) if fast else (EVENTS_DONE,))
                      if p != TYPICAL or self._save_state(p).changes() != test_state.State().changes()]
            if scene_cache.enabled and (fast or publish is None):
                runs = [run for p in others if not scene_cache.kept(scene_name(*made_of, p, fast))
                        and (run := _start_run(*made_of, p, fast)) is not None]

        dat_start, files = area_files(idx_path, chunk_index)
        self.dat_start = dat_start
        self.dat_end = dat_start + max((o + s for _i, _f, o, s in files),
                                       default=0)
        self.files = files
        self.by_id = {}
        for index, file_id, offset, size in files:
            self.by_id.setdefault(file_id, (offset, size))
            self.slots.setdefault(file_id, (self.native_chunk, index))

        resident_start, resident = area_files(idx_path, RESIDENT_CHUNK)
        for index, file_id, offset, size in resident:
            self.resident.setdefault(file_id, (resident_start, (offset, size)))
            self.slots.setdefault(file_id, (RESIDENT_CHUNK, index))

        for address, _size, where in room_entries(idx_path, dat_path, chunk_index):
            try:
                self.rooms.append((where, mdat.exportMDAT(address, dat_path)))
            except Exception as e:
                self.notes.append(_tr("the MDAT at {0} wouldn't read: {1}").format(where, e))
        if not self.rooms:
            self.notes.append(_tr("this area has no room MDAT"))

        if overlay_path:
            try:
                with open(overlay_path, "rb") as f:
                    self.overlay_data = f.read()
            except OSError:
                pass
            self.placements = placement_module.load_placements(overlay_path, exe_path, self.area_index)
            if publish is not None and not fast:
                self.instances = [Instance(index=n, role="room",
                    label=_tr('Area ({0})').format(where), room=n)
                    for n, (where, _room) in enumerate(self.rooms)]
                for record in self.placements:
                    x, y, z = view_point(record.position)
                    self.instances.append(Instance(index=len(self.instances),
                        role="object", label=f"{record.kind}.{record.slot}",
                        placement=record, marker=True, x=x, y=y, z=z,
                        angle=record.angle))
                publish(self, _tr("Room and placement markers"))
            if not self.placements:
                self.notes.append(
                    _tr("the overlay holds no object table - a few small areas "
                    "place nothing"))
            self._bind(overlay_path, exe_path)
            try:
                with open(overlay_path, "rb") as f:
                    self.sprite_classes = object_sprites.by_handler(
                        f.read(), [r.handler for r in self.placements])
            except OSError:
                pass
            # The crystals and the apples are a table of their own, and
            # MAIN.EXE is what says where it is.
            if exe_path:
                self.pickups = placement_module.load_pickups(overlay_path,
                                                             exe_path)
                try:
                    with open(overlay_path, "rb") as f:
                        raw = f.read()
                    self.reward_art = pickup_art.reward_art(
                        exe_path, overlay=raw, area=self.area_index)
                    self.chest_models = pickup_art.chest_models(exe_path)
                    self.chest_offsets = tuple(
                        view_offset(o)
                        for o in pickup_art.chest_offsets(exe_path))
                except pickup_art.PickupArtError as e:
                    self.notes.append(_tr("couldn't read the reward table: {0}").format(e))
        else:
            self.notes.append(
                _tr("no overlay for this area, so nothing says where its objects "
                "stand"))

        # Wanted before the instances are built: a chest takes its
        # heading off the plane it stands on.
        self.planes = self._load_planes(idx_path, dat_path, chunk_index)
        self.model_names = placement_module.load_model_names()
        if overlay_path and exe_path:
            self.world = self._simulate(idx_path, publish)

        self._built_model = None
        self._build_instances()
        self._mark_states(FRESH if progress == BOTH else progress)
        if progress == BOTH:
            # The scene in hand is the complete Fresh result before the Done
            # differences are merged. Keep it under its own key too; the Done
            # worker already keeps its result. One default Both load therefore
            # makes all three Progress choices instant afterwards.
            fresh_name = scene_name(*made_of, FRESH, fast)
            fresh_state = {k: v for k, v in self.__dict__.items()
                           if k != "world"}
            fresh_state["progress"] = FRESH
            fresh_state["held_states"] = (FRESH,)
            scene_cache.write(fresh_name, fresh_state)
        if progress == BOTH and self.world is not None:
            # Edit mode's other runs are about done by now: showing this first only delays them.
            if publish is not None and not fast:
                publish(self, _tr("Fresh scene ready; loading completed-event variants"))
            for run in runs:
                try:
                    run.wait(timeout=DONE_WAIT)
                except Exception:
                    run.kill()
            if fast and TYPICAL not in others:
                # It arrives with a fresh save: the run in hand is that one too.
                for i in self.instances:
                    if i.states:
                        i.states |= {TYPICAL}
            # Built beside this one, or built here now - either way it is the
            # same scene, and the cache has it if the run finished.
            for other in others:
                self._merge(LevelScene().load(*made_of, other, fast=fast), other)
            self.held_states = (FRESH, TYPICAL, COMPLETE) if fast else (FRESH,)
            if fast:
                from gui.level import scene_growth
                self.made, self.kept_as = scene_growth.made_of(dat_path, idx_path, chunk_index, exe_path), name
        if time.perf_counter() - started > CACHE_WORTH:
            scene_cache.write(name, {k: v for k, v in self.__dict__.items()
                                     if k != "world"})
        return self

    def _save_state(self, progress):
        """The test_state.State a TYPICAL or COMPLETE run starts from, else None."""
        if progress == TYPICAL:
            return typical_state.typical(self.area_index, int(self.native_chunk in PURIFIED_CHUNKS))
        if progress == COMPLETE:
            state = test_state.State()
            state.complete(test_state.catalogue(self.exe_path, unused=False))
            return state
        return None

    def _mark_states(self, progress):
        """Every row stands in `progress`'s run - bar one its own code or scene record
        holds back there. Geometry, pickups and ways out are in all of them."""
        self.held_states = (progress,)
        for i in self.instances:
            if i.role in ("room", "scenery", "pickup") or (i.marker and i.warp_labels):
                continue
            i.states = frozenset() if i.timed or i.gone else frozenset((progress,))

    def _merge(self, done, run=EVENTS_DONE):
        """Add what `done` - this area run from another save - stands and
        this does not: whatever appeared, moved or changed, marked ⧖. With no
        `run`, rows new to the level: all of them, unmarked."""
        self._built_model = None
        def centre(instance):
            pieces = getattr(instance.assembly, "pieces", None) or ()
            points = [p.position if hasattr(p, "position") else p[1] for p in pieces]
            if not points:
                return ()
            mean = np.mean(np.asarray(points, dtype=np.float64), axis=0)
            return tuple(int(v) for v in np.round(mean / MOVED))

        def key(instance):
            if instance.flip_frames or instance.flip is not None:
                # A recorded effect's particles are random: it is its name.
                return ("flip", instance.label.replace("⧖ ", ""), instance.scene)
            if _tr("Tomba (the player)") in instance.label:
                return ("player", instance.scene)       # one Tomba, wherever the ride has him
            frames = tuple(f.frame for f in getattr(instance.art, "frames", None) or ())
            return (instance.role, instance.label.replace("⧖ ", ""),
                    tuple(tuple(s) for s in instance.sources
                          if not DRAWN_ID <= s[0] < DRAWN_END), instance.scene,
                    frames, centre(instance),
                    *(round(v / MERGE_GRID) for v in (instance.x, instance.y, instance.z)))

        # Where this run's rows stand, per room: a row of the other far
        # outside that took its place from a table it ran off.
        boxes = {}
        for i in self.instances:
            point = (i.x, i.y, i.z)
            if i.role == "room" or _at_origin(point):
                continue
            low, high = boxes.get(i.scene, (point, point))
            boxes[i.scene] = (tuple(map(min, low, point)), tuple(map(max, high, point)))

        def plausible(instance):
            # A record's place is authored - 16.6's temple stands at the
            # origin once the giant fish is woken.
            if instance.role in ("object", "pickup"):
                return True
            point = (instance.x, instance.y, instance.z)
            box = boxes.get(instance.scene)
            return not _at_origin(point) and (box is None or all(
                low - MERGE_REACH <= v <= high + MERGE_REACH
                for v, low, high in zip(point, *box)))

        def guessed(instance):
            """No code built it: its model is only one its handler names."""
            return (instance.role == "object" and instance.placement is not None
                    and instance.assembly is None and not instance.art
                    and (instance.gone or bool(instance.sources)))

        mine, same = {}, {}
        guesses, stood = {}, {}         # by record: a guess' row, and one that was built
        for i in self.instances:
            k = key(i)
            mine[k] = i.index
            same.setdefault(k, []).append(i)
            if guessed(i):
                guesses[i.placement.offset] = i.index
            elif i.role == "object" and i.placement is not None and (i.sources or i.art):
                stood[i.placement.offset] = i.index
        after = _tr(NOT_FRESH).format(_tr(RUN_NAMES[run])) if run in RUN_NAMES else _tr(AFTER_EVENTS)
        records = {p.offset: p for p in self.placements}
        pickups = {(p.table, p.index): p for p in self.pickups}
        index, added = {}, []
        taken = set()               # done's own indices of the rows added
        for instance in done.instances:
            k = key(instance)
            if instance.flip is not None and instance.flip[0] not in taken:
                # A frame of a loop whose head this run already has: added,
                # it hung off a head that does not list it - never hidden,
                # drawn in every view with every row unticked.
                index[instance.index] = None
                continue
            for i in same.get(k, ()):
                if i.states is not None and instance.states and guessed(i) == guessed(instance):
                    i.states |= instance.states
            if instance.role in ("room", "scenery") or run is not None and (k in mine or not plausible(instance)):
                index[instance.index] = mine.get(k)
                continue
            record = instance.placement.offset if instance.placement is not None else None
            if run is not None and guessed(instance) and (record in stood or record in guesses):
                index[instance.index] = stood.get(record, guesses.get(record))
                continue
            taken.add(instance.index)
            old_index = instance.index
            # What one run builds takes the place of the other's guess at it.
            built = instance.role == "object" and record is not None and (instance.sources or instance.art)
            guess = guesses.pop(record, None) if built else None
            index[old_index] = instance.index = mine[k] = (
                len(self.instances) if guess is None else guess)
            if guess is None:
                self.instances.append(instance)
            else:
                self.instances[guess] = instance
            if built:
                stood[record] = instance.index
            added.append(instance)
            # What the Events inspector knows of an actor - its native handler and scene-record
            # slot - comes from the run that stood it up; carry it over to the new number.
            handler = getattr(done, "event_handlers", {}).get(old_index)
            if handler is not None:
                self.event_handlers[instance.index] = handler
            variant = getattr(done, "event_variants", {}).get(old_index)
            if variant is not None:
                self.__dict__.setdefault("event_variants", {})[instance.index] = variant
        for instance in added:
            if instance.flip is not None:
                head = index.get(instance.flip[0])
                instance.flip = None if head is None else (head, instance.flip[1])
            if instance.flip_frames:
                there = [index.get(i) is not None for i in instance.flip_frames]
                if not all(there):
                    instance.walk = None
                instance.flip_frames = tuple(index[i] for i, kept in zip(instance.flip_frames, there)
                                             if kept)
            if instance.follow is not None:
                parent = index.get(instance.follow[0])
                instance.follow = None if parent is None else (parent, instance.follow[1])
            if instance.rides is not None:
                parent = index.get(instance.rides[0])
                instance.rides = None if parent is None else (parent, *instance.rides[1:])
            if instance.pickup_parent is not None:
                instance.pickup_parent = index.get(instance.pickup_parent)
            if instance.placement is not None:
                instance.placement = records.get(instance.placement.offset, instance.placement)
            if instance.pickup is not None:
                instance.pickup = pickups.get((instance.pickup.table, instance.pickup.index), instance.pickup)
            if run is None:
                continue
            if "⧖" not in instance.label:
                instance.label = f"⧖ {instance.label}"
            instance.note = f"{instance.note}<br>{after}" if instance.note else after
        new = {i.index for i in added}
        seen = {(line.scene, line.a, line.b, getattr(line, "frame", None))
                for line in self.lines}
        for line in done.lines:
            owner = index.get(line.owner) if line.owner is not None else None
            frame = getattr(line, "frame", None)
            if owner in new or (line.scene, line.a, line.b, frame) not in seen:
                self.lines.append(SceneLine(owner, line.scene, line.a, line.b,
                                            line.color_a, line.color_b, line.blended,
                                            frame, getattr(line, "period", None)))
        # Captured polygons are numbered per run: the other's move past ours.
        base = max((k + 1 for k in self.models if DRAWN_ID <= k < DRAWN_END), default=DRAWN_ID)
        for instance in added:
            if instance.sources and DRAWN_ID <= instance.sources[0][0] < DRAWN_END:
                moved = base + instance.sources[0][0] - DRAWN_ID
                self.models[moved] = done.models.get(instance.sources[0][0])
                self.drawn_polys[moved] = getattr(done, "drawn_polys", {}).get(
                    instance.sources[0][0], ())
                instance.sources = ((moved, 0),)
        for file_id, model in done.models.items():
            if not DRAWN_ID <= file_id < DRAWN_END:
                self.models.setdefault(file_id, model)
        for file_id, content in done.content.items():
            self.content.setdefault(file_id, content)
        for old, frames in getattr(done, "captured_billboards", {}).items():
            new_index = index.get(old)
            if new_index is not None:
                self.captured_billboards[new_index] = frames
                blend = getattr(done, "captured_billboard_blends", {}).get(old)
                if blend is not None:
                    self.captured_billboard_blends[new_index] = blend
        if run is None:
            return
        self.notes.append(_tr('{0}: {1} more row(s), marked ⧖').format(
            _tr(RUN_NAMES.get(run, N_("every event done"))), len(added)))

    def _simulate(self, idx_path, publish=None):
        """Run every placed actor's own code - see game/actor_sim.py.
        None if it cannot be run; the scene falls back on reading models
        out of the handlers."""
        number = handler_models.overlay_number(self.overlay_path)
        if number is None:
            # SOP.BIN, the intro: New Game leaves src_CurrentArea at 0.
            number = 0
        elif number < 0:
            return None
        spawner = self._scene_spawner()
        def stage(world, title):
            if publish is None:
                return
            self.world = world
            self._built_model = None
            self._build_instances()
            publish(self, title)

        try:
            return actor_sim.simulate(
                self.exe_path, self.overlay_path, self.dat_path, idx_path,
                self.chunk_index, number, self.placements,
                actor_assembly.degrees_to_units, frames=SIM_FRAMES,
                spawner=spawner, purified=self.native_chunk in PURIFIED_CHUNKS,
                time_stopped=self.progress == TIME_STOPPED, save=self._save_state(self.progress),
                chests=[p for p in self.pickups if p.chest and self.progress != TIME_STOPPED],
                # Time stops late in the story: its areas run with their events done.
                finished=(actor_sim.progress_bytes(self.overlay_data)
                          if self.progress in (EVENTS_DONE, TIME_STOPPED) and self.overlay_data else ()),
                log=self._log_actors, publish=stage if publish else None,
                ground_fireflies=self._firefly_spots, fast=getattr(self,'fast',False))
        except Exception as e:
            if publish is not None:
                raise
            self.notes.append(_tr("couldn't run the objects' own code: {0}").format(e))
            return None

    def _firefly_ground(self, area_number):
        """Every spot a ground firefly can rise from, as game (x, y, z), a
        little above the floor (FUN_A04__80115978 spawns 0x28 over it).

        A footstep on the area's firefly material raises one (Kujara
        Ranch's 5, one in eight steps; Donglin's 8, one in sixteen while
        running) - but only where Tomba's feet are under the surface
        f_QueryActorTerrainSurface picks, which is the cell's last floor
        record: Kujara's 0x601 snow depth after each 0x501 ground. A floor
        with no such record (Kujara's planes 29 and 30) raises none, nor
        does one Tomba is carried over (AUTO_FLOOR - the ladder of plane 8)."""
        material = FIREFLY_MATERIALS.get(area_number)
        if material is None:
            return ()
        depth = FIREFLY_DEPTH_MATERIAL.get(area_number)
        out = []
        for entry in self.planes:
            where = dict(zip(entry.records(), entry.trace()))
            for cell in entry.cells():
                if not cell.leaf:
                    continue
                records = range(cell.first, min(cell.first + cell.count, len(entry.path)))
                floors = [r for r in records if entry.path[r].kind & 1]
                for at, r in enumerate(floors):
                    kind = entry.path[r].kind
                    if (kind >> 8) & 0xF != material or kind & AUTO_FLOOR or r not in where:
                        continue
                    if depth is not None and not any(
                            (entry.path[q].kind >> 8) & 0xF == depth
                            for q in floors[at + 1:]):
                        continue
                    vx, vy, vz = where[r]
                    # The viewers' axes back to the game's (see SCLDEntry.trace).
                    out.append((vz, -vy - FIREFLY_LIFT, vx))
        return tuple(out)

    @property
    def _firefly_spots(self):
        spots = getattr(self, "_firefly_cache", None)
        if spots is None:
            number = handler_models.overlay_number(self.overlay_path)
            spots = self._firefly_cache = (
                self._firefly_ground(number) if number is not None else ())
        return spots

    def _add_firefly_flight(self, instances, flight, spots):
        """The one ground firefly the game keeps up at a time: its recorded
        flight replayed at one spot after another, picked at random, gone
        FLIGHT_GAP frames between."""
        import random
        origin, frames = flight
        rng = random.Random(self.native_chunk)
        order, last = [], None
        for _ in range(min(FLIGHT_SPOTS, len(spots))):
            pick = rng.randrange(len(spots))
            if pick == last and len(spots) > 1:
                pick = (pick + 1) % len(spots)
            order.append(pick)
            last = pick
        out = []
        for pick in order:
            shift = [spots[pick][k] - origin[k] for k in range(3)]
            for polys in frames:
                out.append(tuple(
                    (tuple((c[0] + shift[0], c[1] + shift[1], c[2] + shift[2])
                           for c in poly[0]),) + tuple(poly[1:])
                    for poly in polys))
            out.extend([()] * FLIGHT_GAP)
        points = [view_point(spots[pick]) for pick in order]
        cx, cy, cz = np.asarray(points, dtype=np.float64).mean(axis=0)
        index = len(instances)
        label = _tr("the area: ground firefly")
        instances.append(Instance(
            index=index, role="spawned", label=label,
            x=float(cx), y=float(cy), z=float(cz), name=label,
            note=(_tr('one firefly at a time, as the game keeps it: its whole {0}-frame flight (actor_sim.record_firefly_flight) replayed at {1} of the {2} spots a footstep could raise it from, picked at random.').format(len(frames), len(order), len(spots)))))
        self.captured_billboards[index] = tuple(out)
        blend = captured_blend(frames)
        if blend is not None:
            self.captured_billboard_blends[index] = blend

    def _log_actors(self, message, actors=None):
        """One line of simulate()'s progress on the console: the stage, and
        what it stood up counted by class, most first."""
        line = f"AREA_{self.chunk_index:02X} ({self.progress}): {message}"
        if actors is not None:
            live = [a for a in actors if not a.discarded]
            counts = collections.Counter(self.handler_name(a.handler) for a in live)
            top = ", ".join(f"{n}x {name}" for name, n in counts.most_common(LOG_CLASSES))
            more = len(counts) - LOG_CLASSES
            line += _tr(' - {0} actor(s)').format(len(live)) + (f": {top}" if top else "") + (
                _tr(', +{0} more class(es)').format(more) if more > 0 else "")
        print(line, flush=True)

    def _scene_spawner(self):
        """The overlay's scene spawner, or None: by its decomp name, else by
        what its scene controller does (actor_sim.find_scene_spawner)."""
        tag = os.path.basename(self.overlay_path or "")[:3].upper()
        try:
            with open(SYMBOLS) as f:
                names = json.load(f)
        except (OSError, ValueError):
            names = {}
        for name, (where, address) in names.items():
            if where == tag and SPAWNER.match(name):
                # The decomp's is US retail's address.
                found = game_build.current().overlay(tag, address)
                if found:
                    return found
        return (actor_sim.find_scene_spawner(self.overlay_data)
                if self.overlay_data else None)

    def handler_name(self, handler):
        """What the decomp calls a handler, or its address: the build's own
        decomp first, where it has one (decomp/symbols_jp-demo.json), else
        US retail's for the same routine."""
        if self._symbols is None:
            self._symbols, self._own_symbols = {}, {}
            own = os.path.join(os.path.dirname(SYMBOLS),
                               f"symbols_{self.build_name}.json")
            for path, into in ((SYMBOLS, self._symbols), (own, self._own_symbols)):
                try:
                    with open(path) as f:
                        for name, (tag, address) in json.load(f).items():
                            if not name.startswith("FUN_"):
                                into.setdefault((tag, address), name)
                except (OSError, ValueError):
                    pass
        tag = "MAIN" if handler < actor_sim.OVERLAY_BASE else os.path.basename(
            self.overlay_path or "")[:3].upper()
        name = self._own_symbols.get((tag, handler))
        if name:
            return name
        # US retail's decomp names US retail's addresses.
        us = game_build.current().us(handler, tag)
        return self._symbols.get((tag, us), f"0x{handler:08X}")

    def _sim_art(self, actor):
        """A simulated sprite as art the billboards can draw."""
        if not actor.frames:
            return None
        frames = tuple(pickup_art.Frame(frame=f, ticks=t) for f, t in actor.frames)
        if actor.bank == RESIDENT_SPRITES:
            # A pickup's reward art carries its recolouring; anything else
            # out of the shared bank keeps its own palette.
            reward = self.reward_art.get(actor.reward)
            if reward is not None and {f.frame for f in reward.frames} & {
                    f.frame for f in frames}:
                return reward
            # The palette its code put over the pieces' own (+0x5C).
            clut = getattr(actor, "sprite_clut", 0) or pickup_art.OWN_PALETTE
        elif actor.bank == AREA_SPRITES:
            clut = pickup_art.AREA_BANK
        else:
            return None
        return pickup_art.RewardArt(
            reward=-1, width=0, height=0, item=-1, sequence=-1, clut=clut,
            frames=frames, loops=actor.loops, name="",
            semi_transparent=actor.sprite_semi)

    def _sign_text(self, slot):
        """A signpost's text on one line (System chunk sign bank, entry picked by its slot), or ''."""
        from game import signs
        try:
            if getattr(self, '_sign_bank', None) is None:
                self._sign_bank = signs.sign_bank(self.dat_path, self.idx_path)
            from pathlib import Path
            found = signs.sign_text(Path(self.exe_path).read_bytes(), self._sign_bank, slot)
        except (OSError, ValueError, AttributeError, TypeError):
            return ''
        if not found:
            return ''
        import re
        text = ' '.join(re.sub(r'\{\$[^}]*\}', ' ', found[1].replace(chr(10), ' / ')).split())
        return '“' + (text if len(text) <= 70 else text[:67] + '…') + '”'

    def _actor_name(self, actor):
        """A handler's name - or, for a chest or an item some code stood
        up, what it is and what it gives."""
        if actor.player:
            return _tr("Tomba (the player)")
        read = self.world.mem.read if self.world is not None else None
        handler = actor.born[0] if actor.born else actor.handler
        if read is not None and handler == SIGNPOST:
            sign = self._sign_text(read(actor.address + actor_sim.SLOT, 1))
            if sign:
                return _tr('{0} signpost: {1}').format(self.handler_name(handler), sign)      # the handler name stays: Events finds the NPC by it
        if read is not None and handler == actor_sim.CHEST_HANDLER:
            kind = read(actor.address + actor_sim.SLOT, 1) & 0x7F
            contents = (read(actor.address + actor_sim.CHEST_CONTENTS, 2)
                        & actor_sim.CONTENTS_MASK)
            art = self.reward_art.get(contents)
            what = _tr(placement_module.CHEST_KINDS.get(kind, _tr('chest kind {0}').format(kind)))
            return f"{what}: {art.grants if art is not None else _tr('reward {0}').format(contents)}"
        if read is not None and handler == actor_sim.SECONDARY_ITEM_HANDLER:
            reward = read(actor.address + actor_sim.SLOT, 1) & 0x7F
            art = self.reward_art.get(reward)
            return art.grants if art is not None else _tr('item, reward {0}').format(reward)
        if isinstance(actor.family_key, tuple) and actor.family_key[:1] == ("ground-firefly",):
            return _tr("ground firefly (rises under Tomba's feet on this floor)")
        if read is not None and handler == FOREST_GHOST_ROCK_CRAB:
            variant = (actor.born[1] if actor.born is not None
                       else read(actor.address + actor_sim.SLOT, 1))
            return (_tr('Forest ghost {0}').format(variant + 1) if variant < 3
                    else _tr('Rock Crab balance actor {0}').format(variant - 2))
        return self.handler_name(actor.handler)

    @staticmethod
    def _gate_note(actor):
        """Why an actor would not be there in a fresh game, or ""."""
        if actor.gated is not None:
            return (_tr("⧖ gated: its scene record's condition {0} (argument {1}) does not hold in a fresh game").format(actor.gated[0], actor.gated[1]))
        if actor.waiting:
            return _tr("⧖ its init waits on progress a fresh game has not made")
        return ""

    def _part_named(self, sources):
        """A character's name when its file has none: its first named part
        (the SMST viewer names parts one by one)."""
        for source in sources:
            name = self.named((source,))
            if name:
                return name
        return ""

    def _spawn_label(self, label, posed):
        """A spawned row's name: what its model is called, or which file
        it is and how big, after what made it."""
        if not posed.sources:
            return label
        files = collections.Counter(f for f, _g in posed.sources)
        file_id, _n = files.most_common(1)[0]
        named = (self.named(tuple(s for s in posed.sources if s[0] == file_id))
                 or self._part_named(posed.sources))
        where = (_tr('trail {0:#x}').format(file_id - actor_sim.TRAIL_ID)
                 if file_id >= actor_sim.TRAIL_ID else f"id {file_id}")
        what = named or _tr('{0}, {1} parts').format(where, len(posed.sources))
        return f"{what} ({label})"

    def _posed(self, actors, anchor, position, yaw, name, roll=None):
        """A Posed out of a group of simulated actors, or None if they
        drew nothing this scene can show."""
        pieces, owners = [], []
        discarded = [a for a in actors if a.discarded]
        for number, a in enumerate(actors):
            # A zero draw-count is as definitive for a scene-spawned actor as
            # it is for a placement actor. AREA_20's six Rock Crab balance
            # records initialise the shared ghost/crab model but hide it;
            # exposing those parts created six bogus identical "ghosts".
            if a.dead or a.discarded or a.hidden:
                continue
            for p in a.parts:
                if self.group(p.source)[1] is not None:
                    pieces.append(p)
                    owners.append((number, self.handler_name(a.handler), a.position))
        riders = []
        for a in actors:
            if a.parts or a.discarded:
                continue
            art = self._sim_art(a)
            if art is not None and not _at_origin(a.position):
                label = art.label() if art.name or art.reward >= 0 else ""
                riders.append(actor_sim.Rider(
                    label or self.handler_name(a.handler), a.reward,
                    a.position, art, a.quad))
        if not pieces and not riders and not discarded:
            return None
        spawned = len(actors) - 1
        note = (_tr('built by running its own code: {0} parts').format(len(pieces))
                + (_tr(', {0} spawned actor(s)').format(spawned) if spawned else "")
                + _tr('<br>handler {0}').format(self.handler_name(anchor.handler)))
        if discarded:
            note += (f"<br>{_tr(DISCARDED_NOTE)}: "
                     + ", ".join(sorted({self.handler_name(a.handler) for a in discarded})))
        return actor_sim.Posed(name, note, pieces, riders, position, yaw, owners, roll, anchor.turn, anchor.position,
                               placement_module.still(self.overlay_path, anchor.record, len(pieces))
                               if roll is not None else ({}, {}))

    @staticmethod
    def _append_pose_loop(instances, head, actor, assembly):
        """Add an actor's exact captured skeletal loop behind its head row."""
        pose_clip = getattr(actor, "pose_clip", ()) if actor is not None else ()
        steps = getattr(actor, "walk", None)
        if assembly is None or len(pose_clip) < (1 if steps else 2):
            return
        animated_sources = tuple(p.source for p in pose_clip[0])
        if tuple(assembly.sources) == animated_sources:
            animated_at = tuple(range(len(assembly.pieces)))
        else:
            # A character may carry a static child model (AREA_04's actor
            # 0x80121978 is 18 animated body parts plus one attached prop).
            # Owners use actor 0 for the root passed to _posed; replace only
            # that actor's pieces and retain every attached child's pose.
            animated_at = tuple(n for n, owner in enumerate(assembly.owners)
                                if owner[0] == 0)
            if (len(animated_at) != len(animated_sources)
                    or tuple(assembly.sources[n] for n in animated_at)
                    != animated_sources):
                return
        if steps and len(assembly.pieces) >= walks.MAX_PIECES:
            return
        frames = [head.index]
        for frame_number, pieces in enumerate(pose_clip):
            full_pieces = list(assembly.pieces)
            for at, piece in zip(animated_at, pieces):
                full_pieces[at] = piece
            posed = actor_sim.Posed(
                assembly.name, assembly.note, full_pieces, assembly.riders,
                assembly.origin, assembly.yaw, assembly.owners, assembly.roll, assembly.turn,
                assembly.pivot, assembly.still)
            if frame_number == 0:
                head.assembly = posed
                head.sources = posed.sources
                continue
            frame = copy.copy(head)
            frame.index = len(instances)
            frame.assembly = posed
            frame.sources = posed.sources
            frame.label = _tr('{0} (idle frame {1})').format(head.label, frame_number)
            frame.flip = (head.index, frame_number)
            frame.flip_frames = ()
            instances.append(frame)
            frames.append(frame.index)
        if steps:
            head.flip_frames = tuple(frames[number] for number in steps.which)
            head.walk = walks.Walk(steps, pose_clip, animated_at, head.assembly)
            note = _tr('moves about as in the game: {0} s of its own code, looped').format(
                round(len(steps) / CLIP_HZ))
        else:
            head.flip_frames = tuple(frames)
            note = _tr('{0}-frame exact idle loop from its update routine').format(len(frames))
        head.note = f"{head.note}<br>{note}" if head.note else note
    def built_actor(self, handler):
        """([(file, group), ...], offsets) for a class the code builds
        whole, or None.

        Every part, every offset and the file itself come out of the one
        call that makes it - see game/actor_models.py - so this is
        preferred over standing a model up on a skeleton picked by fit."""
        build = self.actor_builds.get(handler)
        if build is None:
            return None
        model = self.model(build.file_id)
        groups = (model or {}).get("groups") or ()
        rest = actor_models.rest_offsets(build.bones)
        parts, offsets = [], []
        for index in range(min(build.parts, len(groups))):
            if groups[index].empty:
                continue
            parts.append((build.file_id, index))
            offsets.append(view_offset(rest[index]))
        if not parts:
            return None
        return tuple(parts), tuple(offsets)

    def character(self, file_id):
        """([(file, group), ...], offsets) standing one whole character
        up on its skeleton, or None if that file is not one.

        A handler attaches ONE part of an enemy - the pig's head, a
        shopkeeper's body - because the rest arrive with the animation
        that drives it. Nothing here animates, so the whole model is put
        up in its rest pose instead: every group of the file, each moved
        to its own bone's joint. That is the same rest pose the ANMP
        viewer opens on, and the offsets are in the model's own space,
        so they need no axis swap the way a chest's do.

        The area's asset pack is never a character: its groups are a
        level's props, one thing each, and standing them on a skeleton
        would pile them up."""
        if file_id in self._characters:
            return self._characters[file_id]
        self._characters[file_id] = None
        if file_id == ASSET_PACK_ID or not self.exe_path:
            return None
        model = self.model(file_id)
        groups = (model or {}).get("groups") or ()
        drawn = [g for g in groups if not g.empty]
        if len(drawn) < MIN_CHARACTER_PARTS:
            return None
        try:
            from formats.animation import game_rest
            sources = game_rest.load_sources(self.exe_path, self.overlay_path)
            counts = list(range(max(3, len(groups) - SKELETON_SLACK),
                                len(groups) + 1))
            best = game_rest.best_for(sources, model, counts)
            if best is None:
                return None
            _label, _offset, bones, _limbs, _grade, _tried = best
            pivots = game_rest.joints(bones)
        except Exception as e:
            self.notes.append(_tr("id {0} wouldn't stand up: {1}").format(file_id, e))
            return None
        parts, offsets = [], []
        for index in range(min(len(pivots), len(groups))):
            if groups[index].empty:
                continue
            parts.append((file_id, index))
            offsets.append(tuple(float(v) for v in pivots[index]))
        if len(parts) < MIN_CHARACTER_PARTS:
            return None
        self._characters[file_id] = (tuple(parts), tuple(offsets))
        return self._characters[file_id]

    @staticmethod
    def _load_planes(idx_path, dat_path, chunk_index):
        """The area's SCLD entries, or [] - it is only wanted for the
        chests' headings, so a missing one costs nothing else."""
        try:
            from formats.collision.scld_parser import find_area_scld_location, load_scld
            where = find_area_scld_location(idx_path, chunk_index)
            if not where:
                return []
            return load_scld(dat_path, *where).entries
        except Exception:
            return []

    def chest_heading(self, record):
        """Which way a chest faces, out of the plane it stands on.

        A record whose `plane` is 0 - or past the end of the area's
        planes - is not told which one it is on, and the game looks for
        the plane whose box the chest stands in. So does this."""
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
            if (x0 - slack <= x <= x1 + slack
                    and z0 - slack <= z <= z1 + slack):
                return at
        return None

    # --- editable persistent pickups ---------------------------------

    @staticmethod
    def can_rotate_pickup(record):
        """Mode 4 alone stores a chest's authored yaw in its plane byte.

        FUN_8003fc78 sets actor yaw to plane << 4. All ordinary outdoor
        chests derive their heading from collision instead.
        """
        return bool(record is not None and record.chest
                    and record.behaviour == CHEST_AUTHORED)

    def rotate_pickup(self, instance, angle):
        if not self.can_rotate_pickup(instance.pickup):
            raise placement_module.PlacementError(
                _tr("This pickup takes its orientation from collision."))
        instance.pickup.plane = int(round(float(angle) * 256.0 / 360.0)) & 0xFF
        instance.angle = self.chest_heading(instance.pickup)
        self.__dict__.pop("_built_model", None)
        return instance.angle

    @staticmethod
    def _pickup_view(view):
        if isinstance(view, tuple) and len(view) == 2 and view[0] == "room":
            return view[1]
        if isinstance(view, tuple) and view[:1] == ("part",):
            return None                 # a part of the area, not a room
        return None if view in (None, "all", "area") else view

    def _given_tables(self):
        """The pickup tables that may be empty: those a level added in the editor got, and emptied ones."""
        from pathlib import Path
        from game import new_levels, pickup_edit
        if not self.overlay_data:
            return []
        emptied = pickup_edit.emptied_tables(self.overlay_data, Path(self.exe_path).read_bytes()) if self.exe_path else {}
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
        matches = [r for r in self.pickups if bool(r.type & INTERIOR_FLAG)
                   == (room is not None)
                   and (room is None or r.persist == int(room) - 1)]
        if not matches:
            matches = [r for r in self.pickups if not r.type & INTERIOR_FLAG]
        if not matches:
            matches = list(self.pickups)
        if not matches:
            raise placement_module.PlacementError(
                _tr("This area has no native pickup table to extend."))
        return matches[0].table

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
        # Prefer a floor beneath the point, so a bridge does not pull a
        # pickup up from the floor underneath it. Game Y increases down.
        beneath = [h for h in floors if h >= y - 0.5]
        return min(beneath) if beneath else min(floors, key=lambda h: abs(h - y))

    @staticmethod
    def _scld_project(entry, point):
        """A native descriptor and leaf-cell projection, or None.

        Uses the dominant-axis 2.14 slope and the integer cell profile,
        as f_ProjectActorOntoAreaPlane/f_ComputeAreaPlaneCellCorrection do.
        Directional link cells that cannot supply a concrete leaf are
        rejected instead of approximating a location across empty space.
        """
        from formats.collision.scld_geometry import geometry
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
        slot = next((s for s in geometry(entry).slots
                     if s.col == col and s.row == row), None)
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
            return None             # native division would trap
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
        floor = (min(beneath) if beneath else
                 min(floors, key=lambda height: abs(height - y)) if floors else None)
        return (x, y, z), floor

    def collision_direction(self, instance, reach=1024.0):
        """(dx, dz), a unit vector in the game's axes along the collision an
        instance stands on - its path, or in a town its floor's long side - or None."""
        x, y, z = instance.game_position
        if self.planes:
            from formats.collision.scld_geometry import geometry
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
            floors = [p for n, d in enumerate(datasets) if n == wanted for p in d.planes
                      if p.kind in ("floor", "foothold") and self._inside_polygon(x, z, p.corners)]
            if not floors:
                return None
            corners = min(floors, key=lambda p: abs(p.height(x, z) - y)).corners
            dx, dz = max(((b[0] - a[0], b[1] - a[1]) for a, b in zip(corners, corners[1:] + corners[:1])),
                         key=lambda side: math.hypot(*side))
            length = math.hypot(dx, dz)
            if not length:
                return None
            dx, dz = dx / length, dz / length
        # The way round that is nearest the world's own X (its Z, if square to that).
        return (-dx, -dz) if (dx, dz) < (0.0, 0.0) or dx < -1e-6 else (dx, dz)

    def pickup_position(self, point, plane=0, *, snap_ground=False,
                        view=None, locked_plane=False):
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
                    _tr("There is no decoded collision floor at this position."))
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
                    _tr("No concrete collision cell supports this pickup position."))
            _distance, number, result, floor = min(candidates, key=lambda c: c[0])
            if snap_ground:
                result = (result[0], floor, result[2])
        native = tuple(int(round(v)) for v in result)
        if any(v < -32768 or v > 32767 for v in native):
            raise placement_module.PlacementError(
                _tr("The pickup position exceeds the game's signed 16-bit coordinates."))
        return view_point(native), number

    def path_at(self, point):
        """(game position on the path nearest to view `point`, its plane, the turn that lies along it)."""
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
        """(game position, plane) where Tomba comes out of a door."""
        at = instance.game_position
        if self.planes:
            position, plane, _along = self.path_at(view_point(at))
            return position, plane
        turn = math.radians(instance.door.turn)
        front = tuple(round(v) for v in (at[0] - DOOR_ASIDE * math.sin(turn), at[1], at[2] - DOOR_ASIDE * math.cos(turn)))
        floor = self._town_floor(front, None)
        return (front if floor is not None and abs(floor - at[1]) < 200 else at), 0

    def _name_door(self, instance, target, house, made):
        """Its label and where it leads; `house` is {(handler, row): (instance, number)} of the area's doors."""
        from game import warps
        from gui.level.door_editor import name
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
            destination = ('level', target.page or target.area + FIRST_AREA_CHUNK, (target.handler, target.slot),
                           level.name if level is not None else warps.area_name(target.area))
        instance.warp_destinations = (destination,)
        instance.warp_labels = (warps.destination_label(destination),)

    def add_pickup(self, record, point=None, view=None):
        """Append a native pickup and its visual without rerunning actors."""
        if not self.overlay_path or not self.exe_path:
            raise placement_module.PlacementError(
                _tr("An extracted overlay and MAIN.EXE are required to add pickups."))
        known_tables = {p.table for p in self.pickups}.union(self._given_tables())
        if record.table not in known_tables:
            raise placement_module.PlacementError(
                _tr("This area's native spawner does not call that pickup table."))
        room = self._pickup_view(view)
        if room is not None and not record.chest:
            raise placement_module.PlacementError(
                _tr("The native table spawner assigns an interior only to chests; "
                "place loose pickups in the Area view."))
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
            pos, plane = self.pickup_position(point, record.plane,
                                              snap_ground=snap, view=view)
            record.x, record.y, record.z = (int(round(v)) for v in view_point(pos))
            if not self.can_rotate_pickup(record):
                record.plane = plane
        except Exception:
            record.__dict__.update(old_record.__dict__)
            raise
        self.pickups.append(record)
        instance = Instance(index=len(self.instances), role="pickup", label="",
                            pickup=record, x=pos[0], y=pos[1], z=pos[2])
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
                    _tr("The pickup height exceeds the game's signed 16-bit coordinates."))
            pos, plane = point, record.plane
        else:
            pos, plane = self.pickup_position(point, record.plane,
                                              snap_ground=snap_ground, view=view,
                                              locked_plane=axis == "horizontal")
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
        own = points[faces[instance.first_face:instance.first_face + instance.face_count]].reshape(-1, 3)
        base, sunk = instance.y, 16.0
        if len(own):
            base = float(own[:, 1].min())
            sunk = min(max(np.ptp(own[:, 1]) / 2, sunk), 96.0)      # one a little into its floor stands on it
        elif instance.pickup is not None and not instance.pickup.chest:
            base -= APPLE_HOVER if instance.pickup.apple else CRYSTAL_HOVER
        room = (instance.scene or 0)
        heights = []
        for level in self.instances:
            if (level is instance or level.role not in ("room", "scenery", "object")
                    or (level.scene or 0) != room or not level.face_count):
                continue
            mesh = points[faces[level.first_face:level.first_face + level.face_count]]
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
            if projected and projected[1] is not None and max(
                    abs(projected[0][0] - native[0]), abs(projected[0][2] - native[2])) <= 2:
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
            return (other.flip is not None and other.flip[0] == instance.index
                    or instance.placement is not None and other.placement is instance.placement
                    or instance.pickup is not None and other.pickup is instance.pickup
                    or instance.native_scene_offset is not None
                    and other.native_scene_offset == instance.native_scene_offset)
        return [other for other in self.instances if other is not instance and other.follow is None and same(other)]

    def _move_pickup_contents(self, instance):
        for child in self.instances:
            if child.pickup_parent == instance.index:
                child.x, child.y, child.z = (instance.x,
                                             instance.y + CHEST_CONTENTS_LIFT,
                                             instance.z)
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
            child = Instance(index=len(self.instances), role="spawned",
                             label=contents,
                             pickup_parent=instance.index)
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
            child.note = _tr('reward {0}, what the chest gives when opened').format(record.contents)
        self._move_pickup_contents(instance)
        self.__dict__.pop("_built_model", None)
        return instance

    @property
    def native_chunk(self):
        """The game's own page this one is or was made from."""
        return self.chunk_index if self._donor is None else self._donor

    @property
    def area_index(self):
        """This area's number the way the game counts them, which is not
        the way the IDX does - see FIRST_AREA_CHUNK."""
        chunk = self.native_chunk
        if chunk is None:
            return None
        if chunk in PURIFIED_CHUNKS:
            # The purified copy is the same area to the game (src_CurrentArea):
            # its per-area tables - A04's area-bank Potato sprite - are that one's.
            chunk -= PURIFIED_OFFSET
        return chunk - FIRST_AREA_CHUNK

    def _bind(self, overlay_path, exe_path):
        """Work out what each object is drawn with: the handler's own code,
        and over it a correction made by eye. Nothing comes from a
        savestate - what a level holds is read off the disc."""
        name = os.path.basename(overlay_path)
        self.binding_source = {}
        corrected = {key: (model,) for key, model in placement_module.load_bindings(
            name, section=placement_module.CORRECTED).items()}
        self.code_bindings = self._code_bindings(overlay_path, exe_path)
        for label, found in (("code", self.code_bindings),
                             ("corrected", corrected)):
            for key, models in found.items():
                self.bindings[key] = models
                self.binding_source[key] = label

    def _code_bindings(self, overlay_path, exe_path):
        """What the handlers' own code says - see
        game/handler_models.py. Never fatal: a disc opened without
        a MAIN.EXE beside it just falls back on the other sources."""
        if not exe_path or not os.path.exists(exe_path):
            self.notes.append(
                _tr("no MAIN.EXE beside this disc, so nothing says what the "
                "objects are drawn with beyond corrections made by hand"))
            return {}
        try:
            self.code = _code_models(exe_path, overlay_path)
        except Exception as e:
            self.notes.append(_tr("couldn't read the handlers' code: {0}").format(e))
            return {}
        images = (self.code.exe, self.code.overlay)
        for handler in {r.handler for r in self.placements}:
            built = actor_models.builds_for(images, handler,
                                            self.code.file_table)
            if built:
                self.actor_builds[handler] = built[0]
        out, cache = {}, {}
        for record in self.placements:
            found = self.code.choices(record, cache)
            if found:
                out[record.key()] = tuple(found)
        return out

    def choices_for(self, instance):
        """Every model the code says this object's class can attach, or
        [] - what to offer first when a class has more than one."""
        if self.code is None or instance.placement is None:
            return []
        try:
            return self.code.choices(instance.placement)
        except Exception:
            return []

    def model(self, file_id):
        """The parsed SMST with that SDAT id, or None. Cached: an area
        holds a dozen and a scene usually needs three."""
        if file_id in self.models:
            return self.models[file_id]
        if file_id >= actor_sim.TRAIL_ID:
            return self._trail_model(file_id)
        start, entry = self.dat_start, self.by_id.get(file_id)
        if entry is None:
            # Not one of this area's own. The resident chunk is loaded
            # whatever area you are in and holds what every area shares -
            # the chests among it - so look there before giving up.
            start, entry = self.resident.get(file_id, (start, None))
        self.models[file_id] = None
        if entry and entry[1] > 0:
            offset, size = entry
            try:
                with open(self.dat_path, "rb") as f:
                    f.seek(start + offset)
                    raw = f.read(size)
                self.content[file_id] = labels.content_key(raw)
                self.models[file_id] = parse_smst(raw, address=start + offset)
            except Exception as e:
                self.notes.append(_tr("id {0} wouldn't read as an SMST: {1}").format(file_id, e))
        return self.models[file_id]

    def _trail_model(self, file_id):
        """An SMST an area loaded out of its IDX trail at run time - a room's
        NPCs - named actor_sim.TRAIL_ID + its resource index."""
        self.models[file_id] = None
        trail = self.world.trail if self.world is not None else ()
        index = file_id - actor_sim.TRAIL_ID
        if index + 1 < len(trail) and trail[index + 1] > trail[index]:
            try:
                with open(self.dat_path, "rb") as f:
                    f.seek(trail[index])
                    raw = f.read(trail[index + 1] - trail[index])
                self.content[file_id] = labels.content_key(raw)
                self.models[file_id] = parse_smst(raw, address=trail[index])
            except Exception as e:
                self.notes.append(_tr("trail resource {0:#x} wouldn't read as an SMST: {1}").format(index, e))
        return self.models[file_id]

    def group(self, source):
        """(model, group) for a (file id, group index), or (None, None)."""
        if not source:
            return None, None
        model = self.model(source[0])
        groups = (model or {}).get("groups") or ()
        if not 0 <= source[1] < len(groups):
            return None, None
        return model, groups[source[1]]

    def room_bounds(self):
        """The box round every MDAT this area draws, together."""
        return _bounds([v for _where, room in self.rooms
                        for v in room["vertices"]])

    def _build_instances(self):
        self._built_model = None
        self.drawn_polys = {}
        self.captured_billboards = {}
        self.captured_billboard_blends = {}
        instances = []
        self.lines, drew = [], set()
        drawn = {}                  # (owner, scene) -> textured polygons
        stepped = {}                # (owner, scene) -> {CLUT word: UV steps}
        clipped = {}                # (owner, scene) -> {family with a clip}
        clips = self.world.clips if self.world is not None else {}
        # An effect with a clip of its own - a Seed of Strength - is its own
        # row: (owner, scene, address) -> (frames, handler name).
        actor_clips = getattr(self.world, "actor_clips", {}) if self.world is not None else {}
        solo = {}
        moving_lines = []           # (owner, scene, frames of lines, name)

        def take(actors, owner, scene):
            """The lines and polygons these actors drew, under `owner`'s row."""
            for actor in actors:
                suppressed = actor.dead or actor.discarded
                # Allocation ancestry is not ownership. A captured Capper
                # retires after creating its independent pipe-steam actor.
                # The child's own lifecycle determines whether it is drawn.
                if suppressed:
                    continue
                if id(actor) in drew or not (actor.lines or actor.polys
                                             or getattr(actor, "line_clip", None)):
                    continue
                drew.add(id(actor))
                family = self.world.family(actor) if actor.polys and clips else None
                own = actor_clips.get(actor.address) if scene is None and actor.polys else None
                if own is not None:
                    key = (owner, scene, actor.address)
                    solo[key] = (own, self._actor_name(actor))
                    drawn[key] = []
                elif family in clips and scene is None:
                    # Drawn frame by frame from its clip instead.
                    clipped.setdefault((owner, scene, None), set()).add(family)
                    drawn.setdefault((owner, scene, None), [])
                elif actor.polys:
                    drawn.setdefault((owner, scene, None), []).extend(actor.polys)
                    stepped.setdefault((owner, scene, None), {}).update(actor.uv_frames or {})
                line_clip = getattr(actor, "line_clip", None)
                if line_clip:
                    # Drawn frame by frame from its clip, on a row of its own.
                    moving_lines.append((owner, scene, line_clip,
                                         self._actor_name(actor)))
                if line_clip is not None:
                    continue            # its lines are in a clip (its spawner's)
                for a, b, color_a, color_b, blended in actor.lines:
                    self.lines.append(SceneLine(owner, scene, view_point(a),
                                                view_point(b), color_a, color_b,
                                                blended))

        for number, (where, _room) in enumerate(self.rooms):
            instances.append(Instance(
                index=len(instances), role="room",
                label=_tr('Area ({0})').format(where), room=number))

        # Before Tomba's tree takes them: the trolley spawned the seeds.
        clips = self._add_trolley_seeds(instances, drew, clips)
        room_box = self.room_bounds()
        used = set()
        assembled = []
        world = self.world
        by_record = {}
        loose = []                  # [(label, [actors])] standing on their own
        numbers, made_by = {}, {}   # machines made in the editor: how many of a kind; {spawned actor: its row}
        if world is not None:
            for actor in world.actors:
                if actor.record is not None:
                    by_record[id(actor.record)] = actor
            for actor in world.actors:
                # The shared workers' spawns are Tomba and the persistent
                # pickups, which the scene already draws from their tables.
                # A chest carrying its table record is drawn by its pickup row.
                # What a discarded actor let go stands on its own: a purified
                # ranch's ice cube is gone, the item it held is not.
                parent = (world.by_address.get(actor.spawner)
                          if actor.spawner is not None else None)
                if (not (actor.dead or actor.discarded)
                        and actor.record is None
                        and (actor.spawner is None
                             or (parent is not None and parent.discarded))
                        and actor.pickup is None
                        and actor.worker not in actor_sim.SHARED_WORKERS):
                    # A child built of other files, standing apart, is a
                    # character of its own (SOP: the intro Tomba's script
                    # brings 0x8010B2D4 on) - not a creature frozen in its block.
                    tree = actor_sim.subtree(world, actor)
                    own = {p.source[0] for p in actor.parts}

                    def near_head(a):
                        if a is actor or a.position is None or actor.position is None:
                            return True
                        return not (len(a.parts) >= CHARACTER_PARTS
                                    and not own & {p.source[0] for p in a.parts}
                                    and np.linalg.norm(a.position - actor.position)
                                    > CHARACTER_APART)
                    near = [a for a in tree if near_head(a)]
                    loose.append((_tr('scene: {0}').format(self._actor_name(actor)), near))
                    loose.extend((_tr('scene: {0}').format(self._actor_name(a)),
                                  [x for x in actor_sim.subtree(world, a)
                                   if x not in near])
                                 for a in tree if a not in near
                                 and self.world.by_address.get(a.spawner) in near)
        for record in self.placements:
            states = self.sprite_classes.get(record.handler) or ()
            actor = by_record.get(id(record))
            # A class drawn as a sprite has no model, and whatever
            # handler_models found for it was something else the handler
            # touched - so it is dropped rather than drawn. The sprite its
            # own code started wins over the class's first state: the tables
            # go by handler, the code by slot.
            class_art = object_sprites.first_state(states)
            # The class's states belong to all its slots: once this one's
            # code has run, only what it started is its sprite.
            # So does one whose code chose a sprite bank but has not started
            # a sequence yet - 15.6's fish, waiting to jump.
            guess_class = (actor is None or not actor.ran or actor.waiting
                           or (not actor.parts and actor.sprite_bank is not None))
            art = ((self._sim_art(actor) if actor is not None else None)
                   or (object_sprites.as_art(class_art)
                       if class_art and guess_class else None))
            sources, offsets = (), ()
            assembly = None
            kept_sprite = None
            nonvisual = ((record.handler, record.slot)
                         in actor_sim.NONVISUAL_PLACEMENTS)
            hidden = actor is not None and (actor.hidden or actor.discarded
                                             or nonvisual)
            # FUN_80072a78 never placed it: purified (condition 1) or time stopped (2).
            skipped = world is not None and not world.spawns(record)
            hidden = hidden or skipped
            if skipped:
                art = None
            prop = props.read(self.overlay_data, record.handler, record.slot)
            door = warp_doors.read(self.overlay_data, record.handler, record.slot)
            tunnel = warp_doors.tunnel(self.overlay_data, record.handler, record.slot)
            shown = prop or door or tunnel
            machine = machines.read(self.overlay_data, record.handler)
            if machine is not None:
                machine = machine, machines.choice(self.overlay_data, record.handler)
                numbers[machine[0].key] = numbers.get(machine[0].key, 0) + 1
                if actor is not None:
                    made_by.update((a.address, len(instances)) for a in actor_sim.subtree(world, actor) if a is not actor)
            if shown is not None:           # as its row says, so the turns can be edited in place
                actor, art = None, None
            # The sprite tables go by handler, and one handler can give a
            # slot a model instead (f_UpdateDonglinInteriorQuestObjectActor,
            # slot 10) - what the code attached decides.
            if actor is not None and (not art or actor.parts) and not hidden:
                tree = actor_sim.subtree(world, actor)
                near = [a for a in tree if a is actor or np.linalg.norm(
                    a.position - actor.position) <= CHILD_REACH]
                loose.extend((_tr('{0}.{1} spawned: {2}').format(record.kind, record.slot, self._actor_name(a)), [a])
                             for a in tree if a not in near)
                assembly = self._posed(
                    near, actor, np.array(record.position, dtype=np.float64),
                    actor_assembly.degrees_to_units(record.angle),
                    self.handler_name(record.handler), actor_assembly.degrees_to_units(record.angle2))
                if assembly is not None and not assembly.sources:
                    assembly = None
                if assembly is not None and art:
                    kept_sprite, art = art, None
            elif actor is not None and not hidden:
                # A sprite's own spawns - 52.0's two clouds - stand apart.
                loose.extend((_tr('{0}.{1} spawned: {2}').format(record.kind, record.slot, self._actor_name(a)), [a])
                             for a in actor_sim.subtree(world, actor) if a is not actor)
            if assembly is None and not art and not hidden and prop is None:
                assembly = actor_assembly.assemble(self.overlay_data, record)
                if assembly is not None and not self._loads(assembly.sources):
                    assembly = None
            # Its own code ran, allocated a part and left it without a
            # model: it draws nothing, and whatever the handler's
            # immediates name is the model it loads and then clears.
            # So is a guess of anything else, once its code has run to a
            # standstill: a blank part draws nothing whatever was named
            # (A05 68.3's door and boulder were two such immediates).
            guessed = self.bindings.get(record.key()) or ()
            invisible = (actor is not None and not actor.parts
                         and actor.blank and not actor.frames and guessed
                         and self.binding_source.get(record.key()) == "code"
                         and ({tuple(g) for g in guessed} <= set(actor.loaded)
                              or (actor.ran and not actor.dead and not actor.waiting)))
            # Ran, attached nothing, and set a draw routine of its own (+0x18):
            # it draws itself - steam, sparks - so a model its handler's
            # immediates named is not it.
            if (actor is not None and not actor.parts and not actor.frames
                    and not actor.dead and guessed
                    and self.binding_source.get(record.key()) == "code"
                    and world._code(world.mem.read(actor.address + actor_sim.DRAW, 4))):
                invisible = True
            # Its code set its draw count (+0x08) to 0 - a door frame only
            # drawn from inside, a warp - so no part of it is drawn.
            if hidden:
                invisible = True
            # Destroyed by its own code: it is not there, whatever its handler names.
            gone = actor is not None and actor.dead and assembly is None and not art and not hidden
            invisible = invisible or gone
            gate = self._gate_note(actor) if actor is not None and not actor.parts else ""
            if assembly is not None:
                sources = assembly.sources
            elif invisible:
                sources = ()
            elif shown is not None:
                sources = ((shown.file, shown.group),)
                if door is not None:
                    offsets = (door_offset(door),)
            elif not art:
                built = self.built_actor(record.handler)
                if built is not None:
                    sources, offsets = built
                else:
                    sources = self.bindings.get(record.key()) or ()
                    if len(set(f for f, _g in sources)) == 1:
                        whole = self.character(sources[0][0])
                        if whole is not None:
                            sources, offsets = whole
            used.update(sources)
            x, y, z = view_position(record)
            _model, group = self.group(sources[0] if sources else None)
            note = assembly.note if assembly is not None else ""
            if hidden:
                if skipped:
                    note = (_tr("not placed while time is stopped (scene record condition 2)")
                            if record.condition == actor_sim.ARG_TIME_RUNNING else
                            _tr("not placed once the area is purified (scene record condition 1)"))
                elif nonvisual:
                    note = (_tr("interior-transition/warp trigger: its temporary "
                            "initializer model is not level geometry"))
                else:
                    note = (_tr(DISCARDED_NOTE) if actor.discarded else
                            _tr("its code sets its draw count (+0x08) to 0: nothing of it is drawn"))
            elif gone:
                note = _tr(DISCARDED_NOTE)
            if gate:
                note = f"{note}<br>{gate}" if note else gate
            called = self.file_named(sources)
            instances.append(Instance(
                index=len(instances), role="object",
                label=(machine_name(machine[0], numbers[machine[0].key]) if machine is not None else
                       f"{'⧖ ' if gate else ''}{record.kind}.{record.slot}" + (f" {called}" if called else "")),
                sources=tuple(sources), offsets=offsets, x=x, y=y, z=z,
                name=(assembly.name if assembly is not None
                      else self.named(sources)),
                angle=prop.turns[1] if prop is not None else shown.turn if shown is not None else float(record.angle),
                placement=record, prop=prop, door=door, tunnel=tunnel, machine=machine,
                art=art, assembly=assembly, note=note, gone=gone,
                authored=bool(assembly is None and group is not None and shown is None
                              and world_placed(group, room_box))))
            head = instances[-1]
            self._append_pose_loop(instances, head, actor, assembly)
            if assembly is not None:
                assembled.append(head)
            if actor is not None:
                take(actor_sim.subtree(world, actor), head.index, None)
            if kept_sprite:
                # Its class's sprite state still shows, beside the model.
                instances.append(Instance(
                    index=len(instances), role="spawned",
                    label=_tr('{0}.{1} sprite').format(record.kind, record.slot),
                    art=kept_sprite, x=x, y=y, z=z,
                    object_sprite=True,
                    note=_tr("the sprite state of {0}.{1}'s class").format(record.kind, record.slot)))

        chests = {id(a.pickup): a for a in (world.actors if world is not None else ())
                  if a.pickup is not None}
        # f_SpawnPersistentPickupPlacementTable places nothing while time is stopped.
        for record in (() if self.progress == TIME_STOPPED else self.pickups):
            sources = self.bindings.get(pickup_key(record)) or ()
            x, y, z = view_position(record)
            art = self.reward_art.get(
                record.contents if record.chest else record.art_reward)
            offsets = ()
            heading = 0.0
            scene = None
            assembly = None
            actor = None
            if record.chest:
                # Every 2.5-D chest takes its yaw from the collision plane.
                # This must happen even when simulation supplied a posed body;
                # previously that successful path accidentally left yaw at 0.
                heading = self.chest_heading(record)
                if record.type & INTERIOR_FLAG:
                    scene = record.persist + 1
                # f_HandlePersistentChestActor, run: body and lid where its
                # behaviour byte stood them - on the ground, turned to the
                # plane, or turned by the record.
                actor = chests.get(id(record))
                if actor is not None and actor.parts and not sources:
                    # Its parts already stand where its code put them and turned
                    # the way it turned them (+0x56): the pose is anchored
                    # there, so the row's own angle adds nothing until edited.
                    # Anchored at the record with yaw 0 it was turned twice -
                    # about a point it may have slid 3000 units away from.
                    yaw = actor_sim.s16(self.world.mem.read(
                        actor.address + actor_sim.TURN + 2, 2))
                    turned = round((yaw * 360.0 / 4096.0) % 360.0)
                    anchor = (actor.position if actor.position is not None
                              else np.array(record.position, dtype=np.float64))
                    # The turn its parts were read with: sometimes already
                    # the actor's, sometimes not yet (AREA_0A #46's are
                    # square while +0x56 says 38) - the pose adds the rest.
                    m = actor.parts[0].matrix
                    baked = round(math.degrees(math.atan2(m[0][2], m[0][0])) % 360.0)
                    assembly = self._posed([actor], actor, anchor,
                                           actor_assembly.degrees_to_units(baked),
                                           record.name(art))
                    if assembly is not None and not assembly.sources:
                        assembly = None
                    if assembly is not None:
                        heading = float(turned)
                        x, y, z = view_point(np.asarray(anchor, dtype=np.float64))
                if assembly is not None:
                    sources = assembly.sources
                else:
                    if not sources:
                        sources = self.chest_models.get(
                            record.reward & placement_module.PICKUP_REWARD_MASK, ())
                        offsets = self.chest_offsets
            used.update(sources)
            _model, group = self.group(sources[0] if sources else None)
            instances.append(Instance(
                index=len(instances), role="pickup",
                label=record.name(art), art=art, sources=tuple(sources),
                offsets=offsets, name=self.named(sources),
                x=x, y=y, z=z, pickup=record, assembly=assembly,
                angle=float(heading), scene=scene,
                note=assembly.note if assembly is not None else "",
                authored=bool(assembly is None and group is not None
                              and world_placed(group, room_box))))
            chest = instances[-1].index
            if record.chest and art is not None:
                # What it holds, over its lid - seen once it is opened.
                # f_UpdatePersistentChestOpeningAndSpawnDrop hands the drop the
                # chest's item id as its object flags; with any set,
                # f_HandleOverworldItemPickup builds a model (the Grapple) out
                # of the reward's palette word (file) and sequence (group),
                # else a sprite (Potato X3).
                flags = (self.world.mem.read(actor.address + actor_sim.ITEM_ID, 1) & 0x7F
                         if actor is not None and self.world is not None else 0)
                drop = (art.clut & 0x7FFF, art.sequence)
                model = bool(flags) and self.group(drop)[1] is not None
                ground = (actor.position if actor is not None and actor.position is not None
                          else np.array(record.position, dtype=np.float64))
                cx, cy, cz = view_point(np.array(
                    [ground[0], ground[1] - CHEST_CONTENTS_LIFT, ground[2]]))
                if model:
                    instances.append(Instance(
                        index=len(instances), role="spawned",
                        label=_tr('{0}: contents').format(record.name(art)), sources=(drop,), pickup_parent=chest,
                        name=self.named((drop,)), x=cx, y=cy, z=cz, scene=scene,
                        note=_tr('reward {0}, what the chest gives when opened - a model, file and group from its reward entry').format(record.contents)))
                elif art.frames:
                    instances.append(Instance(
                        index=len(instances), role="spawned",
                        label=_tr('{0}: contents').format(record.name(art)), art=art, pickup_parent=chest,
                        x=cx, y=cy, z=cz, scene=scene,
                        note=_tr('reward {0}, what the chest gives when opened').format(record.contents)))

        # What the assembled objects spawn: pickups that ride them, and
        # props that stand wherever their spawner's table says.
        for parent in assembled:
            spawner = _tr('spawned by {0} ({1})').format(parent.label, parent.assembly.name)
            state = game_state(parent)
            for number, sprite in enumerate(parent.assembly.sprites(state)):
                x, y, z = view_point(sprite.position)
                quad = getattr(sprite, "quad", None)
                instances.append(Instance(
                    index=len(instances), role="spawned", label=sprite.label,
                    art=(getattr(sprite, "art", None)
                         or self.reward_art.get(sprite.reward)),
                    x=x, y=y, z=z,
                    quad=tuple(view_point(c) for c in quad) if quad is not None else None,
                    follow=(parent.index, number), note=spawner))
            for prop in parent.assembly.props():
                if not self._loads(prop.sources):
                    continue
                used.update(prop.sources)
                x, y, z = view_point(prop.pieces[0][1])
                instances.append(Instance(
                    index=len(instances), role="spawned", label=prop.label,
                    sources=prop.sources, x=x, y=y, z=z, assembly=prop,
                    name=prop.name, note=spawner))

        # Actors the scene's own workers made, and children that wandered
        # off from their spawner: each a row of its own, where it stood.
        # One standing on a pickup record is that pickup - the chests the
        # scene already draws from their table - and one at the origin
        # never found its place (Tomba himself, before he is put down). An NPC
        # made in the editor is neither, wherever it was put.
        taken = [view_position(p) for p in self.pickups]
        custom = {handler for handler in {actors[0].handler for _label, actors in loose}
                  if new_npc.is_generated(self.overlay_data, handler)}
        for label, actors in loose:
            head = actors[0]
            if _at_origin(head.position):
                continue
            hx, hy, hz = view_point(head.position)
            if head.handler not in custom and any(
                    abs(hx - px) < PICKUP_MATCH and abs(hz - pz) < PICKUP_MATCH
                    and abs(hy - py) < PICKUP_MATCH * 4 for px, py, pz in taken):
                continue
            posed = self._posed(actors, head, head.position, 0, label)
            if posed is None:
                continue
            label = self._spawn_label(label, posed)
            if self._gate_note(head):
                label = f"⧖ {label}"
            x, y, z = view_point(head.position)
            index = len(instances)
            instances.append(Instance(
                index=index, role="spawned", label=label,
                sources=posed.sources, x=x, y=y, z=z,
                assembly=posed if posed.sources else None,
                name=label, note=posed.note))
            maker = made_by.get(head.address)
            if maker is not None:
                instances[index].rides = maker, (x, y, z), _place(instances[maker])
            self._append_pose_loop(instances, instances[index], head, posed)
            used.update(posed.sources)
            take(actors, index, None)
            if not posed.sources:
                for rider in posed.riders:
                    rx, ry, rz = view_point(rider.position)
                    instances[-1].art = rider.art
                    instances[-1].x, instances[-1].y, instances[-1].z = rx, ry, rz
                    if rider.quad is not None:
                        instances[-1].quad = tuple(view_point(c) for c in rider.quad)
                    break
                continue
            for number, rider in enumerate(posed.riders):
                rx, ry, rz = view_point(rider.position)
                instances.append(Instance(
                    index=len(instances), role="spawned", label=rider.label,
                    art=rider.art, x=rx, y=ry, z=rz, follow=(index, number),
                    quad=(tuple(view_point(c) for c in rider.quad)
                          if rider.quad is not None else None),
                    note=_tr('carried by {0}').format(label)))

        # The rooms: every scene the area's spawner has a table for, run
        # as the game runs it when Tomba walks in (game/actor_sim.py).
        self.room_tables = dict(getattr(world, "room_tables", {}) or {})
        self.room_entry = dict(getattr(world, "room_entry", {}) or {})
        self.room_entry_flags = dict(getattr(world,"room_entry_flags",{}) or {})
        for scene, actors in sorted((world.rooms if world is not None
                                     else {}).items()):
            within = {a.address for a in actors}
            for root in actors:
                if root.spawner in within or _at_origin(root.position):
                    continue
                tree = actor_sim.subtree(world, root, actors)
                gate = self._gate_note(root)
                label = (f"{'⧖ ' if gate else ''}{interior_name(scene)}: "
                         f"{self._actor_name(root)}")
                posed = self._posed(tree, root, root.position, 0, label)
                x, y, z = view_point(root.position)
                if posed is None:
                    # Draws nothing - a door trigger, a talk spot: marked.
                    if not any(a.lines or a.polys for a in tree):
                        instances.append(Instance(
                            index=len(instances), role="spawned",
                            label=_tr('{0} (draws nothing)').format(label), x=x, y=y, z=z,
                            marker=True, scene=scene,
                            note=_tr('{0}, from its scene table: its code ran and drew nothing').format(interior_name(scene))
                                 + (f"<br>{gate}" if gate else "")))
                    continue
                note = (_tr('{0}, from its scene table<br>{1}').format(interior_name(scene), posed.note) + (f"<br>{gate}" if gate else ""))
                follow = None
                if posed.sources:
                    follow = len(instances)
                    instances.append(Instance(
                        index=follow, role="spawned",
                        label=self._spawn_label(label, posed),
                        sources=posed.sources, x=x, y=y, z=z, assembly=posed,
                        name=label, note=note, scene=scene))
                    self._append_pose_loop(instances, instances[follow], root, posed)
                    used.update(posed.sources)
                take(tree, follow, scene)
                for number, rider in enumerate(posed.riders):
                    rx, ry, rz = view_point(rider.position)
                    instances.append(Instance(
                        index=len(instances), role="spawned",
                        label=f"{interior_name(scene)}: {rider.label}", art=rider.art,
                        x=rx, y=ry, z=rz, note=note, scene=scene,
                        follow=(follow, number) if follow is not None else None))

        reach = EVENT_REACH if self.placements else 1
        for handler, tree in (world.events if world is not None else ()):
            anchor = next((a for a in tree if (a.parts or a.frames) and a.position is not None
                           and max(abs(a.position[0]), abs(a.position[2])) >= reach),
                          None)
            if anchor is None:
                continue
            label = _tr('⧖ event: {0}').format(self.handler_name(handler))
            posed = self._posed(tree, anchor, anchor.position, 0, label)
            if posed is None:
                continue
            x, y, z = view_point(anchor.position)
            index = len(instances)
            instances.append(Instance(
                index=index, role="spawned", label=self._spawn_label(label, posed),
                sources=posed.sources, x=x, y=y, z=z,
                assembly=posed if posed.sources else None,
                name=label, note=f"{_tr(EVENT_NOTE)}<br>{posed.note}"))
            self._append_pose_loop(instances, instances[index], anchor, posed)
            used.update(posed.sources)
            take(tree, index, None)
            if not posed.sources and posed.riders:
                rider = posed.riders[0]
                instances[-1].art = rider.art
                instances[-1].x, instances[-1].y, instances[-1].z = view_point(rider.position)

        for number, (name, drawer, model) in enumerate(environment_meshes.models(
                os.path.basename(self.overlay_path or ""), self.overlay_data,
                self.native_chunk in PURIFIED_CHUNKS, view_point)):
            self.models[ENVIRONMENT_ID + number] = model
            instances.append(Instance(
                index=len(instances), role="scenery",
                label=_tr('{0} (built by {1})').format(name, drawer),
                sources=((ENVIRONMENT_ID + number, 0),), authored=True,
                name=name, note=_tr('no file holds it: {0} builds it every frame - see game/environment_meshes.py').format(drawer)))

        # Lines whose actor got no row of its own still show, by room.
        if world is not None:
            take(world.actors, None, None)
            for scene, actors in world.rooms.items():
                take(actors, None, scene)

        # What draw routines put out as textured polygons - A01's chains - a
        # model each, already in world coordinates.
        if drawn:
            number = 0
            seen_heads = {}
            for key, polys in drawn.items():
                owner, scene, alone = key
                families = sorted(clipped.get(key, ()), key=repr)
                actor = (world.by_address.get(alone)
                         if world is not None and alone is not None else None)
                snow_firefly = (actor is not None
                                and isinstance(actor.family_key, tuple)
                                and actor.family_key[:1] in (("snow-firefly",),
                                                             ("ground-firefly",)))
                # Unattributed projected packets from unrelated emitters -
                # A01's pipe bubbles and a vent 8000 units away - share one
                # bucket; each spatial group is its own row, looping on its
                # own clips' period rather than the longest in the bucket.
                split = alone is None and owner is None
                if alone is not None:
                    parts = [(solo[key][0], [alone])]
                else:
                    parts = []
                    for static, group in (family_groups(polys, families, clips)
                                          if split else [(polys, families)]):
                        frames = [list(static)]
                        if group:
                            period = max(len(clips[family]) for family in group)
                            frames = [
                                list(static) + [polygon for family in group
                                                for polygon in clips[family][
                                                    frame % len(clips[family])]]
                                for frame in range(period)]
                        parts += [(part, group) for part in
                                  (spatial_parts(frames) if split else [frames])]
                for frames, families in parts:
                    as_billboard = snow_firefly or camera_facing_frames(frames)
                    if as_billboard:
                        points = [view_point(np.asarray(point, dtype=np.float64))
                                  for frame_polys in frames for poly in frame_polys
                                  for point in poly[0]]
                        if not points:
                            continue
                        cx, cy, cz = np.asarray(points, dtype=np.float64).mean(axis=0)
                        index = len(instances)
                        where = (interior_name(scene) if scene is not None
                                 else _tr("the area"))
                        label = (f"{where}: {self._actor_name(actor)}" if actor is not None
                                 else _tr('{0}: projected effect').format(where))
                        instances.append(Instance(
                            index=index, role="spawned", label=label, scene=scene,
                            x=float(cx), y=float(cy), z=float(cz), name=label,
                            note=(_tr('{0} game-code frames; rendered as a camera-facing billboard.').format(len(frames))
                                  + (_tr(" Preview origin is the game's stored "
                                     "free-flight/reward position, not the "
                                     "still-unresolved terrain trigger point.")
                                     if snow_firefly else ""))))
                        self.captured_billboards[index] = tuple(frames)
                        blend = captured_blend(frames)
                        if blend is not None:
                            self.captured_billboard_blends[index] = blend
                        continue
                    models = [drawn_model(f, view_point, stepped.get(key)) for f in frames]
                    if not any(models):
                        continue
                    head = (instances[owner].label if owner is not None
                            else interior_name(scene) if scene is not None else _tr("the area"))
                    if alone is not None:
                        head = f"{head}: {solo[key][1]}"
                        seen_heads[head] = seen_heads.get(head, 0) + 1
                        head = f"{head} {seen_heads[head]}"
                    every = np.concatenate([np.asarray(m["vertices"], dtype=np.float64)
                                            for m in models if m])
                    cx, cy, cz = every.mean(axis=0)
                    first = len(instances)
                    for frame, model in enumerate(models):
                        sources = ()
                        if model is not None:
                            self.models[DRAWN_ID + number] = model
                            self.drawn_polys[DRAWN_ID + number] = tuple(frames[frame])
                            sources = ((DRAWN_ID + number, 0),)
                            number += 1
                        note = (_tr('{0} polygon(s) its draw routine put out (actor_sim.capture_lines), on the page their packets name').format(len(polys))
                                + (_tr(", UVs stepped by the frame counter")
                                   if model and model["uv_frames"] else ""))
                        if families:
                            note = (_tr('a moving effect: {0} frames of what its code draws, run on as the game runs it (actor_sim.record_clips) and played back at {1} a second').format(len(frames), CLIP_HZ))
                        instances.append(Instance(
                            index=len(instances), role="spawned",
                            label=_tr('{0}: drawn by its code').format(head)
                                  + (_tr(' (frame {0})').format(frame) if frame else ""),
                            sources=sources, authored=True, scene=scene,
                            x=float(cx), y=float(cy), z=float(cz),
                            name=_tr('{0}: drawn by its code').format(head), note=note,
                            flip=(first, frame) if frame else None,
                            rides=((owner, (float(cx), float(cy), float(cz)), _place(instances[owner]))
                                   if owner is not None and instances[owner].machine is not None else None)))
                    if families:
                        instances[first].flip_frames = tuple(range(first, len(instances)))

        # Every line drawer under one row is one clip - A08's ripple is a
        # ring an actor - on a row of its own, its lines each on its frame.
        grouped = collections.defaultdict(list)
        for owner, scene, frames, name in moving_lines:
            grouped[(owner, scene)].append((frames, name))
        for (owner, scene), clips in grouped.items():
            period = max(len(frames) for frames, _name in clips)
            points = np.array([view_point(p) for frames, _name in clips for lines in frames
                               for line in lines for p in line[:2]], dtype=np.float64)
            if not len(points):
                continue
            cx, cy, cz = points.mean(axis=0)
            head = instances[owner].label if owner is not None else _tr("the area")
            label = _tr('{0}: moving lines drawn by its code').format(head)
            index = len(instances)
            instances.append(Instance(
                index=index, role="spawned", scene=scene, label=label, name=label,
                x=float(cx), y=float(cy), z=float(cz),
                note=(_tr('{0} frames of the lines {1} actor(s) ({2}) draw, recorded as they run (actor_sim.record_line_clips), played back at {3} a second').format(period, len(clips), clips[0][1], CLIP_HZ))))
            for frame in range(period):
                for frames, _name in clips:
                    for a, b, color_a, color_b, blended in frames[frame % len(frames)]:
                        self.lines.append(SceneLine(index, scene, view_point(a), view_point(b),
                                                    color_a, color_b, blended, frame, period))

        flight = getattr(world, "firefly_flight", None) if world is not None else None
        if flight and self._firefly_spots:
            self._add_firefly_flight(instances, flight, self._firefly_spots)

        pack = self.model(ASSET_PACK_ID)
        for group in (pack or {}).get("groups") or ():
            if group.empty or (ASSET_PACK_ID, group.index) in used:
                continue
            if not world_placed(group, room_box):
                continue
            instances.append(Instance(
                index=len(instances), role="scenery",
                label=_tr('scenery {0}').format(group.index),
                sources=((ASSET_PACK_ID, group.index),), authored=True))
        self.instances = instances
        # The worker serialises scenes without their emulated RAM. Retain
        # explicit native handler identities for the Events inspector.
        self.event_handlers = {}
        if self.world is not None:
            actors = [*self.world.actors]
            for room in self.world.rooms.values(): actors.extend(room)
            for instance in instances:
                names = instance.label+' '+(instance.note or '')
                found = {a.handler for a in actors if self.handler_name(a.handler) in names}
                if len(found)==1: self.event_handlers[instance.index]=found.pop()
            # The scene-record variant byte (actor +0x03) each NPC was born with: the
            # shared handler's tests on it are what tell one NPC's pages from another's.
            self.event_variants = {}
            for instance in instances:
                handler = self.event_handlers.get(instance.index)
                if not handler: continue
                if instance.placement is not None:
                    self.event_variants[instance.index] = instance.placement.slot; continue
                try: here = np.array(instance.game_position, dtype=float)
                except (AttributeError, TypeError, ValueError): continue
                near = [a for a in actors if (a.born[0] if a.born else a.handler) == handler
                        and a.born is not None and a.position is not None]
                if not near: continue
                best = min(near, key=lambda a: float(np.linalg.norm(np.asarray(a.position, dtype=float) - here)))
                if len(near) == 1 or float(np.linalg.norm(np.asarray(best.position, dtype=float) - here)) <= 256:
                    self.event_variants[instance.index] = best.born[1]
            # Only expose authored scene-table positions when the initialised
            # actor still stands at that record. Script-controlled positions
            # and ambiguous duplicate records remain immovable.
            spawner=self._scene_spawner()
            used=set()
            if spawner:
                tables=self.world._scene_tables(spawner)
                for instance in instances:
                    handler=self.event_handlers.get(instance.index)
                    if not handler or instance.placement is not None:continue
                    scene=instance.scene or 0
                    candidates=[]
                    for table in tables:
                        pointer=self.world.mem.read(table+scene*4,4)
                        rows=self.world._records_at(pointer)
                        if rows is None:continue
                        for n,row in enumerate(rows):
                            if row[-1]!=handler:continue
                            offset=pointer+n*actor_sim.SCENE_RECORD-actor_sim.OVERLAY_BASE
                            if offset in used:continue
                            distance=np.linalg.norm(np.array(instance.game_position)-np.array(row[4:7]))
                            if distance<=128:candidates.append((distance,offset,tuple(row[4:7])))
                    candidates=sorted(set(candidates))
                    if candidates and (len(candidates)==1 or candidates[1][0]-candidates[0][0]>1):
                        instance.native_scene_offset=candidates[0][1];used.add(candidates[0][1])
                        instance.scene_shift=tuple(int(round(a))-b for a,b in zip(instance.game_position,candidates[0][2]))

        # Departure labels come from native transition writes, independently of
        # the arrival markers above. Never infer a departure from proximity.
        if self.world is not None:
            from game import doors, new_levels, warps, warp_posts, town_clone
            try:
                from pathlib import Path
                exe = Path(self.exe_path).read_bytes()
                overlay = Path(self.overlay_path).read_bytes()
                # A02's walking exit is tested by the area update, rather than
                # represented by an actor. The native boundary is x > 10000,
                # depth < 2800 (FUN_A02__801122a4 and its actor equivalents).
                if self.area_index == 2 and not self.grows:
                    from game.area_settings import town_exit
                    target = town_exit(overlay)
                    editable_exit = target is not None
                    linked = town_clone.side(overlay)
                    if linked is not None:
                        target = (2 if linked else town_clone.CHUNK - FIRST_AREA_CHUNK,
                                  town_clone.linked_arrival(overlay))
                    if target is None and any(d[:3] == ('area', 1, 2) for d in
                                              warps.destinations(exe, overlay, TOWN_WALK)):
                        target = (1, 2)
                    if target is not None:
                        clone_name = town_clone.TEMPLATES[town_clone.template_area(overlay)] + " (clone)"
                        destination = ('area', *target, clone_name if linked == 0 else warps.area_name(target[0]))
                        label = warps.destination_label(destination)
                        instances.append(Instance(
                            index=len(instances), role='spawned', label=label,
                            x=2799.0, y=2000.0, z=10573.0, marker=True,
                            warp_labels=(label,), warp_destinations=(destination,), name='walking area exit',
                            editable_town_exit=editable_exit, linked_clone_exit=linked is not None,
                            note=_tr('Native walking boundary: game x > 10000 and depth < 2800. Marker shows a point in that region, at arrival #0 height; the trigger is a region, not a single point. Destination arrival #{0}.').format(target[1])))
                # Ways out that are a region of the map: no door, no actor.
                # Every run finds the same ones; one that only feeds All leaves them to the first.
                merged_away = self.grows or self.fast and self.progress in (TYPICAL, COMPLETE, EVENTS_DONE)
                shown = {d[:3] for i in instances for d in (i.warp_destinations or ())
                         if i.name == 'walking area exit'}
                for way in warps.boundary_exits(
                        exe, overlay, self.area_index) if self.area_index < warps.AREAS and not merged_away else ():
                    target, arrival, bounds, plane, tests = way[:5]
                    found = warps.exit_point(exe, self.area_index, way)
                    if found is None or ('area', target, arrival) in shown:
                        continue
                    point, room = found
                    inside = target == self.area_index
                    rows = warps.spawns(exe, target)
                    if arrival < len(rows) and rows[arrival][5]:
                        warps.SECTIONS[target, arrival] = rows[arrival][5]
                    destination = (self._section_destination(exe, arrival, way.came, room) if inside
                                   else ('area', target, arrival, warps.area_name(target)))
                    label = warps.destination_label(destination)
                    region = ', '.join(
                        f'{axis} {low}..{high}' if None not in (low, high)
                        else f'{axis} >= {low}' if low is not None else f'{axis} <= {high}'
                        for axis, (low, high) in bounds.items() if (low, high) != (None, None))
                    vx, vy, vz = view_point(point)
                    instances.append(Instance(
                        index=len(instances), role='spawned', marker=True, label=label,
                        x=vx, y=vy, z=vz, name='section passage' if inside else 'walking area exit',
                        scene=None if room is None else room + 1, came=way.came,
                        linked_clone_exit=(self.chunk_index == town_clone.CHUNK and self.area_index == 1
                                           and plane == 16 and target == 2 and town_clone.side(overlay) == 1),
                        warp_labels=(label,), warp_destinations=(destination,),
                        note=(_tr('To another section of this area: game {0}') if inside else
                              _tr('Leaving the area: game {0}')).format(region)
                             + (_tr(', on plane {0}').format(plane) if plane is not None else '')
                             + _tr('. The marker is one point of that region. All its tests: ')
                             + '; '.join(tests) + '.'))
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
                posts = {item.placement.handler: item for item in instances
                         if item.placement is not None and item.follow is None
                         and warp_posts.partner(overlay, item.placement.handler) is not None}
                numbers = {handler: number for number, handler in enumerate(sorted(posts), 1)}
                house = {key: (item, number) for number, (key, item) in enumerate(sorted(
                    ((i.placement.handler, i.placement.slot), i) for i in instances
                    if i.door is not None and i.follow is None), 1)}
                made = new_levels.levels(exe)
                for instance in list(instances):
                    if instance.pickup is not None or instance.follow is not None:
                        continue
                    handler = (instance.placement.handler if instance.placement is not None
                               else self.event_handlers.get(instance.index))
                    if not handler:
                        continue
                    if handler == doors.HANDLER and instance.placement is not None and self.area_index == doors.AREA:
                        instance.label = doors.name(instance.placement.slot) or instance.label
                    if instance.tunnel is not None:
                        instance.label = _tr('Minitta tunnel')
                        continue
                    if instance.door is not None:
                        self._name_door(instance, warp_doors.link(overlay, handler, instance.placement.slot), house, made)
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
                        if other in posts and warp_posts.partner(overlay, other) == handler and other != handler:
                            destination = ('post', posts[other].index, numbers[other], '')
                            instance.label = _tr('Warp post {0}').format(numbers[handler])
                            instance.warp_destinations = (destination,)
                            instance.warp_labels = (warps.destination_label(destination),)
                        continue
                    matches = [a for a, room_number in actors
                               if room_number == instance.scene and a.handler == handler and a.position is not None
                               and np.linalg.norm(np.asarray(a.position) - instance.game_position) < 1]
                    interior = (matches[0].reward if len(matches) == 1 else
                                instance.placement.slot if instance.placement is not None else None)
                    # Actor +3: one controller runs several kinds of prop, and only some of them lead anywhere.
                    slot = instance.placement.slot if instance.placement is not None else interior
                    # What the door's own fields hold, for one that keeps its destination there.
                    own = matches if len(matches) == 1 else [
                        a for a in self.world.actors if instance.placement is not None and a.record is not None
                        and getattr(a.record, 'offset', None) == instance.placement.offset]
                    live = None if len(own) != 1 else (
                        lambda offset, at=own[0].address: self.world.mem.read(at + offset, 2))
                    key = handler, interior, instance.scene, slot
                    if key not in resolved:
                        resolved[key] = warps.destinations(exe, overlay, handler, interior,
                                                           area=self.area_index, scene=instance.scene, slot=slot,
                                                           hints=hints, read=live)
                    destinations = list(resolved[key])
                    destinations += self._linked_door_destinations(exe, overlay, handler, instance, matches, interior, door_links)
                    for d in destinations:
                        if d[0] == 'interior' and d[3]:
                            self.room_names.setdefault(d[1], d[3])
                    instance.warp_destinations = tuple(destinations)
                    instance.warp_labels = tuple(dict.fromkeys(warps.destination_label(d) for d in destinations))
                    if instance.scene is None:
                        for destination in destinations:
                            if destination[0] != 'interior':
                                continue
                            room = destination[1]
                            if room + 1 not in self.world.rooms:
                                continue
                            return_destination = warps.destinations(exe, overlay, handler, interior,
                                area=self.area_index, scene=room + 1)
                            # Walking out of a room puts Tomba back at the door he came in by. The shared
                            # controller's other area writes belong to other doors, not to this exit.
                            return_destination = [d for d in return_destination
                                                  if d[0] == 'area' and d[1] == self.area_index and d[2] == -1]
                            if not return_destination:
                                continue
                            position = list(instance.game_position)
                            # A08's shared controller explicitly shifts these
                            # doorway origins on the room side.
                            if self.area_index == 8 and handler == A08_DOORS:
                                dx, dz = {0: (0x163, 0xb2), 1: (-0x54, 0xab), 7: (0, 0x100)}.get(room, (0, 0))
                                position[0] += dx
                                position[2] += dz
                                if room == 9:
                                    position[0], position[2] = 0x3312, 0x1ca4
                            vx, vy, vz = view_point(position)
                            return_markers.append(Instance(index=-1, role='spawned', marker=True,
                                scene=room + 1, label=_tr('warp: return to main area'), name=_tr('room exit'),
                                x=vx, y=vy, z=vz, warp_return_position=(instance.x, instance.y, instance.z),
                                warp_destinations=tuple(return_destination),
                                warp_labels=tuple(warps.destination_label(d) for d in return_destination),
                                note=_tr('Return path of the native entrance controller, shown on the room side: Tomba comes out at the door he entered by, at ({0:.0f}, {1:.0f}, {2:.0f}) in the main area.').format(instance.x, instance.y, instance.z)))
                    if destinations:
                        detail = '<br>'.join(warps.destination_label(d) +
                                             (_tr(' (arrival #{0}; conditional native path)').format(d[2]) if d[0] == 'area' else '')
                                             for d in destinations)
                        instance.note += '<br>' + detail
                        if self.area_index == 6 and handler == LOCKED_DOOR and interior == 12:
                            instance.note += (_tr('<br>Opens toward Large Mine Underground arrival #28 '
                                              'when that area is purified (src_PurifiedAreas bit 1). '
                                              'Otherwise shows the locked-door message.'))
                shown = {d[:3] for i in instances for d in (i.warp_destinations or ())}
                for destination, point in warps.listed_exits(
                        exe, overlay, self.area_index) if self.area_index < warps.AREAS and not merged_away else ():
                    if destination[:3] in shown:
                        continue
                    vx, vy, vz = view_point(point)
                    label = warps.destination_label(destination)
                    instances.append(Instance(
                        index=len(instances), role='spawned', marker=True, label=label, x=vx, y=vy, z=vz,
                        name='walking area exit', warp_labels=(label,), warp_destinations=(destination,),
                        note=_tr('A door the game only places while Tomba is in this section of the area.')))
                return_markers += self._other_doorways(return_markers)
                for marker in return_markers:
                    if any(i.scene == marker.scene and i.warp_destinations == marker.warp_destinations
                           and np.linalg.norm(np.array(i.game_position) - marker.game_position) < 200
                           for i in instances):
                        continue
                    marker.index = len(instances)
                    instances.append(marker)
            except (OSError, ValueError, struct.error) as error:
                self.notes.append(_tr('Warp destination analysis failed: {0}').format(error))
        self._area_parts(instances)
        self._room_floors(instances)

    def _mdat_name(self, room):
        """The label of room MDAT `room`, or "" (by its slot, as the tree names it)."""
        address = self.rooms[room][0]
        for index, file_id, offset, _size in self.files:
            if address == f"id {file_id}":
                return file_label(None, (self.native_chunk, index))
        return ""

    def _area_parts(self, instances):
        """Split the Area view where its MDATs stand apart: the Water Temple's
        three TRAIL parts and its side wing, A05's washing minigame (id 19) beside the summit,
        A04's flight. An extra MDAT is a part of its own when most of its box
        lies outside the main one's; one inside it (purified A01's id 32) is
        the same place. Rows go to the part whose mesh is nearest; interiors
        keep their own views."""
        self.area_parts = []
        tables = {}
        if self._mouse_field(instances):
            return
        meshes = [np.asarray(room.get("vertices") or (), dtype=float) for _w, room in self.rooms]
        if self.area_index == 8 and len(self.rooms) >= 3:
            # Three consecutive TRAIL parts, then the side wing as a fourth.
            parts = list(range(min(len(self.rooms), 4)))
            self.area_parts = [None] * len(parts)
            from game import warps
            if len(parts) == 4:
                # Each map has its own placement table.
                tables = dict(enumerate(warps.TEMPLE_MAPS))
        else:
            if len(meshes) < 2 or not len(meshes[0]):
                return
            main = (meshes[0].min(axis=0), meshes[0].max(axis=0))
            parts = [0] + [n for n in range(1, len(meshes)) if len(meshes[n])
                           and _mostly_outside((meshes[n].min(axis=0), meshes[n].max(axis=0)), main)]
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
                near = sorted({warps.temple_part(n) for n in range(instance.came[0], min(instance.came[1], 40) + 1)})
            instance.area_part = min(near, key=lambda n: float(
                np.min(np.sum((meshes[parts[n]] - point) ** 2, axis=1))))

    def _part_at(self, point):
        """Which part of the Area view view-space `point` is in, as _area_parts sorts it; None if it is not split."""
        if not self.area_parts:
            return None
        if self.area_index == MOUSE_AREA:
            return 1
        meshes = [np.asarray(room.get("vertices") or (), dtype=float) for _w, room in self.rooms]
        rooms = {i.area_part: i.room for i in reversed(self.instances) if i.role == "room" and i.area_part is not None}
        near = {part: np.min(np.sum((meshes[n] - point) ** 2, axis=1)) for part, n in rooms.items() if len(meshes[n])}
        return min(near, key=near.get, default=0)

    def arrival_part(self, arrival, point):
        """Which part of the Area view arrival `arrival`, at view `point`, is in; None if it is not split."""
        if not self.area_parts:
            return None
        from game import warps
        if self.area_index == warps.TEMPLE and len(self.area_parts) == 4:
            return warps.temple_part(arrival)
        nearest = min((i for i in self.instances if i.scene is None and i.area_part is not None),
                      key=lambda i: np.linalg.norm(np.array([i.x, i.y, i.z]) - point), default=None)
        return None if nearest is None else nearest.area_part

    def _section_destination(self, exe, arrival, came, came_room=None):
        """Where a passage to another section of this same area leads."""
        from game import warps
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

    def _mouse_field(self, instances):
        """A0K: the Berry Nuts field - its one MDAT and the berries interior 0
        spawns over it - and the mouse house that the area's own table stands
        on the field's corner. Two parts of the area, not Area and Room 0."""
        if self.area_index != MOUSE_AREA or len(self.rooms) != 1:
            return False
        berries = [i for i in instances if i.scene is not None and not i.sources
                   and i.index in self.captured_billboards]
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

    def _room_floors(self, instances):
        """An interior of sprites alone stands on the area's floor (A0K's berry
        harvest, interior 0): its view keeps the MDATs whose box holds it."""
        self.room_floors = {}
        boxes = {}
        for room in (i for i in instances if i.role == "room" and i.scene is None):
            vertices = np.asarray(self.rooms[room.room][1].get("vertices") or (), dtype=float)
            if len(vertices):
                boxes[room.index] = (vertices.min(axis=0) - ROOM_SLACK,
                                     vertices.max(axis=0) + ROOM_SLACK)
        for scene in {i.scene for i in instances if i.scene is not None}:
            own = [i for i in instances if i.scene == scene and i.flip is None]
            if any(i.sources or i.role == "room" for i in own):
                continue
            if not any(i.index in self.captured_billboards for i in own):
                continue
            floors = tuple(index for index, (lo, hi) in boxes.items()
                           if all(np.all(lo <= (i.x, i.y, i.z)) and np.all((i.x, i.y, i.z) <= hi)
                                  for i in own))
            if floors:
                self.room_floors[scene] = floors

    def _add_trolley_seeds(self, instances, drew, clips):
        """A03's five Seeds of Strength, a movable row each, drawn with the
        picture their actor drew (game/trolley_seeds.py). Returns `clips`,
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
        actors = [a for a in (self.world.actors if self.world is not None else ())
                  if a.polys and a.position is not None and not (a.dead or a.discarded)]
        own = set()
        for number, (node, offset) in enumerate(seeds):
            at = trolley_seeds.position(track, node, offset)
            actor = next((a for a in actors if id(a) not in drew
                          and tuple(int(round(float(v))) for v in a.position) == at), None)
            x, y, z = view_point(at)
            index = len(instances)
            label = _tr('Seed of Strength {0}').format(number + 1)
            instances.append(Instance(
                index=index, role="spawned", label=label, name=label,
                x=x, y=y, z=z, seed=(number, node), marker=actor is None))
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
        return {family: [tuple(p for p in frame if repr(p) not in own) for frame in clip]
                for family, clip in clips.items()} if own else clips

    def _loads(self, sources):
        """Whether every file a set of sources names reads as a model."""
        return bool(sources) and all(self.model(f)
                                     for f in {f for f, _g in sources})

    def apply_bindings(self):
        """Point each object at whatever `bindings` now says it is drawn
        with, and say how many changed.

        What a fresh learn has to go through: the bindings are a lookup,
        but an instance carries its own model so that changing one by
        hand does not have to write to the lookup. A binding that says
        nothing leaves the instance alone - learning from a state adds
        knowledge, it does not take any away."""
        room_box = self.room_bounds()
        changed = 0
        for instance in self.instances:
            key = instance_key(instance)
            if key is None or instance.assembly is not None:
                continue
            sources = self.bindings.get(key)
            if not sources or tuple(sources) == instance.sources:
                continue
            instance.sources = tuple(sources)
            _model, group = self.group(instance.sources[0])
            instance.authored = bool(group is not None
                                     and world_placed(group, room_box))
            changed += 1
        if changed:
            self.__dict__.pop("_built_model", None)
        return changed

    # --- geometry -----------------------------------------------------

    def build(self):
        """One model dict for the whole scene, in the shape
        formats/models/smst_viewer.py draws - so the level viewer inherits its
        shaders, its palette grouping and its blending unchanged, with
        `groups` holding instances instead of a model's parts."""
        kept = getattr(self, "_built_model", None)
        if kept is not None:
            return kept
        scene = {
            "vertices": [], "vertex_colors": [], "faces": [],
            "texture_coords": [], "texture_info": [], "face_flags": [], "face_levels": [],
            "tri_count": 0, "quad_count": 0, "groups": self.instances,
        }
        for instance in self.instances:
            instance.tris = instance.quads = 0
            instance.first_vertex = len(scene["vertices"])
            instance.first_face = len(scene["faces"])
            if instance.role == "room":
                where, room = self.rooms[instance.room]
                self._append(scene, room, owner=f"{where}")
                instance.tris = room.get("tri_count", 0)
                instance.quads = room.get("quad_count", 0)
            else:
                instance.parts = []
                instance.spans = []
                for number, source in enumerate(instance.sources):
                    model, group = self.group(source)
                    if group is None:
                        instance.spans.append(None)
                        continue
                    at, faces_at = len(scene["vertices"]), len(scene["faces"])
                    self._append(scene, model, group, owner=_tr('file {0} group {1}').format(source[0], source[1]))
                    instance.spans.append((at, len(scene["vertices"]) - at))
                    blends = getattr(instance.assembly, "blends", None) or ()
                    blend = blends[number] if number < len(blends) else None
                    if blend is not None:
                        # The actor's render mode, as f_DrawActorModelByRenderMode
                        # applies it over the model's own packets.
                        info = scene["texture_info"]
                        for f in range(faces_at, len(info)):
                            page, clut, _blended, mode = info[f]
                            info[f] = (page, clut, blend, mode)
                    shift = (instance.offsets[number]
                             if number < len(instance.offsets) else None)
                    if shift and any(shift):
                        instance.parts.append(
                            (at, len(scene["vertices"]) - at, shift))
                    instance.tris += group.tris
                    instance.quads += group.quads
                    instance.size, instance.offset = group.size, group.offset
            instance.vertex_count = len(scene["vertices"]) - instance.first_vertex
            instance.face_count = len(scene["faces"]) - instance.first_face
            if isinstance(instance.scene, int):
                for face in range(instance.first_face, len(scene['face_flags'])):
                    scene['face_flags'][face] |= depth_cue.INTERIOR
            elif self.area_index in depth_cue.MOVES:
                for face in range(instance.first_face, len(scene['face_flags'])):
                    if depth_cue.uses_palette(self.area_index, scene['texture_info'][face][1]):
                        scene['face_flags'][face] |= depth_cue.PALETTE
            instance.bounds = _bounds(
                scene["vertices"][instance.first_vertex:])
        if self.progress == TIME_STOPPED and scene["vertex_colors"]:
            # Stopped-time frames (DuckStation, A01) draw every terrain vertex r = g = b.
            colours = np.asarray(scene["vertex_colors"], dtype=np.float64)
            luma = colours[:, :3] @ np.array([77, 150, 29]) / 256
            colours[:, :3] = luma[:, None]
            scene["vertex_colors"] = colours.tolist()
        scene["tri_count"] = sum(i.tris for i in self.instances)
        scene["quad_count"] = sum(i.quads for i in self.instances)
        self._built_model = scene
        return scene

    @staticmethod
    def _append(scene, model, group=None, owner=""):
        """Copy one model - or one group of it - into the scene arrays,
        renumbering its faces onto the end of what is there."""
        if not model:
            return
        first = group.first_vertex if group is not None else 0
        count = group.vertex_count if group is not None else len(model["vertices"])
        face_first = group.first_face if group is not None else 0
        face_count = (group.face_count if group is not None
                      else len(model["faces"]))
        shift = len(scene["vertices"]) - first
        face_shift = len(scene["faces"]) - face_first
        # Each triangle and quad keeps its place in the DAT, for selecting it.
        for polygon in model.get("polygons") or ():
            if face_first <= polygon["first_face"] < face_first + face_count:
                entry = polygon.get("entry")
                scene.setdefault("polygons", []).append(dict(
                    polygon, index=polygon["index"], first_face=polygon["first_face"] + face_shift,
                    first_vertex=polygon["first_vertex"] + shift,
                    owner=owner + (_tr(' entry {0}').format(entry) if entry is not None else "")))
        scene["vertices"].extend(model["vertices"][first:first + count])
        scene["vertex_colors"].extend(model["vertex_colors"][first:first + count])
        scene["texture_coords"].extend(model["texture_coords"][first:first + count])
        flags = model.get("face_flags") or ()
        levels = model.get("face_levels") or ()
        for f in range(face_first, face_first + face_count):
            scene["faces"].append([v + shift for v in model["faces"][f]])
            scene["texture_info"].append(model["texture_info"][f])
            scene["face_flags"].append(flags[f] if f < len(flags) else 0)
            scene["face_levels"].append(levels[f] if f < len(levels) else 0.0)
        if model.get("uv_frames"):
            scene.setdefault("uv_frames", {}).update(model["uv_frames"])

    def positions(self, scene):
        """Every vertex with its instance's transform applied.

        The room goes in as it is - an MDAT is already in world
        coordinates - and each object turns about its own Y and moves to
        where its record says."""
        self._place_followers()
        verts = np.array(scene["vertices"], dtype=np.float32)
        for instance in self.instances:
            self.place_instance(instance, verts, verts)
        return verts

    def place_instance(self, instance, source, out, scale=1.0):
        """Write one instance's vertices, transformed, from `source` (the
        scene's rest vertices) into `out`, divided by `scale`. What
        positions() does per instance - so one animating instance can be
        moved without recomputing the whole level."""
        if instance.vertex_count and instance.authored and instance.rides is not None:
            at = slice(instance.first_vertex, instance.first_vertex + instance.vertex_count)
            out[at] = (np.asarray(source[at], dtype=np.float64) + np.subtract(_place(instance), instance.rides[1])) / scale
            return
        if (not instance.vertex_count or instance.role == "room"
                or instance.authored):
            return
        if instance.assembly is not None and instance.spans:
            pieces = instance.assembly.pose(game_state(instance))
            for span, (m, t) in zip(instance.spans, pieces):
                if span is None:
                    continue
                first, count = span
                block = np.asarray(source[first:first + count], dtype=np.float64)
                moved = (block @ (VIEW_AXES @ m @ VIEW_AXES).T
                         + VIEW_AXES @ t)
                out[first:first + count] = (moved / scale).astype(np.float32)
            return
        at = instance.first_vertex
        block = np.array(source[at:at + instance.vertex_count], dtype=np.float64)
        # A part that hangs off the origin is moved there first, so
        # the instance's own turn carries it round with the rest.
        for first, count, shift in instance.parts or ():
            start = first - at
            block[start:start + count] += shift
        moved = block @ instance.matrix().T
        moved += (instance.x, instance.y, instance.z)
        out[at:at + instance.vertex_count] = (moved / scale).astype(np.float32)

    def _place_followers(self):
        """Put every riding pickup back where its parent now holds it."""
        for instance in self.instances:
            if instance.rides is not None and instance.rides[0] < len(self.instances):
                parent, own, start = instance.rides
                instance.x, instance.y, instance.z = (
                    a + b - c for a, b, c in zip(own, _place(self.instances[parent]), start))
            if instance.follow is None:
                continue
            parent_index, number = instance.follow
            if not 0 <= parent_index < len(self.instances):
                continue
            parent = self.instances[parent_index]
            if parent.assembly is None:
                continue
            sprites = parent.assembly.sprites(game_state(parent))
            if number < len(sprites):
                instance.x, instance.y, instance.z = view_point(
                    sprites[number].position)
                quad = getattr(sprites[number], "quad", None)
                if quad is not None:
                    instance.quad = tuple(view_point(c) for c in quad)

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
        from game import trolley_seeds
        from gui.widgets import collision_overlay as overlay
        if style is not None and not style.floors:
            return
        try:
            track = trolley_seeds.nodes(self.overlay_data)
        except (ValueError, struct.error):
            return
        last = None
        for n, (at, turn) in enumerate(track):
            ends = [view_point(tuple(at[k] + side * turn[k][0] / 4096 for k in range(3)))
                    for side in (-trolley_seeds.REACH, trolley_seeds.REACH)]
            point = view_point(at)
            lines.line(*ends, overlay.PLAIN_SURFACE)
            if last is not None:
                lines.line(last, point, overlay.PLAIN_SURFACE)
            if n % TRACK_NAMED == 0:
                lines.labels.append((point, f"T{n}", overlay.PLAIN_SURFACE))
            last = point

    def collision(self, view=None, rooms=None, style=None, part=None):
        """gui.widgets.collision_overlay.Lines for what `view` shows: None the area,
        a scene number that room, "all" everything - drawn as `style` says
        (collision_overlay.CollisionStyle; the default when None).

        A SCLD is the area's - rooms have none. A town's first dataset is
        its streets, the one the game takes while
        src_InsideWeaponlessInterior is 0 (FUN_A02__801258a4,
        FUN_A07__8012ee08); the rest are the rooms', all of them in one
        space, looked up by where Tomba stands. So each of those planes goes
        to the room whose box holds its middle, `rooms` being
        {scene: (low, high)} round its instances in world units; a plane no
        box holds shows only under "all". `part` is the part of the area
        shown (area_parts), None for all of them."""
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
            # A room loads no collision of its own (its enter routine only
            # fills slot 15), so what it stands on is the area's SCLD where
            # the room is.
            chosen = self._room_planes(view, rooms[view])
            low, high = rooms[view]
            overlay.add_scld(lines, chosen, style=style, all_entries=self.planes, area=self.area_index, bounds=(
                low[0] - ROOM_REACH, high[0] + ROOM_REACH,
                low[2] - ROOM_REACH, high[2] + ROOM_REACH))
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
                    lines.labels.append((view_point(tuple(middle)), f"{_plane_kind(plane.kind)} {number}.{plane.index}",
                                         overlay.TOWN_COLORS.get(plane.kind, overlay.TOWN_COLORS["other"])))
        return lines

    def _other_doorways(self, markers):
        """Exit markers for a town room's further doorways. A door plane's low
        five flag bits are its room, and the plane with the same flags in the
        streets is where it comes out (Circus Village's Pig Tribe's Hall has a
        door at each end, but one door actor)."""
        from formats.collision import town_collision
        datasets = town_collision.find(self.overlay_data) if self.overlay_data else ()
        out = []
        for marker in {m.scene: m for m in markers}.values():
            room = marker.scene - 1
            number = town_collision.room_dataset(self.area_index, room)
            if number >= len(datasets):
                continue
            streets = {p.flags: p for p in datasets[0].planes if p.kind == "door"}
            at = marker.game_position
            doors = [(np.mean(p.outline(), axis=0), p) for p in datasets[number].planes
                     if p.kind == "door" and p.flags & 31 == room and p.flags in streets]
            # The door nearest the actor's own marker is the one already marked.
            doors.sort(key=lambda d: float(np.hypot(d[0][0] - at[0], d[0][2] - at[2])))
            for (x, _y, z), plane in doors[1:]:
                vx, vy, vz = view_point((x, at[1], z))
                came_out = tuple(float(c) for c in view_point(tuple(np.mean(streets[plane.flags].outline(), axis=0))))
                out.append(Instance(index=-1, role='spawned', marker=True, scene=marker.scene,
                    label=marker.label, name=_tr('room exit'), x=vx, y=vy, z=vz, warp_return_position=came_out,
                    warp_destinations=marker.warp_destinations, warp_labels=marker.warp_labels,
                    note=_tr('A second doorway of this room, read from the town collision: it has no door actor of its own.')))
        return out

    def _standing_in(self, room):
        """The room's things that can be standing on its floor - not what only
        its draw code put out, which may hang anywhere."""
        return [i for i in self.instances if i.scene == room
                and not (i.sources and DRAWN_ID <= i.sources[0][0] < DRAWN_END)]

    def _room_planes(self, view, box):
        """The SCLD planes with a floor in this room: across its box, and at a
        height something in it stands on. (The door code does not reliably say:
        most rooms set Tomba's plane only once he is walking.)"""
        from formats.collision.scld_geometry import geometry
        low, high = (np.asarray(v) for v in box)
        arrivals = self._arrival_planes(view - 1)
        heights = [i.game_position[1] for i in self._standing_in(view)]
        if not heights:
            return [e for e in self.planes if e.index + 1 in arrivals]
        top, bottom = min(heights) - 64, max(heights) + 700     # heights grow downward

        def under(segment):
            if segment.role != "floor":
                return False
            a, b = np.array(segment.a, dtype=float), np.array(segment.b, dtype=float)
            steps = max(2, int(np.linalg.norm(b - a) // 32))
            for point in a + (b - a) * np.linspace(0.0, 1.0, steps)[:, None]:
                at = np.array(view_point(tuple(point)))[[0, 2]]
                if (top <= point[1] <= bottom and np.all(at >= low[[0, 2]] - ROOM_REACH)
                        and np.all(at <= high[[0, 2]] + ROOM_REACH)):
                    return True
            return False

        return [e for e in self.planes if e.index + 1 in arrivals or any(under(s) for s in geometry(e).segments)]

    def _arrival_planes(self, room):
        """The planes (one-based) Tomba stands on where he arrives inside `room`, from the game's arrivals."""
        from pathlib import Path
        from game import warps
        if not self.exe_path or not self.area_index < warps.AREAS:
            return set()
        return {r[4] & 0x7F for r in warps.spawns(Path(self.exe_path).read_bytes(), self.area_index)
                if warps.room_of(r[4]) == room}

    def _room_town_planes(self, view, planes):
        """The planes of a room within the set the game loads for it (see
        town_collision.room_dataset - it has no per-room list, so this part is
        by place): the floor under each thing in it and under Tomba as he comes
        in, galleries above those, then whatever stands on any of them."""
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
                under = [(low[1] - y, p, low, high) for p, low, high in floors
                         if low[0] - 4 <= x <= high[0] + 4 and low[2] - 4 <= z <= high[2] + 4
                         and -64 <= low[1] - y <= 700]            # heights grow downward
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
                    f_low[0] - 64 <= middle[0] <= f_high[0] + 64 and f_low[2] - 64 <= middle[2] <= f_high[2] + 64
                    and f_low[1] - 1100 <= middle[1] <= f_low[1] + 64 for _p, f_low, f_high in ground):
                mine[id(p)] = (p, low, high)
        out = [p for p, _low, _high in mine.values()]
        for plane, low, high in boxed:
            if plane.name.lower().startswith(("yuka", "uka")):
                continue
            middle = (low + high) / 2
            # A town wall is stored 64 below its floor's height (86 of 86 in Circus
            # Village), so a storey above never matches. It may reach past the floor's edge.
            if any(low[0] < f_high[0] and high[0] > f_low[0] and low[2] < f_high[2] and high[2] > f_low[2]
                   and f_low[1] - 4 <= middle[1] <= f_high[1] + 68 for _p, f_low, f_high in mine.values()):
                out.append(plane)
        return out

    def _linked_door_destinations(self, exe, overlay, handler, instance, matches, selector, cache):
        """Tower doors (A0G) come in pairs inside one area: a door's own field names the reward_type of the
        door Tomba comes out of. [('door', instance index, that number, its label)] for this one."""
        from game import warps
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
            if (other.placement.handler if other.placement is not None else self.event_handlers.get(other.index)) != handler:
                continue
            near = [a for a in self.world.actors if a.handler == handler and a.position is not None
                    and np.linalg.norm(np.asarray(a.position) - other.game_position) < 1]
            if len(near) == 1 and near[0].reward == link:
                out.append(('door', other.index, link, other.label))
        return out

    def markers(self, hidden=()):
        """Line geometry for the objects with no model, as
        (positions, colours) - a diamond and an upright at each.

        An unbound object is still worth drawing: where a level's things
        stand is most of what this view is for, and a marker says that
        much without pretending to know what the thing looks like.

        Everything placed gets one, not just the objects - a crystal
        whose model nobody has picked yet would otherwise be a row in
        the list and nothing at all in the view."""
        positions, colors = [], []
        for instance in self.instances:
            if (not instance.marked or instance.face_count
                    or instance.index in hidden):
                continue
            if instance.drawn_as_sprite:
                continue
            if instance.marker and getattr(instance, 'warp_labels', ()):
                continue                 # a warp has its door symbol; the diamond placeholder is not needed
            x, y, z = instance.x, instance.y, instance.z
            r = MARKER_SIZE
            color = instance_color(instance)
            ring = [(x - r, y, z), (x, y, z - r), (x + r, y, z), (x, y, z + r)]
            for i, point in enumerate(ring):
                positions.extend(point)
                positions.extend(ring[(i + 1) % len(ring)])
                colors.extend(color)
                colors.extend(color)
            for a, b in (((x, y - r, z), (x, y + r * 2, z)),):
                positions.extend(a)
                positions.extend(b)
                colors.extend(color)
                colors.extend(color)
        return (np.array(positions, dtype=np.float32),
                np.array(colors, dtype=np.float32))

    # --- what the panel offers ----------------------------------------

    def named(self, sources):
        """What the model behind a set of sources is called, if anything.

        A whole character is many groups of one file, so its file's own
        name is what fits; a single part takes its part name first."""
        if not sources:
            return ""
        file_id, group = sources[0]
        if len({f for f, _g in sources}) == 1 and len(sources) > 1:
            group = None
        self.model(file_id)          # so its hash is known
        name = placement_module.model_name(self.model_names,
                                           self.content.get(file_id), group)
        if not name and group is None:
            name = file_label(self.content.get(file_id), self.slots.get(file_id))
        return name

    def file_named(self, sources):
        """The name the tree gives the file most of `sources` come from
        (labels/*.json) - 'Flying Spiker Enemy' - or ""."""
        if not sources:
            return ""
        file_id = collections.Counter(f for f, _g in sources).most_common(1)[0][0]
        self.model(file_id)
        return file_label(self.content.get(file_id), self.slots.get(file_id))

    def smst_files(self):
        """Every file of this area's chunk that reads as an SMST.

        Not only the ones something loaded: a build can carry a model no
        code stands up - the JP demo ships the magic flower's - and it is
        still the area's own art, so it can be picked by hand."""
        kept = getattr(self, "_smst_files", None)
        if kept is not None:
            return kept
        kept = []
        for file_id, (offset, size) in sorted(self.by_id.items()):
            if size <= 0:
                continue
            if self.models.get(file_id) is not None:
                kept.append(file_id)
                continue
            try:
                best = format_detect.identify_at(self.dat_path,
                                                 self.dat_start + offset, size)
            except Exception:
                continue
            if best and best[0].kind == "SMST":
                kept.append(file_id)
        self._smst_files = kept
        return kept

    def model_choices(self):
        """[(label, (file id, group)), ...] every part this area could
        draw an object with - the asset pack first, since that is where
        a level's props live, then the rest of its models."""
        out = [(_tr("(no model - marker only)"), None)]
        ids = [ASSET_PACK_ID] + [i for i in self.smst_files() if i != ASSET_PACK_ID]
        for file_id in ids:
            model = self.model(file_id)
            for group in (model or {}).get("groups") or ():
                if group.empty:
                    continue
                named = placement_module.model_name(
                    self.model_names, self.content.get(file_id), group.index)
                out.append((_tr('id {0} group {1}  ({2}t {3}q)').format(file_id, group.index, group.tris, group.quads)
                            + (f"  - {named}" if named else ""),
                            (file_id, group.index)))
        return out
