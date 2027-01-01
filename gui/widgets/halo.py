"""Text over a 3D view: an outline of darker or lighter pixels round the letters instead of a box."""

from functools import lru_cache

import numpy as np
from PyQt6.QtCore import QPoint, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPixmap
from PyQt6.QtWidgets import QGraphicsEffect

from gui import theme

REACH = 2  # room for the outline past the label
LIGHT, DARK = (244, 244, 246), (12, 12, 16)
# (letters, outline) of a background that does not go by its brightness
OWN = {'modern_pink': ((255, 255, 255), (74, 26, 52))}


def _grown(alpha, pixels):
    """`alpha` with every letter wider by so many pixels up, down, left and right, but not at its corners,
    where small letters would fill up."""
    grown = alpha.copy()
    for n in range(1, pixels + 1):
        np.maximum(grown[n:], alpha[:-n], out=grown[n:])
        np.maximum(grown[:-n], alpha[n:], out=grown[:-n])
        np.maximum(grown[:, n:], alpha[:, :-n], out=grown[:, n:])
        np.maximum(grown[:, :-n], alpha[:, n:], out=grown[:, :-n])
    return grown


@lru_cache(maxsize=4)
def _colours(text, behind):
    """Premultiplied BGRA for each pair of letter and outline coverage bytes."""
    coverage = np.minimum(np.arange(256) / 255. * 1.9, 1.)
    letters, shade = coverage[:, None], coverage[None, :]
    out = np.empty((256, 256, 4), np.uint8)
    for n in range(3):
        out[:, :, n] = np.rint(text[2 - n] * letters + behind[2 - n] * shade * (1. - letters))
    out[:, :, 3] = np.rint((letters + shade * (1. - letters)) * 255)
    return out.view(np.uint32).reshape(-1)


class Halo(QGraphicsEffect):
    """Draws a label in light letters with a dark outline, or mostly the reverse on a light background."""

    def __init__(self, label):
        super().__init__(label)
        self.label, self._opacity = label, 1.
        self.key = self.picture = None
        label.setGraphicsEffect(self)

    def opacity(self):
        return self._opacity

    def setOpacity(self, opacity):
        self._opacity = opacity
        self.update()

    def boundingRectFor(self, rect):
        return QRectF(rect).adjusted(-REACH, -REACH, REACH, REACH)

    def draw(self, painter):
        painter.setOpacity(painter.opacity() * self._opacity)
        painter.drawPixmap(QPoint(-REACH, -REACH), self.pixmap())

    def pixmap(self):
        """Also usable by a GL view that paints the label itself with this effect disabled."""
        label = self.label
        usual = (LIGHT, DARK) if sum(theme.view_background()) < 1.5 else (DARK, LIGHT)
        chosen = theme.own_colours.get(theme.background(), {})
        if 'layer4' in chosen:  # the top of a sky, where most labels are
            usual = (DARK, LIGHT) if QColor(chosen['layer4']).lightnessF() > .5 else (LIGHT, DARK)
        colours = usual if chosen else OWN.get(theme.background(), usual)
        # A view repaints its labels with every frame, and their text changes rarely.
        key = label.text(), label.size(), label.alignment(), label.font().key(), label.devicePixelRatioF(), colours
        if key != self.key:
            self.key, self.picture = key, self._outlined(*colours)
        return self.picture

    def _outlined(self, text, behind):
        label = self.label
        ratio = label.devicePixelRatioF()
        if self.isEnabled():
            source, _at = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates,
                                            QGraphicsEffect.PixmapPadMode.NoPad)
        else:
            source = label.grab()
        image = source.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        pixels = np.frombuffer(image.constBits().asarray(image.sizeInBytes()), np.uint8)
        letters = pixels.reshape(image.height(), image.width(), 4)[:, :, 3]
        letters = np.pad(letters, round(REACH * ratio))
        shade = _grown(letters, max(1, round(ratio)))
        out = _colours(text, behind)[(letters.astype(np.uint16) << 8) | shade]
        height, width = letters.shape
        data = out.tobytes()
        drawn = QImage(data, width, height, width * 4, QImage.Format.Format_ARGB32_Premultiplied)
        picture = QPixmap.fromImage(drawn.copy())  # without a copy it would keep pointing at `data`
        picture.setDevicePixelRatio(ratio)
        return picture
