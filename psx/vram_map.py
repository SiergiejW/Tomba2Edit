"""What is used in VRAM and what is really free.

Three things use it at any moment:

    the display    x halfwords 0-319, all 512 rows (pages 0-4 and 16-20). No chunk
                   declares it, but it is written every frame
    the chunks     0 and 1, which always stay, and the area Tomba is in. AREA_02 is the
                   title screen, there only until an area loads over it
    the game       a few palettes it writes while running; RUNTIME below

Free space is what none of those touch, and there is little of it. free_for() takes the areas a
texture has to work in: the fewer they are, the more room there is.

Coordinates are in HALFWORDS, as in a shard header: x is 0-1023, y is 0-511. A halfword is four 4bpp
texels, so a texel column is x * 4.
"""

import os
import struct

import numpy as np

from formats.textures import img_codec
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

# Areas written by the game while it runs, as (x, y, w, h): every LoadImage and MoveImage in
# MAIN.EXE and the overlays with a constant target. The table-driven palettes
# (formats/animation/clut_anim.py) and the fades stay inside their area's own art, so they are not
# listed. Checked against 17 savestates, without any other writes.
RUNTIME = tuple((496, y, 16, 1) for y in (0x1E2, 0x1E5, 0x1C9, 0x1D0, 0x1B3)) + (  # f_RedrawPants
    (944, 256, 16, 1),
)  # in every state
AREA_RUNTIME = {  # by area, the same for its purified version
    0: (
        (1008, 0xE7, 16, 1),
        (1008, 0xE5, 16, 1),
        (1008, 0xDE, 16, 1),
        (1008, 0xBE, 16, 1),
        (816, 0xCD, 16, 1),
        (880, 0xD5, 16, 1),
    ),
    1: ((1008, 0xEB, 16, 1),),
    4: ((640, 0x100, 256, 0x4B), (640, 0x180, 256, 0x4F), (752, 0xB5, 16, 0x4B), (560, 0x1B1, 16, 0x4F)),
    5: ((640, 0x100, 256, 0x4E), (640, 0x180, 256, 0x4C), (752, 0xB2, 16, 0x4E), (560, 0x1B4, 16, 0x4C)),
    6: ((1008, 0xD0, 16, 1), (1008, 0xC0, 16, 1)),
    8: ((1008, 0xE7, 16, 1),),
}
FIRST_AREA, PURIFIED = 4, 22  # an area's chunk, and how far on its purified one is

# The texture pages that are completely inside the display region and cannot contain a texture.
DISPLAY_PAGES = tuple(
    p
    for p in range(32)
    if (p % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS + psx_vram.PAGE_HALFWORDS <= DISPLAY_COLUMNS
)

# The pages that can contain a texture: all pages outside the display.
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
            out[y : y + h, x : x + w] = True
    return out


def loaded_for(shards, area):
    """Everything in VRAM while you are standing in `area`: the always
    resident chunks, that area's own, and the display."""
    return claims_of(shards, tuple(ALWAYS_RESIDENT) + (area,)) | display_map()


def loaded_vram(shards, chunk_vram, area):
    """What VRAM holds while Tomba is in `area`: the always loaded chunks first and that area's on
    top, each writing only its own rectangles, as on the console. `chunk_vram(area)` supplies one
    chunk's unpacked megabyte, or None.
    """
    out = bytearray(psx_vram.VRAM_SIZE)
    for chunk in tuple(ALWAYS_RESIDENT) + (area,):
        source = chunk_vram(chunk)
        if source is None:
            continue
        for x, y, w, h, _packed in shards.get(chunk, ()):
            for row in range(y, y + h):
                at = row * psx_vram.VRAM_STRIDE + x * 2
                out[at : at + w * 2] = source[at : at + w * 2]
    return out


def owners_of(shards, rect, areas=None):
    """{area: halfwords} for every chunk that writes into `rect`.

    An area's own chunk loads after the resident ones. So a shard added to AREA_01 where AREA_07
    also writes is overwritten each time Tomba goes there. To replace art, the new shard has to be
    in the same chunk.
    """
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
        out[y : y + h, x : x + w] = True
    return out


def loads_after(shards, chunk):
    """The chunks that can write over what `chunk` put in VRAM while it is needed."""
    return tuple(c for c in shards if c not in ALWAYS_RESIDENT) if chunk in ALWAYS_RESIDENT else ()


def free_for(shards, areas, into=None):
    """Halfwords nothing writes in ANY of `areas`, so a texture placed there works in all of them.
    `into` is the chunk the pixels go to, when it is not each area's own: a resident one needs
    space that no later chunk takes.
    """
    areas = tuple(areas) + loads_after(shards, into)
    return ~(display_map() | claims_of(shards, tuple(ALWAYS_RESIDENT) + areas) | runtime_map(areas))


def claim_maps(idx_path, img_path):
    """(resident, level, free) over the whole disc.

    `free` here is what NO area writes and the display does not own, so
    a texture placed in it survives everywhere. That is the strictest
    reading and the one a model meant for every level needs."""
    shards = chunk_shards(idx_path, img_path)
    resident = claims_of(shards, ALWAYS_RESIDENT)
    level = claims_of(shards, [c for c in shards if c not in ALWAYS_RESIDENT])
    return resident, level, free_for(shards, list(shards))


def free_rects(free, width, height, pages=None, limit=64, align=1):
    """Where a `width` x `height` halfword block fits in `free`: [(x, y, page), ...].

    `pages` limits the search to those texture pages. A block must lie inside ONE page, because a UV
    is a byte within its page. `align` makes x a multiple of it, from VRAM's left edge; a palette
    needs 16, because its address stores x/16.
    """
    out = []
    for page in sorted(pages if pages is not None else range(32)):
        column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        first_row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
        if width > psx_vram.PAGE_HALFWORDS or height > psx_vram.PAGE_ROWS:
            continue
        block = free[first_row : first_row + psx_vram.PAGE_ROWS, column : column + psx_vram.PAGE_HALFWORDS]
        rows, columns = block.shape
        # The page's own left edge is a multiple of 64 halfwords, so an
        # x aligned within the page is aligned in VRAM too.
        step = max(1, align)
        for y in range(rows - height + 1):
            band = block[y : y + height, :].all(axis=0)
            x = 0
            while x <= columns - width:
                if x % step == 0 and band[x : x + width].all():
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
        _tr("used by both: {0} halfwords").format(int((resident & level).sum())),
        _tr('free: {0} halfwords').format(int(free.sum())),
    ]
    for page in range(32):
        column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
        block = free[row : row + psx_vram.PAGE_ROWS, column : column + psx_vram.PAGE_HALFWORDS]
        if block.any():
            lines.append(_tr('  page {0}: {1} free of {2}').format(page, int(block.sum()), block.size))
    return "\n".join(lines)
