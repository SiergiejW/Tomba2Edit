"""SPRT (sprite) parser.

Thanks to vervalkon (Tomba Club), who mapped the piece layout out of the same engine's SPR files.

A sprite is a short list of pieces: textured rectangles cut from a texture page and placed around
the sprite's origin. There is no depth in the file. The last piece is drawn first, so the first one
ends up on top.

    pointer table: (u16 amount, u16 offset) per sprite: how many pieces it has, and where
                   the first one is from the start of the file. The table ends where the
                   lowest offset begins

    pieces, 16 bytes each:
        tlX, tlY : u8    top-left corner UV
        clut     : u16   palette: bits 0-5 = x / 16 halfwords, bits 6-14 = y. Bit 15 is
                         not part of the address
        trX, trY : u8    top-right corner UV
        pg       : u16   texture page: bits 0-3 x (times 64 halfwords), bit 4 y (times
                         256 rows), bits 5-6 transparency, bit 7 for 8bpp (never used)
        blX, blY : u8    bottom-left corner UV
        ww, hh   : u8    size in texels
        brX, brY : u8    bottom-right corner UV
        pX, pY   : s8    where the top-left texel goes, from the sprite's origin

Pieces are never rotated or stretched, only flipped: when tlX is to the right of trX the piece is
mirrored, and the same goes for tlY and blY. UVs wrap at 256. SpritePiece.u0, .v0, .hflip and .vflip
turn all that into a plain rectangle.
"""

import struct
from dataclasses import dataclass, field

from psx import vram as psx_vram
from gui.i18n import tr as _tr

PIECE_SIZE = 0x10
_PIECE = struct.Struct("<BBHBBHBBBBBBbb")


@dataclass
class SpritePiece:
    """One textured quad. First the raw fields, then the values derived from them for the renderer."""

    index: int
    offset: int  # byte offset in the blob, for hex cross-reference
    tlX: int
    tlY: int
    clut: int
    trX: int
    trY: int
    pg: int
    blX: int
    blY: int
    ww: int
    hh: int
    brX: int
    brY: int
    pX: int
    pY: int

    # --- texture page ---

    @property
    def texpage(self):
        """Page number 0..31, as the PSX numbers them (col + row * 16)."""
        return self.pg & 0x1F

    @property
    def page_byte_x(self):
        """Byte offset of the page's left edge within a VRAM row."""
        return psx_vram.page_origin(self.pg)[0]

    @property
    def page_row0(self):
        """First VRAM row of the page."""
        return psx_vram.page_origin(self.pg)[1]

    @property
    def is_8bpp(self):
        return bool(self.pg & 0x80)

    @property
    def semi_transparency(self):
        """PSX blend mode 0..3 (B/2+F/2, B+F, B-F, B+F/4). Only applies
        to pieces the game draws as semi-transparent, which is not
        recorded here - kept for reference, not used when rendering."""
        return (self.pg >> 5) & 3

    # --- palette ---

    @property
    def clut_index(self):
        """CLUT attribute with the stray bit 15 masked off."""
        return psx_vram.clut_index(self.clut)

    @property
    def clut_address(self):
        """Byte address of the palette in VRAM."""
        return psx_vram.clut_address(self.clut)

    @property
    def clut_xy(self):
        """(x, y) of the palette in VRAM halfword coordinates."""
        return psx_vram.clut_xy(self.clut)

    # --- source rectangle ---

    @property
    def hflip(self):
        """True when tl/tr run right-to-left, i.e. the piece is mirrored
        horizontally. Compared mod 256 so pieces wrapping the page edge
        aren't mistaken for flipped ones."""
        return ((self.trX - self.tlX) & 0xFF) != self.ww

    @property
    def vflip(self):
        return ((self.blY - self.tlY) & 0xFF) != self.hh

    @property
    def u0(self):
        """Left edge of the source rect, flips undone.

        The far corner is one PAST the last texel: tl=24 tr=48 ww=24 covers 24..47, and so does
        tl=47 tr=23 ww=24, read the other way. Hence trX + 1 and not tlX - ww, which would shift the
        piece by a texel.
        """
        return (self.trX + 1) & 0xFF if self.hflip else self.tlX

    @property
    def v0(self):
        """Top edge of the source rect, flips undone. See u0."""
        return (self.blY + 1) & 0xFF if self.vflip else self.tlY

    @property
    def is_axis_aligned(self):
        """False would mean a rotated or sheared quad. Nothing on the
        retail disc is, and the renderer assumes it - the viewer flags
        any piece that isn't instead of drawing it wrong."""
        return self.tlY == self.trY and self.blY == self.brY and self.tlX == self.blX and self.trX == self.brX

    @property
    def rect(self):
        """(x0, y0, x1, y1) the piece covers in sprite space."""
        return self.pX, self.pY, self.pX + self.ww, self.pY + self.hh


@dataclass
class Sprite:
    index: int
    offset: int  # where this sprite's pieces start in the blob
    pieces: list = field(default_factory=list)

    def extent(self, include_origin=True):
        """(x0, y0, x1, y1) around every piece in sprite space.

        `include_origin` keeps (0, 0) inside the box, so sprites of one
        bank stay registered against each other instead of each being
        cropped to its own art."""
        if not self.pieces:
            return (0, 0, 1, 1)
        x0 = min(p.pX for p in self.pieces)
        y0 = min(p.pY for p in self.pieces)
        x1 = max(p.pX + p.ww for p in self.pieces)
        y1 = max(p.pY + p.hh for p in self.pieces)
        if include_origin:
            x0, y0 = min(x0, 0), min(y0, 0)
            x1, y1 = max(x1, 1), max(y1, 1)
        return x0, y0, x1, y1


@dataclass
class SPRTFile:
    sprites: list = field(default_factory=list)
    table_size: int = 0  # bytes of pointer table, = where sprite 0 starts
    size: int = 0

    @property
    def piece_count(self):
        return sum(len(s.pieces) for s in self.sprites)

    @property
    def odd_pieces(self):
        """Pieces that aren't plain axis-aligned rectangles - see
        SpritePiece.is_axis_aligned. Empty on the retail disc."""
        return [(s.index, p) for s in self.sprites for p in s.pieces if not p.is_axis_aligned]


class SPRTError(ValueError):
    """Raised when a blob doesn't read as SPRT."""


def parse_pointer_table(data):
    """The (amount, offset) pairs at the start of the blob.

    The table ends at the lowest offset seen so far, where the first sprite's pieces begin. The
    sprites need not be in table order.
    """
    pairs = []
    pos = 0
    table_end = 4
    lowest = None
    while pos + 4 <= len(data):
        amount, offset = struct.unpack_from("<HH", data, pos)
        pairs.append((amount, offset))
        pos += 4
        lowest = offset if lowest is None else min(lowest, offset)
        if table_end == lowest:
            return pairs
        if table_end > lowest:
            raise SPRTError(
                _tr(
                    'pointer table runs past the first sprite (offset {0:#x} inside a {1:#x}-byte table)'
                ).format(lowest, table_end)
            )
        table_end += 4
    raise SPRTError(_tr("the data ends before the pointer table"))


def parse_sprt(data):
    """Parse one SPRT blob into an SPRTFile. Raises SPRTError if it
    doesn't hold together as one."""
    pairs = parse_pointer_table(data)
    table_size = len(pairs) * 4
    sprites = []
    for index, (amount, offset) in enumerate(pairs):
        end = offset + amount * PIECE_SIZE
        if offset < table_size or end > len(data):
            raise SPRTError(
                _tr(
                    'sprite {0}: {1} piece(s) at {2:#x} fall outside the blob (table {3:#x}, size {4:#x})'
                ).format(index, amount, offset, table_size, len(data))
            )
        pieces = []
        for p in range(amount):
            at = offset + p * PIECE_SIZE
            pieces.append(SpritePiece(p, at, *_PIECE.unpack_from(data, at)))
        sprites.append(Sprite(index, offset, pieces))
    return SPRTFile(sprites=sprites, table_size=table_size, size=len(data))


def load_sprt(dat_file_path, dat_start, offset, size):
    """Read and parse the SPRT blob at dat_start + offset."""
    if not size:
        raise SPRTError(_tr("no size for this entry, so there is no blob to read"))
    with open(dat_file_path, "rb") as f:
        f.seek(dat_start + offset)
        data = f.read(size)
    return parse_sprt(data)
