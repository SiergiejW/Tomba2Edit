"""Exports the font and menu page of TOMBA2.IMG to a PNG, and reads it back.

The page is chunk 0 of the IMG, 256x256 at 4 bits, at x 3840, y 256 in VRAM on every build.

    rows   0.. 39   system font, 8x8
    rows  40..167   dialogue font, 8x16, 32 glyphs a row, `code = row * 32 + column`.
                    Its first row differs between builds; find_glyph_top() finds it
    rows 168..223   menu words drawn as pictures (Items, Event, Full!!), any width
    rows 224..255   palettes, 16 RGB555 colours each, four to a VRAM row

The PNG is indexed: a pixel's value is the 4-bit index the game uses. Its palette is only there so
the picture can be read in an image editor.
"""

import os
import struct

from PIL import Image

from formats.textures.img_codec import compress, decompress, read_chunk_header
from gui.i18n import tr as _tr, N_

# Position and size of the page.
FONT_CHUNK = 0
PAGE_X = 3840  # in 4bpp texels
PAGE_Y = 256
PAGE_W = 256
PAGE_H = 256

# The dialogue frame, and the palette it is drawn with. Three 18x16 pieces are next to each other in
# the page: a shallow top, a section with the two side edges, and a deeper top. The box is built
# from these.
FRAME_Y = 136
FRAME_X = 176
FRAME_PIECE_W = 18
FRAME_PIECE_H = 16
FRAME_PIECES = (11, 35, 59)  # x offsets from FRAME_X
FRAME_CLUT = (255, 2)  # row, slot

# The Japanese page's box, which is not those pieces at all - see
# read_jp_frame(). Nine cells of the system font's own grid, three to a
# row, making one upright 24x24 nine-slice.
JP_FRAME_CELL = 0x117
JP_FRAME_ACROSS = 3
JP_FRAME_SIDE = 24
JP_FRAME_BORDER = 6  # left and right, three of them blank
JP_FRAME_EDGE_H = 8  # rows in the top and bottom edges

# The system font and the position of the CLUTs. Rows are page rows.
SYSTEM_TOP = 0
SYSTEM_H = 8
# The palettes start at row 240 on every disc. Rows 224-239 are empty on the US page but hold
# artwork on the PAL ones.
CLUT_TOP = 240
CLUT_ENTRIES = 16

# The dialogue font's grid - see the module docstring. Its first row differs between builds, because
# the European ones have two extra rows of accented capitals and lowercase.
GLYPH_TOP = 40
GLYPH_W = 8
GLYPH_H = 16
GLYPH_COLS = 32

# Row 1 of the grid is "@ABC..." on every Latin build, so the grid is located by searching for this
# row.
_ANCHOR_CODE = 0x20
_ANCHOR_ROW = 1

# A 16-step grey ramp for exported pages. Index 0 is transparent.
_PALETTE = []
for _i in range(16):
    _v = 0 if _i == 0 else 40 + _i * 14
    _PALETTE += [_v, _v, _v]
_PALETTE += [0] * (768 - len(_PALETTE))


class PageSpec:
    """One 4bpp page in the IMG, and where its chunk goes in VRAM.

    There are two: the font page, and the title screen, whose menu (New Game, Options and so on) is
    artwork in chunk 2. `clut_top` is a row within the page, not in VRAM.
    """

    def __init__(self, chunk, x, y, width, height, clut_top, name):
        self.chunk = chunk
        self.x = x  # in 4bpp texels
        self.y = y
        self.width = width
        self.height = height
        self.clut_top = clut_top
        self.name = name

    def __repr__(self):
        return "PageSpec(%r, chunk %d)" % (self.name, self.chunk)


# The two pages that can be edited. FONTS is the default everywhere.
FONTS = PageSpec(FONT_CHUNK, PAGE_X, PAGE_Y, PAGE_W, PAGE_H, CLUT_TOP, N_("Fonts"))
# Chunk 2, AREA_02. The art is 1024x240 at VRAM y256. The palettes are in a separate shard, 1024x5
# at y507, with space for 80 palettes, of which five are used. With the page extended down to y512
# the palettes are at rows 251-255 of it, as on the font page.
TITLE = PageSpec(2, 2560, 256, 1024, 256, 251, N_("Main Title"))


class FontPageError(ValueError):
    """Raised when a page can't be read or written."""


def _chunk_bounds(cd_folder, chunk=FONT_CHUNK):
    idx_path = os.path.join(cd_folder, "TOMBA2.IDX")
    with open(idx_path, "rb") as idx:
        idx.seek(chunk * 0x800)
        img_start, img_end = struct.unpack("<2I", idx.read(8))
    return img_start, img_end


def _shards_covering_page(shards, spec=None):
    """Which shards of the chunk fall inside the page, with where each
    one lands in it.

    Shard x and width are in 16-bit words; at 4bpp a word is four
    texels."""
    spec = spec or FONTS
    out = []
    for i, (x, y, w, h, packed) in enumerate(shards):
        tx = x * 4
        tw = w * 4
        if tx + tw <= spec.x or tx >= spec.x + spec.width:
            continue
        if y + h <= spec.y or y >= spec.y + spec.height:
            continue
        out.append((i, (x, y, w, h, packed), tx - spec.x, y - spec.y, tw, h))
    return out


def read_page(cd_folder, spec=None):
    """A page as a list of rows of 4-bit indices."""
    spec = spec or FONTS
    img_start, img_end = _chunk_bounds(cd_folder, spec.chunk)
    with open(os.path.join(cd_folder, "TOMBA2.IMG"), "rb") as img:
        img.seek(img_start)
        data = img.read(img_end - img_start)
    shards, pos = read_chunk_header(data)

    page = [[0] * spec.width for _ in range(spec.height)]
    offsets = {}
    at = pos
    for i, (x, y, w, h, packed) in enumerate(shards):
        offsets[i] = at
        at += packed

    for i, (x, y, w, h, packed), px, py, tw, th in _shards_covering_page(shards, spec):
        pixels = decompress(data, offsets[i], packed, w)
        stride = w * 2
        for row in range(th):
            if not 0 <= py + row < spec.height:
                continue
            base = row * stride
            for byte in range(stride):
                if base + byte >= len(pixels):
                    break
                value = pixels[base + byte]
                for half in range(2):
                    col = px + byte * 2 + half
                    if 0 <= col < spec.width:
                        page[py + row][col] = (value >> (4 * half)) & 0x0F
    return page


def read_cluts(cd_folder, spec=None):
    """The palettes stored in the page, as lists of 16 (r, g, b, a).

    They are 16-bit words and not 4-bit texels, so they are read from VRAM directly. PSX colour is
    RGB555 with the top bit marking semi-transparency; 0 is transparent.
    """
    spec = spec or FONTS
    return read_cluts_from(read_page(cd_folder, spec), spec)


def read_cluts_from(page, spec=None):
    """The palettes of a page that is already loaded.

    Used after a palette was edited, for example when an 8bpp picture was replaced, so that the view
    shows the new colours without reading the disc again.
    """
    spec = spec or FONTS
    out = []
    for row in range(spec.clut_top, spec.height):
        words = []
        line = page[row]
        # Four texels make one 16-bit word, low nibble first.
        for w in range(spec.width // 4):
            i = w * 4
            words.append(line[i] | (line[i + 1] << 4) | (line[i + 2] << 8) | (line[i + 3] << 12))
        for c in range(0, len(words), CLUT_ENTRIES):
            block = words[c : c + CLUT_ENTRIES]
            if len(block) < CLUT_ENTRIES or not any(block):
                continue
            out.append((row, c // CLUT_ENTRIES, [_rgb555(v) for v in block]))
    return out


def _rgb555(word):
    """One PSX colour word as (r, g, b, a), 0-255.

    The top bit marks the colour semi-transparent, which in the mode the
    dialogue box uses means half the colour over half the background, so
    it comes back at alpha 128. The frame's interior greys are the only
    place in the page that sets it; the glyph palettes are all opaque."""
    if word == 0:
        return (0, 0, 0, 0)
    r = (word & 0x1F) * 255 // 31
    g = ((word >> 5) & 0x1F) * 255 // 31
    b = ((word >> 10) & 0x1F) * 255 // 31
    return (r, g, b, 128 if word & 0x8000 else 255)


def export_png(cd_folder, path, clut=None, spec=None):
    """Write the page to `path` as an indexed PNG.

    `clut` is a list of 16 (r, g, b, a) from read_cluts(); without it the palette is a grey ramp.
    The pixels are the page's 4-bit indices either way, so the file can be imported back.
    """
    spec = spec or FONTS
    page = read_page(cd_folder, spec)
    image = Image.new("P", (spec.width, spec.height))
    alphas = None
    if clut:
        flat = []
        for r, g, b, _a in clut:
            flat += [r, g, b]
        flat += [0] * (768 - len(flat))
        image.putpalette(flat)
        # The alpha is also written to the file, as a tRNS chunk. Without it index 0 would be opaque
        # black, and editors that convert the file to RGBA would make every transparent texel a
        # solid colour.
        alphas = bytes(a for _r, _g, _b, a in clut)
    else:
        image.putpalette(_PALETTE)
    image.putdata([v for row in page for v in row])
    if alphas:
        image.save(path, transparency=alphas)
    else:
        image.save(path)
    return path


def _palettes_match(image, clut):
    """Whether an indexed PNG still has the palette it was exported with.

    If it does, its pixel values are the page's 4-bit indices. If it does not, an editor has changed
    the palette and the indices cannot be used directly.
    """
    if not clut or image.mode != "P":
        return False
    raw = image.getpalette() or []
    for index, (r, g, b, _a) in enumerate(clut[:16]):
        at = index * 3
        if raw[at : at + 3] != [r, g, b]:
            return False
    return True


def _index_of(pixel, clut):
    """The palette entry an imported RGBA pixel becomes."""
    if pixel[3] < 8:
        return 0
    want = pixel[:3]
    best, at = None, 0
    for index, entry in enumerate(clut[:16]):
        if not entry[3]:
            continue
        gap = sum(abs(a - b) for a, b in zip(want, entry[:3]))
        if gap == 0:
            return index
        if best is None or gap < best:
            best, at = gap, index
    return at


def import_png(cd_folder, path, spec=None, clut=None, keep_cluts=True):
    """Read a PNG back into the page and rewrite the IMG.

    From `spec.clut_top` down the rows are palettes, four texels per colour (see read_cluts_from).
    An image editor may renumber the pixels when it saves, which would damage them. Those rows are
    taken from the disc, and the glyphs are matched by colour if the file's palette has changed.
    `keep_cluts=False` imports the palette rows too; only use it with a PNG that nothing else has
    saved.
    """
    spec = spec or FONTS
    image = Image.open(path)
    if image.size != (spec.width, spec.height):
        raise FontPageError(
            _tr('{0} is {1}x{2}, and {3} is {4}x{5}.').format(
                os.path.basename(path), image.size[0], image.size[1], _tr(spec.name), spec.width, spec.height
            )
        )

    exact = image.mode == "P" and (clut is None or _palettes_match(image, clut))
    if exact:
        page = list(image.getdata())
    elif clut:
        rgba = image.convert("RGBA")
        page = [_index_of(pixel, clut) for pixel in rgba.getdata()]
    else:
        raise FontPageError(
            _tr(
                "{0} is mode {1} and no palette was given, so its pixels cannot be converted to "
                "CLUT indices."
            ).format(os.path.basename(path), image.mode)
        )

    if keep_cluts and spec.clut_top < spec.height:
        disc = read_page(cd_folder, spec)
        for row in range(spec.clut_top, spec.height):
            at = row * spec.width
            page[at : at + spec.width] = disc[row]

    return write_page(cd_folder, page, what=os.path.basename(path), spec=spec)


def write_page(cd_folder, page, what=N_("the page"), spec=None):
    """Write a page back into the IMG. `page` is 256 rows of 4-bit
    indices, or one flat sequence of PAGE_W * PAGE_H of them.

    Only the shards the page covers are re-compressed; every other shard keeps its original bytes. A
    shard is rejected if it no longer fits in its space, and nothing is written.
    """
    if page and isinstance(page[0], (list, tuple)):
        page = [v for row in page for v in row]
    else:
        page = list(page)
    spec = spec or FONTS
    if len(page) != spec.width * spec.height:
        raise FontPageError(
            _tr('{0} has {1} pixels; {2} is {3}.').format(
                what, len(page), _tr(spec.name), spec.width * spec.height
            )
        )
    if max(page) > 15:
        raise FontPageError(
            _tr('{0} uses index {1}; the page is 4bpp, so only 0-15 exist.').format(what, max(page))
        )

    img_start, img_end = _chunk_bounds(cd_folder, spec.chunk)
    img_path = os.path.join(cd_folder, "TOMBA2.IMG")
    with open(img_path, "rb") as img:
        img.seek(img_start)
        data = bytearray(img.read(img_end - img_start))
    shards, pos = read_chunk_header(data)

    offsets = {}
    at = pos
    for i, (x, y, w, h, packed) in enumerate(shards):
        offsets[i] = at
        at += packed

    rebuilt = {}
    for i, (x, y, w, h, packed), px, py, tw, th in _shards_covering_page(shards, spec):
        pixels = bytearray(decompress(data, offsets[i], packed, w))
        stride = w * 2
        for row in range(th):
            if not 0 <= py + row < spec.height:
                continue
            base = row * stride
            for byte in range(stride):
                if base + byte >= len(pixels):
                    break
                lo_col = px + byte * 2
                hi_col = lo_col + 1
                value = pixels[base + byte]
                if 0 <= lo_col < spec.width:
                    value = (value & 0xF0) | page[(py + row) * spec.width + lo_col]
                if 0 <= hi_col < spec.width:
                    value = (value & 0x0F) | (page[(py + row) * spec.width + hi_col] << 4)
                pixels[base + byte] = value
        packed_new = compress(bytes(pixels), w)
        if len(packed_new) > packed:
            raise FontPageError(
                _tr(
                    "Edited shard {0} needs {1} bytes and has {2}. Nothing was written. A "
                    "simpler shape or a smaller edit compresses better and will fit."
                ).format(i, len(packed_new), packed)
            )
        rebuilt[i] = packed_new

    for i, packed_new in rebuilt.items():
        _x, _y, _w, _h, packed = shards[i]
        start = offsets[i]
        data[start : start + packed] = packed_new + bytes(packed - len(packed_new))

    with open(img_path, "r+b") as img:
        img.seek(img_start)
        img.write(bytes(data))
    return len(rebuilt)


def find_glyph_top(page, reference=None):
    """Where this page's dialogue grid starts: (top, how well it matched, 0.0-1.0).

    It slides the reference build's "@ABC..." row over the page and takes the best fit. `reference`
    is that row, from glyph_row(); without it the result is GLYPH_TOP.
    """
    if reference is None:
        return GLYPH_TOP, 0.0
    best_top, best_score = GLYPH_TOP, -1.0
    for top in range(PAGE_H - GLYPH_H):
        same = 0
        for y in range(GLYPH_H):
            row = page[top + y]
            same += sum(1 for x in range(PAGE_W) if row[x] == reference[y][x])
        score = same / (GLYPH_H * PAGE_W)
        if score > best_score:
            best_score, best_top = score, top
    return best_top - _ANCHOR_ROW * GLYPH_H, best_score


def glyph_row(page, row, top=GLYPH_TOP):
    """One whole row of the grid, for use as a reference."""
    y = top + row * GLYPH_H
    return tuple(tuple(page[y + i]) for i in range(GLYPH_H))


def read_jp_frame(cd_folder, clut=FRAME_CLUT):
    """The Japanese page's box, as one 24x24 image of (r, g, b, a) rows.

    It is a plain nine-slice, the right way up, in nine cells of the system font's grid,
    0x117..0x11F, three to a row. It has a six-pixel border on either side (three of them blank),
    eight rows of edge at the top and bottom, and a gradient down the middle eight.
    """
    page = read_page(cd_folder)
    palette = None
    for row, slot, pal in read_cluts(cd_folder):
        if (row, slot) == clut:
            palette = pal
            break
    if palette is None:
        return []
    out = []
    for y in range(JP_FRAME_SIDE):
        cell_row, iy = divmod(y, SYSTEM_H)
        line = []
        for x in range(JP_FRAME_SIDE):
            cell_col, ix = divmod(x, GLYPH_W)
            code = JP_FRAME_CELL + cell_row * JP_FRAME_ACROSS + cell_col
            cy, cx = divmod(code, GLYPH_COLS)
            line.append(palette[page[cy * SYSTEM_H + iy][cx * GLYPH_W + ix]])
        out.append(line)
    return out


def read_frame(cd_folder, clut=FRAME_CLUT, frame_top=FRAME_Y):
    """The frame's three pieces as lists of (r, g, b, a) rows: the top, the sides and the bottom.
    The game builds its boxes out of them.

    `clut` picks the kind of box: (255, 2) is the grey dialogue box, (255, 3) the pink one of item
    notices, (254, 3) the pale yellow of control hints. `frame_top` is where the pieces are on the
    page; see FRAME_TOP in formats/text/dicts.py for the other builds.
    """
    page = read_page(cd_folder)
    palette = None
    for row, slot, pal in read_cluts(cd_folder):
        if (row, slot) == clut:
            palette = pal
            break
    if palette is None:
        return []
    out = []
    for x0 in FRAME_PIECES:
        piece = []
        for y in range(FRAME_PIECE_H):
            line = []
            for x in range(FRAME_PIECE_W):
                index = page[frame_top + y][FRAME_X + x0 + x]
                line.append(palette[index])
            piece.append(line)
        out.append(piece)
    return out


def glyph_box(code, top=GLYPH_TOP):
    """(left, top, right, bottom) of one dialogue-font glyph in the page,
    or None for a code the grid doesn't reach."""
    row, col = divmod(code, GLYPH_COLS)
    top = top + row * GLYPH_H
    if top + GLYPH_H > PAGE_H:
        return None
    left = col * GLYPH_W
    return (left, top, left + GLYPH_W, top + GLYPH_H)


def get_glyph(page, code, top=GLYPH_TOP):
    """One glyph's pixels as a list of GLYPH_H rows, or None if the code
    is off the grid."""
    box = glyph_box(code, top)
    if box is None:
        return None
    left, gtop, right, bottom = box
    return [list(page[y][left:right]) for y in range(gtop, bottom)]


def set_glyph(page, code, cell, top=GLYPH_TOP):
    """Put `cell` - GLYPH_H rows of GLYPH_W indices - at `code`.

    Edits `page` in place and returns it, so several glyphs can be set
    before one write_page() call sends them all to the disc together."""
    box = glyph_box(code, top)
    if box is None:
        raise FontPageError(_tr('Code {0} is not on the grid.').format(code))
    left, gtop, right, bottom = box
    if len(cell) != GLYPH_H or any(len(r) != GLYPH_W for r in cell):
        raise FontPageError(
            _tr('A glyph is {0}x{1}; got {2}x{3}.').format(
                GLYPH_W, GLYPH_H, len(cell[0]) if cell else 0, len(cell)
            )
        )
    for y, row in enumerate(cell):
        page[gtop + y][left:right] = list(row)
    return page


def glyphs(page, top=GLYPH_TOP):
    """{code: tuple of rows} for every glyph the dialogue grid covers."""
    out = {}
    code = 0
    while True:
        box = glyph_box(code, top)
        if box is None:
            return out
        left, gtop, right, bottom = box
        out[code] = tuple(tuple(page[y][left:right]) for y in range(gtop, bottom))
        code += 1
