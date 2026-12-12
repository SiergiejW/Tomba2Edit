"""Dialogs shared by creating and editing reciprocal exits."""
from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                             QHBoxLayout, QLabel, QMessageBox, QSpinBox)

from game import area_settings, town_clone, warp_posts
from gui.i18n import tr as _tr
from gui.level.level_scene import view_point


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
            (_tr('Return to Coal Mining Town'), 2, inbound)):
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


def posts(parent, scene, positions):
    dialog, form, buttons = _dialog(parent, _tr('Edit warp pair'))
    form.addRow(QLabel(_tr('Using either post takes you to the other.')))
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
                projected, plane = scene.pickup_position(point, view=None)
                spots.append((view_point(projected), plane))
            if spots[0][0] == spots[1][0]:
                raise ValueError(_tr('Place the two posts at different positions.'))
            return spots
        except ValueError as exc:
            QMessageBox.information(parent, dialog.windowTitle(), str(exc))
