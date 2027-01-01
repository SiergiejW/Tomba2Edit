"""Pixel symbols drawn over a 3D view at a point in the world: solid where
nothing is in front of them, faded where geometry is. The warp doors and the
timed / sign / save badges all go through here."""

from math import floor

import numpy as np
from PyQt6.QtCore import QRect
from PyQt6.QtGui import QColor, QPainter, QPixmap

from gui.level.drawing import pixel_icons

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
    """One symbol over `view`, painted by it (ViewLabelsMixin.draw_labels): solid, or faded as a whole
    where geometry covers it, which avoids torn silhouettes."""

    def __init__(self, view):
        self.view = view
        self.rect = QRect()
        self.opacity = 1.0
        self.visible = False
        self._look = self._pixmap = None

    def place(self, kind, left, top, width, height, z, distance, depth, bright=False):
        """Show `kind` there, `z` being its depth-buffer value. Returns
        (fraction hidden, opacity of a hidden symbol)."""
        if self._look != (kind, width, height, bright):
            pixmap = pixel_icons.pixmap(kind, width, height)
            if bright:
                pixmap = QPixmap(pixmap)
                painter = QPainter(pixmap)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                painter.fillRect(pixmap.rect(), QColor(255, 255, 255, 90))
                painter.end()
            self._look, self._pixmap = (kind, width, height, bright), pixmap
        view = self.view
        fraction = obstruction_fraction(depth, left, top, width, height, z, view.width(), view.height())
        opacity = obstructed_opacity(distance)
        self.depth, self.fade = z, opacity
        self.rect = QRect(left, top, width, height)
        self.opacity = opacity if fraction > 0.5 else 1.0
        self.visible = self.opacity > 0
        return fraction, opacity

    def paint(self, painter):
        if self.visible:
            painter.setOpacity(self.opacity)
            painter.drawPixmap(self.rect.topLeft(), self._pixmap)

    def hide(self):
        self.visible = False

    def contains(self, x, y):
        return self.visible and self.rect.contains(int(x), int(y))


def symbol_size(focal, view_height, depth_w, world, largest):
    """Pixels for a symbol `world` GL units tall at clip depth `depth_w`."""
    return min(largest, round(world * focal * view_height / (2 * max(depth_w, 1e-6))))
