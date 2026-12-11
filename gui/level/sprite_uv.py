"""A sprite's place on its texture page, for the Texture panel.

A face of a model carries its page, palette and UVs (gui/widgets/texture_panel.py
shows them). A sprite carries the same things a different way: an SPRT frame is
a handful of pieces, each a rectangle of one page, and a captured effect is a
list of projected polygons with their own UVs. This turns either into the one
polygon record the panel reads - the page and palette of the first piece, every
piece on that page ringed.
"""
from gui.level import pickup_sprites as p
from formats.sprites.sprt_parser import load_sprt
from psx import vram as psx_vram

_banks = {}


def _sprites(scene, name):
    """The decoded sprites of the area's 'resident' or 'area' bank, cached."""
    key = (id(scene), name)
    if key not in _banks:
        where = (scene.resident.get(p.RESIDENT_SPRT_ID) if name == "resident"
                 else None)
        if name == "area" and scene.by_id.get(p.AREA_SPRT_ID) is not None:
            where = (scene.dat_start, scene.by_id[p.AREA_SPRT_ID])
        try:
            _banks[key] = (load_sprt(scene.dat_path, where[0], *where[1]).sprites
                           if where else ())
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
    rings = [ring for pg, _c, ring in entries
             if psx_vram.page_origin(pg) == psx_vram.page_origin(page)]
    return {"page": page, "clut": clut, "texels": _box(rings), "rings": rings,
            "address": 0, "first_face": None, "label": label}


def polygon_for(scene, instance, tick):
    """The polygon record of what `instance` is drawn from as a sprite, or None."""
    art = getattr(instance, "art", None)
    if art is not None and art.frames and instance.drawn_as_sprite:
        step = p.frame_at(art, tick)
        sprites = _sprites(scene, art.bank)
        if step is None or not 0 <= step.frame < len(sprites):
            return None
        entries = []
        for piece in sprites[step.frame].pieces:
            u, v = piece.u0, piece.v0
            clut = (psx_vram.clut_address(art.clut) if getattr(art, "recolored", False)
                    else piece.clut_address)
            entries.append((piece.pg, clut,
                            [(u, v), (u + piece.ww, v), (u + piece.ww, v + piece.hh),
                             (u, v + piece.hh)]))
        return _polygon(f"sprite {step.frame}", entries)
    frames = getattr(scene, "captured_billboards", {}).get(instance.index)
    if frames:
        polys = frames[tick % len(frames)]
        entries = [(page, psx_vram.clut_address(clut), [tuple(uv) for uv in uvs])
                   for _corners, uvs, _colours, clut, _blended, page in polys]
        return _polygon("captured effect", entries)
    return None
