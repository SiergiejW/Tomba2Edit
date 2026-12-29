"""Draws text the way the game does, with the disc's own font.

    dialogue (TXTD), TXT1, BIN   the 8x16 font
    TXT2, MAIN.EXE               the 8x8 font

Both fonts share one table, so a byte is the same character in either.

On the Japanese disc the big text comes from the console's 16x15 font
(formats/text/font/biosfont.py), because its page has no kanji. TXT2 still uses the page's 8x8 font.
MAIN.EXE's text is drawn by the console on every build, so it asks for the big font by name.

Colours are the disc's own palettes. A colour control is the VRAM row of its palette: {$WHITE} is
0xF0 (row 240), through to {$GREEN} at 244, all in the fourth slot. Glyphs use index 1 for the fill
and 6 for the outline.

A cell is found from the character and not from its byte: a space is 0xFB, a control that the game
does not draw.
"""

import os

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

import resources
from formats.text.font import biosfont
from formats.text.font import fontpage
from formats.text import translation
from gui.i18n import tr as _tr

# The palette of each colour control. The value is the VRAM row, which is also the control's byte.
COLORS = {"{$WHITE}": 0xF0, "{$ORANGE}": 0xF1, "{$BLUE}": 0xF2, "{$PINK}": 0xF3, "{$GREEN}": 0xF4}
CLUT_SLOT = 3
DEFAULT_COLOR = 0xF0

# The button icons and the two cells each is drawn from. Their colours are at indices 7 to 15, which
# are the same in all five text palettes, so an icon keeps its colour in any text:
#
#     circle    7, 8     red
#     cross     9, 10    blue
#     triangle  11, 12   green
#     square    13       pink
#
# The control byte is not the cell: {$CIRCLE} is 0xCD.
ICONS = {"{$CIRCLE}": (160, 161), "{$CROSS}": (162, 163), "{$TRIANGLE}": (164, 165), "{$SQUARE}": (166, 167)}

# The chant prompts of the tower levels, {$74} to {$7A}. They have no names in tombadict.py, but the
# game draws a double-width symbol for each, from cells 200-201 up to 212-213.
ICONS.update({f"{{${code:02X}}}": (200 + 2 * i, 201 + 2 * i) for i, code in enumerate(range(0x74, 0x7B))})

# Cells 96-103 are a smaller, single-width copy of these icons. The game draws the double-width
# ones: the four buttons at 160-167, then Right, Left, Up, Down and the diagonals from 168.
ICONS["{$60}"] = (96,)  # the single duplicate at 0x60 - unnamed,
# only reachable as raw "{$60}"
ICONS["{$RIGHT}"] = (168, 169)
ICONS["{$LEFT}"] = (170, 171)
ICONS["{$UP}"] = (172, 173)
ICONS["{$DOWN}"] = (174, 175)

# 0xFF ends every entry and is not a glyph. The empty tuple draws nothing for it.
ICONS["{$FF}"] = ()

# The icons of the small 8x8 font, one cell wide: Circle 99, Right 100, Left 101, Up 102. Down at
# 103 is assumed from the order.
SMALL_ICONS = {"{$CIRCLE}": (99,), "{$RIGHT}": (100,), "{$LEFT}": (101,), "{$UP}": (102,), "{$DOWN}": (103,)}

# The prompt the game puts at the end of a line of dialogue, waiting for
# the player.
MARKER_CELLS = ICONS["{$CIRCLE}"]

# Drawn behind the preview, to show the text on something similar to a game scene.
BACKGROUND = resources.bundled("icons", "tomba", "txtd_background.jpg")

# The dialogue box is built from the page's three frame pieces (see fontpage.read_frame) as a
# nine-slice. Each is 18 wide with a 3-pixel border on either side, and stored upside down:
#
#     piece 2   rows 4..0    the top
#     piece 1   rows 7..0    the middle, stretched down the box
#     piece 0   rows 7..3    the bottom
FRAME_MARGIN = 10
FRAME_SCALE = 2
FRAME_BORDER = 3  # left and right border, in source pixels
FRAME_EDGE_H = 5  # rows in the top and the bottom edge
FRAME_TOP_Y = 4  # topmost row of the top edge, inside piece 2
FRAME_BOT_Y = 7  # topmost row of the bottom edge, inside piece 0
FRAME_MID_H = 8  # rows of piece 1, stretched down the box
FRAME_FILL = QColor(0, 0, 0, 224)
TEXT_INSET = 14

# The pieces are the same art in every box the game draws; the palette is
# what changes with the context, so a style is just which palette to
# take. How much of the scene shows through is not a setting: the
# interior multiplies (see _nine_slice_split), so its own greys decide.
FRAME_STYLES = {"dialogue": {"clut": (255, 2)}, "notice": {"clut": (255, 3)}}
DEFAULT_STYLE = "dialogue"

# The box is drawn only as big as the text in it, so it grows and
# shrinks with what is being edited.
MIN_BOX_W = 8 * FRAME_SCALE
MIN_BOX_H = 12 * FRAME_SCALE

BIG_H = fontpage.GLYPH_H
SMALL_H = fontpage.SYSTEM_H
CELL_W = fontpage.GLYPH_W

# The console font's glyphs are 15 rows high in a 16-row cell, and the game steps by a whole cell.
# Checked on the sign reading 漁師の村, whose glyphs start one row below the top of their box.
JP_LINE_H = 16


class FontSheet:
    """One disc's glyphs, both sizes, cut once and kept."""

    def __init__(self, cd_folder, glyph_top=None, style=DEFAULT_STYLE):
        self.page = fontpage.read_page(cd_folder)
        if glyph_top is None:
            glyph_top = fontpage.GLYPH_TOP
        self.glyph_top = glyph_top
        self.palettes = {}
        for row, slot, pal in fontpage.read_cluts(cd_folder):
            if slot == CLUT_SLOT:
                self.palettes[row] = pal
        chosen = FRAME_STYLES.get(style)
        # The Japanese page's box is one upright 24x24 nine-slice in the
        # system font's grid, not three upside-down pieces - see
        # fontpage.read_jp_frame.
        from formats.text import dicts

        self.frame_upright = dicts.japanese_disc()
        if chosen is None:
            self.frame = []
        elif self.frame_upright:
            self.frame = fontpage.read_jp_frame(cd_folder, chosen["clut"])
        else:
            self.frame = fontpage.read_frame(cd_folder, chosen["clut"], frame_top=dicts.frame_top())

    def palette(self, row):
        """The palette a colour control selects, falling back to a plain
        white one where the disc has none at that row."""
        pal = self.palettes.get(row)
        if pal:
            return pal
        return [(0, 0, 0, 0)] + [(255, 255, 255, 255)] * 15

    def cell(self, code, big):
        """One glyph as rows of 4-bit indices, or None if off the grid."""
        height = BIG_H if big else SMALL_H
        top = self.glyph_top if big else fontpage.SYSTEM_TOP
        row, col = divmod(code, fontpage.GLYPH_COLS)
        y = top + row * height
        x = col * CELL_W
        if y + height > fontpage.PAGE_H or x + CELL_W > fontpage.PAGE_W:
            return None
        return [self.page[y + i][x : x + CELL_W] for i in range(height)]

    def render(self, runs, big=True, scale=2, marker=False):
        """`runs` as [(codes, (r, g, b))], drawn as a QImage.

        Codes without a glyph leave a gap. The text is drawn one pixel per texel and then enlarged,
        so pixels stay sharp. Empty lines at the end are dropped, because they are not part of the
        message. With `marker` the prompt icon goes in the bottom right corner.
        """
        height = BIG_H if big else SMALL_H
        lines = [[]]
        for codes, color in runs:
            for code in codes:
                if code is None and codes == [None]:
                    lines.append([])
                else:
                    lines[-1].append((code, color))
        while len(lines) > 1 and all(code is None for code, _c in lines[-1]):
            lines.pop()

        if marker and big:
            color = lines[-1][-1][1] if lines[-1] else DEFAULT_COLOR
            widest = max(len(line) for line in lines)
            end = max(widest, len(lines[-1]) + len(MARKER_CELLS))
            lines[-1] += [(None, color)] * (end - len(MARKER_CELLS) - len(lines[-1]))
            lines[-1] += [(code, color) for code in MARKER_CELLS]

        cols = max((len(line) for line in lines), default=0)
        width = max(cols * CELL_W, 1)
        rows = max(len(lines) * height, 1)

        buffer = bytearray(width * rows * 4)
        for ly, line in enumerate(lines):
            for lx, (code, color) in enumerate(line):
                cell = None if code is None else self.cell(code, big)
                if cell is None:
                    continue  # a space still takes its column
                palette = self.palette(color)
                for yy in range(height):
                    row = cell[yy]
                    base = ((ly * height + yy) * width + lx * CELL_W) * 4
                    for xx in range(CELL_W):
                        index = row[xx]
                        if not index:
                            continue
                        red, green, blue, alpha = palette[index]
                        if not alpha:
                            continue
                        at = base + xx * 4
                        # QImage's ARGB32 is BGRA in memory on little-endian.
                        buffer[at] = blue
                        buffer[at + 1] = green
                        buffer[at + 2] = red
                        buffer[at + 3] = 255
        image = QImage(bytes(buffer), width, rows, width * 4, QImage.Format.Format_ARGB32).copy()
        if scale != 1:
            image = image.scaled(
                width * scale,
                rows * scale,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        return image


class BiosSheet(FontSheet):
    """The Japanese disc's big text, drawn from the console's font.

    The palettes and the frame still come from the disc's page. A glyph has one bit per pixel, which
    becomes palette index 1, the fill.
    """

    def glyph(self, char):
        """One character as 15 sixteen-bit row masks, or None."""
        try:
            raw = char.encode("shift_jis")
        except UnicodeEncodeError:
            return None
        if len(raw) != 2:
            return None
        try:
            return biosfont.rows((raw[0] << 8) | raw[1])
        except biosfont.BiosFontError:
            return None

    def render(self, runs, big=True, scale=2, marker=False):
        """`runs` as [(characters, (r, g, b))] -> a QImage.

        Same shape as FontSheet.render and the same line handling; only
        the cell size and where a glyph comes from differ. The prompt
        icon is not drawn: it is page artwork, and which cells this
        build draws it from has not been established."""
        lines = [[]]
        for chars, color in runs:
            for char in chars:
                if char is None and chars == [None]:
                    lines.append([])
                else:
                    lines[-1].append((char, color))
        while len(lines) > 1 and all(char is None for char, _c in lines[-1]):
            lines.pop()

        cols = max((len(line) for line in lines), default=0)
        width = max(cols * biosfont.GLYPH_W, 1)
        rows = max(len(lines) * JP_LINE_H, 1)

        buffer = bytearray(width * rows * 4)
        for ly, line in enumerate(lines):
            for lx, (char, color) in enumerate(line):
                shape = None if char is None else self.glyph(char)
                if shape is None:
                    continue  # a space still takes its column
                red, green, blue, alpha = self.palette(color)[1]
                if not alpha:
                    continue
                for yy in range(biosfont.GLYPH_H):
                    mask = shape[yy]
                    if not mask:
                        continue
                    base = ((ly * JP_LINE_H + yy) * width + lx * biosfont.GLYPH_W) * 4
                    for xx in range(biosfont.GLYPH_W):
                        if not (mask & (0x8000 >> xx)):
                            continue
                        at = base + xx * 4
                        # QImage's ARGB32 is BGRA in memory on little-endian.
                        buffer[at] = blue
                        buffer[at + 1] = green
                        buffer[at + 2] = red
                        buffer[at + 3] = 255
        image = QImage(bytes(buffer), width, rows, width * 4, QImage.Format.Format_ARGB32).copy()
        if scale != 1:
            image = image.scaled(
                width * scale,
                rows * scale,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        return image


def cell_for(char):
    """The grid cell a character is drawn from, or None if it is not drawn (a space, a control).

    The current table decides, so a translation's letters use the cells it gave them. A character
    not in the table is looked for at `ord - 32`, where the disc's own alphabet is.
    """
    if char == " ":
        return None
    from formats.text import dicts

    if dicts.japanese_disc():
        # The Japanese page's own grid, which shares nothing with the
        # Latin one - kana where the Latin build has ASCII, and its
        # ASCII 0x6F further along. See formats/text/jptext.cells().
        from formats.text import jptext

        return jptext._cells_reverse().get(char)
    code = translation.active().cells().get(char)
    if code is not None:
        return code
    point = ord(char)
    if 0x21 <= point <= 0x7E:
        return point - 32
    return None


def glyph_key(char):
    """What the big Japanese sheet draws a character with: the character
    itself, or None where nothing is drawn."""
    return None if char == " " else char


def split_runs(text, icons=ICONS, mapper=cell_for, raw_cells=False):
    """Editor text as [(cells, colour)], with line breaks as None.

    Colour controls change the colour and button controls draw their icon; other {$...} tokens are
    skipped.

        icons       {token: cells}: ICONS for the dialogue font, SMALL_ICONS for the
                    small one, or None for no icons (the Japanese font)
        mapper returns what the sheet draws a character it with: a grid cell,
                    or the character itself for the console's font
        raw_cells   draw {$XX} as grid cell 0xXX. This is how a translation types a
                    letter that the character table has no name for
    """
    runs = []
    color = DEFAULT_COLOR
    cells = []

    def flush():
        nonlocal cells
        if cells:
            runs.append((cells, color))
            cells = []

    i = 0
    while i < len(text):
        for token, row in COLORS.items():
            if text.startswith(token, i):
                flush()
                color = row
                i += len(token)
                break
        else:
            if text[i] == "\n":
                flush()
                runs.append(([None], color))
                i += 1
            elif text.startswith("{$", i) and "}" in text[i : i + 12]:
                end = text.index("}", i) + 1
                token = text[i:end]
                icon = icons.get(token) if icons else None
                if icon is not None:
                    # A separate run with a fixed colour, because some pixels of an icon use palette
                    # entries that change with the text colour.
                    flush()
                    if icon:  # () draws nothing at all
                        runs.append((list(icon), DEFAULT_COLOR))
                elif raw_cells and len(token) == 5:
                    body = token[2:4]
                    try:
                        cells.append(int(body, 16))
                    except ValueError:
                        pass  # a name, not a byte
                i = end  # otherwise a control
            else:
                cells.append(mapper(text[i]))
                i += 1
    flush()
    return runs


def _upright_slice(image, width, height, inner_alpha=128, keep_alpha=False):
    """The Japanese box at any size, from its own 24x24 nine-slice. Like _nine_slice below, it
    repeats the middle columns and stretches the middle rows, but this art is stored the right
    way up.
    """
    side = fontpage.JP_FRAME_SIDE
    if not image or len(image) < side or len(image[0]) < side:
        return None
    b = fontpage.JP_FRAME_BORDER
    e = fontpage.JP_FRAME_EDGE_H
    if width < 2 * b or height < 2 * e:
        return None
    inner_w = side - 2 * b
    mid_h = side - 2 * e
    inner_h = max(height - 2 * e, 1)

    def column(x):
        if x < b:
            return x
        if x >= width - b:
            return side - (width - x)
        return b + ((x - b) % inner_w)

    def source_row(y):
        if y < e:
            return y
        if y >= height - e:
            return side - (height - y)
        return e + min((y - e) * mid_h // inner_h, mid_h - 1)

    buffer = bytearray(width * height * 4)
    for y in range(height):
        line = image[source_row(y)]
        for x in range(width):
            r, g, bl, a = line[column(x)]
            if a not in (0, 255) and not keep_alpha:
                a = inner_alpha
            at = (y * width + x) * 4
            buffer[at] = bl
            buffer[at + 1] = g
            buffer[at + 2] = r
            buffer[at + 3] = a
    return QImage(bytes(buffer), width, height, width * 4, QImage.Format.Format_ARGB32).copy()


def _nine_slice_split(pieces, width, height, upright=False):
    """The box as two layers: its opaque border and its interior.

    The palette marks the interior as semi-transparent. It darkens what is behind it, which is done
    by multiplying by the interior's own greys; plain alpha blending would look different.
    """
    both = _nine_slice(pieces, width, height, keep_alpha=True, upright=upright)
    if both is None:
        return None, None
    border = QImage(both.size(), QImage.Format.Format_ARGB32)
    border.fill(0)
    interior = QImage(both.size(), QImage.Format.Format_ARGB32)
    interior.fill(QColor(255, 255, 255).rgb())  # white leaves multiply alone
    for y in range(both.height()):
        for x in range(both.width()):
            colour = both.pixelColor(x, y)
            if colour.alpha() == 255:
                border.setPixelColor(x, y, colour)
            elif colour.alpha():
                interior.setPixelColor(x, y, QColor(colour.red(), colour.green(), colour.blue()))
    return border, interior


def _nine_slice(pieces, width, height, inner_alpha=128, keep_alpha=False, upright=False):
    """The dialogue box at any size, from the disc's own pieces.

    Corners are not changed and the edges repeat their middle columns. The middle piece is
    stretched, not tiled, because its gradient has to cross the whole box.
    """
    if upright:
        return _upright_slice(pieces, width, height, inner_alpha, keep_alpha)
    if not pieces or len(pieces) < 3 or width < 8 or height < 12:
        return None
    top, mid, bottom = pieces[2], pieces[1], pieces[0]
    b = FRAME_BORDER
    src_w = len(top[0])
    inner_w = src_w - 2 * b

    def column(x):
        """Source column for a destination column, repeating the middle."""
        if x < b:
            return x
        if x >= width - b:
            return src_w - (width - x)
        return b + ((x - b) % inner_w)

    inner_h = max(height - 2 * FRAME_EDGE_H, 1)

    def row_of(y):
        """(piece, source row) for a destination row. Every piece is
        read bottom-up, since the art is stored upside down."""
        if y < FRAME_EDGE_H:
            return top, FRAME_TOP_Y - y
        if y >= height - FRAME_EDGE_H:
            return bottom, FRAME_BOT_Y - (y - (height - FRAME_EDGE_H))
        sy = (y - FRAME_EDGE_H) * FRAME_MID_H // inner_h
        return mid, FRAME_MID_H - 1 - min(sy, FRAME_MID_H - 1)

    buffer = bytearray(width * height * 4)
    for y in range(height):
        piece, sy = row_of(y)
        line = piece[sy]
        for x in range(width):
            r, g, bl, a = line[column(x)]
            if a not in (0, 255) and not keep_alpha:
                a = inner_alpha  # the interior, even if it looks solid
            at = (y * width + x) * 4
            buffer[at] = bl
            buffer[at + 1] = g
            buffer[at + 2] = r
            buffer[at + 3] = a
    return QImage(bytes(buffer), width, height, width * 4, QImage.Format.Format_ARGB32).copy()


class _Canvas(QWidget):
    """Paints the scene behind, the dialogue frame, and the text in it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = None
        self._message = _tr("No disc open - preview unavailable.")
        self._background = QPixmap(BACKGROUND) if os.path.exists(BACKGROUND) else QPixmap()
        self._pieces = None
        self._upright = False
        self._boxed = True

    def set_frame(self, pieces, upright=False):
        """Use the frame from the disc, or None for a plain box.

        `upright` is the Japanese page's nine-slice image. The Latin pages have three upside-down
        pieces.
        """
        want = fontpage.JP_FRAME_SIDE if upright else 3
        self._pieces = pieces if pieces and len(pieces) >= want else None
        self._upright = upright
        self.update()

    def set_boxed(self, boxed):
        """Whether to draw a box at all. Text the game puts straight on
        the scene, with no border around it, is drawn the same way."""
        self._boxed = boxed
        self.update()

    def set_pixmap(self, pixmap):
        self._pixmap = pixmap
        self._message = ""
        self._resize_to_fit()
        self.update()

    def set_message(self, text):
        self._pixmap = None
        self._message = text
        self.update()

    def _inset(self):
        """The space between the border and the text. Zero without a border."""
        return TEXT_INSET if self._boxed else 0

    def _resize_to_fit(self):
        """Request space for the whole box, so that long text scrolls instead of being cropped."""
        if self._pixmap is None:
            self.setMinimumSize(0, 0)
            return
        edge = 2 * (FRAME_MARGIN + self._inset())
        self.setMinimumSize(self._pixmap.width() + edge, self._pixmap.height() + edge)

    def _box(self):
        """The dialogue box, as large as its text.

        It is centred at the bottom of the scene, as in the game. The lines inside are left-aligned.
        """
        room = self.rect().adjusted(FRAME_MARGIN, FRAME_MARGIN, -FRAME_MARGIN, -FRAME_MARGIN)
        if self._pixmap is None:
            return room
        inset = self._inset()
        width = max(min(self._pixmap.width() + 2 * inset, room.width()), MIN_BOX_W)
        height = max(min(self._pixmap.height() + 2 * inset, room.height()), MIN_BOX_H)
        return QRect(room.left() + (room.width() - width) // 2, room.bottom() - height + 1, width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        if not self._background.isNull():
            scaled = self._background.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(0, 0, scaled)
        else:
            painter.fillRect(self.rect(), QColor(16, 16, 16))

        box = self._box()
        if box.width() <= 0 or box.height() <= 0:
            painter.end()
            return

        # Drawn at its original scale and then enlarged, so that the border stays sharp at any size.
        if self._boxed:
            least_w = 2 * fontpage.JP_FRAME_BORDER if self._upright else 8
            least_h = 2 * fontpage.JP_FRAME_EDGE_H if self._upright else 12
            border, interior = _nine_slice_split(
                self._pieces,
                max(box.width() // FRAME_SCALE, least_w),
                max(box.height() // FRAME_SCALE, least_h),
                upright=self._upright,
            )
            if border is None:
                painter.fillRect(box, FRAME_FILL)
                painter.setPen(QPen(QColor(255, 255, 255), 2))
                painter.drawRect(box.adjusted(0, 0, -1, -1))
            else:
                target = QRect(
                    box.left(), box.top(), border.width() * FRAME_SCALE, border.height() * FRAME_SCALE
                )
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                painter.drawImage(target, interior)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                painter.drawImage(target, border)

        inset = self._inset()
        if self._pixmap is not None:
            painter.drawPixmap(box.left() + inset, box.top() + inset, self._pixmap)
        elif self._message:
            painter.setPen(QPen(QColor(190, 190, 190)))
            painter.drawText(
                box.adjusted(inset or TEXT_INSET, inset or TEXT_INSET, 0, 0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                self._message,
            )
        painter.end()


class FontPreview(QWidget):
    """Shows the selected entry drawn in the disc's font, in a frame like the game's dialogue box."""

    def __init__(
        self, big=True, style=DEFAULT_STYLE, marker=False, console_font=False, raw_cells=False, parent=None
    ):
        super().__init__(parent)
        self.big = big
        # Draw a bare {$XX} as grid cell 0xXX - see split_runs.
        self.raw_cells = raw_cells
        self.style = style
        self.marker = marker
        # Text drawn by the console and not by the game (MAIN.EXE's strings). Only makes a
        # difference on the Japanese disc, where the console's font is used.
        self.console_font = console_font
        self.sheet = None
        self._canvas = _Canvas()
        self._canvas.set_boxed(style in FRAME_STYLES)
        self._scroll = QScrollArea()
        self._scroll.setWidget(self._canvas)
        self._scroll.setWidgetResizable(True)
        self._scroll.setStyleSheet("background: #101010; border: none;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._scroll)

    def set_big(self, big):
        """Switch between the dialogue font and the small one, for TXT2Viewer, which shows both TXT1
        and TXT2. Call it before set_source(), which picks the Japanese disc's sheet by it.
        """
        self.big = big

    def _uses_console_font(self):
        """Whether this preview uses the console's font instead of the page: the Japanese disc's
        large text, and its MAIN.EXE strings at any size.
        """
        from formats.text import dicts

        return dicts.japanese_disc() and (self.big or self.console_font)

    def set_source(self, cd_folder, glyph_top=None):
        """Point the preview at a disc, or None to blank it."""
        if not cd_folder:
            self.sheet = None
            self._canvas.set_message(_tr("No disc open - preview unavailable."))
            return
        sheet_class = BiosSheet if self._uses_console_font() else FontSheet
        try:
            self.sheet = sheet_class(cd_folder, glyph_top, self.style)
            self._canvas.set_frame(self.sheet.frame, self.sheet.frame_upright)
            self._canvas.set_message("")
        except Exception as exc:
            self.sheet = None
            self._canvas.set_message(_tr('Font page unreadable: {0}').format(exc))

    def set_text(self, text):
        if self.sheet is None:
            return
        if not text:
            self._canvas.set_message("")
            return
        if isinstance(self.sheet, BiosSheet):
            runs = split_runs(text, icons=False, mapper=glyph_key)
            image = self.sheet.render(runs)
        else:
            icon_set = ICONS if self.big else SMALL_ICONS
            image = self.sheet.render(
                split_runs(text, icon_set, raw_cells=self.raw_cells), self.big, marker=self.marker
            )
        self._canvas.set_pixmap(QPixmap.fromImage(image))
