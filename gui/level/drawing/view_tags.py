"""Text drawn over the level view: collider IDs."""

import time

import numpy as np
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont

from gui import i18n
from gui.i18n import tr as _tr

CLOSE = 0.06  # a surface this near under its name does not hide it, view units
FAINTEST = 0.08  # below this a name is left out
NEAR, FAR = 4.0, 8.0  # a name fades out between these distances from the camera, view units
REFRESH = 0.3  # how often a view standing still looks again at what hides them, seconds
_NEIGHBOURS = np.array([-1, 0, 1])


def distance_opacity(distance):
    """1 up to NEAR and 0 from FAR on. The warps' names use it too."""
    amount = np.clip((FAR - distance) / (FAR - NEAR), 0.0, 1.0)
    return amount * amount * (3.0 - 2.0 * amount)


def _plane_kind(kind):
    return {
        "wall": _tr("wall", "plane kind"),
        "door": _tr("door", "plane kind"),
        "floor": _tr("floor", "plane kind"),
        "ladder": _tr("ladder", "plane kind"),
        "net": _tr("net", "plane kind"),
        "camera": _tr("camera", "plane kind"),
        "foothold": _tr("foothold", "plane kind"),
        "ball": _tr("ball", "plane kind"),
        "other": _tr("other", "plane kind"),
    }.get(kind, kind)


def _text(label):
    if not isinstance(label, str):
        form, name, town = label
        return form.format(_plane_kind(name) if town else _tr(name))
    return f"P{label}" if label.isdigit() else label


class TagOverlay:
    """The names over the view, painted by it (ViewLabelsMixin.draw_labels). Nearer tags win where two
    would overlap."""

    def __init__(self, view):
        self.view = view
        self.visible = False
        self.shown = []  # (x, y, text, rgb, opacity)
        self.names = []
        self._tags = self._language = None

    def sync(self, tags, scale, mvp, width, height, depth=None, reach=1.0, gpu=False):
        """A rebuild of the collision lines supplies a new list of labels. `depth()` is the scene's, bottom row
        first: a name `reach` behind it has half its opacity."""
        if tags is not self._tags or self._language != i18n.language:
            self._tags, self._language = tags, i18n.language
            self._points = np.array([(*p, scale) for p, _, _ in tags], dtype=np.float64) / scale
            self._labels = [(_text(t), rgb) for _, t, rgb in tags]
            self._projection = None
        projection = mvp.tobytes(), width, height, gpu
        now = time.monotonic()
        if self._projection == projection and now - self._looked < REFRESH:
            self.visible = bool(self.shown)
            return
        self._projection, self._looked = projection, now
        shown = []
        clip = self._points @ mvp.T
        x, y, z, w = clip.T
        visible = (w > 1e-6) & (np.abs(x) <= w) & (np.abs(y) <= w) & (z <= w)
        if gpu:
            eye = self.view.camera_controls._eye()
            opacity = distance_opacity(np.linalg.norm(self._points[:, :3] - eye, axis=1))
        else:
            opacity = self._opacity(mvp, x, y, w, visible, depth, reach)
        visible &= opacity >= FAINTEST
        order = np.argsort(w)
        if gpu:
            # Keep even the overlapping candidates. Only the shader knows
            # which of the nearer names will be hidden by the scene.
            self.names = [
                ((x[n] / w[n] + 1) * .5 * width, (1 - y[n] / w[n]) * .5 * height,
                 w[n], opacity[n], *self._labels[n])
                for n in order[visible[order]]
            ]
            self.shown, self.visible = [], False
            return
        # A tag can only overlap another in the same 15px strip or its neighbours.
        strips = [[] for _ in range(height // 15 + 3)]
        for n in order[visible[order]]:
            sx = (float(x[n] / w[n]) + 1) * 0.5 * width
            sy = (1 - float(y[n] / w[n])) * 0.5 * height
            text, rgb = self._labels[n]
            half = 4 + 3.5 * len(text)
            row = int(sy / 15) + 1
            if any(
                abs(sx - ox) < half + oh and abs(sy - oy) < 15
                for strip in strips[row - 1 : row + 2]
                for ox, oy, oh in strip
            ):
                continue
            strips[row].append((sx, sy, half))
            shown.append((sx, sy, text, rgb, round(float(opacity[n]), 2)))
        self.shown, self.visible = shown, bool(shown)

    def hide(self):
        self.visible = False
        self.names = []
        self._projection = None

    def invalidate(self):
        self._projection = None

    def isHidden(self):
        return not self.visible

    def _opacity(self, mvp, x, y, w, visible, depth, reach):
        out = np.ones(len(w))
        length = float(mvp[3, :3] @ mvp[3, :3])
        if length < 1e-12 or not visible.any():  # without perspective there is no distance
            return out
        rows = mvp[[0, 1, 3]]
        eye = np.linalg.solve(rows[:, :3], -rows[:, 3])  # the point where x, y and w are all 0
        out = distance_opacity(np.linalg.norm(self._points[:, :3] - eye, axis=1))
        visible = visible & (out >= FAINTEST)
        if depth is None or not visible.any():
            return out
        image = depth()
        rows, columns = image.shape
        at = np.flatnonzero(visible)
        column = ((x[at] / w[at] + 1) * 0.5 * columns).astype(int)
        row = ((y[at] / w[at] + 1) * 0.5 * rows).astype(int)
        # The image is coarse: the furthest of the pixels round it counts.
        rr = (row[:, None] + _NEIGHBOURS).clip(0, rows - 1)
        cc = (column[:, None] + _NEIGHBOURS).clip(0, columns - 1)
        front = image[rr[:, :, None], cc[:, None, :]].max(axis=(1, 2)).astype(float) * 2 - 1
        ratio = float(mvp[2, :3] @ mvp[3, :3]) / length  # z = ratio * w + rest
        rest = float(mvp[2, 3] - ratio * mvp[3, 3])
        behind = np.maximum(w[at] - rest / np.minimum(front - ratio, -1e-9) - CLOSE, 0.0)
        out[at] /= 1 + (behind / reach) ** 2
        return out

    def paint(self, painter):
        if not self.visible:
            return
        font = QFont(self.view.font())
        font.setPixelSize(11)
        painter.setFont(font)
        for x, y, text, rgb, opacity in self.shown:
            painter.setOpacity(opacity)
            width = painter.fontMetrics().horizontalAdvance(text) + 6
            box = QRectF(x - width / 2, y - 7, width, 14)
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(QColor.fromRgbF(*(min(1.0, max(0.0, c)) for c in rgb)))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
