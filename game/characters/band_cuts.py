"""Cutting a texture into bands so that it fits the short gaps of video memory."""

import struct

import numpy as np

from formats.models import smst_edit
from game.characters.body_parts import _faces_only, sampled
from game.characters.costumes import SwapError
from game.levels import texture_migrate
from gui.i18n import tr as _tr


def in_bands(body):
    """A file's body with all its faces cut into short bands, which fit where tall art does not. The
    art from other areas is staged with it, so it is cut too. This makes two or three times as
    many faces, which is too many for a costume, so it is only used for characters placed in an
    area's free VRAM.
    """
    if not body.tile or body.vram is None:
        return body
    staged = {
        body_[at : at + size]
        for body_ in smst_edit.bodies_of(body.model)
        for _k, at, size in smst_edit.packet_slots(body_)
    } - set(body.keep)
    # cut from each picture's own top edge, so a picture two bodies share is cut alike
    body, cut = banded(body, staged, tile=body.tile, whole=body.paged)
    if cut:
        from dataclasses import replace

        now = {
            body_[at : at + size]
            for body_ in smst_edit.bodies_of(body.model)
            for _k, at, size in smst_edit.packet_slots(body_)
        }
        body = replace(
            body,
            tile=0,
            native=tuple((c, frozenset(v & now)) for c, v in body.native if v & now),
            note=body.note + _tr('; {0} face(s) cut into {1}-row bands').format(cut, BAND_ROWS),
        )
    return body


def _uv_faces(model):
    """[(page, clut, 2D UV triangles, packet bytes)] per packet of a model."""
    out = []
    for ind, uvs in texture_migrate._packets(model):
        page = model[ind + texture_migrate.PAGE_BYTE] & 0x1F
        word = struct.unpack_from("<H", model, ind + texture_migrate.CLUT_WORD)[0]
        corners = [(model[ind + ou], model[ind + ov]) for ou, ov in uvs]
        tris = (
            [corners[:3]]
            if len(corners) == 3
            else [[corners[0], corners[1], corners[2]], [corners[1], corners[3], corners[2]]]
        )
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


SLIM_FROM = 256  # minimum number of halfwords a quad must use to be slimmed
SLIM_SHARE = 0.65  # of its texels the strips may still need


def slimmed(source, packets=None, tile=256):
    """`source` with big textured quads that are mostly see-through, such as hair cards, cut into
    strips on the BAND_ROWS grid. Empty strips are dropped and the rest trimmed, so it looks the
    same but needs much less VRAM.

    Only quads in `packets` (all when None), and only where the strips need at most SLIM_SHARE of
    the quad's texels. Returns (Source, quads slimmed).
    """
    from dataclasses import replace
    from formats.animation import uv_anim
    from formats.blender.obj_exchange import _body
    from psx import gpu_packet as gp

    if source.vram is None:
        return source, 0
    pages, slim, out = {}, 0, []
    for body in smst_edit.bodies_of(source.model):
        body = _faces_only(body)
        kept = []
        for kind, at, size in smst_edit.packet_slots(body):
            raw = body[at : at + size]
            strips = None
            if kind == "quad" and (packets is None or raw in packets):
                strips = _strips(raw, source.vram, pages, uv_anim, gp, tile)
            if strips is None:
                kept.append(raw)
            else:
                kept += strips
                slim += 1
        out.append(_body(kept, body[: smst_edit.GROUP_HEADER]))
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
    opaque = words[pages[page][v0 : v1 + 1, u_lo : u_hi + 1]] != 0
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
    origin = v0 // tile * tile  # the grid banded() cuts on
    edges = [v0] + list(range(origin + ((v0 - origin) // BAND_ROWS + 1) * BAND_ROWS, v1, BAND_ROWS)) + [v1]
    for start, edge in zip(edges, edges[1:]):
        ends = [(side(v, 0), side(v, 1)) for v in (start, edge)]
        lo, hi = int(np.floor(min(e[0] for e in ends))), int(np.ceil(max(e[1] for e in ends)))
        us = np.arange(max(lo, u_lo), min(hi, u_hi) + 1)
        rows = np.arange(start, edge + 1)
        # texels the slanted sides leave out are not the card's
        drawn = np.array([[side(v, 0) - 0.5 <= u <= side(v, 1) + 0.5 for u in us] for v in rows])
        cols = np.flatnonzero((opaque[start - v0 : edge - v0 + 1, us - u_lo] & drawn).any(axis=0))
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


BAND_ROWS = 10  # texel rows per band; 11 with its closing row, which fits the short free areas


def banded(source, packets=None, tile=256, whole=(), height=BAND_ROWS):
    """`source` with its textured faces cut along the picture's `height`-row grid, each band with
    its own copy of the texels, so that every band can go into a different low hole in VRAM.
    Returns (Source, faces cut).

    Only faces in `packets` (all when None) are cut. Pictures are staged in cells of `tile` texels,
    and faces in `whole` read a whole page. A quad is cut as two triangles. New corners are rounded
    to whole units, which can shift the pieces beside them by up to half a texel. The source must
    include its art (vram).
    """
    from dataclasses import replace
    from formats.blender.obj_exchange import _body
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
            raw = body[at : at + size]
            if packets is not None and raw not in packets:
                rows.append((raw, None))
                continue
            cell = 256 if raw in whole else tile
            corners = gp.read_uvs(raw, 0, kind)
            left = min(u for u, _v in corners) // cell * cell
            origin = min(v for _u, v in corners) // cell * cell
            pieces = _bands(raw, kind, origin, height)
            cut += pieces is not None
            for piece in pieces or [raw]:
                k = gp.read_uvs(piece, 0, "tri" if len(piece) == 36 else "quad")
                lo, hi = min(v for _u, v in k), max(v for _u, v in k)
                lo, hi = lo - origin, hi - origin
                band = lo // height if hi > lo or lo % height else max(lo - 1, 0) // height
                rows.append(
                    (
                        piece,
                        (
                            gp.read_page(piece, 0, "tri" if len(piece) == 36 else "quad")[0],
                            left,
                            origin + band * height,
                        ),
                    )
                )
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
    free_pages = [
        pg
        for pg in range(32)
        if pg not in (30, 31)
        and not used[pg // 16 * 256 : pg // 16 * 256 + 256, pg % 16 * 64 : pg % 16 * 64 + 64].any()
        and not vram[pg // 16 * 256 : pg // 16 * 256 + 256, pg % 16 * 64 : pg % 16 * 64 + 64].any()
    ]
    shelf = height + 1
    cursor, moved = [0, 0, 0], {}  # free page index, halfword x, row
    for (page, left, top), (u0, u1) in sorted(boxes.items()):
        px, py = page % 16 * 64, page // 16 * 256
        h0, h1 = u0 // 4, u1 // 4
        width, height = h1 - h0 + 1, min(shelf, 256 - top)
        if cursor[1] + width > 64:
            cursor[1], cursor[2] = 0, cursor[2] + shelf
        if cursor[2] + shelf > 256:
            cursor[0], cursor[1], cursor[2] = cursor[0] + 1, 0, 0
        if cursor[0] >= len(free_pages):
            raise SwapError(_tr("There is not enough staging space for a copy of each band."))
        dest = free_pages[cursor[0]]
        dx, dy = dest % 16 * 64 + cursor[1], dest // 16 * 256 + cursor[2]
        vram[dy : dy + height, dx : dx + width] = vram[
            py + top : py + top + height, px + h0 : px + h0 + width
        ]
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
        out.append(_body(kept, body[: smst_edit.GROUP_HEADER]))
    return (replace(source, model=smst_edit.rebuild(None, out), vram=vram.astype("<u2").tobytes()), cut)


def _bands(raw, kind, origin=0, height=BAND_ROWS):
    """The pieces of one face cut on the band grid from row `origin`, each with its exact rows, or
    None if the face is inside one band.
    """
    from formats.blender.obj_exchange import ExchangeError, Face, _encode, _face

    face = _face(raw, kind, 0, "band")
    vs = [v for _u, v in face.uvs]
    lo, hi = min(vs), max(vs)
    cuts = list(range(origin + ((lo - origin) // height + 1) * height, hi, height))
    if not cuts:
        return None
    ring = [
        (np.array(p, float), np.array(uv, float), np.array(c if c is not None else (0, 0, 0), float))
        for p, uv, c in zip(face.vertices, face.uvs, face.colors)
    ]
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
            corners = [
                (tuple(int(round(x)) for x in p), (int(round(uv[0])), int(round(uv[1]))), tuple(c))
                for p, uv, c in poly
            ]
            fans = (
                [corners[:4]] + [[corners[0], corners[k], corners[k + 1]] for k in range(3, len(corners) - 1)]
                if len(corners) >= 4
                else [corners]
            )
            for part in fans:
                if len({p for p, _uv, _c in part}) < 3:
                    continue
                try:
                    pieces.append(
                        _encode(
                            Face(
                                tuple(p for p, _uv, _c in part),
                                tuple(uv for _p, uv, _c in part),
                                tuple(c for _p, _uv, c in part),
                                face.material,
                            ),
                            {},
                        )
                    )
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
