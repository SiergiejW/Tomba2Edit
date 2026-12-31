"""Runs one routine of the game with an actor that uses it, for the Play Routine window.

The actor's own code runs. Its state bytes are tried one after another until the code gets to the
routine; if it never does, the routine is called directly for the actor on every tick."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, replace
import pickle
import re
import struct
from time import monotonic

from game.builds import game_build
from game.characters import portrait, showcase, sounds, tomba_moves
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
ALL_STATES = tuple((life, action) for life in range(8) for action in range(256))
MOVED = 40  # further than he sinks into the ground while he stands
LEAP = 1500  # Tomba goes further than this in a tick only if the action goes wrong
SEARCH_TIME = 5  # seconds for all the actors of a routine
OF_TOMBA = re.compile('Tomba|Weapon|Attack|Boomerang|Grappl|Blackjack|Swing')  # in the name of a routine
OF_ACTOR = re.compile('Actor|Effect|Controller')
STATE_WAY, IDLE_WAY, DIRECT_WAY, MOVE_WAY = 'state', 'idle', 'direct', 'move'


@dataclass(frozen=True)
class Role:
    """An actor that leads to the routine."""

    handler: int
    slot: int | None
    path: tuple  # [(image, routine)] from the actor's routine to the wanted one
    made: object = None  # what sets it up in the stage; None for one that no scene has
    tomba: bool = False  # it is Tomba
    move: tomba_moves.Move | None = None  # what he does


@dataclass(frozen=True)
class Plan:
    way: str
    start: sounds.Start
    call: int | None = None  # the routine to call directly
    once: bool = False  # on the first tick only
    steps: bool = False  # it is a step of a script: until it returns 1


def address_of(node):
    """The address of a routine in the build in use, or None."""
    image, name = node
    at = code_index._address(name, image)
    if not at or image == 'MAIN' and at >= sim.OVERLAY_BASE:  # a name for what an overlay puts there
        return None
    return game_build.current().address(at, image) or None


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


def roles(stage, image, name):
    """The actors for a routine: those of the area first, then ones that only events create."""
    if not address_of((image, name)):
        return []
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
    if not out:
        for path in routine_users.ways(image, name, None, overlay, program):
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
        with Tracer(stage) as tracer, tomba_moves.attacks(world):
            standing, still = tracer.run(tomba_moves.Move('', (), 60))
            found = [(move, tracer.run(move)[0]) for move in tomba_moves.on_the_level(world, BUDGET)]
            usual = set(standing).union(*(ran for _move, ran in found))
            alone = [state for state in tomba_moves.STATES if state not in tomba_moves.HOLDING]
            found += tracer.actions(alone, None, usual, still)
        for target in cast(stage):
            held = _holding(stage, exe, target)
            if held:
                with Tracer(stage) as tracer, tomba_moves.attacks(world):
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


def moves(stage, exe, image, name):
    """[(role, plan)] of Tomba's moves that show a routine of his or of his weapons. One that also runs
    while he stands belongs to no move, except his main routine, which has them all."""
    target, trace = address_of((image, name)), _trace(stage, exe)
    whole = target == game_build.current().main(tomba_moves.FRAME)
    if not trace or not target or not whole and not OF_TOMBA.search(game_names.shown(name, image)):
        return []
    start, standing, ran_in = trace
    if target in standing and not whole:
        return []
    found = [move for move, ran in ran_in if target in ran]
    if not whole:  # what buttons can do comes before the actions the game starts
        found = [move for move in found if not move.state] or found
    return [
        (Role(0, None, ((image, name),), exe, True, move),
         Plan(MOVE_WAY, replace(start, ticks=move.ticks, state=(*move.state, 0, 0) if move.state else start.state)))
        for move in found
    ]


def set_up(stage, role):
    with _uncaptured(stage.world):
        return _set_up(stage, role)


def _set_up(stage, role):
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
    if role.made is not None:
        actor = stage._made(role.made, role.handler, role.slot)
        if actor is not None:
            # A boss is set up by its introduction and fights with another routine.
            world.mem.write(actor.address + sim.CALLBACK, 4, role.handler)
            actor.handler = role.handler
        return actor
    for slot in range(4):
        actor = stage._made(lambda s=slot: stage._bare(role.handler, s), role.handler, None)
        if actor is not None:
            return actor
    # One that is drawn without a model, such as a flame.
    stage._run(lambda: stage._bare(role.handler, 0))
    return next((a for a in world.actors if not a.dead and world.mem.read(a.address + sim.PART_COUNT, 1) == 0), None)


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
        with Watch(world, goal) as watch:
            for ahead in aheads:
                for state in states:
                    if until is not None and monotonic() > until:
                        return None
                    world.restore(before)
                    one = world.by_address[at]
                    for n, value in enumerate(state):
                        world.mem.write(at + STATE + n, 1, value)
                    stage._put_tomba(at, ahead, 0)
                    for _tick in range(ticks):
                        world._run_free(one, BUDGET)
                        if watch.runs:
                            return state, ahead
                        if one.dead:
                            break
    finally:
        world.restore(before)
    return None


def _direct(stage, actor, target, call=True):
    """(a routine in free memory that calls `target` for the actor, then poses it and moves its
    animation on, where it keeps the value `target` returned)"""
    world = stage.world
    transform = world._transform_of(actor.handler)
    value = world._alloc(4)
    world.mem.write(value, 4, 0)
    code = [0x27BDFFD8, 0xAFBF0020, 0xAFA40018]  # keep ra and the actor
    for routine in filter(None, (call and target, transform, transform and sim.ADVANCE_SKELETAL)):
        code += [0x8FA40018, 0x00002821, 0x00003021, 0x0C000000 | routine >> 2 & 0x3FFFFFF, 0]
        if routine == target:
            code += [0x3C010000 | value + 0x8000 >> 16, 0xAC220000 | value & 0xFFFF]
    code += [0x8FBF0020, 0, 0x03E00008, 0x27BD0028]
    at = world._alloc(len(code) * 4)
    world.mem.load(at, struct.pack(f'<{len(code)}I', *code))
    return at, value


def _creates(stage, actor, target):
    """Whether one call of a routine for the actor creates other actors."""
    world = stage.world
    before, count = world.snapshot(), len(world.actors)
    try:
        world.cpu.call(target, (actor.address, 0, 0), budget=BUDGET, sp=sim.STACK)
    except EmuError:
        pass
    finally:
        made = len(world.actors) > count
        world.restore(before)
    return made


def _life(state, ahead, way=STATE_WAY):
    return Plan(way, sounds.Start(state, ticks=LONGEST, ahead=ahead, through=ALL_STATES))


def _now(stage, actor):
    return tuple(stage.world.mem.read(actor.address + STATE + n, 1) for n in range(4))


def plan(stage, actor, role, until=None):
    """How the actor's own code gets to the last routine of its path, or None."""
    if role.tomba:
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


def direct(stage, actor, role):
    """The plan that calls the routine itself."""
    target = address_of(role.path[-1])
    start = sounds.Start(_now(stage, actor), ticks=LONGEST, ahead=AHEAD[0], through=ALL_STATES)
    return Plan(DIRECT_WAY, start, target, _creates(stage, actor, target), role.path[-1][1].endswith('ScriptStep'))


def choose(stage, found):
    """[(role, plan)] of the roles that can show the routine, the best first: those whose own code
    gets to it, then those for which it is called."""
    until, own, called, bare = monotonic() + SEARCH_TIME, [], [], []
    for role in found:
        actor = set_up(stage, role)
        if actor is None:
            continue
        if not role.tomba and not stage.world._parts(actor, stage.world._maps()[0]):
            bare.append(role)
            continue
        way = None if own and monotonic() > until else plan(stage, actor, role, until)
        if way:
            own.append((role, way))
        else:
            called.append(role)
    out = own + [(role, None) for role in called]
    for role in bare:
        actor = set_up(stage, role)
        out.append((role, actor and plan(stage, actor, role, until)))
    return out


def _shoot(stage, actor, target, way, ticks, move=None, call=True):
    """(frames, take, [ticks the routine ran at])"""
    world, start, ran = stage.world, way.start, []
    handler, value = _direct(stage, actor, way.call, call) if way.call else (None, None)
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
        ran.append(take.tick)
        return PASS

    with Watch(world, target) as watch:
        world.cpu.hooks[target] = lambda cpu: run(cpu) if watch.before is None else watch.before(cpu)
        frames = stage.act(actor, start, ((), 0), take, handler, still=take.draws)
    return frames, take, ran


def _looks(frames, take):
    """All that is seen and heard, to compare two recordings."""
    return pickle.dumps((frames, take.polys, take.events))


def play(stage, role, way=None):
    """(actor, [parts of each tick], the take with the effects, [ticks at which the routine ran],
    plan). Without a plan the routine is called directly. NoModel if nothing is drawn, or if a routine
    that is called directly changes nothing."""
    actor = set_up(stage, role)
    if actor is None:
        raise portrait.NoModel(_tr('This action could not be shown.'))
    way = way or direct(stage, actor, role)
    before = stage.world.snapshot()
    try:
        with tomba_moves.attacks(stage.world):
            shoot = lambda call: _shoot(stage, actor, address_of(role.path[-1]), way, way.start.ticks, role.move, call)
            frames, take, ran = shoot(True)
            if way.call:
                stage.world.restore(before)
                still, without, _ran = shoot(False)
                if _looks(frames, take) == _looks(still, without):
                    raise portrait.NoModel(_tr('This action could not be shown.'))
    finally:
        stage.world.restore(before)
    ticks = way.start.ticks if role.move else max(SHORTEST, max(ran, default=0) + AFTER)
    del frames[ticks:]
    take.polys = {tick: mesh for tick, mesh in take.polys.items() if tick < ticks}
    take.events = [event for event in take.events if event[0] < ticks]
    if not any(frames) and not any(take.polys.values()):
        raise portrait.NoModel(_tr('This action could not be shown.'))
    return actor, frames, take, ran, way
