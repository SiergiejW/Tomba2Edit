"""The movie picture, scaled without stretching, and the bar under it with the time."""

from PyQt6.QtCore import Qt, QRect, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QSizePolicy, QWidget
from gui.i18n import tr as _tr

# The movies are 320x240, which is 4:3 like the original screen, so scaling with a fixed aspect
# ratio is correct.
BACKGROUND = QColor(18, 18, 18)


def to_image(rgb):
    """An (h, w, 3) uint8 array as a QImage that owns its own bytes."""
    height, width, _ = rgb.shape
    data = rgb.tobytes()
    return QImage(data, width, height, 3 * width, QImage.Format.Format_RGB888).copy()


def clock(seconds):
    """Seconds as m:ss.t - tenths, because a frame is a thirtieth."""
    if seconds is None or seconds < 0:
        seconds = 0.0
    minutes, rest = divmod(float(seconds), 60.0)
    return f"{int(minutes)}:{rest:04.1f}"


class MovieScreen(QWidget):
    """Shows one frame, scaled to fit and centred on a dark ground."""

    double_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = None
        self._message = _tr("No movie selected")
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def show_frame(self, rgb):
        self._pixmap = QPixmap.fromImage(to_image(rgb))
        self._message = ""
        self.update()

    def show_message(self, text):
        self._pixmap = None
        self._message = text
        self.update()

    def frame_pixmap(self):
        return self._pixmap

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        if self._pixmap is None:
            painter.setPen(QColor(150, 150, 150))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._message)
            return
        # Nearest-neighbour when enlarging, so that the 320x240 picture stays sharp.
        scaled = self._pixmap.scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
        )
        painter.drawPixmap(
            QRect(
                (self.width() - scaled.width()) // 2,
                (self.height() - scaled.height()) // 2,
                scaled.width(),
                scaled.height(),
            ),
            scaled,
        )

    def mouseDoubleClickEvent(self, _event):
        self.double_clicked.emit()
