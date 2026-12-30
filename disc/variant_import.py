"""Turns fan translations that are not discs into a plain BIN/CUE.

Reads PPF3 patches, xdelta/VCDIFF patches and PSP EBOOT.PBP files, and writes an ordinary raw
2352-byte track.

    python -m disc.variant_import ppf   patch.ppf     base.cue  out_folder
    python -m disc.variant_import xdelta patch.xdelta base.cue  out_folder
    python -m disc.variant_import pbp   EBOOT.PBP               out_folder

`convert(path, base, out_dir, name)` picks by file name and magic.
"""

import os
import shutil
import struct
import sys
import zlib

from disc.source_disc import data_track, cue_tracks
from gui.i18n import tr as _tr

SECTOR = 2352
BLOCK_SECTORS = 16
BLOCK = SECTOR * BLOCK_SECTORS


class VariantError(Exception):
    pass


class WrongBase(VariantError):
    """The patch was made for a different disc image."""


def _copy(src, dst):
    shutil.copyfile(src, dst)
    return dst


# --- PPF -----------------------------------------------------------------


PPF_CHECK_AT = 0x9320  # the 1024 bytes of the original that a patch can include for checking


def apply_ppf(patch_path, image_path, check=True):
    """Apply a PPF2/PPF3 patch to `image_path` in place; returns bytes changed. With `check`, a
    patch for another image raises WrongBase before anything is written."""
    with open(patch_path, "rb") as f:
        p = f.read()
    magic = p[:5]
    block = None
    if magic == b"PPF30":
        pos = 60
        if p[57]:
            block = p[pos : pos + 1024]
            pos += 1024
        undo = bool(p[58])
        wide = True
    elif magic == b"PPF20":
        pos = 56 + 4 + 1024  # header, size, block check
        block = p[60:pos]
        undo = False
        wide = False
    else:
        raise VariantError(_tr("Only PPF2 and PPF3 patches are supported."))
    end = len(p)
    note = p.rfind(b"@BEGIN_FILE_ID.DIZ")  # an optional description after the last record
    if note >= pos and p.find(b"@END_FILE_ID.DIZ", note) > 0:
        end = note
    changed = 0
    with open(image_path, "r+b") as img:
        if check and block:
            img.seek(0x80A0 if p[56] == 1 and wide else PPF_CHECK_AT)
            if img.read(1024) != block:
                raise WrongBase(_tr("This patch was made for a different disc image."))
        while pos < end:
            if wide:
                off = struct.unpack_from("<Q", p, pos)[0]
                pos += 8
            else:
                off = struct.unpack_from("<I", p, pos)[0]
                pos += 4
            n = p[pos]
            pos += 1
            data = p[pos : pos + n]
            pos += n + (n if undo else 0)
            if len(data) < n:
                raise VariantError(_tr("The patch file is incomplete."))
            img.seek(off)
            img.write(data)
            changed += n
    return changed


# --- xdelta (VCDIFF, RFC 3284) ---------------------------------------------


def _varint(b, i):
    v = 0
    while True:
        c = b[i]
        i += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i


def _code_table():
    """RFC 3284 default code table: 256 x ((type, size, mode) x2)."""
    NOOP, ADD, RUN, COPY = 0, 1, 2, 3
    t = []
    t.append(((RUN, 0, 0), (NOOP, 0, 0)))
    for s in range(18):
        t.append(((ADD, s, 0), (NOOP, 0, 0)))
    for mode in range(9):
        t.append(((COPY, 0, mode), (NOOP, 0, 0)))
        for s in range(4, 19):
            t.append(((COPY, s, mode), (NOOP, 0, 0)))
    for mode in range(6):
        for a in range(1, 5):
            for c in range(4, 7):
                t.append(((ADD, a, 0), (COPY, c, mode)))
    for mode in range(6, 9):
        for a in range(1, 5):
            t.append(((ADD, a, 0), (COPY, 4, mode)))
    for mode in range(9):
        t.append(((COPY, 4, mode), (ADD, 1, 0)))
    assert len(t) == 256, len(t)
    return t


_TABLE = None


def apply_xdelta(patch_path, source_path, out_path, progress=None):
    global _TABLE
    if _TABLE is None:
        _TABLE = _code_table()
    with open(patch_path, "rb") as f:
        d = f.read()
    if d[:3] != b"\xd6\xc3\xc4":
        raise VariantError(_tr("Not an xdelta patch."))
    ind = d[4]
    i = 5
    if ind & 1:
        raise VariantError(
            _tr("This xdelta patch has secondary compression (LZMA or DJW), which is not supported here. "
                "Apply it with xdelta3 or Delta Patcher.")
        )
    if ind & 2:
        raise VariantError("Custom code tables are not supported.")
    if ind & 4:
        n, i = _varint(d, i)
        i += n
    src = open(source_path, "rb")
    out = open(out_path, "wb")
    try:
        while i < len(d):
            if progress:
                progress(i, len(d))
            win = d[i]
            i += 1
            seg_len = seg_pos = 0
            if win & 3:
                seg_len, i = _varint(d, i)
                seg_pos, i = _varint(d, i)
                if win & 1:
                    src.seek(seg_pos)
                    segment = src.read(seg_len)
                else:
                    raise VariantError("Target-window sources are not supported.")
            else:
                segment = b""
            delta_len, i = _varint(d, i)
            end = i + delta_len
            tlen, i = _varint(d, i)
            if d[i]:
                raise VariantError("Compressed delta sections are not supported.")
            i += 1
            dlen, i = _varint(d, i)
            ilen, i = _varint(d, i)
            alen, i = _varint(d, i)
            checksum = None
            if win & 4:
                checksum = struct.unpack_from(">I", d, i)[0]
                i += 4
            data = d[i : i + dlen]
            inst = d[i + dlen : i + dlen + ilen]
            addr = d[i + dlen + ilen : i + dlen + ilen + alen]
            i = end
            target = bytearray()
            dp = ip = ap = 0
            near = [0] * 4
            same = [0] * 768
            nxt = 0
            seg_n = len(segment)

            def decode_addr(mode, here):
                nonlocal ap, nxt
                if mode == 0:
                    a, ap = _varint(addr, ap)
                elif mode == 1:
                    v, ap = _varint(addr, ap)
                    a = here - v
                elif mode < 6:
                    v, ap = _varint(addr, ap)
                    a = near[mode - 2] + v
                else:
                    a = same[(mode - 6) * 256 + addr[ap]]
                    ap += 1
                near[nxt] = a
                nxt = (nxt + 1) % 4
                same[a % 768] = a
                return a

            while ip < len(inst):
                code = _TABLE[inst[ip]]
                ip += 1
                for typ, size, mode in code:
                    if typ == 0:
                        continue
                    if typ != 3 and size == 0 and typ in (1, 2):
                        size, ip = _varint(inst, ip)
                    if typ == 1:
                        target += data[dp : dp + size]
                        dp += size
                    elif typ == 2:
                        target += bytes([data[dp]]) * size
                        dp += 1
                    else:
                        if size == 0:
                            size, ip = _varint(inst, ip)
                        a = decode_addr(mode, seg_n + len(target))
                        if a < seg_n:
                            chunk = segment[a : a + size]
                            target += chunk
                            if len(chunk) < size:
                                raise WrongBase(_tr("This patch was made for a different disc image."))
                        else:
                            s = a - seg_n
                            if s + size <= len(target):
                                target += target[s : s + size]
                            else:  # overlaps itself
                                for k in range(size):
                                    target.append(target[s + k])
            if len(target) != tlen:
                raise VariantError(_tr("The patch file is incomplete."))
            if checksum is not None and zlib.adler32(target) != checksum:
                raise WrongBase(_tr("This patch was made for a different disc image."))
            out.write(target)
    finally:
        src.close()
        out.close()
    return out_path


# --- PSP EBOOT.PBP ---------------------------------------------------------


def extract_pbp(pbp_path, out_bin):
    """Write the PSone image inside a PSISOIMG EBOOT as one raw track."""
    with open(pbp_path, "rb") as f:
        head = f.read(40)
        if head[:4] != b"\x00PBP":
            raise VariantError("Not an EBOOT.PBP.")
        psar = struct.unpack_from("<I", head, 36)[0]
        f.seek(psar)
        tag = f.read(12)
        if tag != b"PSISOIMG0000":
            raise VariantError("Only single-disc PSISOIMG EBOOTs are supported.")
        f.seek(psar + 0x800)
        toc = f.read(10 * 4)
        # a2 entry holds the lead-out as BCD minutes/seconds/frames
        lead = next(toc[k : k + 10] for k in range(0, 40, 10) if toc[k + 2] == 0xA2)
        bcd = lambda b: (b >> 4) * 10 + (b & 15)
        sectors = (bcd(lead[7]) * 60 + bcd(lead[8])) * 75 + bcd(lead[9])
        f.seek(psar + 0x4000)
        entries = []
        while True:
            e = f.read(32)
            if len(e) < 32 or e[:8] == bytes(8):
                break
            entries.append(struct.unpack_from("<IH", e, 0))
        base = psar + 0x100000
        total = sectors * SECTOR
        written = 0
        with open(out_bin, "wb") as out:
            for off, size in entries:
                f.seek(base + off)
                raw = f.read(size)
                block = raw if size == BLOCK else zlib.decompress(raw, -15)
                if len(block) != BLOCK:
                    raise VariantError("A block decoded to %d bytes." % len(block))
                take = min(BLOCK, total - written)
                if take <= 0:
                    break
                out.write(block[:take])
                written += take
    return out_bin


# --- driver ------------------------------------------------------------------


def write_cue(cue_path, bin_name):
    with open(cue_path, "w", newline="\r\n") as f:
        f.write('FILE "%s" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n' % bin_name)


def convert(patch_path, base, out_dir, name=None, check=True, progress=None):
    """Build a BIN/CUE in `out_dir` from `patch_path` (and `base`, a cue or
    track, for the patch kinds). Returns the new cue path."""
    os.makedirs(out_dir, exist_ok=True)
    stem = name or os.path.splitext(os.path.basename(patch_path))[0]
    ext = os.path.splitext(patch_path)[1].lower()
    out_bin = os.path.join(out_dir, stem + ".bin")
    cue = os.path.join(out_dir, stem + ".cue")
    with open(patch_path, "rb") as f:
        magic = f.read(5)
    if ext == ".pbp" or magic[:4] == b"\x00PBP":
        extract_pbp(patch_path, out_bin)
        write_cue(cue, os.path.basename(out_bin))
        return cue
    if not base:
        raise VariantError(_tr("This patch needs the disc it was made for."))
    track = data_track(base)
    if magic == b"PPF30" or magic == b"PPF20":
        _copy(track, out_bin)
        apply_ppf(patch_path, out_bin, check)
    elif magic[:3] == b"\xd6\xc3\xc4":
        apply_xdelta(patch_path, track, out_bin, progress)
    else:
        raise VariantError(_tr("This is not a PPF or xdelta patch."))
    if os.path.splitext(base)[1].lower() == ".cue":
        # keep the base disc's other tracks (CD audio) and their layout
        for path, kind in cue_tracks(base):
            if path != track and os.path.exists(path):
                _copy(path, os.path.join(out_dir, os.path.basename(path)))
        with open(base, "r", encoding="utf-8-sig", errors="replace") as f:
            text = f.read()
        text = text.replace(os.path.basename(track), os.path.basename(out_bin))
        with open(cue, "w", newline="\r\n") as f:
            f.write(text)
    else:
        write_cue(cue, os.path.basename(out_bin))
    return cue


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    kind, patch = argv[0], argv[1]
    if kind == "pbp":
        print(convert(patch, None, argv[2], *argv[3:4]))
    else:
        print(convert(patch, argv[2], argv[3], *argv[4:5]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
