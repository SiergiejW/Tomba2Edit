"""Text drawn over the level view: collider IDs."""
import numpy as np
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QWidget


class TagOverlay(QWidget):
    """A click-through sheet over the view. Nearer tags win where two would overlap."""

    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.shown = []             # (x, y, text, rgb)

    def sync(self, tags, mvp, width, height):
        """`tags` are (position in GL units, text, rgb)."""
        shown = []
        if tags:
            points = np.array([(*p, 1.0) for p, _t, _c in tags], dtype=np.float64)
            clip = points @ mvp.T
            taken = []
            for n in np.argsort(clip[:, 3]):
                x, y, z, w = clip[n]
                if w <= 1e-6 or abs(x) > w or abs(y) > w or z > w:
                    continue
                sx, sy = (x / w + 1) * 0.5 * width, (1 - y / w) * 0.5 * height
                half = 4 + 3.5 * len(tags[n][1])
                if any(abs(sx - ox) < half + oh and abs(sy - oy) < 15 for ox, oy, oh in taken):
                    continue
                taken.append((sx, sy, half))
                shown.append((sx, sy, tags[n][1], tags[n][2]))
        if shown != self.shown or self.size() != self.parentWidget().size():
            self.shown = shown
            self.resize(self.parentWidget().size())
            self.setVisible(bool(shown))
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        for x, y, text, rgb in self.shown:
            width = painter.fontMetrics().horizontalAdvance(text) + 6
            box = QRectF(x - width / 2, y - 7, width, 14)
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(QColor.fromRgbF(*(min(1.0, max(0.0, c)) for c in rgb)))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
