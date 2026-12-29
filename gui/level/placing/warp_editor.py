"""Dialogs shared by creating and editing reciprocal exits."""

from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QRadioButton,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSpinBox,
)

from game.levels import area_settings, town_clone
from game.objects import warp_posts
from gui.i18n import tr as _tr
from gui.level.scene.axes import view_point


def _dialog(parent, title):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    form = QFormLayout(dialog)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return dialog, form, buttons


def arrivals(parent, exe, template, outbound, inbound):
    dialog, form, buttons = _dialog(parent, _tr('Edit two-way exit'))
    choices = []
    for label, area, selected in (
        (_tr('Enter {0} (clone)').format(town_clone.TEMPLATES[template]), template, outbound),
        (_tr('Return to Coal Mining Town'), 2, inbound),
    ):
        box = QComboBox()
        for number, x, y, z, flags, section in area_settings.arrivals(exe, area):
            box.addItem(f'#{number}  {section or town_clone.TEMPLATES[area]}  ({x}, {y}, {z})', number)
        box.setCurrentIndex(box.findData(selected))
        if box.currentIndex() < 0:
            raise ValueError(_tr('Select an arrival point in the destination area.'))
        form.addRow(label, box)
        choices.append(box)
    form.addRow(buttons)
    if dialog.exec():
        return tuple(box.currentData() for box in choices)


def ask_kind(parent, levels, title=None, question=None, after=None):
    """Where the other post goes: 'here', the data of one of `levels` ([(name, data)]), or None."""
    dialog, form, buttons = _dialog(parent, title or _tr('Add warp pair'))
    form.addRow(QLabel(question or _tr("Destination of the warp post")))
    here = QRadioButton(_tr('In this level'))
    far = QRadioButton(_tr('In another level:'))
    here.setChecked(True)
    far.setEnabled(bool(levels))
    box = QComboBox()
    for name, data in levels:
        box.addItem(name, data)
    box.setEnabled(False)
    far.toggled.connect(box.setEnabled)
    form.addRow(here)
    form.addRow(far, box)
    hint = QLabel(
        after
        or _tr(
            "The other level then opens. Drop Warp pair there, at the position of the second "
            "post."
        )
    )
    hint.setWordWrap(True)
    form.addRow(hint)
    form.addRow(buttons)
    if dialog.exec():
        return box.currentData() if far.isChecked() else 'here'


def posts(parent, scene, positions):
    dialog, form, buttons = _dialog(parent, _tr('Edit warp pair'))
    form.addRow(QLabel(_tr("Using either post moves Tomba to the other.")))
    rows = []
    for label, position in zip((_tr('First post'), _tr('Return post')), positions):
        layout = QHBoxLayout()
        coordinates = []
        for axis, value in zip('XYZ', position):
            box = QSpinBox()
            box.setRange(-32768 + (warp_posts.LANDING if axis == 'Y' else 0), 32767)
            box.setPrefix(axis + '  ')
            box.setValue(round(value))
            layout.addWidget(box)
            coordinates.append(box)
        form.addRow(label, layout)
        rows.append(coordinates)
    form.addRow(buttons)
    while dialog.exec():
        try:
            spots = []
            for row in rows:
                point = view_point(tuple(box.value() for box in row))
                spots.append((view_point(point), scene.pickup_position(point, view=None)[1]))
            if spots[0][0] == spots[1][0]:
                raise ValueError(_tr('Place the two posts at different positions.'))
            return spots
        except ValueError as exc:
            QMessageBox.information(parent, dialog.windowTitle(), str(exc))
