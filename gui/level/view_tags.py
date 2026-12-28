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
        self._tags = None

    def sync(self, tags, scale, mvp, width, height):
        """A rebuild of the collision lines supplies a new list of labels."""
        if tags is not self._tags:
            self._tags = tags
            self._points = np.array([(*p, scale) for p, _, _ in tags], dtype=np.float64) / scale
            self._labels = [(f"P{t}" if t.isdigit() else t, rgb) for _, t, rgb in tags]
            self._projection = None
        projection = mvp.tobytes(), width, height
        if self._projection == projection:
            self.setVisible(bool(self.shown))
            return
        self._projection = projection
        shown = []
        clip = self._points @ mvp.T
        x, y, z, w = clip.T
        visible = (w > 1e-6) & (np.abs(x) <= w) & (np.abs(y) <= w) & (z <= w)
        order = np.argsort(w)
        # A tag can only overlap another in the same 15px strip or its neighbours.
        strips = [[] for _ in range(height // 15 + 3)]
        for n in order[visible[order]]:
            sx = (float(x[n] / w[n]) + 1) * 0.5 * width
            sy = (1 - float(y[n] / w[n])) * 0.5 * height
            text, rgb = self._labels[n]
            half = 4 + 3.5 * len(text)
            row = int(sy / 15) + 1
            if any(abs(sx - ox) < half + oh and abs(sy - oy) < 15
                   for strip in strips[row-1:row+2] for ox, oy, oh in strip):
                continue
            strips[row].append((sx, sy, half))
            shown.append((sx, sy, text, rgb))
        self.setVisible(bool(shown))
        if shown != self.shown or self.size() != self.parentWidget().size():
            self.shown = shown
            self.resize(self.parentWidget().size())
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
