"""Pixel symbols drawn over a 3D view at a point in the world: solid where
nothing is in front of them, faded where geometry is. The warp doors and the
timed / sign / save badges all go through here."""
from math import floor

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPainter, QPixmap, QRegion
from PyQt6.QtWidgets import QLabel

from gui.level import pixel_icons


_DEPTH_BIAS = np.float32(0.000002)


def obstruction_fraction(depth, x, y, width, height, z, screen_width, screen_height):
    """How much of a symbol's rectangle stands behind geometry, 0..1, from nine
    samples of a (small) copy of the depth buffer."""
    if depth is None:
        return 0.0
    dh, dw = depth.shape
    # Nine scalar probes cost less than allocating coordinate grids and masks
    # for every icon. Keep repeated samples for small, distant symbols.
    steps = (0.25, 0.5, 0.75)
    columns = [floor((x + width * t) * dw / screen_width) for t in steps]
    hidden = count = 0
    for t in steps:
        row = dh - 1 - floor((y + height * t) * dh / screen_height)
        if 0 <= row < dh:
            for col in columns:
                if 0 <= col < dw:
                    count += 1
                    if z > depth[row, col] + _DEPTH_BIAS:
                        hidden += 1
    return hidden / count if count else 0.0


def obstructed_opacity(distance):
    """What is left of a hidden symbol, `distance` GL units away: obstruction
    is gradually ignored as the camera approaches."""
    far = 0.5 / (1.0 + (distance / 12.0) ** 2)
    mix = min(1.0, max(0.0, (distance - 0.75) / 5.25))
    mix = mix * mix * (3.0 - 2.0 * mix)
    return 1.0 - mix * (1.0 - far)


class Symbol:
    """One symbol on `parent`: a solid label and a faded one, of which one shows
    - classified as a whole, which avoids torn silhouettes."""

    def __init__(self, parent):
        self.solid, self.ghost = QLabel(parent), QLabel(parent)
        for label in (self.solid, self.ghost):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setStyleSheet('background: transparent;')
            label.hide()
        self._look = self._faded = None

    def place(self, kind, left, top, width, height, z, distance, depth, bright=False):
        """Show `kind` there, `z` being its depth-buffer value. Returns
        (fraction hidden, opacity of a hidden symbol)."""
        parent = self.solid.parentWidget()
        if self._look != (kind, width, height, bright):
            pixmap = pixel_icons.pixmap(kind, width, height)
            if bright:
                pixmap = QPixmap(pixmap)
                painter = QPainter(pixmap)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                painter.fillRect(pixmap.rect(), QColor(255, 255, 255, 90))
                painter.end()
            for label in (self.solid, self.ghost):
                label.setFixedSize(width, height)
            self.solid.setPixmap(pixmap)
            self._look, self._faded = (kind, width, height, bright), None
        fraction = obstruction_fraction(depth, left, top, width, height, z,
                                        parent.width(), parent.height())
        opacity = round(obstructed_opacity(distance) * 255) / 255
        hidden = fraction > 0.5
        if hidden and self._faded != opacity:
            faded = QPixmap(width, height)
            faded.fill(Qt.GlobalColor.transparent)
            painter = QPainter(faded)
            painter.setOpacity(opacity)
            painter.drawPixmap(0, 0, self.solid.pixmap())
            painter.end()
            self.ghost.setPixmap(faded)
            self._faded = opacity
        for label, show in ((self.solid, not hidden), (self.ghost, hidden and opacity > 0)):
            if show:
                label.move(left, top)
            if show == label.isHidden():
                label.setVisible(show)
        return fraction, opacity

    def raise_(self):
        self.ghost.raise_()
        self.solid.raise_()

    def hide(self):
        self.solid.hide()
        self.ghost.hide()

    def contains(self, x, y):
        return any(not label.isHidden() and label.geometry().contains(int(x), int(y))
                   for label in (self.solid, self.ghost))


def symbol_size(focal, view_height, depth_w, world, largest):
    """Pixels for a symbol `world` GL units tall at clip depth `depth_w`."""
    return min(largest, round(world * focal * view_height / (2 * max(depth_w, 1e-6))))
