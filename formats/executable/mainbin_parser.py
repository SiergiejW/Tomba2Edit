"""
Parser for the plain-ASCII UI/system string pool found in main.bin (the
PS1 executable/overlay, not the TXT1/TXT2/TXTD DAT-based dialogue
system).
"""

from gui.i18n import tr as _tr

TEXT_REGION_START = 0x680

# The only non-ASCII byte confirmed inside the pool. It is shown in the same form as unmapped bytes
# in the tombadict formats, so that it is visible and saved back unchanged.
_INLINE_CONTROL_BYTES = {0x01: "{$01}"}


class MainBinParseError(Exception):
    pass


# This pool is Latin-1, not the game's own character table.
#
# These are the memory-card and boot messages, drawn with the console's font. 0xFC is "ü" here,
# while the game's table has {$PAUSE} there.
#
# Only 0xA0-0xFF is read as text. 0x80-0x9F are control codes in Latin-1 and stay as escapes.
_LATIN1_FIRST = 0xA0

# Glyph-byte mode, for translations.
#
# Off, a byte from 0xA0 up is shown as its Latin-1 character, which is right for the original discs.
# On, it is shown as an escape such as {$A0}. A translation draws its own letters into spare cells
# of the font page, and those have no Latin-1 character. This only changes what is shown:
# encode_bytes() accepts both.
#
# MAIN.EXE's small-font routine subtracts 0x20 from a byte before it picks the 8x8 cell. So a letter
# in cell 0x91 is stored as 0xB1 here, while TXTD stores the cell number itself. Projects from older
# versions stored the cell number here too; that is still read, and saved the right way.
_GLYPH_BYTES = False


def _claimed():
    """(raw byte -> letter, the same for older projects, shadowed).

    A translation names font cells. MAIN.EXE stores the cell plus 0x20, because f_DrawSmallMenuText
    subtracts 0x20. Older projects stored the cell itself, which encode_bytes corrects.
    """
    from formats.text import translation

    cells = {
        code: char
        for code, char in translation.active().chars.items()
        if char and len(char) == 1 and code + 0x20 <= 0xFF
    }
    canonical = {code + 0x20: char for code, char in cells.items()}
    # A direct byte may be a real legacy letter only where it isn't also
    # another letter's canonical byte. Canonical bytes always win.
    legacy = {code: char for code, char in cells.items() if code not in canonical}
    shadowed = set(canonical) | set(legacy)
    return canonical, legacy, shadowed


def glyph_bytes():
    return _GLYPH_BYTES


def set_glyph_bytes(on):
    global _GLYPH_BYTES
    _GLYPH_BYTES = bool(on)


def _japanese():
    """Whether the open disc is the Japanese one. Its pool is Shift-JIS and starts 0x94 further in;
    heuristic_pool_bounds finds that by itself.
    """
    from formats.text import dicts

    return dicts.japanese_disc()


def decode_bytes(raw):
    """Raw entry bytes (no terminator) -> displayed text."""
    if _japanese():
        from formats.text import jptext

        return jptext.decode_pool(raw)
    claimed, legacy, shadowed = _claimed()
    out = []
    for b in raw:
        if b == 0x0A:
            out.append("\n")
        elif 0x20 <= b < 0x7F:
            out.append(chr(b))
        elif b in claimed:
            out.append(claimed[b])
        elif b in legacy:
            out.append(legacy[b])
        elif b in _INLINE_CONTROL_BYTES:
            out.append(_INLINE_CONTROL_BYTES[b])
        elif b >= _LATIN1_FIRST and not _GLYPH_BYTES and b not in shadowed:
            out.append(chr(b))  # Latin-1 is code point == byte
        else:
            out.append(f"{{${b:02X}}}")
    return "".join(out)


def scan_entries(path, region_start=TEXT_REGION_START, region_end=None):
    """Scan the string pool, return entries in file order:
    [{"offset", "length", "text"}, ...] (length excludes the 0x00
    terminator). region_end defaults to EOF, correct for a pre-cut
    main.bin but wrong for the full exe - callers scanning the exe must
    pass the pool's real end, or code past it produces spurious entries."""
    with open(path, "rb") as f:
        data = f.read()

    entries = []
    i = region_start
    n = region_end if region_end is not None else len(data)
    while i < n:
        if data[i] == 0:
            i += 1
            continue
        start = i
        while i < n and data[i] != 0:
            i += 1
        raw = data[start:i]
        entries.append({"offset": start, "length": len(raw), "text": decode_bytes(raw)})
        # leave i pointing at the terminating 0x00 (or EOF); the loop's
        # own "if data[i]==0: i+=1; continue" advances past it next pass

    return entries


def _noise(entries):
    """The share of escaped bytes in a run of entries. A high value means the scanner has passed the
    end of the string pool and is reading code.
    """
    total = sum(len(e["text"]) for e in entries) or 1
    return sum(e["text"].count("{$") * 6 for e in entries) / total


def heuristic_pool_bounds(path, region_start, probe_len, window=12, noise_threshold=0.5):
    """(start, end) of the string pool in `path`, for a build that is not mapped. Used for MAIN.EXE
    and SOP.BIN.

        start   the first long run of readable entries. A pool can begin later than in the
                known builds, and starting in the middle of code would give one huge entry
        end     the first window that is half noise is stepped through, and the pool ends at
                the first entry that is noise itself

    The first noisy stretch counts, because scattered debug strings follow further on.
    """
    entries = scan_entries(path, region_start=region_start, region_end=region_start + probe_len)
    if len(entries) < window:
        return region_start, region_start

    first = 0
    while first + window <= len(entries) and _noise(entries[first : first + window]) > noise_threshold:
        first += 1
    if first + window > len(entries):
        return region_start, region_start

    boundary = len(entries)
    for i in range(first + 1, len(entries) - window + 1):
        if _noise(entries[i : i + window]) > noise_threshold:
            boundary = next((j for j in range(i, len(entries)) if _noise([entries[j]]) > noise_threshold), i)
            break

    last = entries[max(boundary, first + 1) - 1]
    return entries[first]["offset"], last["offset"] + last["length"] + 1


def encode_bytes(text):
    """
    Displayed text -> raw bytes, inverse of decode_bytes(). Raises MainBinParseError if the text
    cannot be encoded.
    """
    if _japanese():
        from formats.text import jptext

        try:
            return jptext.encode_pool(text)
        except jptext.JapaneseTextError as exc:
            raise MainBinParseError(str(exc)) from exc
    claimed = {char: code for code, char in _claimed()[0].items()}
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\n":
            out.append(0x0A)
            i += 1
            continue
        if text[i : i + 2] == "{$" and i + 5 <= n and text[i + 4] == "}":
            hex_part = text[i + 2 : i + 4]
            if all(c in "0123456789ABCDEFabcdef" for c in hex_part):
                out.append(int(hex_part, 16))
                i += 5
                continue
        if 0x20 <= ord(ch) < 0x7F:
            out.append(ord(ch))
            i += 1
            continue
        byte = claimed.get(ch)
        if byte is not None:
            out.append(byte)
            i += 1
            continue
        if _LATIN1_FIRST <= ord(ch) <= 0xFF:
            if ord(ch) in _claimed()[2]:
                raise MainBinParseError(
                    _tr(
                        "Can't encode Latin-1 character {0!r}: byte 0x{1:02X} is reserved by a translation glyph."
                    ).format(ch, ord(ch))
                )
            out.append(ord(ch))
            i += 1
            continue
        raise MainBinParseError(
            _tr(
                "Can't encode character {!r} at position {} of text {!r}: no "
                "cell in the Translation tab is named {!r}, and it is not "
                "Latin-1 or a {{$XX}} byte escape."
            ).format(ch, i, text, ch)
        )
    return bytes(out)
