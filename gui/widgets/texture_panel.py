"""What one polygon is drawn with: its palette, its page, its UVs.

Lifted out of formats/geometry/mdat_panel.py so the SMST view can have it too.
The two formats are the same packets reached different ways (see
formats/models/smst_parser.py's header) and gui/widgets/polygon_pick.py already picks
either of them the same way, so there was no reason the thing that shows
what got picked should exist only on one side.

It needs a viewer that carries VRAM and the animation tables - which
both the MDAT and SMST viewers do, through formats/animation/clut_animation.py - and a
polygon record from either parser. Nothing else about the format
reaches in here.
"""
from math import gcd

import numpy as np
from PIL import Image
from PyQt6.QtCore import QEvent, QRect, Qt, QTimer
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout,
)

from psx import vram as psx_vram
from game import texture_window
from formats.animation import uv_anim
from formats.animation.clut_animation import TICK_HZ, UV_TICKS_PER_FRAME
from gui.widgets.pixel_canvas import PixelCanvas
from gui.widgets.zoom_buttons import ZoomButtons
from gui.i18n import tr as _tr

UV_OUTLINE = QColor(255, 235, 40)
UV_SHADOW = QColor(0, 0, 0, 160)

PAGE = psx_vram.UV_WRAP

# How often the preview looks at the viewer's tick to see whether the
# animation has moved on. Polled rather than driven, so the preview
# follows the Animate button instead of running a clock of its own.
PREVIEW_POLL_MS = 50

# A polygon's patch of texture is often only a few dozen texels across,
# so a GIF of it is blown up to be worth looking at.
GIF_SCALE = 4

# However long an animation's loop is, a GIF of it stops here.
MAX_GIF_FRAMES = 240
CELL = texture_window.CELL


class UVCanvas(PixelCanvas):
    """A texture page with one polygon's UVs drawn over it."""

    def __init__(self, parent=None):
        super().__init__(zoom=1, parent=parent)
        self.rings = ()

    @property
    def ring(self):
        return self.rings[0] if self.rings else ()

    def set_ring(self, ring):
        self.set_rings([ring])

    def set_rings(self, rings):
        """Several outlines at once - a sprite is a few pieces of one page."""
        self.rings = tuple(tuple(outline(r)) for r in rings if len(r) >= 2)
        self.update()

    def paint_overlays(self, painter, area):
        for ring in self.rings:
            points = [(self.scaled(u) + self.scaled(1) // 2,
                       self.scaled(v) + self.scaled(1) // 2) for u, v in ring]
            for width, color in ((3, UV_SHADOW), (1, UV_OUTLINE)):
                painter.setPen(QPen(color, width))
                for i, (x, y) in enumerate(points):
                    nx, ny = points[(i + 1) % len(points)]
                    painter.drawLine(x, y, nx, ny)


def outline(ring):
    """`ring` going round its face: a PlayStation quad lists its corners in a Z, which draws an hourglass."""
    ring = [tuple(p) for p in ring]
    if len(ring) != 4:
        return ring

    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def cross(p, q, r, s):
        return side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0

    a, b, c, d = ring
    if cross(b, c, d, a):
        return [a, b, d, c]
    if cross(a, b, c, d):
        return [a, c, b, d]
    return ring


def swatch(palette, height):
    """The 16 colours as one strip."""
    cell = 16
    pixmap = QPixmap(cell * 16, max(height, 8))
    pixmap.fill(QColor(0, 0, 0))
    painter = QPainter(pixmap)
    for i, color in enumerate(palette):
        painter.fillRect(QRect(i * cell, 0, cell, pixmap.height()),
                         QColor(color[0], color[1], color[2]))
    painter.end()
    return pixmap


class TexturePanel(QGroupBox):
    """The palette strip, the texture page with the UVs ringed on it, and
    the two exports.

    `stem` is asked for a filename for the polygon being shown; the
    formats name a polygon differently and that is the only thing about
    them this needs to know."""

    def __init__(self, viewer, stem=None, parent=None, compact=False):
        super().__init__(_tr("Texture"), parent)
        self.viewer = viewer
        self._stem_for = stem or (lambda p: f"page{p['page']}_clut{p['clut']:06X}")
        self._preview = None
        self._preview_frames = None
        self._picture_key = None
        self._fit_mode = True
        self._fitting = False
        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._poll_animation)

        self.clut_strip = QLabel(self)
        self.clut_strip.setFixedHeight(18)

        self.uv_canvas = UVCanvas(self)
        self._page_scroll = QScrollArea(self)
        self._page_scroll.setWidgetResizable(False)
        self._page_scroll.setWidget(self.uv_canvas)
        self._page_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._page_scroll.setMinimumHeight(60 if compact else 120)
        self._page_scroll.viewport().installEventFilter(self)
        self.uv_canvas.user_zoomed.connect(self._manual_zoom)
        self.zoom_buttons = ZoomButtons(self if compact else self._page_scroll.viewport(),
            lambda: self.step_zoom(1), lambda: self.step_zoom(-1), self.fit_view, floating=not compact)

        self.png_button = QPushButton(_tr("Save PNG..."), self)
        self.png_button.setToolTip(
            _tr("Write this polygon's texture page out as it is coloured here "
            "- 256x256, with its palette applied."))
        self.png_button.clicked.connect(self._save_png)
        self.gif_button = QPushButton(_tr("Save GIF..."), self)
        self.gif_button.setToolTip(
            _tr("Write the polygon's texture out as an animated GIF, one frame "
            "per step of whatever animates it - the palette being swapped, "
            "the UVs stepping across the page, or the whole 64x64 cell an "
            "area's cell drawer steps and scrolls it through."))
        self.gif_button.clicked.connect(self._save_gif)
        # compact: a short, wide slot - the buttons go beside the page
        buttons = QVBoxLayout() if compact else QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        if compact:
            buttons.addWidget(self.zoom_buttons)
        buttons.addWidget(self.png_button)
        buttons.addWidget(self.gif_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        if compact:
            buttons.addStretch(1)
            self.clut_strip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            page = QVBoxLayout()
            page.addWidget(self.clut_strip)
            page.addWidget(self._page_scroll, 1)
            row = QHBoxLayout()
            row.addLayout(page, 1)
            row.addLayout(buttons)
            layout.addLayout(row)
        else:
            layout.addWidget(self.clut_strip)
            layout.addWidget(self._page_scroll, 1)
            layout.addLayout(buttons)

    # --- what is being shown -------------------------------------------

    def _manual_zoom(self, *_):
        self._fit_mode = False
        self._scrollbars(True)

    def _scrollbars(self, enabled):
        policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded if enabled else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self._page_scroll.setHorizontalScrollBarPolicy(policy)
        self._page_scroll.setVerticalScrollBarPolicy(policy)

    def step_zoom(self, direction):
        self._manual_zoom()
        self.uv_canvas.zoom_by(direction)

    def fit_view(self):
        self._fit_mode = True
        if self._fitting or self.uv_canvas.image is None:
            return
        self._fitting = True
        try:
            self._scrollbars(False)
            room = self._page_scroll.viewport().size()
            image = self.uv_canvas.image
            self.uv_canvas.set_zoom(min(max(1, room.width() - 4) / image.width(),
                                        max(1, room.height() - 4) / image.height()), exact=True)
            self._page_scroll.horizontalScrollBar().setValue(0)
            self._page_scroll.verticalScrollBar().setValue(0)
        finally:
            self._fitting = False

    def eventFilter(self, watched, event):
        if (hasattr(self, '_page_scroll') and watched is self._page_scroll.viewport()
                and event.type() in (QEvent.Type.Resize, QEvent.Type.Show) and self._fit_mode):
            self.fit_view()
        return super().eventFilter(watched, event)

    def show_polygon(self, polygon):
        """Show one polygon's texture, or nothing when given None."""
        self._preview = polygon
        self._preview_frames = None
        self._picture_key = None
        vram = getattr(self.viewer, "vram_raw_bytes", None)
        usable = (polygon is not None and vram
                  and len(vram) >= psx_vram.VRAM_SIZE)
        self.png_button.setEnabled(bool(usable))
        self.gif_button.setEnabled(bool(usable)
                                   and (any(self._animations(polygon))
                                        or self._window_rule(polygon) is not None
                                        or self._stepped(polygon)))
        if not usable:
            self._preview_timer.stop()
            self.clut_strip.clear()
            self.uv_canvas.clear()
            self.uv_canvas.set_ring(())
            return
        self._draw_preview(fit=True)
        if self.gif_button.isEnabled():
            self._preview_timer.start(PREVIEW_POLL_MS)
        else:
            self._preview_timer.stop()

    @staticmethod
    def _stepped(polygon):
        """Whether a record plays through several pictures - a sprite's frames
        (gui/level/sprite_uv.py) - rather than being one polygon."""
        return bool(polygon) and len(polygon.get("steps") or ()) > 1

    def _resolve(self, polygon, tick=None):
        """The polygon showing now: a stepped record's current step, else itself."""
        steps = polygon.get("steps") if polygon else None
        if not steps:
            return polygon
        tick = getattr(self.viewer, "_sprite_tick", 0) if tick is None else tick
        total = sum(max(t, 1) for _p, t in steps)
        tick = tick % total if polygon.get("loops") else min(tick, total - 1)
        for sub, ticks in steps:
            tick -= max(ticks, 1)
            if tick < 0:
                return sub
        return steps[-1][0]

    def _animations(self, polygon):
        """(palette animation, UV animation) for a polygon, either None."""
        if polygon is None:
            return None, None
        clut = polygon["clut"]
        return (getattr(self.viewer, "clut_animations", {}).get(clut),
                getattr(self.viewer, "uv_animations", {}).get(clut))

    def _window_rule(self, polygon):
        """The texture-window rule (game/texture_window.py) the
        polygon's face flags put it under, or None."""
        if polygon is None:
            return None
        flags = ((getattr(self.viewer, "model_data", None) or {}).get("face_flags") or ())
        face = polygon.get("first_face")
        value = flags[face] if face is not None and face < len(flags) else 0
        for rule in getattr(self.viewer, "window_rules", ()) or ():
            if not value & rule.flag or (rule.skip and value & rule.skip == rule.skip):
                continue
            if value & texture_window.MODEL and not rule.models:
                continue
            return rule
        return None

    def _frame_state(self, polygon, tick):
        """(palette frame, UV frame) at `tick`, either None."""
        palette, uv = self._animations(polygon)
        return (palette.frame_at(tick) if palette else None,
                (tick // (uv.ticks or UV_TICKS_PER_FRAME)) % len(uv) if uv else None)

    def _palette_at(self, polygon, frame):
        """The 16 colours the polygon draws with on that frame."""
        animation, _uv = self._animations(polygon)
        if animation is not None and frame is not None:
            return psx_vram.read_palette(animation.frames[frame], 0, 16,
                                         transparent_zero=False)
        return psx_vram.read_palette(self.viewer.vram_raw_bytes,
                                     polygon["clut"], 16,
                                     transparent_zero=False)

    def _uv_offset(self, polygon, frame):
        _palette, uv = self._animations(polygon)
        return (uv.offset_at(frame)
                if uv is not None and frame is not None else (0, 0))

    def _page_rgb(self, polygon, palette_frame):
        texels = uv_anim.page_texels(self.viewer.vram_raw_bytes,
                                     polygon["page"])
        lut = np.array([c[:3] for c in self._palette_at(polygon, palette_frame)],
                       dtype=np.uint8)
        return lut[texels]

    def _poll_animation(self):
        self._draw_preview()

    def _draw_preview(self, fit=False):
        polygon = self._resolve(self._preview)
        if polygon is None:
            return
        state = self._frame_state(polygon,
                                  getattr(self.viewer, "anim_tick", 0))
        key = (state, id(polygon))
        if not fit and key == self._preview_frames:
            return
        self._preview_frames = key
        palette_frame, uv_frame = state

        # Rebuilding the page image resizes the canvas and jolts the scroll area, so
        # when only the outline has moved (a sprite's next frame) leave it alone.
        picture = (psx_vram.page_origin(polygon["page"]), polygon["clut"], palette_frame)
        if fit or picture != self._picture_key:
            self._picture_key = picture
            self.clut_strip.setPixmap(
                swatch(self._palette_at(polygon, palette_frame),
                       self.clut_strip.height()))
            rgb = self._page_rgb(polygon, palette_frame)
            # QImage doesn't own the buffer it is handed, so copy it.
            self.uv_canvas.set_image(QImage(rgb.tobytes(), PAGE, PAGE, PAGE * 3,
                                            QImage.Format.Format_RGB888).copy())
        if self._fit_mode:
            self.fit_view()
        du, dv = self._uv_offset(polygon, uv_frame)
        self.uv_canvas.set_rings(
            [((u + du) % PAGE, (v + dv) % PAGE) for u, v in ring]
            for ring in (polygon.get("rings") or [polygon["texels"]]))

    # --- export ---------------------------------------------------------

    def _save_png(self):
        polygon = self._resolve(self._preview)
        if polygon is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save texture page"), self._stem_for(polygon) + ".png",
            "PNG image (*.png)")
        if not path:
            return
        rgb = self._page_rgb(polygon, self._frame_state(
            polygon, getattr(self.viewer, "anim_tick", 0))[0])
        Image.fromarray(rgb, "RGB").save(path)
        print(f"wrote {path}")

    def _save_gif(self):
        polygon = self._preview
        if polygon is None:
            return
        frames = self._gif_frames(polygon)
        if not frames:
            QMessageBox.information(self, _tr("Nothing to animate"),
                                    _tr("This polygon's texture doesn't animate."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save animated texture"), self._stem_for(polygon) + ".gif",
            "GIF image (*.gif)")
        if not path:
            return
        images = [image for image, _ms in frames]
        try:
            images[0].save(path, save_all=True, append_images=images[1:],
                           duration=[ms for _image, ms in frames], loop=0)
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"),
                                 _tr("Couldn't write it:\n\n{0}").format(e))
            return
        QMessageBox.information(
            self, _tr("Exported"),
            _tr('Wrote {0} frame(s) of {1}x{2} texels.').format(len(images), images[0].width // GIF_SCALE, images[0].height // GIF_SCALE))

    def _gif_frames(self, polygon):
        """[(image, milliseconds), ...] over one loop of whatever animates
        this polygon - the palette, the UVs, or both.

        The crop is the polygon's own UV box rather than the whole page:
        what animates is the patch this face takes, and a page around it
        that never changes is just margin."""
        if self._stepped(polygon):
            return self._step_frames(polygon)
        palette_animation, uv_animation = self._animations(polygon)
        rule = self._window_rule(polygon)
        if rule is not None:
            return self._cell_frames(polygon, rule, palette_animation)
        if palette_animation is None and uv_animation is None:
            return []
        palette_period = (palette_animation.loop_ticks
                          if palette_animation else 1)
        uv_period = ((len(uv_animation) * UV_TICKS_PER_FRAME)
                     if uv_animation else 1)
        period = palette_period * uv_period // gcd(palette_period, uv_period)

        us = [u for u, _v in polygon["texels"]]
        vs = [v for _u, v in polygon["texels"]]
        u0, u1 = min(us), max(us) + 1
        v0, v1 = min(vs), max(vs) + 1

        runs = []
        for tick in range(period):
            state = self._frame_state(polygon, tick)
            if not runs or runs[-1][0] != state:
                if len(runs) >= MAX_GIF_FRAMES:
                    break
                runs.append([state, 0])
            runs[-1][1] += 1

        # A run can come out looking exactly like the one before it - the
        # lava's sheet holds each of its frames twice - and PIL drops a
        # repeated frame while keeping its neighbour's duration, which
        # plays those parts of the loop at double speed. Merging them
        # here keeps the timing right and leaves PIL nothing to drop.
        patches = []
        for (palette_frame, uv_frame), ticks in runs:
            du, dv = self._uv_offset(polygon, uv_frame)
            rgb = self._page_rgb(polygon, palette_frame)
            patch = np.take(
                np.take(rgb, np.arange(v0 + dv, v1 + dv) % PAGE, axis=0),
                np.arange(u0 + du, u1 + du) % PAGE, axis=1)
            if patches and np.array_equal(patches[-1][0], patch):
                patches[-1][1] += ticks
            else:
                patches.append([patch, ticks])
        if len(patches) > 1 and np.array_equal(patches[0][0], patches[-1][0]):
            patches[0][1] += patches.pop()[1]

        return self._to_frames(patches)

    def _step_frames(self, polygon):
        """[(image, milliseconds), ...] for a stepped record: the patch of
        page each step takes, one frame per step, cropped to the box all the
        steps share (or the whole page if they sit on different pages)."""
        steps = polygon["steps"]
        pages = {psx_vram.page_origin(sub["page"]) for sub, _t in steps}
        box = None
        if len(pages) == 1:
            us = [u for sub, _t in steps for ring in (sub.get("rings") or [sub["texels"]])
                  for u, _v in ring]
            vs = [v for sub, _t in steps for ring in (sub.get("rings") or [sub["texels"]])
                  for _u, v in ring]
            box = (min(us), max(max(us), min(us) + 1), min(vs), max(max(vs), min(vs) + 1))
        from PIL import ImageDraw
        u0, u1, v0, v1 = box if box is not None else (0, PAGE, 0, PAGE)
        frames = []
        for sub, ticks in steps:
            rgb = self._page_rgb(sub, None)
            rgb = np.take(np.take(rgb, np.arange(v0, v1) % PAGE, axis=0),
                          np.arange(u0, u1) % PAGE, axis=1)
            image = Image.fromarray(rgb, "RGB").resize(
                ((u1 - u0) * GIF_SCALE, (v1 - v0) * GIF_SCALE), Image.NEAREST)
            draw = ImageDraw.Draw(image)
            # The steps move their outline, not the pixels under it: draw it, as the panel does.
            for ring in sub.get("rings") or [sub["texels"]]:
                points = [((u - u0) * GIF_SCALE, (v - v0) * GIF_SCALE) for u, v in outline(ring)]
                draw.line(points + points[:1], fill=(255, 235, 40), width=2)
            frames.append((image, max(20, round(max(ticks, 1) * 1000 / TICK_HZ))))
        return frames

    def _cell_frames(self, polygon, rule, palette_animation):
        """[(image, milliseconds), ...] of the whole 64x64 cell a cell
        drawer shows the polygon through, one game frame a tick: an E2
        window samples cell + ((uv + scroll) & 63); an added cell moves the
        face's own cell across the page."""
        cells = (len(rule.cells) if rule.cells else rule.columns * rule.rows) * rule.step
        scrolls = [CELL // gcd(CELL, abs(s)) * rule.scroll_step
                   for s in (rule.scroll_u, rule.scroll_v) if s]
        period = cells
        for other in scrolls + ([palette_animation.loop_ticks] if palette_animation else []):
            period = period * other // gcd(period, other)
        period = min(period, MAX_GIF_FRAMES)
        us = [u for u, _v in polygon["texels"]]
        vs = [v for _u, v in polygon["texels"]]
        home_u, home_v = min(us) // CELL * CELL, min(vs) // CELL * CELL
        patches = []
        for tick in range(period):
            cell_u, cell_v, scroll_u, scroll_v = texture_window.window_at(rule, tick)
            palette_frame = palette_animation.frame_at(tick) if palette_animation else None
            rgb = self._page_rgb(polygon, palette_frame)
            if rule.add:
                u0, v0 = home_u + int(cell_u), home_v + int(cell_v)
                rows, cols = np.arange(v0, v0 + CELL), np.arange(u0, u0 + CELL)
            else:
                rows = int(cell_v) + (np.arange(CELL) + int(scroll_v)) % CELL
                cols = int(cell_u) + (np.arange(CELL) + int(scroll_u)) % CELL
            patch = np.take(np.take(rgb, rows % PAGE, axis=0), cols % PAGE, axis=1)
            if patches and np.array_equal(patches[-1][0], patch):
                patches[-1][1] += 1
            else:
                patches.append([patch, 1])
        if len(patches) > 1 and np.array_equal(patches[0][0], patches[-1][0]):
            patches[0][1] += patches.pop()[1]
        return self._to_frames(patches)

    @staticmethod
    def _to_frames(patches):
        frames = []
        for patch, ticks in patches:
            image = Image.fromarray(patch, "RGB")
            frames.append((image.resize((image.width * GIF_SCALE,
                                         image.height * GIF_SCALE),
                                        Image.NEAREST),
                           max(20, round(ticks * 1000 / TICK_HZ))))
        return frames
