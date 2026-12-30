"""Draws sounds: the waveform above the seek bar and the thumbnails in lists.

    peaks()     16-bit PCM reduced to N pairs of (lowest, highest), so a long track draws
                as fast as a short effect
    WaveView    the big one: the played part filled in, and a cursor to drag. Dragging
                emits a fraction, which the transport turns into a seek
    MiniWave    the thumbnail in a list row, drawn by a delegate

WaveView can also show a sequence as its notes; see set_sequence.

Peaks are made from PCM the caller already has, and the caller caches them.
"""

import struct

from PyQt6.QtCore import QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QSizePolicy, QWidget

from gui import theme
from gui.i18n import tr as _tr
from gui.widgets.row_hover import RowHoverDelegate

try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

# Number of buckets in a stored envelope. It is wider than any thumbnail and most big views, so it
# is averaged down and not stretched.
BUCKETS = 1024
MINI_BUCKETS = 96


class Notes:
    """A sequence as a preview: its notes, and its end.

    The notes are drawn directly from the file, because rendering a sequence to audio takes seconds
    and a waveform does not show the pitch or the parts.
    """

    __slots__ = ("notes", "span")

    def __init__(self, notes, span):
        # (tick, length, channel, key), in the sequence's own ticks.
        self.notes = list(notes)
        self.span = max(1, int(span or 1))

    def __bool__(self):
        return bool(self.notes)


def _samples(wav):
    """(mono samples, channels) of a PCM WAV written by this app.

    Only supports 16-bit PCM with one "fmt " and one "data" chunk. Returns None for any other file.
    """
    if len(wav) < 44 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        return None, 0
    at, channels, bits = 12, 1, 16
    while at + 8 <= len(wav):
        tag = wav[at : at + 4]
        size = struct.unpack_from("<I", wav, at + 4)[0]
        if tag == b"fmt " and size >= 16:
            _fmt, channels, _rate, _br, _al, bits = struct.unpack_from("<HHIIHH", wav, at + 8)
        elif tag == b"data":
            if bits != 16:
                return None, 0
            return wav[at + 8 : at + 8 + size], channels
        at += 8 + size + (size & 1)
    return None, 0


def peaks(wav, buckets=BUCKETS):
    """[(low, high)] in -1..1, or None if there is nothing to show.

    Channels are folded together by taking the widest excursion of
    either, not by averaging them: a sound panned hard to one side
    still has to look like a sound."""
    pcm, channels = _samples(wav) if wav else (None, 0)
    if not pcm or channels <= 0:
        return None
    count = len(pcm) // 2
    if count < 2:
        return None
    if _np is not None:
        data = _np.frombuffer(pcm, dtype="<i2", count=count)
        if channels > 1:
            usable = (count // channels) * channels
            data = data[:usable].reshape(-1, channels)
            low = data.min(axis=1)
            high = data.max(axis=1)
        else:
            low = high = data
        frames = len(high)
        buckets = max(1, min(buckets, frames))
        edge = (frames // buckets) * buckets
        if edge < buckets:
            return None
        lo = low[:edge].reshape(buckets, -1).min(axis=1) / 32768.0
        hi = high[:edge].reshape(buckets, -1).max(axis=1) / 32768.0
        return list(zip(lo.tolist(), hi.tolist()))

    frames = count // max(1, channels)
    buckets = max(1, min(buckets, frames))
    step = max(1, frames // buckets)
    out = []
    for b in range(buckets):
        start = b * step
        lo, hi = 0, 0
        for f in range(start, min(start + step, frames)):
            for c in range(channels):
                v = struct.unpack_from("<h", pcm, (f * channels + c) * 2)[0]
                lo = v if v < lo else lo
                hi = v if v > hi else hi
        out.append((lo / 32768.0, hi / 32768.0))
    return out


def _wave_colours():
    """{role: QColor} for a waveform, from whatever theme is on."""
    c = theme.colours()
    bright = theme.is_bright()
    ground = theme.roll_colours()["ground"]
    return {
        "ground": QColor(ground),
        # The part not played yet: present, but clearly behind.
        "idle": QColor(theme._mix(ground, c["text"], 0.34 if bright else 0.30)),
        # The part already played takes the theme's second colour,
        # which on most themes is the accent and on the pink one is
        # the custard - the whole reason accent2 exists.
        "played": QColor(c["accent2"]),
        "cursor": QColor(c["accent"]),
        "line": QColor(theme._mix(ground, c["text"], 0.14)),
        "text": QColor(c["dim"]),
    }


def draw_preview(painter, rect, preview, played, colours, centre_line=True):
    """Whichever kind of preview `preview` is, into `rect`."""
    if isinstance(preview, Notes):
        _draw_notes(painter, rect, preview, played)
    else:
        _draw_wave(painter, rect, preview, played, colours, centre_line)


def _draw_notes(painter, rect, preview, played):
    """All channels together, one row of pixels per pitch.

    Too small for a piano roll, but shows where each part plays and how high it is.
    """
    from formats.audio.music.seq_editor import CHANNEL_COLOURS

    keys = [n[3] for n in preview.notes]
    if not keys:
        return
    low, high = min(keys), max(keys)
    if high - low < 11:
        middle = (low + high) // 2
        low, high = middle - 6, middle + 6
    rows = max(1, high - low + 1)
    row_height = max(1.0, rect.height() / rows)
    for tick, length, channel, key in preview.notes:
        x = rect.left() + tick / preview.span * rect.width()
        width = max(1.0, length / preview.span * rect.width())
        y = rect.bottom() - (key - low + 1) * row_height
        colour = QColor(CHANNEL_COLOURS[channel % 16])
        # `played` is 0 or 1 here, not a position: the view draws the
        # whole strip twice and clips, so each picture is entirely one
        # state or the other.
        if played >= 1.0:
            colour = colour.lighter(125)
        else:
            colour.setAlpha(140)
        painter.fillRect(QRectF(x, y, width, max(1.0, row_height - 0.5)), colour)


def _draw_wave(painter, rect, envelope, played, colours, centre_line=True):
    """The envelope into `rect`, `played` (0..1) of it filled in."""
    if not envelope:
        return
    width = max(1, int(rect.width()))
    middle = rect.center().y()
    half = rect.height() / 2.0 - 1
    count = len(envelope)
    edge = rect.left() + played * rect.width()
    idle = QPen(colours["idle"])
    idle.setWidth(1)
    done = QPen(colours["played"])
    done.setWidth(1)
    if centre_line:
        painter.setPen(QPen(colours["line"]))
        painter.drawLine(int(rect.left()), int(middle), int(rect.right()), int(middle))
    for x in range(width):
        # Uses every bucket covered by the pixel, so that short peaks stay visible in a narrow view.
        first = x * count // width
        last = max(first + 1, (x + 1) * count // width)
        lo = min(v[0] for v in envelope[first:last])
        hi = max(v[1] for v in envelope[first:last])
        at = rect.left() + x
        painter.setPen(done if at < edge else idle)
        top = middle - hi * half
        bottom = middle - lo * half
        if bottom - top < 1:
            top, bottom = middle - 0.5, middle + 0.5
        painter.drawLine(int(at), int(top), int(at), int(bottom))


class WaveView(QWidget):
    """The big preview above a seek bar, with a cursor that can be dragged.

    Shows a waveform or the notes of a sequence. `scrubbed` has the same fraction in both cases, so
    the transport works the same way.
    """

    scrubbed = pyqtSignal(float)  # 0..1, where the cursor was put
    link_clicked = pyqtSignal()  # the little "go to" button
    LINK_RECT = QRect(6, 3, 38, 16)
    HEIGHT = 64
    MIN_HEIGHT = 30

    def __init__(self, parent=None, height=None):
        super().__init__(parent)
        # A minimum and a maximum instead of a fixed height, so that the window can still be made
        # smaller.
        self.setMaximumHeight(height or self.HEIGHT)
        self.setMinimumHeight(self.MIN_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview = None  # an envelope, or a Notes
        self.position = 0.0  # 0..1
        self.clock = ""
        # The envelope is stored as two pictures: one in the colour of the unplayed part and one in
        # the colour of the played part. Moving the cursor then only needs two blits and a line,
        # which keeps it smooth.
        self._ahead = None
        self._behind = None
        self._drawn = None  # what those two were built for
        self.caption = ""
        self._dragging = False
        # A button drawn in the corner, always in the same place so it
        # does not move as the text beside it changes. None = not shown,
        # False = shown but nothing to go to, True = clickable.
        self.link_label = None
        self.link_enabled = False
        self.setMouseTracking(True)

    def set_link(self, label, enabled=False):
        """Show (or hide, with None) the corner button."""
        if (label, enabled) != (self.link_label, self.link_enabled):
            self.link_label, self.link_enabled = label, bool(enabled)
            self.update(self.LINK_RECT.adjusted(-2, -2, 2, 2))

    def _on_link(self, pos):
        return self.link_label is not None and self.LINK_RECT.contains(pos.toPoint())

    # -- what it is showing --------------------------------------------

    def set_preview(self, preview, caption=""):
        """An envelope from peaks(), or a Notes. Either draws."""
        self.preview, self.caption = preview, caption
        self._ahead = self._behind = self._drawn = None
        self.update()

    def set_clock(self, text):
        """The time readout drawn in the corner of the view."""
        if text != self.clock:
            self.clock = text
            self.update(QRect(self.width() - 130, 0, 130, 18))

    def set_envelope(self, envelope, caption=""):
        self.set_preview(envelope, caption)

    def set_sequence(self, notes, span, caption=""):
        """Draw a sequence instead of a waveform.

        `notes` is [(tick, length, channel, key)] and `span` is the tick at the end, in the same
        units as the piano roll.
        """
        self.set_preview(Notes(notes, span) if notes else None, caption)

    def clear(self):
        self.preview = None
        self.caption = ""
        self.clock = ""
        self.position = 0.0
        self._ahead = self._behind = self._drawn = None
        self.update()

    def set_position(self, fraction):
        fraction = 0.0 if fraction is None else max(0.0, min(1.0, fraction))
        was = int(self.position * self.width())
        now = int(fraction * self.width())
        self.position = fraction
        if was == now:
            return
        # Only the strip the cursor moved across, not the whole view:
        # this is driven from positionChanged, many times a second, and
        # a full repaint of a widget this wide is what made it lag.
        left, right = (was, now) if was < now else (now, was)
        self.update(QRect(left - 6, 0, (right - left) + 13, self.height()))

    def has_content(self):
        return bool(self.preview)

    # -- dragging the cursor -------------------------------------------

    def _at(self, x):
        return max(0.0, min(1.0, x / max(1.0, float(self.width()))))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._on_link(event.position()):
            if self.link_enabled:
                self.link_clicked.emit()
            return
        if not self.has_content():
            return
        self._dragging = True
        self.set_position(self._at(event.position().x()))
        self.scrubbed.emit(self.position)

    def mouseMoveEvent(self, event):
        if not self._dragging:
            over = self._on_link(event.position())
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if not over or self.link_enabled
                else Qt.CursorShape.ArrowCursor
            )
            return
        self.set_position(self._at(event.position().x()))
        self.scrubbed.emit(self.position)

    def mouseReleaseEvent(self, _event):
        self._dragging = False

    def resizeEvent(self, event):
        self._ahead = self._behind = self._drawn = None
        super().resizeEvent(event)

    # -- painting ------------------------------------------------------

    def _build(self, colours):
        """Draw the envelope twice, once in each colour."""
        token = (id(self.preview), self.width(), self.height(), theme.current_theme())
        if self._drawn == token and self._ahead is not None:
            return
        ratio = self.devicePixelRatioF()
        area = QRectF(0, 2, self.width(), self.height() - 4)
        pictures = []
        for played in (0.0, 1.0):
            picture = QPixmap(int(self.width() * ratio), int(self.height() * ratio))
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            draw_preview(painter, area, self.preview, played, colours)
            painter.end()
            pictures.append(picture)
        self._ahead, self._behind = pictures
        self._drawn = token

    def paintEvent(self, event):
        painter = QPainter(self)
        colours = _wave_colours()
        painter.fillRect(event.rect(), colours["ground"])

        if not self.preview:
            painter.setPen(QPen(colours["text"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _tr("Nothing playing"))
            return

        self._build(colours)
        x = int(self.position * self.width())
        painter.drawPixmap(0, 0, self._ahead)
        # The played part is the same picture in the other colour, cut
        # off at the cursor.
        painter.save()
        painter.setClipRect(QRect(0, 0, x, self.height()))
        painter.drawPixmap(0, 0, self._behind)
        painter.restore()

        left = 6
        if self.link_label is not None:
            box = self.LINK_RECT
            live = self.link_enabled
            painter.setPen(QPen(colours["cursor"] if live else colours["line"]))
            painter.setBrush(colours["ground"])
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QPen(colours["cursor"] if live else colours["text"]))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self.link_label)
            left = box.right() + 8
        if self.caption:
            painter.setPen(QPen(colours["text"]))
            painter.drawText(
                self.rect().adjusted(left, 2, -136, -2),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                self.caption,
            )
        if self.clock:
            painter.setPen(QPen(colours["text"]))
            painter.drawText(
                self.rect().adjusted(6, 2, -6, -2),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
                self.clock,
            )

        painter.setPen(QPen(colours["cursor"], 1))
        painter.drawLine(x, 0, x, self.height())
        painter.fillRect(x - 3, 0, 7, 5, colours["cursor"])


class MiniWave:
    """Thumbnails for list rows, drawn once and cached per (key, size, theme), because a table
    repaints its rows constantly while scrolling.
    """

    def __init__(self):
        self._cache = {}

    def clear(self):
        self._cache.clear()

    def pixmap(self, key, preview, width, height, ratio=1.0):
        token = (key, int(width), int(height), theme.current_theme(), round(ratio, 2))
        held = self._cache.get(token)
        if held is not None:
            return held
        picture = QPixmap(int(width * ratio), int(height * ratio))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        draw_preview(painter, QRectF(0, 0, width, height), preview, 0.0, _wave_colours(), centre_line=False)
        painter.end()
        # Bounded: a long list scrolled end to end would otherwise keep
        # every thumbnail it ever drew.
        if len(self._cache) > 512:
            self._cache.clear()
        self._cache[token] = picture
        return picture


class WaveDelegate(RowHoverDelegate):
    """Paints a row's thumbnail in its column.

    `provider(key)` returns the row's preview, an envelope or a Notes, or None if it is not ready.
    The cell is then empty until the provider asks for a repaint. Nothing is computed here, because
    it runs inside paint.
    """

    def __init__(self, provider, key_role, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.key_role = key_role
        self.mini = MiniWave()

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        key = index.data(self.key_role)
        if not key:
            return
        preview = self.provider(key)
        if not preview:
            return
        rect = option.rect.adjusted(2, 2, -2, -2)
        if rect.width() < 4 or rect.height() < 3:
            return
        ratio = option.widget.devicePixelRatioF() if option.widget else 1.0
        painter.drawPixmap(rect.topLeft(), self.mini.pixmap(key, preview, rect.width(), rect.height(), ratio))
