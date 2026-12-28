"""What the game does with a surface: names for the class and high nibble of an SCLD kind.

The kind's top byte is stored as Tomba touches the surface (his +0x6A). Slides and footsteps are the
same everywhere; water, pits and what flies up from under his feet are each level's own code (the
per-area contact handlers, f_HandleFishermensTownTombaHazardsAndBounds and its likes), so a value
means nothing in a level whose code never asks for it.

Water, snow and pits are floors he goes through: the way he stands is on the next one below. Their
height is the water line. The floor under shallow water and deep snow has a class of its own, which
is what makes the splashes.
"""
from dataclasses import dataclass

from formats.collision.scld_geometry import CEILING, FLOOR
from gui.i18n import N_

TOP = 0xFF00
HAZARD = 0x8000
GRIP, HANG_LOW = 0x10, 0x20                                         # ceilings
GRAPPLE, CLIMB, LEDGE, POSE, SLIPPERY = 0x100, 0x200, 0x400, 0x800, 0x1000      # walls


@dataclass(frozen=True)
class Surface:
    key: str
    top: int                    # kind bits 8-15
    name: str
    hint: str
    areas: tuple = None         # where the game's code knows it, None = everywhere
    bed: int = None             # of something he goes through: the kind bits of the floor under it
    depth: int = 0              # how far down that floor is on the disc; 0 for nothing to stand on


_SWIM = N_("With the Water Pig Suit Tomba swims in it, without it he goes under and is put back on land. The floor there makes way for it.")
_SWIM_PURE = N_("With the Water Pig Suit Tomba swims in it once this level is purified, otherwise he goes under and is put back on land. The floor there makes way for it.")
_WADE = N_("Tomba wades through it and splashes. Keep it 40 to 80 over the floor.")
PIT_AREAS = (1, 4, 5, 6, 8, 0xB, 0xC, 0xE, 0xF)
SURFACES = (
    Surface("ground", 0x0000, N_("Ground"), N_("An ordinary floor.")),
    Surface("dust", 0x0300, N_("Ground, second kind"), N_("An ordinary floor with the value most outdoor ground has.")),
    Surface("slide", 0x2000, N_("Slippery slope"), N_("Going left, Tomba sits down and slides, and can jump off. Going right he climbs it slowly. Its left end has to be the lower one.")),
    # Both sitting slides of class 0 work everywhere through game/slide.py, the snow one is area 4's own code.
    Surface("steep", 0x3000, N_("Steep slide"), N_("Going either way, Tomba sits down and slides to the bottom, and can jump off. It has to slope by 21 degrees or more.")),
    Surface("steep", 0x3500, N_("Snow slide"), N_("Tomba sits down and slides to the bottom. It has to slope."), (4,)),
    Surface("water", 0xD100, N_("Water"), _SWIM, (0,)),
    Surface("water", 0xD100, N_("Water"), _SWIM_PURE, (6,), 0x5200, 320),
    Surface("water", 0x8100, N_("Water"), _SWIM, (8,), 0x8200, 320),
    Surface("current", 0xE100, N_("Water, current one way"), N_("Water that carries Tomba along the path."), (8,), 0xE200, 320),
    Surface("current", 0xF100, N_("Water, current the other way"), N_("Water that carries Tomba back along the path."), (8,), 0xF200, 320),
    Surface("water", 0xB100, N_("Water"), _SWIM, (0xE,)),
    Surface("shallow", 0x1100, N_("Shallow water"), _WADE, (0, 4, 0xE), 0x1200, 64),
    Surface("shallow", 0x7100, N_("Shallow water"), _WADE, (8,), 0x7200, 64),
    Surface("snow", 0x0600, N_("Deep snow"), N_("Tomba sinks into it and kicks it up. Keep it 40 to 80 over the floor."), (4,), 0x0500, 64),
    Surface("snowy", 0x0500, N_("Snow"), N_("A floor with the sound of snow."), (4,)),
    Surface("ice", 0x2500, N_("Ice"), N_("The icy ground most of this level has."), (5,)),
    Surface("powder", 0x0A00, N_("Powder snow"), N_("Snow flies up from under Tomba's feet."), (0xB,)),
    Surface("pit", 0x8700, N_("Pit"), N_("Tomba falls to his death through it and starts again from the entrance. The floor there makes way for it."), PIT_AREAS),
    Surface("harm", 0x8900, N_("Harmful ground"), N_("Touching it hurts Tomba."), (0xB,)),
    Surface("harm", 0x8900, N_("The way back"), N_("Touching it takes Tomba back to a place the level has for it."), (6,)),
)
NOT_STOOD_ON = (0x100, 0x600, 0x700)        # classes the foot probe goes through


def known(area):
    """The surfaces that do something in this area."""
    return [s for s in SURFACES if s.areas is None or area in s.areas]


def find(area, kind):
    """The Surface a floor of this kind is, or None."""
    return next((s for s in known(area) if s.top == kind & TOP), None)


def passes(kind):
    """Does Tomba go through this floor?"""
    return bool(kind & FLOOR) and kind & 0xF00 in NOT_STOOD_ON


def falls_in(surface):
    """Is this something he has to fall into, with no floor close under it?"""
    return passes(surface.top | FLOOR) and surface.top & HAZARD != 0


def is_water(kind):
    return bool(kind & FLOOR) and kind & 0xF00 == 0x100


def is_pit(kind):
    return bool(kind & FLOOR) and kind & HAZARD != 0 and kind & 0xF00 == 0x700


def role(kind):
    return "floor" if kind & FLOOR else "ceiling" if kind & CEILING else "slope"


ROLES = {"floor": N_("Floor"), "ceiling": N_("Ceiling"), "wall": N_("Wall"), "slope": N_("Steep face")}


def title(area, kind, what):
    """What to call a surface (`what`: floor, ceiling, wall or slope) of this kind in that area."""
    found = find(area, kind) if what == "floor" else None
    return found.name if found and found.key not in ("ground", "dust") else ROLES.get(what, what)
