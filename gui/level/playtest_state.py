"""Test run: Tomba's items, finished events and status."""
from pathlib import Path

from PyQt6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
                             QLabel, QLineEdit, QPushButton, QRadioButton, QScrollArea, QSpinBox, QTabWidget,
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
    if state.is_fresh():
        return _tr('Fresh game')
    text = _tr('{0} item change(s), {1} finished event(s), {2}').format(
        len(pairs), len(events), _tr(dict(test_state.STATUSES)[status]))
    if state.life != test_state.DEFAULT_LIFE:
        text += ', ' + _tr('{0} life').format(state.life)
    return text


def edit(parent, exe_path, state):
    """Dialog over a copy of `state`; the edited copy, or None on Cancel."""
    exe_path = str(exe_path)
    items = test_state.catalogue(exe_path)
    titles = test_state.event_titles(Path(exe_path).read_bytes())
    work = test_state.State(state.items, state.events, state.status, state.life)
    dialog = QDialog(parent)
    dialog.setWindowTitle(_tr('Tomba state'))
    dialog.resize(520, 560)
    top = QVBoxLayout(dialog)
    tabs = QTabWidget()
    search = QLineEdit()
    search.setPlaceholderText(_tr('Find by name or number…'))
    top.addWidget(search)
    item_widgets, item_rows, weapon_rows, searchable = {}, [], [], []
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
        (weapon_rows if item < 10 else item_rows).append(row)
        searchable.append((row, f'{item} {name}'.casefold()))
    event_widgets = {}
    for number in range(1, test_state.EVENT_COUNT + 1):
        title = titles.get(number)
        event_widgets[number] = QCheckBox(f'{number}  {title}' if title else str(number))
        searchable.append((event_widgets[number], event_widgets[number].text().casefold()))
    tabs.addTab(_scroll(weapon_rows), _tr('Weapons'))
    tabs.addTab(_scroll(item_rows), _tr('Items'))
    tabs.addTab(_scroll(list(event_widgets.values())), _tr('Events done'))
    status_page = QWidget()
    status_layout = QVBoxLayout(status_page)
    life = QSpinBox()
    life.setRange(1, test_state.MAX_LIFE)
    life.setToolTip(_tr('Above 8 the game only draws its 16-slot health wheel once Wormy Charles is done, so that event is finished for you.'))
    life_row = QHBoxLayout()
    life_row.addWidget(QLabel(_tr('Life')))
    life_row.addWidget(life)
    life_row.addStretch()
    status_layout.addLayout(life_row)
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
        life.setValue(work.life)

    def filter_rows(text):
        for row, name in searchable:
            row.setVisible(text.strip().casefold() in name)

    search.textChanged.connect(filter_rows)
    tabs.currentChanged.connect(lambda _: search.clear())

    def preset(complete, all_sections=False):
        section = tabs.currentIndex()
        search.clear()
        for item, widget in item_widgets.items():
            if not all_sections and section != int(item >= 10):
                continue
            quantity = 1 if complete else test_state.FRESH_ITEMS.get(item, 0)
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(quantity))
            else:
                widget.setValue(quantity)
        if all_sections or section == 2:
            for box in event_widgets.values():
                box.setChecked(complete)
        if all_sections or section == 3:
            radios[0].setChecked(True)
            life.setValue(test_state.DEFAULT_LIFE)

    presets = QHBoxLayout()
    fresh = QPushButton(_tr('Fresh game'))
    fresh.setToolTip(_tr('Reset this section only.'))
    full = QPushButton(_tr('100% complete'))
    full.setToolTip(_tr('Select everything in this section.'))
    fresh.clicked.connect(lambda: preset(False))
    full.clicked.connect(lambda: preset(True))
    presets.addWidget(QLabel(_tr('This section')))
    presets.addWidget(fresh)
    presets.addWidget(full)
    presets.addStretch()
    top.addLayout(presets)
    def tab_changed(index):
        search.setVisible(index != 3)
        full.setVisible(index != 3)
    tabs.currentChanged.connect(tab_changed)
    everything = QHBoxLayout()
    everything.addWidget(QLabel(_tr('All sections')))
    reset = QPushButton(_tr('Fresh game'))
    finish = QPushButton(_tr('100% complete'))
    reset.clicked.connect(lambda: preset(False, True))
    finish.clicked.connect(lambda: preset(True, True))
    everything.addWidget(reset)
    everything.addWidget(finish)
    everything.addStretch()
    top.addLayout(everything)
    hint = QLabel(_tr('100% grants one of each item and marks all events cleared. '
                      'Quest scripts and world changes are separate. Find Tabby! starts active in a fresh game.'))
    hint.setWordWrap(True)
    top.addWidget(hint)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    top.addWidget(buttons)
    show()
    if not dialog.exec():
        dialog.deleteLater()
        return None
    result = test_state.State({}, (), 0, life.value())
    for item, widget in item_widgets.items():
        quantity = int(widget.isChecked()) if isinstance(widget, QCheckBox) else widget.value()
        if quantity:
            result.items[item] = quantity
    result.events = {number for number, box in event_widgets.items() if box.isChecked()}
    result.status = next((flag for flag, radio in radios.items() if radio.isChecked()), 0)
    dialog.deleteLater()
    return result
