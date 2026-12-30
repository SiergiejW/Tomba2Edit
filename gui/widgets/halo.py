"""Text over a 3D view: soft shading behind the letters instead of a box."""

import numpy as np
from PyQt6.QtCore import QPoint, QRectF, Qt
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QGraphicsEffect

from gui import theme

REACH = 9  # how far the shading goes past the letters
GAIN, MOST = 2.6, .8  # how fast it thickens around them, and the most it covers
LIGHT, DARK = (244, 244, 246), (12, 12, 16)


def _spread(alpha, radius):
    """`alpha` blurred by a box three times each way, which is close to a Gaussian."""
    box = np.ones(2 * radius + 1) / (2 * radius + 1)
    kernel = np.convolve(np.convolve(box, box), box)
    for axis in (0, 1):
        alpha = np.apply_along_axis(np.convolve, axis, alpha, kernel, 'same')
    return alpha


class Halo(QGraphicsEffect):
    """Draws a label in light letters with dark shading, or the reverse in a theme with light views."""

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
        label = self.label
        light = sum(theme.view_background()) < 1.5
        # A view repaints its labels with every frame, and their text changes rarely.
        key = label.text(), label.size(), label.alignment(), label.font().key(), label.devicePixelRatioF(), light
        if key != self.key:
            self.key, self.picture = key, self._shaded(light)
        painter.setOpacity(painter.opacity() * self._opacity)
        painter.drawPixmap(QPoint(-REACH, -REACH), self.picture)

    def _shaded(self, light):
        label = self.label
        ratio = label.devicePixelRatioF()
        source, _at = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates,
                                        QGraphicsEffect.PixmapPadMode.NoPad)
        image = source.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        pixels = np.frombuffer(image.constBits().asarray(image.sizeInBytes()), np.uint8)
        letters = pixels.reshape(image.height(), image.width(), 4)[:, :, 3] / 255.
        letters = np.pad(letters, round(REACH * ratio))
        shade = np.minimum(_spread(letters, max(1, round(2 * ratio))) * GAIN, 1.) * MOST
        cover = letters + shade * (1. - letters)
        text, behind = (LIGHT, DARK) if light else (DARK, LIGHT)
        out = np.empty((*letters.shape, 4), np.uint8)
        for n in range(3):  # stored as blue, green, red, alpha
            out[:, :, n] = np.rint(text[2 - n] * letters + behind[2 - n] * shade * (1. - letters))
        out[:, :, 3] = np.rint(cover * 255)
        height, width = letters.shape
        data = out.tobytes()
        shaded = QImage(data, width, height, width * 4, QImage.Format.Format_ARGB32_Premultiplied)
        picture = QPixmap.fromImage(shaded.copy())  # without a copy it would keep pointing at `data`
        picture.setDevicePixelRatio(ratio)
        return picture
