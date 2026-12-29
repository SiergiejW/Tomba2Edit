"""Menus that stay open while their ticks are changed."""

from PyQt6.QtCore import QEvent, QObject, Qt


class _StayOpen(QObject):
    def eventFilter(self, menu, event):
        if (
            event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            action = menu.actionAt(event.position().toPoint())
        elif event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            action = menu.activeAction()
        else:
            return False
        if action is None or not action.isCheckable() or not action.isEnabled() or action.menu() is not None:
            return False
        if event.type() != QEvent.Type.MouseButtonPress:
            action.trigger()
        return True


def stay_open(menu):
    """A click on a tick of `menu`, or of any menu in it, leaves it open."""
    if not hasattr(menu, "_stays_open"):
        menu._stays_open = _StayOpen(menu)
        menu.installEventFilter(menu._stays_open)
    for action in menu.actions():
        if action.menu() is not None:
            stay_open(action.menu())
