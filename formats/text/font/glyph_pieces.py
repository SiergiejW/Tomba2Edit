"""Glyphs and words stored in several pieces, and how they fit together."""

from PyQt6.QtGui import QColor

from formats.text.font import fontpage
from gui.i18n import tr as _tr

# Sprites in more than one piece.
#
# The Spanish page splits some of its menu words: "Estado" is "Estad" in one place and "o" in
# another. So a sprite entry is either
#
#     (name, top, bottom, left, right)              one rectangle
#     (name, [(top, bottom, left, right), ...])     several, in reading order
#
# and pieces_of() reads both. The pieces are shown, drawn on, exported and imported as one word.


def pieces_of(entry):
    """Every rectangle a sprite entry covers, as [(t, b, l, r), ...]."""
    return [q[:4] for q in placed_pieces(entry)]


def placed_pieces(entry):
    """The pieces as (t, b, l, r, dx, dy): where each is on the page and where it goes in the
    assembled word.

    Without a (dx, dy) of their own, pieces go left to right, top aligned. Some words need one:

        Estado    "Estad" and "o" side by side
        Guardar   the top half and the bottom half of the word, stored side by side
        Cargar    the left half, and the right half cut into an upper and a lower piece
    """
    raw = entry[1] if len(entry) == 2 else [tuple(entry[1:])]
    out = []
    at = 0
    for piece in raw:
        piece = tuple(piece)
        if len(piece) >= 6:
            out.append(piece[:6])
        else:
            t, b, l, r = piece
            out.append((t, b, l, r, at, 0))
            at += r - l
    return out


def double_cells(top, bottom, left, right, label):
    """One entry per 16-pixel cell across a double-width glyph row.

    The row has separate glyphs (a circle, a large square, arrows, card suits), so each one can be
    selected and edited on its own.
    """
    out = []
    for i, x in enumerate(range(left, right, 16)):
        end = min(x + 16, right)
        if end - x < 8:
            break
        out.append((f"{label} {i + 1}", top, bottom, x, end))
    return tuple(out)


def name_of(entry):
    """A sprite entry's name, whichever form it takes."""
    return entry[0]


def assembled_size(placed):
    """The (width, height) the placed pieces cover."""
    return (
        max((dx + (r - l) for _t, _b, l, r, dx, _dy in placed), default=0),
        max((dy + (b - t) for t, b, _l, _r, _dx, dy in placed), default=0),
    )


# Contents of the page by row, with the names from the module docstring of
# formats/text/font/fontpage.py.
def regions(glyph_top=fontpage.GLYPH_TOP):
    """What is where, in page rows. Only the start of the dialogue grid differs between builds (see
    formats/text/dicts.GLYPH_TOP); everything below it is at a fixed row.
    """
    return (
        (_tr("system font 8x8"), fontpage.SYSTEM_TOP, glyph_top, QColor(90, 170, 255, 190)),
        (_tr("dialogue font 8x16"), glyph_top, glyph_top + 128, QColor(120, 220, 120, 190)),
        (_tr("menu artwork"), glyph_top + 128, fontpage.CLUT_TOP, QColor(240, 170, 60, 190)),
        ("palettes", fontpage.CLUT_TOP, fontpage.PAGE_H, QColor(230, 110, 110, 190)),
    )


# The background behind transparent texels. The canvas paints it, so it does not scale with the zoom
# like the glyph. It is dark because the font is light, but not black, so that an erased texel still
# differs from a dark one.
CHECKER_LIGHT = QColor(104, 104, 112)
CHECKER_DARK = QColor(88, 88, 96)
