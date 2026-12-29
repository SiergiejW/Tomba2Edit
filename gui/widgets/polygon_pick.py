"""Picking one polygon out of a model, and saying which one it is.

MDAT and SMST are the same packets reached two different ways (see
formats/models/smst_parser.py's header), so they get the same picking: a ray
through the triangles rather than an id buffer, since the geometry is
already in hand and nothing has to be read back out of a framebuffer Qt
owns.

Both viewers hand this module the vertices they actually drew - posed,
spread, whatever - so what gets picked is what is on screen rather than
what was in the file.

WHAT A SELECTION PRINTS

Every printout names the thing in the DAT rather than on screen: the
absolute address of the packet, the group or drawmap entry it belongs
to, and its place inside that. Those three are enough to find it in a
hex editor and enough to point at in conversation.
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
        lookup[first:first + polygon["face_count"]] = polygon["index"]
    return np.asarray(faces, dtype=np.int64), lookup


def ray_through(mvp, x, y, width, height):
    """The click at (x, y) as (origin, unit direction) in model space, or
    None if the matrix will not invert."""
    inverse, ok = mvp.inverted()
    if not ok:
        return None

    def unproject(z):
        point = inverse.map(QVector4D(2.0 * x / max(width, 1) - 1.0,
                                      1.0 - 2.0 * y / max(height, 1), z, 1.0))
        if not point.w():
            return None
        return np.array([point.x() / point.w(), point.y() / point.w(),
                         point.z() / point.w()], dtype=np.float64)

    near, far = unproject(-1.0), unproject(1.0)
    if near is None or far is None:
        return None
    direction = far - near
    length = np.linalg.norm(direction)
    if length < 1e-9:
        return None
    return near, direction / length


def front_facing(mvp, vertices, faces, det=None):
    """Which triangles face the camera, by GL's own rule: counter-clockwise
    on screen after projection (glFrontFace's default, which the views
    cull against). A back face is never picked - a click goes through it
    to whatever it shows, culled or not.

    A triangle with a corner behind the camera has no screen winding; for
    those the ray's Moller-Trumbore `det` decides (front where det > 0)."""
    matrix = np.array(mvp.data(), dtype=np.float64).reshape(4, 4).T
    clip = np.c_[vertices, np.ones(len(vertices))] @ matrix.T
    w = clip[:, 3]
    safe = np.where(np.abs(w) > 1e-12, w, 1e-12)
    ndc = clip[:, :2] / safe[:, None]
    p0, p1, p2 = ndc[faces[:, 0]], ndc[faces[:, 1]], ndc[faces[:, 2]]
    area = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
            - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1]))
    front = area > 0
    behind = (w[faces] <= 0).any(axis=1)
    if behind.any() and det is not None:
        front[behind] = det[behind] > 0
    return front


def nearest_polygon(origin, direction, vertices, faces, face_polygon,
                    drawable=None, mvp=None):
    """The polygon of the nearest triangle the ray crosses, or None."""
    hit = nearest_face(origin, direction, vertices, faces, drawable, mvp)
    return None if hit is None else int(face_polygon[hit[0]])


def nearest_face(origin, direction, vertices, faces, drawable=None, mvp=None):
    """(triangle, distance) of the nearest one the ray crosses, or None.

    Moller-Trumbore over every triangle at once. `drawable` is an
    optional boolean mask over triangles, so a hidden part cannot be
    picked through the empty space where it is not being drawn. Given
    the view's `mvp`, back faces are skipped (see front_facing)."""
    if not len(faces):
        return None
    if mvp is not None:
        a = vertices[faces[:, 0]]
        det = np.einsum(_tr("ij,ij->i"), vertices[faces[:, 1]] - a,
                        np.cross(direction, vertices[faces[:, 2]] - a))
        front = front_facing(mvp, vertices, faces, det)
        drawable = front if drawable is None else (drawable & front)
    a = vertices[faces[:, 0]]
    edge1 = vertices[faces[:, 1]] - a
    edge2 = vertices[faces[:, 2]] - a
    pvec = np.cross(direction, edge2)
    det = np.einsum(_tr("ij,ij->i"), edge1, pvec)
    live = np.abs(det) > 1e-12
    if drawable is not None:
        live &= drawable
    if not live.any():
        return None
    inv = np.zeros_like(det)
    inv[live] = 1.0 / det[live]
    tvec = origin - a
    u = np.einsum(_tr("ij,ij->i"), tvec, pvec) * inv
    qvec = np.cross(tvec, edge1)
    v = np.einsum("j,ij->i", direction, qvec) * inv
    t = np.einsum(_tr("ij,ij->i"), edge2, qvec) * inv
    hit = live & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) & (t > 1e-6)
    if not hit.any():
        return None
    row = int(np.argmin(np.where(hit, t, np.inf)))
    return row, float(t[row])


def outline_segments(polygon, vertices):
    """The polygon's edge ring as flat [x, y, z, ...] pairs of points.

    `vertices` is whatever the caller draws with, so the outline lands on
    the geometry rather than beside it.

    A polygon's vertices are stored as a ring - a quad's two triangles
    are (0,1,2) and (0,2,3) - so walking it and joining each point to the
    next closes the outline on its own."""
    first, count = polygon["first_vertex"], polygon["vertex_count"]
    ring = vertices[first:first + count]
    out = []
    for i in range(count):
        out.extend(ring[i])
        out.extend(ring[(i + 1) % count])
    return out


# --- saying which one it is ------------------------------------------

def look_at(viewer, number):
    """Turn a view to the front of one of its polygons and ease in on it - from the side when
    something stands straight in front."""
    model = viewer.model_data or {}
    polygons = model.get("polygons") or ()
    if viewer.selected_polygon != number or not 0 <= number < len(polygons):
        return                              # something else was picked meanwhile
    if viewer._face_polygon is None:
        viewer.sight_distance(np.zeros(3), np.array((0.0, 0.0, -1.0)))
    vertices, faces, owners = viewer._pick_vertices, viewer._pick_faces, viewer._face_polygon
    if vertices is None or not (owners == number).any():
        return
    normals = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    normal = normals[owners == number].sum(axis=0)
    if not np.linalg.norm(normal):
        return
    normal /= np.linalg.norm(normal)
    first = polygons[number]["first_vertex"]
    points = vertices[first:first + polygons[number]["vertex_count"]]
    controls = viewer.camera_controls
    centre = points.mean(axis=0)
    distance = 3.0 * max(np.linalg.norm(points - centre, axis=1).max(), controls.scene_extent * 0.05)
    side = np.cross(normal, (0.0, 1.0, 0.0) if abs(normal[1]) < 0.9 else (1.0, 0.0, 0.0))
    side /= np.linalg.norm(side)
    up = np.cross(side, normal)
    views = [normal] + [normal * np.cos(tilt) + (side * np.cos(turn) + up * np.sin(turn)) * np.sin(tilt)
                        for tilt in (0.5, 0.9, 1.2) for turn in np.arange(8) * np.pi / 4]
    chosen = normal
    for view in views:
        eye = centre + view * distance
        seen = np.einsum("ij,ij->i", normals, eye - vertices[faces[:, 0]]) > 0
        hit = nearest_face(eye, -view, vertices, faces, seen)
        if hit is not None and owners[hit[0]] == number:
            chosen = view
            break
    controls.camera_angle_h = float(np.degrees(np.arctan2(-chosen[0], chosen[2])))
    controls.camera_angle_v = float(np.clip(np.degrees(np.arcsin(np.clip(chosen[1], -1, 1))), -80, 80))
    controls.glide_to_points(points)
    viewer.update()


def describe_polygon(polygon, *, owner=""):
    """One line naming a picked polygon by what it is in the DAT.

    `owner` is whatever the format calls the thing it sits in - "group 3"
    for an SMST part, "entry 41" for a drawmap entry."""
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
