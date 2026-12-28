"""Palette sources specific to the IMG atlas. Never change the raw VRAM reading."""
from functools import lru_cache
from pathlib import Path
import struct

import numpy as np

from formats.images import img_codec
from psx import vram, vram_preview


def _local(cd, relative):
    # Extracted discs use CD/ and BIN/ siblings. Some projects keep both
    # the archives and the executable at their root.
    for root in (cd, cd.parent) if cd.name.lower() == 'cd' else (cd,):
        path = root / relative
        if path.is_file():
            return path
    return None


def _trolley(owners, cd):
    """The race HUD is a table of (u,v,w,h,CLUT) in A03, not an SPRT."""
    overlay = _local(cd, 'BIN/A03.BIN')
    data = overlay.read_bytes() if overlay else b''
    # The table moves between builds. Locate by the first three digits'
    # source rectangles, independently of the actual palette words.
    digits = [(0, 0, 40, 48), (40, 0, 40, 48), (80, 0, 48, 48)]
    start = data.find(struct.pack('<4H', *digits[0]))
    rows = []
    while start >= 0 and start + 220 <= len(data):
        rows = list(struct.iter_unpack('<5H', data[start:start + 220]))
        if ([r[:4] for r in rows[:3]] == digits and
                all(0 < w <= 256-u and 0 < h <= 256-v and 0x3e3f <= c <= 0x3fff
                    for u, v, w, h, c in rows)):
            break
        start = data.find(struct.pack('<4H', *digits[0]), start + 1)
    else:
        # Loose CD archives may have no overlay. The race sheet layout is
        # shared by the retail and preview discs, including the flag variant.
        rows = [(*box, word) for box, word in zip(digits, (0x3f3f, 0x3f7f, 0x3eff))]
        rows += [(0, y, 255, 48, word) for y, word in
                 ((48, 0x3ebf), (96, 0x3eff), (144, 0x3f3f), (192, 0x3f7f))]
        rows += [(160, 0, 96, 32, 0x3e3f), (160, 32, 64, 16, 0x3e7f)]

    def patch(page, x, y, w, h, word, gaps=False):
        box = owners[y:y+h, page*256+x:page*256+x+w]
        code = vram.clut_address(word) + 1
        if gaps:
            box[box == 0] = code
        else:
            box[:] = code

    # Page 11 also stores the earlier artwork (Miss! instead of Failed).
    for page in (11, 14):
        for x, y, w, h, word in rows:
            patch(page, x, y, w, h, word)
        patch(page, 128, 0, 32, 48, 0x3eff)
    # The early icons use all 16 indices. The final HUD's ten-colour
    # counter has magenta padding in the remaining slots.
    patch(11, 160, 32, 64, 16, 0x39f3)
    # f_UpdateTrolleyCourseOverlayActor and the trolley sparks.
    patch(15, 0, 16, 144, 48, 0x3fff)
    patch(12, 0, 224, 128, 32, 0x39f3)
    # Unused variants of the cave-wall and track tiles. Keep any actual
    # face references in a modified course ahead of these matches.
    patch(9, 192, 72, 64, 64, 0x3ff3, True)
    patch(9, 64, 136, 128, 48, 0x3db3, True)
    patch(10, 0, 0, 64, 64, 0x3f33, True)
    patch(9, 56, 32, 40, 8, 0x39b3, True)
    patch(9, 8, 64, 8, 8, 0x3bb3, True)


def _duplicate(owners, texels, dst, src, width, height):
    """Borrow the CLUT of an identical tile which still has model UVs."""
    dx, dy = dst
    sx, sy = src
    target = np.s_[dy:dy+height, dx:dx+width]
    source = np.s_[sy:sy+height, sx:sx+width]
    if np.array_equal(texels[target], texels[source]):
        missing = owners[target] == 0
        owners[target][missing] = owners[source][missing]


def _town(owners, texels):
    # Kainen's house. A00's effect streams use 0x303f (fire) and
    # 0x317f (smoke) on the same frames. Show the lit phase. The last
    # eight rows overlap the sky's BGMP UV boxes but contain the fire.
    owners[:72, 14*256:15*256] = vram.clut_address(0x303f) + 1
    # The same net is also packed below it on page 12.
    _duplicate(owners, texels, (3184, 56), (3072, 96), 64, 40)
    # Keep whole strips together even where a frame is split by index 0.
    # The last three are preview choices for art without a known draw.
    for page, x, y, w, h, clut in (
            (15, 64, 0, 64, 72, 0x377f),      # animated harbour water
            (15, 192, 104, 48, 32, 0x3b7f),   # small fish
            (15, 160, 136, 48, 48, 0x3b3f),   # four purple buds
            (14, 96, 232, 32, 24, 0x3cbf)):   # beside the golden crab
        box = owners[y:y+h, page*256+x:page*256+x+w]
        box[box == 0] = vram.clut_address(clut) + 1


def _mine(owners, texels, shards):
    _duplicate(owners, texels, (2560, 136), (2880, 136), 64, 64)
    # The three vent variants share one 64x48 panel. Their faces split
    # at V=167/168 and stop at V=190/191. Use the majority variant across
    # the rim and rivets too, without replacing an unrelated custom CLUT.
    vent = owners[144:192, 10*256+64:10*256+128]
    variants = [vram.clut_address(c) + 1 for c in (0x3473, 0x3633, 0x36f3)]
    shared = np.isin(vent, variants)
    if shared.all():
        vent[:] = max(variants, key=lambda code: np.count_nonzero(vent == code))

    # The mine and its purified copy include the same 24x24 items as
    # AREA_06. Its SPRT labels each item. Matching the 16-word palettes
    # places them one row lower in the mine, in a different bank in 1B.
    for (x, y, w, h), (bx, by, bw, bh) in banks(shards):
        if (x, y) != (576, 256) or not (by <= 500 and by+bh > 510):
            continue
        for i, row in enumerate((500, 500, 504, 504, 504, 501,
                                 506, 508, 508, 509, 509, 510)):
            u, v = 4*x + 96 + i % 6 * 24, y + i // 6 * 24
            icon = owners[v:v+24, u:u+24]
            icon[icon == 0] = row * vram.VRAM_STRIDE + bx * 2 + 1


def _menu(owners, cd, chunk):
    from formats.text.font_page_view import FONT_PAGE, TITLE_PAGE, name_of, pieces_of
    from game import game_build

    exe = _local(cd, 'MAIN.EXE')
    build = (game_build.identify(exe) if exe else game_build.current()).name
    build = {'es-retail': 'sp-retail', 'jp-demo': 'jp-retail'}.get(build, build)
    kind = FONT_PAGE if chunk == 0 else TITLE_PAGE
    spec = kind.spec

    def colour(key):
        row, slot = key
        return (spec.y + row) * vram.VRAM_STRIDE + spec.x // 2 + slot * 32 + 1

    page = owners[spec.y:spec.y + spec.clut_top, spec.x:spec.x + spec.width]
    page[:] = colour(kind.default_clut)
    for entry in reversed(kind.sprites_for(build)):
        key = kind.cluts_for(build).get(name_of(entry), kind.default_clut)
        for top, bottom, left, right in pieces_of(entry):
            page[top:bottom, left:right] = colour(key)
    for _, top, bottom, left, right in kind.deep:
        page[top:bottom, left:right] = -colour((kind.deep_row, 0))


@lru_cache(maxsize=2)
def _resident(idx, img, stamp):
    """Only for palette lookup. Keep the area's texture indices unmodified."""
    from psx.vram_viewer import decode_vram_bytes
    from formats.images.img_viewer import chunk_bounds

    out = bytearray(vram.VRAM_SIZE)
    with img.open('rb') as stream:
        for i in (0, 1):
            start, end = chunk_bounds(idx, i)
            if end <= start:
                continue
            stream.seek(start)
            buf = stream.read(end-start)
            _copy_shards(out, decode_vram_bytes(buf), img_codec.read_chunk_header(buf)[0])
    return bytes(out)


def _copy_shards(dest, source, shards):
    for x, y, w, h, *_ in shards:
        for row in range(y, y+h):
            offset = row * vram.VRAM_STRIDE + x * 2
            dest[offset:offset+2*w] = source[offset:offset+2*w]


def banks(shards):
    """IMG stores texture sheets paired with rectangular palette uploads."""
    for art, bank in zip(shards[::2], shards[1::2]):
        x, y, w, h = bank[:4]
        if w and w % 16 == 0 and x % 16 == 0 and x+w <= 1024 and y+h <= 512:
            yield art[:4], (x, y, w, h)


def _islands(need):
    """Group touching cells across tile boundaries, including partial edges."""
    size = vram_preview.CELL
    h, w = need.shape
    mask = np.pad(need, ((0, -h % size), (0, -w % size)))
    rows, cols = (n // size for n in mask.shape)
    cells = mask.reshape(rows, size, cols, size)
    right = (cells[:, :, :-1, -1] & cells[:, :, 1:, 0]).any(axis=1)
    down = (cells[:-1, -1, :, :] & cells[1:, 0, :, :]).any(axis=2)
    pending = cells.any(axis=(1, 3))
    for row, col in zip(*np.nonzero(pending)):
        if not pending[row, col]:
            continue
        group = [(row, col)]
        pending[row, col] = False
        for i, j in group:
            for a, b, joined in ((i-1, j, i and down[i-1, j]),
                                 (i+1, j, i+1 < rows and down[i, j]),
                                 (i, j-1, j and right[i, j-1]),
                                 (i, j+1, j+1 < cols and right[i, j])):
                if joined and pending[a, b]:
                    pending[a, b] = False
                    group.append((a, b))
        iy, ix = np.array(group).T * size
        yy = iy[:, None, None] + np.arange(size)[None, :, None]
        xx = ix[:, None, None] + np.arange(size)[None, None, :]
        yield yy.clip(max=h-1), xx.clip(max=w-1)


def _fill_sheet(owners, texels, raw, rect, bank):
    """Choose one local CLUT for each still-unmapped run of animation tiles.

    Prefer a bank's unused ramps with a clear background for cutouts.
    Match the range of indices in the artwork so highlights don't get
    lost in an empty tail. Never overwrite a sampled texel.
    """
    x, y, w, h = rect
    x, w = x * 4, w * 4
    area = owners[y:y+h, x:x+w]
    pixels = texels[y:y+h, x:x+w]
    need = (area == 0) & (pixels != 0)
    if not need.any():
        return
    bx, by, bw, bh = bank
    addresses = np.array([j * 2048 + i * 2 for j in range(by, by+bh)
                          for i in range(bx, bx+bw, 16)], dtype=np.int32)
    words = np.frombuffer(raw, '<u2').reshape(-1, 16)[addresses // 32]
    valid = (words[:, 1:] & 32767).any(axis=1)
    if not valid.any():
        return
    words, addresses = words[valid], addresses[valid]
    rgb = ((words[..., None] >> np.array([0, 5, 10])) & 31).astype(float)
    brightness = rgb.mean(axis=2)
    extent = 15 - (words[:, ::-1] != 0).argmax(axis=1)
    unused = ~np.isin(addresses + 1, area)
    # Smooth ramps with a dark origin are common in effects drawn by code.
    ramp = (brightness[:, -1] - brightness[:, 1]) / 31
    contrast = np.ptp(brightness, axis=1) / 31
    # Penalise abrupt hue changes, especially debug/filler colours.
    jumps = np.abs(np.diff(rgb[:, 1:], axis=1)).max(axis=2) / 31
    base = unused * 1.5 + contrast - jumps.mean(axis=1) * 2 - jumps.max(axis=1)
    # A full unreferenced page in a sheet with just one unused CLUT
    # usually holds animation frames (e.g. the ranch snow clouds).
    if unused.sum() == 1:
        for left in range(0, w - 255, 256):
            page = area[:, left:left+256]
            if not page.any():
                page[:] = addresses[unused][0] + 1
                need[:, left:left+256] = False
    # The packer usually places neighbouring textures' palettes together.
    # Only use known references here so guessed colours cannot propagate.
    native = area.copy()
    for yy, xx in _islands(need):
        samples = pixels[yy, xx]
        highest = int(samples.max())
        score = base - np.abs(extent - highest) * .14 - (extent < highest) * 3
        if np.count_nonzero(samples == 0) > samples.size * .12:
            score += (words[:, 0] == 0) * 3 + ramp
        else:
            score += (words[:, 0] != 0) * 1.5
        nearby = native[max(0, yy.min()-8):yy.max()+9, max(0, xx.min()-8):xx.max()+9]
        labels = nearby[nearby > 0] - 1
        if labels.size:
            distance = np.abs(addresses - np.median(labels)) / vram.VRAM_STRIDE
            score += 1.8 / (1 + distance / 8)
        area[yy, xx] = np.where(need[yy, xx], addresses[score.argmax()] + 1, area[yy, xx])


def reconstruct(raw, regions, source, shards, *, with_owners=False):
    """Return a painted RGBA layer and the actual palette strips for the IMG tab."""
    from psx.vram_viewer import vram_texels

    idx, _, chunk = source
    cd = Path(idx).parent
    img = cd / 'TOMBA2.IMG'
    palettes = raw
    if shards and chunk > 1 and img.is_file():
        try:
            stamp = (Path(idx).stat().st_mtime_ns, img.stat().st_mtime_ns)
            palettes = bytearray(_resident(Path(idx), img, stamp))
            _copy_shards(palettes, raw, shards)
        except (OSError, ValueError, struct.error):
            palettes = raw
    owners = vram_preview.texture_map(palettes, regions)
    texels = vram_texels(raw)
    art = np.zeros((512, 1024), dtype=bool)
    spans = set()
    for x, y, w, h, *_ in shards:
        art[y:y+h, x:x+w] = True
    for rect, bank in banks(shards):
        x, y, w, h = rect
        bx, by, bw, bh = bank
        art[by:by+bh, bx:bx+bw] = False
        spans.update((j*2048 + bx*2, bw) for j in range(by, by+bh))
        if bw == 256 and h == 240 and w in (160, 320) and bh == 2:
            # Paired 320x240 cutscene frames, two 4bpp display pixels per byte.
            for k in range(w // 160):
                left = 4*x + 640*k
                owners[y:y+h, left:left+640] = -((by+k)*2048 + bx*2 + 1)
    if chunk in (0, 2):
        _menu(owners, cd, chunk)
    if chunk == 4 and any(bank == (1008, 191, 16, 65) for _, bank in banks(shards)):
        _town(owners, texels)
    if chunk in (5, 0x1b):
        _mine(owners, texels, shards)
    if chunk == 7 and any(rect[:2] == (896, 0) for rect, _ in banks(shards)):
        _trolley(owners, cd)
    # Keep palette data out of the samples used to match animation tiles.
    outside = ~art.repeat(4, axis=1)
    texels[outside] = 0
    for rect, bank in banks(shards):
        _fill_sheet(owners, texels, raw, rect, bank)
    if shards:
        owners[outside] = 0
    layer = vram_preview.colour_map(raw, owners, palettes)
    return (layer, spans, owners) if with_owners else (layer, spans)


def overview(path, chunks):
    """Resolve each visible shard before later uploads replace its palette.

    Walk backwards so fully obscured chunks need only a header read.
    The raw buffer still follows the original last-write-wins order.
    """
    from psx.vram_viewer import decode_vram_bytes

    cd = Path(path).parent
    idx, dat = str(cd / 'TOMBA2.IDX'), str(cd / 'TOMBA2.DAT')
    raw = np.zeros((512, 1024), '<u2')
    seen = np.zeros(raw.shape, bool)
    rgba = np.zeros((512, 4096, 4), np.uint8)
    owners = np.zeros(rgba.shape[:2], np.int32)
    chunks_at = np.full(raw.shape, -1, np.int32)
    outlines, spans = [], set()
    with open(path, 'rb') as img:
        for chunk in reversed(chunks):
            if not chunk['size']:
                continue
            img.seek(chunk['start'])
            data = img.read(chunk['size'])
            try:
                shards = img_codec.read_chunk_header(data)[0]
                outlines[:0] = [s[:4] for s in shards]
                covered = np.zeros_like(seen)
                for x, y, w, h, _ in shards:
                    covered[y:y+h, x:x+w] = True
                visible = covered & ~seen
                if not visible.any():
                    continue
                buf = decode_vram_bytes(data)
                words = np.frombuffer(buf, '<u2').reshape(raw.shape)
            except (ValueError, IndexError, struct.error):
                continue
            source = idx, dat, chunk['chunk']
            try:
                regions = vram_preview.area_regions(*source)
            except (OSError, struct.error):
                regions = []
            layer, banks_here, labels = reconstruct(buf, regions, source, shards, with_owners=True)
            raw[visible] = words[visible]
            chunks_at[visible] = chunk['chunk']
            mask = visible.repeat(4, axis=1)
            rgba[mask] = layer[mask]
            owners[mask] = labels[mask]
            for address, count in banks_here:
                x, y = vram.clut_address_xy(address)
                row = visible[y, x:x+count]
                edges = np.flatnonzero(np.diff(row, prepend=False, append=False))
                for start, end in edges.reshape(-1, 2):
                    spans.add((address + 2 * int(start), int(end - start)))
            seen |= covered
    return raw.tobytes(), outlines, (rgba, spans, owners, chunks_at)
