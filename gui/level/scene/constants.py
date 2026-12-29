"""Distances, limits and names used all over the level scene."""

import re

from gui.i18n import N_
import resources

# The chunk every area keeps loaded, holding what they all share -
# the chests are models out of it.
RESIDENT_CHUNK = 1

# The first chunk that is an area. The game numbers its areas from 0
# while the IDX numbers its chunks from here, and a couple of tables -
# the per-area sprite sequences among them - are indexed the game's way.
FIRST_AREA_CHUNK = 4

# How many drawn parts a file needs to be tried as a character, and how much smaller than its group
# count a skeleton may be, because a model can have one or two spare parts without bones.
MIN_CHARACTER_PARTS = 3
SKELETON_SLACK = 3

# How many frames each actor's code runs before its parts are read. Eight are enough for most, but
# some actors in rooms, such as Donglin's six ghosts, only attach their model after more.
SIM_FRAMES = 16

# Maximum distance between a child and the actor that spawned it for them to be drawn together. A
# child further away gets its own row, such as the harbour's sea plants, which belong to a seesaw on
# the other side of the water.
CHILD_REACH = 2500.0

# A spawned child with at least this many parts, none of them from its parent's files, is a separate
# character with its own row (SOP's 0x8010B2D4, 12 parts).
CHARACTER_PARTS = 8
CHARACTER_APART = 500.0

# Names for handlers, recovered by game/native_code/decomp_symbols.py, if the
# decomp has been run through it.
SYMBOLS = resources.bundled("decomp", "symbols_us.json")

# The argument that starts main.py as the events-done worker, in a built exe.
DONE_WORKER_FLAG = "--level-done-worker"

# The decomp name of an overlay's scene spawner, which creates the objects of a room.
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
PURIFIED_OFFSET = 22  # a purified chunk less this is its cursed one
STOPPED_AREAS = (1, 2, 4, 5, 6, 7, 8)  # purified by the time time stops

# The floor material Tomba's footsteps raise a firefly from, by area number,
# and how far above it (FUN_A04__80115978 spawns 0x28 over the surface).
FIREFLY_MATERIALS = {4: 5, 6: 8}
FIREFLY_LIFT = 0x28

# The snow-depth surface that a firefly floor needs in its cell, by area number.
# f_QueryActorTerrainSurface finds it at Tomba's feet.
FIREFLY_DEPTH_MATERIAL = {4: 6}

# A floor Tomba crosses under the game's control (a ladder between planes)
# has this in its kind's low byte; no footstep runs there.
AUTO_FLOOR = 0x10

# The ground firefly's replay: how many spots it rises at in one loop, and
# the frames it stays gone between flights.
FLIGHT_SPOTS = 8
FLIGHT_GAP = 45

# What the actors run from: a fresh game, every event byte done (actor_sim.progress_bytes),
# the save Tomba would arrive with (game/playtest/typical_state.py), a 100% save, or the first
# with the others' differences.
FRESH, EVENTS_DONE, BOTH = "fresh", "done", "both"
TYPICAL, COMPLETE = "typical", "complete"
RUN_NAMES = {TYPICAL: N_("typical for this level"), COMPLETE: N_("100% complete")}

# The area run with the game's "time is stopped" flag (src_CurrentArea byte 3): its palettes go grey.
TIME_STOPPED = "stopped"
AFTER_EVENTS = N_(
    "⧖ only when every event is done: each save byte read by this area's code is set to 0xFF "
    "(actor_sim.progress_bytes)"
)

# actor_sim World.spawn_events; its UNPLACED.
EVENT_REACH = 256
NOT_FRESH = N_("⧖ not in a fresh game, appears with the save: {0}")
EVENT_NOTE = N_(
    "⧖ created by its code in an event that the simulation does not play. This position comes "
    "from running its handler alone with an empty record"
)

# actor_sim Actor.discarded - A05's ice cubes once the ranch is purified.
DISCARDED_NOTE = N_(
    "its code deletes it before the first frame, so it is not visible when the level opens"
)

# Rows of the two runs within this distance, in world units, are the same row. An assembly that
# moved less than MOVED counts as not moved. A row further than MERGE_REACH outside every row of the
# first run has no valid position. A load slower than this is saved on disk - see
# game/simulation/scene_cache.py.
CACHE_WORTH = 1.0

# The two runs needed for "Both" are independent, so the events-done one runs in a separate process
# (gui/level/loading/done_worker.py) while the fresh one runs here. If it takes longer than this, it
# is built here instead.
DONE_WAIT = 180.0

# Number of class names in a loading message. The others are only counted.
LOG_CLASSES = 6
MERGE_GRID = 16.0
MOVED = 128.0
MERGE_REACH = 2000.0

# Surfaces an environment drawer builds in code (game/simulation/environment_meshes
# .py) are models of the scene's own, numbered from here.
ENVIRONMENT_ID = 0x2000

# And what an actor's draw routine put out as textured polygons, from here.
DRAWN_ID, DRAWN_END = 0x3000, 0x4000

# Game frames per second. A recorded effect clip shows one frame per game frame.
CLIP_HZ = 30

# How much of an IDX chunk the trailer takes, at the end of it.
TRAILER_BYTES = 0x700

# The marker an object with no known model is drawn as, in world units.
MARKER_SIZE = 90.0

# How far past an area MDAT's box an interior may stand on it (_room_floors).
ROOM_SLACK = 512.0

# Pickups have no handler of their own; one routine draws all of them with a model chosen by the
# reward. A binding therefore applies to all pickups of one reward. The key has the same form as a
# placement's, with 0 as the handler.
PICKUP_HANDLER = 0

# A chest has no angle in its record. The game takes it from the collision plane under it: ratan2(z1
# - z0, x1 - x0) over the plane's first four halfwords, negated (f_ApplyAreaPlaneDirectionToActor).
# The record's `plane` byte counts from one, so it is one more than the SCLD entry.
PLANE_BASE = 1
DOOR_ASIDE, SIGN_ASIDE = 110, 200  # how far behind the path things to use are put; the game's signs: 170-300

# How far outside its box a plane still contains a point. The same tolerance is used by
# f_SelectAreaPlaneContainingPosition when it searches for the plane.
PLANE_SLACK = 0x80

# How far off the ground the game's lowest crystals and apples are, and the least width
# of an object something can be dropped onto (a bridge, not a villager).
CRYSTAL_HOVER, APPLE_HOVER, PLATFORM = 128, 76, 256

# How close a spawned actor must stand to a pickup record to be it.
PICKUP_MATCH = 100.0
MOUSE_AREA = 20  # A0K, the Tiny Mouses' Berry Nuts minigame

# FUN_A0K__8010c674 holds Tomba between these on the field, x and z alike; the
# overlay's planes are the mouse house's (both of its datasets are the same one).
FIELD_EDGE = (6000, 26000)
FIELD_NET = 2000  # its ground is drawn as a net this wide
TROLLEY_AREA, TRACK_NAMED = 3, 10  # A03; every how many of the track's points say their number
FIELD_FLOOR, FIELD_WALL = -1472, 600  # the MDAT's ground; how tall the edge is drawn
