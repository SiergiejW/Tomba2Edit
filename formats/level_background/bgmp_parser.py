"""BGMP (background map) parser.

Thanks to vervalkon (Tomba Club) - see examples/research/BGMP2png.py, which this follows.

A background is a grid of 16x16 tiles. Each tile names a cell of one 256x256 texture page and one of
16 palettes. The picture itself is in the area's VRAM.

    header (0x14 bytes):
        texpage  : u16   texture page with the tiles; above 0xF it is in the lower half
                         of VRAM (see psx.vram.page_origin)
        clut     : u16   the first palette. The other 15 are below it, one per VRAM row,
                         so palette n is at clut_address + n * 0x800
        clut_x   : u16   the same address as x and y; only used as a cross-check
        clut_y   : u16
        unk1     : u16   always 0
        unk2     : u16   always 0
        width    : u8    map size in tiles
        height   : u8
        map_size : u16   width * height * 2
        unk3     : u16   always 0
        unk4     : u16   always 2

    tile map, u16 per tile, left to right and top to bottom:
        bits 0-3   column of the cell in the texture page
        bits 4-7   its row
        bits 8-15  which palette to use

    trailer (4 bytes): 0x00FF, then a u16 whose high byte is a palette index. Its use is
        unknown. Anything after it is leftover space.
"""

import struct
from dataclasses import dataclass, field

from psx import vram as psx_vram
from gui.i18n import tr as _tr

HEADER = struct.Struct("<HHHHHHBBHHH")
HEADER_SIZE = 0x14
TRAILER_SIZE = 4

# Tiles are 16x16, and a 256x256 texture page holds a 16x16 grid of them.
TILE = 16
PAGE_TILES = 16

# The palettes are stacked one per VRAM row below the file's CLUT.
PALETTE_COUNT = 16
PALETTE_STRIDE = psx_vram.VRAM_STRIDE


class BGMPError(ValueError):
    """Raised when a blob doesn't read as BGMP."""


@dataclass
class BGMPTile:
    index: int
    col: int
    row: int
    raw: int

    @property
    def cell(self):
        """Which of the texture page's 256 cells this tile takes."""
        return self.raw & 0xFF

    @property
    def page_x(self):
        return (self.raw & 0x0F) * TILE

    @property
    def page_y(self):
        return self.raw & 0xF0

    @property
    def palette(self):
        return self.raw >> 8


@dataclass
class BGMPFile:
    texpage: int
    clut: int
    clut_x: int
    clut_y: int
    unk1: int
    unk2: int
    width: int
    height: int
    map_size: int
    unk3: int
    unk4: int
    tiles: list = field(default_factory=list)
    trailer: tuple = ()
    slack: int = 0
    size: int = 0

    @property
    def pixel_size(self):
        return self.width * TILE, self.height * TILE

    @property
    def clut_address(self):
        """Byte address of palette 0 in VRAM."""
        return psx_vram.clut_address(self.clut)

    @property
    def clut_echo_agrees(self):
        """Whether the header's spelled-out CLUT x/y match `clut`. True
        on every file on the disc; a False would mean the fields aren't
        what they look like."""
        return (self.clut_x, self.clut_y) == psx_vram.clut_xy(self.clut)

    @property
    def palettes_fit(self):
        """How many of the 16 palettes are inside VRAM at all. A CLUT
        near the bottom leaves room for only a few rows - every file on
        the disc stays within what fits."""
        return max(0, min(PALETTE_COUNT, psx_vram.VRAM_ROWS - self.clut_y))

    @property
    def palettes_used(self):
        return sorted({t.palette for t in self.tiles})

    @property
    def page_origin(self):
        """(byte offset within a VRAM row, first row) of the tile page."""
        return psx_vram.page_origin(self.texpage)

    def tile_at(self, col, row):
        if 0 <= col < self.width and 0 <= row < self.height:
            return self.tiles[row * self.width + col]
        return None

    def tiles_using(self, cell):
        """Every tile taking one particular cell of the texture page."""
        return [t for t in self.tiles if t.cell == cell]


def parse_bgmp(data):
    """Parse one BGMP blob into a BGMPFile. Raises BGMPError if it
    doesn't hold together as one."""
    if len(data) < HEADER_SIZE:
        raise BGMPError(_tr('only {0} bytes, too short for a header').format(len(data)))

    texpage, clut, clut_x, clut_y, unk1, unk2, width, height, map_size, unk3, unk4 = HEADER.unpack_from(
        data, 0
    )

    if width == 0 or height == 0:
        raise BGMPError(_tr('empty map ({0}x{1} tiles)').format(width, height))
    if map_size != width * height * 2:
        raise BGMPError(
            _tr("map size {0:#x} doesn't match {1}x{2} tiles ({3:#x})").format(
                map_size, width, height, width * height * 2
            )
        )
    if HEADER_SIZE + map_size > len(data):
        raise BGMPError(
            _tr('a {0}x{1} map needs {2:#x} bytes, blob is {3:#x}').format(
                width, height, HEADER_SIZE + map_size, len(data)
            )
        )

    raw = struct.unpack_from(f"<{width * height}H", data, HEADER_SIZE)
    tiles = [BGMPTile(i, i % width, i // width, v) for i, v in enumerate(raw)]

    end = HEADER_SIZE + map_size
    trailer = ()
    if end + TRAILER_SIZE <= len(data):
        trailer = struct.unpack_from("<HH", data, end)
        end += TRAILER_SIZE

    return BGMPFile(
        texpage=texpage,
        clut=clut,
        clut_x=clut_x,
        clut_y=clut_y,
        unk1=unk1,
        unk2=unk2,
        width=width,
        height=height,
        map_size=map_size,
        unk3=unk3,
        unk4=unk4,
        tiles=tiles,
        trailer=trailer,
        slack=len(data) - end,
        size=len(data),
    )


def load_bgmp(dat_file_path, dat_start, offset, size):
    """Read and parse the BGMP blob at dat_start + offset."""
    if not size:
        raise BGMPError(_tr("no size for this entry, so there is no blob to read"))
    with open(dat_file_path, "rb") as f:
        f.seek(dat_start + offset)
        data = f.read(size)
    return parse_bgmp(data)
