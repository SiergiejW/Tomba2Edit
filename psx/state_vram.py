"""Reads VRAM out of a savestate. For checking the tool during development only: the program itself
works out free space from the game's files (vram_map).

A chunk's shard table lists what the IMG writes to VRAM, but the game also writes there:

    the display     x halfwords 0-319, every row: two 320x256 buffers, redrawn every frame
    runtime CLUTs   palettes uploaded from the DAT, such as the one at VRAM 0x80762
    sprite art      patches in pages 24 and 25 that no chunk declares

Any non-zero halfword counts as taken. One state is one moment in one room, so load several, one per
area a model has to work in, and combine them.

VRAM has no fixed place in the file, because the size of the block before it varies. It is found by
looking for the resident chunk's unpacked pixels, and checked against more of them.
"""

import gzip
import struct

import numpy as np

from psx import vram as psx_vram
from gui.i18n import tr as _tr

# Number of independent probes that must match before a base is accepted.
NEEDED_PROBES = 6

# How much of the file to consider. VRAM cannot start before main RAM
# has been written out.
FIRST_PLAUSIBLE = 0x200000


class StateVRAMError(ValueError):
    """Raised when VRAM can't be found in a state."""


def _payload(path):
    """The state's bytes, unpacked far enough to find VRAM in them. PCSX-Reloaded writes plain
    sections, sometimes gzipped; DuckStation compresses them with Deflate or Zstandard; a raw
    dump is used as it is.
    """
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    if data.startswith(b"DUCC"):
        return _duckstation_payload(data)
    return data


def _probes(reference, count=24, size=48):
    """Distinctive byte runs from VRAM that is known to be loaded."""
    out = []
    step = max(1, len(reference) // (count * 8))
    for at in range(0, len(reference) - size, step):
        run = bytes(reference[at : at + size])
        if len(set(run)) > 16:
            out.append((at, run))
            if len(out) >= count:
                break
    return out


def find_vram(data, reference):
    """Where VRAM starts in a savestate's bytes.

    `reference` is a VRAM buffer the state must contain - the
    decompressed chunk of a resident area. The first probe that is found
    proposes a base; the rest either confirm it or it is rejected and
    the next candidate tried."""
    probes = _probes(reference)
    if not probes:
        raise StateVRAMError(_tr("the reference VRAM has no distinctive data"))
    first_at, first_run = probes[0]
    start = 0
    while True:
        found = data.find(first_run, start)
        if found < 0:
            raise StateVRAMError(
                _tr(
                    "the state was decompressed, but none of AREA_01's pixels were found. It was "
                    "probably saved with a different disc, or in a room that replaces the whole "
                    "VRAM. Try a state saved inside a level."
                )
            )
        base = found - first_at
        start = found + 1
        if base < FIRST_PLAUSIBLE or base + psx_vram.VRAM_SIZE > len(data):
            continue
        agreed = sum(1 for at, run in probes if data[base + at : base + at + len(run)] == run)
        if agreed >= NEEDED_PROBES:
            return base


def read(path, reference):
    """The 1MB of VRAM a savestate holds."""
    data = _payload(path)
    base = find_vram(data, reference)
    return data[base : base + psx_vram.VRAM_SIZE]


def occupancy(vram):
    """Which halfwords hold anything, as a map matching vram_map's."""
    raw = np.frombuffer(bytes(vram[: psx_vram.VRAM_SIZE]), dtype=np.uint8)
    rows = raw.reshape(psx_vram.VRAM_ROWS, psx_vram.VRAM_STRIDE)
    return rows.reshape(psx_vram.VRAM_ROWS, -1, 2).any(axis=2)


def runtime_only(vram, shards, areas):
    """What a state holds that NO loaded chunk put there: the display, palettes the game uploads
    from the DAT, its sprite art. Space a chunk uses can be overwritten by adding a shard to that
    chunk, but this space cannot.

    `areas` is which chunks were loaded in this state, normally from resident_areas().
    """
    from psx import vram_map

    return occupancy(vram) & ~vram_map.claims_of(shards, areas)


def resident_areas(vram, shards, chunk_vram, threshold=0.9):
    """The chunks loaded in this state.

    A chunk counts as loaded if its declared bytes match the state almost exactly. In real states
    loaded chunks match at 100% and the others at about 10%, so the exact threshold is not
    important.
    """
    out = []
    for area, rects in shards.items():
        reference = chunk_vram(area)
        if reference is None:
            continue
        total = same = 0
        for x, y, w, h, _packed in rects:
            for row in range(y, y + h):
                at = row * psx_vram.VRAM_STRIDE + x * 2
                a = bytes(reference[at : at + w * 2])
                b = bytes(vram[at : at + w * 2])
                total += len(a)
                same += sum(1 for i in range(len(a)) if a[i] == b[i])
        if total and same / total >= threshold:
            out.append(area)
    return sorted(out)


# DuckStation savestate: 'DUCC', a version, a title and a serial, then a run
# of u32 fields whose last four say how the payload is compressed, how big
# it is either way, and where it starts.
DUCK_TITLE = 128
DUCK_SERIAL = 32
DUCK_FIELDS = 4 + 4 + DUCK_TITLE + DUCK_SERIAL
DUCK_COMPRESSION = DUCK_FIELDS + 8 * 4
DUCK_NONE, DUCK_DEFLATE, DUCK_ZSTD = 0, 1, 2


def _duckstation_payload(data):
    """A DuckStation state's section stream, decompressed."""
    kind, compressed, plain, at = struct.unpack_from("<4I", data, DUCK_COMPRESSION)
    body = data[at : at + compressed]
    if len(body) < compressed:
        raise StateVRAMError(_tr("the state is incomplete: its payload is missing"))
    if kind == DUCK_NONE:
        return body
    if kind == DUCK_DEFLATE:
        import zlib

        return zlib.decompress(body)
    if kind == DUCK_ZSTD:
        try:
            import zstandard
        except ImportError:
            raise StateVRAMError(
                _tr(
                    "this state is Zstandard-compressed and the zstandard module isn't "
                    "installed. Either `pip install zstandard`, or set DuckStation's Save State "
                    "Compression to Deflate or None and save the state again."
                )
            )
        return zstandard.ZstdDecompressor().decompress(body, max_output_size=max(plain, 1) + 1)
    raise StateVRAMError(_tr('unknown save state compression {0}').format(kind))
