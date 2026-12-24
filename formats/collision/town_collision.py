"""Town collision: the planes Coal Mining Town and Circus Village keep in
their overlays.

FUN_80048d3c gives areas 2, 3, 7, 0x14 and 0x15 no SCLD. A02 and A07 keep
their ground in the overlay instead - one dataset for the streets and one
or two for the rooms - each in three blocks:

    list stream   u16 plane indices, a 0xFFFF after each cell's run
    grid          64 x 64 u16, one per 512-unit cell: where its run starts
                  in the stream, 0xFFFF for an empty cell
    planes        48 bytes each
        +0   u32  the plane's name, a C string in the overlay: kabe (wall),
                  doa (door), yuka/uka (floor), hasigo (ladder), ...
        +4   u32  flags
        +8   i16  normal x, y, z, 4096 to 1
        +14  i16  d, with normal . p + d * 4096 = 0
        +16  i16  four corners (x, z)
        +32  i16  four edge normals (x, z)

Every plane in both towns is level: a wall is a floor's edge whose normal
says which side is solid. A dataset is found by shape - a pointer triple
(stream, grid, planes) with the planes exactly 0x2000 past the grid - and
checked against decomp/town collision (725 planes over 5 datasets).
"""
import struct
from dataclasses import dataclass

from game import game_build

OVERLAY_BASE = 0x80108F9C
GRID = 64
CELL = 512
GRID_BYTES = GRID * GRID * 2
PLANE_SIZE = 48
EMPTY = 0xFFFF
ONE = 4096
MAX_STREAM = 0x4000
NAME_LIMIT = 24
# In front of collision formats/collision/town_edit.py wrote: where it may be, and the pointer triples.
TAG = b"T2TOWNCOLLISION1"
TAG_SIZE = 64

# US retail's; another build's while it is open (game/game_build.py).
_BUILD = game_build.Addresses(globals(), main=("OVERLAY_BASE",))

KINDS = (("kabe", "wall"), ("doa", "door"), ("yuka", "floor"),
         ("uka", "floor"), ("hasigo", "ladder"), ("ami", "net"),
         ("camera", "camera"), ("asi", "foothold"), ("ball", "ball"))


@dataclass
class Plane:
    index: int
    address: int
    name: str
    flags: int
    normal: tuple
    d: int
    corners: tuple
    edges: tuple

    def height(self, x, z):
        nx, ny, nz = self.normal
        if not ny:
            return float(-self.d)
        return -(nx * x + nz * z + self.d * ONE) / ny

    def outline(self):
        """The four corners, in the game's axes."""
        return [(x, self.height(x, z), z) for x, z in self.corners]

    @property
    def kind(self):
        name = self.name.lower()
        for prefix, kind in KINDS:
            if name.startswith(prefix):
                return kind
        return "other"


@dataclass
class Dataset:
    stream: int
    grid: int
    at: int
    planes: list


def _string(data, address):
    at = address - OVERLAY_BASE
    if not 0 <= at < len(data):
        return ""
    end = data.find(b"\0", at, at + NAME_LIMIT)
    raw = data[at:end if end >= 0 else at]
    return raw.decode("ascii") if all(32 <= b < 127 for b in raw) else ""


def _plane(data, address, index):
    at = address - OVERLAY_BASE
    name_at, flags, nx, ny, nz, d = struct.unpack_from("<IIhhhh", data, at)
    if not 3900 < (nx * nx + ny * ny + nz * nz) ** 0.5 < 4300:
        return None
    corners = struct.unpack_from("<8h", data, at + 16)
    edges = struct.unpack_from("<8h", data, at + 32)
    return Plane(index, address, _string(data, name_at), flags, (nx, ny, nz),
                 d, tuple(zip(corners[0::2], corners[1::2])),
                 tuple(zip(edges[0::2], edges[1::2])))


def room_dataset(area, room):
    """The dataset the game collides with in room `room` (src_Interior), from
    the code that picks the pointer triple (A02 0x801258F4, A07's twin):
    streets while outside, Coal Mining Town's room 7 on its own, every other
    room in the one interiors set."""
    return 2 if area == 2 and room == 7 else 1


@dataclass
class Tag:
    start: int              # overlay offsets of the room the disc's collision had
    end: int
    window: tuple           # and of what is in the free window, (0, 0) for nothing
    triples: list           # offsets of the pointer triples
    counts: list            # planes in each set


def tag(end, window, triples, sets):
    counts = [len(shapes) for shapes in sets] + [0] * (3 - len(sets))
    places = list(triples) + [0] * (3 - len(triples))
    return (TAG + struct.pack("<7I3H", end, *window, len(triples), *places, *counts)).ljust(TAG_SIZE, b"\0")


def tagged(data):
    """The Tag of an overlay whose collision was edited, or None."""
    at = data.find(TAG)
    if at < 0 or at + TAG_SIZE > len(data):
        return None
    end, low, high, count, *rest = struct.unpack_from("<7I3H", data, at + len(TAG))
    return Tag(at, end, (low, high), list(rest[:count]), list(rest[3:3 + count])) if 0 < count <= 3 else None


def window(data):
    """(start, end) overlay offsets of the free window's part that edited collision takes, or None."""
    found = tagged(data)
    return found.window if found and found.window[1] else None


def triple_at(data, dataset):
    """Overlay offset of a set's pointer triple."""
    return data.find(struct.pack("<3I", dataset.stream, dataset.grid, dataset.at))


def whole(data, dataset):
    """Whether every cell of a set's grid has a list."""
    at = dataset.grid - OVERLAY_BASE
    return EMPTY not in struct.unpack_from(f"<{GRID * GRID}H", data, at)


def find(data):
    """[Dataset] in an overlay's bytes, in the order the overlay holds them."""
    edited = tagged(data)
    if edited:
        out = []
        for at, count in zip(edited.triples, edited.counts):
            stream, grid, planes = struct.unpack_from("<3I", data, at)
            out.append(Dataset(stream, grid, planes, [_plane(data, planes + k * PLANE_SIZE, k) for k in range(count)]))
        return out
    base, end = OVERLAY_BASE, OVERLAY_BASE + len(data)
    count = len(data) // 4
    words = struct.unpack_from(f"<{count}I", data)
    seen, out = set(), []
    for n in range(count - 2):
        stream, grid, planes = words[n], words[n + 1], words[n + 2]
        if planes - grid != GRID_BYTES or not base <= stream < grid < end:
            continue
        span = grid - stream
        if span & 1 or span > MAX_STREAM or (stream, grid, planes) in seen:
            continue
        used = [i for i in struct.unpack_from(f"<{span // 2}H", data,
                                              stream - base) if i != EMPTY]
        if not used:
            continue
        total = max(used) + 1
        if planes + total * PLANE_SIZE > end:
            continue
        parsed = [_plane(data, planes + k * PLANE_SIZE, k) for k in range(total)]
        if any(p is None for p in parsed):
            continue
        seen.add((stream, grid, planes))
        out.append(Dataset(stream, grid, planes, parsed))
    return out
