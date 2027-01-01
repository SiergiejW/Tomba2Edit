"""The places of a level with or without the added rain or snow, a part of the weather dialog."""

from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from game.levels import clone_environment
from gui.i18n import N_, tr as _tr

CHOICES = (N_('Everywhere'), N_('Only in these areas'), N_('Everywhere except these areas'))
COLUMNS = (N_('X from'), N_('X to'), N_('Height from'), N_('Height to'), N_('Z from'), N_('Z to'))
AROUND, ABOVE = 1500, 2000  # half the size of a new area


class WeatherAreas(QWidget):
    """`here` gives the (x, height, z) a new area is put around, height up."""

    def __init__(self, how, areas, here):
        super().__init__()
        self.here = here
        self.how = QComboBox()
        self.how.addItems([_tr(name) for name in CHOICES])
        self.how.setToolTip(
            _tr('Decided by where Tomba is. In the preview it is the middle of the view.')
        )
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([_tr(name) for name in COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setMinimumSize(620, 180)
        self.add_button = QPushButton(_tr('Add area at the view'))
        self.add_button.setToolTip(_tr('Add an area around the place in the middle of the level view.'))
        self.add_button.clicked.connect(self._add_here)
        self.remove_button = QPushButton(_tr('Remove area'))
        self.remove_button.clicked.connect(self._remove)
        for button in (self.add_button, self.remove_button):
            button.setAutoDefault(False)
        row = QHBoxLayout()
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.how)
        column.addWidget(self.table)
        column.addLayout(row)
        for x1, x2, y1, y2, z1, z2 in areas:
            self._add(x1, x2, -y2, -y1, z1, z2)  # the game counts heights down
        self.how.currentIndexChanged.connect(self._show)
        self.how.setCurrentIndex(how)
        self._show()

    def _show(self):
        used = bool(self.how.currentIndex())
        for widget in (self.table, self.add_button, self.remove_button):
            widget.setVisible(used)
        self.add_button.setEnabled(self.table.rowCount() < clone_environment.MAX_AREAS)
        self.remove_button.setEnabled(bool(self.table.rowCount()))
        if self.window() is not self:
            self.window().adjustSize()

    def _add(self, *values):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate(values):
            box = QSpinBox()
            box.setRange(-32000, 32000)
            box.setSingleStep(100)
            box.setValue(int(value))
            self.table.setCellWidget(row, column, box)

    def _add_here(self):
        x, height, z = self.here()
        self._add(x - AROUND, x + AROUND, height - ABOVE, height + ABOVE, z - AROUND, z + AROUND)
        self.table.selectRow(self.table.rowCount() - 1)
        self._show()

    def _remove(self):
        row = self.table.currentRow()
        self.table.removeRow(row if row >= 0 else self.table.rowCount() - 1)
        self._show()

    def value(self):
        """(how, areas) as clone_environment.edit() takes them. Ends given the wrong way round are swapped."""
        how, out = self.how.currentIndex(), []
        for row in range(self.table.rowCount() if how else 0):
            x1, x2, h1, h2, z1, z2 = (
                self.table.cellWidget(row, column).value() for column in range(len(COLUMNS))
            )
            out.append((*sorted((x1, x2)), *sorted((-h1, -h2)), *sorted((z1, z2))))
        return (how, out) if out else (clone_environment.EVERYWHERE, [])
