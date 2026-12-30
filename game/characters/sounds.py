"""What the enemies, bosses and animals do, and the sound the game plays for it, if any.

Read from each character's own code and its calls of f_PlaySoundEffect. Actions marked "sure" follow
from that code: for example, a shot plays its sound right after it creates the projectile. For the
others the code shows only when the sound is played.

Most actions also have a `Start`: the preview puts the character in that state and runs its own code.
The animations and speeds of the animals come from the same code: units of 1/256 per tick.
"""

from dataclasses import dataclass

from gui.i18n import N_

SHOOTS = N_('Shoots')
GRABBED = N_('Grabbed by Tomba')
SWALLOWS = N_('Swallows Tomba')
STUNNED = N_('Stunned')
HIT = N_('Hit by a weapon')
KNOCKED = N_('Knocked away')
GONE = N_('Disappears')
TRANSFORM = N_('Hit by Tomba · transformation')
RUNS = N_('Runs')
ATTACKS = N_('Attacks')
SHRINKS = N_('Shrinks for "Ball to the Pigs"')
FLIES = N_('Flies')
VANISHES = N_('Makes Tomba invisible')
COPIES = N_('Attacks with a copied weapon')
# The item table's own names, by item number.
WEAPONS = ('Blackjack', 'Grapple', 'Doka Pin', 'Boomerang', 'Ice Boomerang', 'Glacier Boomerang',
           'Hammer', 'Fire Hammer', 'Torch Hammer')
STORED_WEAPON = 0x800BF88C  # the weapon Tomba has equipped, which the Last Evil Pig copies
TOMBA_LIFE = 0x800E7FEE
CAMERA_STEP = 0x800E806E  # 3: it has reached what it was sent to
GHOSTS_THROWN = 0x800BFA1C  # src_PurpleGhostDamageDealt: the Ghost Guard gives up at the third
TREASURE_SCENE = 0x800BFA22  # src_TreasureHouseCutscene: from 0x2B the statue bursts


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
class Start:
    """The state in which the character's code begins an action. The action ends when it changes."""

    state: tuple  # the actor's bytes from +4: lifecycle, action, step, part of the step
    ticks: int = 200  # at most
    ahead: int = 600  # where Tomba stands, in front of the character
    above: int = 0
    raised: int = 0  # how far above its place the character starts, or below it if negative
    set: tuple = ()  # ((offset in the actor, value), ...) of other bytes
    lands: bool = False  # ends when the character falls back to where it was
    through: tuple = ()  # ((lifecycle, action), ...) the action goes on in
    unseen: tuple = ()  # the ones of these in which the game does not draw the character
    world: tuple = ()  # ((US address, size, value), ...) of the game's own variables


@dataclass(frozen=True)
class Action:
    name: str
    sound: int | None = None  # below 0x80 the same in all areas, from 0x80 a sound of the character's area
    pitch: int = 0
    sure: bool = True
    clip: int | None = None  # number of its animation
    motion: Motion | None = None
    start: Start | None = None
    weapon: int | None = None  # item number of the weapon it attacks with

    def label(self, tr):
        """Its name for the list. `tr` translates."""
        return tr(self.name) + ('' if self.weapon is None else ' · ' + WEAPONS[self.weapon])


def _maybe(name, sound, pitch=0):
    return Action(name, sound, pitch, False)


def _act(name, *state, sound=None, pitch=0, **more):
    return Action(name, sound, pitch, start=Start(state, **more))


# Used where the movement alone does not show what the character is doing.
IDLE = N_('Idle 1'), N_('Idle 2'), N_('Idle 3')
MOVE = N_('Movement 1'), N_('Movement 2')
ATTACK = N_('Attack 1'), N_('Attack 2'), N_('Attack 3')
WALKS = N_('Walks')
TURNS = N_('Turns around')
HOVERS = N_('Hovers')
APPEARS = N_('Appears')
FALLS = N_('Falls over')
DIVES = N_('Dives')

_GONE = Action(GONE, 0x1B)
_SHRINKS = Action(SHRINKS, 0x37, 32)


def _hurt(stunned=None, grabbed=None, knocked=None, stunned_name=STUNNED):
    """The three reactions to Tomba that most enemies share, with their sounds."""
    return (
        _act(stunned_name, 2, 0, sound=stunned),
        _act(GRABBED, 2, 1, sound=grabbed, ticks=60),
        _act(KNOCKED, 2, 2, sound=knocked),
    )


def _boss(*attacks):
    """What all Evil Pigs do, with the attacks each one has of its own."""
    return (
        _act(N_('Jumps to another place'), 1, 1, sound=0x80),
        _act(N_('Charges'), 1, 2, sound=0x82),
        *attacks,
        _act(N_('Taunts'), 1, 3, sound=0x8A),
        _act(IDLE[0], 1, 4),
        _act(HIT, 2, 0),
        _act(GRABBED, 2, 1, sound=0x87, ticks=60),
        _act(N_('Thrown by Tomba'), 2, 3),
    )


ACTIONS = {
    'Flying Spiker': (
        _act(FLIES, 1, 0),
        _act(N_('Flies down'), 1, 3),
        _act(SHOOTS, 1, 1, sound=0x8D),
        _act(MOVE[0], 1, 2),
        _act(TRANSFORM, 2, 11),
        _act(GONE, 2, 0, sound=0x8C),
    ),
    'Crab': (
        _act(ATTACK[0], 1, 2, sound=0x8E),
        _act(ATTACK[1], 1, 3, sound=0x8E),
        _act(ATTACK[2], 1, 4, sound=0x8E),
        *_hurt(0x8F, 0x8F, 0x8F, HIT),
        _maybe(N_('Loses a part of its body'), 0x1B),
        _maybe(N_('Lands'), 0x07, 7),
    ),
    'Rock Crab': (
        _act(N_('Knocked onto its back'), 1, 0, set=((0x2B, 2),), lands=True),
        _act(N_('Gets up'), 1, 0, 3, set=((0x40, 60), (0x41, 0), (0x54, 0), (0x55, 8)), ticks=90),
    ),
    'Koma Pig · Town': (
        _act(WALKS, 1, 1, sound=0x87, ahead=3000),
        _act(IDLE[0], 1, 2),
        _act(TURNS, 1, 3),
        _act(N_('Swings its fork 1'), 1, 14),
        _act(N_('Swings its fork 2'), 1, 15),
        _act(N_('Jumps up'), 1, 5),
        _act(N_('Long jump'), 1, 13),
        _act(N_('Charges'), 1, 6),
        _act(ATTACK[0], 1, 11),
        _act(ATTACK[1], 1, 12),
        _act(MOVE[0], 1, 7),
        _act(MOVE[1], 1, 8),
        _act(FALLS, 1, 9),
        *_hurt(0x88, 0x89, 0x88, HIT),
        _GONE,
    ),
    'Koma Pig · Mine': (
        _act(FLIES, 1, 1),
        _act(N_('Turns around in the air'), 1, 2),
        _act(HOVERS, 1, 5),
        _act(ATTACKS, 1, 4, sound=0x8A, pitch=7),
        _act(MOVE[0], 1, 9),
        *_hurt(0x8F, 0x90, 0x8F, HIT),
        _SHRINKS,
    ),
    'Koma Pig · Ranch': (
        _act(WALKS, 1, 1),
        _act(N_('Looks around'), 1, 10),
        _act(TURNS, 1, 9),
        _act(IDLE[0], 1, 3),
        _act(IDLE[1], 1, 4),
        _act(IDLE[2], 1, 5),
        _act(ATTACK[0], 1, 6, sound=0x8D),
        _act(ATTACK[1], 1, 7),
        _act(ATTACK[2], 1, 8),
        _act(MOVE[0], 1, 2),
        _act(N_('Falls forward'), 1, 13),
        _act(N_('Falls backward'), 1, 12),
        _act(GRABBED, 2, 1, sound=0x8B, pitch=4, ticks=60),
        _act(HIT, 2, 0, sound=0x8B),
        Action(KNOCKED, 0x8B),
        _SHRINKS,
    ),
    'Koma Pig · Forest': (
        _act(APPEARS, 1, 5, through=((1, 0),), unseen=((1, 5),), ticks=80),
        _act(N_('Looks around'), 1, 0),
        _act(FLIES, 1, 2),
        _act(VANISHES, 1, 3, sound=0x94, ticks=110, ahead=450, through=((1, 4), (4, 0), (4, 1)),
             unseen=((4, 0), (4, 1))),
        _act(N_('Its hands miss Tomba'), 1, 3, ticks=260, ahead=2500),
        _act(GRABBED, 2, 1, sound=0x95, ticks=60),
        _act(GONE, 2, 0, sound=0x1B, unseen=((4, 0),)),
        _SHRINKS,
    ),
    'Koma Pig · Water Temple': (
        _act(N_('Comes up'), 1, 0),
        _act(IDLE[0], 1, 1),
        _act(MOVE[0], 1, 2),
        _act(SHOOTS, 1, 6, sound=0x88, pitch=29),
        _act(N_('Slides on its belly'), 1, 7, sound=0x07, pitch=5),
        _act(DIVES, 1, 3, sound=0x88, pitch=8),
        _act(N_('Jumps out of the water'), 1, 9, sound=0x88, pitch=8, raised=-160),
        _maybe(N_('Lands'), 0x0F, -5),
        *_hurt(0x84, 0x85, 0x86),
        _GONE,
        _SHRINKS,
    ),
    'Ghost Guard': (
        _act(APPEARS, 1, 0, sound=0x8F),
        _act(IDLE[0], 1, 1, ticks=60),
        # 0x40: ticks left, 0x44: speed, 0x64: where it stands (1 behind, 2 ahead), 0xBE: backwards
        _act(MOVE[0], 1, 1, 4, sound=0x8F, ticks=24, set=((0x40, 16), (0x45, 0x18), (0xBE, 0))),
        _act(MOVE[1], 1, 1, 4, sound=0x8F, ticks=24, set=((0x40, 16), (0x45, 0x18), (0xBE, 1))),
        _act(N_('Sticks out its tongue 1'), 1, 1, 5, sound=0x92, ticks=135, set=((0x64, 0),)),
        _act(N_('Sticks out its tongue 2'), 1, 1, 5, sound=0x92, ticks=135, set=((0x64, 1),)),
        _act(N_('Hit by a ghost 1'), 2, 5, sound=0x93, set=((0xBF, 0),)),
        _act(N_('Hit by a ghost 2'), 2, 5, sound=0x93, set=((0xBF, 1),)),
        _act(N_('Defeated'), 2, 5, sound=0x93, ticks=300,
             world=((TOMBA_LIFE, 2, 8), (GHOSTS_THROWN, 1, 2), (CAMERA_STEP, 1, 3))),
        _act(N_('The statue bursts'), 4, 6, sound=0x85, pitch=-3, through=((4, 7),),
             world=((TREASURE_SCENE, 1, 0x2B),)),
    ),
    'Ghost': (
        _act(HOVERS, 1, 1),
        _act(FLIES, 1, 0, ticks=60),
        _act(MOVE[0], 1, 3, ticks=60),
        _maybe(N_('Flies in the Treasure House'), 0x8F, 15),
        _maybe(N_('Appears in the Treasure House'), 0x94, -10),
        _act(GRABBED, 2, 1, sound=0x95, ticks=60),
        Action(N_('Shows a message'), 0x91),
    ),
    'Banshee': (
        _act(N_('Rises from the ground'), 1, 2),
        _act(HOVERS, 1, 3),
        _act(TURNS, 1, 6),
        _act(ATTACKS, 1, 5, sound=0x8F),
        _act(N_('Sinks into the ground'), 1, 4, raised=490),
        *_hurt(0x90, 0x95),
        _GONE,
    ),
    'Capper': (
        _act(IDLE[0], 1, 1),
        _act(N_('Looks around'), 1, 2),
        _act(N_('Crawls'), 1, 3),
        _act(N_('Inhales'), 1, 6, sound=0x93),
        _act(N_('Put out'), 2, 4, sound=0x93),
        _act(N_('Slides away'), 2, 1),
        _act(KNOCKED, 2, 2),
        _GONE,
    ),
    'Toradako': (
        _act(SHOOTS, 1, 3, sound=0x8D),
        _act(N_('Jumps and shoots'), 1, 3, sound=0x8D, above=250),
        _act(N_('Jumps'), 1, 1, 4),
        *_hurt(),
        _GONE,
    ),
    'Armadillo': (
        _act(WALKS, 1, 1),
        _act(N_('Starts rolling'), 1, 2, sound=0x07, ticks=62),
        _act(N_('Rolls'), 1, 2, sound=0x92),
        *_hurt(0x93, 0x93, 0x93),
        _GONE,
    ),
    'Kokka Bird · Red / Blue': (
        _act(N_('Takes off'), 1, 1, sound=0x8F),
        _act(FLIES, 1, 2, sound=0x8F),
        _act(N_('Dives at Tomba'), 1, 4, sound=0x90),
        *_hurt(0x91, 0x91, 0x91),
        _GONE,
    ),
    'Blue Sea Anemone': (
        _act(N_('Opens'), 1, 0, ahead=300),
        _act(N_('Sucks Tomba in'), 1, 1, sound=0x94, ahead=300),
        _act(SWALLOWS, 1, 1, sound=0x08, pitch=18, ahead=300, set=((0x2B, 3),)),  # 3: Tomba is at the mouth
        _act(MOVE[0], 1, 2),
    ),
    'Pink Sea Anemone': (
        _act(N_('Opens'), 1, 0, ahead=300),
        _act(N_('Sprays'), 1, 1, sound=0x89, ahead=300),
        _act(N_('Keeps spraying'), 1, 1, sound=0x8A, ahead=300),
        _act(MOVE[0], 1, 2),
        Action(N_('Swallows an enemy'), 0x08, 18),
        _act(GRABBED, 2, 1, ticks=60),
        _act(KNOCKED, 2, 2),
        _GONE,
    ),
    'Giant Ice Pig': (
        _act(IDLE[0], 1, 0, ahead=900),
        _act(TURNS, 1, 1),
        _act(N_('Throws at Tomba'), 1, 2, sound=0x8E, ticks=80),
        _act(MOVE[0], 1, 3),
        _act(HIT, 2, 5, sound=0x95, pitch=15),
    ),
    'Kujara · Summit': (
        Action(RUNS, 0x89, clip=2, motion=Motion(speed=9929, slowing=300, ticks=33)),
        Action(N_('Jumps'), 0x8A, clip=3, motion=Motion(speed=0x400, jump=0x1100, rising=0x60, falling=0x180)),
        Action(N_('In the air'), 0x06, 30, clip=3),
        Action(N_('Lands'), 0x89),
        _act(GRABBED, 2, 1, sound=0x8B, ticks=60),
        Action(HIT, 0x0E, clip=3, motion=Motion(jump=0x2600, rising=0x200, falling=0x200)),
        Action(N_('Being washed'), 0x93),
        _maybe(N_('Washing finished'), 0x10, 3),
    ),
    'Flying Paon': (
        Action(N_('Cries out'), 0x83, clip=4),
        Action(N_('Walks'), 0x82, clip=1, motion=Motion(speed=0xC00, ticks=60)),
    ),
    'Flame Pig': _boss(
        _act(N_('Attacks from the middle'), 1, 5, sound=0x86),
        _act(N_('Leaping attack'), 1, 6, sound=0x30, pitch=-12),
    ),
    'Ice Pig': _boss(
        _act(N_('Shoots 1'), 1, 5, sound=0x86),
        _act(N_('Shoots 2'), 1, 6, sound=0x8C),
    ),
    'Ghost Pig': _boss(
        _act(N_('Shoots 1'), 1, 5, sound=0x0A),
        _act(N_('Shoots 2'), 1, 7, sound=0x0A),
        _act(N_('Grasps Tomba'), 1, 6, sound=0x86),
    ),
    'Earth Pig': _boss(
        _act(N_('Attacks with its loose parts'), 1, 5, sound=0x86),
        _act(N_('Splits up'), 1, 6, sound=0x2E, pitch=18),
        _act(N_('Recovers'), 1, 7),
    ),
    'Water Pig': _boss(
        _act(N_('Shoots'), 1, 5, sound=0x86),
        _act(N_('Spinning leap'), 1, 6, sound=0x8C),
    ),
    'Last Evil Pig': _boss(
        *(Action(COPIES, 0x86, start=Start((1, 5), ahead=300, world=((STORED_WEAPON, 1, n),)), weapon=n)
          for n in range(len(WEAPONS))),
        _act(N_('Charges several times'), 1, 6, sound=0x8B),
    ),
}
