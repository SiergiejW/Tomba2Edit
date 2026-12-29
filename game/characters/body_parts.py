"""Taking models apart and joining them again."""

from pathlib import Path
import struct

import numpy as np

from formats.animation import skeleton_tree
from formats.models import smst_edit
from game.characters.costumes import COSTUMES, SPARES, SYSTEM_CHUNK, Source, SwapError, exe_at
from game.levels import texture_migrate
from gui.i18n import tr as _tr
from psx import vram as psx_vram


def installed(exe, dat, idx, slot=0):
    """A costume as the project has it now - Tomba on a retail disc, the
    swapped body after an install. Its art is resident, so editing it in
    Blender and bringing it back costs only what was repainted or added."""
    from formats.archive import repacker

    c = COSTUMES[slot]
    start, end = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges'][slot]
    rows = skeleton_tree.read_table(exe, exe_at(c.table), 17)
    return Source(
        _tr('{0} slot as installed').format(c.name),
        bytes(dat[start:end]),
        [tuple(r) for r in rows],
        SYSTEM_CHUNK,
        _tr("costume slot {0} from this project").format(slot),
    )


class Resident(tuple):
    """(VRAM, claimed map) of chunks 0-2, plus the resident models whose
    exported texture crops a file may bring back unchanged."""

    def __new__(cls, vram, claimed, models=(), files=None):
        out = super().__new__(cls, (vram, claimed))
        out.models = list(models)
        out.files = files  # (dat, idx, img) paths, for disc_crops
        out.retail = None  # Resident of the source disc, once the project's differs
        out._crops = None
        out._disc = None
        return out

    @property
    def disc_crops(self):
        """{key: (clut, transparent, crop, chunk)} for every other model on the
        disc, each against its own area's VRAM - built on first use."""
        if self._disc is None:
            self._disc = disc_crops(*self.files) if self.files else {}
        return self._disc

    @property
    def crops(self):
        if self._crops is None:
            self._crops = export_crops(self.models, self[0])
        return self._crops


def resident(idx_path, img_path, dat_path=None):
    """Data loaded in every area (chunks 0-2). With the DAT also the costume models that use it, to
    recognise their exported crops.
    """
    from formats.archive import repacker
    from psx import vram_map

    idx, img = Path(idx_path).read_bytes(), Path(img_path).read_bytes()
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    vram = vram_map.loaded_vram(shards, _vram_reader(idx, img), SYSTEM_CHUNK)
    models = []
    if dat_path is not None:
        dat = Path(dat_path).read_bytes()
        trail = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges']
        models = [bytes(dat[s:e]) for s, e in trail[: len(COSTUMES)]]
    files = (Path(dat_path), Path(idx_path), Path(img_path)) if dat_path is not None else None
    return Resident(bytes(vram), vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT), models, files)


def disc_crops(dat_path, idx_path, img_path):
    """export_crops for every SMST of every non-resident chunk, with the same keys. Each entry
    includes the chunk of its VRAM.
    """
    from formats.archive import repacker
    from psx import vram_map

    dat, idx, img = (Path(x).read_bytes() for x in (dat_path, idx_path, img_path))
    chunks = repacker.parse_idx_bytes(idx)
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    reader = _vram_reader(idx, img)
    out = {}
    for n, c in enumerate(chunks):
        if n in vram_map.ALWAYS_RESIDENT or n not in shards:
            continue
        ptrs = c['sdat_pointers']
        models = []
        for k, (_fid, off) in enumerate(ptrs):
            stop = ptrs[k + 1][1] if k + 1 < len(ptrs) else c['dat_end'] - c['dat_start']
            data = bytes(dat[c['dat_start'] + off : c['dat_start'] + stop])
            if _is_smst(data):
                try:
                    models.append(_trim(data))
                except Exception:
                    pass
        if not models:
            continue
        vram = bytes(vram_map.loaded_vram(shards, reader, n))
        for key, (clut, transparent, crop) in export_crops(models, vram).items():
            out.setdefault(key, (clut, transparent, crop, n))
    return out


def export_crops(models, vram):
    """{(h, w, picture bytes): (clut, transparent, (x0, y0, x1, y1))} - every
    palette crop formats/blender/gltf_export.build writes for these models,
    with and without the spare groups the viewer hides."""
    from formats.blender import gltf_export as ge
    from formats.models.smst_parser import parse_smst

    atlas = ge.index_atlas(vram)
    out = {}
    for model in models:
        try:
            md = parse_smst(model)
        except Exception:
            continue
        uvs = np.asarray(md["texture_coords"], dtype=np.float32)
        group_of = {}
        for g in md["groups"]:
            for f in range(g.first_face, g.first_face + g.face_count):
                group_of[f] = g.index
        for skip in (set(), set(SPARES), set(SPARES) | {21, 22}):
            by = {}
            for f, face in enumerate(md["faces"]):
                if group_of.get(f) in skip:
                    continue
                _page, clut, transparent = md["texture_info"][f][:3]
                by.setdefault((clut, bool(transparent)), []).extend(ge._triangles(face))
            for (clut, transparent), tris in by.items():
                used = sorted({i for t in tris for i in t})
                part = uvs[used]
                px = np.clip(part[:, 0] * ge.ATLAS_WIDTH, 0, ge.ATLAS_WIDTH)
                py = np.clip(part[:, 1] * ge.ATLAS_HEIGHT, 0, ge.ATLAS_HEIGHT)
                ix0 = min(int(np.floor(px.min())), ge.ATLAS_WIDTH - 1)
                iy0 = min(int(np.floor(py.min())), ge.ATLAS_HEIGHT - 1)
                ix1 = max(int(np.ceil(px.max())), ix0 + 1)
                iy1 = max(int(np.ceil(py.max())), iy0 + 1)
                x0, y0 = max(0, ix0 - ge.PAD), max(0, iy0 - ge.PAD)
                x1, y1 = min(ge.ATLAS_WIDTH, ix1 + ge.PAD), min(ge.ATLAS_HEIGHT, iy1 + ge.PAD)
                inner = np.pad(
                    atlas[iy0:iy1, ix0:ix1], ((iy0 - y0, y1 - iy1), (ix0 - x0, x1 - ix1)), mode="edge"
                )
                baked = ge.palette(vram, clut, transparent)[inner]
                out.setdefault(
                    (baked.shape[0], baked.shape[1], baked.tobytes()),
                    (clut, bool(transparent), (x0, y0, x1, y1)),
                )
    return out


def _crop_materials(faces, source, resident_art, pool="resident", names=None):
    """{material: entry} for materials whose picture is, pixel for pixel, a
    crop an export wrote: of resident art (clut, transparent, crop), or with
    pool="disc" of any other model (..., chunk)."""
    from formats.blender import obj_textures

    crops = getattr(resident_art, "crops" if pool == "resident" else "disc_crops", None)
    if not crops or source.kind != "images":
        return {}
    index = obj_textures._index(source.images or {})
    out = {}
    for name in (names if names is not None else {f.material for f in faces}):
        entry = obj_textures._lookup(index, name)
        if entry is None or entry.get("image") is None:
            continue
        picture = obj_textures._picture(name, entry)
        if picture is None:
            continue
        found = crops.get((picture.shape[0], picture.shape[1], np.ascontiguousarray(picture).tobytes()))
        if found:
            out[name] = found
    return out


def _from_crop(face, clut, transparent, crop):
    """A face on a crop material, back on its page as a T2 material."""
    from dataclasses import replace

    x0, y0, x1, y1 = crop
    w, h = x1 - x0, y1 - y0
    points = []
    for u, v in face.uvs:
        ax = int(round(x0 + (u + 0.5) / 256 * w - 0.5))
        ay = int(round(y0 + (v + 0.5) / 256 * h - 0.5))
        points.append((ax, ay))
    pages = {(ax // 256, ay // 256) for ax, ay in points}
    if len(pages) != 1:
        return None
    col, row = pages.pop()
    page = row * 16 + col
    x, y = psx_vram.clut_address_xy(clut)
    attribute = (x // 16) | (y << 6)
    code = (0x34 if len(face.vertices) == 3 else 0x3C) | (2 if transparent else 0)
    return replace(
        face,
        uvs=tuple((ax % 256, ay % 256) for ax, ay in points),
        material=f"T2_{code:02X}_00_{attribute:04X}_{page:04X}",
    )


def _chunk_file(dat, chunks, chunk, file_id):
    c = chunks[chunk]
    pointers = c['sdat_pointers']
    for n, (fid, offset) in enumerate(pointers):
        if fid == file_id:
            stop = pointers[n + 1][1] if n + 1 < len(pointers) else c['dat_end'] - c['dat_start']
            return bytes(dat[c['dat_start'] + offset : c['dat_start'] + stop])
    raise SwapError(_tr('AREA_{0:02X} has no file {1}').format(chunk, file_id))


def _trim(model):
    """An SMST cut to its last group's end - SDAT entries run to the next
    file, which may be something else entirely."""
    walked = smst_edit.smst_groups(model)
    # aliased groups point back, so the end is the furthest one
    return bytes(model[: max(offset + size for _i, offset, _t, _q, size in walked)])


# --- skeletons --------------------------------------------------------


def absolute(bones):
    """Rest position of every bone in the table's own axes."""
    out = []
    for parent, x, y, z in bones:
        base = out[parent] if parent >= 0 else (0, 0, 0)
        out.append((base[0] + x, base[1] + y, base[2] + z))
    return out


def _children(bones):
    kids = {}
    for i, (parent, *_rest) in enumerate(bones):
        kids.setdefault(parent, []).append(i)
    return kids


def _chain(bones, kids, start, length):
    out = [start]
    while len(out) < length:
        nxt = kids.get(out[-1])
        if not nxt:
            break
        # the child that continues the limb, not a side branch
        out.append(max(nxt, key=lambda k: sum(v * v for v in bones[k][1:])))
    return out


def roles(bones):
    """{tomba bone: this skeleton's bone}, read off its shape.

    Chest: the bone two sideways (+/-z) chains leave. Pelvis: the one two
    downward chains leave. Head: the chest child that goes up."""
    kids = _children(bones)
    at = absolute(bones)

    def side_chains(b, downward):
        out = {}
        for k in kids.get(b, ()):
            _p, x, y, z = bones[k]
            chain = _chain(bones, kids, k, 3)
            tip = at[chain[-1]]
            dy = tip[1] - at[b][1]
            dz = tip[2] - at[b][2]
            if abs(z) < 4 and abs(dz) < 8:
                continue
            if downward != (dy > abs(dz)):
                continue
            side = 1 if dz > 0 or (dz == 0 and z > 0) else -1
            if side not in out or abs(dz) + abs(dy) > out[side][0]:
                out[side] = (abs(dz) + abs(dy), chain)
        return {s: c for s, (_m, c) in out.items()}

    found = {}
    for b in range(len(bones)):
        arms = side_chains(b, False)
        legs = side_chains(b, True)
        if len(arms) == 2 and 0 not in found:
            found[0] = b
            for side, first in ((1, 2), (-1, 5)):
                for n, bone in enumerate(arms[side]):
                    found[first + n] = bone
            up = [k for k in kids.get(b, ()) if k not in arms[1] + arms[-1] and bones[k][2] < 0]
            if up:
                found[1] = min(up, key=lambda k: bones[k][2])
        if len(legs) == 2 and 8 not in found:
            found[8] = b
            for side, first in ((1, 9), (-1, 12)):
                for n, bone in enumerate(legs[side]):
                    found[first + n] = bone
    if 1 in found:
        hair = _chain(bones, kids, kids[found[1]][0], 2) if kids.get(found[1]) else []
        for n, bone in enumerate(hair):
            found[15 + n] = bone
    return found


def auto_map(source_bones, target_bones):
    """[source bone or None] per target bone."""
    n = min(len(source_bones), len(target_bones))
    same = [b[0] for b in source_bones[:n]] == [b[0] for b in target_bones[:n]]
    if same and n >= 15:
        return [i if i < n else None for i in range(len(target_bones))]
    mine = roles(source_bones)
    return [mine.get(i) for i in range(len(target_bones))]


# --- composing --------------------------------------------------------

TRI_VERTS = ((17, 15, 13), (19, 23, 21), (29, 27, 25))
QUAD_VERTS = ((33, 31, 29), (21, 19, 17), (23, 27, 25), (35, 39, 37))


def _shifted(body, bone_delta):
    """A group body moved by a bone-axes offset. Meshes are a quarter
    turn from bone tables (game_rest.joints): raw x/y/z = bone z/y/x."""
    dz, dy, dx = bone_delta
    out = bytearray(body)
    for kind, at, _size in smst_edit.packet_slots(body):
        ind = at + 3
        for ox, oy, oz in (TRI_VERTS if kind == "tri" else QUAD_VERTS):
            for off, d in ((ox, dx), (oy, dy), (oz, dz)):
                if d:
                    v = struct.unpack_from("<h", out, ind + off)[0] + d
                    if not -0x8000 <= v < 0x8000:
                        raise SwapError(_tr("a merged part is out of range"))
                    struct.pack_into("<h", out, ind + off, v)
    return bytes(out)


def _joined(a, b):
    """Two group bodies as one: triangles, then quads."""
    ta, qa = struct.unpack_from("<HH", a, 0)
    tb, qb = struct.unpack_from("<HH", b, 0)
    h = smst_edit.GROUP_HEADER
    tri_a, quad_a = a[h : h + ta * 36], a[h + ta * 36 : h + ta * 36 + qa * 44]
    tri_b, quad_b = b[h : h + tb * 36], b[h + tb * 36 : h + tb * 36 + qb * 44]
    head = bytearray(a[:h])
    struct.pack_into("<HH", head, 0, ta + tb, qa + qb)
    return bytes(head) + tri_a + tri_b + quad_a + quad_b


def _pieces(src, body):
    """[(art key or None for resident-as-is, sub-body)] of one body."""
    from psx import vram_map

    if src.vram is None:
        if src.chunk in vram_map.ALWAYS_RESIDENT:
            return [(None, body)]
        return [(("chunk", src.chunk), body)]
    kept, rest = _split(body, src.keep)
    out = [(None, kept)]
    for chunk, packets in src.native:
        part, rest = _split(rest, packets)
        out.append((("chunk", chunk), part))
    out.append((("vram", id(src.vram)), rest))
    return out


def _art_key(source):
    """Bodies whose art comes from one place share one texture move."""
    return ("vram", id(source.vram)) if source.vram is not None else ("chunk", source.chunk)


def _split(body, keep):
    """(packets in `keep`, the rest) of a group body, each as a body.
    `keep` None: everything is kept."""
    from formats.blender.obj_exchange import _body

    head = body[: smst_edit.GROUP_HEADER]
    packets = [body[at : at + size] for _k, at, size in smst_edit.packet_slots(body)]
    kept = packets if keep is None else [p for p in packets if p in keep]
    rest = [] if keep is None else [p for p in packets if p not in keep]
    return _body(kept, head), _body(rest, head)


def _faces_only(body):
    t, q = struct.unpack_from("<HH", body, 0)
    return body[: smst_edit.GROUP_HEADER + t * 36 + q * 44]


def _runs(mask, vram):
    """(x, y, w, 1, halfwords) for every horizontal run of `mask`, from `vram`."""
    hw = np.frombuffer(bytes(vram), "<u2").reshape(512, 1024)
    out = []
    for y in np.flatnonzero(mask.any(axis=1)):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], mask[y].astype(np.int8), [0]))))
        for x0, x1 in zip(edges[::2], edges[1::2]):
            out.append((int(x0), int(y), int(x1 - x0), 1, hw[y, x0:x1].tobytes()))
    return out


# --- textures ---------------------------------------------------------


def sampled(blob, cells=None):
    """Halfword map of every texel and palette `blob` reads."""
    from psx import vram_map

    out = vram_map.empty_map() if cells is None else cells
    for ind, uvs in texture_migrate._packets(blob):
        page = blob[ind + texture_migrate.PAGE_BYTE] & 0x1F
        column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
        us = [blob[ind + ou] for ou, _ov in uvs]
        vs = [blob[ind + ov] for _ou, ov in uvs]
        out[row + min(vs) : row + max(vs) + 1, column + min(us) // 4 : column + max(us) // 4 + 1] = True
        word = struct.unpack_from("<H", blob, ind + texture_migrate.CLUT_WORD)[0]
        x, y = psx_vram.clut_address_xy(texture_migrate._clut_address(word))
        out[y, x : x + 16] = True
    return out


def _is_smst(data):
    try:
        walked = smst_edit.smst_groups(data)
        return bool(walked) and len(data) >= 4 and data[:2] == b"\0\0"
    except Exception:
        return False


def _vram_reader(idx, img):
    from psx.vram_viewer import decode_vram_bytes

    cache = {}

    def chunk_vram(n):
        if n not in cache:
            start, end = struct.unpack_from("<II", idx, n * 0x800)
            cache[n] = decode_vram_bytes(img[start:end]) if end > start else None
        return cache[n]

    return chunk_vram


def _restone(body, cluts):
    out = bytearray(body)
    for _kind, at, _size in smst_edit.packet_slots(body):
        ind = at + 3
        word = struct.unpack_from("<H", out, ind + texture_migrate.CLUT_WORD)[0]
        new = cluts.get(texture_migrate._clut_address(word))
        if new is not None:
            struct.pack_into(
                "<H", out, ind + texture_migrate.CLUT_WORD, texture_migrate._clut_word(new, word)
            )
    return bytes(out)
