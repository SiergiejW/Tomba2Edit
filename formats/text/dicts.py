"""Character tables for each build.

The dialogue font is a grid, `code = row * 32 + column`, and a table gives the character of each
code. The Latin builds share one encoding, so a table is the common base plus what the build adds:

    codes   0.. 127   ASCII from '!', code = ord(char) - 32
    codes 160.. 191   accented capitals, chr(0xC0 + code - 160)
    codes 192.. 223   accented lowercase, chr(0xE0 + code - 192)
    codes 240..       colours and controls, see tombadict

Codes 160 to 191 differ: the German and Spanish discs draw accented capitals there, the US disc the
button icons, each two cells wide. US text reaches its icons through controls such as {$CIRCLE}, so
there is no conflict.

Japanese has its own text system, in jptext.py.
"""

from formats.text import tombadict
from gui.i18n import tr as _tr

# A copy, because translation.apply() changes tombadict.letters in place and the original meanings
# have to stay.
_BASE = dict(tombadict.letters)

# Accented capitals and lowercase, as the European pages lay them out.
ACCENT_BLOCK = {}
for _k in range(32):
    ACCENT_BLOCK[160 + _k] = chr(0xC0 + _k)
    ACCENT_BLOCK[192 + _k] = chr(0xE0 + _k)

# Russian fan translations.
#
# Both Russian discs are the US disc with some cells of the font repainted. Each repainted cell is
# listed here with its new letter. Cyrillic letters that look like Latin ones (A B E K M H O P C T
# X, a e o p c x y) use the Latin cell and have no entry; the packers treat them as the same, see
# txtd_packer.HOMOGLYPHS.
#
# RGR Studio's has capitals only; its lowercase cells stay Latin.
_RU_RGR = {
    6: "Б",
    10: "Ж",
    19: "З",
    20: "Ч",
    32: "Ы",
    36: "Д",
    38: "Г",
    39: "Щ",
    42: "Ь",
    44: "Ц",
    46: "Й",
    47: "Ш",
    49: "Ф",
    50: "Я",
    51: "Э",
    53: "И",
    54: "Л",
    55: "Ю",
    57: "У",
    58: "П",
}
# Paradox writes lowercase letters into some capital cells. Each is at the code of the Latin letter
# with a similar sound: з on B, ч on E, л on L, о on O.
_RU_PARADOX = {
    34: "з",
    36: "б",
    37: "ч",
    44: "л",
    47: "о",
    66: "в",
    68: "д",
    70: "ы",
    71: "ш",
    72: "н",
    74: "п",
    75: "к",
    77: "м",
    78: "и",
    79: "ф",
    81: "э",
    82: "я",
    83: "ь",
    84: "т",
    85: "ю",
    86: "ц",
    87: "ж",
    90: "г",
}

# Per-cell fingerprints (sha1 of the glyph's rows, first 8 hex digits) of
# the repainted cells, taken from each disc. detect() calls a page one of
# these when most of its cells match; an edited glyph or two does not undo it.
_RUSSIAN_MARKS = {
    "ru-rgr": {
        6: '48eef091',
        10: 'c6699c14',
        19: '68ef834c',
        20: '85064ce3',
        32: 'c82f9ab4',
        36: 'eac1b6bf',
        38: '92f8e6c2',
        39: '12593281',
        42: '37511929',
        44: 'b1a5ced3',
        46: '856cc9b9',
        47: 'f11ae483',
        49: '6b243012',
        50: '5caf21d4',
        51: 'ecdabc5a',
        53: 'ac6fedd4',
        54: 'f834f251',
        55: '07b8c1fd',
        57: '37727d47',
        58: 'd0e762f9',
    },
    "ru-paradox": {
        34: 'a8996f22',
        36: '59a64dfe',
        37: '29efe210',
        44: 'ba5bcc47',
        47: '78018f29',
        66: '86d72424',
        68: '71e410af',
        70: '9211a6d4',
        71: '6ee7c398',
        72: 'b51c7c03',
        74: '788281f8',
        75: '060b8fc0',
        77: '9b7e5dd1',
        78: 'bf4111c7',
        79: '5f99dd47',
        81: '12c1106e',
        82: '051f77ed',
        83: '158dbf56',
        84: '4f60d090',
        85: '47181fe4',
        86: '2e252f9a',
        87: 'cf857d40',
        90: '36af74f0',
    },
}


def _russian_build(page):
    """ "ru-rgr" or "ru-paradox" if the page's grid has that translation's
    letters, else None. Needs the US grid position (40).
    """
    import hashlib
    from formats.text.font.fontpage import glyphs

    cells = glyphs(page, 40)
    for build, marks in _RUSSIAN_MARKS.items():
        hit = sum(
            1
            for code, digest in marks.items()
            if code in cells and hashlib.sha1(repr(cells[code]).encode()).hexdigest()[:8] == digest
        )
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
    # The other PAL discs have the same page layout and the same accented block; only the words
    # differ. The English PAL disc has the block too, but uses little of it.
    "eu-retail": ACCENT_BLOCK,
    "fr-retail": ACCENT_BLOCK,
    "it-retail": ACCENT_BLOCK,
    # Japanese gets no Latin table - see JAPANESE_BUILDS.
    "jp-retail": {},
    "zh-retail": {},
}

# First row of each build's grid in its font page, found by searching for the "@ABC..." row - see
# fontpage.find_glyph_top().
GLYPH_TOP = {
    "us-retail": 40,
    "us-demo": 40,
    "ru-rgr": 40,
    "ru-paradox": 40,
    # The cell's first row, not the letter's: European glyphs start two rows into their cell, US
    # ones at the top. Rows 64, 80, 96, 112 and 160 of the German page are blank, which shows the
    # 16-row steps from 64.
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


# Japanese is not a Latin build with other letters:
#
#     page       rows 0..96 are an 8x8 font of hiragana, katakana and ASCII. The 8x16
#                grid below is Latin. There are no kanji
#     glyphs     the big text is drawn with the BIOS's 16x15 font; see
#                formats/text/font/biosfont.py
#     text       16-bit little-endian units, each a Shift-JIS code with the lead byte
#                high. Controls are below 0x100 and from 0xFF00 up
#     pointers   count units in the entry tables, while the master table is still << 2
#
# So a {code: character} table does not work, and formats/text/jptext.py reads it. The build is
# listed here so that its page is shown with the grid in the right place. A Japanese demo is
# detected as jp-retail, because its page is the same.
JAPANESE_BUILDS = frozenset({"jp-retail", "zh-retail"})


def is_japanese(build):
    """Whether this build's text is Japanese. Selects the codec, the pointer scale and the source of
    the glyphs.
    """
    return build in JAPANESE_BUILDS


def japanese_disc():
    """The same check for the disc that is currently open.

    Uses the global build set by translation.use_build when a disc is opened, so the readers do not
    need a build parameter.
    """
    from formats.text import translation

    return is_japanese(translation.build())


# Cells with button icons on the US page and accented capitals on the European pages. Only the
# European builds use the accent block.
ICON_CELLS = tuple(range(160, 168))

DEFAULT_BUILD = "us-retail"


def builds():
    """Build ids with a table, in a stable order."""
    return tuple(_LATIN)


def for_build(build=DEFAULT_BUILD):
    """That build's {code: character}.

    An unknown build uses the US table, which is the common base of all Latin builds.
    """
    table = dict(_BASE)
    table.update(_LATIN.get(build, {}))
    return table


def glyph_top(build=DEFAULT_BUILD):
    """Where that build's dialogue grid starts in its font page."""
    return GLYPH_TOP.get(build, 40)


# Where the dialogue frame's three pieces are in each build's font page (see fontpage.read_frame).
# From US to PAL the frame moves 72 rows and the text grid only 24. Checked on the German and
# Spanish pages; eu, fr and it-retail are assumed to match, because all PAL discs share one layout.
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
    # Not used. The Japanese page's box is read by read_jp_frame(), which has separate JP_FRAME_*
    # constants. It is listed so that every known build has an entry.
    "jp-retail": 136,
    "zh-retail": 136,
}


def frame_top(build=None):
    """First row of that build's dialogue frame pieces in its font page.

    `build` defaults to the disc that is currently open - see japanese_disc().
    """
    if build is None:
        from formats.text import translation

        build = translation.build()
    return FRAME_TOP.get(build, 136)


# How many texels of ink the Latin system font (rows 0-31) has, the same on every Latin disc. The
# Japanese one has 4,481.
#
# The European discs share one page layout, so they are told apart by a word that only one build's
# MAIN.EXE contains.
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
    """Which build a disc is, read from the disc itself: (build id, why).

    rows 0-31      the system font. All Latin discs have the same one and the Japanese
                   disc has kana
    rows 224-239   empty on the US page, artwork on the PAL ones
    MAIN.EXE       a word that only one language has tells the PAL discs apart
    """
    kana = sum(1 for y in range(0, 32) for x in range(len(page[y])) if page[y][x])
    if kana > _JP_SYSTEM_INK + 500:
        return "zh-retail", (
            _tr(
                'rows 0-31 carry {0} texels, more than the Japanese disc\'s {1}: this is the Chinese translation, whose page has hanzi up there'
            ).format(kana, _JP_SYSTEM_INK)
        )
    if kana > _LATIN_SYSTEM_INK + 200:
        return "jp-retail", (
            _tr(
                'rows 0-31 carry {0} texels where every Latin disc carries {1} - this is the Japanese page, whose system font is kana'
            ).format(kana, _LATIN_SYSTEM_INK)
        )

    below = sum(1 for y in range(224, 240) for x in range(len(page[y])) if page[y][x])
    language = None
    for build, mark in _LANGUAGE_MARKS:
        if mark and exe and mark in exe:
            language = build
            break

    if below == 0:
        russian = _russian_build(page)
        if russian:
            return russian, _tr(
                "rows 224-239 are empty (the US layout) and the grid carries this Russian translation's Cyrillic letters"
            )
        return (language if language and language.startswith("us") else DEFAULT_BUILD), (
            _tr("rows 224-239 are empty, which is the US layout")
            + (_tr(", and MAIN.EXE agrees") if language == "us-retail" else "")
        )
    if language and not language.startswith("us"):
        return language, (
            _tr(
                'rows 224-239 carry {0} texels of artwork, which is the PAL layout, and MAIN.EXE names the language'
            ).format(below)
        )
    # PAL layout, but no language word matched. The English PAL disc has none of these words, so it
    # is assumed.
    return "eu-retail", (
        _tr(
            'rows 224-239 carry {0} texels of artwork, so this is the PAL layout; MAIN.EXE named no language, which is what the English PAL disc looks like'
        ).format(below)
    )


def derive(page, reference_page, reference_table, top=None, reference_top=40):
    """Read a character table off a font page by matching its glyphs.

    A glyph drawn exactly as in `reference_page` gets that character, whatever its code. Returns
    (table, unmatched codes); the unmatched ones are where a new language's own letters are.
    """
    from formats.text.font.fontpage import glyphs, find_glyph_top, glyph_row

    if top is None:
        top, _score = find_glyph_top(page, glyph_row(reference_page, 1, reference_top))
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
