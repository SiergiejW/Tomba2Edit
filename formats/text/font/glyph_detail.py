"""The selected glyph or word, enlarged, with its palette."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from formats.text import translation
from formats.text.font.glyph_pieces import CHECKER_DARK, CHECKER_LIGHT, assembled_size
from gui.i18n import tr as _tr
from gui.widgets.pixel_canvas import PaintCanvas, fit_zoom, zoom_label


class _Detail(QWidget):
    """The selected part, enlarged, with the palette it is drawn in. A menu word is one picture in
    four colours, so each part has its own palette choice.
    """

    changed = pyqtSignal()  # a texel was painted
    edited = pyqtSignal(int, int, int)  # page x, y, what was there
    stroke_ended = pyqtSignal()  # the mouse came back up
    save_wanted = pyqtSignal()
    reset_wanted = pyqtSignal()
    undo_wanted = pyqtSignal()
    copy_wanted = pyqtSignal()
    paste_wanted = pyqtSignal()
    palette_chosen = pyqtSignal(object)  # (row, slot) picked for this part
    show_clut = pyqtSignal(bool)  # mark the position of the palette
    renamed = pyqtSignal(object, str)  # code, the character it draws

    def __init__(self, parent=None):
        super().__init__(parent)
        self.page = None
        self.box = None  # (x, y, w, h) in page texels
        self.palette = None
        self.code = None  # the glyph code, when it is one
        self.cluts = []
        self.pieces = []  # scattered sprites: see above
        self.deep = False  # is the selection 8bpp?
        self.index = 1  # what the brush paints
        # Whether the zoom is still following the selection. Once it has
        # been set by hand it stays put, so picking through a row of
        # glyphs does not keep snapping the view back.
        self._fitted = True

        self.canvas = _DetailCanvas()
        self.canvas.checker_light = CHECKER_LIGHT
        self.canvas.checker_dark = CHECKER_DARK
        self.canvas.painted.connect(self._paint_at)
        self.canvas.picked.connect(self._pick_at)
        self.canvas.stroke_ended.connect(self.stroke_ended)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.canvas)
        # The pane keeps whatever width it was dragged to. Without this
        # the canvas sizes itself to the selection and the splitter
        # follows, so the editing pane jumped about as you clicked from
        # an 8-wide glyph to a 166-wide sprite - the view moving on its
        # own while you are working in it.
        self.scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.scroll.setMinimumWidth(200)

        self.title = QLabel(_tr("Nothing selected"))
        self.clut_box = QComboBox()
        self.clut_box.setToolTip(
            _tr(
                "The palette used to show the selection. The menu words are one picture in four "
                "colours, and this selects which one you are viewing and editing."
            )
        )
        self.clut_box.currentIndexChanged.connect(self._palette_changed)
        self.swatches = _Swatches()
        self.swatches.picked.connect(self._set_index)

        # What the selected code means in the game's text. A translation
        # has to change the shape AND the meaning, and they have to
        # agree - see formats/text/translation.py, which owns the second
        # half and keeps it beside the disc.
        self.char_edit = QLineEdit()
        # Long enough for the longest possible text. A cell draws one character, but control codes
        # are shown by name, and {$TRIANGLE} has eleven characters.
        self.char_edit.setMaxLength(16)
        self.char_edit.setFixedWidth(120)
        self.char_edit.setToolTip(
            _tr(
                "The character of this code. Type a new one to reassign it. A Polish translation "
                "can use codes of symbols that the disc's text does not contain, for example for "
                "'a with ogonek'. {$XX} means that the cell has no letter and can only be used "
                "in text as this code. Clear the field to go back to that."
            )
        )
        self.char_edit.editingFinished.connect(self._rename)

        # A sprite is 30 to 166 texels wide against a glyph's 8, so one
        # fitted zoom cannot suit both - the digits arrive too small to
        # aim at unless the fit can be overridden.
        self.zoom_out = QPushButton("-")
        self.zoom_out.setFixedWidth(28)
        self.zoom_out.clicked.connect(lambda: self._zoom_by(-1))
        self.zoom_in = QPushButton("+")
        self.zoom_in.setFixedWidth(28)
        self.zoom_in.clicked.connect(lambda: self._zoom_by(1))
        self.zoom_fit = QPushButton(_tr("Fit"))
        self.zoom_fit.setFixedWidth(40)
        self.zoom_fit.clicked.connect(self._fit)
        self.zoom_label = QLabel("")
        self.zoom_label.setMinimumWidth(48)

        self.grid_check = QCheckBox(_tr("Show grid"))
        self.grid_check.setChecked(True)
        self.grid_check.setToolTip(
            _tr(
                "Show a grid of texels in the zoomed selection. Turn it off to see the shape "
                "without lines."
            )
        )
        self.grid_check.toggled.connect(self._toggle_grid)

        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #c8a04a;")

        self.show_button = QPushButton(_tr("Show"))
        self.show_button.setToolTip(
            _tr(
                "Hold to show the position of this palette on the page. The last 32 rows of the "
                "page are palettes, four per row."
            )
        )
        self.show_button.pressed.connect(lambda: self.show_clut.emit(True))
        self.show_button.released.connect(lambda: self.show_clut.emit(False))

        self.copy_button = QPushButton(_tr("Copy"))
        self.copy_button.setToolTip(
            _tr(
                "Copy the selected glyph, to paste it over another one. Useful for accented "
                "letters."
            )
        )
        self.copy_button.clicked.connect(self.copy_wanted)

        self.paste_button = QPushButton(_tr("Paste"))
        self.paste_button.setToolTip(
            _tr(
                "Paste the copied glyph into the selection, from its top-left corner. Anything "
                "outside the selection is cut off."
            )
        )
        self.paste_button.clicked.connect(self.paste_wanted)

        self.undo_button = QPushButton(_tr("Undo"))
        self.undo_button.setToolTip(_tr("Undo the last painted texel."))
        self.undo_button.clicked.connect(self.undo_wanted)

        self.reset_button = QPushButton(_tr("Reset"))
        self.reset_button.setToolTip(
            _tr(
                "Restore the selected glyph from the disc. Only affects the selection and can be "
                "undone."
            )
        )
        self.reset_button.clicked.connect(self.reset_wanted)

        self.save_button = QPushButton(_tr("Save"))
        self.save_button.setToolTip(
            _tr(
                "Write the page and the character table to the disc's files and load them again, "
                "so that the view shows the written data. The disc image still has to be saved "
                "separately."
            )
        )
        self.save_button.clicked.connect(self.save_wanted)

        head = QHBoxLayout()
        head.setContentsMargins(8, 4, 8, 0)
        self.palette_label = QLabel(_tr("Palette:"))
        self.letter_label = QLabel(_tr("Assigned letter:"))

        head.addWidget(self.palette_label)
        head.addWidget(self.clut_box, 1)
        head.addWidget(self.show_button)

        zoom_row = QHBoxLayout()
        zoom_row.setContentsMargins(8, 0, 8, 0)
        zoom_row.addWidget(QLabel(_tr("Zoom:")))
        zoom_row.addWidget(self.zoom_out)
        zoom_row.addWidget(self.zoom_in)
        zoom_row.addWidget(self.zoom_fit)
        zoom_row.addWidget(self.zoom_label)
        zoom_row.addWidget(self.grid_check)
        zoom_row.addStretch(1)
        # FontPageView adds Export and Import here, because they apply to the selection.
        self.zoom_row = zoom_row

        # The title and the assigned letter are next to the drawing tools.
        self.title.setContentsMargins(8, 0, 8, 0)

        name_row = QHBoxLayout()
        name_row.setContentsMargins(8, 0, 8, 0)
        name_row.addWidget(self.letter_label)
        name_row.addWidget(self.char_edit)
        name_row.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(8, 0, 8, 6)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.paste_button)
        buttons.addStretch(1)
        buttons.addWidget(self.undo_button)
        buttons.addWidget(self.reset_button)

        save_row = QHBoxLayout()
        save_row.setContentsMargins(8, 0, 8, 6)
        save_row.addStretch(1)
        save_row.addWidget(self.save_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(head)
        layout.addLayout(zoom_row)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.title)
        layout.addLayout(name_row)
        layout.addLayout(buttons)
        layout.addWidget(self.note)
        layout.addWidget(self.swatches)
        layout.addLayout(save_row)

    def set_palettes(self, cluts, current=None):
        """Fill the palette chooser."""
        self.cluts = list(cluts or ())
        self.clut_box.blockSignals(True)
        self.clut_box.clear()
        at = 0
        for i, (row, slot, _pal) in enumerate(self.cluts):
            if current is not None and (row, slot) == tuple(current):
                at = i
            self.clut_box.addItem(_tr('row {0} slot {1}').format(row, slot), (row, slot))
        self.clut_box.setCurrentIndex(at)
        self.clut_box.blockSignals(False)

    def _palette_changed(self, index):
        key = self.clut_box.itemData(index)
        if key is None:
            return
        for row, slot, pal in self.cluts:
            if (row, slot) == tuple(key):
                self.palette = pal
                self.swatches.set_palette(pal)
                self._redraw()
                break
        self.palette_chosen.emit(tuple(key))

    def show_selection(self, page, box, palette, title, code=None, char="", note="", deep=False, pieces=None):
        self.page, self.box, self.palette = page, box, palette
        # More than one piece means a word the page stores scattered -
        # see pieces_of(). It is shown, drawn on and exported as one
        # assembled strip.
        self.pieces = list(pieces or [])
        self.code = code
        self.deep = deep
        self._picture_mode(deep)
        self.title.setText(title)
        self.note.setStyleSheet("color: #c8a04a;")
        self.note.setText(note)
        self.swatches.set_palette(None if deep else palette)
        self.char_edit.blockSignals(True)
        self.char_edit.setText(char)
        # A control has no glyph, so the field is shown but disabled.
        self.char_edit.setEnabled(code is not None and code not in translation.CONTROL_CODES)
        self.char_edit.blockSignals(False)
        self._redraw()

    def _picture_mode(self, on):
        """Show only the controls for an 8bpp picture.

        The palette chooser, swatches, brush and assigned letter do not apply to it. Export and
        Import stay visible.
        """
        for widget in (
            self.palette_label,
            self.clut_box,
            self.show_button,
            self.swatches,
            self.letter_label,
            self.char_edit,
            self.copy_button,
            self.paste_button,
            self.grid_check,
        ):
            widget.setVisible(not on)

    def _rename(self):
        """Reassign what the selected code draws."""
        if self.code is not None:
            self.renamed.emit(self.code, self.char_edit.text())

    def warn(self, text):
        """Show an error for the typed character."""
        self.note.setText(text)
        self.note.setStyleSheet("color: #e06060;")

    def _set_index(self, index):
        self.index = index

    def _toggle_grid(self, on):
        self.canvas.show_grid = on
        self.canvas.update()

    def _zoom_by(self, direction):
        self.canvas.zoom_by(direction)
        self._fitted = False
        self.zoom_label.setText(zoom_label(self.canvas.zoom))

    def _fit(self):
        """Back to whatever fills the pane."""
        if self.box:
            _x, _y, width, height = self.box
            self.canvas.set_zoom(fit_zoom((width, height), self.scroll.viewport().size(), 24))
        self._fitted = True
        self.zoom_label.setText(zoom_label(self.canvas.zoom))

    def _redraw_assembled(self):
        """Draw the pieces where their placement puts them."""
        width, height = assembled_size(self.pieces)
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(0)
        for top, bottom, left, right, dx, dy in self.pieces:
            for row in range(bottom - top):
                line = self.page[top + row]
                for col in range(right - left):
                    entry = self.palette[line[left + col]] if self.palette else None
                    if entry and entry[3]:
                        image.setPixelColor(dx + col, dy + row, QColor(*entry))
        self.canvas.set_image(image)
        if self._fitted:
            self.canvas.set_zoom(fit_zoom((width, height), self.scroll.viewport().size(), 24))
        self.zoom_label.setText(zoom_label(self.canvas.zoom))

    def _page_at(self, col, row):
        """Where an assembled (col, row) lands in the page, or None.

        The exact inverse of the placement _redraw_assembled draws, so
        painting on the assembled word reaches the right texel of the
        right piece however scattered they are."""
        for top, bottom, left, right, dx, dy in self.pieces:
            if dx <= col < dx + (right - left) and dy <= row < dy + (bottom - top):
                return left + (col - dx), top + (row - dy)
        return None

    def _pick_at(self, col, row):
        """Take the palette index under the cursor as the brush."""
        if not self.page or not self.box or self.deep:
            return
        if len(self.pieces) > 1:
            where = self._page_at(col, row)
            if where is not None:
                self.index = self.page[where[1]][where[0]]
                self.swatches.index = self.index
                self.swatches.update()
            return
        x, y, width, height = self.box
        if not (0 <= col < width and 0 <= row < height):
            return
        self.index = self.page[y + row][x + col]
        self.swatches.index = self.index
        self.swatches.update()

    def _paint_at(self, col, row, erasing=False):
        """Put a palette index into one texel of the page."""
        if not self.page or not self.box or self.deep:
            return
        if len(self.pieces) > 1:
            where = self._page_at(col, row)
            if where is None:
                return
            px, py = where
            want = 0 if erasing else self.index
            if self.page[py][px] == want:
                return
            self.edited.emit(px, py, self.page[py][px])
            self.page[py][px] = want
            self._redraw()
            self.changed.emit()
            return
        x, y, width, height = self.box
        if not (0 <= col < width and 0 <= row < height):
            return
        want = 0 if erasing else self.index
        if self.page[y + row][x + col] == want:
            return
        self.edited.emit(x + col, y + row, self.page[y + row][x + col])
        self.page[y + row][x + col] = want
        self._redraw()
        self.changed.emit()

    def _redraw(self):
        if not self.page or not self.box:
            self.canvas.clear()
            return
        x, y, width, height = self.box
        if len(self.pieces) > 1:
            self._redraw_assembled()
            return
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(0)  # transparent; the canvas paints the ground
        if self.deep:
            # Two texels to a pixel, through the 256-entry palette.
            for row in range(height):
                line = self.page[y + row]
                for col in range(width):
                    at = x + col * 2
                    if at + 1 >= len(line):
                        break
                    value = line[at] | (line[at + 1] << 4)
                    entry = self.palette[value] if self.palette and value < len(self.palette) else None
                    if entry and entry[3]:
                        image.setPixelColor(col, row, QColor(*entry))
        else:
            for row in range(height):
                for col in range(width):
                    entry = self.palette[self.page[y + row][x + col]] if self.palette else None
                    if entry and entry[3]:
                        image.setPixelColor(col, row, QColor(*entry))
        self.canvas.set_image(image)
        if self._fitted:
            self.canvas.set_zoom(fit_zoom((width, height), self.scroll.viewport().size(), 24))
        self.zoom_label.setText(zoom_label(self.canvas.zoom))


# The canvas is in gui/widgets/pixel_canvas.py and is shared with the sprite editor. _DetailCanvas
# is its old name here.
_DetailCanvas = PaintCanvas


class _Swatches(QWidget):
    """The sixteen palette entries, to choose the brush colour.

    Index 0 is transparent and works as the eraser.
    """

    picked = pyqtSignal(int)

    SIZE = 22

    def __init__(self, parent=None):
        super().__init__(parent)
        self.palette = None
        self.index = 1
        self.setFixedHeight(self.SIZE + 8)
        self.setToolTip(
            _tr(
                "The colour of the brush. 0 is transparent, so the brush works as an eraser. "
                "Right-click the glyph to pick the colour under the cursor."
            )
        )

    def set_palette(self, palette):
        self.palette = palette
        self.update()

    def mousePressEvent(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        index = int(pos.x()) // self.SIZE
        if 0 <= index < 16:
            self.index = index
            self.picked.emit(index)
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        for i in range(16):
            x = i * self.SIZE + 4
            entry = self.palette[i] if self.palette else None
            if entry and entry[3]:
                painter.fillRect(x, 4, self.SIZE - 4, self.SIZE - 4, QColor(*entry))
            else:
                painter.fillRect(x, 4, self.SIZE - 4, self.SIZE - 4, QColor(40, 40, 44))
                painter.setPen(QPen(QColor(120, 120, 120), 1))
                painter.drawLine(x, 4, x + self.SIZE - 5, self.SIZE - 1)
            painter.setPen(
                QPen(
                    QColor(255, 255, 255) if i == self.index else QColor(90, 90, 90),
                    2 if i == self.index else 1,
                )
            )
            painter.drawRect(x, 4, self.SIZE - 4, self.SIZE - 4)
