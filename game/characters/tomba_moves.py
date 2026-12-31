"""Tomba's moves, made by his own code from button input on the ground of a level."""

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

    def label(self, tr):
        text = 'Tomba · ' + tr(self.name)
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


def stand(stage, exe):
    """Tomba on the ground at the first entrance of the stage's area, or None."""
    rows = warps.spawns(exe, stage.area)
    world = stage.world
    stage.state = ()
    stage._run(lambda: None)
    world.add_player()
    if not rows:
        return None
    for n, value in enumerate(rows[0][1:4]):
        world.mem.write(sim.PLAYER + sim.POSITION + 2 + 4 * n, 2, value & 0xFFFF)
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
    for tick in range(move.ticks):
        press(world, move, tick)
        world._run_player()
        for actor in world.actors[first:]:
            if not actor.dead:
                world._run_free(actor, budget)
        yield tick


class MoveTake(showcase.Take):
    """A recording of a move: presses the buttons."""

    def __init__(self, action, move):
        super().__init__(action)
        self.move = move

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
