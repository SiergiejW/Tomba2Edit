"""Levels > Level Map: every level as a box and every door or warp between levels as an arrow."""

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QDialog,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from game.levels import level_map
from game.levels.project_check import FIRST_AREA_CHUNK, WARNING, Problem
from game.objects import warps
from gui.i18n import N_, tr as _tr
from gui.level.browser.level_gallery import thumbnail

WIDTH, HEIGHT, PICTURE = 128, 150, 104
STEP_X, STEP_Y = 215, 200
DEAD_END = QColor("#e67e22")
MADE = QColor("#3fa45b")
CHOSEN = QColor("#d6497a")
# {area: (column, row)} of the game's own levels; new levels go in rows below.
PLACES = {
    0: (0, 2), 20: (0, 1), 14: (0, 3),
    1: (1, 2), 3: (1, 1), 9: (1, 3), 12: (1, 0), 16: (2, 3),
    2: (2, 1), 4: (3, 1), 17: (3, 0), 13: (4, 0),
    5: (3, 2), 6: (4, 2), 18: (4, 3), 10: (5, 3),
    7: (5, 1), 8: (6, 2), 11: (6, 3), 19: (6, 1),
    15: (5, 0), 21: (6, 0),
}  # fmt: skip
COLUMNS = 7
KINDS = {
    level_map.OBJECT: N_("door or warp"),
    level_map.EDGE: N_("walking out of the level"),
    level_map.LISTED: N_("door in a room's list"),
    level_map.CODE: N_("moved by the game's code"),
    level_map.MADE: N_("made in the editor"),
}


class Box(QGraphicsItem):
    def __init__(self, dialog, chunk, name, picture, dead):
        super().__init__()
        self.dialog, self.chunk, self.name, self.picture, self.dead = dialog, chunk, name, picture, dead
        self.arrows = []
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setZValue(1)

    def boundingRect(self):
        return QRectF(-WIDTH / 2 - 2, -HEIGHT / 2 - 2, WIDTH + 4, HEIGHT + 4)

    def paint(self, painter, option, widget=None):
        palette = self.dialog.palette()
        rect = QRectF(-WIDTH / 2, -HEIGHT / 2, WIDTH, HEIGHT)
        pen = QPen(CHOSEN if self.isSelected() else DEAD_END if self.dead else palette.mid().color())
        pen.setWidthF(2.5 if self.isSelected() or self.dead else 1)
        painter.setPen(pen)
        painter.setBrush(palette.base())
        painter.drawRoundedRect(rect, 6, 6)
        spot = QRectF(-PICTURE / 2, -HEIGHT / 2 + 6, PICTURE, PICTURE)
        if self.picture is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(spot, self.picture, QRectF(self.picture.rect()))
        painter.setPen(palette.text().color())
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        text = QRectF(rect.left() + 4, spot.bottom() + 2, WIDTH - 8, rect.bottom() - spot.bottom() - 4)
        painter.drawText(text, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.name)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            for arrow in self.arrows:
                arrow.route()
        return super().itemChange(change, value)

    def mouseDoubleClickEvent(self, event):
        self.dialog.open_level(self.chunk)


class Arrow(QGraphicsPathItem):
    """The line between two levels, with a head at each end that Tomba can reach."""

    def __init__(self, a, b, there, back, made):
        super().__init__()
        self.a, self.b, self.there, self.back, self.made = a, b, there, back, made
        self.heads = []
        for box in (a, b):
            box.arrows.append(self)
        self.route()

    @staticmethod
    def _edge(box, towards):
        """Where the line from the middle of `box` towards a point leaves it."""
        centre, d = box.pos(), towards - box.pos()
        scale = min(
            (WIDTH / 2 + 3) / abs(d.x()) if d.x() else math.inf, (HEIGHT / 2 + 3) / abs(d.y()) if d.y() else math.inf
        )
        return centre + d * min(scale, 1)

    def route(self):
        a, b = self.a.pos(), self.b.pos()
        d = b - a
        bend = (a + b) / 2 + QPointF(-d.y(), d.x()) * (0.0 if math.hypot(d.x(), d.y()) < 1.2 * STEP_X else 0.14)
        start, end = self._edge(self.a, bend), self._edge(self.b, bend)
        path = QPainterPath(start)
        path.quadTo(bend, end)
        self.prepareGeometryChange()
        self.setPath(path)
        self.heads = [
            self._head(point, bend) for point, shown in ((end, self.there), (start, self.back)) if shown
        ]

    @staticmethod
    def _head(tip, origin):
        d = tip - origin
        d /= math.hypot(d.x(), d.y()) or 1
        side = QPointF(-d.y(), d.x())
        return QPolygonF([tip, tip - d * 12 + side * 5, tip - d * 12 - side * 5])

    def boundingRect(self):
        return super().boundingRect().adjusted(-8, -8, 8, 8)

    def paint(self, painter, option, widget=None):
        near = self.a.isSelected() or self.b.isSelected()
        colour = QColor(CHOSEN if near else MADE if self.made else self.a.dialog.palette().text().color())
        colour.setAlpha(255 if near or self.made else 120)
        painter.setPen(QPen(colour, 2.5 if near else 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.path())
        painter.setBrush(colour)
        for head in self.heads:
            painter.drawPolygon(head)


class View(QGraphicsView):
    def __init__(self, scene):
        super().__init__(scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.fitted = False

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        if 0.15 < self.transform().m11() * factor < 4:
            self.scale(factor, factor)
            self.fitted = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.fitted:
            self.fitInView(self.scene().itemsBoundingRect(), Qt.AspectRatioMode.KeepAspectRatio)


class LevelMap(QDialog):
    """names: {chunk: name} of the levels, ways: level_map.ways() between them."""

    def __init__(self, window, names, ways, versions=None):
        super().__init__(window)
        self.window_, self.names, self.ways = window, names, ways
        self.setWindowTitle(_tr("Level Map"))
        self.resize(1280, 760)
        no_way_out, no_way_in = level_map.dead_ends(list(names), ways)
        self.no_way_out, self.no_way_in = set(no_way_out), set(no_way_in)

        scene = QGraphicsScene(self)
        self.boxes, extra = {}, 0
        for chunk, name in names.items():
            place = PLACES.get(chunk - FIRST_AREA_CHUNK)
            if place is None:
                place, extra = (extra % COLUMNS, 4 + extra // COLUMNS), extra + 1
            picture = thumbnail(chunk, (versions or {}).get(chunk, 0))
            box = Box(self, chunk, name, picture, chunk in self.no_way_out | self.no_way_in)
            box.setPos(place[0] * STEP_X, place[1] * STEP_Y)
            scene.addItem(box)
            self.boxes[chunk] = box
        pairs = {}
        for way in ways:
            pairs.setdefault(tuple(sorted((way.chunk, way.to))), []).append(way)
        for (a, b), between in pairs.items():
            made = any(way.kind == level_map.MADE for way in between)
            there, back = any(w.chunk == a for w in between), any(w.chunk == b for w in between)
            scene.addItem(Arrow(self.boxes[a], self.boxes[b], there, back, made))
        scene.selectionChanged.connect(self._show_level)
        self.view = View(scene)

        self.title = QLabel()
        self.title.setWordWrap(True)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(self._open_way)
        self.open_button = QPushButton(_tr("Open Level"))
        self.open_button.clicked.connect(lambda: self.open_level(self._chosen()))
        note = QLabel(
            _tr(
                "Orange: no way in or no way out was found. The story can still move Tomba there. Green: made in "
                "the editor. The cursed and purified versions of a level are one box. Drag the boxes to arrange them. Double-click a level or an exit to open it."
            )
        )
        note.setWordWrap(True)
        side = QWidget()
        column = QVBoxLayout(side)
        column.addWidget(self.title)
        column.addWidget(self.list, 1)
        column.addWidget(note)
        buttons = QHBoxLayout()
        buttons.addWidget(self.open_button)
        buttons.addStretch(1)
        close = QPushButton(_tr("Close"))
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        column.addLayout(buttons)
        split = QSplitter()
        split.addWidget(self.view)
        split.addWidget(side)
        split.setSizes([960, 320])
        layout = QVBoxLayout(self)
        layout.addWidget(split)
        self._show_level()

    def _chosen(self):
        return next((chunk for chunk, box in self.boxes.items() if box.isSelected()), None)

    def _show_level(self):
        chunk = self._chosen()
        self.list.clear()
        self.open_button.setEnabled(chunk is not None)
        if chunk is None:
            dead = [self.names[c] for c in self.names if c in self.no_way_in | self.no_way_out]
            self.title.setText(_tr("Select a level to see where it leads."))
            for name in dead:
                self.list.addItem(_tr("No way in or out: {0}").format(name))
            return
        title = f"<b>{self.names[chunk]}</b>"
        if chunk in self.no_way_in:
            title += "<br>" + _tr("No door or warp to this level was found.")
        if chunk in self.no_way_out:
            title += "<br>" + _tr("No door or warp out of this level was found.")
        self.title.setText(title)
        for way in self.ways:
            if chunk not in (way.chunk, way.to):
                continue
            out = way.chunk == chunk
            text = (_tr("To {0}") if out else _tr("From {0}")).format(self.names[way.to if out else way.chunk])
            section = warps.SECTIONS.get((way.to - FIRST_AREA_CHUNK, way.arrival))
            if section:
                text += f", {section}"
            item = QListWidgetItem(f"{text}\n{_tr(KINDS[way.kind])}")
            item.setData(Qt.ItemDataRole.UserRole, way)
            self.list.addItem(item)

    def _open_way(self, item):
        way = item.data(Qt.ItemDataRole.UserRole)
        if way is not None:
            self.window_.show_problem(Problem(WARNING, "", "", way.chunk, way.place or ("level",)))

    def open_level(self, chunk):
        if chunk is not None:
            self.window_.show_problem(Problem(WARNING, "", "", chunk, ("level",)))
