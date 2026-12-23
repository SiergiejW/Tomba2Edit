"""The messages in the top left corner of the level view: the newest on top,
the ones it pushed down fading out under it."""
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QLabel

LIMIT = 6
PUSHED, DONE, FADE = 1.0, 4.0, 2.0      # seconds: in full once pushed down, once done; then fading
TICK_MS = 33
LONGEST_TICK = 0.1                      # a window busy loading does not use up a message's time
LEFT, TOP, GAP = 6, 10, 1


class StatusStack:
    def __init__(self, viewer):
        self.viewer = viewer
        self.labels = []                # newest first; `left`: seconds to live, None to stay
        self._at = 0.0
        self._timer = QTimer(viewer)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    def show(self, text, done=False):
        """Put `text` on top. It stays until the next one, or fades by itself when `done`."""
        if not self.labels or self.labels[0].text() != text:
            for label in self.labels:
                label.left = min(PUSHED + FADE, PUSHED + FADE if label.left is None else label.left)
            self.labels.insert(0, self._label(text))
            while len(self.labels) > LIMIT:
                self._drop(self.labels[-1])
        self.labels[0].left = DONE + FADE if done else None
        self.labels[0].fade.setOpacity(1.0)
        self.place()
        self._run()

    def settle(self):
        """What the newest message was about is over: let it fade."""
        if self.labels and self.labels[0].left is None:
            self.labels[0].left = PUSHED + FADE
            self._run()

    def place(self):
        views = getattr(self.viewer, "views", None)
        y = views.labels[7].height() + 6 if views is not None and views.quad else TOP
        for label in self.labels:
            label.adjustSize()
            label.move(LEFT, y)
            y += label.height() + GAP

    def _label(self, text):
        label = QLabel(text, self.viewer)
        label.setObjectName("viewerOverlay")
        label.setProperty("stacked", True)              # gui/theme.py: less padding
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        label.fade = QGraphicsOpacityEffect(label)
        label.setGraphicsEffect(label.fade)
        label.show()
        label.raise_()
        return label

    def _drop(self, label):
        self.labels.remove(label)
        label.hide()
        label.deleteLater()

    def _run(self):
        if any(label.left is not None for label in self.labels) and not self._timer.isActive():
            self._at = time.monotonic()
            self._timer.start()

    def _tick(self):
        now = time.monotonic()
        step, self._at = min(now - self._at, LONGEST_TICK), now
        for label in [each for each in self.labels if each.left is not None]:
            label.left -= step
            if label.left <= 0:
                self._drop(label)
            elif label.left < FADE:
                label.fade.setOpacity(label.left / FADE)
        if all(label.left is None for label in self.labels):
            self._timer.stop()
