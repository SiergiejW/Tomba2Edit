"""Character tables per build.

The dialogue font is a grid in the font page (see formats/text/fontpage.py),
`code = row * 32 + column`, and a build's table says which character each
code draws. The Latin builds share one encoding: every glyph US and the
European discs have in common sits at the same code on both, so a table
is the shared base plus whatever that build adds.

    codes   0.. 127   ASCII from '!', i.e. code = ord(char) - 32
    codes 160.. 191   accented capitals, chr(0xC0 + code - 160)
    codes 192.. 223   accented lowercase, chr(0xE0 + code - 192)
    codes 240..       colour and flow controls, see tombadict

The accented block is read off the German and Spanish pages, which draw
all 64 of them. Nine of those codes are also named in the US table from
in-game text, and agree with the block exactly.

The grid's row 5 - cells 160 to 191 - is where the builds part company.
Germany and Spain draw accented capitals there in the ordinary glyph
indices. The US page instead draws the button icons: cells 160 to 167
are the circle, cross, triangle and square, two cells to an icon since
they are 16 wide against the grid's 8, and they use palette indices 7
and up, which the text palettes all share.

Nothing has to choose between the two, because a build only reads the
codes its own text uses. US text reaches its icons through controls -
{$CIRCLE} encodes to 0xCD - and the byte a control encodes to is not a
cell number, so no US string asks for cell 160 as a letter.

Japanese is not covered. Its page shares no glyph shapes with the Latin
builds, so nothing here can be derived for it by matching.
"""
from formats.text import tombadict
from gui.i18n import tr as _tr

# A COPY, taken at import, not a reference to the live dict.
#
# translation.apply() rewrites tombadict.letters in place so every
# reader and both packers see a translation at once. Aliasing that dict
# here meant for_build() built each build's table on top of whatever
# translation happened to be applied - and after apply() had cleared it,
# on top of nothing at all. The shipped meanings have to stay put.
_BASE = dict(tombadict.letters)

# Accented capitals and lowercase, as the European pages lay them out.
ACCENT_BLOCK = {}
for _k in range(32):
    ACCENT_BLOCK[160 + _k] = chr(0xC0 + _k)
    ACCENT_BLOCK[192 + _k] = chr(0xE0 + _k)

# RUSSIAN FAN TRANSLATIONS
#
# Both Russian discs are the US disc with the same file layout, and neither
# adds a glyph row: each repaints cells of the Latin grid with Cyrillic
# letters the translators needed and leaves the rest alone. A cell that was
# repainted is named here by the letter it now draws; a Cyrillic letter that
# looks like a Latin one (A B E K M H O P C T X, a e o p c x y) reuses the
# Latin cell and has no entry - the packers fold those together, see
# txtd_packer.HOMOGLYPHS.
#
# Read off the pages: every cell whose shape differs from the US page was
# identified by its drawing, and the choice checked against how often the
# disc's changed text bytes use that code (Paradox: 'o' 10.9%, 'e' 7.6%,
# 't' 7.1% - the order Russian has them in).
#
# RGR Studio sets capitals only; its lowercase cells stay Latin.
_RU_RGR = {
    6: "Б", 10: "Ж", 19: "З", 20: "Ч", 32: "Ы", 36: "Д", 38: "Г", 39: "Щ",
    42: "Ь", 44: "Ц", 46: "Й", 47: "Ш", 49: "Ф", 50: "Я", 51: "Э", 53: "И",
    54: "Л", 55: "Ю", 57: "У", 58: "П",
}
# Paradox writes lowercase into some capital cells (the code a letter sits
# at is the Latin letter it sounds like: з on B, ч on E, л on L, о on O).
_RU_PARADOX = {
    34: "з", 36: "б", 37: "ч", 44: "л", 47: "о", 66: "в", 68: "д", 70: "ы",
    71: "ш", 72: "н", 74: "п", 75: "к", 77: "м", 78: "и", 79: "ф", 81: "э",
    82: "я", 83: "ь", 84: "т", 85: "ю", 86: "ц", 87: "ж", 90: "г",
}

# Per-cell fingerprints (sha1 of the glyph's rows, first 8 hex digits) of
# the repainted cells, taken from each disc. detect() calls a page one of
# these when most of its cells match; an edited glyph or two does not undo it.
_RUSSIAN_MARKS = {
    "ru-rgr": {6: '48eef091', 10: 'c6699c14', 19: '68ef834c', 20: '85064ce3',
               32: 'c82f9ab4', 36: 'eac1b6bf', 38: '92f8e6c2', 39: '12593281',
               42: '37511929', 44: 'b1a5ced3', 46: '856cc9b9', 47: 'f11ae483',
               49: '6b243012', 50: '5caf21d4', 51: 'ecdabc5a', 53: 'ac6fedd4',
               54: 'f834f251', 55: '07b8c1fd', 57: '37727d47', 58: 'd0e762f9'},
    "ru-paradox": {34: 'a8996f22', 36: '59a64dfe', 37: '29efe210',
                   44: 'ba5bcc47', 47: '78018f29', 66: '86d72424',
                   68: '71e410af', 70: '9211a6d4', 71: '6ee7c398',
                   72: 'b51c7c03', 74: '788281f8', 75: '060b8fc0',
                   77: '9b7e5dd1', 78: 'bf4111c7', 79: '5f99dd47',
                   81: '12c1106e', 82: '051f77ed', 83: '158dbf56',
                   84: '4f60d090', 85: '47181fe4', 86: '2e252f9a',
                   87: 'cf857d40', 90: '36af74f0'},
}


def _russian_build(page):
    """"ru-rgr" or "ru-paradox" if the page's grid carries that translation's
    letters, else None. Needs the US grid position (40)."""
    import hashlib
    from formats.text.fontpage import glyphs
    cells = glyphs(page, 40)
    for build, marks in _RUSSIAN_MARKS.items():
        hit = sum(1 for code, digest in marks.items()
                  if code in cells and hashlib.sha1(
                      repr(cells[code]).encode()).hexdigest()[:8] == digest)
        if hit * 4 >= len(marks) * 3:
            return build
    return None


# Builds whose font page is the Latin grid. The value is what to add to
# the shared base; the base already names the codes US text uses.
_LATIN = {
    "us-retail": {},
    "us-demo": {},
    "ru-rgr": _RU_RGR,
    "ru-paradox": _RU_PARADOX,
    "de-retail": ACCENT_BLOCK,
    "sp-retail": ACCENT_BLOCK,
    # The rest of the PAL family lays its page out identically and
    # carries the same accented block; only the words differ. The
    # English PAL disc has the block too and simply uses little of it.
    "eu-retail": ACCENT_BLOCK,
    "fr-retail": ACCENT_BLOCK,
    "it-retail": ACCENT_BLOCK,
    # Japanese gets no Latin table - see JAPANESE_BUILDS.
    "jp-retail": {},
    "zh-retail": {},
}

# Where each build's grid starts in its font page, found by matching the
# "@ABC..." row rather than assumed - see fontpage.find_glyph_top().
GLYPH_TOP = {
    "us-retail": 40,
    "us-demo": 40,
    "ru-rgr": 40,
    "ru-paradox": 40,
    # 64, not 66. Matching the European page against the US "@ABC" row
    # peaks at 66, but that finds where the LETTERS line up, not where
    # the cell begins: the US glyphs sit flush with the top of their
    # cell and the European ones sit two rows into theirs.
    #
    # The cell boundary is visible directly. Rows 64, 80, 96, 112 and
    # 160 of the German page are completely blank, and 127 and 143 are
    # the blank last rows of the cells above them - a 16-row pitch
    # starting at 64, which is also the only one of the candidates that
    # is itself a multiple of 16. Being two rows out put every selection
    # box two rows low, which is what showed on the capitals.
    "de-retail": 64,
    "sp-retail": 64,
    # The other PAL discs are the same page in another language.
    "eu-retail": 64,
    "fr-retail": 64,
    "it-retail": 64,
    # Japanese pushes the grid down again, to make room for twelve rows
    # of 8x8 kana above it.
    "jp-retail": 96,
    "zh-retail": 96,
}


# JAPANESE IS NOT A LATIN BUILD WITH OTHER LETTERS IN IT
#
#   its page   rows 0..96 are an 8x8 system font of hiragana, katakana
#              and ASCII; the 8x16 grid below that is Latin, and there
#              are no kanji anywhere on the page
#   its glyphs come from the console, not the disc. The Japanese BIOS
#              carries a 16x15 JIS X 0208 font and the game expands a
#              glyph out of it per character - see formats/text/biosfont.
#              926 of the 927 characters the disc's text uses are drawn
#              from it; the odd one out is the ideographic space.
#   its text   is one 16-bit little-endian unit a character, holding a
#              Shift-JIS code lead byte high, with controls below 0x100
#              and at 0xFF00 and up. Read byte-for-byte through a
#              256-entry table, the way every Latin build is read, a
#              Japanese file comes out mostly escapes; read as
#              byte-order Shift-JIS pairs it comes out as run-on
#              Japanese, which is close enough to look right and is not.
#   its pointers count units rather than bytes, in the entry tables
#              only - the master table is still << 2.
#
# So a {code: character} table cannot describe it. formats/text/jptext is
# its codec; the build is listed here so its page can still be shown
# with the grid in the right place.
#
# A Japanese demo disc detects as jp-retail, since detect() reads the
# page and the demo's page is the same one.
JAPANESE_BUILDS = frozenset({"jp-retail", "zh-retail"})


def is_japanese(build):
    """Whether this build's text is Japanese - which decides the codec,
    the pointer scale and where the glyphs come from."""
    return build in JAPANESE_BUILDS


def japanese_disc():
    """The same question about the disc that is open right now.

    Asked here rather than threaded through every reader: which build is
    open is already global state (translation.use_build, called once when
    a disc is opened), and a reader that has to be told would mean every
    caller of it learning about builds to read a file."""
    from formats.text import translation
    return is_japanese(translation.build())

# Cells the US page fills with button icons and the European pages with
# accented capitals. Only the European builds take the accent block, so
# the tables do not disagree; this is where a build's page has to be
# read rather than assumed.
ICON_CELLS = tuple(range(160, 168))

DEFAULT_BUILD = "us-retail"


def builds():
    """Build ids with a table, in a stable order."""
    return tuple(_LATIN)


def for_build(build=DEFAULT_BUILD):
    """That build's {code: character}.

    An unknown build falls back to the US table, which is the shared
    base every Latin build agrees with."""
    table = dict(_BASE)
    table.update(_LATIN.get(build, {}))
    return table


def glyph_top(build=DEFAULT_BUILD):
    """Where that build's dialogue grid starts in its font page."""
    return GLYPH_TOP.get(build, 40)


# Where the dialogue frame's three pieces sit in each build's font page
# (see formats/text/fontpage.read_frame) - found the same way GLYPH_TOP
# was, but by sliding the whole US piece (its raw palette indices, not
# its rendered colours, since a piece's shape is shared art unlike the
# glyphs around it) over each other page and keeping the best fit,
# rather than assumed to move by whatever GLYPH_TOP itself moved by.
# It doesn't: GLYPH_TOP shifts 24 rows from US to the PAL family, but
# the frame shifts 72 - the menu artwork between the grid and the frame
# grew by more than the grid itself did, which a delta from GLYPH_TOP
# alone would have gotten wrong. Confirmed against both the German and
# Spanish pages (208, exact pixel match) and assumed, not yet directly
# checked, to hold for eu/fr/it-retail too - the same "PAL family lays
# its page out identically" the accent block and GLYPH_TOP already rely
# on (see _LATIN's own comment above).
FRAME_TOP = {
    "us-retail": 136,
    "us-demo": 136,
    "ru-rgr": 136,
    "ru-paradox": 136,
    "de-retail": 208,
    "sp-retail": 208,
    "eu-retail": 208,
    "fr-retail": 208,
    "it-retail": 208,
    # Not used - the Japanese page's box is read by read_jp_frame(),
    # an entirely different upright nine-slice with its own JP_FRAME_*
    # constants, none of which are FRAME_Y-relative. Listed anyway so a
    # caller that reads this table for every known build doesn't have
    # to special-case the one build that isn't in it.
    "jp-retail": 136,
    "zh-retail": 136,
}


def frame_top(build=None):
    """Where that build's dialogue frame pieces start in its font page.

    `build` defaults to the disc that is open right now - see
    japanese_disc()'s own docstring for why that is asked here rather
    than threaded through every caller."""
    if build is None:
        from formats.text import translation
        build = translation.build()
    return FRAME_TOP.get(build, 136)


# Words only one language's executable has, used to tell the European
# discs apart. Both carry the same font page layout, so the page cannot
# say which language it is - the strings can.
# A word that appears in exactly one build's MAIN.EXE, checked against
# all seven discs. "Options"/"Continue"/"Messages" are no use - the US,
# English-PAL and French discs all carry them - so the French disc is
# named by "Sauve" instead.
# What the Latin system font (rows 0-31) weighs, in inked texels. The
# US, German, Spanish, English PAL, French and Italian pages all give
# exactly this; the Japanese one gives 4,481.
_LATIN_SYSTEM_INK = 3947
_JP_SYSTEM_INK = 4481

_LANGUAGE_MARKS = (
    ("de-retail", b"Optionen"),
    ("sp-retail", b"Opciones"),
    ("it-retail", b"Opzioni"),
    ("fr-retail", b"Sauve"),
    ("us-retail", b"Quit game"),
)


def detect(page, exe=b""):
    """Which build a disc is, read off the disc itself.

    Three signals, all measured, none of them a filename:

    Rows 0-31 hold the system font, and every Latin disc - US, German,
    Spanish, English PAL, French, Italian - draws exactly the same one:
    3,947 inked texels, the same number on all six. The Japanese disc
    puts hiragana and katakana there instead and comes to 4,481. That
    separates Japanese from the rest before anything else is asked.

    Rows 224-239 are empty on the US page and carry artwork on the PAL
    ones - 0 texels against roughly 1,500 to 1,800 - which separates the
    two Latin layouts outright rather than by a tuned threshold.

    Which PAL language it is cannot come from the page, because they all
    lay it out identically. It comes from a word only one executable
    contains.

    Returns (build id, why). The reason is worth having: a detector that
    silently picks the wrong layout is worse than one that says what it
    saw.
    """
    kana = sum(1 for y in range(0, 32)
               for x in range(len(page[y])) if page[y][x])
    if kana > _JP_SYSTEM_INK + 500:
        return "zh-retail", (
            _tr('rows 0-31 carry {0} texels, more than the Japanese disc\'s {1}: this is the Chinese translation, whose page has hanzi up there').format(kana, _JP_SYSTEM_INK))
    if kana > _LATIN_SYSTEM_INK + 200:
        return "jp-retail", (
            _tr('rows 0-31 carry {0} texels where every Latin disc carries {1} - this is the Japanese page, whose system font is kana').format(kana, _LATIN_SYSTEM_INK))

    below = sum(1 for y in range(224, 240)
                for x in range(len(page[y])) if page[y][x])
    language = None
    for build, mark in _LANGUAGE_MARKS:
        if mark and exe and mark in exe:
            language = build
            break

    if below == 0:
        russian = _russian_build(page)
        if russian:
            return russian, _tr("rows 224-239 are empty (the US layout) and the grid carries this Russian translation's Cyrillic letters")
        return (language if language and language.startswith("us")
                else DEFAULT_BUILD), (
            _tr("rows 224-239 are empty, which is the US layout")
            + (_tr(", and MAIN.EXE agrees") if language == "us-retail" else ""))
    if language and not language.startswith("us"):
        return language, (
            _tr('rows 224-239 carry {0} texels of artwork, which is the PAL layout, and MAIN.EXE names the language').format(below))
    # PAL layout, but no language word matched. The English PAL disc is
    # the one that carries none of them, so it is the better guess than
    # picking a language at random.
    return "eu-retail", (
        _tr('rows 224-239 carry {0} texels of artwork, so this is the PAL layout; MAIN.EXE named no language, which is what the English PAL disc looks like').format(below))


def derive(page, reference_page, reference_table, top=None, reference_top=40):
    """Read a table off a font page by matching its glyphs.

    Every glyph in `page` that is drawn identically in `reference_page`
    takes the character the reference gives that shape, whichever code
    it sits at. Returns (table, unmatched codes) - the unmatched ones
    being glyphs this build draws that the reference has no name for,
    which is where a new language's own letters end up."""
    from formats.text.fontpage import glyphs, find_glyph_top, glyph_row

    if top is None:
        top, _score = find_glyph_top(page, glyph_row(reference_page, 1,
                                                     reference_top))
    mine = glyphs(page, top)
    theirs = glyphs(reference_page, reference_top)

    by_shape = {}
    for code, shape in theirs.items():
        if all(v == 0 for row in shape for v in row):
            continue
        name = reference_table.get(code)
        if name is not None:
            by_shape.setdefault(shape, set()).add(name)

    table, unmatched = {}, []
    for code, shape in mine.items():
        if all(v == 0 for row in shape for v in row):
            continue
        names = by_shape.get(shape)
        if names and len(names) == 1:
            table[code] = next(iter(names))
        else:
            unmatched.append(code)
    return table, unmatched
