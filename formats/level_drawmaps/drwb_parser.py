"""DRWB (second drawmap) parser.

Only four areas have one: AREA_04, AREA_0A, AREA_1B and AREA_20. Each is 52 x 52 bytes, one per cell
of the level's grid. It is transposed against the DRWA: the DRWB's column is world Z and its row is
world X. In AREA_1B it belongs to the second MDAT (file 17, id 0x20), so load_drwb() picks the MDAT
that fits.

In Town (AREA_04, overlay A00) the low nibble is the region of the cell Tomba stands in (1, 2, 4, 8)
and the high nibble the regions a cell is drawn from. A cell in view is drawn only when high_nibble
& tombas_region is not zero (f_CollectVisibleA00GridCellsForCamera, f_TestA00GridCellMask). The
other three areas are not checked.
"""

import math
from collections import Counter
from dataclasses import dataclass
from gui.i18n import tr as _tr

# Every DRWB on the disc. A different one would be read at whatever
# square its own length makes.
DISC_SIDE = 52
DISC_SIZE = DISC_SIDE * DISC_SIDE

BITS = 8


class DRWBError(ValueError):
    """Raised when a blob doesn't read as a DRWB."""


@dataclass
class DRWBFile:
    side: int
    cells: bytes
    address: int = 0

    # --- reading it the two ways round ---

    def raw_at(self, col, row):
        """The byte as STORED - `col` and `row` are positions in the
        file itself, for cross-referencing against a hex editor."""
        if 0 <= col < self.side and 0 <= row < self.side:
            return self.cells[row * self.side + col]
        return None

    def value_at(self, x, z):
        """The byte for the cell the LEVEL has at (x, z) - the same
        (column, row) a DRWA would call it. This is the transpose of
        how the file stores it; see the module docstring."""
        if 0 <= x < self.side and 0 <= z < self.side:
            return self.cells[x * self.side + z]
        return None

    # --- what's in it ---

    @property
    def size(self):
        return len(self.cells)

    @property
    def set_count(self):
        return sum(1 for b in self.cells if b)

    @property
    def values(self):
        """{byte value: how many cells hold it}, zero left out."""
        return Counter(b for b in self.cells if b)

    @property
    def bit_counts(self):
        """How many cells each of the eight flags is set in."""
        return [sum(1 for b in self.cells if b >> n & 1) for n in range(BITS)]

    @property
    def bits_used(self):
        return [n for n, count in enumerate(self.bit_counts) if count]

    def plane(self, bit):
        """Every level cell (x, z) with `bit` set."""
        return {(i // self.side, i % self.side) for i, b in enumerate(self.cells) if b >> bit & 1}

    def set_cells(self):
        """Every level cell (x, z) with any flag at all."""
        return {(i // self.side, i % self.side) for i, b in enumerate(self.cells) if b}

    def bounds(self):
        """(x0, x1, z0, z1) around the set cells, in level cells, or
        None if nothing is set."""
        cells = self.set_cells()
        if not cells:
            return None
        xs = [c[0] for c in cells]
        zs = [c[1] for c in cells]
        return min(xs), max(xs), min(zs), max(zs)

    def nibble_overlap(self):
        """(shared, low only, high only) counted over bit n against bit
        n+4, summed across the four pairs - the low-nibble-inside-the-
        high-nibble pattern the module docstring describes."""
        shared = low_only = high_only = 0
        for n in range(BITS // 2):
            for b in self.cells:
                low = b >> n & 1
                high = b >> (n + BITS // 2) & 1
                shared += low and high
                low_only += low and not high
                high_only += high and not low
        return shared, low_only, high_only


def parse_drwb(data, address=0):
    """Parse one DRWB blob. Raises DRWBError if its length isn't a square, because the grid's width
    is not stored in the file and is calculated from the length.
    """
    if not data:
        raise DRWBError(_tr("empty blob"))
    side = math.isqrt(len(data))
    if side * side != len(data):
        raise DRWBError(
            _tr("{0} bytes isn't a square grid. Every DRWB on the disc has {1} bytes ({2}x{3})").format(
                len(data), DISC_SIZE, DISC_SIDE, DISC_SIDE
            )
        )
    return DRWBFile(side=side, cells=bytes(data), address=address)


def reveal(data, cells, chunk=4):
    """`data` with the given level cells (x, z) drawn from every region.

    For geometry the level did not have before: a cell whose high nibble is clear is never drawn.
    The low nibble, which region a cell is when Tomba stands in it, stays. Donglin's overlay tests
    the same bits (0x8013E090). The purified Coal Mine's (AREA_1B, 0x8012F864) uses the whole byte,
    with a mask picked by where Tomba is.
    """
    bits = 0xFF if chunk == 0x1B else 0xF0
    side = math.isqrt(len(data))
    out = bytearray(data)
    for x, z in cells:
        if 0 <= x < side and 0 <= z < side:
            out[x * side + z] |= bits
    return bytes(out)


def load_drwb(dat_file_path, dat_start, offset, size):
    """Read and parse the DRWB blob at dat_start + offset."""
    if not size:
        raise DRWBError(_tr("no size for this entry, so there is no blob to read"))
    with open(dat_file_path, "rb") as f:
        f.seek(dat_start + offset)
        data = f.read(size)
    return parse_drwb(data, address=dat_start + offset)


def coverage(drwb, drwa):
    """How much of a level this DRWB covers, as (covered, total, extra):

        covered   cells with geometry whose DRWB byte is non-zero
        total     cells with geometry
        extra     cells the DRWB sets that hold no geometry

    All four files on the disc cover their level completely, which shows the MDAT each belongs to;
    see match_mdat().
    """
    occupied = {(g.col, g.row) for g in drwa.groups}
    covered = sum(1 for x, z in occupied if drwb.value_at(x, z))
    return covered, len(occupied), len(drwb.set_cells()) - covered


def match_mdat(drwb, candidates):
    """Pick the DRWA whose level this DRWB covers best.

    `candidates` is [(label, DRWAFile), ...]. Returns (label, drwa, covered, total) or None. It has
    to be measured, because AREA_1B's DRWB belongs to that area's second MDAT.
    """
    best = None
    for label, drwa in candidates:
        if not drwa.groups:
            continue
        covered, total, _extra = coverage(drwb, drwa)
        score = covered / total if total else 0
        if best is None or score > best[0]:
            best = (score, label, drwa, covered, total)
    if best is None:
        return None
    _score, label, drwa, covered, total = best
    return label, drwa, covered, total
