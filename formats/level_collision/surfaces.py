"""Names for the surface types: the class and high nibble of an SCLD kind."""

from dataclasses import dataclass

from formats.level_collision.scld_geometry import CEILING, FLOOR
from gui.i18n import N_

TOP = 0xFF00
HAZARD = 0x8000
GRIP, HANG_LOW = 0x10, 0x20  # ceilings
GRAPPLE, CLIMB, LEDGE, POSE, SLIPPERY = 0x100, 0x200, 0x400, 0x800, 0x1000  # walls


@dataclass(frozen=True)
class Surface:
    key: str
    top: int  # kind bits 8-15
    name: str
    hint: str
    areas: tuple = None  # levels whose code supports it, None = all
    bed: int = None  # of something he goes through: the kind bits of the floor under it
    depth: int = 0  # distance to that floor on the disc; 0 if there is no floor


_SWIM = N_(
    "With the Water Pig Suit Tomba swims in it, without it he goes under and is put back on land. The floor there makes way for it."
)
_SWIM_PURE = N_(
    "With the Water Pig Suit Tomba swims in it once this level is purified, otherwise he goes under and is put back on land. The floor there makes way for it."
)
_WADE = N_("Tomba wades through it and splashes. Keep it 40 to 80 over the floor.")
PIT_AREAS = (1, 4, 5, 6, 8, 0xB, 0xC, 0xE, 0xF)
SURFACES = (
    Surface("ground", 0x0000, N_("Ground"), N_("An ordinary floor.")),
    Surface(
        "dust",
        0x0300,
        N_("Ground, second kind"),
        N_("An ordinary floor with the value used by most outdoor ground."),
    ),
    Surface(
        "slide",
        0x2000,
        N_("Slippery slope"),
        N_(
            "Going left, Tomba sits down and slides, and can jump off. Going right he climbs it slowly. Its left end has to be the lower one."
        ),
    ),
    # Both sitting slides of class 0 work in every level through game/objects/slide.py. The snow
    # slide uses code from area 4.
    Surface(
        "steep",
        0x3000,
        N_("Steep slide"),
        N_(
            "Going either way, Tomba sits down and slides to the bottom, and can jump off. It has to slope by 21 degrees or more."
        ),
    ),
    Surface(
        "steep",
        0x3500,
        N_("Snow slide"),
        N_("Tomba sits down and slides to the bottom. It has to slope."),
        (4,),
    ),
    Surface("water", 0xD100, N_("Water"), _SWIM, (0,)),
    Surface("water", 0xD100, N_("Water"), _SWIM_PURE, (6,), 0x5200, 320),
    Surface("water", 0x8100, N_("Water"), _SWIM, (8,), 0x8200, 320),
    Surface(
        "current",
        0xE100,
        N_("Water, current one way"),
        N_("Water that carries Tomba along the path."),
        (8,),
        0xE200,
        320,
    ),
    Surface(
        "current",
        0xF100,
        N_("Water, opposite current"),
        N_("Water that carries Tomba back along the path."),
        (8,),
        0xF200,
        320,
    ),
    Surface("water", 0xB100, N_("Water"), _SWIM, (0xE,)),
    Surface("shallow", 0x1100, N_("Shallow water"), _WADE, (0, 4, 0xE), 0x1200, 64),
    Surface("shallow", 0x7100, N_("Shallow water"), _WADE, (8,), 0x7200, 64),
    Surface(
        "snow",
        0x0600,
        N_("Deep snow"),
        N_("Tomba sinks into it and kicks it up. Keep it 40 to 80 over the floor."),
        (4,),
        0x0500,
        64,
    ),
    Surface("snowy", 0x0500, N_("Snow"), N_("A floor with the sound of snow."), (4,)),
    Surface("ice", 0x2500, N_("Ice"), N_("The icy ground used in most of this level."), (5,)),
    Surface("powder", 0x0A00, N_("Powder snow"), N_("Snow flies up at Tomba's feet."), (0xB,)),
    Surface(
        "pit",
        0x8700,
        N_("Pit"),
        N_(
            "Tomba falls to his death through it and starts again from the entrance. The floor there makes way for it."
        ),
        PIT_AREAS,
    ),
    Surface("harm", 0x8900, N_("Harmful ground"), N_("Touching it hurts Tomba."), (0xB,)),
    Surface(
        "harm",
        0x8900,
        N_("The way back"),
        N_("Touching it moves Tomba back to a fixed position in the level."),
        (6,),
    ),
)
NOT_STOOD_ON = (0x100, 0x600, 0x700)  # classes the foot probe goes through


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
    if found and found.key not in ("ground", "dust"):
        return found.name
    if what == "floor" and is_water(kind):  # a value with no entry in SURFACES
        return N_("Water")
    if what == "ceiling" and kind & (GRIP | HANG_LOW):
        return N_("Ceiling (Grapple)")
    if what == "wall" and kind & GRAPPLE:
        return N_("Wall (Grapple)")
    if what == "slope" and kind & GRAPPLE:
        return N_("Steep face (Grapple)")
    return ROLES.get(what, what)
