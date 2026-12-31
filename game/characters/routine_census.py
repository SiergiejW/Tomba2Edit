"""Finds actors for many routines at once, for scripts/find_playable_routines.py: every actor of a level runs
from many states, and the routines that run are noted."""

from dataclasses import dataclass, replace

from game.builds import game_build
from game.characters import portrait, routine_run, sounds
from game.native_code import code_index, game_names, routine_users
from game.simulation import actor_sim as sim
from psx.cpu import EmuError

IDLE = 30  # ticks with everything drawn
TICKS = 3  # in each other state
BARE_SLOTS = 8  # kinds of an actor that no scene places
KEPT = 6  # actors for one routine


@dataclass(frozen=True)
class Found:
    """An actor that runs a routine, and how."""

    role: routine_run.Role  # its path ends with the actor's own routine
    state: tuple
    ahead: int
    way: str
    others: int  # routines that run with it: with fewer, it shows this one better


def _roles(stage):
    """Every actor of the level: those its tables create, its effects, then those that only events create."""
    names = {}
    overlay = game_build.area_image(stage.area)
    for image in (overlay, 'MAIN'):
        for name, _at in code_index.routines(image):
            names.setdefault(routine_run.address_of((image, name)), (image, name))
    names.pop(None, None)
    Role, seen = routine_run.Role, set()
    for (handler, slot), start in routine_run.cast(stage).items():
        if handler in names:
            seen.add(handler)
            yield Role(handler, slot, (names[handler],), start)
    if stage.area < 0 or stage.purified:  # the rest is the same as in the cursed level
        return
    for number in sorted(set(routine_run.effects(stage).values())):
        yield Role(0, None, ((overlay, ''),), effect=number)
    for at, node in names.items():
        if at in seen or node[0] != overlay or not routine_users.is_pointed_to(stage.overlay, at):
            continue
        shown = game_names.shown(node[1], overlay)
        for slot in range(BARE_SLOTS if routine_run.OF_HANDLER.search(shown) else shown.endswith('Actor')):
            yield Role(at, slot, (node,))


def census(stage):
    """{address of a routine: [Found]}, the best actors first."""
    out, world = {}, stage.world

    def note(role, state, ahead, way, ran):
        for at in ran:
            found = out.setdefault(at, [])
            if not any(one.role == role for one in found):
                found.append(Found(role, state, ahead, way, len(ran)))

    for role in _roles(stage):
        actor = routine_run.set_up(stage, role)
        if actor is None:
            continue
        now, before = routine_run._now(stage, actor), world.snapshot()
        with routine_run.Tracer(stage) as tracer:
            take = routine_run.showcase.Take(sounds.Action('', start=sounds.Start(now)))
            take.draws = True
            world.cpu.hooks.update(tracer.watches)
            try:
                stage.act(actor, sounds.Start(now, ticks=IDLE, ahead=routine_run.AHEAD[0], through=routine_run.ALL_STATES),
                          ((), 0), take, still=True)
            except (EmuError, portrait.NoModel):
                pass
            note(role, now, routine_run.AHEAD[0], routine_run.IDLE_WAY, tuple(tracer.ran))
            scenes = role.made is not None  # the others are many, and have few states
            states = [(1, action, 0, 0) for action in range(routine_run.ACTIONS if scenes else 10)]
            states += [(1, action, step, 0) for step in (1, 2) for action in range(12 if scenes else 0)]
            states += [(life, action, 0, 0) for life in (0, 2, 3, 4) for action in range(4 if scenes else 1)]
            with routine_run._uncaptured(world):
                for state in (now, *states):
                    for ahead in routine_run.AHEAD[1::-1] if state == now else routine_run.AHEAD[:1]:
                        world.restore(before)
                        tracer.ran.clear()
                        world.cpu.hooks.update(tracer.watches)
                        one = world.by_address[actor.address]
                        for n, value in enumerate(state):
                            world.mem.write(one.address + routine_run.STATE + n, 1, value)
                        stage._put_tomba(one.address, ahead, 0)
                        for _tick in range(TICKS):
                            world._run_free(one, routine_run.BUDGET)
                            if one.dead:
                                break
                        way = routine_run.IDLE_WAY if state == now else routine_run.STATE_WAY
                        note(role, state, ahead, way, tuple(tracer.ran))
        world.restore(before)
    for found in out.values():
        found.sort(key=lambda one: (one.way != routine_run.IDLE_WAY, one.role.made is None, one.others))
        del found[4 * KEPT :]
    return out


def with_target(found, node):
    """(role, plan) of a Found for the routine `node`."""
    role = found.role
    path = role.path if role.path[-1] == node else (*(p for p in role.path if p[1]), node)
    return replace(role, path=path), routine_run._life(found.state, found.ahead, found.way)
