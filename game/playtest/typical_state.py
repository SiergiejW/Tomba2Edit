"""Test run: roughly what a player has done and owns on first reaching a level.

The game stores no such thing, so this is an estimate to correct by hand. Events 1-55
are numbered in story order; the rest, and the items, are placed by the area whose code,
scripts or chests hand them out. Quest items that get used up again are left out."""

from game.playtest import test_state

# Each stage adds to the ones before it: (name, events finished, items gained, life, weapon, pants).
STAGES = (
    ('town', (), {}, 4, 0, 10),
    ('mine', (2, 3, 4, 5, 6, 8, 66, 67, 68), {3: 1, 92: 1, 96: 1}, 4, 3, 10),
    ('coal town', (9, 10, 11, 76), {4: 1, 93: 1}, 4, 4, 10),
    ('flame pig', (12, 13, 14, 15, 16, 17, 18, 73, 74, 75, 79, 80, 135), {6: 1, 23: 1}, 5, 6, 10),
    ('after flame pig', (19, 82), {18: 1, 70: 1, 11: 1}, 5, 6, 11),
    ('ranch', (83,), {7: 1}, 5, 7, 11),
    ('summit', (20, 21, 22, 23, 24, 102, 108), {15: 1, 47: 1}, 6, 7, 11),
    ('ice pig', (25, 26, 93, 118, 119, 120, 121, 122), {24: 1}, 6, 7, 11),
    ('Donglin', (27,), {19: 1, 5: 1}, 6, 5, 11),
    ('ghost pig', (28, 29, 30, 31, 32, 33, 35, 36, 94, 107, 125, 126), {1: 1, 16: 1, 25: 1}, 7, 1, 11),
    ('circus', (34,), {20: 1}, 7, 1, 11),
    ('earth pig', (37, 38, 39, 40, 124, 128), {26: 1}, 7, 1, 11),
    ('water temple', (41,), {21: 1, 12: 1}, 8, 1, 12),
    ('water pig', (42, 43, 44, 45, 46, 47, 131, 138), {17: 1, 27: 1}, 8, 1, 12),
    ('time stopped', (48,), {22: 1, 8: 1}, 8, 1, 12),
    ('last pig', (49, 50, 51, 52, 53, 54), {28: 1}, 8, 1, 12),
    ('outro', (55,), {}, 8, 1, 12),
)
# Overlay number -> stage on a first (cursed) visit, and once its evil pig is caught.
FIRST = {
    0: 'town',
    1: 'mine',
    2: 'coal town',
    3: 'after flame pig',
    4: 'ranch',
    5: 'summit',
    6: 'Donglin',
    7: 'circus',
    8: 'water temple',
    9: 'time stopped',
    10: 'flame pig',
    11: 'ice pig',
    12: 'ghost pig',
    13: 'earth pig',
    14: 'water pig',
    15: 'last pig',
    16: 'time stopped',
    17: 'time stopped',
    18: 'time stopped',
    19: 'time stopped',
    20: 'coal town',
    21: 'outro',
}
PURIFIED = {
    1: 'after flame pig',
    2: 'after flame pig',
    4: 'Donglin',
    5: 'Donglin',
    6: 'circus',
    7: 'water temple',
    8: 'time stopped',
}


def stage_for(area, version):
    """`version` as in LevelRun: 0 first visit, 1 purified, 2 time stopped."""
    if version == 2:
        return 'time stopped'
    return PURIFIED[area] if version == 1 and area in PURIFIED else FIRST.get(area, 'town')


def typical(area, version):
    items, events = dict(test_state.FRESH_ITEMS), set()
    stage = stage_for(area, version)
    for name, done, gained, life, weapon, pants in STAGES:
        events.update(done)
        items.update(gained)
        if name == stage:
            return test_state.State(items, events, 0, life, (weapon, pants, 0))
