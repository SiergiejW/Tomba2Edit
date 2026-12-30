"""Writes the difference between two discs as a patch: xdelta (VCDIFF, RFC 3284) or PPF3.

An xdelta patch refers to data by its position in the original, so data that only moved is not in
the patch. A PPF patch has every changed byte, which makes it much larger when TOMBA2.DAT has grown.

disc/variant_import.py applies both.
"""

import os
import struct
import zlib

import numpy as np

from gui.i18n import tr as _tr

WINDOW = 1 << 23  # bytes of the new disc per xdelta window; xdelta3's own default
SEED = 16  # shortest match that is looked for
STEP = 16  # distance between the indexed positions of the original
MIN_COPY = 24  # a copy instruction takes about 10 bytes
PPF_CHECK_AT = 0x9320
PPF_CHECK_SIZE = 1024
PPF_RUN = 255


class PatchError(Exception):
    pass


def changed_ranges(old, new, block=2352):
    """[(start, end)] of the parts of `new` that differ from the same positions of `old`."""
    common = min(len(old), len(new))
    ranges = []

    def add(start, end):
        if ranges and ranges[-1][1] == start:
            ranges[-1][1] = end
        else:
            ranges.append([start, end])

    part = block * 4096
    for start in range(0, common, part):
        end = min(start + part, common)
        a, b = np.frombuffer(old[start:end], np.uint8), np.frombuffer(new[start:end], np.uint8)
        different = np.flatnonzero(a != b)
        for number in np.unique(different // block):
            at = start + int(number) * block
            add(at, min(at + block, common))
    if len(new) > common:
        add(common, len(new))
    return [tuple(r) for r in ranges]


# --- xdelta ------------------------------------------------------------------


def _varint(value):
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _keys(data, step=1):
    """A 64-bit key for the SEED bytes at every `step`th position of `data`."""
    count = len(data) - SEED + 1
    if count <= 0:
        return np.zeros(0, np.uint64)
    keys = np.zeros(count, np.uint64)
    multiplier = np.uint64(0x9E3779B97F4A7C15)
    with np.errstate(over="ignore"):
        for lane in range(8):
            words = np.frombuffer(data, "<u8", (len(data) - lane) // 8, lane)
            pairs = words[:-1] * multiplier + (words[1:] ^ (words[1:] >> np.uint64(29)))
            room = len(keys[lane::8])
            keys[lane::8] = pairs[:room]
    return keys[::step]


class _Source:
    """The part of the original that moved data is looked for in."""

    def __init__(self, old, start, end):
        self.start, self.end = start, end
        self.data = bytes(old[start:end])
        keys = _keys(self.data, STEP)
        self.order = np.argsort(keys, kind="stable")
        self.keys = keys[self.order]

    def find(self, piece):
        """For every position of `piece`: a position in self.data with the same key, or -1."""
        keys = _keys(piece)
        if not len(keys) or not len(self.keys):
            return np.full(len(keys), -1, np.int64)
        at = np.minimum(np.searchsorted(self.keys, keys), len(self.keys) - 1)
        return np.where(self.keys[at] == keys, self.order[at] * STEP, -1)


def _same_forward(a, i, b, j):
    """How many bytes from a[i] and b[j] on are equal."""
    count, size = 0, 32
    limit = min(len(a) - i, len(b) - j)
    while count < limit:
        size = min(size * 2, limit - count, 1 << 16)
        x, y = a[i + count : i + count + size], b[j + count : j + count + size]
        if x == y:
            count += size
            continue
        different = np.frombuffer(x, np.uint8) != np.frombuffer(y, np.uint8)
        return count + int(np.argmax(different))
    return count


def _same_backward(a, i, b, j, limit):
    count = 0
    while count < limit and i - count > 0 and a[i - count - 1] == b[j - count - 1]:
        count += 1
    return count


class _Window:
    """One xdelta window: instructions that rebuild a piece of the new disc."""

    def __init__(self, seg_start, seg_size):
        self.seg_start, self.seg_size = seg_start, seg_size
        self.data, self.inst, self.addr = bytearray(), bytearray(), bytearray()
        self.size, self.checksum = 0, 1

    def add(self, piece):
        if piece:
            self.data += piece
            self.inst += b"\x01" + _varint(len(piece))
            self.size += len(piece)

    def copy(self, at, size):
        """`at` is an absolute position in the original."""
        self.inst += b"\x13" + _varint(size)
        self.addr += _varint(at - self.seg_start)
        self.size += size

    def pack(self):
        body = _varint(self.size) + b"\0"
        body += _varint(len(self.data)) + _varint(len(self.inst)) + _varint(len(self.addr))
        body += struct.pack(">I", self.checksum) + self.data + self.inst + self.addr
        head = bytes([0x04 | (0x01 if self.seg_size else 0)])
        if self.seg_size:
            head += _varint(self.seg_size) + _varint(self.seg_start)
        return head + _varint(len(body)) + body


def _encode_changed(window, piece, source):
    found = source.find(piece)
    candidates = np.flatnonzero(found >= 0)
    done = at = 0
    while at < len(candidates):
        here = int(candidates[at])
        there = int(found[here])
        if piece[here : here + SEED] == source.data[there : there + SEED]:
            back = _same_backward(piece, here, source.data, there, here - done)
            size = back + _same_forward(piece, here, source.data, there)
            if size >= MIN_COPY:
                window.add(piece[done : here - back])
                window.copy(source.start + there - back, size)
                done = here - back + size
                at = int(np.searchsorted(candidates, done))
                continue
        at += 1
    window.add(piece[done:])


def write_xdelta(old, new, path, search, progress=None):
    """Write the patch that turns `old` into `new`, two images as bytes or mmap.

    `search` is the (start, end) of the original where moved data is looked for: the files that were
    edited. It is part of the memory needed to apply the patch, so it must not be the whole disc.
    """
    source = _Source(old, *search)
    ranges = changed_ranges(old, new)
    with open(path, "wb") as out:
        out.write(b"\xd6\xc3\xc4\0\0")
        for start in range(0, len(new), WINDOW):
            if progress:
                progress(start, len(new))
            end = min(start + WINDOW, len(new))
            whole = new[start:end]
            inside = [(max(a, start), min(b, end)) for a, b in ranges if a < end and b > start]
            # Data at the same position and moved data need different parts of the original. One
            # window can only use one part, so it is split where this changes.
            for a, b, changed in _pieces(start, end, inside):
                if changed:
                    window = _Window(source.start, len(source.data))
                    _encode_changed(window, whole[a - start : b - start], source)
                else:
                    window = _Window(a, b - a)
                    window.copy(a, b - a)
                window.checksum = zlib.adler32(whole[a - start : b - start])
                out.write(window.pack())
    return path


def _pieces(start, end, changed):
    """[start, end) cut into (from, to, changed) pieces."""
    at = start
    for a, b in changed:
        if a > at:
            yield at, a, False
        yield a, b, True
        at = b
    if at < end:
        yield at, end, False


# --- PPF3 --------------------------------------------------------------------


def write_ppf(old, new, path, title="", progress=None):
    """Write a PPF3 patch with every byte of `new` that differs from `old`."""
    text = title.encode("latin-1", "replace")[:50].ljust(50)
    check = bytes(old[PPF_CHECK_AT : PPF_CHECK_AT + PPF_CHECK_SIZE])
    if len(check) != PPF_CHECK_SIZE:
        raise PatchError(_tr("The disc image is too small."))
    with open(path, "wb") as out:
        out.write(b"PPF30\x02" + text + b"\0\1\0\0" + check)
        ranges = changed_ranges(old, new)
        for number, (start, end) in enumerate(ranges):
            if progress:
                progress(number, len(ranges))
            piece, common = new[start:end], min(end, len(old))
            keep = np.ones(end - start, bool)
            if common > start:
                keep[: common - start] = np.frombuffer(piece[: common - start], np.uint8) != np.frombuffer(
                    old[start:common], np.uint8
                )
            for a, b in _runs(keep):
                for at in range(a, b, PPF_RUN):
                    part = piece[at : min(at + PPF_RUN, b)]
                    out.write(struct.pack("<QB", start + at, len(part)) + part)
    return path


def _runs(keep, gap=9):
    """The true stretches of `keep`, joined where fewer than `gap` bytes are between them (each
    record has a header of 9 bytes)."""
    at = np.flatnonzero(keep)
    if not len(at):
        return []
    breaks = np.flatnonzero(np.diff(at) > gap)
    starts = np.concatenate(([at[0]], at[breaks + 1]))
    ends = np.concatenate((at[breaks], [at[-1]])) + 1
    return list(zip(starts.tolist(), ends.tolist()))


# --- driver ------------------------------------------------------------------


def edited_files_span(track):
    """(start, end) in bytes of the game's program and data files on a raw track, without the movies
    and the streamed audio."""
    from disc.iso9660 import ISO9660Reader
    from formats.archive.bin_writer import SECTOR, _records

    records = _records(ISO9660Reader(track), track)
    spans = [
        (lba, lba + -(-size // 2048))
        for name, (lba, size, _sector, _at) in records.items()
        if name.endswith((".BIN", ".EXE", ".SND")) or name in ("TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG")
    ]
    if not spans:
        raise PatchError(_tr("The game's files were not found on the original disc."))
    return min(a for a, _ in spans) * SECTOR, max(b for _, b in spans) * SECTOR


def write_patch(old_path, new_path, patch_path, title="", progress=None):
    """Write the patch from one data track to another. The extension of `patch_path` picks the
    format. Written beside the target first, so a failure leaves no partial patch."""
    import mmap

    temporary = patch_path + ".writing"
    with open(old_path, "rb") as a, open(new_path, "rb") as b:
        old = mmap.mmap(a.fileno(), 0, access=mmap.ACCESS_READ)
        new = mmap.mmap(b.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            if os.path.splitext(patch_path)[1].lower() == ".ppf":
                if len(new) < len(old):  # the original also has the CD audio in the same file
                    raise PatchError(_tr("This disc image can only be patched with the xdelta format."))
                write_ppf(old, new, temporary, title, progress)
            else:
                write_xdelta(old, new, temporary, edited_files_span(old), progress)
            os.replace(temporary, patch_path)
        finally:
            old.close()
            new.close()
            if os.path.exists(temporary):
                os.remove(temporary)
    return patch_path
