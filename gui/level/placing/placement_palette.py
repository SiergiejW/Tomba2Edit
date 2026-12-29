"""Small, draggable isometric presets for native level pickups."""

from PyQt6.QtCore import QMimeData, QPoint, QSize, Qt
from PyQt6.QtGui import QDrag, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem
from gui.i18n import tr as _tr, N_

MIME = "application/x-tomba2-pickup"
OUTSIDE = Qt.ItemDataRole.UserRole + 1  # whether the open level has to be given it first
PRESETS = (
    ("chest", N_("Chest"), N_("Red chest")),
    ("crystal", N_("Crystal"), N_("100 AP crystal")),
    ("item", N_("Item"), N_("Red Key")),
    ("apple", N_("Health"), N_("Red apple")),
    ("weapon", N_("Weapon"), N_("Wooden Boomerang")),
    ("npc", N_("NPC"), N_("New NPC (model chosen on drop)")),
    ("armadillo", N_("Armadillo"), N_("Rolls into a ball and charges at Tomba")),
    ("spiker", N_("Flying spiker"), N_("Flies and hurts Tomba with its spike; Tomba can grab it")),
    ("banshee", N_("Banshee"), N_("Flies around its position and dives at Tomba")),
    ("lava_blob", N_("Capper"), N_("Hops; Tomba can jump on it")),
    ("koma_town", N_("Koma pig (town)"), N_("Attacks Tomba when he comes near")),
    ("koma_mine", N_("Koma pig (mine)"), N_("Attacks Tomba when he comes near")),
    ("koma_ranch", N_("Koma pig (ranch)"), N_("Attacks Tomba when he comes near")),
    ("koma_pig", N_("Koma pig (forest)"), N_("Flies and throws its weapon at Tomba")),
    ("sea_pig", N_("Swimming Koma pig"), N_("Swims at its starting height and attacks Tomba")),
    ("ice_pig", N_("Big ice pig"), N_("Throws balls of ice; an item can be hidden inside")),
    ("toradako", N_("Toradako"), N_("A striped octopus that hops and jumps at Tomba")),
    ("crab", N_("Crab"), N_("Walks sideways and snaps at Tomba")),
    ("red_bird", N_("Red Kokka bird"), N_("Sits still and dives at Tomba")),
    ("blue_bird", N_("Blue Kokka bird"), N_("Flies back and forth over its position")),
    ("flame", N_("Wandering flame"), N_("Flies around its position and burns")),
    ("anemone", N_("Sucking anemone"), N_("A sea anemone that pulls Tomba in and spits him out")),
    ("fire_anemone", N_("Fire anemone"), N_("A sea anemone that spits fire")),
    ("sign", N_("Signpost"), N_("New signpost with your text (edits a selected custom one)")),
    (
        "warp_door",
        N_("Door with warp"),
        N_("Two doors that open and lead to each other: drop one, then the other"),
    ),
    ("laugh_door", N_("Laughing door"), N_("A pair of doors that only a laughing Tomba can use")),
    ("cry_door", N_("Crying door"), N_("A pair of doors that only a crying Tomba can use")),
    ("tiny_door", N_("Tiny door"), N_("A pair of small doors that only a tiny Tomba can use")),
    (
        "tunnel",
        N_("Minitta tunnel"),
        N_("Shrinks Tomba on the way in and brings him back to size on the way out"),
    ),
    (
        "fruit",
        N_("Laughing / Crying Fruit"),
        N_("A fruit with a face: laughing, crying or plain, on the ground or on a rope"),
    ),
    ("prop", N_("Prop / model"), N_("Any model of the area, without collision (chosen on drop)")),
    ("warp", N_("Warp pair"), N_("Two linked warp posts: drop one, then drop the other")),
    ("swing", N_("Swing"), N_("Tomba grabs it and swings")),
    ("barrel", N_("Wooden barrel"), N_("Tomba grabs it and swings to its other side")),
    ("barrel_swing", N_("Tipping wooden barrel"), N_("A barrel on a beam that tips under Tomba's weight")),
    ("seesaw", N_("Seesaw"), N_("A beam between two barrels that tips when Tomba stands on it")),
    ("rope", N_("Pole"), N_("A pole to climb and swing on")),
    ("board", N_("Springboard"), N_("A board that bends under Tomba")),
    ("platform", N_("Swinging platform"), N_("A platform that swings along the path with Tomba "
                                             "on it")),
    ("chain", N_("Hanging chain"), N_("A chain to climb and swing on")),
    ("lift", N_("Climbing swing"), N_("Swinging one way lifts it, swinging the other way lowers it")),
    ("plant", N_("Water plant"), N_("Tomba bounces off it and can grab it")),
    ("stone", N_("Stone block"), N_("Breaks when hit; an item can be hidden inside")),
    ("ice", N_("Ice block"), N_("Can be pushed and broken; an item can be frozen inside")),
    (
        "bundle",
        N_("Hanging grab point"),
        N_("Hurts Tomba while it burns; otherwise he can hang on it and change sides"),
    ),
    (
        "snowball",
        N_("Snowball"),
        N_("A ball of snow, small or big, or a dome of it; an item can be hidden inside"),
    ),
    ("egg", N_("Egg"), N_("An egg to throw or break; an item can be hidden inside")),
    ("spike", N_("Spiked chestnut"), N_("Its spike hurts and holds Tomba")),
    ("plank", N_("Tilting plank"), N_("A plank that tilts under Tomba")),
    ("icicle", N_("Ice pillar"), N_("A pillar of ice to climb")),
    ("ap_chest", N_("AP chest"), N_("Opens if Tomba has enough AP and gives him an item")),
    ("flower", N_("Magic flower"), N_("Blooms when watered and gives an item")),
    ("bar", N_("Bar to swing on"), N_("Tomba hangs on it and swings; short, medium or long")),
    ("antler", N_("Horn to swing on"), N_("A horn on a wall: Tomba hangs on it and swings")),
    ("pull_rope", N_("Rope to pull"), N_("Breaks when Tomba hangs on it; an item can be hidden "
                                         "inside")),
    ("peg", N_("Peg to hammer in"), N_("Can be hit into the ground with a hammer; an item can be "
                                       "hidden inside")),
    ("vine", N_("Vine ladder"), N_("A long ladder of vines Tomba climbs up and down")),
    ("mushroom", N_("Mushroom to hit"), N_("Shakes when hit with a hammer; an item can be hidden inside")),
    ("hive", N_("Swinging cocoon"), N_("Swings on its own; Tomba can hang on it")),
    ("scales", N_("Basket balance"), N_("Two baskets on an arm: one sinks under Tomba, the other rises")),
    ("geyser", N_("Geyser with a platform"), N_("Lifts Tomba on its platform and throws him up")),
    ("hammer", N_("Turning hammer"), N_("Turns when hit; an item can be hidden inside")),
    ("ball", N_("Snowball to roll in"), N_("Tomba can push it, or get inside and roll")),
    (
        "bridge",
        N_("Bridge that falls apart"),
        N_("Its boards fall under Tomba and return when he is far away"),
    ),
    ("drum", N_("Trampoline"), N_("Throws Tomba up when he lands on it")),
    ("save", N_("Save point"), N_("A sign where the game can be saved")),
)


def preset_icon(kind):
    """Shared palette art, bundled with the app."""
    from icons import icons

    kind = {"warp": "warp_pair"}.get(kind, kind)
    return QIcon(getattr(icons, "icon_palette_" + kind, icons.icon_palette_item))


BADGE = 48  # of an icon 176 wide


def outside_icon(kind):
    """The preset's art with a red plus at its upper right: the open level doesn't have it yet."""
    from gui.level.drawing import pixel_icons

    icon = preset_icon(kind)
    art = QPixmap(icon.pixmap(icon.availableSizes()[0]))
    painter = QPainter(art)
    painter.drawPixmap(art.width() - BADGE, 0, pixel_icons.pixmap('plus', BADGE))
    painter.end()
    return QIcon(art)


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

    def set_area(self, area, welcome=False, outside=()):
        """Grey out, at the end of the list, what the open level can't have. welcome: whether it takes objects of
        other levels (game/objects/guests.py); outside: what it has to be given first."""
        from game.objects import machines
        from gui.level.placing import machine_editor

        here = {m.key for m in machines.of_area(area)}
        items = [self.takeItem(0) for _ in range(self.count())]
        order = {kind: n for n, (kind, _label, _default) in enumerate(PRESETS)}
        # the open level's own kind of Koma pig ahead of the others
        pigs = sorted(machines.KOMA_PIGS, key=lambda kind: (kind not in here, order[kind]))
        order.update(zip(pigs, sorted(order[kind] for kind in pigs)))
        texts = {kind: default for kind, _label, default in PRESETS}
        there = (
            lambda item: not welcome
            and item.data(Qt.ItemDataRole.UserRole) in machines.KEYS
            and item.data(Qt.ItemDataRole.UserRole) not in here
        )
        for item in sorted(items, key=lambda i: (there(i), order[i.data(Qt.ItemDataRole.UserRole)])):
            kind = item.data(Qt.ItemDataRole.UserRole)
            plus = kind in outside and not there(item)
            item.setIcon(outside_icon(kind) if plus else preset_icon(kind))
            item.setData(OUTSIDE, plus)
            if kind in machines.KEYS:
                off = there(item)
                item.setFlags(
                    Qt.ItemFlag.NoItemFlags
                    if off
                    else Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsDragEnabled
                )
                source = machine_editor.comes_from(area, kind)
                item.setToolTip(
                    f"{_tr(texts[kind])}. {machine_editor.not_here(kind)}"
                    if off
                    else "\n".join(
                        filter(
                            None,
                            (
                                _tr('{0} - drag into the viewport').format(_tr(texts[kind])),
                                source if plus else None,
                            ),
                        )
                    )
                )
            elif kind in outside:
                item.setToolTip(
                    "\n".join(
                        (
                            _tr('{0} - drag into the viewport').format(_tr(texts[kind])),
                            _tr("This level doesn't have this model yet. It is copied from "
                                "another level."),
                        )
                    )
                )
            else:
                item.setToolTip(_tr('{0} - drag into the viewport').format(_tr(texts[kind])))
            self.addItem(item)

    def startDrag(self, actions):
        item = self.currentItem()
        if item is None:
            return
        mime = QMimeData()
        mime.setData(MIME, item.data(Qt.ItemDataRole.UserRole).encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(preset_icon(item.data(Qt.ItemDataRole.UserRole)).pixmap(self.iconSize()))
        drag.setHotSpot(QPoint(33, 39))
        drag.exec(Qt.DropAction.CopyAction)
