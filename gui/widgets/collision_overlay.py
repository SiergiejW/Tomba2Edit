"""Collision drawn as lines, the same way in every view.

A SCLD plane is drawn as it is used by the game (formats/level_collision/scld_geometry.py): floors,
ceilings and slopes as lines from where the plane enters a cell to where it leaves, walls as
verticals, and lane switches as arrows to the plane they lead to. Optionally also centre lines,
links between planes, the cell grid, a cross at every record and translucent curtains.
CollisionStyle selects these and their colours. A town plane
(formats/level_collision/town_collision.py) is drawn as its outline.

There are two layers of different strength:

    surface    floors, ceilings, arrows and outlines, SURFACE_ALPHA
    vertical   the walls, VERTICAL_ALPHA

Each is drawn twice: normally, and again where geometry covers it at HIDDEN of that strength, so
collision inside a wall still shows. Building needs no OpenGL; Overlay.draw() needs the context
current.
"""

import colorsys
import math
from functools import lru_cache
from dataclasses import dataclass

import numpy as np
from OpenGL import GL
from PyQt6.QtGui import QVector2D
from PyQt6.QtOpenGL import QOpenGLBuffer, QOpenGLVertexArrayObject

from gui import gl_draw, gl_profile
from formats.level_collision import scld_render, surfaces
from formats.level_collision.scld_geometry import describe_kind, geometry, view as game_to_view
from gui.i18n import N_, tr as _tr

TICK = 12.0  # half a sample's cross, world units
SURFACE_ALPHA = 1.0
VERTICAL_ALPHA = 0.6
FAINT_ALPHA = 0.35  # a town's floors: a net of outlines over every street
# A town wall or door is also filled in, see-through, so what it covers
# reads at a glance; floors keep their outline only, over the level.
FILL_ALPHA = 0.3
FILLED = ("wall", "door")
HIDDEN = 0.5
BURIED = 220.0  # this far behind the geometry a town's lines are half as strong again, world units
DEPTH_UNIT = 3
LINE_WIDTH = 2.0
FILL_DEPTH = 40.0  # how far a floor's curtain hangs below it, a ceiling's rises above
ARROW_HEAD = 90.0  # a lane-switch arrow's head, world units
POST = 300.0  # the post a lane-switch arrow stands on
TWO_WAY_SHIFT = 30.0  # each half of the two-way arrow, off the post; shafts overlap

# Colours, by what a surface is. Floors and walls keep the level editor's green and red.
PLAIN_SURFACE = (0.3, 0.9, 0.4)
PLAIN_WALL = (1.0, 0.35, 0.3)
CEILING_COLOR = (0.6, 0.82, 1.0)
SLOPE_COLOR = (1.0, 0.6, 0.2)
GRAPPLE_COLOR = (1.0, 0.85, 0.2)
WATER_COLOR = (0.08, 0.25, 0.9)
WATER_TEXT = (0.42, 0.58, 1.0)  # readable on the labels' dark background
PIT_COLOR = (0.75, 0.3, 0.75)
JUNCTION_UP = (0.3, 0.95, 1.0)
JUNCTION_DOWN = (1.0, 0.5, 0.9)
LINK_COLOR = (0.75, 0.55, 1.0)
REDIRECT_COLOR = (0.95, 0.95, 0.95)
BASELINE_COLOR = (0.62, 0.62, 0.68)
CELL_COLOR = (0.38, 0.38, 0.45)

# How a SCLD is coloured: (key, menu label, what it means).
COLOR_MODES = (
    (
        "type",
        N_("What it is"),
        N_("floor green, ceiling blue, wall red, sloped face orange, " "Grapple-able gold"),
    ),
    ("plane", N_("Plane"), N_("one hue per plane, the same in every view")),
    (
        "material",
        N_("Class (footsteps)"),
        N_(
            "one hue per surface class - kind bits 8-11, which select the effect of Tomba's "
            "footsteps; class 0 is grey"
        ),
    ),
    (
        "slope",
        N_("Direction on the map"),
        N_("by the direction of the plane, seen from above; parallel planes share a colour"),
    ),
)


def material_color(kind):
    """A surface's colour by its class - the kind's bits 8-11, which select the footstep effect
    (f_TriggerTombaTerrainFootstep). Class 0, plain ground, is grey; every other value has a
    fixed hue.
    """
    material = (kind >> 8) & 0xF
    if not material:
        return (0.6, 0.6, 0.62)
    return colorsys.hsv_to_rgb((material * 0.61803) % 1.0, 0.75, 1.0)


@dataclass
class CollisionStyle:
    """What a collision overlay draws and how it colours it - shared by every view."""

    floors: bool = True
    ceilings: bool = True
    slopes: bool = True  # sloped wall faces and other 0x80 records
    walls: bool = True
    junction_down: bool = False  # selected input for native direction hints
    junctions: bool = True  # lane switches: arrows to the plane Up / Down leads to
    links: bool = False  # the plane reached off each end of a plane, and redirect cells
    baselines: bool = False  # each plane's own line, with an arrow at its end
    cells: bool = False  # the 64-unit grid cells holding geometry
    samples: bool = False  # a cross at every record
    fill: bool = True  # translucent curtains under floors and over ceilings
    numbers: bool = False  # plane numbers (views that can draw text)
    kinds: bool = False  # what each surface is, next to its plane number
    color: str = "type"  # one of COLOR_MODES
    only_plane: object = None  # an entry index: draw only that plane


IDS = CollisionStyle(
    numbers=True, kinds=True
)  # what the level view builds: whether the names show is its own


def _color(style, entry, kind, info):
    if style.color == "plane":
        return scld_render.entry_color(entry.index)
    if style.color == "slope":
        return scld_render.heading_color(entry)
    if style.color == "material":
        return material_color(kind)
    if info.grapple:
        return GRAPPLE_COLOR
    if surfaces.is_water(kind) or surfaces.is_pit(kind):
        return WATER_COLOR if surfaces.is_water(kind) else PIT_COLOR
    return {"floor": PLAIN_SURFACE, "ceiling": CEILING_COLOR, "wall": PLAIN_WALL}.get(info.role, SLOPE_COLOR)


def rgb_of(kind):
    """The colour of a surface by what it is."""
    return _color(CollisionStyle(), None, kind, describe_kind(kind))


def legend_html(style=None):
    """The current colouring, as HTML rows of swatch and meaning."""
    style = style or CollisionStyle()

    def swatch(rgb):
        r, g, b = (int(c * 255) for c in rgb)
        return f'<span style="background-color:rgb({r},{g},{b});">&nbsp;&nbsp;&nbsp;&nbsp;</span>'

    rows = []
    if style.color == "type":
        rows += [
            (PLAIN_SURFACE, "floor"),
            (CEILING_COLOR, "ceiling"),
            (PLAIN_WALL, N_("wall - blocks one direction along the plane")),
            (SLOPE_COLOR, N_("sloped face (kind bit 0x80, not a floor)")),
            (GRAPPLE_COLOR, N_("surface for the Grapple (wall kind 0x100, ceiling 0x10 / 0x20)")),
            (WATER_COLOR, N_("water")),
            (PIT_COLOR, N_("pit - Tomba falls to his death")),
        ]
    elif style.color == "plane":
        rows.append(((0.9, 0.5, 0.5), N_("each plane its own hue")))
    elif style.color == "material":
        rows.append((material_color(0), N_("class 0 - plain ground")))
        for c in (1, 2, 3, 4, 5, 6, 7, 10):
            note = (
                _tr(" - footstep sound 2")
                if c in (1, 2)
                else (
                    _tr(" - footstep sound 0x8A (high nibble 0)")
                    if c in (5, 6)
                    else _tr(" - footstep sound 0x90") if c == 10 else ""
                )
            )
            rows.append((material_color(c << 8), _tr('class {0}{1}').format(c, note)))
    else:
        rows.append(
            ((0.9, 0.5, 0.5), N_("hue by the direction of the plane on the map; parallel planes "
                                 "match"))
        )
    if style.junctions:
        rows += [
            ((1.0, 0.15, 0.9), N_("lane switch: the plane walked, both ways")),
            ((1.0, 0.65, 0.0), N_("lane switch: into the target plane")),
        ]
    if style.links:
        rows += [
            (LINK_COLOR, N_("plane end connected to another plane")),
            (REDIRECT_COLOR, N_("cell that redirects to another plane")),
        ]
    if style.baselines:
        rows.append((BASELINE_COLOR, N_("the plane's line; the arrow is its end")))
    if style.cells:
        rows.append((CELL_COLOR, N_("a 64-unit cell with geometry")))
    return "<br>".join(f"{swatch(rgb)} {_tr(text)}" for rgb, text in rows)


def pick_sample(lines, mvp, scale, x, y, width, height, reach=10):
    """(entry, record) of the collision sample nearest widget point (x, y),
    within `reach` pixels, or None. `mvp` is the view's QMatrix4x4 over
    positions divided by `scale`. A record is a table3 number, or a tuple for
    a lane switch - ("junction", index)."""
    samples = getattr(lines, "samples", None) or ()
    if not samples:
        return None
    points = np.array([(px, py, pz, 1.0) for px, py, pz, _e, _r in samples]) / (scale, scale, scale, 1.0)
    matrix = np.array(mvp.data(), dtype=np.float64).reshape(4, 4).T
    clip = points @ matrix.T
    w = clip[:, 3]
    ahead = w > 1e-6
    sx = (clip[:, 0] / np.where(ahead, w, 1) * 0.5 + 0.5) * width
    sy = (1.0 - (clip[:, 1] / np.where(ahead, w, 1) * 0.5 + 0.5)) * height
    gap = np.hypot(sx - x, sy - y)
    gap[~ahead] = np.inf
    best = int(np.argmin(gap))
    if gap[best] > reach:
        return None
    _px, _py, _pz, entry, record = samples[best]
    return entry, record


def sample_text(entry, record):
    """One SCLD record or lane switch, the way every collision view prints it."""
    plane = geometry(entry)
    if isinstance(record, tuple):
        _name, index = record
        return plane.describe_junction(plane.junctions[index])
    return plane.describe_record(record)


TOWN_COLORS = {
    "floor": (0.3, 0.9, 0.4),
    "wall": (1.0, 0.35, 0.3),
    "door": (1.0, 0.85, 0.2),
    "ladder": (0.3, 0.7, 1.0),
    "net": (0.7, 0.5, 1.0),
    "camera": (0.6, 0.6, 0.6),
    "foothold": (0.4, 1.0, 1.0),
    "ball": (1.0, 0.6, 1.0),
    "other": (0.9, 0.9, 0.9),
}


class Lines:
    """Line pairs in world units, in the two layers."""

    def __init__(self):
        self.surface, self.surface_colors = [], []
        self.vertical, self.vertical_colors = [], []
        self.fills, self.fill_colors = [], []  # triangles
        self.arrows, self.arrow_colors = [], []  # native solid-colour models
        self.faint, self.faint_colors = [], []  # line pairs at FAINT_ALPHA
        self.samples = []  # (x, y, z, entry, record) per pickable point - see pick_sample
        self.ranges = {}  # entry index -> (first vertex, count) in surface
        self.vranges = {}  # the same in vertical
        self.labels = []  # (position, text, rgb); text that is translated when drawn is (format, name, a town's)
        self.buried = False  # hidden lines fade by how far behind they are
        self.linked = set()  # plane ends already joined, so a link is drawn once

    def line(self, a, b, rgb, vertical=False):
        points, colors = (
            (self.vertical, self.vertical_colors) if vertical else (self.surface, self.surface_colors)
        )
        points.extend((a, b))
        colors.extend((rgb, rgb))

    def __len__(self):
        return (len(self.surface) + len(self.vertical) + len(self.faint)) // 2

    def arrays(self, scale=1.0):
        """((surface positions, colours), (vertical positions, colours)) as
        (n, 3) float32, positions divided by `scale`."""

        def pack(points, colors):
            return (
                np.asarray(points, dtype=np.float32).reshape(-1, 3) / scale,
                np.asarray(colors, dtype=np.float32).reshape(-1, 3),
            )

        return (
            pack(self.surface, self.surface_colors),
            pack(self.vertical, self.vertical_colors),
            pack(getattr(self, "fills", ()), getattr(self, "fill_colors", ())),
            pack(getattr(self, "arrows", ()), getattr(self, "arrow_colors", ())),
            pack(getattr(self, "faint", ()), getattr(self, "faint_colors", ())),
        )


def _cross(lines, x, y, z, rgb):
    lines.line((x - TICK, y, z), (x + TICK, y, z), rgb)
    lines.line((x, y, z - TICK), (x, y, z + TICK), rgb)


def _arrow(lines, a, b, rgb, toward):
    """A lane-switch arrow: a post standing on the switch cell, a thin line along the floor
    to where the destination plane is, and from the post's top an arrow along `toward` (a
    unit (x, z) in viewer axes): the way Tomba faces once he has switched."""
    top = (a[0], a[1] + POST, a[2])
    lines.line(a, top, rgb)
    lines.line(a, b, rgb)
    ux, uz = toward
    tip = (top[0] + ux * ARROW_HEAD * 2, top[1], top[2] + uz * ARROW_HEAD * 2)
    lines.line(top, tip, rgb)
    back = (tip[0] - ux * ARROW_HEAD, tip[1], tip[2] - uz * ARROW_HEAD)
    wing = ARROW_HEAD * 0.5
    for sign in (1, -1):
        lines.line(tip, (back[0] - uz * wing * sign, back[1], back[2] + ux * wing * sign), rgb)
        lines.line(tip, (back[0], back[1] + wing * sign, back[2]), rgb)


@lru_cache(maxsize=1)
def load_arrow_fallback():
    """Original arrow parts, bundled as an external SMST; no ROM dependency."""
    from pathlib import Path
    from icons.icons import model_collision_arrows
    from formats.models.smst_parser import parse_smst

    model = parse_smst(Path(model_collision_arrows).read_bytes())
    model['collision_arrow_groups'] = {11: 0, 12: 1}
    return model


def _native_arrow(lines, model, group_index, origin, toward):
    """The resident arrow mesh, in its authored size and vertex colours."""
    group_index = (model or {}).get('collision_arrow_groups', {}).get(group_index, group_index)
    if model is None or len(model.get('groups', ())) <= group_index:
        return False
    group = model['groups'][group_index]
    faces = np.asarray(model['faces'][group.first_face : group.first_face + group.face_count], dtype=int)
    vertices = np.asarray(model['vertices'], dtype=float)
    colors = np.asarray(model['vertex_colors'], dtype=float)
    ux, uz = toward
    norm = math.hypot(ux, uz)
    if norm < 1e-6:
        return False
    ux, uz = ux / norm, uz / norm
    # Authored +Z points at the tip; +X is across the arrow.
    points = vertices[faces].reshape(-1, 3)
    posed = (
        np.column_stack(
            (points[:, 0] * uz + points[:, 2] * ux, points[:, 1], -points[:, 0] * ux + points[:, 2] * uz)
        )
        + origin
    )
    lines.arrows.extend(posed)
    # Do not clamp the source colours before interpolation, like the SMST viewer, because some
    # native colour channels are above 1.
    native_colors = colors[faces]
    lines.arrow_colors.extend(native_colors.reshape(-1, 3))
    return True


LABEL_EVERY = 1500.0  # the name is repeated along a long surface
WALL_DEPTH = 200.0  # a wall is a few cells thick: one label


def _kind_labels(lines, g, area, wanted, walls, bounds):
    """The type of every surface of a plane, once per continuous surface."""

    def put(point, kind, info, role):
        point = game_to_view(*point)
        rgb = _color(CollisionStyle(), None, kind, info)
        if scld_render.contains(bounds, point):
            lines.labels.append(
                (
                    point,
                    (f"P{g.number} {{0}}", surfaces.title(area, kind, role), False),
                    WATER_TEXT if rgb == WATER_COLOR else rgb,
                )
            )

    runs = []
    for seg in sorted(
        (s for s in g.segments if wanted[s.role]),
        key=lambda s: min(g.s_of(s.a[0], s.a[2]), g.s_of(s.b[0], s.b[2])),
    ):
        ends = sorted((g.s_of(p[0], p[2]), p[1]) for p in (seg.a, seg.b))
        name = surfaces.title(area, seg.kind, seg.role)
        run = next(
            (
                r
                for r in runs
                if r[0] == name and abs(r[1][0] - ends[0][0]) <= 4 and abs(r[1][1] - ends[0][1]) <= 4
            ),
            None,
        )
        if run is None:
            run = [name, None, []]
            runs.append(run)
        run[1] = ends[1]
        run[2].append((ends[0][0], seg))
    for _name, (last, _y), found in runs:
        first = found[0][0]
        count = max(1, round((last - first) / LABEL_EVERY))
        for n in range(count):
            middle = first + (last - first) * (n + 0.5) / count
            _s, seg = min(found, key=lambda f: abs(f[0] - middle))
            put(seg.mid, seg.kind, seg.info, seg.role)
    shown = []
    for wall in g.walls if walls else ():
        s = g.s_of(wall.x, wall.z)
        key = wall.y_bottom, wall.y_top, wall.kind & 0x0C
        if not any(key == other and abs(s - at) <= WALL_DEPTH for other, at in shown):
            put(wall.mid, wall.kind, wall.info, "wall")
        shown.append((key, s))


def add_scld(lines, entries, bounds=None, style=None, all_entries=None, arrow_model=None, area=None):
    """Each entry's collision, drawn according to `style`. `bounds` (x0, x1, z0, z1) limits it to
    that area; `all_entries` are the planes that a lane switch or link can lead to (default:
    `entries`, which a view may have filtered).
    """
    style = style or CollisionStyle()
    if arrow_model is None and style.junctions:
        arrow_model = load_arrow_fallback()
    inside = scld_render.contains
    geoms = {e.index + 1: geometry(e) for e in (all_entries or entries)}
    hints = []
    for entry in entries:
        if style.only_plane is not None and entry.index != style.only_plane:
            continue
        g = geometry(entry)
        first, vfirst = len(lines.surface), len(lines.vertical)
        wanted = {"floor": style.floors, "ceiling": style.ceilings, "slope": style.slopes}
        for seg in g.segments:
            if not wanted[seg.role]:
                continue
            a, b = game_to_view(*seg.a), game_to_view(*seg.b)
            mid = tuple((p + q) / 2 for p, q in zip(a, b))
            if not inside(bounds, mid):
                continue
            rgb = _color(style, entry, seg.kind, seg.info)
            lines.line(a, b, rgb)
            if style.fill and seg.role != "slope":
                down = -FILL_DEPTH if seg.role == "floor" else FILL_DEPTH
                a2, b2 = (a[0], a[1] + down, a[2]), (b[0], b[1] + down, b[2])
                lines.fills.extend((a, b, b2, a, b2, a2))
                lines.fill_colors.extend((rgb,) * 6)
            lines.samples.append((*mid, entry, seg.record))
            if style.samples:
                _cross(lines, *mid, rgb)
        if style.walls:
            for wall in g.walls:
                a = game_to_view(wall.x, wall.y_bottom, wall.z)
                b = game_to_view(wall.x, wall.y_top, wall.z)
                if not inside(bounds, a):
                    continue
                rgb = _color(style, entry, wall.kind, wall.info)
                lines.line(a, b, rgb, vertical=True)
                lines.samples.append(
                    ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2, entry, wall.record)
                )
        if style.junctions:
            for index, j in enumerate(g.junctions):
                dest = geoms.get(j.dest)
                a = game_to_view(j.x, j.y, j.z)
                if not inside(bounds, a):
                    continue
                b, toward = a, (0.0, 1.0)
                if dest is not None:
                    tx, tz = dest.closest_point(j.x, j.z)
                    b = game_to_view(tx, j.y, tz)
                    # After the switch Tomba faces along the destination plane's line: the way
                    # it is drawn, or the reverse - Up keeps it when cell flag 0x10 is set, Down
                    # when it is clear (the port's SetDestinationPlane: profileYaw).
                    sign = 1 if (j.direction == "up") == j.facing else -1
                    toward = (sign * dest.dir[1], sign * dest.dir[0])
                top = (a[0], a[1] + POST, a[2])
                if arrow_model is not None:
                    hints.append((a, b, toward, (g.dir[1], g.dir[0]), j, entry, index))
                else:
                    _arrow(lines, a, b, JUNCTION_UP if j.direction == "up" else JUNCTION_DOWN, toward)
                lines.samples.append((a[0], a[1] + POST, a[2], entry, ("junction", index)))
        if style.links:
            _links(lines, entry, g, geoms, bounds, style.kinds)
        if style.baselines:
            a = game_to_view(g.x1, g.baseline_y, g.z1)
            b = game_to_view(g.x2, g.baseline_y, g.z2)
            if inside(bounds, a) or inside(bounds, b):
                lines.line(a, b, BASELINE_COLOR)
                dx, dz = b[0] - a[0], b[2] - a[2]
                length = math.hypot(dx, dz)
                if length:
                    ux, uz = dx / length, dz / length
                    for sign in (1, -1):
                        lines.line(
                            b,
                            (
                                b[0] - ux * ARROW_HEAD - uz * ARROW_HEAD * 0.5 * sign,
                                b[1],
                                b[2] - uz * ARROW_HEAD + ux * ARROW_HEAD * 0.5 * sign,
                            ),
                            BASELINE_COLOR,
                        )
        if style.cells:
            for slot in g.slots:
                ys = sorted(entry.path[r].pos for r in slot.records if r < len(entry.path))
                y = ys[len(ys) // 2] if ys else g.baseline_y
                ox, oz = g.origin
                x0, z0 = ox + 64 * slot.col, oz + 64 * slot.row
                corners = [
                    game_to_view(x0, y, z0),
                    game_to_view(x0 + 64, y, z0),
                    game_to_view(x0 + 64, y, z0 + 64),
                    game_to_view(x0, y, z0 + 64),
                ]
                if not inside(bounds, corners[0]):
                    continue
                for k in range(4):
                    lines.line(corners[k], corners[(k + 1) % 4], CELL_COLOR)
        labels = len(lines.labels)
        if style.kinds:
            _kind_labels(lines, g, area, wanted, style.walls, bounds)
        if style.numbers and len(lines.labels) == labels:
            mx, mz = (g.x1 + g.x2) / 2, (g.z1 + g.z2) / 2
            lines.labels.append(
                (game_to_view(mx, g.baseline_y, mz), str(g.number), scld_render.entry_color(entry.index))
            )
        lines.ranges[entry.index] = (first, len(lines.surface) - first)
        lines.vranges[entry.index] = (vfirst, len(lines.vertical) - vfirst)
    # The game has one player-following controller with two model parts,
    # not a pair per table cell. Collapse adjacent/reciprocal records into
    # one editor hint location, with an explicit selected input direction.
    # Linked through any member: a row of switch cells is one location even
    # when its ends are further apart than the reach (Golden Tower's five).
    clusters = []
    for hint in hints:
        near = [c for c in clusters if any(np.linalg.norm(np.array(h[0]) - hint[0]) <= 110 for h in c)]
        merged = [hint] + [h for c in near for h in c]
        clusters = [c for c in clusters if not any(c is n for n in near)] + [merged]
    # Colours of the switches: purple in both directions along the main plane (the one whose line
    # has the row of switch cells), yellow in one direction into the target plane, pointing away
    # from the switch.
    for cluster in clusters:
        counts = {}
        for h in cluster:
            counts[h[5].index] = counts.get(h[5].index, 0) + 1
        main = min(counts, key=lambda i: (-counts[i], i))
        mains = [h for h in cluster if h[5].index == main]
        centre = np.mean([h[0] for h in cluster], axis=0)
        top = centre + (0, POST, 0)
        fx, fz = mains[0][3]
        norm = math.hypot(fx, fz) or 1.0
        shift = np.array((fx, 0.0, fz)) / norm * TWO_WAY_SHIFT
        # Two copies back to back, shafts overlapping over the post.
        for sign in (1, -1):
            _native_arrow(lines, arrow_model, 11, top + (0, 1, 0) + sign * shift, (sign * fx, sign * fz))
        dest = geoms.get(mains[0][4].dest)
        if dest is None:
            continue
        ends = [np.array(game_to_view(dest.x1, 0, dest.z1)), np.array(game_to_view(dest.x2, 0, dest.z2))]
        far = max(ends, key=lambda p: math.hypot(p[0] - centre[0], p[2] - centre[2]))
        tx, tz = dest.dir[1], dest.dir[0]
        if tx * (far[0] - centre[0]) + tz * (far[2] - centre[2]) < 0:
            tx, tz = -tx, -tz
        _native_arrow(lines, arrow_model, 12, top - (0, 1, 0), (tx, tz))
    return lines


def _link_labels(lines, a, b, text, rgb):
    """The two planes a link joins, along it. Ends that meet have no line to name."""
    a, b = np.array(a, dtype=float), np.array(b, dtype=float)
    length = float(np.linalg.norm(b - a))
    if length < TICK:
        return
    count = math.ceil(length / LABEL_EVERY)
    for n in range(count):
        lines.labels.append((tuple(a + (b - a) * (n + 0.5) / count), text, rgb))


def _links(lines, entry, g, geoms, bounds, named=False):
    """The plane reached off each end of this one (ls / le), and redirect cells."""
    inside = scld_render.contains
    ends = ((0, entry.ls, (g.x1, g.z1)), (1, entry.le, (g.x2, g.z2)))
    for end, number, (sx, sz) in ends:
        other = geoms.get(number)
        if not number or other is None:
            continue
        near = min(
            (0, 1), key=lambda k: math.hypot((other.x1, other.x2)[k] - sx, (other.z1, other.z2)[k] - sz)
        )
        key = frozenset(((entry.index, end), (other.entry.index, near)))
        if key in lines.linked:
            continue
        lines.linked.add(key)
        a = game_to_view(sx, g.end_height(end), sz)
        b = game_to_view((other.x1, other.x2)[near], other.end_height(near), (other.z1, other.z2)[near])
        if inside(bounds, a):
            lines.line(a, b, LINK_COLOR)
            if named:
                back = (other.entry.ls, other.entry.le)[near] == g.number
                _link_labels(lines, a, b, f"P{g.number} {'↔' if back else '→'} P{number}", LINK_COLOR)
    told = set()  # a row of cells redirecting to one plane is named once
    for r in g.redirects:
        other = geoms.get(r.dest)
        if other is None:
            continue
        tx, tz = other.closest_point(r.x, r.z)
        a = game_to_view(r.x, g.baseline_y, r.z)
        if inside(bounds, a):
            b = game_to_view(tx, other.baseline_y, tz)
            lines.line(a, b, REDIRECT_COLOR)
            if named and r.dest not in told and math.dist(a, b) >= TICK:
                told.add(r.dest)
                _link_labels(lines, a, b, f"P{g.number} → P{r.dest}", REDIRECT_COLOR)


def add_town(lines, planes, transform=lambda p: p, plain=False):
    """Town planes as outlines, each in its kind's colour, or with `plain` in the two collision
    colours of the level editor.
    """
    for plane in planes:
        rgb = (
            TOWN_COLORS.get(plane.kind, TOWN_COLORS["other"])
            if not plain
            else (
                PLAIN_WALL
                if plane.kind == "wall"
                else TOWN_COLORS["door"] if plane.kind == "door" else PLAIN_SURFACE
            )
        )
        corners = [transform(p) for p in plane.outline()]
        for k, corner in enumerate(corners):
            if plain and rgb == PLAIN_SURFACE:
                lines.faint.extend((corner, corners[(k + 1) % len(corners)]))
                lines.faint_colors.extend((rgb, rgb))
            else:
                lines.line(corner, corners[(k + 1) % len(corners)], rgb)
        if plane.kind in FILLED and len(corners) >= 3:
            for k in range(1, len(corners) - 1):
                lines.fills.extend((corners[0], corners[k], corners[k + 1]))
                lines.fill_colors.extend((rgb,) * 3)
    return lines


class Overlay:
    """Both layers on the GPU, drawn in their passes."""

    def __init__(self):
        self._layers = [
            [
                QOpenGLVertexArrayObject(),
                QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer),
                QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer),
                0,
            ]
            for _ in range(5)
        ]
        self._pending = None
        self._buried, self._depth, self._depth_size = 0.0, None, None

    def set(self, lines, scale):
        self._pending = lines.arrays(scale)
        self._buried = BURIED / scale if getattr(lines, "buried", False) else 0.0
        arrows = self._pending[3][0]
        if len(arrows):
            self._arrow_points = np.ones((len(arrows), 4), dtype=np.float32)
            self._arrow_points[:, :3] = arrows
        else:
            self._arrow_points = None

    def clear(self):
        self.set(Lines(), 1.0)

    def has_lines(self):
        if self._pending is not None:
            return any(len(p) for p, _c in self._pending)
        return any(layer[3] for layer in self._layers)

    def sync(self):
        if self._pending is None:
            return
        for layer, (positions, colors) in zip(self._layers, self._pending):
            vao, vbo, cbo, _count = layer
            if not vao.isCreated():
                vao.create()
            vao.bind()
            for buffer, array, location in ((vbo, positions, 0), (cbo, colors, 1)):
                if not buffer.isCreated():
                    buffer.create()
                buffer.bind()
                data = np.ascontiguousarray(array, dtype=np.float32)
                buffer.allocate(data.tobytes(), data.nbytes)
                GL.glEnableVertexAttribArray(location)
                GL.glVertexAttribPointer(location, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
            vao.release()
            layer[3] = len(positions)
        self._pending = None

    def _arrows_visible(self, mvp):
        """Skip the private depth pass if every triangle is outside a clip plane."""
        if mvp is None:
            return True
        clip = self._arrow_points @ np.asarray(mvp.data(), np.float32).reshape(4, 4)
        xyz, w = clip[:, :3], clip[:, 3:4]
        # A triangle may cross the screen even if no vertex is inside it.
        outside = (xyz > w).reshape(-1, 3, 3).all(axis=1) | (xyz < -w).reshape(-1, 3, 3).all(axis=1)
        return not outside.any(axis=1).all()

    def _scene_depth(self, program, mvp):
        """Hand the program the depth drawn so far. False in a flat view, where nothing is nearer by perspective."""
        rows = np.array(mvp.data(), dtype=np.float64).reshape(4, 4).T
        length = float(rows[3, :3] @ rows[3, :3])
        if length < 1e-12:
            return False
        ratio = float(rows[2, :3] @ rows[3, :3]) / length  # z = ratio * w + rest
        x, y, width, height = (int(v) for v in GL.glGetIntegerv(GL.GL_VIEWPORT))
        GL.glActiveTexture(GL.GL_TEXTURE0 + DEPTH_UNIT)
        if self._depth is None:
            self._depth = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._depth)
        if self._depth_size != (width, height):
            GL.glTexImage2D(
                GL.GL_TEXTURE_2D,
                0,
                GL.GL_DEPTH_COMPONENT24,
                width,
                height,
                0,
                GL.GL_DEPTH_COMPONENT,
                GL.GL_FLOAT,
                None,
            )
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
            self._depth_size = width, height
        GL.glCopyTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, x, y, width, height)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        program.setUniformValue("sceneDepth", DEPTH_UNIT)
        program.setUniformValue("sceneDepthOrigin", QVector2D(x, y))
        program.setUniformValue("depthTerms", QVector2D(ratio, float(rows[2, 3] - ratio * rows[3, 3])))
        return True

    def draw(self, program, surface=True, vertical=True, mvp=None, gl=GL):
        """Draw with `program` bound, untextured, taking colour per vertex
        and opacity from its `alpha` uniform."""
        self.sync()
        wanted = (
            (self._layers[0], SURFACE_ALPHA, surface, GL.GL_LINES),
            (self._layers[1], VERTICAL_ALPHA, vertical, GL.GL_LINES),
            (self._layers[2], FILL_ALPHA, surface, GL.GL_TRIANGLES),
            (self._layers[4], FAINT_ALPHA, surface, GL.GL_LINES),
        )
        if not any(layer[3] and on for layer, _a, on, _m in wanted) and not (surface and self._layers[3][3]):
            return
        gl.glDepthMask(GL.GL_FALSE)
        gl_profile.set_line_width(LINE_WIDTH)
        blend, cull = gl.glIsEnabled(GL.GL_BLEND), gl.glIsEnabled(GL.GL_CULL_FACE)
        gl.glEnable(GL.GL_BLEND)
        gl.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        gl.glDisable(GL.GL_CULL_FACE)
        buried = self._buried if self._buried and mvp is not None and self._scene_depth(program, mvp) else 0.0
        for func, scale in ((GL.GL_LESS, 1.0), (GL.GL_GREATER, HIDDEN)):
            gl.glDepthFunc(func)
            program.setUniformValue("buriedRange", buried if func == GL.GL_GREATER else 0.0)
            program.setUniformValue("hiddenFadeRange", 12.0 if func == GL.GL_GREATER else 0.0)
            for (vao, _vbo, _cbo, count), alpha, on, mode in wanted:
                if not (on and count):
                    continue
                program.setUniformValue("alpha", alpha * scale)
                vao.bind()
                gl.glDrawArrays(mode, 0, count)
                vao.release()
        program.setUniformValue("buriedRange", 0.0)
        if surface and self._layers[3][3] and self._arrows_visible(mvp):
            from gui.widgets.collision_models import NativeModelPass

            if not hasattr(self, '_model_pass'):
                self._model_pass = NativeModelPass()
            self._model_pass.draw(program, self._layers[3][0], self._layers[3][3])
        program.setUniformValue("hiddenFadeRange", 0.0)
        gl.glDepthFunc(GL.GL_LESS)
        if not blend:
            gl.glDisable(GL.GL_BLEND)
        if cull:
            gl.glEnable(GL.GL_CULL_FACE)
        gl.glDepthMask(GL.GL_TRUE)
        program.setUniformValue("alpha", 1.0)
        if gl is not GL:
            gl_draw.check_errors()

    def draw_surface(self, first, count, layer=0):
        """Part of the surface (layer 0) or vertical (1) layer drawn again, for a highlight."""
        vao, _vbo, _cbo, total = self._layers[layer]
        if count <= 0 or first >= total:
            return
        vao.bind()
        GL.glDrawArrays(GL.GL_LINES, first, min(count, total - first))
        vao.release()
