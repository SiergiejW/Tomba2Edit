"""The costumes Tomba can wear: their files, bones and textures."""

from dataclasses import dataclass

from formats.animation import skeleton_tree
from game.builds import game_build
from gui.i18n import N_, tr as _tr
from psx import vram as psx_vram

SYSTEM_CHUNK = 1  # its trailer is the costume table

# The costume (file slot 47) is read behind the system chunk's files, and the
# next live buffer starts 0x2A000 after those (US 0x80158000, 0x8017C800,
# 0x80182000). Reads are whole sectors. Retail max is 0x4FD4.
SYSTEM_ROOM = 0x2A000
SPARES = {17: 1, 18: 1, 19: 4, 20: 7}

# Wing Suit: parts 17/18 are allocated separately, and the rebuild uses group 0x15 for them. The
# wings are groups 21/22, after the spares.
WING_GROUPS = {17: 21, 18: 22}

# f_RedrawPants uploads these from MAIN.EXE whenever the pants change, so
# anything put there is overwritten at runtime.
PANTS_CLUTS = tuple(y * psx_vram.VRAM_STRIDE + 496 * 2 for y in (0x1E2, 0x1E5, 0x1C9, 0x1D0, 0x1B3))

# f_RedrawPants: five 16-colour palettes per pants item (0 green, 1 blue,
# 2 red), uploaded to x=496 on these rows whenever the pants change and when
# the player is set up (FUN_800682c4). Slot 4 is read only by Invisible
# Clothes on the retail disc, which makes it the one a body can take.
PANTS_ROWS = (0x1E2, 0x1E5, 0x1C9, 0x1D0, 0x1B3)
PANTS_TABLES = (
    (0x800A4800, 0x800A4820, 0x800A48C0, 0x800A48E0, 0x800A4980),
    (0x800A4840, 0x800A4860, 0x800A4900, 0x800A4920, 0x800A49A0),
    (0x800A4880, 0x800A48A0, 0x800A4940, 0x800A4960, 0x800A49C0),
)
DRESS_SLOT = 4


def exe_at(address):
    """The offset in the open build's MAIN.EXE of what US retail has at `address`."""
    return skeleton_tree.exe_offset(game_build.here(address))


def max_model(idx):
    """The largest costume file the game has room for."""
    from formats.archive import repacker

    chunk = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]
    return SYSTEM_ROOM - (chunk['dat_end'] - chunk['dat_start'])


def pants_slot(slot=DRESS_SLOT):
    return PANTS_ROWS[slot] * 2048 + 496 * 2


BONE_NAMES = (
    "chest",
    "head",
    N_("left upper arm"),
    N_("left forearm"),
    N_("left hand"),
    N_("right upper arm"),
    N_("right forearm"),
    N_("right hand"),
    "pelvis",
    N_("left thigh"),
    N_("left shin"),
    N_("left foot"),
    N_("right thigh"),
    N_("right shin"),
    N_("right foot"),
    "ponytail",
    N_("ponytail tip"),
    N_("left wing"),
    N_("right wing"),
)


@dataclass(frozen=True)
class Costume:
    slot: int  # appearance & 0xF = chunk-1 trail pair
    name: str
    table: int  # MAIN.EXE bone table, as US retail's address
    bones: int
    spare_map: tuple = None  # ((group, bone), ...); None: Tomba's

    def group_of(self, bone):
        return WING_GROUPS.get(bone, bone) if self.bones == 19 else bone

    def role(self, group):
        """('bone', b) / ('spare', b standing in for) / None."""
        for bone in range(self.bones):
            if self.group_of(bone) == group:
                return ("bone", bone)
        spares = dict(self.spare_map) if self.spare_map is not None else SPARES
        if group in spares:
            return ("spare", spares[group])
        return None

    def dropped(self, plan, group):
        """Whether `group`'s art is no longer drawn after `plan`."""
        role = self.role(group)
        return role is not None and plan.choices[role[1]][0] != KEEP


COSTUMES = (
    Costume(0, N_("Tomba"), 0x800A3FA8, 17),
    Costume(1, N_("Squirrel Suit"), 0x800A4030, 17),
    Costume(2, N_("Wing Suit"), 0x800A40C8, 19),
    Costume(3, N_("Pig Suit"), 0x800A4160, 17),
    Costume(4, N_("Fire Pig Robe"), 0x800A41E8, 17),
    Costume(5, N_("Ice Pig Robe"), 0x800A41E8, 17),
    Costume(6, N_("Ghost Pig Robe"), 0x800A41E8, 17),
    Costume(7, N_("Earth Pig Robe"), 0x800A41E8, 17),
    Costume(8, N_("Water Pig Robe"), 0x800A41E8, 17),
    Costume(9, N_("Invisible Clothes"), 0x800A4270, 17),
    Costume(10, N_("Water Pig Suit"), 0x800A4160, 17),
)


def table_groups():
    """[[Costume, ...], ...]: slots that share one bone table and can only be changed together."""
    out = {}
    for c in COSTUMES:
        out.setdefault(c.table, []).append(c)
    return list(out.values())


class SwapError(ValueError):
    pass


class NoRoom(SwapError):
    """The art does not fit in VRAM. It may fit with less texture detail."""


# --- the new body -----------------------------------------------------


@dataclass
class Source:
    name: str
    model: bytes  # SMST, group i = bone i
    bones: list  # [(parent, x, y, z), ...]
    chunk: int  # whose VRAM holds its art (None: `vram`)
    note: str = ""
    vram: bytes = None  # a file body's own staged art
    path: str = None  # the file it came from
    keep: frozenset = frozenset()  # packets already reading resident art
    native: tuple = ()  # ((chunk, packets), ...) reading that area's art
    whole: bool = False  # an original costume: every group and its table
    tile: int = 0  # a file body's pictures are staged in cells this big (0: not a file's)
    paged: frozenset = frozenset()  # its packets reading whole pages instead (another area's art)


@dataclass
class Skeleton:
    name: str
    bones: list
    note: str = ""
    reference: bytes = None  # a body on it (group i = bone i), for cutting files


# US retail 0x800A3FA8 - kept here because an install overwrites it.
TOMBA_ROWS = [
    (-1, -10, 23, 0),
    (0, 5, -51, 0),
    (0, 2, -41, 37),
    (2, -2, 0, 41),
    (3, -2, 0, 41),
    (0, 2, -41, -37),
    (5, -2, 0, -41),
    (6, -2, 0, -41),
    (-1, -10, 23, 0),
    (8, 0, 13, 19),
    (9, 1, 52, 2),
    (10, -7, 37, 0),
    (8, 0, 13, -19),
    (12, 1, 52, -2),
    (13, -7, 37, 0),
    (1, -47, -10, 0),
    (15, -2, 35, 0),
]
RETAIL_ROWS = {
    0x800A3FA8: TOMBA_ROWS,
    0x800A4030: [
        (-1, -18, 25, 0),
        (0, 5, -51, 0),
        (0, 2, -41, 37),
        (2, -2, 0, 41),
        (3, -2, 0, 41),
        (0, 2, -41, -37),
        (5, -2, 0, -41),
        (6, -2, 0, -41),
        (-1, -18, 25, 0),
        (8, 0, 13, 19),
        (9, 1, 52, 2),
        (10, -7, 37, 0),
        (8, 0, 13, -19),
        (12, 1, 52, -2),
        (13, -7, 37, 0),
        (1, -47, -8, 0),
        (15, -2, 35, 0),
    ],
    0x800A40C8: TOMBA_ROWS[:15] + [(1, -47, -10, 0), (15, -2, 35, 0), (0, -18, -29, 24), (0, -18, -29, -24)],
    0x800A4160: [
        (-1, -10, 23, 0),
        (0, 6, -54, 0),
        (0, 3, -54, 55),
        (2, -2, 0, 49),
        (3, -1, 0, 38),
        (0, 3, -54, -55),
        (5, -2, 0, -49),
        (6, -1, 0, -38),
        (-1, -10, 23, 0),
        (8, 0, 13, 36),
        (9, 1, 55, 2),
        (10, -1, 39, 0),
        (8, 0, 13, -36),
        (12, 1, 55, -2),
        (13, -1, 39, 0),
        (1, -50, -11, 0),
        (15, -2, 38, 0),
    ],
    0x800A41E8: [
        (-1, -10, 23, 0),
        (0, 5, -51, 0),
        (0, 3, -44, 47),
        (2, -2, 0, 41),
        (3, -2, 0, 41),
        (0, 3, -44, -47),
        (5, -2, 0, -41),
        (6, -2, 0, -41),
        (-1, -10, 23, 0),
        (8, 0, 13, 19),
        (9, 1, 52, 2),
        (10, -7, 37, 0),
        (8, 0, 13, -19),
        (12, 1, 52, -2),
        (13, -7, 37, 0),
        (1, -42, -9, 0),
        (15, -2, 35, 0),
    ],
    0x800A4270: TOMBA_ROWS,
}


def costume_skeletons(exe, dat, idx):
    """A rig per retail costume (first 17 bones). Its model is the reference
    for cutting and fitting only while that costume is still the retail one."""
    from formats.archive import repacker

    trail = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges']
    out = []
    for group in table_groups():
        c = group[0]
        retail = RETAIL_ROWS[c.table]
        rows = [tuple(r) for r in skeleton_tree.read_table(exe, exe_at(c.table), c.bones)]
        start, end = trail[c.slot]
        name = _tr("Tomba") if c.slot == 0 else f"{' / '.join(x.name for x in group)} (Tomba)"
        out.append(
            Skeleton(
                name,
                list(retail[:17]),
                _tr("retail bone lengths"),
                bytes(dat[start:end]) if rows == retail else None,
            )
        )
    return out


def tomba_skeleton(exe, dat, idx):
    """Tomba's own rig; his model is its reference only while it is still installed."""
    from formats.archive import repacker

    rows = [tuple(r) for r in skeleton_tree.read_table(exe, exe_at(0x800A3FA8), 17)]
    start, end = repacker.parse_idx_bytes(idx)[SYSTEM_CHUNK]['trail_ranges'][0]
    reference = bytes(dat[start:end]) if rows == TOMBA_ROWS else None
    return Skeleton(_tr("Tomba"), list(TOMBA_ROWS), _tr("his own bone lengths"), reference)


def skeleton_of(source):
    return Skeleton(source.name, list(source.bones), source.note, source.model)


def on_skeleton(body, skeleton):
    """A disc body on another rig: group i still rides bone i."""
    from dataclasses import replace

    return replace(body, bones=list(skeleton.bones))


# --- choices ----------------------------------------------------------

SOURCE, KEEP, EMPTY = "source", "keep", "empty"
