"""A sprite's position on its texture page, for the Texture panel.

The panel (gui/widgets/texture_panel.py) shows one polygon's page, palette and UVs. A sprite is
several pieces instead, and a captured effect several polygons. This converts both to the record
used by the panel: the page and palette of the first piece, with every piece on that page outlined.
"""

from gui.level.drawing import pickup_sprites as p
from formats.sprites.sprt_parser import load_sprt
from psx import vram as psx_vram

_banks = {}


def _sprites(scene, name):
    """The decoded sprites of the area's 'resident' or 'area' bank, cached."""
    key = (id(scene), name)
    if key not in _banks:
        where = scene.resident.get(p.RESIDENT_SPRT_ID) if name == "resident" else None
        if name == "area" and scene.by_id.get(p.AREA_SPRT_ID) is not None:
            where = (scene.dat_start, scene.by_id[p.AREA_SPRT_ID])
        try:
            _banks[key] = load_sprt(scene.dat_path, where[0], *where[1]).sprites if where else ()
        except Exception:
            _banks[key] = ()
        if len(_banks) > 8:
            _banks.pop(next(iter(_banks)))
    return _banks[key]


def _box(rings):
    us = [u for ring in rings for u, _v in ring]
    vs = [v for ring in rings for _u, v in ring]
    u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
    return [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]


def _polygon(label, entries):
    """entries: [(page word, palette address, ring)] -> one polygon record.

    Only the pieces on the first piece's page are ringed: the panel shows one
    page at a time."""
    if not entries:
        return None
    page, clut, _ring = entries[0]
    rings = [ring for pg, _c, ring in entries if psx_vram.page_origin(pg) == psx_vram.page_origin(page)]
    return {
        "page": page,
        "clut": clut,
        "texels": _box(rings),
        "rings": rings,
        "address": 0,
        "first_face": None,
        "label": label,
    }


def _animated(steps, loops):
    """One polygon record for a run of (polygon, ticks) steps: the first
    step's own fields, plus `steps` for the panel to play (see
    TexturePanel._resolve). None when no step has any art."""
    steps = [(sub, ticks) for sub, ticks in steps if sub is not None]
    if not steps:
        return None
    return dict(steps[0][0], steps=steps, loops=loops)


MAX_POLYGONS = 300  # a whole room is thousands of faces: not one picture


def _faces_of(polygons, instance):
    low = instance.first_face
    return [p for p in polygons if low <= p["first_face"] < low + instance.face_count]


def geometry_polygon(viewer, index):
    """The polygon record of a selected object drawn as geometry, or None.

    Every face of it is ringed on the page of its first one. A recorded effect
    is a run of instances shown one a tick, so those become the steps."""
    polygons = (viewer.model_data or {}).get("polygons") or ()
    instances = viewer.instances
    if not polygons or index is None or not 0 <= index < len(instances):
        return None
    frames = dict.fromkeys(next((f for f in getattr(viewer, "_flips", ()) if index in f), (index,)))
    steps = []
    for number in frames:
        faces = _faces_of(polygons, instances[number])
        if len(faces) > MAX_POLYGONS:
            return None
        steps.append(
            (
                _polygon(
                    f"object {number}",
                    [(p["page"], p["clut"], [tuple(t) for t in p["texels"]]) for p in faces],
                ),
                1,
            )
        )
    return _animated(steps, True)


def polygon_for(scene, instance, tick=0):
    """The polygon record for the sprite of `instance`, or None.

    It includes every step of the animation, so the panel can follow it.
    """
    art = getattr(instance, "art", None)
    if art is not None and art.frames and instance.drawn_as_sprite:
        sprites = _sprites(scene, art.bank)
        steps = []
        for step in art.frames:
            if not 0 <= step.frame < len(sprites):
                continue
            entries = []
            for piece in sprites[step.frame].pieces:
                u, v = piece.u0, piece.v0
                clut = (
                    psx_vram.clut_address(art.clut)
                    if getattr(art, "recolored", False)
                    else piece.clut_address
                )
                entries.append(
                    (
                        piece.pg,
                        clut,
                        [(u, v), (u + piece.ww, v), (u + piece.ww, v + piece.hh), (u, v + piece.hh)],
                    )
                )
            steps.append((_polygon(f"sprite {step.frame}", entries), step.ticks))
        return _animated(steps, art.loops)
    frames = getattr(scene, "captured_billboards", {}).get(instance.index)
    if frames:
        steps = [
            (
                _polygon(
                    "captured effect",
                    [
                        (page, psx_vram.clut_address(clut), [tuple(uv) for uv in uvs])
                        for _corners, uvs, _colours, clut, _blended, page in polys
                    ],
                ),
                1,
            )
            for polys in frames
        ]
        return _animated(steps, True)
    return None
