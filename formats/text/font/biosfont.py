"""The console's own 16x15 font, which the Japanese disc uses for its dialogue.

Its font page has kana and Latin letters but no kanji, so those come from the BIOS.

    layout      30 bytes a glyph, 15 rows of two bytes; bit 15 is the leftmost pixel
    order       JIS X 0208 ku-ten, counting only assigned cells. Index 0 is ku 1 ten 1
    extent      3,549 glyphs from ROM offset 0x66000, ending part way into ku 48
"""

import os
import struct
import sys
import zlib
import resources
from gui.i18n import tr as _tr

GLYPH_W = 16
GLYPH_H = 15
GLYPH_BYTES = 30
COUNT = 3549

# Offset of the table in a Japanese BIOS ROM. Only used by extract(); the program itself does not
# need a BIOS.
BIOS_OFFSET = 0x66000

FONT_FILE = "psx-kanji.bin"

_font = None  # the raw table, once read
_index = None  # {sjis code: glyph number}


class BiosFontError(Exception):
    """Raised when the font table can't be read."""


def fonts_dir():
    """The built-in data/fonts/ folder, next to the code or in the bundle of a built exe."""
    return resources.bundled("data", "fonts")


def _kuten_to_sjis(ku, ten):
    """The Shift-JIS code for a ku/ten cell, assigned or not."""
    lead = (ku + 257) // 2 if ku <= 62 else (ku + 385) // 2
    if ku % 2:
        trail = ten + 63 + (1 if ten >= 64 else 0)
    else:
        trail = ten + 158
    return (lead << 8) | trail


def index():
    """{Shift-JIS code: glyph number}, built once.

    The ROM has a glyph for every cell Python's codec can decode and skips the rest, so counting the
    decodable cells gives the number.
    """
    global _index
    if _index is None:
        table = {}
        for ku in range(1, 95):
            for ten in range(1, 95):
                code = _kuten_to_sjis(ku, ten)
                try:
                    bytes([code >> 8, code & 0xFF]).decode("shift_jis")
                except UnicodeDecodeError:
                    continue
                table[code] = len(table)
        _index = table
    return _index


def font():
    """The glyph table, read from data/fonts/ on first use."""
    global _font
    if _font is None:
        path = os.path.join(fonts_dir(), FONT_FILE)
        try:
            with open(path, "rb") as f:
                raw = zlib.decompress(f.read())
        except (OSError, zlib.error) as exc:
            raise BiosFontError(_tr("can't read {0}: {1}").format(path, exc)) from exc
        if len(raw) != COUNT * GLYPH_BYTES:
            raise BiosFontError(
                _tr('{0} holds {1} bytes, not the {2} a {3}-glyph table is').format(
                    path, len(raw), COUNT * GLYPH_BYTES, COUNT
                )
            )
        _font = raw
    return _font


def index_for(sjis):
    """The glyph number for a Shift-JIS code, or None if the font has
    no glyph for it - an unassigned cell, or one of the level-2 kanji
    the ROM ran out of room for."""
    number = index().get(sjis)
    if number is None or number >= COUNT:
        return None
    return number


def rows(sjis):
    """One glyph as 15 sixteen-bit row masks, bit 15 leftmost - or None
    if the font has no glyph for that character."""
    number = index_for(sjis)
    if number is None:
        return None
    at = number * GLYPH_BYTES
    data = font()
    return struct.unpack_from(">15H", data, at)


def is_blank(sjis):
    """Whether the glyph has visible pixels. A space has an empty cell, which is different from a
    missing glyph.
    """
    drawn = rows(sjis)
    return drawn is not None and not any(drawn)


def extract(bios):
    """The glyph table out of a Japanese BIOS image, for making data/fonts/psx-kanji.bin again:

        python -m formats.text.font.biosfont SCPH5500.BIN

    Raises BiosFontError if the table is not there. US and European BIOSes have no kanji.
    """
    want = COUNT * GLYPH_BYTES
    if len(bios) < BIOS_OFFSET + want:
        raise BiosFontError(
            _tr(
                '{0} bytes is too small to hold a font table at {1:#x} - a PlayStation BIOS is 512 KB'
            ).format(len(bios), BIOS_OFFSET)
        )
    raw = bios[BIOS_OFFSET : BIOS_OFFSET + want]
    drawn = sum(1 for i in range(0, want, GLYPH_BYTES) if any(raw[i : i + GLYPH_BYTES]))
    if drawn < COUNT // 2:
        raise BiosFontError(
            _tr(
                "only {0} of {1} glyphs are drawn - this ROM has no kanji font, so it isn't a Japanese BIOS"
            ).format(drawn, COUNT)
        )
    return raw


def _main(argv):
    if len(argv) != 2:
        print(__doc__)
        print("usage: python -m formats.text.font.biosfont <BIOS image>")
        return 2
    with open(argv[1], "rb") as f:
        raw = extract(f.read())
    path = os.path.join(fonts_dir(), FONT_FILE)
    os.makedirs(fonts_dir(), exist_ok=True)
    with open(path, "wb") as f:
        f.write(zlib.compress(raw, 9))
    print(f"wrote {path}, {os.path.getsize(path)} bytes " f"({len(raw)} uncompressed)")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
