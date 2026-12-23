"""A disc's character table, as a translation can change it.

The game's text is bytes, and what character a byte draws is decided in
two independent places:

    the font page   what shape sits in the grid cell (formats/text/fontpage)
    the table       what character that code means (tombadict)

A translation has to change both, and they have to agree. This module
owns the table half and persists it beside the disc, so a Polish build
keeps its own meanings for codes the US disc spends on symbols it never
prints.

Byte and cell are the same number for an ordinary glyph, but not for
everything: a space encodes to 0xFB and {$CIRCLE} to 0xCD, and the game
acts on those rather than looking them up in the grid. Codes that only
ever draw - which is every code a translation should be claiming - have
cell equal to byte, so a translation table needs only one mapping.

The table is applied by mutating tombadict.letters in place. Every
reader and both packers hold a reference to that one dict, so applying a
table reaches all of them at once; _BASE keeps the disc's own meanings so
a table can be swapped or dropped without reloading anything.
"""
import json
import os

from formats.text import tombadict
from gui.i18n import tr as _tr

# The table as shipped, kept so applying a translation stays reversible.
_BASE = dict(tombadict.letters)

FILENAME = "tombadict.json"

# Codes the game acts on rather than draws. A translation must not claim
# these whatever the page shows at them, because the renderer never
# reaches the grid for them.
CONTROL_CODES = frozenset(
    {0x00, 0xC1, 0xC2, 0xFB, 0xFE, 0xFF}
    | set(range(0x60, 0x68))       # line and cursor controls
    | set(range(0xCD, 0xD1))       # the button icons
    | set(range(0xF0, 0xF5))       # the colour controls
)


class Table:
    """One translation's {code: character}, plus what it is called."""

    def __init__(self, name="", chars=None, glyph_top=None):
        self.name = name
        self.chars = dict(chars or {})
        self.glyph_top = glyph_top
        self._cells = None

    def letters(self):
        """The disc's own meanings with this table's laid over them."""
        merged = dict(_BASE)
        merged.update(self.chars)
        return merged

    def cells(self):
        """{character: code} for the codes that draw, cached.

        Controls are left out: they have no glyph behind them, so a
        renderer asking "which cell draws this" must not be given one."""
        if self._cells is None:
            self._cells = {}
            for code, text in self.letters().items():
                if code in CONTROL_CODES or not text:
                    continue
                self._cells.setdefault(text, code)
            # This table's own claims win, matching how the packer picks
            # a code, so the preview draws the cell the text will encode
            # to rather than one the disc happened to have already.
            for code, text in self.chars.items():
                if text and code not in CONTROL_CODES:
                    self._cells[text] = code
        return self._cells

    def claim(self, code, char):
        """Give a code a character. An empty character releases it."""
        if code in CONTROL_CODES:
            raise ValueError(
                _tr('Code 0x{0:02X} is a control the game acts on, not a glyph it draws. Claiming it would not show a character.').format(code))
        if char:
            self.chars[code] = char
        else:
            self.chars.pop(code, None)
        self._cells = None

    def to_json(self):
        return {
            "name": self.name,
            "glyph_top": self.glyph_top,
            # JSON keys are strings; written as hex so the file reads
            # the same way the codes are talked about everywhere else.
            "chars": {f"0x{c:02X}": s for c, s in sorted(self.chars.items())},
        }

    @classmethod
    def from_json(cls, blob):
        chars = {}
        for key, value in (blob.get("chars") or {}).items():
            chars[int(key, 0)] = value
        return cls(blob.get("name", ""), chars, blob.get("glyph_top"))


_active = Table()
_build = ""


def active():
    """The table in force."""
    return _active


def build():
    """Which disc's meanings the table is sitting on."""
    return _build


def use_build(name):
    """Make this build's own meanings the base a translation sits on.

    The codes are not shared. Where the US disc spends 0xA0 to 0xDF on
    kana and button icons, the German and Spanish discs draw 64 accented
    letters, so reading a German disc through the US base turns
    "Uberquert" into "{$BC}berquert" and "Achz" into "{$A4}chz" - which
    is exactly what it did.

    Re-applies whatever translation is in force, so switching build
    keeps a translator's own claims rather than dropping them."""
    global _BASE, _build
    from formats.text import dicts

    _build = name
    from formats.text import jptext
    jptext.use_chinese(name == "zh-retail")
    _BASE = dicts.for_build(name)
    return apply(_active)


def open_disc(cd_folder, exe_path=None):
    """Put the character table of the game files in `cd_folder` in force, with the translation saved
    beside them. Returns (build, why). MAIN.EXE names the language; a project keeps it one folder up."""
    from formats.text import dicts, fontpage

    page = fontpage.read_page(cd_folder)
    exe = b""
    for path in (exe_path, os.path.join(cd_folder, "MAIN.EXE"),
                 os.path.join(os.path.dirname(os.path.abspath(cd_folder)), "MAIN.EXE")):
        try:
            with open(path or "", "rb") as f:
                exe = f.read()
            break
        except OSError:
            continue
    build, why = dicts.detect(page, exe)
    use_build(build)
    load(cd_folder)
    return build, why


def apply(table):
    """Make `table` the one in force, everywhere at once."""
    global _active
    _active = table or Table()
    tombadict.letters.clear()
    tombadict.letters.update(_active.letters())
    # The packers keep a reverse of the table, built once; it has to be
    # rebuilt now or text would still encode with the old meanings.
    from formats.text import txtd_packer
    txtd_packer.refresh_tables(_active.chars)
    return _active


def path_for(cd_folder):
    return os.path.join(cd_folder, FILENAME)


def load(cd_folder):
    """The translation saved beside this disc, applied. An empty table
    if there is none, which leaves the disc's own meanings in force."""
    path = path_for(cd_folder)
    if not os.path.exists(path):
        return apply(Table())
    with open(path, "r", encoding="utf-8") as f:
        return apply(Table.from_json(json.load(f)))


def save(cd_folder, table=None):
    """Write the table beside the disc it belongs to."""
    table = table or _active
    path = path_for(cd_folder)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(table.to_json(), f, ensure_ascii=False, indent=2)
    return path


def suggest_codes(page, chars, used_codes=(), top=None):
    """Where a set of new characters could live: {character: code}.

    Blank cells first and in order, then cells that draw art no text on
    the disc asks for - taking a blank one costs nothing, and taking an
    art one costs a symbol nobody sees. A character already in the table
    is not given a second code, and characters that run out of room are
    returned separately.

    This only claims the code. The cell it points at is still blank
    until someone draws the glyph in the Translation tab, which is the
    whole point of assigning it there rather than silently."""
    have = active().cells()
    wanted = [c for c in chars if c not in have]
    room = free_codes(page, used_codes, top)
    spare = ([code for code, state, _c in room if state == "blank"]
             + [code for code, state, _c in room if state == "art"])
    picked, unplaced = {}, []
    for char in wanted:
        if spare:
            picked[char] = spare.pop(0)
        else:
            unplaced.append(char)
    return picked, unplaced


def free_codes(page, used_codes=(), top=None):
    """Which codes a translation can take, and what taking each costs.

    Returns [(code, state, character)] where state is one of:

        "blank"   nothing drawn there and nothing names it - free
        "art"     a shape is drawn but no text on the disc asks for it,
                  so claiming it replaces art nobody sees
        "taken"   the disc's own text uses it

    `used_codes` is what the disc's text was measured to use; without it
    every named code counts as taken, which is the safe assumption."""
    from formats.text import fontpage

    if top is None:
        top = fontpage.GLYPH_TOP
    used = set(used_codes)
    out = []
    for code in range(256):
        if code in CONTROL_CODES:
            continue
        cell = fontpage.get_glyph(page, code, top)
        if cell is None:
            continue
        drawn = any(v for row in cell for v in row)
        if used:
            taken = code in used
        else:
            taken = code in _BASE
        if taken:
            state = "taken"
        elif drawn:
            state = "art"
        else:
            state = "blank"
        out.append((code, state, _active.letters().get(code)))
    return out
