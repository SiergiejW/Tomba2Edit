"""Small, draggable isometric presets for native level pickups."""
from PyQt6.QtCore import QMimeData, QPoint, QSize, Qt
from PyQt6.QtGui import QDrag, QIcon
from PyQt6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem
from gui.i18n import tr as _tr, N_

MIME = "application/x-tomba2-pickup"
PRESETS = (("chest", N_("Chest"), N_("Red chest")),
           ("crystal", N_("Crystal"), N_("100 AP crystal")),
           ("item", N_("Item"), N_("Red Key")),
           ("apple", N_("Health"), N_("Red apple")),
           ("weapon", N_("Weapon"), N_("Wooden Boomerang")),
           ("npc", N_("NPC"), N_("New NPC (model chosen on drop)")),
           ("enemy", N_("Enemy"), N_("Another of one of the area's creatures (chosen on drop)")),
           ("sign", N_("Signpost"), N_("New signpost with your text (edits a selected custom one)")),
           ("door", N_("Laughing and Crying Doors"), N_("A door that makes Tomba laugh or cry (Donglin Forest)")),
           ("prop", N_("Prop / model"), N_("Any model of the area, just to look at (chosen on drop)")),
           ("warp", N_("Warp pair"), N_("Two linked warp posts: drop one, then drop the other")))


def preset_icon(kind):
    """Shared palette art, bundled with the app."""
    from icons import icons
    kind = {"warp": "warp_pair"}.get(kind, kind)
    return QIcon(getattr(icons, "icon_palette_" + kind, icons.icon_palette_item))


class PlacementPalette(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("placementPalette")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(66, 54))
        self.setGridSize(QSize(96, 86))
        self.setWordWrap(True)
        self.setMinimumHeight(80)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setToolTip(_tr("Drag a preset into the level. Change its contents or type in Selected."))
        for kind, label, default in PRESETS:
            item = QListWidgetItem(preset_icon(kind), _tr(label), self)
            item.setData(Qt.ItemDataRole.UserRole, kind)
            item.setToolTip(_tr('{0} - drag into the viewport').format(_tr(default)))

    def startDrag(self, actions):
        item = self.currentItem()
        if item is None:
            return
        mime = QMimeData()
        mime.setData(MIME, item.data(Qt.ItemDataRole.UserRole).encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(self.iconSize()))
        drag.setHotSpot(QPoint(33, 39))
        drag.exec(Qt.DropAction.CopyAction)
