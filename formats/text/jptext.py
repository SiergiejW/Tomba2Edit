"""The Japanese disc's text: Shift-JIS in 16-bit units, and its controls.

The Latin builds use one byte per character. SLPS-02350 needs kanji, so each unit is a little-endian
u16 holding a Shift-JIS code with the lead byte high: `62 98` in the file is 0x9862, 話.

    unit < 0x0100     a control
    0x0100..0xFEFF    a character
    unit >= 0xFF00    a control
    0xFFFF            ends the message

Pointers count units, not bytes (see PTR_SHIFT). The rest of the file is the same as in the Latin
builds.

The meaning of the controls comes from comparing texts that exist on both the Japanese and US discs.
Codes without a name stay as {$XXXX} and are written back unchanged.
"""

import struct
from gui.i18n import tr as _tr

TERMINATOR = 0xFFFF

# One unit is two bytes, so a pointer counting units is a byte offset
# shifted by this.
PTR_SHIFT = 1

# {unit: token}, the equivalent of tombadict.letters. The tokens are the same as in the Latin
# builds, so text can be moved between builds.
controls = {
    0x00B0: "{$RIGHT}",
    0x00B1: "{$LEFT}",
    0x00B2: "{$UP}",
    0x00B3: "{$DOWN}",
    0xFF00: "\n",
    0xFF01: "{$END}\n\n",
    0xFF02: " ",
    0xFF03: "{$PAUSE}",
    0xFF05: "{$CIRCLE}",
    0xFF06: "{$CROSS}",
    0xFF07: "{$TRIANGLE}",
    0xFF08: "{$SQUARE}",
    0xFF10: "{$WHITE}",
    0xFF11: "{$ORANGE}",
    0xFF12: "{$BLUE}",
    0xFF13: "{$PINK}",
    0xFF14: "{$GREEN}",
}

# The other direction. Longest token first, so {$END}\n\n is matched
# before the "\n" that starts its tail - and {$END} on its own still
# reads, for text that has been edited down to it.
_by_token = sorted(
    [(token, unit) for unit, token in controls.items()] + [("{$END}", 0xFF01)], key=lambda pair: -len(pair[0])
)


class JapaneseTextError(ValueError):
    """Raised when text can't be written back as the game stores it."""


# The bytes that can start a two-byte Shift-JIS character. This has to be checked before decoding,
# because the codec reads other bytes as single characters: 0x0101 would return two characters
# instead of an error.
_LEADS = tuple(range(0x81, 0xA0)) + tuple(range(0xE0, 0xF0))


# The Chinese release.
#
# It is a patch of SLPS-02350 with the same files. A character is still stored as a Shift-JIS code,
# but the patched BIOS draws another glyph for about 1,500 of them. zh_slots.json lists those: code
# -> the hanzi drawn there.
_zh = None  # {unit: char} while the Chinese build is open
_zh_reverse = None


def use_chinese(on):
    """Switch the slot table to the Chinese build's (or back)."""
    global _zh, _zh_reverse
    if not on:
        _zh = _zh_reverse = None
        return
    if _zh is None:
        import json
        import os

        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zh_slots.json")
        with open(path, encoding="utf-8") as f:
            _zh = {int(k, 16): v for k, v in json.load(f).items()}
        _zh_reverse = {v: k for k, v in _zh.items()}


def chinese():
    return _zh is not None


def is_char(unit):
    """Whether a unit is a character and not a control. Decided by the codec: a valid lead byte with
    an invalid trail byte is not a character.
    """
    if _zh is not None and unit in _zh:
        return True
    if unit < 0x0100 or unit >= 0xFF00 or (unit >> 8) not in _LEADS:
        return False
    try:
        decoded = bytes([unit >> 8, unit & 0xFF]).decode("shift_jis")
    except UnicodeDecodeError:
        return False
    return len(decoded) == 1


def char_for(unit):
    """The character a unit draws, or None if it isn't one."""
    if not is_char(unit):
        return None
    if _zh is not None and unit in _zh:
        return _zh[unit]
    return bytes([unit >> 8, unit & 0xFF]).decode("shift_jis")


def unit_for(char):
    """The unit a character is stored as. Raises for characters that Shift-JIS stores as a single
    byte, because they would be in the control range. The disc uses the full-width forms instead.
    """
    if _zh_reverse is not None and char in _zh_reverse:
        return _zh_reverse[char]
    try:
        raw = char.encode("shift_jis")
    except UnicodeEncodeError:
        raise JapaneseTextError(
            _tr("{0!r} is not a Shift-JIS character, so the Japanese build cannot store it").format(
                char
            )
        ) from None
    if len(raw) != 2:
        raise JapaneseTextError(
            _tr(
                "{0!r} is a single Shift-JIS byte, which this build reads as a control code. Use "
                "the full-width form instead"
            ).format(char)
        )
    return (raw[0] << 8) | raw[1]


def decode(data, at, limit=None):
    """(text, offset just past the terminator) from `at`.

    Without a terminator it reads to the end of the buffer and does not raise, so that a file with a
    wrong pointer can still be shown.
    """
    limit = len(data) if limit is None else min(limit, len(data))
    out = []
    while at + 2 <= limit:
        unit = struct.unpack_from("<H", data, at)[0]
        at += 2
        if unit == TERMINATOR:
            return "".join(out), at
        token = controls.get(unit)
        if token is not None:
            out.append(token)
            continue
        char = char_for(unit)
        out.append(char if char is not None else "{$%04X}" % unit)
    return "".join(out), at


def to_units(text):
    """Editor text as the units the game stores, terminator included."""
    units = []
    i = 0
    while i < len(text):
        for token, unit in _by_token:
            if text.startswith(token, i):
                units.append(unit)
                i += len(token)
                break
        else:
            if text.startswith("{$", i) and "}" in text[i : i + 12]:
                end = text.index("}", i) + 1
                body = text[i + 2 : end - 1]
                try:
                    units.append(int(body, 16))
                except ValueError:
                    raise JapaneseTextError(
                        _tr(
                            "{0} is neither a control code of this build nor a {{$XXXX}} unit"
                        ).format(text[i:end])
                    ) from None
                i = end
            else:
                units.append(unit_for(text[i]))
                i += 1
    units.append(TERMINATOR)
    return units


def encode(text):
    """Editor text back to the bytes the file holds."""
    units = to_units(text)
    return struct.pack("<%dH" % len(units), *units)


# -------------------------------------------------------------------- TXT2: the same container, a
# different alphabet --------------------------------------------------------------------
#
# TXT2 (SDAT id 3) holds the item and status notices, drawn with the page's 8x8 font. On the
# Japanese disc its units are not Shift-JIS but CELL NUMBERS in that font, `code = row * 32 +
# column`:
#
#     0x35 0xFF02 0x12 0x04 0x1F 0x108 0x0F 0x13 0x70
#     を    space  そ   う   ひ    ゛    し   た   ！
#
# The font has no voiced kana such as が or び, so they are the plain one followed by cell 0x108.
#
# The kana are in the usual order with the small ones before their vowel, hiragana first and then
# katakana. Hiragana starts at あ, though, so ぁ is taken to be 0x37, the one cell left between ん and
# ァ.
_KANA = (
    "あぃいぅうぇえぉお"
    "かきくけこ"
    "さしすせそ"
    "たちっつてと"
    "なにぬねの"
    "はひふへほ"
    "まみむめも"
    "ゃやゅゆょよ"
    "らりるれろ"
    "ゎわをん"
    "ぁ"
    "ァアィイゥウェエォオ"
    "カキクケコ"
    "サシスセソ"
    "タチッツテト"
    "ナニヌネノ"
    "ハヒフヘホ"
    "マミムメモ"
    "ャヤュユョヨ"
    "ラリルレロ"
    "ヮワヲン"
)

# Start of the page's Latin block. All 58 cells that match a US 8x8 glyph are exactly 0x6F above
# their code in the Latin builds, from '"' at 0x71 through '~' at 0xCD. The next two cells have the
# shapes that the US page has at 0x60 and 0x61. The 0x5F between them is missing, so the block is
# not continuous.
_LATIN_AT = 0x6F
_LATIN_TAIL = {0xCE: 0x60, 0xCF: 0x61}

# The voicing marks and the long vowel are separate cells. Confirmed by the disc's messages: "を
# そうひ+0x108した" is そうび, "たいりょくアッフ+0x107の" is アップ, and "まほうケ+0x108 0xDD シ+0x108か+0x108のひ+0x108た" is
# まほうゲージがのびた.
DAKUTEN = 0x108
HANDAKUTEN = 0x107
PROLONG = 0xDD

# Punctuation out of the page's symbol block, each placed by a message
# that uses it: 0xE7/0xE8 bracket a name in
# "{$PINK}[E7]さいこ[108][E8]のふういんふ[108]くろ{$WHITE}", and three
# 0xE2 in a row end "まったく はんのうか[108]ない" - which is ・・・. The
# rest of that block (0xD0 on, and 0x109-0x10B) is gauge and box art
# with no character behind it, and is left unnamed.
_SYMBOLS = {0xE2: "・", 0xE7: "「", 0xE8: "」"}

_cells = None


def cells():
    """{cell number: character} for the page's 8x8 grid.

    Cells past the alphabet - the gauge pieces, arrows and other art
    from 0xD0 on - are deliberately absent: they draw a shape with no
    character behind it, and naming them would make text that cannot be
    written back."""
    global _cells
    if _cells is None:
        from formats.text import dicts

        latin = dicts.for_build("us-retail")
        table = {i: char for i, char in enumerate(_KANA)}
        for code, char in latin.items():
            if 0x01 <= code <= 0x5E and len(char) == 1:
                table[_LATIN_AT + code] = char
        for cell, code in _LATIN_TAIL.items():
            char = latin.get(code)
            if char and len(char) == 1:
                table[cell] = char
        table[DAKUTEN] = "゛"
        table[HANDAKUTEN] = "゜"
        table[PROLONG] = "ー"
        table.update(_SYMBOLS)
        _cells = table
    return _cells


_by_char = None


def _cells_reverse():
    global _by_char
    if _by_char is None:
        _by_char = {}
        for cell, char in cells().items():
            _by_char.setdefault(char, cell)
    return _by_char


def decode_cells(data, at, limit=None):
    """(text, offset past the terminator) for a TXT2 message.

    Only 0xFF00 and up are controls here. The codes below 0x100 that
    the dialogue spends on the arrows are cells like any other - the two
    containers are drawn by different code, out of different fonts."""
    limit = len(data) if limit is None else min(limit, len(data))
    out = []
    table = cells()
    while at + 2 <= limit:
        unit = struct.unpack_from("<H", data, at)[0]
        at += 2
        if unit == TERMINATOR:
            return "".join(out), at
        if unit >= 0xFF00:
            out.append(controls.get(unit, "{$%04X}" % unit))
            continue
        char = table.get(unit)
        out.append(char if char is not None else "{$%04X}" % unit)
    return "".join(out), at


def encode_cells(text):
    """A TXT2 message back to bytes, terminator included."""
    table = _cells_reverse()
    units = []
    i = 0
    while i < len(text):
        for token, unit in _by_token:
            if unit >= 0xFF00 and text.startswith(token, i):
                units.append(unit)
                i += len(token)
                break
        else:
            if text.startswith("{$", i) and "}" in text[i : i + 12]:
                end = text.index("}", i) + 1
                try:
                    units.append(int(text[i + 2 : end - 1], 16))
                except ValueError:
                    raise JapaneseTextError(
                        _tr(
                            "{0} is neither a control code of this build nor a {{$XXXX}} cell"
                        ).format(text[i:end])
                    ) from None
                i = end
            else:
                cell = table.get(text[i])
                if cell is None:
                    raise JapaneseTextError(
                        _tr(
                            "{0!r} is not on this disc's 8x8 page, which contains all characters "
                            "available in TXT2"
                        ).format(text[i])
                    )
                units.append(cell)
                i += 1
    units.append(TERMINATOR)
    return struct.pack("<%dH" % len(units), *units)


# -------------------------------------------------------------------- MAIN.EXE and SOP.BIN
# --------------------------------------------------------------------
#
# These two use ordinary Shift-JIS, lead byte first, ended by a zero. These are the start offsets of
# the pools.

POOL_START = {"MAIN.EXE": 0x0F14, "SOP.BIN": 0x58}


def decode_pool(raw):
    """One NUL-terminated pool entry (without its terminator) -> text.

    A byte that does not start a character is escaped, so that the text can be written back
    unchanged.
    """
    out = []
    i = 0
    while i < len(raw):
        lead = raw[i]
        if i + 1 < len(raw) and (0x81 <= lead <= 0x9F or 0xE0 <= lead <= 0xEF):
            try:
                out.append(raw[i : i + 2].decode("shift_jis"))
                i += 2
                continue
            except UnicodeDecodeError:
                pass
        if lead == 0x0A:
            out.append("\n")
        elif 0x20 <= lead < 0x7F:
            out.append(chr(lead))
        else:
            out.append("{$%02X}" % lead)
        i += 1
    return "".join(out)


def encode_pool(text):
    """The other direction, without a terminator."""
    out = bytearray()
    i = 0
    while i < len(text):
        if text[i] == "\n":
            out.append(0x0A)
            i += 1
        elif text.startswith("{$", i) and "}" in text[i : i + 6]:
            end = text.index("}", i) + 1
            try:
                out.append(int(text[i + 2 : end - 1], 16))
            except ValueError:
                raise JapaneseTextError(_tr('{0} is not a {{$XX}} byte').format(text[i:end])) from None
            i = end
        else:
            try:
                out += text[i].encode("shift_jis")
            except UnicodeEncodeError:
                raise JapaneseTextError(_tr('{0!r} is not a Shift-JIS character').format(text[i])) from None
            i += 1
    return bytes(out)
