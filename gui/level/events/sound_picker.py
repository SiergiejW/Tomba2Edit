"""The "Play sound" command's window: the game's sounds in a list, and Play."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from formats.audio import audio_names
from formats.audio.sounds import sfx
from game.events.event_preview import sound_samples, sound_wave
from gui.i18n import tr as _tr


class SoundDialog(QDialog):
    def __init__(self, editor, number, pitch, volume):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle(_tr("Play Sound"))
        self.resize(460, 560)
        layout = QVBoxLayout(self)
        self.search = QLineEdit(placeholderText=_tr("Search by name or number"))
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        form = QFormLayout()
        self.pitch, self.volume = QSpinBox(), QSpinBox()
        for box, value, text in (
            (self.pitch, pitch, _tr("Pitch offset")),
            (self.volume, volume, _tr("Volume offset")),
        ):
            box.setRange(-128, 127)
            box.setValue(value)
            form.addRow(text, box)
        layout.addLayout(form)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        play = QPushButton(_tr("▶ Play"))
        buttons.addButton(play, QDialogButtonBox.ButtonRole.ActionRole)
        play.setDefault(True)  # Enter plays; OK is a click
        play.clicked.connect(self.play)
        stop = QPushButton(_tr("Stop"))
        buttons.addButton(stop, QDialogButtonBox.ButtonRole.ActionRole)
        stop.setAutoDefault(False)
        stop.clicked.connect(lambda: editor.player.stop())
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._fill(number & 255)
        self.search.textChanged.connect(self._filter)
        self.list.itemDoubleClicked.connect(lambda _: self.play())
        self.finished.connect(lambda _: editor.player.stop())

    def _names(self):
        panel = getattr(self.editor.panel.window(), "sfx_panel", None)
        return (panel.names.names() if panel else {}) or audio_names.load("SCUS_944.54")["sfx"]

    def _source(self):
        e = self.editor
        return e.exe, e.overlay, e._snd(), e.panel.scene.area_index

    def _fill(self, current):
        try:
            source = self._source()
        except (ValueError, OSError) as exc:
            source = None
            self.status.setText(str(exc))
        names = self._names()
        numbers = {*range(sfx.RESIDENT_SOUNDS), *range(0x80, 0x80 + sfx.AREA_SOUNDS), current}
        for number in sorted(numbers):
            name = ""
            try:
                bank, vag = sound_wave(*source, number)[:2]
                name = names.get(f"{bank}:{vag}", _tr('bank {0}, waveform {1}').format(bank, vag))
            except Exception:  # no sound behind this number
                if number != current:
                    continue
                name = _tr("(cannot be previewed)")
            item = QListWidgetItem(
                f"0x{number:02X}   {name}" + (_tr("   · this area") if number & 0x80 else "")
            )
            item.setData(Qt.ItemDataRole.UserRole, number)
            self.list.addItem(item)
            if number == current:
                self.list.setCurrentItem(item)
        self.list.scrollToItem(self.list.currentItem(), QListWidget.ScrollHint.PositionAtCenter)
        self.list.setFocus()

    def _filter(self, text):
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(text.lower() not in item.text().lower())

    def number(self):
        item = self.list.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def play(self):
        if self.number() is None:
            return
        try:
            samples, rate, note = sound_samples(
                *self._source(), self.number(), self.pitch.value(), self.volume.value()
            )
            self.editor.audio.setVolume(1.0)
            self.editor.voice_ready((samples, rate, note))
            self.status.setText("")
        except Exception as exc:
            self.status.setText(str(exc))
