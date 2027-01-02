"""Runs one routine of the game with an actor that uses it, for the Play Routine window.

The actor's own code runs. Its state bytes are tried one after another until the code gets to the
routine; if it never does, the routine is called directly for the actor on every tick."""

from bisect import bisect_left
from collections import Counter
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from functools import lru_cache
import pickle
import re
import struct
from time import monotonic

import numpy as np

from game.builds import game_build
from game.characters import portrait, screens, showcase, sounds, steering, tomba_moves
from game.native_code import code_index, game_names, routine_users
from game.simulation import actor_sim as sim
from gui.i18n import tr as _tr
from psx.cpu import PASS, EmuError

ANIMATION = 0x46  # in an actor: the number of its animation
STATE = 4  # in an actor: lifecycle, action, step, part of the step
ACTIONS, STEPS = 40, 12
AHEAD = 600, 120, 1500  # places of Tomba in front of the actor
BUDGET = 150000
IDLE_TICKS, SCRIPT_TICKS = 40, 200
SHORTEST, LONGEST, AFTER = 60, 200, 30  # ticks shown: at least, at most, after the last run of the routine
ASSET_TICKS = 100
STANDING = 2  # the number of Tomba's animation
TOMBA_CLIPS = 0x80017FE8  # the table of his animations
ALL_STATES = tuple((life, action) for life in range(8) for action in range(256))
MOVED = 40  # further than he sinks into the ground while he stands
LEAP = 1500  # Tomba goes further than this in a tick only if the action goes wrong
SEARCH_TIME = 5  # seconds for all the actors of a routine
OF_TOMBA = re.compile('Tomba|Weapon|Attack|Boomerang|Grappl|Blackjack|Swing')  # in the name of a routine
OF_ACTOR = re.compile('Actor|Effect|Controller')
NEAR_EFFECT = 3  # routines on the way from an effect to the wanted one, at most
NEAR = 1500  # an effect further away chooses its own place
LINKED = 0x10  # in an actor: the one it belongs to
EFFECTS = 64  # effects of an area, at most
TRIED_STATES = 3  # of those from which a direct call changes the actor
NEXT_TO = 0x1800  # bytes between a routine and that of an actor it may belong to
TESTED = 60  # ticks, to see what a routine changes
TESTED_STEERED = 90  # the same when its code is steered
MOVES_CHECKED = 3  # moves of Tomba that are tried for a routine not named after him
ENOUGH = 8  # actors that are looked at after SEARCH_TIME
SLOTS = 20  # kinds of an actor that are tried
CALL_WINDOW = 24  # instructions before a call that are read for its arguments
OF_HANDLER = re.compile('^f_(Handle|Update)[A-Za-z0-9]*Actor$')  # the update routine of an actor
SETS_UP = 60  # calls that an actor may take to set itself up before a case begins
SETTLED = 3  # ticks
STATE_WAY, IDLE_WAY, DIRECT_WAY, MOVE_WAY, ASSET_WAY, SCREEN_WAY = 'state', 'idle', 'direct', 'move', 'asset', 'screen'
SHOWN = {'Tomba animation', 'Animation', 'Effect', 'Model'}  # assets that can be shown without the routine
SPAWN_EFFECT, ANIMATE = 'f_SpawnTransientEffectAtFixedPosition', 'f_SetActorAnimation'
ONE_PART, WHOLE_MODEL = 'f_InitializeSinglePartActorModel', 'f_InitializeMultiPartActorModel'


@dataclass(frozen=True)
class Role:
    """An actor that leads to the routine."""

    handler: int
    slot: int | None
    path: tuple  # [(image, routine)] from the actor's routine to the wanted one
    made: object = None  # what sets it up in the stage; None for one that no scene has
    tomba: bool = False  # it is Tomba
    move: tomba_moves.Move | None = None  # what he does
    effect: int | None = None  # it is this effect
    near: bool = False  # nothing leads from it to the routine; its code is only next to it
    check: bool = False  # it only shows the routine if something changes without it
    needs: 'Needs | None' = None
    screen: screens.Screen | None = None  # this is run, not an actor
    asset: tuple | None = None  # (kind, number, part of a model or what its skeleton_of_model gives): this is shown instead of the routine


TOMBA = 'Tomba'  # in Needs: his address
PLACE = 'place'  # in Needs: the address of the actor's position in whole units


@dataclass(frozen=True)
class Needs:
    """What a routine needs to change something, set for the preview."""

    handler: int = 0  # the actor (US address); 0 for an empty one
    slot: int | None = None
    world: tuple = ()  # ((US address, size, value), ...)
    put: tuple = ()  # ((offset in the actor, size, value), ...)
    state: tuple | None = None
    given: tuple | None = None  # the arguments after the actor
    first: int | None = None  # a routine called for the actor before
    effect: int | None = None  # it is this effect
    left: tuple = ()  # ((offset, size, value), ...) that an earlier actor left in the records of new ones
    script: str | None = None  # TOMBA if the script that runs is his


# {(area, US address of the routine): its Needs}, for routines that wait for a moment of the story or get
# something from their caller that is not a constant.
NEEDS = {
    # Its splashes get no settings, so they have those of the last splash of the temple's pig (0x8011C0C0).
    (8, 0x8011BF0C): Needs(effect=0x913, left=(
        (0x50, 2, 2), (0x54, 2, 0x7FF), (0x56, 2, 3), (0x58, 2, 6), (0x5A, 2, 0x20), (0x5C, 2, 0x3F),
        (0x5E, 1, 0x1F), (0x60, 2, 0x3F), (0x62, 2, 0x100))),
    (0, 0x80128D04): Needs(portrait.ZIPPO, state=(1, 0, 3, 0), put=((0x70, 1, 0),)),
    (0, 0x80120C50): Needs(0x8011DBA0, world=((0x800BFA47, 1, 1),), state=(2, 9, 0, 0)),
    (1, 0x80111C58): Needs(world=((0x80135314, 4, 0),)),
    (5, 0x8012CA78): Needs(0x8012D340, 0, world=((0x800BF858, 4, 0x100),), state=(1, 0, 0, 1),
                           put=((0x03, 1, 2), (0x0E, 2, 0), (0x66, 2, 4))),
    (5, 0x8012F8E8): Needs(0x801300F4, 7, world=((0x800BF9C6, 1, 1),), state=(1, 1, 0, 0)),
    (6, 0x80125D14): Needs(0x80125E4C, world=((sounds.GHOSTS_THROWN, 1, 4),), state=(1, 1, 0, 0),
                           script=TOMBA),
    (7, 0x8011BC1C): Needs(0x8011BAB4, 0, first=0x8011BBE4, script=TOMBA),
    (7, 0x80129B68): Needs(0x80129900, put=((0x14, 4, TOMBA),)),
    (8, 0x8011332C): Needs(world=((sim.PLAYER + 0x181, 1, 1),), state=(1, 5, 0, 0), given=(TOMBA, 0, 0)),
    (8, 0x8011C0C0): Needs(given=(PLACE, 0x20, 0)),
    (8, 0x8011D3A0): Needs(0x8011D144, 1, world=((0x800BFA46, 1, 0xF),), given=(0, 0, 0)),
    (11, 0x80117720): Needs(0x80116F00, put=((0x5E, 1, 1),)),
}


@dataclass(frozen=True)
class Plan:
    way: str
    start: sounds.Start
    call: int | None = None  # the routine to call directly
    once: bool = False  # on the first tick only
    steps: bool = False  # it is a step of a script: until it returns 1
    given: tuple = (0, 0, 0)  # what it is called with after the actor
    steer: str = ''  # steering.ONCE or EACH: the actor's code is made to go to the routine
    toward: tuple | None = None  # and from there to this (image, routine), which it calls


def address_of(node):
    """The address of a routine in the build in use, or None."""
    image, name = node
    at = code_index._address(name, image)
    if not at or image == 'MAIN' and at >= game_build.US_OVERLAY_BASE:  # a name for what an overlay puts there
        return None
    return game_build.current().address(at, image) or _between(at, image)


def _between(at, image):
    """The address of a second part of a routine, which the maps of the releases lack: as far behind the routine
    before it as in the US release, if the next one is too. The demos have other code in between."""
    if game_build.current().demo:
        return None
    starts = _starts(image)
    n = bisect_left(starts, at)
    here = lambda address: game_build.current().address(address, image)
    before = next(((start, here(start)) for start in reversed(starts[max(0, n - 3):n]) if here(start)), None)
    after = next(((start, here(start)) for start in starts[n + 1:n + 4] if here(start)), None)
    if before and after and after[1] - before[1] == after[0] - before[0]:
        return at - before[0] + before[1]
    return None


@lru_cache(maxsize=None)
def _starts(image):
    limit = game_build.US_OVERLAY_BASE if image == 'MAIN' else 1 << 32
    return sorted({at for _name, at in code_index.routines(image) if at and at < limit})


@contextmanager
def _uncaptured(world):
    """Sets actors up without reading what they draw, which takes most of the time."""
    if 'settle_captures' in vars(world):  # already off
        yield
        return
    world.settle_captures = lambda: world.owed.clear()
    try:
        yield
    finally:
        del world.settle_captures


def cast(stage):
    """{(routine, slot): start} of the actors with a model that the area's tables create."""
    if not hasattr(stage, 'cast'):
        stage.state, stage.cast = (), {}
        for start in stage._starts():
            with _uncaptured(stage.world):
                made = stage._run(start)
            for handlers, actor in made:
                slot = stage.world.mem.read(actor.address + sim.SLOT, 1) & 0x7F
                for handler in sorted(handlers, key=lambda h: h != actor.handler):
                    stage.cast.setdefault((handler, slot), start)
    return stage.cast


def _runs_an_actor(stage, node, address):
    """Whether a routine that no other one calls can be the update routine of an actor: the program has a
    pointer to it, or its name says so (the game does not use all of them)."""
    if any(routine_users.is_pointed_to(program, address) for program in (stage.overlay, stage.exe)):
        return True
    return bool(OF_ACTOR.search(game_names.shown(node[1], node[0])))


def effects(stage):
    """{address of the update or draw routine: number} of the effects of MAIN.EXE and of the area."""
    if not hasattr(stage, 'effects'):
        stage.effects, world, known = {}, stage.world, set()
        for image in ('MAIN', game_build.area_image(stage.area)):
            known |= {address_of((image, name)) for name, _at in code_index.routines(image)}
        stage.state = ()
        with _uncaptured(world):
            stage._run(lambda: None)
        before = world.snapshot()
        for group in (stage.area + 1, 0):
            for number in range(group << 8, (group << 8) + EFFECTS):
                try:
                    one = _spawn(stage, number, sim.PLAYER + sim.POSITION)
                    update = one and one.handler
                    if update not in known:
                        continue
                    stage.effects.setdefault(update, number)
                    world._run_free(one, BUDGET)
                    draw = world.mem.read(one.address + sim.DRAW, 4)
                    if draw in known:
                        stage.effects.setdefault(draw, number)
                except EmuError:
                    pass
                finally:
                    world.restore(before)
    return stage.effects


def _spawn(stage, number, position):
    """The actor of an effect created at the address of a position, or None."""
    world = stage.world
    world.cpu.call(_main(SPAWN_EFFECT), (number, position, 0), budget=BUDGET, sp=sim.STACK)
    actor = world.by_address.get(world.cpu.r[2])
    if actor is not None:
        actor.handler = world.mem.read(actor.address + sim.CALLBACK, 4)
    return actor


def written(stage, role, way):
    """An actor and its plan as text, for data/labels/playable_routines.tsv: the area (with p if it is
    purified), the routines from the actor's own to the shown one, the effect, the kind, the state, and how
    far Tomba is. '' for Tomba, an asset, and what NEEDS has."""
    if role.screen:
        path = '>'.join(':'.join(node) for node in role.path)
        return f"{stage.area}{'p' if stage.purified else ''} {path} screen {role.screen.key}{_steer_text(way)}"
    if role.move or role.tomba or role.asset or role.needs:
        return ''
    path = '>'.join(':'.join(node) for node in role.path if node[1])
    steer = _steer_text(way)
    slot, effect = ('-' if value is None else value for value in (role.slot, role.effect))
    state = '.'.join(map(str, way.start.state))
    lead = 'empty' if not role.handler and role.effect is None else 'near' if role.near else 'runs'
    return f"{stage.area}{'p' if stage.purified else ''} {path} {lead} {effect} {slot} {state} {way.start.ahead}{steer}"


def _steer_text(way):
    return ''.join(f' {word}' for word in (way.steer, way.toward and ':'.join(way.toward)) if word)


def _read_steer(words):
    """The same the other way: what it changes in a Plan."""
    steer, toward = (*words, '', '')[:2]
    return dict(steer=steer, toward=tuple(toward.split(':')) if toward else None)


def written_area(text):
    """(area, whether it is purified) of what `written` gives."""
    area = text.split(' ')[0]
    return int(area.rstrip('p')), area.endswith('p')


def read_written(stage, text, way):
    """(role, plan) of what `written` gives; None if the actor cannot be set up in this build."""
    _area, path, lead, *rest = text.split(' ')
    path = tuple(tuple(node.split(':')) for node in path.split('>'))
    if lead == 'screen':
        screen = screens.find(rest[0])
        return on_screen(path, screen, **_read_steer(rest[1:])) if screen and all(map(address_of, path)) else None
    effect, slot, state, ahead, *steer = rest
    steer = _read_steer(steer)
    slot, effect = (None if value == '-' else int(value) for value in (slot, effect))
    handler = 0 if lead == 'empty' or effect is not None else address_of(path[0])
    if handler is None or not address_of(path[-1]):
        return None
    role = Role(handler, slot, path, cast(stage).get((handler, slot)), effect=effect, near=lead == 'near')
    state = tuple(map(int, state.split('.')))
    if way != DIRECT_WAY:
        return role, replace(_life(state, int(ahead), way), **steer)
    actor = set_up(stage, role)
    return actor and (role, replace(direct(stage, actor, role, state), **steer))


def on_screen(path, screen, **steer):
    """(role, plan) of a routine that a screen runs, or that the first routine of the path leads to."""
    start = sounds.Start((0, 0, 0, 0), ticks=screen.ticks)
    return Role(0, None, tuple(path), screen=screen), Plan(SCREEN_WAY, start, **steer)


def _runners(stage, found):
    """The roles of actors in the middle of the paths of `found`. The first actor of such a path only
    creates the one that runs the routine."""
    out = {}
    for role in found:
        for n in range(len(role.path) - 1, 0, -1):
            where, routine = role.path[n]
            if OF_HANDLER.search(game_names.shown(routine, where)):
                path = role.path[n:]
                out.setdefault(path, Role(address_of(path[0]), None, path))
                break
    return list(out.values())


def _whole(image, name):
    """The routine that `name` is the last piece of, where the decompiler has split one, or None."""
    shown = game_names.shown(name, image)
    if not shown.endswith('_Rest'):
        return None
    return next((one for one, _at in code_index.routines(image) if game_names.shown(one, image) == shown[:-5]), None)


def given(stage, path):
    """The arguments after the actor that the callers of a routine give it by constant: (a1, a2, a3)."""
    base = game_build.current().overlay_base
    programs = [(stage.overlay, base), (stage.exe[0x800:], struct.unpack_from('<I', stage.exe, 0x18)[0])]
    target = address_of(path[-1])
    callers = [address_of(node) for node in reversed(path[:-1])]
    out = [0, 0, 0]
    for _step in range(3):
        users = []
        for program, start in programs:
            words = np.frombuffer(program, '<u4', len(program) // 4)
            users += [(words, start, int(at)) for at in np.nonzero(words == (0x0C000000 | target >> 2 & 0x3FFFFFF))[0]]
        for words, _start, at in users:
            known = _arguments(words, at)
            out = [have or known.get(5 + n, 0) for n, have in enumerate(out)]
        if any(out) or not callers or not users:
            break
        target = callers.pop(0)  # it may pass on what it got itself
        if target is None:
            break
    return tuple(out)


def _arguments(words, at):
    """{register: constant} for a1 to a3 at the call in word `at` of a program."""
    known = {0: 0}
    first = max(0, at - CALL_WINDOW)
    for n in [*range(first, at), at + 1]:
        if n >= len(words):
            break
        word = int(words[n])
        code, rs, rt, low = word >> 26, word >> 21 & 31, word >> 16 & 31, word & 0xFFFF
        signed = low - 0x10000 if low & 0x8000 else low
        if code == 3 or word & 0xFC00003F == 9 or word == 0x03E00008:  # after a call only the kept ones remain
            known = {r: v for r, v in known.items() if r == 0 or 16 <= r <= 23}
        elif code == 0 and word & 63 in (0x21, 0x25) and rs in known and rt in known:
            known[word >> 11 & 31] = known[rs] + known[rt] & 0xFFFFFFFF
        elif code == 0:
            known.pop(word >> 11 & 31, None)
        elif code == 15:
            known[rt] = low << 16
        elif code == 9 and rs in known:
            known[rt] = known[rs] + signed & 0xFFFFFFFF
        elif code == 13 and rs in known:
            known[rt] = known[rs] | low
        elif 8 <= code <= 14 or 32 <= code <= 38:
            known.pop(rt, None)
        known[0] = 0
    return {r: v for r, v in known.items() if 5 <= r <= 7}


def roles(stage, image, name):
    """The actors for a routine: an effect or another actor whose own code runs it, those of the area, then
    ones that only events create."""
    name = _whole(image, name) or name
    if not address_of((image, name)):
        return []
    needs = NEEDS.get((stage.area, code_index._address(name, image)))
    if needs:
        handler = game_build.current().address(needs.handler, image) if needs.handler else 0
        return [Role(handler, needs.slot, ((image, name),), effect=needs.effect, needs=needs)]
    found = _roles(stage, image, name)
    first = _runners(stage, found)
    if stage.area >= 0:
        overlay = game_build.area_image(stage.area)
        names = {address_of((where, one)): (where, one) for where in (overlay, 'MAIN') for one, _at in code_index.routines(where)}
        known = {names[at]: number for at, number in effects(stage).items() if at in names}
        program = stage.overlay if game_build.current().identity else None
        for path in routine_users.ways(image, name, set(known), overlay, program):
            if len(path) <= NEAR_EFFECT:
                first.append(Role(address_of(path[0]), None, tuple(path), effect=known[path[0]]))
    near = _neighbours(stage, image, name) if not first and not found else []
    # An empty actor, for a routine that builds a model itself or creates others.
    here = [role for role in first + found + near if role.handler is not None]  # None: not in this release
    return here + [Role(0, None, ((image, name),))]


def _neighbours(stage, image, name):
    """The actors whose routines are next to one that no actor leads to: the code of an actor is in one place."""
    target, ways = address_of((image, name)), {}
    if image == 'MAIN':
        return []
    known = {address_of((image, one)): one for one, _at in code_index.routines(image)}
    for (handler, slot), start in cast(stage).items():
        if handler in known and abs(handler - target) < NEXT_TO:
            ways.setdefault(handler, Role(handler, slot, ((image, known[handler]), (image, name)), start, near=True))
    return sorted(ways.values(), key=lambda role: abs(role.handler - target))[:2]


def _roles(stage, image, name):
    """The actors for a routine: those of the area first, then ones that only events create."""
    overlay = game_build.area_image(stage.area)
    program = stage.overlay if game_build.current().identity else None
    here = cast(stage)
    names = {}
    for where in (overlay, 'MAIN'):
        for routine, _at in code_index.routines(where):
            at = address_of((where, routine))
            if at:
                names[at] = where, routine
    actors = {names[handler] for handler, _slot in here if handler in names}
    out = []
    for path in routine_users.ways(image, name, actors, overlay, program):
        handler = address_of(path[0])
        out += [Role(handler, slot, tuple(path), start) for (h, slot), start in here.items() if h == handler]
    if OF_HANDLER.search(game_names.shown(name, image)) and not any(len(role.path) == 1 for role in out):
        out.append(Role(address_of((image, name)), None, ((image, name),)))  # those above only create it
    if not any(role.made for role in out):
        for path in routine_users.ways(image, name, None, overlay, program) if not out else ():
            handler = address_of(path[0])
            if handler and _runs_an_actor(stage, path[0], handler):
                out.append(Role(handler, None, tuple(path)))
        names = [(image, name), *(node for role in out for node in role.path)]
        if any('Tomba' in game_names.shown(routine, where) for where, routine in names):
            out.append(Role(0, None, ((image, name),), tomba=True))
    return out


def animation(stage, image, name, number):
    """What Stage.playing gives for animation `number` of an actor that runs the routine, or None."""
    for role in roles(stage, image, name)[:6]:
        actor = None if role.tomba else set_up(stage, role)
        found = actor and stage.playing(actor, number)
        if found and found[0] and found[1] == number:
            return found
    return None


class Tracer:
    """Runs moves of Tomba and notes which routines run in each."""

    def __init__(self, stage):
        self.stage, self.world, self.ran, self.watches = stage, stage.world, {}, {}
        self.names = {}  # {address: name shown}
        for image in ('MAIN', game_build.area_image(stage.area)):
            for name, _at in code_index.routines(image):
                self.names.setdefault(address_of((image, name)), game_names.shown(name, image))
        self.names.pop(None, None)

    def __enter__(self):
        hooks = self.world.cpu.hooks
        self.before, self.held = self.world.snapshot(), {at: hooks.get(at) for at in self.names}
        self.watches = {at: self._watch(at, first) for at, first in self.held.items()}
        return self

    def __exit__(self, *_):
        hooks = self.world.cpu.hooks
        for at, first in self.held.items():
            if first is None:
                hooks.pop(at, None)
            else:
                hooks[at] = first
        self.world.restore(self.before)

    def _watch(self, at, first):
        def run(cpu):
            self.ran.setdefault(at)  # in the order they first run
            if first is None:
                cpu.hooks.pop(at, None)  # once is enough, and each call of a hook takes time
                return PASS
            return first(cpu)

        return run

    def run(self, move):
        """({address: None} of the routines that run, {(animation, yaw, has he moved)})."""
        world, read, looks = self.world, self.world.mem.read, set()
        world.restore(self.before)
        self.ran.clear()
        world.cpu.hooks.update(self.watches)
        first = last = world._position(sim.PLAYER)
        tomba_moves.begin(world, move)
        for _tick in tomba_moves.run(world, move, BUDGET):
            here = world._position(sim.PLAYER)
            if world.by_address[sim.PLAYER].dead or abs(here - last).max() > LEAP:
                return dict(self.ran), set()  # this action needs something that is not there
            last = here
            looks.add((read(sim.PLAYER + ANIMATION, 1), read(sim.PLAYER + sim.TURN + 2, 2),
                       abs(here - first).max() > MOVED))
        return dict(self.ran), looks

    def actions(self, states, target, usual, standing):
        """[(move, what runs in it)] of the actions that have a routine of their own and can be seen.
        `usual`: what also runs in other moves. `standing`: how he looks when he does nothing."""
        out = []
        for state in states:
            keys = ((20, 60, tomba_moves.RIGHT),) if state in tomba_moves.SWIMS else ()
            if target:
                keys = ((40, 44, tomba_moves.JUMP),)
            move = tomba_moves.Move(tomba_moves.ACTION, keys, 100, state=state, target=target)
            ran, looks = self.run(move)
            own = [at for at in ran if at not in usual and OF_TOMBA.search(self.names[at])]
            if own and looks - standing:
                out.append((move, ran, own))
        shared = Counter(at for _move, _ran, own in out for at in own)
        for n, (move, ran, own) in enumerate(out):
            runs = lambda at: self.names[at].startswith(('f_Update', 'f_Handle'))  # more telling than a helper
            routine = min(own, key=lambda at: (shared[at] > 4, not runs(at)))
            out[n] = replace(move, routine=self.names[routine]), ran
        return out


def _trace(stage, exe):
    """(start, what runs while Tomba stands, [(move, what runs in it)]) with addresses of routines."""
    if hasattr(stage, 'trace'):
        return stage.trace
    world, stage.trace = stage.world, None
    with _uncaptured(world):
        actor = tomba_moves.stand(stage, exe)
        if actor is None:
            return None
        start = sounds.Start(_now(stage, actor), through=ALL_STATES)
        with tomba_moves.attacks(world), Tracer(stage) as tracer:
            standing, still = tracer.run(tomba_moves.Move('', (), 60))
            found = [(move, tracer.run(move)[0]) for move in tomba_moves.on_the_level(world, BUDGET)]
            usual = set(standing).union(*(ran for _move, ran in found))
            alone = [state for state in tomba_moves.STATES if state not in tomba_moves.HOLDING]
            found += tracer.actions(alone, None, usual, still)
        for target in cast(stage):
            held = _holding(stage, exe, target)
            if held:
                with tomba_moves.attacks(world), Tracer(stage) as tracer:
                    thrown = tracer.actions(tomba_moves.HOLDING, target, usual, still)
                if thrown:
                    found += thrown
                    break
    stage.trace = start, standing, found
    return stage.trace


def _holding(stage, exe, target):
    """Tomba on the ground, with an actor of the level that he can lift, or None."""
    stage.state, start = (), cast(stage)[target]
    actor = stage._made(start, *target)
    kind = actor and stage.world.mem.read(actor.address + showcase.KIND, 1)
    if actor is None or kind not in tomba_moves.LIGHT or not stage.world._parts(actor, stage.world._maps()[0]):
        return None
    return tomba_moves.stand(stage, exe, lambda: stage._made(start, *target))


def moves(stage, exe, image, name, others=False):
    """[(role, plan)] of Tomba's moves that show a routine of his or of his weapons. One that also runs
    while he stands belongs to no move, except his main routine, which has them all. With `others`, the
    moves that run a routine that is not named after him."""
    target, trace = address_of((image, name)), _trace(stage, exe)
    whole = target == game_build.current().main(tomba_moves.FRAME)
    his = whole or OF_TOMBA.search(game_names.shown(name, image))
    if not trace or not target or bool(his) == others:
        return []
    start, standing, ran_in = trace
    if target in standing and not whole:
        return []
    found = [move for move, ran in ran_in if target in ran]
    if not whole:  # what buttons can do comes before the actions the game starts
        found = [move for move in found if not move.state] or found
    if others:
        found = found[:MOVES_CHECKED]
    return [
        (Role(0, None, ((image, name),), exe, True, move, check=others),
         Plan(MOVE_WAY, replace(start, ticks=move.ticks, state=(*move.state, 0, 0) if move.state else start.state)))
        for move in found
    ]


def set_up(stage, role):
    with _uncaptured(stage.world):
        return _set_up(stage, role)


def _set_up(stage, role):
    stage.world.left_in_records = ()
    actor = _actor(stage, role)
    if role.needs:
        stage.world.left_in_records = role.needs.left
    if actor is None or role.needs is None:
        return actor
    world, at, needs = stage.world, actor.address, role.needs
    write = world.mem.write
    image = game_build.area_image(stage.area)
    for address, size, value in needs.world:
        write(game_build.current().address(address, image), size, value)
    for offset, size, value in (*needs.put, *((STATE + n, 1, value) for n, value in enumerate(needs.state or ()))):
        write(at + offset, size, sim.PLAYER if value == TOMBA else value)
    write(sim.SCRIPT_ACTOR, 4, at)
    if needs.first:
        count, routine = len(world.actors), game_build.current().address(needs.first, image)
        world.cpu.call(routine, (at, 0, 0), budget=BUDGET, sp=sim.STACK)
        for one in world.actors[count:]:
            one.handler = world.mem.read(one.address + sim.CALLBACK, 4)
            for _tick in range(2):
                world._run_free(one, BUDGET)
    if needs.script == TOMBA:
        _add_tomba(world)
        write(sim.SCRIPT_ACTOR, 4, sim.PLAYER)
    return actor


def _actor(stage, role):
    """The actor of a role, ready to run, or None if its code builds no model."""
    stage.state, world = (), stage.world
    if role.move:
        target = role.move.target
        return _holding(stage, role.made, target) if target else tomba_moves.stand(stage, role.made)
    if role.tomba:
        stage._run(lambda: None)
        world.add_player()
        for _tick in range(4):
            world._run_player()
        world._map_cache = None
        return world.by_address[sim.PLAYER]
    if role.effect is not None:
        return _effect(stage, role.effect)
    if role.handler == 0 and not role.tomba:
        stage._run(lambda: stage._bare(0, 0))
        if role.needs:
            _add_tomba(world)
            tomba, blank = world.by_address[sim.PLAYER], world.actors[0]
            world.mem.load(blank.address + sim.POSITION, world.mem.bytes(tomba.address + sim.POSITION, 12))
        return world.actors[0]
    if role.made is not None:
        actor = stage._made(role.made, role.handler, role.slot)
        if actor is not None:
            # A boss is set up by its introduction and fights with another routine.
            world.mem.write(actor.address + sim.CALLBACK, 4, role.handler)
            actor.handler = role.handler
        return actor
    actor = None if role.slot else stage.prepared(role.handler)
    if actor is not None:
        return actor
    for slot in range(4) if role.slot is None else (role.slot,):
        actor = stage._made(lambda s=slot: stage._bare(role.handler, s), role.handler, None)
        if actor is not None:
            return actor
    # One that is drawn without a model, such as a flame.
    stage._run(lambda: stage._bare(role.handler, role.slot or 0))
    return next((a for a in world.actors if not a.dead and world.mem.read(a.address + sim.PART_COUNT, 1) == 0), None)


def _add_tomba(world):
    world.add_player()
    world._run_player()  # builds his model, and in a boss level then waits for the disc
    world._map_cache = None


def _effect(stage, number):
    """An effect created where Tomba stands, and belonging to him."""
    world = stage.world
    stage._run(lambda: None)
    _add_tomba(world)
    try:
        actor = _spawn(stage, number, sim.PLAYER + sim.POSITION)
    except EmuError:
        return None
    if actor is not None:
        world.mem.write(actor.address + LINKED, 4, sim.PLAYER)
    return actor


class Watch:
    """Counts the runs of a routine while it is open."""

    def __init__(self, world, address):
        self.hooks, self.address, self.runs = world.cpu.hooks, address, 0

    def __enter__(self):
        self.before = self.hooks.get(self.address)
        self.hooks[self.address] = self._run
        return self

    def _run(self, cpu):
        self.runs += 1
        return PASS if self.before is None else self.before(cpu)

    def __exit__(self, *_):
        if self.before is None:
            del self.hooks[self.address]
        else:
            self.hooks[self.address] = self.before


def _search(stage, actor, goal, states, ticks, aheads=AHEAD[:1], until=None):
    """The first (state, ahead) from which the actor's code runs the routine at `goal`."""
    world, at = stage.world, actor.address
    before = world.snapshot()
    try:
        with Watch(world, goal) as watch, portrait.Waits(world, at) as waits:
            for ahead in aheads:
                for state in states:
                    if until is not None and monotonic() > until:
                        return None
                    world.restore(before)
                    waits.reset()
                    one = world.by_address[at]
                    for n, value in enumerate(state):
                        world.mem.write(at + STATE + n, 1, value)
                    stage._put_tomba(at, ahead, 0)
                    for _tick in range(ticks):
                        waits.step()
                        world._run_free(one, BUDGET)
                        if watch.runs:
                            return state, ahead
                        if one.dead:
                            break
    finally:
        world.restore(before)
    return None


def _direct(stage, actor, target, call=True, moves=True, arguments=(0, 0, 0)):
    """(a routine in free memory that calls `target` for the actor, then poses it and moves its
    animation on, where it keeps the value `target` returned)"""
    world = stage.world
    transform = world._transform_of(actor.handler) or (None if target and actor.handler else sim.TRANSFORMS[1])
    value = world._alloc(4)
    world.mem.write(value, 4, 0)
    code = [0x27BDFFD8, 0xAFBF0020, 0xAFA40018]  # keep ra and the actor
    for routine in filter(None, (call and target, transform, transform and moves and sim.ADVANCE_SKELETAL)):
        code.append(0x8FA40018)
        for register, value_given in zip((5, 6, 7), arguments if routine == target else (0, 0, 0)):
            code += [0x3C000000 | register << 16 | value_given >> 16, 0x34000000 | register * 0x210000 | value_given & 0xFFFF]
        code += [0x0C000000 | routine >> 2 & 0x3FFFFFF, 0]
        if routine == target:
            code += [0x3C010000 | value + 0x8000 >> 16, 0xAC220000 | value & 0xFFFF]
    code += [0x8FBF0020, 0, 0x03E00008, 0x27BD0028]
    at = world._alloc(len(code) * 4)
    world.mem.load(at, struct.pack(f'<{len(code)}I', *code))
    return at, value


def _address(stage, actor, value):
    """A value of Needs.given as a number."""
    world = stage.world
    if value == PLACE:
        at = world._alloc(8)
        for n, whole in enumerate(world._position(actor.address)):
            world.mem.write(at + 2 * n, 2, int(whole) & 0xFFFF)
        return at
    return sim.PLAYER if value == TOMBA else value


def _creates(stage, actor, target, arguments=()):
    """Whether one call of a routine for the actor creates other actors."""
    world = stage.world
    before, count = world.snapshot(), len(world.actors)
    try:
        world.cpu.call(target, (actor.address, *arguments), budget=BUDGET, sp=sim.STACK)
    except EmuError:
        pass
    finally:
        made = len(world.actors) > count
        world.restore(before)
    return made


def _life(state, ahead, way=STATE_WAY):
    return Plan(way, sounds.Start(state, ticks=LONGEST, ahead=ahead, through=ALL_STATES))


def steered(stage, role, way):
    """While it is open, the code on the path of the role goes to its last routine (see steering.py)."""
    if not way.steer:
        return nullcontext()
    nodes = role.path[-1:] if way.call else role.path
    path = [address_of(node) for node in (*nodes, *filter(None, (way.toward,)))]
    held = lambda at: held_at(stage, at)
    if not all(path) or not steering.can(stage.world, path, held):
        raise portrait.NoModel(_tr('This action could not be shown.'))
    return steering.steer(stage.world, path, way.steer == steering.EACH, held)


def held_at(stage, address):
    """Where the scripts and tables of the level and of MAIN.EXE hold an address."""
    word, out = struct.pack('<I', address), []
    main = struct.unpack_from('<I', stage.exe, 0x18)[0]
    for program, base in ((stage.overlay, game_build.current().overlay_base), (stage.exe[0x800:], main)):
        at = -1
        while (at := program.find(word, at + 1)) >= 0:
            out.append(base + at)
    return out


def _now(stage, actor):
    return tuple(stage.world.mem.read(actor.address + STATE + n, 1) for n in range(4))


def plan(stage, actor, role, until=None):
    """How the actor's own code gets to the last routine of its path, or None."""
    if role.tomba:
        found = _search(stage, actor, address_of(role.path[-1]), [_now(stage, actor)], IDLE_TICKS, until=until)
        return found and _life(*found, IDLE_WAY)
    if not role.handler:
        return None
    goals = [address_of(node) for node in role.path]
    target, now = goals[-1], _now(stage, actor)
    if target == role.handler:
        return _life(now, AHEAD[0], IDLE_WAY)
    found = _search(stage, actor, target, [now], IDLE_TICKS, AHEAD, until)
    if found:
        return _life(*found, IDLE_WAY)
    actions = [(1, action, 0, 0) for action in range(ACTIONS)]
    others = [(life, action, 0, 0) for life in (0, 2, 3, 4) for action in range(8)]
    steps = [(1, action, step, 0) for action in range(ACTIONS) for step in range(1, STEPS)]
    for states, ticks, aheads in ((actions, 2, AHEAD[:2]), (others, 2, AHEAD[:1])):
        found = _search(stage, actor, target, states, ticks, aheads, until)
        if found:
            return _life(*found)
    # A step of a script, or an actor this one creates: get to what starts it, then wait.
    for goal in reversed(goals[1:-1]):
        found = goal and _search(stage, actor, goal, [now, *actions, *others], 2, until=until)
        if found:
            found = _search(stage, actor, target, [found[0]], SCRIPT_TICKS, until=until)
            if found:
                return _life(*found)
            break
    found = _search(stage, actor, target, steps, 1, until=until)
    return found and _life(*found)


def _seen_in(world, actor):
    """What a call can change in the picture of an actor: its place, turn, size, animation and parts."""
    read, at = world.mem.bytes, actor.address
    parts = [world.mem.read(at + sim.PARTS + 4 * n, 4) for n in range(world.mem.read(at + sim.PART_COUNT, 1))]
    return (read(at + sim.POSITION, 12), read(at + 0x54, 6), read(at + 0xB8, 6), read(at + sim.ANIM_STEP, 4),
            [read(part, 0x44) for part in parts if sim._in_ram(part)], len(world.actors))


def _states(stage, actor, target, arguments):
    """The states of the actor from which one call of a routine changes what is seen, the present one first."""
    world, at, now = stage.world, actor.address, _now(stage, actor)
    before, still, out = world.snapshot(), _seen_in(world, actor), {}
    states = [now, *((1, action, step, 0) for step in range(8) for action in range(12)),
              *((1, 0, 0, part) for part in range(1, 8))]
    for state in states:
        for n, value in enumerate(state):
            world.mem.write(at + STATE + n, 1, value)
        try:
            world.cpu.call(target, (at, *arguments), budget=BUDGET, sp=sim.STACK)
            seen = _seen_in(world, world.by_address[at])
            if seen != still:
                out.setdefault(pickle.dumps(seen), state)
        except EmuError:
            pass
        finally:
            world.restore(before)
        if len(out) == TRIED_STATES:
            break
    return list(out.values())


def direct(stage, actor, role, state=None):
    """The plan that calls the routine itself."""
    target = address_of(role.path[-1])
    start = sounds.Start(state or _now(stage, actor), ticks=LONGEST, ahead=AHEAD[0], through=ALL_STATES)
    arguments = given(stage, role.path)
    if role.needs and role.needs.given:
        arguments = tuple(_address(stage, actor, value) for value in role.needs.given)
    once = _creates(stage, actor, target, arguments)
    return Plan(DIRECT_WAY, start, target, once, role.path[-1][1].endswith('ScriptStep'), arguments)


def _slot(stage, role, until):
    """The kind of an actor that no scene places from which its code runs the routine, or None."""
    if role.made or role.tomba or not role.handler or role.effect is not None or len(role.path) < 2:
        return None
    target = address_of(role.path[-1])
    for slot in range(4, SLOTS):
        if monotonic() > until:
            return None
        actor = set_up(stage, replace(role, slot=slot))
        if actor is not None and _search(stage, actor, target, [_now(stage, actor)], 4, until=until):
            return slot
    return None


def choose(stage, found):
    """[(role, plan)] of the roles that can show the routine, the best first: those whose own code
    gets to it (with a model, then sprites), then those for which it is called."""
    until, own, called, bare = monotonic() + SEARCH_TIME, [], [], []
    for role in found:
        if monotonic() > until and (own or len(called) + len(bare) >= ENOUGH) and role.handler:
            continue  # a routine like rcos, that hundreds of actors run
        actor = set_up(stage, role)
        if actor is None:
            continue
        if not role.tomba and not stage.world._parts(actor, stage.world._maps()[0]):
            bare.append(role)
            continue
        way = None if own and monotonic() > until else plan(stage, actor, role, until)
        if way:
            own.append((role, way))
            continue
        slot = None if role.needs else _slot(stage, role, until)
        if slot is not None:
            role = replace(role, slot=slot)
            own.append((role, plan(stage, set_up(stage, role), role, until)))
            continue
        called.append(role)
    without_model = []
    for role in bare:
        actor = set_up(stage, role)
        without_model.append((role, actor and plan(stage, actor, role, until)))
    reached = [each for each in without_model if each[1]]
    return own + reached + [(role, None) for role in called] + [each for each in without_model if not each[1]]


def _writable(address):
    """In memory, where the simulation also has room for actors, or in the scratchpad."""
    return 0x80010000 <= address < 0x80800000 or 0x1F800000 <= address < 0x1F800400


EVERY_TICK = re.compile(r'f_(Update|Draw|Advance|Move|Render|Submit|Track|Follow|Run)')  # calls that go on


class InCase:
    """Puts a routine into one case of its code (routine_cases.Case) when it is called, or leads it to a call."""

    def __init__(self, world, case, target, wait=steering.SET_UP):
        """`wait`: calls in which an actor in state 0 may set itself up first."""
        self.mem, self.case, self.calls, self.at = world.mem, case, 0, None  # `at`: the tick it was done at
        self.wanted = {one.at: one.value for one in case.sets if one.base == 0}
        self.wait, self.tick, self.lead, self.led_once = wait, 0, None, False
        if case.call:
            node, place, count = case.call
            callee = address_of(node)
            self.lead = callee and steering.Call(
                world, target, callee, place, count, game_build.current().main(sim.ANIMATION_FRAME),
                bool(EVERY_TICK.match(game_names.shown(node[1], node[0]))))
            if not self.lead or not self.lead.goals:
                raise portrait.NoModel(_tr('This action could not be shown.'))

    def led(self):
        """While it is open, the routine goes to the call of the case."""
        return self.lead.hooked(self._reached) if self.lead else nullcontext()

    def _reached(self):
        if self.at is None:
            self.at = self.tick

    def enter(self, cpu, tick):
        self.calls += 1
        if self.lead:
            self.tick, actor = tick, cpu.r[4]
            if self.calls > self.wait or not _writable(actor) or self.mem.read(actor + STATE, 1):
                if not self.led_once:
                    self._set(cpu)
                self.led_once = True
                self.lead.turn()
            return
        for one in self.case.sets:
            if one.base == 'argument':
                cpu.r[4 + one.at] = one.value & 0xFFFFFFFF
        if self.at is None and not self._unready(cpu) and self._set(cpu):
            self.at = tick

    def _set(self, cpu):
        """Write the values that the case asks for. False if one has no place in memory."""
        for one in self.case.sets:
            if one.base != 'argument':
                address = one.at if one.base == 'global' else cpu.r[4 + one.base] + one.at
                if not _writable(address):
                    return False
                self.mem.write(address, one.size, one.value & (1 << 8 * one.size) - 1)
        return True

    def _unready(self, cpu):
        """Whether the actor still sets itself up, in state 0. Its model is made there."""
        if self.calls > SETS_UP or not any(STATE < at for at in self.wanted) and not self.wanted.get(STATE):
            return False
        actor = cpu.r[4]
        return (_writable(actor) and self.wanted.get(STATE) != 0
                and self.mem.read(actor + STATE, 1) == 0)


def _shoot(stage, actor, role, way, ticks, call=True, skip=False, case=None):
    """(frames, take, [ticks the routine ran at]). With `skip`, the routine returns at once."""
    world, start, ran, move = stage.world, way.start, [], role.move
    target = address_of(role.path[-1])
    handler, value = _direct(stage, actor, way.call, call, arguments=way.given) if way.call else (None, None)
    start = sounds.Start(start.state, ticks=ticks, ahead=start.ahead, through=start.through)
    action = sounds.Action('', start=start)
    take = tomba_moves.MoveTake(action, move) if move else showcase.Take(action)
    take.draws = not world._parts(actor, world._maps()[0]) or bool(world.mem.read(actor.address + sim.DRAW, 4))
    script = way.call and way.steps
    done = False

    def run(cpu):
        nonlocal done
        done = done or bool(ran) and (way.once or script and world.mem.read(value, 4) == 1)
        if way.call and done:
            return 0
        if case:
            case.enter(cpu, take.tick)
        ran.append(take.tick)
        return 0 if skip else PASS

    with steered(stage, role, way), Watch(world, target) as watch:
        world.cpu.hooks[target] = lambda cpu: run(cpu) if watch.before is None or skip else run(cpu) and watch.before(cpu)
        frames = stage.act(actor, start, ((), 0), take, handler, still=take.draws)
    return frames, take, ran


def all_seen(frames, take):
    """All that is seen and heard, to compare two recordings."""
    return pickle.dumps((frames, take.polys, take.events))


def alike(one, other):
    """Whether two recordings (frames, take) look and sound the same. A recording that ended because the
    code failed is compared as far as it goes."""
    if any(getattr(take, 'failed', False) for _frames, take in (one, other)):
        length = min(len(frames) for frames, _take in (one, other))
        if length:
            one, other = (_first_ticks(frames, take, length) for frames, take in (one, other))
            return pickle.dumps(one) == pickle.dumps(other)
    return all_seen(*one) == all_seen(*other)


def _first_ticks(frames, take, length):
    return (frames[:length], {tick: mesh for tick, mesh in take.polys.items() if tick < length},
            [event for event in take.events if event[0] < length])


def still(frames, take):
    """Whether nothing moves and no sound plays, after the ticks in which an actor is set up."""
    if take.events or len(frames) <= SETTLED:
        return False
    parts = lambda tick: [(part.position.round(1).tolist(), part.matrix.round(3).tolist()) for part in frames[tick]]
    drawn = lambda tick: [value for key, value in (take.polys.get(tick) or {}).items() if key != 'groups']
    if any(parts(tick) != parts(SETTLED) for tick in range(SETTLED, len(frames))):
        return False
    first = pickle.dumps(drawn(0))
    return all(pickle.dumps(drawn(tick)) == first for tick in range(len(frames)))


def assets(stage, exe, image, name):
    """[(role, plan)] of the animations, effects and models that a routine names by a constant."""
    out = {}
    for kind, number, line in code_index.assets(name, image, each=True):
        part = None
        if kind == 'Model':
            part = code_index.part_of_model(name, image, line)
            if part is None:
                part = code_index.skeleton_of_model(name, image, line)
        if kind in SHOWN and number >= 0 and (kind != 'Model' or part is not None):
            out[kind, number, part] = None
    plan = Plan(ASSET_WAY, sounds.Start((0, 0, 0, 0), ticks=ASSET_TICKS, through=ALL_STATES))
    return [(Role(0, None, ((image, name),), exe, asset=asset), plan) for asset in out]


class AssetTake(showcase.Take):
    """A recording of an effect on its own: creates it at the start."""

    def __init__(self, effect):
        super().__init__(sounds.Action('', start=sounds.Start((0,))))
        self.effect = effect

    def begin(self, stage, actor, models, out):
        super().begin(stage, actor, models, out)
        if self.effect is not None:
            self.world.cpu.call(_main(SPAWN_EFFECT), (self.effect, actor.address + sim.POSITION, 0),
                                budget=BUDGET, sp=sim.STACK)


def _main(name):
    at = address_of(('MAIN', name))
    if not at:
        raise portrait.NoModel(f'{name} is not in this release')
    return at


def _asset_actor(stage, role):
    """(what shows an asset, ready to be recorded; whether it moves), or None."""
    world, (kind, number, part) = stage.world, role.asset
    stage.state = ()
    call = lambda routine, *given: world.cpu.call(_main(routine), given, budget=BUDGET, sp=sim.STACK)
    if kind == 'Animation':
        for one in roles(stage, *role.path[0])[:6]:
            actor = None if one.tomba else set_up(stage, one)
            playing = actor and stage.playing(actor, number)
            if playing and playing[1] == number:
                world.mem.write(actor.address + 0x7C, 4, stage._table(actor))
                call(ANIMATE, actor.address, number, 0)
                return actor, True
        return None
    if kind == 'Model':
        if number not in world.files:
            return None
        stage._run(lambda: stage._bare(0, 0))
        actor = world.actors[0]
        if isinstance(part, tuple):
            count, table = part
            table = game_build.current().address(table, role.path[0][0] if table >= sim.OVERLAY_BASE else 'MAIN')
            call(WHOLE_MODEL, actor.address, count, world.files[number][0], table)
        else:
            call(ONE_PART, actor.address, number, part)
        return actor, False
    stage._run(lambda: None)
    world.add_player()
    world._run_player()  # builds his model, and in a boss level then waits for the disc
    world._map_cache = None
    player = world.by_address[sim.PLAYER]
    # From here he is posed like any other actor: his own code would choose another animation.
    player.dead = player.player = False
    world.cpu.call(game_build.current().main(showcase.SET_ANIMATION),
                   (sim.PLAYER, number if kind == 'Tomba animation' else STANDING, 0), budget=BUDGET, sp=sim.STACK)
    return player, True


def _at_effect(stage, actor, number):
    """Moves Tomba to an effect that chooses its own place."""
    world, at = stage.world, actor.address + sim.POSITION
    before = world.snapshot()
    try:
        one = _spawn(stage, number, at)
        if one is not None:
            world._run_free(one, BUDGET)
        there = one is not None and not one.dead and world.mem.bytes(one.address + sim.POSITION, 12)
        far = there and np.linalg.norm(world._position(one.address) - world._position(actor.address)) > NEAR
    except EmuError:
        far = False
    finally:
        world.restore(before)
    if far:
        world.mem.load(at, there)


def _beside_created(stage, actor, role):
    """Moves an empty actor to what the routine creates, if that is far away."""
    world, at = stage.world, actor.address
    before, count, there = world.snapshot(), len(world.actors), None
    try:
        world.cpu.call(address_of(role.path[-1]), (at, *given(stage, role.path)), budget=BUDGET, sp=sim.STACK)
        for one in world.actors[count:]:
            one.handler = world.mem.read(one.address + sim.CALLBACK, 4)
            world._run_free(one, BUDGET)
            place = world._position(one.address)
            if not one.dead and np.linalg.norm(place - world._position(at)) > NEAR:
                there = place
                break
    except EmuError:
        pass
    finally:
        world.restore(before)
    if there is not None:
        for n, whole in enumerate(there):
            world.mem.write(at + sim.POSITION + 2 + 4 * n, 2, int(whole) & 0xFFFF)


def _show_asset(stage, role, way):
    try:
        ready = _asset_actor(stage, role)
    except EmuError as error:
        raise portrait.NoModel(_tr('This action could not be shown.')) from error
    if ready is None:
        raise portrait.NoModel(_tr('This action could not be shown.'))
    actor, moves = ready
    if role.asset[0] == 'Effect':
        _at_effect(stage, actor, role.asset[1])
        actor = stage.world.by_address[actor.address]
    before = stage.world.snapshot()
    try:
        kind, number, _part = role.asset
        take = AssetTake(number if kind == 'Effect' else None)
        start = way.start
        if kind.endswith('nimation'):
            table = stage._table(actor) if kind == 'Animation' else game_build.current().main(TOMBA_CLIPS)
            clip = table and stage._clip(bytes(stage.world.mem.ram), table, number)
            if clip:
                start = replace(start, ticks=min(LONGEST, max(SHORTEST, clip.duration)))
        poser, _value = _direct(stage, actor, None, False, moves)
        frames = stage.act(actor, start, ((), 0), take, poser, still=True)
        if kind == 'Effect':
            alone = AssetTake(None)
            if alike((frames, take), (stage.act(actor, start, ((), 0), alone, poser, still=True), alone)):
                frames = []  # nothing comes of it here
    except EmuError as error:
        raise portrait.NoModel(_tr('This action could not be shown.')) from error
    finally:
        stage.world.restore(before)
    if not any(frames):
        raise portrait.NoModel(_tr('This action could not be shown.'))
    return actor, frames, take, [], way


def _each_wait(show):
    """Shows a case. Some routines run only once, so if the call was not reached there is no wait for the set up."""

    def both(stage, role, *rest, case=None):
        for wait in (steering.SET_UP, 0) if case and case.call else (steering.SET_UP,):
            try:
                return show(stage, role, *rest, case=case, wait=wait)
            except portrait.NoModel:
                if not wait or not case or not case.call:
                    raise

    return both


@_each_wait
def _show_screen(stage, role, way, case=None, wait=0):
    begins = None
    try:
        screens.set_up(stage, role.screen)
        begins = case and InCase(stage.world, case, address_of(role.path[-1]), wait)
        with steered(stage, role, way), begins.led() if begins else nullcontext():
            frames, events, ran = screens.record(stage, role.screen, address_of(role.path[-1]), begins=begins)
    except EmuError as error:
        raise portrait.NoModel(_tr('This action could not be shown.')) from error
    if not any(frames) or begins and begins.at is None:
        raise portrait.NoModel(_tr('This action could not be shown.'))
    if begins:
        cut = begins.at
        frames, ran = frames[cut:], [tick - cut for tick in ran if tick >= cut]
        events = [(tick - cut, *sound) for tick, *sound in events if tick >= cut]
    if role.screen.call and role.screen.call[0] == screens.HEARD:
        frames += frames[-1:] * (screens.HEARD_TICKS - len(frames))
    return stage.world.by_address[sim.PLAYER], [[] for _tick in frames], screens.ScreenTake(frames, events), ran, way


def changes(stage, role, way):
    """Whether something looks or sounds different when the routine does nothing. NoModel if the actor
    cannot be shown."""
    target = address_of(role.path[-1])
    if role.screen:
        with steered(stage, role, way):
            return screens.changes(stage, role.screen, target)
    looks = []
    for skip in (False, True):
        actor = set_up(stage, role)
        if actor is None:
            raise portrait.NoModel(_tr('This action could not be shown.'))
        before = stage.world.snapshot()
        try:
            shot = _shoot(stage, actor, role, way, TESTED_STEERED if way.steer else TESTED, skip=skip)
            looks.append(shot[:2])
            if not skip and (not shot[2] or not any(shot[0]) and not any(shot[1].polys.values())):
                return False
        except (EmuError, portrait.NoModel):
            if not skip:
                raise
            return True  # the actor does not work without it
        finally:
            stage.world.restore(before)
    return not alike(*looks)


def play(stage, role, way=None, case=None):
    """(actor, [parts of each tick], the take with the effects, [ticks at which the routine ran],
    plan). Without a plan the routine is called directly. NoModel if nothing is drawn, or if a routine
    that is called directly changes nothing. `case`: the routine_cases.Case to begin in."""
    if case and role.asset:
        raise portrait.NoModel(_tr('This action could not be shown.'))
    if role.asset:
        return _show_asset(stage, role, way)
    if role.screen:
        return _show_screen(stage, role, way, case=case)
    if role.check and not changes(stage, role, way):
        raise portrait.NoModel(_tr('This action could not be shown.'))
    actor = set_up(stage, role)
    if actor is None:
        raise portrait.NoModel(_tr('This action could not be shown.'))
    if not role.handler and not role.tomba and role.effect is None and (way is None or way.way == DIRECT_WAY):
        _beside_created(stage, actor, role)
    if way is None and not role.move:
        ways = [direct(stage, actor, role)]
        ways += [direct(stage, actor, role, state)
                 for state in _states(stage, actor, ways[0].call, ways[0].given) if state != ways[0].start.state]
        for way in ways:
            try:
                return _play(stage, role, actor, way, case=case)
            except portrait.NoModel:
                actor = set_up(stage, role)
        raise portrait.NoModel(_tr('This action could not be shown.'))
    return _play(stage, role, actor, way, case=case)


@_each_wait
def _play(stage, role, actor, way, case=None, wait=0):
    before = stage.world.snapshot()
    begins = case and InCase(stage.world, case, address_of(role.path[-1]), wait)
    try:
        with tomba_moves.attacks(stage.world), begins.led() if begins else nullcontext():
            shoot = lambda call: _shoot(stage, actor, role, way, way.start.ticks, call, case=begins)
            frames, take, ran = shoot(True)
            if way.call:
                stage.world.restore(before)
                still, without, _ran = shoot(False)
                if alike((frames, take), (still, without)):
                    raise portrait.NoModel(_tr('This action could not be shown.'))
    finally:
        stage.world.restore(before)
    if begins and begins.at is None:
        raise portrait.NoModel(_tr('This action could not be shown.'))
    if begins and begins.at:
        del frames[:begins.at]
        take.cut(begins.at)
        ran = [tick - begins.at for tick in ran if tick >= begins.at]
    ticks = way.start.ticks if role.move else max(SHORTEST, max(ran, default=0) + AFTER)
    del frames[ticks:]
    take.polys = {tick: mesh for tick, mesh in take.polys.items() if tick < ticks}
    take.events = [event for event in take.events if event[0] < ticks]
    if not any(frames) and not any(take.polys.values()):
        raise portrait.NoModel(_tr('This action could not be shown.'))
    return actor, frames, take, ran, way
