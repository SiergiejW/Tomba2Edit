"""Tables that select whole rows also highlight the whole row under the mouse.

Qt itself highlights only the cell under the mouse.
"""

from PyQt6.QtCore import QEvent, QObject, QRect
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate, QTableView


HOVERED = QStyle.StateFlag.State_MouseOver
NOT_HOVERED = ~HOVERED  # made once: it is slow, and a long table needs it for each cell


class RowHoverDelegate(QStyledItemDelegate):
    """Use this as the base of a delegate for one column of such a table."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        hover = getattr(option.widget, 'row_hover', None)
        if hover is None:
            return
        if index.row() == hover.row:
            option.state |= HOVERED
        else:
            option.state &= NOT_HOVERED


class RowHover(QObject):
    def __init__(self, table):
        super().__init__(table)
        self.table, self.row = table, -1
        table.viewport().installEventFilter(self)
        table.verticalScrollBar().valueChanged.connect(self._scrolled)

    def eventFilter(self, _viewport, event):
        kind = event.type()
        if kind in (QEvent.Type.HoverEnter, QEvent.Type.HoverMove):
            self._set(self.table.rowAt(int(event.position().y())))
        elif kind in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
            self._set(-1)
        return False

    def _scrolled(self, *_):
        if self.row >= 0:
            self._set(self.table.rowAt(self.table.viewport().mapFromGlobal(QCursor.pos()).y()))

    def _set(self, row):
        if row == self.row:
            return
        old, self.row = self.row, row
        view = self.table.viewport()
        for each in (old, row):
            if each >= 0:
                top, height = self.table.rowViewportPosition(each), self.table.rowHeight(each)
                view.update(QRect(0, top, view.width(), height))


def whole_rows(view):
    """Select whole rows, and in a table highlight them under the mouse."""
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    if isinstance(view, QTableView):
        view.row_hover = RowHover(view)
        view.setItemDelegate(RowHoverDelegate(view))
