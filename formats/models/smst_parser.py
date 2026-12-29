"""SMST (model set) parser: characters, items and everything else that moves.

    header (4 bytes):
        zero   : u16   always 0. An MDAT has its row count here, which is never 0
        count  : u16   how many groups follow

    pointer table: u32 per group, bytes from the start of the file. The groups follow the
        table back to back.

    each group:
        tris   : u16
        quads  : u16
        twelve zero bytes (an MDAT group does not have these)
        then 36-byte triangles and 44-byte quads

A packet is a GPU primitive: a tag word, r, g, b and the draw code, then vertices and UVs. It is the
same as in formats/level_geometry/mdat.py.

Every group is modelled around its own origin, so without a pose all parts are drawn on top of each
other. The pose comes from animation files (formats/animation/).

Some models, such as Tomba's suits and the townspeople, use textures from AREA_01, which is always
loaded. They need that VRAM merged into the area's own; see
MainWindow._load_area_vram_bytes(merge_common=True).
"""

import struct
from dataclasses import dataclass

from psx import draw_order
from psx import vram as psx_vram
from formats.archive.format_detect import FormatError, smst_groups
from gui.i18n import tr as _tr

TRI_SIZE = 36
QUAD_SIZE = 44
GROUP_HEADER = 16

# Draw codes and what they mean, from the PSX draw-mode manual by way of
# formats/level_geometry/mdat.py - 1 marks a semi-transparent primitive.
TRIANGLES = {32: 0, 34: 0, 37: 0, 38: 0, 39: 0, 48: 0, 50: 1, 52: 0, 54: 1}
QUADS = {40: 0, 42: 0, 44: 0, 45: 0, 46: 0, 47: 0, 56: 0, 58: 1, 60: 0, 62: 1}

# Byte offsets inside a packet, counted from the draw code (packet + 3), as in
# formats/level_geometry/mdat.py. Each vertex is (x, y, z) and each UV (u, v), in the renderer's
# order.
TRI_VERTS = ((17, 15, 13), (19, 23, 21), (29, 27, 25))
TRI_UVS = ((5, 6), (9, 10), (31, 32))
# The byte and nibble with each vertex's colour: (r, g, b, low_nibble). A negative offset reads the
# packet's own colour word, just before the draw code.
TRI_COLORS = ((-3, -2, -1, 0), (1, 2, 3, 0), (1, 2, 3, 1))

QUAD_VERTS = ((33, 31, 29), (21, 19, 17), (23, 27, 25), (35, 39, 37))
QUAD_UVS = ((13, 14), (5, 6), (9, 10), (15, 16))
QUAD_COLORS = ((1, 2, 3, 0), (-3, -2, -1, 0), (-3, -2, -1, 1), (1, 2, 3, 1))

# UVs are resolved against the VRAM atlas by psx.vram.atlas_uv,
# which both this and formats/level_geometry/mdat.py call - see its docstring for why
# it aims at the middle of a texel.


@dataclass
class SMSTGroup:
    """One part of the model, and where its faces landed in the shared
    vertex and face arrays."""

    index: int
    offset: int  # bytes from the start of the blob
    tris: int
    quads: int
    size: int
    first_vertex: int = 0
    vertex_count: int = 0
    first_face: int = 0
    face_count: int = 0
    first_polygon: int = 0
    polygon_count: int = 0
    bounds: tuple = ()  # (x0, x1, y0, y1, z0, z1), () when empty

    @property
    def empty(self):
        return not self.face_count

    @property
    def centre(self):
        if not self.bounds:
            return (0.0, 0.0, 0.0)
        x0, x1, y0, y1, z0, z1 = self.bounds
        return ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)

    @property
    def radius(self):
        if not self.bounds:
            return 0.0
        x0, x1, y0, y1, z0, z1 = self.bounds
        return max(x1 - x0, y1 - y0, z1 - z0) / 2


def _clut_address(word):
    """Byte address in VRAM of a packet's palette. The CLUT attribute
    packs x / 16 into the low 6 bits and y into the next 9 - the same
    thing psx/vram.py spells out, kept here in the form
    formats/level_geometry/mdat.py uses so both read one CLUT the same way."""
    bits = bin(word)[2:].zfill(16)
    x = int(bits[10:], 2) << 4
    y = int(bits[1:10], 2)
    return x * 2 + y * 0x800


def _color(data, ind, r, g, b, low):
    """One vertex's colour, as three floats. The nibbles are 0-15 and 9 is neutral, as in
    formats/level_geometry/mdat.py.
    """
    out = []
    for offset in (r, g, b):
        value = data[ind + offset]
        out.append(f"{(value & 0x0F if low else value >> 4) / 9:.6f}")
    return out


def _read_packets(data, at, count, stride, layout, codes, model, group):
    """Decode `count` packets of one kind and add them to `model`, in the same arrays as
    formats/level_geometry/mdat.py, so both feed the same viewer.

    Each packet also gets a record in model['polygons'] for gui/widgets/polygon_pick.py. Its
    'address' is absolute in the DAT.
    """
    from game.visuals.texture_window import MODEL, QUAD

    verts, uvs, colors = layout
    kind = "tri" if len(verts) == 3 else "quad"
    for slot in range(count):
        ind = at + 3
        code = data[ind]
        transparent = bool(codes.get(code, 0))
        # The page byte has the blend mode in the bits above the page number. Most semi-transparent
        # surfaces use a half-and-half mix.
        blend = (data[ind + 11] >> 5) & 3
        page = data[ind + 11] & 0x1F
        clut = _clut_address(struct.unpack_from("<h", data, ind + 7)[0])

        base = len(model["vertices"])
        packet_uvs = []
        for (ox, oy, oz), (ou, ov), (cr, cg, cb, low) in zip(verts, uvs, colors):
            x = struct.unpack_from("<h", data, ind + ox)[0]
            y = struct.unpack_from("<h", data, ind + oy)[0]
            z = struct.unpack_from("<h", data, ind + oz)[0]
            model["vertices"].append([x, -y, z])  # Y up, as MDAT does
            model["vertex_colors"].append(_color(data, ind, cr, cg, cb, low))
            model["texture_coords"].append(psx_vram.atlas_uv(data[ind + ou], data[ind + ov], page))
            packet_uvs.append((data[ind + ou], data[ind + ov]))

        info = (page, clut, transparent, blend)
        # The top byte of the second colour word: flags an area's cell
        # drawer reads, as in formats/level_geometry/mdat.py - game/visuals/texture_window.py.
        flags = data[ind + 4] | MODEL
        first_face = len(model["faces"])
        if len(verts) == 3:
            model["faces"].append([base + 2, base + 1, base])
            model["texture_info"].append(info)
            model.setdefault("face_flags", []).append(flags)
            model["tri_count"] += 1
        else:
            model["faces"].append([base + 2, base + 1, base])
            model["faces"].append([base + 3, base + 2, base])
            model["texture_info"].extend((info, info))
            model.setdefault("face_flags", []).extend([flags | QUAD] * 2)
            model["quad_count"] += 1
        model["polygons"].append(
            {
                "index": len(model["polygons"]),
                "group": group.index,
                "kind": kind,
                "slot": slot,
                # Absolute in the DAT, so it can be typed into a hex editor.
                "address": model["address"] + at,
                "type": code,
                "first_vertex": base,
                "vertex_count": len(verts),
                "first_face": first_face,
                "face_count": len(model["faces"]) - first_face,
                "page": page,
                "clut": clut,
                "transparent": transparent,
                "blend": blend,
                "texels": packet_uvs,
                "flags": flags & 0xFF,
            }
        )
        at += stride


def packet_textures(data, at, tris, quads, pages=None):
    """UVs and CLUTs of consecutive PSX packets shared by SMST and MDAT."""
    for count, stride, uvs in ((tris, TRI_SIZE, TRI_UVS), (quads, QUAD_SIZE, QUAD_UVS)):
        for ind in range(at + 3, at + count * stride, stride):
            page = data[ind + 11] & 0x1F
            if pages is None or page in pages:
                yield {
                    "page": page,
                    "clut": psx_vram.clut_address(struct.unpack_from("<H", data, ind + 7)[0]),
                    "texels": [(data[ind + u], data[ind + v]) for u, v in uvs],
                }
        at += count * stride


def texture_polygons(data, pages=None):
    """Read texture references for selected pages without building meshes."""
    for _, offset, tris, quads, _ in smst_groups(data):
        yield from packet_textures(data, offset + GROUP_HEADER, tris, quads, pages)


def parse_smst(data, address=0):
    """Every part of one SMST blob, decoded into the same model dict as in
    formats/level_geometry/mdat.py, with a `groups` list of the slice that belongs to each part.
    Raises FormatError if the blob isn't an SMST.
    """
    walked = smst_groups(data)

    model = {
        "vertices": [],
        "vertex_colors": [],
        "faces": [],
        "texture_coords": [],
        "texture_info": [],
        "polygons": [],
        "tri_count": 0,
        "quad_count": 0,
        "groups": [],
        "address": address,
        "size": len(data),
    }

    for index, offset, tris, quads, size in walked:
        group = SMSTGroup(
            index=index,
            offset=offset,
            tris=tris,
            quads=quads,
            size=size,
            first_vertex=len(model["vertices"]),
            first_face=len(model["faces"]),
            first_polygon=len(model["polygons"]),
        )
        at = offset + GROUP_HEADER
        _read_packets(data, at, tris, TRI_SIZE, (TRI_VERTS, TRI_UVS, TRI_COLORS), TRIANGLES, model, group)
        _read_packets(
            data,
            at + tris * TRI_SIZE,
            quads,
            QUAD_SIZE,
            (QUAD_VERTS, QUAD_UVS, QUAD_COLORS),
            QUADS,
            model,
            group,
        )

        group.polygon_count = len(model["polygons"]) - group.first_polygon
        group.vertex_count = len(model["vertices"]) - group.first_vertex
        group.face_count = len(model["faces"]) - group.first_face
        own = model["vertices"][group.first_vertex :]
        if own:
            group.bounds = (
                min(v[0] for v in own),
                max(v[0] for v in own),
                min(v[1] for v in own),
                max(v[1] for v in own),
                min(v[2] for v in own),
                max(v[2] for v in own),
            )
        model["groups"].append(group)

    model["face_levels"] = draw_order.face_levels(model, "group")
    return model


# Where to find an edit that is not on the disc yet. MainWindow sets this to look in its
# pending_file_edits. Every view loads its models through here, so they all show the same edit, and
# none after it is reverted.
_pending_source = None


def set_pending_source(lookup):
    """`lookup(address) -> bytes or None` for unsaved edits."""
    global _pending_source
    _pending_source = lookup


def pending_blob(address):
    return _pending_source(address) if _pending_source else None


def read_smst_bytes(dat_file_path, address, size):
    """The bytes of the SMST at `address`: a staged edit if there is one, otherwise the disc's.

    Always read them through this. A paste based on the disc's bytes would lose the edits made
    before it.
    """
    data = pending_blob(address)
    if data is not None:
        return bytes(data)
    if not size:
        raise FormatError(_tr("no size for this entry, so there is no blob to read"))
    with open(dat_file_path, "rb") as f:
        f.seek(address)
        return f.read(size)


def load_smst(dat_file_path, address, size):
    """Read and parse the SMST blob at `address` in the DAT.

    An edit staged but not yet saved wins over what the file holds, so
    what is on screen is what would be written."""
    return parse_smst(read_smst_bytes(dat_file_path, address, size), address=address)


def model_bounds(model):
    """(x0, x1, y0, y1, z0, z1) over every part, or None."""
    verts = model.get("vertices") if model else None
    if not verts:
        return None
    return (
        min(v[0] for v in verts),
        max(v[0] for v in verts),
        min(v[1] for v in verts),
        max(v[1] for v in verts),
        min(v[2] for v in verts),
        max(v[2] for v in verts),
    )
