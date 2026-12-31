"""The Play Routine window: a routine of the BINs or MAIN.EXE tab, run in a loop with an actor that uses
it, and with the effects and other actors it creates."""

from pathlib import Path

from PyQt6.QtWidgets import QDialog, QVBoxLayout

from game.builds import game_build
from game.characters import dialogues, portrait, routine_run, sounds, tomba_moves
from game.native_code import game_names
from gui.i18n import tr as _tr
from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.main_window.character_preview import CharacterPreview, Reader

START = sounds.Start((1,))  # only marks the action as one that runs code: routine_run finds the real one


class RoutineReader(Reader):
    """Reads a routine in the place of a character. `name` is (image, routine)."""

    def __init__(self):
        super().__init__()
        self.found = {}  # {name: [(stage, role, plan)]}, for the last routine
        self.ground = None  # the stage for Tomba's moves

    def _roles(self, files, name, area):
        """The actors in the cursed level. The purified one is used if only it creates them."""
        kept = None
        for purified in (False, True):
            if purified and area + 4 + PURIFIED_OFFSET not in PURIFIED_CHUNKS:
                continue
            stage = self.stages.stage(area, purified)
            found = routine_run.roles(stage, *name)
            if kept is None or any(role.made for role in found):
                kept = stage, found
            if any(role.made for role in found):
                break
        stage, found = kept
        choices = [(stage, *choice) for choice in routine_run.choose(stage, found)]
        exe = files[area][0].read_bytes()
        where = tomba_moves.AREA if name[0] == 'MAIN' else area
        if where in files:
            if self.ground is None or self.ground.area != where:
                self.ground = portrait.Stage(*files[where], where)
            moves = [(self.ground, *move) for move in routine_run.moves(self.ground, exe, *name)]
            # An actor of the level comes first, if its own code runs the routine.
            own = [c for c in choices if c[1].made and c[2]]
            choices = own + moves + [c for c in choices if c not in own]
        return choices

    def read(self, files, name, number, member=0, action=None, source=None):
        area = next(iter(files))
        if self._changed(files):
            self.ground, self.found = None, {}
        if name not in self.found:
            self.found = {name: self._roles(files, name, area)}
        choices = self.found[name]
        nothing = _tr('Nothing to show: this routine draws nothing, or no actor that can be set up here runs it.')
        shown = None
        for index in range(len(choices)) if member < 0 else [member]:
            try:
                stage, *choice = choices[index]
                shown = routine_run.play(stage, *choice)
                break
            except portrait.NoModel:
                pass
        if shown is None:
            raise ValueError(nothing)
        actor, frames, take, ran, way = shown
        result = self._packed({stage.area: files[stage.area]}, stage, actor, take, frames, 0, source=source)
        result.update(
            roles=[_role_name(area, role) for _stage, role, _way in choices], role=index, chosen=choice[0], ran=ran, way=way
        )
        return result


def _role_name(area, role):
    if role.tomba:
        return role.move.label(_tr) if role.move else 'Tomba'
    image, routine = role.path[0]
    text = game_names.shown(routine, image)
    build, tag = game_build.current(), game_build.area_image(area)
    people = [
        name
        for name, handlers in dialogues.ACTORS.get(area, {}).items()
        if role.handler in (build.address(handler, tag) for handler in handlers)
    ]
    if len(people) == 1:
        text = f'{_tr(people[0])} - {text}'
    return text if role.slot is None else f'{text} ({role.slot})'


class RoutinePreview(CharacterPreview):
    def __init__(self, owner):
        super().__init__(owner, RoutineReader(), enemy=True)
        self.area = None
        self.member_box.hide()

    def show_routine(self, image, name, area):
        self.area = area
        self.name = image, name
        self.member_box.blockSignals(True)
        self.member_box.clear()
        self.member_box.blockSignals(False)
        self.member_box.hide()
        self._pick_member()

    def _pick_member(self, *_):
        if self.name:
            self._clear()
            self.play.setChecked(True)
            self._ask(None, sounds.Action(game_names.shown(self.name[1], self.name[0]), start=START))

    def _member(self):
        return self.member_box.currentIndex()  # -1: the best one

    def _show_view(self, on):
        super()._show_view(on)
        self.bar.hide()

    def _files(self, name, member, also=None):
        panel, window = self.owner.level_panel, self.owner
        if not window.dat_file or not panel.main_path:
            raise ValueError(_tr('Open a game or project first.'))
        game_build.use(str(panel.main_path))
        dat, files = Path(window.dat_file), {}
        for area in (self.area, tomba_moves.AREA) if self.name[0] == 'MAIN' else (self.area,):
            overlay = window.bin_file_path(game_build.area_image(area) + '.BIN')
            if not overlay or not Path(overlay).is_file():
                raise ValueError(_tr('No level uses this file.'))
            files[area] = Path(panel.main_path), Path(overlay), dat, dat.with_name('TOMBA2.IDX')
        return files

    def _ready(self, result):
        super()._ready(result)
        if self.result is not result or isinstance(result, str):
            return
        if not self.member_box.count():
            self.member_box.blockSignals(True)
            self.member_box.addItems(result['roles'])
            self.member_box.setCurrentIndex(result['role'])
            self.member_box.blockSignals(False)
        self.member_box.show()
        role, way = result['chosen'], result['way']
        if way.way == routine_run.DIRECT_WAY:
            how = _tr("The routine is called directly: the actor's own code did not get to it in the preview.")
        elif role.move:
            how = _tr("Tomba's own code runs the routine, from button input in this level.")
        elif way.way == routine_run.STATE_WAY:
            how = _tr("The actor's own code runs the routine, from state {0}.").format(', '.join(map(str, way.start.state)))
        else:
            how = _tr("The actor's own code runs the routine.")
        if role.made is None and not role.tomba:
            how += ' ' + _tr('No scene of the level places this actor, so it was set up on its own.')
        if result['audio_error']:
            how += '\n' + result['audio_error']
        area = self.owner._area_names().get(result['chunk'], f"AREA_{result['chunk']:02X}")
        self.note.setText(f'{area}\n{how}')

    def _report(self, name, action, area):
        result = self.result
        print(
            f"played: {':'.join(name)} | {result['roles'][result['role']]} | {result['way'].way} | "
            f"{len(result['poses'])} ticks, ran in {len(set(result['ran']))}"
        )


class RoutinePlayer(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.resize(760, 620)
        self.preview = RoutinePreview(window)
        layout = QVBoxLayout(self)
        layout.addWidget(self.preview)

    def show_routine(self, image, name):
        """A routine of MAIN.EXE is run in the open level."""
        self.setWindowTitle(_tr('Play Routine') + ' - ' + game_names.shown(name, image))
        chunk = self.window_._chunk_of_image(image)
        panel = self.window_.level_panel
        area = 0 if chunk is None else panel._area_of(chunk)
        self.preview.show_routine(image, name, area)
