"""The memory each level has for added content, and how much of it is used."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)
from gui.i18n import tr as _tr

NEARLY_FULL = 0.9
FULL_COLOR, NEARLY_COLOR = "#c0392b", "#b9770e"


def amount(room):
    """'12,288 of 20,996 bytes - 8,708 free'"""
    text = _tr("{0:,} of {1:,} places - {2:,} free") if room.count else _tr("{0:,} of {1:,} bytes - {2:,} free")
    return text.format(room.used, room.size, max(room.size - room.used, 0))


class MemoryDialog(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setWindowTitle(_tr("Memory of the Level"))
        self.resize(620, 480)
        self.levels = QComboBox()
        for chunk, name in panel._level_names.items():
            if panel.overlay_for_area(chunk):
                self.levels.addItem(f"{chunk:02X}  {name}".replace("\n", " "), chunk)
        self.levels.setCurrentIndex(max(self.levels.findData(panel.chunk), 0))
        self.levels.currentIndexChanged.connect(self.refresh)
        self.grid = QGridLayout()
        self.grid.setVerticalSpacing(4)
        close = QPushButton(_tr("Close"))
        close.clicked.connect(self.close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.levels)
        layout.addLayout(self.grid)
        layout.addStretch(1)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.refresh()

    def refresh(self, *_args):
        while self.grid.count():
            self.grid.takeAt(0).widget().deleteLater()
        rooms = self.panel.memory_rooms(self.levels.currentData())
        if not rooms:
            self.grid.addWidget(QLabel(_tr("The free memory of this version of the game is not known.")), 0, 0)
        for n, room in enumerate(rooms):
            name = QLabel(f"<b>{_tr(room.label)}</b>")
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(min(round(room.share * 1000), 1000))
            bar.setTextVisible(False)
            bar.setFixedHeight(10)
            if room.share >= NEARLY_FULL:
                color = FULL_COLOR if room.used >= room.size else NEARLY_COLOR
                bar.setStyleSheet("QProgressBar::chunk { background: %s; }" % color)
            about = QLabel(_tr(room.about))
            about.setWordWrap(True)
            about.setEnabled(False)
            self.grid.addWidget(name, n * 3, 0)
            self.grid.addWidget(QLabel(amount(room)), n * 3, 1, Qt.AlignmentFlag.AlignRight)
            self.grid.addWidget(bar, n * 3 + 1, 0, 1, 2)
            self.grid.addWidget(about, n * 3 + 2, 0, 1, 2)
