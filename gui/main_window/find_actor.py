"""Find Actor in Level Editor: from a routine in the BINs or MAIN.EXE tab to the objects that run it."""

import os
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
)

from game.builds import game_build
from game.events import event_script
from game.characters import tomba_moves
from game.native_code import code_index, game_names, routine_users
from gui.i18n import tr as _tr


def actors_of(scene, image, name):
    """The instances of `scene` whose code leads to routine `name` of `image`."""
    build = game_build.current()
    overlay = os.path.splitext(os.path.basename(scene.overlay_path))[0].upper()
    program = Path(scene.overlay_path).read_bytes()
    exe = Path(scene.exe_path).read_bytes()
    routines = {
        (where, address): (where, routine)
        for where in (overlay, 'MAIN')
        for routine, address in code_index.routines(where)
        if address
    }
    actors = {}  # {(image, routine): instances}
    for instance in scene.instances:
        loose = instance.pickup is not None and not instance.pickup.chest  # named after what dropped it
        if instance.flip is not None or loose:
            continue
        placement = instance.placement
        if placement is not None:
            found = [placement.handler]
            try:  # a routine shared by several objects, which picks another one by the slot
                found.append(event_script.redirect_handler(exe, program, placement.handler, placement.slot))
            except (ValueError, IndexError, KeyError):
                pass
        else:
            found = [event_script.handler_for(scene, instance)]
        for address in filter(None, found):
            where = 'MAIN' if address < build.overlay_base else overlay
            routine = routines.get((where, build.us(address, where)))
            if routine and instance not in actors.setdefault(routine, []):
                actors[routine].append(instance)
    out = {}
    for routine in routine_users.nearest(image, name, set(actors), overlay, program if build.identity else None):
        out.update({instance.index: instance for instance in actors[routine]})
    return [out[index] for index in sorted(out)]


class ActorChoice(QDialog):
    """The objects found. The selected one is shown in the level behind the window."""

    def __init__(self, parent, panel, instances, routine):
        super().__init__(parent)
        self.panel, self.scene, self.instances = panel, panel.scene, instances
        self.setWindowTitle(_tr('Find Actor'))
        self.resize(460, 340)
        layout = QVBoxLayout(self)
        title = QLabel(_tr('Objects that run {0}:').format(routine))
        title.setWordWrap(True)
        layout.addWidget(title)
        self.list = QListWidget()
        for instance in instances:
            item = QListWidgetItem(instance.label)
            item.setToolTip(', '.join(str(round(v)) for v in instance.game_position))
            self.list.addItem(item)
        self.list.currentRowChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        layout.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        layout.addWidget(buttons)
        self.list.setCurrentRow(0)

    def _show(self, row):
        if row >= 0 and self.panel.scene is self.scene:
            show(self.panel, self.instances[row])


def show(panel, instance):
    """Open the room or part of the level the object is in, select it and move the camera to it."""
    box, scene = panel.view_box, panel.scene
    if instance.scene is not None:
        view = instance.scene
    else:
        view = ('part', instance.area_part) if getattr(scene, 'area_parts', None) else None
    if box.currentData() not in (view, 'all'):
        row = next((n for n in range(box.count()) if box.itemData(n) == view), -1)
        if row >= 0:
            box.setCurrentIndex(row)
            panel._apply_view(frame=False)
    panel.viewer.select(instance.index)
    panel.viewer.frame_selection()


class FindActorMixin:
    """Mixed into MainWindow and uses its attributes through self."""

    def _chunk_of_image(self, image):
        """The level with program `image`: the open one when it fits. MAIN.EXE is in every level."""
        panel = self.level_panel

        def fits(chunk):
            path = chunk is not None and panel.overlay_for_area(chunk)
            return bool(path) and os.path.splitext(os.path.basename(path))[0].upper() == image

        if panel.chunk is not None and (image == 'MAIN' or fits(panel.chunk)):
            return panel.chunk
        return next((chunk for chunk in panel._level_names if fits(chunk)), None)

    def find_actor(self, image, name):
        """Open the level of a routine and show the object that runs it, or a list if there are more."""
        chunk = self._chunk_of_image(image)
        if chunk is None:
            QMessageBox.information(self, _tr('Find Actor'), _tr('No level uses this file.'))
            return
        self.main_tabs.setCurrentWidget(self.level_panel)
        self.level_panel.go_to(chunk, then=lambda: QTimer.singleShot(0, lambda: self._show_actors(image, name)))

    def _show_actors(self, image, name):
        panel = self.level_panel
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = actors_of(panel.scene, image, name)
        finally:
            QApplication.restoreOverrideCursor()
        routine = game_names.shown(name, image)
        if not found:
            text = _tr(
                'No object in this level leads to {0}. It can belong to an object that appears only in a '
                'cutscene or at another point of the story.'
            ).format(routine)
            box = QMessageBox(QMessageBox.Icon.Information, _tr('Find Actor'), text, parent=self)
            play = box.addButton(_tr('Play Routine'), QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Close)
            box.exec()
            if box.clickedButton() is play:
                self.play_routine(image, name)
        elif len(found) == 1:
            show(panel, found[0])
        else:
            self._actor_choice = ActorChoice(self, panel, found, routine)
            self._actor_choice.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._actor_choice.show()

    def show_tomba_moves(self):
        """Play Routine for the routine that runs Tomba, which lists all his moves."""
        if not self.dat_file:
            QMessageBox.information(self, _tr('No disc open'), _tr('Open an ISO or a CD folder first.'))
            return
        name = next(name for name, at in code_index.routines('MAIN') if at == tomba_moves.FRAME)
        self.play_routine('MAIN', name)

    def show_code(self, image, name):
        """Show a routine in the MAIN.EXE or BINs tab. Returns the code view."""
        viewer = self.mainexe_viewer if image == 'MAIN' else self.bins_viewer
        view = viewer.code_view
        if image != 'MAIN':
            viewer.open_image(image)
        self.main_tabs.setCurrentWidget(viewer)
        viewer.tabs.setCurrentWidget(view)
        if view.tag == image:
            view.select(name)
        return view

    def play_routine(self, image, name):
        """Show a routine and run it in the player there."""
        self.show_code(image, name).player.play(image, name)
