"""Finds what an area's actors build by running their own code.

It does what the game does: loads MAIN.EXE, the overlay and the area's files to their places, makes
an actor for each placement record like FUN_80072a78, and runs each actor's routine for a few frames
in psx/cpu.py. The parts it posed, the children it spawned and the sprites it started are then read
from the actor structs.

A few MAIN.EXE routines are replaced, because they use hardware that is not emulated. Their
addresses come from game/native_code/decomp_symbols.py:

    f_AllocateActorRecordByType   there are no pools, so it hands out zeroed records and
                                  remembers who asked
    f_AllocateActorModelPart      the same for parts
    f_TestActorVisibilityAndQueueForRender
                                  there is no camera, so everything counts as on screen,
                                  so the parts are posed
    f_LoadResourceChunkIntoGroup  copies an IDX trail resource into a file slot
    f_PlaySoundEffect, f_YieldCurrentCooperativeWorker
                                  do nothing

It runs as a fresh game, with every progress flag at zero.
"""

import collections
from bisect import bisect_right
import math
import os
import struct
from dataclasses import dataclass, field, replace

import numpy as np

from game.builds import game_build
from game.objects import stopped_time
from game.playtest import test_state
from game.visuals import depth_cue
from psx import cpu as psx_cpu
from psx.cpu import CPU, PASS, EmuError, s16, s32  # noqa: F401 - s16 used by level_scene
from gui.i18n import tr as _tr

EXE_HEADER = 0x800
OVERLAY_BASE = 0x80108F9C
AREA_BASE = 0x8018A000
FILE_TABLE = 0x800ECF58
FILE_SLOTS = 64
PART_BUDGET = 0x800ED098
PART_BUDGET_HELD = 0x4000
# g_ActorPool0FreeCount: transient effect spawners stop below 7, and the allocation hook never
# decreases it.
POOL_FREE = 0x800E7E7C
POOL_FREE_HELD = 0x40
NEW_GAME = 0x8007982C  # f_NewGameSetDefaultValues
SPAWN_TRANSIENT_EFFECT = 0x800310F4  # f_SpawnTransientEffect(packed id, draw depth)
# The ambient effect each area's scene controller starts when Tomba arrives outdoors (A04 0x801169E8
# spawns 0x500, A05 0x80111B50 0x600, A08 0x80115428 0x901). The simulation places the area's records and
# never runs the controller, so its blizzard (with its gusts) and its rain were missing: the effect's own
# update and draw routines do all the work once it exists, so it is spawned the way the controller does.
AREA_EFFECTS = {4: (0x500,), 5: (0x600,), 8: (0x901,)}
INTRO_CUTSCENE = 0x800BF89C  # src_IntroCutscene: 2 at New Game,
INTRO_PLAYED = 4  # 4 once the intro is over
AREA_NUMBER = 0x800BF870
HEAP = 0x80300000
HEAP_END = 0x80780000
RESIDENT_BASE = 0x80200000
STACK = 0x801FFF00

ALLOCATE_RECORD = 0x8007A980
ALLOCATE_PART = 0x8007AAE8
VISIBILITY = 0x8007712C
LOAD_GROUP = 0x80045258
PLAY_SOUND = 0x80074590
YIELD = 0x80051F80
# The two routines that attach a model to a part. Reimplemented here, so that the models loaded by
# each actor can be recorded.
SET_PART_MODEL = 0x80051B04  # f_SetActorPartModel
INIT_SINGLE_PART = 0x80051B70  # f_InitializeSinglePartActorModel

# The area's scene workers: FUN_800263e8 fills eight 0x4C-byte slots at
# 0x80100400 from the id list MAIN.EXE keeps per area, and FUN_80026368
# runs each through the table at 0x8009D314 every frame. They are what
# spawns the scene's own actors - NPCs, enemies, birds - out of tables
# the placement records never mention.
START_WORKERS = 0x800263E8
# FUN_80048d3c: points the scratchpad's plane table at file slot 7, the
# area's SCLD, which anything that stands on the ground projects onto.
START_PLANES = 0x80048D3C
RUN_WORKERS = 0x80026368
WORKER_SLOTS = 0x80100400
WORKER_SIZE = 0x4C
WORKER_COUNT = 8
WORKER_TABLE = 0x8009D314
# Ids every area runs: Tomba, the persistent pickups - drawn elsewhere.
SHARED_WORKERS = frozenset((0, 1))

# Interiors. The interior frame loop never draws the area's MDAT: a room
# is only actors, spawned by the area's scene spawner with src_Interior + 1
# (f_UpdateInteriorSceneHandoff, f_UpdateCircusInteriorSceneTransition).
INSIDE = 0x800BF816  # src_InsideWeaponlessInterior
INTERIOR = 0x800BF817  # src_Interior
TRANSITION = 0x800BF818  # src_InteriorTransition
ENTER_INTERIOR = 0x800A4AF8  # per area: moves Tomba and the camera in
MAX_SCENES = 24
PROLOGUE = 0x27BD
EXE_END = 0x800F0000
# Opcodes installed_handlers follows: a constant built by lui and addiu/ori,
# then stored at +0x1C - a routine whose frame opens within PROLOGUE_REACH
# words (some load a global first).
LUI, ADDIU, ORI, SW, JR_RA = 0x0F, 0x09, 0x0D, 0x2B, 0x03E00008
PROLOGUE_REACH = 4
# An event's actor further than this from the origin in x or z placed itself.
UNPLACED = 256
# A spawner of one kind of actor is short, and its second argument picks where.
SPAWNER_WORDS, SPAWN_MODES = 96, 4

# A room's enter routine (ENTER_INTERIOR) starts a cooperative worker with the room's resource index
# and waits for it: the worker loads that IDX trail resource - the room's NPC models - into slot 15
# (f_FinishA00InteriorEntryTransition and its twins). Here it runs immediately, with its own worker
# record; outside a room entry a start still fails.
START_WORKER = 0x80044BD4  # f_StartCooperativeWorker
TERMINATE_WORKER = 0x80051FB4  # f_TerminateCurrentCooperativeWorker
CURRENT_WORKER = 0x1F800138  # g_CurrentCooperativeWorker
WORKER_ARG = 0x6E
WORKER_RECORD = 0x80
# A model read out of a slot a trail resource was loaded into is named
# (TRAIL_ID + resource index, group), not by the slot's own file id.
TRAIL_ID = 0x1000
TOMBA_SLOT = 47  # DAT_800ED014: Tomba's costume model
# Script op 0x22 (0x80042E10) sets this gate (DAT_800BF80C byte 3) to N and
# waits until it is 0 again - cleared by the transition/text code the sim
# does not run.
MESSAGE = 0x800BF80F
# Tomba is no pooled actor but the player block, run each frame by
# FUN_80059D28 - which hands him to an overlay's own routine in some areas
# (A03: 0x80109024, whose init allocates the trolley, callback 0x8010B37C).
PLAYER = 0x800E7E80
PLAYER_FRAME = 0x80059D28
# Area start for the player: planes (START_PLANES), Tomba at his entrance,
# and in area 3 his trolley (f_AllocateActor(0, 3, 4, 27), 0x80078484).
PLAYER_START = 0x800783DC
# Where an area's draw pass poses the player before drawing him, by area
# number: A03's f_UpdateAndDrawTrolleyRiderModel seats him on the trolley
# with f_UpdateTrolleyAttachedModelTransforms (0x80109870).
PLAYER_POSE = {3: 0x80109870}
# How long a table-less scene's controller is played - SOP's intro reaches
# its last step (0x800BF9B4 = 7) by frame ~520.
CUTSCENE_FRAMES = 600

# A purified area runs its cursed overlay with its bit set here.
PURIFIED_AREAS = 0x800BFE56  # src_PurifiedAreas
# The mine's purified chunk is only reachable after all eight Cappers have been removed. Setting
# src_PurifiedAreas is not enough: the Cappers' code checks this separate bitfield, and without it a
# cursed Capper with its flame stays on every pipe.
CAPPERS_REMOVED = 0x800BF9F4
STOPPED_PURIFIED = 0x1F6  # areas 1, 2, 4-8 (game.playtest.level_run.STOPPED_PURIFIED)

# A game with every event done: each byte of New Game's block an area's code reads set to 0xFF, the
# way the game marks a finished event (src_EventWinsWindmill == -1) - except the bytes with the
# current area.
SAVE_BLOCK, SAVE_BLOCK_SIZE = AREA_NUMBER, 0x5F4
DONE = 0xFF
# src_Travelling (+0x80..+0x83): travelling, mini, invisible. This is Tomba's current state and not
# progress. The last byte is the Pig Bag's count.
TRAVELLING = AREA_NUMBER + 0x10
# src_MinigameMenu: bit 0x80 means that a minigame is running. It must not be set, or A05's peg game
# (FUN_A05__8012d340) runs at level 255.
MINIGAME_MENU = 0x800BF9C3
WORLD_BYTES = frozenset(
    (
        *range(AREA_NUMBER, AREA_NUMBER + 4),
        *range(TRAVELLING, TRAVELLING + 4),
        PURIFIED_AREAS,
        PURIFIED_AREAS + 1,
        INTRO_CUTSCENE,
        MINIGAME_MENU,
    )
)
# The Pig Bag: f_AddInventoryQuantity appends items 0x17 to 0x1C and counts
# them. An Evil Pig Door stands only if its item (+0x7E) is in the bag - with
# every event done, all six are.
PIG_BAG_COUNT, PIG_BAG = TRAVELLING + 3, TRAVELLING + 4
PIG_BAG_ITEMS = range(0x17, 0x1D)
LOAD_SIZES = {0x20: 1, 0x24: 1, 0x21: 2, 0x25: 2, 0x23: 4}
# beq bne blez bgtz slti sltiu andi xori - see _tested.
TESTS = frozenset((0x04, 0x05, 0x06, 0x07, 0x0A, 0x0B, 0x0C, 0x0E))
TEST_LOOKAHEAD = 6

# Lines: ropes, chains and fishing lines are not in any MDAT or SMST. An actor's draw routine
# (+0x18) writes them directly into the primitive buffer, where they are read. For this the camera
# is an identity matrix, and every projected vertex gets its screen position as a name (psx_cpu
# GTE.capture).
DRAW = 0x18
PRIMITIVE_CURSOR = 0x800BF544  # g_UiPrimitiveCursor
ORDERING_TABLE = 0x800ED8C8  # g_RenderOrderingTables
CAMERA = 0x1F8000F8
OT_SLOTS = 0x800
PRIMITIVE_BYTES = 0x40000
LINE_REACH = 8000  # longer than this is a misread vertex
ACTOR_REACH = 6000  # a line point this far from its actor too
# A polygon's corners are named, never guessed: only a corner beyond this is
# dropped. A0E's waterfall spans 6000 either side of its actor and 9600 down.
POLY_REACH = 16000
TERMINATOR_MASK, TERMINATOR = 0xF000F000, 0x50005000
# Render kinds that f_DrawClass4ActorRenderQueue draws itself and not through +0x18. Kind 2 is each
# area's chain drawer (A01 FUN_80129114). It is run with a queue that contains one actor: with
# +0x136 set, last frame's queue is used, with its count at +0x152 and its list at +0x14C.
CLASS4_QUEUE = 0x8003BCF4
QUEUE_HELD, QUEUE_COUNT, QUEUE_LIST = 0x1F800136, 0x1F800152, 0x1F80014C
# f_DrawClass5ActorRenderQueue: its kind 0x1F goes to an area's own drawer -
# A0K's berries (FUN_A0K__8010FF0C) to FUN_8010FC70. Held list and count.
CLASS5_QUEUE = 0x8003BF00
QUEUE5_COUNT, QUEUE5_LIST = 0x1F80015E, 0x1F800158
QUEUED5_KINDS = frozenset((0x1F,))
SEEN_RECORDS = 0x70
QUEUE_CLASS5 = 0x80077EFC  # f_QueueClass5ActorForRender
GTE_H = 26  # control register: projection distance
# How far in screen pixels an effect polygon may lie from its projected
# anchor. Ordinary sprites stay under 160, but A01's authored pipe-steam
# sheets are tall GT4s reaching roughly 1,320 pixels from that point.
SPRITE_REACH = 2048
QUEUED_KINDS = frozenset((1, 2, 3, 0x16, 0x17))
# A textured polygon's colour: 0x80 does not change the texel.
NEUTRAL = 128.0
# Marks an untextured PSX polygon in a generated level model. The viewer uses an all-white palette
# for it, so only the packet's vertex colour is visible.
SOLID_CLUT = -1
# Number of captures without output after which an actor's pass is no longer run.
QUIET_CAPTURES = 2
# In a recording a draw pass is dropped after this many empty frames in a
# row: an actor's update pass, run again only to name vertices, is empty
# for most, and re-running every pass every frame was half a load's time.
# Long enough that a draw flickering every other frame is kept.
RECORD_QUIET = 8
# While capturing, the routines that put out an actor's model and sprite
# parts do nothing: those are read from the parts and sequences already, and
# drawn a second time as captured polygons they cover the level.
PART_DRAWERS = (
    0x8003CDD8,  # f_BuildActorModelPartPrimitives
    0x8003F698,  # f_DrawModelPrimitiveStreamForCurrentArea
    0x8003C8F4,  # f_DrawActorSpriteParts
    0x8003C464,  # f_DrawActorSpritePartsWithScaleAndZRotation
    0x8003C2D4,
)  # f_DrawActorSpritePartsWithZRotation
SPRITE_DRAWERS = PART_DRAWERS[2:]
SCRIPT_ACTOR = 0x1F800214  # the actor whose script runs
DOT = 5  # world units for a pixel of a tile packet
# Routines that project the point an effect's screen-space pieces are laid
# round (f_ProjectEffectPointToScreenAndDepth): only such a point anchors a
# piece no vertex projected to. The nearest of every named point, mesh
# vertices too, sheared A01's steam puff.
EFFECT_ANCHORS = (0x800317CC,)
# src_SpriteAnimationFrame: the counter that draw routines use to choose their cell (A0E's
# waterfall: cell (frame >> 1) & 15). It is 0 while capturing. _uv_frames draws the other values
# that make a difference.
ANIMATION_FRAME = 0x1F80017C
# (size, crc32) -> what format_detect makes of a loaded file; shared by loads.
FILE_KINDS = {}
FRAME_CYCLE = 64
# Counter values a UV probe tries from the same RAM, and draws in a row it
# makes - see _uv_frames.
UV_PROBES = (1, 2, 4, 8, 16, 32)
UV_RUN_PROBE = 5

# A scene controller retires through f_RetireSceneController and calls its
# spawner twice (scene 0 as it starts, the next at each handoff); the
# spawner allocates with f_AllocateActor.
RETIRE_SCENE = 0x8007ADD0
ALLOCATE_ACTOR = 0x80072DDC

# A chest, as f_SpawnPersistentPickupPlacementTable stands one up.
CHEST_HANDLER = 0x80040558  # f_HandlePersistentChestActor
# f_HandleSecondaryItemPickup, created by f_SpawnAreaIndexedPersistentPickup: the cursed mine's ice
# boomerang in the lava, under a mudball carrier.
SECONDARY_ITEM_HANDLER = 0x8004C238
CHEST_KIND = 8
PICKUP_BIT = 0x0E
TOMBA = 0x800E7E80  # src_Tomba's actor
PLANE = 0x2A
PICKUP_BEHAVIOUR = 0x5E
CHEST_CONTENTS, CHEST_EFFECT, EFFECT_FLAGS = 0x60, 0x62, 0x64
ITEM_ID, INTERIOR_ID = 0x68, 0x6A
CONTENTS_MASK = 0xFFF
PERSIST_FLAG = 0x80

# The machine's five actor pools, as f_InitializeActorPools builds them:
# 0x34, 0x3A, 0x2A and 0x28 records, then five. f_AllocateActorRecordByType's
# first argument picks the pool, and allocation fails when it is empty - which
# is what stops a scene from standing up more than the game ever could.
# f_AllocateActorFromPool0 keeps POOL_RESERVE records back for emergencies.
POOL_SIZES = (0x34, 0x3A, 0x2A, 0x28, 5)
POOL_RESERVE = 3

ACTOR_SIZE = 0xC0
MAX_PARTS = 64
PART_SIZE = 0x44
ACTIVE, KIND, SLOT, LIFECYCLE = 0x01, 0x02, 0x03, 0x04
PART_FRAME, PART_COUNT = 0x08, 0x09
LINKED, CALLBACK, FLAGS = 0x10, 0x1C, 0x28
POSITION, SEQUENCE, BANK, TURN = 0x2C, 0x38, 0x3C, 0x54
CLASS = 0x0C  # allocation class; 6 is a transient effect
EFFECT_CLASS = 6
RENDER_KIND, QUAD_KIND, QUAD_CORNERS = 0x0B, 0x14, 0x60
# f_DrawActorSpriteParts uses this instead of every piece's CLUT if it is not zero: a released
# ground pickup's g_GroundPickupRewardDefinitions palette.
SPRITE_CLUT = 0x5C
PARTS = 0xC0
DESTROY_STATE = 3
RENDER_MODE, RENDER_MODE_MASK, SEMI_SWITCH = 0x0D, 0x0B, 0x1B
TINT = 0x18  # the colour of render modes 2 and 3
# f_DrawPresentationActorList's own routines for a render kind of these (area, kind): the last
# so many parts are ends to hang a strip of texture between, whatever model they name - the
# Windmill's collapse (0x8012A43C) and a Kujara room's (0x8013DD58), both naming group 0.
PRESENTATION_CLASS = 3
STRIP_ENDS = {(0, 3): 1, (4, 7): MAX_PARTS}
# Frames of a code-drawn effect recorded as a clip, after running it this
# many first so its particles are coming and going steadily - record_clips.
CLIP_FRAMES = 64
# The progressive load shows effects once at this many frames, then at
# their full length - each stage costs the editor a rebuild, so only one.
CLIP_STAGES = (32,)
CLIP_FULL_FRAMES = 192
# Lines cost no rows: long enough for A08's 94.x to surface, ripple and dive.
LINE_CLIP_FRAMES = 600
CLIP_WARMUP = 96
# Geometry-driven scenery reaches its cycles quickly (Water Temple is nine
# frames). Long, non-repeating particle paths still use CLIP_FRAMES.
MOVING_CLIP_FRAMES = 32
# Idle poses are not cut at an arbitrary preview length. Actors run until
# their complete actor/part state repeats twice, proving the real cycle.
# The ceiling is only protection against genuinely non-periodic logic.
POSE_LOOP_MAX_FRAMES = 512
POSE_CLIP_PARTS = 1
# Four parts excludes small short-lived effects and includes the smallest NPC and ghost.
POSE_SPAWNED_MIN_PARTS = 4
# Frames on at which a code-drawn family is drawn to see whether it moves.
CLIP_PROBES = (1, 2, 5, 11)
# A04's platform apparition, only while the area is cursed. In the purified area the same handler
# draws the ranch's water streams.
KUJARA_PLATFORM_GHOST = 0x8013AB0C
KUJARA_SNOW_FIREFLY = 0x8013E910
# The routines that create a firefly at Tomba's feet (f_SpawnSnowFireflyActor,
# f_SpawnDonglinSnowFireflyActor), by area.
GROUND_FIREFLY_SPAWNERS = {4: 0x8013EBE4, 6: 0x80141020}
# Set while one is active; the spawner does not create another until it is caught. Donglin's also
# needs Tomba's zone to be at most 12, the first part of the forest.
GROUND_FIREFLY_UP = {4: 0x800BF858, 6: 0x800BF85C}
# The longest a ground firefly's flight is followed, at the game's 30 a
# second, and its life: f_UpdateCapturedSnowFireflyMotion retires it once
# +0x40 passes 0x96 off-screen - which, rising 4 a frame, it long is.
FLIGHT_FRAMES = 900
FLIGHT_TIMER, FLIGHT_LIFE = 0x40, 0x96
DONGLIN_SNOW_FIREFLY = 0x80140E4C
DONGLIN_LIGHT_CUTSCENE = 0x800BFA20
# A07's subtype 8 is an interior-transition/warp record.  Its common
# initializer briefly attaches 12:0, but that is not a prop at the placement
# that should be presented as level geometry.
NONVISUAL_PLACEMENTS = frozenset(((0x8011A398, 8),))

FRAMES = 4
BUDGET = 400_000
# Extra passes for actors spawned too late in a run to have run at all.
SETTLE_FRAMES = 2
# A follower still closing on its target as the run ends - the koma pig's hands
# (FUN_A06__8013560c) cut the gap by an eighth a frame - runs on alone until a
# step is this short, and is read there.
CONVERGE_FRAMES = 48
CONVERGED = 0.5
# src_sp_ApproxLocation: the zone Tomba is in. Some handlers run their
# physics only while it is theirs (+0x2A) - A05's blocks, FUN_A05__8012b118 -
# so a purified ranch's rock stays in the air until Tomba walks up. Each
# zone's actors are run with Tomba in it until they rest (_settle_zones).
ZONE, ZONE_FIELD = 0x1F800207, 0x2A
# src_TombaApproxLocation, the RAM zone the scratch one is copied from each
# frame - A01's creatures (FUN_A01__80116294) test this one.
TOMBA_ZONE = 0x800E7EAA
ZONES = (ZONE, TOMBA_ZONE)
ZONE_VALUES = 0x40  # zones a gate is tried with are below this
WAKE_FRAMES = 4  # frames a zone is given to wake an actor
# A woken actor is mostly a walker, looped in place (_in_place) - its steps
# repeat within this; the full POSE_LOOP_MAX_FRAMES only made loads slow.
WOKEN_FRAMES = 96
# Skeletal clips (f_StartActorSkeletalAnimation / f_AdvanceActorSkeletalAnimation):
# the current step +0x38, and the ticks left on it in +0x0E's low 12 bits.
ANIM_STEP, ANIM_TICKS = 0x38, 0x0E
ADVANCE_SKELETAL = 0x80076D68
TRANSFORMS = (0x80051844, 0x800518FC, 0x800517F8)  # Scaled, ScaledOffset, Unscaled
RAM_BASE = 0x80000000
CLIP_STEPS = 256
# The shortest loop a nearest return may close (_nearest_return).
NEAREST_MIN = 24
ZONE_FRAMES = 96
# Blocks queue themselves on a per-frame list (FUN_A05__8010e5c4) that the
# area's collision step resolves block on block and empties
# (FUN_A05__8010e4b0): area -> (that pass, the list's count; its cursor
# follows). Without it a falling rock goes through the one below.
BLOCK_CONTACTS = {5: (0x8010D0C4, 0x80140E38)}
# How far a zone test is looked for: the handler, and what it calls.
ZONE_SCAN = 512
# Frames an actor with parts no run has drawn runs on while its state still
# moves: a purified area's ice cube (FUN_A05__8012a0c8) goes to its release
# state and is destroyed two frames on.
TRANSIT_FRAMES = 4

# A sprite sequence step: frame u16, then ticks and an opcode
# (f_AdvanceActorTimedFrameSequence).
TICKS = 0x3FFF
OPCODE = 0xC000
NEXT, JUMP, HOLD, JUMP_LOOP = 0x0000, 0x4000, 0x8000, 0xC000
# A scene table record: kind, variant, slot, reward, x, y, z (i16), the
# condition and its argument, the handler (u32) - 0xFF kind ends a list.
SCENE_RECORD = 16
SCENE_END = 0xFF
# Byte 11: 1 skips the record once the area is purified, 2 while time is
# stopped (f_Spawn*SceneActorsFromPlacementTable, every one of them).
ARG_CURSED_ONLY, ARG_TIME_RUNNING = 1, 2
MAX_STEPS = 64

TRAILER_BYTES = 0x700
# The purified mine's upward steam, whose handler keeps whole coordinates.
MINE_STEAM = 0x80133D74

# Every address above is US retail's; another build's are put in their place
# while it is open (game/builds/game_build.py).
_BUILD = game_build.Addresses(
    globals(),
    main=(
        "OVERLAY_BASE",
        "AREA_BASE",
        "FILE_TABLE",
        "PART_BUDGET",
        "POOL_FREE",
        "NEW_GAME",
        "SPAWN_TRANSIENT_EFFECT",
        "INTRO_CUTSCENE",
        "AREA_NUMBER",
        "ALLOCATE_RECORD",
        "ALLOCATE_PART",
        "VISIBILITY",
        "LOAD_GROUP",
        "PLAY_SOUND",
        "YIELD",
        "SET_PART_MODEL",
        "INIT_SINGLE_PART",
        "START_WORKERS",
        "START_PLANES",
        "RUN_WORKERS",
        "WORKER_SLOTS",
        "WORKER_TABLE",
        "INSIDE",
        "INTERIOR",
        "TRANSITION",
        "ENTER_INTERIOR",
        "START_WORKER",
        "TERMINATE_WORKER",
        "CURRENT_WORKER",
        "MESSAGE",
        "PLAYER",
        "PLAYER_FRAME",
        "PLAYER_START",
        "PURIFIED_AREAS",
        "CAPPERS_REMOVED",
        "SAVE_BLOCK",
        "TRAVELLING",
        "MINIGAME_MENU",
        "WORLD_BYTES",
        "PIG_BAG_COUNT",
        "PIG_BAG",
        "PRIMITIVE_CURSOR",
        "ORDERING_TABLE",
        "CAMERA",
        "CLASS4_QUEUE",
        "QUEUE_HELD",
        "QUEUE_COUNT",
        "QUEUE_LIST",
        "CLASS5_QUEUE",
        "QUEUE5_COUNT",
        "QUEUE5_LIST",
        "QUEUE_CLASS5",
        "PART_DRAWERS",
        "SPRITE_DRAWERS",
        "EFFECT_ANCHORS",
        "ANIMATION_FRAME",
        "RETIRE_SCENE",
        "ALLOCATE_ACTOR",
        "CHEST_HANDLER",
        "SECONDARY_ITEM_HANDLER",
        "GROUND_FIREFLY_UP",
        "DONGLIN_LIGHT_CUTSCENE",
        "ZONE",
        "TOMBA_ZONE",
        "ZONES",
        "ADVANCE_SKELETAL",
        "TRANSFORMS",
    ),
    overlay={
        "KUJARA_PLATFORM_GHOST": "A04",
        "KUJARA_SNOW_FIREFLY": "A04",
        "DONGLIN_SNOW_FIREFLY": "A06",
        "NONVISUAL_PLACEMENTS": "A07",
        "MINE_STEAM": "A01",
    },
    per_area=("PLAYER_POSE", "GROUND_FIREFLY_SPAWNERS", "BLOCK_CONTACTS"),
    slots=("TOMBA_SLOT",),
)


@dataclass
class Part:
    source: tuple  # (file id, group)
    matrix: np.ndarray  # game axes, includes scale
    position: np.ndarray  # world, game axes
    flags: int = 0
    posed: bool = True  # False: stood in rest pose by us
    # Its actor's render mode over the model's own blending - see
    # render_blend: False drawn opaque, True semi-transparent, None as authored.
    blend: object = None
    address: int = 0  # emulated model-part record
    # Render mode 3 draws every corner in this colour (1 as authored) instead of its own.
    fade: object = None


@dataclass
class Actor:
    address: int
    handler: int
    pool: int = 0  # which actor pool its record came from
    record: object = None  # the Placement, for a placed actor
    spawner: int = None  # address of the actor that made it
    worker: int = None  # id of the scene worker that made it
    parts: list = field(default_factory=list)
    bank: int = None  # file id of its sprite bank
    sprite_bank: int = None  # the bank its code chose, sequence or not
    sprite_semi: bool = False  # f_DrawActorSpriteParts mode 1 or 3
    sprite_clut: int = 0  # +0x5C, the CLUT it swaps in; 0 none
    frames: tuple = ()  # ((frame, ticks), ...)
    loops: bool = False
    reward: int = 0
    position: np.ndarray = None
    turn: tuple = None  # its three angles then, 4096 to a turn
    error: str = ""
    dead: bool = False
    failed: bool = False  # its code could not go on: a call or an address that the simulation lacks
    revived: int = 0  # how often its code tried to destroy it
    shown: bool = False  # a run of it queued it to be drawn
    # Destroyed by its code after building, before any run drew it: in a fresh
    # game, not in the level as it opens.
    discarded: bool = False
    changed: bool = False  # its last run moved +0x04/+0x05
    scene: int = None  # the room's scene index, None outside
    # Parts it allocated and then left with no model - an invisible
    # trigger, like A07's interior entrances, which load group 0 and clear
    # the pointer straight after.
    blank: int = 0
    # Every (file, group) its code attached to a part, whatever became of it.
    loaded: frozenset = frozenset()
    # Line primitives its draw routine put out: (a, b, colour a, colour b,
    # blended), points in game axes - see capture_lines.
    lines: tuple = ()
    # Textured polygons they put out: (corners, uvs, colours, CLUT word,
    # blended, page word) - see textured_primitives.
    polys: tuple = ()
    # {CLUT word: ((du, dv) per frame of ANIMATION_FRAME, ...)} for polygons
    # whose UVs step together with it; None until probed.
    uv_frames: dict = None
    # Per capture pass (DRAW, CALLBACK, None for the queue): how many
    # captures after it ran drew nothing, or None once one drew.
    silent: dict = field(default_factory=dict)
    ran: bool = False  # whether its handler has run at all
    player: bool = False  # the player block (PLAYER), not a pooled actor
    read_ran: bool = False  # whether its kept reading is from after it ran
    # (handler, reward) as its first run found them; code rewrites both.
    born: tuple = None
    # Ends the run with parts but a draw count (+0x08) of 0: nothing drawn.
    hidden: bool = False
    # Its init never finished - still in lifecycle state 0, waiting on
    # something a fresh game doesn't have.
    waiting: bool = False
    # (condition, argument) of a scene record that was spawned although its condition failed - see
    # enter_scene.
    gated: tuple = None
    pickup: object = None  # the Pickup record, for a chest
    # Render kind 0x14: a textured quad whose corners are its own shorts at
    # +0x60..+0x76 (f_DrawPresentationActorList) - 60.x's rope.
    quad: tuple = None
    # Its parts' offsets and turns at the last reading, and whether another reading is needed
    # because its code turned them after the transform.
    turns: bytes = None
    # The game's attachment effects read the already-transformed matrices and
    # world positions out of their parent's model-part records.  Keep those
    # bytes with the selected opening pose: later exploratory runs restore RAM
    # snapshots, and without this the parent still has its parts but every
    # attachment point is back at (0, 0, 0).
    pose_state: dict = field(default_factory=dict)
    # A transient captured earlier in a cutscene can outlive its emulated
    # actor record in the editor.  Its archived row keeps the recorded family
    # key here instead of following a now-reused spawner address.
    family_key: object = None
    # Idle poses recorded from the actor's update routine. Only kept for character-sized placed
    # actors that move.
    pose_clip: tuple = ()
    # How it moves in its round, when it goes somewhere (record_walks): a
    # walks.Steps over the poses of pose_clip.
    walk: object = None
    # Its lines a frame, when they change as it runs (record_line_clips).
    line_clip: tuple = None
    stale: bool = False
    restaled: bool = False


class World:
    """RAM laid out the way an area is running, and the actors in it."""

    def __init__(
        self,
        exe_path,
        overlay_path,
        dat_path,
        idx_path,
        chunk,
        area_number,
        resident_chunks=(0, 1, 2),
        purified=False,
        finished=(),
        time_stopped=False,
        save=None,
    ):
        from gui.level.scene.files import area_files

        # The addresses below are this build's, not only US retail's.
        game_build.use(exe_path)
        self.cpu = cpu = CPU()
        self.mem = mem = cpu.mem
        with open(exe_path, "rb") as f:
            exe = f.read()
        mem.load(struct.unpack_from("<I", exe, 0x18)[0], exe[EXE_HEADER:])
        with open(overlay_path, "rb") as f:
            image = os.path.basename(overlay_path).split(".")[0].upper()
            mem.load(OVERLAY_BASE, _uncued(f.read(), area_number, time_stopped, image))
        self.files = {}  # id -> (address, size)
        with open(dat_path, "rb") as dat:
            at = RESIDENT_BASE
            for number in resident_chunks:
                start, files = area_files(idx_path, number)
                if not files:
                    continue
                length = max(o + s for _i, _f, o, s in files)
                dat.seek(start)
                mem.load(at, dat.read(length))
                for _i, file_id, offset, size in files:
                    self._slot(file_id, at + offset, size)
                at = (at + length + 0xFFF) & ~0xFFF
            start, files = area_files(idx_path, chunk)
            length = max((o + s for _i, _f, o, s in files), default=0)
            dat.seek(start)
            mem.load(AREA_BASE, dat.read(length))
            for _i, file_id, offset, size in files:
                self._slot(file_id, AREA_BASE + offset, size)
            self.trail = self._trail(idx_path, chunk)
            self.dat = dat_path
        # A fresh game has the default values set by New Game, not zeroed RAM, and the intro is
        # finished, because no area can be reached before that.
        try:
            cpu.call(NEW_GAME, (), budget=BUDGET, sp=STACK)
        except EmuError:
            pass
        mem.write(INTRO_CUTSCENE, 1, INTRO_PLAYED)
        for address in finished:
            mem.write(address, 1, DONE)
        if finished:
            mem.write(PIG_BAG_COUNT, 1, len(PIG_BAG_ITEMS))
            for slot, item in enumerate(PIG_BAG_ITEMS):
                mem.write(PIG_BAG + slot, 1, item)
        if save is not None:
            self._write_save(save)
        mem.write(PART_BUDGET, 4, PART_BUDGET_HELD)
        mem.write(POOL_FREE, 1, POOL_FREE_HELD)
        mem.write(AREA_NUMBER, 1, area_number)
        # Byte 3 of src_CurrentArea is the game's "time is stopped" flag (checked against the DuckStation
        # states taken before and after: 0 -> 1, and every palette in VRAM goes grey).
        self.time_stopped = time_stopped
        if time_stopped:
            mem.write(AREA_NUMBER + 3, 1, 1)
            # The scene spawners choose their table by the arrival.
            mem.write(AREA_NUMBER + 1, 1, stopped_time.ENTRANCES.get(area_number, 0))
        self.purified = purified
        self.area_number = area_number
        self.finished = tuple(finished)
        # A cutscene is played through: every message box closes immediately - see play_cutscene.
        self.skip_messages = False
        if purified:
            mem.write(PURIFIED_AREAS, 2, mem.read(PURIFIED_AREAS, 2) | 1 << area_number)
            if area_number == 1:
                mem.write(CAPPERS_REMOVED, 1, 0xFF)
        if time_stopped:
            # A real stopped-time save: every purifiable area already purified.
            mem.write(PURIFIED_AREAS, 2, mem.read(PURIFIED_AREAS, 2) | STOPPED_PURIFIED)
            mem.write(CAPPERS_REMOVED, 1, 0xFF)
        self.heap = HEAP
        self.actors = []
        self.by_address = {}
        self.running = None
        # ((offset, size, value), ...) that new records hold. The game does not clear a record it uses again,
        # and some effects rely on that.
        self.left_in_records = ()
        self.running_worker = None
        self.running_scene = None
        self.worker_errors = []
        self.rooms = {}  # scene -> [Actor]
        # family -> [polygons per frame] of what moves - see record_clips.
        self.clips = {}
        # actor address -> [its own polygons per frame], for an actor that exists during the whole
        # recording.
        self.actor_clips = {}
        # Same, for every such effect, even one of several in its family.
        self.member_clips = {}
        self.incomplete_pose_loops = ()
        self.archived_effects = []
        self._firefly_progress = None
        self.firefly_flight = None  # see record_firefly_flight
        # scene -> records in its table, None where the spawner has none -
        # every scene up to the last with a table, run or not.
        self.room_tables = {}
        self.events = []  # (handler, [Actor]) - spawn_events
        self.pool_used = collections.Counter()  # pool -> records handed out
        # id(actor) -> (actor, RAM frame) for lines that still have to be captured - see
        # _owe_capture.
        self.owed = {}
        self.defer_capture = True  # False: draw at every reading
        self.part_owner = {}  # part address -> actor
        cpu.hooks.update(
            {
                ALLOCATE_RECORD: self._allocate_record,
                ALLOCATE_PART: self._allocate_part,
                VISIBILITY: self._visible,
                **{address: self._anchor_next for address in EFFECT_ANCHORS},
                LOAD_GROUP: self._load_group,
                SET_PART_MODEL: self._set_part_model,
                INIT_SINGLE_PART: self._init_single_part,
                PLAY_SOUND: lambda c: 0,
                YIELD: lambda c: 0,
                START_WORKER: self._start_worker,
                TERMINATE_WORKER: lambda c: 0,
            }
        )
        self.entering = False
        # slot -> IDX trail index a resource load put there; per room, as
        # it stood once the room was entered.
        self.trail_slots = {}
        self.room_trails = {}
        self.room_entry = {}  # scene -> where Tomba was put
        self.room_entry_flags = {}  # native arrival plane and facing

    # --- setup ----------------------------------------------------------

    def _load_costume(self, costume=0):
        """Tomba's model in file slot 47, as his lifecycle's disc read puts it
        there: the area's resource `costume` (g_CurrentAreaResourceOffsets
        [appearance & 0xF], the IDX trail) - SOP's intro Tomba
        (0x8010ACFC) builds from it."""
        if costume + 1 >= len(self.trail):
            return
        start, end = self.trail[costume], self.trail[costume + 1]
        if end <= start:
            return
        with open(self.dat, "rb") as dat:
            dat.seek(start)
            data = dat.read(end - start)
        target = self.mem.read(FILE_TABLE + TOMBA_SLOT * 4, 4) or self._alloc(len(data))
        try:
            self.mem.load(target, data)
        except EmuError:
            return
        self._slot(TOMBA_SLOT, target, len(data))
        self.trail_slots[TOMBA_SLOT] = costume

    def _slot(self, file_id, address, size):
        if 0 <= file_id < FILE_SLOTS:
            self.mem.write(FILE_TABLE + file_id * 4, 4, address)
            self.files[file_id] = (address, size)

    @staticmethod
    def _trail(idx_path, chunk):
        with open(idx_path, "rb") as idx:
            idx.seek(chunk * 0x800 + (0x800 - TRAILER_BYTES))
            raw = idx.read(TRAILER_BYTES)
        return struct.unpack(f"<{len(raw) // 4}I", raw)

    def _alloc(self, size):
        at = self.heap
        self.heap = (self.heap + size + 3) & ~3
        if self.heap > HEAP_END:
            raise EmuError(_tr("simulation heap exhausted"))
        self.mem.load(at, bytes(size))
        return at

    # --- hooks ----------------------------------------------------------

    def _allocate_record(self, cpu):
        # An empty pool makes the game stop spawning. Without this limit, a scene whose code keeps
        # spawning (A07's circus, with every event done) creates thousands of actors.
        pool = cpu.r[4] & 0xFF
        size = POOL_SIZES[pool] if pool < len(POOL_SIZES) else POOL_SIZES[0]
        if self.pool_used[pool] + (POOL_RESERVE if pool == 0 else 0) >= size:
            return 0
        return self._new_record(cpu)

    def _new_record(self, cpu):
        """A record like the hook's, but without checking the pool. Used for the actors of a
        placement table.
        """
        pool = cpu.r[4] & 0xFF
        self.pool_used[pool] += 1
        address = self._alloc(ACTOR_SIZE + MAX_PARTS * 4)
        for offset, size, value in self.left_in_records:
            self.mem.write(address + offset, size, value)
        self.mem.write(address + 0x0A, 1, cpu.r[6])
        self.mem.write(address + 0x0C, 1, cpu.r[5])
        parent = self.by_address.get(self.running)
        actor = Actor(
            address,
            0,
            pool=pool,
            spawner=self.running,
            worker=None if self.running else self.running_worker,
            scene=parent.scene if parent is not None else self.running_scene,
        )
        self.actors.append(actor)
        self.by_address[address] = actor
        return address

    def _allocate_part(self, cpu):
        address = self._alloc(PART_SIZE)
        self.part_owner[address] = self.running
        return address

    def _model_pointer(self, file_id, group):
        table = self.mem.read(FILE_TABLE + file_id * 4, 4)
        return table + self.mem.read(table + group * 4 + 4, 4) if table else 0

    def _note_loaded(self, address, file_id, group):
        actor = self.by_address.get(address)
        if actor is not None:
            actor.loaded = actor.loaded | {(file_id, group)}

    def _set_part_model(self, cpu):
        part, file_id, group = cpu.r[4], cpu.r[5], cpu.r[6]
        self.mem.write(part + 0x40, 4, self._model_pointer(file_id, group))
        self._note_loaded(self.part_owner.get(part) or self.running, file_id, group)
        return 0

    def _init_single_part(self, cpu):
        actor, file_id, group = cpu.r[4], cpu.r[5], cpu.r[6]
        write = self.mem.write
        write(actor + PART_FRAME, 1, 1)
        write(actor + PART_COUNT, 1, 1)
        write(actor + 0x0D, 1, 0)
        for at in (0xB8, 0xBA, 0xBC):
            write(actor + at, 2, 0x1000)
        part = self._alloc(PART_SIZE)
        self.part_owner[part] = actor
        write(actor + PARTS, 4, part)
        write(part + 6, 2, 0xFFFF)
        for at in (0x38, 0x3A, 0x3C):
            write(part + at, 2, 0x1000)
        write(part + 0x40, 4, self._model_pointer(file_id, group))
        self._note_loaded(actor, file_id, group)
        return 0

    @staticmethod
    def _anchor_next(cpu):
        """The point projected by this routine is the anchor of screen-space pieces."""
        cpu.gte.anchor_next = cpu.gte.capture is not None
        return PASS

    def _visible(self, cpu):
        self.mem.write(cpu.r[4] + ACTIVE, 1, 1)
        return 1

    def _load_group(self, cpu):
        index, group = cpu.r[4], cpu.r[5]
        if not (0 <= group < FILE_SLOTS and index + 1 < len(self.trail)):
            return 0
        start, end = self.trail[index], self.trail[index + 1]
        target = self.mem.read(FILE_TABLE + group * 4, 4)
        if end <= start or not target:
            return 0
        with open(self.dat, "rb") as dat:
            dat.seek(start)
            data = dat.read(end - start)
        try:
            self.mem.load(target, data)
            self.files[group] = (target, len(data))
            self.trail_slots[group] = index
            self._map_cache = None
        except EmuError:
            pass
        return 0

    def _start_worker(self, cpu):
        """f_StartCooperativeWorker, while a room is being entered: the
        worker runs to its end now. Anywhere else it would wait forever on
        a thread nobody runs, so it fails as it always did."""
        entry, argument = cpu.r[4], cpu.r[5] & 0xFF
        if not self.entering:
            raise EmuError(_tr("started a cooperative worker"))
        if entry & 3 or not (0x80010000 <= entry < EXE_END or OVERLAY_BASE <= entry < AREA_BASE):
            return 0
        worker = self._alloc(WORKER_RECORD)
        self.mem.write(worker + WORKER_ARG, 1, argument)
        previous = self.mem.read(CURRENT_WORKER, 4)
        registers, hi, lo = list(cpu.r), cpu.hi, cpu.lo
        self.mem.write(CURRENT_WORKER, 4, worker)
        try:
            cpu.call(entry, (), budget=BUDGET, sp=(registers[29] - 0x400) & 0xFFFFFFFF)
        except EmuError:
            pass
        finally:
            cpu.r[:] = registers
            cpu.hi, cpu.lo = hi, lo
            self.mem.write(CURRENT_WORKER, 4, previous)
        return 0

    # --- running --------------------------------------------------------

    def _write_save(self, state):
        """The items, equipment and finished events of a test_state.State, as a Test run
        leaves them - offsets into New Game's block, the same in every build."""
        write = self.mem.write
        for item in set(state.items) | set(test_state.FRESH_ITEMS):
            write(SAVE_BLOCK + test_state.INVENTORY - test_state.BASE + item, 1, state.items.get(item, 0))
        events = state.changes()[1]
        for event in events:
            write(SAVE_BLOCK + test_state.EVENTS - test_state.BASE + event, 1, DONE)
        weapon, pants, suit = state.equipment
        for offset, value in enumerate((weapon, pants - 10, 0, suit)):
            write(SAVE_BLOCK + test_state.EQUIPPED - test_state.BASE + offset, 1, value)
        bags = [item for item in PIG_BAG_ITEMS if state.items.get(item)]
        write(PIG_BAG_COUNT, 1, len(bags))
        for slot, item in enumerate(bags):
            write(PIG_BAG + slot, 1, item)

    def spawns(self, record):
        """FUN_80072a78's test: condition 1 is skipped once this area is
        purified, 2 while time is stopped. A table of a part that is closed then is not read."""
        if self.time_stopped and not stopped_time.record_used(self.area_number, record.table):
            return False
        if record.condition == ARG_CURSED_ONLY:
            return not self.mem.read(PURIFIED_AREAS, 2) >> self.area_number & 1
        return not (record.condition == ARG_TIME_RUNNING and self.time_stopped)

    def place(self, record, units):
        """An actor for one placement record - FUN_80072a78's writes."""
        cpu = self.cpu
        address = self._new_record(cpu)
        actor = self.by_address[address]
        actor.record = record
        actor.spawner = None
        w = self.mem.write
        w(address + FLAGS, 1, record.object_flags)
        w(address + CALLBACK, 4, record.handler)
        w(address + KIND, 1, record.kind)
        w(address + SLOT, 1, record.slot)
        w(address + POSITION + 2, 2, record.x)
        w(address + POSITION + 6, 2, record.y)
        w(address + POSITION + 10, 2, record.z)
        w(address + TURN + 2, 2, units(record.angle))
        w(address + TURN + 4, 2, units(record.angle2))
        return actor

    def tag_chests(self, chests):
        """Assign its record to each chest actor already made by the area's code, by save bit and
        kind. Returns the records without an actor.
        """
        read = self.mem.read
        waiting = {}
        for pickup in chests:
            waiting.setdefault((pickup.bit & 0xFFFF, pickup.reward & 0x7F), []).append(pickup)
        for actor in self.actors:
            handler = actor.born[0] if actor.born else actor.handler
            if actor.pickup is not None or handler != CHEST_HANDLER:
                continue
            key = (read(actor.address + PICKUP_BIT, 2), read(actor.address + SLOT, 1) & 0x7F)
            if waiting.get(key):
                actor.pickup = waiting[key].pop(0)
        return [p for group in waiting.values() for p in group]

    def place_chest(self, pickup, budget=BUDGET):
        """An actor for one chest record, allocated and filled as in
        f_SpawnPersistentPickupPlacementTable, so that its handler builds the body and the lid
        and places them according to its behaviour byte.
        """
        first = len(self.actors)
        self.running = None
        try:
            self.cpu.call(
                ALLOCATE_ACTOR,
                (0, pickup.type, pickup.alloc, pickup.persist & ~PERSIST_FLAG & 0xFF),
                budget=budget,
                sp=STACK,
            )
        except EmuError:
            return None
        if len(self.actors) <= first:
            return None
        actor = self.actors[first]
        a, w = actor.address, self.mem.write
        w(a + CALLBACK, 4, CHEST_HANDLER)
        w(a + KIND, 1, CHEST_KIND)
        for k, value in enumerate((pickup.x, pickup.y, pickup.z)):
            w(a + POSITION + k * 4, 4, (value << 16) & 0xFFFFFFFF)
        for at in (TURN, TURN + 2, TURN + 4):
            w(a + at, 2, 0)
        w(a + PLANE, 1, pickup.plane)
        w(a + SLOT, 1, pickup.reward & 0x7F)
        w(a + PICKUP_BIT, 2, pickup.bit & 0xFFFF)
        w(a + PICKUP_BEHAVIOUR, 1, pickup.behaviour)
        w(a + CHEST_CONTENTS, 2, pickup.config & CONTENTS_MASK)
        w(a + CHEST_EFFECT, 2, (s16(pickup.config) >> 12) & 0xFFFF)
        w(a + ITEM_ID, 2, pickup.reward >> 7)
        w(a + INTERIOR_ID, 2, pickup.persist)
        w(a + EFFECT_FLAGS, 2, 5 if pickup.persist & PERSIST_FLAG else 1)
        actor.pickup = pickup
        return actor

    def run_controller(self, entry, budget=BUDGET):
        """Run a scene controller's first frame (state 0 at worker +0x50),
        the way the game mode calls it: v0 and g_CurrentCooperativeWorker its
        worker record. What it starts runs inline, as when entering a room."""
        # Only these scenes draw Tomba from slot 47; elsewhere trail
        # resource 0 is the area's own (the mine's miners), not a costume.
        self._load_costume()
        worker = self._alloc(WORKER_RECORD)
        previous = self.mem.read(CURRENT_WORKER, 4)
        self.mem.write(CURRENT_WORKER, 4, worker)
        self.cpu.r[2] = worker
        self.entering = True
        try:
            self.cpu.call(entry, (), budget=budget, sp=STACK)
        except EmuError as e:
            self.worker_errors.append(f"controller 0x{entry:08X}: {e}")
        finally:
            self.entering = False
            self.mem.write(CURRENT_WORKER, 4, previous)

    def add_player(self):
        """Run Tomba himself from now on - see PLAYER."""
        self._load_costume()
        actor = Actor(PLAYER, PLAYER_FRAME, player=True)
        self.actors.append(actor)
        self.by_address[PLAYER] = actor
        self.running = PLAYER
        try:
            self.cpu.call(PLAYER_START, (), budget=BUDGET, sp=STACK)
        except EmuError as e:
            self.worker_errors.append(_tr('player start: {0}').format(e))
        finally:
            self.running = None

    def _run_player(self, budget=BUDGET):
        player = self.by_address.get(PLAYER)
        if player is None or not player.player or player.dead:
            return
        player.ran = True
        self.mem.write(PART_BUDGET, 2, PART_BUDGET_HELD)
        self.running = PLAYER
        try:
            self.cpu.call(PLAYER_FRAME, (), budget=budget, sp=STACK)
            pose = PLAYER_POSE.get(self.area_number)
            if pose is not None and self.mem.read(PLAYER + 0x10, 4):
                self.cpu.call(pose, (PLAYER,), budget=budget, sp=STACK)
        except EmuError as e:
            player.error = str(e)
            player.dead = player.failed = True
        finally:
            self.running = None

    def start_workers(self, budget=BUDGET):
        for routine in (START_PLANES, START_WORKERS):
            try:
                self.cpu.call(routine, (), budget=budget, sp=STACK)
            except EmuError as e:
                self.worker_errors.append(f"start 0x{routine:08X}: {e}")

    def run_workers(self, budget=BUDGET):
        """FUN_80026368, one worker at a time, so that the creator of each spawned actor is known."""
        read = self.mem.read
        for slot, worker in self.workers():
            routine = read(WORKER_TABLE + worker * 4, 4)
            if not routine:
                continue
            self.running, self.running_worker = None, worker
            self.mem.write(PART_BUDGET, 2, PART_BUDGET_HELD)
            try:
                self.cpu.call(routine, (slot,), budget=budget, sp=STACK)
            except EmuError as e:
                self.worker_errors.append(f"worker {worker}: {e}")
            finally:
                self.running_worker = None

    def workers(self):
        """[(slot address, id)] of the active scene workers."""
        read = self.mem.read
        return [
            (WORKER_SLOTS + n * WORKER_SIZE, read(WORKER_SLOTS + n * WORKER_SIZE + 2, 1))
            for n in range(WORKER_COUNT)
            if read(WORKER_SLOTS + n * WORKER_SIZE, 1)
        ]

    def run(self, frames=FRAMES, budget=BUDGET, only=None, workers=True):
        """Runs every actor for every frame. No actor is lost: one whose code asks for its deletion
        is restored, and one whose code fails keeps its parts, because the editor shows all
        objects of a level.
        """
        if only is not None:
            chosen = only

            def only(actor):
                # Actors spawned by a chosen actor run with it: Donglin's gate, created by the gated
                # pass, spawns its guard in its init.
                for _depth in range(16):
                    if actor is None:
                        return False
                    if chosen(actor):
                        return True
                    actor = self.by_address.get(actor.spawner)
                return False

        paths = {}  # id(follower) -> [position per frame]
        self._clear_contacts(BLOCK_CONTACTS.get(self.area_number))
        for _frame in range(frames):
            if self.skip_messages:
                self.mem.write(MESSAGE, 1, 0)
            if workers:
                self.run_workers(budget)
                self._run_player(budget)
            for actor in list(self.actors):
                if actor.dead or actor.player or (only is not None and not only(actor)):
                    continue
                self._run_actor(actor, budget)
                if actor.spawner is not None:
                    paths.setdefault(id(actor), []).append(self._position(actor.address))
            # As the game's collision step does each frame: a released rock
            # falling beside another is stopped where the game stops it.
            self._resolve_contacts(budget)
            if not getattr(self, 'static_edit', False) or _frame == frames - 1:
                self._read()
        # Actors spawned during the last frame never ran; give them frames
        # of their own so what they build is there to read.
        for _settle in range(SETTLE_FRAMES):
            fresh = [a for a in self.actors if not a.ran and not a.dead and (only is None or only(a))]
            if not fresh:
                break
            for actor in fresh:
                self._run_actor(actor, budget)
            self._read()
        chosen = [a for a in self.actors if not a.dead and (only is None or only(a))]
        self._transit(chosen, budget)
        self._converge(chosen, paths, budget)
        self._settle_zones(chosen, budget)
        self.settle_captures()
        # Model-less effects may initialise with zero-size geometry. Their
        # part score never improves, so _snapshot's first-pose rule would
        # keep that empty first frame forever (the Capper pipe vents).
        late = [
            a
            for a in chosen
            if not a.parts and not a.polys and self._code(self.mem.read(a.address + DRAW, 4))
        ]
        if late:
            for actor in late:
                actor.silent = {}
                self._place(actor)
            self.capture_lines(late)

    def family(self, actor):
        """Who an actor's drawing belongs to: the top of its spawner chain,
        or ("worker", id) for a transient effect a scene worker made - A01's
        rising bubbles are each their own top, one worker's all."""
        if actor.family_key is not None:
            return actor.family_key
        for _depth in range(32):
            parent = self.by_address.get(actor.spawner)
            if parent is None:
                break
            actor = parent
        if (
            actor.spawner is None
            and actor.worker is not None
            and self.mem.read(actor.address + CLASS, 1) == EFFECT_CLASS
        ):
            return ("worker", actor.worker)
        return actor.address

    def spawn_area_effects(self):
        """Start the area's ambient effects (AREA_EFFECTS), as its scene controller does."""
        for effect in AREA_EFFECTS.get(self.area_number, ()):
            try:
                self.cpu.call(SPAWN_TRANSIENT_EFFECT, (effect, 0), sp=STACK)
            except EmuError:
                pass

    def probe_transient_clips(self, frames=2, budget=BUDGET):
        """Record effects that only play at the start of a long cutscene.

        A0L starts its steam on the first call and goes on for hundreds of frames, so it is gone by
        the time the scene is read. This keeps the clip and one drawn example, then puts everything
        back for the normal run.
        """
        import copy

        outer = self.snapshot()
        previous = set(self.clips)
        archived = []
        try:
            self.run(frames, budget=budget)
            self.harvest()
            self.record_clips(budget=budget)
            new_keys = [k for k in self.clips if k not in previous]
            for number, key in enumerate(new_keys):
                representative = next((a for a in self.actors if a.polys and self.family(a) == key), None)
                if representative is None:
                    continue
                kept = copy.copy(representative)
                kept.address = -(len(self.archived_effects) + len(archived) + number + 1)
                kept.spawner = None
                kept.worker = None
                kept.family_key = ("cutscene", kept.address)
                kept.dead = kept.discarded = False
                self.clips[kept.family_key] = self.clips.pop(key)
                archived.append(kept)
        finally:
            self.restore(outer)
        self.archived_effects.extend(archived)

    def restore_archived_effects(self):
        """Expose probed cutscene effects to the ordinary scene builder."""
        for actor in self.archived_effects:
            self.actors.append(actor)
            self.by_address[actor.address] = actor

    def record_firefly_flight(self, point, frames=FLIGHT_FRAMES, budget=BUDGET):
        """One ground firefly's whole flight, frame by frame at game rate:
        risen at `point` (game x, y, z) the way a footstep raises it, run
        until the game would retire it (FLIGHT_LIFE). Kept as (point, [polygons per frame]) in
        self.firefly_flight; the world is put back as it was, since the game
        has only one up at a time and the scene replays this at its spots."""
        spawner = GROUND_FIREFLY_SPAWNERS.get(self.area_number)
        if spawner is None:
            return
        base = self.snapshot()
        defer, self.defer_capture = self.defer_capture, False
        flight = []
        try:
            at = self._alloc(12)
            x, y, z = point
            self.mem.load(at, struct.pack("<3i", int(x) << 16, int(y) << 16, int(z) << 16))
            first = len(self.actors)
            self.mem.write(GROUND_FIREFLY_UP[self.area_number], 4, 0)
            try:
                self.cpu.call(spawner, (at, 2, 0), budget=budget, sp=STACK)
            except EmuError:
                return
            ours = set(a.address for a in self.actors[first:])
            hushed = set()  # silent passes reset once, not a frame
            flier = self.actors[first].address if len(self.actors) > first else None
            for frame in range(frames):
                if self.skip_messages:
                    self.mem.write(MESSAGE, 1, 0)
                self.mem.write(ANIMATION_FRAME, 2, frame)
                for actor in list(self.actors):
                    if not actor.dead and actor.address in ours:
                        self._run_free(actor, budget)
                # What it spawns (a sparkle trail) is part of its flight.
                ours |= {a.address for a in self.actors[first:]}
                live = [a for a in self.actors if not a.dead and a.address in ours]
                if not live:
                    break
                for actor in live:
                    actor.position = self._position(actor.address)
                    if actor.address not in hushed:
                        actor.silent, _ = {}, hushed.add(actor.address)
                self.capture_lines(live, keep_draws=True, counter=frame, quiet_after=RECORD_QUIET)
                flight.append(tuple(p for a in live for p in a.polys))
                if (
                    flier is not None
                    and struct.unpack("<h", struct.pack("<H", self.mem.read(flier + FLIGHT_TIMER, 2)))[0]
                    > FLIGHT_LIFE
                ):
                    break
        finally:
            self.defer_capture = defer
            self.restore(base)
        while flight and not flight[-1]:
            flight.pop()
        if flight:
            self.firefly_flight = (tuple(point), flight)

    def add_firefly_previews(self, budget=BUDGET):
        """Show the Snow Fireflies Tomba can collect, which normally appear only when something
        triggers them.

        Kujara has five places for them, used when Tomba steps on the right ground. Donglin has them
        in nests, and one of each is kept. Their own code supplies the flight and the picture.
        """
        made = []
        if self.area_number == 4:
            for reward in range(5):
                self.cpu.r[4], self.cpu.r[5], self.cpu.r[6] = 0, 2, 0x47
                address = self._new_record(self.cpu)
                actor = self.by_address[address]
                self.mem.write(address + CALLBACK, 4, KUJARA_SNOW_FIREFLY)
                self.mem.write(address + 0x5E, 1, 1)  # free-flight mode
                self.mem.write(address + SLOT, 1, reward)
                actor.family_key = ("snow-firefly", address)
                made.append(actor)
        elif self.area_number == 6:
            found = [a for a in self.actors if a.handler == DONGLIN_SNOW_FIREFLY and a.polys]
            if found:
                self._firefly_progress = self.mem.read(DONGLIN_LIGHT_CUTSCENE, 1)
                self.mem.write(DONGLIN_LIGHT_CUTSCENE, 1, 0)
                actor = found[0]
                for duplicate in found[1:]:
                    duplicate.discarded = True
                actor.dead = actor.discarded = False
                self.mem.write(actor.address + LIFECYCLE, 1, 1)
                self.mem.write(actor.address + 5, 1, 0)  # initialise motion
                self.mem.write(actor.address + 0x5E, 1, 1)  # rising free flight
                actor.family_key = ("snow-firefly", actor.address)
                made.append(actor)
        if not made:
            return
        for _frame in range(3):
            for actor in made:
                self._run_actor(actor, budget)
            self._read()
        self.settle_captures()

    def restore_firefly_progress(self):
        if self._firefly_progress is not None:
            self.mem.write(DONGLIN_LIGHT_CUTSCENE, 1, self._firefly_progress)
            self._firefly_progress = None

    def record_clips(self, frames=CLIP_FRAMES, warmup=CLIP_WARMUP, budget=BUDGET, stages=(), staged=None):
        """Record moving effects: each family is run for `frames` frames as in the game, updated and
        then drawn. RAM and the actors are left as they were.

        What a family draws goes into `clips`, and what each lasting actor in it draws into
        `actor_clips`, for example one of five Seeds of Strength. Particles first run for `warmup`
        frames, to a steady state.

        At each frame count in `stages`, clips are made of what there is and `staged(frames)` is
        called, so that a level can show short clips while the rest is recorded.
        """
        painters = [a for a in self.actors if a.polys and not a.discarded]
        drawing = {self.family(a) for a in painters}
        effects = {
            self.family(a)
            for a in self.actors
            if not a.discarded and self.mem.read(a.address + CLASS, 1) == EFFECT_CLASS
        } & drawing
        ambient = {
            self.family(a)
            for a in self.actors
            if a.handler == KUJARA_PLATFORM_GHOST and a.polys and not a.discarded and not self.purified
        }
        # A drawer that reads src_SpriteAnimationFrame already has its exact
        # UV cycle in Actor.uv_frames. Recording that family as a geometry
        # flipbook samples frame counter 0 on every capture and consequently
        # freezes waterfalls while also making large areas very slow to load.
        uv_driven = {self.family(a) for a in painters if a.uv_frames} - ambient
        # Other things drawn by its code are recorded too if they change after a few frames, such as
        # a wheel, a flame or a flag.
        effects -= uv_driven
        effects |= ambient
        # UV-driven does not mean spatially still. Kujara's fireflies use a
        # stepped sprite/CLUT and also fly in a slow wave; excluding every
        # UV-driven family kept only one frozen sample. Probe their polygon
        # corners (not UVs), while static waterfalls continue to use their
        # cheap UV cycle.
        moving_uv = self._moving(uv_driven, budget, geometry=True)
        moving = self._moving(drawing - effects - uv_driven, budget) | moving_uv
        keys = effects | moving
        if not keys:
            return
        born = {a.address for a in self.actors}
        # Only its parts are drawn for this model (A08's 95.x, 18 of them). It runs with its family
        # but is not captured, because its bubbles are only four polygons.
        modelled = {a.address for a in self.actors if a.parts and not a.polys}
        self._restore_poses()
        base = self.snapshot()
        defer, self.defer_capture = self.defer_capture, False
        # Per family and frame: [(address, polygons)]. Only families of short-lived particles need
        # the warm-up; moving scenery is recorded immediately.
        raw = {key: [] for key in keys}
        moving_active = set(moving)
        moving_end = min(frames, MOVING_CLIP_FRAMES) if moving else 0
        effect_start = warmup if effects else 0
        # Every effect gets the complete capture window. In particular, the
        # mine's random steam is not shortened merely to reduce scene rows;
        # persistent caching handles the resulting build cost instead.
        effect_limits = {key: frames for key in effects}
        effect_end = effect_start + max(effect_limits.values()) if effect_limits else 0
        effect_marks = {}  # family -> a hash per recorded frame
        hushed = set()  # silent passes reset once, not a frame
        try:
            for frame in range(max(moving_end, effect_end)):
                if self.skip_messages:
                    self.mem.write(MESSAGE, 1, 0)
                # The frame counter is increased for updates as in the game, because periodic
                # spawners depend on it.
                self.mem.write(ANIMATION_FRAME, 2, frame)
                active_effects = {key for key, limit in effect_limits.items() if frame < effect_start + limit}
                if frame >= effect_start and frame >= moving_end and not active_effects:
                    break  # every effect's loop closed
                updating = active_effects | (moving_active if frame < moving_end else set())
                if any(isinstance(k, tuple) for k in updating):
                    self.run_workers(budget)
                for actor in list(self.actors):
                    if not actor.dead and self.family(actor) in updating:
                        self._run_free(actor, budget)
                capture = set()
                if frame < moving_end:
                    capture.update(moving_active)
                if frame >= effect_start:
                    capture.update(active_effects)
                if not capture:
                    continue
                live = [
                    a
                    for a in self.actors
                    if not a.dead and self.family(a) in capture and a.address not in modelled
                ]
                for actor in live:
                    actor.position = self._position(actor.address)
                    if actor.address not in hushed:
                        actor.silent, _ = {}, hushed.add(actor.address)
                self.capture_lines(live, keep_draws=True, counter=frame, quiet_after=RECORD_QUIET)
                by_family = collections.defaultdict(list)
                for actor in live:
                    by_family[self.family(actor)].append((actor.address, tuple(actor.polys)))
                for key in capture:
                    raw[key].append(by_family.get(key, []))
                # Once three complete repeats establish a moving scenery
                # cycle, it needs no more emulation. Water Temple's nine-cell
                # waterfalls therefore finish after 27 frames instead of 64;
                # non-periodic particles still retain the full recording.
                for key in tuple(moving_active & capture):
                    names = [repr(value) for value in raw[key]]
                    if len(names) < 6:
                        continue
                    period = next(
                        (
                            p
                            for p in range(2, len(names) // 3 + 1)
                            if len(names) >= p * 3
                            and all(names[n] == names[n % p] for n in range(len(names)))
                        ),
                        None,
                    )
                    if period is not None:
                        raw[key] = raw[key][:period]
                        moving_active.remove(key)
                done = frame + 1 - effect_start
                # An effect whose loop has shown three times is recorded no
                # longer: the full length is only for ones that never repeat.
                for key in active_effects & capture:
                    marks = effect_marks.setdefault(key, [])
                    marks.append(hash(repr(raw[key][-1])))
                    if len(marks) < 6 or len(marks) % 8:
                        continue
                    period = next(
                        (
                            p
                            for p in range(2, len(marks) // 3 + 1)
                            if len(set(marks[-p:])) > 1 and marks[-3 * p : -p] == marks[-2 * p :]
                        ),
                        None,
                    )
                    if period is not None:
                        effect_limits[key] = done
                if staged is not None and done in stages and frame + 1 < max(moving_end, effect_end):
                    here = self.snapshot()
                    self.defer_capture = defer
                    self.restore(base)
                    self._keep_clips(*self._clips_from(raw, keys, born))
                    staged(done)
                    self.restore(here)
                    self.defer_capture = False
        finally:
            self.defer_capture = defer
            self.restore(base)
        self._keep_clips(*self._clips_from(raw, keys, born))

    def record_line_clips(self, frames=LINE_CLIP_FRAMES, budget=BUDGET):
        """Record lines that change, such as A08's 94.x ripple, whose rings grow and fade. The loop
        goes on the actor that spawns them (actor.line_clip, its lines a frame), and the rings'
        own still lines are dropped. The spawner is run too, so new rings are included. Ropes and
        chains are not changed. RAM and the actors are restored afterwards.
        """
        drawers = [a for a in self.actors if a.lines and not (a.dead or a.discarded)]
        groups = collections.defaultdict(list)
        for actor in drawers:
            root = self.by_address.get(actor.spawner) if isinstance(actor.spawner, int) else None
            if root is None or root.dead or root.discarded:
                root = actor
            groups[root.address].append(actor.address)
        if not groups:
            return
        self._restore_poses()
        found = {}
        for root_address, members in groups.items():
            root = self.by_address.get(root_address)
            zone = self._wake_zone(root, budget) if self._gate_zones(root.handler) else None
            clip = self._line_clip(root_address, set(members), zone, frames, budget)
            if clip is not None:
                found[root_address] = (clip, members)
        for root_address, (clip, members) in found.items():
            for address in members:
                actor = self.by_address.get(address)
                if actor is not None:
                    actor.line_clip = ()
            self.by_address[root_address].line_clip = clip

    def _line_clip(self, root, members, zone, frames, budget):
        """One spawner group's lines a frame (see record_line_clips), or None
        when they never change."""
        base = self.snapshot()
        defer, self.defer_capture = self.defer_capture, False
        taken, marks = [], []
        hushed = set()  # silent passes reset once, not a frame
        group = {root} | members
        try:
            if zone is not None:
                self._set_zone(zone)
            for frame in range(frames):
                if self.skip_messages:
                    self.mem.write(MESSAGE, 1, 0)
                # The game's frame counter, as its update code reads it: the
                # ripple spawns a ring when it reaches 0 or 32 (& 63).
                self.mem.write(ANIMATION_FRAME, 2, frame)
                for actor in list(self.actors):
                    if actor.address in group and not actor.dead:
                        self._run_free(actor, budget)
                # Actors spawned by the group while it runs, such as the next ring, belong to it.
                group |= {a.address for a in self.actors if isinstance(a.spawner, int) and a.spawner in group}
                # Only what draws lines is captured: the spawner's own
                # model (94.x, 15 parts) cost more than all its rings.
                live = [
                    a
                    for a in self.actors
                    if a.address in group and not a.dead and (a.address != root or a.lines)
                ]
                for actor in live:
                    actor.position = self._position(actor.address)
                    if actor.address not in hushed:
                        actor.silent, _ = {}, hushed.add(actor.address)
                self.capture_lines(live, keep_draws=True, counter=frame, quiet_after=RECORD_QUIET)
                lines = tuple(line for a in live for line in a.lines)
                taken.append(lines)
                marks.append(hash(repr(lines)))
                if len(marks) >= 8 and len(set(marks)) == 1:
                    return None  # still
                if len(marks) >= 6 and not len(marks) % 4:
                    # A cycle three times over at the end - after whatever
                    # start-up (the rings its init left) came first.
                    period = next(
                        (
                            p
                            for p in range(2, len(marks) // 3 + 1)
                            if len(set(marks[-p:])) > 1 and marks[-3 * p : -p] == marks[-2 * p :]
                        ),
                        None,
                    )
                    if period is not None:
                        return taken[-period:]
        finally:
            self.defer_capture = defer
            self.restore(base)
        if len(set(marks)) < 2:
            return None
        return _looped(taken)

    def _keep_clips(self, clips, actor_clips):
        # Merged: clips probed elsewhere (a cutscene's) stay.
        self.clips.update(clips)
        self.actor_clips.update(actor_clips)

    def _clips_from(self, raw, keys, born):
        """({family: clip}, {address: clip}) from what record_clips has
        recorded so far, per family per frame [(address, polygons)]."""
        clips, actor_clips = {}, {}
        # An effect that exists, draws and moves during the whole recording gets its own clip and is
        # not part of its family's. A family is split only if it has one such effect. Separate rows
        # for every persistent particle would add hundreds of rows in Donglin and the Water Temple,
        # and the family clip already has the position and motion of every particle.
        per_actor = collections.defaultdict(list)
        actor_family = {}
        for family, recorded in raw.items():
            for entries in recorded:
                for address, polys in entries:
                    if address in born:
                        per_actor[address].append(polys)
                        actor_family[address] = family
        candidates = collections.defaultdict(list)
        for address, clip in per_actor.items():
            actor = self.by_address.get(address)
            family = actor_family.get(address)
            expected = len(raw.get(family, ()))
            snow = isinstance(getattr(actor, "family_key", None), tuple) and actor.family_key[:1] in (
                ("snow-firefly",),
                ("ground-firefly",),
            )
            if (
                actor is not None
                and len(clip) == expected
                and all(clip)
                and (self.mem.read(address + CLASS, 1) == EFFECT_CLASS or snow)
            ):
                looped = _looped(clip)
                if looped is not None:
                    candidates[actor_family.get(address)].append((address, looped))
        self.member_clips.update(
            (address, looped) for found in candidates.values() for address, looped in found
        )
        own = set()
        for family, found in candidates.items():
            if family is None or len(found) != 1:
                continue
            address, looped = found[0]
            actor_clips[address] = looped
            own.add(address)
        for key in keys:
            clip = [
                tuple(p for address, polys in entries if address not in own for p in polys)
                for entries in raw[key]
            ]
            clip = _looped(clip)
            if clip is not None:
                clips[key] = clip
        return clips, actor_clips

    def record_walks(self, candidates, budget=BUDGET):
        """The rounds of those of `candidates` that go somewhere and come back,
        with Tomba in their zone: `pose_clip` holds a pose for each set of
        models one is drawn with, `walk` how it moves (walks.Steps). The
        addresses of the actors that got one; everything is put back."""
        from game.simulation import walks

        mem, read = self.mem, self.mem.read
        self._restore_poses(candidates)
        models, _banks = self._maps()
        base = self.snapshot()
        zones = collections.defaultdict(list)
        for actor in candidates:
            zones[read(actor.address + ZONE_FIELD, 1)].append(actor.address)
        rounds = {}

        def clip(at, track, start, stop):
            actor = self.by_address[at]
            sources = [p.source for p in actor.parts]
            held = mem.bytes(at, ACTOR_SIZE + MAX_PARTS * 4)
            found = track.clip(start, stop, lambda: self._parts(actor, models))
            mem.load(at, held)
            if found is not None and [p.source for p in found[0][0]] == sources:
                rounds[at] = found

        try:
            for zone, addresses in sorted(zones.items()):
                self.restore(base)
                if zone < ZONE_VALUES:
                    self._set_zone(zone)
                tracks = {at: walks.Track(mem, at, models) for at in addresses}
                frame = 0
                for look in walks.LOOKS:
                    for frame in range(frame + 1, look + 1):
                        for at, track in tuple(tracks.items()):
                            actor = self.by_address.get(at)
                            if actor is not None and not actor.dead:
                                self._run_free(actor, budget)
                            if actor is None or actor.dead or not track.add(self._position(at)):
                                del tracks[at]
                    for at, track in tuple(tracks.items()):
                        if track.resting(look):
                            del tracks[at]
                        elif look > walks.LOOKS[0]:
                            found = track.round(last=look == walks.LOOKS[-1])
                            if found is not None:
                                clip(at, tracks.pop(at), *found)
                    if not tracks:
                        break
        finally:
            self.restore(base)
        for at, (poses, steps) in rounds.items():
            actor = self.by_address[at]
            actor.pose_clip, actor.walk = poses, steps
        return set(rounds)

    def record_pose_clips(self, candidates=None, frames=POSE_LOOP_MAX_FRAMES, budget=BUDGET, woken=None):
        """Record the idle loops of placed models that move.

        Single-part models are included, because hanging mushrooms are actors too. A loop is
        complete when every part's position has repeated for two cycles in a row. An actor whose
        whole state repeats at once does not move and gets no loop.
        """
        available = self.actors if candidates is None else candidates
        candidates = [
            a
            for a in available
            if not (a.player or a.dead or a.discarded or a.hidden)
            and len(a.parts) >= (POSE_CLIP_PARTS if a.record is not None else POSE_SPAWNED_MIN_PARTS)
        ]
        if candidates and woken is None:
            walking = self.record_walks(candidates, budget)
            candidates = [self.by_address[a.address] for a in candidates if a.address not in walking]
            available = [self.by_address.get(a.address, a) for a in available if a.address not in walking]
        if not candidates:
            return
        self._restore_poses(candidates)
        base = self.snapshot()
        recorded = {a.address: [] for a in candidates}
        places = {a.address: [] for a in candidates}  # (position, yaw) a frame
        states = {a.address: [] for a in candidates}
        pose_signatures = {a.address: [] for a in candidates}
        active = {a.address for a in candidates}
        loops = {}
        # An actor playing a looping skeletal clip gets that clip's loop
        # straight from its sequence (the ANMP steps its +0x7C table names),
        # posed by the game's own step and transform routines a tick at a
        # time - exact, and without running its handler for 512 frames.
        for actor in candidates:
            clip = self._clip_poses(actor, budget)
            if clip:
                loops[actor.address] = clip
                active.discard(actor.address)
        try:
            for _frame in range(frames):
                for address in tuple(active):
                    live = self.by_address.get(address)
                    if live is not None and not live.dead:
                        self._run_free(live, budget)
                models, _banks = self._maps()
                for address in tuple(active):
                    actor = self.by_address.get(address)
                    pieces = self._parts(actor, models) if actor is not None and not actor.dead else []
                    if not pieces:
                        active.discard(address)
                        continue
                    recorded[address].append(pieces)
                    places[address].append(
                        (self._position(address), s16(self.mem.read(address + TURN + 2, 2)))
                    )
                    pose_signatures[address].append(
                        tuple(
                            (
                                p.source,
                                tuple(np.rint(p.matrix * 4096).astype(int).reshape(-1)),
                                tuple(np.rint(p.position).astype(int)),
                            )
                            for p in pieces
                        )
                    )
                    part_state = b"".join(
                        self.mem.bytes(self.mem.read(address + PARTS + n * 4, 4), PART_SIZE)
                        for n in range(min(self.mem.read(address + PART_COUNT, 1), MAX_PARTS))
                        if self.mem.read(address + PARTS + n * 4, 4)
                    )
                    states[address].append(self.mem.bytes(address, ACTOR_SIZE) + part_state)
                    history = states[address]
                    poses = pose_signatures[address]
                    count = len(poses)
                    # A completely identical local state is deterministically
                    # static and can leave after two updates. Moving actors
                    # use their rendered transform state: unrelated monotonic
                    # counters must not prevent a visually exact game loop.
                    if count >= 2 and history[-1] == history[-2]:
                        active.discard(address)
                        continue
                    period = next(
                        (
                            p
                            for p in range(2, count // 2 + 1)
                            if poses[-2 * p : -p] == poses[-p:] and len(set(poses[-p:])) > 1
                        ),
                        None,
                    )
                    if period is not None:
                        loops[address] = tuple(recorded[address][-period:])
                        active.discard(address)
                        continue
                    # An actor can count time without moving. After twenty-four frames without a
                    # change the recording stops.
                    if count >= 24 and len(set(poses[-24:])) == 1:
                        active.discard(address)
                if not active:
                    break
        finally:
            self.restore(base)

        incomplete = {address for address in active if len(set(pose_signatures.get(address, ()))) > 1}
        # No exact period, because of a random wait between its moves (A01's hammer man,
        # FUN_A01__80123078). The loop goes from its first pose to the first return to it. It has no
        # seam, but does not contain every variation.
        for address in tuple(incomplete):
            poses = pose_signatures[address]
            back = next(
                (p for p in range(2, len(poses)) if poses[p] == poses[0] and len(set(poses[:p])) > 1), None
            )
            if back is not None:
                loops[address] = tuple(recorded[address][:back])
                incomplete.discard(address)
        # A walker never comes back to where it was (A01's mine creatures,
        # A08's 96.x once Tomba is near): its steps, less where it walked and
        # turned to, looped where it stands.
        for address in tuple(incomplete):
            standing = _in_place(recorded[address], places[address])
            local = [
                tuple(
                    (
                        p.source,
                        tuple(np.rint(p.matrix * 64).astype(int).reshape(-1)),
                        tuple(np.rint(p.position / 2).astype(int)),
                    )
                    for p in pieces
                )
                for pieces in standing
            ]
            count = len(local)
            period = next(
                (
                    p
                    for p in range(2, count // 2 + 1)
                    if local[-2 * p : -p] == local[-p:] and len(set(local[-p:])) > 1
                ),
                None,
            )
            if period is not None:
                loops[address] = tuple(standing[-period:])
            else:
                back = next(
                    (p for p in range(2, count) if local[p] == local[0] and len(set(local[:p])) > 1), None
                )
                if back is None:
                    # With random pauses and choices the motion never repeats exactly (A04's 41.0,
                    # the id-36 villager). The loop is closed at the frame most similar to the first
                    # one.
                    back = _nearest_return(standing)
                if back is None:
                    continue
                loops[address] = tuple(standing[:back])
            incomplete.discard(address)
        self.incomplete_pose_loops = tuple(sorted(set(self.incomplete_pose_loops) | incomplete))
        for address, clip in loops.items():
            actor = self.by_address.get(address)
            if actor is not None:
                actor.pose_clip = clip
        if woken is not None:
            return
        # Still only because Tomba is elsewhere: A08's 94.x queue themselves
        # (and so move) only with Tomba in their slot's zone. Recorded again
        # there, a zone at a time; the zone is put back after.
        still = [
            self.by_address[a.address]
            for a in available
            if a.address not in loops
            and a.address in self.by_address
            and a in candidates
            and self._gate_zones(a.handler)
        ]
        waking = collections.defaultdict(list)
        for actor in still:
            zone = self._wake_zone(actor, budget)
            if zone is not None:
                waking[zone].append(self.by_address[actor.address])
        if waking:
            saved = [self.mem.read(address, 1) for address in ZONES]
            for zone, actors in sorted(waking.items()):
                self._set_zone(zone)
                self.record_pose_clips(actors, min(frames, WOKEN_FRAMES), budget, woken=zone)
            for address, value in zip(ZONES, saved):
                self.mem.write(address, 1, value)

    def _drawn_by(self, keys, geometry=False):
        """{family: repr of the polygons currently drawn by its actors}.

        With `geometry`, only corners are compared. This separates moving sprite effects from
        scenery with only an animated texture.
        """
        live = [a for a in self.actors if not a.dead and self.family(a) in keys]
        for actor in live:
            actor.position = self._position(actor.address)
            actor.silent = {}
        self.capture_lines(live, keep_draws=True)
        drawn = collections.defaultdict(list)
        for actor in live:
            polys = actor.polys
            if geometry:
                polys = tuple(
                    tuple(tuple(float(v) for v in point) for point in polygon[0]) for polygon in polys
                )
            drawn[self.family(actor)].extend(polys)
        return {k: repr(drawn.get(k, ())) for k in keys}

    def _moving(self, keys, budget=BUDGET, geometry=False):
        """Which of these families draw something different at any of the
        CLIP_PROBES frames on - several, so a cycle of six (A0L's 101.x cells)
        is not mistaken for a still. RAM and the actors are left as they were."""
        if not keys:
            return set()
        base = self.snapshot()
        defer, self.defer_capture = self.defer_capture, False
        moving = set()
        try:
            before = self._drawn_by(keys, geometry)
            for frame in range(1, max(CLIP_PROBES) + 1):
                if any(isinstance(k, tuple) for k in keys):
                    self.run_workers(budget)
                for actor in list(self.actors):
                    if not actor.dead and self.family(actor) in keys:
                        self._run_free(actor, budget)
                if frame in CLIP_PROBES:
                    now = self._drawn_by(keys - moving, geometry)
                    moving |= {k for k, v in now.items() if v != before[k]}
                    if moving == keys:
                        break
        finally:
            self.defer_capture = defer
            self.restore(base)
        return moving

    def _run_free(self, actor, budget):
        """One run of an actor's handler without restoring: an actor destroyed by its code is
        removed, as in the game.
        """
        if actor.player:
            return self._run_player(budget)
        read, write = self.mem.read, self.mem.write
        handler = read(actor.address + CALLBACK, 4)
        if not handler:
            return
        write(actor.address + ACTIVE, 1, 0)
        write(PART_BUDGET, 2, PART_BUDGET_HELD)
        self.running = actor.address
        try:
            self.cpu.call(handler, (actor.address, 0, 0), budget=budget, sp=STACK)
        except EmuError:
            actor.dead = actor.failed = True
        finally:
            self.running = None
        if actor.dead or read(actor.address + LIFECYCLE, 1) == DESTROY_STATE:
            if not actor.dead:
                self.pool_used[actor.pool] -= 1
            actor.dead = True

    def _owe_capture(self, actors):
        """Marks lines and polygons of these actors to be captured later, from the current contents
        of RAM. A later reading of the same actor replaces the earlier one, so each is drawn
        once.
        """
        if not self.defer_capture:
            self.capture_lines(actors)
            return
        # The heap position is saved too. Otherwise the capture's buffers could overwrite this
        # frame's actors after a restore.
        frame = (bytes(self.mem.ram), bytes(self.mem.scratch), self.heap)
        for actor in actors:
            self.owed[id(actor)] = (actor, frame)

    def settle_captures(self):
        """Make every pending capture, each from its own frame. RAM is restored afterwards."""
        if not self.owed:
            return
        owed, self.owed = self.owed, {}
        frames = {}
        for actor, frame in owed.values():
            frames.setdefault(id(frame), (frame, []))[1].append(actor)
        ram, scratch, heap = bytes(self.mem.ram), bytes(self.mem.scratch), self.heap
        try:
            for (frame_ram, frame_scratch, frame_heap), actors in frames.values():
                self.mem.ram[:] = frame_ram
                self.mem.scratch[:] = frame_scratch
                self.heap = max(heap, frame_heap)
                self.capture_lines(actors)
        finally:
            self.mem.ram[:] = ram
            self.mem.scratch[:] = scratch
            self.heap = heap

    def _transit(self, actors, budget):
        """Actors with parts no run has drawn, their state still moving as the
        run ends, run on until it holds - see TRANSIT_FRAMES."""
        if self.finished:
            return
        for _frame in range(TRANSIT_FRAMES):
            moving = [
                a
                for a in actors
                if a.ran and a.changed and a.parts and not (a.shown or a.dead or a.discarded)
            ]
            if not moving:
                break
            for actor in moving:
                self._run_actor(actor, budget)

    def _converge(self, actors, paths, budget):
        """Followers whose last steps each came shorter, run on alone until
        they arrive - their turn held too - and read there. One whose step
        grows is wandering, not arriving, and keeps its reading."""
        mem, moving, arrived = self.mem, {}, []
        for actor in actors:
            path = paths.get(id(actor)) or ()
            if len(path) < 3 or not (actor.parts or actor.frames):
                continue
            last = np.abs(path[-1] - path[-2]).max()
            if CONVERGED < last < np.abs(path[-2] - path[-3]).max():
                moving[id(actor)] = (actor, last)
        for _frame in range(CONVERGE_FRAMES):
            if not moving:
                break
            for key, (actor, last) in list(moving.items()):
                was, turn = self._position(actor.address), mem.bytes(actor.address + TURN, 6)
                self._run_actor(actor, budget)
                step = np.abs(self._position(actor.address) - was).max()
                if actor.dead or step > last:
                    del moving[key]
                elif step <= CONVERGED and mem.bytes(actor.address + TURN, 6) == turn:
                    arrived.append(actor)
                    del moving[key]
                else:
                    moving[key] = (actor, step)
        if arrived:
            self._reread(arrived)

    def _clip_poses(self, actor, budget):
        """One loop of the skeletal clip `actor` is playing, as its parts a
        tick - or None when it plays none, it does not loop, or its handler
        poses its parts some other way. Everything is put back."""
        from formats.animation.sequences import SequenceError, read_clip

        read = self.mem.read
        # KUSEG 0x00xxxxxx is the same RAM as 0x80xxxxxx: A08's 96.x and
        # 95.x hold their step that way, and fell to recording.
        step = _kseg0(read(actor.address + ANIM_STEP, 4))
        transform = self._transform_of(actor.handler)
        if not _in_ram(step) or transform is None:
            return None
        try:
            # From the step it is on: what is left of an intro, then the loop.
            clip = read_clip(bytes(self.mem.ram), RAM_BASE, step, _ANY_POSE, max_steps=CLIP_STEPS)
        except SequenceError:
            return None
        left = read(actor.address + ANIM_TICKS, 2) & 0xFFF
        if clip.loop_start is None:
            # A clip that ends and does not loop, because its code starts the next one: the whole
            # clip from the current step, repeated.
            loop_tick, length = 0, clip.duration
        elif clip.loop_start == 0:
            loop_tick = 0
            length = clip.duration - clip.starts[clip.loop_start]
        else:
            loop_tick = left + sum(max(s.ticks, 1) for s in clip.steps[1 : clip.loop_start])
            length = clip.duration - clip.starts[clip.loop_start]
        if not 2 <= length <= POSE_LOOP_MAX_FRAMES:
            return None
        base = self.snapshot()
        models, _banks = self._maps()
        frames = []
        try:
            for tick in range(loop_tick + length):
                if tick >= loop_tick:
                    self.cpu.call(transform, (actor.address,), budget=budget, sp=STACK)
                    pieces = self._parts(actor, models)
                    if not pieces:
                        return None
                    frames.append(pieces)
                self.cpu.call(ADVANCE_SKELETAL, (actor.address,), budget=budget, sp=STACK)
        except EmuError:
            return None
        finally:
            self.restore(base)
        if (
            len(
                {
                    tuple(tuple(np.rint(p.matrix * 4096).astype(int).reshape(-1)) for p in pieces)
                    for pieces in frames
                }
            )
            < 2
        ):
            return None
        return tuple(frames)

    def _transform_of(self, handler):
        """Which of the game's part-transform routines a handler (or a
        routine it calls) poses its parts with, or None."""
        cache = self.__dict__.setdefault("_transform_cache", {})
        if handler not in cache:
            cache[handler] = None
            level, seen = [handler], {handler}
            for _depth in range(2):
                for at in level:
                    found = [t for t in self._calls(at) if t in TRANSFORMS]
                    if found:
                        cache[handler] = found[0]
                        return found[0]
                level = [t for at in level for t in self._calls(at) if t not in seen]
                seen.update(level)
        return cache[handler]

    def _zoned(self, handler):
        """Whether a handler, or a routine called by it, reads Tomba's zone (the scratch copy). Used
        by _settle_zones.
        """
        cache = self.__dict__.setdefault("_zone_cache", {})
        if handler not in cache:
            cache[handler] = False
            calls = [handler]
            calls += [t for t in self._calls(handler) if t not in calls]
            cache[handler] = any(self._reads(at, (ZONE,)) for at in calls)
        return cache[handler]

    def _gate_zones(self, handler):
        """The zones Tomba could stand in to wake a handler gated on where
        he is (either copy, two calls deep: A08's FUN_A08__80135388 through
        FUN_A08__80135354, A01's FUN_A01__80116294) - each value its gate
        compares with, and one either side - or () for one not gated."""
        cache = self.__dict__.setdefault("_gate_cache", {})
        if handler not in cache:
            cache[handler] = ()
            seen, level, found = {handler}, [handler], set()
            for _depth in range(3):
                for at in level:
                    if self._reads(at, ZONES):
                        found |= self._compared(at)
                level = [t for at in level for t in self._calls(at) if t not in seen]
                seen.update(level)
            cache[handler] = tuple(
                sorted({v + d for v in found for d in (-1, 0, 1) if 0 <= v + d < ZONE_VALUES})
            )
        return cache[handler]

    def _calls(self, address):
        """jal targets in the routine at `address`, up to its jr ra."""
        out = []
        for k in range(ZONE_SCAN):
            w = self.mem.read(address + k * 4, 4)
            if w >> 26 == 3:
                out.append(0x80000000 | (w & 0x03FFFFFF) << 2)
            if w == JR_RA and k > 2:
                break
        return out

    def _reads(self, address, wanted):
        """Whether the routine at `address` loads a byte of `wanted`."""
        high = {}
        for k in range(ZONE_SCAN):
            w = self.mem.read(address + k * 4, 4)
            op, rs, rt, imm = w >> 26, (w >> 21) & 31, (w >> 16) & 31, w & 0xFFFF
            if op == LUI:
                high[rt] = imm << 16
            elif op in (0x20, 0x24) and rs in high and ((high[rs] + s16(imm)) & 0xFFFFFFFF) in wanted:
                return True
            if w == JR_RA and k > 2:
                return False
        return False

    def _compared(self, address):
        """Small constants that the routine at `address` tests against (slti(u), xori and li
        immediates): the limits of a zone check.
        """
        out = set()
        for k in range(ZONE_SCAN):
            w = self.mem.read(address + k * 4, 4)
            op, rs, imm = w >> 26, (w >> 21) & 31, w & 0xFFFF
            if (op in (0x0A, 0x0B, 0x0E) or (op == ADDIU and rs == 0)) and imm < ZONE_VALUES:
                out.add(imm)
            if w == JR_RA and k > 2:
                break
        return out

    def _pose_now(self, actor):
        models, _banks = self._maps()
        return tuple(
            (
                p.source,
                tuple(np.rint(p.matrix * 4096).astype(int).reshape(-1)),
                tuple(np.rint(p.position).astype(int)),
            )
            for p in self._parts(actor, models)
        )

    def _wake_zone(self, actor, budget):
        """The first of the zones in its check that makes a still actor move, or None. Everything is
        restored after each try.
        """
        zones = self._gate_zones(actor.handler)
        own = self.mem.read(actor.address + ZONE_FIELD, 1)
        for zone in ((own,) if own < ZONE_VALUES else ()) + zones:
            base = self.snapshot()
            try:
                self._set_zone(zone)
                live = self.by_address.get(actor.address)
                if live is None:
                    continue
                before = self._pose_now(live)
                for _frame in range(WAKE_FRAMES):
                    self._run_free(live, budget)
                if not live.dead and self._pose_now(live) != before:
                    return zone
            finally:
                self.restore(base)
        return None

    def _set_zone(self, zone):
        for address in ZONES:
            self.mem.write(address, 1, zone)

    def _settle_zones(self, actors, budget):
        """Zone-gated actors run on with Tomba in their zone until they rest,
        and read there. Only what the rested ones became is kept: RAM, the
        heap, the actor list and every other actor are put back as they
        were (A08's zoned actors spawned lines and moved an effect)."""
        import copy

        read, mem = self.mem.read, self.mem
        zoned = [
            a
            for a in actors
            if a.parts and not (a.dead or a.discarded or a.player) and self._zoned(a.handler)
        ]
        if not zoned:
            return
        ram, scratch, heap = bytes(mem.ram), bytes(mem.scratch), self.heap
        count, pool_used = len(self.actors), collections.Counter(self.pool_used)
        trail_slots = dict(self.trail_slots)
        states = {id(a): copy.copy(a.__dict__) for a in self.actors}
        size = ACTOR_SIZE + MAX_PARTS * 4
        rested = {}
        for zone in sorted({read(a.address + ZONE_FIELD, 1) for a in zoned}):
            group = [a for a in zoned if read(a.address + ZONE_FIELD, 1) == zone]
            start = {id(a): self._position(a.address) for a in group}
            still = {id(a): 0 for a in group}
            mem.write(ZONE, 1, zone)
            self._clear_contacts(BLOCK_CONTACTS.get(self.area_number))
            for _frame in range(ZONE_FRAMES):
                for actor in group:
                    if actor.dead:
                        continue
                    was = self._position(actor.address)
                    self._run_actor(actor, budget)
                    moved = np.abs(self._position(actor.address) - was).max()
                    still[id(actor)] = still[id(actor)] + 1 if moved <= CONVERGED else 0
                self._resolve_contacts(budget)
                if all(n >= 2 for n in still.values()):
                    break
            for actor in group:
                if actor.dead or still[id(actor)] < 2:
                    continue
                if (
                    np.abs(
                        self._position(actor.address)
                        - (start[id(actor)] if actor.position is None else actor.position)
                    ).max()
                    > CONVERGED
                ):
                    # Moved since its reading - here, or falling through the
                    # run after the first frame was read (a released rock).
                    rested[id(actor)] = (actor, mem.bytes(actor.address, size))
        mem.ram[:] = ram
        mem.scratch[:] = scratch
        self.heap, self.pool_used, self.trail_slots = heap, pool_used, trail_slots
        for actor in self.actors[count:]:
            self.by_address.pop(actor.address, None)
        del self.actors[count:]
        for actor in self.actors:
            actor.__dict__.update(states[id(actor)])
            self.by_address[actor.address] = actor
        self._map_cache = None
        for actor, final in rested.values():
            mem.load(actor.address, final)
        if rested:
            self._reread([actor for actor, _final in rested.values()])

    def _resolve_contacts(self, budget):
        """This frame's block-on-block contacts - see BLOCK_CONTACTS."""
        contacts = BLOCK_CONTACTS.get(self.area_number)
        if contacts:
            try:
                self.cpu.call(contacts[0], (), budget=budget, sp=STACK)
            except EmuError:
                pass
            self._clear_contacts(contacts)

    def _clear_contacts(self, contacts):
        if contacts:
            self.mem.write(contacts[1], 2, 0)
            self.mem.write(contacts[1] + 4, 4, contacts[1])

    def _reread(self, actors):
        """A fresh reading of these actors, and their lines."""
        models, banks = self._maps()
        for actor in actors:
            actor.parts = self._parts(actor, models)
            actor.pose_state = self._pose_state(actor)
            self._sprite(actor, banks)
            self._place(actor)
            actor.turns = self._turns(actor)
        self._owe_capture(actors)

    def _run_actor(self, actor, budget):
        if actor.player:
            return self._run_player(budget)
        cpu, mem = self.cpu, self.mem
        read, write = mem.read, mem.write
        handler = read(actor.address + CALLBACK, 4)
        if not handler:
            return
        if actor.born is None:
            actor.born = (handler, read(actor.address + SLOT, 1))
        actor.handler, actor.ran = handler, True
        # As in FUN_8007a904: not visible until the call sets it. The part budget is also kept high
        # enough for every init. It is a 16-bit count, and if releases increase it past 0x7FFF it
        # becomes negative and every later actor removes itself.
        write(actor.address + ACTIVE, 1, 0)
        write(PART_BUDGET, 2, PART_BUDGET_HELD)
        before = mem.bytes(actor.address, ACTOR_SIZE + MAX_PARTS * 4)
        self.running = actor.address
        try:
            cpu.call(handler, (actor.address, 0, 0), budget=budget, sp=STACK)
        except EmuError as e:
            actor.error = str(e)
            actor.dead = True
            self.pool_used[actor.pool] -= 1  # its record goes back
        finally:
            self.running = None
        actor.shown |= bool(read(actor.address + ACTIVE, 1))
        if read(actor.address + LIFECYCLE, 1) == DESTROY_STATE:
            actor.revived += 1
            state = before[LIFECYCLE]
            if state == DESTROY_STATE or not before[PART_COUNT]:
                # Killed before anything was built: keep what it has now,
                # and stop asking.
                write(actor.address + CALLBACK, 4, handler)
                if not read(actor.address + PART_COUNT, 1):
                    mem.load(actor.address, before)
                if not actor.dead:
                    self.pool_used[actor.pool] -= 1
                actor.dead = True
            else:
                # A purified area always runs finished (LevelScene.load), and
                # its ice cubes destroy themselves there unseen - gone.
                actor.discarded |= not actor.shown and (not self.finished or self.purified)
                # Restored, so that a culled actor stays. An actor that was never drawn is removed,
                # for example a purified ranch's cube, which must not carry rocks.
                if not actor.discarded:
                    mem.load(actor.address, before)
        actor.changed = mem.bytes(actor.address + LIFECYCLE, 2) != before[LIFECYCLE : LIFECYCLE + 2]

    def _snapshot(self):
        """Keep each actor's first complete reading - the pose it takes as
        the area opens, before anything has swung or wandered off. The
        actors whose reading it took."""
        models, banks = self._maps()
        taken = []
        for actor in self.actors:
            parts = self._parts(actor, models)
            score = (sum(p.posed for p in parts), len(parts))
            best = (sum(p.posed for p in actor.parts), len(actor.parts))
            turns = self._turns(actor)
            # If a run turns its parts after transforming them, the result is one frame old. The
            # rare fish's stick does this, and its line ends at the previous frame's point, so it is
            # read once more.
            owed = actor.stale
            # A reading taken before its first run is no reading at all: a
            # sprite's init starts its sequence, which no part score sees.
            # Nor is one left at the origin: a linked child is only put
            # beside its parent on its second run.
            if (
                score > best
                or actor.position is None
                or owed
                or (actor.ran and not actor.read_ran)
                or not actor.position.any()
            ):
                actor.stale = bool(
                    not owed
                    and not actor.restaled
                    and parts
                    and actor.turns is not None
                    and turns != actor.turns
                )
                actor.restaled |= owed
                actor.read_ran = actor.ran
                actor.parts = parts
                actor.pose_state = self._pose_state(actor)
                self._sprite(actor, banks)
                self._place(actor)
                taken.append(actor)
            actor.turns = turns
        return taken

    def _turns(self, actor):
        """Its parts' own offsets and turns (+0x00..+0x0E), as bytes."""
        read, mem, a = self.mem.read, self.mem, actor.address
        out = bytearray()
        for n in range(min(read(a + PART_COUNT, 1), MAX_PARTS)):
            part = read(a + PARTS + n * 4, 4)
            if part:
                out += mem.bytes(part, 0x0E)
        return bytes(out)

    def _pose_state(self, actor):
        """Transformed matrix and position bytes for every allocated part."""
        read, mem, a = self.mem.read, self.mem, actor.address
        out = {}
        for n in range(min(read(a + PART_COUNT, 1), MAX_PARTS)):
            part = read(a + PARTS + n * 4, 4)
            if part:
                # +0x18: 3x3 matrix; +0x2C: three 32-bit world coordinates.
                out[part] = mem.bytes(part + 0x18, 0x20)
        # Some actors retain only local offsets in RAM; _parts() resolves
        # those through the parent chain for the viewer.  Attachment handlers
        # do not-they read the transform block directly-so materialise the
        # resolved pose in the saved block as the game renderer would.
        for part in actor.parts:
            if not part.address:
                continue
            matrix = np.rint(np.asarray(part.matrix) * 4096.0).astype(np.int64)
            matrix = np.clip(matrix, -32768, 32767)
            position = np.rint(np.asarray(part.position)).astype(np.int64)
            position = np.clip(position, -2147483648, 2147483647)
            out[part.address] = (
                struct.pack("<9h", *matrix.reshape(-1)) + b"\0\0" + struct.pack("<3i", *position)
            )
        return out

    def _restore_poses(self, actors=None):
        """Put selected model poses back where attachment code expects them."""
        for actor in self.actors if actors is None else actors:
            for part, state in actor.pose_state.items():
                self.mem.load(part + 0x18, state)

    def _read(self):
        """One reading, together with the lines drawn by the re-read actors in the same frame. A
        rope captured later would not match its pose.
        """
        taken = self._snapshot()
        if taken:
            # A parent's line can end at a child that was just placed (the rare fish on its stick),
            # so its spawners are drawn again too.
            again, seen = list(taken), {id(a) for a in taken}
            for actor in taken:
                parent = self.by_address.get(actor.spawner)
                while parent is not None and id(parent) not in seen:
                    seen.add(id(parent))
                    again.append(parent)
                    parent = self.by_address.get(parent.spawner)
            self._owe_capture(again)

    # --- rooms ----------------------------------------------------------

    def snapshot(self):
        # Shallow copy: an actor's record must stay the same Placement object as in the scene,
        # because the scene finds its actor by identity. Values changed by a run are assigned to the
        # actor and never changed in place.
        import copy

        return (
            bytes(self.mem.ram),
            bytes(self.mem.scratch),
            [copy.copy(a) for a in self.actors],
            self.heap,
            dict(self.files),
            dict(self.trail_slots),
            collections.Counter(self.pool_used),
        )

    def restore(self, saved):
        import copy

        ram, scratch, actors, heap, files, trail_slots, pool_used = saved
        self.pool_used = collections.Counter(pool_used)
        self.mem.ram[:] = ram
        self.mem.scratch[:] = scratch
        self.cpu._cache.clear()  # the code in free memory may be another one now
        self.actors = [copy.copy(a) for a in actors]
        self.by_address = {a.address: a for a in self.actors}
        self.heap, self.files = heap, dict(files)
        self.trail_slots = dict(trail_slots)
        self._map_cache = None

    def _code(self, address):
        """Whether an address starts a routine that opens a stack frame."""
        if address & 3 or not (0x80010000 <= address < EXE_END or OVERLAY_BASE <= address < AREA_BASE):
            return False
        return self.mem.read(address, 4) >> 16 == PROLOGUE

    def _standing(self):
        """(x, height, depth) of Tomba."""
        values = (self.mem.read(PLAYER + at, 2) for at in (0x2E, 0x32, 0x36))
        return tuple(v - 0x10000 if v & 0x8000 else v for v in values)

    def enter_scene(self, spawner, area_number, scene, budget=BUDGET):
        """Stand in the room whose scene index is `scene` the way the game
        arrives there, and spawn what its table holds. The actors made, or
        None if there is no such table. Scene 0 is the area itself, for an
        area whose spawner stands everything up (the outro)."""
        write, read = self.mem.write, self.mem.read
        if scene:
            before = self._standing()
            write(INTERIOR, 1, scene - 1)
            write(INSIDE, 1, 1)
            write(TRANSITION, 1, 2)
            enter = read(ENTER_INTERIOR + area_number * 4, 4)
            if self._code(enter):
                self.entering = True
                try:
                    self.cpu.call(enter, (), budget=budget, sp=STACK)
                except EmuError:
                    pass
                finally:
                    self.entering = False
            # Where the room's own code put Tomba: there is floor under it.
            after = self._standing()
            if after != before:
                self.room_entry[scene] = after
                field = game_build.tomba_field
                self.room_entry_flags[scene] = (
                    (read(PLAYER + 0x2A, 1) & 127)
                    | ((read(PLAYER + field(0x15C), 1) & 1) << 7)
                    | ((read(PLAYER + field(0x147), 1) & 1) << 8)
                )
        controller = self._alloc(ACTOR_SIZE + MAX_PARTS * 4)
        first = len(self.actors)
        self.running, self.running_scene = None, scene or None
        # Every placement of the area stands here at once, the game only those
        # near Tomba: the scene's own list never finds its pools full.
        placed, self.pool_used = self.pool_used, collections.Counter()
        try:
            self.cpu.call(spawner, (controller, scene), budget=budget, sp=STACK)
        except EmuError:
            return None
        finally:
            self.pool_used += placed
            self.running_scene = None
        made = self.actors[first:]
        if made and not all(self._code(read(a.address + CALLBACK, 4)) for a in made):
            return None
        if not made and not self.scene_records(spawner, scene):
            return None
        made.extend(self._spawn_gated(spawner, controller, scene, made, budget))
        return made

    def scene_records(self, spawner, scene):
        """[(kind, variant, slot, reward, x, y, z, condition, argument,
        handler)] of one scene's table, found through the spawner's own
        reference to its table of lists, or [] if none reads right."""
        read = self.mem.read
        best = []
        for table in self._spawner_tables(spawner):
            pointer = read(table + scene * 4, 4)
            records = self._records_at(pointer)
            if records is not None and len(records) > len(best):
                best = records
        return best

    def _spawner_tables(self, spawner):
        """Overlay addresses a spawner builds with lui/addiu or lui/lw in
        its first instructions - its table of scene lists among them."""
        read, registers, out = self.mem.read, {}, []
        for n in range(64):
            word = read(spawner + n * 4, 4)
            op, rs, rt, imm = word >> 26, (word >> 21) & 31, (word >> 16) & 31, word & 0xFFFF
            offset = imm - 0x10000 if imm & 0x8000 else imm
            if op == 0x0F:
                registers[rt] = imm << 16
            elif op in (0x09, 0x23) and rs in registers:
                target = (registers[rs] + offset) & 0xFFFFFFFF
                if OVERLAY_BASE <= target < AREA_BASE and target not in out:
                    out.append(target)
        return out

    def _scene_listed(self, spawner, scene):
        """False only when the spawner's table of scene lists is found and has no list for `scene`.
        Past the end of its table the spawner would read garbage until its time runs out.
        """
        tables = self._scene_tables(spawner)
        return not tables or self._has_list(tables, scene)

    def _scene_tables(self, spawner):
        """The spawner's tables of scene lists: several of their first entries are valid lists.
        Scene 0 can be missing (A05's table starts at 1), so the valid entries are counted.
        """
        read = self.mem.read
        return [
            t
            for t in self._spawner_tables(spawner)
            if sum(self._list_shaped(read(t + k * 4, 4)) for k in range(8)) >= 2
        ]

    def _has_list(self, tables, scene):
        return any(self._list_shaped(self.mem.read(t + scene * 4, 4)) for t in tables)

    def _list_shaped(self, pointer):
        """Whether `pointer` holds 16-byte scene records ending in SCENE_END,
        each handler an aligned address in code."""
        read = self.mem.read
        if not OVERLAY_BASE <= pointer < AREA_BASE:
            return False
        for n in range(64):
            if read(pointer + n * SCENE_RECORD, 1) == SCENE_END:
                return True
            handler = read(pointer + n * SCENE_RECORD + 12, 4)
            if handler & 3 or not (0x80010000 <= handler < EXE_END or OVERLAY_BASE <= handler < AREA_BASE):
                return False
        return False

    def _records_at(self, pointer):
        read = self.mem.read
        if not OVERLAY_BASE <= pointer < AREA_BASE:
            return None
        records = []
        while read(pointer, 1) != SCENE_END:
            if len(records) >= 64:
                return None
            raw = self.mem.bytes(pointer, SCENE_RECORD)
            kind, variant, slot, reward = raw[:4]
            x, y, z = struct.unpack_from("<3h", raw, 4)
            handler = struct.unpack_from("<I", raw, 12)[0]
            if not self._code(handler):
                return None
            records.append((kind, variant, slot, reward, x, y, z, raw[10], raw[11], handler))
            pointer += SCENE_RECORD
        return records

    def _spawn_gated(self, spawner, controller, scene, made, budget, moved=False):
        """The scene's records its spawner skipped - their condition does not hold in a fresh game -
        allocated the way the spawner allocates (f_AllocateActor, then position, reward and
        handler), marked gated. `moved`: `made` have run, so they are matched by their original
        record and not by position.
        """
        read, write = self.mem.read, self.mem.write
        taken = {
            (
                read(a.address + CALLBACK, 4),
                read(a.address + SLOT, 1),
                s16(read(a.address + POSITION + 2, 2)),
                s16(read(a.address + POSITION + 10, 2)),
            )
            for a in made
        }
        left = (
            collections.Counter(
                a.born or (read(a.address + CALLBACK, 4), read(a.address + SLOT, 1)) for a in made
            )
            if moved
            else None
        )
        out = []
        for kind, variant, slot, reward, x, y, z, condition, argument, handler in self.scene_records(
            spawner, scene
        ):
            if moved:
                if left[(handler, reward)] > 0:
                    left[(handler, reward)] -= 1
                    continue
            elif (handler, reward, x, z) in taken:
                continue
            # Byte 11 is 1 for a record that spawners skip in a purified area. It is not gated
            # there; it does not exist in this variant.
            if argument == ARG_CURSED_ONLY and self.purified:
                continue
            if argument == ARG_TIME_RUNNING and self.time_stopped:
                continue  # a record every spawner skips while time is stopped
            first = len(self.actors)
            self.running_scene = scene or None
            try:
                self.cpu.call(ALLOCATE_ACTOR, (controller, kind, variant, slot), budget=budget, sp=STACK)
            except EmuError:
                continue
            finally:
                self.running_scene = None
            for actor in self.actors[first : first + 1]:
                address = actor.address
                write(address + POSITION, 4, (x << 16) & 0xFFFFFFFF)
                write(address + POSITION + 4, 4, (y << 16) & 0xFFFFFFFF)
                write(address + POSITION + 8, 4, (z << 16) & 0xFFFFFFFF)
                for at in (TURN, TURN + 2, TURN + 4):
                    write(address + at, 2, 0)
                write(address + SLOT, 1, reward)
                write(address + CALLBACK, 4, handler)
                actor.gated = (condition, argument)
                actor.scene = scene or None
                out.append(actor)
        return out

    def spawn_area_gated(self, spawner, frames=FRAMES, budget=BUDGET):
        """Scene 0's records that a fresh game skips (cursed Donglin's ghost guardians), created as
        gated next to the area's own actors, and run. None while time is stopped: every event
        before it is over, so what the spawner skips never comes.
        """
        if self.time_stopped:
            return []
        controller = self._alloc(ACTOR_SIZE + MAX_PARTS * 4)
        # Shown together with actors that the game never has at the same time, so they use separate
        # pools.
        self.pool_used = collections.Counter()
        gated = self._spawn_gated(spawner, controller, 0, list(self.actors), budget, moved=True)
        chosen = {a.address for a in gated}
        if chosen:
            self.run(frames, budget, only=lambda a: a.address in chosen, workers=False)
        return gated

    def run_rooms(self, spawner, area_number, frames=FRAMES, record=True):
        """Every room the area's scene spawner has a table for, each run
        from the state the area opened in, into `rooms`."""
        section = self.mem.read(AREA_NUMBER + 1, 1)
        self.mem.write(AREA_NUMBER + 1, 1, 0)  # from 15 on, A01's spawner has one list for every scene
        base = self.snapshot()
        self.room_entry = {}
        self.room_entry_flags = {}
        rooms, tables = {}, {}
        found = self._scene_tables(spawner)
        for scene in range(1, MAX_SCENES):
            tables[scene] = (
                len(self.scene_records(spawner, scene)) if found and self._has_list(found, scene) else None
            )
            if not self._scene_listed(spawner, scene):
                continue
            self.restore(base)
            # The area's actors are gone once a room is entered, and their
            # records with them: the room gets the pools to itself.
            self.pool_used = collections.Counter()
            if self.enter_scene(spawner, area_number, scene) is None:
                continue
            self.run(frames, only=lambda a, s=scene: a.scene == s, workers=False)
            self.harvest()
            room = [a for a in self.actors if a.scene == scene]
            if record:
                self.record_pose_clips(room)
            rooms[scene] = [self.by_address[a.address] for a in room if a.address in self.by_address]
            self.room_trails[scene] = dict(self.trail_slots)
        self.restore(base)
        self.mem.write(AREA_NUMBER + 1, 1, section)
        self.rooms = rooms
        last = max((s for s, n in tables.items() if n is not None), default=0)
        self.room_tables = {s: n for s, n in tables.items() if s <= last}

    def spawn_events(self, handlers, frames=FRAMES, budget=BUDGET, reach=UNPLACED, placed=False):
        """Run each of `handlers` that was not run yet, on an empty record, and add it to `events`
        if its result is `reach` or more from the origin in x or z. These are actors placed by an
        event's own code, such as petrified Tabby in A0F (FUN_A0F__80117fa4). The world is
        restored afterwards.

        `handlers` may be {handler: its spawners} (installed_handlers). A spawner that places what
        it makes, such as f_SpawnTreasureHouseGuardQuestActor, is then called for each of its modes.
        `placed` leaves out all others and records no idle loop.
        """
        spawners = handlers if isinstance(handlers, dict) else {}
        seen = set()
        for actors in (self.actors, *self.rooms.values()):
            seen |= {a.handler for a in actors} | {a.born[0] for a in actors if a.born}
        base = self.snapshot()
        events = []
        for handler, spawner, mode in self._event_starts(
            sorted(set(handlers) - seen), spawners, base, budget
        ):
            if placed and spawner is None:
                continue
            address = self._bare_world(base)
            if spawner is None:
                self.mem.write(address + CALLBACK, 4, handler)
                root = Actor(address, handler)
                self.actors.append(root)
                self.by_address[address] = root
            else:
                root = self._call_spawner(spawner, address, mode, handler, budget)
            self.run(frames, budget=budget, only=lambda a, r=root: a is r, workers=False)
            # One whose code faults keeps what it built, as in run().
            tree = [a for a in subtree(self, root) if not a.discarded]
            if any(
                (a.parts or a.frames)
                and a.position is not None
                and max(abs(a.position[0]), abs(a.position[2])) >= max(reach, 1)
                for a in tree
            ):
                if not placed:
                    self.record_pose_clips(tree)
                tree = [self.by_address[a.address] for a in tree if a.address in self.by_address]
                events.append((handler, tree))
        self.restore(base)
        self.events = events

    def _bare_world(self, base):
        """The area as `base` with no actors in it, and room for one: its address."""
        self.restore(base)
        self.actors, self.by_address, self.running = [], {}, None
        self.pool_used = collections.Counter()
        address = self._alloc(ACTOR_SIZE + MAX_PARTS * 4)
        self.mem.load(address, bytes(ACTOR_SIZE + MAX_PARTS * 4))
        return address

    def _call_spawner(self, spawner, source, mode, handler, budget):
        """The actor `spawner` (source actor, mode) makes for `handler`, or None."""
        try:
            self.cpu.call(spawner, (source, mode), budget=budget, sp=STACK)
        except EmuError:
            return None
        return next((a for a in self.actors if self.mem.read(a.address + CALLBACK, 4) == handler), None)

    def _event_starts(self, handlers, spawners, base, budget):
        """(handler, spawner or None, mode) of every event actor to stand up:
        one per place its spawners put it, else its bare record."""
        out = []
        for handler in handlers:
            places = set()
            for spawner in spawners.get(handler, ()) if isinstance(spawners, dict) else ():
                for mode in range(SPAWN_MODES):
                    root = self._call_spawner(spawner, self._bare_world(base), mode, handler, budget)
                    at = (
                        None
                        if root is None
                        else tuple(self.mem.read(root.address + POSITION + n, 4) >> 16 for n in (0, 4, 8))
                    )
                    if at and at[0] and at[2] and at not in places:
                        places.add(at)
                        out.append((handler, spawner, mode))
            if not places:
                out.append((handler, None, 0))
        return out

    def capture_lines(
        self, actors=None, budget=BUDGET, keep_draws=False, counter=0, quiet_after=QUIET_CAPTURES, effects=()
    ):
        """Collect the lines each actor draws, such as ropes. The draw routine (+0x18) runs once and
        then the update handler, because some draw from there (A06's
        f_UpdateLaughingCryingDoorTriggerActor).

        RAM is left as it was. With `keep_draws`, what a draw routine wrote to its own actor stays,
        because an effect's sprite steps there (FUN_80027CB4 stores the next frame at +0x38).
        `effects`: actors without parts, whose models and dots are read too.
        """
        mem, cpu = self.mem, self.cpu
        ram, scratch, heap, count = bytes(mem.ram), bytes(mem.scratch), self.heap, len(self.actors)
        found, drawn_state = {}, {}
        held = {address: cpu.hooks.get(address) for address in PART_DRAWERS}
        cpu.hooks.update({address: _draw_nothing for address in PART_DRAWERS})
        # The projection distance at the capture depth: a sprite laid out in
        # screen pixels round a projected point (f_DrawProjectedSpriteDefinition
        # Stream scales by H / z) comes out a world unit a pixel.
        screen = cpu.gte.c[GTE_H]
        cpu.gte.c[GTE_H] = psx_cpu.CAPTURE_DEPTH
        try:
            ot, primitives = self._alloc(OT_SLOTS * 4), self._alloc(PRIMITIVE_BYTES)
            queue = self._alloc(4)
            mem.load(CAMERA, struct.pack("<9h2x3i", 0x1000, 0, 0, 0, 0x1000, 0, 0, 0, 0x1000, 0, 0, 0))
            mem.write(ORDERING_TABLE, 4, ot)
            # A clip's frame gives its own count: a Kujara firefly's three
            # cells step by it, and held at 0 its flipbook showed one.
            mem.write(ANIMATION_FRAME, 2, counter)

            def draw(actor, offset, routine):
                """([line], [textured polygon]) one pass puts out."""
                mem.load(ot, bytes(OT_SLOTS * 4))
                mem.write(PRIMITIVE_CURSOR, 4, primitives)
                if offset == CALLBACK:
                    mem.write(actor.address + ACTIVE, 1, 0)
                    mem.write(PART_BUDGET, 2, PART_BUDGET_HELD)
                elif offset is None:
                    mem.write(queue, 4, actor.address)
                    mem.write(actor.address + ACTIVE, 1, 1)
                    mem.write(QUEUE_HELD, 1, 1)
                    held5 = routine == CLASS5_QUEUE
                    mem.write(QUEUE5_COUNT if held5 else QUEUE_COUNT, 2, 1)
                    mem.write(QUEUE5_LIST if held5 else QUEUE_LIST, 4, queue)
                    if held5:
                        # Its handler marks records the camera sees (+0x70
                        # bits, FUN_A0K__8010FDD8); the editor has no camera.
                        mem.write(actor.address + SEEN_RECORDS, 4, 0xFFFFFFFF)
                        # Its records are sprites that are not drawn by other code.
                        for address in SPRITE_DRAWERS:
                            cpu.hooks.pop(address, None)
                cpu.gte.capture = {}
                cpu.gte.anchors, cpu.gte.runs = set(), {}
                cpu.gte.cursor = lambda: self.mem.read(PRIMITIVE_CURSOR, 4)
                if actor in effects:
                    for address in set(PART_DRAWERS) - set(SPRITE_DRAWERS):
                        cpu.hooks.pop(address, None)
                self.running = actor.address
                try:
                    cpu.call(routine, (actor.address, 0, 0), budget=budget, sp=STACK)
                except EmuError:
                    pass
                finally:
                    self.running = None
                    cpu.hooks.update({address: _draw_nothing for address in PART_DRAWERS})
                return self._read_primitives(ot, cpu.gte.capture, cpu.gte.anchors, actor in effects, cpu.gte.runs)

            for actor in list(self.actors if actors is None else actors):
                lines, polys, passes, painters = [], [], [], []
                # A class-5 area drawer moves the actor to each of its own records in turn, so its
                # polygons are at the positions of the records.
                placed = []
                for offset in (DRAW, CALLBACK):
                    routine = mem.read(actor.address + offset, 4)
                    if self._code(routine) and not (offset == CALLBACK and actor.dead):
                        passes.append((offset, routine))
                kind = mem.read(actor.address + RENDER_KIND, 1)
                if kind in QUEUED_KINDS:
                    passes.append((None, CLASS4_QUEUE))
                elif actor.handler >= OVERLAY_BASE and (
                    kind in QUEUED5_KINDS or self._class5_drawn(actor.handler)
                ):
                    # MAIN's own kind 0x1F is the persistent pickup manager
                    # (FUN_8004CC88), whose crystals the scene draws already.
                    mem.write(actor.address + RENDER_KIND, 1, min(QUEUED5_KINDS))
                    passes.append((None, CLASS5_QUEUE))
                # Only a drawer that reads the frame counter is probed for UV steps.
                mem.watch_hit = False
                if actor.uv_frames is None:
                    mem.watch = ANIMATION_FRAME
                updated = None  # (before, after) the update pass
                for offset, routine in passes:
                    # A pass that has drawn nothing twice since its actor ran
                    # is not run again: re-reads repeat it for every actor.
                    quiet = actor.silent.get(offset, 0)
                    if quiet is not None and quiet >= quiet_after:
                        continue
                    before = mem.bytes(actor.address, ACTOR_SIZE) if offset == CALLBACK else None
                    drawn_lines, drawn_polys = draw(actor, offset, routine)
                    if before is not None:
                        updated = (before, mem.bytes(actor.address, ACTOR_SIZE))
                    # A class-4 draw steps a sprite stream kept on its actor
                    # (Kujara's snow firefly, FUN_A04__8013cc28 at +0x78):
                    # kept like a +0x18 draw's, or its three cells are one.
                    # What the update pass itself changed is not kept - it
                    # ran after the frame's own update, and a clip moved its
                    # actor twice a frame (Kujara's ground firefly rose 8).
                    if keep_draws and (offset == DRAW or routine == CLASS4_QUEUE):
                        state = bytearray(mem.bytes(actor.address, ACTOR_SIZE))
                        if updated is not None:
                            was, now = updated
                            for k in range(ACTOR_SIZE):
                                if was[k] != now[k] and state[k] == now[k]:
                                    state[k] = was[k]
                        drawn_state[actor.address] = bytes(state)
                    lines.extend(drawn_lines)
                    (placed if routine == CLASS5_QUEUE else polys).extend(drawn_polys)
                    if drawn_polys:
                        painters.append((offset, routine))
                    if drawn_lines or drawn_polys:
                        actor.silent[offset] = None
                    elif actor.ran and quiet is not None:
                        actor.silent[offset] = quiet + 1
                counted = mem.watch_hit
                mem.watch = 0
                if painters and actor.uv_frames is None:
                    actor.uv_frames = (
                        self._uv_frames(lambda: [p for o, r in painters for p in draw(actor, o, r)[1]])
                        if counted
                        else {}
                    )
                if (lines or polys) and actor.position is not None:
                    # Drawn frames after the pose was read. They are moved back with the actor, and
                    # a point far away from it is a misread vertex.
                    now = self._position(actor.address)
                    shift = actor.position - now

                    def near(point, reach=ACTOR_REACH):
                        return np.max(np.abs(point - actor.position)) <= reach

                    moved = []
                    for a, b, color_a, color_b, blended in lines:
                        a, b = np.asarray(a) + shift, np.asarray(b) + shift
                        if near(a) and near(b):
                            moved.append((tuple(a), tuple(b), color_a, color_b, blended))
                    lines = moved
                    moved = []
                    for corners, uvs, colours, clut, blended, page in polys:
                        corners = [np.asarray(c) + shift for c in corners]
                        if all(near(c, POLY_REACH) for c in corners):
                            moved.append(
                                (tuple(tuple(c) for c in corners), uvs, colours, clut, blended, page)
                            )
                    polys = moved
                # Do not discard a draw solely because the actor record is at
                # the origin. Attached effects deliberately leave their own
                # position at zero and draw through a parent's posed matrix;
                # Donglin's snow fireflies and several small environmental
                # effects use exactly that arrangement. The captured GTE
                # vertices, not the actor record, are their real placement.
                polys.extend(
                    (tuple(tuple(c) for c in corners), uvs, colours, clut, blended, page)
                    for corners, uvs, colours, clut, blended, page in placed
                )
                if lines or polys:
                    found[id(actor)] = (actor, lines, polys)
        except EmuError:
            pass
        finally:
            mem.__dict__.pop("read", None)
            for address, hook in held.items():
                if hook is None:
                    cpu.hooks.pop(address, None)
                else:
                    cpu.hooks[address] = hook
            cpu.gte.capture = None
            cpu.gte.c[GTE_H] = screen
            mem.ram[:] = ram
            mem.scratch[:] = scratch
            self.heap = heap
            for address, state in drawn_state.items():
                mem.load(address, state)
            for extra in self.actors[count:]:
                self.by_address.pop(extra.address, None)
            del self.actors[count:]
            self._map_cache = None
        for actor in (self.actors if actors is None else actors):
            actor.lines = tuple(found[id(actor)][1]) if id(actor) in found else ()
            actor.polys = tuple(found[id(actor)][2]) if id(actor) in found else ()
        return len(found)

    def _class5_drawn(self, handler):
        """Whether a handler queues itself for class 5 with render kind 0x1F -
        drawn by the area's own routine - whenever its camera test passes
        (A0K's berries): it stores 0x1F to +0x0B and calls
        f_QueueClass5ActorForRender."""
        cache = self.__dict__.setdefault("_class5_cache", {})
        if handler in cache:
            return cache[handler]
        found, set_kind, value = False, False, {}
        read = self.mem.read
        if self._code(handler):
            for n in range(1, 400):
                word = read(handler + n * 4, 4)
                if word >> 16 == PROLOGUE and word & 0x8000:
                    break
                op, rs, rt, imm = word >> 26, (word >> 21) & 31, (word >> 16) & 31, word & 0xFFFF
                if op == ADDIU and rs == 0:
                    value[rt] = imm
                elif op == 0x28 and imm == RENDER_KIND and value.get(rt) in QUEUED5_KINDS:
                    set_kind = True
                elif op == 3 and ((word & 0x3FFFFFF) << 2 | 0x80000000) == QUEUE_CLASS5:
                    found = True
        cache[handler] = found and set_kind
        return cache[handler]

    def _uv_frames(self, paint):
        """{CLUT word: ((du, dv), ...)} - how the UVs of the polygons drawn by `paint` move as
        ANIMATION_FRAME counts from 0, for one period, one entry per frame. The frames are drawn
        one after another without restoring RAM, because some routines keep a separate counter
        (purified Kujara's water has 8 cells, one per two draws). RAM is restored at the end.
        """
        mem = self.mem
        ram, scratch = bytes(mem.ram), bytes(mem.scratch)

        def at(frame):
            mem.write(ANIMATION_FRAME, 2, frame)
            return paint()

        def fresh(frame):
            mem.ram[:] = ram
            mem.scratch[:] = scratch
            return at(frame)

        try:
            # Most drawers never move their UVs: a counter-driven one shows at
            # one of these counter values, a self-counting one within a few
            # draws in a row. Only a mover is drawn the whole cycle.
            still = [p[1] for p in fresh(0)]
            if all([p[1] for p in fresh(f)] == still for f in UV_PROBES) and all(
                [p[1] for p in at(f)] == still for f in range(1, UV_RUN_PROBE)
            ):
                return {}
            mem.ram[:] = ram
            mem.scratch[:] = scratch
            frames = [at(f) for f in range(FRAME_CYCLE)]
        finally:
            mem.ram[:] = ram
            mem.scratch[:] = scratch
        base = frames[0]
        if all([p[1] for p in polys] == [p[1] for p in base] for polys in frames):
            return {}
        moves = {}  # CLUT word -> [{(du, dv)} per frame]
        for polys in frames:
            if len(polys) != len(base) or any(p[3] != b[3] for p, b in zip(polys, base)):
                return {}
            now = {}
            for poly, first in zip(polys, base):
                now.setdefault(first[3], set()).update(
                    (u - u0, v - v0) for (u, v), (u0, v0) in zip(poly[1], first[1])
                )
            for clut, found in now.items():
                moves.setdefault(clut, []).append(found)
        out = {}
        for clut, per_frame in moves.items():
            if any(len(found) != 1 for found in per_frame):
                continue
            steps = [next(iter(found)) for found in per_frame]
            if all(step == (0, 0) for step in steps):
                continue
            period = next(
                p
                for p in range(1, FRAME_CYCLE + 1)
                if FRAME_CYCLE % p == 0 and all(steps[k] == steps[k % p] for k in range(FRAME_CYCLE))
            )
            out[clut] = tuple(steps[:period])
        return out

    @staticmethod
    def _sprite_corner(points, anchors=(), last=()):
        """A resolver for corners no vertex projected to: a screen-space sprite
        piece round the nearest projected point, a pixel a world unit (see
        capture_lines), or None. `last` names the points projected just before the piece was drawn."""
        named = list(points.items())
        pinned = [(xy, point) for xy, point in named if xy in anchors]
        near = [(xy, points[xy]) for xy in last if xy in points]
        # Pieces of one sprite have different middles, so the nearest point is not always the same.
        first = [one for one in near if one[0] in anchors][-1:] or near * (len(near) == 1)

        def resolve(xy, around=None):
            # A polygon's corners hang from one point, the one nearest
            # `around` (their middle): each corner from its own nearest
            # sheared A01's steam puff, one corner caught by the vent's mesh.
            at = xy if around is None else around
            best = None
            for candidates in (first, pinned, near, named):
                for (nx, ny), point in candidates:
                    dx, dy = at[0] - nx, at[1] - ny
                    if max(abs(dx), abs(dy)) <= SPRITE_REACH and (
                        best is None or abs(dx) + abs(dy) < best[0]
                    ):
                        best = (abs(dx) + abs(dy), point, nx, ny)
                if best is not None:
                    break
            if best is None:
                return None
            _d, point, nx, ny = best
            return (point[0] + xy[0] - nx, point[1] + xy[1] - ny, point[2])

        return resolve

    def _read_primitives(self, ot, points, anchors=(), dots=False, runs=None):
        """([line], [textured polygon]) linked into the ordering table. `dots`: with the tile packets.
        `runs`: the points projected before each packet, as the GTE keeps them."""
        out, polys = [], []
        starts = sorted(((at & 0xFFFFFF, names) for at, names in (runs or {}).items()), key=lambda run: run[0])
        first = [at for at, _names in starts]
        for head in struct.unpack(f"<{OT_SLOTS}I", self.mem.bytes(ot, OT_SLOTS * 4)):
            address, walked = head & 0xFFFFFF, 0
            # The draw mode (E1) a DR_MODE packet sets ahead of the polygons
            # linked after it: an untextured polygon's only blend mode.
            mode = 0
            while address and address != 0xFFFFFF and walked < 4096:
                walked += 1
                base = 0x80000000 | address
                try:
                    tag = self.mem.read(base, 4)
                    length = tag >> 24
                    words = struct.unpack(f"<{length}I", self.mem.bytes(base + 4, length * 4))
                except EmuError:
                    break
                out.extend(line_primitives(words, points))
                run = bisect_right(first, address) - 1
                resolve = self._sprite_corner(points, anchors, starts[run][1] if run >= 0 else ())
                polys.extend(textured_primitives(words, points, resolve))
                polys.extend(untextured_primitives(words, points, resolve, mode))
                if dots:
                    polys.extend(tile_primitives(words, points, mode))
                for word in words:
                    if word >> 24 == 0xE1:
                        mode = word & 0x1FF
                address = tag & 0xFFFFFF
        return out, polys

    # --- reading back ---------------------------------------------------

    def models(self):
        """{model pointer: (file id, group)} for every loaded SMST."""
        out = {}
        read = self.mem.read
        for file_id, (address, size) in self.files.items():
            # The pointer table ends where the first group starts.
            first = read(address + 4, 4)
            if first < 8 or first & 3 or first > size:
                continue
            source = TRAIL_ID + self.trail_slots[file_id] if file_id in self.trail_slots else file_id
            count = first // 4 - 1
            for group in range(count):
                offset = read(address + 4 + group * 4, 4)
                if 0 < offset < size:
                    out.setdefault(address + offset, (source, group))
        return out

    def banks(self):
        """{address: file id} for the loaded sprite banks - +0x3C holds an
        ANMP on a character, so only a SPRT counts."""
        import zlib
        from formats.archive import format_detect

        out = {}
        for file_id, (address, size) in self.files.items():
            data = self.mem.bytes(address, size)
            key = (size, zlib.crc32(data))
            if key not in FILE_KINDS:
                found = format_detect.best(data)
                FILE_KINDS[key] = found.kind if found is not None else None
            if FILE_KINDS[key] == "SPRT":
                out[address] = file_id
        return out

    def _maps(self):
        if getattr(self, "_map_cache", None) is None:
            self._map_cache = (self.models(), self.banks())
        return self._map_cache

    def _place(self, actor):
        read = self.mem.read
        actor.position = self._position(actor.address)
        actor.turn = tuple(read(actor.address + TURN + 2 * n, 2) & 4095 for n in range(3))
        if actor.quad is not None and not actor.position.any():
            # Drawn only where its corners are.
            actor.position = np.mean(actor.quad, axis=0)
        actor.reward = read(actor.address + SLOT, 1)

    def _position(self, address):
        read = self.mem.read
        if read(address + CLASS, 1) == EFFECT_CLASS:
            # f_SpawnTransientEffect*: whole shorts at +0x2C/+0x2E/+0x30.
            return np.array([float(s16(read(address + POSITION + k * 2, 2))) for k in range(3)])
        callback = read(address + CALLBACK, 4)
        if (
            (self.area_number == 1 and callback == MINE_STEAM)
            or (self.area_number == 4 and callback == KUJARA_SNOW_FIREFLY)
            or (self.area_number == 6 and callback == DONGLIN_SNOW_FIREFLY)
        ):
            # Purified Mine's steam is attached to a model part. Its handler writes whole
            # coordinates into the low half of three four-byte slots (+2/+6/+10) and not a 16.16
            # actor position.
            return np.array([float(s16(read(address + POSITION + 2 + k * 4, 2))) for k in range(3)])
        return np.array([s32(read(address + POSITION + k * 4, 4)) / 65536.0 for k in range(3)])

    def render_blend(self, address):
        """What f_DrawActorModelByRenderMode does to an actor's semi-
        transparency, from its render mode (+0x0D & 0xB): mode 1 turns it off
        when +0x1B is 0 and on otherwise (the Evil Pig is authored additive and
        drawn solid, mode 1 with +0x1B 0); mode 3 is colour plus semi-
        transparency (its teleport fade). None: the model's own packets."""
        mode = self.mem.read(address + RENDER_MODE, 1) & RENDER_MODE_MASK
        if mode == 1:
            return bool(self.mem.read(address + SEMI_SWITCH, 1))
        if mode == 3:
            return True
        return None

    def _parts(self, actor, models):
        """Every part with a model. A part that was not posed by its code, because the actor stopped
        before its first update, is placed in its rest pose from its parent chain.
        """
        from game.simulation.actor_assembly import rot_xyz

        read, mem, a = self.mem.read, self.mem, actor.address
        count = read(a + PART_COUNT, 1)
        drawn = read(a + PART_FRAME, 1)
        # f_BuildActorModelPartPrimitives draws the first +0x08 of the +0x09
        # parts; a door that sets +0x08 to 0 draws nothing at all.
        actor.hidden = bool(count and not drawn)
        actor.waiting = actor.ran and read(a + LIFECYCLE, 1) == 0
        count = min(count, drawn)
        if read(a + CLASS, 1) == PRESENTATION_CLASS:
            count = max(0, count - STRIP_ENDS.get((self.area_number, read(a + RENDER_KIND, 1)), 0))
        blend = self.render_blend(a)
        fade = None
        if read(a + RENDER_MODE, 1) & RENDER_MODE_MASK == 3:
            fade = tuple(read(a + TINT + n, 1) / 0x80 for n in range(3))
        turn = struct.unpack("<3h", mem.bytes(a + TURN, 6))
        root_m = rot_xyz(turn)
        root_t = np.array([s32(read(a + POSITION + k * 4, 4)) / 65536.0 for k in range(3)])
        out, poses = [], []
        blank = 0
        for n in range(min(count, MAX_PARTS)):
            part = read(a + PARTS + n * 4, 4)
            if not part:
                poses.append((root_m, root_t))
                continue
            blank += not read(part + 0x40, 4)
            raw = struct.unpack("<9h", mem.bytes(part + 0x18, 18))
            if any(raw):
                matrix = np.array(raw, dtype=np.float64).reshape(3, 3) / 4096.0
                position = np.array(struct.unpack("<3i", mem.bytes(part + 0x2C, 12)), dtype=np.float64)
            else:
                parent = s16(read(part + 6, 2))
                pm, pt = poses[parent] if 0 <= parent < len(poses) else (root_m, root_t)
                offset = np.array(struct.unpack("<3h", mem.bytes(part, 6)), dtype=np.float64)
                matrix = pm @ rot_xyz(struct.unpack("<3h", mem.bytes(part + 8, 6)))
                position = pm @ offset + pt
            poses.append((matrix, position))
            source = models.get(read(part + 0x40, 4))
            if source is not None:
                out.append(
                    Part(
                        source,
                        matrix,
                        position,
                        read(part + 0x3E, 2),
                        posed=any(raw),
                        blend=blend,
                        address=part,
                        fade=fade,
                    )
                )
        actor.blank = max(actor.blank, blank)
        return out

    def _sprite(self, actor, banks):
        read = self.mem.read
        actor.sprite_semi = read(actor.address + RENDER_MODE, 1) in (1, 3)
        actor.sprite_clut = read(actor.address + SPRITE_CLUT, 2)
        bank = banks.get(read(actor.address + BANK, 4))
        step = read(actor.address + SEQUENCE, 4)
        if bank is not None:
            actor.sprite_bank = bank
        if bank is not None and step:
            actor.bank = bank
            actor.frames, actor.loops = self._sequence(step)
        if read(actor.address + RENDER_KIND, 1) == QUAD_KIND:
            shorts = struct.unpack("<12h", self.mem.bytes(actor.address + QUAD_CORNERS, 24))
            corners = tuple(np.array(shorts[k : k + 3], dtype=np.float64) for k in range(0, 12, 3))
            actor.quad = corners if any(c.any() for c in corners) else None

    def harvest(self):
        """One last reading, for actors that never ran a frame."""
        self._map_cache = None
        self._read()

    def _sequence(self, address):
        """((frame, ticks), ...) and whether it loops, stepped the way
        f_AdvanceActorTimedFrameSequence steps it: 0x0000 moves on to the
        next pair, 0x4000 and 0xC000 jump through the pointer after it,
        0x8000 holds - and so does a step of 0 ticks, which never counts
        down to its end."""
        read, frames, seen = self.mem.read, [], set()
        while len(frames) < MAX_STEPS and address:
            if address in seen:
                return tuple(frames), True
            seen.add(address)
            frame, control = read(address, 2), read(address + 2, 2)
            frames.append((frame, control & TICKS))
            opcode = control & OPCODE
            if opcode == HOLD or not control & TICKS:
                break
            if opcode in (JUMP, JUMP_LOOP):
                address = read(address + 4, 4)
            else:
                address += 4
        return tuple(frames), False


@dataclass
class Rider:
    """A sprite attached to an actor, as left by the simulation."""

    label: str
    reward: int
    position: np.ndarray
    art: object = None
    quad: tuple = None  # four corners, game axes, for a kind-0x14 quad


class Posed:
    """Polygons drawn by one actor and the children near it, as left by the simulation. They move
    and turn with the actor in the editor, around its position. `roll` is its record's second
    turn, or None; `turn` and `pivot` are the angles and position set by its code; `still` {part
    that does not turn with it: whether its position still moves around the actor} for Y and Z.
    """

    def __init__(
        self,
        name,
        note,
        pieces,
        riders,
        position,
        yaw,
        owners=None,
        roll=None,
        turn=None,
        pivot=None,
        still=({}, {}),
    ):
        from game.simulation.actor_assembly import rot_xyz, rot_y

        self._rot_y, self._rot_xyz, self.roll, self.turn = rot_y, rot_xyz, roll, turn
        self.name, self.note = name, note
        self.pieces = list(pieces)
        self.riders = list(riders)
        self.sources = tuple(p.source for p in self.pieces)
        # Per piece, its actor's render mode over the model's blending.
        self.blends = tuple(getattr(p, "blend", None) for p in self.pieces)
        self.origin = np.asarray(position, dtype=np.float64)
        self.pivot = self.origin if pivot is None else np.asarray(pivot, dtype=np.float64)
        self.still = still
        self.yaw = yaw
        # Per piece, who drew it: (actor number, handler name, position).
        self.owners = list(owners or ())

    def owner_position(self, state, number):
        """Where the actor that drew piece `number` stands, moved with the
        rest."""
        return self._placed(state, number, np.eye(3), self.owners[number][2])[1]

    def _placed(self, state, number, matrix, position):
        """(matrix, position) of piece `number`, one of `still`."""
        kept = carried = state
        for angle, still in zip(("yaw", "roll"), self.still):
            if number in still:
                kept = replace(kept, **{angle: getattr(self, angle)})
                if not still[number]:
                    carried = replace(carried, **{angle: getattr(self, angle)})
        turn, _base = self._move(kept)
        round_, base = self._move(carried)
        at = np.asarray(self.owners[number][2] if self.owners else self.pivot, dtype=np.float64)
        return turn @ matrix, turn @ (position - at) + round_ @ (at - self.pivot) + base

    def _move(self, state):
        if self.roll is not None and state.roll != self.roll:
            x, y, z = self.turn or (0, self.yaw, self.roll)
            turn = (
                self._rot_xyz((x, y + state.yaw - self.yaw, z + state.roll - self.roll))
                @ self._rot_xyz((x, y, z)).T
            )
        else:
            turn = self._rot_y(state.yaw - self.yaw)
        base = np.asarray(state.position, dtype=np.float64) - self.origin + self.pivot
        return turn, base

    def pose(self, state):
        turn, base = self._move(state)
        out = [(turn @ p.matrix, turn @ (p.position - self.pivot) + base) for p in self.pieces]
        for n in {*self.still[0], *self.still[1]}:
            if n < len(out):
                out[n] = self._placed(state, n, self.pieces[n].matrix, self.pieces[n].position)
        return out

    def sprites(self, state):
        turn, base = self._move(state)
        return [
            Rider(
                r.label,
                r.reward,
                turn @ (r.position - self.pivot) + base,
                r.art,
                tuple(turn @ (c - self.pivot) + base for c in r.quad) if r.quad is not None else None,
            )
            for r in self.riders
        ]

    def props(self):
        return []


def subtree(world, actor, actors=None):
    """The actor and everything it spawned, and they spawned."""
    children = {}
    for other in (world.actors if actors is None else actors):
        if other.spawner is not None:
            children.setdefault(other.spawner, []).append(other)
    out, queue = [], [actor]
    while queue:
        current = queue.pop(0)
        out.append(current)
        queue.extend(children.get(current.address, ()))
    return out


def simulate(
    exe_path,
    overlay_path,
    dat_path,
    idx_path,
    chunk,
    area_number,
    records,
    units,
    frames=FRAMES,
    spawner=None,
    purified=False,
    chests=(),
    finished=(),
    log=None,
    publish=None,
    ground_fireflies=(),
    fast=False,
    time_stopped=False,
    save=None,
):
    """The area at the start, with its placed actors, chests and their spawned actors, and, if the
    area's scene spawner is given, every room. An area with no placement records is its spawner's
    scene 0.

    `log(message, actors)` is called for each stage with its new actors.
    """
    say = log or (lambda _message, _actors=None: None)
    world = World(
        exe_path,
        overlay_path,
        dat_path,
        idx_path,
        chunk,
        area_number,
        purified=purified,
        finished=finished,
        time_stopped=time_stopped,
        save=save,
    )
    if fast:
        # Initialise native actors and every room without playing or recording
        # cutscenes, skeletal loops, particles, lines or events placed by guess.
        frames = max(frames, 16)
        world.static_edit = True
        world.start_workers()
        for record in records:
            if world.spawns(record):
                world.place(record, units)
        # Only Tomba's own code stands such an area up: the trolley and its seeds.
        ridden = False
        if spawner:
            world.enter_scene(spawner, area_number, 0)
        elif not records:
            with open(overlay_path, "rb") as f:
                ridden = find_scene_controller(f.read()) is None
            if ridden:
                world.add_player()
        world.spawn_area_effects()
        world.run(frames, workers=False)
        for pickup in world.tag_chests(chests):
            world.place_chest(pickup)
        world.run(2, workers=False)
        if records and spawner:
            world.spawn_area_gated(spawner, frames)
        world.harvest()
        if spawner:
            if publish:
                publish(world, _tr('Static actors ready; loading interiors'))
            world.run_rooms(spawner, area_number, frames, record=False)
            with open(overlay_path, "rb") as f:
                world.spawn_events(installed_handlers(f.read()), frames, placed=True)
        if ridden:
            world.static_edit = False
            world.record_clips()
            world.static_edit = True
        say(_tr('Static NPCs and interiors ready; no animation recording'), world.actors)
        return world
    world.start_workers()
    say(f"placing {len(records)} record(s)")
    for record in records:
        if world.spawns(record):
            world.place(record, units)
    if not records and spawner:
        say(_tr("no records: entering scene 0"))
        world.enter_scene(spawner, area_number, 0)
    elif not records:
        with open(overlay_path, "rb") as f:
            controller = find_scene_controller(f.read())
        if controller is not None:
            say(
                _tr(
                    'no records: running scene controller 0x{0:08X}, its cutscene played for {1} frame(s)'
                ).format(controller, CUTSCENE_FRAMES)
            )
            world.run_controller(controller)
            world.skip_messages = True
            world.probe_transient_clips()
            frames = max(frames, CUTSCENE_FRAMES)
        else:
            say(_tr("no records: running only Tomba"))
            world.add_player()
    world.spawn_area_effects()
    say(_tr('running the area, {0} frame(s)').format(frames))
    world.run(frames)
    world.add_firefly_previews()
    if ground_fireflies:
        say(_tr("recording a ground firefly's flight"))
        world.record_firefly_flight(ground_fireflies[0])
    say(_tr("the area stood up"), world.actors)
    # An area's controller creates some of the chests itself. The others are created here in the
    # same way as in f_SpawnPersistentPickupPlacementTable.
    missing = world.tag_chests(chests)
    placed = {a.address for a in (world.place_chest(p) for p in missing) if a is not None}
    if placed:
        say(_tr("running {0} chest(s) the area didn't place").format(len(placed)))
        world.run(frames, only=lambda a: a.address in placed, workers=False)
    if records and spawner:
        say(_tr("running scene 0's gated actors"))
        gated = world.spawn_area_gated(spawner, frames)
        say("gated", gated)
    world.harvest()
    if spawner:
        # Before the outdoor clips, which take most of the loading time. The rooms run from their
        # own snapshot, so the order does not affect the result.
        if publish:
            publish(world, _tr("Actors placed; loading interiors"))
        say(_tr("running every room"))
        # The firefly preview's cleared cutscene byte is not the rooms'.
        previewing = world._firefly_progress
        if previewing is not None:
            world.mem.write(DONGLIN_LIGHT_CUTSCENE, 1, previewing)
        world.run_rooms(spawner, area_number, frames)
        if previewing is not None:
            world.mem.write(DONGLIN_LIGHT_CUTSCENE, 1, 0)
        for scene, actors in sorted(world.rooms.items()):
            say(f"room {scene}", actors)
    # Event actors - Donglin's petrified Baron - before the animations too:
    # they run from a snapshot of their own, and the clips are the slow part.
    if publish:
        publish(
            world,
            (
                _tr("Interiors ready; loading event actors")
                if spawner
                else _tr("Actors placed; loading event actors")
            ),
        )
    say(_tr("looking for event actors"))
    previewing = world._firefly_progress
    if previewing is not None:
        world.mem.write(DONGLIN_LIGHT_CUTSCENE, 1, previewing)
    # An area with no table (the intro) is built round the origin by code.
    with open(overlay_path, "rb") as f:
        world.spawn_events(installed_handlers(f.read()), frames, reach=UNPLACED if records or spawner else 1)
    if previewing is not None:
        world.mem.write(DONGLIN_LIGHT_CUTSCENE, 1, 0)
    say(f"{len(world.events)} event actor(s)", [a for _h, tree in world.events for a in tree])
    if publish:
        publish(world, _tr("Event actors ready; recording animations"))
    say(_tr("recording animations"))
    world.record_pose_clips()
    if world.incomplete_pose_loops:
        say(
            _tr('{0} moving pose actor(s) did not repeat within {1} frame(s)').format(
                len(world.incomplete_pose_loops), POSE_LOOP_MAX_FRAMES
            )
        )
    staged = None
    if publish:

        def staged(done):
            say(_tr('moving effects: {0} frame(s) recorded').format(done))
            publish(world, _tr('Effects: first {0} frames; recording longer').format(done))

    world.record_clips(frames=CLIP_FULL_FRAMES, stages=CLIP_STAGES, staged=staged)
    world.record_line_clips()
    world.restore_firefly_progress()
    world.restore_archived_effects()
    if world.clips:
        say(
            _tr('{0} moving effect(s) recorded, up to {1} frame(s) each').format(
                len(world.clips), CLIP_FULL_FRAMES
            )
        )
    return world


class _AnyPose:
    """read_clip checks poses against a file's; RAM holds whichever."""

    def __contains__(self, _pose):
        return True


_ANY_POSE = _AnyPose()


def _in_ram(address):
    return RAM_BASE <= address < RAM_BASE + 0x200000 and not address & 3


def _kseg0(address):
    """A RAM pointer in the 0x80000000 segment, from any of its mirrors."""
    if (address & 0x1FFFFFFF) < 0x200000:
        return RAM_BASE | (address & 0x1FFFFF)
    return address


def _nearest_return(frames):
    """The frame, at least NEAREST_MIN later, with the pose most similar to the first one. None if
    there are too few frames or no movement.
    """
    if len(frames) <= NEAREST_MIN:
        return None

    def vector(pieces):
        return np.concatenate([np.concatenate((p.matrix.reshape(-1) * 256, p.position)) for p in pieces])

    first = vector(frames[0])
    best = None
    for k in range(NEAREST_MIN, len(frames)):
        v = vector(frames[k])
        if v.shape != first.shape:
            continue
        gap = float(np.abs(v - first).max())
        if best is None or gap < best[0]:
            best = (gap, k)
    return None if best is None else best[1]


def _in_place(frames, places):
    """Recorded poses with the actor's own movement removed: each frame's parts are turned and moved
    back to the starting position and angle.
    """
    from dataclasses import replace
    from game.simulation.actor_assembly import rot_y

    if not frames:
        return []
    start, yaw0 = places[0]
    out = []
    for pieces, (at, yaw) in zip(frames, places):
        turn = rot_y(yaw0 - yaw)
        out.append(
            [replace(p, matrix=turn @ p.matrix, position=turn @ (p.position - at) + start) for p in pieces]
        )
    return out


def _uncued(overlay, area, stopped, image):
    """The overlay with its native distance cueing off, so captured colours
    are the uncued ones; the viewer cues them from its own eye
    (game/visuals/depth_cue.py). A0K's berries were baked black far from Tomba."""
    build = game_build.current()
    out = bytearray(overlay)
    for address, original in depth_cue.sites(area, stopped):
        here = build.overlay(image, address)
        at = None if here is None else here - build.overlay_base
        if at is not None and 0 <= at <= len(out) - 4 and struct.unpack_from("<I", out, at)[0] == original:
            struct.pack_into("<I", out, at, depth_cue.DISABLED)
    return bytes(out)


def _looped(clip):
    """One period of a recorded clip, so that it loops without a seam. None if every frame is the
    same.
    """
    names = [repr(f) for f in clip]
    if len(set(names)) < 2:
        return None
    period = next(
        (
            p
            for p in range(2, len(names) // 2 + 1)
            if all(names[k] == names[k % p] for k in range(len(names)))
        ),
        None,
    )
    if period is not None:
        return list(clip[:period])
    # A start-up, then a cycle: A01's steam vents grow for a few frames and
    # then hold (FUN_A01__80132fd0 phase 2). Loop the cycle only, once it has
    # repeated three times - the start-up never plays again in the game.
    for start in range(1, len(names) // 2):
        tail = names[start:]
        for p in range(2, len(tail) // 3 + 1):
            if len(set(tail[:p])) > 1 and all(tail[k] == tail[k % p] for k in range(len(tail))):
                return list(clip[start : start + p])
    return list(clip)


def installed_handlers(overlay):
    """{routine: its spawners} for every routine of `overlay` its own code
    writes into an actor's callback (+0x1C): a lui/addiu or lui/ori constant,
    stored there. A spawner is a short routine that allocates the actor,
    installs the callback and stores a whole position."""
    count = len(overlay) // 4
    words = struct.unpack(f"<{count}I", overlay[: count * 4])
    end = OVERLAY_BASE + count * 4
    consts, found = {}, {}
    start, stores, allocates, installs = None, set(), False, set()
    allocate = 0x0C000000 | (ALLOCATE_ACTOR >> 2 & 0x03FFFFFF)
    for n, w in enumerate(words):
        if w >> 16 == PROLOGUE and w & 0x8000:
            start, stores, allocates, installs = n, set(), False, set()
        allocates |= w == allocate
        if w >> 26 == 0x29:
            stores.add(w & 0xFFFF)
        if w >> 16 == PROLOGUE and not w & 0x8000 and start is not None:
            if (
                allocates
                and len(installs) == 1
                and n - start <= SPAWNER_WORDS
                and {POSITION + 2, POSITION + 6, POSITION + 10} <= stores
            ):
                for value in installs:
                    found[value].append(OVERLAY_BASE + start * 4)
            start = None
        op, rs, rt, imm = w >> 26, (w >> 21) & 31, (w >> 16) & 31, w & 0xFFFF
        if w == JR_RA:
            consts = {}
        elif op == LUI:
            consts[rt] = imm << 16
        elif op in (ADDIU, ORI) and rs in consts:
            consts[rt] = (
                (consts[rs] | imm)
                if op == ORI
                else (consts[rs] + (imm - 0x10000 if imm & 0x8000 else imm)) & 0xFFFFFFFF
            )
        elif op == SW:
            value = consts.get(rt)
            at = (value - OVERLAY_BASE) // 4 if value is not None else -1
            if (
                imm == CALLBACK
                and OVERLAY_BASE <= (value or 0) < end
                and not value & 3
                and any(w2 >> 16 == PROLOGUE for w2 in words[at : at + PROLOGUE_REACH])
            ):
                found.setdefault(value, [])
                installs.add(value)
        elif op == 0:
            consts.pop((w >> 11) & 31, None)
        elif 0x08 <= op <= 0x0E or 0x20 <= op <= 0x26:
            consts.pop(rt, None)
    return found


def _tested(words, n, register):
    """Whether the value loaded at `n` into `register` is next compared, masked or thresholded, and
    not used as an index or added. For a tested value 0xFF means a finished event; as an index it
    would be outside its table.
    """
    for w in words[n + 1 : n + 1 + TEST_LOOKAHEAD]:
        op, rs, rt, funct = w >> 26, (w >> 21) & 31, (w >> 16) & 31, w & 0x3F
        if op in TESTS and (rs == register or (op in (0x04, 0x05) and rt == register)):
            return True
        if op == 0x01 and rs == register:  # bltz / bgez
            return True
        if op == 0 and register in (rs, rt):
            if funct in (0x2A, 0x2B):  # slt / sltu
                return True
            if funct in (0x21, 0x25) and 0 in (rs, rt):  # a move
                register = (w >> 11) & 31
                continue
            return False
        if op == 0 and (w >> 11) & 31 == register:
            return False
        if (op in LOAD_SIZES or 0x08 <= op <= 0x0F) and rt == register:
            return False
        if rs == register:
            return False
    return False


def progress_bytes(overlay):
    """The New Game block bytes an overlay's code loads (lui-based lb/lh/lw
    and unsigned twins) and then tests, less WORLD_BYTES: what `finished`
    sets to DONE."""
    words = struct.unpack_from(f"<{len(overlay) // 4}I", overlay)
    high, found = {}, set()
    for n, w in enumerate(words):
        op, rs, rt, imm = w >> 26, (w >> 21) & 31, (w >> 16) & 31, w & 0xFFFF
        if op == 0x0F:
            high[rt] = imm << 16
            continue
        if op in LOAD_SIZES and rs in high:
            address = (high[rs] + s16(imm)) & 0xFFFFFFFF
            if SAVE_BLOCK <= address < SAVE_BLOCK + SAVE_BLOCK_SIZE and _tested(words, n, rt):
                found.update(range(address, address + LOAD_SIZES[op]))
        # Whatever else writes a register loses its high half.
        if op in LOAD_SIZES or 0x08 <= op <= 0x0E:
            high.pop(rt, None)
        elif op == 0 and 0x20 <= (w & 0x3F) <= 0x2B:
            high.pop((w >> 11) & 31, None)
    return sorted(found - WORLD_BYTES)


def line_primitives(words, points):
    """[(a, b, colour a, colour b, blended)] for the line primitives in one
    packet's words, joining the vertices `points` names."""
    out, k = [], 0
    while k < len(words):
        code = words[k] >> 24
        if code == 0 or 0xE1 <= code <= 0xE6:
            k += 1
            continue
        if not 0x40 <= code <= 0x5F:
            break
        gouraud, poly, blended = code & 0x10, code & 0x08, bool(code & 0x02)
        colour, k, vertices = words[k] & 0xFFFFFF, k + 1, []
        while k < len(words):
            if poly and (words[k] & TERMINATOR_MASK) == TERMINATOR:
                k += 1
                break
            if gouraud and vertices:
                colour, k = words[k] & 0xFFFFFF, k + 1
                if k >= len(words):
                    break
            vertices.append((words[k], colour))
            k += 1
            if not poly and len(vertices) == 2:
                break
        known = [(points[_xy(w)], c) for w, c in vertices if _xy(w) in points]
        for (a, ca), (b, cb) in zip(known, known[1:]):
            if max(abs(p - q) for p, q in zip(a, b)) <= LINE_REACH:
                out.append((a, b, _rgb(ca), _rgb(cb), blended))
    return out


def _draw_nothing(cpu):
    return 0


def textured_primitives(words, points, resolve=None):
    """[(corners, uvs, colours, CLUT word, blended, page word)] for the
    textured polygons (FT3/FT4/GT3/GT4) in one packet's words, the corners
    the points `points` names. The page word is the second UV's pad: the
    game writes the texture page attribute there (A01's chains +0x60, A0E's
    waterfall 0x2D)."""
    out, k = [], 0
    while k < len(words):
        code = words[k] >> 24
        if code == 0 or 0xE1 <= code <= 0xE6:
            k += 1
            continue
        if not (0x20 <= code <= 0x3F and code & 0x04):
            break
        gouraud, corners_wanted = code & 0x10, 4 if code & 0x08 else 3
        colour, k = words[k] & 0xFFFFFF, k + 1
        corners, uvs, colours, clut, page = [], [], [], 0, 0
        for corner in range(corners_wanted):
            if gouraud and corner:
                if k >= len(words):
                    return out
                colour, k = words[k] & 0xFFFFFF, k + 1
            if k + 1 >= len(words):
                return out
            xy, uv = words[k], words[k + 1]
            k += 2
            if not corner:
                clut = uv >> 16
            elif corner == 1:
                page = uv >> 16
            corners.append(_xy(xy))
            uvs.append((uv & 0xFF, (uv >> 8) & 0xFF))
            colours.append(
                (1.0, 1.0, 1.0)
                if code & 0x01
                else tuple(((colour >> shift) & 0xFF) / NEUTRAL for shift in (0, 8, 16))
            )
        corners = _placed(corners, points, resolve)
        # CLUT 0 is the top left of VRAM, which is the display and not a palette. A polygon reduced
        # to a line or a point covers no pixels.
        if (clut and all(c is not None for c in corners) and len(set(corners)) >= 3) and all(
            max(abs(p - q) for p, q in zip(a, b)) <= LINE_REACH for a in corners for b in corners
        ):
            out.append((tuple(corners), tuple(uvs), tuple(colours), clut, bool(code & 0x02), page))
    return out


def tile_primitives(words, points, mode=0):
    """Tile packets as squares at the point their corner was projected from."""
    out, k = [], 0
    while k + 1 < len(words):
        code = words[k] >> 24
        if code == 0 or 0xE1 <= code <= 0xE6:
            mode = words[k] & 0x1FF if code == 0xE1 else mode
            k += 1
            continue
        if not 0x60 <= code <= 0x7F or code & 0x04:
            break
        width = height = {1: 1, 2: 8, 3: 16}.get(code >> 3 & 3, 0)
        at, colour = points.get(_xy(words[k + 1])), _rgb(words[k] & 0xFFFFFF)
        k += 2
        if not width:
            if k >= len(words):
                break
            width, height, k = words[k] & 0x3FF, words[k] >> 16 & 0x1FF, k + 1
        if at is not None:
            x, y, z = at
            corners = tuple((x + a * width * DOT, y + b * height * DOT, z) for a, b in ((0, 0), (1, 0), (0, 1), (1, 1)))
            out.append((corners, ((0, 0),) * 4, (colour,) * 4, SOLID_CLUT, bool(code & 0x02), mode))
    return out


def untextured_primitives(words, points, resolve=None, mode=0):
    """Captured PSX F3/F4/G3/G4 packets, in the same shape as textured polygons, so both are drawn
    the same way. Mine steam vents use them. ``SOLID_CLUT`` tells the renderer to multiply by
    white instead of reading a palette.

    Their page word is the draw mode (E1) in force: `mode` from an earlier packet, or an E1 in this
    one. Its bits 5-6 set the blend mode of semi-transparent ones.
    """
    out, k = [], 0
    while k < len(words):
        code = words[k] >> 24
        if code == 0xE1:
            mode = words[k] & 0x1FF
        if code == 0 or 0xE1 <= code <= 0xE6:
            k += 1
            continue
        if not (0x20 <= code <= 0x3F) or code & 0x04:
            break
        gouraud = bool(code & 0x10)
        corners_wanted = 4 if code & 0x08 else 3
        colour, k = words[k] & 0xFFFFFF, k + 1
        corners, colours = [], []
        for corner_number in range(corners_wanted):
            if gouraud and corner_number:
                if k >= len(words):
                    return out
                colour, k = words[k] & 0xFFFFFF, k + 1
            if k >= len(words):
                return out
            xy, k = words[k], k + 1
            corners.append(_xy(xy))
            colours.append(_rgb(colour))
        corners = _placed(corners, points, resolve)
        if (
            all(c is not None for c in corners)
            and len(set(corners)) >= 3
            and all(max(abs(p - q) for p, q in zip(a, b)) <= LINE_REACH for a in corners for b in corners)
        ):
            out.append(
                (
                    tuple(corners),
                    ((0, 0),) * corners_wanted,
                    tuple(colours),
                    SOLID_CLUT,
                    bool(code & 0x02),
                    mode,
                )
            )
    return out


def _placed(xys, points, resolve):
    """A polygon's screen positions as the points they name - those that
    name none placed together, round one point (see _sprite_corner)."""
    corners = [points.get(xy) for xy in xys]
    # A corner with an offset in screen space from one of its own polygon's known corners is
    # attached to that corner. A07's rope has two projected corners and two moved by its width.
    # Using the nearest known corner of all polygons would attach it to a different part of the
    # rope.
    own = [(xy, c) for xy, c in zip(xys, corners) if c is not None]
    ribbon = _ribbon(xys, corners)
    if ribbon is not None:
        return ribbon
    if own and len(own) < len(xys):
        for n, (xy, c) in enumerate(zip(xys, corners)):
            if c is not None:
                continue
            (nx, ny), point = min(own, key=lambda o: abs(o[0][0] - xy[0]) + abs(o[0][1] - xy[1]))
            if max(abs(xy[0] - nx), abs(xy[1] - ny)) <= SPRITE_REACH:
                corners[n] = (point[0] + xy[0] - nx, point[1] + xy[1] - ny, point[2])
    missing = [xy for xy, c in zip(xys, corners) if c is None]
    if missing and resolve is not None:
        middle = (sum(x for x, _y in missing) / len(missing), sum(y for _x, y in missing) / len(missing))
        corners = [c if c is not None else resolve(xy, middle) for xy, c in zip(xys, corners)]
    return corners


def _ribbon(xys, corners):
    """A screen-space ribbon quad's corners in the world, or None.

    FUN_80029664 draws a line as quads [a-o, b-o, a, b] and [a, b, a+o, b+o], where o is its width,
    square to the line on screen. Captured points have no real screen position, so the width is kept
    and its direction is made again: square to the line in the world, towards the game's up.
    """
    if len(xys) != 4:
        return None
    named = [c is not None for c in corners]
    if named == [True, True, False, False]:
        pairs, side = ((0, 2), (1, 3)), 1.0
    elif named == [False, False, True, True]:
        pairs, side = ((2, 0), (3, 1)), -1.0
    else:
        return None
    a, b = (np.asarray(corners[n], dtype=np.float64) for n, _m in pairs)
    along = b - a
    length = np.linalg.norm(along)
    if length < 1e-6:
        return None
    along /= length
    down = np.array((0.0, 1.0, 0.0))  # the game's y grows downwards
    square = down - along * float(np.dot(down, along))
    if np.linalg.norm(square) < 0.1:  # a vertical line: out sideways
        square = np.array((1.0, 0.0, 0.0)) - along * along[0]
    square /= np.linalg.norm(square)
    out = list(corners)
    for n, m in pairs:
        width = math.hypot(xys[m][0] - xys[n][0], xys[m][1] - xys[n][1])
        out[m] = tuple(np.asarray(corners[n], dtype=np.float64) + side * width * square)
    return out


def _xy(word):
    return s16(word), s16(word >> 16)


def _rgb(colour):
    return tuple(((colour >> shift) & 0xFF) / 255.0 for shift in (0, 8, 16))


def find_scene_controller(overlay):
    """A table-less overlay's scene controller - SOP.BIN's intro,
    0x80109458: a per-frame state machine that starts a cooperative worker
    and stands the scene's actors up itself with f_AllocateActorRecordByType.
    The first routine calling both, or None."""
    count = len(overlay) // 4
    words = struct.unpack_from(f"<{count}I", overlay)
    starts = [n for n, w in enumerate(words) if w >> 16 == PROLOGUE and w & 0x8000]
    for s, e in zip(starts, starts[1:] + [count]):
        called = {(w & 0x3FFFFFF) << 2 | 0x80000000 for w in words[s:e] if w >> 26 == 3}
        if START_WORKER in called and ALLOCATE_RECORD in called:
            return OVERLAY_BASE + s * 4
    return None


def find_scene_spawner(overlay):
    """An overlay's scene spawner, found by the actions of its controller - see RETIRE_SCENE - or
    None.
    """
    count = len(overlay) // 4
    words = struct.unpack_from(f"<{count}I", overlay)
    starts = [n for n, w in enumerate(words) if w >> 16 == PROLOGUE and w & 0x8000]
    bodies = {OVERLAY_BASE + s * 4: words[s:e] for s, e in zip(starts, starts[1:] + [count])}

    def calls(body):
        return [(w & 0x3FFFFFF) << 2 | 0x80000000 for w in body if w >> 26 == 3]

    for body in bodies.values():
        called = calls(body)
        if RETIRE_SCENE not in called:
            continue
        for target in sorted(set(called)):
            if called.count(target) >= 2 and target in bodies and ALLOCATE_ACTOR in calls(bodies[target]):
                return target
    return None
