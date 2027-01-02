"""Which parts of a level the game uses while time is stopped.

Time stops in the last pig's hub (A09). Its door leads to the Pipe Area, whose four doors lead
to the other levels (f_RunEvilPigGateUnlockIntroduction sets src_UnlockedDoors | 0x1E). In the
Water Temple it leads to one of the four maps. Of the maps with enemies, only that one's
placement table leaves them out, and two blocks (FUN_A08__80124a94) close its ways to the other
two maps below. The upper way, to arrival 13, has no test of its own; nobody has tried it. In the
Kujara summit two blocks (FUN_A05__80129624) stand in front of the washing shed's door and the
one below.
"""

from game.objects import warps

ENTRANCES = {1: 32, 5: 8, 6: 14, 7: 2, 8: 20}  # area -> the arrival its door leads to
UNLOCKED_DOORS, HUB_DOORS = 0x16B, 0x1E  # src_UnlockedDoors from src_CurrentArea; the hub's four bits
TABLES = {5: (0,), 8: (2,)}  # area -> the placement tables in use, where not all are
PARTS = {5: (0,), 8: (1,)}  # area -> the parts of the Area view in use
PART_COUNT = {5: 2, 8: 4}
ROOMS = {8: (7, 9)}  # area -> the interiors its doors still lead to


def record_used(area, table):
    return area not in TABLES or table in TABLES[area]


def arrival_used(area, arrival):
    if area == 5 and arrival == 4:  # out of the washing shed
        return False
    return record_used(area, warps.placement_table(area, arrival))


def part_used(area, part, count):
    return PART_COUNT.get(area) != count or part is None or part in PARTS[area]


def room_used(area, room):
    """`room` is the game's own number, src_Interior."""
    return area not in ROOMS or room in ROOMS[area]
