"""Play as another character: put its body on Tomba's costume slots.

How the game builds Tomba (US retail, f_RebuildTombaAppearanceModelParts):
appearance & 0xF picks a pair in chunk 1's IDX trailer - the costume's SMST,
read into one buffer - and a bone table in MAIN.EXE. Part i draws group i;
groups past the bones are spares (open-mouth heads, open hands) that
FUN_80054790 swaps in through the same pointer table. Tomba's TANP only
rotates limbs, so a body whose rig matches his topology and axes plays every
one of his moves once its groups and bone lengths are in his slots.

A swap writes three things, all checked before anything is touched:
  DAT/IDX   the costume's trail file -> a composite SMST
  MAIN.EXE  the costume's bone table -> the new body's lengths
  IMG       the body's art into chunk 1 (resident everywhere)
"""
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory

import numpy as np

from formats.animation import skeleton_tree
from formats.models import smst_edit
from game import game_build, texture_migrate
from psx import vram as psx_vram
from gui.i18n import tr as _tr, N_

SYSTEM_CHUNK = 1            # its trailer is the costume table
# The costume (file slot 47) is read behind the system chunk's files, and the
# next live buffer starts 0x2A000 after those (US 0x80158000, 0x8017C800,
# 0x80182000). Reads are whole sectors. Retail max is 0x4FD4.
SYSTEM_ROOM = 0x2A000

SPARES = {17: 1, 18: 1, 19: 4, 20: 7}
# Wing Suit: parts 17/18 are allocated fresh, and the rebuild jumps to
# group 0x15 for them - the wings are groups 21/22 behind the spares.
WING_GROUPS = {17: 21, 18: 22}

# f_RedrawPants uploads these from MAIN.EXE whenever the pants change, so
# anything put there is overwritten at runtime.
PANTS_CLUTS = tuple(y * psx_vram.VRAM_STRIDE + 496 * 2
                    for y in (0x1E2, 0x1E5, 0x1C9, 0x1D0, 0x1B3))

# f_RedrawPants: five 16-colour palettes per pants item (0 green, 1 blue,
# 2 red), uploaded to x=496 on these rows whenever the pants change and when
# the player is set up (FUN_800682c4). Slot 4 is read only by Invisible
# Clothes on the retail disc, which makes it the one a body can take.
PANTS_ROWS = (0x1E2, 0x1E5, 0x1C9, 0x1D0, 0x1B3)
PANTS_TABLES = ((0x800A4800, 0x800A4820, 0x800A48C0, 0x800A48E0, 0x800A4980),
                (0x800A4840, 0x800A4860, 0x800A4900, 0x800A4920, 0x800A49A0),
                (0x800A4880, 0x800A48A0, 0x800A4940, 0x800A4960, 0x800A49C0))
DRESS_SLOT = 4


def exe_at(address):
    """The offset in the open build's MAIN.EXE of what US retail has at `address`."""
    return skeleton_tree.exe_offset(game_build.here(address))


def max_model(idx):
    """The largest costume file the game has room for."""
    from formats.archive import repacker
    chunk = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]
    return SYSTEM_ROOM - (chunk['dat_end'] - chunk['dat_start'])


def pants_slot(slot=DRESS_SLOT):
    return PANTS_ROWS[slot] * 2048 + 496 * 2


BONE_NAMES = ("chest", "head",
              N_("left upper arm"), N_("left forearm"), N_("left hand"),
              N_("right upper arm"), N_("right forearm"), N_("right hand"),
              "pelvis",
              N_("left thigh"), N_("left shin"), N_("left foot"),
              N_("right thigh"), N_("right shin"), N_("right foot"),
              "ponytail", N_("ponytail tip"), N_("left wing"), N_("right wing"))


@dataclass(frozen=True)
class Costume:
    slot: int               # appearance & 0xF = chunk-1 trail pair
    name: str
    table: int              # MAIN.EXE bone table, as US retail's address
    bones: int
    spare_map: tuple = None     # ((group, bone), ...); None: Tomba's

    def group_of(self, bone):
        return WING_GROUPS.get(bone, bone) if self.bones == 19 else bone

    def role(self, group):
        """('bone', b) / ('spare', b standing in for) / None."""
        for bone in range(self.bones):
            if self.group_of(bone) == group:
                return ("bone", bone)
        spares = dict(self.spare_map) if self.spare_map is not None else SPARES
        if group in spares:
            return ("spare", spares[group])
        return None

    def dropped(self, plan, group):
        """Whether `group`'s art is no longer drawn after `plan`."""
        role = self.role(group)
        return role is not None and plan.choices[role[1]][0] != KEEP


COSTUMES = (
    Costume(0, N_("Tomba"), 0x800A3FA8, 17),
    Costume(1, N_("Squirrel Suit"), 0x800A4030, 17),
    Costume(2, N_("Wing Suit"), 0x800A40C8, 19),
    Costume(3, N_("Pig Suit"), 0x800A4160, 17),
    Costume(4, N_("Fire Pig Robe"), 0x800A41E8, 17),
    Costume(5, N_("Ice Pig Robe"), 0x800A41E8, 17),
    Costume(6, N_("Ghost Pig Robe"), 0x800A41E8, 17),
    Costume(7, N_("Earth Pig Robe"), 0x800A41E8, 17),
    Costume(8, N_("Water Pig Robe"), 0x800A41E8, 17),
    Costume(9, N_("Invisible Clothes"), 0x800A4270, 17),
    Costume(10, N_("Water Pig Suit"), 0x800A4160, 17),
)


def table_groups():
    """[[Costume, ...], ...] - slots that share one bone table and so can
    only change together."""
    out = {}
    for c in COSTUMES:
        out.setdefault(c.table, []).append(c)
    return list(out.values())


class SwapError(ValueError):
    pass


class NoRoom(SwapError):
    """The art does not fit in VRAM - it may with less texture detail."""


# --- the new body -----------------------------------------------------

@dataclass
class Source:
    name: str
    model: bytes            # SMST, group i = bone i
    bones: list             # [(parent, x, y, z), ...]
    chunk: int              # whose VRAM holds its art (None: `vram`)
    note: str = ""
    vram: bytes = None      # a file body's own staged art
    path: str = None        # the file it came from
    keep: frozenset = frozenset()   # packets already reading resident art
    native: tuple = ()              # ((chunk, packets), ...) reading that area's art
    whole: bool = False             # a costume as it was: every group, its own table
    tile: int = 0                   # a file body's pictures are staged in cells this big (0: not a file's)
    paged: frozenset = frozenset()  # its packets reading whole pages instead (another area's art)


@dataclass
class Skeleton:
    name: str
    bones: list
    note: str = ""
    reference: bytes = None     # a body on it (group i = bone i), for cutting files


# US retail 0x800A3FA8 - kept here because an install overwrites it.
TOMBA_ROWS = [(-1, -10, 23, 0), (0, 5, -51, 0), (0, 2, -41, 37), (2, -2, 0, 41), (3, -2, 0, 41),
              (0, 2, -41, -37), (5, -2, 0, -41), (6, -2, 0, -41), (-1, -10, 23, 0), (8, 0, 13, 19),
              (9, 1, 52, 2), (10, -7, 37, 0), (8, 0, 13, -19), (12, 1, 52, -2), (13, -7, 37, 0),
              (1, -47, -10, 0), (15, -2, 35, 0)]


RETAIL_ROWS = {
    0x800A3FA8: TOMBA_ROWS,
    0x800A4030: [(-1, -18, 25, 0), (0, 5, -51, 0), (0, 2, -41, 37), (2, -2, 0, 41), (3, -2, 0, 41),
                 (0, 2, -41, -37), (5, -2, 0, -41), (6, -2, 0, -41), (-1, -18, 25, 0), (8, 0, 13, 19),
                 (9, 1, 52, 2), (10, -7, 37, 0), (8, 0, 13, -19), (12, 1, 52, -2), (13, -7, 37, 0),
                 (1, -47, -8, 0), (15, -2, 35, 0)],
    0x800A40C8: TOMBA_ROWS[:15] + [(1, -47, -10, 0), (15, -2, 35, 0), (0, -18, -29, 24), (0, -18, -29, -24)],
    0x800A4160: [(-1, -10, 23, 0), (0, 6, -54, 0), (0, 3, -54, 55), (2, -2, 0, 49), (3, -1, 0, 38),
                 (0, 3, -54, -55), (5, -2, 0, -49), (6, -1, 0, -38), (-1, -10, 23, 0), (8, 0, 13, 36),
                 (9, 1, 55, 2), (10, -1, 39, 0), (8, 0, 13, -36), (12, 1, 55, -2), (13, -1, 39, 0),
                 (1, -50, -11, 0), (15, -2, 38, 0)],
    0x800A41E8: [(-1, -10, 23, 0), (0, 5, -51, 0), (0, 3, -44, 47), (2, -2, 0, 41), (3, -2, 0, 41),
                 (0, 3, -44, -47), (5, -2, 0, -41), (6, -2, 0, -41), (-1, -10, 23, 0), (8, 0, 13, 19),
                 (9, 1, 52, 2), (10, -7, 37, 0), (8, 0, 13, -19), (12, 1, 52, -2), (13, -7, 37, 0),
                 (1, -42, -9, 0), (15, -2, 35, 0)],
    0x800A4270: TOMBA_ROWS,
}


def costume_skeletons(exe, dat, idx):
    """A rig per retail costume (first 17 bones). Its model is the reference
    for cutting and fitting only while that costume is still the retail one."""
    from formats.archive import repacker
    trail = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges']
    out = []
    for group in table_groups():
        c = group[0]
        retail = RETAIL_ROWS[c.table]
        rows = [tuple(r) for r in skeleton_tree.read_table(exe, exe_at(c.table), c.bones)]
        start, end = trail[c.slot]
        name = _tr("Tomba") if c.slot == 0 else f"{' / '.join(x.name for x in group)} (Tomba)"
        out.append(Skeleton(name, list(retail[:17]), _tr("retail bone lengths"),
                            bytes(dat[start:end]) if rows == retail else None))
    return out


def tomba_skeleton(exe, dat, idx):
    """Tomba's own rig; his model is its reference only while it is still installed."""
    from formats.archive import repacker
    rows = [tuple(r) for r in skeleton_tree.read_table(exe, exe_at(0x800A3FA8), 17)]
    start, end = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges'][0]
    reference = bytes(dat[start:end]) if rows == TOMBA_ROWS else None
    return Skeleton(_tr("Tomba"), list(TOMBA_ROWS), _tr("his own bone lengths"), reference)


def skeleton_of(source):
    return Skeleton(source.name, list(source.bones), source.note, source.model)


def on_skeleton(body, skeleton):
    """A disc body on another rig: group i still rides bone i."""
    from dataclasses import replace
    return replace(body, bones=list(skeleton.bones))


RETAIL_FILES = ("MAIN.EXE", "TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG", "SOP.BIN", "A0F.BIN", "A0L.BIN")


class Originals:
    """The game's own files out of the disc image a project was made from:
    Tomba, the costumes, Tabby and their art as they were before any install.
    Extracted once into a cache folder keyed by the image."""

    def __init__(self, image_path, folder=None):
        import tempfile
        import zlib
        from formats.audio.voice import extract_file
        image = Path(image_path)
        st = image.stat()
        if folder is None:
            key = f"{zlib.crc32(str(image.resolve()).encode()):08x}-{st.st_size}-{int(st.st_mtime)}"
            folder = Path(tempfile.gettempdir()) / "tomba2edit-retail" / key
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        paths = {}
        for name in RETAIL_FILES:
            path = folder / name
            if not path.is_file():
                data = extract_file(str(image), name)
                if data is None:
                    raise SwapError(_tr('{0} has no {1}: not a full game disc.').format(image.name, name))
                part = path.with_name(name + ".part")
                part.write_bytes(data)
                os.replace(part, path)
            paths[name] = path
        self._load(paths, image.name)
        self.image = image

    @classmethod
    def from_paths(cls, paths):
        """From retail files already on disk: {name in RETAIL_FILES: path}."""
        out = cls.__new__(cls)
        out._load({n: Path(p) for n, p in paths.items()}, _tr("these files"))
        out.image = None
        return out

    def _load(self, paths, what):
        self.paths = paths
        self.exe = paths["MAIN.EXE"].read_bytes()
        if game_build.identify_bytes(self.exe) is not game_build.current():
            raise SwapError(_tr('{0} is a different version of the game than the open one.').format(what))
        for table, rows in RETAIL_ROWS.items():
            got = skeleton_tree.read_table(self.exe, exe_at(table), len(rows))
            if [tuple(r) for r in got] != rows:
                raise SwapError(_tr('{0}: its costumes have been changed already.').format(what))
        self.dat = paths["TOMBA2.DAT"].read_bytes()
        self.idx = paths["TOMBA2.IDX"].read_bytes()
        self._vram = {}

    def area_vram(self, chunk):
        """VRAM as the retail game has it with `chunk` loaded."""
        if chunk not in self._vram:
            from psx import vram_map
            idx, img = self.paths["TOMBA2.IDX"], self.paths["TOMBA2.IMG"]
            shards = vram_map.chunk_shards(str(idx), str(img))
            reader = _vram_reader(self.idx, img.read_bytes())
            self._vram[chunk] = bytes(vram_map.loaded_vram(shards, reader, chunk))
        return self._vram[chunk]

    @property
    def resident_vram(self):
        return self.area_vram(SYSTEM_CHUNK)

    def costume_model(self, slot):
        from formats.archive import repacker
        s, e = repacker.parse_idx_bytes(self.idx)[SYSTEM_CHUNK]['trail_ranges'][slot]
        return bytes(self.dat[s:e])

    def costume(self, slot):
        """The retail costume, exactly: every group, its own bone table."""
        c = COSTUMES[slot]
        rows = skeleton_tree.read_table(self.exe, exe_at(c.table), c.bones)
        return Source(f"{c.name} (original)", self.costume_model(slot), [tuple(r) for r in rows], None,
                      _tr("the retail costume, from the source disc"), self.resident_vram, whole=True)

    def tomba(self):
        return Source(_tr("Tomba"), self.costume_model(0), list(TOMBA_ROWS), None,
                      _tr("Tomba as the retail disc has him"), self.resident_vram)

    def tabby(self):
        from dataclasses import replace
        body = tabby(self.dat, self.idx, self.paths["A0F.BIN"].read_bytes())
        return replace(body, chunk=None, vram=self.area_vram(body.chunk),
                       note=body.note + ", from the source disc")

    def skeletons(self):
        return costume_skeletons(self.exe, self.dat, self.idx)

    def resident(self):
        """Resident art and costume models as the retail disc has them."""
        if not hasattr(self, "_resident"):
            p = self.paths
            self._resident = resident(p["TOMBA2.IDX"], p["TOMBA2.IMG"])
            self._resident.models = [self.costume_model(s) for s in range(len(COSTUMES))]
        return self._resident

    def model(self, chunk, file_id):
        from formats.archive import repacker
        return _trim(_chunk_file(self.dat, repacker.parse_idx_bytes(self.idx), chunk, file_id))

    def overlay(self, name):
        return self.paths[name].read_bytes()


def installed(exe, dat, idx, slot=0):
    """A costume as the project has it now - Tomba on a retail disc, the
    swapped body after an install. Its art is resident, so editing it in
    Blender and bringing it back costs only what was repainted or added."""
    from formats.archive import repacker
    c = COSTUMES[slot]
    start, end = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges'][slot]
    rows = skeleton_tree.read_table(exe, exe_at(c.table), 17)
    return Source(_tr('{0} slot as installed').format(c.name), bytes(dat[start:end]), [tuple(r) for r in rows],
                  SYSTEM_CHUNK, _tr('costume slot {0} as it is in this project').format(slot))


class Resident(tuple):
    """(VRAM, claimed map) of chunks 0-2, plus the resident models whose
    exported texture crops a file may bring back unchanged."""

    def __new__(cls, vram, claimed, models=(), files=None):
        out = super().__new__(cls, (vram, claimed))
        out.models = list(models)
        out.files = files           # (dat, idx, img) paths, for disc_crops
        out.retail = None           # Resident of the source disc, once the project's differs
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
    """What is loaded in every area (chunks 0-2) - and, given the DAT, the
    costume models that read it, for recognising their exported crops."""
    from formats.archive import repacker
    from psx import vram_map
    idx, img = Path(idx_path).read_bytes(), Path(img_path).read_bytes()
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    vram = vram_map.loaded_vram(shards, _vram_reader(idx, img), SYSTEM_CHUNK)
    models = []
    if dat_path is not None:
        dat = Path(dat_path).read_bytes()
        trail = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges']
        models = [bytes(dat[s:e]) for s, e in trail[:len(COSTUMES)]]
    files = (Path(dat_path), Path(idx_path), Path(img_path)) if dat_path is not None else None
    return Resident(bytes(vram), vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT), models, files)


def disc_crops(dat_path, idx_path, img_path):
    """export_crops for every SMST of every non-resident chunk, keyed the same
    way, each entry carrying the chunk whose VRAM it was cut from."""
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
            data = bytes(dat[c['dat_start'] + off:c['dat_start'] + stop])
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
    palette crop formats/models/gltf_export.build writes for these models,
    with and without the spare groups the viewer hides."""
    from formats.models import gltf_export as ge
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
                inner = np.pad(atlas[iy0:iy1, ix0:ix1], ((iy0 - y0, y1 - iy1), (ix0 - x0, x1 - ix1)), mode="edge")
                baked = ge.palette(vram, clut, transparent)[inner]
                out.setdefault((baked.shape[0], baked.shape[1], baked.tobytes()),
                               (clut, bool(transparent), (x0, y0, x1, y1)))
    return out


def _crop_materials(faces, source, resident_art, pool="resident", names=None):
    """{material: entry} for materials whose picture is, pixel for pixel, a
    crop an export wrote: of resident art (clut, transparent, crop), or with
    pool="disc" of any other model (..., chunk)."""
    from formats.models import obj_textures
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
    return replace(face, uvs=tuple((ax % 256, ay % 256) for ax, ay in points),
                   material=f"T2_{code:02X}_00_{attribute:04X}_{page:04X}")


def _chunk_file(dat, chunks, chunk, file_id):
    c = chunks[chunk]
    pointers = c['sdat_pointers']
    for n, (fid, offset) in enumerate(pointers):
        if fid == file_id:
            stop = pointers[n + 1][1] if n + 1 < len(pointers) else c['dat_end'] - c['dat_start']
            return bytes(dat[c['dat_start'] + offset:c['dat_start'] + stop])
    raise SwapError(_tr('AREA_{0:02X} has no file {1}').format(chunk, file_id))


def _trim(model):
    """An SMST cut to its last group's end - SDAT entries run to the next
    file, which may be something else entirely."""
    walked = smst_edit.smst_groups(model)
    # aliased groups point back, so the end is the furthest one
    return bytes(model[:max(offset + size for _i, offset, _t, _q, size in walked)])


def tabby(dat, idx, a0f):
    """Tabby as the last pig boss arena loads her: FUN_A0F__80117fa4 builds
    15 parts from file 21 on the table at 0x8011F230; file 20 is her
    unpetrified model, same rig."""
    from formats.archive import repacker
    chunks = repacker.parse_idx_bytes(idx)
    chunk = 0x13            # A0F's chunk
    model = _trim(_chunk_file(dat, chunks, chunk, 20))
    bones = skeleton_tree.read_table(a0f, game_build.overlay_offset('A0F', 0x8011F230), 15)
    if not skeleton_tree.valid_table(bones) or smst_edit.smst_groups(model)[-1][0] != 14:
        raise SwapError(_tr("Tabby's model or skeleton is not where the original disc has it."))
    return Source(_tr("Tabby"), model, [tuple(b) for b in bones], chunk,
                  _tr("chunk 0x13 file 20, skeleton A0F 0x8011F230"))


def from_recipe(recipe):
    """A body out of the NPC catalogue."""
    n = len(recipe.bones_data) // 8
    bones = [struct.unpack_from("<4h", recipe.bones_data, i * 8) for i in range(n)]
    return Source(recipe.name, bytes(recipe.model_data), bones, recipe.chunk_index,
                  _tr('AREA_{0:02X} handler 0x{1:08X}').format(recipe.chunk_index, recipe.handler))


# --- bodies to and from Blender ---------------------------------------
#
# A whole body is one file, standing at rest on its skeleton, one object
# per part named part_NN. On the way back a face goes to the bone its
# object names, else to the nearest bone of whichever skeleton is chosen;
# each part is then made relative to its joint again, so the body stands
# exactly as modelled on any rig.

PART_NAME = re.compile(r"part[ _\-]?0*(\d+)", re.I)
# A whole object this far (median, game units) from the rig's own body is
# reported: the squirrel suit arrived 368 units to one side.
FAR_OBJECT = 120


def _joints(bones):
    from formats.animation import game_rest
    return game_rest.joints(bones)          # the faces' (viewer) axes


def export_body(path, source, vram):
    """OBJ + MTL + page PNGs of `source` standing on its own bones."""
    from formats.models.obj_exchange import Face, records, write_obj
    from formats.animation import game_rest
    joints = _joints(source.bones)
    names = [n for n, _p in game_rest.hierarchy(source.bones)]
    groups = len(smst_edit.smst_groups(source.model))
    faces = []
    for bone in range(min(groups, len(source.bones))):
        label = f"part_{bone:02d}_{names[bone]}"
        dx, dy, dz = joints[bone]
        for record in records(source.model, "SMST", bone):
            f = record.face
            faces.append(Face(tuple((x + dx, y + dy, z + dz) for x, y, z in f.vertices),
                              f.uvs, f.colors, f.material, label))
    if not faces:
        raise SwapError(_tr("This body has no faces to export."))
    return write_obj(path, faces, vram)


def read_body(path, pictures=()):
    """(faces in game units, obj_textures.Source) of an OBJ, glTF or
    .blend (exported through Blender, see formats/models/blend_export, which
    looks in `pictures` for textures the .blend does not have packed)."""
    from dataclasses import replace
    from formats.models import obj_exchange, obj_textures
    path = Path(path)
    if path.suffix.lower() == ".blend":
        from formats.models.blend_export import blend_to_glb
        path = blend_to_glb(path, pictures=pictures)
    raw = lambda rgb: rgb       # noqa: E731 - shaded per face below
    linear = path.suffix.lower() in (".glb", ".gltf")
    spans = {}
    if linear:
        from formats.models import gltf_import
        spans = gltf_import.uv_spans(path)
        faces = gltf_import.read_gltf(path, colors=raw, spans=spans)
        faces = [replace(f, vertices=tuple(tuple(v * obj_exchange.SCALE for v in p) for p in f.vertices))
                 for f in faces]
    else:
        faces = obj_exchange.read_obj(path, raw_positions=True, colors=raw)
    # As the geometry import dialog does: this tool's own T2 materials carry
    # n/15 shades, anything else a PS1 tool's "white is unshaded".
    scales = {own: obj_exchange.shades(own, linear) for own in (True, False)}
    faces = [replace(f, colors=tuple(None if c is None else
                                     scales[bool(obj_exchange.MATERIAL.fullmatch(f.material))](c)
                                     for c in f.colors)) for f in faces]
    source = obj_textures.discover(path, {f.material for f in faces})
    if spans and source.kind == "images":
        from formats.models import gltf_import
        images = dict(source.images)
        index = obj_textures._index(images)
        for name, span in spans.items():
            entry = obj_textures._lookup(index, name)
            if entry and entry.get("image") is not None:
                picture = obj_textures._picture(name, entry)
                from PIL import Image
                key = next(k for k, v in images.items() if v is entry)
                images[key] = dict(entry, image=gltf_import.tiled(Image.fromarray(picture), span))
        source = replace(source, images=images)
    return faces, source


def read_body_faces(path):
    return read_body(path)[0]


def _segments(bones):
    """(start, end) per bone: its joint to its furthest child's."""
    joints = _joints(bones)
    kids = _children(bones)
    out = []
    for b in range(len(bones)):
        ends = [joints[k] for k in kids.get(b, ())]
        end = max(ends, key=lambda e: float(np.linalg.norm(e - joints[b]))) if ends else joints[b]
        out.append((joints[b], end))
    return out


def _nearest(points, segments):
    """(bone, distance) of the nearest segment, per point."""
    best = np.full(len(points), np.inf)
    which = np.zeros(len(points), int)
    for b, (a, e) in enumerate(segments):
        d = e - a
        t = np.clip(((points - a) @ d) / max(float(d @ d), 1e-9), 0, 1)
        dist = np.linalg.norm(points - (a + t[:, None] * d), axis=1)
        closer = dist < best
        best[closer], which[closer] = dist[closer], b
    return which, best


def _reference(skeleton):
    """(points, bone per point): the reference body standing at rest."""
    from formats.models.obj_exchange import records
    joints = _joints(skeleton.bones)
    points, owners = [], []
    groups = len(smst_edit.smst_groups(skeleton.reference))
    for bone in range(min(groups, len(skeleton.bones))):
        for record in records(skeleton.reference, "SMST", bone):
            corners = np.array(record.face.vertices, float) + joints[bone]
            for p in list(corners) + [corners.mean(axis=0)]:
                points.append(p)
                owners.append(bone)
    return np.array(points), np.array(owners)


def _closest(centres, skeleton):
    """(bone, distance) per centre: nearest reference surface, else bone."""
    if skeleton.reference is None:
        return _nearest(centres, _segments(skeleton.bones))
    points, owners = _reference(skeleton)
    if not len(points):
        return _nearest(centres, _segments(skeleton.bones))
    which = np.zeros(len(centres), int)
    dist = np.zeros(len(centres))
    for at in range(0, len(centres), 512):
        block = centres[at:at + 512]
        d = np.linalg.norm(block[:, None, :] - points[None, :, :], axis=2)
        near = d.argmin(axis=1)
        which[at:at + 512] = owners[near]
        dist[at:at + 512] = d[np.arange(len(block)), near]
    return which, dist


HANGING = 12        # units off the reference surface: the face hangs from its top corner
HANGING_CARD = 60   # so does a face this big whose corners touch different bones
HANGING_TIE = 6     # bones this close to its top corner all count as where it hangs from
WHOLE_PIECE = 0.75  # a connected piece with this share of its faces on one bone is that bone's
STRAY = 0.05        # and a bone with no more than this share of a piece does not get to split it


def _short_seams(faces, shell, which):
    """Bones of a connected piece's faces, `which`, changed so the seam where
    two bones meet is short: a face goes with the bone it shares the most edge
    with. A side panel left on the pelvis while the panels beside it are on
    the chest would open a slit at every twist of the waist."""
    from collections import defaultdict
    edges = defaultdict(list)
    for n in shell:
        ring = [tuple(np.round(np.array(v, float))) for v in faces[n].vertices]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            if a != b:
                edges[frozenset((a, b))].append(n)
    beside = defaultdict(list)
    for edge, users in edges.items():
        a, b = edge
        length = float(np.linalg.norm(np.subtract(a, b)))
        for n in users:
            beside[n] += [(m, length) for m in users if m != n]
    for _ in range(4):
        moved = False
        for n in shell:
            shared = defaultdict(float)
            for m, length in beside[n]:
                shared[int(which[m])] += length
            if not shared:
                continue
            best = max(shared, key=shared.get)
            if best != int(which[n]) and shared[best] > 1.25 * shared.get(int(which[n]), 0.0):
                which[n] = best
                moved = True
        if not moved:
            break


def _shells(faces, which):
    """[[face numbers]]: the faces of `which` that hang together, sharing
    corner points within one object."""
    parent = {n: n for n in which}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    first = {}
    for n in which:
        for v in faces[n].vertices:
            k = (faces[n].object, tuple(np.round(np.array(v, float))))
            if k in first:
                parent[root(n)] = root(first[k])
            else:
                first[k] = n
    out = {}
    for n in which:
        out.setdefault(root(n), []).append(n)
    return list(out.values())


def _bone_distances(point, skeleton):
    """{bone: distance from `point` to that bone's reference surface (or segment)}."""
    point = np.asarray(point, float)
    if skeleton.reference is not None:
        points, owners = _reference(skeleton)
        if len(points):
            d = np.linalg.norm(points - point, axis=1)
            return {int(b): float(d[owners == b].min()) for b in np.unique(owners)}
    out = {}
    for b, (a, e) in enumerate(_segments(skeleton.bones)):
        seg = e - a
        t = np.clip(float((point - a) @ seg) / max(float(seg @ seg), 1e-9), 0, 1)
        out[b] = float(np.linalg.norm(point - (a + t * seg)))
    return out


def assign(faces, skeleton):
    """Bone per face: its object's part_NN, else the bone of the nearest
    surface of the skeleton's own body (or the nearest bone)."""
    centres = np.array([np.mean(f.vertices, axis=0) for f in faces], float)
    which, dist = _closest(centres, skeleton)
    # a face hanging off the body, or a big card across it (hair), hangs
    # from its highest corner (mesh y is up)
    corners = [np.array(f.vertices, float) for f in faces]
    bone, _cd = _closest(np.concatenate(corners), skeleton)
    at = 0
    for n, c in enumerate(corners):
        mine = bone[at:at + len(c)]
        big = float(np.ptp(c, axis=0).max()) > HANGING_CARD and len(set(mine.tolist())) > 1
        if dist[n] > HANGING or big:
            # of the bones at its top (a skirt's waist is chest and pelvis
            # both), the one nearest to where the face hangs
            top = c[int(np.argmax(c[:, 1]))]
            near = _bone_distances(top, skeleton)
            best = min(near.values())
            low = _bone_distances(centres[n], skeleton)
            which[n] = min((b for b, d in near.items() if d <= best + HANGING_TIE), key=lambda b: low[b])
        at += len(c)
    # connected pieces hold together: a boot, a choker or a skirt mostly on one
    # bone rides it whole instead of tearing at the joint; in any other piece a
    # stray face or two goes with the bones the rest of it is on
    from collections import Counter
    partners = _mirror_partners(skeleton.bones)
    loose = [n for n, f in enumerate(faces) if not PART_NAME.search(f.object or "")]
    for shell in _shells(faces, loose):
        main = Counter(int(which[n]) for n in shell).most_common(1)[0][0]
        # a pair (boots modelled as one object) is judged a side at a time
        sides = ([[n for n in shell if centres[n][0] < 0], [n for n in shell if centres[n][0] >= 0]]
                 if main in partners else [shell])
        for piece in sides:
            votes = Counter(int(which[n]) for n in piece)
            if len(votes) < 2:
                continue
            main, count = votes.most_common(1)[0]
            settled = ({main} if count >= WHOLE_PIECE * len(piece) else
                       {b for b, c in votes.items() if c > STRAY * len(piece)})
            for n in piece:
                if settled and int(which[n]) not in settled:
                    near = _bone_distances(centres[n], skeleton)
                    which[n] = min(settled, key=lambda b: near.get(b, np.inf))
        _short_seams(faces, shell, which)
    joints = _joints(skeleton.bones)
    partner = _mirror_partners(skeleton.bones)
    out = []
    for n, f in enumerate(faces):
        m = PART_NAME.search(f.object or "")
        if m and int(m[1]) < len(skeleton.bones):
            b = int(m[1])
            # a Mirror modifier copies bone_N groups to the other side unrenamed
            x, jx = centres[n][0], joints[b][0]
            if b in partner and x * jx < 0 and abs(x) >= abs(jx) / 2:
                b = partner[b]
            out.append(b)
        else:
            out.append(int(which[n]))
    return out


def _mirror_partners(bones):
    """{bone: its mirror image} for bones off the middle (mesh x is sideways)."""
    joints = _joints(bones)
    size = float(np.ptp(np.array(joints, float)[:, 1])) if len(joints) else 0.0
    out = {}
    for b, j in enumerate(joints):
        if abs(j[0]) < 5:
            continue
        image = np.array([-j[0], j[1], j[2]])
        d = [float(np.linalg.norm(joints[k] - image)) if k != b else np.inf for k in range(len(bones))]
        k = int(np.argmin(d))
        # measured joints (fit_rig) of a pair can differ a little
        if d[k] < max(4.0, abs(j[0]) * 0.2, size * 0.07):
            out[b] = k
    return out


def fit(faces, skeleton):
    """How well a body matches a rig - lower is better.

    With a reference body: each of its parts is slid into the body's faces
    (fit_rig) and what is scored is how well the SHAPES then agree, capped
    at 30 a part, so a re-proportioned outfit still finds the suit it was
    built from. Without one: the mean distance from the faces to the bones."""
    centres = np.array([np.mean(f.vertices, axis=0) for f in faces], float)
    if skeleton.reference is None:
        _w, dist = _nearest(centres, _segments(skeleton.bones))
        return float(dist.mean())
    named = [bool(PART_NAME.search(f.object or "")) for f in faces]
    fit_rig(faces, assign(faces, skeleton), skeleton, named)
    parts = len(smst_edit.smst_groups(skeleton.reference))
    used = [b for b in range(min(parts, len(skeleton.bones)))
            if any(struct.unpack_from("<HH", smst_edit.bodies_of(skeleton.reference)[b], 0))]
    return float(np.mean([min(fit_rig.residuals.get(b, 30.0), 30.0) for b in used]))


def _fold_palettes(blob, vram):
    """Packets reading byte-identical palettes all read the first one."""
    out = bytearray(blob)
    first = {}
    for ind, _uvs in texture_migrate._packets(out):
        word = struct.unpack_from("<H", out, ind + texture_migrate.CLUT_WORD)[0]
        address = texture_migrate._clut_address(word)
        canonical = first.setdefault(bytes(vram[address:address + 32]), address)
        if canonical != address:
            struct.pack_into("<H", out, ind + texture_migrate.CLUT_WORD,
                             texture_migrate._clut_word(canonical, word))
    return bytes(out)


def fit_rig(faces, bones, skeleton, named, accept=10.0):
    """Joints measured from the body itself: each bone's reference part (the
    skeleton's own body, in its local axes) is slid into the faces of that
    bone - or, for a bone no face is named for, into the unnamed faces -
    and its joint goes where it fits. A bone that does not fit within
    `accept` units keeps its place relative to its parent. Returns
    (rows, {bone: shift}) in the table's own axes."""
    from formats.models.obj_exchange import records
    base = _joints(skeleton.bones)
    groups = len(smst_edit.smst_groups(skeleton.reference))
    pts = [np.array(f.vertices, float) for f in faces]
    by_bone = {}
    loose = []
    for n, b in enumerate(bones):
        (by_bone.setdefault(b, []) if named[n] else loose).append(pts[n])
    loose = np.concatenate(loose) if loose else np.zeros((0, 3))
    measured = {}
    residuals = {}
    order = sorted(range(len(skeleton.bones)), key=lambda b: len(_ancestry(skeleton.bones, b)))
    for b in order:
        parent = skeleton.bones[b][0]
        guess = base[b] + (measured[parent] - base[parent] if parent >= 0 else 0)
        measured[b] = guess
        if b >= groups:
            continue
        ref = np.array([v for r in records(skeleton.reference, "SMST", b) for v in r.face.vertices], float)
        cloud = np.concatenate(by_bone[b]) if b in by_bone else loose
        if len(ref) < 4 or len(cloud) < 4:
            continue
        shift = guess.copy()
        for _ in range(12):
            moved = ref + shift
            near = cloud[np.argmin(np.linalg.norm(moved[:, None] - cloud[None], axis=2), axis=1)]
            shift = shift + np.median(near - moved, axis=0)
        resid = float(np.median(np.linalg.norm(ref + shift - near, axis=1)))
        residuals[b] = resid
        if resid <= accept:
            measured[b] = shift
    rows = []
    for b, (parent, *_o) in enumerate(skeleton.bones):
        here = measured[b] - (measured[parent] if parent >= 0 else 0)
        vx, vy, vz = here
        rows.append((parent, int(round(vz)), int(round(-vy)), int(round(vx))))
    moved = {b: measured[b] - base[b] for b in measured}
    fit_rig.residuals = residuals
    return rows, moved


def _ancestry(bones, b):
    out = []
    while bones[b][0] >= 0:
        b = bones[b][0]
        out.append(b)
    return out


def obj_textures_flat():
    """A texture source that paints plain colours - geometry-only work."""
    from formats.models import obj_textures
    return obj_textures.Source("flat", images={})


def _resident_materials(faces, source, resident_art):
    """Materials whose pictures are, texel for texel over every face's UV
    box, what the resident VRAM already shows at their page and palette -
    art exported from an installed body and not repainted."""
    from collections import defaultdict
    from formats.models import obj_textures
    from formats.models.obj_exchange import MATERIAL
    from formats.models.gltf_export import index_atlas, palette
    if resident_art is None or source.kind != "images":
        return set()
    vram, claimed = resident_art
    atlas = index_atlas(vram)
    index = obj_textures._index(source.images or {})
    by = defaultdict(list)
    for f in faces:
        by[f.material].append(f)
    out = set()
    for name, members in by.items():
        m = MATERIAL.fullmatch(name)
        entry = obj_textures._lookup(index, name)
        if not m or entry is None or any(None in f.uvs for f in members):
            continue
        picture = obj_textures._picture(name, entry)
        if picture is None or picture.shape[:2] != (256, 256):
            continue
        code, _flags, clut, page = (int(v, 16) for v in m.groups())
        page &= 31
        address = (clut & 63) * 32 + ((clut >> 6) & 511) * 2048
        cx, cy = psx_vram.clut_address_xy(address)
        if not claimed[cy, cx:cx + 16].all():
            continue
        top, left = page // 16 * 256, page % 16 * 256
        expected = palette(vram, address, bool(code & 2))[atlas[top:top + 256, left:left + 256]]
        ok = True
        for f in members:
            us, vs = [u for u, _v in f.uvs], [v for _u, v in f.uvs]
            u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
            hx0, hx1 = page % 16 * 64 + u0 // 4, page % 16 * 64 + u1 // 4
            if not claimed[page // 16 * 256 + v0:page // 16 * 256 + v1 + 1, hx0:hx1 + 1].all():
                ok = False
                break
            a = picture[v0:v1 + 1, u0:u1 + 1]
            b = expected[v0:v1 + 1, u0:u1 + 1]
            if not (np.array_equal(a[..., :3], b[..., :3])
                    and np.array_equal(a[..., 3] >= 128, b[..., 3] >= 128)):
                ok = False
                break
        if ok:
            out.add(name)
    return out


# --- shading: the game bakes light into vertex colours ------------------

NEUTRAL = 9         # of 15: the texture as it is


def _corner_normals(faces):
    """Per face, per corner: the smooth outward normal, faces of one object
    that meet at a point averaged by area."""
    from collections import defaultdict
    total = defaultdict(lambda: np.zeros(3))
    flat = []
    for f in faces:
        p = np.array(f.vertices, float)
        n = sum((np.cross(p[i] - p[0], p[i + 1] - p[0]) for i in range(1, len(p) - 1)), np.zeros(3))
        flat.append(n)
        for q in p:
            total[f.object, tuple(np.round(q))] += n
    out = []
    for f, n in zip(faces, flat):
        row = []
        for q in f.vertices:
            v = total[f.object, tuple(np.round(np.array(q, float)))]
            size = float(np.linalg.norm(v))
            v = v if size > 1e-6 else n
            row.append(v / max(float(np.linalg.norm(v)), 1e-9))
        out.append(row)
    return out


def _shade_features(faces, bones):
    """(one row per corner, its bone): how it faces, and how high and how
    far forward it is on its own part. Mesh y is up, z is forward."""
    normals = _corner_normals(faces)
    box = {}
    for f, b in zip(faces, bones):
        p = np.array(f.vertices, float)
        lo, hi = box.get(b, (np.full(3, np.inf), np.full(3, -np.inf)))
        box[b] = (np.minimum(lo, p.min(axis=0)), np.maximum(hi, p.max(axis=0)))
    rows, owner = [], []
    for f, b, ns in zip(faces, bones, normals):
        lo, hi = box[b]
        for q, n in zip(f.vertices, ns):
            t = (np.array(q, float) - lo) / np.maximum(hi - lo, 1.0)
            rows.append([n[1], n[2], abs(n[0]), t[1] - 0.5, t[2] - 0.5])
            owner.append(b)
    return np.array(rows, float), np.array(owner)


# Texture details to try, finest first, in texels per game unit.
DETAILS = (0.8, 0.7, 0.6, 0.55, 0.5, 0.46, 0.43, 0.4, 0.37, 0.34, 0.3)


def finest_fit(attempt, details=DETAILS, progress=print):
    """(attempt(detail), detail) for the finest of `details` whose art fits,
    found by halving; the last NoRoom when even the coarsest does not."""
    lo, hi, best, error = 0, len(details) - 1, None, None
    while lo <= hi:
        mid = (lo + hi) // 2 if len(details) > 1 else 0
        progress(_tr('Trying texture detail {0}…').format(details[mid]))
        try:
            best = attempt(details[mid]), details[mid]
            hi = mid - 1
        except NoRoom as failed:
            error = failed
            lo = mid + 1
    if best is None:
        raise error
    return best


def flat_parts(faces):
    """({(object, material)} with no shading of their own, whether other parts have some)."""
    from collections import defaultdict
    shades = defaultdict(set)
    for f in faces:
        shades[f.object, f.material] |= {None if c is None else tuple(round(float(x), 1) for x in c) for c in f.colors}
    flat = {k for k, v in shades.items() if len(v) == 1 and next(iter(v)) in (None, (float(NEUTRAL),) * 3)}
    return flat, len(flat) < len(shades)


def shaded(faces, bones, skeleton):
    """`faces` with the flat ones (flat_parts) shaded the way the skeleton's
    own body is: how light falls with facing, height and depth is fitted on
    that body's corners, with each part's own brightness and range.
    Returns (faces, faces shaded)."""
    from dataclasses import replace
    from formats.models.obj_exchange import records
    flat, _mixed = flat_parts(faces)
    if skeleton.reference is None or not flat:
        return faces, 0
    ref, ref_bones = [], []
    groups = len(smst_edit.smst_groups(skeleton.reference))
    for bone in range(min(groups, len(skeleton.bones))):
        for record in records(skeleton.reference, "SMST", bone):
            ref.append(replace(record.face, object=str(bone)))
            ref_bones.append(bone)
    x, owner = _shade_features(ref, ref_bones)
    light = np.array([float(np.mean(c)) for f in ref for c in f.colors])
    mean = {b: (x[owner == b].mean(axis=0), light[owner == b].mean()) for b in np.unique(owner)}
    dx = x - np.array([mean[b][0] for b in owner])
    dy = light - np.array([mean[b][1] for b in owner])
    weights = np.linalg.solve(dx.T @ dx + np.eye(5) * 0.5, dx.T @ dy)
    span = {b: np.percentile(light[owner == b], [5, 95]) for b in mean}
    everywhere = (x.mean(axis=0), light.mean()), np.percentile(light, [5, 95])
    x, owner = _shade_features(faces, bones)
    out, done, at = list(faces), 0, 0
    for n, f in enumerate(faces):
        k = len(f.vertices)
        if (f.object, f.material) in flat:
            b = bones[n]
            (centre, level), (lo, hi) = (mean[b], span[b]) if b in mean else everywhere
            values = np.clip(level + (x[at:at + k] - centre) @ weights, lo, hi).round().astype(int)
            out[n] = replace(f, colors=tuple((int(v),) * 3 for v in values))
            done += 1
        at += k
    return out, done


def body_from_file(path, skeleton, texture_source=None, faces=None, resident_art=None, fit=True, detail=None,
                   shade=False, sharp=()):
    """A Source cut from an OBJ/GLB/.blend onto `skeleton`.

    Faces whose art is resident and unchanged keep reading it. Faces whose
    picture is an exported crop of any other model on the disc keep their
    page, UVs and palette, and their texels come from that model's area.
    Only the rest brings new pictures, scaled to `detail` texels per game
    unit when painted finer (None: obj_textures.DETAIL, 0: as drawn; the
    materials in `sharp` keep more, see obj_textures.at_detail). With
    `fit` and a reference body on the skeleton, the joints are measured from
    the body (fit_rig). The file's own vertex colours are kept as they are;
    `shade` bakes the reference body's shading onto parts that have none
    (flat_parts)."""
    from formats.models import obj_textures
    from formats.models.obj_exchange import _body, _encode, records
    from psx import gpu_packet as packet
    if faces is None or texture_source is None:
        read_faces, read_source = read_body(path)
        faces = read_faces if faces is None else faces
        texture_source = texture_source or read_source
    faces = list(faces)
    source = texture_source
    live = _resident_materials(faces, source, resident_art)
    cropped = _crop_materials(faces, source, resident_art)
    native = {}                 # face -> chunk its art comes from ("retail": the source disc's)
    disc = {}
    # art the project no longer has loaded but the retail disc did: its
    # pages/crops are still recognised, the texels come from the disc
    retail = getattr(resident_art, "retail", None)
    retail_live, retail_crops = set(), {}
    rest = {f.material for f in faces} - set(cropped) - live
    if retail is not None and rest:
        retail_live = _resident_materials([f for f in faces if f.material in rest], source, retail)
        retail_crops = _crop_materials(faces, source, retail, names=rest - retail_live)
        rest -= retail_live | set(retail_crops)
    if resident_art is not None and getattr(resident_art, "files", None):
        rest = {m for m in rest if not obj_exchange_material(m)}
        if rest:
            disc = _crop_materials(faces, source, resident_art, pool="disc", names=rest)
    for n, f in enumerate(faces):
        if f.material in cropped:
            back = _from_crop(f, *cropped[f.material])
            if back is not None:
                faces[n] = back
                live.add(back.material)
        elif f.material in retail_live:
            native[n] = "retail"
        elif f.material in retail_crops:
            back = _from_crop(f, *retail_crops[f.material])
            if back is not None:
                faces[n] = back
                native[n] = "retail"
        elif f.material in disc:
            clut, transparent, crop, chunk = disc[f.material]
            back = _from_crop(f, clut, transparent, crop)
            if back is not None:
                faces[n] = back
                native[n] = chunk
    named = [bool(PART_NAME.search(f.object or "")) for f in faces]
    rig = skeleton
    fitted = ""
    if fit and skeleton.reference is not None:
        first = assign(faces, skeleton)
        rows, moved = fit_rig(faces, first, skeleton, named)
        far = max((float(np.linalg.norm(v)) for v in moved.values()), default=0.0)
        rig = Skeleton(skeleton.name, rows, skeleton.note, skeleton.reference)
        fitted = _tr('; rig fitted to the body (joints moved up to {0:.0f} units)').format(far)
    bones = assign(faces, rig)
    baked = 0
    if shade:
        faces, baked = shaded(faces, bones, rig)
    # an object sitting well away from the body is usually a slip in Blender
    # (moved aside while working) - say so rather than ship it floating
    far = []
    if rig.reference is not None:
        from collections import defaultdict
        by_object = defaultdict(list)
        for f in faces:
            by_object[f.object].append(np.mean(f.vertices, axis=0))
        for name, centres in by_object.items():
            _w, dist = _closest(np.array(centres, float), rig)
            if float(np.median(dist)) > FAR_OBJECT:
                far.append(_tr("'{0}' ({1:.0f} units)").format(name, float(np.median(dist))))
    joints = _joints(rig.bones)
    parts = [[] for _ in rig.bones]
    keep = set()
    native_packets = {}

    def local(raw, bone):
        kind = "tri" if len(raw) == 36 else "quad"
        jx, jy, jz = joints[bone]
        packet.write_vertices(raw, 0, kind, [(round(x - jx), round(y - jy), round(z - jz))
                                             for x, y, z in packet.read_vertices(raw, 0, kind)])
        return bytes(raw)

    reused = [n for n, f in enumerate(faces) if f.material in live and n not in native]
    for n in reused:
        raw = local(bytearray(_encode(faces[n], {})), bones[n])
        parts[bones[n]].append(raw)
        keep.add(raw)
    vram = None
    summary = {"copied": 0, "reduced": 0, "flat": 0}
    scaled = 0
    rest = [n for n, f in enumerate(faces) if f.material not in live and n not in native]
    if rest:
        own = [faces[n] for n in rest]
        wanted = {f.material for f in own}
        missing = {n for n in wanted if not obj_textures.untextured(n)} - source.textured(wanted) - obj_textures.plain(source, wanted)
        if missing and source.kind != "flat":
            raise SwapError(_tr('No picture for material(s) {0}. Export a .glb (it carries its images) or keep the PNGs beside the OBJ.').format(', '.join(sorted(missing))))
        source, scaled = obj_textures.at_detail(own, source, obj_textures.DETAIL if detail is None else detail, sharp)
        staged, vram, summary, order = obj_textures.build(own, source)
        staged = _fold_palettes(staged, vram)
        for k, record in enumerate(records(staged, "SMST", 0)):
            n = rest[order[k]]
            parts[bones[n]].append(local(bytearray(record.raw), bones[n]))
    if native:
        # their texels, at their own coordinates, laid into the staging VRAM
        from psx import vram_map
        shards = reader = None
        if any(c != "retail" for c in native.values()):
            dat, idx, img = resident_art.files
            shards = vram_map.chunk_shards(str(idx), str(img))
            reader = _vram_reader(Path(idx).read_bytes(), Path(img).read_bytes())
        out = (np.zeros((512, 1024), "<u2") if vram is None
               else np.frombuffer(bytes(vram), "<u2").reshape(512, 1024).copy())
        # staging holds only the file's own pictures and palettes
        busy = out != 0
        for chunk in sorted(set(native.values()), key=str):
            raws = [_encode(faces[n], {}) for n in native if native[n] == chunk]
            cells = sampled(smst_edit.rebuild(None, [_body(raws, bytes(16))]))
            if (cells & busy).any():
                raise SwapError(_tr("Art copied from another area would overlap the file's own pictures "
                                "in staging - re-export with fewer separate pictures."))
            art = retail[0] if chunk == "retail" else vram_map.loaded_vram(shards, reader, chunk)
            src = np.frombuffer(bytes(art), "<u2").reshape(512, 1024)
            out[cells] = src[cells]
            busy |= cells
        vram = out.astype("<u2").tobytes()
        for n in native:
            raw = local(bytearray(_encode(faces[n], {})), bones[n])
            parts[bones[n]].append(raw)
            if native[n] != "retail":       # retail art travels as staged pictures
                native_packets.setdefault(native[n], set()).add(raw)
    model = smst_edit.rebuild(None, [_body(p, bytes(16)) for p in parts])
    note = (_tr("{0}: {1} faces on {2}'s rig{3}; {4} reuse art already loaded, {5} use art from other areas, ").format(Path(path).name, len(faces), skeleton.name, fitted, len(reused), sum(1 for c in native.values() if c != 'retail'))
            + (_tr('{0} use retail art from the source disc, ').format(sum(1 for c in native.values() if c == 'retail'))
               if retail is not None else "")
            + _tr('{0} new picture(s)').format(summary['copied'] + summary['reduced'])
            + (_tr(' ({0} reduced to 16 colours)').format(summary['reduced']) if summary['reduced'] else "")
            + (_tr(' ({0} painted finer than the game can show, scaled down)').format(scaled) if scaled else "")
            + (_tr('; {0} unshaded face(s) shaded like the skeleton\'s own body').format(baked) if baked else "")
            + (_tr('. CHECK IN BLENDER - far from the body: {0}').format(', '.join(far)) if far else ""))
    body = Source(Path(path).stem, model, list(rig.bones), None, note, vram, str(path),
                  frozenset(keep), tuple((c, frozenset(v)) for c, v in sorted(native_packets.items())))
    # the file's own see-through cards (hair) cost only their opaque texels
    staged = {body_[at:at + size] for body_ in smst_edit.bodies_of(model)
              for _k, at, size in smst_edit.packet_slots(body_)} - set(keep)
    staged -= {p for _c, v in native_packets.items() for p in v}
    body.tile = summary.get("tile", 256)
    body.paged = frozenset(p for _c, v in native_packets.items() for p in v)
    body, slim = slimmed(body, staged, body.tile)
    if slim:
        body.note += _tr('; {0} see-through card(s) cut to their opaque strips').format(slim)
    return body


def in_bands(body):
    """A file's body with everything it carries cut into short bands, which
    fit where tall art cannot (another area's art is in its staging too, so a
    cut face simply travels with the staged pictures). It has two or three
    times the faces then, too many for a costume, so only characters placed in
    an area's leftover VRAM are cut."""
    if not body.tile or body.vram is None:
        return body
    staged = {body_[at:at + size] for body_ in smst_edit.bodies_of(body.model)
              for _k, at, size in smst_edit.packet_slots(body_)} - set(body.keep)
    # cut from each picture's own top edge, so a picture two bodies share is cut alike
    body, cut = banded(body, staged, tile=body.tile, whole=body.paged)
    if cut:
        from dataclasses import replace
        now = {body_[at:at + size] for body_ in smst_edit.bodies_of(body.model)
               for _k, at, size in smst_edit.packet_slots(body_)}
        body = replace(body, tile=0, native=tuple((c, frozenset(v & now)) for c, v in body.native if v & now),
                       note=body.note + _tr('; {0} face(s) cut into {1}-row bands').format(cut, BAND_ROWS))
    return body


def _uv_faces(model):
    """[(page, clut, 2D UV triangles, packet bytes)] per packet of a model."""
    out = []
    for ind, uvs in texture_migrate._packets(model):
        page = model[ind + texture_migrate.PAGE_BYTE] & 0x1F
        word = struct.unpack_from("<H", model, ind + texture_migrate.CLUT_WORD)[0]
        corners = [(model[ind + ou], model[ind + ov]) for ou, ov in uvs]
        tris = [corners[:3]] if len(corners) == 3 else [[corners[0], corners[1], corners[2]],
                                                        [corners[1], corners[3], corners[2]]]
        out.append((page, texture_migrate._clut_address(word), tris, ind, len(corners), tuple(corners)))
    return out


def _shape(raw_body, ind, kind):
    from psx import gpu_packet as packet
    pts = np.array(packet.read_vertices(raw_body, ind - 3, kind), float)
    return pts - pts.mean(axis=0)


def _bary(p, tri):
    (x1, y1), (x2, y2), (x3, y3) = tri
    det = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
    if det == 0:
        return None
    a = ((y2 - y3) * (p[0] - x3) + (x3 - x2) * (p[1] - y3)) / det
    b = ((y3 - y1) * (p[0] - x3) + (x1 - x3) * (p[1] - y3)) / det
    return a, b, 1 - a - b


def variant(source, model_a, model_b, name=None, art=None, resident=None):
    """`source` re-dressed the way model_a becomes model_b - two costumes with
    the same faces in the same order (Pig Suit and Water Pig Suit). A packet
    whose texture is model_a's (same page and palette) takes, point by point,
    the matching spot of the matching model_b packet - and its palette; every
    other packet is left alone. Returns (Source, packets moved).

    `art`: the VRAM model_b's art is in (the retail resident VRAM) when the
    project no longer has it loaded; re-dressed packets then bring their
    texels from there, unless `resident` already shows the same."""
    from dataclasses import replace
    fa, fb = _uv_faces(model_a), _uv_faces(model_b)
    if len(fa) != len(fb):
        raise SwapError(_tr("The two costumes do not have the same faces, so one cannot be read as the other."))
    by_key = {}
    for k, (page, clut, *_rest) in enumerate(fa):
        by_key.setdefault((page, clut), []).append(k)
    shapes = [_shape(model_a, ind, "tri" if n == 3 else "quad") for _p, _c, _t, ind, n, _cs in fa]
    moved = 0
    bodies = []
    keep = set(source.keep)
    redressed = set()
    for body in smst_edit.bodies_of(source.model):
        body = bytearray(_faces_only(body))
        for kind, at, size in smst_edit.packet_slots(bytes(body)):
            ind = at + 3
            page = body[ind + texture_migrate.PAGE_BYTE] & 0x1F
            word = struct.unpack_from("<H", body, ind + texture_migrate.CLUT_WORD)[0]
            clut = texture_migrate._clut_address(word)
            candidates = by_key.get((page, clut))
            if not candidates:
                continue
            uvs = texture_migrate.TRI_UVS if kind == "tri" else texture_migrate.QUAD_UVS
            old_raw = bytes(body[at:at + size])
            corners = tuple((body[ind + ou], body[ind + ov]) for ou, ov in uvs)
            exact = [k for k in candidates if fa[k][5] == corners]
            new_uvs, target = [], None
            if exact:
                mine = _shape(bytes(body), ind, kind)
                target = min(exact, key=lambda k: float(np.abs(shapes[k] - mine).sum())
                             if shapes[k].shape == mine.shape else 1e18)
                new_uvs = list(fb[target][5])
            for ou, ov in ([] if exact else uvs):
                point = (body[ind + ou], body[ind + ov])
                best = None
                for k in candidates:
                    for tri_n, tri in enumerate(fa[k][2]):
                        w = _bary(point, tri)
                        if w is None:
                            continue
                        outside = -min(min(w), 0.0)
                        if best is None or outside < best[0]:
                            best = (outside, k, tri_n, w)
                if best is None:
                    break
                _o, k, tri_n, w = best
                tb = fb[k][2][tri_n]
                new_uvs.append(tuple(int(round(sum(wi * c[i] for wi, c in zip(w, tb)))) for i in (0, 1)))
                target = target or k
            if len(new_uvs) != len(uvs) or target is None:
                continue
            for (ou, ov), (u, v) in zip(uvs, new_uvs):
                body[ind + ou], body[ind + ov] = max(0, min(255, u)), max(0, min(255, v))
            b_page, b_clut = fb[target][0], fb[target][1]
            body[ind + texture_migrate.PAGE_BYTE] = (body[ind + texture_migrate.PAGE_BYTE] & 0xE0) | b_page
            struct.pack_into("<H", body, ind + texture_migrate.CLUT_WORD,
                             texture_migrate._clut_word(b_clut, word))
            new_raw = bytes(body[at:at + size])
            if old_raw in keep:
                keep.discard(old_raw)
                keep.add(new_raw)
            redressed.add(new_raw)
            moved += 1
        bodies.append(bytes(body))
    model = smst_edit.rebuild(None, bodies)
    out = replace(source, name=name or source.name + " (variant)", model=model, keep=frozenset(keep),
                  note=source.note + _tr('; {0} face(s) re-dressed').format(moved))
    if art is not None and redressed:
        out = _with_art(out, redressed, art, resident)
    return out, moved


def _with_art(source, packets, art, resident=None):
    """`source` with `packets` reading their texels from `art`, staged as its
    own pictures - except where `resident` already shows them."""
    from dataclasses import replace
    from formats.models.obj_exchange import _body
    from psx import vram_map
    art_hw = np.frombuffer(bytes(art), "<u2").reshape(512, 1024)
    res_hw = None if resident is None else np.frombuffer(bytes(resident), "<u2").reshape(512, 1024)
    cells_all = vram_map.empty_map()
    moving, stays = set(), set()
    for raw in packets:
        cells = sampled(smst_edit.rebuild(None, [_body([raw], bytes(16))]))
        if res_hw is not None and (art_hw[cells] == res_hw[cells]).all():
            stays.add(raw)
        else:
            moving.add(raw)
            cells_all |= cells
    everything = {body[at:at + size] for body in smst_edit.bodies_of(source.model)
                  for _k, at, size in smst_edit.packet_slots(body)}
    if source.vram is not None:
        staging = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024).copy()
        if (cells_all & (staging != 0) & (staging != art_hw)).any():
            raise SwapError(_tr("The re-dressed faces' art would overlap the body's own pictures in staging."))
        keep = (set(source.keep) - moving) | stays
        native = tuple((c, frozenset(p - moving)) for c, p in source.native)
    else:
        if not moving:
            return source
        staging = np.zeros((512, 1024), "<u2")
        rest = everything - moving
        if source.chunk in vram_map.ALWAYS_RESIDENT:
            keep, native = rest, ()
        else:
            keep, native = stays, ((source.chunk, frozenset(rest - stays)),)
    staging[cells_all] = art_hw[cells_all]
    return replace(source, chunk=None, vram=staging.astype("<u2").tobytes(),
                   keep=frozenset(keep), native=native)


def obj_exchange_material(name):
    from formats.models.obj_exchange import MATERIAL
    return bool(MATERIAL.fullmatch(name))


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
        # the child that carries the limb on, not a side branch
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
            up = [k for k in kids.get(b, ()) if k not in arms[1] + arms[-1]
                  and bones[k][2] < 0]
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


# --- choices ----------------------------------------------------------

SOURCE, KEEP, EMPTY = "source", "keep", "empty"


@dataclass
class Plan:
    """What every bone of a costume becomes."""
    choices: list               # per target bone: (SOURCE, i) / (KEEP,) / (EMPTY,)
    merge_extras: bool = True   # unmapped source bones ride on their parent


def default_plan(source, costume):
    mapping = auto_map(source.bones, [(p, 0, 0, 0) for p in TOMBA_PARENTS[:costume.bones]])
    choices = []
    for bone in range(costume.bones):
        if bone >= 17:
            choices.append((KEEP,))         # wings stay
        elif mapping[bone] is not None and mapping[bone] < len(source.bones):
            choices.append((SOURCE, mapping[bone]))
        else:
            choices.append((EMPTY,))
    return Plan(choices)


TOMBA_PARENTS = (-1, 0, 0, 2, 3, 0, 5, 6, -1, 8, 9, 10, 8, 12, 13, 1, 15, 0, 0)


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
                        raise SwapError(_tr("a merged part ends up out of range"))
                    struct.pack_into("<h", out, ind + off, v)
    return bytes(out)


def _joined(a, b):
    """Two group bodies as one: triangles, then quads."""
    ta, qa = struct.unpack_from("<HH", a, 0)
    tb, qb = struct.unpack_from("<HH", b, 0)
    h = smst_edit.GROUP_HEADER
    tri_a, quad_a = a[h:h + ta * 36], a[h + ta * 36:h + ta * 36 + qa * 44]
    tri_b, quad_b = b[h:h + tb * 36], b[h + tb * 36:h + tb * 36 + qb * 44]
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
    from formats.models.obj_exchange import _body
    head = body[:smst_edit.GROUP_HEADER]
    packets = [body[at:at + size] for _k, at, size in smst_edit.packet_slots(body)]
    kept = packets if keep is None else [p for p in packets if p in keep]
    rest = [] if keep is None else [p for p in packets if p not in keep]
    return _body(kept, head), _body(rest, head)


def _faces_only(body):
    t, q = struct.unpack_from("<HH", body, 0)
    return body[:smst_edit.GROUP_HEADER + t * 36 + q * 44]


def source_bodies(source, plan):
    """{source bone: body} for every source bone the plan uses, with the
    unused ones merged into their nearest used ancestor."""
    bodies = [_faces_only(b) for b in smst_edit.bodies_of(source.model)]
    used = {c[1] for c in plan.choices if c[0] == SOURCE}
    # a rig with more bones than the body has parts: those bones draw nothing
    out = {b: bodies[b] if b < len(bodies) else smst_edit.empty_body() for b in used}
    merged = []
    if plan.merge_extras:
        at = absolute(source.bones)
        for bone in range(len(source.bones)):
            if bone in used or bone >= len(bodies):
                continue
            up = source.bones[bone][0]
            while up >= 0 and up not in used:
                up = source.bones[up][0]
            if up < 0 or not any(struct.unpack_from("<HH", bodies[bone], 0)):
                continue
            delta = tuple(a - b for a, b in zip(at[bone], at[up]))
            out[up] = _joined(out[up], _shifted(bodies[bone], delta))
            merged.append((bone, up))
    return out, merged


def _aliased(bodies):
    """An SMST of these group bodies, identical ones stored once."""
    unique = list(dict.fromkeys(bodies))
    starts, at = {}, 4 + len(bodies) * 4
    for body in unique:
        starts[body] = at
        at += len(body)
    out = bytearray(struct.pack("<HH", 0, len(bodies)))
    for body in bodies:
        out += struct.pack("<I", starts[body])
    return bytes(out) + b"".join(unique)


def _in_order(part, back, moved):
    """`part` with its packets outside `back` replaced, in order, by `moved`'s."""
    from formats.models.obj_exchange import _body
    pool = {"tri": [], "quad": []}
    for kind, at, size in smst_edit.packet_slots(moved):
        pool[kind].append(moved[at:at + size])
    out = []
    for kind, at, size in smst_edit.packet_slots(part):
        pkt = part[at:at + size]
        out.append(pkt if pkt in back else pool[kind].pop(0))
    return _body(out, part[:smst_edit.GROUP_HEADER])


def _reads_pants(blob):
    try:
        return any(texture_migrate._clut_address(struct.unpack_from("<H", blob, i + 7)[0]) == pants_slot()
                   for i, _u in texture_migrate._packets(blob))
    except Exception:
        return False


def _runs(mask, vram):
    """(x, y, w, 1, halfwords) for every horizontal run of `mask`, from `vram`."""
    hw = np.frombuffer(bytes(vram), "<u2").reshape(512, 1024)
    out = []
    for y in np.flatnonzero(mask.any(axis=1)):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], mask[y].astype(np.int8), [0]))))
        for x0, x1 in zip(edges[::2], edges[1::2]):
            out.append((int(x0), int(y), int(x1 - x0), 1, hw[y, x0:x1].tobytes()))
    return out


def compose(costume, costume_model, plan, bodies):
    """The costume's new SMST. Spares point at the body of the bone they
    stand in for - the game only ever reads through the pointer table, and
    a spare is drawn instead of its bone, never beside it."""
    old = smst_edit.bodies_of(costume_model)
    groups = len(old)
    if groups < costume.bones:
        raise SwapError(_tr('{0} has {1} groups for {2} bones').format(costume.name, groups, costume.bones))
    unique, refs = [], []

    def ref(body):
        for n, b in enumerate(unique):
            if b == body:
                return n
        unique.append(body)
        return len(unique) - 1

    def body_for(bone):
        kind = plan.choices[bone]
        if kind[0] == SOURCE:
            return bodies[kind[1]]
        if kind[0] == KEEP:
            return old[costume.group_of(bone)]
        return smst_edit.empty_body()

    by_bone = {}
    for g in range(groups):
        role = costume.role(g)
        if role is None or plan.choices[role[1]][0] == KEEP:
            refs.append(ref(old[g]))
            continue
        bone = role[1]
        if bone not in by_bone:
            by_bone[bone] = ref(body_for(bone))
        refs.append(by_bone[bone])
    table_end = 4 + groups * 4
    starts, at = [], table_end
    for body in unique:
        starts.append(at)
        at += len(body)
    out = bytearray(struct.pack("<HH", 0, groups))
    for r in refs:
        out += struct.pack("<I", starts[r])
    for body in unique:
        out += body
    return bytes(out)


def bone_table(costume, costume_bones, costume_model, source, plan, bodies):
    """The costume's bone records for the new body, feet where his were."""
    src = absolute(source.bones)
    table = [list(b) for b in costume_bones]
    for bone, choice in enumerate(plan.choices):
        if choice[0] != SOURCE:
            continue
        parent = costume_bones[bone][0]
        here = src[choice[1]]
        if parent >= 0 and plan.choices[parent][0] == SOURCE:
            base = src[plan.choices[parent][1]]
            table[bone][1:] = [h - b for h, b in zip(here, base)]
        elif parent < 0:
            table[bone][1:] = list(here)
    old = smst_edit.bodies_of(costume_model)
    old_feet = _lowest(costume_bones, {b: old[costume.group_of(b)] for b in range(costume.bones)},
                       range(costume.bones))
    new_bodies = {b: (bodies[c[1]] if c[0] == SOURCE else
                      old[costume.group_of(b)] if c[0] == KEEP else None)
                  for b, c in enumerate(plan.choices)}
    new_feet = _lowest(table, new_bodies, range(costume.bones))
    lift = int(round(old_feet - new_feet)) if old_feet is not None and new_feet is not None else 0
    for bone, row in enumerate(table):
        if row[0] < 0 and plan.choices[bone][0] == SOURCE:
            row[2] += lift
    return [tuple(r) for r in table], lift


def _lowest(bones, bodies, which):
    """Largest y (down) any drawn vertex reaches at rest."""
    at = absolute(bones)
    best = None
    for bone in which:
        body = bodies[bone] if isinstance(bodies, dict) else (bodies[bone] if bone < len(bodies) else None)
        if not body:
            continue
        for kind, off, _s in smst_edit.packet_slots(body):
            for _ox, oy, _oz in (TRI_VERTS if kind == "tri" else QUAD_VERTS):
                y = struct.unpack_from("<h", body, off + 3 + oy)[0] + at[bone][1]
                best = y if best is None else max(best, y)
    return best


def pack_table(rows):
    return b"".join(struct.pack("<4h", *r) for r in rows)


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
        out[row + min(vs):row + max(vs) + 1,
            column + min(us) // 4:column + max(us) // 4 + 1] = True
        word = struct.unpack_from("<H", blob, ind + texture_migrate.CLUT_WORD)[0]
        x, y = psx_vram.clut_address_xy(texture_migrate._clut_address(word))
        out[y, x:x + 16] = True
    return out


def _is_smst(data):
    try:
        walked = smst_edit.smst_groups(data)
        return bool(walked) and len(data) >= 4 and data[:2] == b"\0\0"
    except Exception:
        return False


# --- the whole job ----------------------------------------------------

@dataclass
class Prepared:
    files: dict                 # Path -> new bytes
    originals: dict             # Path -> bytes it was prepared against
    report: str
    models: dict = field(default_factory=dict)      # slot -> composite SMST
    tables: dict = field(default_factory=dict)      # table address -> rows


def _vram_reader(idx, img):
    from psx.vram_viewer import decode_vram_bytes
    cache = {}

    def chunk_vram(n):
        if n not in cache:
            start, end = struct.unpack_from("<II", idx, n * 0x800)
            cache[n] = decode_vram_bytes(img[start:end]) if end > start else None
        return cache[n]
    return chunk_vram


# (band height, patches taller than this are cut), least cutting first
TALL_CUTS = ((68, 32), (32, 32), (24, 32), (24, 24))


def _tall_cut(source, area_vram, height, over):
    """(`source`, faces cut) with only the faces of art patches taller than
    `over` rows cut into `height`-row bands; the rest keeps its packets."""
    from dataclasses import replace
    from psx import vram_map
    if source.whole or source.vram is not None or source.chunk in vram_map.ALWAYS_RESIDENT:
        return source, 0
    model, packets, at = source.model, {}, 0
    for body in smst_edit.bodies_of(model):
        start = model.find(body, at)
        if start < 0:                   # an aliased group, already listed
            continue
        for _kind, offset, size in smst_edit.packet_slots(body):
            packets[start + offset + 3] = body[offset:offset + size]
        at = start + len(body)
    tall = {packets[i] for page in range(32) for box, inds in texture_migrate.clusters(model, page)
            if texture_migrate.source_rect(page, box)[3] > over for i in inds if i in packets}
    if not tall:
        return source, 0
    art = np.frombuffer(bytes(area_vram(source.chunk)), "<u2").reshape(512, 1024).copy()
    art[~sampled(model)] = 0            # leaves pages to stage the bands in
    return banded(replace(source, vram=art.tobytes()), tall, height=height)


def prepare(exe_path, dat_path, idx_path, img_path, source, slots, plans, *args, dress=(), **options):
    """prepare_uncut(), and when a disc character's art has no room only for
    its shape, again with its tall patches cut into bands (TALL_CUTS)."""
    from psx import vram_map
    try:
        return prepare_uncut(exe_path, dat_path, idx_path, img_path, source, slots, plans, *args,
                             dress=dress, **options)
    except NoRoom as error:
        failed = error
    chunk_vram = _vram_reader(Path(idx_path).read_bytes(), Path(img_path).read_bytes())
    shards = vram_map.chunk_shards(idx_path, img_path)
    areas = {}

    def area_vram(chunk):
        if chunk not in areas:
            areas[chunk] = bytes(vram_map.loaded_vram(shards, chunk_vram, chunk))
        return areas[chunk]
    sources = source if isinstance(source, dict) else {s: source for s in slots}
    for height, over in TALL_CUTS:
        try:
            made = {id(src): _tall_cut(src, area_vram, height, over) for src in sources.values()}
            if not any(n for _src, n in made.values()):
                continue
            done = prepare_uncut(exe_path, dat_path, idx_path, img_path,
                                 {slot: made[id(src)][0] for slot, src in sources.items()}, slots, plans, *args,
                                 dress=[made[id(d)][0] if id(d) in made else d for d in dress], **options)
        except SwapError:
            continue
        for src, n in made.values():
            if n:
                done.report += "\n" + src.name + _tr('; {0} face(s) cut into {1}-row bands').format(n, height) + "."
        return done
    raise failed


def prepare_uncut(exe_path, dat_path, idx_path, img_path, source, slots, plans,
                  state_paths=(), progress=print, dress=(), dress_colours=None, retail_exe=None,
                  costume_art=()):
    """Everything a swap writes, verified, without writing it.

    `source` is one Source for every slot, or {slot: Source} - a body per
    costume. `slots` are costume slot numbers; every slot sharing a bone
    table with one of them must be in it too. `plans` is {slot: Plan}.
    `dress`: bodies whose dress palette (dress_palette) is put on the pants
    slot, so equipping pants recolours it the way it recolours Tomba's;
    `dress_colours` {pants item: rgb} picks an item's colour by hand.
    A `whole` source (Originals.costume) puts a costume back as it was; with
    `retail_exe` the pants slot a dress took goes back too, once nothing
    reads it as a dress. `costume_art`: the retail costume models, whose
    cells nothing reads any more are free for costume art again."""
    from formats.archive import repacker
    from formats.images import img_writer
    from psx import state_vram, vram_map

    paths = [Path(p) for p in (exe_path, dat_path, idx_path, img_path)]
    originals = {p: p.read_bytes() for p in paths}
    exe, dat, idx, img = (originals[p] for p in paths)
    chosen = [c for c in COSTUMES if c.slot in set(slots)]
    sources = source if isinstance(source, dict) else {c.slot: source for c in chosen}
    if not chosen:
        raise SwapError(_tr("Pick at least one costume."))
    for group in table_groups():
        picked = [c for c in group if c in chosen]
        if picked and len(picked) != len(group):
            raise SwapError(" / ".join(c.name for c in group)
                            + _tr(" share one skeleton in MAIN.EXE and can only be swapped together."))
    chunks = repacker.parse_idx_bytes(idx)
    trail = chunks[SYSTEM_CHUNK]['trail_ranges']
    lines = []

    def costume_model(c):
        start, end = trail[c.slot]
        return bytes(dat[start:end])

    def costume_bones(c):
        return [tuple(r) for r in skeleton_tree.read_table(
            exe, exe_at(c.table), c.bones)]

    # 1. bodies, split into pieces by where their art is: resident (kept as
    # it is), another area's chunk, or a file's own staged pictures. One
    # texture move per art source, shared by every body that reads it.
    progress(_tr("Composing the new bodies…"))
    shards = vram_map.chunk_shards(idx_path, img_path)
    chunk_vram = _vram_reader(idx, img)
    resident_before = vram_map.loaded_vram(shards, chunk_vram, SYSTEM_CHUNK)
    per_slot = {}
    groups = {}
    kept_parts = {}
    pieces_of = {}
    for c in chosen:
        src = sources[c.slot]
        if src.whole:
            if len(src.bones) != c.bones:
                raise SwapError(_tr('{0} has {1} bones; {2} needs {3}.').format(src.name, len(src.bones), c.name, c.bones))
            bodies = {g: _faces_only(b) for g, b in enumerate(smst_edit.bodies_of(src.model))}
            merged = []
        else:
            bodies, merged = source_bodies(src, plans[c.slot])
        per_slot[c.slot] = (src, bodies, merged)
        for body in bodies.values():
            k = (id(src), body)
            if k in pieces_of:
                continue
            pieces_of[k] = _pieces(src, body)
            for key, part in pieces_of[k]:
                if struct.unpack_from("<HH", part, 0) == (0, 0):
                    continue
                if key is None:
                    kept_parts.setdefault(part, src.name)
                    continue
                if key not in groups:
                    vram = (bytes(src.vram) if key[0] == "vram"
                            else bytes(vram_map.loaded_vram(shards, chunk_vram, key[1])))
                    groups[key] = dict(vram=vram, order=[], names=[], whole=True)
                g = groups[key]
                g["whole"] &= src.whole
                if src.name not in g["names"]:
                    g["names"].append(src.name)
                if part not in g["order"]:
                    g["order"].append(part)
    if not groups and not kept_parts:
        raise SwapError(_tr("Nothing of the new body is used."))
    # 2. where its art can go
    progress(_tr("Finding room in VRAM…"))
    replaced = vram_map.empty_map()
    kept = vram_map.empty_map()
    keepers = []            # (name, blob) that must still draw the same
    for c in COSTUMES:
        if c not in chosen:
            keepers.append((c.name, costume_model(c)))
            continue
        whole = sources[c.slot].whole
        for g, body in enumerate(smst_edit.bodies_of(costume_model(c))):
            if not any(struct.unpack_from("<HH", body, 0)):
                continue
            one = smst_edit.rebuild(None, [_faces_only(body)])
            if whole or c.dropped(plans[c.slot], g):
                sampled(one, replaced)
            else:
                keepers.append((_tr('{0} group {1}').format(c.name, g), one))
        if whole:               # where its art was is its to take back
            sampled(sources[c.slot].model, replaced)
    # retail costume art nothing reads any more is costume art still
    for model in costume_art:
        try:
            sampled(model, replaced)
        except Exception:
            pass
    # Anything on the disc may sample resident art - the outro's Tuxedo
    # Tomba reads Tomba's page 23 - so every other model has to keep drawing.
    costume_files = {trail[c.slot][0] for c in COSTUMES}
    seen_files = set(costume_files)
    for n, c in enumerate(chunks):
        ptrs = c['sdat_pointers']
        spans = [(c['dat_start'] + off,
                  c['dat_start'] + (ptrs[k + 1][1] if k + 1 < len(ptrs) else c['dat_end'] - c['dat_start']),
                  _tr('AREA_{0:02X} file {1}').format(n, fid)) for k, (fid, off) in enumerate(ptrs)]
        spans += [(s, e, _tr('trail 0x{0:X}').format(s)) for s, e in c['trail_ranges']]
        for start, end, name in spans:
            if start in seen_files:
                continue
            seen_files.add(start)
            data = bytes(dat[start:end])
            if _is_smst(data):
                try:
                    keepers.append((name, _trim(data)))
                except Exception:
                    pass
    for part, name in kept_parts.items():
        keepers.append((_tr('{0} (art it reuses)').format(name), smst_edit.rebuild(None, [part])))
    for _name, blob in keepers:
        try:
            sampled(blob, kept)
        except Exception:
            pass
    reclaim = replaced & ~kept
    reclaim &= ~vram_map.claims_of(shards, [a for a in shards if a not in vram_map.ALWAYS_RESIDENT])
    reclaim &= ~vram_map.display_map()
    for address in PANTS_CLUTS:
        x, y = psx_vram.clut_address_xy(address)
        reclaim[y, x:x + 16] = False
    occupied = None
    for path in state_paths:
        seen = state_vram.read(path, chunk_vram(SYSTEM_CHUNK))
        here = state_vram.runtime_only(seen, shards, state_vram.resident_areas(seen, shards, chunk_vram))
        occupied = here if occupied is None else occupied | here
    if occupied is not None:
        reclaim &= ~occupied
    free = vram_map.free_for(shards, list(shards), occupied)

    # art that can stay at its own coordinates (a costume put back, crops of
    # retail art): painted there, packet by packet, where those cells may be
    # taken; the rest moves
    from formats.models.obj_exchange import _body
    in_place = vram_map.empty_map()
    resident_hw = np.frombuffer(bytes(resident_before), "<u2").reshape(512, 1024)
    painted_hw = resident_hw.copy()
    pants = vram_map.empty_map()     # uploaded by the game itself (and set below)
    for address in PANTS_CLUTS:
        x, y = psx_vram.clut_address_xy(address)
        pants[y, x:x + 16] = True
    for key, g in groups.items():
        back = set()
        if key[0] == "vram":
            src_hw = np.frombuffer(g["vram"], "<u2").reshape(512, 1024)
            for part in g["order"]:
                for _k, at, size in smst_edit.packet_slots(part):
                    pkt = part[at:at + size]
                    if pkt in back:
                        continue
                    cells = sampled(smst_edit.rebuild(None, [_body([pkt], bytes(16))]))
                    differ = cells & (src_hw != painted_hw) & ~pants
                    if (differ & ~reclaim).any() or (differ & in_place).any():
                        continue
                    back.add(pkt)
                    in_place |= cells & ~pants
                    painted_hw[differ] = src_hw[differ]
        g["back_set"] = back
        g["subs"] = [_split(part, back) for part in g["order"]]
        g["staged"] = smst_edit.rebuild(None, [m for _b, m in g["subs"]])
        g["back"] = smst_edit.rebuild(None, [b for b, _m in g["subs"]]) if back else None
        g["painted"] = sum(1 for part in g["order"] for _k, at, size in smst_edit.packet_slots(part)
                           if part[at:at + size] in back)
        g["moving"] = any(struct.unpack_from("<HH", m, 0) != (0, 0) for _b, m in g["subs"])
    changed = in_place & (painted_hw != resident_hw)
    painted_back = _runs(changed, painted_hw.astype("<u2").tobytes())
    reclaim &= ~in_place

    def place_all(space):
        keys = [k for k, g in groups.items() if g["moving"]]
        plans_ = texture_migrate.plan_many([groups[k]["staged"] for k in keys], space,
                                           pages=vram_map.USABLE_PAGES)
        return dict(zip(keys, plans_))
    try:
        placed = place_all(reclaim)
        where = _tr("into the art of the replaced costumes")
    except texture_migrate.MigrationError:
        try:
            placed = place_all((reclaim | free) & ~kept & ~in_place)
        except texture_migrate.MigrationError as error:
            if any(sources[c.slot].whole for c in chosen):
                raise SwapError(
                    _tr('The original art does not fit back ({0}): costumes left as they are still draw other art where it was. Give those costumes their bodies again in the same install (or put them back too), so everything is placed together.').format(error)) from error
            raise NoRoom(_tr('The new art does not fit in the VRAM every area leaves free: {0}. Reuse more of the existing textures, or paint smaller.').format(error)) from error
        where = _tr("into the replaced costumes' art and free VRAM")
    additions = list(painted_back)
    for key, g in groups.items():
        found = placed.get(key)
        g["moved"] = texture_migrate.retarget(g["staged"], found) if found else g["staged"]
        if found:
            additions += texture_migrate.shards_for(found, g["vram"])
        origin = (_tr("its own pictures") if key[0] == "vram" else _tr('chunk 0x{0:X}').format(key[1]))
        names = ', '.join(g['names'])
        if g["painted"]:
            lines.append(_tr('Art of {0}: {1} face(s) read it where ').format(names, g['painted'])
                         + (_tr("the retail disc has it") if g["whole"] else _tr("it was staged"))
                         + _tr(' ({0} halfwords repainted).').format(int((changed & sampled(g['back'])).sum())))
        if g["moving"] or not g["painted"]:
            lines.append(_tr('Art from {0} ({1}): ').format(origin, names)
                         + (_tr('{0} texture patch(es) and {1} palette(s) copied {2}.').format(len(found.moves), len(found.cluts), where)
                            if found else _tr("nothing to copy.")))
    reused = sum(len(smst_edit.packet_slots(part)) for part in kept_parts)
    if reused:
        lines.append(_tr('{0} face(s) reuse art already loaded.').format(reused))
    if additions and not state_paths:
        lines.append(_tr("No savestate given: what the game uploads at runtime is "
                     "not accounted for beyond the pants palettes."))

    # the dress: one palette, wherever its art landed, onto pants slot 4
    dress_clut, dress_words = None, None
    dressed = [src for src in {id(x): x for x in sources.values()}.values()
               if any(src is d for d in dress)]
    if dressed:
        found = {}
        for src in dressed:
            original = dress_palette(src)
            if original is None:
                continue
            key = _art_key(src) if src.vram is not None or src.chunk not in vram_map.ALWAYS_RESIDENT else None
            plan_ = placed.get(key) if key is not None else None
            moved_to = plan_.cluts.get(original, original) if plan_ else original
            art = groups[key]["vram"] if key in groups else bytes(resident_before)
            found[moved_to] = struct.unpack_from("<16H", art, original)
        if len(found) > 1:
            raise SwapError(_tr("Only one dress palette can follow the pants - the bodies given disagree."))
        if found:
            (dress_clut, dress_words), = found.items()
            readers = keepers + [(c.name + " (original)", sources[c.slot].model)
                                 for c in chosen if sources[c.slot].whole]
            for name, blob in readers:
                if _reads_pants(blob):
                    raise SwapError(_tr('{0} reads the pants palette the dress would take.').format(name))
            versions, own = dress_versions(exe, dress_words, dress_colours)
            additions.append((496, PANTS_ROWS[DRESS_SLOT], 16, 1, struct.pack("<16H", *versions[0])))
            picked = sorted(dress_colours or {})
            lines.append(_tr('Dress follows the pants (palette 0x{0:X} -> pants slot 0x{1:X})').format(dress_clut, pants_slot()) + (_tr('; pants {0} keeps its own colours').format(own) if own is not None else "")
                         + (_tr('; colours picked for pants {0}').format(', '.join(map(str, picked))) if picked else "") + ".")
    undress = None
    if dress_clut is None and retail_exe is not None:
        # a dress no longer drawn: the pants slot it took goes back
        at = [exe_at(t[DRESS_SLOT]) for t in PANTS_TABLES]
        if any(exe[a:a + 32] != retail_exe[a:a + 32] for a in at):
            dressed = [name for name, blob in keepers if _reads_pants(blob)]
            back = [c.name for c in chosen if sources[c.slot].whole and _reads_pants(sources[c.slot].model)]
            if dressed and back:
                raise SwapError(_tr('{0} as it was reads the pants palette a dress still uses ({1}). Put that costume back too, or leave {2} as it is.').format(back[0], dressed[0], back[0]))
            if not dressed:
                undress = at
                additions.append((496, PANTS_ROWS[DRESS_SLOT], 16, 1, retail_exe[at[0]:at[0] + 32]))
                lines.append(_tr("The pants palette a dress took is back as the retail game has it."))

    resident_after = texture_migrate.patch(resident_before, additions)
    for g in groups.values():
        checks = ([(g["staged"], g["moved"])] if g["moving"] else []) +                  ([(g["back"], g["back"])] if g["back"] is not None else [])
        for staged, moved in checks:
            _n, bad = texture_migrate.verify(staged, moved, g["vram"], bytes(resident_after))
            if bad:
                raise SwapError(_tr('{0} texel reads of {1} would change - not safe.').format(len(bad), ', '.join(g['names'])))
    for name, blob in keepers:
        try:
            _n, bad = texture_migrate.verify(blob, blob, resident_before, bytes(resident_after))
        except Exception:
            continue
        if bad:
            raise SwapError(_tr('{0} would lose {1} texels it still draws.').format(name, len(bad)))
    moved_of = {}
    for key, g in groups.items():
        for part, moved in zip(g["order"], smst_edit.bodies_of(g["moved"])):
            moved_of[(key, part)] = _in_order(part, g["back_set"], moved)
    # every body back together in its own face order, moved packets swapped in
    from formats.models.obj_exchange import _body
    renamed = {}
    for k, pieces in pieces_of.items():
        body, swap = k[1], {}
        for key, part in pieces:
            if key is None or struct.unpack_from("<HH", part, 0) == (0, 0):
                continue
            piece = moved_of[(key, part)]
            for (_ka, aa, sa), (_kb, ab, sb) in zip(smst_edit.packet_slots(part), smst_edit.packet_slots(piece)):
                swap[part[aa:aa + sa]] = piece[ab:ab + sb]
        renamed[k] = _body([swap.get(body[at:at + size], body[at:at + size])
                            for _kind, at, size in smst_edit.packet_slots(body)], body[:smst_edit.GROUP_HEADER])

    # 3. models and skeletons
    progress(_tr("Building the costumes…"))
    new_dat = bytearray(dat)
    edit_chunks = repacker.parse_idx_bytes(idx)
    models, tables = {}, {}
    for c in sorted(chosen, key=lambda c: -trail[c.slot][0]):
        src, bodies, merged = per_slot[c.slot]
        same = all(renamed[(id(src), body)] == body for body in bodies.values())
        bodies = {b: renamed[(id(src), body)] for b, body in bodies.items()}
        if dress_clut is not None and any(src is d for d in dress):
            bodies = {b: _restone(body, {dress_clut: pants_slot()}) for b, body in bodies.items()}
        if src.whole:
            model = src.model if same else _aliased([bodies[g] for g in sorted(bodies)])
        else:
            model = compose(c, costume_model(c), plans[c.slot], bodies)
        if len(model) > max_model(idx):
            raise SwapError(_tr('{0}: {1} bytes, over the {2} the game is known to load.').format(c.name, len(model), max_model(idx)))
        if src.whole:
            rows, lift = [tuple(r) for r in src.bones], 0
        else:
            rows, lift = bone_table(c, costume_bones(c), costume_model(c), src,
                                    plans[c.slot], bodies)
        if c.table in tables and tables[c.table] != rows:
            raise SwapError(_tr('{0} wants a different skeleton from the costume it shares one with. Use the same bone map for both.').format(c.name))
        tables[c.table] = rows
        models[c.slot] = model
        new_dat = repacker._apply_trail_replacement(new_dat, edit_chunks, trail[c.slot][0], model)
        extra = _tr(', {0} extra part(s) merged').format(len(merged)) if merged else ""
        lines.append(_tr('{0} <- {1}: {2} bytes, feet lifted {3:+d}{4}.').format(c.name, src.name, len(model), lift, extra))
    new_idx = repacker._idx_bytes_from_chunks(edit_chunks, idx)
    new_exe = bytearray(exe)
    for address, rows in tables.items():
        at = exe_at(address)
        new_exe[at:at + len(rows) * 8] = pack_table(rows)
    if dress_clut is not None:
        for k, table in enumerate(PANTS_TABLES):
            at = exe_at(table[DRESS_SLOT])
            new_exe[at:at + 32] = struct.pack("<16H", *versions[k])
    for at in undress or ():
        new_exe[at:at + 32] = retail_exe[at:at + 32]

    # 4. chunk 1's art
    new_img = img
    if additions:
        start, end = struct.unpack_from("<II", new_idx, SYSTEM_CHUNK * 0x800)
        painted = img_writer.paint(img[start:end], img_writer.merged(additions))
        with TemporaryDirectory(prefix="tomba-swap-img-") as folder:
            folder = Path(folder)
            a, b, c, e = (folder / n for n in ("in.IDX", "in.IMG", "out.IDX", "out.IMG"))
            a.write_bytes(new_idx)
            b.write_bytes(img)
            img_writer.rebuild(a, b, {SYSTEM_CHUNK: painted}, c, e)
            new_idx, new_img = c.read_bytes(), e.read_bytes()
        errors = img_writer.check(new_idx, new_img)
        if errors:
            raise SwapError("\n".join(errors))
    files = dict(zip(paths, (bytes(new_exe), bytes(new_dat), new_idx, new_img)))
    return Prepared(files, originals, "\n".join(lines), models, tables)


def commit(prepared):
    """Install a prepared swap, refusing stale files, rolling back on failure."""
    if any(p.read_bytes() != data for p, data in prepared.originals.items()):
        raise SwapError(_tr("The project changed while the swap was prepared. Prepare it again."))
    staged, written = [], []
    try:
        for path, data in prepared.files.items():
            if data == prepared.originals[path]:
                continue
            temporary = path.with_name(path.name + ".swap-writing")
            temporary.write_bytes(data)
            staged.append((path, temporary))
        for path, temporary in staged:
            os.replace(temporary, path)
            written.append(path)
    except Exception:
        for path in reversed(written):
            path.write_bytes(prepared.originals[path])
        raise
    finally:
        for _path, temporary in staged:
            if temporary.exists():
                temporary.unlink()


# --- preview ----------------------------------------------------------

def draft(source, costume, costume_model, costume_bones, plan):
    """(SMST, bone rows) as they would be, art not yet moved - for preview."""
    if source.whole:
        return source.model, [tuple(r) for r in source.bones]
    bodies, _merged = source_bodies(source, plan)
    model = compose(costume, costume_model, plan, bodies)
    rows, _lift = bone_table(costume, costume_bones, costume_model, source, plan, bodies)
    return model, rows


def preview_vram(source, resident_vram):
    """What a body that mixes reused and new art draws against: the
    resident VRAM, with the new art's staged cells laid over it."""
    if source.vram is None or not source.keep:
        return source.vram
    staged = smst_edit.rebuild(None, [_split(_faces_only(b), source.keep)[1]
                                      for b in smst_edit.bodies_of(source.model)])
    cells = sampled(staged)
    out = np.frombuffer(bytes(resident_vram), "<u2").reshape(512, 1024).copy()
    new = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024)
    out[cells] = new[cells]
    return out.astype("<u2").tobytes()


def tomba_animations(exe, dat, idx):
    """(anmp, bank): Tomba's TANP (chunk 1 file 4) and the verified US clips."""
    from formats.animation import anmp_parser, sequences
    from formats.archive import repacker
    chunks = repacker.parse_idx_bytes(idx)
    blob = _chunk_file(dat, chunks, SYSTEM_CHUNK, 4)
    anmp = anmp_parser.parse_anmp(blob)
    bank = sequences.tomba_bank([("MAIN.EXE", exe)], anmp, 4)
    if bank is None:
        raise SwapError(_tr("Tomba's animations need the verified US MAIN.EXE and TANP."))
    return anmp, bank


def posed(model, costume, rows, anmp, clip, max_ticks=240):
    """A clip played on a costume model - the shape event_preview.tomba_frames
    hands the viewer, with groups put in bone order first."""
    from formats.animation import anmp_parser, game_rest, sequences
    from formats.animation.anmp_skeleton import pose_transforms
    from formats.models.smst_parser import parse_smst
    bodies = smst_edit.bodies_of(model)
    order = [costume.group_of(b) for b in range(costume.bones)] + sorted(SPARES)
    index = {g: n for n, g in enumerate(order)}
    view = smst_edit.rebuild(None, [bodies[g] for g in order])
    spares = {index[g]: b for g, b in SPARES.items()}
    parsed = parse_smst(view)
    vertices, pivots = game_rest.rest_pose(parsed, rows, spares)
    parsed = dict(parsed, vertices=vertices.tolist())
    hierarchy = game_rest.hierarchy(rows)
    poses = {f.index: f for f in anmp.frames}
    scales = sequences.scale_states(clip, poses)
    frames = []
    for tick in range(max(1, min(clip.duration, max_ticks))):
        row, nxt, amount = clip.sample(tick)
        rotations, translation, _ = anmp_parser.blend(
            poses[clip.steps[row].pose],
            poses[clip.steps[nxt].pose] if nxt is not None else None, amount)
        frames.append(pose_transforms(rotations, translation, hierarchy, pivots,
                                      scales=scales[row]))
    drawn = {index[clip.parts.get(b, costume.group_of(b))] for b in range(costume.bones)}
    hidden = set(range(len(order))) - drawn
    loop = (clip.starts[clip.loop_start]
            if clip.loop_start is not None and clip.duration <= max_ticks else None)
    return dict(model=parsed, pivots=pivots, frames=frames, hidden=hidden,
                spares={g: b for g, b in spares.items() if g in drawn}, loop=loop)


# --- other characters: a body where an NPC was ------------------------

@dataclass(frozen=True)
class NpcTarget:
    """A character model on the disc and the bone table that builds it."""
    name: str
    chunk: int
    file_id: int
    overlay: str            # file holding the bone table
    us_table: int           # its offset in US retail's
    bones: int = 15
    spare_map: tuple = ()
    stone_of: int = None    # file id of the same character unpetrified
    head_group: int = None  # the body's group to wear as head (a spare)

    @property
    def costume(self):
        return Costume(-1, self.name, 0, self.bones, self.spare_map)

    @property
    def table_at(self):
        """The table's offset in the open build's file."""
        return _overlay_at(self.overlay.split('.')[0], self.us_table)


def _overlay_at(image, us_offset):
    at = game_build.overlay_offset(image, game_build.US_OVERLAY_BASE + us_offset)
    if at is None:
        raise SwapError(_tr('This version of the game has no such character in {0}.').format(image))
    return at


# Tabby everywhere she is, as US retail has her. Tables found by their shape: SOP.BIN's
# is the intro's; A0L's 0x80117338 and A0F's 0x8011F230 are what those
# areas' f_InitializeMultiPartActorModel calls name for her files.
TABBY_TARGETS = (
    # she falls into the vortex mouth wide open: Tomba's group 17 head
    NpcTarget(N_("Intro Tabby"), 0x03, 19, "SOP.BIN", 0x3A14, head_group=17),
    NpcTarget(N_("Tabby (last pig boss)"), 0x13, 20, "A0F.BIN", 0x16294),
    NpcTarget(N_("Petrified Tabby"), 0x13, 21, "A0F.BIN", 0x16294, stone_of=20),
    NpcTarget(N_("Outro Tabby"), 0x19, 22, "A0L.BIN", 0xE39C, spare_map=((15, 1), (16, 0))),
)


# The outro's Tomba in a tuxedo: A0L picks file 38 (black) or 39 (red), both
# built on the table at 0x801178E0 (code at 0x801093D0 / 0x801094FC).
# Groups 17-20 are his spare heads and open hands, as on a costume.
TUXEDO_TARGETS = (
    NpcTarget(N_("Tuxedo Tomba (black)"), 0x19, 38, "A0L.BIN", 0xE944, bones=17, spare_map=tuple(SPARES.items())),
    NpcTarget(N_("Tuxedo Tomba (red)"), 0x19, 39, "A0L.BIN", 0xE944, bones=17, spare_map=tuple(SPARES.items())),
)


SLIM_FROM = 256     # halfwords a quad must sample before it is worth slimming
SLIM_SHARE = 0.65   # of its texels the strips may still need


def slimmed(source, packets=None, tile=256):
    """`source` with each big textured quad that is mostly see-through (a
    hair card) cut into strips on the BAND_ROWS grid: strips with no
    opaque texel are dropped, the rest trimmed to their opaque columns. It
    draws the same, but needs far less VRAM, in pieces that fit between
    other art. Only quads in `packets` (all when None) are touched, and only
    where the strips need at most SLIM_SHARE of the quad's texels.
    Returns (Source, quads slimmed)."""
    from dataclasses import replace
    from formats.animation import uv_anim
    from formats.models.obj_exchange import _body
    from psx import gpu_packet as gp
    if source.vram is None:
        return source, 0
    pages, slim, out = {}, 0, []
    for body in smst_edit.bodies_of(source.model):
        body = _faces_only(body)
        kept = []
        for kind, at, size in smst_edit.packet_slots(body):
            raw = body[at:at + size]
            strips = None
            if kind == "quad" and (packets is None or raw in packets):
                strips = _strips(raw, source.vram, pages, uv_anim, gp, tile)
            if strips is None:
                kept.append(raw)
            else:
                kept += strips
                slim += 1
        out.append(_body(kept, body[:smst_edit.GROUP_HEADER]))
    if not slim:
        return source, 0
    return replace(source, model=smst_edit.rebuild(None, out)), slim


def _strips(raw, vram, pages, uv_anim, gp, tile=256):
    """The strips a quad is cut into (see slimmed), or None to keep it. The
    quad's top and bottom edges must each be level in the picture (one v);
    its sides may slant (a trapezoid). A point (u, v) of a strip is placed
    on the card by v giving how far down, u how far across between the
    sides at that height."""
    uvs = gp.read_uvs(raw, 0, "quad")
    vs = sorted({v for _u, v in uvs})
    if len(vs) != 2 or sorted(v for _u, v in uvs) != [vs[0], vs[0], vs[1], vs[1]]:
        return None
    v0, v1 = vs
    top = sorted((i for i in range(4) if uvs[i][1] == v0), key=lambda i: uvs[i][0])
    bot = sorted((i for i in range(4) if uvs[i][1] == v1), key=lambda i: uvs[i][0])
    if uvs[top[0]][0] == uvs[top[1]][0] or uvs[bot[0]][0] == uvs[bot[1]][0]:
        return None
    u_lo, u_hi = min(u for u, _v in uvs), max(u for u, _v in uvs)
    if (u_hi - u_lo + 4) // 4 * (v1 - v0 + 1) < SLIM_FROM:
        return None
    page, _blend = gp.read_page(raw, 0, "quad")
    if page not in pages:
        pages[page] = uv_anim.page_texels(vram, page)
    words = np.array(struct.unpack_from("<16H", vram, gp.read_clut(raw, 0, "quad")))
    opaque = words[pages[page][v0:v1 + 1, u_lo:u_hi + 1]] != 0
    if opaque.all():
        return None
    pos = np.array(gp.read_vertices(raw, 0, "quad"), float)
    col = np.array(gp.read_colors(raw, 0, "quad"), float)

    def side(v, which):
        t = (v - v0) / (v1 - v0)
        a, b = uvs[top[which]][0], uvs[bot[which]][0]
        return a + (b - a) * t

    def place(u, v, values):
        t = (v - v0) / (v1 - v0)
        lo, hi = side(v, 0), side(v, 1)
        s_ = min(1.0, max(0.0, (u - lo) / (hi - lo)))
        left = values[top[0]] + (values[bot[0]] - values[top[0]]) * t
        right = values[top[1]] + (values[bot[1]] - values[top[1]]) * t
        return left + (right - left) * s_

    roles = [(i in (top[1], bot[1]), i in bot) for i in range(4)]
    out, need = [], 0
    origin = v0 // tile * tile          # the grid banded() cuts on
    edges = [v0] + list(range(origin + ((v0 - origin) // BAND_ROWS + 1) * BAND_ROWS, v1, BAND_ROWS)) + [v1]
    for start, edge in zip(edges, edges[1:]):
        ends = [(side(v, 0), side(v, 1)) for v in (start, edge)]
        lo, hi = int(np.floor(min(e[0] for e in ends))), int(np.ceil(max(e[1] for e in ends)))
        us = np.arange(max(lo, u_lo), min(hi, u_hi) + 1)
        rows = np.arange(start, edge + 1)
        # texels the slanted sides leave out are not the card's
        drawn = np.array([[side(v, 0) - 0.5 <= u <= side(v, 1) + 0.5 for u in us] for v in rows])
        cols = np.flatnonzero((opaque[start - v0:edge - v0 + 1, us - u_lo] & drawn).any(axis=0))
        if not len(cols):
            continue
        first, final = int(us[cols[0]]), int(us[cols[-1]])
        spots = []
        for right, below in roles:
            v = edge if below else start
            e = ends[1 if below else 0]
            u = min(e[1], max(final, e[0] + 1)) if right else max(e[0], min(first, e[1] - 1))
            spots.append((int(round(u)), v))
        need += (max(u for u, _v in spots) - min(u for u, _v in spots) + 4) // 4 * (edge - start + 1)
        piece = bytearray(raw)
        gp.write_uvs(piece, 0, "quad", spots)
        gp.write_vertices(piece, 0, "quad", [tuple(place(u, v, pos)) for u, v in spots])
        gp.write_colors(piece, 0, "quad", [tuple(place(u, v, col)) for u, v in spots])
        out.append(bytes(piece))
    if need > SLIM_SHARE * ((u_hi - u_lo + 4) // 4 * (v1 - v0 + 1)):
        return None
    return out


BAND_ROWS = 10      # texel rows per band: with its closing row, 11 - what areas' short holes allow


def banded(source, packets=None, tile=256, whole=(), height=BAND_ROWS):
    """`source` with each textured face in `packets` (all when None) cut
    along the picture's `height`-row grid (pictures are staged in cells of
    `tile` texels; faces in `whole` read a whole page), and each band's texels given a
    copy of their own in the body's staging VRAM, so no patch of its art is
    taller than `height` + 1 and every band can go into a different short
    hole. A triangle maps its texture affinely and a quad is cut as two
    triangles, and each band keeps its closing row, so the picture stays put
    to within a texel: a new corner where a cut crosses a face has its UV and
    position rounded to whole units, which shifts the pieces beside it by up
    to half a texel. The source must carry its art (vram). Returns (Source,
    faces cut)."""
    from dataclasses import replace
    from formats.models.obj_exchange import _body
    from psx import gpu_packet as gp
    if source.vram is None:
        return source, 0
    vram = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024).copy()
    used = sampled(source.model)
    bodies = [_faces_only(b) for b in smst_edit.bodies_of(source.model)]
    # 1. cut, remembering each piece's page and band
    plan, cut = [], 0
    for body in bodies:
        rows = []
        for kind, at, size in smst_edit.packet_slots(body):
            raw = body[at:at + size]
            if packets is not None and raw not in packets:
                rows.append((raw, None))
                continue
            cell = 256 if raw in whole else tile
            corners = gp.read_uvs(raw, 0, kind)
            left = min(u for u, _v in corners) // cell * cell
            origin = min(v for _u, v in corners) // cell * cell
            pieces = _bands(raw, kind, origin, height)
            cut += pieces is not None
            for piece in (pieces or [raw]):
                k = gp.read_uvs(piece, 0, "tri" if len(piece) == 36 else "quad")
                lo, hi = min(v for _u, v in k), max(v for _u, v in k)
                lo, hi = lo - origin, hi - origin
                band = lo // height if hi > lo or lo % height else max(lo - 1, 0) // height
                rows.append((piece, (gp.read_page(piece, 0, "tri" if len(piece) == 36 else "quad")[0],
                                     left, origin + band * height)))
        plan.append(rows)
    if not cut:
        return source, 0
    # 2. a copy of each (page, cell, band)'s texels, its closing row included, in staging
    boxes = {}
    for rows in plan:
        for piece, key in rows:
            if key is None:
                continue
            us = [u for u, _v in gp.read_uvs(piece, 0, "tri" if len(piece) == 36 else "quad")]
            a = boxes.setdefault(key, [255, 0])
            a[0], a[1] = min(a[0], min(us)), max(a[1], max(us))
    free_pages = [pg for pg in range(32) if pg not in (30, 31)
                  and not used[pg // 16 * 256:pg // 16 * 256 + 256, pg % 16 * 64:pg % 16 * 64 + 64].any()
                  and not vram[pg // 16 * 256:pg // 16 * 256 + 256, pg % 16 * 64:pg % 16 * 64 + 64].any()]
    shelf = height + 1
    cursor, moved = [0, 0, 0], {}            # free page index, halfword x, row
    for (page, left, top), (u0, u1) in sorted(boxes.items()):
        px, py = page % 16 * 64, page // 16 * 256
        h0, h1 = u0 // 4, u1 // 4
        width, height = h1 - h0 + 1, min(shelf, 256 - top)
        if cursor[1] + width > 64:
            cursor[1], cursor[2] = 0, cursor[2] + shelf
        if cursor[2] + shelf > 256:
            cursor[0], cursor[1], cursor[2] = cursor[0] + 1, 0, 0
        if cursor[0] >= len(free_pages):
            raise SwapError(_tr("No staging room to give each band its own copy."))
        dest = free_pages[cursor[0]]
        dx, dy = dest % 16 * 64 + cursor[1], dest // 16 * 256 + cursor[2]
        vram[dy:dy + height, dx:dx + width] = vram[py + top:py + top + height, px + h0:px + h0 + width]
        moved[(page, left, top)] = (dest, cursor[1] * 4 - h0 * 4, cursor[2] - top)
        cursor[1] += width
    out = []
    for body, rows in zip(bodies, plan):
        kept = []
        for piece, key in rows:
            if key is not None:
                dest, du, dv = moved[key]
                kind = "tri" if len(piece) == 36 else "quad"
                piece = bytearray(piece)
                gp.write_uvs(piece, 0, kind, [(u + du, v + dv) for u, v in gp.read_uvs(piece, 0, kind)])
                gp.write_page(piece, 0, kind, dest)
                piece = bytes(piece)
            kept.append(piece)
        out.append(_body(kept, body[:smst_edit.GROUP_HEADER]))
    return (replace(source, model=smst_edit.rebuild(None, out), vram=vram.astype("<u2").tobytes()), cut)


def _bands(raw, kind, origin=0, height=BAND_ROWS):
    """The pieces of one face cut on the band grid from row `origin` (each
    keeps its exact rows), or None if it lies within one band."""
    from formats.models.obj_exchange import ExchangeError, Face, _encode, _face
    face = _face(raw, kind, 0, "band")
    vs = [v for _u, v in face.uvs]
    lo, hi = min(vs), max(vs)
    cuts = list(range(origin + ((lo - origin) // height + 1) * height, hi, height))
    if not cuts:
        return None
    ring = [(np.array(p, float), np.array(uv, float), np.array(c if c is not None else (0, 0, 0), float))
            for p, uv, c in zip(face.vertices, face.uvs, face.colors)]
    # a quad as two triangles across its first and third corners, as the
    # viewer and the glTF export draw it
    tris = [ring] if kind == "tri" else [[ring[0], ring[1], ring[2]], [ring[0], ring[2], ring[3]]]
    edges = [lo] + cuts + [hi]
    pieces = []
    for tri in tris:
        for top, bottom in zip(edges, edges[1:]):
            poly = _clip_v(_clip_v(tri, top, True), bottom, False)
            if len(poly) < 3:
                continue
            corners = [(tuple(int(round(x)) for x in p), (int(round(uv[0])), int(round(uv[1]))), tuple(c))
                       for p, uv, c in poly]
            fans = [corners[:4]] + [[corners[0], corners[k], corners[k + 1]] for k in range(3, len(corners) - 1)]                 if len(corners) >= 4 else [corners]
            for part in fans:
                if len({p for p, _uv, _c in part}) < 3:
                    continue
                try:
                    pieces.append(_encode(Face(tuple(p for p, _uv, _c in part), tuple(uv for _p, uv, _c in part),
                                               tuple(c for _p, _uv, c in part), face.material), {}))
                except ExchangeError:
                    continue
    return pieces or None


def _clip_v(poly, edge, keep_below):
    """Sutherland-Hodgman: the part of `poly` at v >= edge (keep_below) or v <= edge."""
    def inside(pt):
        return pt[1][1] >= edge - 1e-9 if keep_below else pt[1][1] <= edge + 1e-9
    out = []
    for k, cur in enumerate(poly):
        prev = poly[k - 1]
        if inside(cur):
            if not inside(prev):
                out.append(_lerp(prev, cur, edge))
            out.append(cur)
        elif inside(prev):
            out.append(_lerp(prev, cur, edge))
    return out


def _lerp(a, b, edge):
    t = (edge - a[1][1]) / (b[1][1] - a[1][1])
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _on_shared_rig(target, source, plan, bodies, rows, target_model, shared):
    """`bodies` {source bone: body} moved so the body stands as modelled on
    the bone records `shared`, which another character uses too. Returns
    (bodies, the furthest a joint is from where the body wants it)."""
    own, _lift = bone_table(target.costume, rows, target_model, source, plan, bodies)
    here, there = absolute(own), absolute(shared)
    out, far = dict(bodies), 0.0
    for bone, choice in enumerate(plan.choices):
        if choice[0] != SOURCE:
            continue
        delta = tuple(int(a - b) for a, b in zip(here[bone], there[bone]))
        far = max(far, float(np.linalg.norm(delta)))
        if any(delta):
            out[choice[1]] = _shifted(bodies[choice[1]], delta)
    return out, far


def flattened(source, resident_vram):
    """`source` with every texel it reads in its own VRAM - reused resident
    art laid under its staged pictures - so it travels anywhere as one."""
    from dataclasses import replace
    if source.vram is None:
        return source
    return replace(source, vram=bytes(preview_vram(source, resident_vram)) if source.keep else source.vram,
                   keep=frozenset(), native=())


KNOWN_TARGETS = TABBY_TARGETS + TUXEDO_TARGETS

# Retail A0L builds both tuxedos on one bone table, so two bodies of different
# height (platform boots) cannot both stand on the ground. Its two builders
# hold the file number (38/39) in a register, and three instruction slots can
# be spared: the table becomes TABLES + (file - 38) * 256, in the room of a
# function at 0x80112660 that nothing on the disc calls or points at.
#   lbu v0,9(actor) / nop -> lui s1,hi / beq v0,zero / addu s2,zero,zero
#   lui v0 -> sll v0,file,8 / addiu s1,v0 -> addu s1,s1,v0 / the loads take lo
_TUX_SHARED, _TUX_TABLES, _TUX_STRIDE, _TUX_ROOM = 0x801178E0, 0x80112660, 256, 884
_TUX_BUILDERS = ((0x801093C4, 0x801093D0, 20, (0x801093F0, 0x80109400, 0x80109410)),
                 (0x801094F0, 0x801094FC, 19, (0x8010951C, 0x8010952C, 0x8010953C)))


def _tuxedo_code():
    """{offset in A0L.BIN: (retail word, word with a table per tuxedo)}."""
    def at_(address):
        return _overlay_at("A0L", address - game_build.US_OVERLAY_BASE)
    hi, lo = game_build.halves(game_build.here(_TUX_TABLES, "A0L") - 38 * _TUX_STRIDE)
    shared_hi, shared_lo = game_build.halves(game_build.here(_TUX_SHARED, "A0L"))
    out = {}
    for spare, load, register, reads in _TUX_BUILDERS:
        out[at_(spare)] = (0, 0x3C110000 | hi)
        out[at_(load)] = (0x3C020000 | shared_hi, register << 16 | 2 << 11 | 8 << 6)
        out[at_(load + 4)] = (0x24510000 | shared_lo & 0xFFFF, 17 << 21 | 2 << 16 | 17 << 11 | 0x21)
        for n, at in enumerate(map(at_, reads)):
            out[at] = (0x96220000 | 2 + n * 2, 0x96220000 | (lo + 2 + n * 2) & 0xFFFF)
    return out


def _tuxedo_state(a0l):
    """'retail', 'split' or None (code this does not know)."""
    words = {at: struct.unpack_from("<I", a0l, at)[0] for at in _tuxedo_code()}
    for n, state in enumerate(("retail", "split")):
        if all(words[at] == pair[n] for at, pair in _tuxedo_code().items()):
            return state
    return None


def _tuxedo_room():
    return _overlay_at("A0L", _TUX_TABLES - game_build.US_OVERLAY_BASE)


def table_at(target, overlay):
    """Offset of a target's bone records in its overlay as it is now."""
    if target in TUXEDO_TARGETS and _tuxedo_state(overlay) == "split":
        return _tuxedo_room() + (target.file_id - 38) * _TUX_STRIDE
    return target.table_at


def split_tuxedo_tables(a0l):
    """Give each tuxedo its own bone table, both starting as the shared one."""
    state = _tuxedo_state(a0l)
    if state == "split":
        return
    if state is None:
        raise SwapError(_tr("The outro's tuxedo code is not the retail one, so its two outfits cannot get a skeleton each."))
    for at, (_old, new) in _tuxedo_code().items():
        struct.pack_into("<I", a0l, at, new)
    target = TUXEDO_TARGETS[0]
    rows = bytes(a0l[target.table_at:target.table_at + target.bones * 8])
    for t in TUXEDO_TARGETS:
        at = table_at(t, a0l)
        a0l[at:at + len(rows)] = rows


def join_tuxedo_tables(a0l, retail):
    """The outro's code, table and spare function back as the retail disc has them."""
    for at in _tuxedo_code():
        a0l[at:at + 4] = retail[at:at + 4]
    room = _tuxedo_room()
    a0l[room:room + _TUX_ROOM] = retail[room:room + _TUX_ROOM]


def recoloured(source, change, bones=None, name=None):
    """A copy whose palettes go through `change` (rgb 0-255 -> rgb, None for
    as is), on the parts in `bones` (all when None). Each changed palette is
    written once, to a spot of the body's VRAM it never reads; the source
    must carry its art (flattened)."""
    from dataclasses import replace
    if source.vram is None:
        raise SwapError(_tr("Recolouring needs a body that carries its own art."))
    vram = bytearray(source.vram)
    used = sampled(source.model)
    new_of, spots = {}, []
    hw = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024)
    for y in range(511, 255, -1):
        for x in range(0, 1024, 16):
            if not used[y, x:x + 16].any() and not hw[y, x:x + 16].any():
                spots.append((x, y))
    out = []
    for g, body in enumerate(smst_edit.bodies_of(source.model)):
        body = bytearray(_faces_only(body))
        if bones is None or g in bones:
            for _kind, at, _size in smst_edit.packet_slots(bytes(body)):
                ind = at + 3
                word = struct.unpack_from("<H", body, ind + texture_migrate.CLUT_WORD)[0]
                clut = texture_migrate._clut_address(word)
                if clut not in new_of:
                    words = struct.unpack_from("<16H", source.vram, clut)
                    changed = []
                    for w in words:
                        rgb = change(((w & 31) * 255 // 31, (w >> 5 & 31) * 255 // 31, (w >> 10 & 31) * 255 // 31)) \
                            if w else None
                        if rgb is None:
                            changed.append(w)
                            continue
                        r, g_, b = (min(31, max(0, int(round(c * 31 / 255)))) for c in rgb)
                        changed.append(((r | g_ << 5 | b << 10) or 0x8000) | (w & 0x8000))
                    if changed == list(words):
                        new_of[clut] = clut
                    else:
                        if not spots:
                            raise SwapError(_tr("No room for another palette."))
                        x, y = spots.pop(0)
                        address = y * psx_vram.VRAM_STRIDE + x * 2
                        struct.pack_into("<16H", vram, address, *changed)
                        new_of[clut] = address
                if new_of[clut] != clut:
                    struct.pack_into("<H", body, ind + texture_migrate.CLUT_WORD,
                                     texture_migrate._clut_word(new_of[clut], word))
        out.append(bytes(body))
    return replace(source, name=name or source.name + " (recoloured)", model=smst_edit.rebuild(None, out),
                   vram=bytes(vram), keep=frozenset(), native=())


def head_swap(source, group):
    """`source` wearing its group `group` (a spare head) as its head."""
    from dataclasses import replace
    bodies = smst_edit.bodies_of(source.model)
    if not 0 <= group < len(bodies):
        raise SwapError(_tr('{0} has no group {1}').format(source.name, group))
    bodies = list(bodies)
    bodies[1] = bodies[group]
    return replace(source, model=smst_edit.rebuild(None, [_faces_only(b) for b in bodies]))


def _chunk_index(chunks, chunk, file_id):
    for n, (fid, _off) in enumerate(chunks[chunk]["sdat_pointers"]):
        if fid == file_id:
            return n
    raise SwapError(_tr('chunk 0x{0:X} has no file {1}').format(chunk, file_id))


def _stone_curve(normal, stone, vram):
    """How a colour turns to stone, learned from a character's own two
    models (same faces, different texture): matching texels of the pair,
    binned by brightness -> the median stone colour per bin."""
    from formats.animation import uv_anim
    from formats.models.gltf_export import palette
    pairs = []
    pages = {}
    for (a, ua), (b, ub) in zip(texture_migrate._packets(normal), texture_migrate._packets(stone)):
        pa, pb = normal[a + 11] & 31, stone[b + 11] & 31
        ca = texture_migrate._clut_address(struct.unpack_from("<H", normal, a + 7)[0])
        cb = texture_migrate._clut_address(struct.unpack_from("<H", stone, b + 7)[0])
        for page in (pa, pb):
            if page not in pages:
                pages[page] = uv_anim.page_texels(vram, page)
        ra, rb = palette(vram, ca), palette(vram, cb)
        cn = [(normal[a + ou], normal[a + ov]) for ou, ov in ua]
        cs_ = [(stone[b + ou], stone[b + ov]) for ou, ov in ub]
        for w in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1 / 3, 1 / 3, 1 / 3), (.5, .25, .25), (.25, .5, .25), (.25, .25, .5)):
            un = [sum(wi * c[i] for wi, c in zip(w, cn[:3])) for i in (0, 1)]
            us = [sum(wi * c[i] for wi, c in zip(w, cs_[:3])) for i in (0, 1)]
            ia = pages[pa][int(un[1]) % 256, int(un[0]) % 256]
            ib = pages[pb][int(us[1]) % 256, int(us[0]) % 256]
            if ra[ia][3] and rb[ib][3]:
                pairs.append((ra[ia][:3], rb[ib][:3]))
    if not pairs:
        raise SwapError(_tr("No texels to learn the stone colours from."))
    src = np.array([p[0] for p in pairs], float)
    dst = np.array([p[1] for p in pairs], float)
    lum = src @ np.array([0.299, 0.587, 0.114])
    bins = np.linspace(0, 255, 17)
    table = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        inside = (lum >= lo) & (lum <= hi)
        table.append(np.median(dst[inside], axis=0) if inside.any() else None)
    known = [i for i, t in enumerate(table) if t is not None]
    centres = (bins[:-1] + bins[1:]) / 2
    stone_of = np.array([np.interp(centres, centres[known], [table[i][c] for i in known]) for c in range(3)]).T

    def curve(rgb):
        l = float(np.dot(rgb, [0.299, 0.587, 0.114]))
        return tuple(float(np.interp(l, centres, stone_of[:, c])) for c in range(3))
    return curve


def _stone_palette(vram, address, curve):
    words = bytearray(vram[address:address + 32])
    out = bytearray(32)
    for i in range(16):
        w = struct.unpack_from("<H", words, i * 2)[0]
        if w == 0:
            continue
        r, g, b = (w & 31) * 8, (w >> 5 & 31) * 8, (w >> 10 & 31) * 8
        sr, sg, sb = (min(31, max(0, int(round(v / 8)))) for v in curve((r, g, b)))
        struct.pack_into("<H", out, i * 2, (sr | sg << 5 | sb << 10 | (w & 0x8000)) or 0x8000)
    return bytes(out)


def prepare_npcs(exe_path, dat_path, idx_path, img_path, overlays, source, targets=TABBY_TARGETS,
                 state_paths=(), progress=print, originals=None):
    """A body (normally Tomba) on every target model: composite SMST in its
    area's SDAT, its bone table in the overlay set to the body's lengths,
    its art copied into that area's own IMG chunk - over the replaced
    characters' art first - and, for a petrified target, stone palettes
    learned from the character's own normal/petrified pair (the retail
    one, given `originals`, so a second install learns from Tabby again).

    `source` is one Source for every target in `targets`, or {NpcTarget:
    Source} - a body per target, all of an area placed in one pass so the
    art of every replaced model there is free at once. `overlays` is {file
    name: path}. Nothing is written; see commit()."""
    from formats.archive import repacker
    from formats.images import img_writer
    from formats.models.obj_exchange import _body
    from psx import state_vram, vram_map
    bodies_for = dict(source) if isinstance(source, dict) else {t: source for t in targets}
    cut = {id(src): in_bands(src) for src in bodies_for.values()}
    bodies_for = {t: cut[id(src)] for t, src in bodies_for.items()}
    targets = list(bodies_for)
    paths = [Path(x) for x in (dat_path, idx_path, img_path)] + [Path(overlays[t.overlay]) for t in targets]
    paths = list(dict.fromkeys(paths))
    read = {x: x.read_bytes() for x in paths}
    dat, idx, img = (read[Path(x)] for x in (dat_path, idx_path, img_path))
    chunks = repacker.parse_idx_bytes(idx)
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    reader = _vram_reader(idx, img)
    art_of = {}
    resident_now = None
    for src in bodies_for.values():
        if id(src) in art_of:
            continue
        if src.vram is None:
            art_of[id(src)] = bytes(vram_map.loaded_vram(shards, reader, src.chunk))
        elif src.keep:
            # faces reusing resident art read it here too: lay it under the staging
            if resident_now is None:
                resident_now = bytes(vram_map.loaded_vram(shards, reader, SYSTEM_CHUNK))
            art_of[id(src)] = bytes(preview_vram(src, resident_now))
        else:
            art_of[id(src)] = bytes(src.vram)
    lines = []
    new_dat = bytearray(dat)
    edit_chunks = repacker.parse_idx_bytes(idx)
    files = {}
    chunk_paint = {}
    overlay_bytes = {t.overlay: bytearray(read[Path(overlays[t.overlay])]) for t in targets}
    before_tables = {name: bytes(data) for name, data in overlay_bytes.items()}

    def model_of(chunk, fid):
        return _trim(_chunk_file(dat, chunks, chunk, fid))

    for chunk in sorted({t.chunk for t in targets}):
        group = [t for t in targets if t.chunk == chunk]
        sources = list({id(bodies_for[t]): bodies_for[t] for t in group}.values())
        progress(_tr('Placing {0} in chunk 0x{1:X}…').format(', '.join(s.name for s in sources), chunk))
        area_before = bytes(vram_map.loaded_vram(shards, reader, chunk))
        area_hw = np.frombuffer(area_before, "<u2").reshape(512, 1024)
        # the body per target (a target may wear a spare head); each source's art packed once
        plans = {t: default_plan(bodies_for[t], t.costume) for t in group}
        per_target = {}
        for t in group:
            src = bodies_for[t]
            body = head_swap(src, t.head_group) if t.head_group is not None else src
            per_target[t] = source_bodies(body, plans[t])[0]
        # each character's own bone records; ones that share a table keep one
        # set of lengths: the first body's, or - when one of them is left
        # alone - the table as it is
        shared_rows, off = {}, {}
        if any(t in TUXEDO_TARGETS for t in group):
            split_tuxedo_tables(overlay_bytes[TUXEDO_TARGETS[0].overlay])
        for t in group:
            now = overlay_bytes[t.overlay]
            key = (t.overlay, table_at(t, now))
            rows = [tuple(r) for r in skeleton_tree.read_table(before_tables[t.overlay], table_at(t, before_tables[t.overlay]), t.bones)]
            family = [x for x in KNOWN_TARGETS if (x.overlay, table_at(x, now)) == key]
            model = model_of(chunk, t.file_id)
            if key not in shared_rows:
                shared_rows[key] = (rows if any(x not in targets for x in family) else
                                    bone_table(t.costume, rows, model, bodies_for[t], plans[t], per_target[t])[0])
            per_target[t], off[t] = _on_shared_rig(t, bodies_for[t], plans[t], per_target[t], rows, model,
                                                   shared_rows[key])
        work = []           # per body: dict(src, name, vram, order, live, halves, packed, reused)
        for src in sources:
            order = list(dict.fromkeys(b for t in group if bodies_for[t] is src for b in per_target[t].values()))
            # a face whose texels and palette are still exactly where it reads
            # them, in this area's VRAM, keeps reading them: nothing to copy
            src_hw = np.frombuffer(art_of[id(src)], "<u2").reshape(512, 1024)
            live = set()
            for body in order:
                for _k, at, size in smst_edit.packet_slots(body):
                    pkt = body[at:at + size]
                    cells = sampled(smst_edit.rebuild(None, [_body([pkt], bytes(16))]))
                    if (src_hw[cells] == area_hw[cells]).all():
                        live.add(pkt)
            halves = {body: _split(body, live) for body in order}
            work.append(dict(src=src, name=src.name, vram=art_of[id(src)], order=order, live=live, halves=halves,
                             packed=smst_edit.rebuild(None, [halves[b][1] for b in order]),
                             reused=smst_edit.rebuild(None, [halves[b][0] for b in order])))
        # where it may go: the replaced models' own art, then what this area leaves free
        replaced = vram_map.empty_map()
        for t in group:
            sampled(model_of(chunk, t.file_id), replaced)
        if originals is not None:
            # art of characters replaced earlier: still loaded, no longer drawn
            for t in KNOWN_TARGETS:
                if t.chunk == chunk:
                    sampled(originals.model(chunk, t.file_id), replaced)
            # and whatever earlier installs painted, margins included
            replaced |= area_hw != np.frombuffer(originals.area_vram(chunk), "<u2").reshape(512, 1024)
        kept = vram_map.empty_map()
        stays = vram_map.empty_map()        # art nothing animates: characters and costumes
        keepers = []
        c = chunks[chunk]
        ptrs = c["sdat_pointers"]
        for k, (fid, start) in enumerate(ptrs):
            if any(t.file_id == fid for t in group):
                continue
            stop = ptrs[k + 1][1] if k + 1 < len(ptrs) else c["dat_end"] - c["dat_start"]
            data = bytes(dat[c["dat_start"] + start:c["dat_start"] + stop])
            if _is_smst(data):
                try:
                    keepers.append((_tr('chunk 0x{0:X} file {1}').format(chunk, fid), _trim(data)))
                    if any((t.chunk, t.file_id) == (chunk, fid) for t in KNOWN_TARGETS):
                        sampled(keepers[-1][1], stays)
                except Exception:
                    pass
        trail = chunks[SYSTEM_CHUNK]["trail_ranges"]
        for s_, e_ in trail[:len(COSTUMES)]:
            keepers.append(("costume", bytes(dat[s_:e_])))
            sampled(keepers[-1][1], stays)
        for address in PANTS_CLUTS:         # the game uploads these itself
            x, y = psx_vram.clut_address_xy(address)
            stays[y, x:x + 16] = False
        for w in work:
            if w["live"]:
                keepers.append((_tr('{0} (art still in place)').format(w['name']), w["reused"]))
        for _n, blob in keepers:
            try:
                sampled(blob, kept)
            except Exception:
                pass
        occupied = None
        for path in state_paths:
            seen = state_vram.read(path, reader(SYSTEM_CHUNK))
            if chunk in state_vram.resident_areas(seen, shards, reader):
                here = state_vram.runtime_only(seen, shards, [chunk])
                occupied = here if occupied is None else occupied | here
        # only what loads beside this area can clash: the resident chunks
        claims_other = vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT)
        # over the replaced art first: it is inside the chunk's own shards, so
        # painting it costs nothing; free space means new shards, and the IMG
        # chunk is read only up to img_writer.MAX_CHUNK
        own = replaced & vram_map.claims_of(shards, [chunk]) & ~claims_other & ~kept & ~vram_map.display_map()
        space = (own | vram_map.free_for(shards, [chunk], occupied)) & ~kept & ~vram_map.display_map()
        if occupied is not None:
            own &= ~occupied
            space &= ~occupied
        # every body's patches in one biggest-first queue, split where a patch
        # is too tall or wide for the holes left; identical art stored once
        blobs = [w["packed"] for w in work]
        same = dict(pages=vram_map.USABLE_PAGES, vrams=[w["vram"] for w in work], area=area_before,
                    stays=stays, replaced=own)
        try:
            found_all = texture_migrate.plan_many(blobs, own, **same)
        except texture_migrate.MigrationError:
            try:
                # whatever fits in the replaced art still goes there: free space
                # means new shards, and the chunk is read only up to MAX_CHUNK
                found_all = texture_migrate.plan_many(blobs, space, prefer=own, **same)
            except texture_migrate.MigrationError as error:
                raise NoRoom(_tr('{0}: the art does not fit in chunk 0x{1:X} ({2} halfwords of the replaced art, {3} in all): {4}').format(', '.join(w['name'] for w in work), chunk, int(own.sum()), int(space.sum()), error)) from error
        additions, taken = [], vram_map.empty_map()
        for w, found in zip(work, found_all):
            w["found"] = found
            w["moved"] = texture_migrate.retarget(w["packed"], found)
            additions += texture_migrate.shards_for(found, w["vram"])
            for m in found.moves:
                x, y, wd, h = m.dest_rect
                taken[y:y + h, x:x + wd] = True
            for new in found.cluts.values():
                x, y = psx_vram.clut_address_xy(new)
                taken[y, x:x + 16] = True
            w["renamed"] = {body: _joined(w["halves"][body][0], smst_edit.bodies_of(w["moved"])[n])
                            for n, body in enumerate(w["order"])}
        # stone palettes for a petrified target, beside the rest
        stone_cluts = {}
        for t in group:
            if t.stone_of is None:
                continue
            if originals is not None:
                curve = _stone_curve(originals.model(chunk, t.stone_of), originals.model(chunk, t.file_id),
                                     originals.area_vram(chunk))
            else:
                curve = _stone_curve(model_of(chunk, t.stone_of), model_of(chunk, t.file_id), area_before)
            after = texture_migrate.patch(area_before, additions)
            w = next(w for w in work if w["src"] is bodies_for[t])
            used = sorted({texture_migrate._clut_address(struct.unpack_from("<H", blob, i + 7)[0])
                           for blob in (w["moved"], w["reused"]) for i, _u in texture_migrate._packets(blob)}
                          - set(stone_cluts))
            free16 = vram_map.free_rects(own & ~taken, 16, 1, pages=vram_map.USABLE_PAGES,
                                         limit=len(used), align=16)
            if len(free16) < len(used):
                free16 += vram_map.free_rects(space & ~taken & ~own, 16, 1, pages=vram_map.USABLE_PAGES,
                                              limit=len(used) - len(free16), align=16)
            if len(free16) < len(used):
                raise SwapError(_tr('No room for {0} stone palettes in chunk 0x{1:X}.').format(len(used), chunk))
            for address, (x, y, _pg) in zip(used, free16):
                taken[y, x:x + 16] = True
                stone_cluts[address] = x * 2 + y * psx_vram.VRAM_STRIDE
                additions.append((x, y, 16, 1, _stone_palette(after, address, curve)))
        blanks = []
        if originals is not None:
            # art an earlier install left that nothing draws now: blank packs
            # to almost nothing, and the chunk is read only up to MAX_CHUNK
            retail_hw = np.frombuffer(originals.area_vram(chunk), "<u2").reshape(512, 1024)
            left = own & ~taken & (area_hw != 0) & (area_hw != retail_hw)
            blanks = _runs(left, bytes(1 << 20))
        area_after = texture_migrate.patch(area_before, blanks + additions)
        for w in work:
            bad = texture_migrate.same_picture(w["packed"], w["moved"], w["vram"], bytes(area_after))
            if bad:
                raise SwapError(_tr('{0} texel reads of {1} would change in chunk 0x{2:X}.').format(len(bad), w['name'], chunk))
        for name, blob in keepers:
            try:
                _n, bad = texture_migrate.verify(blob, blob, area_before, bytes(area_after))
            except Exception:
                continue
            if bad:
                raise SwapError(_tr('{0} would lose {1} texels in chunk 0x{2:X}.').format(name, len(bad), chunk))
        # pixels over art the chunk already uploads cost nothing extra; the rest
        # are new uploads, a sector each at least, so near ones go together
        claimed = vram_map.claims_of(shards, [chunk])
        inside = [a for a in additions if claimed[a[1]:a[1] + a[3], a[0]:a[0] + a[2]].all()]
        fresh = _gathered([a for a in additions if not any(a is b for b in inside)], bytes(area_after),
                          claims_other | vram_map.display_map())
        chunk_paint[chunk] = blanks + inside, fresh
        for t in group:
            src = bodies_for[t]
            w = next(w for w in work if w["src"] is src)
            target_model = model_of(chunk, t.file_id)
            mine = {b: w["renamed"][body] for b, body in per_target[t].items()}
            if t.stone_of is not None:
                mine = {b: _restone(body, stone_cluts) for b, body in mine.items()}
            model = compose(t.costume, target_model, plans[t], mine)
            at = table_at(t, overlay_bytes[t.overlay])
            new_rows = shared_rows[(t.overlay, at)]
            overlay_bytes[t.overlay][at:at + len(new_rows) * 8] = pack_table(new_rows)
            k = _chunk_index(edit_chunks, chunk, t.file_id)
            new_dat = repacker._apply_single_replacement(new_dat, edit_chunks, chunk, k, model)
            files[t.name] = model
            grown = edit_chunks[chunk]["dat_end"] - edit_chunks[chunk]["dat_start"]
            if grown > 0x73000:
                raise SwapError(_tr('Chunk 0x{0:X} would outgrow the area buffer.').format(chunk))
            lines.append(_tr('{0} <- {1}: {2} bytes').format(t.name, src.name, len(model))
                         + (_tr(', moved onto the skeleton it shares (joints up to {0:.0f} units off its own)').format(off[t])
                            if off[t] else "")
                         + (_tr(", stone palettes learned from the petrified original") if t.stone_of is not None else "") + ".")
        for w in work:
            lines.append(_tr('chunk 0x{0:X}, {1}: {2} face(s) read art still in place, {3} texture patch(es), {4} palette(s).').format(chunk, w['name'], len(w['live']) + sum(len(m.packets) for m in w['found'].moves if m.reuse), sum(1 for m in w['found'].moves if not m.reuse), len(w['found'].cluts) - len(w['found'].reused)))
        if stone_cluts:
            lines.append(_tr('chunk 0x{0:X}: {1} stone palette(s).').format(chunk, len(stone_cluts)))
    new_idx = repacker._idx_bytes_from_chunks(edit_chunks, idx)
    try:
        new_idx, new_img = _paint_chunks(new_idx, img, chunk_paint, lines)
    except img_writer.IMGWriteError as error:
        raise NoRoom(str(error)) from error
    out = {Path(dat_path): bytes(new_dat), Path(idx_path): new_idx, Path(img_path): new_img}
    for t in targets:
        out[Path(overlays[t.overlay])] = bytes(overlay_bytes[t.overlay])
    return Prepared(out, read, "\n".join(lines), files, {})


GATHER_WASTE = 600      # halfwords already right that one upload may carry to save another


def _gathered(rects, vram, barred):
    """`rects` as fewer uploads: ones that lie close become the box round
    both, filled from `vram` (what must be there in the end), as long as the
    box keeps off the `barred` cells other chunks own."""
    hw = np.frombuffer(bytes(vram), "<u2").reshape(512, 1024)
    boxes = [(x, y, x + w, y + h) for x, y, w, h, _p in rects]

    def joined(a, b):
        x0, y0, x1, y1 = min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
        if (x1 - x0) * (y1 - y0) % 2:           # an upload is an even number of halfwords
            x0, x1 = (x0, x1 + 1) if x1 < 1024 else (x0 - 1, x1)
        return None if barred[y0:y1, x0:x1].any() else (x0, y0, x1, y1)

    def size(b):
        return (b[2] - b[0]) * (b[3] - b[1])
    while True:
        best = None
        for i, a in enumerate(boxes):
            for j in range(i):
                box = joined(a, boxes[j])
                if box is None:
                    continue
                waste = size(box) - size(a) - size(boxes[j])
                if waste <= GATHER_WASTE and (best is None or waste < best[0]):
                    best = waste, i, j, box
        if best is None:
            break
        _waste, i, j, box = best
        boxes = [b for k, b in enumerate(boxes) if k not in (i, j)] + [box]
    return [(x0, y0, x1 - x0, y1 - y0, hw[y0:y1, x0:x1].tobytes()) for x0, y0, x1, y1 in boxes]


def _paint_chunks(idx, img, chunk_paint, lines):
    """(IDX, IMG) with each chunk's (pixels over art it already has, new
    rectangles) painted in. Only the new ones are joined up: they may need
    shards of their own, which must be an even number of halfwords."""
    from formats.images import img_writer
    painted = {}
    for chunk, (over, additions) in chunk_paint.items():
        if not over and not additions:
            continue
        pixels = over + img_writer.merged(additions)
        start, end = struct.unpack_from("<II", idx, chunk * 0x800)
        try:
            painted[chunk] = img_writer.paint(img[start:end], pixels)
        except img_writer.IMGWriteError:
            # a chunk near the limit: the tighter compressor makes the room
            painted[chunk] = img_writer.paint(img_writer.recompressed(img[start:end]), pixels)
            lines.append(_tr('chunk 0x{0:X}: recompressed to stay within what the game reads.').format(chunk))
    if not painted:
        return idx, img
    with TemporaryDirectory(prefix="tomba-npc-img-") as folder:
        folder = Path(folder)
        a, b, c, e = (folder / n for n in ("in.IDX", "in.IMG", "out.IDX", "out.IMG"))
        a.write_bytes(idx)
        b.write_bytes(img)
        img_writer.rebuild(a, b, painted, c, e)
        idx, img = c.read_bytes(), e.read_bytes()
    errors = img_writer.check(idx, img)
    if errors:
        raise SwapError("\n".join(errors))
    return idx, img


def restore_npcs(dat_path, idx_path, img_path, overlays, originals, targets=TABBY_TARGETS, progress=print):
    """Every target back as the retail disc has it: its file, its bone table
    and its texels where they were in its area's IMG chunk. Other models of
    the area must still draw the same. Nothing is written; see commit()."""
    from formats.archive import repacker
    from psx import vram_map
    paths = [Path(x) for x in (dat_path, idx_path, img_path)] + [Path(overlays[t.overlay]) for t in targets]
    paths = list(dict.fromkeys(paths))
    read = {x: x.read_bytes() for x in paths}
    dat, idx, img = (read[Path(x)] for x in (dat_path, idx_path, img_path))
    chunks = repacker.parse_idx_bytes(idx)
    retail_chunks = repacker.parse_idx_bytes(originals.idx)
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    reader = _vram_reader(idx, img)
    resident_cells = vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT)
    new_dat = bytearray(dat)
    edit_chunks = repacker.parse_idx_bytes(idx)
    overlay_bytes = {t.overlay: bytearray(read[Path(overlays[t.overlay])]) for t in targets}
    chunk_paint, lines = {}, []
    for chunk in sorted({t.chunk for t in targets}):
        group = [t for t in targets if t.chunk == chunk]
        progress(_tr('Putting back chunk 0x{0:X}…').format(chunk))
        before = bytes(vram_map.loaded_vram(shards, reader, chunk))
        retail = originals.area_vram(chunk)
        cells = vram_map.empty_map()
        for t in group:
            sampled(originals.model(chunk, t.file_id), cells)
        differ = cells & (np.frombuffer(retail, "<u2").reshape(512, 1024)
                          != np.frombuffer(before, "<u2").reshape(512, 1024))
        if (differ & resident_cells).any():
            raise SwapError(_tr('{0} reads resident art that has changed since the retail disc. Put the costumes back first.').format(group[0].name))
        additions = _runs(differ, retail)
        after = texture_migrate.patch(before, additions)
        c = chunks[chunk]
        ptrs = c["sdat_pointers"]
        for k, (fid, off) in enumerate(ptrs):
            if any(t.file_id == fid for t in group):
                continue
            stop = ptrs[k + 1][1] if k + 1 < len(ptrs) else c["dat_end"] - c["dat_start"]
            data = bytes(dat[c["dat_start"] + off:c["dat_start"] + stop])
            if not _is_smst(data):
                continue
            try:
                _n, bad = texture_migrate.verify(_trim(data), _trim(data), before, bytes(after))
            except Exception:
                continue
            if bad:
                raise SwapError(_tr('chunk 0x{0:X} file {1} would lose {2} texels it draws.').format(chunk, fid, len(bad)))
        chunk_paint[chunk] = additions, []
        for t in group:
            entry = _chunk_file(originals.dat, retail_chunks, chunk, t.file_id)
            k = _chunk_index(edit_chunks, chunk, t.file_id)
            new_dat = repacker._apply_single_replacement(new_dat, edit_chunks, chunk, k, entry)
            at, size = table_at(t, overlay_bytes[t.overlay]), t.bones * 8
            overlay_bytes[t.overlay][at:at + size] = originals.overlay(t.overlay)[t.table_at:t.table_at + size]
            lines.append(_tr('{0}: back as the retail disc has her.').format(t.name))
        if all(t in group for t in TUXEDO_TARGETS):
            name = TUXEDO_TARGETS[0].overlay
            if _tuxedo_state(overlay_bytes[name]) == "split":
                join_tuxedo_tables(overlay_bytes[name], originals.overlay(name))
                at, size = TUXEDO_TARGETS[0].table_at, TUXEDO_TARGETS[0].bones * 8
                overlay_bytes[name][at:at + size] = originals.overlay(name)[at:at + size]
        lines.append(_tr('chunk 0x{0:X}: {1} halfwords repainted.').format(chunk, int(differ.sum())))
    new_idx = repacker._idx_bytes_from_chunks(edit_chunks, idx)
    new_idx, new_img = _paint_chunks(new_idx, img, chunk_paint, lines)
    out = {Path(dat_path): bytes(new_dat), Path(idx_path): new_idx, Path(img_path): new_img}
    for t in targets:
        out[Path(overlays[t.overlay])] = bytes(overlay_bytes[t.overlay])
    return Prepared(out, read, "\n".join(lines), {t.name: _trim(_chunk_file(originals.dat, retail_chunks,
                                                                          t.chunk, t.file_id)) for t in targets}, {})


def _restone(body, cluts):
    out = bytearray(body)
    for _kind, at, _size in smst_edit.packet_slots(body):
        ind = at + 3
        word = struct.unpack_from("<H", out, ind + texture_migrate.CLUT_WORD)[0]
        new = cluts.get(texture_migrate._clut_address(word))
        if new is not None:
            struct.pack_into("<H", out, ind + texture_migrate.CLUT_WORD, texture_migrate._clut_word(new, word))
    return bytes(out)


# --- a dress that follows the pants -------------------------------------

def dress_palette(source, vram=None):
    """The palette most of the body's pelvis faces read - a skirt or dress."""
    from collections import Counter
    bodies = smst_edit.bodies_of(source.model)
    if len(bodies) <= 8:
        return None
    one = smst_edit.rebuild(None, [_faces_only(bodies[8])])
    found = Counter(texture_migrate._clut_address(struct.unpack_from("<H", one, i + 7)[0])
                    for i, _u in texture_migrate._packets(one))
    return found.most_common(1)[0][0] if found else None


def _hsv(rgb):
    import colorsys
    return colorsys.rgb_to_hsv(*(c / 255 for c in rgb))


def _words_rgb(words):
    return [((w & 31) * 8, (w >> 5 & 31) * 8, (w >> 10 & 31) * 8) for w in words]


def pants_ramps(exe):
    """Tomba's shorts colours per pants item: slot 0 entries 0-5, dark to light."""
    out = []
    for table in PANTS_TABLES:
        words = struct.unpack_from("<16H", exe, exe_at(table[0]))
        out.append(_words_rgb(words[:6]))
    return out


def dress_versions(exe, words, colours=None):
    """({pants: 16 palette words}, pants keeping its own or None): the
    coloured entries of `words` re-coloured onto each pants item's ramp by
    brightness (greys and whites kept); the pants nearest the dress's own hue
    keeps it as it is. `colours` {pants: rgb} picks an item's colour by hand:
    each coloured entry takes its hue, its saturation and brightness scaled
    so the dress's middle tone lands on it."""
    out, own = _dress_versions(exe, words)
    picked = {k: v for k, v in (colours or {}).items() if v is not None}
    if not picked:
        return out, own
    import colorsys
    colours_ = _words_rgb(words)
    coloured = [i for i, (c, w) in enumerate(zip(colours_, words)) if w and _hsv(c)[1] > 0.35]
    hsv = {i: _hsv(colours_[i]) for i in coloured}
    mid_s = float(np.median([hsv[i][1] for i in coloured]))
    mid_v = float(np.median([hsv[i][2] for i in coloured]))
    for k, rgb in picked.items():
        th, ts, tv = _hsv(rgb)
        version = list(words)
        for i in coloured:
            _h, s, v = hsv[i]
            r, g, b = colorsys.hsv_to_rgb(th, min(1.0, s * ts / max(mid_s, 1e-6)),
                                          min(1.0, v * tv / max(mid_v, 1e-6)))
            r, g, b = (min(31, int(round(c * 31))) for c in (r, g, b))
            version[i] = ((r | g << 5 | b << 10) or 0x8000) | (words[i] & 0x8000)
        out[k] = version
    return out, (None if own in picked else own)


def _dress_versions(exe, words):
    colours = _words_rgb(words)
    coloured = [i for i, (c, w) in enumerate(zip(colours, words)) if w and _hsv(c)[1] > 0.35]
    if not coloured:
        raise SwapError(_tr("That palette has no coloured entries to follow the pants."))
    hue = float(np.median([_hsv(colours[i])[0] for i in coloured]))
    ramps = pants_ramps(exe)
    ramp_hue = [float(np.median([_hsv(c)[0] for c in r if _hsv(c)[1] > 0.3])) for r in ramps]
    own = min(range(len(ramps)), key=lambda k: min(abs(ramp_hue[k] - hue), 1 - abs(ramp_hue[k] - hue)))
    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]   # noqa: E731
    lo = min(lum(colours[i]) for i in coloured)
    hi = max(lum(colours[i]) for i in coloured)
    out = {}
    for k, ramp in enumerate(ramps):
        if k == own:
            out[k] = list(words)
            continue
        ramp = sorted(ramp, key=lum)
        version = list(words)
        for i in coloured:
            t = (lum(colours[i]) - lo) / max(hi - lo, 1e-6) * (len(ramp) - 1)
            a, b = ramp[int(np.floor(t))], ramp[min(int(np.floor(t)) + 1, len(ramp) - 1)]
            f = t - np.floor(t)
            r, g, bb = (int(round((a[j] * (1 - f) + b[j] * f) / 8)) for j in range(3))
            version[i] = ((min(r, 31) | min(g, 31) << 5 | min(bb, 31) << 10) or 0x8000) | (words[i] & 0x8000)
        out[k] = version
    return out, own
