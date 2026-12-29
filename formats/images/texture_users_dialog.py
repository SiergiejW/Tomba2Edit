"""The window listing what draws a texture, each line a jump to it."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from gui.i18n import tr as _tr

ROLE = Qt.ItemDataRole.UserRole


def fragment(user):
    """What of the file `user` is, in words."""
    if user.kind == "SPRT":
        return f"{_tr('sprite {0}').format(user.ref[0])} · {_tr('piece {0}').format(user.ref[1])}"
    if user.kind == "BGMP":
        return _tr("tile ({0}, {1})").format(*user.ref) + (f" ×{user.uses}" if user.uses > 1 else "")
    owner = _tr("entry {0}") if user.kind == "MDAT" else _tr("part {0}")
    return f"{owner.format(user.owner)} · #{user.ref}"


class TextureUsersDialog(QDialog):
    """Stays open beside the window, so one user after another can be looked at."""

    chosen = pyqtSignal(object)         # texture_users.User

    def __init__(self, files, parent=None):
        """`files`: [(name of the file with its area, its icon, [User])]."""
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(_tr("What uses this texture"))
        self.resize(620, 460)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels([_tr("File"), _tr("CLUT")])
        self.tree.setUniformRowHeights(True)
        for name, icon, users in files:
            top = QTreeWidgetItem(self.tree, [f"{name} ({len(users)})"])
            top.setIcon(0, icon)
            top.setData(0, ROLE, users[0])
            for user in users:
                row = QTreeWidgetItem(top, [fragment(user), f"0x{user.clut:X}"])
                row.setData(0, ROLE, user)
                if user.shown:          # drawn with the palette the atlas shows
                    font = row.font(0)
                    font.setBold(True)
                    row.setFont(0, font)
        self.tree.setColumnWidth(0, 460)
        if len(files) == 1:
            self.tree.expandAll()
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemActivated.connect(self._go)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        show = buttons.addButton(_tr("Show"), QDialogButtonBox.ButtonRole.ActionRole)
        show.clicked.connect(self._go)
        buttons.rejected.connect(self.close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tree)
        layout.addWidget(buttons)

    def _go(self, *_args):
        item = self.tree.currentItem()
        if item is not None:
            self.chosen.emit(item.data(0, ROLE))
