"""Test run: Tomba's items, what he wears, finished events and status."""

from pathlib import Path

from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from game.playtest import test_state
from gui.i18n import tr as _tr, N_

_STATUS_ABOUT = {
    0x08: N_('Covered in oil. A Steak Sandwich or the Toradako Oil Remover cures it.'),
    0x10: N_("Effect of the Taboo Fruit: Tomba flashes and always runs at full speed."),
    0x04: N_('The small Tomba.'),
    test_state.INVISIBLE: N_("Effect of the Clear Fruit. The Dried Fish Sandwich ends it."),
}


def _scroll(inner):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(inner)
    return area


def _column(rows):
    inner = QWidget()
    layout = QVBoxLayout(inner)
    for row in rows:
        layout.addWidget(row)
    layout.addStretch()
    return _scroll(inner)


class StatePanel(QWidget):
    """Tomba's state, edited in place. `result()` is a new State."""

    def __init__(self, exe_path, state, typical=None, parent=None):
        super().__init__(parent)
        self.states = {
            'fresh': test_state.State(),
            'typical': typical or test_state.State(),
            'full': test_state.State(),
        }
        self.states['full'].complete(test_state.catalogue(str(exe_path), unused=False))
        exe_path = str(exe_path)
        items = test_state.catalogue(exe_path)
        slots = test_state.equipment_slots(exe_path)
        titles = test_state.event_titles(Path(exe_path).read_bytes())
        self.work = test_state.State(state.items, state.events, state.status, state.life, state.equipment)
        top = QVBoxLayout(self)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(QLabel('<b>' + _tr('Tomba state') + '</b>'))
        self.tabs = tabs = QTabWidget()
        search = QLineEdit()
        search.setPlaceholderText(_tr('Find by name or number…'))
        top.addWidget(search)
        self.item_widgets, self.worn, searchable = {}, {}, []
        gear, others = [[], [], []], []
        for item, name, stackable in items:
            if item in slots:
                owned = QCheckBox(f'{item}  {name}')
                worn = QCheckBox(_tr('E'))
                worn.setToolTip(_tr('Equipped: one weapon, one pair of pants and one suit at a time.'))
                row = QWidget()
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                line.addWidget(owned, 1)
                line.addWidget(worn)
                self.item_widgets[item] = owned
                self.worn[item] = worn
                worn.toggled.connect(lambda on, i=item: self._worn_changed(i, on))
                owned.toggled.connect(lambda on, i=item: self._owned_changed(i, on))
                gear[slots[item]].append(row)
            elif stackable:
                widget = QSpinBox()
                widget.setRange(0, test_state.MAX_QUANTITY)
                widget.setPrefix(_tr('Quantity') + '  ')
                row = QWidget()
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                line.addWidget(QLabel(f'{item}  {name}'), 1)
                line.addWidget(widget)
                self.item_widgets[item] = widget
                others.append(row)
            else:
                widget = row = QCheckBox(f'{item}  {name}')
                self.item_widgets[item] = widget
                others.append(row)
            searchable.append((row, f'{item} {name}'.casefold()))
        self.slots = slots
        gear_rows = []
        for slot, rows in enumerate(gear):
            header = QLabel('<b>' + _tr(test_state.SLOT_NAMES[slot]) + '</b>')
            gear_rows.append(header)
            gear_rows.extend(rows)
            searchable.append((header, ''))
        self.event_widgets = {}
        for number in range(1, test_state.EVENT_COUNT + 1):
            title = titles.get(number)
            self.event_widgets[number] = QCheckBox(f'{number}  {title}' if title else str(number))
            searchable.append((self.event_widgets[number], self.event_widgets[number].text().casefold()))
        tabs.addTab(_column(gear_rows), _tr('Equipment'))
        tabs.addTab(_column(others), _tr('Items'))
        tabs.addTab(_column(list(self.event_widgets.values())), _tr('Events done'))
        status_page = QWidget()
        status_layout = QVBoxLayout(status_page)
        self.life = QSpinBox()
        self.life.setRange(1, test_state.MAX_LIFE)
        self.life.setToolTip(
            _tr(
                "Above 8 the game only shows its 16-slot health wheel if Wormy Charles is "
                "finished, so that event is marked as finished."
            )
        )
        life_row = QHBoxLayout()
        life_row.addWidget(QLabel(_tr('Life')))
        life_row.addWidget(self.life)
        life_row.addStretch()
        status_layout.addLayout(life_row)
        group = QButtonGroup(self)
        self.radios = {}
        for flag, label in test_state.STATUSES:
            radio = QRadioButton(_tr(label))
            radio.setToolTip(_tr(_STATUS_ABOUT.get(flag, '')))
            group.addButton(radio)
            status_layout.addWidget(radio)
            self.radios[flag] = radio
        status_layout.addStretch()
        tabs.addTab(status_page, _tr('Status'))
        top.addWidget(tabs, 1)

        def filter_rows(text):
            for row, name in searchable:
                row.setVisible(text.strip().casefold() in name)

        search.textChanged.connect(filter_rows)
        tabs.currentChanged.connect(lambda _: search.clear())
        self.search, self.searchable = search, searchable

        presets = QGridLayout()
        for row, (title, everything) in enumerate(
            ((_tr('This section'), False), (_tr('All sections'), True))
        ):
            presets.addWidget(QLabel(title), row, 0)
            for column, (kind, text, tip) in enumerate(
                (
                    ('fresh', _tr('Fresh game'), ''),
                    (
                        'typical',
                        _tr('Typical for this level'),
                        _tr(
                            "Estimated items and finished events when you first reach this level."
                        ),
                    ),
                    ('full', _tr('100% complete'), ''),
                ),
                1,
            ):
                button = QPushButton(text)
                button.setToolTip(tip)
                button.setAutoDefault(False)
                button.clicked.connect(lambda _=False, k=kind, e=everything: self.preset(k, e))
                presets.addWidget(button, row, column)
        presets.setColumnStretch(4, 1)
        top.addLayout(presets)

        def tab_changed(index):
            search.setVisible(index != 3)

        tabs.currentChanged.connect(tab_changed)
        hint = QLabel(
            _tr(
                '100% grants one of each item and marks all events cleared. '
                'Quest scripts and world changes are separate. Find Tabby! starts active in a fresh game.'
            )
        )
        hint.setWordWrap(True)
        top.addWidget(hint)
        self._show(self.work)

    # --- equipment -----------------------------------------------------

    def _worn_changed(self, item, on):
        slot = self.slots[item]
        if not on:
            # Tomba always holds a weapon and wears pants; only the suit comes off.
            default = test_state.DEFAULT_EQUIPMENT[slot]
            if default in self.worn and not any(
                box.isChecked() for i, box in self.worn.items() if self.slots[i] == slot
            ):
                self.worn[default].setChecked(True)
            return
        self.item_widgets[item].setChecked(True)
        for other, box in self.worn.items():
            if other != item and self.slots[other] == slot:
                box.setChecked(False)

    def _owned_changed(self, item, on):
        if not on:
            self.worn[item].setChecked(False)

    def _equipment(self):
        """(weapon, pants, suit) from the E boxes; an empty group falls back to the default."""
        out = list(test_state.DEFAULT_EQUIPMENT)
        for item, box in self.worn.items():
            if box.isChecked():
                out[self.slots[item]] = item
        return tuple(out)

    # --- state <-> widgets ---------------------------------------------

    def _show(self, state, section=None):
        """Set the widgets from `state`, or only one tab's widgets if `section` is given."""
        for item, widget in self.item_widgets.items():
            if section not in (None, int(item not in self.slots)):
                continue
            quantity = state.items.get(item, 0)
            if isinstance(widget, QCheckBox):
                widget.setChecked(quantity > 0)
            else:
                widget.setValue(quantity)
        if section in (None, 0):
            for item, box in self.worn.items():
                if item in state.equipment and state.items.get(item):
                    box.setChecked(True)
                elif self.slots[item] == 2:
                    box.setChecked(False)
        if section in (None, 2):
            for number, box in self.event_widgets.items():
                box.setChecked(number in state.events)
        if section in (None, 3):
            self.radios.get(state.status, self.radios[0]).setChecked(True)
            self.life.setValue(state.life)

    def preset(self, kind, all_sections=False):
        section = self.tabs.currentIndex()
        self.search.clear()
        self._show(self.states[kind], None if all_sections else section)

    def result(self):
        result = test_state.State({}, (), 0, self.life.value(), self._equipment())
        for item, widget in self.item_widgets.items():
            quantity = int(widget.isChecked()) if isinstance(widget, QCheckBox) else widget.value()
            if quantity:
                result.items[item] = quantity
        result.events = {number for number, box in self.event_widgets.items() if box.isChecked()}
        result.status = next((flag for flag, radio in self.radios.items() if radio.isChecked()), 0)
        return result
