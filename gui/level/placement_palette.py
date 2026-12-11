"""Small, draggable isometric presets for native level pickups."""
from PyQt6.QtCore import QMimeData, QPoint, QSize, Qt
from PyQt6.QtGui import QDrag, QIcon
from PyQt6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem
from gui.i18n import tr as _tr

MIME = "application/x-tomba2-pickup"
PRESETS = (("chest", "Chest", "Red chest"),
           ("crystal", "Crystal", "100 AP crystal"),
           ("item", "Item", "Red Key"),
           ("apple", "Health", "Red apple"),
           ("weapon", "Weapon", "Wooden Boomerang"),
           ("npc", "NPC", "New NPC (model chosen on drop)"),
           ("enemy", "Enemy", "Another of one of the area's creatures (chosen on drop)"),
           ("copy", "Copy object", "Another of the selected object, or one chosen on drop"),
           ("sign", "Signpost", "New signpost with your text (edits a selected custom one)"),
           ("warp", "Warp pair", "Two linked warp posts: drop one, then drop the other"))


def preset_icon(kind):
    """Shared palette art, bundled with the app."""
    from icons import icons
    kind = {"enemy": "npc", "sign": "item", "warp": "item"}.get(kind, kind)
    return QIcon(getattr(icons, "icon_palette_" + kind, icons.icon_palette_item))


class PlacementPalette(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("placementPalette")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(False)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(88, 72))
        self.setGridSize(QSize(132, 112))
        self.setMinimumHeight(92)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setToolTip(_tr("Drag a preset into the level. Change its contents or type in Selected."))
        for kind, label, default in PRESETS:
            item = QListWidgetItem(preset_icon(kind), label, self)
            item.setData(Qt.ItemDataRole.UserRole, kind)
            item.setToolTip(_tr('{0} — drag into the viewport').format(default))

    def startDrag(self, actions):
        item = self.currentItem()
        if item is None:
            return
        mime = QMimeData()
        mime.setData(MIME, item.data(Qt.ItemDataRole.UserRole).encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(self.iconSize()))
        drag.setHotSpot(QPoint(44, 52))
        drag.exec(Qt.DropAction.CopyAction)
