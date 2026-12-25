"""Who claims what in VRAM, and what is really spare.

THE SHARD TABLES ARE NOT THE WHOLE ANSWER

Every IMG chunk declares the rectangles it writes, so it is tempting to
call the union of them "used" and everything else "free". That is wrong,
and a savestate says so flatly. Checked against a PCSX state taken in
Town of the Fishermen:

  - x halfwords 0-319, all 512 rows, are full of pixels no chunk
    declares. That is the display - two 320x256 buffers stacked - and it
    is written every frame. Pages 0-4 and 16-20 are exactly that region,
    which is why nothing claims them and why they are the last place a
    texture may go.
  - The resident set is not AREA_01 alone: AREA_00 stays too. AREA_02
    matched that state as well, but it is the title screen, there only
    until an area loads over it - every halfword of it is some area's.

So what is loaded at any moment is chunks 0 and 1 plus the area you are
standing in, and the display region on top. The game also writes a few
palettes itself while it runs - RUNTIME below, read from its code. Free
space is what none of those touch, and it is scarce: 11,600 halfwords in
AREA_04 beside the title screen's 62,720, and 3,300 in all in AREA_0C.

That is why free_for() takes the areas a texture has to survive in. A
model used in three levels needs space none of those three claims; a
model used everywhere needs space no level claims at all.

Coordinates here are HALFWORDS, which is what a shard header uses: x is
0-1023, y is 0-511. A 4bpp texel is a quarter of a halfword, so a texel
column is x * 4 - see texture_migrate for the conversion.
"""
import os
import struct

import numpy as np

from formats.images import img_codec
from psx import vram as psx_vram
from gui.i18n import tr as _tr

IDX_STRIDE = 0x800

# The chunks that are loaded whatever area you are in: no area writes over
# a single halfword of these. See the header. START.BIN loads them once, at
# boot; the title screen and every area visited load after them, each its
# own chunk only, so what is added to these is safe only where no chunk writes.
ALWAYS_RESIDENT = (0, 1)

# The display. Two 320x256 buffers stacked, so every row of the first 320
# halfword columns. Nothing declares it and everything overwrites it.
DISPLAY_COLUMNS = 320

# What the game itself writes while it runs, as (x, y, w, h): every
# LoadImage and MoveImage in MAIN.EXE and the overlays whose target is a
# constant. The table-driven palettes (formats/animation/clut_anim.py) sit
# inside their area's own art, as do the fades, which write back what they
# read. Checked against 17 savestates: nothing else turned up.
RUNTIME = tuple((496, y, 16, 1) for y in (0x1E2, 0x1E5, 0x1C9, 0x1D0, 0x1B3)) + (   # f_RedrawPants
    (944, 256, 16, 1),)                                                             # in every state
AREA_RUNTIME = {                        # by area, the same for its purified version
    0: ((1008, 0xE7, 16, 1), (1008, 0xE5, 16, 1), (1008, 0xDE, 16, 1), (1008, 0xBE, 16, 1),
        (816, 0xCD, 16, 1), (880, 0xD5, 16, 1)),
    1: ((1008, 0xEB, 16, 1),),
    4: ((640, 0x100, 256, 0x4B), (640, 0x180, 256, 0x4F), (752, 0xB5, 16, 0x4B), (560, 0x1B1, 16, 0x4F)),
    5: ((640, 0x100, 256, 0x4E), (640, 0x180, 256, 0x4C), (752, 0xB2, 16, 0x4E), (560, 0x1B4, 16, 0x4C)),
    6: ((1008, 0xD0, 16, 1), (1008, 0xC0, 16, 1)),
    8: ((1008, 0xE7, 16, 1),),
}
FIRST_AREA, PURIFIED = 4, 22            # an area's chunk, and how far on its purified one is

# The texture pages that lie entirely inside the display region, and so
# can never hold a texture.
DISPLAY_PAGES = tuple(p for p in range(32)
                      if (p % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
                      + psx_vram.PAGE_HALFWORDS <= DISPLAY_COLUMNS)

# The pages a texture can actually go in - everything the display does
# not own.
USABLE_PAGES = tuple(p for p in range(32) if p not in DISPLAY_PAGES)


def chunk_shards(idx_path, img_path):
    """{chunk: [(x, y, w, h, packed), ...]} for every area with a chunk."""
    count = os.path.getsize(idx_path) // IDX_STRIDE
    out = {}
    with open(idx_path, "rb") as idx, open(img_path, "rb") as img:
        data = img.read()
        for chunk in range(count):
            idx.seek(chunk * IDX_STRIDE)
            start, end = struct.unpack("<2I", idx.read(8))
            if end <= start:
                continue
            try:
                shards, _first = img_codec.read_chunk_header(data[start:end])
            except Exception:
                continue
            out[chunk] = list(shards)
    return out


def empty_map():
    return np.zeros((psx_vram.VRAM_ROWS, psx_vram.VRAM_STRIDE // 2), dtype=bool)


def display_map():
    """The region the game draws its frames in."""
    out = empty_map()
    out[:, :DISPLAY_COLUMNS] = True
    return out


def claims_of(shards, areas):
    """What the given chunks write, as a halfword map."""
    out = empty_map()
    for area in areas:
        for x, y, w, h, _packed in shards.get(area, ()):
            out[y:y + h, x:x + w] = True
    return out


def loaded_for(shards, area):
    """Everything in VRAM while you are standing in `area`: the always
    resident chunks, that area's own, and the display."""
    return claims_of(shards, tuple(ALWAYS_RESIDENT) + (area,)) | display_map()


def loaded_vram(shards, chunk_vram, area):
    """What VRAM holds while you stand in `area`.

    The always-resident chunks laid down first, then that area's own on
    top, each writing only the rectangles it declares - which is what
    the console does and what makes this different from merging whole
    decompressed buffers. `chunk_vram(area)` supplies one chunk's
    decompressed megabyte, or None."""
    out = bytearray(psx_vram.VRAM_SIZE)
    for chunk in tuple(ALWAYS_RESIDENT) + (area,):
        source = chunk_vram(chunk)
        if source is None:
            continue
        for x, y, w, h, _packed in shards.get(chunk, ()):
            for row in range(y, y + h):
                at = row * psx_vram.VRAM_STRIDE + x * 2
                out[at:at + w * 2] = source[at:at + w * 2]
    return out


def owners_of(shards, rect, areas=None):
    """{area: halfwords} for every chunk that writes into `rect`.

    Which matters more than it looks, because of load order. The
    resident chunks go down first and the area's own chunk goes on top,
    so a shard added to AREA_01 that lands where AREA_07 also writes is
    not overwriting AREA_07 - AREA_07 overwrites IT, every time you walk
    in there. Overwriting somebody else's art only works if your shard
    is in the same chunk as theirs, where being added last is what
    settles it.

    Nothing here decides that; it just says whose space it is so the
    caller can."""
    x0, y0, w, h = rect
    out = {}
    for area, rects in shards.items():
        if areas is not None and area not in areas:
            continue
        count = 0
        for sx, sy, sw, sh, _packed in rects:
            across = min(x0 + w, sx + sw) - max(x0, sx)
            down = min(y0 + h, sy + sh) - max(y0, sy)
            if across > 0 and down > 0:
                count += across * down
        if count:
            out[area] = count
    return out


def anywhere_but_display():
    """Everywhere a texture could physically go, ignoring who owns it.

    The relaxed map a deliberate overwrite is planned against. The
    display is still excluded - it is redrawn every frame, so nothing
    put there survives a single one."""
    return ~display_map()


def runtime_map(chunks=()):
    """What the game writes itself while it runs, in any of these chunks."""
    rects = list(RUNTIME)
    for chunk in chunks:
        area = chunk - FIRST_AREA
        rects += AREA_RUNTIME.get(area - PURIFIED if area >= PURIFIED else area, ())
    out = empty_map()
    for x, y, w, h in rects:
        out[y:y + h, x:x + w] = True
    return out


def loads_after(shards, chunk):
    """The chunks that can write over what `chunk` put in VRAM while it is needed."""
    return tuple(c for c in shards if c not in ALWAYS_RESIDENT) if chunk in ALWAYS_RESIDENT else ()


def free_for(shards, areas, into=None):
    """Halfwords nothing writes in ANY of `areas`.

    A texture placed here survives in every one of them, which is the
    only sense in which space is free: there is no such thing as free
    VRAM in general, only VRAM that the areas you care about leave
    alone.

    `into` is the chunk the pixels are written to, when it is not each
    area's own: a resident one needs space that no later chunk takes."""
    areas = tuple(areas) + loads_after(shards, into)
    return ~(display_map() | claims_of(shards, tuple(ALWAYS_RESIDENT) + areas) | runtime_map(areas))


def claim_maps(idx_path, img_path):
    """(resident, level, free) over the whole disc.

    `free` here is what NO area writes and the display does not own, so
    a texture placed in it survives everywhere. That is the strictest
    reading and the one a model meant for every level needs."""
    shards = chunk_shards(idx_path, img_path)
    resident = claims_of(shards, ALWAYS_RESIDENT)
    level = claims_of(shards, [c for c in shards
                               if c not in ALWAYS_RESIDENT])
    return resident, level, free_for(shards, list(shards))


def free_rects(free, width, height, pages=None, limit=64, align=1):
    """Where a `width` x `height` halfword block fits in `free`.

    Returns [(x, y, page), ...]. `pages` limits the search to those
    texture pages, which is how a caller keeps off the display buffers
    without this module having to decide which those are.

    A block must sit inside ONE page: a UV is a byte within its page, so
    a texture spanning two pages cannot be addressed by a packet at all.

    `align` constrains x to a multiple of it, measured from VRAM's own
    left edge rather than from the page's. A palette needs align=16,
    because its address packs x/16 and anything else is unaddressable.
    """
    out = []
    for page in sorted(pages if pages is not None else range(32)):
        column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        first_row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
        if width > psx_vram.PAGE_HALFWORDS or height > psx_vram.PAGE_ROWS:
            continue
        block = free[first_row:first_row + psx_vram.PAGE_ROWS,
                     column:column + psx_vram.PAGE_HALFWORDS]
        rows, columns = block.shape
        # The page's own left edge is a multiple of 64 halfwords, so an
        # x aligned within the page is aligned in VRAM too.
        step = max(1, align)
        for y in range(rows - height + 1):
            band = block[y:y + height, :].all(axis=0)
            x = 0
            while x <= columns - width:
                if x % step == 0 and band[x:x + width].all():
                    out.append((column + x, first_row + y, page))
                    if len(out) >= limit:
                        return out
                    x += max(width, step)
                else:
                    x += 1
    return out


def describe(idx_path, img_path):
    """A short report on what is claimed and what is not."""
    resident, level, free = claim_maps(idx_path, img_path)
    lines = [
        _tr('resident (AREA_{0:02X}): {1} halfwords').format(ALWAYS_RESIDENT[-1], int(resident.sum())),
        _tr('level chunks: {0} halfwords').format(int(level.sum())),
        _tr('claimed by both: {0} halfwords').format(int((resident & level).sum())),
        _tr('free: {0} halfwords').format(int(free.sum())),
    ]
    for page in range(32):
        column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
        block = free[row:row + psx_vram.PAGE_ROWS,
                     column:column + psx_vram.PAGE_HALFWORDS]
        if block.any():
            lines.append(_tr('  page {0}: {1} free of {2}').format(page, int(block.sum()), block.size))
    return "\n".join(lines)
