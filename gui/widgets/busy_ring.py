"""A grey ring turning clockwise in the corner of a view while something loads, then a tick that fades."""

import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QConicalGradient, QLinearGradient, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

SIZE, THICKNESS, MARGIN = 40, 6, 14
TURN = 1.1  # seconds for one turn
TICK_MS = 16
DRAWN, HELD, FADE = 0.25, 1.0, 0.8  # seconds: the tick being drawn, in full, fading
HEAD, TAIL = QColor(235, 235, 235, 235), QColor(120, 120, 120, 40)


class BusyRing(QWidget):
    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.resize(SIZE, SIZE)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self.busy, self._done_at = False, 0.0
        self.painted = False  # since it began to turn
        self.hide()

    def set_busy(self, busy, done=True):
        """Turn, or stop: with the tick when it is `done`, at once when it failed."""
        if busy == self.busy:
            return
        self.busy, self._done_at, self.painted = busy, time.monotonic(), False
        if busy or done:
            self.place()
            self.show()
            self.raise_()
            self._timer.start()
        else:
            self._stop()

    def _stop(self):
        self._timer.stop()
        self.hide()

    def _tick(self):
        if not self.busy and time.monotonic() - self._done_at >= DRAWN + HELD + FADE:
            self._stop()
        else:
            self.update()

    def place(self):
        """Bottom left, above whatever text block is there."""
        view = self.parentWidget()
        bottom = view.height() - MARGIN
        stats = getattr(view, "stats_label", None)
        if stats is not None and not stats.isHidden() and stats.text():
            bottom = min(bottom, stats.y() - 8)
        hint = getattr(view, "controls_label", None)  # stacked over the other in a narrow view
        if hint is not None and not hint.isHidden() and hint.text() and hint.x() < MARGIN + SIZE:
            bottom = min(bottom, hint.y() - 8)
        self.move(MARGIN, max(0, bottom - SIZE))

    def paintEvent(self, _event):
        self.painted = True
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.busy:
            self._paint_tick(painter, time.monotonic() - self._done_at)
            return
        inset = THICKNESS / 2 + 1
        box = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        head = 90.0 - 360.0 * (time.monotonic() / TURN % 1.0)  # Qt's angles run anticlockwise
        # Brightest at the head, fading out behind it.
        sweep = QConicalGradient(box.center(), head)
        sweep.setColorAt(0.0, HEAD)
        sweep.setColorAt(0.93, TAIL)
        sweep.setColorAt(1.0, TAIL)
        painter.setPen(QPen(sweep, THICKNESS, cap=Qt.PenCapStyle.FlatCap))
        painter.drawEllipse(box)
        # The head's round end.
        painter.setPen(QPen(HEAD, THICKNESS, cap=Qt.PenCapStyle.RoundCap))
        painter.drawArc(box, round(head * 16), 16)

    def _paint_tick(self, painter, age):
        painter.setOpacity(max(0.0, min(1.0, 1.0 - (age - DRAWN - HELD) / FADE)))
        a, b, c = (
            QPointF(x * self.width(), y * self.height())
            for x, y in ((0.20, 0.54), (0.42, 0.75), (0.82, 0.28))
        )
        # Drawn from its short arm to the end of the long one.
        short, long = ((q - p).manhattanLength() for p, q in ((a, b), (b, c)))
        way = min(1.0, age / DRAWN) * (short + long)
        points = [a, a + (b - a) * min(1.0, way / short)]
        if way > short:
            points.append(b + (c - b) * ((way - short) / long))
        shade = QLinearGradient(a, c)
        shade.setColorAt(0.0, QColor(150, 150, 150, 235))
        shade.setColorAt(1.0, HEAD)
        painter.setPen(QPen(shade, THICKNESS, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline(QPolygonF(points))
