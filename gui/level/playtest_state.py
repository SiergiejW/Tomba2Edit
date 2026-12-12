"""Test run: Tomba's items, finished events and status."""
from pathlib import Path

from PyQt6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
                             QLabel, QPushButton, QRadioButton, QScrollArea, QSpinBox, QTabWidget,
                             QVBoxLayout, QWidget)
from game import test_state
from gui.i18n import tr as _tr


def _scroll(rows):
    inner = QWidget()
    layout = QVBoxLayout(inner)
    for row in rows:
        layout.addWidget(row)
    layout.addStretch()
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(inner)
    return area


def summary(state):
    pairs, events, status = state.changes()
    if not (pairs or events or status):
        return _tr('Fresh game')
    return _tr('{0} item change(s), {1} finished event(s), {2}').format(
        len(pairs), len(events), _tr(dict(test_state.STATUSES)[status]))


def edit(parent, exe_path, state):
    """Dialog over a copy of `state`; the edited copy, or None on Cancel."""
    exe_path = str(exe_path)
    items = test_state.catalogue(exe_path)
    titles = test_state.event_titles(Path(exe_path).read_bytes())
    work = test_state.State(state.items, state.events, state.status)
    dialog = QDialog(parent)
    dialog.setWindowTitle(_tr('Tomba state'))
    dialog.resize(520, 560)
    top = QVBoxLayout(dialog)
    tabs = QTabWidget()
    item_widgets, item_rows = {}, []
    for item, name, stackable in items:
        if stackable:
            widget = QSpinBox()
            widget.setRange(0, test_state.MAX_QUANTITY)
            widget.setPrefix(_tr('Quantity') + '  ')
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(QLabel(f'{item}  {name}'), 1)
            line.addWidget(widget)
        else:
            widget = row = QCheckBox(f'{item}  {name}')
        item_widgets[item] = widget
        item_rows.append(row)
    event_widgets = {}
    for number in range(1, test_state.EVENT_COUNT + 1):
        title = titles.get(number)
        event_widgets[number] = QCheckBox(f'{number}  {title}' if title else str(number))
    tabs.addTab(_scroll(item_rows), _tr('Items'))
    tabs.addTab(_scroll(list(event_widgets.values())), _tr('Events done'))
    status_page = QWidget()
    status_layout = QVBoxLayout(status_page)
    group = QButtonGroup(dialog)
    radios = {}
    for flag, label in test_state.STATUSES:
        radio = QRadioButton(_tr(label))
        group.addButton(radio)
        status_layout.addWidget(radio)
        radios[flag] = radio
    status_layout.addStretch()
    tabs.addTab(status_page, _tr('Status'))
    top.addWidget(tabs)

    def show():
        for item, widget in item_widgets.items():
            quantity = work.items.get(item, 0)
            if isinstance(widget, QCheckBox):
                widget.setChecked(quantity > 0)
            else:
                widget.setValue(quantity)
        for number, box in event_widgets.items():
            box.setChecked(number in work.events)
        radios.get(work.status, radios[0]).setChecked(True)

    def preset(complete):
        if complete:
            work.complete(items)
        else:
            work.fresh()
        show()

    presets = QHBoxLayout()
    fresh = QPushButton(_tr('Fresh game'))
    fresh.setToolTip(_tr('Items and events as a new game starts them.'))
    full = QPushButton(_tr('100% complete'))
    full.setToolTip(_tr('Every item (one of each) and every event finished.'))
    fresh.clicked.connect(lambda: preset(False))
    full.clicked.connect(lambda: preset(True))
    presets.addWidget(fresh)
    presets.addWidget(full)
    presets.addStretch()
    top.addLayout(presets)
    top.addWidget(QLabel(_tr('Event 1 starts started in a new game; unchecked events are left as the game has them.')))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    top.addWidget(buttons)
    show()
    if not dialog.exec():
        return None
    result = test_state.State({}, (), 0)
    for item, widget in item_widgets.items():
        quantity = int(widget.isChecked()) if isinstance(widget, QCheckBox) else widget.value()
        if quantity:
            result.items[item] = quantity
    result.events = {number for number, box in event_widgets.items() if box.isChecked()}
    result.status = next((flag for flag, radio in radios.items() if radio.isChecked()), 0)
    return result
