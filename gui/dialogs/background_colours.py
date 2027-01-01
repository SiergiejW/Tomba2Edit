"""Settings > 3D view background > Change the colours: a colour for every part of each background."""

import json

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gui import theme
from gui.i18n import N_, tr as _tr
from gui.widgets import mist

# In the order of the list. Which of them a background has: gui/widgets/mist.py, usual_colours().
SKY = {
    'layer4': N_('Sky: top'),
    'layer3': N_('Sky: upper part'),
    'layer2': N_('Sky: middle'),
    'layer1': N_('Sky: lower part'),
    'layer0': N_('Sky: bottom'),
    'lit': N_('Clouds in the light'),
    'mist': N_('Clouds in shade'),
    'star': N_('Stars'),
    'shot': N_('Shooting stars'),
    'beam': N_('Sunbeams'),
    'grid': N_('Grid'),
    'ground': N_('3D views without a sky'),
}
MIST = {
    'ground': N_('Background'),
    'glow': N_('Glow in the middle'),
    'lit': N_('Mist in the light'),
    'mist': N_('Mist in shade'),
    'grid': N_('Grid'),
}


def restore(settings):
    """Reads what the last run left."""
    try:
        saved = json.loads(settings.value('background_colours', '') or '{}')
        theme.own_colours = {
            name: {part: colour for part, colour in parts.items() if part in SKY | MIST and QColor(colour).isValid()}
            for name, parts in saved.items()
        }
    except (ValueError, AttributeError, TypeError):
        theme.own_colours = {}
    theme.show_grid = str(settings.value('background_grid', 'true')).lower() != 'false'


def show_grid(settings, shown):
    theme.show_grid = shown
    settings.setValue('background_grid', 'true' if shown else 'false')
    theme.repaint_views(QApplication.instance())


class BackgroundColours(QDialog):
    """The 3D views show each change at once. Cancel takes all of them back."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.before = theme.background(), {name: dict(parts) for name, parts in theme.own_colours.items()}
        self.setWindowTitle(_tr('Background colours'))
        self.box = QComboBox()
        names = dict(theme.BACKGROUNDS)
        if theme.background() not in names:  # a classic theme's own
            names = {theme.background(): theme.LABELS[theme.background()], **names}
        for name, label in names.items():
            self.box.addItem(_tr(label), name)
        self.box.setCurrentIndex(self.box.findData(theme.background()))
        self.buttons = {}
        self.list = QWidget()
        reset = QPushButton(_tr('Original colours'))
        reset.clicked.connect(self._reset)
        answer = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        answer.addButton(reset, QDialogButtonBox.ButtonRole.ResetRole)
        answer.accepted.connect(self.accept)
        answer.rejected.connect(self.reject)
        self.column = QVBoxLayout(self)
        for widget in (self.box, self.list, answer):
            self.column.addWidget(widget)
        self.box.currentIndexChanged.connect(self._show)
        self._show()

    def name(self):
        return self.box.currentData()

    def _show(self):
        """The colours of the background that is chosen in the box."""
        theme.set_background(QApplication.instance(), self.name())
        used, self.buttons = mist.colours(), {}
        rows = QWidget()
        form = QFormLayout(rows)
        for part, label in (SKY if 'layer0' in used else MIST).items():
            if part in used:
                button = self.buttons[part] = QPushButton()
                button.clicked.connect(lambda _checked, p=part: self._choose(p))
                self._paint(part, QColor.fromRgbF(*(min(max(float(v), 0.), 1.) for v in used[part])))
                form.addRow(_tr(label), button)
        self.column.replaceWidget(self.list, rows)
        self.list.deleteLater()
        self.list = rows
        self.adjustSize()

    def _paint(self, part, colour):
        swatch = QPixmap(48, 16)
        swatch.fill(colour)
        self.buttons[part].setIcon(QIcon(swatch))
        self.buttons[part].setIconSize(QSize(48, 16))
        self.buttons[part].setText(colour.name())

    def _choose(self, part):
        picker = QColorDialog(QColor(self.buttons[part].text()), self)
        kept = theme.own_colours.get(self.name(), {}).get(part)
        picker.currentColorChanged.connect(lambda colour: self.set_colour(part, colour.name()))
        if not picker.exec():
            self.set_colour(part, kept)

    def set_colour(self, part, colour):
        """`colour` is "#rrggbb", or None for the original one."""
        parts = theme.own_colours.setdefault(self.name(), {})
        if colour:
            parts[part] = colour
        else:
            parts.pop(part, None)
        if not parts:
            del theme.own_colours[self.name()]
        now = mist.colours()[part]
        self._paint(part, QColor.fromRgbF(*(min(max(float(v), 0.), 1.) for v in now)))
        theme.repaint_views(QApplication.instance())

    def _reset(self):
        theme.own_colours.pop(self.name(), None)
        self._show()

    def accept(self):
        self.settings.setValue('background_colours', json.dumps(theme.own_colours))
        super().accept()

    def reject(self):
        theme.own_colours = self.before[1]
        super().reject()
