"""Draws BGMP backgrounds from VRAM, as PIL images. No Qt here.

The texture page is coloured once per palette the map uses, and the tiles are cropped out of that.

`page_y_offset` shifts the tile grid inside the texture page. AREA_04 needs 8 rows and every other
background 0. The offset is not in the file; detect_page_y_offset() finds it from the picture.

`phase` rotates the colours of a cycling palette, such as the glitter on AREA_04's sea. It shows
what the cycle looks like, not the game's real speed or direction.
"""

import colorsys
from collections import Counter

from PIL import Image, ImageDraw

from psx.vram import PAGE_BYTES, VRAM_STRIDE, check_vram, page_origin, read_palette
from formats.level_background.bgmp_parser import PAGE_TILES, PALETTE_STRIDE, TILE

PAGE_SIZE = 256

# A run counts as cycling if it has this length, steps of at most this size, and steps this even.
# Tested on the disc: it accepts the sea palettes (8 entries, every step 40) and the two other
# closed rings, and rejects ordinary gradients, whose ends do not connect.
MIN_CYCLE_LEN = 6
MAX_CYCLE_STEP = 64
MAX_CYCLE_SPREAD = 8

# Same golden-ratio hue trick as scld_render.entry_color and
# sprt_render.piece_color - consecutive palettes land far apart on the
# wheel instead of fading into each other.
GOLDEN_RATIO_CONJUGATE = 0.6180339887498949


def palette_color(index, saturation=0.55, value=0.9):
    """A palette's stand-in colour, used when there's no VRAM to sample."""
    r, g, b = colorsys.hsv_to_rgb((index * GOLDEN_RATIO_CONJUGATE) % 1.0, saturation, value)
    return int(r * 255), int(g * 255), int(b * 255)


def detect_palette_cycle(colors):
    """The palette's cycling run as (start, length), or None.

    Looks for the longest run of colours that forms a closed loop: small, even steps, with the last
    entry one step from the first. In an ordinary gradient the ends are far apart. A colour may
    appear twice, because the sea palettes go up and back down.
    """
    for start in range(len(colors)):
        for length in range(len(colors), MIN_CYCLE_LEN - 1, -1):
            if start + length > len(colors):
                continue
            run = colors[start : start + length]
            steps = [_color_step(run[i], run[(i + 1) % length]) for i in range(length)]
            if min(steps) == 0 or max(steps) > MAX_CYCLE_STEP or max(steps) - min(steps) > MAX_CYCLE_SPREAD:
                continue
            return start, length
    return None


def _color_step(a, b):
    return max(abs(a[i] - b[i]) for i in range(3))


def _lcm(a, b):
    from math import gcd

    return a * b // gcd(a, b)


def detect_page_y_offset(bgmp, textures):
    """The vertical offset of this background's tile grid inside its texture page.

    The most used tile is always a plain area of sky or water, so the correct offset is the one that
    makes it a single colour. If the result is not clear, 0 is returned.
    """
    if textures is None or not bgmp.tiles:
        return 0
    raw = Counter(tile.raw for tile in bgmp.tiles).most_common(1)[0][0]
    page_x, page_y, palette = (raw & 0x0F) * TILE, raw & 0xF0, raw >> 8
    colors = textures.palette(bgmp, palette)
    indices = textures.indices(bgmp.texpage)

    uniform = []
    for offset in range(TILE):
        seen = {
            colors[indices[((page_y + offset + y) % PAGE_SIZE) * PAGE_SIZE + page_x + x]][:3]
            for y in range(TILE)
            for x in range(TILE)
        }
        if len(seen) == 1:
            uniform.append(offset)
    if not uniform or 0 in uniform:
        return 0
    return uniform[0] if len(uniform) == 1 else 0


class BackgroundTextures:
    """One area's decompressed VRAM, with the tile page's texel indices
    read once and each palette's coloured copy of it kept as it's asked
    for."""

    def __init__(self, vram_bytes, transparent_zero=False):
        self.vram = check_vram(vram_bytes)
        # Backgrounds are drawn opaque, so colour 0 is black and not transparent as in sprites. This
        # can be switched to see which tiles are empty.
        self.transparent_zero = transparent_zero
        self._indices = {}
        self._pages = {}
        self._palettes = {}
        self._cycles = {}

    def indices(self, texpage):
        """The page's 65536 4bpp texel indices, row by row."""
        cached = self._indices.get(texpage)
        if cached is not None:
            return cached
        byte_x, row0 = page_origin(texpage)
        out = []
        for row in range(PAGE_SIZE):
            base = (row0 + row) * VRAM_STRIDE + byte_x
            for byte in self.vram[base : base + PAGE_BYTES]:
                out.append(byte & 0x0F)
                out.append(byte >> 4)
        self._indices[texpage] = out
        return out

    def palette(self, bgmp, index, phase=0):
        """Palette `index` of this file's stack, as RGBA tuples.

        `phase` rotates the palette's cycling run, if it has one; every
        other entry stays put. See this module's docstring for what the
        phase does and doesn't claim."""
        colors = self._base_palette(bgmp, index)
        if not phase:
            return colors
        cycle = self.cycle(bgmp, index)
        if cycle is None:
            return colors
        start, length = cycle
        shift = phase % length
        run = colors[start : start + length]
        return colors[:start] + run[shift:] + run[:shift] + colors[start + length :]

    def _base_palette(self, bgmp, index):
        key = (bgmp.clut, index)
        colors = self._palettes.get(key)
        if colors is None:
            colors = self._palettes[key] = read_palette(
                self.vram, bgmp.clut_address + index * PALETTE_STRIDE, transparent_zero=self.transparent_zero
            )
        return colors

    def cycle(self, bgmp, index):
        """This palette's cycling run as (start, length), or None."""
        key = (bgmp.clut, index)
        if key not in self._cycles:
            self._cycles[key] = detect_palette_cycle([c[:3] for c in self._base_palette(bgmp, index)])
        return self._cycles[key]

    def cycle_length(self, bgmp, palettes):
        """Number of phases until all cycling palettes in `palettes` are at their start again: the
        length of one loop of the background. 1 when nothing cycles.
        """
        total = 1
        for index in palettes:
            cycle = self.cycle(bgmp, index)
            if cycle is not None:
                total = _lcm(total, cycle[1])
        return total

    def is_blank_palette(self, bgmp, index):
        """Whether a palette is entirely black, as in VRAM where nothing was loaded. Three
        backgrounds on the retail disc use palettes that their own area does not load, so they
        are drawn black. The viewer reports this, so that it is not mistaken for a decoding
        error.
        """
        return all(color[:3] == (0, 0, 0) for color in self.palette(bgmp, index))

    def page_image(self, bgmp, palette_index, phase=0):
        """The whole 256x256 tile page, coloured with one palette."""
        key = (bgmp.texpage, bgmp.clut, palette_index, self.transparent_zero, phase)
        cached = self._pages.get(key)
        if cached is not None:
            return cached
        colors = self.palette(bgmp, palette_index, phase)
        image = Image.new("RGBA", (PAGE_SIZE, PAGE_SIZE))
        image.putdata([colors[i] for i in self.indices(bgmp.texpage)])
        self._pages[key] = image
        return image


def render_background(bgmp, textures, page_y_offset=0, phase=0):
    """The whole background as one image, tile by tile.

    `page_y_offset` shifts every tile's source rows inside the page and `phase` turns the cycling
    palettes; see the module docstring. Without `textures` each tile is a flat block in its
    palette's colour.
    """
    width, height = bgmp.pixel_size
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if textures is None:
        draw = ImageDraw.Draw(canvas)
        for tile in bgmp.tiles:
            x, y = tile.col * TILE, tile.row * TILE
            r, g, b = palette_color(tile.palette)
            draw.rectangle((x, y, x + TILE - 1, y + TILE - 1), fill=(r, g, b, 90), outline=(r, g, b, 190))
        return canvas

    for tile in bgmp.tiles:
        page = textures.page_image(bgmp, tile.palette, phase)
        top = (tile.page_y + page_y_offset) % PAGE_SIZE
        if top + TILE <= PAGE_SIZE:
            cell = page.crop((tile.page_x, top, tile.page_x + TILE, top + TILE))
        else:
            # An offset tile against the bottom of the page wraps back
            # to the top, the same way the hardware's V does.
            cell = Image.new("RGBA", (TILE, TILE))
            split = PAGE_SIZE - top
            cell.paste(page.crop((tile.page_x, top, tile.page_x + TILE, PAGE_SIZE)), (0, 0))
            cell.paste(page.crop((tile.page_x, 0, tile.page_x + TILE, TILE - split)), (0, split))
        canvas.paste(cell, (tile.col * TILE, tile.row * TILE))
    return canvas


def render_page(bgmp, textures, palette_index, page_y_offset=0, phase=0):
    """The source texture page coloured with one palette.

    Shifted up by `page_y_offset`, so that the cells match a 16-pixel grid and the positions used in
    the tile map.
    """
    if textures is None:
        image = Image.new("RGBA", (PAGE_SIZE, PAGE_SIZE), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        r, g, b = palette_color(palette_index)
        for cell in range(PAGE_TILES * PAGE_TILES):
            x, y = (cell % PAGE_TILES) * TILE, (cell // PAGE_TILES) * TILE
            draw.rectangle((x, y, x + TILE - 1, y + TILE - 1), outline=(r, g, b, 150))
        return image
    page = textures.page_image(bgmp, palette_index, phase)
    offset = page_y_offset % PAGE_SIZE
    if not offset:
        return page
    rolled = Image.new("RGBA", (PAGE_SIZE, PAGE_SIZE))
    rolled.paste(page.crop((0, offset, PAGE_SIZE, PAGE_SIZE)), (0, 0))
    rolled.paste(page.crop((0, 0, PAGE_SIZE, offset)), (0, PAGE_SIZE - offset))
    return rolled


def palette_swatch(bgmp, textures, palette_index, cell=12):
    """A 16-colour strip for one palette, for the palette list."""
    image = Image.new("RGBA", (cell * 16, cell), (0, 0, 0, 255))
    if textures is None:
        r, g, b = palette_color(palette_index)
        ImageDraw.Draw(image).rectangle((0, 0, image.width - 1, cell - 1), fill=(r, g, b, 255))
        return image
    draw = ImageDraw.Draw(image)
    for i, color in enumerate(textures.palette(bgmp, palette_index)):
        draw.rectangle((i * cell, 0, i * cell + cell - 1, cell - 1), fill=color[:3] + (255,))
    return image
