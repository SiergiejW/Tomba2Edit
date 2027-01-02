"""Play Routine, a part of the code view: a routine of the BINs or MAIN.EXE tab, run in a loop with an
actor that uses it, and with the effects and other actors it creates."""

from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from game.builds import game_build
from game.characters import dialogues, portrait, routine_run, sounds, tomba_moves
from game.native_code import game_names, routine_cases, routine_groups, routine_users
from gui.i18n import tr as _tr
from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.widgets.busy_ring import BusyRing
from gui.main_window.character_preview import CharacterPreview, Reader

# Actors that start these characters' lines and are something else: the Holy Tree and a save stone.
NOT_THE_SPEAKER = {(4, 'Zippo'), (8, 'Tiny Mouse')}
TRIED = 6  # actors that are tried for one routine
START = sounds.Start((1,))  # only marks the action as one that runs code: routine_run finds the real one


class RoutineReader(Reader):
    """Reads a routine in the place of a character. `name` is (image, routine)."""

    def __init__(self):
        super().__init__()
        self.found = {}  # {name: [(stage, role, plan)]}, for the last routine
        self.ground = {}  # {area: the stage for Tomba's moves}
        self.more = False  # only the actor from the table was read
        self.shown = None  # the stage of the last result
        self.plain = None, None  # (the routine and its actor, what they look like from the start)

    def _roles(self, files, name, area):
        """The actor that scripts/find_playable_routines.py found, or all of them if it found none."""
        text = routine_users.shown_with(*name)
        if text and routine_run.written_area(text)[0] in files:
            stage = self.stages.stage(*routine_run.written_area(text))
            found = routine_run.read_written(stage, text, routine_users.playable()[name])
            if found:
                self.more = True
                return [(stage, *found)]
        if self._only_named(name):
            stage = self.stages.stage(area, False)
            named = routine_run.assets(stage, files[area][0].read_bytes(), *name)
            if named:
                self.more = True
                return [(stage, *each) for each in named]
        self.more = False
        return self._search(files, name, area)

    @staticmethod
    def _only_named(name):
        """Whether the table says that no actor shows the routine, only an asset that it names."""
        return routine_users.playable().get(name) == routine_run.ASSET_WAY

    def _find_others(self, files, name, area):
        """Add the other actors for a routine that so far has only the one from the table."""
        key = lambda role: (role.handler, role.slot, role.effect, role.tomba, role.move, role.asset)
        known = {key(role) for _stage, role, _way in self.found[name]}
        self.found[name] += [one for one in self._search(files, name, area) if key(one[1]) not in known]
        self.more = False

    def _search(self, files, name, area):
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
        shown = {tomba_moves.AREA, area} if name[0] == 'MAIN' else {area}
        others = [(ground, *move) for where, ground in self.ground.items() if where in shown
                  for move in routine_run.moves(ground, exe, *name, others=True)]
        return choices + others + named

    def read(self, files, name, case, member=0, action=None, source=None):
        """`case`: the routine_cases.Case to begin in, or None."""
        area = next(iter(files))
        if self._changed(files):
            self.ground, self.found = {}, {}
        if not routine_run.address_of(name):
            raise ValueError(_tr('Nothing to show: this version of the game does not have this routine.'))
        if name not in self.found:
            self.found = {name: self._roles(files, name, area)}
        if self.more and member >= len(self.found[name]):
            self._find_others(files, name, area)
            member = min(member, len(self.found[name]) - 1)
        found = self._first(name, member, case)
        if found is None and self.more and (case is None or self.found[name][0][1].asset):
            self._find_others(files, name, area)
            found = self._first(name, -1, case)
        if found is None and case:
            raise ValueError(_tr('Nothing to show in this case: {0}').format(case.label))
        if found is None and member < 0 and name[0] == 'MAIN' and area != tomba_moves.AREA:
            area = tomba_moves.AREA
            self.found = {name: self._roles({area: files[area]}, name, area)}
            found = self._first(name, member)
        if found is None:
            raise ValueError(self._why_nothing(files[area], name))
        stage, index, role, (actor, frames, take, ran, way) = found
        result = self._packed({stage.area: files[stage.area]}, stage, actor, take, frames, 0, source=source)
        names = [_role_name(where.area, role) for where, role, _way in self.found[name]]
        self.shown = stage
        result['same'] = bool(case and case.call) and self._looks_plain(name, index) == routine_run.all_seen(frames, take)
        still = routine_run.still(frames, take)
        if still:
            for key in ('poses', 'hidden', 'fades'):
                result[key] = result[key][-1:]
        result.update(still=still, case=case, roles=names, more=self.more, role=index, chosen=role, ran=ran, way=way)
        return result

    def _first(self, name, member, case=None):
        """(stage, index, role, what routine_run.play gives) of the first actor that shows something."""
        choices = self.found[name]
        last = [n for n, choice in enumerate(choices) if choice[1].asset or choice[1].check]
        order = [n for n in range(len(choices)) if n not in last][:TRIED] + last
        if case is None and self._only_named(name):
            order.sort(key=lambda n: not choices[n][1].asset)  # the others were tried when the table was made
        for index in order if member < 0 else [member]:
            stage, role, way = choices[index]
            try:
                return stage, index, role, routine_run.play(stage, role, way, case)
            except portrait.NoModel:
                pass
        return None

    def _looks_plain(self, name, index):
        """What the routine looks like from the start, to tell whether a call changes anything."""
        stage, role, way = self.found[name][index]
        key = name, index, id(stage)
        if self.plain[0] != key:
            try:
                _actor, frames, take, _ran, _way = routine_run.play(stage, role, way)
                self.plain = key, routine_run.all_seen(frames, take)
            except portrait.NoModel:
                self.plain = key, None
        return self.plain[1]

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
    if role.screen:
        return role.screen.label(_tr)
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
        self.area = self.case = None
        self.member_box.hide()
        self.bar.hide()
        self.view.setMinimumSize(200, 120)

    def show_routine(self, image, name, area, case=None):
        self.area, self.case = area, case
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
            self._ask(self.case, sounds.Action(game_names.shown(self.name[1], self.name[0]), start=START))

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
        areas = [self.area]
        if self.name[0] == 'MAIN':
            text = routine_users.shown_with(*self.name)
            areas += [tomba_moves.AREA, *([routine_run.written_area(text)[0]] if text else [])]
        for area in dict.fromkeys(areas):
            overlay = window.bin_file_path(game_build.area_image(area) + '.BIN')
            if not overlay or not Path(overlay).is_file():
                raise ValueError(_tr('No level uses this file.'))
            files[area] = Path(panel.main_path), Path(overlay), dat, dat.with_name('TOMBA2.IDX')
        return files

    def _ready(self, result):
        super()._ready(result)
        if self.result is not result or isinstance(result, str):
            return
        names = result['roles'] + ([_tr('Find other actors…')] if result['more'] else [])
        if self.member_box.count() != len(names):
            self.member_box.blockSignals(True)
            self.member_box.clear()
            self.member_box.addItems(names)
            self.member_box.setCurrentIndex(result['role'])
            self.member_box.blockSignals(False)
        self.member_box.show()
        role, way = result['chosen'], result['way']
        if role.screen:
            how = _tr('The game draws this on the screen, and the routine runs while it does.')
            if role.screen.level and routine_groups.group(self.name[1], self.name[0])[0] == routine_groups.CAMERA:
                how += ' ' + _tr("The picture is what the game's own camera sees.")
            elif any(map(len, result['outlines'].values())):
                how += ' ' + _tr('The orange line is around what the routine draws or works on.')
            else:
                how += ' ' + _tr('Nothing is outlined: the routine draws nothing itself, and no object it works on is in the picture.')
        elif role.asset:
            how = _tr('An asset that the routine names: {0}. The routine itself is not running.').format(_asset_name(role))
        elif role.near and way.way == routine_run.DIRECT_WAY:
            how = _tr('No actor leads to this routine, so it is called directly for {0}, whose code is next to it.').format(
                game_names.shown(role.path[0][1], role.path[0][0]))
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
        if result['case'] and result['case'].call:
            how += ' ' + _tr('It is led to this call: {0}.').format(result['case'].label)
            if result['same']:
                how += ' ' + _tr('Nothing looks different from the start. The called routine may have conditions of its own: click its name in the code.')
        elif result['case']:
            how += ' ' + _tr('It begins in this case: {0}.').format(result['case'].label)
        if way.steer or result['case'] and result['case'].call:
            how += ' ' + _tr('The conditions that the code checks on the way to it were taken as met.')
        if role.made is None and not role.tomba and not role.asset and not role.screen:
            how += ' ' + _tr('No scene of the level places this actor, so it was set up on its own.')
        if result['still'] and not role.screen and not role.asset and not result['same']:
            how += ' ' + _tr('Nothing moves: the routine waits for something that does not happen in the preview.')
            if routine_cases.cases(self.name[1], self.name[0]):
                how += ' ' + _tr('Choose a condition or a call in the list to see what else it does.')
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
        self.cases = QComboBox()
        self.cases.setToolTip(_tr('The case of the code in which the preview begins'))
        self.cases.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cases.setMinimumContentsLength(12)
        self.cases.activated.connect(lambda: self.play(*self.selected))
        self.cases.hide()
        bar = QHBoxLayout()
        bar.addWidget(self.button)
        bar.addWidget(self.auto)
        bar.addWidget(self.cases, 1)
        bar.addStretch(0)
        self.none = QLabel()  # why there is no preview
        self.none.setWordWrap(True)
        self.none.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.none.hide()
        self.space = QWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.none, 1)
        layout.addWidget(self.space, 1)
        self.wait = QTimer(self)  # so that going through the list does not start each one
        self.wait.setSingleShot(True)
        self.wait.setInterval(350)
        self.wait.timeout.connect(lambda: self.play(*self.selected))

    def select(self, image, name):
        """The code view shows another routine."""
        self.wait.stop()
        self.selected = (image, name) if name else None
        if self.preview and self.played != self.selected:
            self.played = None
            self.preview.stop()
        why = self._why_none()
        self.button.setEnabled(bool(name) and not (why and (self._in_library() or self.selected in routine_users.without_preview()
                                                               or routine_users.is_missing(*self.selected))))
        self._show_none(why)
        self._list_cases()
        self._later()

    def _in_library(self):
        return routine_groups.group(self.selected[1], self.selected[0])[0] == routine_groups.LIBRARY

    def _why_none(self):
        """The reason why the selected routine has no preview, or ''."""
        if not self.selected or self.selected in routine_users.playable():
            return ''
        if self._in_library():
            return _tr("No preview: this is a function of Sony's library.")
        if routine_users.is_missing(*self.selected):
            return _tr('No preview: this version of the game lacks the routine or the object that shows it.')
        found = routine_users.without_preview().get(self.selected)
        if found == 'unused':
            return _tr('No preview: nothing in the game calls this routine.')
        if found == 'situation':
            return _tr('No preview: the situation in which this routine shows something could not be set up.')
        if found:
            return _tr('No preview: running this routine changed no picture or sound.')
        return _tr('No preview is known for this routine. Play Routine searches the level for one.')

    def _show_none(self, why):
        self.none.setText(why)
        self.none.setVisible(bool(why))
        (self.preview or self.space).setVisible(not why)

    def _list_cases(self):
        runs = self.selected and routine_users.runs(*self.selected)
        cases = routine_cases.cases(self.selected[1], self.selected[0]) if runs else ()
        labels = [case.label for case in cases]
        self.cases.clear()
        self.cases.addItem(_tr('From the start'), None)
        for case in cases:
            line = _tr('(line {0})').format(case.line + 1) if case.call or labels.count(case.label) > 1 else ''
            # Names of routines are long, and the line must be seen in the narrow list.
            self.cases.addItem(' '.join(filter(None, (line, case.label) if case.call else (case.label, line))), case)
        self.cases.setVisible(bool(cases))

    def play_case(self, line):
        """Play the selected routine from the case in a line of its code."""
        for index in range(1, self.cases.count()):
            if self.cases.itemData(index).line == line:
                self.cases.setCurrentIndex(index)
                self.play(*self.selected)

    def _later(self):
        if self.auto.isChecked() and self.selected and self.selected != self.played and not self._why_none():
            self.wait.start()

    def play(self, image, name):
        """A routine of MAIN.EXE is run in the open level."""
        self.wait.stop()
        if self.preview is None:
            ring = BusyRing(self.space)  # the first 3D view takes a while
            ring.set_busy(True)
            ring.repaint()
            self.preview = RoutinePreview(self.window_)
            self.layout().replaceWidget(self.space, self.preview)
            self.space.deleteLater()
            self.layout().setStretchFactor(self.preview, 1)
        if self.selected != (image, name):
            self.selected = image, name
            self._list_cases()
        self.played = self.selected
        self._show_none('')
        chunk = self.window_._chunk_of_image(image)
        self.preview.show_routine(image, name, 0 if chunk is None else self.window_.level_panel._area_of(chunk),
                                  self.cases.currentData())
