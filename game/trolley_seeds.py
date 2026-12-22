"""The trolley race's five Seeds of Strength (A03).

f_SpawnUncollectedTrolleySeeds reads five 32-byte records at US 0x8011BA48:
+4 a track node, +16/+20/+24 an offset in that node's frame. A seed stands
at node position + (node matrix * offset >> 12), per axis. Track nodes are
0x30 bytes from US 0x80111B48: x, y, z at +0, a 3x3 matrix at +0x10, and the
track ends before the node whose word at +0x24 is zero.
f_CollectNearbyTrolleySeeds only tests a seed while the trolley is on its
node, within 150 units. Every build is translated through game_build.
"""
import struct

import numpy as np

from game import game_build
from gui.i18n import tr as _tr

IMAGE = "A03"
TABLE = 0x8011BA48
TRACK = 0x80111B48
COUNT, RECORD, NODE = 5, 32, 0x30
REACH = 150
SEARCH = 3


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
    length = np.maximum((span ** 2).sum(axis=1), 1e-9)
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
    best = min((_error(track, node, offset, target), sum(map(abs, offset)), offset)
               for offset in (tuple(int(v) for v in guess + (dx, dy, dz))
                              for dx in steps for dy in steps for dz in steps))
    return node, best[2]


def _error(track, node, offset, target):
    return sum(abs(a - b) for a, b in zip(position(track, node, offset), target))


def write(overlay, seeds):
    """`overlay` with the five (node, offset) records written."""
    out = bytearray(overlay)
    at = table_offset()
    for n, (node, offset) in enumerate(seeds):
        struct.pack_into('<i', out, at + n * RECORD + 4, node)
        struct.pack_into('<3i', out, at + n * RECORD + 16, *offset)
    read(out)
    return bytes(out)
