"""What the enemies and animals do, and the sound the game plays for it.

Read from the calls of f_PlaySoundEffect in each character's own code. Actions marked "sure" follow
from that code: for example, a shot plays its sound right after it creates the projectile. For the
others the code shows only when the sound is played.

The animations and speeds of the animals come from the same code: units of 1/256 per tick.
"""

from dataclasses import dataclass

from gui.i18n import N_

SHOOTS = N_('Shoots')
GRABBED = N_('Grabbed by Tomba')
STUNNED = N_('Stunned')
HIT = N_('Hit by a weapon')
KNOCKED = N_('Knocked away')
GONE = N_('Disappears')
RUNS = N_('Runs')
ATTACKS = N_('Attacks')
SHRINKS = N_('Shrinks for "Ball to the Pigs"')
FLIES = N_('Flies')


@dataclass(frozen=True)
class Motion:
    """How the character moves while its animation plays."""

    speed: int = 0  # forward
    slowing: int = 0
    jump: int = 0  # upward speed at the start of a jump
    rising: int = 0  # taken from the upward speed each tick, until the highest point
    falling: int = 0  # the same after it
    ticks: int = 0  # length of a motion that is not a jump

    def path(self):
        """[(forward, up)] of each tick, in the units of the model."""
        out, along, up, speed, rise = [(0, 0)], 0, 0, self.speed, self.jump
        while len(out) < (self.ticks or 300):
            along += speed
            up += rise
            speed = max(0, speed - self.slowing)
            rise -= self.rising if rise > 0 else self.falling
            if self.jump and up <= 0:
                break
            out.append((along / 256, up / 256))
        return out


@dataclass(frozen=True)
class Action:
    name: str
    sound: int  # below 0x80 the same in all areas, from 0x80 a sound of the character's area
    pitch: int = 0
    sure: bool = True
    clip: int | None = None  # number of its animation
    motion: Motion | None = None


def _maybe(name, sound, pitch=0):
    return Action(name, sound, pitch, False)


_GONE = Action(GONE, 0x1B)
_SHRINKS = Action(SHRINKS, 0x37, 32)
_KOKKA = (
    _maybe(FLIES, 0x90),
    _maybe(N_('Flaps its wings'), 0x8F),
    Action(STUNNED, 0x91),
    Action(GRABBED, 0x91),
    Action(KNOCKED, 0x91),
    _GONE,
)

ACTIONS = {
    'Flying Spiker': (Action(SHOOTS, 0x8D), Action(GONE, 0x8C)),
    'Crab': (
        _maybe(ATTACKS, 0x8E),
        Action(GRABBED, 0x8F),
        Action(HIT, 0x8F),
        Action(N_('Defeated'), 0x8F),
        _maybe(N_('Loses a part of its body'), 0x1B),
        _maybe(N_('Lands'), 0x07, 7),
    ),
    'Rock Crab': (),
    'Koma Pig · Town': (
        _maybe(RUNS, 0x87),
        Action(GRABBED, 0x89),
        Action(HIT, 0x88),
        Action(KNOCKED, 0x88),
        _GONE,
    ),
    'Koma Pig · Mine': (
        _maybe(ATTACKS, 0x8A, 7),
        Action(GRABBED, 0x90),
        Action(HIT, 0x8F),
        Action(KNOCKED, 0x8F),
        _SHRINKS,
    ),
    'Koma Pig · Ranch': (
        _maybe(RUNS, 0x8D),
        Action(GRABBED, 0x8B, 4),
        Action(HIT, 0x8B),
        Action(KNOCKED, 0x8B),
        _SHRINKS,
    ),
    'Koma Pig · Forest': (Action(N_('Hits Tomba'), 0x94), Action(GRABBED, 0x95), _GONE, _SHRINKS),
    'Koma Pig · Water Temple': (
        Action(SHOOTS, 0x88, 29),
        _maybe(N_('Jumps out of the water'), 0x88, 8),
        _maybe(N_('Lands'), 0x0F, -5),
        Action(STUNNED, 0x84),
        Action(GRABBED, 0x85),
        Action(KNOCKED, 0x86),
        _GONE,
        _SHRINKS,
    ),
    'Ghost Guard': (_maybe(ATTACKS, 0x8F), _maybe(N_('Changes its look'), 0x92), Action(GONE, 0x85, -3)),
    'Ghost': (
        _maybe(N_('Flies in the Treasure House'), 0x8F, 15),
        _maybe(N_('Appears in the Treasure House'), 0x94, -10),
        Action(GRABBED, 0x95),
        Action(N_('Shows a message'), 0x91),
    ),
    'Banshee': (_maybe(ATTACKS, 0x8F), Action(STUNNED, 0x90), Action(GRABBED, 0x95), _GONE),
    'Capper': (Action(N_('Starts inhaling'), 0x93), Action(N_('Put out'), 0x93), _GONE),
    'Toradako': (Action(SHOOTS, 0x8D), _GONE),
    'Armadillo': (
        Action(N_('Starts rolling'), 0x07),
        _maybe(N_('Rolls'), 0x92),
        Action(STUNNED, 0x93),
        Action(GRABBED, 0x93),
        Action(KNOCKED, 0x93),
        _GONE,
    ),
    'Kokka Bird · Red / Blue': _KOKKA,
    'Blue Sea Anemone': (Action(N_('Sprays'), 0x94), Action(N_('Keeps spraying'), 0x95), Action(GRABBED, 0x08, 18)),
    'Pink Sea Anemone': (
        Action(N_('Sprays'), 0x89),
        Action(N_('Keeps spraying'), 0x8A),
        Action(GRABBED, 0x08, 18),
        _GONE,
    ),
    'Giant Ice Pig': (Action(N_('Throws at Tomba'), 0x8E),),
    'Kujara · Summit': (
        Action(RUNS, 0x89, clip=2, motion=Motion(speed=9929, slowing=300, ticks=33)),
        Action(N_('Jumps'), 0x8A, clip=3, motion=Motion(speed=0x400, jump=0x1100, rising=0x60, falling=0x180)),
        Action(N_('In the air'), 0x06, 30, clip=3),
        Action(N_('Lands'), 0x89),
        Action(GRABBED, 0x8B),
        Action(HIT, 0x0E, clip=3, motion=Motion(jump=0x2600, rising=0x200, falling=0x200)),
        Action(N_('Being washed'), 0x93),
        _maybe(N_('Washing finished'), 0x10, 3),
    ),
    'Flying Paon': (
        Action(N_('Cries out'), 0x83, clip=4),
        Action(N_('Walks'), 0x82, clip=1, motion=Motion(speed=0xC00, ticks=60)),
    ),
}
