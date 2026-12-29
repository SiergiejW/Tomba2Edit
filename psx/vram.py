"""How VRAM is addressed, shared by every format that uses it.

VRAM is one 1024x512 buffer of 16-bit halfwords, 0x800 bytes a row and 1MB in all, with textures and
palettes side by side. On this disc it comes from an area's TOMBA2.IMG chunk (see
psx.vram_viewer.decode_vram_bytes).

    CLUT      a palette's position: bits 0-5 = x / 16 halfwords, bits 6-14 = y. Bit 15 is
              often set and is not part of the address
    texpage   a tile of VRAM, 64 halfwords by 256 rows: bits 0-3 the column, bit 4 the
              half. 64 halfwords are 256 texels at 4bpp and 128 at 8bpp, so origins
              below are in bytes
"""

from gui.i18n import tr as _tr

VRAM_STRIDE = 0x800
VRAM_ROWS = 512
VRAM_SIZE = VRAM_STRIDE * VRAM_ROWS

PAGE_HALFWORDS = 64
PAGE_ROWS = 256
PAGE_BYTES = PAGE_HALFWORDS * 2

# U and V are single bytes, so a read running off the right or bottom of
# a texture page wraps back to 0 instead of clamping.
UV_WRAP = 256


class VRAMError(ValueError):
    """Raised when there's no usable VRAM to sample."""


def check_vram(vram_bytes):
    """Raise unless `vram_bytes` is a full VRAM buffer. The message is shown to the user, so it
    contains the reason.
    """
    if vram_bytes is None or len(vram_bytes) < VRAM_SIZE:
        raise VRAMError(
            _tr('VRAM must be {0} bytes, got {1}').format(
                VRAM_SIZE, 0 if vram_bytes is None else len(vram_bytes)
            )
        )
    return vram_bytes


def clut_index(clut):
    """The CLUT attribute with the stray bit 15 masked off."""
    return clut & 0x7FFF


def clut_xy(clut):
    """(x, y) of a palette in VRAM halfword coordinates."""
    value = clut_index(clut)
    return (value & 0x3F) * 16, (value >> 6) & 0x1FF


def clut_address(clut):
    """Byte address of a palette in VRAM."""
    x, y = clut_xy(clut)
    return x * 2 + y * VRAM_STRIDE


def clut_address_xy(address):
    """(x, y) in halfword coordinates of a palette at `address` - the inverse of clut_address()."""
    return (address % VRAM_STRIDE) // 2, address // VRAM_STRIDE


def page_origin(texpage):
    """(byte offset within a VRAM row, first row) of a texture page."""
    return (texpage & 0xF) * PAGE_BYTES, ((texpage >> 4) & 1) * PAGE_ROWS


# The 3D views hand the whole of VRAM to the GPU as one texture and let
# the UVs pick out of it: 16 texture pages across and two down, 256
# texels each at 4bpp (see psx.vram_viewer.vram_index_image).
ATLAS_COLUMNS = 16
ATLAS_ROWS = 2
ATLAS_PAGE = UV_WRAP
ATLAS_WIDTH = ATLAS_COLUMNS * ATLAS_PAGE
ATLAS_HEIGHT = ATLAS_ROWS * ATLAS_PAGE


def atlas_uv(u, v, texpage):
    """One packet's UV as a coordinate in that atlas, at the MIDDLE of the texel.

    A UV is a whole texel number, so without the half it would lie exactly between two texels, and
    rounding would pick either. The game often gives all corners of a face the same UV to paint it
    in one colour, and such faces would flicker as the camera moves.
    """
    return (
        ((texpage % ATLAS_COLUMNS) * ATLAS_PAGE + u + 0.5) / ATLAS_WIDTH,
        ((texpage // ATLAS_COLUMNS) * ATLAS_PAGE + v + 0.5) / ATLAS_HEIGHT,
    )


# Alpha a sprite texel with its STP bit set gets from read_palette(stp=True):
# on a semi-transparent draw only those texels blend, the rest stay opaque.
STP_ALPHA = 254


def read_palette(vram, address, count=16, transparent_zero=True, stp=False):
    """`count` colours from VRAM at `address`, as RGBA tuples.

    PSX colours are BGR555, with red in the low five bits, and 0x0000 is transparent.
    `transparent_zero` turns that off for backgrounds, where it is plain black. `stp` gives colours
    with bit 15 set STP_ALPHA instead of 255. Reads past the end of VRAM come back black, because a
    256-colour palette on the last row does go past it.
    """
    colors = []
    for i in range(count):
        at = address + i * 2
        value = vram[at] | (vram[at + 1] << 8) if at + 1 < len(vram) else 0
        colors.append(
            (
                (value & 0x1F) * 8,
                ((value >> 5) & 0x1F) * 8,
                ((value >> 10) & 0x1F) * 8,
                0 if (transparent_zero and value == 0) else STP_ALPHA if (stp and value & 0x8000) else 255,
            )
        )
    return colors
