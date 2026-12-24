"""Which of the area's models a new prop shows."""
from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QLabel, QLineEdit, QListView, QListWidget,
                             QListWidgetItem, QVBoxLayout)
from formats.models import retail_icon_render
from gui.i18n import tr as _tr

PICTURE = 96
BATCH = 4               # pictures drawn between two looks at the event queue


class PropDialog(QDialog):
    def __init__(self, scene, vram, parent=None):
        super().__init__(parent)
        self.scene, self.vram = scene, vram
        self.setWindowTitle(_tr('Add a prop / model'))
        self.resize(760, 560)
        self.search = QLineEdit()
        self.search.setPlaceholderText(_tr('Search models…'))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.models = QListWidget()
        self.models.setViewMode(QListView.ViewMode.IconMode)
        self.models.setMovement(QListView.Movement.Static)
        self.models.setResizeMode(QListView.ResizeMode.Adjust)
        self.models.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.models.setIconSize(QSize(PICTURE, PICTURE))
        self.models.setGridSize(QSize(PICTURE + 34, PICTURE + 46))
        self.models.setWordWrap(True)
        for label, source in scene.model_choices():
            if source is None or source[0] > 0xFF or source[1] > 0xFF:
                continue
            row = QListWidgetItem(label.split('  - ', 1)[-1] if '  - ' in label else label.split('  (', 1)[0])
            row.setToolTip(label)
            row.setData(Qt.ItemDataRole.UserRole, source)
            row.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.models.addItem(row)
        self.models.itemDoubleClicked.connect(self.accept)
        self.models.currentRowChanged.connect(self._chosen)
        about = QLabel(_tr('The model stands where you dropped it. Turn it about any axis, resize it or change the model in '
                           'Selected. It is only something to look at: Tomba passes through it.'))
        about.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(_tr('Add'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.models, 1)
        layout.addWidget(about)
        layout.addWidget(self.buttons)
        self.models.setCurrentRow(0)
        self._chosen()
        self._next = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._draw)
        self._timer.start(0)

    def _chosen(self, *_):
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self.source() is not None)

    def _filter(self, text):
        for n in range(self.models.count()):
            row = self.models.item(n)
            row.setHidden(text.strip().casefold() not in row.toolTip().casefold())

    def _draw(self):
        for _ in range(BATCH):
            if self._next >= self.models.count() or not self.vram:
                self._timer.stop()
                return
            row = self.models.item(self._next)
            self._next += 1
            file, group = row.data(Qt.ItemDataRole.UserRole)
            try:
                image = retail_icon_render.render_model(self.scene.model(file), self.vram, groups=[group], size=PICTURE,
                                                        margin=4, supersample=1).convert('RGBA')
            except (ValueError, IndexError):
                continue
            row.setIcon(QIcon(QPixmap.fromImage(QImage(image.tobytes(), image.width, image.height, image.width * 4,
                                                       QImage.Format.Format_RGBA8888).copy())))

    def source(self):
        row = self.models.currentItem()
        return None if row is None or row.isHidden() else tuple(row.data(Qt.ItemDataRole.UserRole))
