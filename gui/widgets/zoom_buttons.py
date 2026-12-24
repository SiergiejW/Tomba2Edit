"""+ / - / Fit controls: floating over the picture they zoom, or in a row of their own."""
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QHBoxLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget
from gui.i18n import tr as _tr


class ZoomButtons(QWidget):
    def __init__(self, host, zoom_in, zoom_out, fit, floating=True):
        super().__init__(host)
        self.host = host
        self.setObjectName('zoomButtons')
        layout = QVBoxLayout(self) if floating else QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2 if floating else 4)
        for text, tip, action, repeat in (
                ('+', _tr('Zoom in'), zoom_in, True),
                ('−', _tr('Zoom out'), zoom_out, True),
                ('Fit', _tr('Fit the whole texture page'), fit, False)):
            button = QToolButton(self)
            button.setText(text)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setAutoRepeat(repeat)
            button.setAutoRepeatInterval(60)
            if floating:
                button.setFixedSize(34, 24)
            else:
                button.setFixedHeight(24)
                button.setMinimumWidth(30)
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False, act=action: act())
            layout.addWidget(button)
        self.adjustSize()
        if floating:
            host.installEventFilter(self)
            self.place()

    def place(self):
        self.move(max(0, self.host.width() - self.width() - 6), 6)
        self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.host and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.place()
        return False
