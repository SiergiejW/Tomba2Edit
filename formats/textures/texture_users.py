"""Which files draw a texel of the IMG atlas, and with what part of themselves.

A chunk's texels are drawn by its own area's files, by the resident ones, and - for the resident
chunks - by every area that does not load something else over them."""

from collections import namedtuple
from pathlib import Path
import struct
from threading import RLock

import numpy as np

from formats.archive import format_detect
from psx import vram, vram_map, vram_preview

RESIDENT = vram_map.ALWAYS_RESIDENT

# kind: SMST, MDAT, SPRT or BGMP. ref: polygon number, (sprite, piece) or (column, row).
# owner: the part, entry or sprite it is in. uses: how many of a background's tiles are the same.
# clut: byte address. shown: whether it is the palette the atlas draws the texel with.
User = namedtuple("User", "kind address chunk ref owner uses clut shown")

_lock = RLock()
_disc = None  # (paths and stamps) the caches are of
_files = {}  # address -> (staged bytes or None, kind, boxes, refs)
_shards = {}


def _polygons(polygons, owner_of):
    boxes, refs = [], []
    for number, polygon in enumerate(polygons):
        us, vs = zip(*polygon["texels"])
        x, y = vram.page_origin(polygon["page"])
        boxes.append((x * 2 + min(us), y + min(vs), x * 2 + max(us) + 1, y + max(vs) + 1, polygon["clut"]))
        refs.append((number, owner_of(number, polygon), 1))
    return boxes, refs


def _patches(patches, refs):
    """Boxes of `patches`, cut where they wrap round their page."""
    boxes, out = [], []
    for patch, ref in zip(patches, refs):
        scale = 2 if patch.is_8bpp else 1
        for u0, u1 in vram_preview._runs(patch.u0, patch.ww):
            for v0, v1 in vram_preview._runs(patch.v0, patch.hh):
                boxes.append(
                    (
                        patch.page_byte_x * 2 + u0 * scale,
                        patch.page_row0 + v0,
                        patch.page_byte_x * 2 + u1 * scale,
                        patch.page_row0 + v1,
                        patch.clut_address,
                    )
                )
                out.append(ref)
    return boxes, out


def _page_offset(background, chunk):
    """How far down its page the tiles of a background of `chunk` start."""
    from formats.level_background.bgmp_render import BackgroundTextures, detect_page_y_offset
    from formats.textures.img_viewer import chunk_bounds
    from psx.vram_viewer import decode_vram_bytes

    start, end = chunk_bounds(_disc[0][0], chunk)
    if end <= start:
        return 0
    with open(_disc[2][0], "rb") as img:
        img.seek(start)
        return detect_page_y_offset(background, BackgroundTextures(decode_vram_bytes(img.read(end - start))))


def _read(dat, address, size, staged, chunk):
    """(kind, boxes, refs) of one file; kind None when it draws nothing."""
    from formats.level_background.bgmp_parser import parse_bgmp
    from formats.level_geometry import mdat
    from formats.models.smst_parser import texture_polygons
    from formats.archive.format_detect import smst_groups
    from formats.sprites.sprt_parser import parse_sprt

    if staged is None:
        dat.seek(address)
    blob = staged if staged is not None else dat.read(size)
    match = format_detect.best(blob)
    kind = match.kind if match else None
    boxes, refs = [], []
    if kind == "SMST":
        parts = [part for part, _offset, tris, quads, _size in smst_groups(blob) for _ in range(tris + quads)]
        boxes, refs = _polygons(texture_polygons(blob), lambda n, _p: parts[n])
    elif kind == "MDAT":
        boxes, refs = _polygons(mdat.texture_polygons(blob), lambda _n, p: p["entry"])
    elif kind == "SPRT":
        bank = parse_sprt(blob)
        patches = vram_preview.regions_from_sprt(bank)
        boxes, refs = _patches(
            patches,
            [
                ((s.index, p.index), s.index, 1)
                for s in bank.sprites
                for p in s.pieces
                if p.ww > 0 and p.hh > 0
            ],
        )
    elif kind == "BGMP":
        background = parse_bgmp(blob)
        tiles = {}
        for tile in background.tiles:
            tiles.setdefault((tile.page_x, tile.page_y, tile.palette), []).append(tile)
        patches, down = vram_preview.regions_from_bgmp(background), _page_offset(background, chunk)
        for patch in patches:
            patch.v0 = (patch.v0 + down) % vram.UV_WRAP
        boxes, refs = _patches(patches, [((t[0].col, t[0].row), None, len(t)) for t in tiles.values()])
    return (kind if boxes else None), np.array(boxes, np.int32).reshape(-1, 5), refs


def _open(cd):
    global _disc
    paths = [Path(cd) / f"TOMBA2.{ext}" for ext in ("IDX", "DAT", "IMG")]
    disc = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
    if disc != _disc:
        _files.clear()
        _shards.clear()
        _shards.update(vram_map.chunk_shards(paths[0], paths[2]))
        _disc = disc
    return paths


def _entries(idx, dat, chunk):
    from gui.level.scene.files import trail_files

    try:
        return dict.fromkeys(vram_preview._sdat_entries(idx, dat, chunk) + trail_files(idx, chunk))
    except (OSError, struct.error):
        return {}


def _file(dat, address, size, chunk):
    from formats.models.smst_parser import pending_blob

    staged = pending_blob(address)
    known = _files.get(address)
    if known is None or known[0] is not staged:
        try:
            read = _read(dat, address, size, staged, chunk)
        except (OSError, ValueError, IndexError, KeyError, struct.error):
            read = None, np.zeros((0, 5), np.int32), []
        known = _files[address] = (staged, *read)
    return known[1:]


def _same_sheet(paths, chunk, x, y):
    """The other areas whose copy of the shared model sheet is this one, byte for byte."""
    from formats.textures import img_colours

    rows, columns = img_colours._MODEL_PAGE
    if not (rows.start <= y < rows.stop and columns.start <= x < columns.stop):
        return []
    group = next((g for g in img_colours._MODEL_GROUPS if chunk in g), ())
    stamp = tuple(p.stat().st_mtime_ns for p in paths)
    try:
        page = {c: img_colours._shared_page(*paths, stamp, c)[0] for c in group}
    except (OSError, ValueError, IndexError, struct.error):
        return []
    return [c for c in group if c != chunk and page[c] is not None and page[c] == page[chunk]]


def _areas(paths, chunk, x, y):
    if chunk not in RESIDENT:
        return [chunk, *RESIDENT, *_same_sheet(paths, chunk, x, y)]
    loaded = {
        c
        for c, shards in _shards.items()
        if any(sx <= x // 4 < sx + w and sy <= y < sy + h for sx, sy, w, h, *_ in shards)
    }
    return [chunk, *(c for c in _shards if c != chunk and c not in loaded)]


def warm(cd, chunk, cancelled=lambda: False):
    """Read ahead what find() needs for `chunk`; None: for all of them."""
    with _lock:
        paths = _open(cd)
        chunks = list(_shards) if chunk is None or chunk in RESIDENT else [chunk, *RESIDENT]
    with open(paths[1], "rb") as dat:
        for number in chunks:
            for address, size in _entries(paths[0], paths[1], number):
                if cancelled():
                    return
                with _lock:
                    _file(dat, address, size, number)


def find(cd, chunk, x, y, clut):
    """[User] of the texel (x, y) of `chunk`, a 4bpp column and a row; those drawing it with `clut` first."""
    with _lock:
        paths = _open(cd)
        exact, near, seen = [], [], set()
        cell = vram_preview.CELL
        left, top = x // cell * cell, y // cell * cell
        with open(paths[1], "rb") as dat:
            for area in _areas(paths, chunk, x, y):
                for address, size in _entries(paths[0], paths[1], area):
                    if address in seen:
                        continue
                    seen.add(address)
                    kind, boxes, refs = _file(dat, address, size, area)
                    if kind is None:
                        continue
                    x0, y0, x1, y1, cluts = boxes.T
                    on = (x0 <= x) & (x < x1) & (y0 <= y) & (y < y1)
                    # A model's UVs stop a texel short of the tile they are of, as in texture_map().
                    by = (x0 < left + cell) & (left < x1) & (y0 < top + cell) & (top < y1) & (cluts == clut)
                    for out, rows in ((exact, on), (near, by & ~on)):
                        for n in np.flatnonzero(rows):
                            ref, owner, uses = refs[n]
                            out.append(
                                User(
                                    kind,
                                    address,
                                    area,
                                    ref,
                                    owner,
                                    uses,
                                    int(cluts[n]),
                                    int(cluts[n]) == clut,
                                )
                            )
    found = exact if any(user.shown for user in exact) else exact + near
    return sorted(found, key=lambda user: not user.shown)
