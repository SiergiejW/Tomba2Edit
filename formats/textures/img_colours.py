"""Palette sources specific to the IMG atlas. Never change the raw VRAM reading."""

from functools import lru_cache
from pathlib import Path
import struct
import zlib

import numpy as np

from formats.textures import img_codec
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
        rows = list(struct.iter_unpack('<5H', data[start : start + 220]))
        if [r[:4] for r in rows[:3]] == digits and all(
            0 < w <= 256 - u and 0 < h <= 256 - v and 0x3E3F <= c <= 0x3FFF for u, v, w, h, c in rows
        ):
            break
        start = data.find(struct.pack('<4H', *digits[0]), start + 1)
    else:
        # Loose CD archives may have no overlay. The race sheet layout is
        # shared by the retail and preview discs, including the flag variant.
        rows = [(*box, word) for box, word in zip(digits, (0x3F3F, 0x3F7F, 0x3EFF))]
        rows += [
            (0, y, 255, 48, word) for y, word in ((48, 0x3EBF), (96, 0x3EFF), (144, 0x3F3F), (192, 0x3F7F))
        ]
        rows += [(160, 0, 96, 32, 0x3E3F), (160, 32, 64, 16, 0x3E7F)]

    def patch(page, x, y, w, h, word, gaps=False):
        box = owners[y : y + h, page * 256 + x : page * 256 + x + w]
        code = vram.clut_address(word) + 1
        if gaps:
            box[box == 0] = code
        else:
            box[:] = code

    # Page 11 also stores the earlier artwork (Miss! instead of Failed).
    for page in (11, 14):
        for x, y, w, h, word in rows:
            patch(page, x, y, w, h, word)
        patch(page, 128, 0, 32, 48, 0x3EFF)
    # The early icons use all 16 indices. The final HUD's ten-colour
    # counter has magenta padding in the remaining slots.
    patch(11, 160, 32, 64, 16, 0x39F3)
    # f_UpdateTrolleyCourseOverlayActor and the trolley sparks.
    patch(15, 0, 16, 144, 48, 0x3FFF)
    patch(12, 0, 224, 128, 32, 0x39F3)
    # Unused variants of the cave-wall and track tiles. Keep any actual
    # face references in a modified course ahead of these matches.
    patch(9, 192, 72, 64, 64, 0x3FF3, True)
    patch(9, 64, 136, 128, 48, 0x3DB3, True)
    patch(10, 0, 0, 64, 64, 0x3F33, True)
    patch(9, 56, 32, 40, 8, 0x39B3, True)
    patch(9, 8, 64, 8, 8, 0x3BB3, True)


def _duplicate(owners, texels, dst, src, width, height):
    """Borrow the CLUT of an identical tile which still has model UVs."""
    dx, dy = dst
    sx, sy = src
    target = np.s_[dy : dy + height, dx : dx + width]
    source = np.s_[sy : sy + height, sx : sx + width]
    if np.array_equal(texels[target], texels[source]):
        missing = owners[target] == 0
        owners[target][missing] = owners[source][missing]


def _town(owners, texels):
    # Kainen's house. A00's effect streams use 0x303f (fire) and
    # 0x317f (smoke) on the same frames. Show the lit phase. The last
    # eight rows overlap the sky's BGMP UV boxes but contain the fire.
    owners[:72, 14 * 256 : 15 * 256] = vram.clut_address(0x303F) + 1
    # The same net is also packed below it on page 12.
    _duplicate(owners, texels, (3184, 56), (3072, 96), 64, 40)
    # Keep whole strips together even where a frame is split by index 0.
    # The last three are preview choices for art without a known draw.
    for page, x, y, w, h, clut in (
        (15, 64, 0, 64, 72, 0x377F),  # animated harbour water
        (15, 192, 104, 48, 32, 0x3B7F),  # small fish
        (15, 160, 136, 48, 48, 0x3B3F),  # four purple buds
        (14, 96, 232, 32, 24, 0x3CBF),
    ):  # beside the golden crab
        box = owners[y : y + h, page * 256 + x : page * 256 + x + w]
        box[box == 0] = vram.clut_address(clut) + 1


def _mine(owners, texels, shards):
    _duplicate(owners, texels, (2560, 136), (2880, 136), 64, 64)
    # The three vent variants share one 64x48 panel. Their faces split
    # at V=167/168 and stop at V=190/191. Use the majority variant across
    # the rim and rivets too, without replacing an unrelated custom CLUT.
    vent = owners[144:192, 10 * 256 + 64 : 10 * 256 + 128]
    variants = [vram.clut_address(c) + 1 for c in (0x3473, 0x3633, 0x36F3)]
    shared = np.isin(vent, variants)
    if shared.all():
        vent[:] = max(variants, key=lambda code: np.count_nonzero(vent == code))

    _mine_items(owners, shards, town=False)


def _mine_items(owners, shards, town):
    # The mine and the town share the 24x24 item grid. AREA_06's SPRT
    # labels most icons. Matching the palettes puts them one row lower
    # in the mine, in a different bank in 1B. The unlabelled tools use
    # the metal ramp, the loose rock uses the neighbouring ore ramp.
    for (x, y, w, h), (bx, by, bw, bh) in banks(shards):
        if (x, y) != (576, 256) or not (by <= 499 and by + bh > 510):
            continue
        for i, row in enumerate(
            (
                509,
                502,
                508,
                509,
                499,
                499,
                503,
                503,
                503,
                500,
                504,
                501,
                509,
                505,
                505,
                507,
                507,
                508,
                508,
                509,
            )
        ):
            u, v = 4 * x + i % 10 * 24, y + i // 10 * 24
            icon = owners[v : v + 24, u : u + 24]
            palette_y = row if town else row + 1
            icon[icon == 0] = palette_y * vram.VRAM_STRIDE + bx * 2 + 1


# The models in each group use different parts of the same character
# sheet. Includes the six bosses, and the Water Temple / Golden Tower.
_MODEL_GROUPS = ((5, 6, 0x1B, 0x1C), (10, 0x20), (11, 0x21), (12, 0x17, 0x22), tuple(range(0x0E, 0x14)))
_MODEL_PAGE = np.s_[256:512, 2048:2304]


@lru_cache(maxsize=24)
def _shared_page(idx, dat, img, stamp, chunk):
    """Fetch just page 24 and its 16-colour palettes, plus native model UVs."""
    from formats.textures.img_viewer import chunk_bounds

    start, end = chunk_bounds(idx, chunk)
    if end <= start:
        return None, ()
    with img.open('rb') as f:
        f.seek(start)
        buf = f.read(end - start)
    shards, pos = img_codec.read_chunk_header(buf)
    page = np.zeros((256, 128), np.uint8)
    for x, y, w, h, size in shards:
        if 512 <= x < x + w <= 576 and 256 <= y < y + h <= 512:
            pixels = img_codec.decompress(buf, pos, size, w)
            left = (x - 512) * 2
            page[y - 256 : y + h - 256, left : left + w * 2] = np.frombuffer(pixels, 'u1').reshape(h, w * 2)
        pos += size
    return page.tobytes(), _model_patches(idx, dat, chunk, (24,))


def _model_patches(idx, dat, chunk, pages):
    from formats.archive import format_detect
    from formats.models.smst_parser import texture_polygons
    from gui.level.scene.files import trail_files

    entries = vram_preview._sdat_entries(idx, dat, chunk) + trail_files(idx, chunk)
    patches = []
    with dat.open('rb') as f:
        for offset, size in dict.fromkeys(entries):
            f.seek(offset)
            blob = f.read(size)
            if not blob.startswith(b'\0\0'):
                continue
            match = format_detect.best(blob)
            if match and match.kind == 'SMST':
                patches.extend(vram_preview.regions_from_polygons(texture_polygons(blob, pages)))
    return patches


@lru_cache(maxsize=2)
def _resident_patches(idx, dat, stamp):
    # These four sets of model UVs cover the resident artwork missing from
    # 01's own models (doors, props and costumes). Demos stop at area 04.
    from formats.textures.img_viewer import chunk_bounds

    areas = (0x1B, 9, 10, 0x18) if any(chunk_bounds(idx, 0x1B)) else (3, 4)
    patches = {}
    for area in areas:
        for p in _model_patches(idx, dat, area, (5, 6, 7, 8, 21, 22, 23)):
            key = p.dest, p.ww, p.hh, p.clut_address
            patches[key] = p
    return tuple(patches.values())


def _shared_models(owners, raw, source):
    idx, dat, chunk = source
    group = next((g for g in _MODEL_GROUPS if chunk in g), ())
    if (chunk != 1 and not group) or not idx or not dat:
        return
    idx, dat = Path(idx), Path(dat)
    img = idx.with_name('TOMBA2.IMG')
    try:
        stamp = tuple(p.stat().st_mtime_ns for p in (idx, dat, img))
        if chunk == 1:
            patches = _resident_patches(idx, dat, stamp)
            shared = vram_preview.texture_map(raw, patches)
            np.copyto(owners, shared, where=owners == 0)
            return
    except (OSError, ValueError, IndexError, struct.error):
        return
    # Compare decompressed bytes, including the bank at the bottom right.
    # Modified sheets must never inherit labels just because the IDs match.
    local = np.frombuffer(raw, 'u1').reshape(512, 2048)[256:, 1024:1152].tobytes()
    extra = []
    for other in group:
        if other == chunk:
            continue
        try:
            page, patches = _shared_page(idx, dat, img, stamp, other)
        except (OSError, ValueError, IndexError, struct.error):
            continue
        if page == local:
            extra.extend(p for p in patches if p.clut_index % 64 == 35 and p.clut_index // 64 >= 256)
    if extra:
        target = owners[_MODEL_PAGE]
        shared = vram_preview.texture_map(raw, extra)[_MODEL_PAGE]
        np.copyto(target, shared, where=target == 0)


def _effect_streams(cd, chunk):
    """Index the area overlay's effect headers by page and initial UV.

    The tables move between releases. Each header has a CLUT and a page,
    followed by eight-byte records (signed bounds, UV, flags and control).
    Require a complete stream ending in bit 6, as in the effect player.
    """
    area = chunk - 0x16 if chunk >= 0x1B else chunk
    if area == 1:
        path = _local(cd, 'MAIN.EXE')
    elif 4 <= area <= 0x19:
        from game.builds.game_build import area_image

        path = _local(cd, f'BIN/{area_image(area-4)}.BIN')
    else:
        return {}
    if not path:
        return {}
    try:
        data = path.read_bytes()
    except OSError:
        return {}
    words = np.frombuffer(data, '<u2', count=len(data) // 4 * 2).reshape(-1, 2)
    candidates = (words[:, 1] >= 8) & (words[:, 1] < 32) & (words[:, 0] < 0x8000)
    found = {}
    for k in np.flatnonzero(candidates):
        start = int(k) * 4 + 4
        for at in range(start, min(start + 1024, len(data) - 7), 8):
            left, right, top, bottom, flags, control = struct.unpack_from('<bbbb2xBB', data, at)
            if left >= right or top >= bottom or flags & 0xF0 != 0x80:
                break
            if control & 0x40:
                clut, page = words[k]
                key = (int(page), data[start + 4], data[start + 5])
                found.setdefault(key, int(clut))
                break
    return found


def _ranch_icons(texels, chunk, strip):
    """Preview-only matches for unlabelled 24px tiles in the Kujara sheets.

    Check the indices, since the same positions hold different artwork
    before and after the curse. The palettes are inferred, not draw calls.
    """

    def icon(page, u, v, signature, clut):
        x = (page - 16) * 256 + u
        tile = texels[256 + v : 280 + v, x : x + 24]
        if zlib.crc32(tile.tobytes()) == signature:
            strip(page, u, v, 24, 24, clut)

    if chunk in (8, 9):
        # Same hand and skin palette, packed in different rows.
        icon(24, 160, 112, 0x402A577F, 0x7DE3 if chunk == 8 else 0x68A3)
    if chunk in (8, 0x1E):
        metal, spikes = (72, 0), (24, 0)
    else:
        # Mirrored sprout in 1E uses indices 0..7 and transparent 15.
        icon(25, 216, 136, 0x4057FBD3, 0x7EA7)
        metal, spikes = ((192, 160), (192, 184)) if chunk == 9 else ((192, 184), (232, 112))
    # These ramps and both icons recur together on all four sheets.
    icon(25, *metal, 0x64C89787, 0x7CA7 if chunk in (8, 0x1E) else 0x7AA7)
    icon(25, *spikes, 0xD7754E1B, 0x7EE7)


def _animation_sheets(owners, missing, raw, shards, chunk, cd, texels=None):
    """Resolve runs drawn by the area code independently of fallback matches.

    Coordinates are in 4-bit page texels. Only claim gaps in an actual
    upload, with a nonempty CLUT in its paired bank. Model and SPRT edits
    therefore take precedence over a preview of the other frames.
    """
    if (
        chunk not in (1, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 0x19, 0x1B, 0x1C, 0x1E, 0x1F, 0x20, 0x21, 0x22)
        and not 0x0E <= chunk <= 0x13
    ):
        return
    sheets = list(banks(shards))
    streams = _effect_streams(cd, chunk)

    def strip(page, u, v, w, h, clut=None, *, stream=None, replace=None, origin=None):
        x, y = page % 16 * 256 + u, page // 16 * 256 + v
        box = owners[y : y + h, x : x + w]
        if clut is None:
            # The first frame has the UVs for the entire animation.
            sx, sy = origin or (u, v)
            sx, sy = x - u + sx, y - v + sy
            if missing[sy, sx] or owners[sy, sx] <= 0:
                return
            clut = (int(owners[sy, sx]) - 1) // 32
        for (ax, ay, aw, ah), (bx, by, bw, bh) in sheets:
            if not (4 * ax <= x and x + w <= 4 * (ax + aw) and ay <= y and y + h <= ay + ah):
                continue
            # Standalone CD archives need the original palette as a fallback.
            preferred = streams.get((page, *stream)) if stream else None
            for word in (preferred, clut):
                if word is None or not (bx <= word % 64 * 16 < bx + bw and by <= word // 64 < by + bh):
                    continue
                addr = vram.clut_address(word)
                if not any(raw[addr + 2 : addr + 32]):
                    continue
                gaps = missing[y : y + h, x : x + w]
                if replace is not None:
                    gaps = gaps | (box == vram.clut_address(replace) + 1)
                box[gaps] = addr + 1
                return

    if chunk in (4, 8, 9, 0x1E, 0x1F):
        if texels is None:
            from psx.vram_viewer import vram_texels

            texels = vram_texels(raw)
    if chunk == 4:
        # Exact copies of AREA_03 MDAT page 25, repacked with the same
        # CLUTs. Keep the red roof separate from the pink pig sign.
        page = texels[256:512, 2304:2560]
        if zlib.crc32(page[88:152, :64].tobytes()) == 0x9FAE677A:
            strip(25, 0, 88, 64, 64, 0x7E27)
        if zlib.crc32(page[88:120, 64:96].tobytes()) == 0x8183FAAA:
            strip(25, 64, 88, 24, 16, 0x7D67)
            strip(25, 88, 88, 8, 16, 0x7DA7)
            strip(25, 64, 104, 32, 16, 0x7D67)
        if zlib.crc32(page[8:24, 104:120].tobytes()) == 0xD828ECBF:
            strip(25, 104, 8, 16, 16, 0x7E67)
        if zlib.crc32(page[:24, 120:184].tobytes()) == 0xBD91FB10:
            strip(25, 120, 0, 64, 24, 0x7DE7)
        return
    if chunk in (8, 9, 0x1E, 0x1F):
        _ranch_icons(texels, chunk, strip)
    if 0x0E <= chunk <= 0x13:
        # All six overlays draw the same ring, three orbs, spark and
        # flare quads. Only the ring and flares share the pink ramp.
        strip(25, 0, 0, 80, 80, 0x7C27)
        strip(25, 80, 0, 144, 48, 0x7BA7, stream=(85, 5))
        strip(25, 80, 48, 24, 24, 0x7B67, stream=(82, 50))
        strip(25, 0, 88, 192, 168, 0x7E27)
        strip(25, 96, 88, 16, 72, 0x7DE7)

    if chunk == 1:
        # Resident effects in MAIN.EXE. Several masks can be drawn in
        # multiple phases. Use the coloured stream for the fire banks.
        strip(8, 0, 0, 128, 64, 0x3FA3)
        strip(8, 0, 64, 240, 96, 0x3C23, stream=(5, 117))
        strip(8, 0, 160, 88, 32, 0x3C23, stream=(5, 117))
        strip(30, 0, 32, 256, 224, 0x7C38, stream=(165, 213))
        strip(21, 0, 0, 256, 240, 0x7C17, stream=(189, 58))
        strip(21, 224, 0, 32, 32, 0x7D97)
        strip(21, 32, 120, 32, 32, 0x7F57)
        strip(21, 184, 104, 48, 48, 0x7F96)
        strip(21, 192, 176, 64, 64, 0x7D17)
        strip(22, 128, 0, 40, 40, 0x7C54)
        strip(22, 0, 40, 96, 48, 0x7C54)
        strip(22, 96, 40, 160, 56, 0x7D14)
        strip(22, 0, 128, 184, 72, 0x7C14, stream=(2, 130))
        strip(22, 208, 96, 48, 32, 0x7BD8, stream=(209, 113))
        strip(22, 224, 144, 32, 64, 0x7C1A, stream=(227, 147))
        strip(22, 0, 200, 120, 40, 0x7C19, stream=(227, 115))
        strip(22, 176, 208, 80, 32, 0x7DD4)
    elif chunk == 3:
        strip(26, 48, 0, 16, 16, 0x7EAB)
    elif chunk in (5, 0x1B):
        # A01's smoke and the lava surface sample the same 4x2 grid.
        # Prefer the lit surface where present. 1B has only the smoke.
        if chunk == 5:
            strip(12, 0, 0, 256, 128, 0x3073, replace=0x3033)
            strip(25, 120, 72, 48, 24)
        else:
            strip(12, 0, 0, 256, 128)
            # The later mine packs the dust sprites next to the stone
            # and tool icons on page 26, with four palette columns.
            strip(26, 0, 0, 128, 48, 0x7FE7)
            strip(26, 0, 48, 224, 56, 0x7F25)
            strip(26, 0, 104, 40, 48, 0x7F25)
            strip(26, 144, 152, 24, 24, 0x7D25)
        # A01's fire quads, burst stream and pink spark stream. Show
        # the hot phase for the plumes drawn with a neutral intensity mask.
        strip(14, 0, 0, 256, 256, 0x38BF, stream=(199, 119))
        strip(14, 0, 0, 192, 104, 0x3F3F)
        strip(15, 0, 0, 256, 48, 0x383F, stream=(3, 3))
        strip(15, 0, 48, 256, 128, 0x3F3F)
    elif chunk in (6, 0x1C):
        strip(25, 120, 128, 48, 24)
        for y in (24, 40):
            strip(15, 0, y, 128, 16)
        strip(15, 32, 56, 144, 48, 0x3E3F, stream=(37, 61))
        strip(25, 0, 88, 192, 40, 0x7C27)
    elif chunk in (8, 0x1E):
        # Fish and insects are also packed in the town and the forest.
        strip(14, 0, 0, 48, 32, 0x3B7F)
        strip(25, 64, 168, 120, 24, 0x7AE7)
        strip(14, 112, 0, 112, 40, 0x3E3F)
        if chunk == 8:
            strip(14, 0, 80, 256, 40, 0x3F3F, stream=(3, 91))
            strip(14, 0, 120, 256, 136, 0x3CFF, stream=(4, 123))
            strip(15, 0, 168, 224, 24, 0x3CBF)
        else:
            strip(14, 48, 0, 64, 64, 0x3EBF)
            strip(15, 0, 168, 224, 24, 0x3CBF)
            # The summit has the same panorama 80 rows higher.
            strip(14, 64, 144, 16, 16, 0x343F)
            strip(14, 0, 224, 192, 16, 0x333F)
        # A04's light, wings and spray share the same effect palette.
        strip(15, 0, 0, 256, 168, 0x383F, stream=(108, 123))
        # Firefly records draw both the glow and the three wing frames.
        strip(15, 0, 120, 80, 48, 0x383F, stream=(51, 121))
    elif chunk in (9, 0x1F):
        strip(15, 0, 0, 256, 32, 0x3D7F, stream=(3, 3))
        strip(15, 0, 32, 256, 88, 0x3AFF, stream=(3, 83))
        if chunk == 9:
            strip(15, 0, 240, 160, 16)
        else:
            strip(26, 64, 64, 16, 16, 0x7EA8)
            strip(26, 0, 144, 192, 16, 0x7DA8)
        # Only the three bursts use A05's purple effect stream.
        strip(25, 136, 88, 56, 168, 0x7727, stream=(142, 94))
        # A05's 0x8013725c handler emits the same translucent quad in
        # both states of the summit. It has no static model UVs.
        strip(25, 0, 128, 64, 64, 0x7667)
        # Matching ranch artwork: the two parts of the hanging sign,
        # the feather, and the book. Keep the plant out of the sign.
        strip(25, 160, 32, 24, 32, 0x79E7)
        strip(25, 192, 80, 32, 32, 0x79E7)
        strip(25, 136, 72, 24, 16, 0x79A7)
        # Unlabelled foliage uses the green ramp shared by 09 and 1F.
        strip(25, 192, 32, 64, 48, 0x7E67)
        strip(25, 192, 112, 24, 24, 0x7F27, stream=(194, 114))
        strip(25, 216, 112, 16, 8, 0x7F27)
        if chunk == 9:
            strip(25, 192, 136, 24, 24, 0x7A27)
    elif chunk in (10, 0x20):
        if chunk == 10:
            strip(14, 0, 0, 256, 128, 0x3FBF)
            strip(14, 48, 128, 160, 24, 0x3EFF)
        strip(14, 64, 176, 80, 48, 0x317F, stream=(115, 177))
        strip(15, 0, 144, 256, 32, 0x39BF, stream=(3, 147))
        strip(25, 0, 96, 96, 32, 0x7AE7, stream=(3, 99))
        strip(26, 0, 0, 256, 64, 0x7FE7)
        strip(26, 0, 152, 120, 32, 0x74E7)
        strip(26, 0, 184, 120, 32, 0x7DE7, stream=(3, 187))
        strip(26, 0, 216, 192, 40, 0x7BA7)
    elif chunk in (11, 0x21):
        strip(14, 0, 176, 32, 32, 0x34BF)
        strip(14, 0, 208, 48, 48, 0x38BF, stream=(5, 213))
        # Gaps in the two layers of the circus backdrop.
        strip(15, 0, 0, 256, 48, 0x3B7F)
        strip(15, 160, 48, 96, 32, 0x3C3F)
        strip(15, 224, 96, 32, 16, 0x3BBF)
    elif chunk in (12, 0x22):
        # A08 waterfall, spray and the three columns of curling waves.
        strip(14, 144, 216, 56, 40, 0x397F)
        strip(15, 80, 0, 96, 48, 0x39BF, stream=(83, 2))
        strip(25, 0, 0, 240, 48, 0x7D2F)
        strip(25, 0, 48, 232, 72, 0x7D6F, stream=(131, 51))
        strip(25, 144, 120, 32, 48, 0x7D6F)
        strip(25, 176, 120, 80, 48, 0x7DAE, stream=(227, 121))
        strip(26, 0, 0, 240, 216, 0x7FAD)
        strip(27, 0, 0, 256, 64, 0x7D6D)
        strip(27, 0, 64, 192, 112, 0x7D2F, stream=(7, 70))
        strip(28, 64, 24, 120, 32, 0x7C6C)
        strip(28, 64, 112, 48, 144, 0x7CEC, stream=(89, 234))
        strip(15, 0, 64, 192, 192)
    elif chunk == 0x0D:
        strip(13, 128, 192, 48, 48, 0x3B37, stream=(133, 197))
        strip(14, 0, 0, 144, 48, 0x3E3F, stream=(5, 5))
    elif chunk == 0x0E:
        strip(9, 192, 64, 64, 128, 0x36B3, stream=(199, 135))
        # Each A0A lava window spans two 64-wide cells because U scrolls.
        strip(10, 0, 0, 256, 128)
        strip(10, 0, 128, 128, 128, origin=(0, 0))
        strip(10, 128, 128, 128, 40, 0x3633)
        strip(10, 128, 216, 32, 40, 0x3433)
        strip(11, 0, 0, 256, 256, 0x37B3, stream=(7, 7))
        strip(12, 0, 0, 256, 104, 0x3733, stream=(3, 43))
        strip(12, 0, 176, 80, 80, 0x3473)
    elif chunk == 0x0F:
        strip(14, 0, 0, 256, 112, 0x3EFE, stream=(199, 35))
        strip(14, 64, 176, 192, 80, 0x3F7E, stream=(205, 219))
        strip(15, 0, 0, 256, 64, 0x3F7F)
        strip(15, 0, 64, 248, 104, 0x3FFF)
        strip(15, 0, 192, 32, 64, 0x3E7E, stream=(1, 193))
    elif chunk == 0x10:
        strip(11, 216, 96, 40, 32, 0x326F, stream=(219, 99))
    elif chunk == 0x11:
        strip(14, 80, 216, 32, 40, 0x3E3E)
        strip(15, 0, 0, 256, 112, 0x3B3E)
    elif chunk == 0x12:
        strip(10, 176, 48, 80, 72, 0x3533)
        strip(11, 0, 0, 256, 64, 0x34B3)
        strip(14, 0, 0, 256, 176, 0x3EBE, stream=(212, 109))
        strip(14, 0, 176, 192, 80, 0x3FBE)
        strip(15, 0, 80, 256, 128, 0x3E7E, stream=(7, 87))
    elif chunk == 0x13:
        strip(14, 0, 0, 192, 192)
        # Unreferenced star and nebula tiles between the BGMP entries.
        strip(15, 0, 0, 256, 16, 0x3EBF)
        strip(15, 0, 16, 256, 16, 0x3FBF)
    elif chunk == 0x19:
        # Ending steam and the same sky / sea tiles as the opening.
        strip(14, 0, 0, 240, 160, 0x343F)
        strip(14, 0, 160, 256, 64, 0x3E7F)
        strip(15, 48, 0, 16, 16, 0x3EBF)


def _menu(owners, cd, chunk):
    from formats.text.font.font_page_view import FONT_PAGE, TITLE_PAGE, name_of
    from formats.text.font.glyph_pieces import pieces_of
    from game.builds import game_build

    exe = _local(cd, 'MAIN.EXE')
    build = (game_build.identify(exe) if exe else game_build.current()).name
    build = {'es-retail': 'sp-retail', 'jp-demo': 'jp-retail'}.get(build, build)
    kind = FONT_PAGE if chunk == 0 else TITLE_PAGE
    spec = kind.spec

    def colour(key):
        row, slot = key
        return (spec.y + row) * vram.VRAM_STRIDE + spec.x // 2 + slot * 32 + 1

    page = owners[spec.y : spec.y + spec.clut_top, spec.x : spec.x + spec.width]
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
    from formats.textures.img_viewer import chunk_bounds

    out = bytearray(vram.VRAM_SIZE)
    with img.open('rb') as stream:
        for i in (0, 1):
            start, end = chunk_bounds(idx, i)
            if end <= start:
                continue
            stream.seek(start)
            buf = stream.read(end - start)
            _copy_shards(out, decode_vram_bytes(buf), img_codec.read_chunk_header(buf)[0])
    return bytes(out)


def _copy_shards(dest, source, shards):
    for x, y, w, h, *_ in shards:
        for row in range(y, y + h):
            offset = row * vram.VRAM_STRIDE + x * 2
            dest[offset : offset + 2 * w] = source[offset : offset + 2 * w]


def banks(shards):
    """IMG stores texture sheets paired with rectangular palette uploads."""
    for art, bank in zip(shards[::2], shards[1::2]):
        x, y, w, h = bank[:4]
        if w and w % 16 == 0 and x % 16 == 0 and x + w <= 1024 and y + h <= 512:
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
            for a, b, joined in (
                (i - 1, j, i and down[i - 1, j]),
                (i + 1, j, i + 1 < rows and down[i, j]),
                (i, j - 1, j and right[i, j - 1]),
                (i, j + 1, j + 1 < cols and right[i, j]),
            ):
                if joined and pending[a, b]:
                    pending[a, b] = False
                    group.append((a, b))
        iy, ix = np.array(group).T * size
        yy = iy[:, None, None] + np.arange(size)[None, :, None]
        xx = ix[:, None, None] + np.arange(size)[None, None, :]
        yield yy.clip(max=h - 1), xx.clip(max=w - 1)


def _fill_sheet(owners, texels, raw, rect, bank):
    """Choose one local CLUT for each still-unmapped run of animation tiles.

    Prefer a bank's unused ramps with a clear background for cutouts.
    Match the range of indices in the artwork so highlights don't get
    lost in an empty tail. Never overwrite a sampled texel.
    """
    x, y, w, h = rect
    x, w = x * 4, w * 4
    area = owners[y : y + h, x : x + w]
    pixels = texels[y : y + h, x : x + w]
    need = (area == 0) & (pixels != 0)
    if not need.any():
        return
    bx, by, bw, bh = bank
    addresses = np.array(
        [j * 2048 + i * 2 for j in range(by, by + bh) for i in range(bx, bx + bw, 16)], dtype=np.int32
    )
    words = np.frombuffer(raw, '<u2').reshape(-1, 16)[addresses // 32]
    valid = (words[:, 1:] & 32767).any(axis=1)
    # A flat flash mask makes every index white, including the background.
    # It is valid when explicitly requested, but useless for matching.
    detailed = valid & (np.ptp(words & 32767, axis=1) > 0)
    if detailed.any():
        valid = detailed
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
            page = area[:, left : left + 256]
            if not page.any():
                page[:] = addresses[unused][0] + 1
                need[:, left : left + 256] = False
    # The packer usually places neighbouring textures' palettes together.
    # Only use known references here so guessed colours cannot propagate.
    native = area.copy()
    for yy, xx in _islands(need):
        samples = pixels[yy, xx]
        highest = int(samples.max())
        score = base - np.abs(extent - highest) * 0.14 - (extent < highest) * 3
        if np.count_nonzero(samples == 0) > samples.size * 0.12:
            score += (words[:, 0] == 0) * 3 + ramp
        else:
            score += (words[:, 0] != 0) * 1.5
        nearby = native[max(0, yy.min() - 8) : yy.max() + 9, max(0, xx.min() - 8) : xx.max() + 9]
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
    if shards:
        _shared_models(owners, raw, source)
    texels = vram_texels(raw)
    art = np.zeros((512, 1024), dtype=bool)
    spans = set()
    for x, y, w, h, *_ in shards:
        art[y : y + h, x : x + w] = True
    for rect, bank in banks(shards):
        x, y, w, h = rect
        bx, by, bw, bh = bank
        art[by : by + bh, bx : bx + bw] = False
        spans.update((j * 2048 + bx * 2, bw) for j in range(by, by + bh))
        if bw == 256 and h == 240 and w in (160, 320) and bh == 2:
            # Paired 320x240 cutscene frames, two 4bpp display pixels per byte.
            for k in range(w // 160):
                left = 4 * x + 640 * k
                owners[y : y + h, left : left + 640] = -((by + k) * 2048 + bx * 2 + 1)
    if chunk in (0, 2):
        _menu(owners, cd, chunk)
    if chunk == 4 and any(bank == (1008, 191, 16, 65) for _, bank in banks(shards)):
        _town(owners, texels)
    if chunk in (5, 0x1B):
        _mine(owners, texels, shards)
    if chunk in (6, 0x1C):
        _mine_items(owners, shards, town=True)
    if chunk == 7 and any(rect[:2] == (896, 0) for rect, _ in banks(shards)):
        _trolley(owners, cd)
    # Keep palette data out of the samples used to match animation tiles.
    outside = ~art.repeat(4, axis=1)
    texels[outside] = 0
    # Keep effect overrides out of the fallback's "unused CLUT" scoring.
    missing = owners == 0
    for rect, bank in banks(shards):
        _fill_sheet(owners, texels, raw, rect, bank)
    _animation_sheets(owners, missing, raw, shards, chunk, cd, texels)
    if shards:
        owners[outside] = 0
    layer = vram_preview.colour_map(raw, owners, palettes)
    return (layer, spans, owners) if with_owners else (layer, spans)


def overview(path, chunks, *, cancelled=None):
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
            if cancelled and cancelled():
                return None
            if not chunk['size']:
                continue
            img.seek(chunk['start'])
            data = img.read(chunk['size'])
            try:
                shards = img_codec.read_chunk_header(data)[0]
                outlines[:0] = [s[:4] for s in shards]
                covered = np.zeros_like(seen)
                for x, y, w, h, _ in shards:
                    covered[y : y + h, x : x + w] = True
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
                row = visible[y, x : x + count]
                edges = np.flatnonzero(np.diff(row, prepend=False, append=False))
                for start, end in edges.reshape(-1, 2):
                    spans.add((address + 2 * int(start), int(end - start)))
            seen |= covered
    return raw.tobytes(), outlines, (rgba, spans, owners, chunks_at)
