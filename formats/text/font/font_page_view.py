"""Shows the whole font and menu page of the game.

The page (chunk 0 of TOMBA2.IMG, 256x256 at 4 bits) holds both fonts, the menu words that are drawn
as pictures, and the palettes in its last rows; see formats/text/font/fontpage.py. Its colours
depend on the palette the game uses at the time, so one is chosen here. CLUTS below lists the
palette of each region in the game.
"""

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPen
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

import os

from formats.text.font import fontpage
from formats.text import dicts
from formats.text import translation
from gui.widgets import mascot
from gui.widgets.pixel_canvas import PixelCanvas, fit_zoom
from gui.i18n import tr as _tr
from gui.i18n import N_
from formats.text.font.glyph_pieces import (
    CHECKER_DARK,
    CHECKER_LIGHT,
    assembled_size,
    double_cells,
    name_of,
    pieces_of,
    placed_pieces,
    regions,
)
from formats.text.font.glyph_detail import _Detail

# Position of the menu artwork and the palette of each piece. Both were taken from the page and from
# captures of the game - see the note on halves below.
#
# (name, top row, bottom row, left column, right column)
SPRITES = (
    # "GET", the item-pickup word. It is in the last row of the SYSTEM font, cells 0x99-0x9b, and
    # not with the other artwork. It uses indices 1-7 and its own palette, while system glyphs use
    # the font palette.
    ("GET", 32, 40, 200, 224),
    # The menu words lie on the same 8-pixel columns as the text: Items takes 7 of them, Event 8,
    # Status 8 and Help 6.
    ("Items", 176, 192, 0, 56),
    ("Event", 176, 192, 56, 120),
    ("Status", 176, 192, 120, 184),
    ("Help", 176, 192, 184, 232),
    # The health row. From "2" on, every glyph has a 16-wide cell, x24 to x200, and Full!! takes two
    # more. "+" is centred in x0..16 and "1" is 8 wide.
    ("+", 192, 208, 0, 16),
    ("digit 1", 192, 208, 16, 24),
    ("digit 2", 192, 208, 24, 40),
    ("digit 3", 192, 208, 40, 56),
    ("digit 4", 192, 208, 56, 72),
    ("digit 5", 192, 208, 72, 88),
    ("digit 6", 192, 208, 88, 104),
    ("digit 7", 192, 208, 104, 120),
    ("digit 8", 192, 208, 120, 136),
    ("digit 9", 192, 208, 136, 152),
    ("digit 0", 192, 208, 152, 168),
    ("Full!!", 192, 208, 168, 200),
    # Six columns each. In the cells at x0 and x48 the ink starts exactly 3 pixels from the left in
    # both, which confirms the width.
    ("Load", 208, 224, 0, 48),
    ("Save", 208, 224, 48, 96),
    # The dialogue frame: the shallow top, the part with the two side edges, and the deeper top. The
    # game builds every box from these three. The art is 18 wide every 24 pixels (see
    # fontpage.FRAME_PIECES), so each piece has three columns, grid cells 0xD7 to 0xDF.
    ("frame shallow top", fontpage.FRAME_Y, fontpage.FRAME_Y + 16, 184, 208),
    ("frame sides", fontpage.FRAME_Y, fontpage.FRAME_Y + 16, 208, 232),
    ("frame deep top", fontpage.FRAME_Y, fontpage.FRAME_Y + 16, 232, 256),
)

# A palette here holds two gradients, one at 1-6 and another at 10-15, and a sprite uses the half it
# was drawn for:
#
#     Items, Event, Status, Help, Load, Save   10-15 only
#     Full!!                                   1-11, both halves
#     the health digits and +                  1-7
#
# The menu words come in several colours for the menu's states: the same picture with another
# palette.
HIGH_HALF = {
    (240, 1): "yellow",
    (241, 1): "green",
    (242, 1): "blue",  # Status and Load, as captured
    (243, 1): "pink",  # Start Game, as captured
}

# The palette each sprite opens with. The four high-half palettes are one colour each (240/1 yellow,
# 241/1 green, 242/1 blue, 243/1 pink) and the menu gives each word its own. The title screen does
# the same; see TITLE_CLUTS.
SPRITE_CLUTS = {
    # The frame uses the palette of its box: (255, 2) is the grey dialogue box, (255, 3) the pink
    # one of item notices, (254, 3) the pale yellow of the control hints. The art is the same in all
    # three.
    "frame shallow top": fontpage.FRAME_CLUT,
    "frame sides": fontpage.FRAME_CLUT,
    "frame deep top": fontpage.FRAME_CLUT,
    "GET": (241, 2),
    "Items": (240, 1),
    "Event": (241, 1),
    "Status": (242, 1),
    "Help": (243, 1),
    "Load": (242, 1),
    "Save": (243, 1),
    "Full!!": (241, 2),
}
# Every cell of the health row shares the digits' palette.
for _n in (
    "+",
    "digit 0",
    "digit 1",
    "digit 2",
    "digit 3",
    "digit 4",
    "digit 5",
    "digit 6",
    "digit 7",
    "digit 8",
    "digit 9",
):
    SPRITE_CLUTS[_n] = (241, 2)

# The two fonts. Every dialogue capture - the NPC box, Zippo and Tomba's,
# the controls menu, the intro text - matches this one to within a mean
# colour error of 19 to 36.
FONT_CLUT = (240, 3)

# The dialogue grid is always 8 rows of 16 pixels, one row per 32 codes. Where it starts depends on
# the build, and so does where it ends.
#
# The codes below are drawn two cells wide: kana and symbols that need 16 pixels.
GRID_ROWS = 8
GRID_HEIGHT = GRID_ROWS * 16

DOUBLE_FIRST = 0xA0
# To the end of the row, because the dialogue frame after the kana is double width too.
DOUBLE_LAST = 0xDF

# Only the US page has double-width codes. The European discs use the same codes for accented
# letters, 8 wide, so they get None.
DOUBLE_RUN = {
    "us-retail": (DOUBLE_FIRST, DOUBLE_LAST),
    "us-demo": (DOUBLE_FIRST, DOUBLE_LAST),
    "de-retail": None,
    "sp-retail": None,
}

# The title screen, chunk 2 of the IMG (AREA_02).
#
# Its menu (New Game, Load Game, Options, Start Game) is artwork, not text, so a translation has to
# redraw it here.
#
# New Game and Load Game touch each other. The border is at x848: New Game is 80 wide, from x768. In
# this palette indices 0 to 7 draw NOTHING, not just 0.
TITLE_SPRITES = (
    ("New Game", 1, 17, 768, 848),
    ("Load Game", 1, 17, 848, 936),
    ("Options", 1, 17, 936, 1008),
    ("Start Game", 17, 33, 768, 864),
)

# Four gradients, one per menu state, for the same art. 252/15 is the blue and cyan of the entry
# under the cursor; 251, 253 and 254 are pink, yellow and green. Index 1 is TRANSPARENT in all four.
#
# Left of x640 is the title picture, which is 8bpp: one 320x240 image, two of the page's texels per
# pixel, with a 256-colour palette in row 255. It is replaced as a whole, by exporting and importing
# it, and the new picture gets a new palette in row 255.
#
# The box below is its size in VRAM, in 4bpp texels, so it is twice as wide as the picture.
TITLE_DEEP = ((N_("title picture"), 0, 240, 0, 640),)
TITLE_DEEP_ROW = 255

# One palette per entry: New Game is yellow, Load Game green and Options blue. Pink for Start Game
# is not confirmed.
#
# The European title menus are four columns of two lines, "Neues" / "Spiel" and "Spiel" / "laden".
# The fourth word does not fit the page, so the disc itself splits it: "Optione" and "n" in German,
# "Opcione" and "es" in Spanish.
DE_TITLE_SPRITES = (
    (N_("Neues / Spiel (New Game)"), 0, 32, 768, 824),
    (N_("Spiel / laden (Load Game)"), 0, 32, 824, 872),
    (N_("Spiel / starten (Start Game)"), 0, 32, 872, 944),
    (N_("Optione + n (Options, wrapped)"), 0, 32, 944, 1016),
)
SP_TITLE_SPRITES = (
    (N_("Nuevo / juego (New Game)"), 0, 32, 768, 824),
    (N_("Cargar / juego (Load Game)"), 0, 32, 824, 880),
    (N_("Comenzar / juego (Start Game)"), 0, 32, 880, 952),
    (N_("Opcione + es (Options, wrapped)"), 0, 32, 952, 1016),
)

TITLE_CLUT = (252, 15)
TITLE_CLUTS = {"New Game": (253, 15), "Load Game": (254, 15), "Options": (252, 15), "Start Game": (251, 15)}

# Named by colour, for the palette list.
TITLE_PALETTES = {
    (251, 15): N_("pink - Start Game"),
    (252, 15): N_("blue - Options"),
    (253, 15): N_("yellow - New Game"),
    (254, 15): N_("green - Load Game"),
}


# The menu artwork on the European pages. The two extra rows of accented letters move it to the
# right end of grid rows and into rows 224-239, which are empty on the US page.
#
# Every box lies on the 8-pixel columns. Words are named where they can be read and match MAIN.EXE;
# two blocks per build in the system rows are unknown and named by position. The first ones are 8
# rows tall, y56..64.
DE_SPRITES = (
    # Ereignis is cut into a top half and a bottom half, stored next to each other, like Guardar on
    # the Spanish page.
    (N_("Ereignis (Event)"), [(56, 64, 96, 160, 0, 0), (56, 64, 160, 224, 0, 8)]),
    (N_("Laden (Load)"), 128, 144, 200, 256),
    # The accented capitals (y144..160, codes 0xA0-0xBF) and lowercase (y160..176, codes 0xC0-0xDF)
    # are not listed, because they are grid cells and are edited one by one.
    #
    # One word per box. Hilfe and Speichern touch at x176.
    ("Status", 176, 192, 64, 128),
    (N_("Hilfe (Help)"), 176, 192, 128, 176),
    (N_("Speichern (Save)"), 176, 192, 176, 240),
    # The health row is where the US page keeps it, cell for cell -
    # rows 224..240 here against 192..208 there, but the same 16-pixel
    # cells at the same x. "100%" stands where "Full!!" does.
    ("+", 224, 240, 0, 16),
    ("digit 1", 224, 240, 16, 24),
    ("digit 2", 224, 240, 24, 40),
    ("digit 3", 224, 240, 40, 56),
    ("digit 4", 224, 240, 56, 72),
    ("digit 5", 224, 240, 72, 88),
    ("digit 6", 224, 240, 88, 104),
    ("digit 7", 224, 240, 104, 120),
    ("digit 8", 224, 240, 120, 136),
    ("digit 9", 224, 240, 136, 152),
    ("digit 0", 224, 240, 152, 168),
    ("100%", 224, 240, 168, 200),
    # "Objkte" is at y216. Its missing "e" is stored as two stacked halves at y56, left of Ereignis.
    (N_("Objkte (Items)"), [(216, 232, 200, 248, 0, 0), (56, 64, 64, 80, 48, 0), (56, 64, 80, 96, 48, 8)]),
    # The double-width glyphs: the circle, the big square and others. Every 16-pixel cell of both
    # rows is used.
    *double_cells(192, 208, 0, 224, "double glyph"),
    *double_cells(208, 224, 0, 176, N_("double glyph row 2 -")),
    # The dialogue border: the same three pieces as on the US page (fontpage.FRAME_PIECES), here at
    # y208 and not y136.
    ("frame shallow top", 208, 216, 184, 208),
    ("frame sides", 208, 216, 208, 232),
    ("frame deep top", 208, 216, 232, 256),
)
SP_SPRITES = (
    # Whole words from the memory-card screens: "Cargar" on the left and "Guardar" on the right.
    # They are about twelve rows tall, so they take two system rows, together with the ends of the
    # glyphs above.
    #
    # Guardar further down is ONE word cut into a top and a bottom half, stored side by side.
    (N_("Guardar (Save)"), [(56, 64, 64, 128, 0, 0), (56, 64, 128, 192, 0, 8)]),
    (N_("Ayuda (Help)"), 128, 144, 200, 256),
    (N_("Objetos (Items)"), 176, 192, 64, 136),
    (N_("Sucesos (Event)"), 176, 192, 136, 208),
    # Words in pieces. "Estado" is "Estad" at the end of the y176 row and an "o" further down.
    # "Cargar" is in three pieces, the last one a letter cut in half. They are shown, drawn on and
    # exported as whole words.
    (N_("Estado (Status)"), [(176, 192, 208, 256), (216, 232, 200, 216)]),
    # Cargar in three: the left half whole, and the right half itself
    # cut into an upper and a lower piece kept apart.
    (
        N_("Cargar (Load)"),
        [(216, 232, 216, 256, 0, 0), (232, 240, 200, 216, 40, 0), (232, 240, 216, 232, 40, 8)],
    ),
    ("+", 224, 240, 0, 16),
    ("digit 1", 224, 240, 16, 24),
    ("digit 2", 224, 240, 24, 40),
    ("digit 3", 224, 240, 40, 56),
    ("digit 4", 224, 240, 56, 72),
    ("digit 5", 224, 240, 72, 88),
    ("digit 6", 224, 240, 88, 104),
    ("digit 7", 224, 240, 104, 120),
    ("digit 8", 224, 240, 120, 136),
    ("digit 9", 224, 240, 136, 152),
    ("digit 0", 224, 240, 152, 168),
    ("100%", 224, 240, 168, 200),
    *double_cells(192, 208, 0, 224, "double glyph"),
    *double_cells(208, 224, 0, 176, N_("double glyph row 2 -")),
    # The dialogue border: the same three pieces as on the US page (fontpage.FRAME_PIECES), here at
    # y208 and not y136.
    ("frame shallow top", 208, 216, 184, 208),
    ("frame sides", 208, 216, 208, 232),
    ("frame deep top", 208, 216, 232, 256),
)
# Palettes other than the menu words' blue, for the double-width glyphs and the dialogue border.
# They are matched on the start of the name. Which of 240/1 to 243/1 each European menu word uses in
# the game is not known, so all open blue.
_EURO_CLUT_OVERRIDES = {
    "double glyph": (242, 2),
    "frame shallow top": (246, 2),
    "frame sides": (246, 2),
    "frame deep top": (246, 2),
}


def _euro_cluts(sprites):
    """Blue for the menu words, the health palette for the health row."""
    out = {}
    for entry in sprites:
        name = name_of(entry)
        top = pieces_of(entry)[0][0]
        override = next((v for k, v in _EURO_CLUT_OVERRIDES.items() if name.startswith(k)), None)
        out[name] = override or ((241, 2) if top == 224 else (242, 1))
    return out


# The other PAL discs.
#
# English PAL, French and Italian have the same layout as German and Spanish. Only the menu words
# have their own boxes, because their widths differ.
_PAL_SHARED = tuple(
    e for e in DE_SPRITES if name_of(e).startswith(("double glyph", "frame", "digit", "+", "100%"))
)

EU_SPRITES = (
    # The English PAL disc keeps "Save" flat - its two halves are the
    # left and right of the word, already side by side, unlike the
    # German and Italian ones which are stacked.
    ("Save", 56, 64, 64, 112),
    ("Help", 128, 144, 200, 248),
    ("Items", 176, 192, 64, 120),
    ("Event", 176, 192, 120, 184),
    ("Status", 176, 192, 184, 248),
    ("Load", 216, 232, 200, 248),
) + _PAL_SHARED

FR_SPRITES = (
    # "Faits" is stored in two halves, like Ereignis on the German page.
    (N_("Faits (Events)"), [(56, 64, 104, 152, 0, 0), (56, 64, 152, 200, 0, 8)]),
    (N_("Etat (Status)"), 128, 144, 200, 248),
    (N_("Objets (Items)"), 176, 192, 64, 128),
    (N_("Charger (Load)"), 176, 192, 128, 192),
    (N_("Sauvegarde (Save)"), 176, 192, 192, 248),
    (N_("Aide (Help)"), 216, 232, 200, 248),
) + _PAL_SHARED

IT_SPRITES = (
    (N_("Salva (Save)"), [(56, 64, 64, 120, 0, 0), (56, 64, 120, 176, 0, 8)]),
    (N_("Carica (Load)"), 128, 144, 200, 256),
    (N_("Oggetti (Items)"), 176, 192, 64, 128),
    (N_("Eventi (Events)"), 176, 192, 128, 192),
    (N_("Stato (Status)"), 176, 192, 192, 248),
    (N_("Aiuto (Help)"), 216, 232, 200, 256),
) + _PAL_SHARED

DE_CLUTS = _euro_cluts(DE_SPRITES)
SP_CLUTS = _euro_cluts(SP_SPRITES)
EU_CLUTS = _euro_cluts(EU_SPRITES)
FR_CLUTS = _euro_cluts(FR_SPRITES)
IT_CLUTS = _euro_cluts(IT_SPRITES)


class PageKind:
    """A page the tab can show, and its known contents.

    The font page and the title screen are both 4bpp pages of the same IMG and are edited in the
    same way, but only the font page is a grid of glyphs. The differences between them are defined
    here.
    """

    def __init__(
        self,
        label,
        spec,
        sprites,
        cluts,
        default_clut,
        grid,
        bands,
        palettes=None,
        deep=(),
        deep_row=None,
        by_build=None,
        cluts_by_build=None,
    ):
        self.label = label
        # Per-build overrides, for pages whose artwork moves between
        # builds - see DE_SPRITES.
        self.by_build = by_build or {}
        self.cluts_by_build = cluts_by_build or {}
        self.palettes = palettes  # (row, slot) -> what it is for
        self.deep = deep  # 8bpp boxes: shown, not edited
        self.deep_row = deep_row  # the CLUT row they read through
        self.spec = spec  # formats.text.font.fontpage.PageSpec
        self.sprites = sprites
        self.cluts = cluts  # sprite name -> (row, slot)
        self.default_clut = default_clut
        self.grid = grid  # are there glyph cells to pick?
        self._bands = bands

    def regions(self, glyph_top):
        return self._bands(glyph_top)

    def sprites_for(self, build):
        return self.by_build.get(build, self.sprites)

    def cluts_for(self, build):
        return self.cluts_by_build.get(build, self.cluts)

    def deep_at(self, x, y):
        """The name of the 8bpp picture drawn over this texel, if any.

        An 8bpp pixel is two 4bpp texels, so the picture on screen is half as wide as the VRAM it
        uses. This works with the position on screen.
        """
        for name, top, bottom, left, right in self.deep:
            if top <= y < bottom and left <= x < left + (right - left) // 2:
                return name
        return None

    def deep_covers(self, x, y):
        """Whether this texel is part of an 8bpp picture in VRAM.

        The whole area counts, including unused parts, because it must not be shown as 4bpp.
        """
        for _name, top, bottom, left, right in self.deep:
            if top <= y < bottom and left <= x < right:
                return True
        return False

    def deep_box(self, name):
        """(x, y, w, h) of the picture as drawn, in page texels."""
        for this, top, bottom, left, right in self.deep:
            if this == name:
                return (left, top, (right - left) // 2, bottom - top)
        return None

    def sprites_in_row(self, y, build=None):
        """Is there anything 4bpp on this row of the page?"""
        return any(
            top <= y < bottom
            for entry in self.sprites_for(build or dicts.DEFAULT_BUILD)
            for top, bottom, _l, _r in pieces_of(entry)
        )

    def deep_palette(self, cluts):
        """The 8bpp palette: every slot of deep_row, end to end."""
        out = []
        for row, _slot, pal in cluts:
            if row == self.deep_row:
                out.extend(pal)
        return out

    def named(self):
        """Palette per named part, for annotating the palette list."""
        if self.palettes:
            return {name: key for key, name in self.palettes.items()}
        out = {}
        if self.grid:
            out["dialogue and system font"] = self.default_clut
        for name, where in self.cluts.items():
            out.setdefault(name, where)
        return out


def _title_bands(_glyph_top):
    return (
        ("artwork", 0, fontpage.TITLE.clut_top, QColor(240, 170, 60, 190)),
        ("palettes", fontpage.TITLE.clut_top, fontpage.TITLE.height, QColor(230, 110, 110, 190)),
    )


FONT_PAGE = PageKind(
    "AREA_00 Fonts",
    fontpage.FONTS,
    SPRITES,
    SPRITE_CLUTS,
    FONT_CLUT,
    True,
    regions,
    by_build={
        "de-retail": DE_SPRITES,
        "sp-retail": SP_SPRITES,
        "eu-retail": EU_SPRITES,
        "fr-retail": FR_SPRITES,
        "it-retail": IT_SPRITES,
        # The Japanese page has a different layout that is not mapped, so its table is empty and no
        # sprite boxes are shown.
        "jp-retail": (),
        "zh-retail": (),
    },
    cluts_by_build={
        "de-retail": DE_CLUTS,
        "sp-retail": SP_CLUTS,
        "eu-retail": EU_CLUTS,
        "fr-retail": FR_CLUTS,
        "it-retail": IT_CLUTS,
        "jp-retail": {},
        "zh-retail": {},
    },
)
DE_TITLE_CLUTS = {_s[0]: TITLE_CLUT for _s in DE_TITLE_SPRITES}
SP_TITLE_CLUTS = {_s[0]: TITLE_CLUT for _s in SP_TITLE_SPRITES}

TITLE_PAGE = PageKind(
    N_("AREA_02 Main Title"),
    fontpage.TITLE,
    TITLE_SPRITES,
    TITLE_CLUTS,
    TITLE_CLUT,
    False,
    _title_bands,
    TITLE_PALETTES,
    TITLE_DEEP,
    TITLE_DEEP_ROW,
    by_build={"de-retail": DE_TITLE_SPRITES, "sp-retail": SP_TITLE_SPRITES, "jp-retail": (), "zh-retail": ()},
    cluts_by_build={"de-retail": DE_TITLE_CLUTS, "sp-retail": SP_TITLE_CLUTS},
)
PAGE_KINDS = (FONT_PAGE, TITLE_PAGE)


class FontPageView(QWidget):
    """The page at a chosen palette, with its regions marked."""

    # What was clicked: ("glyph", code) or ("sprite", name).
    selected = pyqtSignal(str, object)
    # The page was written to TOMBA2.IMG. It is part of chunk 0's VRAM, so anything showing VRAM has
    # to reload.
    saved = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.page = None
        self.cluts = []
        self.cd_folder = None
        self.kind = FONT_PAGE  # which page is on show
        # Which disc this is. The page layout, where the dialogue grid
        # starts and which characters the cells mean all follow from it,
        # so getting it wrong shows up as artwork sliced in half.
        self.build = dicts.DEFAULT_BUILD
        self.detected = dicts.DEFAULT_BUILD
        self.detected_why = ""
        self.states = {}  # sprite name -> palette chosen for it
        # Changes since the page was read, as a list of actions, newest last. An action is a list of
        # (x, y, old value) for one stroke or one import, and Undo reverts one action.
        self.history = []
        self.stroke = []
        self.original = None  # the page as the disc has it
        self.clipboard = None  # texels copied from a glyph
        self.table = None  # the disc's character table
        # Where this build's dialogue grid starts. 40 on the US discs,
        # 66 on the German and Spanish ones - see regions().
        self.glyph_top = fontpage.GLYPH_TOP
        self.selection = None  # ("glyph", code) | ("sprite", name)

        self.canvas = _PageCanvas()
        self.canvas.checker_light = CHECKER_LIGHT
        self.canvas.checker_dark = CHECKER_DARK
        self.canvas.clicked.connect(self._clicked)
        self.canvas.arrow.connect(self._move_selection)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.canvas)

        self.build_box = QComboBox()
        self.build_box.setToolTip(
            _tr(
                "The disc's layout of the page. Auto detects it from the page (rows 224-239 are "
                "empty on US discs and have artwork on European ones) and from texts in "
                "MAIN.EXE. Change it if the detection is wrong."
            )
        )
        self.build_box.addItem(_tr("Auto"), None)
        for _b in dicts.builds():
            self.build_box.addItem(_b, _b)
        self.build_box.currentIndexChanged.connect(self._build_changed)

        self.page_tabs = QTabBar()
        self.page_tabs.setExpanding(False)
        self.page_tabs.setToolTip(
            _tr(
                "The page to edit. The fonts are on one 4bpp page of the IMG and the title "
                "screen is on another. The title menu is artwork and not text, so it can only be "
                "translated by redrawing it here."
            )
        )
        for kind in PAGE_KINDS:
            self.page_tabs.addTab(kind.label)
        self.page_tabs.currentChanged.connect(self._page_changed)

        self.clut_box = QComboBox()
        self.clut_box.setToolTip(
            _tr(
                "The palette used to show the page. A 4bpp page contains palette indices and not "
                "colours, so the same rows can be white text in a dialogue box and orange "
                "artwork in a menu. This only changes the view, not the data."
            )
        )
        self.clut_box.currentIndexChanged.connect(self._redraw)

        self.regions_check = QCheckBox(_tr("Regions"))
        self.regions_check.setChecked(True)
        self.regions_check.setToolTip(
            _tr("Show the positions of the two fonts, the menu artwork and the palettes on the "
                "page.")
        )
        self.regions_check.toggled.connect(self._toggle_regions)

        self.cells_check = QCheckBox(_tr("What's selectable"))
        self.cells_check.setChecked(True)
        self.cells_check.setToolTip(
            _tr(
                "Outline everything that can be selected: glyph cells, double-width glyphs and "
                "menu sprites."
            )
        )
        self.cells_check.toggled.connect(self._toggle_cells)

        self.export_button = QPushButton(_tr("Export..."))
        self.export_button.setToolTip(
            _tr(
                "Export the selection as a PNG in the colours shown here. Edit it in any program "
                "and load it with Import."
            )
        )
        self.export_button.clicked.connect(self.export_selection)

        self.import_button = QPushButton(_tr("Import..."))
        self.import_button.setToolTip(
            _tr(
                "Replace the selected part with a PNG of the same size. Every pixel is matched "
                "to the nearest colour in that part's own palette, because the page stores "
                "palette indices and not colours."
            )
        )
        self.import_button.clicked.connect(self.import_selection)

        self.page_export = QPushButton(_tr("Export page..."))
        self.page_export.setToolTip(
            _tr(
                "Export the whole page as one indexed PNG with all glyphs, sprites and palettes. "
                "One pixel per texel, and the pixel values are the 4-bit indices, so importing "
                "it back without changes gives the same data."
            )
        )
        self.page_export.clicked.connect(self.export_page)

        self.page_import = QPushButton(_tr("Import page..."))
        self.page_import.setToolTip(
            _tr(
                "Replace the whole page from an indexed PNG of the same size. It must be indexed "
                "(mode P), because the pixels are CLUT indices. An RGB copy does not contain "
                "them."
            )
        )
        self.page_import.clicked.connect(self.import_page)

        self.info = QLabel(_tr("No disc open."))

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 4, 8, 4)
        bar.addWidget(QLabel(_tr("Build:")))
        bar.addWidget(self.build_box)
        bar.addWidget(QLabel(_tr("Palette:")))
        bar.addWidget(self.clut_box, 1)
        bar.addWidget(self.regions_check)
        bar.addWidget(self.cells_check)
        bar.addWidget(self.page_export)
        bar.addWidget(self.page_import)
        bar.addWidget(self.info, 2)

        self.export_button.setParent(None)
        self.import_button.setParent(None)

        self.detail = _Detail()
        self.detail.zoom_row.addWidget(self.export_button)
        self.detail.zoom_row.addWidget(self.import_button)
        self.detail.changed.connect(self._detail_edited)
        self.detail.edited.connect(self._remember)
        self.detail.stroke_ended.connect(self._end_stroke)
        self.detail.undo_wanted.connect(self.undo)
        self.detail.reset_wanted.connect(self.reset)
        self.detail.save_wanted.connect(self.save_page)
        self.detail.renamed.connect(self._rename_code)
        self.detail.copy_wanted.connect(self.copy_selection)
        self.detail.paste_wanted.connect(self.paste_selection)
        self.detail.palette_chosen.connect(self._palette_for_selection)
        self.detail.show_clut.connect(self._mark_clut)

        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.timeout.connect(lambda: self._mark_clut(False))

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        left_layout.addWidget(self.page_tabs)
        left_layout.addLayout(bar)
        left_layout.addWidget(self.scroll, 1)
        # This belongs inside the left splitter child: it gives the page
        # editor a small, always-visible drawing reminder without taking
        # a pixel from the detail editor on the right.
        self.draw_help = QLabel(
            _tr(
                "<b>Zippo's drawing help</b><br>"
                "Select a glyph or menu word, choose a colour below the zoomed "
                "view, then left-drag to draw. Right-click a texel to pick its "
                "colour. Copy/Paste, Undo and Reset work on the selection; "
                "Save writes the page back to the project."
            )
        )
        self.draw_help.setWordWrap(True)
        self.draw_help.setStyleSheet("color: #a8a8b0;")
        self.draw_help.setContentsMargins(8, 3, 8, 3)
        left_layout.addWidget(mascot.beside(self.draw_help, scale=1), 0)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(split)

    def _build_changed(self, index):
        """Read the page as a different disc's layout.

        Auto puts back whatever the page itself said - see dicts.detect."""
        chosen = self.build_box.itemData(index)
        build = chosen or self.detected
        if build == self.build:
            return
        self.build = build
        self.glyph_top = dicts.glyph_top(build)
        self.canvas.glyph_top = self.glyph_top
        self.canvas.build = build
        self.selection = None
        self.canvas.selection = None
        self.canvas.clut_mark = None
        self.detail.show_selection(None, None, None, _tr("Nothing selected"))
        self._redraw()
        note = "" if chosen else _tr(' (auto: {0})').format(self.detected_why)
        self.info.setText(
            _tr("Page read as {0}, grid at row {1}{2}").format(build, self.glyph_top, note)
        )

    def _letters(self):
        """What each code means on this build, with claims laid over.

        The European discs draw 64 accented letters the US disc spends
        on button icons, so the base table is the build's, not one
        shared table with the US meanings baked in."""
        base = dicts.for_build(self.build)
        if self.table is not None:
            base.update(self.table.chars)
        return base

    def _page_changed(self, index):
        """Show a different page of the IMG.

        Edits belong to one page and are written by Save, so a warning is shown if there are unsaved
        changes.
        """
        if not 0 <= index < len(PAGE_KINDS):
            return
        kind = PAGE_KINDS[index]
        if kind is self.kind:
            return
        self._end_stroke()
        if self.history:
            answer = QMessageBox.question(
                self,
                _tr("Unsaved changes"),
                _tr("{0} change(s) to {1} have not been written to the IMG. Discard them?").format(
                    len(self.history), self.kind.label
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.page_tabs.blockSignals(True)
                self.page_tabs.setCurrentIndex(PAGE_KINDS.index(self.kind))
                self.page_tabs.blockSignals(False)
                return
        self.kind = kind
        self.selection = None
        self.states = {}
        self.canvas.selection = None
        self.canvas.clut_mark = None
        self.detail.show_selection(None, None, None, _tr("Nothing selected"))
        self.set_source(self.cd_folder)

    def _remember(self, x, y, was):
        """Note a texel's old value, as part of the stroke in progress."""
        self.stroke.append((x, y, was))

    def _end_stroke(self, name="drawing"):
        """Close the stroke in progress and make it one undoable action."""
        if self.stroke:
            self.history.append((name, self.stroke))
            self.stroke = []

    def undo(self):
        """Undo the last action, a stroke or an import.

        Restored newest-first inside the action, so that a texel painted twice in one stroke gets
        its original value.
        """
        self._end_stroke()
        if not self.history or not self.page:
            self.info.setText(_tr("Nothing to undo"))
            return
        name, texels = self.history.pop()
        for x, y, was in reversed(texels):
            self.page[y][x] = was
        self._redraw()
        self._refresh_detail()
        left = _tr('{0} left').format(len(self.history)) if self.history else _tr("nothing left")
        self.info.setText(_tr('Undid {0} ({1} texels) - {2}').format(name, len(texels), left))

    def reset(self):
        """Restore the selection and its palette from the disc. The other parts of the page do not
        change. No confirmation is needed, because it can be undone.
        """
        if not self.page or self.original is None:
            return
        box, _palette = self._selected_box()
        if box is None:
            self.info.setText(_tr("Select a glyph to reset"))
            return
        kind, what = self.selection
        palette_was = self._palette_key(kind, what)
        if kind == "sprite":
            self.states.pop(what, None)
        else:
            for i, (row, slot, _pal) in enumerate(self.cluts):
                if (row, slot) == tuple(self.kind.default_clut):
                    self.clut_box.setCurrentIndex(i)
                    break
        palette_now = self._palette_key(kind, what)
        repalette = palette_now != palette_was
        self._end_stroke()
        x, y, width, height = box
        for row in range(height):
            for col in range(width):
                was = self.page[y + row][x + col]
                if was != self.original[y + row][x + col]:
                    self.stroke.append((x + col, y + row, was))
                    self.page[y + row][x + col] = self.original[y + row][x + col]
        touched = len(self.stroke)
        self._end_stroke("reset")
        self._redraw()
        if repalette:
            self.detail.set_palettes(self.cluts, palette_now)
        self._refresh_detail()
        said = describe(*self.selection, build=self.build)
        if touched and repalette:
            self.info.setText(
                _tr('Reset {0} - {1} texel(s) put back, palette back to {2}/{3}').format(
                    said, touched, palette_now[0], palette_now[1]
                )
            )
        elif touched:
            self.info.setText(_tr("Reset {0} - {1} texel(s) restored").format(said, touched))
        elif repalette:
            self.info.setText(
                _tr('Reset {0} - palette back to {1}/{2}').format(said, palette_now[0], palette_now[1])
            )
        else:
            self.info.setText(_tr('{0} was unchanged').format(said))

    def _mark_clut(self, on):
        """Outline the 16 words of the selected palette in the page.

        Palettes are stored in the last 32 rows of the page, four per row, with sixteen 16-bit words
        each, which is 64 texels. Shown while the button is held.
        """
        if not on or not self.selection:
            self.canvas.clut_mark = None
        else:
            row, slot = self._palette_key(*self.selection)
            words = fontpage.CLUT_ENTRIES * 4  # texels per palette
            self.canvas.clut_mark = (slot * words, row, words, 1)
        self.canvas.update()

    def _palette_for_selection(self, key):
        """Draw this part with the palette just picked.

        For a sprite the choice is remembered, because each menu word has its own colour. The fonts
        share one palette, so for a glyph the whole page changes.
        """
        if not self.selection:
            return
        kind, what = self.selection
        if kind == "sprite":
            self.states[what] = tuple(key)
            self._redraw()
            self.info.setText(_tr('{0} drawn with palette {1}/{2}').format(what, key[0], key[1]))
        else:
            for i, (row, slot, _pal) in enumerate(self.cluts):
                if (row, slot) == tuple(key):
                    self.clut_box.setCurrentIndex(i)  # redraws the page
                    break
            self.info.setText(_tr('Fonts drawn with palette {0}/{1}').format(key[0], key[1]))
        self._flash_clut()

    def _flash_clut(self):
        """Briefly mark the palette that was just picked, in the same way as Show."""
        self._mark_clut(True)
        self._flash.start(1200)

    def copy_selection(self):
        """Keep the selected glyph's texels, to paste elsewhere."""
        box, _palette = self._selected_box()
        if box is None or not self.page:
            self.info.setText(_tr("Select a glyph to copy"))
            return
        x, y, width, height = box
        self.clipboard = [[self.page[y + row][x + col] for col in range(width)] for row in range(height)]
        self.info.setText(
            _tr('Copied {0} ({1}x{2})').format(describe(*self.selection, build=self.build), width, height)
        )

    def paste_selection(self):
        """Paste the copied glyph into the selection.

        Aligned to the top-left and clipped, not scaled.
        """
        if not self.clipboard:
            self.info.setText(_tr("Nothing copied yet"))
            return
        box, _palette = self._selected_box()
        if box is None or not self.page:
            self.info.setText(_tr("Select where to paste"))
            return
        x, y, width, height = box
        self._end_stroke()
        for row in range(min(height, len(self.clipboard))):
            line = self.clipboard[row]
            for col in range(min(width, len(line))):
                was = self.page[y + row][x + col]
                if was != line[col]:
                    self.stroke.append((x + col, y + row, was))
                    self.page[y + row][x + col] = line[col]
        touched = len(self.stroke)
        self._end_stroke("paste")
        self._redraw()
        self._refresh_detail()
        self.info.setText(
            _tr('Pasted into {0} - {1} texel(s)').format(describe(*self.selection, build=self.build), touched)
            if touched
            else _tr("Pasted - nothing differed")
        )

    def _letter_warning(self, code, char):
        """(what is wrong with this assignment, whether to apply it).

        Text that cannot be a letter is rejected. A letter that another cell already has is allowed,
        because this is how a letter is moved, but with a warning that the old cell can no longer be
        used.
        """
        if not char:
            return "", True
        if "{" in char or "}" in char:
            # Only this cell's own escape means anything, and that is
            # handled above as "leave it unassigned". Another cell's
            # would not even do what it looks like: the packer reads
            # {$81} as the byte 0x81 before it ever consults the letter
            # table, so the claim could never take effect.
            return (
                _tr(
                    "{0!r} cannot be assigned to a cell. {{${1:02X}}}, the code of this cell, "
                    "means that it has no letter. Other codes in braces belong to other cells."
                ).format(char, code),
                False,
            )
        if len(char) > 1:
            return (
                _tr("{0!r} is {1} characters. A cell can only have one.").format(
                    char, len(char)
                ),
                False,
            )
        others = sorted(
            c
            for c, t in self._letters().items()
            if t == char and c != code and c not in translation.CONTROL_CODES
        )
        if others:
            listed = ", ".join(f"{c:#04x}" for c in others[:4])
            more = "" if len(others) <= 4 else _tr(' and {0} more').format(len(others) - 4)
            return (
                _tr(
                    "{0!r} is already assigned to {1}{2}. Text will use this cell from now on. "
                    "The other cell keeps its artwork but is no longer used."
                ).format(char, listed, more),
                True,
            )
        return "", True

    def _rename_code(self, code, char):
        """Give a code a different character - see translation.Table."""
        if self.table is None or code is None:
            return
        char = char.strip()
        # The placeholder an unassigned cell shows means "still
        # unassigned", not "assign it the literal text {$81}".
        if char == f"{{${code:02X}}}":
            char = ""
        # A rejected edit restores the field's value first, and the warning is shown after that,
        # because the refresh clears it.
        if code in translation.CONTROL_CODES:
            self._refresh_detail()
            self.detail.warn(
                _tr(
                    "{0:#04x} is a control code and not a glyph. It cannot be given a letter."
                ).format(code)
            )
            return
        warning, apply_it = self._letter_warning(code, char)
        if not apply_it:
            self._refresh_detail()
            self.detail.warn(warning)
            return
        try:
            self.table.claim(code, char)
        except ValueError as e:
            self._refresh_detail()
            self.detail.warn(str(e))
            return
        # claim() only writes the table's own dict. Every reader and
        # both packers hold tombadict.letters instead, and apply() is
        # what rebuilds it - without this the new letter is on screen
        # and in the file, but text using it will not encode until the
        # disc is opened again.
        translation.apply(self.table)
        try:
            translation.save(self.cd_folder, self.table)
        except Exception as e:
            QMessageBox.critical(self, _tr("Could not save the table"), str(e))
            return
        if warning:
            self.detail.warn(warning)
        self.info.setText(
            _tr('{0:#04x} now draws {1!r}').format(code, char)
            if char
            else _tr("{0:#04x} released. It can now only be used in text as {{${1:02X}}}").format(code, code)
        )

    def _refresh_detail(self):
        """Show the current selection again after the page changed."""
        if not self.selection:
            return
        kind, what = self.selection
        box, palette = self._selected_box()
        if box:
            self.detail.show_selection(
                self.page,
                box,
                palette,
                describe(kind, what, self.build),
                *self._meaning(kind, what),
                deep=(kind == "deep"),
                pieces=self.selected_pieces(),
            )

    def _palette_key(self, kind, what):
        """Which palette this part is currently drawn with."""
        if kind == "sprite":
            return self.states.get(what) or self.kind.cluts_for(self.build).get(what) or self._font_key()
        return self._font_key()

    def _meaning(self, kind, what):
        """(code, character, note) for a glyph selection.

        A cell without a letter is shown as {$XX}, which can be typed in text. The note is for cells
        such as the button icons, which have no letter but are used by the game.
        """
        if kind not in ("glyph", "system") or what is None:
            return None, "", ""
        letters = self._letters()
        char = letters.get(what, "")
        note = ""
        if what in translation.CONTROL_CODES:
            note = _tr(
                "{0} is a control code and not a glyph, so it cannot be reassigned. The cell can "
                "still contain artwork."
            ).format(char)
        elif not char:
            char = f"{{${what:02X}}}"
            icon = ICON_CELLS.get(what) or ICON_CELLS.get(what - 1)
            if icon:
                note = _tr(
                    "Contains the button icon printed by {0}. Text does not use this cell as a "
                    "letter, so it has no assigned letter, but the artwork is used."
                ).format(icon)
        return what, char, note

    def _detail_edited(self):
        """A texel was painted on the right - redraw the page."""
        self._redraw()
        self.info.setText(_tr("Edited - press Save to IMG to keep it"))

    def set_source(self, cd_folder, keep_palette=False):
        """Read the page and its palettes from the disc.

        keep_palette keeps the selected palette. It is used after saving, which would otherwise
        switch back to the font palette.
        """
        was = self._font_key() if self.cluts else None
        self.cd_folder = cd_folder
        self.history = []
        self.stroke = []
        self.original = None
        self.canvas.kind = self.kind
        try:
            self.table = translation.load(cd_folder) if cd_folder else None
        except Exception:
            self.table = None
        self.page = None
        self.cluts = []
        self.clut_box.blockSignals(True)
        self.clut_box.clear()
        if cd_folder:
            try:
                self.page = fontpage.read_page(cd_folder, self.kind.spec)
                # The original page, so that one glyph can be restored without reading the page
                # again.
                self.original = [row[:] for row in self.page]
                self.cluts = fontpage.read_cluts(cd_folder, self.kind.spec)
            except Exception as e:
                self.info.setText(_tr('Could not read the page: {0}').format(e))
        # Find out which disc this is, because the layout depends on it. Always from the FONTS page:
        # detect() looks at rows 224-239, which on the title page are never empty.
        try:
            detect_page = (
                self.page if self.kind is FONT_PAGE else fontpage.read_page(cd_folder, fontpage.FONTS)
            )
        except Exception:
            detect_page = None
        if detect_page:
            exe = b""
            try:
                exe_path = os.path.join(cd_folder, "MAIN.EXE")
                if os.path.exists(exe_path):
                    with open(exe_path, "rb") as f:
                        exe = f.read()
            except Exception:
                exe = b""
            self.detected, self.detected_why = dicts.detect(detect_page, exe)
            if self.build_box.currentData() is None:
                self.build = self.detected
            self.glyph_top = dicts.glyph_top(self.build)
        self.canvas.glyph_top = self.glyph_top
        self.canvas.build = self.build
        wanted = was if (keep_palette and was) else self.kind.default_clut
        named = self.kind.named()
        at = 0
        for i, (row, slot, _pal) in enumerate(self.cluts):
            note = ""
            for name, where in named.items():
                if where == (row, slot):
                    note = f"  - {name}"
            if (row, slot) == wanted:
                at = i
            self.clut_box.addItem(_tr('row {0} slot {1}{2}').format(row, slot, note), i)
        self.clut_box.setCurrentIndex(at)
        self.clut_box.blockSignals(False)
        if self.page:
            spec = self.kind.spec
            self.info.setText(
                _tr('{0}: {1}x{2} page, {3} palettes, read as {4} (grid at row {5})').format(
                    _tr(spec.name), spec.width, spec.height, len(self.cluts), self.build, self.glyph_top
                )
            )
        self._redraw()

    def what_is_at(self, x, y):
        """The contents of the page at this texel: a sprite, a glyph or the palette rows, by name if
        there is one.
        """
        spec = self.kind.spec
        for entry in self.kind.sprites_for(self.build):
            for top, bottom, left, right in pieces_of(entry):
                if top <= y < bottom and left <= x < right:
                    return ("sprite", name_of(entry))
        deep = self.kind.deep_at(x, y)
        if deep:
            return ("deep", deep)
        if y >= spec.clut_top:
            # 16 words to a palette, four texels to a word.
            return ("palette", (y, x // (fontpage.CLUT_ENTRIES * 4)))
        if not self.kind.grid:
            return ("artwork", None)
        if y < self.glyph_top:
            # The system font is the dialogue grid at half height.
            code = (y // fontpage.SYSTEM_H) * fontpage.GLYPH_COLS + x // fontpage.GLYPH_W
            return ("system", code)
        if y < self.glyph_top + GRID_HEIGHT:
            row = (y - self.glyph_top) // fontpage.GLYPH_H
            code = row * fontpage.GLYPH_COLS + x // fontpage.GLYPH_W
            return ("glyph", first_of(code, self.build))
        return ("artwork", None)

    def _clicked(self, x, y):
        kind, what = self.what_is_at(x, y)
        self.selection = (kind, what)
        self.canvas.selection = self._box_for(kind, what)
        self.canvas.update()
        box, palette = self._selected_box()
        if box:
            self.detail.set_palettes(self.cluts, self._palette_key(kind, what))
            self.detail.show_selection(
                self.page,
                box,
                palette,
                describe(kind, what, self.build),
                *self._meaning(kind, what),
                deep=(kind == "deep"),
                pieces=self.selected_pieces(),
            )
        self.selected.emit(kind, what)
        self.info.setText(f"({x}, {y})  {describe(kind, what, self.build)}")
        self._print_selection(kind, what, x, y, box)
        if box:
            # Same brief red mark as after a palette change.
            self._flash_clut()

    def _print_selection(self, kind, what, x, y, box):
        """Print the number of the clicked glyph.

        A glyph's cell number is also its byte in text, so it is printed in decimal and hex, with
        the cell's first texel and its VRAM position.
        """
        spec = self.kind.spec
        bits = [_tr("{0} page").format(_tr(spec.name)), _tr('texel ({0}, {1})').format(x, y), f"{kind}"]
        if kind in ("glyph", "system") and what is not None:
            bits.append(_tr('cell {0} (0x{1:02X}, {2} decimal)').format(what, what, what))
        elif kind == "palette" and what is not None:
            row, slot = what
            bits.append(_tr('palette row {0} slot {1}').format(row, slot))
            bits.append(
                f"VRAM 0x{fontpage.clut_vram_address(spec, row, slot):X}"
                if hasattr(fontpage, "clut_vram_address")
                else ""
            )
        elif what is not None:
            bits.append(str(what))
        if box:
            bits.append(_tr('box {0}x{1} at ({2}, {3})').format(box[2], box[3], box[0], box[1]))
        # The click's position in VRAM, as used in the VRAM view.
        vram_x, vram_y = spec.x + x, spec.y + y
        bits.append(
            _tr('VRAM texel ({0}, {1}) = 0x{2:X}').format(vram_x, vram_y, vram_x // 2 + vram_y * 0x800)
        )
        print("selected: " + "  ".join(b for b in bits if b))

    def _move_selection(self, dx, dy):
        """Move the selection one part in that direction, by its OWN size: 8 texels for a glyph, 16
        for a double-width one, and its width for a sprite. Past the right edge it goes on in the
        next row.
        """
        if not self.page:
            return
        spec = self.kind.spec
        if not self.selection:
            self._clicked(0, self.glyph_top if self.kind.grid else 0)
            return
        box = self._box_for(*self.selection)
        if box is None:
            return
        x, y, width, height = box
        if dx:
            x = x + width if dx > 0 else x - 1
        if dy:
            y = y + height if dy > 0 else y - 1
        if x >= spec.width:
            x, y = 0, y + height
        elif x < 0:
            x, y = spec.width - 1, y - height
        if not (0 <= y < spec.height) or not (0 <= x < spec.width):
            return
        self._clicked(x, y)
        moved = self.canvas.selection
        if moved:
            self.scroll.ensureVisible(self.canvas.scaled(moved[0]), self.canvas.scaled(moved[1]), 60, 60)

    def _box_for(self, kind, what):
        """The rectangle to outline for a selection, in page texels."""
        if kind == "deep":
            return self.kind.deep_box(what)
        if kind == "sprite":
            for entry in self.kind.sprites_for(self.build):
                if name_of(entry) != what:
                    continue
                placed = placed_pieces(entry)
                if len(placed) > 1:
                    # A word stored in several pieces is edited as one image.
                    width, height = assembled_size(placed)
                    top, _b, left, _r, _dx, _dy = placed[0]
                    return (left, top, width, height)
                top, bottom, left, right, _dx, _dy = placed[0]
                return (left, top, right - left, bottom - top)
        if kind == "glyph" and what is not None:
            row, col = divmod(what, fontpage.GLYPH_COLS)
            return (
                col * fontpage.GLYPH_W,
                self.glyph_top + row * fontpage.GLYPH_H,
                fontpage.GLYPH_W * glyph_cells(what, self.build),
                fontpage.GLYPH_H,
            )
        if kind == "system" and what is not None:
            row, col = divmod(what, fontpage.GLYPH_COLS)
            return (col * fontpage.GLYPH_W, row * fontpage.SYSTEM_H, fontpage.GLYPH_W, fontpage.SYSTEM_H)
        return None

    def selected_pieces(self):
        """The pieces of the current selection, in reading order.

        One entry for an ordinary sprite or glyph, several for a word stored in fragments. The
        editing pane and the export show them side by side, as one word.
        """
        if not self.selection:
            return []
        kind, what = self.selection
        if kind == "sprite":
            for entry in self.kind.sprites_for(self.build):
                if name_of(entry) == what:
                    return placed_pieces(entry)
        box = self._box_for(kind, what)
        if box is None:
            return []
        x, y, width, height = box
        return [(y, y + height, x, x + width, 0, 0)]

    def _selected_box(self):
        """The selection as (x, y, w, h) and the palette it is drawn
        with, or (None, None)."""
        if not self.selection:
            return None, None
        kind, what = self.selection
        box = self._box_for(kind, what)
        if box is None:
            return None, None
        if kind == "deep":
            return box, self.kind.deep_palette(self.cluts)
        key = (
            self.states.get(what) or self.kind.cluts_for(self.build).get(what) if kind == "sprite" else None
        ) or self._font_key()
        by_key = {(r, s): p for r, s, p in self.cluts}
        return box, by_key.get(key)

    def _font_key(self):
        which = self.clut_box.currentData()
        if which is None or which >= len(self.cluts):
            return self.kind.default_clut
        return (self.cluts[which][0], self.cluts[which][1])

    def export_selection(self):
        """Write the selected part out as a PNG."""
        box, palette = self._selected_box()
        if box is None or not self.page:
            QMessageBox.information(self, _tr("Nothing selected"), _tr("Click a glyph or a sprite first."))
            return
        x, y, width, height = box
        kind, what = self.selection
        stem = f"{what}" if kind in ("sprite", "deep") else f"{kind}_{what:#04x}"
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Export selection"), f"{stem}.png".replace("/", "-"), "PNG (*.png)"
        )
        if not path:
            return
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(0)
        placed = self.selected_pieces()
        if len(placed) > 1:
            # A word stored in fragments is exported as one picture. The import splits it again.
            for top, bottom, left, right, dx, dy in placed:
                for row in range(bottom - top):
                    line = self.page[top + row]
                    for col in range(right - left):
                        entry = palette[line[left + col]] if palette else None
                        if entry and entry[3]:
                            image.setPixelColor(dx + col, dy + row, QColor(*entry))
            if not image.save(path):
                QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write {0}").format(path))
                return
            self.info.setText(
                _tr("Wrote {0}x{1} to {2} - combined from {3} pieces").format(
                    width, height, path, len(placed)
                )
            )
            return
        if kind == "deep":
            # One pixel per byte, so the exported picture has the size at which it is drawn.
            for row in range(height):
                line = self.page[y + row]
                for col in range(width):
                    at = x + col * 2
                    value = line[at] | (line[at + 1] << 4)
                    entry = palette[value] if value < len(palette) else None
                    if entry and entry[3]:
                        image.setPixelColor(col, row, QColor(*entry))
        else:
            for row in range(height):
                for col in range(width):
                    entry = palette[self.page[y + row][x + col]] if palette else None
                    if entry and entry[3]:
                        image.setPixelColor(col, row, QColor(*entry))
        if not image.save(path):
            QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write {0}").format(path))
            return
        self.info.setText(_tr('Wrote {0}x{1} to {2}').format(width, height, path))

    def import_selection(self):
        """Read a PNG into the selected part. Each pixel becomes the nearest colour of that part's
        palette, because the page stores 4-bit indices.
        """
        box, palette = self._selected_box()
        if box is None or not self.page:
            QMessageBox.information(self, _tr("Nothing selected"), _tr("Click a glyph or a sprite first."))
            return
        if not palette:
            QMessageBox.warning(self, _tr("No palette"), _tr("That part has no palette for matching "
                                                             "colours."))
            return
        x, y, width, height = box
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Import into selection"), "", "Images (*.png *.bmp *.jpg)"
        )
        if not path:
            return
        if self.selection[0] == "deep":
            self._import_picture(path, box)
            return
        image = QImage(path)
        if image.isNull():
            QMessageBox.critical(self, _tr("Import failed"), _tr("Could not read it."))
            return
        if image.width() != width or image.height() != height:
            answer = QMessageBox.question(
                self,
                _tr("Different size"),
                _tr('That image is {0}x{1} and the selection is {2}x{3}. Scale it to fit?').format(
                    image.width(), image.height(), width, height
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            image = image.scaled(
                width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation
            )
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        self._end_stroke()
        placed = self.selected_pieces()
        if len(placed) > 1:
            # Split with the same layout as when it was combined, so that the edit is written to
            # every piece.
            for top, bottom, left, right, dx, dy in placed:
                for row in range(bottom - top):
                    for col in range(right - left):
                        px, py = left + col, top + row
                        self.stroke.append((px, py, self.page[py][px]))
                        self.page[py][px] = _nearest(image.pixelColor(dx + col, dy + row), palette)
            touched = len(self.stroke)
            self._end_stroke("import")
            self._redraw()
            self._refresh_detail()
            self.info.setText(
                _tr('Imported {0}x{1} back into {2} pieces - {3} texel(s), press Save').format(
                    width, height, len(placed), touched
                )
            )
            return
        for row in range(height):
            for col in range(width):
                self.stroke.append((x + col, y + row, self.page[y + row][x + col]))
                self.page[y + row][x + col] = _nearest(image.pixelColor(col, row), palette)
        self._end_stroke("import")
        self._redraw()
        self.info.setText(_tr('Imported {0}x{1} - not written yet, press Save to IMG').format(width, height))

    def _import_picture(self, path, box):
        """Replace an 8bpp picture and its palette. The 256 best colours of the new picture are
        written over the old palette row, which is not used by anything else on the page.
        """
        from PIL import Image

        x, y, width, height = box
        try:
            picture = Image.open(path).convert("RGB")
        except Exception as e:
            QMessageBox.critical(self, _tr("Import failed"), str(e))
            return
        if picture.size != (width, height):
            answer = QMessageBox.question(
                self,
                _tr("Different size"),
                _tr('That picture is {0}x{1} and the title screen is {2}x{3}. Scale it to fit?').format(
                    picture.size[0], picture.size[1], width, height
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            picture = picture.resize((width, height), Image.LANCZOS)

        quantised = picture.quantize(colors=256, method=Image.MEDIANCUT)
        rgb = quantised.getpalette()[:768]
        indices = list(quantised.getdata())

        self._end_stroke()
        # The picture itself, two texels to a byte.
        for row in range(height):
            line = self.page[y + row]
            for col in range(width):
                at = x + col * 2
                value = indices[row * width + col]
                for half, nibble in ((0, value & 0x0F), (1, value >> 4)):
                    if line[at + half] != nibble:
                        self.stroke.append((at + half, y + row, line[at + half]))
                        line[at + half] = nibble

        # Then its palette, in the row used by the picture. One entry is a 16-bit word, which is
        # four texels, low nibble first.
        row_at = self.kind.deep_row
        line = self.page[row_at]
        for k in range(256):
            r, g, b = rgb[k * 3 : k * 3 + 3]
            word = (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)
            # Word 0 is transparent, so pure black has to be replaced with another value.
            word = word or 1
            for half in range(4):
                nibble = (word >> (4 * half)) & 0x0F
                at = k * 4 + half
                if at < len(line) and line[at] != nibble:
                    self.stroke.append((at, row_at, line[at]))
                    line[at] = nibble

        touched = len(self.stroke)
        self._end_stroke(_tr("picture import"))
        self.cluts = fontpage.read_cluts_from(self.page, self.kind.spec)
        self._redraw()
        self._refresh_detail()
        self.info.setText(
            _tr(
                'Replaced the {0}x{1} picture and rebuilt its 256 colours - {2} texel(s) changed, press Save'
            ).format(width, height, touched)
        )

    def export_page(self):
        """Save the whole page as one indexed PNG. The pixels are the page's own 4-bit indices, and
        the current palette is included so that it can be read in an image editor.
        """
        if not self.page or not self.cd_folder:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a disc first."))
            return
        spec = self.kind.spec
        stem = f"{spec.name.lower().replace(' ', '_')}_page.png"
        path, _ = QFileDialog.getSaveFileName(
            self, _tr('Export {0} page').format(_tr(spec.name)), stem, "PNG (*.png)"
        )
        if not path:
            return
        which = self.clut_box.currentData()
        clut = self.cluts[which][2] if which is not None and which < len(self.cluts) else None
        try:
            fontpage.export_png(self.cd_folder, path, clut, spec)
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), str(e))
            return
        self.info.setText(_tr('Wrote the whole {0}x{1} page to {2}').format(spec.width, spec.height, path))

    def import_page(self):
        """Replace the whole page from an indexed PNG."""
        if not self.page or not self.cd_folder:
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a disc first."))
            return
        spec = self.kind.spec
        path, _ = QFileDialog.getOpenFileName(
            self, _tr('Import a {0} page').format(_tr(spec.name)), "", "PNG (*.png)"
        )
        if not path:
            return
        answer = QMessageBox.question(
            self,
            _tr("Replace the whole page?"),
            _tr(
                "This writes all texels of {0} to TOMBA2.IMG at once, including the palettes. It "
                "cannot be undone here, because Undo only applies to edits made in this tab.\n\n"
                "Continue?"
            ).format(_tr(spec.name)),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        # The palette the export was written with, so a file an editor
        # has renumbered can still be matched back by colour.
        which = self.clut_box.currentData()
        clut = self.cluts[which][2] if which is not None and which < len(self.cluts) else None
        try:
            count = fontpage.import_png(self.cd_folder, path, spec, clut)
        except Exception as e:
            QMessageBox.critical(self, _tr("Import failed"), str(e))
            return
        self.history = []
        self.stroke = []
        self.set_source(self.cd_folder, keep_palette=True)
        if self.selection:
            self.detail.set_palettes(self.cluts, self._palette_key(*self.selection))
            self._refresh_detail()
        self.info.setText(
            _tr('Replaced the whole page from {0} - {1} shard(s) rewritten').format(
                os.path.basename(path), count
            )
        )
        self.saved.emit()

    def save_page(self):
        """Write the page and the table, then read them again.

        Reading them again checks that the edit fits in the shard and shows what was actually
        written.
        """
        if not self.page or not self.cd_folder:
            return
        self._end_stroke()
        changes = len(self.history)
        try:
            fontpage.write_page(self.cd_folder, self.page, spec=self.kind.spec)
            if self.table is not None:
                translation.save(self.cd_folder, self.table)
        except Exception as e:
            QMessageBox.critical(self, _tr("Save failed"), str(e))
            return
        self.set_source(self.cd_folder, keep_palette=True)
        # Reading again makes a new page, so the detail panel has to be pointed at it.
        if self.selection:
            self.detail.set_palettes(self.cluts, self._palette_key(*self.selection))
            self._refresh_detail()
        self.info.setText(
            _tr('Wrote {0} change(s) to TOMBA2.IMG - save the disc image to keep it').format(changes)
        )
        self.saved.emit()

    def _toggle_regions(self, on):
        self.canvas.show_regions = on
        self.canvas.update()

    def _toggle_cells(self, on):
        self.canvas.show_cells = on
        self.canvas.update()

    def _redraw(self):
        if not self.page:
            self.canvas.clear()
            return
        which = self.clut_box.currentData()
        font_clut = (
            (self.cluts[which][0], self.cluts[which][1])
            if (which is not None and which < len(self.cluts))
            else self.kind.default_clut
        )
        image = _render(self.page, self.cluts, font_clut, self.states, self.kind, self.build)
        self.canvas.set_image(image)
        self.canvas.set_zoom(fit_zoom((image.width(), image.height()), self.scroll.viewport().size(), 4))


def _nearest(colour, palette):
    """The palette entry for an imported pixel.

    A transparent pixel is index 0. Every other pixel uses the nearest opaque entry.
    """
    if colour.alpha() < 8:
        return 0
    want = (colour.red(), colour.green(), colour.blue())
    best, at = None, 0
    for index, entry in enumerate(palette):
        if not entry[3]:
            continue
        gap = sum(abs(a - b) for a, b in zip(want, entry[:3]))
        if best is None or gap < best:
            best, at = gap, index
    return at


# The four button icons on the US page, cells 0xA0-0xA7, two cells each. Text uses them through
# controls such as {$CIRCLE} (0xCD), so the cells have no letter and look free. A translation should
# not take them, hence the note.
ICON_CELLS = {
    0xA0: "{$CIRCLE} (0xCD)",
    0xA2: "{$CROSS} (0xCE)",
    0xA4: "{$TRIANGLE} (0xCF)",
    0xA6: "{$SQUARE} (0xD0)",
}


def glyph_cells(code, build=None):
    """How many 8-pixel cells this code is drawn across - see
    DOUBLE_RUN."""
    run = DOUBLE_RUN.get(build or dicts.DEFAULT_BUILD)
    if run and run[0] <= code <= run[1]:
        return 2
    return 1


def first_of(code, build=None):
    """The code a click belongs to, given the double-width run.

    Landing on the right half of a two-cell glyph names the glyph, not
    the cell, so a selection is always a whole character."""
    run = DOUBLE_RUN.get(build or dicts.DEFAULT_BUILD)
    if run and run[0] <= code <= run[1]:
        return run[0] + ((code - run[0]) // 2) * 2
    return code


def describe(kind, what, build=None):
    """What a selection is, in words."""
    if kind == "deep":
        return _tr('{0} (8bpp picture)').format(what)
    if kind == "sprite":
        return _tr('sprite: {0}').format(what)
    if kind in ("glyph", "system") and what is not None:
        wide = " (double)" if kind == "glyph" and glyph_cells(what, build) > 1 else ""
        return _tr('{0} glyph {1:#04x}{2}').format('dialogue' if kind == 'glyph' else 'system', what, wide)
    if kind == "palette" and what:
        return _tr('palette row {0} slot {1}').format(what[0], what[1])
    return "artwork"


def _palette_map(cluts, font_clut, states):
    """The palette for each row of the page. The fonts share one and each menu sprite has its own,
    which _render applies on top.
    """
    by_key = {(row, slot): pal for row, slot, pal in cluts}
    return by_key.get(font_clut), by_key


def _render(page, cluts, font_clut=FONT_CLUT, states=None, kind=None, build=None):
    """The page as an image, each region with its own palette."""
    kind = kind or FONT_PAGE
    build = build or dicts.DEFAULT_BUILD
    states = states or {}
    font_pal, by_key = _palette_map(cluts, font_clut, states)
    width, height = kind.spec.width, kind.spec.height
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(0)  # transparent; the canvas paints the ground

    # Which palette covers each artwork box.
    boxes = []
    for entry in kind.sprites_for(build):
        name = name_of(entry)
        key = states.get(name, kind.cluts_for(build).get(name, font_clut))
        for top, bottom, left, right in pieces_of(entry):
            boxes.append((top, bottom, left, right, by_key.get(key)))

    # The 8bpp pictures first: two texels make one pixel, read through
    # the wide palette. Drawn one pixel per column, so the picture comes
    # out its real 320 wide instead of smeared across the 640 texels of
    # VRAM it takes up.
    deep_pal = kind.deep_palette(cluts) if kind.deep else []
    for _name, top, bottom, left, right in kind.deep:
        for y in range(top, min(bottom, len(page))):
            line = page[y]
            for i in range((right - left) // 2):
                x = left + i * 2
                if x + 1 >= len(line):
                    break
                value = line[x] | (line[x + 1] << 4)
                if value >= len(deep_pal):
                    continue
                entry = deep_pal[value]
                if entry[3]:
                    image.setPixelColor(left + i, y, QColor(*entry))

    for y in range(min(height, len(page))):
        line = page[y]
        if kind.deep_covers(0, y) and not kind.sprites_in_row(y, build):
            continue  # drawn above, at 8bpp
        for x in range(min(width, len(line))):
            if kind.deep_covers(x, y):
                continue
            index = line[x]
            palette = font_pal
            for top, bottom, left, right, pal in boxes:
                if top <= y < bottom and left <= x < right:
                    palette = pal
                    break
            entry = palette[index] if palette else None
            if entry is None:
                value = index * 17
                image.setPixelColor(x, y, QColor(value, value, value, 255))
            elif entry[3]:
                image.setPixelColor(x, y, QColor(*entry))
    return image


class _PageCanvas(PixelCanvas):
    """The page, with the region bands drawn over it."""

    # One arrow key: (dx, dy), each -1, 0 or 1.
    arrow = pyqtSignal(int, int)

    _ARROWS = {
        Qt.Key.Key_Left: (-1, 0),
        Qt.Key.Key_Right: (1, 0),
        Qt.Key.Key_Up: (0, -1),
        Qt.Key.Key_Down: (0, 1),
    }

    def __init__(self, parent=None):
        super().__init__(zoom=3, parent=parent)
        # Arrow keys walk the selection, which needs the canvas to be
        # able to hold focus. A grid of 4096 cells is miserable to cross
        # by clicking, and stepping through neighbours is how you find
        # the free ones a translation can take over.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.show_regions = True
        self.show_cells = True
        self.glyph_top = fontpage.GLYPH_TOP
        self.kind = None  # set by the view; which page is shown
        self.build = dicts.DEFAULT_BUILD
        self.selection = None  # (x, y, w, h) in page texels
        self.clut_mark = None  # a palette's own words, while Show is held

    def keyPressEvent(self, event):
        step = self._ARROWS.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        self.arrow.emit(*step)
        event.accept()

    def paint_overlays(self, painter, _area):
        scale = self.scaled
        kind = self.kind or FONT_PAGE
        build = self.build
        # Faint outlines of everything that can be picked.
        if self.show_cells and self.zoom >= 2:
            if kind.grid:
                painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
                for y in range(0, self.glyph_top, fontpage.SYSTEM_H):
                    for x in range(0, kind.spec.width, fontpage.GLYPH_W):
                        painter.drawRect(
                            scale(x), scale(y), scale(fontpage.GLYPH_W), scale(fontpage.SYSTEM_H)
                        )
                for row in range(GRID_ROWS):
                    y = self.glyph_top + row * fontpage.GLYPH_H
                    col = 0
                    while col < fontpage.GLYPH_COLS:
                        code = row * fontpage.GLYPH_COLS + col
                        cells = glyph_cells(code, build)
                        painter.drawRect(
                            scale(col * fontpage.GLYPH_W),
                            scale(y),
                            scale(fontpage.GLYPH_W * cells),
                            scale(fontpage.GLYPH_H),
                        )
                        col += cells
            painter.setPen(QPen(QColor(240, 170, 60, 150), 1))
            for entry in kind.sprites_for(build):
                for top, bottom, left, right in pieces_of(entry):
                    painter.drawRect(scale(left), scale(top), scale(right - left), scale(bottom - top))
        # Marks the palette in use, while Show is held or just after one is picked.
        if self.clut_mark:
            x, y, w, h = self.clut_mark
            painter.fillRect(scale(x), scale(y), scale(w), max(2, scale(h)), QColor(255, 40, 40, 110))
            painter.setPen(QPen(QColor(255, 60, 60), 2))
            painter.drawRect(scale(x) - 1, scale(y) - 1, scale(w) + 2, max(3, scale(h)) + 2)
        if self.selection:
            x, y, w, h = self.selection
            painter.setPen(QPen(QColor(90, 200, 255), 2))
            painter.drawRect(scale(x) - 1, scale(y) - 1, scale(w) + 2, scale(h) + 2)
        if not self.show_regions:
            return
        painter.setFont(painter.font())
        for name, top, bottom, colour in kind.regions(self.glyph_top):
            painter.setPen(QPen(colour, 1, Qt.PenStyle.DashLine))
            y = scale(top)
            painter.drawLine(0, y, scale(kind.spec.width), y)
            painter.setPen(QPen(colour, 1))
            painter.drawText(4, y + 12, _tr('{0}  (rows {1}-{2})').format(name, top, bottom - 1))
