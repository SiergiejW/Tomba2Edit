"""Choosing what a save point looks like (game/objects/save_points.py)."""

from pathlib import Path

from PyQt6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QMessageBox

from game.objects import save_points
from gui.i18n import tr as _tr
from gui.level.placing.bring_model import Shelf


def restyle(panel, instance, number):
    """Show that save point as LOOKS[number]; None: as the level's own."""
    if not panel.apply_changes():
        return
    from gui.level.placing.door_editor import _finish

    path, record = panel.scene.overlay_path, instance.placement
    overlay, exe, shelf = Path(path).read_bytes(), Path(panel.exe_path).read_bytes(), Shelf(panel)
    if number is None:
        model, chunks = None, ()
        group = lambda: 0
    else:
        model, chunks = save_points.LOOKS[number], (panel.chunk,)
        if shelf.ware(model) is None:
            raise ValueError(_tr("This version of the game cannot show other save points."))
        save_points.restyle(overlay, exe, record.offset, number, 0)  # is there room?
        group = lambda: shelf.source(model, panel.chunk, save_points.LOOKS)[1]

    def build():
        new, handler = save_points.restyle(overlay, exe, record.offset, number, group())
        return {path: new}, (handler, record.slot)

    _finish(
        panel,
        shelf,
        model,
        chunks,
        build,
        {path: overlay},
        _tr("The look of the save point was changed."),
        save_points.LOOKS,
    )


class SaveBox(QGroupBox):
    def __init__(self, panel):
        super().__init__(_tr("Save point"), panel)
        self.panel = panel
        self.look = QComboBox(self)
        self.look.setToolTip(
            _tr("The appearance of the save point. A look from another level is copied to this "
                "one first.")
        )
        QFormLayout(self).addRow(_tr("Look"), self.look)
        self.look.addItem(_tr("As in this level"), None)
        for number, model in enumerate(save_points.LOOKS):
            self.look.addItem(_tr(model.label), number)
        self.look.activated.connect(self._changed)
        self.hide()

    def _overlay(self):
        return getattr(self.panel.scene, "overlay_data", None) or b""

    def fill(self, instance):
        record = instance.placement if instance is not None and instance.pickup is None else None
        shown = record is not None and save_points.is_save(self._overlay(), record.handler)
        self.setVisible(shown)
        if shown:
            now = save_points.look(self._overlay(), record.handler)
            self.look.setCurrentIndex(max(0, self.look.findData(now[0])) if now else 0)
            self.setEnabled(not getattr(self.panel, "_loading", False))

    def _changed(self, *_):
        panel = self.panel
        instance = panel._instance(panel.viewer.selected)
        if instance is None or instance.placement is None or panel._loading:
            return
        now, number = save_points.look(self._overlay(), instance.placement.handler), self.look.currentData()
        if number == (now[0] if now else None):
            return
        try:
            with panel.undo.files():
                restyle(panel, instance, number)
        except (ValueError, OSError) as exc:
            self.fill(instance)
            QMessageBox.information(panel, _tr("Couldn't change the save point"), str(exc))
