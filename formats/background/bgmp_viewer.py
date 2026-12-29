"""BGMP viewer - the backgrounds of TOMBA2.DAT, drawn against the
area's own VRAM.

The background is on the right, the texture page it is cut from below
it. A background is nothing but an arrangement of that page's 16x16
cells (see formats/background/bgmp_parser.py), so the two views are wired
together: click a tile of the background to see which cell and palette
it came from, or click a cell of the page to light up every tile using
it.
"""
import os

from PIL.ImageQt import ImageQt
from PyQt6.QtCore import Qt, QRect, QSize, QTimer
from PyQt6.QtGui import QColor, QIcon, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from psx.vram import VRAMError
from gui.widgets import panel_title
from formats.background.bgmp_parser import BGMPError, PAGE_TILES, TILE, load_bgmp
from formats.background.bgmp_render import (
    BackgroundTextures, detect_page_y_offset, palette_swatch,
    render_background, render_page)
from gui.widgets.pixel_canvas import PixelCanvas, fit_zoom, zoom_label
from gui.i18n import tr as _tr

# Frames per second for the palette-cycling preview. The real rate is in
# the game's code, not the file - this is just slow enough to read.
CYCLE_FPS = 8

# A background is 576x1152 or so - it opens shrunk to fit, where the
# texture page is small enough to want magnifying instead.
BACKGROUND_MAX_FIT_ZOOM = 2
PAGE_MAX_FIT_ZOOM = 3

# Widget pixels per tile below which grids and outlines stop being
# either, and become fill.
GRID_MIN_STEP = 8

GRID_COLOR = QColor(255, 255, 255, 45)
SELECTION_COLOR = QColor(90, 170, 255, 230)
USAGE_COLOR = QColor(255, 220, 90, 200)
USAGE_FILL = QColor(255, 220, 90, 110)


class TileGridCanvas(PixelCanvas):
    """Shared behaviour of the two views: a 16-pixel tile grid, one
    selected tile, and any number of highlighted ones."""

    def __init__(self, zoom=1, parent=None):
        super().__init__(zoom=zoom, parent=parent)
        self.show_grid = True
        self.selected = None       # (col, row)
        self.highlights = []       # [(col, row), ...]

    def tile_at(self, x, y):
        return x // TILE, y // TILE

    def set_selected(self, cell):
        self.selected = cell
        self.update()

    def set_highlights(self, cells):
        self.highlights = list(cells)
        self.update()

    def _tile_rect(self, col, row):
        step = max(self.scaled(TILE), 1)
        return QRect(col * step, row * step, step, step)

    def paint_overlays(self, painter, area):
        if self.image is None:
            return
        step = max(self.scaled(TILE), 1)
        cols = self.image.width() // TILE
        rows = self.image.height() // TILE
        if self.show_grid and step >= GRID_MIN_STEP:
            # Any tighter than this and a grid is just a fill.
            painter.setPen(QPen(GRID_COLOR, 1))
            first_col = max(0, area.left() // step)
            last_col = min(cols, area.right() // step + 1)
            first_row = max(0, area.top() // step)
            last_row = min(rows, area.bottom() // step + 1)
            for c in range(first_col, last_col + 1):
                painter.drawLine(c * step, 0, c * step, rows * step)
            for r in range(first_row, last_row + 1):
                painter.drawLine(0, r * step, cols * step, r * step)
        if self.highlights:
            # Zoomed out, outlining every tile that uses a cell just
            # fills the area with mesh - wash them instead.
            outline = step >= GRID_MIN_STEP
            painter.setPen(QPen(USAGE_COLOR, 1) if outline else Qt.PenStyle.NoPen)
            painter.setBrush(Qt.BrushStyle.NoBrush if outline else USAGE_FILL)
            for col, row in self.highlights:
                rect = self._tile_rect(col, row)
                if rect.intersects(area):
                    painter.drawRect(rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.selected is not None:
            painter.setPen(QPen(SELECTION_COLOR, 2))
            painter.drawRect(self._tile_rect(*self.selected))


class BGMPViewer(QWidget):
    """Background browser: details and palettes on the left, the
    background and its source texture page on the right."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bgmp_data = None
        self.textures = None
        self.vram_bytes = None
        self.page_palette = 0
        self._background_image = None
        self._page_image = None
        self._source = ("", 0, 0, None)   # dat path, dat_start, offset, chunk
        self._file_key = None
        self._fitted = {}                 # view -> the file its zoom was fitted to
        self._vram_note = None
        self.page_y_offset = 0
        self.phase = 0
        self._frames = []                 # cached QImages, one per cycle phase
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._next_phase)

        self.background_canvas = TileGridCanvas()
        self.background_canvas.clicked.connect(self._on_background_clicked)
        self.background_scroll = _scroll_for(self.background_canvas)

        self.page_canvas = TileGridCanvas()
        self.page_canvas.clicked.connect(self._on_page_clicked)
        self.page_scroll = _scroll_for(self.page_canvas)

        self.details_table = QTableWidget(0, 2)
        self.details_table.setHorizontalHeaderLabels([_tr("Field"), _tr("Value")])
        _prepare_table(self.details_table)

        self.palette_table = QTableWidget(0, 4)
        self.palette_table.setHorizontalHeaderLabels(["#", _tr("Colours"), _tr("Tiles"), _tr("Cycle")])
        _prepare_table(self.palette_table)
        self.palette_table.itemSelectionChanged.connect(self._on_palette_row_changed)

        self.page_title = panel_title.make_panel_title(_tr("Source texture page"))
        self.info_label = panel_title.make_info_label(_tr("No BGMP loaded"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(self._build_toolbar())

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        left_layout.addWidget(panel_title.make_panel_title(_tr("Header")))
        left_layout.addWidget(self.details_table)
        left_layout.addWidget(panel_title.make_panel_title(_tr("Palettes used")))
        left_layout.addWidget(self.palette_table)
        # Both tables size their columns to their contents, and the
        # palette swatches are wide - without a cap the details pane
        # would push the whole viewer wider than the window.
        left.setMaximumWidth(420)

        right = QSplitter(Qt.Orientation.Vertical, self)
        right.addWidget(_titled(self, _tr("Background"), self.background_scroll))
        right.addWidget(_titled(self, self.page_title, self.page_scroll))
        right.setStretchFactor(0, 1)
        right.setStretchFactor(1, 0)
        right.setSizes([520, 300])

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 900])
        layout.addWidget(splitter, stretch=1)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(10, 4, 10, 4)
        bottom.addWidget(self.info_label)
        layout.addLayout(bottom)

    def _build_toolbar(self):
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 5, 10, 5)
        bar.setAlignment(Qt.AlignmentFlag.AlignLeft)

        zoom_out = QPushButton(_tr("Zoom Out"))
        zoom_in = QPushButton(_tr("Zoom In"))
        zoom_reset = QPushButton("1:1")
        for button in (zoom_out, zoom_in, zoom_reset):
            button.setToolTip(_tr("Zooms the background. Ctrl+wheel zooms whichever "
                              "view is under the pointer."))
        zoom_out.clicked.connect(lambda: self._zoom_by(-1))
        zoom_in.clicked.connect(lambda: self._zoom_by(1))
        zoom_reset.clicked.connect(lambda: self._set_zoom(1))
        self.zoom_label = QLabel("1x")

        self.grid_check = QCheckBox(_tr("Tile grid"))
        self.grid_check.setChecked(True)
        self.grid_check.toggled.connect(self._on_grid_toggled)

        self.offset_spin = QSpinBox()
        self.offset_spin.setRange(0, TILE - 1)
        self.offset_spin.setPrefix(_tr("Page Y "))
        self.offset_spin.setToolTip(
            _tr("How far down the texture page this background's tile grid "
            "starts. Nothing in the file says - it's detected from the "
            "artwork, and every background but AREA_04's wants 0."))
        self.offset_spin.valueChanged.connect(self._on_offset_changed)

        self.cycle_check = QCheckBox(_tr("Cycle palettes"))
        self.cycle_check.setToolTip(
            _tr("Rotate the palettes whose colours form a closed ring - what "
            "makes the water glitter. The ring is in the data; the speed "
            "and direction are a reconstruction."))
        self.cycle_check.toggled.connect(self._on_cycle_toggled)

        self.alpha_check = QCheckBox(_tr("Colour 0 transparent"))
        self.alpha_check.setToolTip(
            _tr("Backgrounds are drawn opaque, so the PSX's transparent colour "
            "shows as black. Tick this to punch it out instead, which is how "
            "to see which tiles are empty."))
        self.alpha_check.toggled.connect(self._on_alpha_toggled)

        export_btn = QPushButton(_tr("Export PNG"))
        export_btn.setToolTip(_tr("Save the assembled background as a PNG"))
        export_btn.clicked.connect(self.export_png)

        export_page_btn = QPushButton(_tr("Export page"))
        export_page_btn.setToolTip(_tr("Save the source texture page, as coloured "
                                   "by the palette shown below"))
        export_page_btn.clicked.connect(self.export_page_png)

        for w in (zoom_out, zoom_in, zoom_reset, self.zoom_label,
                  self.offset_spin, self.grid_check, self.cycle_check,
                  self.alpha_check, export_btn, export_page_btn):
            bar.addWidget(w)
        return bar

    # --- loading ---

    def load_bgmp_data(self, dat_file_path, dat_start, offset, size,
                       chunk_index=None, vram_bytes=None):
        """Parse and draw one BGMP blob.

        `vram_bytes` is the area's decompressed VRAM (see
        psx.vram_viewer.decode_vram_bytes), which holds both the tiles
        and their palettes. Without it the map still parses and lays
        out - each tile is drawn as a flat block in its palette's
        colour, since the file itself carries no pixels at all."""
        try:
            self.bgmp_data = load_bgmp(dat_file_path, dat_start, offset, size)
        except (BGMPError, OSError) as e:
            self._clear(_tr('Not readable as BGMP: {0}').format(e))
            return False

        self._source = (dat_file_path, dat_start, offset, chunk_index)
        self._file_key = (dat_file_path, dat_start, offset)
        self.vram_bytes = vram_bytes
        self.textures = None
        self._vram_note = _tr("no VRAM for this area - showing the tile map only")
        if vram_bytes is not None:
            try:
                self.textures = BackgroundTextures(
                    vram_bytes, transparent_zero=self.alpha_check.isChecked())
                self._vram_note = None
            except VRAMError as e:
                self._vram_note = str(e)

        self._stop_cycling()
        self.cycle_check.blockSignals(True)
        self.cycle_check.setChecked(False)   # cleared here, restarted below
        self.cycle_check.blockSignals(False)
        self.page_y_offset = detect_page_y_offset(self.bgmp_data, self.textures)
        self.offset_spin.blockSignals(True)
        self.offset_spin.setValue(self.page_y_offset)
        self.offset_spin.blockSignals(False)

        used = self.bgmp_data.palettes_used
        self.page_palette = used[0] if used else 0
        self.cycle_check.setEnabled(bool(self._cycling_palettes()))
        self.background_canvas.set_selected(None)
        self.background_canvas.set_highlights(())
        self.page_canvas.set_selected(None)
        self._populate_details()
        self._populate_palettes()
        self._redraw()
        self._update_info()
        # Backgrounds that glitter do it on their own. Started last,
        # after the views exist: _on_cycle_toggled renders every phase
        # of the background up front.
        if self.cycle_check.isEnabled():
            self.cycle_check.setChecked(True)
        return True

    def _clear(self, message):
        self.bgmp_data = None
        self.textures = None
        self._background_image = None
        self._page_image = None
        self.details_table.setRowCount(0)
        self.palette_table.setRowCount(0)
        self.background_canvas.clear()
        self.page_canvas.clear()
        panel_title.set_info(self.info_label, message)

    def _update_info(self, extra=None):
        if not self.bgmp_data:
            return
        bgmp = self.bgmp_data
        _, dat_start, offset, chunk = self._source
        width, height = bgmp.pixel_size
        parts = [
            _tr('{0}x{1} tiles ({2}x{3} px)').format(bgmp.width, bgmp.height, width, height),
            _tr('page {0}').format(bgmp.texpage),
            _tr('CLUT 0x{0:04X} at ({1},{2}), {3} of {4} palettes used').format(bgmp.clut, bgmp.clut_x, bgmp.clut_y, len(bgmp.palettes_used), bgmp.palettes_fit),
            _tr('blob 0x{0:X} @ 0x{1:08X}').format(bgmp.size, dat_start + offset),
        ]
        if chunk is not None:
            parts.append(f"AREA_{chunk:02X}")
        if self._vram_note:
            parts.append(self._vram_note)
        if self.page_y_offset:
            parts.append(_tr('tile grid starts {0}px down the page').format(self.page_y_offset))
        cycling = self._cycling_palettes()
        if cycling:
            parts.append(_tr("palette{} {} cycle{}").format(
                "s" if len(cycling) > 1 else "",
                ",".join(str(i) for i in cycling),
                "" if len(cycling) > 1 else "s"))
        blank = self._blank_palettes()
        if blank:
            parts.append(
                _tr("palette{0} {1} not in this area's VRAM - those tiles draw black").format('s' if len(blank) > 1 else '', ','.join(str(i) for i in blank)))
        if bgmp.slack:
            parts.append(_tr('{0} bytes of slack after the map').format(bgmp.slack))
        if not bgmp.clut_echo_agrees:
            parts.append(_tr("header's CLUT x/y disagree with its CLUT word"))
        if extra:
            parts.insert(0, extra)
        panel_title.set_info(self.info_label, "  |  ".join(parts))

    def _cycling_palettes(self):
        """Palettes the map uses whose colours form a closed ring."""
        if not self.bgmp_data or self.textures is None:
            return []
        return [i for i in self.bgmp_data.palettes_used
                if self.textures.cycle(self.bgmp_data, i)]

    def _blank_palettes(self):
        """Palettes the map uses that this area's VRAM never filled in."""
        if not self.bgmp_data or self.textures is None:
            return []
        return [i for i in self.bgmp_data.palettes_used
                if self.textures.is_blank_palette(self.bgmp_data, i)]

    # --- tables ---

    def _populate_details(self):
        bgmp = self.bgmp_data
        rows = [
            (_tr("Texture page"), f"{bgmp.texpage} (0x{bgmp.texpage:X})"),
            (_tr("Page origin"), _tr("byte {}, row {}").format(*bgmp.page_origin)),
            ("CLUT", f"0x{bgmp.clut:04X}"),
            ("CLUT x, y", f"{bgmp.clut_x}, {bgmp.clut_y}"),
            (_tr("Palettes below it"), str(bgmp.palettes_fit)),
            (_tr("Page Y offset"), _tr('{0} px (detected)').format(self.page_y_offset)),
            (_tr("Map"), _tr('{0} x {1} tiles').format(bgmp.width, bgmp.height)),
            (_tr("Pixels"), "{} x {}".format(*bgmp.pixel_size)),
            (_tr("Map bytes"), f"0x{bgmp.map_size:X}"),
            (_tr("Trailer"), " ".join(f"0x{v:04X}" for v in bgmp.trailer) or "-"),
            (_tr("Slack"), _tr('{0} bytes').format(bgmp.slack)),
            ("unk1, unk2", f"0x{bgmp.unk1:X}, 0x{bgmp.unk2:X}"),
            ("unk3, unk4", f"0x{bgmp.unk3:X}, 0x{bgmp.unk4:X}"),
        ]
        self.details_table.setRowCount(len(rows))
        for row, (field, value) in enumerate(rows):
            self.details_table.setItem(row, 0, QTableWidgetItem(field))
            self.details_table.setItem(row, 1, QTableWidgetItem(value))

    def _populate_palettes(self):
        table = self.palette_table
        table.blockSignals(True)
        bgmp = self.bgmp_data
        counts = {}
        for tile in bgmp.tiles:
            counts[tile.palette] = counts.get(tile.palette, 0) + 1
        used = bgmp.palettes_used
        table.setRowCount(len(used))
        for row, index in enumerate(used):
            number = QTableWidgetItem(str(index))
            number.setData(Qt.ItemDataRole.UserRole, index)
            table.setItem(row, 0, number)
            swatch = QTableWidgetItem()
            swatch.setIcon(QIcon(_to_pixmap(
                palette_swatch(bgmp, self.textures, index))))
            table.setItem(row, 1, swatch)
            table.setItem(row, 2, QTableWidgetItem(str(counts.get(index, 0))))
            cycle = self.textures.cycle(bgmp, index) if self.textures else None
            table.setItem(row, 3, QTableWidgetItem(
                f"{cycle[0]}-{cycle[0] + cycle[1] - 1}" if cycle else "-"))
        table.setIconSize(QSize(16 * 12, 12))
        table.resizeColumnsToContents()
        table.blockSignals(False)
        if used:
            # Keep whichever palette the page view is on - this also
            # runs when the swatches are rebuilt for the alpha toggle,
            # which shouldn't throw the selection back to the top.
            self._select_palette_row(self.page_palette if self.page_palette in used
                                     else used[0])

    def _on_palette_row_changed(self):
        rows = self.palette_table.selectionModel().selectedRows()
        if not rows or not self.bgmp_data:
            return
        index = self.palette_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        if index is None or index == self.page_palette:
            return
        self.page_palette = index
        self._draw_page()

    # --- drawing ---

    def _redraw(self):
        if not self.bgmp_data:
            return
        self._frames = []
        self._background_image = render_background(
            self.bgmp_data, self.textures, self.page_y_offset, self.phase)
        self.background_canvas.set_image(_to_qimage(self._background_image))
        self._fit("background", self._background_image.size,
                  self.background_scroll, self.background_canvas,
                  BACKGROUND_MAX_FIT_ZOOM)
        self._draw_page()

    def _draw_page(self):
        if not self.bgmp_data:
            return
        self._page_image = render_page(self.bgmp_data, self.textures,
                                       self.page_palette, self.page_y_offset,
                                       self.phase)
        self.page_canvas.set_image(_to_qimage(self._page_image))
        self._fit("page", self._page_image.size, self.page_scroll,
                  self.page_canvas, PAGE_MAX_FIT_ZOOM)
        offset = (_tr(', rolled up {0}px to the tile grid').format(self.page_y_offset)
                  if self.page_y_offset else "")
        self.page_title.setText(
            _tr('Source texture page {0}, palette {1}{2}').format(self.bgmp_data.texpage, self.page_palette, offset))

    # --- palette cycling ---

    def _on_cycle_toggled(self, checked):
        if not checked or not self.bgmp_data or self.textures is None:
            self._stop_cycling()
            self._redraw()
            return
        # Every phase is rendered once up front and then flipped
        # between - re-rendering a 640x1152 background per tick would
        # not keep up.
        length = self.textures.cycle_length(self.bgmp_data,
                                            self.bgmp_data.palettes_used)
        if length < 2:
            self.cycle_check.setChecked(False)
            return
        self._frames = [
            _to_qimage(render_background(self.bgmp_data, self.textures,
                                         self.page_y_offset, phase))
            for phase in range(length)
        ]
        self._timer.start(max(1000 // CYCLE_FPS, 1))
        self._update_info(_tr('cycling {0} phases of palette(s) {1}').format(len(self._frames), ','.join(str(p) for p in self._cycling_palettes())))

    def _stop_cycling(self):
        self._timer.stop()
        self._frames = []
        self.phase = 0

    def _next_phase(self):
        if not self._frames:
            self._timer.stop()
            return
        self.phase = (self.phase + 1) % len(self._frames)
        self.background_canvas.set_image(self._frames[self.phase])

    def _fit(self, view, image_size, scroll, canvas, max_zoom):
        """Fit a view the first time this file reaches it, then leave
        the zoom where the user put it - switching palettes redraws the
        page view, and shouldn't move it."""
        if self._fitted.get(view) == self._file_key:
            return
        self._fitted[view] = self._file_key
        canvas.set_zoom(fit_zoom(image_size, scroll.viewport().size(), max_zoom))
        if view == "background":
            self.zoom_label.setText(zoom_label(canvas.zoom))

    # --- interaction ---

    def _on_background_clicked(self, x, y):
        if not self.bgmp_data:
            return
        col, row = self.background_canvas.tile_at(x, y)
        tile = self.bgmp_data.tile_at(col, row)
        if tile is None:
            return
        self.background_canvas.set_selected((col, row))
        self.background_canvas.set_highlights(())
        self.page_canvas.set_selected((tile.raw & 0x0F, (tile.raw & 0xF0) >> 4))
        if tile.palette != self.page_palette:
            self._select_palette_row(tile.palette)
        self._update_info(
            _tr('tile ({0},{1}) = 0x{2:04X}: page cell {3} at ({4},{5}), palette {6}').format(col, row, tile.raw, tile.cell, tile.page_x, tile.page_y, tile.palette))

    def select_tile(self, col, row):
        """Pick a tile of the map as a click on it does, and bring it into view."""
        self._on_background_clicked(col * TILE, row * TILE)
        area = self.background_canvas._tile_rect(col, row).center()
        self.background_scroll.ensureVisible(area.x(), area.y(), 100, 100)

    def _on_page_clicked(self, x, y):
        if not self.bgmp_data:
            return
        col, row = self.page_canvas.tile_at(x, y)
        cell = row * PAGE_TILES + col
        users = self.bgmp_data.tiles_using(cell)
        self.page_canvas.set_selected((col, row))
        self.background_canvas.set_selected(None)
        self.background_canvas.set_highlights([(t.col, t.row) for t in users])
        self._update_info(
            _tr('page cell {0} at ({1},{2}): used by {3} tile(s)').format(cell, col * TILE, row * TILE, len(users)))

    def _select_palette_row(self, palette):
        for row in range(self.palette_table.rowCount()):
            if self.palette_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == palette:
                self.palette_table.selectRow(row)
                return

    # --- toolbar ---

    def _on_offset_changed(self, value):
        self.page_y_offset = value
        was_cycling = self.cycle_check.isChecked()
        self._stop_cycling()
        self._redraw()
        if was_cycling:
            self._on_cycle_toggled(True)

    def _on_grid_toggled(self, checked):
        for canvas in (self.background_canvas, self.page_canvas):
            canvas.show_grid = checked
            canvas.update()

    def _on_alpha_toggled(self, checked):
        if self.vram_bytes is None or not self.bgmp_data:
            return
        try:
            self.textures = BackgroundTextures(self.vram_bytes, transparent_zero=checked)
        except VRAMError:
            return
        was_cycling = self.cycle_check.isChecked()
        self._stop_cycling()
        self._populate_palettes()
        self._redraw()
        if was_cycling:
            self._on_cycle_toggled(True)

    def _zoom_by(self, direction):
        self.background_canvas.zoom_by(direction)
        self.zoom_label.setText(zoom_label(self.background_canvas.zoom))

    def _set_zoom(self, zoom):
        self.background_canvas.set_zoom(zoom)
        self.zoom_label.setText(zoom_label(self.background_canvas.zoom))

    def export_png(self):
        self._export(self._background_image, "background")

    def export_page_png(self):
        self._export(self._page_image, f"page{self.page_palette:02d}")

    def _export(self, image, suffix):
        if image is None:
            return
        _, dat_start, offset, chunk = self._source
        area = f"AREA_{chunk:02X}_" if chunk is not None else ""
        default = f"{area}BGMP_{dat_start + offset:08X}_{suffix}.png"
        path, _unused = QFileDialog.getSaveFileName(
            self, _tr("Save as PNG"), default, "PNG Image (*.png)")
        if not path:
            return
        try:
            image.save(path)
        except OSError as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write {0}:\n\n{1}").format(path, e))
            return
        panel_title.set_info(self.info_label, _tr('Wrote {0}').format(os.path.basename(path)))


def _scroll_for(canvas):
    area = QScrollArea()
    area.setWidgetResizable(False)
    area.setAlignment(Qt.AlignmentFlag.AlignCenter)
    area.setWidget(canvas)
    return area


def _titled(parent, title, widget):
    panel = QWidget(parent)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(panel_title.make_panel_title(title) if isinstance(title, str) else title)
    layout.addWidget(widget)
    return panel


def _prepare_table(table):
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)


def _to_qimage(pil_image):
    """PIL RGBA -> QImage, copied so it survives the PIL image (and the
    buffer ImageQt wraps) being garbage collected."""
    return ImageQt(pil_image).copy()


def _to_pixmap(pil_image):
    return QPixmap.fromImage(_to_qimage(pil_image))
