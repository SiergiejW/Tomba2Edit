"""File ids and code addresses of US retail. When another release is open they change to its own, so
read them as addresses.NAME and never import one by itself."""

from game.builds import game_build

# SDAT ids that are always the same thing in an area, whatever build.
ROOM_ID = 8
BACKGROUND_ID = 11
ASSET_PACK_ID = 12

# The sprite banks a simulated actor can draw from - see
# gui/level/drawing/pickup_sprites.py.
RESIDENT_SPRITES = 0
AREA_SPRITES = 10
FOREST_GHOST_ROCK_CRAB = 0x8012EF54
SIGNPOST = 0x80073CD8
TOWN_WALK = 0x801122A4
A08_DOORS, LOCKED_DOOR = 0x8011F16C, 0x8011FE54

# US retail's; another build's while it is open (game/builds/game_build.py).
_BUILD = game_build.Addresses(
    globals(),
    main=("SIGNPOST",),
    overlay={"FOREST_GHOST_ROCK_CRAB": "A06", "TOWN_WALK": "A02", "A08_DOORS": "A08", "LOCKED_DOOR": "A06"},
    slots=("ROOM_ID", "BACKGROUND_ID", "ASSET_PACK_ID", "RESIDENT_SPRITES", "AREA_SPRITES"),
)
