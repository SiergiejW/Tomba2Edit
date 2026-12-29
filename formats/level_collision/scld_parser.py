"""SCLD (collision) parser.

Thanks to vervalkon (Tomba Club) for the table layout.

An SCLD holds the area's collision planes. Each is a grid of 64-unit square cells over the floor
plan, and the game finds the cell under an actor by division. The placement here follows MAIN.EXE:
f_LoadAreaPlaneDescriptor, f_ProjectActorOntoAreaPlane, f_FindAreaPlaneCollisionCell,
f_ComputeAreaPlaneCellCorrection.

    file:  u16 entry_count (N), then N + 1 u16 word offsets from the start of the file
           (x2 for bytes). The last one only marks the end of the last entry.

    entry header (0x14 bytes):
        xxx1, xxx2, yyy1, yyy2 : s16   the plane's two ends in the game's x and z. The low
                                       corner is where the cell grid starts
        unkn                   : s16   gradient, signed 2.14 fixed point:
                                           z = yyy1 + ((x - xxx1) * unkn >> 14)
                                       with x and z swapped when z is the longer axis
        ls, le                 : u8    the plane off each end, one-based; 0 is a wall
        ptr1..ptr4             : u16   word offsets from this entry's start

    data0  [header_end .. ptr1)   the column index: a (row_base, first cell) u16 pair per
                                  64-unit column, then an (FFFF, count) end mark. A plane
                                  with no width in x has one column and no end mark

    table1 [ptr1 .. ptr2)         the cells, 8 bytes: u16 flags, first, count, profile
        flags      bit 0 mirrors the cell in z, bit 1 in x, bit 2 swaps the axes, bit 3
                   picks the profile's second form. Bit 15: a step to a neighbouring cell;
                   bits 14 and 15: a step through table2
        first,
        count      this cell's run of table3 records
        profile    the plane's line across this cell, see cell_line()

    table2 [ptr2 .. ptr3)         junction records, 8 bytes, see scld_geometry.py

    table3 [ptr3 .. ptr4)         the surfaces in a cell, 8 bytes:
        u16 kind     what it is, see scld_geometry.py
        s16 pos      its height; the viewers show -pos
        s16 rise     how much it rises across the cell. The game tests an actor against
                     pos .. pos + max(rise, 0)
        u16 normal   which tail record it faces along

    tail   [ptr4 .. next entry)   normals, 3 signed bytes (x, y, z), 64 to the unit:
                                      yaw   = -atan2(z, x)
                                      pitch =  atan2(y, hypot(x, z))

A record stands at (SCLDEntry.trace()):

    x = min(xxx1, xxx2) + 64 * col + local x
    z = min(yyy1, yyy2) + 64 * row + local z
    y = -record.pos

One SCLD can cover more ground than a single MDAT room.
"""

import math
import struct
from dataclasses import dataclass, field

# The side of one collision cell, in world units. The game divides by it
# with a shift, so it is a hard 64 everywhere.
CELL = 64

# table3 kind bits f_ResolveTerrainProbeHorizontalSurfaceBySideMask tests:
# a record with a side bit blocks an actor moving that way along the plane.
WALL_SIDES = 0x0C
WALL_EXIT = 0x40  # stands where the plane leaves the cell
WALL_SLOPE = 0x80  # a ramp, tested by its height across the cell


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _s16(b, o):
    return struct.unpack_from("<h", b, o)[0]


def cell_line(flags, profile):
    """Where the plane's line crosses one cell, as (local x, local z) in 0..63.

    A cell is stored in one orientation and mirrored by its flags, so the line is worked out there
    and then turned back. There the profile is

        bit 3 set    z = lo + ((hi - lo) * x >> 6)
        bit 3 clear  z = hi * (x - lo) / (63 - lo)

    taken at the middle of its axis. f_ComputeAreaPlaneCellCorrection does the reverse: it subtracts
    this from a point's local z.
    """
    lo, hi = profile & 0xFF, profile >> 8
    along = CELL // 2
    if flags & 0x8:
        across = lo + (((hi - lo) * along) >> 6)
    elif lo ^ 0x3F:
        across = (hi * (along - lo)) // (lo ^ 0x3F)
    else:
        across = along
    across = max(0, min(0x3F, across))
    return _placed(flags, along, across)


def wall_foot(flags, profile, kind):
    """(local x, local z) a wall record stands at in its cell: where the
    plane's line enters the cell, or leaves it with WALL_EXIT - the point
    f_EvaluateTerrainHorizontalSurface pushes a blocked probe back to."""
    lo, hi = profile & 0xFF, profile >> 8
    if kind & WALL_EXIT:
        along, across = 0x3F, hi
    elif flags & 0x8:
        along, across = 0, lo
    else:
        along, across = lo, 0
    return _placed(flags, min(along, 0x3F), min(across, 0x3F))


def _placed(flags, along, across):
    """A canonical cell point turned into place by the cell's flags."""
    if flags & 0x4:
        along, across = across, along  # transposed cell
    if flags & 0x2:
        along ^= 0x3F  # mirrored in x
    if flags & 0x1:
        across ^= 0x3F  # mirrored in z
    return along, across


@dataclass
class PathPoint:
    kind: int
    pos: int
    elevation: int
    normal: int  # which tail record this surface faces along
    record_offset: int


@dataclass
class Cell:
    """One 64-unit square of a plane, and the records standing in it."""

    index: int  # which table1 record
    col: int  # column along x, from the start of the grid
    row: int  # row along z
    flags: int
    first: int  # first table3 record
    count: int
    profile: int
    x: int  # world x of the cell's low corner
    z: int  # world z of the cell's low corner

    @property
    def leaf(self):
        """Whether the cell holds surfaces itself. A cell with bit 15 set
        is a step to a neighbouring cell instead, and its `first`/`count`
        mean something else."""
        return not self.flags & 0x8000

    def point(self):
        """(x, z) of this cell's sample - where the plane's line crosses
        it."""
        dx, dz = cell_line(self.flags, self.profile)
        return self.x + dx, self.z + dz


@dataclass
class SCLDEntry:
    index: int
    base: int
    xxx1: int
    xxx2: int
    yyy1: int
    yyy2: int
    unkn: int
    ls: int
    le: int
    ptr1: int
    ptr2: int
    ptr3: int
    ptr4: int
    data0: list = field(default_factory=list)
    assets: list = field(default_factory=list)  # table1 raw 4-tuples
    objects: list = field(default_factory=list)  # table2 raw 8-tuples
    path: list = field(default_factory=list)  # PathPoint, in file order
    tail: bytes = b""

    @property
    def slope(self):
        """The plane's gradient across its shorter axis, as a fraction.
        `unkn` holds it in signed 2.14 fixed point."""
        return struct.unpack("<h", struct.pack("<H", self.unkn))[0] / 16384.0

    @property
    def heading(self):
        """Which way the plane runs, seen from above, in degrees: 0 along x,
        90 along z. Up to 180, as parallel planes run the same way. None
        for one that is a point."""
        dx, dz = self.xxx2 - self.xxx1, self.yyy2 - self.yyy1
        return math.degrees(math.atan2(dz, dx)) % 180.0 if dx or dz else None

    @property
    def origin(self):
        """(x, z) of the grid's low corner, the start of cell (0, 0)."""
        return min(self.xxx1, self.xxx2), min(self.yyy1, self.yyy2)

    @property
    def width(self):
        """Columns of cells, along x. A plane with no x span is still one
        cell wide - the game widens a degenerate axis by 64."""
        return (abs(self.xxx2 - self.xxx1) >> 6) + 1

    def columns(self):
        """data0 as one (row_base, first cell) pair per column.

        The pair gives the start of that column's cells: the cell holding row r is table1[first + r
        - row_base], valid until the next column's `first`. An (FFFF, count) end-stop closes the
        list and gives the last column its bound.
        """
        d0 = self.data0
        pairs = [(d0[k], d0[k + 1]) for k in range(0, len(d0) - 1, 2)]
        return pairs[: self.width]

    def cells(self):
        """Every cell of this plane, in table1 order."""
        d0 = self.data0
        pairs = [(d0[k], d0[k + 1]) for k in range(0, len(d0) - 1, 2)]
        x0, z0 = self.origin
        out = []
        for col in range(min(self.width, len(pairs))):
            base, first = pairs[col]
            if base == 0xFFFF:
                continue
            end = pairs[col + 1][1] if col + 1 < len(pairs) else len(self.assets)
            for k in range(max(0, min(end, len(self.assets)) - first)):
                flags, at, run, profile = self.assets[first + k]
                out.append(
                    Cell(
                        index=first + k,
                        col=col,
                        row=base + k,
                        flags=flags,
                        first=at,
                        count=run,
                        profile=profile,
                        x=x0 + CELL * col,
                        z=z0 + CELL * (base + k),
                    )
                )
        return out

    def placed(self):
        """(table3 record index, cell) for every record a cell claims, in
        record order.

        Cells that only step to a neighbour claim nothing, so a few
        records - about 4% of the disc - are left unplaced here; they are
        reached through table2, which is not decoded."""
        owner = {}
        for cell in self.cells():
            if not cell.leaf:
                continue
            for k in range(cell.count):
                r = cell.first + k
                if 0 <= r < len(self.path) and r not in owner:
                    owner[r] = cell
        return [(r, owner[r]) for r in sorted(owner)]

    def trace(self):
        """This entry's records as world (x, y, z), in record order.

        The viewers' axes, not the game's: the game's z is the viewers'
        x and vice versa, the same swap formats/level_geometry/mdat.py makes for room
        geometry (see gui/level/level_scene.view_position)."""
        return [self._point(self.path[r], cell) for r, cell in self.placed()]

    def records(self):
        """The table3 record index behind each point of trace()."""
        return [r for r, _cell in self.placed()]

    def walls(self):
        """Every wall record as a (bottom, top) pair in the viewers' axes:
        a kind with a WALL_SIDES bit and no WALL_SLOPE, standing at its
        wall_foot() from its height to its height plus its rise."""
        out = []
        for cell in self.cells():
            if not cell.leaf:
                continue
            for r in range(cell.first, min(cell.first + cell.count, len(self.path))):
                record = self.path[r]
                if not record.kind & WALL_SIDES or record.kind & WALL_SLOPE:
                    continue
                lx, lz = wall_foot(cell.flags, cell.profile, record.kind)
                gx, gz = cell.x + lx, cell.z + lz
                out.append(((gz, -record.pos, gx), (gz, -(record.pos + record.elevation), gx)))
        return out

    def _point(self, record, cell):
        gx, gz = cell.point()
        return gz, -record.pos, gx


@dataclass
class SCLDFile:
    entry_count: int
    pointers: list
    entries: list


def parse_scld(blob: bytes) -> SCLDFile:
    count = _u16(blob, 0)
    ptrs = [_u16(blob, 2 + 2 * i) for i in range(count + 1)]  # nothing points past the last entry
    starts = [p * 2 for p in ptrs[:count] if p]

    entries = []
    for i in range(count):
        base = ptrs[i] * 2
        next_base = min((s for s in starts if s > base), default=len(blob))
        if base == 0:
            continue

        xxx1, xxx2, yyy1, yyy2 = struct.unpack_from("<4h", blob, base)
        unkn = _u16(blob, base + 8)
        ls, le = blob[base + 10], blob[base + 11]
        rp1, rp2, rp3, rp4 = struct.unpack_from("<4H", blob, base + 12)
        p1, p2, p3, p4 = base + rp1 * 2, base + rp2 * 2, base + rp3 * 2, base + rp4 * 2

        entry = SCLDEntry(
            index=i,
            base=base,
            xxx1=xxx1,
            xxx2=xxx2,
            yyy1=yyy1,
            yyy2=yyy2,
            unkn=unkn,
            ls=ls,
            le=le,
            ptr1=p1,
            ptr2=p2,
            ptr3=p3,
            ptr4=p4,
        )

        header_end = base + 20
        entry.data0 = [_u16(blob, o) for o in range(header_end, p1, 2)]

        entry.assets = [struct.unpack_from("<4H", blob, o) for o in range(p1, p2, 8)]

        entry.objects = [struct.unpack_from("<4H", blob, o) for o in range(p2, p3, 8)]

        for o in range(p3, p4, 8):
            kind = _u16(blob, o)
            pos = _s16(blob, o + 2)
            elevation = _s16(blob, o + 4)
            normal = _u16(blob, o + 6)
            entry.path.append(PathPoint(kind, pos, elevation, normal, o))

        entry.tail = bytes(blob[p4:next_base])

        entries.append(entry)

    return SCLDFile(entry_count=count, pointers=ptrs, entries=entries)


def load_scld(dat_path: str, dat_start: int, offset: int, size: int) -> SCLDFile:
    with open(dat_path, "rb") as f:
        f.seek(dat_start + offset)
        blob = f.read(size)
    return parse_scld(blob)


def find_area_scld_location(idx_path: str, chunk_index: int):
    """Scan one AREA's SDAT pointer table in TOMBA2.IDX for its SCLD
    (id 7) entry - same chunk layout idx_parser.parse_idx_file() reads.
    Returns (dat_start, offset, size), or None if this area has no
    collision file."""
    chunk_size = 0x800
    with open(idx_path, "rb") as idx:
        idx.seek(chunk_index * chunk_size)
        _, _, dat_start, dat_end, pointer_amount = struct.unpack("<5I", idx.read(20))
        raw = idx.read(pointer_amount * 4)
    pointers = struct.unpack(f"<{pointer_amount}I", raw)
    entries = [(v >> 24, v & 0xFFFFFF) for v in pointers]
    # Slot 7 on every build but the demos (game/builds/game_build.py).
    from game.builds import game_build

    collision = game_build.slot(7)
    for i, (id_, offset) in enumerate(entries):
        if id_ == collision:
            next_offset = entries[i + 1][1] if i + 1 < len(entries) else dat_end - dat_start
            return dat_start, offset, next_offset - offset
    return None
