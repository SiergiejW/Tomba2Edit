"""Reconstructing what a page of VRAM would actually look like drawn.

VRAM itself carries no palette - the same 256x256 page is read through
however many different CLUTs the disc's own models, sprites and
backgrounds happen to point at it with, which is why the plain view
(psx.vram_viewer.vram_index_image) is flat grey index values rather
than colour. This walks every asset one area's own data can name - its
MDAT room geometry, its SMST models (including trail ones, which is
where most character models actually live), its SPRT banks and its
BGMP backgrounds - and paints each patch of a texture page with the
very palette that asset draws it through, which is the closest a
static VRAM view can get to "how it actually looks" without running
the game.

A texel may be drawn with multiple palettes. The preview resolves those
locally, keeping the palettes of neighbouring textures independent.
The IMG browser adds the sprite tables and palette banks from its disc.
"""
import os
import struct

from formats.archive import format_detect
from psx import vram as psx_vram

# Alignment of the packed model textures.
CELL = 8

_KINDS = ("SMST", "BGMP", "SPRT", "MDAT")


class Patch:
    """Source rectangle and CLUT, in the same units as an SPRT piece."""

    __slots__ = ("u0", "v0", "ww", "hh", "hflip", "vflip",
                "page_byte_x", "page_row0", "clut_address", "clut_index",
                "is_8bpp", "__weakref__")

    def __init__(self, page, clut_address, u0, v0, w, h, eight_bit=False):
        self.u0, self.v0 = u0 % psx_vram.UV_WRAP, v0 % psx_vram.UV_WRAP
        self.ww, self.hh = w, h
        self.hflip = self.vflip = False
        self.page_byte_x, self.page_row0 = psx_vram.page_origin(page)
        self.clut_address = clut_address
        # The CLUT word, which VRAMTextures caches palettes by - masking
        # the byte address gave palettes 0x10000 apart one key, and the
        # town's grass came out in a water palette.
        x, y = psx_vram.clut_address_xy(clut_address)
        self.clut_index = (y << 6) | (x >> 4)
        self.is_8bpp = eight_bit

    @property
    def dest(self):
        """(x, y) this patch's own top-left corner lands at in the
        4096x512 texel atlas psx.vram_viewer's images use."""
        # The preview canvas is the 4bpp interpretation of physical VRAM:
        # four pixels per halfword. u0 is relative to the page and was
        # previously omitted, which piled every coloured patch at the left
        # edge of its page. An 8bpp texel occupies two of these display pixels.
        scale = 2 if self.is_8bpp else 1
        return self.page_byte_x * 2 + self.u0 * scale, self.page_row0 + self.v0


def regions_from_polygons(polygons):
    """[Patch] from an SMST or MDAT model's own parsed polygon list -
    one per face, its box the face's own UV corners rather than the
    whole page, so two faces on the same page through different CLUTs
    do not overwrite each other."""
    out = []
    for poly in polygons or ():
        texels = poly.get("texels")
        if not texels:
            continue
        us = [u for u, _v in texels]
        vs = [v for _u, v in texels]
        u0, u1 = min(us), max(us) + 1
        v0, v1 = min(vs), max(vs) + 1
        if u1 <= u0 or v1 <= v0:
            continue
        out.append(Patch(poly["page"], poly["clut"], u0, v0,
                         u1 - u0, v1 - v0))
    return out


def regions_from_sprt(sprt_data):
    """[Patch] from a parsed SPRT bank - one per piece, exactly the box
    and flip state it draws (flips undone by u0/v0 already, per
    SpritePiece's own doc, so a plain unflipped Patch reads the same
    source texels either way)."""
    out = []
    for sprite in sprt_data.sprites:
        for piece in sprite.pieces:
            if piece.ww <= 0 or piece.hh <= 0:
                continue
            out.append(Patch(piece.texpage, piece.clut_address,
                             piece.u0, piece.v0, piece.ww, piece.hh,
                             eight_bit=piece.is_8bpp))
    return out


def regions_from_bgmp(bgmp):
    """[Patch] from a parsed BGMP background - one per tile, through that
    tile's own palette.

    A tile does not have to use the file's own base CLUT: BGMPTile.raw
    carries a palette index of its own into the PALETTE_COUNT palettes
    stacked below it (see formats/background/bgmp_parser.py). One box per palette
    covering all its tiles painted over tiles of other palettes lying
    between them - Ranch Summit's and the Town of Fishermen's skies in
    the wrong colours."""
    from formats.background.bgmp_parser import PALETTE_STRIDE, TILE

    seen, out = set(), []
    for tile in bgmp.tiles:
        key = (tile.page_x, tile.page_y, tile.palette)
        if key in seen:
            continue
        seen.add(key)
        clut = bgmp.clut_address + tile.palette * PALETTE_STRIDE
        out.append(Patch(bgmp.texpage, clut, tile.page_x, tile.page_y, TILE, TILE))
    return out


# --------------------------------------------------------------------
# Finding an area's own assets
# --------------------------------------------------------------------

def _sdat_entries(idx_path, dat_path, chunk_index):
    """[(address, size)] for every non-empty file this area's own SDAT
    table names - not its trailer, which _area_blobs adds separately."""
    with open(idx_path, "rb") as idx:
        idx.seek(chunk_index * 0x800)
        _img_s, _img_e, dat_start, dat_end, count = struct.unpack(
            "<5I", idx.read(20))
        if not count:
            return []
        raw = idx.read(count * 4)
    pointers = struct.unpack(f"<{count}I", raw)
    offsets = [v & 0xFFFFFF for v in pointers]
    out = []
    for i, off in enumerate(offsets):
        nxt = offsets[i + 1] if i + 1 < count else dat_end - dat_start
        size = nxt - off
        if size > 0x10:
            out.append((dat_start + off, size))
    return out


def area_regions(idx_path, dat_path, chunk_index):
    """Every Patch this area's own SDAT and trailer can account for -
    its MDAT room(s), its SMST models (trail ones included, which is
    where almost every character lives), its SPRT banks and its BGMP
    backgrounds.

    Not cheap - it parses every one of those files - so a caller
    showing this more than once should cache the result per area."""
    from gui.level.level_scene import trail_files
    from formats.geometry.mdat import area_mdat_entries, exportMDAT
    from formats.models.smst_parser import texture_polygons
    from formats.sprites.sprt_parser import parse_sprt
    from formats.background.bgmp_parser import parse_bgmp
    from formats.archive.format_detect import FormatError

    regions = []

    rooms = set()
    # MDAT first, so a room's own floor and walls are what a texture
    # actually placed there overrides, not the other way round.
    try:
        for _i, dat_start, offset, _size in area_mdat_entries(
                idx_path, dat_path, chunk_index):
            try:
                model = exportMDAT(dat_start + offset, dat_path)
                regions += regions_from_polygons(model.get("polygons"))
                rooms.add(dat_start + offset)
            except (OSError, ValueError, struct.error, IndexError):
                continue
    except (OSError, struct.error):
        pass

    entries = _sdat_entries(idx_path, dat_path, chunk_index)
    try:
        entries += trail_files(idx_path, chunk_index)
    except (OSError, struct.error):
        pass

    # Water Temple and some secondary rooms live in TRAIL, outside SDAT.
    with open(dat_path, "rb") as dat:
        for address, size in dict.fromkeys(entries):
            if address in rooms:
                continue
            dat.seek(address)
            blob = dat.read(size)
            match = format_detect.best(blob)
            if not match or match.kind not in _KINDS:
                continue
            try:
                if match.kind == "MDAT":
                    model = exportMDAT(address, dat_path)
                    regions += regions_from_polygons(model.get("polygons"))
                elif match.kind == "SMST":
                    # The IMG viewer needs the packet UVs, not mesh vertices,
                    # vertex colours, bounds or per-face drawing order.
                    regions += regions_from_polygons(texture_polygons(blob, range(32)))
                elif match.kind == "SPRT":
                    regions += regions_from_sprt(parse_sprt(blob))
                elif match.kind == "BGMP":
                    regions += regions_from_bgmp(parse_bgmp(blob))
            except (FormatError, ValueError, struct.error, IndexError, OSError):
                continue
    return regions


def regions_from_captured(polys, uv_frames=None):
    """[Patch] from polygons actor_sim captured being drawn - (corners,
    uvs, colours, CLUT word, blended, page word) - each box also at every
    UV step its CLUT's `uv_frames` ({CLUT address: ((du, dv), ...)})
    moves it through, so a stepped stream colours all its cells."""
    out = []
    for _corners, uvs, _colours, clut, _blended, page in polys or ():
        if clut < 0 or not uvs:
            continue
        address = psx_vram.clut_address(clut)
        us = [u for u, _v in uvs]
        vs = [v for _u, v in uvs]
        u0, v0 = min(us), min(vs)
        w, h = max(us) - u0 + 1, max(vs) - v0 + 1
        steps = set((uv_frames or {}).get(address) or ()) | {(0, 0)}
        for du, dv in steps:
            out.append(Patch(page, address, u0 + du, v0 + dv, w, h,
                             eight_bit=(page >> 7) & 3 == 1))
    return out


def scene_regions(scene):
    """[Patch] for what a loaded level editor scene saw drawn: every
    captured polygon (effects, drawn-by-code props, billboards), with
    stepped UVs spread over every cell they step to."""
    out = []
    models = getattr(scene, "models", {}) or {}
    for key, polys in (getattr(scene, "drawn_polys", {}) or {}).items():
        model = models.get(key) or {}
        # drawn_model keyed its steps by CLUT address already.
        out += regions_from_captured(polys, model.get("uv_frames"))
    for frames in (getattr(scene, "captured_billboards", {}) or {}).values():
        for polys in frames:
            out += regions_from_captured(polys)
    return out


# Regions the level editor found, per area chunk, and who to tell when
# they change - the level editor loads progressively.
_level_regions = {}
_listeners = []


def _disc_key(dat_path):
    if not dat_path:
        return None
    try:
        stamp = os.stat(dat_path).st_mtime_ns
    except OSError:
        stamp = None
    return os.path.normcase(os.path.abspath(dat_path)), stamp


def publish_level(chunk_index, regions, dat_path=None):
    _level_regions[chunk_index] = (_disc_key(dat_path), regions)
    for listener in list(_listeners):
        listener(chunk_index)


def level_regions(chunk_index, dat_path=None):
    source, regions = _level_regions.get(chunk_index, (None, []))
    if source and dat_path and source != _disc_key(dat_path):
        return []
    return regions


def on_level_regions(listener):
    _listeners.append(listener)


def clut_spans(regions):
    """{(CLUT address, colour count)} the regions draw through."""
    return {(r.clut_address, 256 if r.is_8bpp else 16) for r in regions}


def paint_cluts(rgba, vram_bytes, spans):
    """Draw each palette row in `spans` in its own colours, straight into
    a (512, 4096, 4) array - a halfword is four pixels wide there."""
    import numpy as np

    raw = bytes(vram_bytes)
    for address, count in spans:
        x, y = psx_vram.clut_address_xy(address)
        if y >= psx_vram.VRAM_ROWS:
            continue
        count = min(count, psx_vram.VRAM_STRIDE // 2 - x)
        words = np.frombuffer(raw, dtype="<u2", count=count,
                              offset=y * psx_vram.VRAM_STRIDE + x * 2)
        colour = np.empty((count, 4), dtype=np.uint8)
        colour[:, 0] = (words & 0x1F) * 255 // 31
        colour[:, 1] = ((words >> 5) & 0x1F) * 255 // 31
        colour[:, 2] = ((words >> 10) & 0x1F) * 255 // 31
        colour[:, 3] = 255
        rgba[y, x * 4:(x + count) * 4] = np.repeat(colour, 4, axis=0)
    return rgba


def render(vram_bytes, regions):
    """The flat grey index view, with every known region painted
    through its own CLUT - the reconstruction this module exists for.

    Returns a PIL Image (RGBA, 4096x512) rather than a QImage, built
    straight from the same numpy array psx.vram_viewer.vram_index_image
    would turn into one, so a caller can composite further before
    handing it to Qt - which psx/vram_viewer.py's own wrapper does."""
    import numpy as np
    from PIL import Image

    from psx.vram_viewer import TEXEL_HEIGHT, TEXEL_WIDTH, vram_texels

    grey = vram_texels(vram_bytes) * 17
    rgba = np.empty((TEXEL_HEIGHT, TEXEL_WIDTH, 4), dtype=np.uint8)
    rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = grey
    rgba[..., 3] = 255
    base = Image.fromarray(rgba, "RGBA")
    base.alpha_composite(render_layer(vram_bytes, regions))
    return base


def _runs(start, size):
    """UV runs, split at the hardware wrap before placing them on the atlas."""
    end = start + min(size, 256)
    yield start, min(end, 256)
    if end > 256:
        yield 0, end - 256


def texture_map(palettes, regions, cells=True):
    """Signed palette byte address + 1 per texel (negative for 8bpp).

    SMST often stops one texel short of a boundary, e.g. a 23x16 UV
    box inside a 24x16 tile. Count the union of each palette's UVs in
    each 8x8 cell. Repeated faces and single-texel samples elsewhere on
    the page must not be able to steal the last column of that tile.
    """
    import numpy as np

    groups = {}
    for p in regions:
        if p.ww <= 0 or p.hh <= 0 or not 0 <= p.clut_address < psx_vram.VRAM_SIZE:
            continue
        key = (p.page_byte_x * 2, p.page_row0, p.clut_address, p.is_8bpp)
        groups.setdefault(key, set()).add((p.u0, p.v0, p.ww, p.hh))

    shape = psx_vram.ATLAS_HEIGHT, psx_vram.ATLAS_WIDTH
    owners = np.zeros(shape, np.int32)
    scores = np.zeros(shape, np.uint8)
    for (x, y, address, eight), boxes in groups.items():
        if not any(palettes[address:address + (512 if eight else 32)]):
            continue
        scale = 2 if eight else 1
        mask = np.zeros((256, 256 * scale), bool)
        for u, v, w, h in boxes:
            for left, right in _runs(u, w):
                for top, bottom in _runs(v, h):
                    mask[top:bottom, left * scale:right * scale] = True
        mask = mask[:, :shape[1] - x]
        rows, cols = mask.shape
        # Work only on occupied cells. An exact claim always beats padding.
        blocks = mask.reshape(rows // CELL, CELL, cols // CELL, CELL)
        cover = blocks.sum(axis=(1, 3), dtype=np.uint8)
        by, bx = np.nonzero(cover)
        if not len(by):
            continue
        yy = by[:, None, None] * CELL + np.arange(CELL)[None, :, None]
        xx = bx[:, None, None] * CELL + np.arange(CELL)[None, None, :]
        exact = mask[yy, xx]
        strength = cover[by, bx, None, None] + exact * np.uint8(65)
        if not cells:
            strength[~exact] = 0
        yy, xx = y + yy, x + xx
        old = scores[yy, xx]
        take = (strength >= old) & (strength != 0)
        scores[yy, xx] = np.maximum(old, strength)
        code = -(address + 1) if eight else address + 1
        owners[yy, xx] = np.where(take, code, owners[yy, xx])
    return owners


def colour_map(vram_bytes, owners, palettes):
    """Read each assigned texel once, including both halves of 8-bit pixels."""
    import numpy as np
    from psx.vram_viewer import vram_texels

    indices = vram_texels(vram_bytes)
    if owners.min() < 0:
        y, x = np.nonzero(owners < 0)
        indices[y, x] = np.frombuffer(vram_bytes, np.uint8).reshape(psx_vram.VRAM_ROWS, -1)[y, x // 2]
    words = np.frombuffer(palettes, dtype='<u2')
    offsets = (np.abs(owners) - 1) // 2 + indices
    colours = np.pad(words, (0, 256))[offsets]
    colours[owners == 0] = 0
    rgba = np.zeros((*owners.shape, 4), np.uint8)
    for channel, shift in enumerate((0, 5, 10)):
        rgba[..., channel] = ((colours >> shift) & 31) * 8
    rgba[..., 3] = (owners != 0) * 255
    return rgba


def render_layer(vram_bytes, regions, cells=True):
    """The painted patches, transparent elsewhere."""
    from PIL import Image

    owners = texture_map(vram_bytes, regions, cells)
    return Image.fromarray(colour_map(vram_bytes, owners, vram_bytes))
