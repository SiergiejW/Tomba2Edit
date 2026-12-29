"""Finds which character codes the disc's text really uses.

A translation can only take over codes that no text needs. A drawn glyph is not enough to tell,
because most of them are never used, so every TXTD, TXT1 and TXT2 file is decoded and its codes
counted. Bytes that only decode as {$XX} are not counted, since they are often not text at all.

The result is saved next to the disc.
"""

import contextlib
import json
import os
import re
import struct

CACHE = "codeuse.json"

# A byte with no character, written out by the readers as {$XX}. These
# are data the scanner walked into, not text.
_HEX_ESCAPE = re.compile(r"^\{\$[0-9A-Fa-f]{2}\}")

_TEXT_KINDS = ("TXTD", "TXT1", "TXT2")


def text_files(dat_path):
    """[(kind, start, end)] for every text file the IDX points at."""
    from formats.archive import format_detect

    folder = os.path.dirname(dat_path)
    idx_path = os.path.join(folder, "TOMBA2.IDX")
    found = set()
    with open(idx_path, "rb") as idx, open(dat_path, "rb") as dat:
        chunks = os.path.getsize(idx_path) // 0x800
        for chunk in range(chunks):
            idx.seek(chunk * 0x800)
            head = idx.read(20)
            if len(head) < 20:
                break
            _is, _ie, dat_start, dat_end, count = struct.unpack("<5I", head)
            if not count or count > 500:
                continue
            raw = idx.read(count * 4)
            if len(raw) < count * 4:
                continue
            # The pointer's top byte is an id; the rest is the offset.
            offsets = [v & 0xFFFFFF for v in struct.unpack(f"<{count}I", raw)]
            offsets.append(dat_end - dat_start)
            for i in range(count):
                start = dat_start + offsets[i]
                end = dat_start + offsets[i + 1]
                if end <= start or end - start > 0x200000:
                    continue
                found.add((start, end))

        out = []
        for start, end in sorted(found):
            try:
                kind = format_detect.entry_type(dat, start, end - start)[0]
            except Exception:
                continue
            if kind in _TEXT_KINDS:
                out.append((kind, start, end))
    return out


class _Discard:
    """Discards the readers' progress output.

    They print a line per entry, and there are tens of thousands, so the text is not collected.
    """

    def write(self, _text):
        return 0

    def flush(self):
        pass


def _entries(dat_path, kind, start, end):
    """Every decoded string in one text file."""
    from formats.text import txt2 as txt2_mod
    from formats.text import txtd as txtd_mod

    sink = _Discard()
    with contextlib.redirect_stdout(sink):
        if kind == "TXT2":
            blob = txt2_mod.preview(dat_path, start, end - start, 3)
        else:
            blob = txtd_mod.preview(dat_path, start)

    # Uses an explicit stack, because a reader can return tens of thousands of nested entries and
    # this runs in a worker thread with a small stack. Recursion there would crash the process.
    found = []
    stack = [blob]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "text" and isinstance(value, str):
                    found.append(value)
                else:
                    stack.append(value)
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return found


def measure(dat_path, should_stop=None):
    """{code: how many times the disc's text uses it}, or None if stopped.

    This takes over a minute. `should_stop` is called regularly and ends the scan when it returns
    true, so a window can be closed meanwhile.
    """
    from formats.text.txtd_packer import _REVERSE_LETTERS, _TOKENS

    counts = {}
    seen = set()
    for kind, start, end in text_files(dat_path):
        if should_stop and should_stop():
            return None
        try:
            entries = _entries(dat_path, kind, start, end)
        except Exception:
            continue
        for n, text in enumerate(entries):
            if should_stop and not n % 2048 and should_stop():
                return None
            if text in seen:
                continue
            seen.add(text)
            i = 0
            while i < len(text):
                if _HEX_ESCAPE.match(text[i : i + 5]):
                    i += 5
                    continue
                for token in _TOKENS:
                    if text.startswith(token, i):
                        code = _REVERSE_LETTERS[token]
                        counts[code] = counts.get(code, 0) + 1
                        i += len(token)
                        break
                else:
                    i += 1
    return counts


def cached(dat_path):
    """The saved measurement, or None. Measuring takes over a minute, so on the GUI thread use this
    and run the scan in the background when there is none.
    """
    path = os.path.join(os.path.dirname(dat_path), CACHE)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return {int(k, 0) for k in json.load(f)["counts"]}
    except Exception:
        return None


def used_codes(dat_path, refresh=False, should_stop=None):
    """The codes the disc's text uses, cached beside the disc. None if
    the scan was stopped, in which case nothing is cached - a partial
    count would understate what the disc uses, and a translation would
    then be told a code is free when it is not."""
    path = os.path.join(os.path.dirname(dat_path), CACHE)
    if not refresh:
        hit = cached(dat_path)
        if hit is not None:
            return hit
    counts = measure(dat_path, should_stop)
    if counts is None:
        return None
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"counts": {f"0x{c:02X}": n for c, n in sorted(counts.items())}}, f, indent=2)
    except OSError:
        pass
    return set(counts)
