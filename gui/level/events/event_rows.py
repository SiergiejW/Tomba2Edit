"""Draws the rows of an event script: their colours, groups and text."""

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate

from gui import theme
from gui.level.events import c_syntax, script_blocks

# Row colours by what an action does.
CATEGORY = {
    **{op: '#5aa9ff' for op in (0, 1, 2, 3, 13, 14, 40, 46, 47)},
    **{op: '#e0b24f' for op in (42, 43, 44)},
    **{op: '#7fd18b' for op in (28, 29, 30, 55, 57)},
    **{op: '#f08c4a' for op in (17, 31, 35, 36, 37, 49, 52, 54, 56, 58, 59)},
    **{op: '#c08cff' for op in (8, 21, 22, 23, 24, 25)},
    **{op: '#a0a0a0' for op in (4, 5, 6, 7, 9, 10)},
    11: '#4fd1c5',
    62: '#ff6b6b',
}

# The same, on a light ground: RPG Maker 2003's command colours.
CATEGORY_LIGHT = {
    **{op: '#000080' for op in (0, 1, 2, 3, 13, 14, 40)},
    **{op: '#008080' for op in (11, 46, 47)},
    **{op: '#0000ff' for op in (42, 43, 44)},
    **{op: '#800080' for op in (28, 29, 30, 55, 57)},
    **{op: '#800000' for op in (17, 31, 35, 36, 37, 49, 52, 54, 56, 58, 59)},
    **{op: '#806000' for op in (8, 21, 22, 23, 24, 25)},
    **{op: '#c00040' for op in (4, 5, 6, 7, 9, 10)},
    62: '#c00000',
}
ROW_ROLE = Qt.ItemDataRole.UserRole + 1
GROUP_ROLE = Qt.ItemDataRole.UserRole + 41  # position of the row in a series of animation-and-text rows
CODE_ROLE = Qt.ItemDataRole.UserRole + 40  # a line of C: whether it starts inside a comment


def row_colour(opcode):
    """A command's text colour under the theme in use."""
    if theme.is_bright():
        return CATEGORY_LIGHT.get(opcode)
    return CATEGORY.get(opcode, '#d8d8d8')


def readable(colour, ground):
    """`colour` (QColor) moved towards white or black until it is readable on `ground`. The row
    colours are chosen by theme name, and a theme's background may not match its name.
    """

    def lum(c):
        return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()

    c = QColor(colour)
    if abs(lum(c) - lum(ground)) >= 110:
        return c
    target = QColor('#ffffff') if lum(ground) < 128 else QColor('#000000')
    for step in range(1, 11):
        mixed = QColor(
            round(c.red() + (target.red() - c.red()) * step / 10),
            round(c.green() + (target.green() - c.green()) * step / 10),
            round(c.blue() + (target.blue() - c.blue()) * step / 10),
        )
        if abs(lum(mixed) - lum(ground)) >= 110:
            return mixed
    return target


class RowDelegate(QStyledItemDelegate):
    """Paints a command as RPG Maker does: "@>" then the command in its
    colour, on alternating bands. Number and jump notes stay grey."""

    def _parts(self, index):
        return index.data(ROW_ROLE)

    def paint(self, painter, option, index):
        parts = self._parts(index)
        code = index.data(CODE_ROLE)
        if code is not None:
            return self._paint_code(painter, option, index, code)
        if not parts:
            return super().paint(painter, option, index)
        number, indent, text, suffix, colour = parts
        pal = option.palette
        r = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        modern = not theme.is_grey() and theme.current_theme() in ('modern', 'modern_bright', 'modern_pink')
        if modern:
            # The modern stylesheets paint the list from the theme's own colours; the widget palette can say
            # something else entirely (the strawberry theme's is dark under a pink pane), so read the same ones.
            c = theme.colours()
            ground = (
                QColor(c['accent_dim'])
                if selected
                else QColor(theme._mix(c['panel'], c['text'], 0.06) if index.row() % 2 else c['panel'])
            )
            text_colour = QColor(c['text'])
        elif selected:
            ground = pal.highlight().color()
            text_colour = pal.highlightedText().color()
        else:
            ground = (
                QColor('#e4ecf2')
                if theme.is_grey() and index.row() % 2
                else (
                    QColor(theme._mix(pal.base().color().name(), pal.text().color().name(), 0.06))
                    if index.row() % 2 and not theme.is_grey()
                    else pal.base().color()
                )
            )
            text_colour = pal.text().color()
        painter.save()
        painter.fillRect(r, ground)
        painter.setFont(option.font)
        block = index.data(script_blocks.BLOCK_ROLE)
        full = r
        if block:
            # Only the command line takes the selection colour; its rows stay readable in their own.
            r = r.adjusted(0, 0, 0, -len(block) * script_blocks.line_height(option.fontMetrics))
            below = ground
            if selected:
                below = QColor(theme.colours()['panel']) if modern else pal.base().color()
                painter.fillRect(full.adjusted(0, r.height(), 0, 0), below)
                painter.fillRect(full.adjusted(0, r.height(), 3 - full.width(), 0), ground)
            script_blocks.paint_rows(
                painter,
                full,
                option.fontMetrics,
                block,
                index.data(script_blocks.ACTIVE_ROLE) or (),
                full.left() + 3 + option.fontMetrics.horizontalAdvance(f'{number:02d} {indent}  '),
                None,
                readable,
                below,
            )
        plain = text_colour
        dim = plain if selected else QColor('#808080')
        fm = option.fontMetrics
        x = r.left() + 3
        group = index.data(GROUP_ROLE)
        for piece, pen in (
            (f'{number:02d} ', dim),
            (indent, dim),
            ('    ' if group else '', dim),
            ('@>', plain),
            (text, plain if selected or not colour else readable(QColor(colour), ground)),
            ('   ' + suffix if suffix else '', dim),
        ):
            if not piece:
                continue
            painter.setPen(pen)
            room = r.right() - x - 4
            if room <= 0:
                break
            shown = (
                fm.elidedText(piece, Qt.TextElideMode.ElideRight, room)
                if fm.horizontalAdvance(piece) > room
                else piece
            )
            if shown != piece and not shown.endswith('…'):
                shown += '…'
            if shown != piece:
                shown = shown[:-1].rstrip() + '...'  # cut by the window: three dots
            painter.drawText(
                QRectF(x, r.top(), max(0, r.right() - x), r.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                shown,
            )
            if shown != piece:
                break
            x += fm.horizontalAdvance(piece)
        if group:
            # A bracket down the run, in the gap before "@>".
            at = r.left() + 3 + fm.horizontalAdvance(f'{number:02d} {indent}') + fm.horizontalAdvance(' ')
            top = r.center().y() if group == 'first' else full.top()
            bottom = r.center().y() if group == 'last' else full.bottom() + 1
            pen = painter.pen()
            pen.setColor(plain if selected else readable(QColor(row_colour(30)), ground))
            pen.setWidth(2)
            painter.setPen(pen)
            painter.drawLine(at, top, at, bottom)
            for end in ('first', 'last'):
                if group == end:
                    painter.drawLine(at, r.center().y(), at + fm.horizontalAdvance(' '), r.center().y())
        if option.state & QStyle.StateFlag.State_HasFocus:
            from PyQt6.QtWidgets import QStyleOptionFocusRect

            focus = QStyleOptionFocusRect()
            focus.rect = full
            focus.palette = pal
            focus.backgroundColor = ground
            focus.state = option.state
            widget = option.widget
            (widget.style() if widget else self.parent().style()).drawPrimitive(
                QStyle.PrimitiveElement.PE_FrameFocusRect, focus, painter, widget
            )
        painter.restore()

    def _paint_code(self, painter, option, index, in_comment):
        from PyQt6.QtWidgets import QStyleOptionViewItem

        blank = QStyleOptionViewItem(option)
        self.initStyleOption(blank, index)
        line, blank.text = blank.text, ''
        widget = option.widget
        style = widget.style() if widget else self.parent().style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, blank, painter, widget)
        modern = not theme.is_grey() and theme.current_theme() in ('modern', 'modern_bright', 'modern_pink')
        plain = QColor(theme.colours()['text']) if modern else option.palette.text().color()
        painter.save()
        painter.setFont(option.font)
        c_syntax.paint_line(painter, option.rect, option.fontMetrics, line, in_comment, plain)
        painter.restore()

    def sizeHint(self, option, index):
        parts = self._parts(index)
        if index.data(CODE_ROLE) is not None:
            size = super().sizeHint(option, index)
            size.setWidth(10)
            size.setHeight(script_blocks.line_height(option.fontMetrics))
            return size
        size = super().sizeHint(option, index)
        if parts:
            size.setWidth(10)  # rows take the list's width; paint() shortens what does not fit
        block = index.data(script_blocks.BLOCK_ROLE)
        size.setHeight(script_blocks.line_height(option.fontMetrics) * (1 + len(block or ())))
        return size

    def helpEvent(self, event, view, option, index):
        """A block row's tooltip shows the exact meaning of its text."""
        block = index.data(script_blocks.BLOCK_ROLE) if index.isValid() else None
        row = script_blocks.row_at(block, option.rect, option.fontMetrics, event.pos().y()) if block else None
        if row is None:
            return super().helpEvent(event, view, option, index)
        from PyQt6.QtWidgets import QToolTip

        if row.tip:
            QToolTip.showText(event.globalPos(), row.tip, view)
        else:
            QToolTip.hideText()
        return True
