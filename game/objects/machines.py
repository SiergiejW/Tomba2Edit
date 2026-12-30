"""Swings, barrels, chains, water plants, blocks: things Tomba grabs, rides or breaks.

They use the code of the level they come from. The game's own ones depend on their place: some only
wake up in one part of the level, others read their height or path from a list. A new one has a row
in the area's NPC region, with code that calls the original routine with the correct values. New
water plants are not counted by the event about them, and the item in a new block is set in its row.
"""

from collections import namedtuple
import functools
import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import doors, guest_look, guests, object_copy, placement, transplant
from gui.i18n import N_, tr as _tr

PLACE = 0x800E7EAA  # which part of the level Tomba is in
RESOLVE, POSE = 0x8004766C, 0x800517F8
BARRELS, SWING, PLATFORM, ROPE, BOARD = 0x8012EB54, 0x80133C14, 0x80136158, 0x80131D08, 0x80133D6C
BARREL_KINDS, SWING_HEIGHTS = 0x8014A334, 0x8014A6E4
BARRELS_TURNED = 0x800BF9D2  # a bit per barrel of the town
SEESAW_PLANT, ITS_PLANT = (
    0x8014A34C,
    0x282,
)  # the word that gives a seesaw its water plant, at that plant's own place
CHAIN, CHAIN_DRAWN, LIFT = 0x8012A454, 0x80129114, 0x8011D520
PLANT, PLANT_SPOTS, SURFACE = 0x8013259C, 0x8014A6B4, 0x80048750
PLANT_RANCH, PLANT_SUMMIT, PLANT_FOREST, PLANT_TEMPLE = 0x8011CF80, 0x80127340, 0x8011DF04, 0x8011C754
STONE, ICE, HELD, BUNDLE = 0x8012B824, 0x8012ABFC, 0x8013466C, 0x8012D67C
GIVES = 0x8013C528  # what a broken stone block gives: the seventh of the area's hidden things
POP = 0x801132F0  # what a pickup does that came out of one
ITEM, SPAWN_ITEM, ITEM_TABLES = 0x8004C238, 0x8004C0E4, 0x800A3EDC
LOOK = 0x8004A828  # dresses an actor as the pickup its slot names
SWUNG_TOWN, SWUNG_FOREST, SWAYED_TOWN = 0x8010AD68, 0x80113ACC, 0x8010B600
CLUNG_TOWN, CLUNG_MINE, CLUNG_SUMMIT = 0x8010C290, 0x8010ACB8, 0x80110F78
CLIMBED_SUMMIT = 0x80110CB8
FRUIT, SPIKE = doors.HANDLER, 0x80124198
SNOWBALL, SNOWBALL_GIVES, EGG, EGG_GIVES, PLANK, ICICLE = (
    0x8011FD54,
    0x8011F700,
    0x80135698,
    0x8013AA98,
    0x8011D5BC,
    0x8011C784,
)
FLOWER_TOWN, FLOWER_MINE, FLOWER_SUMMIT, FLOWER_CIRCUS, FLOWER_TEMPLE = (
    0x8013B2E4,
    0x8012C8C0,
    0x8012BFA8,
    0x8011C02C,
    0x801205F8,
)
ANEMONE, ANEMONE_GIVES, ANEMONE_SEEN, WIND, WIND_DRAWN, WIND_SHAPE = (
    0x801280AC,
    0x80119004,
    0x80116B48,
    0x8013BB98,
    0x8013CB08,
    0x801433FC,
)
CAPTIVE, CAPTIVE_SNOW = 0x801139F4, 0x8011B4F0  # what Tomba does while an anemone has him
SHARDS, HELD_IN, HELD_MADE, HELD_OTHER = (
    0x80132418,
    0x80133E8C,
    0x80134000,
    (0x801128F0,),
)  # what flies off a block; what is frozen in one
FIRE_ANEMONE, FIRE_ANEMONE_GIVES, FLAME_DRAWN, FLAMES = 0x8011C4D0, 0x80112DD8, 0x8012E974, 0x80137BEC
ICE_PIG, ICE_PIG_BEGINS, ICE_PIG_PLACES, ICE_PIG_LEAVES, TIMES_HIT = (
    0x801337DC,
    0x801324B0,
    0x80141DE0,
    0x80124394,
    0x800BFA0A,
)
ALLOCATE = 0x80072DDC
SNOWY_BAR, ROPE_PULLED, SNOW_FALLS = 0x8011E764, 0x801214B4, 0x8013C968
ANTLER, PEG, VINE, MUSHROOM, MUSHROOM_GIVES = 0x80120954, 0x801223DC, 0x8011E4B0, 0x801229A0, 0x80141198
VINE_CLIMBED, HELD_ON, DANGLES = (
    0x80113E3C,
    0x800588BC,
    0x800531DC,
)  # what the game does each frame he is on it
CLIMBS_IT, VINE_REACHED = (
    0x8006271C,
    0x80110E60,
)  # a resident routine that checks the area, and the result for this one
HIVE, HIVE_SPOTS, HIVE_GONE, SCALES, SCALES_HANG, SCALES_MOVED = (
    0x801251E8,
    0x80145340,
    0x800BFAB5,
    0x8011CD34,
    0x8011B958,
    0x800BF9CE,
)
ARMADILLO, ARMADILLO_PATHS = 0x80133A88, 0x80141E1C
SPIKER, SPIKER_PATHS, BANSHEE, TORADAKO = 0x801383F0, 0x80146EA0, 0x80134564, 0x8011A95C
TORADAKO_SEEN, TORADAKO_SEES = 0x8012B118, 0x8011BCB0
OIL_DRAWN, OIL = 0x8013788C, 0x8013F60C  # what it spits
RED_BIRD, BLUE_BIRD, BIRD_STANDS, BIRD_SPOTS, BLUE_BIRD_SEEN, BIRDS_FREED = (
    0x80131F6C,
    0x8012CBD4,
    0x8012CF08,
    0x80141ACC,
    0x80121C70,
    0x800BF9C8,
)
RANCH_SEEN = 0x80116B48
LAVA_BLOB, BLOB_PATHS, BLOB_SLEEPS, BLOB_KEPT, KOMA_PIG, ON_GROUND = (
    0x801222FC,
    0x80137214,
    0x80113CB4,
    0x80120804,
    0x80130F1C,
    0x80041AC0,
)
CRAB, CRAB_PATHS, CRAB_SEEN = 0x801356F8, 0x80146E9C, 0x80137920
SEA_PIG, SEA_PIG_PATHS, SEA_PIG_SEEN, SEA_LEVEL, WATER = (
    0x801327A8,
    0x80146DDC,
    0x80135354,
    0x8012DE84,
    0x1F8001A4,
)
KOMA_TOWN, KOMA_TOWN_SEEN, KOMA_MINE, KOMA_RANCH, KOMA_RANCH_LEAVES, KOMA_RANCH_STOPS = (
    0x80145230,
    0x8014047C,
    0x80119778,
    0x80124394,
    0x80127E14,
    0x8012807C,
)
RCOS = 0x80083F50
GEYSER, GEYSER_PATHS, GEYSER_SEEN, GEYSER_WATER, GEYSER_SHAPE = (
    0x8012EA68,
    0x80146208,
    0x8012E168,
    0x8011731C,
    0x80145000,
)
GEYSER_FOAM, GEYSER_SPRAY = 0x801098D8, 0x801098F0  # six and nine pictures of its foot and of its top
FLAME, FLAME_PATHS, FLAME_SPOTS = 0x8013529C, 0x80148E70, 0x80148C80
HAMMER, HAMMER_STATE, HAMMER_SHOWN, FREEZE = 0x80124210, 0x800BFA42, 0x800BF841, 0x80042354
CAMERA_KEPT, CAMERA_LOOKS, CAMERA_MOVES, CAMERA_THERE = 0x8006E1C0, 0x8006CBA8, 0x8006CC1C, 0x8006CDCC
BALL = 0x8012BC40
START_EVENT, UPDATE_EVENT, SPAWN_MOVING, SEEN = 0x80040B48, 0x80040C00, 0x800310F4, 0x8007778C
CHEST, GIVEN = 0x800741DC, 0x8004C930  # a chest AP opens; what flies out of it, and of a flower, to Tomba
# What a guest leaves at home: the fish, chicks and quests its routine looks after there.
NO_BARREL = (0x80125F50, 0x801312CC, 0x80133444, 0x8013892C, 0x80127384, 0x80146348)
NO_PLANT, NO_CHAIN, NO_BLOCK = (
    (0x801252C0,),
    (0x80127E94,),
    (
        0x8011C988,
        0x80114874,
        0x8011E870,
        0x8010E5C4,
        # what else the actor of their splinters can be: the letters and switches of the washing shed
        0x8013115C,
        0x80131274,
        0x801313B4,
        0x80131824,
        0x80131B18,
        0x80131F80,
        0x80132154,
        0x801322E0,
    ),
)
BRIDGE, BRIDGE_MET = (
    0x801149F0,
    0x80109C54,
)  # the Earth Pig's; the level has no routine for what Tomba meets alone
DRUM, DRUM_MET = 0x8011529C, 0x80109870
NO_CRAB, NO_GEYSER, NO_BALL = (0x8011629C,), (0x8011370C,), (0x80124394,)
PURIFIED, TIME, PLANTS, PLANTS_BROKEN, OTHER_BITS = 0x800BFE56, 0x800BF873, 0x800BF9CC, 0x800BFA31, 0x800BFD34
FLOWERS, CHESTS = 0x800BFA13, 0x800BFA23  # a bit each of the game's own flowers and AP chests
_BUILD = game_build.Addresses(
    globals(),
    main=(
        "PLACE",
        "RESOLVE",
        "POSE",
        "SURFACE",
        "LOOK",
        "ITEM",
        "SPAWN_ITEM",
        "ITEM_TABLES",
        "PURIFIED",
        "BARRELS_TURNED",
        "TIME",
        "PLANTS",
        "PLANTS_BROKEN",
        "OTHER_BITS",
        "FLOWERS",
        "CHESTS",
        "CHEST",
        "GIVEN",
        "START_EVENT",
        "SPAWN_MOVING",
        "SEEN",
        "UPDATE_EVENT",
        "ALLOCATE",
        "TIMES_HIT",
        "HELD_ON",
        "DANGLES",
        "CLIMBS_IT",
        "ON_GROUND",
        "HIVE_GONE",
        "SCALES_MOVED",
        "BIRDS_FREED",
        "HAMMER_STATE",
        "HAMMER_SHOWN",
        "FREEZE",
        "CAMERA_KEPT",
        "CAMERA_LOOKS",
        "CAMERA_MOVES",
        "CAMERA_THERE",
        "RCOS",
    ),
    overlay={
        "KOMA_TOWN": "A00",
        "KOMA_TOWN_SEEN": "A00",
        "KOMA_MINE": "A01",
        "KOMA_RANCH": "A04",
        "KOMA_RANCH_LEAVES": "A04",
        "KOMA_RANCH_STOPS": "A04",
        **dict.fromkeys(
            (
                "CRAB",
                "CRAB_PATHS",
                "CRAB_SEEN",
                "SEA_PIG",
                "SEA_PIG_PATHS",
                "SEA_PIG_SEEN",
                "SEA_LEVEL",
                "GEYSER",
                "GEYSER_PATHS",
                "GEYSER_SEEN",
                "GEYSER_WATER",
                "GEYSER_SHAPE",
                "GEYSER_FOAM",
                "GEYSER_SPRAY",
                "HAMMER",
            ),
            "A08",
        ),
        **dict.fromkeys(("FLAME", "FLAME_PATHS", "FLAME_SPOTS"), "A06"),
        "BALL": "A04",
        "BRIDGE": "A0D",
        "BRIDGE_MET": "A0D",
        "DRUM": "A0E",
        "DRUM_MET": "A0E",
        **dict.fromkeys(
            (
                "SNOWY_BAR",
                "ROPE_PULLED",
                "SNOW_FALLS",
                "ARMADILLO",
                "ARMADILLO_PATHS",
                "RED_BIRD",
                "BLUE_BIRD",
                "BIRD_STANDS",
                "BIRD_SPOTS",
                "BLUE_BIRD_SEEN",
                "RANCH_SEEN",
            ),
            "A04",
        ),
        **dict.fromkeys(
            (
                "ANTLER",
                "PEG",
                "VINE",
                "VINE_CLIMBED",
                "VINE_REACHED",
                "MUSHROOM",
                "MUSHROOM_GIVES",
                "HIVE",
                "HIVE_SPOTS",
                "SCALES",
                "SCALES_HANG",
                "BANSHEE",
                "KOMA_PIG",
            ),
            "A06",
        ),
        **dict.fromkeys(("LAVA_BLOB", "BLOB_PATHS", "BLOB_SLEEPS", "BLOB_KEPT"), "A01"),
        **dict.fromkeys(("TORADAKO", "TORADAKO_SEEN", "TORADAKO_SEES", "OIL_DRAWN", "OIL"), "A05"),
        "SPIKER": "A08",
        "SPIKER_PATHS": "A08",
        **dict.fromkeys(
            (
                "SNOWBALL",
                "SNOWBALL_GIVES",
                "EGG",
                "EGG_GIVES",
                "PLANK",
                "ICICLE",
                "ANEMONE",
                "ANEMONE_GIVES",
                "ANEMONE_SEEN",
                "WIND",
                "WIND_DRAWN",
                "WIND_SHAPE",
                "CAPTIVE",
                "CAPTIVE_SNOW",
                "ICE_PIG",
                "ICE_PIG_BEGINS",
                "ICE_PIG_PLACES",
                "ICE_PIG_LEAVES",
            ),
            "A04",
        ),
        "FRUIT": "A06",
        "SPIKE": "A06",
        "FLOWER_TOWN": "A00",
        "FLOWER_MINE": "A01",
        "FLOWER_SUMMIT": "A05",
        "FLOWER_CIRCUS": "A07",
        "FLOWER_TEMPLE": "A08",
        **dict.fromkeys(
            (
                "PLANT_SUMMIT",
                "STONE",
                "ICE",
                "HELD",
                "BUNDLE",
                "GIVES",
                "POP",
                "SHARDS",
                "HELD_IN",
                "HELD_MADE",
                "HELD_OTHER",
            ),
            "A05",
        ),
        "PLANT": "A00",
        "PLANT_SPOTS": "A00",
        "PLANT_RANCH": "A04",
        "PLANT_FOREST": "A06",
        "PLANT_TEMPLE": "A08",
        **dict.fromkeys(
            (
                "BARRELS",
                "SWING",
                "PLATFORM",
                "ROPE",
                "BOARD",
                "BARREL_KINDS",
                "SWING_HEIGHTS",
                "SEESAW_PLANT",
                "SWUNG_TOWN",
                "SWAYED_TOWN",
                "CLUNG_TOWN",
                "NO_BARREL",
                "NO_PLANT",
            ),
            "A00",
        ),
        "NO_BLOCK": "A05",
        "NO_CRAB": "A08",
        "NO_GEYSER": "A08",
        "NO_BALL": "A04",
        **dict.fromkeys(
            (
                "CHAIN",
                "CHAIN_DRAWN",
                "CLUNG_MINE",
                "NO_CHAIN",
                "FIRE_ANEMONE",
                "FIRE_ANEMONE_GIVES",
                "FLAME_DRAWN",
                "FLAMES",
            ),
            "A01",
        ),
        **dict.fromkeys(("LIFT", "SWUNG_FOREST"), "A06"),
        "CLUNG_SUMMIT": "A05",
        "CLIMBED_SUMMIT": "A05",
    },
)

# ahead of each block of a guest: its routine; what it gives, or the word SEESAW_PLANT names; HELD; the height its slot
# has; then guests.CALLS, what its level does while Tomba holds on to it
HOME = struct.Struct("<3Ii4I")
LEFT = {
    "barrel": "NO_BARREL",
    "barrel_swing": "NO_BARREL",
    "seesaw": "NO_BARREL",
    "chain": "NO_CHAIN",
    "stone": "NO_BLOCK",
    "ice": "NO_BLOCK",
    "crab": "NO_CRAB",
    "geyser": "NO_GEYSER",
    "ball": "NO_BALL",
}
# by the resident routine that calls it (guests.CALLS), and the area's result: how Tomba moves with
# the held object
RIDES = {
    "swing": ("carry", "SWUNG_TOWN"),
    "lift": ("carry", "SWUNG_FOREST"),
    "rope": ("cling", "CLUNG_TOWN"),
    "barrel": ("cling", "CLUNG_TOWN"),
    "barrel_swing": ("cling", "CLUNG_TOWN"),
    "seesaw": ("cling", "CLUNG_TOWN"),
    "board": ("sway", "SWAYED_TOWN"),
    "platform": ("sway", "SWAYED_TOWN"),
    "chain": ("cling", "CLUNG_MINE"),
    "bundle": ("cling", "CLUNG_SUMMIT"),
    "stone": ("climb", "CLIMBED_SUMMIT"),
    "ice": ("climb", "CLIMBED_SUMMIT"),
}
TOUCHED = {
    "geyser": (0x53,),
    "swing": (2, 7),
    "bundle": (0x37,),
    "fire_anemone": (0x21,),
    # what they throw or shoot, and what is left of a pig
    "toradako": (0x21,),
    "spiker": (0x5B,),
    "sea_pig": (0x5B, 0x56),
    "koma_town": (0x56,),
    "koma_mine": (0x21, 0x56),
    "koma_ranch": (0x43, 0x56),
    "koma_pig": (0x48, 0x56),
}  # what else its own level treats as one
# the first guests.MADE whose guests of that kind are complete
RENEWED = {
    **dict.fromkeys(
        ("toradako", "spiker", "sea_pig", "crab", "koma_town", "koma_mine", "koma_ranch", "koma_pig"), 1
    ),
    **dict.fromkeys(("barrel", "barrel_swing", "seesaw"), 2),
}
MARK, GUEST = b"T2MACHN", guests.MARK  # and which FAMILY the block is of
MARK_AT = new_npc.BLOCK - 8
STUB = 12
# the original routine; the place it is told, its slot, path, flags; how much higher it stands than the
# original of that slot; which machine; how far it climbs, in STEPs (a seesaw: whether its near end starts low; a
# pole: 1 when only its first part is drawn)
ROW = struct.Struct("<IBBBBhBB")
SIZE = STUB + ROW.size
USED, FIXED, FORGETS, CLIMBS, BARE = 1, 2, 4, 8, 16
STEP, REACH = 16, 1200
LEVEL = 3  # the same of a tipping barrel, all of its parts: its beam starts level, not at its lowest
# rows of plants, blocks and bundles: the original routine; the pickup it gives as the game writes one (behaviour,
# reward, save bit); its slot, which of the area's hidden things (a plant: its path);
# which machine; flags
GIFT_ROW = struct.Struct("<IBBhBBBB")
HOLDS, DOUSED, FAR, GREEN = 2, 4, 8, 0x20  # GREEN is the summit's bit in PURIFIED
# rows of the other THINGS: it uses the path it was placed over; its item is given once and this is
# saved; the item moves with it; it keeps the angle it was placed at
PATHED, ONCE, GOES, TURNS, HELD_ITEM = 2, 4, 8, 16, 32
WHOLE = 0x40  # an ice block stands on any ground, not on snow and ice alone
# the slot used by a copied plant of the first level: no pump, no effect on the quest's plant, no
# drop
LONE = 0x56
POPS = 12  # the behaviour of the item from a block

# where: how far behind the path and above the floor a new one goes; config: the kind of barrel, whose slot
# is any that no code names; head: type, alloc, kind of its record
Machine = namedtuple("Machine", "key label area routine head place flags slot config aside up")
ALL = (
    Machine("swing", N_("Swing"), 0, "SWING", (1, 4, 4), 0x22, FIXED, 0, None, 0, 450),
    Machine("barrel", N_("Wooden barrel"), 0, "BARRELS", (3, 4, 0), 0x0E, FORGETS, None, 7, 640, 350),
    # kind 3 is the same with its beam nailed on askew
    Machine(
        "barrel_swing", N_("Tipping wooden barrel"), 0, "BARRELS", (3, 4, 0), 0x0E, FORGETS, None, 4, 650, 0
    ),
    Machine("seesaw", N_("Seesaw"), 0, "BARRELS", (3, 4, 0), 2, FORGETS | BARE, None, 1, 735, -380),
    Machine("rope", N_("Pole"), 0, "ROPE", (2, 4, 1), 0, 0, 0, None, 0, 0),
    Machine("board", N_("Springboard"), 0, "BOARD", (2, 4, 5), 0, 0, 0, None, 0, 300),
    Machine("platform", N_("Swinging platform"), 0, "PLATFORM", (1, 4, 8), 0x1E, 0, 0, None, 0, 300),
    Machine("chain", N_("Hanging chain"), 1, "CHAIN", (1, 4, 23), 0, 0, 10, None, 0, 300),
    Machine("lift", N_("Climbing swing"), 6, "LIFT", (1, 4, 2), 0, CLIMBS, 1, None, 0, 450),
    Machine("plant", N_("Water plant"), 0, "PLANT", (1, 4, 3), 0, FIXED, 5, None, 0, 0),
    Machine("small_plant", N_("Small water plant"), 0, "PLANT", (1, 4, 3), 0, FIXED, 1, None, 0, 0),
    Machine("plant", N_("Water plant"), 4, "PLANT_RANCH", (1, 4, 3), 0, 0, 6, None, 0, 0),
    Machine("plant", N_("Water plant"), 5, "PLANT_SUMMIT", (1, 4, 3), 0, GREEN, 7, None, 0, 0),
    Machine("plant", N_("Water plant"), 6, "PLANT_FOREST", (1, 4, 3), 0, 0, 8, None, 0, 0),
    Machine("plant", N_("Water plant"), 8, "PLANT_TEMPLE", (1, 4, 3), 0, 0, 9, None, 0, 0),
    Machine("stone", N_("Stone block"), 5, "STONE", (1, 4, 0x30), 0, 0, 0, None, 0, 160),
    Machine("ice", N_("Ice block"), 5, "ICE", (1, 4, 0x2F), 0, HOLDS, 0, None, 0, 160),
    Machine("bundle", N_("Hanging grab point"), 5, "BUNDLE", (0, 4, 65), 0, FAR, 2, None, 0, 450),
    Machine("fruit", N_("Fruit with a face"), 6, "FRUIT", (1, 2, 0x3B), 0, PATHED, None, None, 0, 0),
    Machine("snowball", N_("Snowball"), 4, "SNOWBALL", (1, 4, 0x2B), 0, PATHED, None, None, 0, 16),
    Machine("egg", N_("Egg"), 4, "EGG", (1, 2, 0x2A), 0, PATHED, 0, None, 0, 150),
    Machine("spike", N_("Spiked chestnut"), 6, "SPIKE", (2, 4, 0x3B), 0, PATHED, None, None, 0, 500),
    Machine("plank", N_("Tilting plank"), 4, "PLANK", (1, 4, 8), 0, PATHED, 0, None, 0, 200),
    Machine("icicle", N_("Ice pillar"), 4, "ICICLE", (1, 4, 1), 0, PATHED, 3, None, 0, 1500),
    *(
        Machine(
            "ap_chest",
            N_("AP chest"),
            area,
            "CHEST",
            (1, 4, 0x4B),
            0,
            PATHED | ONCE | GOES,
            None,
            None,
            300,
            0,
        )
        for area in (4, 0, 1, 6)
    ),
    *(
        Machine(
            "flower",
            N_("Magic flower"),
            area,
            "FLOWER_" + name,
            (2, 4, 0x32),
            0,
            PATHED | ONCE,
            0,
            None,
            300,
            0,
        )
        for area, name in ((8, "TEMPLE"), (0, "TOWN"), (1, "MINE"), (5, "SUMMIT"), (7, "CIRCUS"))
    ),
    # slot 4 and up: the game keeps no record of it
    Machine(
        "anemone",
        N_("Sea anemone that pulls Tomba in"),
        4,
        "ANEMONE",
        (3, 2, 0x11),
        0,
        PATHED,
        4,
        None,
        0,
        60,
    ),
    Machine(
        "fire_anemone",
        N_("Sea anemone that spits fire"),
        1,
        "FIRE_ANEMONE",
        (3, 2, 0x11),
        0,
        PATHED,
        4,
        None,
        0,
        60,
    ),
    Machine("ice_pig", N_("Big ice pig"), 4, "ICE_PIG", (3, 2, 0x28), 0, PATHED, 2, None, 0, 200),
    Machine("bar", N_("Bar to swing on"), 4, "SNOWY_BAR", (1, 4, 0x11), 0, PATHED | TURNS, 0, None, 0, 500),
    Machine("antler", N_("Horn to swing on"), 6, "ANTLER", (1, 4, 0x11), 0, PATHED | TURNS, 0, None, 0, 500),
    Machine("pull_rope", N_("Rope to pull"), 4, "ROPE_PULLED", (1, 4, 0x35), 0, PATHED, 0, None, 0, 400),
    # slot 8 and up: past the bits the game keeps of the pegs
    Machine("peg", N_("Peg to hammer in"), 6, "PEG", (1, 4, 0x1A), 0, PATHED, 8, None, 0, 0),
    Machine("vine", N_("Vine ladder"), 6, "VINE", (3, 4, 0x0B), 0, PATHED | TURNS, 0, None, 0, 3900),
    Machine("mushroom", N_("Mushroom to hit"), 6, "MUSHROOM", (1, 4, 0x20), 0, PATHED, 3, None, 0, 44),
    Machine("hive", N_("Swinging cocoon"), 6, "HIVE", (1, 4, 0x3C), 0, PATHED, 0, None, 0, 700),
    Machine("scales", N_("Basket balance"), 6, "SCALES", (3, 4, 0), 0, PATHED | TURNS, 3, None, 0, -600),
    Machine("armadillo", N_("Armadillo"), 4, "ARMADILLO", (3, 2, 0x29), 0, PATHED, 1, None, 0, 140),
    Machine("spiker", N_("Flying spiker"), 8, "SPIKER", (3, 2, 0x60), 0, PATHED, 2, None, 0, 400),
    Machine("banshee", N_("Banshee"), 6, "BANSHEE", (3, 2, 0x45), 0, PATHED, 0x80, None, 0, 200),
    Machine("lava_blob", N_("Capper"), 1, "LAVA_BLOB", (1, 2, 25), 0, PATHED, 0, None, 0, 140),
    Machine("koma_pig", N_("Koma pig (forest)"), 6, "KOMA_PIG", (3, 2, 65), 0, PATHED, 0, None, 0, 300),
    Machine("toradako", N_("Toradako"), 5, "TORADAKO", (3, 2, 0x2D), 0, PATHED, 0, None, 0, 450),
    Machine("red_bird", N_("Red Kokka bird"), 4, "RED_BIRD", (3, 2, 0x27), 0, PATHED, 1, None, 0, 900),
    Machine("blue_bird", N_("Blue Kokka bird"), 4, "BLUE_BIRD", (3, 2, 0x1C), 0, PATHED, 0, None, 0, 180),
    # slot 3 and up: no quest of the level's own looks after it
    Machine("geyser", N_("Geyser with a platform"), 8, "GEYSER", (1, 4, 0x21), 0, PATHED, 3, None, 0, 0),
    Machine("flame", N_("Wandering flame"), 6, "FLAME", (0, 2, 0x46), 0, PATHED, 0, None, 0, 300),
    Machine(
        "hammer", N_("Turning hammer"), 8, "HAMMER", (1, 4, 3), 0, PATHED, 0, None, 0, 0
    ),  # its own kind is met at one place of its level alone
    Machine("ball", N_("Snowball to roll in"), 4, "BALL", (1, 2, 0x1B), 0, PATHED, 0, None, 0, 200),
    Machine("crab", N_("Crab"), 8, "CRAB", (3, 2, 0x5F), 0, PATHED, 2, None, 0, 100),
    Machine("sea_pig", N_("Swimming Koma pig"), 8, "SEA_PIG", (3, 2, 0x5E), 0, PATHED, 1, None, 0, 0),
    Machine(
        "bridge",
        N_("Bridge that falls apart"),
        13,
        "BRIDGE",
        (3, 4, 0x46),
        0,
        PATHED | TURNS,
        0,
        None,
        0,
        200,
    ),
    Machine("drum", N_("Trampoline"), 14, "DRUM", (2, 4, 0x48), 0, PATHED, 0, None, 0, 0),
    Machine("koma_town", N_("Koma pig (town)"), 0, "KOMA_TOWN", (3, 2, 3), 0, PATHED, 0, None, 0, 200),
    # slot 5 and up: bound to no place of its level
    Machine("koma_mine", N_("Koma pig (mine)"), 1, "KOMA_MINE", (3, 2, 0), 0, PATHED, 5, None, 0, 300),
    Machine("koma_ranch", N_("Koma pig (ranch)"), 4, "KOMA_RANCH", (3, 2, 0x0D), 0, PATHED, 0, None, 0, 200),
)

KEYS = tuple(dict.fromkeys(m.key for m in ALL if m.key != "small_plant"))  # as the palette has them
# What a person chooses among, Choice.kind: (label, slot, how far it is turned over, in 256ths); a fruit's slot is
# worked out
KINDS = {
    "fruit": (
        (N_("Plain, on the ground"), None),
        (N_("Plain, on a rope"), None),
        (N_("Laughing, on the ground"), None),
        (N_("Laughing, on a rope"), None),
        (N_("Crying, on the ground"), None),
        (N_("Crying, on a rope"), None),
    ),
    "snowball": ((N_("Small"), 3), (N_("Big"), 5), (N_("Snow dome"), 6)),
    "spike": (
        (N_("On a branch"), 0),
        (N_("On a branch, turned over"), 0, 0x80),
        (N_("Alone"), 20),
        (N_("Alone, turned over"), 20, 0x80),
    ),
    "ap_chest": (
        ("30 000 AP", 0),
        ("100 000 AP", 1),
        ("500 000 AP", 2),
        ("1 000 000 AP", 3),
        ("2 000 000 AP", 4),
    ),
    "bar": ((N_("Short"), 0), (N_("Medium"), 1), (N_("Long"), 2)),
}
HOLDERS = (
    "stone",
    "ice",
    "snowball",
    "egg",
    "ap_chest",
    "flower",
    "anemone",
    "fire_anemone",
    "ice_pig",
    "pull_rope",
    "peg",
    "mushroom",
    "hammer",
)  # what an item can be hidden in
EMPTY = (
    "stone",
    "ice",
    "snowball",
    "egg",
    "anemone",
    "fire_anemone",
    "ice_pig",
    "pull_rope",
    "peg",
    "mushroom",
    "hammer",
)  # ... or not
LATER = frozenset(
    (
        "fruit",
        "snowball",
        "egg",
        "spike",
        "plank",
        "icicle",
        "ap_chest",
        "flower",
        "anemone",
        "fire_anemone",
        "ice_pig",
        "bar",
        "antler",
        "pull_rope",
        "peg",
        "vine",
        "mushroom",
        "hive",
        "scales",
        "armadillo",
        "spiker",
        "banshee",
        "toradako",
        "red_bird",
        "blue_bird",
        "lava_blob",
        "koma_pig",
        "geyser",
        "flame",
        "hammer",
        "ball",
        "crab",
        "sea_pig",
        "bridge",
        "drum",
        "koma_town",
        "koma_mine",
        "koma_ranch",
    )
)  # of the family THINGS
GIVES_BY = {
    "snowball": "SNOWBALL_GIVES",
    "egg": "EGG_GIVES",
    "anemone": "ANEMONE_GIVES",
    "fire_anemone": "FIRE_ANEMONE_GIVES",
    "ice_pig": "ALLOCATE",
    "pull_rope": "SNOW_FALLS",
    "peg": "START_EVENT",
    "mushroom": "MUSHROOM_GIVES",
    "hammer": "FREEZE",
}  # its routine that hands out what the level hid in it
# What the added code around a machine's routine does.
#
#     told      places (a table, how far into it, the actor's field, its size) that say
#               where the game's own one is
#     held      bytes that get a value of their own (None: as they are) and are put back
#               afterwards
#     seen      its own ways to tell whether it is on screen
#     inside    (a routine of its own, the path it thinks the actor is on; None: the one it
#               was put on)
#     hands     the register that has the actor when it gives its item, which it does once
#     limits    numbers it compares places of its own level with; below 0 those it stops at
#               from below
#     along     a bit of its slot for a path along Z
#     grabbed   the action Tomba holds on to it with, which only its own level has, and the
#               routine for it (None: he hangs from it as from anything)
#     loose     a routine whose last two words of the X axis put its parts at places of its
#               own level
#     rise      how much higher its item appears
#     none      routines that do nothing here
#     quiet     it goes without the effects of its own level
#     keeps     where in the actor it keeps its place (three numbers and a zero), which it
#               is told every frame
#     hides     the path of its own level on which it hides from Tomba
Around = namedtuple(
    "Around",
    "told held seen inside hands limits along grabbed loose rise none quiet keeps hides",
    defaults=((), (), (), (), None, (), 0, None, None, 0, (), False, 0, None),
)
_spots = lambda table, at=0: tuple(
    (table, at + n, field, 2) for n, field in ((0, 0x2E), (2, 0x32), (4, 0x36))
)
AROUND = {
    "pull_rope": Around(hands="s0", grabbed=(0x18, None)),
    "vine": Around(grabbed=(0x15, "VINE_CLIMBED")),
    "peg": Around(hands="s0", held=(("STOPPED", None),)),
    "mushroom": Around(hands="s0", rise=0xC0),
    "hive": Around(_spots("HIVE_SPOTS"), (("HIVE_GONE", 0),)),
    "scales": Around(held=(("SCALES_MOVED", 0), ("PLACE", 14)), loose="SCALES_HANG"),
    "armadillo": Around(
        (("ARMADILLO_PATHS", 2, 0x2A, 1),), (("ROOM", 5),), ("RANCH_SEEN",), limits=(0x19FD,)
    ),
    "spiker": Around((("SPIKER_PATHS", 2, 0x2A, 1),)),
    "banshee": Around(held=(("ROOM", 15),), along=0x40),
    "toradako": Around(
        held=(("ROOM", 6),), seen=("TORADAKO_SEEN",), inside=(("TORADAKO_SEES", 6),), limits=(0x1A01,)
    ),
    "red_bird": Around(
        _spots("BIRD_SPOTS", 6), (("ROOM", 16), ("BIRDS_FREED", 1)), ("RANCH_SEEN",), (("BIRD_STANDS", None),)
    ),
    "lava_blob": Around(
        (("BLOB_PATHS", 5, 0x2A, 1),), (("PLACE", None),), none=("BLOB_SLEEPS", "BLOB_KEPT"), quiet=True
    ),
    "koma_pig": Around(held=(("ROOM", 2),), inside=(("ON_GROUND", None),), quiet=True),
    "geyser": Around((("GEYSER_PATHS", 3, 0x2A, 1),), seen=("GEYSER_SEEN",)),
    "flame": Around(
        (*((("FLAME_SPOTS"), 2 * n, 0x70 + 2 * n, 2) for n in range(3)), ("FLAME_PATHS", 4, 0x76, 1)),
        (("ROOM", 1),),
        quiet=True,
        keeps=0x70,
    ),
    "hammer": Around(
        held=(("HAMMER_STATE", 0), ("HAMMER_SHOWN", None)),
        hands="s0",
        none=("CAMERA_KEPT", "CAMERA_LOOKS", "CAMERA_MOVES", "CAMERA_THERE"),
    ),
    "ball": Around(held=(("PURIFIED", 0),), quiet=True),
    "crab": Around((("CRAB_PATHS", 2, 0x2A, 1),), seen=("CRAB_SEEN",), quiet=True, hides=10),
    "sea_pig": Around((("SEA_PIG_PATHS", 1, 0x2A, 1),), seen=("SEA_PIG_SEEN",), quiet=True),
    "bridge": Around(),
    "drum": Around(),
    "koma_town": Around(held=(("PLACE", 2),), none=("KOMA_TOWN_SEEN",), limits=(-0x31A9, 0x58C), quiet=True),
    "koma_mine": Around(held=(("PLACE", None),), limits=(0x19C8, 0x1450, 0x237A), quiet=True),
    "koma_ranch": Around(
        held=(("PURIFIED", 0),),
        seen=("RANCH_SEEN",),
        none=("KOMA_RANCH_LEAVES", "KOMA_RANCH_STOPS"),
        quiet=True,
    ),
    "blue_bird": Around(_spots("BIRD_SPOTS"), (("ROOM", 3), ("BIRDS_FREED", 1)), ("BLUE_BIRD_SEEN",)),
}
ARM_OUT = 320  # how far the arm of the scales is from its post
# path limits for a Koma pig on single paths of its own level. They are correct there, so its own
# routines handle them.
AT_HOME = {key: AROUND[key].limits for key in ("koma_town", "koma_mine")} | {
    "koma_ranch": ("KOMA_RANCH_STOPS",)
}
KOMA_PIGS = ("koma_town", "koma_mine", "koma_ranch", "koma_pig", "sea_pig")
RESIDENT = ("ON_GROUND",)
STOPPED, ROOM = 0x1F800137, 0x1F800207  # whether everything stands still; which part of the level this is

# How a block of rows is built: the letter behind MARK, where its rows start, where a row keeps its flags.
Family = namedtuple("Family", "letter rows flags row")
MOVES, GROWS, SUMMIT = (
    Family(b"M", 0x198, 7, ROW),
    Family(b"P", 0x100, 11, GIFT_ROW),
    Family(b"S", 0x180, 11, GIFT_ROW),
)
THINGS = Family(b"T", 0x198, 11, GIFT_ROW)
MOVED = Family(b"\0", 0x180, 7, ROW)  # MOVES as first written, still in saved projects


def family(machine):
    if machine.key in LATER:
        return THINGS
    return SUMMIT if machine.area == 5 else GROWS if machine.routine.startswith("PLANT") else MOVES


def apart(machine):
    """Whether it needs a separate package in its own level too, because one of its routines has to
    be changed there.
    """
    return machine.key in GIVES_BY or machine.key in AROUND


def of_area(area):
    """The machines level program `area` has, in the open build."""
    return [m for m in ALL if m.area == area and globals()[m.routine] and all((PLACE, RESOLVE, POSE))]


def _assemble(lines, address):
    from psx import mips

    labels, count, out = {}, 0, []
    for line in lines:
        if line.endswith(":"):
            labels[line[:-1]] = address + 4 * count
        else:
            count += 1
    for line in lines:
        if line.endswith(":"):
            continue
        head, _, target = line.rpartition(" ")
        if target in labels:
            line = f"{head} {labels[target]:#x}"
        out.append(mips.assemble(game_build.localize(line), address + 4 * len(out)))
    return struct.pack(f"<{count}I", *out)


def _moves(plant, _held):
    high, low = _halves(plant)
    return [
        "addiu sp, sp, -0x30",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        "sw s1, 0x18(sp)",
        "sw s2, 0x1c(sp)",
        "addu s0, a0, zero",
        "addu s1, t0, zero",
        "lui t1, hi@800E7EAA",
        "lbu s2, lo@800E7EAA(t1)",
        "lbu v0, 4(s1)",
        "lbu v1, 4(s0)",
        "lui t2, 0x1f80",
        "sw v1, 0x20(sp)",
        "lbu t5, 5(s1)",
        "lbu t3, 0x207(t2)",
        "beq v0, zero, HERE",
        "sw t3, 0x2c(sp)",
        "sb v0, lo@800E7EAA(t1)",
        "sb v0, 0x207(t2)",
        "HERE:",
        "bne v1, zero, CALL",
        "lw v0, 0x2c(s0)",
        "sb t5, 3(s0)",
        "CALL:",
        "lw v1, 0x34(s0)",
        "sw v0, 0x24(sp)",
        "sw v1, 0x28(sp)",
        "lhu v0, 0x32(s0)",
        "lhu v1, 8(s1)",
        "lw t0, 0(s1)",
        "subu v0, v0, v1",
        "sh v0, 0x32(s0)",
        "lbu v0, 7(s1)",
        f"lui t1, {high:#x}",
        f"andi v0, v0, {BARE}",
        "beq v0, zero, GO",
        "addiu v0, zero, -1",
        f"sh v0, {low}(t1)",
        "GO:",
        "jalr ra, t0",
        "addu a0, s0, zero",
        "lbu t4, 7(s1)",
        f"lui t1, {high:#x}",
        f"andi v0, t4, {BARE}",
        "beq v0, zero, BACK",
        f"addiu v0, zero, {ITS_PLANT:#x}",
        f"sh v0, {low}(t1)",
        "BACK:",
        "lw v0, 0x2c(sp)",
        "lui t1, hi@800E7EAA",
        "lui t2, 0x1f80",
        "sb s2, lo@800E7EAA(t1)",
        "sb v0, 0x207(t2)",
        "lw v1, 0x20(sp)",
        "lhu v0, 0x32(s0)",
        "sltiu v1, v1, 2",
        "beq v1, zero, END",
        "lhu t0, 8(s1)",
        "lbu v1, 4(s0)",
        "addu v0, v0, t0",
        "sh v0, 0x32(s0)",
        "addiu v0, zero, 1",
        "bne v1, v0, END",
        f"andi v1, t4, {FORGETS}",
        "beq v1, zero, KEEPS",
        f"andi v1, t4, {FIXED}",
        "lhu v0, 0x62(s0)",
        "nop",
        "ori v0, v0, 0xff00",
        "sh v0, 0x62(s0)",
        "KEEPS:",
        "lw t6, 0x20(sp)",
        "lbu t3, 11(s1)",
        "bne t6, zero, STAYS",
        f"andi t5, t4, {CLIMBS}",
        "bne t5, zero, CLIMB",
        "lhu t0, 0x32(s0)",
        "beq t3, zero, STAYS",
        "lw t5, 0xc4(s0)",
        f"andi t0, t4, {BARE}",
        "bne t0, zero, LOW",
        "lhu v0, 0x66(s0)",
        "sb t3, 8(s0)",
        "addu v0, zero, zero",  # so many of its parts are drawn, and the second one is level
        "LOW:",
        "beq zero, zero, STAYS",
        "sh v0, 8(t5)",
        "CLIMB:",
        "sll t3, t3, 4",
        "subu v0, t0, t3",
        "sh v0, 0x60(s0)",
        "STAYS:",
        "beq v1, zero, END",
        "lbu v0, 6(s1)",
        "bne t6, zero, PLACED",
        "sb v0, 0x2a(s0)",
        "lw v0, 0x24(sp)",
        "lw v1, 0x28(sp)",
        "sw v0, 0x2c(s0)",
        "sw v1, 0x34(s0)",
        "PLACED:",
        "jal @8004766C",
        "addu a0, s0, zero",
        "jal @800517F8",
        "addu a0, s0, zero",
        "END:",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "lw s1, 0x18(sp)",
        "lw s2, 0x1c(sp)",
        "jr ra",
        "addiu sp, sp, 0x30",
    ]


def _grows(_word, _held):
    far = {name: globals()[name] - PURIFIED for name in ("PLANTS", "PLANTS_BROKEN")}
    return [
        "addiu sp, sp, -0x38",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        "sw s1, 0x18(sp)",
        "sw s2, 0x1c(sp)",
        "addu s0, a0, zero",
        "addu s1, t0, zero",
        "lui s2, hi@800BFE56",
        "addiu s2, s2, lo@800BFE56",
        f"lhu v0, {far['PLANTS']}(s2)",
        f"lbu v1, {far['PLANTS_BROKEN']}(s2)",
        "sw v0, 0x20(sp)",
        "sw v1, 0x24(sp)",
        "lbu v1, 4(s0)",
        f"sh zero, {far['PLANTS']}(s2)",
        "bne v1, zero, CALL",
        "sw v1, 0x34(sp)",
        "lbu v0, 8(s1)",
        "lw v1, 0x2c(s0)",
        "sb v0, 3(s0)",
        "lw v0, 0x30(s0)",
        "sw v1, 0x28(sp)",
        "lw v1, 0x34(s0)",
        "sw v0, 0x2c(sp)",
        "sw v1, 0x30(sp)",
        "CALL:",
        "lw t0, 0(s1)",
        "nop",
        "jalr ra, t0",
        "addu a0, s0, zero",
        "lw v0, 0x20(sp)",
        "lw v1, 0x24(sp)",
        f"sh v0, {far['PLANTS']}(s2)",
        f"sb v1, {far['PLANTS_BROKEN']}(s2)",
        "lbu v0, 11(s1)",
        "lw v1, 0x34(sp)",
        f"andi v0, v0, {FIXED}",
        "bne v1, zero, END",
        "lw v1, 0x28(sp)",
        "beq v0, zero, END",
        "lw v0, 0x2c(sp)",
        "sw v1, 0x2c(s0)",
        "lw v1, 0x30(sp)",
        "sw v0, 0x30(s0)",
        "sw v1, 0x34(s0)",
        f"addiu v0, zero, {LONE}",
        "sb v0, 3(s0)",
        "jal @80048750",
        "addu a0, s0, zero",
        "lbu v1, 9(s1)",
        "lui t3, 0x1f80",
        "beq v0, zero, END",
        "sb v1, 0x2a(s0)",
        "lhu v0, 0x1a0(t3)",
        "lhu v1, 0x1a2(t3)",
        "sh v0, 0x56(s0)",
        "andi v1, v1, 0xfff",
        "sh v1, 0x58(s0)",
        "END:",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "lw s1, 0x18(sp)",
        "lw s2, 0x1c(sp)",
        "jr ra",
        "addiu sp, sp, 0x38",
    ]


def _halves(address):
    high = (address + 0x8000) >> 16
    return high, address - (high << 16)


def _summit(gives, held):
    (gives, give), (held, hold) = _halves(gives), _halves(held)
    far = {name: globals()[name] - PURIFIED for name in ("PLANTS", "PLANTS_BROKEN", "TIME")}
    return [
        "addiu sp, sp, -0x30",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        "sw s1, 0x18(sp)",
        "sw s2, 0x1c(sp)",
        "addu s0, a0, zero",
        "addu s1, t0, zero",
        "lui s2, hi@800BFE56",
        "addiu s2, s2, lo@800BFE56",
        f"lui t1, {gives:#x}",
        f"lw v0, {give}(t1)",
        "lw v1, 4(s1)",
        "sw v0, 0x20(sp)",
        f"sw v1, {give}(t1)",
        f"lhu v0, {far['PLANTS']}(s2)",
        f"lbu v1, {far['PLANTS_BROKEN']}(s2)",
        "sh v0, 0x24(sp)",
        "sb v1, 0x26(sp)",
        f"sh zero, {far['PLANTS']}(s2)",
        "lhu v0, 0(s2)",
        f"lbu v1, {far['TIME']}(s2)",
        "sh v0, 0x28(sp)",
        "sb v1, 0x2a(sp)",
        "lbu t2, 11(s1)",
        "andi v0, v0, 0xffdf",
        f"andi v1, t2, {GREEN}",
        "or v0, v0, v1",
        "sh v0, 0(s2)",
        "lbu v1, 4(s0)",
        "lbu v0, 2(s0)",
        "sw v1, 0x2c(sp)",
        "addiu t4, zero, 0x37",
        f"lui t0, {held:#x}",
        "beq v0, t4, CALL",
        f"addiu t0, t0, {hold}",
        "lw t0, 0(s1)",  # what is frozen in, or itself
        "bne v1, zero, CALL",
        "lbu v0, 8(s1)",
        "lbu v1, 9(s1)",
        "sb v0, 3(s0)",
        "sb v1, 0x5e(s0)",
        f"andi v0, t2, {DOUSED}",
        "beq v0, zero, CALL",
        "addiu v0, zero, 1",
        f"sb v0, {far['TIME']}(s2)",
        "CALL:",
        "lui t3, 0x1f80",
        "lbu v1, 0x207(t3)",
        f"andi v0, t2, {FAR}",
        "beq v0, zero, GO",
        "sb v1, 0x2b(sp)",
        "addiu v0, zero, 9",
        "sb v0, 0x207(t3)",
        "GO:",
        "jalr ra, t0",
        "addu a0, s0, zero",
        f"lui t1, {gives:#x}",
        "lw v0, 0x20(sp)",
        "lhu v1, 0x24(sp)",
        f"sw v0, {give}(t1)",
        f"sh v1, {far['PLANTS']}(s2)",
        "lbu v0, 0x26(sp)",
        "lhu v1, 0x28(sp)",
        f"sb v0, {far['PLANTS_BROKEN']}(s2)",
        "sh v1, 0(s2)",
        "lbu v0, 0x2a(sp)",
        "lbu v1, 0x2b(sp)",
        f"sb v0, {far['TIME']}(s2)",
        "lui t3, 0x1f80",
        "sb v1, 0x207(t3)",
        "lw v1, 0x2c(sp)",
        "lbu v0, 2(s0)",
        "bne v1, zero, END",
        "addiu v1, zero, 0x37",
        "beq v0, v1, DRESS",
        "lw v0, 0x10(s0)",
        "lbu v1, 11(s1)",
        "sb zero, 7(s0)",
        f"andi v1, v1, {HOLDS}",
        "beq v1, zero, END",
        "addiu v1, zero, 1",
        "sb v1, 0(s0)",
        "beq v0, zero, END",
        f"addiu v1, s1, {-STUB}",  # deep snow and water broke it immediately
        "beq zero, zero, END",
        "sw v1, 0x1c(v0)",
        "DRESS:",
        "lbu v0, 5(s1)",
        "addu a0, s0, zero",
        "jal @8004A828",
        "sb v0, 3(s0)",
        "addiu v0, zero, 0x10",
        "sb v0, 3(s0)",
        "END:",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "lw s1, 0x18(sp)",
        "lw s2, 0x1c(sp)",
        "jr ra",
        "addiu sp, sp, 0x30",
    ]


def _things(_word, _held):
    far = {name: globals()[name] - PURIFIED for name in ("FLOWERS", "CHESTS", "OTHER_BITS")}
    high, low = _halves(GIVEN)
    return [
        "addiu sp, sp, -0x40",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        "sw s1, 0x18(sp)",
        "sw s2, 0x1c(sp)",
        "addu s0, a0, zero",
        "addu s1, t0, zero",
        "lui s2, hi@800BFE56",
        "addiu s2, s2, lo@800BFE56",
        "lhu v0, 0(s2)",
        f"lbu v1, {far['FLOWERS']}(s2)",
        "sw v0, 0x20(sp)",
        "sw v1, 0x24(sp)",
        f"lbu v0, {far['CHESTS']}(s2)",
        "sh zero, 0(s2)",
        "sw v0, 0x28(sp)",
        "lh t0, 6(s1)",
        "addiu t4, zero, 1",
        "sra t1, t0, 3",
        "addu t1, s2, t1",
        "andi t0, t0, 7",
        "sllv t4, t0, t4",  # psx.mips: the shift first
        "sw t1, 0x2c(sp)",
        "sw t4, 0x30(sp)",
        f"lbu t1, {far['OTHER_BITS']}(t1)",
        "lbu t2, 11(s1)",
        "and t1, t1, t4",
        "sltu t1, zero, t1",
        f"andi v0, t2, {ONCE}",
        "bne v0, zero, KNOWS",
        "nop",
        "addu t1, zero, zero",
        # all of the game's own flowers bloom, for the routine, or none
        "KNOWS:",
        "subu v0, zero, t1",
        f"sb v0, {far['FLOWERS']}(s2)",
        f"sb zero, {far['CHESTS']}(s2)",
        "lbu v1, 4(s0)",
        "lhu v0, 0x56(s0)",
        "sw v1, 0x34(sp)",
        "bne v1, zero, CALL",
        "sw v0, 0x38(sp)",
        "lbu v0, 8(s1)",
        "lbu v1, 9(s1)",
        "sb v0, 3(s0)",
        "lbu v0, 4(s1)",
        "sb v1, 0x2a(s0)",
        "sll v0, v0, 4",
        "sh v0, 0x58(s0)",
        f"andi v0, t2, {GOES}",
        "beq v0, zero, CALL",
        "nop",
        "beq t1, zero, CALL",
        "addiu v0, zero, 3",
        "sb v0, 4(s0)",
        "CALL:",
        "lw t0, 0(s1)",
        "nop",
        "jalr ra, t0",
        "addu a0, s0, zero",
        "lw v0, 0x20(sp)",
        "lw v1, 0x24(sp)",
        "sh v0, 0(s2)",
        f"sb v1, {far['FLOWERS']}(s2)",
        "lw v0, 0x28(sp)",
        "lbu t5, 11(s1)",
        f"sb v0, {far['CHESTS']}(s2)",
        f"andi v0, t5, {ONCE}",
        "beq v0, zero, OLD",
        f"andi v0, t5, {GOES}",
        "srl v0, v0, 1",
        "addu v0, s0, v0",
        "lw v0, 0x10(v0)",  # a chest has it at 0x14
        f"lui t2, {high:#x}",
        "bgez v0, OLD",
        f"addiu t2, t2, {low}",
        "lw v1, 0x1c(v0)",
        "nop",
        "bne v1, t2, OLD",
        "lbu v1, 4(v0)",
        "nop",
        "bne v1, zero, OLD",
        "lbu v1, 5(s1)",
        "nop",
        "sb v1, 3(v0)",
        "lw t3, 0x2c(sp)",
        "lw t4, 0x30(sp)",
        f"lbu v1, {far['OTHER_BITS']}(t3)",
        "nop",
        "or v1, v1, t4",
        f"sb v1, {far['OTHER_BITS']}(t3)",
        "OLD:",
        "lw v0, 0x34(sp)",
        f"andi v1, t5, {TURNS}",
        "bne v0, zero, END",
        "lw v0, 0x38(sp)",
        "beq v1, zero, END",
        "nop",
        "sh v0, 0x56(s0)",
        "END:",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "lw s1, 0x18(sp)",
        "lw s2, 0x1c(sp)",
        "jr ra",
        "addiu sp, sp, 0x40",
    ]


def _code(address, kind=MOVES, words=None):
    """words: where the area's own data the code uses is, when it is not where the area has it."""
    return _assemble(
        {MOVES: _moves, GROWS: _grows, SUMMIT: _summit, THINGS: _things}[kind](
            *(words or (GIVES if kind is SUMMIT else SEESAW_PLANT, HELD))
        ),
        address,
    )


def _rows(kind):
    return (MARK_AT - kind.rows) // SIZE


def _family_of(overlay, block):
    """The Family of the handler block at overlay offset `block`, or None."""
    mark = bytes(overlay[block + MARK_AT : block + MARK_AT + 8])
    return next(
        (k for k in (MOVES, GROWS, SUMMIT, THINGS, MOVED) if mark in (MARK + k.letter, GUEST + k.letter)),
        None,
    )


def _guest_blocks(package):
    """The overlay offsets of the blocks in that package."""
    return range(
        package.start + package.tail + HOME.size, package.end - new_npc.BLOCK + 1, HOME.size + new_npc.BLOCK
    )


def _package(overlay, at):
    """The guests.Package whose blocks hold overlay offset `at`, or None."""
    return next((p for p in guests.packages(overlay) if p.start + p.tail + HOME.size <= at < p.end), None)


def _block(overlay, handler):
    """Overlay offset of the handler block `handler` is in, or None."""
    at = handler - new_npc.BASE
    start = new_npc.BLOCKS_AT
    if not start <= at < min(len(overlay), new_npc.REGION_END):
        package = _package(overlay, at)
        if package is None:
            return None
        start = package.start + package.tail + HOME.size
    return start + (at - start) // new_npc.BLOCK * new_npc.BLOCK


def _blocks(overlay):
    """The offsets of all blocks there are, this level's own and its guests'."""
    yield from range(new_npc.BLOCKS_AT, new_npc.BLOCKS_AT + new_npc.MAX_NPCS * new_npc.BLOCK, new_npc.BLOCK)
    for package in guests.packages(overlay):
        yield from _guest_blocks(package)


def _home(overlay, block):
    """HOME's values for the guest in the block at that offset; None when it is no guest."""
    package = _package(overlay, block)
    return HOME.unpack_from(overlay, block - HOME.size) if package else None


def _find(overlay, handler):
    """(overlay offset, Family) of the row whose stub is `handler`, or None."""
    at, block = handler - new_npc.BASE, _block(overlay, handler)
    kind = None if block is None else _family_of(overlay, block)
    if kind is None:
        return None
    number, rest = divmod(at - block - kind.rows, SIZE)
    if rest or not 0 <= number < _rows(kind):
        return None
    return (at + STUB, kind) if overlay[at + STUB + kind.flags] & USED else None


def block_of(overlay, handler):
    """The handler block a machine's row is in, or None."""
    return None if _find(overlay, handler) is None else new_npc.BASE + _block(overlay, handler)


def read(overlay, handler):
    """The Machine a record with this handler is, or None."""
    found = _find(overlay, handler)
    number = None if found is None else overlay[found[0] + 10]
    return ALL[number] if number is not None and number < len(ALL) else None


# What the person chooses about one: how far it climbs; the pickup in it, (reward, save bit) or None; whether it burns;
# whether a seesaw's near end starts low; whether a pole has the weathercock on top; which of its KINDS it is.
Choice = namedtuple("Choice", "reach gift burns low top kind", defaults=(REACH, None, True, True, True, 0))


def choice(overlay, handler):
    """The Choice made for that machine."""
    at, kind = _find(overlay, handler)
    row = kind.row.unpack_from(overlay, at)
    if kind.row is ROW:
        return Choice(
            row[7] * STEP if row[4] & CLIMBS else 0,
            low=bool(row[7]) if row[4] & BARE else True,
            top=not (row[7] and ALL[row[6]].key == "rope"),
        )
    if kind is THINGS:
        key = ALL[row[6]].key
        if key == "fruit":
            home = _home(overlay, block_of(overlay, handler) - new_npc.BASE)
            which = (row[4] >> 4) * 2 + doors.hangs(overlay, row[4], home and home[1])
        else:
            which = next(
                (
                    n
                    for n, (_label, slot, *over) in enumerate(KINDS.get(key, ()))
                    if (slot, over or [0]) == (row[4], [row[1]])
                ),
                0,
            )
        return Choice(0, (row[2], row[3]) if row[7] & HELD_ITEM else None, kind=which)
    return Choice(0, None if row[3] < 0 or not row[1] else (row[2], row[3]), not row[7] & DOUSED)


def _slot(overlay, machine):
    """The slot that makes the original routine this machine."""
    if machine.config is None:
        return machine.slot
    table = BARREL_KINDS - placement.OVERLAY_BASE
    slot = next((n for n in range(12, 256) if overlay[table + n] == machine.config), None)
    if slot is None:
        raise ValueError(_tr("This machine was not found in this version of the game."))
    return slot


def _stands(overlay, machine):
    """The height of the original with the machine's slot, if its routine depends on it."""
    return (
        struct.unpack_from("<h", overlay, SWING_HEIGHTS - placement.OVERLAY_BASE)[0]
        if machine.key == "swing"
        else 0
    )


def _pack(overlay, machine, height, plane, chosen, home=None, slot=None):
    """home: HOME's values for a guest."""
    routine, stands = (home[0], home[3]) if home else (globals()[machine.routine], _stands(overlay, machine))
    number = ALL.index(machine)
    if family(machine) is MOVES:
        lift = round(height) - stands if machine.flags & FIXED else 0
        return ROW.pack(
            routine,
            machine.place,
            _slot(overlay, machine) if slot is None else slot,
            plane & 0x7F,
            USED | machine.flags,
            lift,
            number,
            (
                max(1, min(255, round(chosen.reach / STEP)))
                if machine.flags & CLIMBS
                else (
                    int(chosen.low)
                    if machine.flags & BARE
                    else (
                        LEVEL
                        if machine.key == "barrel_swing"
                        else int(machine.key == "rope" and not chosen.top)
                    )
                )
            ),
        )
    if family(machine) is THINGS:
        slot, over = machine.slot, [0]
        if machine.key == "fruit":
            slot = doors.slot(
                overlay, chosen.kind // 2, bool(chosen.kind % 2), round(height), home and home[1]
            )
        elif machine.key in KINDS:
            _label, slot, *over = KINDS[machine.key][chosen.kind]
        return GIFT_ROW.pack(
            routine,
            over[0] if over else 0,
            *(chosen.gift or (0, 0)),
            slot,
            plane & 0x7F,
            number,
            USED | machine.flags | (HELD_ITEM if chosen.gift else 0),
        )
    slot, which, gift = machine.slot, plane & 0x7F if machine.area != 5 else 0, (0, 0, 0)
    if machine.key in ("stone", "ice"):
        # an empty block counts as if its pickup was already taken: the bit is one of the area's
        # numbers, 5
        gift = (POPS, *chosen.gift) if chosen.gift else (POPS, 0, (TIME - 3 - OTHER_BITS) * 8)
        if machine.key == "ice":
            slot, which = WHOLE | (0x10 if chosen.gift else 0), 6
    flags = USED | machine.flags | (0 if chosen.burns or machine.key != "bundle" else DOUSED)
    return GIFT_ROW.pack(routine, *gift, slot, which, number, flags)


def _renew(out, block, kind):
    """Give the block at that offset today's code: it may be from a project of an earlier version."""
    home = _home(out, block)
    code = _code(new_npc.BASE + block, kind, home and home[1:3])
    assert len(code) <= kind.rows, hex(len(code))
    out[block : block + len(code)] = code


def slot_of(overlay, handler):
    """The slot the record of that machine has to have."""
    at, kind = _find(overlay, handler)
    return kind.row.unpack_from(overlay, at)[2 if kind.row is ROW else 4]


def ware(machine, files):
    """What has to go behind the models of a level for that guest to be seen there (guest_look.Ware). files(number):
    a file of the machine's own level; None for a guest in that very level."""
    if files is None:
        return guest_look.NONE
    return guest_look.ware(guest_look.LOOKS[machine.key], files)


def _settle(overlay, exe, area, machine, home, looks):
    """The overlay of area `area` with room for the guest `machine`, whose own level has the overlay `home`.
    looks: (its Ware, the number that Ware's first group has in area `area`)."""
    source, kind = guests.program(home, machine.area), family(machine)
    if machine.key == "geyser" and looks[0].frames:
        source = _plainer(source)
    routine, (goods, first) = globals()[machine.routine], looks
    roots, keep, calls = guests.contacts(
        source, machine.area, (machine.head[2], *TOUCHED.get(machine.key, ())), (machine.head[1],)
    )
    count = 3 if kind is MOVES else 1
    ride, name = RIDES.get(machine.key, (None, None))
    answer, draw = globals()[name] if ride else 0, CHAIN_DRAWN if goods.skin else 0
    giving = machine.key in ("stone", "ice")
    resident, gives_by = not source.inside(routine), GIVES_BY.get(machine.key)
    roots = [
        *([] if resident else [routine]),
        *roots,
        *(root for root in (answer, draw, POP if giving else 0) if root),
    ]
    turns, inner = len(_turned(0x80100000, 0x80100000)) if machine.key == "platform" else 0, {}
    if giving:
        keep.update({SHARDS: {3 if machine.key == "ice" else 5}, HELD_IN: {0x10}, HELD_MADE: {0x10}})
    around_it = {"anemone": _anemone, "fire_anemone": _anemone, "ice_pig": _ice_pig}.get(machine.key)
    if machine.key in AROUND:
        around_it, grabbed = (
            functools.partial(BEFORE.get(machine.key, _around), exe=exe),
            AROUND[machine.key].grabbed,
        )
        if machine.key == "geyser":
            around_it = functools.partial(
                around_it, streams=(GEYSER_SHAPE, source.word(GEYSER_FOAM), source.word(GEYSER_SPRAY))
            )
        roots += [globals()[name] for name in (grabbed[1], "VINE_REACHED")] if grabbed and grabbed[1] else []
        roots += [globals()[name] for name in ONLY_THERE.get(machine.key, ())]
        roots += [globals()[MEETS[machine.key][0]]] if machine.key in MEETS else []
        if machine.key == "ball":
            keep[CAPTIVE] = {10, 11}
        turns, inner = (
            len(around_it(0x80100000, machine, lambda old: old, goods, first)[0]),
            around_it(0, machine, lambda old: 0, goods, first)[1],
        )
    elif around_it:
        roots += [globals()[name] for name in ONLY_THERE[machine.key]]
        keep[CAPTIVE] = set(range(3, 9))
        turns, inner = (
            len(around_it(0x80100000, machine, lambda old: old, goods, first)[0]),
            around_it(0, machine, lambda old: 0, goods, first)[1],
        )
    cut = (
        globals()[LEFT[machine.key]]
        if machine.key in LEFT
        else NO_PLANT if machine.routine == "PLANT" else ()
    )
    cut = (globals()[gives_by],) if gives_by else cut
    cut += HELD_OTHER if giving else ()
    cut += (
        (ANEMONE_SEEN, CAPTIVE_SNOW)
        if machine.key == "anemone"
        else (ANEMONE_SEEN, ICE_PIG_LEAVES) if machine.key == "ice_pig" else ()
    )
    blocks = count * (HOME.size + new_npc.BLOCK)
    dressed = lambda address, to=0x80100000, drawn=0x80100000: guest_look.code(
        address, to, goods, first, drawn
    )

    def tail(address, moved):
        word = (
            moved(GIVES if kind is SUMMIT else doors.HANGS if machine.key == "fruit" else SEESAW_PLANT) or 0
        )
        moved = (lambda old, find=moved: old if old == routine else find(old)) if resident else moved
        around = address + blocks
        begins = (around if turns else moved(routine)) if goods == guest_look.NONE else around + turns + gives
        words = begins, word or address, moved(HELD) or address, _stands(home, machine)
        out = bytearray()
        for n in range(count):
            at = address + n * (HOME.size + new_npc.BLOCK) + HOME.size
            block = bytearray(_code(at, kind, words[1:3]).ljust(new_npc.BLOCK, b"\0"))
            block[MARK_AT : MARK_AT + 8] = GUEST + kind.letter
            out += (
                HOME.pack(*words, *guests.rides(exe, machine.area, ride, moved(answer) if answer else 0))
                + block
            )
        if around_it:
            out += around_it(around, machine, moved, goods, first)[0]
        elif turns:
            out += _turned(around, moved(routine))
        if giving:
            out += _pops(around, moved(POP), words[1])[0]
        if gives_by:
            out += _hands(around + turns, *_giver(machine))
        if goods == guest_look.NONE:
            return bytes(out)
        return (
            bytes(out)
            + dressed(
                around + turns + gives, around if turns else moved(routine), moved(draw) if draw else 0
            )[0]
        )

    code, second = _pops(0x80100000, 0x80100000, 0x80100000) if giving else (b"", 0)
    code = _hands(0x80100000, *_giver(machine)) if gives_by else code
    gives, swaps = len(code), (
        {ITEM: blocks, SPAWN_ITEM: blocks + second}
        if giving
        else {globals()[gives_by]: blocks + turns} if gives_by else {}
    )
    if area == machine.area:  # its effects are loaded there
        stops = {globals()[name] for name in AT_HOME.get(machine.key, ()) if isinstance(name, str)}
        inner = {
            old: far
            for old, far in inner.items()
            if old not in (guests.SPAWN_EFFECT, guests.SPAWN_LOOSE, guests.SPAWN_FLYING, *stops)
        }
    swaps.update({old: far + blocks if far < 0x80000000 else far for old, far in inner.items()})
    size = blocks + turns + gives + len(dressed(0x80100000)[0])
    stand_ins = dressed(0x80100000)[1]
    reads = {
        read: (lambda address, n=at - 0x80100000 + blocks + turns + gives: address + n)
        for read, at in stand_ins.items()
    }
    # with all of the town's barrels turned, or none, its seesaws swing without end; 7 is what a game starts with
    reads.update({BARRELS_TURNED: 7} if machine.routine == "BARRELS" else {})
    # a chain drops Tomba into the mine's lava
    reads.update(
        {PURIFIED: 0xFFFF} if machine.key == "chain" else {TIMES_HIT: 0} if machine.key == "ice_pig" else {}
    )
    stay = (
        _stays(
            source,
            source.closure(roots, keep, cut),
            (*cut, *swaps, *reads, *guests.own(overlay, exe, area)[0]),
            machine,
        )
        if area == machine.area
        else ()
    )
    overlay, package, moved = guests.settle(
        overlay,
        exe,
        area,
        source,
        machine.area,
        roots,
        keep,
        calls,
        {old: first + n for n, old in enumerate(goods.models)},
        ALL.index(machine),
        tail,
        size,
        cut=cut,
        reads=reads,
        swaps=swaps,
        stay=stay,
    )
    if machine.key in MEETS:
        overlay = guests.meets(
            overlay,
            package,
            package.start + package.tail + blocks + turns - len(_met(machine, moved)(0x80100000)),
        )
    if machine.key in ("anemone", "ball") and area != machine.area:
        overlay = bytearray(overlay)
        for at in _captures(source, source.closure(roots, keep, cut)):
            struct.pack_into("<H", overlay, moved(at) - placement.OVERLAY_BASE, CAPTURED)
        overlay = bytes(overlay)
    for limit in (
        AROUND[machine.key].limits
        if machine.key in AROUND and not (area == machine.area and machine.key in AT_HOME)
        else ()
    ):
        overlay = _unlimited(overlay, source.closure(roots, keep, cut), moved, limit)
    if machine.key in AROUND and AROUND[machine.key].hides and area != machine.area:
        overlay = _unhidden(overlay, source.closure(roots, keep, cut), moved, AROUND[machine.key].hides)
    if machine.key in AROUND and AROUND[machine.key].loose:
        overlay = _loosened(overlay, source, moved, globals()[AROUND[machine.key].loose])
    return overlay, guests.ready(exe)


def _stays(source, closure, changed, machine):
    """The spans a machine in its own level can use where they are: nothing that is changed, or gets to what is."""
    around, own = AROUND.get(machine.key, Around()), {globals()[machine.routine]}
    own |= {globals()[name] for name, *_rest in around.told} | {
        globals()[name] for name in (around.loose,) if name
    }
    own |= {
        f.start
        for f in closure.functions.values()
        for limit in (() if machine.key in AT_HOME else around.limits)
        if _limited(closure.program, f, limit)
    }
    # a machine that gets its path from the ground only needs this on a different path
    lets = {globals()[name] for name, path in around.inside if path is None and name in RESIDENT}
    own |= {
        f.start
        for f in closure.functions.values()
        if lets & {*f.calls.values()}
        and any(
            closure.program.word(at) >> 26 == 40 and closure.program.word(at) & 0xFFFF == 0x2A
            for at in range(f.start, f.end, 4)
        )
    }
    return closure.unchanged({*changed, *own} - lets)


def _limited(program, function, limit):
    """Where a routine compares something with that number: `slti r, r, limit`."""
    return [
        at
        for at in range(function.start, function.end, 4)
        if program.word(at) >> 26 == 10 and program.word(at) & 0xFFFF == abs(limit)
    ]


def _loosened(overlay, source, moved, routine):
    """The last two positions along X written by a routine are kept."""
    f, out = source.function(routine, None), bytearray(overlay)
    writes = [
        at
        for at in range(f.start, f.end, 4)
        if source.word(at) >> 26 == 43 and source.word(at) & 0xFFFF == 0x2C
    ]
    for at in writes[-2:]:
        struct.pack_into("<I", out, moved(at) - placement.OVERLAY_BASE, 0)
    return bytes(out)


def _unlimited(overlay, closure, moved, limit):
    """Where a routine compares a position with a position of its own level, no value is below the
    limit. For a limit below 0, all values are.
    """
    out, found = bytearray(overlay), [
        at for f in closure.functions.values() for at in _limited(closure.program, f, limit) if moved(at)
    ]
    for at in found:
        struct.pack_into("<H", out, moved(at) - placement.OVERLAY_BASE, 0x8000 if limit >= 0 else 0x7FFF)
    if not found:
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    return bytes(out)


def _unhidden(overlay, closure, moved, path):
    """Where a routine compares Tomba's path with `path` (`lbu r, ROOM` next to `addiu r, zero, path`), it never is."""
    out, word, found = bytearray(overlay), closure.program.word, []
    for f in closure.functions.values():
        for at in closure.code(f):
            if word(at) >> 26 == 36 and word(at) & 0xFFFF == ROOM & 0xFFFF:
                near = range(max(f.start, at - 12), min(f.end, at + 16), 4)
                found += [n for n in near if moved(n) and word(n) & 0xFFE0FFFF == 0x24000000 | path]
    for at in found:
        struct.pack_into("<H", out, moved(at) - placement.OVERLAY_BASE, 0x7FFF)
    if not found:
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    return bytes(out)


def _giver(machine):
    """The other arguments of _hands."""
    return (
        (AROUND[machine.key].hands, True, AROUND[machine.key].rise)
        if machine.key in AROUND
        else ("s1" if machine.key == "ice_pig" else "a0",)
    )


def _captures(source, closure):
    """Where a routine puts Tomba into the action 0x18: `addiu r, zero, 0x18` whose r goes to the action."""
    out = set()
    for f in closure.functions.values():
        given = {}
        for at in closure.code(f):
            word = source.word(at)
            if word >> 21 == 0x120 and word & 0xFFFF == 0x18:
                given[word >> 16 & 31] = at
            elif (
                word >> 26 == 40
                and word & 0xFFFF in (5, guests.TOMBA + 5 & 0xFFFF)
                and 0 <= at - given.get(word >> 16 & 31, 0) < 0x40
            ):
                out.add(given[word >> 16 & 31])
    return out


def _pops(address, pop, gives):
    """(code, offset of its second routine). A pickup that comes out of a block is handled by the
    area's own `pop`, and the contents of a stone block are listed by the area. gives: the
    address of the word with the item.
    """
    far = lambda register, to: [
        f"lui {register}, {_halves(to)[0]:#x}",
        f"addiu {register}, {register}, {_halves(to)[1]}",
    ]
    (area, at), (tables, first) = _halves(guests.AREA), _halves(ITEM_TABLES)
    item = [
        "lbu t0, 4(a0)",
        "addiu t1, zero, 1",
        "bne t0, t1, GO",
        "lbu t0, 0x5e(a0)",
        f"addiu t1, zero, {POPS}",
        "bne t0, t1, GO",
        "nop",
        "addiu sp, sp, -0x18",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        *far("t9", pop),
        "jalr ra, t9",
        "addu s0, a0, zero",
        "sb zero, 0x29(s0)",
        "sb zero, 0x2b(s0)",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "jr ra",
        "addiu sp, sp, 0x18",
        "GO:",
        *far("t9", ITEM),
        "jr t9",
        "nop",
    ]
    spawn = [
        "addiu sp, sp, -0x20",
        "sw ra, 0x10(sp)",
        f"lui t0, {area:#x}",
        f"lbu t0, {at}(t0)",
        f"lui t1, {tables:#x}",
        "sll t0, t0, 2",
        "addu t1, t1, t0",
        f"lw t2, {first}(t1)",
        "sw t1, 0x14(sp)",
        "sw t2, 0x18(sp)",
        *far("t3", gives - 4 * 6),
        *far("t9", SPAWN_ITEM),
        "jalr ra, t9",
        f"sw t3, {first}(t1)",
        "lw t1, 0x14(sp)",
        "lw t2, 0x18(sp)",
        "beq v0, zero, NONE",
        f"sw t2, {first}(t1)",
        *far("t0", address),
        "sw t0, 0x1c(v0)",
        "NONE:",
        "lw ra, 0x10(sp)",
        "nop",
        "jr ra",
        "addiu sp, sp, 0x20",
    ]
    item = _assemble(item, address)
    return item + _assemble(spawn, address + len(item)), len(item)


def _hands(address, actor="a0", once=False, rise=0):
    """Code for the end of an egg or a ball of snow: the item from its row (GIFT_ROW) appears in its
    place. actor: the register that has it; once: it continues after that, but gives no further
    item; rise: how much higher than it.
    """
    given = ["lbu t0, 0x7f(s0)", "addiu t1, zero, 1", "bne t0, zero, NONE", "sb t1, 0x7f(s0)"] if once else []
    (area, at), (tables, first) = _halves(guests.AREA), _halves(ITEM_TABLES)
    high, low = _halves(SPAWN_ITEM)
    return _assemble(
        [
            "addiu sp, sp, -0x28",
            "sw ra, 0x10(sp)",
            "sw s0, 0x14(sp)",
            "sw s1, 0x18(sp)",
            f"addu s0, {actor}, zero",
            *given,
            "lw t3, 0x1c(s0)",
            f"lui t0, {area:#x}",
            f"lbu t4, {STUB + 11}(t3)",
            f"addiu t3, t3, {STUB + 4 - 4 * 6}",
            f"andi t4, t4, {HELD_ITEM}",
            "beq t4, zero, NONE",
            f"lbu t0, {at}(t0)",
            f"lui s1, {tables:#x}",
            "sll t0, t0, 2",
            "addu s1, s1, t0",
            f"lw t2, {first}(s1)",
            "addiu a1, zero, 6",
            "sw t2, 0x1c(sp)",
            f"lui t9, {high:#x}",
            f"addiu t9, t9, {low}",
            f"sw t3, {first}(s1)",
            "jalr ra, t9",
            "addu a2, zero, zero",
            "lw t2, 0x1c(sp)",
            "beq v0, zero, NONE",
            f"sw t2, {first}(s1)",
            "lw t0, 0x2c(s0)",
            "lw t1, 0x30(s0)",
            "lw t2, 0x34(s0)",
            "sw t0, 0x2c(v0)",
            *([f"lui t3, {-rise & 0xFFFF:#x}", "addu t1, t1, t3"] if rise else ()),
            "sw t1, 0x30(v0)",
            "sw t2, 0x34(v0)",
            "NONE:",
            "lw ra, 0x10(sp)",
            "lw s0, 0x14(sp)",
            "lw s1, 0x18(sp)",
            "addu v0, zero, zero",
            "jr ra",
            "addiu sp, sp, 0x28",
        ],
        address,
    )


# routines of a machine that only code put around it runs
CAPTURED = 0x7F  # an action no level and no resident routine has: 0x18 is another thing in each area
ONLY_THERE = {
    "anemone": ("WIND", "WIND_DRAWN", "CAPTIVE"),
    "fire_anemone": ("FLAME_DRAWN",),
    "ice_pig": ("ICE_PIG_BEGINS",),
    "ball": ("CAPTIVE",),
    "toradako": ("OIL_DRAWN",),
    "koma_mine": ("FLAME_DRAWN",),
}


def _anemone(address, machine, moved, goods, first, gives=None):
    """(code, {a routine: how far into the code the one is that does its work, or the address of that}) around a sea
    anemone's own code. It starts no event, takes along the one effect of its area it has to be seen by, and does its
    work wherever Tomba is. The sucking one also moves him while it has him, once a frame however many there are;
    the burning one, which he can throw away while it rests, leaves what is in it then too. gives: where _hands follows.
    """
    if gives is None:
        return _anemone(
            address,
            machine,
            moved,
            goods,
            first,
            address + len(_anemone(address, machine, moved, goods, first, address)[0]),
        )
    far = lambda register, to: [
        f"lui {register}, {_halves(to)[0]:#x}",
        f"addiu {register}, {register}, {_halves(to)[1]}",
    ]
    winds = machine.key == "anemone"
    t_high, t_low = _halves(guests.TOMBA)
    if winds:
        mark = lambda last: [
            "lui t1, 0x1f80",
            "lbu t0, 0x247(t1)",
            f"lui t2, {_halves(last)[0]:#x}",
            f"lbu t3, {_halves(last)[1]}(t2)",
            f"lui t4, {t_high:#x}",
            "beq t0, t3, FREE",
            f"sb t0, {_halves(last)[1]}(t2)",
            f"addiu t4, t4, {t_low}",
            "lbu t0, 5(t4)",
            f"addiu t1, zero, {CAPTURED:#x}",
            "bne t0, t1, FREE",
            "lbu t0, 4(t4)",
            "addiu t1, zero, 1",
            "bne t0, t1, FREE",
            "nop",
            "sw a0, 0x18(sp)",
            *far("t9", moved(CAPTIVE)),
            "jalr ra, t9",
            "addu a0, t4, zero",
            "lw a0, 0x18(sp)",
            "FREE:",
        ]
        captive = mark(address)
        captive = mark(address + 4 * (len(captive) - 1 + 16))
    else:  # held or thrown (2) and at its end (3): the game makes another thing of what flies from his hands
        captive = [
            "lbu t0, 4(a0)",
            "addiu t1, zero, 3",
            "bne t0, t1, KEPT",
            "lbu t0, 0(a0)",
            "addiu t1, zero, 2",
            "bne t0, t1, KEPT",
            "lbu t0, 5(a0)",
            "sltiu t0, t0, 3",
            "beq t0, zero, KEPT",
            "sw a0, 0x18(sp)",
            *far("t9", gives),
            "jalr ra, t9",
            "nop",
            "lw a0, 0x18(sp)",
            "KEPT:",
        ]
    code = _assemble(
        [
            "addiu sp, sp, -0x20",
            "sw ra, 0x10(sp)",
            *captive,
            "lui t1, 0x1f80",
            "lbu t0, 0x207(t1)",
            "addiu t2, zero, 5",
            *far("t9", moved(globals()[machine.routine])),
            "sw t0, 0x14(sp)",
            "jalr ra, t9",
            "sb t2, 0x207(t1)",
            "lw t0, 0x14(sp)",
            "lui t1, 0x1f80",
            "lw ra, 0x10(sp)",
            "sb t0, 0x207(t1)",
            "jr ra",
            "addiu sp, sp, 0x20",
        ],
        address,
    )
    if winds:
        assert len(code) == 4 * (len(captive) - 1 + 16)
        code += bytes(4)  # the frame Tomba was moved in last
    inner = {START_EVENT: len(code)}
    code += _assemble(["jr ra", "addu v0, zero, zero"], address + len(code))
    for spawn in (guests.SPAWN_EFFECT, SPAWN_MOVING):
        inner[spawn] = len(code)
        code += _assemble(
            (
                [
                    f"sltiu t1, a0, {guests.AREA_EFFECTS}",
                    "beq t1, zero, OURS",
                    "nop",
                    *far("t9", spawn),
                    "jr t9",
                    "nop",
                    "OURS:",
                    "jr ra",
                    "addu v0, zero, zero",
                ]
                if not winds or spawn != SPAWN_MOVING
                else [
                    "addiu sp, sp, -0x18",
                    "sw ra, 0x10(sp)",
                    *far("t9", spawn),
                    "jalr ra, t9",
                    f"addiu a0, zero, {guests.PUFF}",
                    "beq v0, zero, NONE",
                    *far("t0", moved(WIND)),
                    "sw t0, 0x1c(v0)",
                    *far("t0", moved(WIND_DRAWN)),
                    "sw t0, 0x18(v0)",
                    *(guest_look.shifted(moved(WIND_SHAPE), 3, 72, goods, first) if goods.frames else ()),
                    "NONE:",
                    "lw ra, 0x10(sp)",
                    "nop",
                    "jr ra",
                    "addiu sp, sp, 0x18",
                ]
            ),
            address + len(code),
        )
    if winds:
        inner[ANEMONE_SEEN], inner[CAPTIVE_SNOW] = SEEN, inner[START_EVENT]
    else:
        inner[FLAME_DRAWN] = len(code)
        code += (
            guest_look.framed(address + len(code), moved(FLAME_DRAWN), moved(FLAMES), goods, first)
            if goods.frames
            else b""
        )
        if not goods.frames:
            del inner[FLAME_DRAWN]
    return code, inner


def _around(address, machine, moved, _goods, _first, exe):
    """The contents of AROUND as (code, {a routine: the offset in the code of its replacement, or
    the replacement's address}).
    """
    around = AROUND[machine.key]
    here = lambda name: moved(globals()[name]) or (globals()[name] if name in RESIDENT else 0x80100000)
    far = lambda register, to: [
        f"lui {register}, {_halves(to)[0]:#x}",
        f"addiu {register}, {register}, {_halves(to)[1]}",
    ]
    lines = ["addiu sp, sp, -0x30", "sw ra, 0x10(sp)", "sw a0, 0x24(sp)"]
    if around.grabbed:
        action, does = around.grabbed
        lines += [
            "sw s0, 0x2c(sp)",
            "sw a0, 0x28(sp)",
            *far("s0", guests.TOMBA),
            f"lw t0, {_holds_at(exe):#x}(s0)",
            "lbu t1, 5(s0)",
            "bne t0, a0, FREE",
            f"addiu t2, zero, {action}",
            "bne t1, t2, HELD",
            f"addiu t3, zero, {CAPTURED if does else 4}",
            "sb t3, 5(s0)",
        ]
        lines += (
            [
                "HELD:",
                "lbu t1, 5(s0)",
                f"addiu t2, zero, {CAPTURED}",
                "bne t1, t2, FREE",
                "lbu t0, 4(s0)",
                "addiu t2, zero, 1",
                "bne t0, t2, FREE",
                "nop",
                *(
                    line
                    for name in (does, "HELD_ON", "DANGLES")
                    for line in (
                        *far("t9", here(name) if name == does else globals()[name]),
                        "jalr ra, t9",
                        "addu a0, s0, zero",
                    )
                ),
            ]
            if does
            else ["addiu t3, zero, 3", "sb t3, 0(s0)", "sb zero, 6(s0)", "HELD:"]
        )
        lines += ["FREE:", "lw a0, 0x28(sp)", "lw s0, 0x2c(sp)", "nop"]
    lines += ["lbu t0, 4(a0)", "nop", f"bne t0, zero, {'KEPT' if around.keeps else 'CALL'}", "nop"]
    if around.keeps:
        lines += [
            line
            for n, field in enumerate((0x2E, 0x32, 0x36))
            for line in (f"lhu t0, {field:#x}(a0)", "nop", f"sh t0, {around.keeps + 2 * n:#x}(a0)")
        ]
        lines += [f"sh zero, {around.keeps + 6:#x}(a0)", "KEPT:"]
    for name, offset, field, size in around.told:
        load, store = ("lbu", "sb") if size == 1 else ("lhu", "sh")
        lines += [*far("t1", here(name) + offset), f"{load} t0, {field:#x}(a0)", "nop", f"{store} t0, 0(t1)"]
    if around.along:
        lines += [
            "lhu t0, 0x56(a0)",
            "lbu t1, 3(a0)",
            "addiu t0, t0, 0x200",
            "andi t0, t0, 0x400",
            "beq t0, zero, CALL",
            f"ori t1, t1, {around.along}",
            "sb t1, 3(a0)",
        ]
    lines += ["CALL:"]
    for n, (name, value) in enumerate(around.held):
        lines += [*far("t1", globals()[name]), "lbu t0, 0(t1)", "nop", f"sw t0, {0x14 + 4 * n:#x}(sp)"]
        lines += [f"addiu t0, zero, {value}", "sb t0, 0(t1)"] if value is not None else []
    lines += [*far("t9", here(machine.routine)), "jalr ra, t9", "nop"]
    for n, (name, _value) in enumerate(around.held):
        lines += [*far("t1", globals()[name]), f"lw t0, {0x14 + 4 * n:#x}(sp)", "nop", "sb t0, 0(t1)"]
    if (
        around.loose
    ):  # from its second frame, when it has its angle, its arm runs along the path and its post stands beside it
        lines += [
            "lw t4, 0x24(sp)",
            "nop",
            "lbu t0, 4(t4)",
            "lbu t1, 0x7f(t4)",
            "addiu t2, zero, 1",
            "bne t0, t2, DONE",
            "sltiu t2, t1, 2",
            "beq t2, zero, DONE",
            "addiu t2, t1, 1",
            "beq t1, zero, DONE",
            "sb t2, 0x7f(t4)",
            "lw t0, 0xc0(t4)",
            f"addiu t1, zero, {ARM_OUT}",
            "sh t1, 0(t0)",
            "lw t0, 0xc4(t4)",
            "sh zero, 0x70(t4)",
            "sh zero, 0xa(t0)",
            "lhu t0, 0x56(t4)",
            "nop",
            "addiu t0, t0, 0x400",
            "andi t0, t0, 0xfff",
            "sh t0, 0x56(t4)",
            "DONE:",
        ]
    code, inner = _assemble([*lines, "lw ra, 0x10(sp)", "nop", "jr ra", "addiu sp, sp, 0x30"], address), {}
    for name, path in around.inside:
        inner[globals()[name]] = len(code)
        code += _assemble(
            (
                [
                    "lw t0, 0x1c(a0)",
                    *far("t9", here(name)),
                    f"lbu t0, {STUB + 9}(t0)",
                    "nop",
                    "jr t9",
                    "sb t0, 0x2a(a0)",
                ]
                if path is None
                else [
                    "addiu sp, sp, -0x20",
                    "sw ra, 0x10(sp)",
                    "sw a0, 0x14(sp)",
                    "lbu t0, 0x2a(a0)",
                    f"addiu t1, zero, {path}",
                    "sw t0, 0x18(sp)",
                    *far("t9", here(name)),
                    "jalr ra, t9",
                    "sb t1, 0x2a(a0)",
                    "lw a0, 0x14(sp)",
                    "lw t0, 0x18(sp)",
                    "lw ra, 0x10(sp)",
                    "sb t0, 0x2a(a0)",
                    "jr ra",
                    "addiu sp, sp, 0x20",
                ]
            ),
            address + len(code),
        )
    inner.update((globals()[name], SEEN) for name in around.seen)
    for name in around.none:
        inner[globals()[name]] = len(code)
    if around.none:
        code += _assemble(["jr ra", "addu v0, zero, zero"], address + len(code))
    for spawn in (guests.SPAWN_EFFECT, guests.SPAWN_LOOSE, guests.SPAWN_FLYING) if around.quiet else ():
        inner[spawn] = len(code)
        code += _assemble(
            [
                f"sltiu t1, a0, {guests.AREA_EFFECTS}",
                "beq t1, zero, OURS",
                "nop",
                *far("t9", spawn),
                "jr t9",
                "nop",
                "OURS:",
                "jr ra",
                "addu v0, zero, zero",
            ],
            address + len(code),
        )
    if machine.key == "vine":
        inner[CLIMBS_IT] = len(code)
        code += _climbs(exe, address + len(code), here("VINE_REACHED"))
    return code, inner


def _held_captive(address, last, moved):
    """Lines that let the ranch's own routine move Tomba while he is in CAPTURED, once a frame; `last`: where the frame is kept."""
    (high, low), (t_high, t_low), (r_high, r_low) = (
        _halves(last),
        _halves(guests.TOMBA),
        _halves(moved(CAPTIVE)),
    )
    return [
        "lui t1, 0x1f80",
        "lbu t0, 0x247(t1)",
        f"lui t2, {high:#x}",
        f"lbu t3, {low}(t2)",
        f"lui t4, {t_high:#x}",
        "beq t0, t3, FREE",
        f"sb t0, {low}(t2)",
        f"addiu t4, t4, {t_low}",
        "lbu t0, 5(t4)",
        f"addiu t1, zero, {CAPTURED:#x}",
        "bne t0, t1, FREE",
        "lbu t0, 4(t4)",
        "addiu t1, zero, 1",
        "bne t0, t1, FREE",
        "nop",
        "sw a0, 0x18(sp)",
        f"lui t9, {r_high:#x}",
        f"addiu t9, t9, {r_low}",
        "jalr ra, t9",
        "addu a0, t4, zero",
        "lw a0, 0x18(sp)",
        "FREE:",
    ]


def _before(first, address, machine, moved, goods, number, exe):
    """The result of _around, placed after code that runs `first`, instructions that do not change
    a0.
    """
    begin = lambda to: _assemble(
        [
            "addiu sp, sp, -0x20",
            "sw ra, 0x10(sp)",
            *first,
            "lw ra, 0x10(sp)",
            f"lui t9, {_halves(to)[0]:#x}",
            f"addiu t9, t9, {_halves(to)[1]}",
            "jr t9",
            "addiu sp, sp, 0x20",
        ],
        address,
    )
    size = len(begin(address))
    code, inner = _around(address + size, machine, moved, goods, number, exe)
    return begin(address + size) + code, {
        old: far if far >= 0x80000000 else far + size for old, far in inner.items()
    }


def _ball(address, machine, moved, goods, first, exe):
    """The snowball Tomba rolls in: another level lets him do what he does in it."""
    code, inner = _before(_held_captive(address, address, moved), address, machine, moved, goods, first, exe)
    return (
        _before(
            _held_captive(address, address + len(code), moved), address, machine, moved, goods, first, exe
        )[0]
        + bytes(4),
        inner,
    )


def _swims(address, machine, moved, goods, first, exe):
    """What swims in the sea of the temple: where there is no water it does so at the height it was put at."""
    code, inner = _around(address, machine, moved, goods, first, exe)
    inner[SEA_LEVEL] = len(code)
    (high, low), (w_high, w_low) = _halves(moved(SEA_LEVEL) or 0x80100000), _halves(WATER)
    return (
        code
        + _assemble(
            [
                "addiu sp, sp, -0x20",
                "sw ra, 0x10(sp)",
                "sw a0, 0x14(sp)",
                "sw a1, 0x18(sp)",
                f"lui t9, {high:#x}",
                f"addiu t9, t9, {low}",
                "jalr ra, t9",
                "nop",
                "lw t0, 0x14(sp)",
                "bne v0, zero, WET",
                "lw t1, 0x18(sp)",
                "lhu t2, 0x7a(t0)",
                "nop",
                "beq t2, zero, NEW",
                "nop",
                "addu t1, t2, zero",
                "NEW:",
                f"lui t3, {w_high:#x}",
                f"sh t1, {w_low}(t3)",
                "WET:",
                "lw ra, 0x10(sp)",
                "nop",
                "jr ra",
                "addiu sp, sp, 0x20",
            ],
            address + len(code),
        ),
        inner,
    )


GEYSER_LOOK = (
    (5, 0),
    (2, 10),
    (2, 4),
)  # packets of its water, foot and top; where the corner of its texture is told


def _capper(address, machine, moved, goods, first, exe):
    """Around a Capper: only ice turns it blue. Its own code does so whenever it is grabbed or thrown away, for in its level
    it was put out before that; and it waits for its flame to shrink, which is not there in another level."""
    number = 4 * (first + goods.models.index((guest_look.FILES, 0x2D)) if goods.models else 0x2D)
    high, low = _halves(guest_look.MODELS_AT)
    lines = [
        "addiu sp, sp, -0x20",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        "sw zero, 0x18(sp)",
        "lbu t0, 4(a0)",
        "addiu t1, zero, 2",
        "bne t0, t1, CALL",
        "addu s0, a0, zero",
        "lbu t0, 0xbf(s0)",
        "lbu t1, 5(s0)",
        "bne t0, zero, CALL",
        "addiu t2, zero, 4",
        "beq t1, t2, ICE",
        "addiu t2, zero, 7",
        "beq t1, t2, ICE",
        "lw t3, 0xc0(s0)",
        "nop",
        "lw t4, 0x40(t3)",
        "beq zero, zero, CALL",
        "sw t4, 0x18(sp)",
        "ICE:",
        "lbu t0, 6(s0)",
        "lw t1, 0x10(s0)",
        "bne t0, zero, CALL",
        "nop",
        "bne t1, zero, CALL",
        f"lui t0, {high:#x}",
        f"lw t0, {low}(t0)",
        "lw t3, 0xc0(s0)",
        f"lw t1, {number + 4}(t0)",
        "addiu t2, zero, 1",
        "addu t1, t1, t0",
        "sw t1, 0x40(t3)",
        "sb t2, 0xbf(s0)",
        "sb t2, 3(s0)",
        "sh zero, 0xe(s0)",
        "addiu t2, zero, 2",
        "sb t2, 6(s0)",
        "addiu t2, zero, 3",
        "sb t2, 0(s0)",
    ]
    end = [
        "addu a0, s0, zero",
        "lw t4, 0x18(sp)",
        "nop",
        "beq t4, zero, END",
        "lw t3, 0xc0(s0)",
        "nop",
        "sw t4, 0x40(t3)",
        "END:",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "nop",
        "jr ra",
        "addiu sp, sp, 0x20",
    ]
    size = 4 * sum(not line.endswith(":") for line in (*lines, "jal", *end))
    inside, inner = _around(address + size, machine, moved, goods, first, exe)
    code = _assemble([*lines, "CALL:", f"jal {address + size | 0x80000000:#x}", *end], address | 0x80000000)
    return code + inside, {old: far + len(code) if far < 0x80000000 else far for old, far in inner.items()}


def _hovers(address, machine, moved, goods, first, exe):
    """Around the mine's Koma pig: one bound to no place of its level bobs about where it is, and climbs a little with every
    frame. It is told the height it was put at instead, as the others are theirs."""
    keep = ["lbu t0, 4(a0)", "lhu t1, 0x32(a0)", "bne t0, zero, KEPT", "nop", "sh t1, 0x7a(a0)", "KEPT:"]
    code, inner = _before(keep, address, machine, moved, goods, first, exe)
    inner[RCOS] = len(code)
    (high, low), bobs = _halves(RCOS), 0x86640010  # lh a0, 0x10(s3), ahead of the call: s3 is its field 0x60
    return (
        code
        + _assemble(
            [
                "lw t0, -12(ra)",
                f"lui t1, {bobs >> 16:#x}",
                f"ori t1, t1, {bobs & 0xFFFF:#x}",
                f"lui t9, {high:#x}",
                "beq t0, t1, BOBS",
                f"addiu t9, t9, {low}",
                "jr t9",
                "nop",
                "BOBS:",
                "addiu sp, sp, -0x18",
                "sw ra, 0x10(sp)",
                "jalr ra, t9",
                "nop",
                "lh t0, 0x1a(s3)",
                "lh t1, -0x2e(s3)",
                "lw ra, 0x10(sp)",
                "subu t0, t0, t1",
                "sll t0, t0, 5",
                "addu v0, v0, t0",
                "jr ra",
                "addiu sp, sp, 0x18",
            ],
            address + len(code),
        ),
        inner,
    )


def _shoots(draw, stream, each, make):
    """The routine `make` for a machine whose shot is a sprite: its texture comes along. each: bytes per frame."""

    def shoots(address, machine, moved, goods, first, exe):
        code, inner = make(address, machine, moved, goods, first, exe)
        if goods.frames:
            inner[globals()[draw]] = len(code)
            code += guest_look.framed(
                address + len(code), moved(globals()[draw]), moved(globals()[stream]), goods, first, each
            )
        return code, inner

    return shoots


def _plainer(source):
    """The geyser's level with one picture for all of the geyser's foot and one for all of its top."""
    image = bytearray(source.image)
    for table, count in ((GEYSER_FOAM, 6), (GEYSER_SPRAY, 9)):
        struct.pack_into(f"<{count}I", image, table - source.base, *[source.word(table)] * count)
    return transplant.Program(image, source.base)


def _geyser(address, machine, moved, goods, first, exe, streams=()):
    """The geyser. In other levels one picture of its water turns round it, where its own runs through nine."""
    lines = []
    if goods.frames:
        lines = [
            "lhu t0, 0x5a(a0)",
            "lbu t1, 4(a0)",
            "addiu t0, t0, 0x60",
            "bne t1, zero, GO",
            "sh t0, 0x5a(a0)",
        ]
        for n, (stream, (count, origin)) in enumerate(zip(streams, GEYSER_LOOK)):
            lines += [
                line.replace("MOVE", f"MOVE{n}")
                for line in guest_look.shifted(moved(stream), count, origin, goods, first, n)
            ]
        lines += ["GO:"]
    code, inner = _before(lines, address, machine, moved, goods, first, exe)
    if goods.frames:
        inner[GEYSER_WATER] = len(code)
        high, low = _halves(moved(GEYSER_WATER) or 0x80100000)
        code += _assemble(
            [
                f"lui t9, {high:#x}",
                f"addiu t9, t9, {low}",
                "addu a1, zero, zero",
                "jr t9",
                "addu a3, zero, zero",
            ],
            address + len(code),
        )
    return code, inner


def _flame(address, machine, moved, goods, first, exe):
    """The flame. In its own level an effect draws it; in other levels its sprite is drawn."""
    lines = [
        "lbu t0, 0xb(a0)",
        "addiu t1, zero, 0xff",
        "bne t0, t1, DRAWN",
        "lw t1, 0x10(a0)",
        "addiu t0, zero, 0x11",
        "bne t1, zero, DRAWN",
        "nop",
        "sb t0, 0xb(a0)",
        "DRAWN:",
    ]
    return _before(lines, address, machine, moved, goods, first, exe)


def _meets(address, routine, before=(), after=()):
    """What a level does for Tomba (s3) and each thing of a kind (s2), for one that has no routine for that alone."""
    high, low = _halves(routine)
    saved = ["ra", *(f"s{n}" for n in range(8))]
    return _assemble(
        [
            "addiu sp, sp, -0x40",
            *(f"sw {r}, {0x18 + 4 * n:#x}(sp)" for n, r in enumerate(saved)),
            "addu s3, a0, zero",
            "lui t0, 0x1f80",
            "lw s0, 0x148(t0)",
            "lhu s1, 0x150(t0)",
            "nop",
            "NEXT:",
            "beq s1, zero, END",
            "addiu s1, s1, -1",
            "lw s2, 0(s0)",
            "addiu s0, s0, 4",
            "lbu t0, 0(s2)",
            "nop",
            "andi t0, t0, 1",
            "beq t0, zero, NEXT",
            "nop",
            *before,
            f"lui t9, {high:#x}",
            f"addiu t9, t9, {low}",
            "addu a0, s3, zero",
            "jalr ra, t9",
            "addu a1, s2, zero",
            *after,
            "beq zero, zero, NEXT",
            "nop",
            "END:",
            *(f"lw {r}, {0x18 + 4 * n:#x}(sp)" for n, r in enumerate(saved)),
            "jr ra",
            "addiu sp, sp, 0x40",
        ],
        address,
    )


def _bridge_met(address, routine):
    """The bridge's level has it along the X axis: Tomba and its boards are turned that way while the two meet."""
    turn = lambda source, by, out: [f"mult {source}, {by}", f"mflo {out}", f"sra {out}, {out}, 12"]
    return _meets(
        address,
        routine,
        [
            "lh a0, 0x56(s2)",
            "nop",
            "jal @80083F50",
            "nop",
            "addu s4, v0, zero",
            "lh a0, 0x56(s2)",
            "nop",
            "jal @80083E80",
            "nop",
            "addu s5, v0, zero",
            "lh s6, 0x2e(s3)",
            "lh s7, 0x36(s3)",
            "lh t0, 0x2e(s2)",
            "lh t1, 0x36(s2)",
            "nop",
            "subu t2, s6, t0",
            "subu t3, s7, t1",
            *turn("t2", "s4", "t4"),
            *turn("t3", "s5", "t5"),
            "subu t4, t4, t5",
            *turn("t2", "s5", "t6"),
            *turn("t3", "s4", "t7"),
            "addu t6, t6, t7",
            "addu t4, t4, t0",
            "addu t6, t6, t1",
            "sh t4, 0x2e(s3)",
            "sh t6, 0x36(s3)",
            "sw t4, 0x10(sp)",
            "lbu t2, 8(s2)",
            "addu t3, s2, zero",
            "BOARD:",
            "beq t2, zero, TURNED",
            "addiu t2, t2, -1",
            "lw t4, 0xc0(t3)",
            "addiu t3, t3, 4",
            "lh t5, 0(t4)",
            "sw t1, 0x34(t4)",
            "addu t5, t5, t0",
            "beq zero, zero, BOARD",
            "sw t5, 0x2c(t4)",
            "TURNED:",
        ],
        [
            "lh t0, 0x2e(s3)",
            "lw t1, 0x10(sp)",
            "nop",
            "subu t0, t0, t1",
            *turn("t0", "s4", "t1"),
            *turn("t0", "s5", "t2"),
            "addu t1, s6, t1",
            "subu t2, s7, t2",
            "sh t1, 0x2e(s3)",
            "sh t2, 0x36(s3)",
            "jal @800517F8",
            "addu a0, s2, zero",
        ],
    )


def _drum_met(address, routine):
    """Its level throws Tomba up with an action of its own, 0x18. Here it is done directly, with
    code available in every level.
    """
    call = lambda to, *given: [
        *(f"addiu a{n + 1}, zero, {g:#x}" for n, g in enumerate(given)),
        f"jal @{to}",
        "addu a0, s3, zero",
    ]
    sound = lambda number: [
        f"addiu a0, zero, {number:#x}",
        "addu a1, zero, zero",
        "jal @80074590",
        "addu a2, zero, zero",
    ]
    return _meets(
        address,
        routine,
        ["lbu s4, 5(s3)", "nop"],
        [
            "lbu t0, 5(s3)",
            "addiu t1, zero, 0x18",
            "beq s4, t1, NEXT",
            "nop",
            "bne t0, t1, NEXT",
            "nop",
            *call("80055F48", 0),
            "sb zero, 0x146(s3)",
            *call("80053D90"),
            "addiu t0, zero, 0x17",
            "sb t0, 5(s3)",
            "addiu t0, zero, 1",
            "sb t0, 6(s3)",
            "sb zero, 7(s3)",
            "sb t0, 0x145(s3)",
            "sh zero, 0x58(s3)",
            "sh zero, 0x50(s3)",
            "jal @80055844",
            "nop",
            "beq v0, zero, WEAK",
            "lbu t0, 0x165(s3)",
            "lhu t1, 0x4a(s3)",
            "beq t0, zero, LOW",
            "addiu t2, zero, 0x400",
            "addiu t2, zero, 0x800",
            "LOW:",
            "subu t1, t1, t2",
            "sh t1, 0x4a(s3)",
            "WEAK:",
            *sound(0xF),
            *sound(0x25),
            *call("80054D14", 0x12, 4),
            "addu a0, s3, zero",
            "addiu a1, s3, 0x2c",
            "jal @800538E0",
            "addu a2, zero, zero",
        ],
    )


MEETS = {"bridge": ("BRIDGE_MET", _bridge_met), "drum": ("DRUM_MET", _drum_met)}
MENDS = 0x1000  # so far from Tomba a bridge has its boards again


def _met(machine, moved):
    name, makes = MEETS[machine.key]
    return lambda address: makes(address | 0x80000000, moved(globals()[name]) or 0x80100000)


def _drum(address, machine, moved, goods, first, exe):
    code, inner = _around(address, machine, moved, goods, first, exe)
    return code + _met(machine, moved)(address + len(code)), inner


def _bridge(address, machine, moved, goods, first, exe):
    """The bridge. In its own level what has fallen stays down."""
    high, low = _halves(guests.TOMBA)
    lines = [
        "lbu t0, 4(a0)",
        "addiu t1, zero, 1",
        "bne t0, t1, WHOLE",
        f"lui t0, {high:#x}",
        f"addiu t0, t0, {low}",
        *(
            line
            for field in (0x2E, 0x36)
            for line in (
                f"lh t1, {field:#x}(t0)",
                f"lh t2, {field:#x}(a0)",
                "nop",
                "subu t1, t1, t2",
                f"addiu t1, t1, {MENDS}",
                f"sltiu t1, t1, {2 * MENDS}",
                "beq t1, zero, MEND",
                "nop",
            )
        ),
        "beq zero, zero, WHOLE",
        "nop",
        "MEND:",
        "lbu t0, 8(a0)",
        "addu t1, a0, zero",
        "BOARD:",
        "beq t0, zero, WHOLE",
        "addiu t0, t0, -1",
        "lw t2, 0xc0(t1)",
        "addiu t1, t1, 4",
        "lbu t3, 0x3e(t2)",
        "addiu t4, zero, 0x20",
        "beq t3, zero, BOARD",
        "nop",
        "sh t4, 2(t2)",
        "sh zero, 8(t2)",
        "sh zero, 0x3a(t2)",
        "sb zero, 0x3e(t2)",
        "beq zero, zero, BOARD",
        "sb zero, 0x3f(t2)",
        "WHOLE:",
    ]
    code, inner = _before(lines, address, machine, moved, goods, first, exe)
    return code + _met(machine, moved)(address + len(code)), inner


BEFORE = {
    "bridge": _bridge,
    "drum": _drum,
    "flame": _flame,
    "ball": _ball,
    "geyser": _geyser,
    "crab": _swims,
    "sea_pig": _swims,
    "lava_blob": _capper,
    "koma_mine": _shoots("FLAME_DRAWN", "FLAMES", 8, _hovers),
    "toradako": _shoots("OIL_DRAWN", "OIL", 16, _around),
}


def _holds_at(exe):
    """Where Tomba keeps what he hangs on: the Japanese release has it elsewhere. CLIMBS_IT reads it first of all words that far in."""
    at = CLIMBS_IT - struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0] + placement.EXE_TEXT
    words = struct.unpack_from("<64I", exe, at)
    return next(word & 0xFFFF for word in words if word >> 26 == 35 and 0x100 <= word & 0xFFFF < 0x200)


def _climbs(exe, address, reached):
    """The resident routine CLIMBS_IT for `address`: it accepts every area as the vine's own, and
    checks `reached`.
    """
    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    words, at = [], CLIMBS_IT - base + placement.EXE_TEXT
    while not words or words[-2:-1] != [0x03E00008]:
        words.append(struct.unpack_from("<I", exe, at + 4 * len(words))[0])
    asks = words.index(0x0C000000 | VINE_REACHED >> 2 & 0x3FFFFFF)
    skips = next(
        n
        for n, word in enumerate(words[:asks])
        if word >> 26 == 5 and not word >> 16 & 31 and n + 1 + (word & 0xFFFF) == asks - 2
    )
    words[skips], words[asks - 2] = 0x10000000 | words[skips] & 0xFFFF, 0
    words[asks] = 0x0C000000 | reached >> 2 & 0x3FFFFFF
    inside = range(CLIMBS_IT, CLIMBS_IT + 4 * len(words), 4)
    for n, word in enumerate(words):
        if word >> 26 == 2 and (word & 0x3FFFFFF) << 2 | 0x80000000 in inside:
            words[n] = (
                0x08000000 | (((word & 0x3FFFFFF) << 2 | 0x80000000) - CLIMBS_IT + address) >> 2 & 0x3FFFFFF
            )
    return struct.pack(f"<{len(words)}I", *words)


def _ice_pig(address, _machine, moved, _goods, _first):
    """The same for the big ice pig. Its code has two fixed positions, chosen by its slot, and they
    are replaced with this one's position.
    """
    far = lambda register, to: [
        f"lui {register}, {_halves(to)[0]:#x}",
        f"addiu {register}, {register}, {_halves(to)[1]}",
    ]
    code = _assemble([*far("t9", moved(ICE_PIG)), "jr t9", "nop"], address)
    inner = {ICE_PIG_BEGINS: len(code), ANEMONE_SEEN: SEEN}
    code += _assemble(
        [
            "addiu sp, sp, -0x20",
            "sw ra, 0x10(sp)",
            "sw s0, 0x14(sp)",
            "sw s1, 0x18(sp)",
            "addu s0, a0, zero",
            "lbu s1, 3(s0)",
            *far("t0", moved(ICE_PIG_PLACES)),
            "lbu t1, 0x2a(s0)",
            "lhu t2, 0x2e(s0)",
            "sb t1, 0(t0)",
            "sh t2, 2(t0)",
            "lhu t1, 0x32(s0)",
            "lhu t2, 0x36(s0)",
            "sh t1, 4(t0)",
            "sh t2, 6(t0)",
            "lhu t1, 0x56(s0)",
            "sb zero, 3(s0)",
            "addiu t1, t1, 0x400",
            "srl t1, t1, 11",
            "andi t1, t1, 1",
            "sh t1, 10(t0)",
            *far("t9", moved(ICE_PIG_BEGINS)),
            "jalr ra, t9",
            "addu a0, s0, zero",
            "sb s1, 3(s0)",
            "lw ra, 0x10(sp)",
            "lw s0, 0x14(sp)",
            "lw s1, 0x18(sp)",
            "jr ra",
            "addiu sp, sp, 0x20",
        ],
        address + len(code),
    )
    inner[UPDATE_EVENT] = len(code)
    return code + _assemble(["jr ra", "addu v0, zero, zero"], address + len(code)), inner


def _turned(address, routine):
    """The platform's routine swings it, and Tomba on it, along the Z axis, the way the one path it hangs over runs. This
    swings it along whatever path it hangs over. Its base stands at 0x90, how far out it is at 0x96."""
    (high, low), t_high, t_low = _halves(routine), *_halves(guests.TOMBA)
    shift = lambda source, turn, at, base, add: [  # base + source * turn, into at
        "lh a0, 0x56(s0)",
        "nop",
        f"jal @{turn}",
        "nop",
        f"lh v1, {source}(sp)",
        "nop",
        "mult v0, v1",
        "mflo v1",
        "sra v1, v1, 12",
        *base,
        "nop",
        f"{add} v0, v0, v1",
        at,
    ]
    return _assemble(
        [
            "addiu sp, sp, -0x30",
            "sw ra, 0x10(sp)",
            "sw s0, 0x14(sp)",
            "sw s1, 0x18(sp)",
            "sw s2, 0x1c(sp)",
            "addu s0, a0, zero",
            f"lui s1, {t_high:#x}",
            f"addiu s1, s1, {t_low}",
            "lbu v0, 4(s0)",
            "addiu v1, zero, 1",
            "bne v0, v1, CALL",
            "lhu v0, 0x90(s0)",
            "lhu v1, 0x94(s0)",
            "sh v0, 0x2e(s0)",
            "lhu v0, 0x96(s0)",
            "nop",
            "addu v0, v0, v1",
            "sh v0, 0x36(s0)",
            "CALL:",
            "lhu s2, 0x36(s1)",
            f"lui t0, {high:#x}",
            f"addiu t0, t0, {low}",
            "jalr ra, t0",
            "addu a0, s0, zero",
            "lbu v0, 4(s0)",
            "addiu v1, zero, 1",
            "bne v0, v1, END",
            "lhu v0, 0x36(s0)",
            "lhu v1, 0x94(s0)",
            "nop",
            "subu v0, v0, v1",
            "sh v0, 0x96(s0)",
            "sh v0, 0x20(sp)",
            "lhu v0, 0x36(s1)",
            "sh s2, 0x36(s1)",
            "subu v0, v0, s2",
            "sh v0, 0x24(sp)",
            *shift(0x20, "80083F50", "sh v0, 0x2e(s0)", ["lhu v0, 0x90(s0)"], "addu"),
            *shift(0x20, "80083E80", "sh v0, 0x36(s0)", ["lhu v0, 0x94(s0)"], "subu"),
            *shift(0x24, "80083F50", "sh v0, 0x2e(s1)", ["lhu v0, 0x2e(s1)"], "addu"),
            *shift(0x24, "80083E80", "sh v0, 0x36(s1)", ["lhu v0, 0x36(s1)"], "subu"),
            "lbu v0, 1(s0)",
            "nop",
            "beq v0, zero, END",
            "nop",
            "jal @800517F8",
            "addu a0, s0, zero",
            "END:",
            "lw ra, 0x10(sp)",
            "lw s0, 0x14(sp)",
            "lw s1, 0x18(sp)",
            "lw s2, 0x1c(sp)",
            "jr ra",
            "addiu sp, sp, 0x30",
        ],
        address,
    )


def _hosts(overlay, machine):
    """The guest blocks whose package runs that machine's routine."""
    return [
        at
        for p in guests.packages(overlay)
        if p.kind < len(ALL)
        and (p.area, ALL[p.kind].routine) == (machine.area, machine.routine)
        and not guests.deaf(overlay, p)
        for at in _guest_blocks(p)
    ]


def there(overlay, machine):
    """Whether that level has been given the machine of another one."""
    return bool(_hosts(overlay, machine))


def settles(overlay, machine):
    """Whether a new guest of that kind needs a new package, because the existing ones have no free
    row.
    """
    kind = family(machine)
    return all(
        all(
            overlay[s + STUB + kind.flags]
            for s in range(at + kind.rows, at + kind.rows + _rows(kind) * SIZE, SIZE)
        )
        for at in _hosts(overlay, machine)
        if _family_of(overlay, at) == kind
    )


def add(overlay, exe, table, position, plane, machine, angle=0, chosen=Choice(), guest=None):
    """(overlay, MAIN.EXE, handler) with a new `machine` at `position` over the path `plane`. guest: (this area,
    the overlay of the machine's own level, its looks as for _settle) when it is not this level's."""
    out, exe, address = _put(overlay, exe, position[1], plane, machine, chosen, guest)
    first, alloc, group = machine.head
    record = bytearray(20)
    record[0], record[1], record[8] = first, alloc, group
    struct.pack_into("<h", record, 10, round(angle))
    out, exe = object_copy.copy_placement(
        out, exe, table, position, slot=slot_of(out, address), handler=address, record=bytes(record)
    )
    return out, exe, address


def _put(overlay, exe, height, plane, machine, chosen, guest):
    """(overlay, MAIN.EXE, handler) with a row for a machine, which no record names yet. The arguments are add's."""
    overlay = _swept(overlay)
    kind, spot = family(machine), None
    if guest:
        area, home, looks = guest
        hosts = lambda o: _hosts(o, machine)
        if settles(overlay, machine):
            overlay, exe = _settle(overlay, exe, area, machine, home, looks)
        out = bytearray(overlay)
        places = hosts(out)
    else:
        out = new_npc._editable_overlay(overlay)
        used = new_npc.used_blocks(out)
        places = [new_npc.BLOCKS_AT + block * new_npc.BLOCK for block in used]
    for at in places:
        if _family_of(out, at) == kind:
            spot = next(
                (
                    s
                    for s in range(at + kind.rows, at + kind.rows + _rows(kind) * SIZE, SIZE)
                    if not out[s + STUB + kind.flags]
                ),
                None,
            )
            if spot is not None:
                _renew(out, at, kind)
                break
    if spot is None:
        free = next((n for n in range(new_npc.MAX_NPCS) if n not in used), None)
        if free is None:
            raise ValueError(
                _tr(
                    "There is no space for another one in this area. Its signposts, new NPCs, "
                    "doors, warp posts and props share it."
                )
            )
        at = new_npc.BLOCKS_AT + free * new_npc.BLOCK
        out[at : at + new_npc.BLOCK] = bytes(new_npc.BLOCK)
        _renew(out, at, kind)
        out[at + MARK_AT : at + MARK_AT + 8] = MARK + kind.letter
        spot = at + kind.rows
    from psx import mips

    address, block = new_npc.BASE + spot, new_npc.BASE + at
    high, low = _halves(address + STUB)
    stub = [
        mips.assemble(line, address + 4 * n)
        for n, line in enumerate((f"lui t0, {high:#x}", f"j {block:#x}", f"addiu t0, t0, {low}"))
    ]
    out[spot : spot + SIZE] = struct.pack("<3I", *stub) + _pack(
        guest[1] if guest and kind is MOVES else out, machine, height, plane, chosen, _home(out, at)
    )
    return bytes(out), exe, address


def outdated(overlay):
    """The Machines in this level whose code is of an earlier version and incomplete (guests.deaf)."""
    return list(dict.fromkeys(machine for _package, rows in _placed(overlay) for machine, *_rest in rows))


def _placed(overlay, current=False):
    """[(package, [(machine, handler, choice, plane)])] of the outdated packages; `current`: of the others too."""
    found = []
    for package in guests.packages(overlay):
        if package.kind >= len(ALL) or not (current or guests.deaf(overlay, package)):
            continue
        rows = []
        for block in _guest_blocks(package):
            kind = _family_of(overlay, block)
            for spot in range(block + kind.rows, block + kind.rows + _rows(kind) * SIZE, SIZE) if kind else ():
                handler = new_npc.BASE + spot
                machine = read(overlay, handler)
                if machine is not None:
                    row = kind.row.unpack_from(overlay, spot + STUB)
                    rows.append((machine, handler, choice(overlay, handler), row[3 if kind.row is ROW else 5]))
        found.append((package, rows))
    return found


def renew(overlay, exe, guest):
    """(overlay, MAIN.EXE) with today's code for everything `outdated` finds, where it stands and as it was set up.
    guest(machine): what add gets as `guest`."""
    try:
        return _renewed(overlay, exe, guest, False)
    except ValueError:  # the free memory may be in pieces that are too small: lay everything out again
        return _renewed(overlay, exe, guest, True)


def _renewed(overlay, exe, guest, current):
    packages = sorted(_placed(overlay, current), key=lambda one: one[0].start - one[0].end)
    out, rows = bytearray(overlay), [row for _package, rows in packages for row in rows]
    placed = {}
    for record in (r for table in placement.find_tables(overlay) for r in table):
        placed.setdefault(record.handler, []).append(record)
    for _machine, handler, _chosen, _plane in rows:
        clear(out, handler)
    out = bytes(out)
    for machine, handler, chosen, plane in rows:
        records = placed.get(handler, ())
        if not records:
            continue
        out, exe, address = _put(out, exe, records[0].y, plane, machine, chosen, guest(machine))
        out = bytearray(out)
        for record in records:
            out[record.offset + 9] = slot_of(out, address)
            struct.pack_into("<I", out, record.offset + 16, address)
        out = bytes(out)
    return out, exe


def change(overlay, handler, plane, height, machine, chosen):
    """The overlay with that machine's row made again; `machine` is of the same family. The routine
    uses the slot from the row, not from its record.
    """
    out, (at, kind) = bytearray(overlay), _find(overlay, handler)
    home = _home(overlay, block_of(overlay, handler) - new_npc.BASE)
    slot = overlay[at + 5] if home and kind.row is ROW else None
    out[at : at + kind.row.size] = _pack(overlay, machine, height, plane, chosen, home, slot)
    if kind is not MOVED:
        _renew(out, block_of(overlay, handler) - new_npc.BASE, kind)
    return bytes(out)


def clear(out, handler):
    """Empty that machine's row in the bytearray `out`; the block too when it was the last."""
    found = _find(out, handler)
    if found is None:
        return
    (at, kind), block = found, block_of(out, handler) - new_npc.BASE
    out[at - STUB : at - STUB + SIZE] = bytes(SIZE)
    package = _package(out, block)
    if package:
        if _empty(out, package):
            guests.dismiss(out, package.number)
    elif not any(out[block + kind.rows : block + kind.rows + _rows(kind) * SIZE]):
        out[block : block + new_npc.BLOCK] = bytes(new_npc.BLOCK)


def _empty(overlay, package):
    """Whether no machine is left in that package. Behind its blocks is more code, which is no block."""
    kinds = [(s, kind) for s in _guest_blocks(package) if (kind := _family_of(overlay, s))]
    return bool(kinds) and not any(any(overlay[s + k.rows : s + k.rows + _rows(k) * SIZE]) for s, k in kinds)


def _swept(overlay):
    """The overlay without the empty packages that earlier versions left when the last machine was deleted."""
    out = bytearray(overlay)
    for package in reversed(guests.packages(overlay)):
        if package.kind < len(ALL) and _empty(out, package):
            guests.dismiss(out, package.number)
    return bytes(out)


def refresh(overlay, instances, plane_of):
    """The overlay with the current row of every machine."""
    for instance in instances:
        record = instance.placement
        if instance.machine is not None and record is not None and read(overlay, record.handler) is not None:
            overlay = change(
                overlay, record.handler, plane_of(record.position), record.position[1], *instance.machine
            )
    return overlay


def renumber(overlay, first):
    """The overlay with its hidden pickups on save bits of their own, from `first` up; and the next free one."""
    out = bytearray(overlay)
    for handler in (*_all(overlay, SUMMIT), *_all(overlay, THINGS)):
        if choice(overlay, handler).gift:
            struct.pack_into("<h", out, _find(overlay, handler)[0] + 6, first)
            first += 1
    return bytes(out), first


def _all(overlay, wanted):
    """The handlers of every row in the blocks of that Family."""
    for at in _blocks(overlay):
        if at + new_npc.BLOCK <= len(overlay) and _family_of(overlay, at) == wanted:
            spots = (
                new_npc.BASE + s
                for s in range(at + wanted.rows, at + wanted.rows + _rows(wanted) * SIZE, SIZE)
            )
            yield from (handler for handler in spots if _find(overlay, handler))


def gifts(overlay):
    """The save bits of the pickups this overlay's blocks hold."""
    return {
        gift[1]
        for handler in (*_all(overlay, SUMMIT), *_all(overlay, THINGS))
        if (gift := choice(overlay, handler).gift)
    }
