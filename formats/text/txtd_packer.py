"""Builds a TXTD file from the structure formats/text/txtd.py's preview() gives, edited or not.

Any change in length moves everything after it, so the whole file is rebuilt and every pointer
recomputed:

    [0x00]      header (16 bytes)
    [0x10]      master table (master_amount * 4 bytes)
    then for each master:
        sub-header (16 bytes)
        entry table (entry_amount * 4 bytes)
        its entries' text, in order, padded to 4 bytes

Every table is zero-padded to 16 bytes from its own start, as in the game's files. The console stops
on a misaligned read, so the padding is required.
"""

import struct

from formats.text.tombadict import letters as LETTERS
from gui.i18n import tr as _tr

MHSIZE = 0x10
ALIGN = 0x10  # 16-byte alignment for table-region boundaries


class TxtdPackError(Exception):
    """Raised when text can't be encoded, or the structure is invalid."""

    pass


# Reverse table (character or token -> byte). Where two bytes give the same character, such as 0xFB
# and 0xC2 for a space, the first one in tombadict is used. 0xFE gives an empty string, so it can
# never be written.
_REVERSE_LETTERS = {}

# Longest tokens first, so the tokenizer below is a correct greedy/
# maximal-munch matcher (e.g. "{$END}\n\n" must win over a bare "\n").
_TOKENS = []


# Cyrillic letters drawn by the same shape as a Latin one.
HOMOGLYPHS = {
    "А": "A",
    "В": "B",
    "Е": "E",
    "К": "K",
    "М": "M",
    "Н": "H",
    "О": "O",
    "Р": "P",
    "С": "C",
    "Т": "T",
    "Х": "X",
    "а": "a",
    "е": "e",
    "о": "o",
    "р": "p",
    "с": "c",
    "х": "x",
    "у": "y",
}


def refresh_tables(prefer=None):
    """Rebuild the reverse table from the current character table.

    `prefer` is a translation's own {code: character}; its codes win where a character has several.
    The containers are refilled and not replaced, because txt2_packer imported them by name.
    """
    _REVERSE_LETTERS.clear()
    for byte, s in LETTERS.items():
        if s == "":
            continue
        if s not in _REVERSE_LETTERS:
            _REVERSE_LETTERS[s] = byte
    for byte, s in (prefer or {}).items():
        if s:
            _REVERSE_LETTERS[s] = byte
    # Cyrillic typed into a disc whose page draws it with Latin-shaped cells
    # (the Russian translations reuse A, B, E, K ...): the look-alike's code.
    # And a letter missing in one case: the other case's code.
    for cyrillic, latin in HOMOGLYPHS.items():
        if cyrillic not in _REVERSE_LETTERS and latin in _REVERSE_LETTERS:
            _REVERSE_LETTERS[cyrillic] = _REVERSE_LETTERS[latin]
    for low in "абвгдежзийклмнопрстуфхцчшщъыьэюяё":
        up = low.upper()
        if low not in _REVERSE_LETTERS and up in _REVERSE_LETTERS:
            _REVERSE_LETTERS[low] = _REVERSE_LETTERS[up]
        elif up not in _REVERSE_LETTERS and low in _REVERSE_LETTERS:
            _REVERSE_LETTERS[up] = _REVERSE_LETTERS[low]
    _TOKENS[:] = sorted(_REVERSE_LETTERS.keys(), key=len, reverse=True)


refresh_tables()


def _align_up(n, align=ALIGN):
    return (n + align - 1) // align * align


def pointer_shift():
    """How far to shift a byte offset to get the pointer that names it.

    Zero everywhere but the Japanese disc, whose entry pointers count
    16-bit units - see formats/text/jptext. The master table is not affected:
    its pointers are << 2 on every build."""
    from formats.text import dicts
    from formats.text import jptext

    return jptext.PTR_SHIFT if dicts.japanese_disc() else 0


def encode_text(text, cells=False):
    """Turn text as shown in the TXTD viewer back into bytes, INCLUDING the terminator. Raises
    TxtdPackError if something cannot be encoded.

    `cells` picks the Japanese disc's TXT2 alphabet, cell numbers in the 8x8 font (see
    formats/text/jptext.py). It has no effect on Latin builds.
    """
    from formats.text import dicts

    if dicts.japanese_disc():
        from formats.text import jptext

        try:
            return jptext.encode_cells(text) if cells else jptext.encode(text)
        except jptext.JapaneseTextError as exc:
            raise TxtdPackError(str(exc)) from exc

    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        matched = False

        # 1) Explicit raw-byte escape "{$XX}" (produced by the reader
        #    itself for any byte with no defined character).
        if text[i : i + 2] == "{$" and i + 5 <= n and text[i + 4] == "}":
            hex_part = text[i + 2 : i + 4]
            if all(c in "0123456789ABCDEFabcdef" for c in hex_part):
                out.append(int(hex_part, 16))
                i += 5
                matched = True

        # 2) Any other known token (named escapes, or a single mapped
        #    character), longest match first.
        if not matched:
            for tok in _TOKENS:
                if text.startswith(tok, i):
                    out.append(_REVERSE_LETTERS[tok])
                    i += len(tok)
                    matched = True
                    break

        if not matched:
            raise TxtdPackError(
                _tr(
                    "Can't encode character {!r} at position {} of text {!r}. "
                    "It has no entry in tombadict.py's letters table, and isn't "
                    "a valid {{$XX}} byte escape."
                ).format(text[i], i, text)
            )

    if not out or out[-1] != 0xFF:
        out.append(0xFF)
    return bytes(out)


def unencodable(text, cells=False):
    """Every character in `text` this build has no code for, in order of appearance, so that an
    import can report them all at once. {$XX} escapes do not count.
    """
    from formats.text import dicts

    missing = []
    seen = set()

    def note(char):
        if char not in seen:
            seen.add(char)
            missing.append(char)

    if dicts.japanese_disc():
        from formats.text import jptext

        table = jptext._cells_reverse() if cells else None
        i = 0
        while i < len(text):
            for token, _unit in jptext._by_token:
                if text.startswith(token, i):
                    i += len(token)
                    break
            else:
                if text.startswith("{$", i) and "}" in text[i : i + 12]:
                    i = text.index("}", i) + 1
                    continue
                char = text[i]
                if table is not None:
                    if char not in table:
                        note(char)
                else:
                    try:
                        jptext.unit_for(char)
                    except jptext.JapaneseTextError:
                        note(char)
                i += 1
        return missing

    i = 0
    n = len(text)
    while i < n:
        if text[i : i + 2] == "{$" and i + 5 <= n and text[i + 4] == "}":
            if all(c in "0123456789ABCDEFabcdef" for c in text[i + 2 : i + 4]):
                i += 5
                continue
        for tok in _TOKENS:
            if text.startswith(tok, i):
                i += len(tok)
                break
        else:
            note(text[i])
            i += 1
    return missing


def pack_txtd(txtd_data):
    """Build a TXTD file from the structure txtd.preview() returns, edited or not:
        {
          "master_headers": [{"adr": ..., "extra": ...}, ...],
          "entries": [
              {"master_adr": ..., "entry_amount": ..., "entries": [
                  {"adr": ..., "extra": ..., "text": ...}, ...
              ]},
              ...
          ]
        }

    master_headers[i] belongs to entries[i], by position in the list. The "adr" values are ignored
    and worked out again. An entry with adr == extra == 0xFFFF is the "END!" mark and is kept as it
    is.

    Returns the bytes for the DAT file.
    """
    masters = txtd_data.get("master_headers", [])
    groups = txtd_data.get("entries", [])
    if len(masters) != len(groups):
        raise TxtdPackError(
            _tr(
                "master_headers ({}) and entries ({}) count mismatch - "
                "this TXTD structure looks corrupted."
            ).format(len(masters), len(groups))
        )

    master_amount = len(masters)
    shift = pointer_shift()

    # Top-level header: master_root must land on a 16-byte boundary
    # relative to the very start of the blob (offset 0).
    master_table_raw_end = 16 + master_amount * 4
    master_root_rel = _align_up(master_table_raw_end)
    master_root_raw = (master_root_rel - 16) // 4
    master_table_pad = master_root_rel - master_table_raw_end

    after_master_table = bytearray()  # tables region: sub-headers + entry tables + text, per master
    master_table_entries = []  # (master_adr, master_extra) in group order

    for master_meta, group in zip(masters, groups):
        entries = group.get("entries", [])
        entry_amount = len(entries)

        assert len(after_master_table) % 4 == 0, "internal alignment invariant broken"
        master_adr = len(after_master_table) // 4

        # This master's own entry_root must land on a 16-byte boundary
        # relative to THIS master's own sub-header start (not the file
        # start) - matches the real format exactly (verified against
        # multiple original TXTD files).
        entry_table_raw_end = 16 + entry_amount * 4
        entry_root_rel = _align_up(entry_table_raw_end)
        entry_root_raw = (entry_root_rel - 16) // 4
        entry_table_pad = entry_root_rel - entry_table_raw_end

        entry_table = bytearray()
        text_blob = bytearray()
        for entry in entries:
            is_sentinel = entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF
            if is_sentinel:
                entry_table += struct.pack("<HH", 0xFFFF, 0xFFFF)
                continue

            adr = len(text_blob) >> shift
            if adr > 0xFFFF:
                raise TxtdPackError(
                    _tr(
                        "Text for master_adr={} overflowed 64KB in a single "
                        "text pool - split this TXTD block or shorten the text."
                    ).format(master_adr)
                )
            extra = entry.get("extra", 0)
            entry_table += struct.pack("<HH", adr, extra)
            text_blob += encode_text(entry["text"])

        after_master_table += struct.pack("<HH12x", entry_root_raw, entry_amount)
        after_master_table += entry_table
        after_master_table += b"\xff" * entry_table_pad
        after_master_table += text_blob

        # Pad to a 4-byte boundary so the NEXT master's block (which
        # only needs word alignment for its master_adr, not a fresh
        # 16-byte alignment) starts clean.
        pad = (-len(after_master_table)) % 4
        if pad:
            after_master_table += b"\xff" * pad

        master_table_entries.append((master_adr, master_meta.get("extra", 0)))

    header = struct.pack("<HH12x", master_root_raw, master_amount)
    master_table = bytearray()
    for master_adr, master_extra in master_table_entries:
        master_table += struct.pack("<HH", master_adr, master_extra)
    master_table += b"\xff" * master_table_pad

    return bytes(header) + bytes(master_table) + bytes(after_master_table)
