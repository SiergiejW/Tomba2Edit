"""Which model a new prop shows: one the area has, one of another level, or one out of a file."""

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)
from formats.models import retail_icon_render
from gui.i18n import tr as _tr

PICTURE = 96
BATCH = 4  # pictures drawn between two looks at the event queue


class PropDialog(QDialog):
    def __init__(self, scene, vram, parent=None, shelf=None, levels=()):
        """shelf: a bring_model.Shelf, when the level can be given models; levels: [(name, page)] to take them from."""
        super().__init__(parent)
        self.scene, self.vram, self.shelf = scene, vram, shelf
        self.file = None  # the model file that was chosen instead
        self._next = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._draw)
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
        self.levels = QComboBox()
        self.levels.setToolTip(
            _tr(
                "Models from other levels are copied to this one with their textures, if there "
                "is enough memory."
            )
        )
        self.levels.addItem(_tr('Models of this level'), None)
        for name, page in levels:
            self.levels.addItem(name, page)
        self.levels.currentIndexChanged.connect(self._fill)
        self.models.itemDoubleClicked.connect(self.accept)
        self.models.currentRowChanged.connect(self._chosen)
        about = QLabel(
            _tr(
                "The model is placed where you drop it. Its angle on all axes, its size and the "
                "model can be changed in Selected. It has no collision, so Tomba passes through "
                "it."
            )
        )
        about.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(_tr('Add'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(self.levels)
        top.addWidget(self.search, 1)
        layout.addLayout(top)
        layout.addWidget(self.models, 1)
        layout.addWidget(about)
        layout.addWidget(self.buttons)
        if shelf is None:
            self.levels.hide()
        else:
            own = self.buttons.addButton(
                _tr('My own model from a file…'), QDialogButtonBox.ButtonRole.ActionRole
            )
            own.setToolTip(_tr('A GLB, OBJ, FBX or Blender file. You choose its size and textures next.'))
            own.setAutoDefault(False)
            own.clicked.connect(lambda: self._pick_file())
        self._fill()

    def _choices(self):
        """[(label, (file, group)), ...] of the level that is chosen."""
        from game.objects import placement
        from gui.level.placing.bring_model import PACK

        page = self.levels.currentData()
        if page is None:
            return self.scene.model_choices()
        _entry, _blob, model = self.shelf.pack(page)
        content = self.shelf.content(page)
        return [
            (
                _tr('id {0} group {1}  ({2}t {3}q)').format(PACK, group.index, group.tris, group.quads)
                + (f"  - {named}" if named else ""),
                (PACK, group.index),
            )
            for group in (model or {}).get('groups') or ()
            if not group.empty
            for named in [placement.model_name(self.scene.model_names, content, group.index)]
        ]

    def _fill(self, *_):
        self.models.clear()
        for label, source in self._choices():
            if source is None or source[0] > 0xFF or source[1] > 0xFF:
                continue
            row = QListWidgetItem(label.split('  - ', 1)[-1] if '  - ' in label else label.split('  (', 1)[0])
            row.setToolTip(label)
            row.setData(Qt.ItemDataRole.UserRole, source)
            row.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.models.addItem(row)
        self._filter(self.search.text())
        self.models.setCurrentRow(0)
        self._chosen()
        self._next = 0
        self._timer.start(0)

    def _pick_file(self):
        from formats.blender import foreign

        self.file = (
            QFileDialog.getOpenFileName(self, self.windowTitle(), '', foreign.file_filter())[0] or None
        )
        if self.file:
            self.accept()

    def _chosen(self, *_):
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self.source() is not None)

    def _filter(self, text):
        for n in range(self.models.count()):
            row = self.models.item(n)
            row.setHidden(text.strip().casefold() not in row.toolTip().casefold())

    def page(self):
        """The page of the other level the model is from, or None."""
        return self.levels.currentData()

    def _draw(self):
        page = self.levels.currentData()
        vram = self.vram if page is None else self.shelf.vram(page)
        for _ in range(BATCH):
            if self._next >= self.models.count() or not vram:
                self._timer.stop()
                return
            row = self.models.item(self._next)
            self._next += 1
            file, group = row.data(Qt.ItemDataRole.UserRole)
            try:
                image = retail_icon_render.render_model(
                    self.scene.model(file) if page is None else self.shelf.pack(page)[2],
                    vram,
                    groups=[group],
                    size=PICTURE,
                    margin=4,
                    supersample=1,
                ).convert('RGBA')
            except (ValueError, IndexError):
                continue
            row.setIcon(
                QIcon(
                    QPixmap.fromImage(
                        QImage(
                            image.tobytes(),
                            image.width,
                            image.height,
                            image.width * 4,
                            QImage.Format.Format_RGBA8888,
                        ).copy()
                    )
                )
            )

    def source(self):
        row = self.models.currentItem()
        return None if row is None or row.isHidden() else tuple(row.data(Qt.ItemDataRole.UserRole))
