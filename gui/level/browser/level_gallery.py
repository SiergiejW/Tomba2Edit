"""The Level Editor's permanent level list. Pictures are plain files in
icons/level_thumbnails (see scripts/export_level_thumbnails.py): replace any of them."""

from pathlib import Path

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractButton,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QWidget,
)

from gui.i18n import tr as _tr
from icons.icons import resource_path

PICTURE = 128
FOLDER = Path(resource_path('icons/level_thumbnails'))
_cache = {}


def thumbnail_name(chunk, version):
    return f'AREA_{chunk:02X}.jpg' if version == 0 else f'AREA_{chunk:02X}_v{version}.jpg'


def thumbnail(chunk, version):
    key = chunk, version
    if key not in _cache:
        pixmap = QPixmap(str(FOLDER / thumbnail_name(chunk, version)))
        _cache[key] = pixmap if not pixmap.isNull() else None
    return _cache[key]


class TileDelegate(QStyledItemDelegate):
    """Picture over a caption, tiles touching."""

    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect.adjusted(1, 1, -1, -1)
        selected = option.state & QStyle.StateFlag.State_Selected
        palette = option.palette
        if selected:
            painter.fillRect(rect, palette.highlight())
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, palette.alternateBase())
        painter.setPen((palette.highlightedText() if selected else palette.text()).color())
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon.paint(painter, rect.center().x() - PICTURE // 2, rect.top() + 1, PICTURE, PICTURE)
        text = rect.adjusted(2, PICTURE + 2, -2, 0)
        painter.setClipRect(text)
        flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        painter.drawText(text, flags, index.data())
        painter.restore()


class GalleryTab(QAbstractButton):
    """The vertical tab that shows or hides the gallery. It is drawn over the top right corner of
    `view`, next to the gallery, and does not use layout space.
    """

    MARGIN = 4

    def __init__(self, action, view, panel):
        super().__init__(panel)
        self.view = view
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the view keeps its keys
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggled.connect(self._label)
        self.toggled.connect(action.setChecked)
        action.toggled.connect(self.setChecked)
        self.setChecked(action.isChecked())
        self._label(self.isChecked())

    def _label(self, shown):
        self.setText(_tr("Hide level thumbnails") if shown else _tr("Show level thumbnails"))
        self.place()

    def attach(self):
        """Follow the view: move when it or one of its parents moves."""
        widget = self.view
        while widget is not self.parentWidget():
            widget.installEventFilter(self)
            widget = widget.parentWidget()
        self.raise_()
        self.place()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self.place()
        return False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.place()

    def place(self):
        if not self.parentWidget().isAncestorOf(self.view):
            return  # still being built
        size = self.sizeHint()
        corner = self.view.mapTo(self.parentWidget(), QPoint(self.view.width(), 0))
        self.setGeometry(
            corner.x() - size.width(), corner.y(), size.width(), min(size.height(), self.view.height())
        )

    def _caption(self):
        return ("\u25b4 " if self.isChecked() else "\u25be ") + self.text()

    def sizeHint(self):
        text = self.fontMetrics()
        return QSize(text.height() + 2, text.horizontalAdvance(self._caption()) + 2 * self.MARGIN)

    def paintEvent(self, _event):
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.light() if self.underMouse() else palette.button())
        painter.setPen(palette.mid().color())
        painter.drawRect(self.rect().adjusted(0, 0, 0, -1))  # open towards the gallery
        painter.setPen(palette.windowText().color())
        painter.rotate(90)
        across = QRect(self.MARGIN, -self.width(), self.height() - self.MARGIN, self.width())
        painter.drawText(across, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._caption())

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class LevelGallery(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.search = QLineEdit()
        self.search.setPlaceholderText(_tr("Filter levels…"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.add_button = QPushButton(_tr("Add new level…"))
        self.add_button.setToolTip(_tr("Make a level from a copy of another one, whole or only its terrain."))
        self.add_button.clicked.connect(lambda: self._add(None))
        layout.addWidget(self.add_button)
        grid = self.grid = QListWidget()
        grid.setViewMode(grid.ViewMode.IconMode)
        grid.setResizeMode(grid.ResizeMode.Adjust)
        grid.setMovement(grid.Movement.Static)
        grid.setSpacing(0)
        grid.setIconSize(QSize(PICTURE, PICTURE))
        grid.setGridSize(QSize(PICTURE + 4, PICTURE + 4 + grid.fontMetrics().height() * 2))
        grid.setItemDelegate(TileDelegate(grid))
        grid.setMouseTracking(True)
        grid.setUniformItemSizes(True)
        grid.setFrameShape(grid.Shape.NoFrame)
        grid.setVerticalScrollMode(grid.ScrollMode.ScrollPerPixel)
        grid.verticalScrollBar().setSingleStep(PICTURE // 6)  # a wheel notch is three: half a picture
        grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        grid.itemDoubleClicked.connect(self._open)
        grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        grid.customContextMenuRequested.connect(self._menu)
        layout.addWidget(grid, 1)
        self._blank = QPixmap(PICTURE, PICTURE)
        self._blank.fill(grid.palette().alternateBase().color())

    def column_width(self):
        """What one column of tiles takes, scroll bar included."""
        bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        return self.grid.gridSize().width() + bar + 4

    def fill(self, levels):
        """One tile per (chunk, version) in `levels` ({key: name})."""
        grid = self.grid
        grid.clear()
        for key, name in levels.items():
            chunk, version = key
            item = QListWidgetItem(
                QIcon(thumbnail(self.panel.shown_as(chunk, version), version) or self._blank), name, grid
            )
            item.setToolTip(f"AREA_{chunk:02X} · {name.replace(chr(10), ' · ')}")
            item.setData(Qt.ItemDataRole.UserRole, key)
        self._filter(self.search.text())
        self.select(self.panel.chunk, self.panel.level_version)

    def select(self, chunk, version):
        grid = self.grid
        for row in range(grid.count()):
            if tuple(grid.item(row).data(Qt.ItemDataRole.UserRole)) == (chunk, version):
                grid.setCurrentRow(row)
                # A list that was just filled has no scroll positions yet.
                QTimer.singleShot(0, self._reveal)
                return
        grid.clearSelection()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._reveal)

    def _reveal(self):
        item = self.grid.currentItem()
        if item is not None and not item.isHidden():
            self.grid.scrollToItem(item)

    def _filter(self, text):
        for row in range(self.grid.count()):
            item = self.grid.item(row)
            item.setHidden(text.casefold() not in item.toolTip().casefold())

    def _add(self, template):
        from gui.level.placing import new_level

        new_level.add(self.panel, template)

    def _menu(self, point):
        from gui.level.placing import new_level

        item, panel = self.grid.itemAt(point), self.panel
        if item is None:
            return
        chunk, version = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction(_tr("Open this level"), lambda: self._open(item)).setEnabled(
            (chunk, version) != (panel.chunk, panel.level_version)
        )
        menu.addAction(_tr("Duplicate level…"), lambda: self._add((chunk, version))).setEnabled(
            panel.can_copy(chunk, version)
        )
        if chunk in panel.new_levels and chunk != panel.linked_clone:
            menu.addAction(_tr("Level properties…"), lambda: new_level.properties(panel, chunk))
            menu.addAction(_tr("Remove level…"), lambda: new_level.remove(panel, chunk))
        menu.exec(self.grid.viewport().mapToGlobal(point))

    def _open(self, item):
        chunk, version = item.data(Qt.ItemDataRole.UserRole)
        panel = self.panel
        same = chunk == panel.chunk
        if same and version == panel.level_version:
            return
        panel.load_area(
            chunk, version=version, keep_camera=same, keep_view=panel.view_box.currentData() if same else None
        )
