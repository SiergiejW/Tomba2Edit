"""Fitting a body from a Blender or OBJ file to a skeleton of the game."""

from pathlib import Path
import re
import struct

import numpy as np

from formats.models import smst_edit
from game.characters.band_cuts import _bary, _shape, _uv_faces, slimmed
from game.characters.body_parts import (
    _children,
    _crop_materials,
    _faces_only,
    _from_crop,
    _vram_reader,
    sampled,
)
from game.characters.costumes import NoRoom, Skeleton, Source, SwapError
from game.levels import texture_migrate
from gui.i18n import tr as _tr
from psx import vram as psx_vram

# --- bodies to and from Blender ---------------------------------------
#
# A whole body is one file, standing at rest on its skeleton, with one object per part, named
# part_NN. On import a face goes to the bone its object names, or else to the nearest bone of the
# chosen skeleton. Each part is then made relative to its joint again.

PART_NAME = re.compile(r"part[ _\-]?0*(\d+)", re.I)

# A whole object this far (median, game units) from the rig's own body is
# reported: the squirrel suit arrived 368 units to one side.
FAR_OBJECT = 120


def _joints(bones):
    from formats.animation import game_rest

    return game_rest.joints(bones)  # the faces' (viewer) axes


def export_body(path, source, vram):
    """OBJ + MTL + page PNGs of `source` standing on its own bones."""
    from formats.blender.obj_exchange import Face, records, write_obj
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
            faces.append(
                Face(
                    tuple((x + dx, y + dy, z + dz) for x, y, z in f.vertices),
                    f.uvs,
                    f.colors,
                    f.material,
                    label,
                )
            )
    if not faces:
        raise SwapError(_tr("This body has no faces to export."))
    return write_obj(path, faces, vram)


def read_body(path, pictures=()):
    """(faces in game units, obj_textures.Source) of an OBJ, glTF or
    .blend (exported through Blender, see formats/blender/blend_export, which
    looks in `pictures` for textures the .blend does not have packed)."""
    from dataclasses import replace
    from formats.blender import obj_exchange, obj_textures

    path = Path(path)
    if path.suffix.lower() == ".blend":
        from formats.blender.blend_export import blend_to_glb

        path = blend_to_glb(path, pictures=pictures)
    else:
        from formats.blender.foreign import as_native

        path = as_native(path)
    raw = lambda rgb: rgb  # noqa: E731 - shaded per face below
    linear = path.suffix.lower() in (".glb", ".gltf")
    spans = {}
    if linear:
        from formats.blender import gltf_import

        spans = gltf_import.uv_spans(path)
        faces = gltf_import.read_gltf(path, colors=raw, spans=spans)
        faces = [
            replace(f, vertices=tuple(tuple(v * obj_exchange.SCALE for v in p) for p in f.vertices))
            for f in faces
        ]
    else:
        faces = obj_exchange.read_obj(path, raw_positions=True, colors=raw)
    # As in the geometry import dialog: this tool's T2 materials use n/15 shades, and all others are
    # read as from a PS1 tool, where white is unshaded.
    scales = {own: obj_exchange.shades(own, linear) for own in (True, False)}
    faces = [
        replace(
            f,
            colors=tuple(
                None if c is None else scales[bool(obj_exchange.MATERIAL.fullmatch(f.material))](c)
                for c in f.colors
            ),
        )
        for f in faces
    ]
    source = obj_textures.discover(path, {f.material for f in faces})
    if spans and source.kind == "images":
        from formats.blender import gltf_import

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
    from formats.blender.obj_exchange import records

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
        block = centres[at : at + 512]
        d = np.linalg.norm(block[:, None, :] - points[None, :, :], axis=2)
        near = d.argmin(axis=1)
        which[at : at + 512] = owners[near]
        dist[at : at + 512] = d[np.arange(len(block)), near]
    return which, dist


HANGING = 12  # units off the reference surface: the face hangs from its top corner
HANGING_CARD = 60  # so does a face this big whose corners touch different bones
HANGING_TIE = 6  # bones this close to its top corner all count as where it hangs from
WHOLE_PIECE = 0.75  # a connected piece with this share of its faces on one bone is that bone's
STRAY = 0.05  # and a bone with no more than this share of a piece does not get to split it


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
        mine = bone[at : at + len(c)]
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
    # Connected pieces are kept together: a boot, a choker or a skirt that is mostly on one bone
    # moves with that bone as a whole and does not tear at the joint. In other pieces, single faces
    # on a different bone are moved to the bones of the faces around them.
    from collections import Counter

    partners = _mirror_partners(skeleton.bones)
    loose = [n for n, f in enumerate(faces) if not PART_NAME.search(f.object or "")]
    for shell in _shells(faces, loose):
        main = Counter(int(which[n]) for n in shell).most_common(1)[0][0]
        # a pair (boots modelled as one object) is judged a side at a time
        sides = (
            [[n for n in shell if centres[n][0] < 0], [n for n in shell if centres[n][0] >= 0]]
            if main in partners
            else [shell]
        )
        for piece in sides:
            votes = Counter(int(which[n]) for n in piece)
            if len(votes) < 2:
                continue
            main, count = votes.most_common(1)[0]
            settled = (
                {main}
                if count >= WHOLE_PIECE * len(piece)
                else {b for b, c in votes.items() if c > STRAY * len(piece)}
            )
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
    used = [
        b
        for b in range(min(parts, len(skeleton.bones)))
        if any(struct.unpack_from("<HH", smst_edit.bodies_of(skeleton.reference)[b], 0))
    ]
    return float(np.mean([min(fit_rig.residuals.get(b, 30.0), 30.0) for b in used]))


def _fold_palettes(blob, vram):
    """Packets reading byte-identical palettes all read the first one."""
    out = bytearray(blob)
    first = {}
    for ind, _uvs in texture_migrate._packets(out):
        word = struct.unpack_from("<H", out, ind + texture_migrate.CLUT_WORD)[0]
        address = texture_migrate._clut_address(word)
        canonical = first.setdefault(bytes(vram[address : address + 32]), address)
        if canonical != address:
            struct.pack_into(
                "<H", out, ind + texture_migrate.CLUT_WORD, texture_migrate._clut_word(canonical, word)
            )
    return bytes(out)


def fit_rig(faces, bones, skeleton, named, accept=10.0):
    """Joints measured from the body itself: (rows, {bone: shift}) in the table's own axes.

    Each bone's reference part (from the skeleton's own body) is slid into the faces of that bone,
    or into the unnamed faces when none are named for it, and the joint goes where it fits. A bone
    that does not fit within `accept` units keeps its place relative to its parent.
    """
    from formats.blender.obj_exchange import records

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
    from formats.blender import obj_textures

    return obj_textures.Source("flat", images={})


def _resident_materials(faces, source, resident_art):
    """Materials whose pictures are, texel for texel over every face's UV
    box, what the resident VRAM already shows at their page and palette -
    art exported from an installed body and not repainted."""
    from collections import defaultdict
    from formats.blender import obj_textures
    from formats.blender.obj_exchange import MATERIAL
    from formats.blender.gltf_export import index_atlas, palette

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
        if not claimed[cy, cx : cx + 16].all():
            continue
        top, left = page // 16 * 256, page % 16 * 256
        expected = palette(vram, address, bool(code & 2))[atlas[top : top + 256, left : left + 256]]
        ok = True
        for f in members:
            us, vs = [u for u, _v in f.uvs], [v for _u, v in f.uvs]
            u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
            hx0, hx1 = page % 16 * 64 + u0 // 4, page % 16 * 64 + u1 // 4
            if not claimed[page // 16 * 256 + v0 : page // 16 * 256 + v1 + 1, hx0 : hx1 + 1].all():
                ok = False
                break
            a = picture[v0 : v1 + 1, u0 : u1 + 1]
            b = expected[v0 : v1 + 1, u0 : u1 + 1]
            if not (
                np.array_equal(a[..., :3], b[..., :3]) and np.array_equal(a[..., 3] >= 128, b[..., 3] >= 128)
            ):
                ok = False
                break
        if ok:
            out.add(name)
    return out


# --- shading: the game bakes light into vertex colours ------------------

NEUTRAL = 9  # of 15: the texture as it is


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
        shades[f.object, f.material] |= {
            None if c is None else tuple(round(float(x), 1) for x in c) for c in f.colors
        }
    flat = {k for k, v in shades.items() if len(v) == 1 and next(iter(v)) in (None, (float(NEUTRAL),) * 3)}
    return flat, len(flat) < len(shades)


def shaded(faces, bones, skeleton):
    """`faces` with the flat ones (flat_parts) shaded the way the skeleton's
    own body is: how light falls with facing, height and depth is fitted on
    that body's corners, with each part's own brightness and range.
    Returns (faces, faces shaded)."""
    from dataclasses import replace
    from formats.blender.obj_exchange import records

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
            values = np.clip(level + (x[at : at + k] - centre) @ weights, lo, hi).round().astype(int)
            out[n] = replace(f, colors=tuple((int(v),) * 3 for v in values))
            done += 1
        at += k
    return out, done


def body_from_file(
    path,
    skeleton,
    texture_source=None,
    faces=None,
    resident_art=None,
    fit=True,
    detail=None,
    shade=False,
    sharp=(),
):
    """A Source cut from an OBJ/GLB/.blend onto `skeleton`.

    Faces whose textures are always loaded and unchanged keep using them. Faces with an exported
    crop of another model on the disc keep their page, UVs and palette, and take their texels from
    that model's area. Only the rest brings new pictures.

        detail     most texels per game unit for new pictures (None: obj_textures.DETAIL,
                   0: as drawn). The materials in `sharp` keep more; see
                   obj_textures.at_detail
        fit        measure the joints from the body (fit_rig); needs a reference body
        shade      bake the reference body's shading onto parts that have none
                   (flat_parts). The file's own vertex colours are kept
    """
    from formats.blender import obj_textures
    from formats.blender.obj_exchange import _body, _encode, records
    from psx import gpu_packet as packet

    if faces is None or texture_source is None:
        read_faces, read_source = read_body(path)
        faces = read_faces if faces is None else faces
        texture_source = texture_source or read_source
    faces = list(faces)
    source = texture_source
    live = _resident_materials(faces, source, resident_art)
    cropped = _crop_materials(faces, source, resident_art)
    native = {}  # face -> chunk its art comes from ("retail": the source disc's)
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
        fitted = _tr("; rig adjusted to the body (joints moved up to {0:.0f} units)").format(far)
    bones = assign(faces, rig)
    baked = 0
    if shade:
        faces, baked = shaded(faces, bones, rig)
    # An object far away from the body is usually a mistake in Blender (moved aside while working),
    # so a warning is shown.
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
        packet.write_vertices(
            raw,
            0,
            kind,
            [(round(x - jx), round(y - jy), round(z - jz)) for x, y, z in packet.read_vertices(raw, 0, kind)],
        )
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
        missing = (
            {n for n in wanted if not obj_textures.untextured(n)}
            - source.textured(wanted)
            - obj_textures.plain(source, wanted)
        )
        if missing and source.kind != "flat":
            raise SwapError(
                _tr(
                    "No picture for material(s) {0}. Export a .glb, which contains its images, "
                    "or keep the PNGs next to the OBJ."
                ).format(', '.join(sorted(missing)))
            )
        source, scaled = obj_textures.at_detail(
            own, source, obj_textures.DETAIL if detail is None else detail, sharp
        )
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
        out = (
            np.zeros((512, 1024), "<u2")
            if vram is None
            else np.frombuffer(bytes(vram), "<u2").reshape(512, 1024).copy()
        )
        # staging holds only the file's own pictures and palettes
        busy = out != 0
        for chunk in sorted(set(native.values()), key=str):
            raws = [_encode(faces[n], {}) for n in native if native[n] == chunk]
            cells = sampled(smst_edit.rebuild(None, [_body(raws, bytes(16))]))
            if (cells & busy).any():
                raise SwapError(
                    _tr(
                        "Art copied from another area would overlap the file's own pictures "
                        "in staging - re-export with fewer separate pictures."
                    )
                )
            art = retail[0] if chunk == "retail" else vram_map.loaded_vram(shards, reader, chunk)
            src = np.frombuffer(bytes(art), "<u2").reshape(512, 1024)
            out[cells] = src[cells]
            busy |= cells
        vram = out.astype("<u2").tobytes()
        for n in native:
            raw = local(bytearray(_encode(faces[n], {})), bones[n])
            parts[bones[n]].append(raw)
            if native[n] != "retail":  # retail art travels as staged pictures
                native_packets.setdefault(native[n], set()).add(raw)
    model = smst_edit.rebuild(None, [_body(p, bytes(16)) for p in parts])
    note = (
        _tr(
            "{0}: {1} faces on {2}'s rig{3}; {4} reuse art already loaded, {5} use art from other areas, "
        ).format(
            Path(path).name,
            len(faces),
            skeleton.name,
            fitted,
            len(reused),
            sum(1 for c in native.values() if c != 'retail'),
        )
        + (
            _tr('{0} use retail art from the source disc, ').format(
                sum(1 for c in native.values() if c == 'retail')
            )
            if retail is not None
            else ""
        )
        + _tr('{0} new picture(s)').format(summary['copied'] + summary['reduced'])
        + (_tr(' ({0} reduced to 16 colours)').format(summary['reduced']) if summary['reduced'] else "")
        + (_tr(" ({0} with a higher resolution than the game can show, scaled down)").format(scaled) if scaled else "")
        + (_tr('; {0} unshaded face(s) shaded like the skeleton\'s own body').format(baked) if baked else "")
        + (_tr(". CHECK IN BLENDER, far from the body: {0}").format(', '.join(far)) if far else "")
    )
    body = Source(
        Path(path).stem,
        model,
        list(rig.bones),
        None,
        note,
        vram,
        str(path),
        frozenset(keep),
        tuple((c, frozenset(v)) for c, v in sorted(native_packets.items())),
    )
    # the file's own see-through cards (hair) cost only their opaque texels
    staged = {
        body_[at : at + size]
        for body_ in smst_edit.bodies_of(model)
        for _k, at, size in smst_edit.packet_slots(body_)
    } - set(keep)
    staged -= {p for _c, v in native_packets.items() for p in v}
    body.tile = summary.get("tile", 256)
    body.paged = frozenset(p for _c, v in native_packets.items() for p in v)
    body, slim = slimmed(body, staged, body.tile)
    if slim:
        body.note += _tr('; {0} see-through card(s) cut to their opaque strips').format(slim)
    return body


def variant(source, model_a, model_b, name=None, art=None, resident=None):
    """`source` changed the way model_a becomes model_b: two costumes with the same faces in the
    same order, such as Pig Suit and Water Pig Suit. A packet with model_a's texture takes the
    matching spot of model_b's, and its palette. Other packets stay. Returns (Source, packets
    moved).

    `art` is the VRAM with model_b's textures (retail's) for a project that no longer has them. The
    changed packets then bring their texels from there, unless `resident` has the same.
    """
    from dataclasses import replace

    fa, fb = _uv_faces(model_a), _uv_faces(model_b)
    if len(fa) != len(fb):
        raise SwapError(
            _tr("The two costumes do not have the same faces, so one cannot be read as the other.")
        )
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
            old_raw = bytes(body[at : at + size])
            corners = tuple((body[ind + ou], body[ind + ov]) for ou, ov in uvs)
            exact = [k for k in candidates if fa[k][5] == corners]
            new_uvs, target = [], None
            if exact:
                mine = _shape(bytes(body), ind, kind)
                target = min(
                    exact,
                    key=lambda k: (
                        float(np.abs(shapes[k] - mine).sum()) if shapes[k].shape == mine.shape else 1e18
                    ),
                )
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
            struct.pack_into(
                "<H", body, ind + texture_migrate.CLUT_WORD, texture_migrate._clut_word(b_clut, word)
            )
            new_raw = bytes(body[at : at + size])
            if old_raw in keep:
                keep.discard(old_raw)
                keep.add(new_raw)
            redressed.add(new_raw)
            moved += 1
        bodies.append(bytes(body))
    model = smst_edit.rebuild(None, bodies)
    out = replace(
        source,
        name=name or source.name + " (variant)",
        model=model,
        keep=frozenset(keep),
        note=source.note + _tr('; {0} face(s) re-dressed').format(moved),
    )
    if art is not None and redressed:
        out = _with_art(out, redressed, art, resident)
    return out, moved


def _with_art(source, packets, art, resident=None):
    """`source` with `packets` reading their texels from `art`, staged as its
    own pictures - except where `resident` already shows them."""
    from dataclasses import replace
    from formats.blender.obj_exchange import _body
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
    everything = {
        body[at : at + size]
        for body in smst_edit.bodies_of(source.model)
        for _k, at, size in smst_edit.packet_slots(body)
    }
    if source.vram is not None:
        staging = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024).copy()
        if (cells_all & (staging != 0) & (staging != art_hw)).any():
            raise SwapError(
                _tr("The re-dressed faces' art would overlap the body's own pictures in staging.")
            )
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
    return replace(
        source, chunk=None, vram=staging.astype("<u2").tobytes(), keep=frozenset(keep), native=native
    )


def obj_exchange_material(name):
    from formats.blender.obj_exchange import MATERIAL

    return bool(MATERIAL.fullmatch(name))
