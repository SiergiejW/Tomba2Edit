"""Copies one part of an SMST over another.

A part is a self-contained run of drawing packets, so copying it means copying its bytes and
rebuilding the table of offsets at the start of the file.

The textures do not come along: the packets name addresses in VRAM. A part from another area will
use whatever this one has there. paste_group() reports which pages and palettes it needs.
"""

import struct

from formats.archive.format_detect import FormatError, smst_groups
from gui.i18n import tr as _tr

GROUP_HEADER = 16
TRI_SIZE = 36
QUAD_SIZE = 44

# The copied part, shared by the whole application, so that it can be pasted into another model.
_CLIPBOARD = None


def clipboard():
    return _CLIPBOARD


def set_clipboard(clip):
    global _CLIPBOARD
    _CLIPBOARD = clip


def _bodies(data):
    """Every group's bytes, taken as the whole run to the next group.

    Some groups are longer than their packet counts say: group 14 of Tomba's model has no faces and
    still takes 504 bytes. Those bytes have to be kept.
    """
    walked = smst_groups(data)
    starts = sorted({offset for _i, offset, *_rest in walked})
    out = []
    for _i, offset, _tris, _quads, _size in walked:
        # next distinct start: an aliased group repeats its original's bytes
        later = [s for s in starts if s > offset]
        out.append(bytes(data[offset : later[0] if later else len(data)]))
    return out


def copy_group(data, index):
    """One part that can be pasted into another model.

    Stores the original bytes, so nothing is lost, including data the parser does not read.
    """
    walked = smst_groups(data)
    if not 0 <= index < len(walked):
        raise FormatError(_tr('there is no group {0} in this SMST').format(index))
    _i, _offset, tris, quads, size = walked[index]
    return {"index": index, "tris": tris, "quads": quads, "size": size, "bytes": _bodies(data)[index]}


def group_faces(clip):
    """(page, clut) for every packet in a copied part.

    What the caller needs to warn about: these are VRAM addresses, and
    they mean whatever the destination area's VRAM holds at them."""
    body = clip["bytes"]
    out = []
    at = GROUP_HEADER
    for count, stride in ((clip["tris"], TRI_SIZE), (clip["quads"], QUAD_SIZE)):
        for _ in range(count):
            ind = at + 3
            page = body[ind + 11] & 0x1F
            word = struct.unpack_from("<h", body, ind + 7)[0]
            bits = bin(word & 0xFFFF)[2:].zfill(16)
            clut = (int(bits[10:], 2) << 4) * 2 + int(bits[1:10], 2) * 0x800
            out.append((page, clut))
            at += stride
    return out


def empty_body():
    """A group that draws nothing: the 16-byte header and no packets. The disc has such groups too.
    The group stays in place, because an animation moves limb n through group n.
    """
    return bytes(GROUP_HEADER)


def clear_group(data, index):
    """`data` with group `index` emptied. Returns (new blob, note)."""
    bodies = bodies_of(data)
    if not 0 <= index < len(bodies):
        raise FormatError(_tr('there is no group {0} in this SMST').format(index))
    # Counted from the headers, not from the body lengths: a group can
    # be hundreds of bytes long and still declare no faces (see
    # _bodies), and one of those is not geometry.
    if not any(any(struct.unpack_from("<HH", b, 0)) for i, b in enumerate(bodies) if i != index):
        raise FormatError(
            _tr(
                "this is the only part with geometry. Without it the file would not be a valid "
                "SMST"
            )
        )
    was = len(bodies[index])
    bodies[index] = empty_body()
    note = _tr(
        'part {0} now draws nothing - {1} bytes of packets removed. It keeps its place in the list, so the parts after it keep their numbers.'
    ).format(index, was)
    return rebuild(data, bodies), note


def rebuild(data, bodies):
    """A whole SMST blob from a list of group bodies, in order.

    The offset table is calculated again, because groups can change size.
    """
    count = len(bodies)
    table_end = 4 + count * 4
    offsets = []
    at = table_end
    for body in bodies:
        offsets.append(at)
        at += len(body)
    out = bytearray(struct.pack("<HH", 0, count))
    for offset in offsets:
        out += struct.pack("<I", offset)
    for body in bodies:
        out += body
    return bytes(out)


def bodies_of(data):
    """Every group in a blob, as bytes, in order."""
    return _bodies(data)


def packet_slots(body):
    """[(kind, offset in the body, size)] for every packet in a group,
    in the order they are stored - every triangle, then every quad."""
    tris, quads = struct.unpack_from("<HH", body, 0)
    out = []
    at = GROUP_HEADER
    for _ in range(tris):
        out.append(("tri", at, TRI_SIZE))
        at += TRI_SIZE
    for _ in range(quads):
        out.append(("quad", at, QUAD_SIZE))
        at += QUAD_SIZE
    return out


def _slot_of(body, kind, slot):
    """The position of one packet, by its number among packets of the same kind, as numbered by the
    parser.
    """
    same = [s for s in packet_slots(body) if s[0] == kind]
    if not 0 <= slot < len(same):
        raise FormatError(_tr('there is no {0} {1} in this part').format(kind, slot))
    return same[slot]


def duplicate_packet(data, group_index, kind, slot):
    """`data` with one face copied, the copy right after the original.

    Copying gives the new face a working draw code, page, palette and colour. Its UVs and vertices
    can be moved afterwards.
    """
    bodies = bodies_of(data)
    if not 0 <= group_index < len(bodies):
        raise FormatError(_tr('there is no group {0} in this SMST').format(group_index))
    body = bytearray(bodies[group_index])
    _kind, at, size = _slot_of(body, kind, slot)
    tris, quads = struct.unpack_from("<HH", body, 0)
    if kind == "tri":
        tris += 1
    else:
        quads += 1
    if tris > 0xFFFF or quads > 0xFFFF:
        raise FormatError(_tr("a group can have at most 65535 of each kind"))
    body[at + size : at + size] = body[at : at + size]
    struct.pack_into("<HH", body, 0, tris, quads)
    bodies[group_index] = bytes(body)
    note = _tr(
        'part {0} now has {1} tris and {2} quads. The copy sits on top of the original until it is moved.'
    ).format(group_index, tris, quads)
    return rebuild(data, bodies), note


def delete_packet(data, group_index, kind, slot):
    """`data` with one face removed."""
    bodies = bodies_of(data)
    if not 0 <= group_index < len(bodies):
        raise FormatError(_tr('there is no group {0} in this SMST').format(group_index))
    body = bytearray(bodies[group_index])
    _kind, at, size = _slot_of(body, kind, slot)
    tris, quads = struct.unpack_from("<HH", body, 0)
    if kind == "tri":
        tris -= 1
    else:
        quads -= 1
    del body[at : at + size]
    struct.pack_into("<HH", body, 0, tris, quads)
    bodies[group_index] = bytes(body)
    note = _tr(
        'part {0} now has {1} tris and {2} quads. The faces after it in the part have moved up one.'
    ).format(group_index, tris, quads)
    return rebuild(data, bodies), note


def paste_group(data, index, clip):
    """`data` with group `index` replaced by a copied part.

    Returns (new blob, note). The note lists the texture pages and palettes used by the part,
    because they are not copied with it.
    """
    bodies = bodies_of(data)
    if not 0 <= index < len(bodies):
        raise FormatError(_tr('there is no group {0} in this SMST').format(index))
    was = len(bodies[index])
    bodies[index] = clip["bytes"]
    blob = rebuild(data, bodies)
    faces = group_faces(clip)
    pages = sorted({p for p, _c in faces})
    cluts = sorted({c for _p, c in faces})
    note = _tr(
        "{0} tris and {1} quads, {2} bytes where the old part had {3}. It uses page(s) {4} and "
        "palette(s) {5}, which must be in this area's VRAM."
    ).format(
        clip['tris'],
        clip['quads'],
        len(clip['bytes']),
        was,
        ', '.join(str(p) for p in pages) or '-',
        ', '.join(f'0x{c:X}' for c in cluts) or '-',
    )
    return blob, note
