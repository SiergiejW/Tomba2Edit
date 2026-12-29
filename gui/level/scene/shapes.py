"""Sorting, joining and recognising the models of a scene."""

from types import SimpleNamespace
import collections
import math

import numpy as np

from game.simulation import actor_sim, environment_meshes
from psx import vram as psx_vram


def _mostly_outside(box, main):
    """Whether less than half of `box`'s volume is inside `main`."""
    (lo, hi), (mlo, mhi) = box, main
    size = np.maximum(hi - lo, 1.0)
    shared = np.maximum(np.minimum(hi, mhi) - np.maximum(lo, mlo), 0.0)
    return float(np.prod(shared) / np.prod(size)) < 0.5


def _at_origin(position):
    return position is None or (abs(position[0]) < 1 and abs(position[2]) < 1)


def drawn_model(polys, to_view, uv_frames=None):
    """A one-group model of captured textured polygons (actor_sim
    .textured_primitives), both windings, or None for none. Page and blend
    mode are the packet's own page word; `uv_frames` is actor_sim's
    {CLUT word: steps}, kept by CLUT address."""
    model = {
        "vertices": [],
        "vertex_colors": [],
        "texture_coords": [],
        "faces": [],
        "texture_info": [],
        "face_flags": [],
        "tri_count": 0,
        "quad_count": 0,
    }
    for corners, uvs, colours, clut, blended, page_word in polys:
        address = (
            actor_sim.SOLID_CLUT if clut == actor_sim.SOLID_CLUT else environment_meshes.clut_address(clut)
        )
        page, blend = page_word & 0x1F, (page_word >> 5) & 3
        base = len(model["vertices"])
        for point, (u, v), colour in zip(corners, uvs, colours):
            model["vertices"].append(list(to_view(np.asarray(point, dtype=np.float64))))
            model["vertex_colors"].append(list(colour))
            model["texture_coords"].append(psx_vram.atlas_uv(u, v, page))
        info = (page, address, blended, blend)
        # A quad is triangles 0-1-2 and 1-3-2.
        triangles = ((0, 1, 2), (1, 3, 2)) if len(corners) == 4 else ((0, 1, 2),)
        for triangle in triangles:
            for winding in (triangle, triangle[::-1]):
                model["faces"].append([base + t for t in winding])
                model["texture_info"].append(info)
                model["face_flags"].append(0)
        model["quad_count" if len(corners) == 4 else "tri_count"] += 1
    if not model["faces"]:
        return None
    model["uv_frames"] = {
        environment_meshes.clut_address(clut): steps for clut, steps in (uv_frames or {}).items()
    }
    model["groups"] = [
        SimpleNamespace(
            index=0,
            first_vertex=0,
            vertex_count=len(model["vertices"]),
            first_face=0,
            face_count=len(model["faces"]),
            tris=model["tri_count"],
            quads=model["quad_count"],
            size=0,
            offset=0,
            empty=False,
        )
    ]
    return model


def camera_facing_frames(frames, tolerance=2.0):
    """Whether captured polygons are sprites that face the camera.

    The capture camera does not turn, so such a sprite is a flat card at one depth, while floors,
    chains and meshes have depth. This recognises fire, glare and steam without a list of names.
    """
    polygons = [poly for frame in frames for poly in frame]
    if not polygons:
        return False
    for corners, _uvs, _colours, _clut, _blended, _page in polygons:
        points = np.asarray(corners, dtype=np.float64)
        if len(points) not in (3, 4) or np.ptp(points[:, 2]) > tolerance:
            return False
        if np.ptp(points[:, 0]) < 1 or np.ptp(points[:, 1]) < 1:
            return False
    return True


def _box(polys):
    points = np.asarray([q for poly in polys for q in poly[0]], dtype=np.float64)
    return (*points[:, :2].min(axis=0), *points[:, :2].max(axis=0))


def _near_groups(boxes, gap):
    """Indices of `boxes` (x0, y0, x1, y1) linked by coming within `gap`."""
    boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
    if not len(boxes):
        return []
    # An animation repeats most boxes frame after frame: flood each once.
    unique, inverse = np.unique(boxes, axis=0, return_inverse=True)

    def near(box, others):
        return (
            (others[:, 0] <= box[2] + gap)
            & (others[:, 2] >= box[0] - gap)
            & (others[:, 1] <= box[3] + gap)
            & (others[:, 3] >= box[1] - gap)
        )

    label = np.zeros(len(unique), dtype=np.int64)
    left = np.arange(len(unique))
    count = 0
    while len(left):
        queue, left = [left[0]], left[1:]
        label[queue[0]] = count
        reach = unique[queue[0]].copy()  # the group's whole extent
        while queue and len(left):
            hit = near(unique[queue.pop()], unique[left])
            found = left[hit]
            if len(found):
                label[found] = count
                queue.extend(found.tolist())
                left = left[~hit]
                reach[:2] = np.minimum(reach[:2], unique[found, :2].min(axis=0))
                reach[2:] = np.maximum(reach[2:], unique[found, 2:].max(axis=0))
            elif not near(reach, unique[left]).any():
                break
        count += 1
    groups = {}
    for i, name in enumerate(label[inverse.reshape(-1)].tolist()):
        groups.setdefault(name, []).append(i)
    return list(groups.values())


def family_groups(polys, families, clips, gap=1024.0):
    """[(still polygons, [family, ...])]: a bucket's still polygons and whole clip families, grouped
    by position. One group if they are close.
    """
    units = [("poly", poly) for poly in polys] + [
        ("family", family) for family in families if any(frame for frame in clips[family])
    ]
    if len(units) < 2:
        return [(polys, families)]
    boxes = [
        _box([what]) if kind == "poly" else _box([p for frame in clips[what] for p in frame])
        for kind, what in units
    ]
    groups = _near_groups(boxes, gap)
    if len(groups) < 2:
        return [(polys, families)]
    return [
        (
            [units[i][1] for i in group if units[i][0] == "poly"],
            [units[i][1] for i in group if units[i][0] == "family"],
        )
        for group in groups
    ]


def spatial_parts(frames, gap=1024.0):
    """`frames` split into groups whose polygons stay at least `gap` apart over the whole clip;
    [frames] if there is one group.
    """
    boxes, owners = [], []
    for f, frame in enumerate(frames):
        for p, poly in enumerate(frame):
            boxes.append(_box([poly]))
            owners.append((f, p))
    if len(boxes) < 2:
        return [frames]
    groups = _near_groups(boxes, gap)
    if len(groups) < 2:
        return [frames]
    sets = [{owners[i] for i in members} for members in groups]
    return [
        [[poly for p, poly in enumerate(frame) if (f, p) in members] for f, frame in enumerate(frames)]
        for members in sets
    ]


def captured_blend(frames):
    """The PSX blend mode used by a captured sprite, or None."""
    modes = [
        ((page >> 5) & 3)
        for frame in frames
        for _corners, _uvs, _colours, _clut, blended, page in frame
        if blended
    ]
    return collections.Counter(modes).most_common(1)[0][0] if modes else None


def world_placed(group, room_bounds):
    """Whether an asset pack's part is already at its final position.

    Most parts are modelled around their own origin. A few that exist only once, such as the water
    of a whole harbour, are in room coordinates. This is not stored in the file, so a part counts as
    placed when it does not touch the origin, its middle is inside the room, and it is further from
    the origin than it is wide.
    """
    if not group.bounds or not room_bounds:
        return False
    x0, x1, y0, y1, z0, z1 = group.bounds
    rx0, rx1, _ry0, _ry1, rz0, rz1 = room_bounds
    if x0 <= 0 <= x1 and z0 <= 0 <= z1:
        return False
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    if math.hypot(cx, cz) <= max(x1 - x0, z1 - z0) / 2:
        return False
    return rx0 <= cx <= rx1 and rz0 <= cz <= rz1


def _bounds(vertices):
    if not len(vertices):
        return ()
    array = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
    low, high = array.min(axis=0), array.max(axis=0)
    return (low[0], high[0], low[1], high[1], low[2], high[2])
