"""Picks one polygon of a model with the mouse and describes it.

MDAT and SMST use the same packets, so both views use this. It casts a ray through the triangles as
drawn on screen, posed or spread.

The description names the polygon in the DAT: the address of its packet, the group or drawmap entry
it belongs to, and its place in it.
"""

import numpy as np
from PyQt6.QtGui import QVector4D
from gui.i18n import tr as _tr


def build_face_index(faces, polygons, face_count):
    """Which polygon each triangle belongs to - a quad contributes two.

    Returned as an int array parallel to `faces`, so the ray test can go
    straight from the triangle it hit to the polygon that owns it."""
    lookup = np.zeros(face_count, dtype=np.int64)
    for polygon in polygons:
        first = polygon["first_face"]
        lookup[first : first + polygon["face_count"]] = polygon["index"]
    return np.asarray(faces, dtype=np.int64), lookup


def ray_through(mvp, x, y, width, height):
    """The click at (x, y) as (origin, unit direction) in model space, or
    None if the matrix will not invert."""
    inverse, ok = mvp.inverted()
    if not ok:
        return None

    def unproject(z):
        point = inverse.map(QVector4D(2.0 * x / max(width, 1) - 1.0, 1.0 - 2.0 * y / max(height, 1), z, 1.0))
        if not point.w():
            return None
        return np.array(
            [point.x() / point.w(), point.y() / point.w(), point.z() / point.w()], dtype=np.float64
        )

    near, far = unproject(-1.0), unproject(1.0)
    if near is None or far is None:
        return None
    direction = far - near
    length = np.linalg.norm(direction)
    if length < 1e-9:
        return None
    return near, direction / length


def front_facing(mvp, vertices, faces, det=None):
    """Which triangles face the camera, by GL's rule: counter-clockwise on screen. A back face is
    never picked, so a click goes through it.

    A triangle with a corner behind the camera has no direction on screen; there the ray's
    Moller-Trumbore `det` decides (front where det > 0).
    """
    matrix = np.array(mvp.data(), dtype=np.float64).reshape(4, 4).T
    clip = np.c_[vertices, np.ones(len(vertices))] @ matrix.T
    w = clip[:, 3]
    safe = np.where(np.abs(w) > 1e-12, w, 1e-12)
    ndc = clip[:, :2] / safe[:, None]
    p0, p1, p2 = ndc[faces[:, 0]], ndc[faces[:, 1]], ndc[faces[:, 2]]
    area = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])
    front = area > 0
    behind = (w[faces] <= 0).any(axis=1)
    if behind.any() and det is not None:
        front[behind] = det[behind] > 0
    return front


def nearest_polygon(origin, direction, vertices, faces, face_polygon, drawable=None, mvp=None):
    """The polygon of the nearest triangle the ray crosses, or None."""
    hit = nearest_face(origin, direction, vertices, faces, drawable, mvp)
    return None if hit is None else int(face_polygon[hit[0]])


def nearest_face(origin, direction, vertices, faces, drawable=None, mvp=None):
    """(triangle, distance) of the nearest one the ray crosses, or None.

    Moller-Trumbore over every triangle at once. `drawable` is an
    optional boolean mask over triangles, so a hidden part cannot be
    picked through the empty space where it is not being drawn. Given
    the view's `mvp`, back faces are skipped (see front_facing)."""
    rows, distances = ray_hits(origin, direction, vertices, faces, drawable, mvp)
    if not len(rows):
        return None
    nearest = np.argmin(distances)
    return int(rows[nearest]), float(distances[nearest])


def _ray_candidates(origin, direction, vertices, faces):
    """Reject faces entirely on one side of either of two planes through
    the ray. Works on the current pose, including moving actors."""
    axis = int(np.argmax(np.abs(direction)))
    along = vertices[:, axis] - origin[axis]
    rows = None
    for other in ((axis + 1) % 3, (axis + 2) % 3):
        side = (vertices[:, other] - origin[other]) * direction[axis] - along * direction[other]
        # Allow for the barycentric tolerance at edges and vertices.
        eps = 4e-6 * max(1.0, np.max(np.abs(side)))
        a, b, c = side[faces[:, 0]], side[faces[:, 1]], side[faces[:, 2]]
        keep = ~(((a > eps) & (b > eps) & (c > eps)) | ((a < -eps) & (b < -eps) & (c < -eps)))
        rows = np.flatnonzero(keep) if rows is None else rows[keep]
        faces = faces[keep]
    return rows, faces


def ray_hits(origin, direction, vertices, faces, drawable=None, mvp=None):
    """Original face numbers and distances in mesh order for picking and zoom."""
    if not len(faces):
        return np.empty(0, dtype=np.intp), np.empty(0)
    candidates = None
    if len(faces) >= 512:
        candidates, faces = _ray_candidates(origin, direction, vertices, faces)
        if drawable is not None:
            drawable = drawable[candidates]
    a = vertices[faces[:, 0]]
    edge1 = vertices[faces[:, 1]] - a
    edge2 = vertices[faces[:, 2]] - a
    pvec = np.cross(direction, edge2)
    det = np.einsum("ij,ij->i", edge1, pvec)
    live = np.abs(det) > 1e-12
    if drawable is not None:
        live &= drawable
    if not live.any():
        return np.empty(0, dtype=np.intp), np.empty(0)
    inv = np.zeros_like(det)
    inv[live] = 1.0 / det[live]
    tvec = origin - a
    u = np.einsum("ij,ij->i", tvec, pvec) * inv
    qvec = np.cross(tvec, edge1)
    v = np.einsum("j,ij->i", direction, qvec) * inv
    t = np.einsum("ij,ij->i", edge2, qvec) * inv
    hit = live & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) & (t > 1e-6)
    rows = np.flatnonzero(hit)
    if mvp is not None and len(rows):
        # Usually only a handful of triangles meet the ray. Project those
        # corners, preserving face order and the near-plane winding test.
        corners = vertices[faces[rows]].reshape(-1, 3)
        local = np.arange(len(corners)).reshape(-1, 3)
        rows = rows[front_facing(mvp, corners, local, det[rows])]
    return (rows if candidates is None else candidates[rows]), t[rows]


def outline_segments(polygon, vertices):
    """The polygon's edges as flat [x, y, z, ...] pairs of points, from the `vertices` the caller
    draws with. A polygon's vertices are stored in ring order, so each is joined to the next.
    """
    first, count = polygon["first_vertex"], polygon["vertex_count"]
    ring = vertices[first : first + count]
    out = []
    for i in range(count):
        out.extend(ring[i])
        out.extend(ring[(i + 1) % count])
    return out


# --- description of the picked polygon ------------------------------


def look_at(viewer, number):
    """Turn a view to the front of one of its polygons and ease in on it - from the side when
    something stands straight in front."""
    model = viewer.model_data or {}
    polygons = model.get("polygons") or ()
    if viewer.selected_polygon != number or not 0 <= number < len(polygons):
        return  # something else was picked meanwhile
    if viewer._face_polygon is None:
        viewer.sight_distance(np.zeros(3), np.array((0.0, 0.0, -1.0)))
    vertices, faces, owners = viewer._pick_vertices, viewer._pick_faces, viewer._face_polygon
    if vertices is None or not (owners == number).any():
        return
    normals = np.cross(
        vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]]
    )
    normal = normals[owners == number].sum(axis=0)
    if not np.linalg.norm(normal):
        return
    normal /= np.linalg.norm(normal)
    first = polygons[number]["first_vertex"]
    points = vertices[first : first + polygons[number]["vertex_count"]]
    controls = viewer.camera_controls
    centre = points.mean(axis=0)
    size = np.linalg.norm(points - centre, axis=1).max()
    side = np.cross(normal, (0.0, 1.0, 0.0) if abs(normal[1]) < 0.9 else (1.0, 0.0, 0.0))
    side /= np.linalg.norm(side)
    up = np.cross(side, normal)
    views = [normal] + [
        normal * np.cos(tilt) + (side * np.cos(turn) + up * np.sin(turn)) * np.sin(tilt)
        for tilt in (0.5, 0.9, 1.2)
        for turn in np.arange(8) * np.pi / 4
    ]
    # As near as F goes, then nearer: in a small room the first is behind a wall.
    sizes = [max(size, controls.scene_extent * 0.05), size * 2, size]
    chosen, radius = normal, sizes[0]
    for near, view in ((near, view) for near in sizes for view in views):
        distance = near * 3.0
        eye = centre + view * distance
        seen = np.einsum("ij,ij->i", normals, eye - vertices[faces[:, 0]]) > 0
        hit = nearest_face(eye, -view, vertices, faces, seen)
        if hit is not None and owners[hit[0]] == number:
            chosen, radius = view, near
            break
    controls.camera_angle_h = float(np.degrees(np.arctan2(-chosen[0], chosen[2])))
    controls.camera_angle_v = float(np.clip(np.degrees(np.arcsin(np.clip(chosen[1], -1, 1))), -80, 80))
    controls.set_scene_radius(radius, extent=controls.scene_extent)
    controls.glide_to(tuple(float(v) for v in centre), float(radius))
    viewer.update()


def describe_polygon(polygon, *, owner=""):
    """One line that identifies a picked polygon in the DAT.

    `owner` is the name of the part it belongs to: "group 3" for an SMST, "entry 41" for a drawmap.
    """
    bits = [f"{polygon['kind']} #{polygon['index']}"]
    if owner:
        bits.append(f"in {owner}")
    if polygon.get("slot") is not None:
        bits.append(_tr('slot {0}').format(polygon['slot']))
    bits.append(_tr('packet @ 0x{0:X}').format(polygon['address']))
    bits.append(_tr('page {0}').format(polygon['page']))
    bits.append(_tr('clut 0x{0:X}').format(polygon['clut']))
    if polygon.get("transparent"):
        bits.append(_tr('semi-transparent (blend {0})').format(polygon.get('blend')))
    texels = polygon.get("texels")
    if texels:
        bits.append("uv " + " ".join(f"({u},{v})" for u, v in texels))
    return "  ".join(bits)
