"""Adds shards to TOMBA2.IMG and updates the IDX.

A chunk is a count, 12-byte shard records padded to 0x800, then the compressed shards. Adding one
makes the header longer, puts the new bytes at the end, and moves every later chunk's address in the
IDX.

A new shard is padded to a whole CD sector (0x800 bytes), like all the game's own.
"""

import os
import struct

from formats.textures import img_codec
from gui.i18n import tr as _tr

IDX_STRIDE = 0x800
HEADER_ROOM = 0x800
RECORD = 12
SECTOR = 0x800

# How many shards a chunk's header has room for.
MAX_SHARDS = (HEADER_ROOM - 4) // RECORD

# The most a chunk may be: the size of the game's buffer, which is the retail disc's largest chunk
# (AREA_22). Shards past it are never loaded. Every shard takes a whole sector, so use paint() and
# not add_shards() for anything the chunk already covers.
MAX_CHUNK = 0x53000


class IMGWriteError(ValueError):
    """Raised when a chunk or the IDX cannot be rewritten."""


def _round_up(value, to=SECTOR):
    return (value + to - 1) // to * to


def _pack(w, h, pixels):
    """One shard's pixels, compressed and padded to whole sectors."""
    if w <= 0 or h <= 0 or (w * h) % 2:
        raise IMGWriteError(
            _tr(
                "An image upload must contain an even number of halfwords: "
                "the game's LoadImage source must be 32-bit aligned. "
                "Expand the allocated texture rectangle before writing it."
            )
        )
    if len(pixels) != w * h * 2:
        raise IMGWriteError(
            _tr('a {0}x{1} shard is {2} bytes and this one is {3}').format(w, h, w * h * 2, len(pixels))
        )
    packed = img_codec.compress(pixels, w)
    # Belt and braces: a stream that copies from before its own
    # start decodes to whatever VRAM already held, which looks
    # perfect in the tool and wrong in game. compress() will not
    # emit one; this makes sure nothing ever ships if it does.
    if img_codec.reads_before_start(packed, w):
        raise IMGWriteError(
            _tr(
                "the {0}x{1} shard was compressed to an invalid stream that reads before its own "
                "start, so it was not written"
            ).format(w, h)
        )
    return packed + bytes(_round_up(len(packed)) - len(packed))


def _assemble(records, bodies):
    if len(records) > MAX_SHARDS:
        raise IMGWriteError(
            _tr("{0} shards do not fit in the 0x800-byte header, which has space for {1}").format(
                len(records), MAX_SHARDS
            )
        )
    out = bytearray(struct.pack("<I", len(records)))
    for (x, y, w, h, _packed), body in zip(records, bodies):
        out += struct.pack("<HHHHI", x, y, w, h, len(body))
    out += bytes(HEADER_ROOM - len(out))
    for body in bodies:
        out += body
    if len(out) > MAX_CHUNK:
        raise IMGWriteError(
            _tr(
                "the chunk would be {0:,} bytes and the game reads only the first {1:,}: every shard past that would be missing in game. Write into the chunk's existing shards (paint) or add fewer, larger ones."
            ).format(len(out), MAX_CHUNK)
        )
    return bytes(out)


def _bodies(chunk):
    shards, at = img_codec.read_chunk_header(chunk)
    bodies = []
    for _x, _y, _w, _h, packed in shards:
        bodies.append(chunk[at : at + packed])
        at += packed
    return list(shards), bodies


def recompressed(chunk):
    """`chunk` with every shard recompressed. This compressor reaches about 83% of the disc's size,
    which gives space in a chunk near MAX_CHUNK. Each shard must decode to exactly its old
    pixels.
    """
    shards, at = img_codec.read_chunk_header(chunk)
    records, bodies = [], []
    for x, y, w, h, packed in shards:
        pixels = bytes(img_codec.decompress(chunk, at, packed, w)[: w * h * 2])
        body = _pack(w, h, pixels)
        if bytes(img_codec.decompress(body, 0, len(body), w)[: w * h * 2]) != pixels:
            raise IMGWriteError(_tr("shard at ({0}, {1}) is different after recompression").format(x, y))
        records.append((x, y, w, h, 0))
        bodies.append(body)
        at += packed
    return _assemble(records, bodies)


def add_shards(chunk, new_shards):
    """`chunk` with `new_shards` appended.

    Each new shard is (x, y, w, h, raw pixels); the pixels are
    compressed here. Existing shards keep their original bytes - they
    are not recompressed, so nothing that already worked can be changed
    by a compressor that packs one byte differently."""
    records, bodies = _bodies(chunk)
    for x, y, w, h, pixels in new_shards:
        bodies.append(_pack(w, h, pixels))
        records.append((x, y, w, h, 0))
    return _assemble(records, bodies)


def merged(shards):
    """`shards` with adjacent rectangles joined into one.

    Every shard uses at least one sector, so one 16x16 shard is much smaller than sixteen 16x1
    palettes.
    """
    shards = list(shards)
    while True:
        for i, (x, y, w, h, p) in enumerate(shards):
            joined = None
            for j, (xx, yy, ww, hh, q) in enumerate(shards):
                if i == j:
                    continue
                if y == yy and h == hh and x + w == xx:
                    rows = (
                        p[r * w * 2 : (r + 1) * w * 2] + q[r * ww * 2 : (r + 1) * ww * 2] for r in range(h)
                    )
                    joined = (x, y, w + ww, h, b"".join(rows))
                elif x == xx and w == ww and y + h == yy:
                    joined = (x, y, w, h + hh, p + q)
                if joined:
                    shards = [s for k, s in enumerate(shards) if k not in (i, j)] + [joined]
                    break
            if joined:
                break
        else:
            return shards


def paint(chunk, new_shards):
    """`chunk` with `new_shards` written into the shards it already has.

    A rectangle the chunk already covers is painted into those shards and nothing is added. One that
    is not fully covered is appended whole, as add_shards() does. Shards may overlap, and the later
    one wins on the console, so the pixels go into every shard that covers them.
    """
    records, bodies = _bodies(chunk)
    shards, start = img_codec.read_chunk_header(chunk)
    offsets = []
    for _x, _y, _w, _h, packed in shards:
        offsets.append(start)
        start += packed
    opened = {}
    extra = []
    for nx, ny, nw, nh, pixels in new_shards:
        if len(pixels) != nw * nh * 2:
            raise IMGWriteError(
                _tr('a {0}x{1} shard is {2} bytes and this one is {3}').format(
                    nw, nh, nw * nh * 2, len(pixels)
                )
            )
        covered = bytearray(nw * nh)
        for n, (x, y, w, h, packed) in enumerate(shards):
            x0, x1 = max(x, nx), min(x + w, nx + nw)
            y0, y1 = max(y, ny), min(y + h, ny + nh)
            if x0 >= x1 or y0 >= y1:
                continue
            if n not in opened:
                opened[n] = bytearray(img_codec.decompress(chunk, offsets[n], packed, w)[: w * h * 2])
            for row in range(y0, y1):
                to = ((row - y) * w + x0 - x) * 2
                at = ((row - ny) * nw + x0 - nx) * 2
                opened[n][to : to + (x1 - x0) * 2] = pixels[at : at + (x1 - x0) * 2]
                mark = (row - ny) * nw + x0 - nx
                covered[mark : mark + x1 - x0] = b"\1" * (x1 - x0)
        if not all(covered):
            extra.append((nx, ny, nw, nh, pixels))
    for n, pixels in opened.items():
        _x, _y, w, h, _packed = shards[n]
        bodies[n] = _pack(w, h, bytes(pixels))
    for x, y, w, h, pixels in extra:
        bodies.append(_pack(w, h, pixels))
        records.append((x, y, w, h, 0))
    return _assemble(records, bodies)


def _all_chunks(idx_bytes, img_bytes):
    """Whether a chunk of exactly the right length begins at every place the IDX names."""
    for chunk in range(len(idx_bytes) // IDX_STRIDE):
        start, end = struct.unpack_from("<2I", idx_bytes, chunk * IDX_STRIDE)
        if end <= start:
            continue
        try:
            shards, first = img_codec.read_chunk_header(img_bytes[start:end])
        except (ValueError, IndexError, struct.error):
            return False
        if not shards or first + sum(shard[4] for shard in shards) != end - start:
            return False
    return True


def check(idx_bytes, img_bytes):
    """What is wrong with using this IDX beside this IMG, if anything. When their offsets do not
    match, all the disc's artwork turns to noise, so check before an export.
    """
    problems = []
    count = len(idx_bytes) // IDX_STRIDE
    highest = 0
    for chunk in range(count):
        start, end = struct.unpack_from("<2I", idx_bytes, chunk * IDX_STRIDE)
        if end <= start:
            continue
        highest = max(highest, end)
        if end > len(img_bytes):
            problems.append(
                _tr('AREA_{0:02X} points at 0x{1:X}-0x{2:X}, past the end of a {3}-byte TOMBA2.IMG').format(
                    chunk, start, end, len(img_bytes)
                )
            )
    # Some discs have unused bytes behind the last chunk. That is no problem while every chunk is there.
    if highest and (highest > len(img_bytes) or highest < len(img_bytes) and not _all_chunks(idx_bytes, img_bytes)):
        problems.append(
            _tr(
                "the IDX's last chunk ends at {0} but TOMBA2.IMG is {1} bytes. The two files do "
                "not belong together"
            ).format(highest, len(img_bytes))
        )
    return problems


def rebuild(idx_path, img_path, replacements, out_idx, out_img):
    """Write a new IMG and IDX with some chunks replaced.

    `replacements` is {chunk index: new chunk bytes}. Chunks keep their order and are stored one
    after another, so all later chunks move when one grows, and the IDX is rewritten with the new
    positions.
    """
    count = os.path.getsize(idx_path) // IDX_STRIDE
    with open(idx_path, "rb") as f:
        idx = bytearray(f.read())
    with open(img_path, "rb") as f:
        img = f.read()

    # The chunks in file order, so that the order does not change.
    order = []
    for chunk in range(count):
        start, end = struct.unpack_from("<2I", idx, chunk * IDX_STRIDE)
        if end > start:
            order.append((start, end, chunk))
    order.sort()

    out = bytearray()
    moved = {}
    for start, end, chunk in order:
        data = replacements.get(chunk, img[start:end])
        moved[chunk] = (len(out), len(out) + len(data))
        out += data

    for chunk in range(count):
        at = chunk * IDX_STRIDE
        if chunk in moved:
            struct.pack_into("<2I", idx, at, *moved[chunk])
        else:
            # An area without a chunk keeps its values, an equal start and end.
            pass

    with open(out_img, "wb") as f:
        f.write(out)
    with open(out_idx, "wb") as f:
        f.write(idx)
    return {"chunks": len(order), "img_bytes": len(out), "grew_by": len(out) - len(img)}
