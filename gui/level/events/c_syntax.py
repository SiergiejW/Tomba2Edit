"""Colours for the decompiled C the event editor shows."""

import re

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPalette, QSyntaxHighlighter, QTextCharFormat

DARK = {
    'comment': '#6fae55',
    'string': '#f0955f',
    'number': '#8fe388',
    'keyword': '#e27be0',
    'type': '#35d6b0',
    'function': '#f2d65c',
    'field': '#79c8ff',
    'global': '#ff8f8f',
}
LIGHT = {
    'comment': '#008000',
    'string': '#a31515',
    'number': '#09734a',
    'keyword': '#8000c0',
    'type': '#0d6e8a',
    'function': '#7a5600',
    'field': '#0451a5',
    'global': '#9a3b00',
}

TOKEN = re.compile(
    r'''
    (?P<comment>//.*|/\*.*?(?:\*/|$))
  | (?P<string>"(?:\\.|[^"\\])*"|'(?:\\x[0-9a-fA-F]+|\\.|[^'\\])')
  | (?P<keyword>\b(?:if|else|for|while|do|switch|case|default|break|continue|return|goto|sizeof)\b)
  | (?P<type>\b(?:void|char|short|int|long|float|double|signed|unsigned|struct|union|enum|const|static
        |bool|byte|ushort|uint|ulong|dword|word|code|undefined[1248]?|u?int(?:8|16|32)_t|[su](?:8|16|32)
        |Tomba2\w+)\b)
  | (?P<number>\b(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?)[uUlL]*\b)
  | (?:->|\.)(?P<field>(?!\d)\w+)
  | (?P<function>\b(?!\d)\w+(?=\s*\())
  | (?P<global>\b(?:DAT|PTR|UNK|LAB|src|g)_\w+)
  | \w+
''',
    re.VERBOSE,
)


def spans(line, in_comment=False):
    """([(start, end, kind)], whether a /* comment is still open after `line`)."""
    out, at = [], 0
    if in_comment:
        end = line.find('*/')
        if end < 0:
            return ([(0, len(line), 'comment')] if line else []), True
        at = end + 2
        out.append((0, at, 'comment'))
        in_comment = False
    for m in TOKEN.finditer(line, at):
        kind = m.lastgroup
        if not kind:
            continue
        out.append((m.start(kind), m.end(kind), kind))
        text = m.group(kind)
        if kind == 'comment' and text.startswith('/*') and not (len(text) > 3 and text.endswith('*/')):
            in_comment = True
    return out, in_comment


class CHighlighter(QSyntaxHighlighter):
    def __init__(self, box):
        super().__init__(box.document())
        self.box = box
        self.links = {}  # {line: [(start, end, ...)]} of the parts in bold
        box.c_highlighter = self  # needed, because Python would delete it and the text would have no colours

    def highlightBlock(self, text):
        # The stylesheet can paint the box in a different colour than its palette, so the text
        # colour is used.
        self.box.ensurePolished()
        colours = DARK if self.box.palette().color(QPalette.ColorRole.Text).lightness() > 128 else LIGHT
        found, open_comment = spans(text, self.previousBlockState() == 1)
        self.setCurrentBlockState(int(open_comment))
        for start, end, kind in found:
            style = QTextCharFormat()
            style.setForeground(QColor(colours[kind]))
            self.setFormat(start, end - start, style)
        for start, end, *_target in self.links.get(self.currentBlock().blockNumber(), ()):
            style = QTextCharFormat(self.format(start))
            style.setFontWeight(QFont.Weight.Bold)
            self.setFormat(start, end - start, style)


def paint_line(painter, rect, metrics, line, in_comment, plain):
    """One line of C in `rect`, cut with three dots where it runs out. `plain` is
    the theme's text colour."""
    colours = DARK if plain.lightness() > 128 else LIGHT
    line = line.expandtabs(4)
    pieces, at = [], 0
    for start, end, kind in spans(line, in_comment)[0]:
        pieces += [(line[at:start], plain), (line[start:end], QColor(colours[kind]))]
        at = end
    pieces.append((line[at:], plain))
    x, right = rect.left() + 3, rect.right() - 3
    if metrics.horizontalAdvance(line) > right - x:
        right -= metrics.horizontalAdvance('...')
        cut = True
    else:
        cut = False
    for piece, colour in pieces:
        if not piece:
            continue
        shown = piece
        while shown and x + metrics.horizontalAdvance(shown) > right:
            shown = shown[:-1]
        if shown != piece and cut:
            shown += '...'
        width = metrics.horizontalAdvance(shown)
        painter.setPen(colour)
        painter.drawText(
            QRectF(x, rect.top(), width + 2, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            shown,
        )
        x += width
        if shown != piece:
            break
