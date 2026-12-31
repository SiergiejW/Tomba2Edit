"""Play Routine, a part of the code view: a routine of the BINs or MAIN.EXE tab, run in a loop with an
actor that uses it, and with the effects and other actors it creates."""

from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from game.builds import game_build
from game.characters import dialogues, portrait, routine_run, sounds, tomba_moves
from game.native_code import game_names, routine_users
from gui.i18n import tr as _tr
from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.main_window.character_preview import CharacterPreview, Reader

# Actors that start these characters' lines and are something else: the Holy Tree and a save stone.
NOT_THE_SPEAKER = {(4, 'Zippo'), (8, 'Tiny Mouse')}
START = sounds.Start((1,))  # only marks the action as one that runs code: routine_run finds the real one


class RoutineReader(Reader):
    """Reads a routine in the place of a character. `name` is (image, routine)."""

    def __init__(self):
        super().__init__()
        self.found = {}  # {name: [(stage, role, plan)]}, for the last routine
        self.ground = {}  # {area: the stage for Tomba's moves}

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
        exe = files[area][0].read_bytes()
        named = [(stage, *each) for each in routine_run.assets(stage, exe, *name)]
        chosen = routine_run.choose(stage, found)
        if not any(role.handler for role, _way in chosen) and area + 4 + PURIFIED_OFFSET in PURIFIED_CHUNKS:
            # Its model may be loaded only after the area is purified.
            pure = self.stages.stage(area, True)
            other = routine_run.choose(pure, routine_run.roles(pure, *name))
            if any(role.handler and way for role, way in other):
                stage, chosen = pure, other
        choices = [(stage, *choice) for choice in chosen]
        # An actor of the level comes first, if its own code runs the routine.
        own = [c for c in choices if c[1].made and c[2]]
        for where in (tomba_moves.AREA, area) if name[0] == 'MAIN' else (area,):
            if where not in files:
                continue
            if where not in self.ground:
                self.ground = {**dict(list(self.ground.items())[-1:]), where: portrait.Stage(*files[where], where)}
            ground = self.ground[where]
            moves = [(ground, *move) for move in routine_run.moves(ground, exe, *name)]
            if moves:
                return own + moves + [c for c in choices if c not in own] + named
        return choices + named

    def read(self, files, name, number, member=0, action=None, source=None):
        area = next(iter(files))
        if self._changed(files):
            self.ground, self.found = {}, {}
        if name not in self.found:
            self.found = {name: self._roles(files, name, area)}
        found = self._first(name, member)
        if found is None and member < 0 and name[0] == 'MAIN' and area != tomba_moves.AREA:
            area = tomba_moves.AREA
            self.found = {name: self._roles({area: files[area]}, name, area)}
            found = self._first(name, member)
        if found is None:
            raise ValueError(self._why_nothing(files[area], name))
        stage, index, role, (actor, frames, take, ran, way) = found
        result = self._packed({stage.area: files[stage.area]}, stage, actor, take, frames, 0, source=source)
        names = [_role_name(area, role) for _stage, role, _way in self.found[name]]
        result.update(roles=names, role=index, chosen=role, ran=ran, way=way)
        return result

    def _first(self, name, member):
        """(stage, index, role, what routine_run.play gives) of the first actor that shows something."""
        choices = self.found[name]
        for index in range(len(choices)) if member < 0 else [member]:
            stage, role, way = choices[index]
            try:
                return stage, index, role, routine_run.play(stage, role, way)
            except portrait.NoModel:
                pass
        return None

    @staticmethod
    def _why_nothing(paths, name):
        address = routine_run.address_of(name)
        if name[0] != 'MAIN' and address:
            exe, overlay = (path.read_bytes() for path in paths[:2])
            if routine_users.is_unused((exe, overlay), overlay, address):
                return _tr(
                    'Nothing to show: the game never uses this routine. Nothing in this level or in MAIN.EXE calls it.'
                )
        return _tr('Nothing to show: this routine changes nothing that can be seen, or no actor that can be set up here runs it.')


def _asset_name(role):
    kind, number, part = role.asset
    return f'{_tr(kind)} 0x{number:X}' + (f' · {part}' if isinstance(part, int) else '')


def _role_name(area, role):
    if role.asset:
        return _asset_name(role)
    if role.tomba:
        return role.move.label(_tr) if role.move else 'Tomba'
    image, routine = role.path[0]
    text = game_names.shown(routine, image)
    build, tag = game_build.current(), game_build.area_image(area)
    people = [
        name
        for name, handlers in dialogues.ACTORS.get(area, {}).items()
        if (area, name) not in NOT_THE_SPEAKER
        and role.handler in (build.address(handler, tag) for handler in handlers)
    ]
    if len(people) == 1:
        text = f'{_tr(people[0])} - {text}'
    return text if role.slot is None else f'{text} ({role.slot})'


class RoutinePreview(CharacterPreview):
    def __init__(self, owner):
        super().__init__(owner, RoutineReader(), enemy=True)
        self.area = None
        self.member_box.hide()
        self.bar.hide()
        self.view.setMinimumSize(200, 120)

    def show_routine(self, image, name, area):
        self.area = area
        self.name = image, name
        self.member_box.blockSignals(True)
        self.member_box.clear()
        self.member_box.blockSignals(False)
        self.member_box.hide()
        self._pick_member()

    def stop(self):
        """Empty the preview."""
        self.name = None
        self._clear()
        self.member_box.hide()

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
        if role.asset:
            how = _tr('An asset that the routine names: {0}. The routine itself is not running.').format(_asset_name(role))
        elif way.way == routine_run.DIRECT_WAY:
            how = _tr("The routine is called directly: the actor's own code did not get to it in the preview.")
        elif role.move and role.move.state:
            how = _tr("Tomba's own code runs the routine, in an action started for this preview.")
        elif role.move:
            how = _tr("Tomba's own code runs the routine, from button input in this level.")
        elif way.way == routine_run.STATE_WAY:
            how = _tr("The actor's own code runs the routine, from state {0}.").format(', '.join(map(str, way.start.state)))
        else:
            how = _tr("The actor's own code runs the routine.")
        if role.made is None and not role.tomba and not role.asset:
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


class RoutinePlayer(QWidget):
    """The player at the bottom right of a code view. It plays the selected routine when asked to, or at
    once with Autoplay."""

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.preview = None  # made when it is first used
        self.selected = self.played = None  # (image, routine)
        self.button = QPushButton(_tr('Play Routine'))
        self.button.setEnabled(False)
        self.button.clicked.connect(lambda: self.play(*self.selected))
        self.auto = QCheckBox(_tr('Autoplay'))
        self.auto.setToolTip(_tr('Play each routine when it is selected in the list'))
        self.auto.setChecked(True)
        self.auto.toggled.connect(self._later)
        bar = QHBoxLayout()
        bar.addWidget(self.button)
        bar.addWidget(self.auto)
        bar.addStretch(1)
        self.space = QWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.space, 1)
        self.wait = QTimer(self)  # so that going through the list does not start each one
        self.wait.setSingleShot(True)
        self.wait.setInterval(350)
        self.wait.timeout.connect(lambda: self.play(*self.selected))

    def select(self, image, name):
        """The code view shows another routine."""
        self.wait.stop()
        self.selected = (image, name) if name else None
        self.button.setEnabled(bool(name))
        if self.preview and self.played != self.selected:
            self.played = None
            self.preview.stop()
        self._later()

    def _later(self):
        if self.auto.isChecked() and self.selected and self.selected != self.played:
            self.wait.start()

    def play(self, image, name):
        """A routine of MAIN.EXE is run in the open level."""
        self.wait.stop()
        if self.preview is None:
            self.preview = RoutinePreview(self.window_)
            self.layout().replaceWidget(self.space, self.preview)
            self.space.deleteLater()
            self.layout().setStretchFactor(self.preview, 1)
        self.selected = self.played = image, name
        chunk = self.window_._chunk_of_image(image)
        self.preview.show_routine(image, name, 0 if chunk is None else self.window_.level_panel._area_of(chunk))
