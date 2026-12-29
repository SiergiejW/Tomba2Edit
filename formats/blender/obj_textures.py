"""Turns the materials of an imported model into game textures.

The textures can come from (Source):

    images    the files an OBJ's MTL names, or the ones inside a .glb
    vram      a raw VRAM dump of the PS1 game the model came from. Materials named
              Page_XXXX_CLUT_XXXX are read straight from it
    flat      nothing: each material is its colour

discover() finds them where it can, and open_source() takes the user's choice.

Several materials can be one texture page seen through different palettes. Those pictures are read
together, so the page is stored once with one palette per material. A picture that does not fit in
16 colours is reduced on its own.

Nothing is installed here. Finding room in the game's VRAM is a separate step, so cancelling an
import changes nothing.
"""

from dataclasses import dataclass, replace
from pathlib import Path
import re
import struct

from .obj_exchange import ExchangeError, _body, _encode, _srgb
from gui.i18n import tr as _tr

PS1_MATERIAL = re.compile(r'Page_(-001|[0-9a-fA-F]{4})_CLUT_([0-9a-fA-F]{4})(?:\.\d+)?$')
VRAM_BYTES = 1048576
# Staging pages: sheets, then one of flat colours, then the palettes.
SHEET_PAGES, FLAT_PAGE, PALETTE_PAGE = 30, 30, 31
WHITE = (1.0, 1.0, 1.0)


def spelt(name):
    """A material name as Blender's OBJ writer spells it."""
    return (name or '').strip().replace(' ', '_')


def _base(name):
    """...and without the .001 Blender gives a second copy."""
    name = spelt(name)
    return name[:-4] if len(name) > 4 and name[-4] == '.' and name[-3:].isdigit() else name


def _index(info):
    """`info` under every spelling, the exact one winning."""
    out = dict(info)
    for form in (spelt, _base):
        for name, entry in info.items():
            out.setdefault(form(name), entry)
    return out


def _lookup(index, name):
    for form in (name, spelt(name), _base(name)):
        if form in index:
            return index[form]
    return None


def untextured(name):
    """A PS1 tool's name for a face that has no texture."""
    match = PS1_MATERIAL.fullmatch(spelt(name))
    return bool(match) and match[1] == '-001'


def materials(obj_path, missing_ok=False):
    obj_path = Path(obj_path)
    result = {}
    for line in obj_path.read_text(encoding='utf-8-sig').splitlines():
        if not line.startswith('mtllib '):
            continue
        path = obj_path.parent / line[7:].strip().strip('"')
        if not path.is_file():
            if missing_ok:
                continue
            raise ExchangeError(
                _tr('Material file is missing: {0}. Keep the OBJ and MTL together.').format(path.name)
            )
        result.update(read_mtl(path))
    return result


def read_mtl(path):
    path = Path(path)
    result, current = {}, None
    for row in path.read_text(encoding='utf-8-sig').splitlines():
        fields = row.strip().split(maxsplit=1)
        if len(fields) != 2:
            continue
        key, value = fields
        if key == 'newmtl':
            current = result.setdefault(value, {'color': WHITE})
        elif current is not None and key == 'Kd':
            try:
                rgb = tuple(float(v) for v in value.split())
            except ValueError as exc:
                raise ExchangeError(_tr('Invalid diffuse colour in {0}.').format(path.name)) from exc
            if len(rgb) != 3 or any(not 0 <= v <= 1 for v in rgb):
                raise ExchangeError(_tr('Diffuse colours in {0} must be RGB in 0..1.').format(path.name))
            current['color'] = rgb
        elif current is not None and key == 'map_Kd':
            if value.startswith('-'):
                raise ExchangeError(
                    _tr(
                        'MTL texture transform options are unsupported. Apply the UV transform in Blender before exporting.'
                    )
                )
            current['image'] = path.parent / value.strip('"')
    return result


@dataclass
class Source:
    kind: str  # 'images', 'vram' or 'flat'
    label: str = ''  # the file, for the user
    images: dict = None  # {material: {'color': rgb, 'image': picture or path}}
    vram: bytes = None
    origin: str = ''  # 'model', 'beside' or 'chosen'

    def textured(self, names):
        """Those of `names` this has a texture for."""
        if self.kind == 'vram':
            return {n for n in names if PS1_MATERIAL.fullmatch(spelt(n)) and not untextured(n)}
        if self.kind != 'images':
            return set()
        index = _index(self.images)
        found = set()
        for name in names:
            image = (_lookup(index, name) or {}).get('image')
            if image is not None and (not isinstance(image, Path) or image.is_file()):
                found.add(name)
        return found


def own_images(model_path):
    """Material information from the model's file."""
    path = Path(model_path)
    if path.suffix.lower() in ('.glb', '.gltf'):
        from .gltf_import import materials as embedded

        return embedded(path)
    return materials(path, missing_ok=True)


def discover(model_path, names):
    """The best Source to be had without asking.

    The model's own images first. Where they do not cover it: a .vram of
    the model's name, then whichever .glb beside it has images under the
    most of these material names."""
    from .gltf_import import material_names, materials as embedded

    path = Path(model_path)
    wanted = {n for n in names if not untextured(n)}
    own = Source('images', path.name, images=own_images(path), origin='model')
    have = own.textured(wanted)
    if len(have) == len(wanted):
        return own
    dump = path.with_suffix('.vram')
    if (
        dump.is_file()
        and dump.stat().st_size == VRAM_BYTES
        and all(PS1_MATERIAL.fullmatch(spelt(n)) for n in names)
    ):
        return Source('vram', dump.name, vram=dump.read_bytes(), origin='beside')
    best = None
    try:
        beside = [p for p in path.parent.iterdir() if p.suffix.lower() in ('.glb', '.gltf') and p != path]
    except OSError:
        beside = []
    for other in sorted(beside)[:200]:
        try:
            pictured = _index({n: True for n, image in material_names(other).items() if image})
            score = sum(1 for n in wanted - have if _lookup(pictured, n))
            rank = (score, other.stem == path.stem, other.stat().st_mtime)
        except (ValueError, OSError, KeyError, struct.error):
            continue
        if score and (best is None or rank > best[0]):
            best = rank, other
    if best is None:
        return own
    try:
        return merged(own, Source('images', best[1].name, images=embedded(best[1]), origin='beside'))
    except (ValueError, OSError, KeyError, struct.error):
        return own


def merged(own, other):
    """`other`, except where the model's own file already has the picture."""
    if other.kind != 'images' or not own.images:
        return other
    images = dict(other.images)
    index = _index(other.images)
    for name, entry in own.images.items():
        if entry.get('image') is not None or _lookup(index, name) is None:
            images[name] = entry
    return replace(other, images=images)


def open_source(path, kind):
    """A file the user picked, as the `kind` of source they said it is."""
    path = Path(path)
    suffix = path.suffix.lower()
    if kind == 'vram':
        if path.stat().st_size != VRAM_BYTES:
            raise ExchangeError(
                _tr(
                    "{0} is not a raw VRAM dump. A dump has 1024 × 512 16-bit words, 1,048,576 "
                    "bytes, and this file has {1:,}."
                ).format(path.name, path.stat().st_size)
            )
        return Source('vram', path.name, vram=path.read_bytes(), origin='chosen')
    if suffix in ('.glb', '.gltf'):
        from .gltf_import import materials as embedded

        images = embedded(path)
    elif suffix == '.mtl':
        images = read_mtl(path)
    elif suffix == '.obj':
        images = materials(path)
    else:
        raise ExchangeError(
            _tr('Choose a .glb or .gltf with the images inside it, or an .mtl that names image files.')
        )
    return Source('images', path.name, images=images, origin='chosen')


# --- pictures into 4-bit sheets ----------------------------------------


def _words(rgba):
    """RGBA bytes as PS1 colours. 0 is the transparent one, so black is
    the same black with its top bit set."""
    import numpy as np

    r, g, b = (rgba[..., c].astype(np.uint16) >> 3 for c in range(3))
    words = r | g << 5 | b << 10
    words[words == 0] = 0x8000
    words[rgba[..., 3] < 128] = 0
    return words


def _shared(pictures):
    """(indices, a palette a picture) for pictures of one page, or None
    where they do not agree on 16 indices."""
    import numpy as np

    stack = np.stack([_words(p) for p in pictures], axis=-1).reshape(-1, len(pictures))
    found, inverse = np.unique(stack, axis=0, return_inverse=True)
    if len(found) > 16:
        return None
    palettes = np.zeros((len(pictures), 16), np.uint16)
    palettes[:, : len(found)] = found.T
    return inverse.reshape(pictures[0].shape[:2]).astype(np.uint16), palettes


def _sixteen(rgb, count):
    """(count 5-bit centres, centre per pixel) for opaque `rgb` pixels.
    Every distinct colour has a say (weight: the square root of how often it
    appears) and seeds go farthest first, so a small, clearly different
    detail - a gold zipper on a white dress - keeps its own entry instead of
    being outvoted by many near-identical shades."""
    import numpy as np

    five = (rgb.reshape(-1, 3) >> 3).astype(np.float64)
    if not len(five):
        return np.zeros((count, 3)), np.zeros(0, np.int64)
    cols, inverse, seen = np.unique(five, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    if len(cols) <= count:
        centres = np.zeros((count, 3))
        centres[: len(cols)] = cols
        return centres, inverse
    weight = np.sqrt(seen)
    chosen = [int(np.argmax(weight))]
    gap = ((cols - cols[chosen[0]]) ** 2).sum(axis=1)
    for _ in range(count - 1):
        k = int(np.argmax(gap))
        chosen.append(k)
        gap = np.minimum(gap, ((cols - cols[k]) ** 2).sum(axis=1))
    centres = cols[chosen].copy()
    for _ in range(12):
        near = ((cols[:, None, :] - centres[None]) ** 2).sum(axis=2).argmin(axis=1)
        for k in range(count):
            mine = near == k
            if mine.any():
                centres[k] = (cols[mine] * weight[mine, None]).sum(axis=0) / weight[mine].sum()
    near = ((cols[:, None, :] - centres[None]) ** 2).sum(axis=2).argmin(axis=1)
    return centres, near[inverse]


def _reduced(rgba):
    """(indices, palette, exact) for one picture."""
    import numpy as np

    shared = _shared([rgba])
    if shared:
        return shared[0], shared[1][0], True
    opaque = rgba[..., 3] >= 128
    count = 16 if opaque.all() else 15
    centres, which = _sixteen(rgba[..., :3][opaque], count)
    indices = np.zeros(rgba.shape[:2], np.uint16)
    indices[opaque] = which + (16 - count)
    colours = np.clip(np.round(centres), 0, 31).astype(np.uint16)
    words = colours[:, 0] | colours[:, 1] << 5 | colours[:, 2] << 10
    words[words == 0] = 0x8000
    palette = np.zeros(16, np.uint16)
    palette[16 - count :] = words
    return indices, palette, False


def _picture(name, entry):
    """A material's picture as RGBA bytes, or None."""
    import numpy as np
    from PIL import Image

    image = entry.get('image')
    if image is None:
        return None
    if isinstance(image, Path):
        if not image.is_file():
            raise ExchangeError(
                _tr(
                    'Texture for "{0}" is missing: {1}. Copy the image with the OBJ/MTL or correct its path.'
                ).format(name, image)
            )
        with Image.open(image) as opened:
            return np.array(opened.convert('RGBA'))
    return np.array(image.convert('RGBA'))


def _fitted(rgba, tile):
    """(picture no wider or taller than `tile` and whole halfwords across,
    resampled?, (width, height) its UVs span). A width short of a halfword
    is padded with its edge column, not resampled - every texel stays."""
    import numpy as np
    from PIL import Image

    height, width = rgba.shape[:2]
    if width <= tile and height <= tile:
        extra = -width % 4
        if extra:
            rgba = np.pad(rgba, ((0, 0), (0, extra), (0, 0)), mode="edge")
        return rgba, False, (width, height)
    size = ((min(width, tile) + 3) // 4 * 4, min(height, tile))
    return np.array(Image.fromarray(rgba).resize(size, Image.Resampling.LANCZOS)), True, size


def _from_images(faces, images):
    import numpy as np

    index = _index(images)
    names = sorted({f.material for f in faces})
    entries = {n: _lookup(index, n) or {'color': WHITE} for n in names}
    pictures = {n: _picture(n, entries[n]) for n in names}
    summary = {'copied': 0, 'reduced': 0, 'flat': 0, 'resized': 0, 'tile': 256}

    def tint(name):
        # An MTL's Kd beside a map_Kd is Blender's unconnected default,
        # not a tint. A glTF's factor is one.
        entry = entries[name]
        return tuple(entry['color']) if entry.get('tint') else WHITE

    vram = np.zeros((512, 1024), np.uint16)
    palettes, placed = [], {}  # placed: name -> (page, palette, u, v, width, height)

    def palette(words):
        n = len(palettes)
        if n >= 1024:
            raise ExchangeError(_tr('More than 1,024 palettes: combine materials in Blender first.'))
        palettes.append(words)
        x, y = 960 + n % 4 * 16, 256 + n // 4
        vram[y, x : x + 16] = words
        return y * 64 + x // 16

    def sheet(page, u, v, indices):
        height, width = indices.shape
        x, y = page % 16 * 64 + u // 4, page // 16 * 256 + v
        vram[y : y + height, x : x + width // 4] = (
            indices[:, 0::4] | indices[:, 1::4] << 4 | indices[:, 2::4] << 8 | indices[:, 3::4] << 12
        )

    # One page through several CLUTs, put back as one page.
    pages, groups = 0, {}
    for name in names:
        match = PS1_MATERIAL.fullmatch(spelt(name))
        picture = pictures[name]
        if (
            match
            and match[1] != '-001'
            and picture is not None
            and picture.shape[:2] == (256, 256)
            and tint(name) == WHITE
        ):
            page = int(match[1], 16)
            groups.setdefault((page & 31, page >> 7 & 3), []).append(name)
    for members in groups.values():
        shared = _shared([pictures[n] for n in members]) if pages < SHEET_PAGES else None
        if shared is None:
            continue
        sheet(pages, 0, 0, shared[0])
        for name, words in zip(members, shared[1]):
            placed[name] = (pages, palette(words), 0, 0, 256, 256)
        summary['copied'] += len(members)
        pages += 1

    # Every other picture on its own, the same picture once.
    alone = {}
    for name in names:
        if name in placed or pictures[name] is None:
            continue
        alone.setdefault(
            (
                (
                    id(entries[name].get('image'))
                    if not isinstance(entries[name].get('image'), Path)
                    else entries[name]['image']
                ),
                tint(name),
            ),
            [],
        ).append(name)
    left = SHEET_PAGES - pages
    tile = next((t for t in (256, 128, 64) if len(alone) <= left * (256 // t) ** 2), None)
    if tile is None:
        raise ExchangeError(
            _tr(
                "{0} separate texture images are too many. Combine them into atlases in Blender "
                "first."
            ).format(len(alone))
        )
    summary['tile'] = tile
    across = 256 // tile
    for slot, members in enumerate(alone.values()):
        rgba, resized, (span_w, span_h) = _fitted(pictures[members[0]], tile)
        colour = tint(members[0])
        if colour != WHITE:
            rgba = rgba.copy()
            rgba[..., :3] = (rgba[..., :3] * np.array([_srgb(c) for c in colour])).clip(0, 255)
        indices, words, exact = _reduced(rgba)
        page, cell = pages + slot // across**2, slot % across**2
        u, v = cell % across * tile, cell // across * tile
        sheet(page, u, v, indices)
        clut = palette(words)
        for name in members:
            placed[name] = (page, clut, u, v, span_w, span_h)
        summary['copied' if exact and not resized else 'reduced'] += len(members)
        summary['resized'] += len(members) * resized

    # Plain colours: a halfword each, fifteen to a palette.
    colours = sorted({tuple(entries[n]['color']) for n in names if n not in placed})
    for start in range(0, len(colours), 15):
        words = np.zeros(16, np.uint16)
        for i, colour in enumerate(colours[start : start + 15], 1):
            r, g, b = (min(31, round(_srgb(c) * 255) >> 3) for c in colour)
            words[i] = (r | g << 5 | b << 10) or 0x8000
        clut = palette(words)
        for i, colour in enumerate(colours[start : start + 15], 1):
            n = start + i - 1
            if n >= 64 * 256:
                raise ExchangeError(_tr('Too many plain-colour materials.'))
            vram[256 + n // 64, FLAT_PAGE % 16 * 64 + n % 64] = 0x1111 * i
            for name in names:
                if name not in placed and tuple(entries[name]['color']) == colour:
                    placed[name] = (FLAT_PAGE, clut, n % 64 * 4, n // 64, 0, 0)
                    summary['flat'] += 1

    converted = []
    for face in faces:
        page, clut, u, v, width, height = placed[face.material]
        if width and any(uv is None for uv in face.uvs):
            raise ExchangeError(
                _tr('Object "{0}" needs UVs for material "{1}". Unwrap it in Blender.').format(
                    face.object, face.material
                )
            )
        uvs = (
            tuple((u + x, v + y) for x, y in _texels(face, width, height))
            if width
            else ((u, v),) * len(face.vertices)
        )
        code = 0x34 if len(face.vertices) == 3 else 0x3C
        converted.append(replace(face, uvs=uvs, material=f'T2_{code:02X}_00_{clut:04X}_{page:04X}'))
    return converted, vram.astype('<u2').tobytes(), summary


def _from_vram(faces, source_vram):
    vram = bytearray(source_vram)
    if len(vram) != VRAM_BYTES:
        raise ExchangeError(
            _tr('Source VRAM must be a raw 1024 × 512 image of 16-bit words (1,048,576 bytes).')
        )
    parsed = {f.material: PS1_MATERIAL.fullmatch(spelt(f.material)) for f in faces}
    bad = next((name for name, match in parsed.items() if match is None), None)
    if bad is not None:
        raise ExchangeError(
            _tr(
                'Material "{0}" does not name a PS1 page/CLUT, so a VRAM dump cannot texture it. Use images for this model instead.'
            ).format(bad)
        )
    used = {int(m[1], 16) & 31 for m in parsed.values() if m[1] != '-001'}
    white = next((p for p in range(32) if p not in used), None)
    if white is None and any(m[1] == '-001' for m in parsed.values()):
        raise ExchangeError(_tr('No source page remains for untextured faces.'))
    if white is not None:
        x, y = white % 16 * 64, white // 16 * 256
        struct.pack_into('<H', vram, y * 2048 + x * 2, 0x1111)
        vram[(y + 255) * 2048 + x * 2 : (y + 255) * 2048 + x * 2 + 32] = struct.pack(
            '<16H', 0, 0x7FFF, *([0] * 14)
        )
        white_clut = (y + 255) * 64 + x // 16
    converted = []
    for face in faces:
        m = parsed[face.material]
        textured = m[1] != '-001'
        if textured and any(uv is None for uv in face.uvs):
            raise ExchangeError(
                _tr('Object "{0}" needs UVs for material "{1}". Unwrap it in Blender.').format(
                    face.object, face.material
                )
            )
        page, clut = (int(m[1], 16) & 31, int(m[2], 16)) if textured else (white, white_clut)
        code = 0x34 if len(face.vertices) == 3 else 0x3C
        converted.append(
            replace(
                face,
                material=f'T2_{code:02X}_00_{clut:04X}_{page:04X}',
                uvs=face.uvs if textured else ((0, 0),) * len(face.vertices),
            )
        )
    names = set(parsed)
    flat = sum(untextured(n) for n in names)
    return (
        converted,
        bytes(vram),
        {'copied': len(names) - flat, 'reduced': 0, 'flat': flat, 'resized': 0, 'tile': 256},
    )


def _texels(face, width, height):
    """Each corner's texel in a `width` x `height` picture. A page picture (256 x 256, a PS1 tool's)
    keeps the page texels; any other uses the file's UVs directly, so that a narrow picture's
    edge column is exact: a UV on a texel's corner or centre is that texel, 1.0 the last one.
    """
    if face.fine is None or (width, height) == (256, 256):
        return tuple(
            (
                min(width - 1, max(0, int(p[0] * width // 256))),
                min(height - 1, max(0, int(p[1] * height // 256))),
            )
            for p in face.uvs
        )
    return tuple(
        (min(width - 1, max(0, int(fu * width + 1e-4))), min(height - 1, max(0, int(fv * height + 1e-4))))
        for fu, fv in face.fine
    )


# Texels per game unit a new picture keeps. The game's own characters are
# painted at 0.2 to 0.7, and one unit is about half a pixel on screen.
DETAIL = 0.8
UNSEEN = 0.4  # of that for a picture only faces turned to the ground show (soles)
SHARP = 1.8  # and for pictures marked to keep more detail


def _scaled(picture, size):
    """`picture` at (width, height), colours weighted by opacity, so a
    cut-out's edge takes no colour from outside it."""
    import numpy as np
    from PIL import Image

    a = picture[..., 3:].astype(np.float32) / 255
    layers = np.concatenate([picture[..., :3] * a, a * 255], axis=2)
    small = np.stack(
        [
            np.asarray(Image.fromarray(layers[..., c]).resize(size, Image.Resampling.LANCZOS))
            for c in range(4)
        ],
        axis=2,
    )
    alpha = np.clip(small[..., 3:], 0, 255)
    rgb = np.where(alpha > 0, small[..., :3] * 255 / np.maximum(alpha, 1), 0)
    return np.concatenate([np.clip(rgb, 0, 255), alpha], axis=2).round().astype(np.uint8)


def plain(source, names):
    """Those of `names` that are a colour somebody chose, with no picture. A
    material left at a default grey or white more likely lost its picture."""
    if source.kind != "images":
        return set()
    index, out = _index(source.images or {}), set()
    for name in names:
        entry = _lookup(index, name)
        if not entry or entry.get("image") is not None or entry.get("color") is None:
            continue
        colour = [float(c) for c in entry["color"][:3]]
        if max(colour) - min(colour) > 0.004 or min(abs(colour[0] - d) for d in (1.0, 0.8, 0.604)) > 0.01:
            out.add(name)
    return out


def _filled(picture, uvs):
    """`picture` with the texels no face of `uvs` (texel polygons) covers
    painted like the nearest covered ones, so scaling it down does not blend
    in a border or a neighbour that was never meant to show."""
    import numpy as np

    h, w = picture.shape[:2]
    used = np.zeros((h, w), bool)
    for poly in uvs:
        p = np.asarray(poly, float)
        for i in range(1, len(p) - 1):
            a, b, c = p[0], p[i], p[i + 1]
            x0, y0 = np.maximum(np.floor(np.minimum(np.minimum(a, b), c)), 0).astype(int)
            x1, y1 = np.minimum(np.ceil(np.maximum(np.maximum(a, b), c)), (w, h)).astype(int)
            if x1 <= x0 or y1 <= y0:
                continue
            xs, ys = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
            turn = np.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) or 1
            inside = np.ones(xs.shape, bool)
            for q, r in ((a, b), (b, c), (c, a)):
                size = max(float(np.hypot(*(r - q))), 1e-6)
                inside &= turn * ((r[0] - q[0]) * (ys - q[1]) - (r[1] - q[1]) * (xs - q[0])) / size >= -0.25
            used[y0:y1, x0:x1] |= inside
    if used.all() or not used.any():
        return picture
    out, known = picture.copy(), used.copy()
    while not known.all():
        fresh = np.zeros_like(known)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            near = np.roll(known, (dy, dx), (0, 1))
            if dy:
                near[0 if dy > 0 else -1] = False
            if dx:
                near[:, 0 if dx > 0 else -1] = False
            take = near & ~known & ~fresh
            out[take] = np.roll(out, (dy, dx), (0, 1))[take]
            fresh |= take
        known |= fresh
    return out


def at_detail(faces, source, detail=DETAIL, sharp=()):
    """(source, pictures scaled) with each picture painted finer than
    `detail` texels per game unit scaled down to it; materials in `sharp`
    keep SHARP times that. UVs are fractions of the picture, so the faces need
    no change. Page pictures are left alone."""
    import math
    import numpy as np
    from PIL import Image

    if source.kind != "images" or not detail:
        return source, 0
    index = _index(source.images or {})
    spent = {}  # id(entry) -> [entry, picture, area on the body, texel area]
    for f in faces:
        entry = _lookup(index, f.material)
        if (
            not entry
            or entry.get("image") is None
            or f.fine is None
            or PS1_MATERIAL.fullmatch(spelt(f.material))
        ):
            continue
        if id(entry) not in spent:
            picture = _picture(f.material, entry)
            if picture is None or picture.shape[:2] == (256, 256):
                continue
            spent[id(entry)] = [entry, picture, 0.0, 0.0, [], 0.0, False]
        row = spent[id(entry)]
        row[6] |= f.material in sharp
        h, w = row[1].shape[:2]
        p, t = np.array(f.vertices, float), np.array(f.fine, float) * [w, h]
        row[4].append(t)
        for i in range(1, len(p) - 1):
            n = np.cross(p[i] - p[0], p[i + 1] - p[0]) / 2
            row[2] += float(np.linalg.norm(n))
            row[5] += float(np.linalg.norm(n)) if n[1] < -0.9 * np.linalg.norm(n) else 0.0
            a, b = t[i] - t[0], t[i + 1] - t[0]
            row[3] += abs(float(a[0] * b[1] - a[1] * b[0])) / 2
    images, scaled = dict(source.images or {}), 0
    for entry, picture, body, texels, uvs, down, wanted in spent.values():
        if body <= 0 or texels <= 0:
            continue
        k = detail * (SHARP if wanted else UNSEEN if down > 0.95 * body else 1.0) / math.sqrt(texels / body)
        if k >= 0.9:
            continue
        picture = _filled(picture, uvs)
        h, w = picture.shape[:2]
        out = _scaled(picture, (max(4, round(w * k)), max(4, round(h * k))))
        for key, value in list(images.items()):
            if value is entry:
                images[key] = dict(entry, image=Image.fromarray(out, "RGBA"))
        scaled += 1
    return (replace(source, images=images) if scaled else source), scaled


def _split_rich(faces, images):
    """A picture with more colours than one palette: a material per island of
    its faces (overlapping UV boxes), cropped to the island, so a small
    detail (a zipper) gets its own 16 colours instead of being merged away.
    Returns (faces, images), unchanged where nothing needs it."""
    import numpy as np
    from PIL import Image

    index = _index(images)
    by = {}
    for n, f in enumerate(faces):
        by.setdefault(f.material, []).append(n)
    faces, images = list(faces), dict(images)
    for name, members in by.items():
        entry = _lookup(index, name)
        if not entry or entry.get('image') is None or PS1_MATERIAL.fullmatch(spelt(name)):
            continue
        if any(None in faces[n].uvs for n in members):
            continue
        picture = _picture(name, entry)
        if picture is None:
            continue
        h, w = picture.shape[:2]
        opaque = picture[..., 3] >= 128
        colours = len(
            np.unique((picture[..., :3][opaque] >> 3).astype(np.uint16) @ np.array([1, 32, 1024], np.uint16))
        )
        if colours + (0 if opaque.all() else 1) <= 16:
            continue
        boxes = []
        for n in members:
            corners = _texels(faces[n], w, h)
            xs, ys = [x for x, _y in corners], [y for _x, y in corners]
            boxes.append([min(xs), min(ys), max(xs), max(ys)])
        parent = list(range(len(boxes)))

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(boxes)):
            for j in range(i):
                a, b = boxes[i], boxes[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    parent[root(i)] = root(j)
        islands = {}
        for i in range(len(boxes)):
            islands.setdefault(root(i), []).append(i)
        if len(islands) < 2:
            continue
        for k, group in enumerate(islands.values()):
            x0 = min(boxes[i][0] for i in group)
            y0 = min(boxes[i][1] for i in group)
            x1 = max(boxes[i][2] for i in group) + 1
            y1 = max(boxes[i][3] for i in group) + 1
            sub = f"{name}~{k}"
            images[sub] = dict(entry, image=Image.fromarray(np.ascontiguousarray(picture[y0:y1, x0:x1])))
            cw, ch = x1 - x0, y1 - y0
            for i in group:
                n = members[i]
                corners = _texels(faces[n], w, h)
                fine = tuple(((x - x0 + 0.5) / cw, (y - y0 + 0.5) / ch) for x, y in corners)
                faces[n] = replace(
                    faces[n],
                    material=sub,
                    fine=fine,
                    uvs=tuple((int(a * 256), int(b * 256)) for a, b in fine),
                )
    return faces, images


def build(faces, source):
    """(SMST-shaped packets, their 4-bit staging VRAM, summary, order).

    `order[i]` is the face that record i was made from: a group keeps its
    triangles before its quads."""
    faces = list(faces)
    if source.kind == 'vram':
        converted, vram, summary = _from_vram(faces, source.vram)
    else:
        images = source.images or {}
        if source.kind == 'flat':
            images = {name: {'color': entry['color']} for name, entry in images.items()}
        else:
            faces, images = _split_rich(faces, images)
        converted, vram, summary = _from_images(faces, images)
    order = sorted(range(len(faces)), key=lambda i: len(faces[i].vertices))
    packets = [_encode(f, {}) for f in converted]
    return struct.pack('<HHI', 0, 1, 8) + _body(packets, b'\0' * 16), vram, summary, order


def packets(faces):
    """Faces that keep the target's materials, as an SMST-shaped run, for measuring the texture
    space they still use. None if there are none.
    """
    made = []
    for face in faces:
        try:
            made.append(_encode(face, {}))
        except ExchangeError:
            continue
    return struct.pack('<HHI', 0, 1, 8) + _body(made, b'\0' * 16) if made else None


def source_packets(faces, obj_path, source_vram=None):
    """Return an SMST-shaped source stream and its own 4bpp texture VRAM."""
    source = (
        Source('vram', vram=source_vram)
        if source_vram is not None
        else Source('images', images=own_images(obj_path))
    )
    return build(faces, source)[:2]
