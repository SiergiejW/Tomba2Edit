"""The event editor's side of a "Run native code" block: the rows painted under
the command, and its simulation played back in the viewport."""

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor

from gui import theme
from gui.i18n import tr as _tr

BLOCK_ROLE = Qt.ItemDataRole.UserRole + 2
ACTIVE_ROLE = Qt.ItemDataRole.UserRole + 3

# As the command rows are coloured (event_editor.CATEGORY / CATEGORY_LIGHT).
DARK = {
    'item': '#5aa9ff',
    'message': '#5aa9ff',
    'event': '#e0b24f',
    'if': '#e0b24f',
    'flow': '#e0b24f',
    'anim': '#7fd18b',
    'sound': '#4fd1c5',
    'camera': '#c08cff',
    'move': '#f08c4a',
    'spawn': '#e58fd0',
    'wait': '#a0a0a0',
    'timer': '#a0a0a0',
    'state': '#8a8a8a',
    'run': '#d8d8d8',
    'step': '#808080',
}
LIGHT = {
    'item': '#000080',
    'message': '#000080',
    'event': '#0000ff',
    'if': '#0000ff',
    'flow': '#0000ff',
    'anim': '#800080',
    'sound': '#008080',
    'camera': '#806000',
    'move': '#800000',
    'spawn': '#800060',
    'wait': '#c00040',
    'timer': '#c00040',
    'state': '#707070',
    'run': '#000000',
    'step': '#606060',
}


def line_height(metrics):
    return metrics.height() + 4


def paint_rows(painter, rect, metrics, rows, active, left, selected_colour, readable, ground):
    """The block's rows under its command row."""
    palette = LIGHT if theme.is_bright() else DARK
    step = line_height(metrics)
    top = rect.top() + step
    for n, row in enumerate(rows):
        line = QRectF(left, top + n * step, max(0, rect.right() - left - 4), step)
        if n in active:
            glow = QColor('#ffd54a')
            glow.setAlpha(60)
            painter.fillRect(line, glow)
        colour = (
            selected_colour if selected_colour is not None else readable(QColor(palette[row.kind]), ground)
        )
        painter.setPen(colour)
        mark = '◇ ' if row.kind == 'step' else '@>'
        text = ' :  ' * row.depth + mark + row.text
        painter.drawText(
            line,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(line.width())),
        )


def row_at(rows, rect, metrics, y):
    n = int((y - rect.top()) // line_height(metrics)) - 1
    return rows[n] if 0 <= n < len(rows) else None


def _bare(text):
    return text.lower().rstrip(':')


def matching_rows(rows, text):
    """Rows with the text of a simulation log line."""
    said = _bare(text)
    if ' is now ' in said:
        name = said.split(' is now ')[0]
        return {n for n, r in enumerate(rows) if name in _bare(r.text) and r.kind in ('event', 'state')}
    return {n for n, r in enumerate(rows) if _bare(r.text) == said}


def log_text(result):
    lines = [f'{tick / 30:5.1f} s  {text}' for tick, _kind, text in result['log']]
    moved = len(set(p for p, _ in result['path'])) > 1
    if not lines:
        lines = [
            _tr("(the preview has no name for what happened") + (_tr(', but the actor moves)') if moved else ')')
        ]
    return (
        _tr('Simulation: the game’s own routine, run on this actor\n\n')
        + '\n'.join(lines)
        + _tr('\n\n{0} ticks ({1:.1f} s): {2}.').format(
            result["ticks"], result["ticks"] / 30, result["ended"]
        )
    )


class BlockPlayer:
    """Plays one simulation result: the actor moves, the rows light up."""

    def __init__(self, editor):
        self.editor, self.result, self.row, self.tick = editor, None, None, 0
        self.timer = QTimer(editor)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.step)

    def play(self, row, result):
        self.stop()
        self.result, self.row, self.tick = result, row, 0
        self.timer.start()

    def stop(self):
        self.timer.stop()
        self._light(set())
        self.result = None

    def _light(self, rows):
        item = self.editor.actions.item(self.row) if self.row is not None else None
        if item is not None:
            item.setData(ACTIVE_ROLE, frozenset(rows))

    def step(self):
        editor, result = self.editor, self.result
        nodes = editor.drafts.get(editor.active, ())
        item = editor.actions.item(self.row) if result else None
        if result is None or item is None or self.row >= len(nodes):
            self.stop()
            return
        path, log = result['path'], result['log']
        n = min(self.tick, len(path) - 1)
        said = [e for e in log if e[0] <= self.tick]
        if said:
            rows = item.data(BLOCK_ROLE) or []
            now = set()
            for tick, _kind, text in said:
                if self.tick - tick < 20:
                    now |= matching_rows(rows, text)
            self._light(now)
            editor.status.setText(_tr('Previewing {0:.1f} s: {1}').format(self.tick / 30, said[-1][2]))
        if not editor.is_conversation():
            self._move(path, n)
            for tick, animation in result['animations']:
                if tick == self.tick:
                    editor._with_frames(
                        'self', animation, lambda r: editor.viewport.show_entity_animation(r[0], r[1])
                    )
        if self.tick >= max(len(path) - 1, log[-1][0] if log else 0) + 30:
            self.timer.stop()
            self._light(set())
            editor.status.setText(_tr('Preview done: {0}.').format(result["ended"]))
        self.tick += 1

    def _move(self, path, n):
        view = self.editor.viewport
        start = self.editor.start_position()
        if start is None or not view._shown() or (path[n] == path[0]):
            return
        view._save_base()
        position, yaw = path[n]
        view._place(position, yaw if yaw != path[0][1] else None)
