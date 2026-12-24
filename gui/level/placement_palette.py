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
           ("warp_door", N_("Door with warp"), N_("Two doors that open and lead to each other: drop one, then the other")),
           ("laugh_door", N_("Laughing door"), N_("A pair of doors only a laughing Tomba gets through")),
           ("cry_door", N_("Crying door"), N_("A pair of doors only a crying Tomba gets through")),
           ("tiny_door", N_("Tiny door"), N_("A pair of small doors only a tiny Tomba gets through")),
           ("tunnel", N_("Minitta tunnel"), N_("Shrinks Tomba on the way in and brings him back to size on the way out")),
           ("fruit", N_("Laughing / Crying Fruit"), N_("A fruit that makes Tomba laugh or cry (Donglin Forest)")),
           ("prop", N_("Prop / model"), N_("Any model of the area, just to look at (chosen on drop)")),
           ("warp", N_("Warp pair"), N_("Two linked warp posts: drop one, then drop the other")),
           ("swing", N_("Swing"), N_("Tomba grabs it and swings")),
           ("barrel", N_("Wooden barrel"), N_("Tomba grabs it and swings round to its other side")),
           ("barrel_swing", N_("Tipping wooden barrel"), N_("A barrel on a beam that tips under Tomba's weight")),
           ("seesaw", N_("Seesaw"), N_("A beam between two barrels that tips when Tomba stands on it")),
           ("rope", N_("Rope"), N_("A rope to climb and swing on")),
           ("board", N_("Springboard"), N_("Throws Tomba up")),
           ("platform", N_("Swinging platform"), N_("A platform that swings into and out of the picture")),
           ("chain", N_("Hanging chain"), N_("A chain to climb and swing on")),
           ("lift", N_("Climbing swing"), N_("Swinging one way lifts it, swinging the other way lowers it")),
           ("plant", N_("Water plant"), N_("Tomba bounces off it and can grab it")),
           ("stone", N_("Stone block"), N_("Breaks when hit; an item can be hidden inside")),
           ("ice", N_("Ice block"), N_("Can be pushed and broken; an item can be frozen inside")),
           ("bundle", N_("Hanging bundle"), N_("Burning it hurts, not burning Tomba can hang on it and change sides")))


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

    def set_area(self, area):
        """Grey out, at the end of the list, what the open level's program can't run."""
        from game import machines
        from gui.level import machine_editor
        here = {m.key for m in machines.of_area(area)}
        items = [self.takeItem(0) for _ in range(self.count())]
        order = {kind: n for n, (kind, _label, _default) in enumerate(PRESETS)}
        texts = {kind: default for kind, _label, default in PRESETS}
        there = lambda item: item.data(Qt.ItemDataRole.UserRole) in machines.KEYS and item.data(Qt.ItemDataRole.UserRole) not in here
        for item in sorted(items, key=lambda i: (there(i), order[i.data(Qt.ItemDataRole.UserRole)])):
            kind = item.data(Qt.ItemDataRole.UserRole)
            if kind in machines.KEYS:
                off = there(item)
                item.setFlags(Qt.ItemFlag.NoItemFlags if off else Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                              | Qt.ItemFlag.ItemIsDragEnabled)
                item.setToolTip(f"{_tr(texts[kind])}. {machine_editor.only_in(kind)}" if off
                                else _tr('{0} - drag into the viewport').format(_tr(texts[kind])))
            self.addItem(item)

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
