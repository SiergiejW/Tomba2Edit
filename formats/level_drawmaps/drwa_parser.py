"""DRWA (drawmap) parser.

Thanks to vervalkon (Tomba Club), who worked the format out - this follows his description, and
formats/level_geometry/mdat.py reads the same bytes to build the level.

A DRWA is the start of an MDAT: a grid over the level seen from above, one u16 per cell. The rest of
the MDAT is the geometry.

    header (4 bytes):
        rows    : u16   cells along world Z. Rows come first, so the stride is the
                        second word
        columns : u16   cells along world X

    grid, u16 per cell, left to right and top to bottom:
        0xFFFF is empty. Anything else is a pointer in 4-byte units from the start of the
        DRWA, so the polygon group is at drwa_address + value * 4

    each group: u16 triangles, u16 quads, then 36-byte triangles and 44-byte quads

The groups follow the grid back to back in the order the cells are read, so the pointers give the
size of the geometry without the IDX. One cell has one group.

A cell is a square of 570-650 world units (1024 in AREA_07). cell_size() measures it from the
level's geometry.
"""

import struct
from dataclasses import dataclass, field
from gui.i18n import tr as _tr

EMPTY = 0xFFFF

HEADER = struct.Struct("<HH")
HEADER_SIZE = 4

# Pointers are stored in 4-byte units - vervalkon's "multiply by four".
POINTER_UNIT = 4

GROUP_HEADER = struct.Struct("<hh")
GROUP_HEADER_SIZE = 4
TRI_SIZE = 36
QUAD_SIZE = 44

# Offsets of a record's vertices, as (x, y, z) bytes from the start of the record. Same as in
# formats/level_geometry/mdat.py. The fields are not in ascending order.
TRI_VERTS = ((20, 18, 16), (22, 26, 24), (32, 30, 28))
QUAD_VERTS = ((36, 34, 32), (24, 22, 20), (26, 30, 28), (38, 42, 40))

# A grid larger than this is taken as proof the blob isn't a DRWA, well
# before an absurd width x height can be multiplied out into a read.
# The largest on the disc is AREA_07's 64x64.
MAX_CELLS = 1 << 16


class DRWAError(ValueError):
    """Raised when a blob doesn't read as a DRWA."""


@dataclass
class DRWAGroup:
    """One cell's polygon group and its position in the world."""

    index: int  # position in the pointer order, which is the same as the file order
    cell: int  # index into the grid
    col: int
    row: int
    pointer: int  # the u16 as stored
    offset: int  # pointer * 4 - bytes from the start of the DRWA
    tris: int
    quads: int
    size: int  # bytes, header and records together
    faces: list = field(default_factory=list)  # [[(x, y, z), ...], ...]

    @property
    def end(self):
        return self.offset + self.size

    @property
    def vertices(self):
        return [v for face in self.faces for v in face]

    @property
    def bounds(self):
        """(x0, x1, y0, y1, z0, z1), or None for an empty group."""
        verts = self.vertices
        if not verts:
            return None
        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        zs = [v[2] for v in verts]
        return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))

    @property
    def centre(self):
        """Mean of this group's vertices, or None if it has none."""
        verts = self.vertices
        if not verts:
            return None
        n = len(verts)
        return (sum(v[0] for v in verts) / n, sum(v[1] for v in verts) / n, sum(v[2] for v in verts) / n)


@dataclass
class DRWAFile:
    width: int
    height: int
    address: int  # where the DRWA starts in the DAT
    cells: tuple = ()  # the raw u16s, in reading order
    groups: list = field(default_factory=list)  # in pointer order
    strays: list = field(default_factory=list)  # (cell, value) that aren't pointers
    declared_size: int = 0  # what the IDX gives this entry
    extent: int = 0  # end of the last group

    @property
    def cell_count(self):
        return self.width * self.height

    @property
    def map_size(self):
        return self.cell_count * 2

    @property
    def header_end(self):
        return HEADER_SIZE + self.map_size

    @property
    def data_start(self):
        """The first offset after the grid, rounded up to 4, because pointers are in 4-byte units.
        The first group of every level on the disc starts here.
        """
        return (self.header_end + POINTER_UNIT - 1) // POINTER_UNIT * POINTER_UNIT

    @property
    def padding(self):
        """Bytes of alignment between the grid and the first group."""
        return self.data_start - self.header_end

    @property
    def slack(self):
        """Bytes of the entry after the last group. Always 0 on the disc."""
        return max(0, self.declared_size - self.extent) if self.declared_size else 0

    @property
    def contiguous(self):
        """Whether the groups run back to back from the grid's end, with
        no gap and no overlap. True across the disc."""
        at = self.data_start
        for group in self.groups:
            if group.offset != at:
                return False
            at = group.end
        return True

    @property
    def tri_count(self):
        return sum(g.tris for g in self.groups)

    @property
    def quad_count(self):
        return sum(g.quads for g in self.groups)

    @property
    def bounds(self):
        """(x0, x1, y0, y1, z0, z1) over every group, or None."""
        boxes = [g.bounds for g in self.groups if g.bounds]
        if not boxes:
            return None
        return (
            min(b[0] for b in boxes),
            max(b[1] for b in boxes),
            min(b[2] for b in boxes),
            max(b[3] for b in boxes),
            min(b[4] for b in boxes),
            max(b[5] for b in boxes),
        )

    def cell_size(self):
        """How much world a cell covers, measured from the geometry: (units per column, units per
        row, how well it fits).

        It is a straight-line fit of every group's centre against its column and row. On all of the
        disc's levels the cells are square and the fit is 1.00. None when there is too little to
        measure.
        """
        points = [(g.col, g.row, g.centre) for g in self.groups if g.centre]
        if len(points) < 3:
            return None
        dx, fit_x = _slope([p[0] for p in points], [p[2][0] for p in points])
        dz, fit_z = _slope([p[1] for p in points], [p[2][2] for p in points])
        return dx, dz, min(fit_x, fit_z)

    def cell_at(self, col, row):
        if 0 <= col < self.width and 0 <= row < self.height:
            return self.cells[row * self.width + col]
        return None

    def group_at(self, col, row):
        """The group a cell points at, or None if the cell is empty."""
        if not (0 <= col < self.width and 0 <= row < self.height):
            return None
        return self._by_cell.get(row * self.width + col)

    def __post_init__(self):
        self._by_cell = {g.cell: g for g in self.groups}


def _slope(xs, ys):
    """(slope, R2) of a straight line through the points."""
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if not sxx:
        return 0.0, 0.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / sxx
    intercept = mean_y - slope * mean_x
    residual = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    total = sum((y - mean_y) ** 2 for y in ys)
    return slope, (1 - residual / total if total else 1.0)


def _read_group(data, offset):
    """Counts, byte length and vertices of the group at `offset` within
    `data`. Raises DRWAError if it doesn't fit or doesn't read."""
    if offset + GROUP_HEADER_SIZE > len(data):
        raise DRWAError(_tr('group at 0x{0:X} starts past the end of the blob').format(offset))
    tris, quads = GROUP_HEADER.unpack_from(data, offset)
    if tris < 0 or quads < 0:
        raise DRWAError(
            _tr('group at 0x{0:X} has a negative count ({1} tris, {2} quads)').format(offset, tris, quads)
        )
    size = GROUP_HEADER_SIZE + tris * TRI_SIZE + quads * QUAD_SIZE
    if offset + size > len(data):
        raise DRWAError(
            _tr(
                'group at 0x{0:X} needs {1:#x} bytes for {2} tris and {3} quads, and the blob ends at {4:#x}'
            ).format(offset, size, tris, quads, len(data))
        )

    faces = []
    at = offset + GROUP_HEADER_SIZE
    for count, stride, layout in ((tris, TRI_SIZE, TRI_VERTS), (quads, QUAD_SIZE, QUAD_VERTS)):
        for _ in range(count):
            face = []
            for ox, oy, oz in layout:
                x = struct.unpack_from("<h", data, at + ox)[0]
                y = struct.unpack_from("<h", data, at + oy)[0]
                z = struct.unpack_from("<h", data, at + oz)[0]
                # Y is negated as in formats/level_geometry/mdat.py, so that heights match the 3D
                # viewer.
                face.append((x, -y, z))
            faces.append(face)
            at += stride
    return tris, quads, size, faces


def parse_drwa(data, address=0, declared_size=0):
    """Parse the DRWA at the head of one MDAT blob, following every
    pointer into the geometry behind it. Raises DRWAError if the blob
    doesn't hold together as one."""
    if len(data) < HEADER_SIZE:
        raise DRWAError(_tr('only {0} bytes, too short for a header').format(len(data)))

    # Rows first, columns second - see the note in the module docstring.
    height, width = HEADER.unpack_from(data, 0)
    if width == 0 or height == 0:
        raise DRWAError(_tr('empty grid ({0}x{1} cells)').format(width, height))
    if width * height > MAX_CELLS:
        raise DRWAError(_tr('a {0}x{1} grid is too big to be a drawmap').format(width, height))

    cell_count = width * height
    if HEADER_SIZE + cell_count * 2 > len(data):
        raise DRWAError(
            _tr('a {0}x{1} grid needs {2:#x} bytes, blob is {3:#x}').format(
                width, height, HEADER_SIZE + cell_count * 2, len(data)
            )
        )

    cells = struct.unpack_from(f"<{cell_count}H", data, HEADER_SIZE)
    grid_end = HEADER_SIZE + cell_count * 2
    data_start = (grid_end + POINTER_UNIT - 1) // POINTER_UNIT * POINTER_UNIT

    # In pointer order, which is also the order of the groups in the file and of the cells in the
    # grid.
    pointed = sorted(((v, i) for i, v in enumerate(cells) if v != EMPTY), key=lambda pair: pair[0])
    groups = []
    strays = []
    for value, cell in pointed:
        offset = value * POINTER_UNIT
        if offset < data_start:
            # Would land inside the grid itself, so it isn't a pointer.
            strays.append((cell, value))
            continue
        tris, quads, size, faces = _read_group(data, offset)
        groups.append(
            DRWAGroup(
                index=len(groups),
                cell=cell,
                col=cell % width,
                row=cell // width,
                pointer=value,
                offset=offset,
                tris=tris,
                quads=quads,
                size=size,
                faces=faces,
            )
        )

    return DRWAFile(
        width=width,
        height=height,
        address=address,
        cells=cells,
        groups=groups,
        strays=strays,
        declared_size=declared_size or len(data),
        extent=max((g.end for g in groups), default=data_start),
    )


def blob_extent(f, address):
    """Size in bytes of the DRWA at `address` together with its geometry, which is the whole MDAT
    entry. Read from the file, without the IDX. As vervalkon described, the start of a DRWA is
    enough to extract the whole MDAT: the largest pointer is the last group, and its counts give
    the end.
    """
    f.seek(address)
    header = f.read(HEADER_SIZE)
    if len(header) < HEADER_SIZE:
        raise DRWAError(_tr("blob ends inside the header"))
    rows, columns = HEADER.unpack(header)
    if rows == 0 or columns == 0 or rows * columns > MAX_CELLS:
        raise DRWAError(_tr("{0}x{1} isn't a drawmap grid").format(columns, rows))

    cell_count = rows * columns
    raw = f.read(cell_count * 2)
    if len(raw) < cell_count * 2:
        raise DRWAError(_tr("blob ends inside the grid"))
    cells = struct.unpack(f"<{cell_count}H", raw)

    pointers = [v for v in cells if v != EMPTY]
    grid_end = (HEADER_SIZE + cell_count * 2 + POINTER_UNIT - 1) // POINTER_UNIT * POINTER_UNIT
    if not pointers:
        return grid_end

    last = max(pointers) * POINTER_UNIT
    f.seek(address + last)
    counts = f.read(GROUP_HEADER_SIZE)
    if len(counts) < GROUP_HEADER_SIZE:
        raise DRWAError(_tr("the last pointer is 0x{0:X}, past the end of the file").format(last))
    tris, quads = GROUP_HEADER.unpack(counts)
    if tris < 0 or quads < 0:
        raise DRWAError(_tr('the last group has a negative count ({0}, {1})').format(tris, quads))
    return last + GROUP_HEADER_SIZE + tris * TRI_SIZE + quads * QUAD_SIZE


def load_drwa(dat_file_path, dat_start, offset, size=None):
    """Read and parse the DRWA (and the geometry it points at) of the
    MDAT entry at dat_start + offset.

    `size` is what the IDX gives the entry, and is only used as a
    cross-check: how much to read is worked out from the drawmap itself
    (see blob_extent)."""
    address = dat_start + offset
    from formats.models.smst_parser import pending_blob

    edited = pending_blob(address)
    if edited is not None:
        return parse_drwa(edited, address=address, declared_size=len(edited))
    with open(dat_file_path, "rb") as f:
        extent = blob_extent(f, address)
        f.seek(address)
        data = f.read(max(extent, size or 0))
    if len(data) < extent:
        raise DRWAError(_tr("needs {0:#x} bytes, the file has {1:#x}").format(extent, len(data)))
    return parse_drwa(data, address=address, declared_size=size or extent)
