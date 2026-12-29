"""The trolley race's five Seeds of Strength (A03).

f_SpawnUncollectedTrolleySeeds reads five 32-byte records at US 0x8011BA48: a track node at +4 and
an offset in that node's frame at +16/+20/+24. A seed stands at node position + (node matrix *
offset >> 12), per axis. Track nodes are 0x30 bytes from US 0x80111B48: x, y, z at +0 and a 3x3
matrix at +0x10. The track ends before the node whose word at +0x24 is zero.

f_CollectNearbyTrolleySeeds only tests a seed in the first two frames the trolley is on its node,
within 150 units of Tomba (600 in a jump), and never before the start line. A seed moved away from
its node would be missed, so `write` makes the game test the real distance all the way.
"""

import struct

import numpy as np

from game.builds import game_build
from gui.i18n import tr as _tr
from psx import mips

IMAGE = "A03"
TABLE = 0x8011BA48
TRACK = 0x80111B48
COUNT, RECORD, NODE = 5, 32, 0x30
REACH = 150
SEARCH = 3
ORIGINAL = (
    (42, (-300, -260, 0)),
    (200, (300, -260, 0)),
    (310, (0, -9360, 0)),
    (515, (0, -8520, 0)),
    (703, (-400, -100, 0)),
)
NEAR = 24  # nodes in both directions; at larger distances the squared distance could overflow
# f_CollectNearbyTrolleySeeds, from where Tomba's place is on the stack to the square root.
TEST, ROOT = 0x8010B978, 0x8010BAA0
CLOSE = 0x8010BAC0  # slti: the reach
FORGET = 0x8010BB58  # clears a seed's taken flag, because the slot of its actor is already used by another one
NEXT, AGAIN, DONE = 0x8010BB5C, 0x8010BB64, 0x8010BB6C  # the next seed, the loop's branch, no more seeds
LAST = 0x8010BB90  # sw of the node last frame; the frames on it are counted 12 bytes on
START = 0x8010B498  # before the start line: skip, otherwise continue with the test
# The game moves Tomba back to the start of his node and compares there. This version uses the
# seed's distance from his path once he is within one frame of it, and the plain distance during a
# jump over a steep track. The values are halved, so that the squares fit.
FINDS = f"""
STATE
addu s1,zero,zero
andi v0,v0,0x8200
bne v0,zero,{DONE:#x}
nop
TRACK
addiu s5,zero,1
TABLE
loop:
lw v1,4(s0)
lw a0,0(s0)
sll v0,v1,1
addu v0,v0,v1
sll v0,v0,4
beq a0,zero,{NEXT:#x}
addu v0,v0,s6
subu v0,v0,s3
addiu v0,v0,{NEAR * NODE}
sltiu v0,v0,{2 * NEAR * NODE + 1}
beq v0,zero,{NEXT:#x}
lh t0,0x2c(a0)
lh t1,0x2e(a0)
lh t2,0x30(a0)
lh t3,0x10(sp)
lh t4,0x12(sp)
lh t5,0x14(sp)
subu t0,t0,t3
subu t1,t1,t4
subu t2,t2,t5
sra t0,t0,1
sra t1,t1,1
sra t2,t2,1
lh t3,0x14(s3)
lh t4,0x1a(s3)
lh t5,0x20(s3)
mult t0,t3
mflo a1
lh v1,0xc(s2)
lbu v0,0x12(s2)
mult t1,t4
mflo a2
sra v1,v1,5
addu a1,a1,a2
mult t2,t5
andi v0,v0,1
mflo a2
addu a1,a1,a2
bne v0,zero,GROUND
sra a1,a1,12
addu a1,zero,zero
ground:
addu v0,a1,v1
sll v1,v1,1
sltu v0,v0,v1
beq v0,zero,{NEXT:#x}
nop
mult t0,t0
mflo a0
nop
nop
mult t1,t1
mflo a2
addu a0,a0,a2
nop
mult t2,t2
mflo a2
addu a0,a0,a2
nop
mult a1,a1
mflo a2
subu a0,a0,a2
bgez a0,{ROOT:#x}
nop
addu a0,zero,zero
"""


def _where(address):
    there = game_build.overlay_offset(IMAGE, address)
    if there is None:
        raise ValueError(_tr('This build has no trolley seed table.'))
    return there


def table_offset():
    return _where(TABLE)


def nodes(overlay):
    """[(position, 3x3 matrix)] in game units, matrix scaled by 4096."""
    start, end = _where(TRACK), table_offset()
    out = []
    for at in range(start, end - NODE + 1, NODE):
        if not struct.unpack_from('<i', overlay, at + 0x24)[0]:
            break
        values = struct.unpack_from('<3h', overlay, at)
        matrix = struct.unpack_from('<9h', overlay, at + 0x10)
        out.append((values, (matrix[0:3], matrix[3:6], matrix[6:9])))
    if not out:
        raise ValueError(_tr('Unrecognized trolley track.'))
    return out


def read(overlay):
    """[(node, (x, y, z) offset)] for the five seeds."""
    at = table_offset()
    seeds = []
    for n in range(COUNT):
        record = struct.unpack_from('<8i', overlay, at + n * RECORD)
        if any(record[i] for i in (0, 2, 3, 7)):
            raise ValueError(_tr('Unrecognized trolley seed table.'))
        seeds.append((record[1], record[4:7]))
    return seeds


def position(track, node, offset):
    """Where the game puts a seed: its own integer arithmetic."""
    origin, matrix = track[node]
    out = []
    for axis in range(3):
        value = origin[axis]
        for k in range(3):
            value += _short((matrix[axis][k] * offset[k]) >> 12)
        out.append(_short(value))
    return tuple(out)


def _short(value):
    return (value + 0x8000) % 0x10000 - 0x8000


def nearest_node(track, point):
    """The node whose segment to the next passes closest to `point`:
    the trolley is on that node there."""
    p = np.asarray(point, dtype=float)
    starts = np.array([n[0] for n in track], dtype=float)
    ends = np.vstack([starts[1:], starts[-1:]])
    span = ends - starts
    length = np.maximum((span**2).sum(axis=1), 1e-9)
    t = np.clip(((p - starts) * span).sum(axis=1) / length, 0.0, 1.0)
    distance = ((starts + span * t[:, None] - p) ** 2).sum(axis=1)
    return int(np.argmin(distance))


def solve(track, point, node=None):
    """(node, offset) putting a seed at `point`, exact where it can be."""
    if node is None:
        node = nearest_node(track, point)
    origin, matrix = track[node]
    m = np.asarray(matrix, dtype=float) / 4096.0
    # Each of the three shifts rounds down, about 1.5 units per axis.
    want = np.asarray(point, dtype=float) - np.asarray(origin, dtype=float) + 1.5
    guess = np.rint(np.linalg.solve(m, want)).astype(int)
    target = tuple(int(round(v)) for v in point)
    steps = range(-SEARCH, SEARCH + 1)
    best = min(
        (_error(track, node, offset, target), sum(map(abs, offset)), offset)
        for offset in (
            tuple(int(v) for v in guess + (dx, dy, dz)) for dx in steps for dy in steps for dz in steps
        )
    )
    return node, best[2]


def _error(track, node, offset, target):
    return sum(abs(a - b) for a, b in zip(position(track, node, offset), target))


def _tests(overlay):
    """[(address, the game's words, ours)]; both keep the build's own addresses."""
    size = (ROOT - TEST) // 4
    words = struct.unpack_from(f'<{size}I', overlay, _where(TEST))
    lines = [line for line in FINDS.split('\n') if line]
    place = lines.index('TRACK')
    ours_now = words[1] == 0x00008821
    track = words[place : place + 2] if ours_now else words[41:43]
    table = words[place + 3 : place + 5] if ours_now else words[44:46]
    if [w >> 16 for w in (*track, *table)] != [0x3C02, 0x2456, 0x3C02, 0x2450]:
        raise ValueError(_tr('Unrecognized trolley seed table.'))
    high, last = (w & 0xFFFF for w in struct.unpack_from('<2I', overlay, _where(LAST - 4)))
    count = last + 12
    state = words[0] if ours_now else words[29]  # lh v0 of Tomba's state, nearer in Japan's
    ours, loop = [], None
    for line in lines:
        at = TEST + 4 * len(ours)
        if line in ('TRACK', 'TABLE'):
            ours += track if line == 'TRACK' else table
        elif line == 'STATE':
            ours.append(state)
        elif line == 'loop:':
            loop = at
        elif line == 'ground:':
            continue
        else:
            ours.append(mips.assemble(line.replace('GROUND', hex(at + 12)), at))
    assert len(ours) <= size
    ours += [0] * (size - len(ours))
    back = lambda axis: (0x86630000 | axis, 0x8642000A, 0, 0x00620018)
    game = (
        *back(0x14),
        0x00003812,
        0x00071303,
        0x00822023,
        0xA7A40010,
        *back(0x1A),
        0x00003812,
        0x00071303,
        0x00A22823,
        0xA7A50012,
        *back(0x20),
        0x3C020000 | high,
        0x8C420000 | last,
        0x00003812,
        0x00071B03,
        0x00C33023,
        0x10530003,
        0xA7A60014,
        0x3C020000 | high,
        0xAC400000 | count,
        state,
        0,
        0x30428200,
        0x1440005C,
        0x3C030000 | high,
        0x8C620000 | count,
        0,
        0x24420001,
        0xAC620000 | count,
        0x28420003,
        0x10400055,
        0x00008821,
        *track,
        0x24150001,
        *table,
        0x8E030004,
        0x8E040000,
        0x00031040,
        0x00431021,
        0x00021100,
        0x10800045,
        0x00561021,
        0x14530042,
        0,
        0x8482002C,
        0x87A30010,
        0,
        0x00431023,
        0x00420018,
        0x8482002E,
        0x87A30012,
        0x00003012,
        0x00431023,
        0,
        0x00420018,
        0x87A30014,
        0x84820030,
        0x00002812,
        0x00431023,
        0,
        0x00420018,
        0x00C52021,
        0x00001812,
    )
    return (
        (TEST, game, tuple(ours)),
        (ROOT + 4, (0x00832021,), (0,)),
        (CLOSE, (0x28420096,), (0x2842004B,)),
        (FORGET, (0xAE00001C,), (0,)),
        (AGAIN, (0x1440FFB2,), (mips.assemble(f'bne v0,zero,{loop:#x}', AGAIN),)),
        (START, (0x10400050,), (0x10400023,)),
    )


def _patch_test(out, moved):
    for address, game, ours in _tests(out):
        at = _where(address)
        found = struct.unpack_from(f'<{len(game)}I', out, at)
        if found not in (game, ours):
            raise ValueError(_tr('Unrecognized trolley seed table.'))
        struct.pack_into(f'<{len(game)}I', out, at, *(ours if moved else game))


def refresh(overlay):
    """`overlay` with a test that finds its moved seeds, for one saved without."""
    return write(overlay, read(overlay))


def write(overlay, seeds):
    """`overlay` with the five (node, offset) records written, and the game
    testing for them wherever they are. With all five at home it is the game's own."""
    out = bytearray(overlay)
    seeds, track = list(seeds), nodes(overlay)
    for n, (node, offset) in enumerate(seeds):
        if (node, tuple(offset)) != ORIGINAL[n]:
            at = position(track, node, offset)
            if abs(nearest_node(track, at) - node) > NEAR:
                seeds[n] = solve(track, at)
    _patch_test(out, tuple((node, tuple(offset)) for node, offset in seeds) != ORIGINAL)
    at = table_offset()
    for n, (node, offset) in enumerate(seeds):
        struct.pack_into('<i', out, at + n * RECORD + 4, node)
        struct.pack_into('<3i', out, at + n * RECORD + 16, *offset)
    read(out)
    return bytes(out)
