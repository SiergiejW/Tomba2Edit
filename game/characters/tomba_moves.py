"""Tomba's moves, made by his own code: from button input on the ground of a level, or from the number of
one of his actions, which the game sets when he is hurt, swims, changes clothes and so on."""

from contextlib import contextmanager
from dataclasses import dataclass, replace

from game.builds import game_build
from game.characters import showcase, sounds
from game.objects import warps
from game.simulation import actor_sim as sim
from gui.i18n import N_

AREA = 0  # where he is shown for a routine of MAIN.EXE; in the towns he can neither jump nor attack
RIGHT, LEFT, JUMP, DASH, ATTACK = 0x20, 0x80, 0x4000, 0x2000, 0x8000  # bits of the pad
EDGE = 60  # a drop of the floor larger than this is a ledge
BINDINGS = {0x1F800170: DASH, 0x1F800172: JUMP, 0x1F800174: ATTACK}
PRESSED, HELD = 0x800E7E68, 0x800ECF54
FRAME = 0x80059D28  # f_UpdateTombaFrame
ALLOCATE_ATTACK = 0x8007A464  # f_AllocateAttackActorAtPosition
FREE_ATTACKS = 0x800F2410  # how many attack actors are left
ATTACK_POOL = 1
DRAW_ROPE = 0x8003B704  # f_DrawGrapplingRope, called by f_DrawActiveWorldActors for some weapons
GROUND_CONTACT, WEAPON = 0x29, 0x6C  # in Tomba
SETTLE = 120  # frames until he stands on the ground


@dataclass(frozen=True)
class Move:
    name: str
    keys: tuple  # ((first tick, last tick, buttons), ...)
    ticks: int
    weapon: int | None = None  # index in sounds.WEAPONS
    state: tuple | None = None  # (lifecycle, action) he starts in
    routine: str = ''  # the name of the routine that runs this action
    target: tuple | None = None  # (handler, slot) of what he holds

    def label(self, tr):
        text = 'Tomba · ' + tr(self.name)
        if self.state:
            life, action = self.state
            number = f'0x{action:02X}' if life == 1 else f'{life}:0x{action:02X}'
            return f'Tomba · {tr(self.name).format(number)} · {self.routine}'
        return text if self.weapon is None else f'{text} · {sounds.WEAPONS[self.weapon]}'

    def held(self, tick):
        buttons = 0
        for first, last, keys in self.keys:
            if first <= tick <= last:
                buttons |= keys
        return buttons


SWING, LEAP = (5, 7, ATTACK), (5, 20, JUMP)
MOVES = (
    Move(N_('Jump'), (LEAP,), 80),
    Move(N_('Walk'), ((5, 45, RIGHT),), 65),
    Move(N_('Dash'), ((5, 45, RIGHT | DASH),), 65),
    Move(N_('Running jump'), ((0, 60, RIGHT), (20, 35, JUMP)), 100),
    *(Move(N_('Attack'), (SWING,), 70, weapon) for weapon in range(len(sounds.WEAPONS))),
    *(Move(N_('Jump attack'), (LEAP, (15, 18, ATTACK)), 85, weapon) for weapon in range(len(sounds.WEAPONS))),
    *(Move(N_('Hold the attack button'), ((5, 60, ATTACK),), 100, weapon) for weapon in range(len(sounds.WEAPONS))),
)

ACTION = N_('Action {0}')
SWIMS = {(1, 0x1D), (1, 0x2B), (1, 0x2C)}
STATES = (
    *((1, action) for action in range(0x34) if action != 0x19),  # the grapple needs something to hang on
    *((4, action) for action in range(0x1E, 0x40)),
    *((life, action) for life in (2, 3, 5, 6, 7, 8) for action in range(8)),
)
HOLDING = ((1, 0x03), (1, 0x10))  # the two actions that need something in his hands
LIGHT = {0x00, 0x10, 0x19, 0x1B, 0x5F}  # kinds of actors that f_ClassifyTombaGrabTarget lets him lift
TARGET = 0x10  # in Tomba: what he holds
HELD_STATE = 1, 2, 1, 0  # of an actor, from its first byte on and from its lifecycle on


def _main(address):
    return game_build.current().main(address)


@contextmanager
def attacks(world):
    """While open, the attack actors are taken from the simulation, like all others."""
    address, hooks = _main(ALLOCATE_ATTACK), world.cpu.hooks

    def allocate(cpu):
        cpu.r[4], cpu.r[5], cpu.r[6] = ATTACK_POOL, 0, 0
        return world._new_record(cpu)

    before = hooks.get(address)
    if address:
        hooks[address] = allocate
    try:
        yield
    finally:
        if before is not None:
            hooks[address] = before
        else:
            hooks.pop(address, None)


def press(world, move, tick):
    """What the main loop does before Tomba's code runs: reads the pad and clears his contact."""
    write = world.mem.write
    for address, buttons in BINDINGS.items():
        write(address, 2, buttons)
    held = move.held(tick)
    write(_main(PRESSED), 2, held & ~move.held(tick - 1) if tick else held)
    write(_main(HELD), 2, held)
    write(_main(FREE_ATTACKS), 1, 8)
    write(sim.PLAYER + GROUND_CONTACT, 1, 0)
    if move.weapon is not None:
        write(sim.PLAYER + WEAPON, 1, move.weapon)


def stand(stage, exe, made=None):
    """Tomba on the ground at the first entrance of the stage's area, or None. `made`: sets up what he
    holds, which is then the only other actor."""
    stage.state = ()
    if made is None:
        stage._run(lambda: None)
    elif made() is None:
        return None
    return land(stage, exe)


def land(stage, exe, entrance=0):
    """Tomba on the ground at an entrance, or None. The other actors wait."""
    rows, world = warps.spawns(exe, stage.area), stage.world
    world.add_player()
    if entrance >= len(rows):
        return None
    return settle(world, rows[entrance][1:4])


def settle(world, position):
    """Tomba, who falls to the ground from a position; None if there is no ground."""
    for n, value in enumerate(position):
        world.mem.write(sim.PLAYER + sim.POSITION + 2 + 4 * n, 2, int(value) & 0xFFFF)
    rest = Move('', (), 0)
    for tick in range(SETTLE):
        press(world, rest, tick)
        world._run_player()
    world._map_cache = None
    actor = world.by_address[sim.PLAYER]
    return None if actor.dead or not world.mem.read(sim.PLAYER + GROUND_CONTACT, 1) else actor


def _drop(world, move, budget):
    """How far he ends below the place where he starts."""
    before = world.snapshot()
    try:
        first = world._position(sim.PLAYER)[1]
        for _tick in run(world, move, budget):
            pass
        return world._position(sim.PLAYER)[1] - first
    finally:
        world.restore(before)


def on_the_level(world, budget):
    """The moves, to the left if there is a ledge on the right of the entrance."""
    turned = [
        replace(move, keys=tuple((a, b, keys & ~RIGHT | LEFT if keys & RIGHT else keys) for a, b, keys in move.keys))
        for move in MOVES
    ]
    ahead = [n for n, move in enumerate(MOVES) if turned[n] != move]
    left = any(_drop(world, MOVES[n], budget) > EDGE for n in ahead)
    return [move for n, move in enumerate(turned if left else MOVES) if n not in ahead or _drop(world, move, budget) <= EDGE]


def run(world, move, budget):
    """Yields after each tick of a move, for Tomba and the actors he creates."""
    first = len(world.actors)
    held = hold(world, move)
    for tick in range(move.ticks):
        press(world, move, tick)
        world._run_player()
        for actor in held + world.actors[first:]:
            if not actor.dead:
                world._run_free(actor, budget)
        yield tick


def begin(world, move):
    """Put Tomba in the action a move starts with."""
    for n, value in enumerate((*move.state, 0, 0) if move.state else ()):
        world.mem.write(sim.PLAYER + 4 + n, 1, value)


def hold(world, move):
    """Put the target of a move in his hands. Returns [the target], or [] if the move has none."""
    if not move.target:
        return []
    read, write = world.mem.read, world.mem.write
    held = next(actor for actor in world.actors if not actor.player)
    for n in range(3):
        write(held.address + sim.POSITION + 2 + 4 * n, 2, read(sim.PLAYER + sim.POSITION + 2 + 4 * n, 2))
    write(held.address, 1, HELD_STATE[0])
    for n, value in enumerate(HELD_STATE[1:]):
        write(held.address + 4 + n, 1, value)
    write(sim.PLAYER + TARGET, 4, held.address)
    animate = _main(showcase.SET_ANIMATION)
    if animate:
        animation = showcase.HOLDS.get(read(held.address + showcase.KIND, 1), 0x1E)
        world.cpu.call(animate, (sim.PLAYER, animation, 0), budget=200000, sp=sim.STACK)
    return [held]


class MoveTake(showcase.Take):
    """A recording of a move: presses the buttons."""

    def __init__(self, action, move):
        super().__init__(action)
        self.move = move

    def begin(self, stage, actor, models, out):
        super().begin(stage, actor, models, out)
        self.led += hold(self.world, self.move)

    def before(self):
        press(self.world, self.move, self.tick)

    def capture(self, shift, out):
        mem = self.world.mem
        for actor in self.world.actors[self.first:]:
            kind = mem.read(actor.address + sim.RENDER_KIND, 1)
            roped = kind == 1 or kind == 0x10 and mem.read(actor.address + showcase.KIND, 1) == 1
            if actor.pool == ATTACK_POOL and roped and not actor.dead:
                mem.write(actor.address + sim.DRAW, 4, _main(DRAW_ROPE))
                self.roped.add(actor.address)
        super().capture(shift, out)
