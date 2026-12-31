"""The sign next to a preview's text: a wheel that turns while a model is read, then a tick."""
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from gui.i18n import tr as _tr

READING, READY = QColor(232, 98, 150), QColor(90, 200, 110)
SIZE, TURN = 20, 12  # pixels, degrees per step


class LoadSign(QWidget):
    IDLE, READING, DONE = range(3)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(SIZE, SIZE)
        self.state, self.angle = self.IDLE, 0
        self.painted = False  # since the state changed
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self._turn)

    def show_state(self, state):
        self.state, self.painted = state, False
        self.setToolTip({self.READING: _tr('Reading the model…'), self.DONE: _tr('Ready')}.get(state, ''))
        self.timer.start() if state == self.READING else self.timer.stop()
        self.update()

    def _turn(self):
        self.angle = (self.angle + TURN) % 360
        self.update()

    def paintEvent(self, _event):
        self.painted = True
        if self.state == self.IDLE:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = READING if self.state == self.READING else READY
        painter.setPen(QPen(colour, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self.state == self.READING:
            painter.drawArc(QRectF(3, 3, SIZE - 6, SIZE - 6), -self.angle * 16, 270 * 16)
        else:
            painter.drawPolyline(QPolygonF([QPointF(4, 10.5), QPointF(8.5, 15), QPointF(16, 5.5)]))
