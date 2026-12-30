"""Minigame and movement fields, as US retail offsets translated to the open build."""

import hashlib
import re
import struct
from dataclasses import dataclass

from game.builds import game_build
from game.levels import minigame_levels
from game.simulation import trolley_seeds
from gui.i18n import N_

MAIN = 'MAIN.EXE'
MINE = 'A03.BIN'
SUMMIT = 'A05.BIN'
HARVEST = 'A0K.BIN'


@dataclass(frozen=True)
class Field:
    name: str
    default: int
    low: int
    high: int
    file: str
    # (offset, immediate bias, surrounding instruction bytes)
    sites: tuple
    scale: int = 1
    fmt: str = '<h'
    about: str = ''
    time: bool = False  # counted in frames: see time_text

    def check(self, data, offset, guard, build):
        around = data[offset - 4 : offset] + data[offset + 2 : offset + 8]
        # '__' stands for a byte that another setting changes
        pairs = zip(re.findall('..', guard), around, strict=False)
        expected = bytes(found if pair == '__' else int(pair, 16) for pair, found in pairs)
        if guard and not _alike(around, expected, build.identity):
            raise ValueError(f'{self.file} has incompatible code for {self.name}.')

    def write(self, data, value, build):
        for offset, bias, _ in self.sites:
            struct.pack_into(self.fmt, data, here(build, self.file, offset), value * self.scale + bias)

    def read(self, files, build=game_build.US):
        data = files[self.file]
        values = set()
        for offset, bias, guard in self.sites:
            offset = here(build, self.file, offset)
            self.check(data, offset, guard, build)
            raw = struct.unpack_from(self.fmt, data, offset)[0] - bias
            value, remainder = divmod(raw, self.scale)
            if remainder or not self.low <= value <= self.high:
                raise ValueError(f'Unsupported value for {self.name}.')
            values.add(value)
        if len(values) != 1:
            raise ValueError(f'Inconsistent values for {self.name}.')
        return values.pop()


@dataclass(frozen=True)
class LevelField:
    """One value of a table that has a row per level (game/levels/minigame_levels.py)."""

    name: str
    default: int
    low: int
    high: int
    file: str
    table: str
    row: int
    column: int
    about: str = ''
    time: bool = False


FPS = 30


def time_text(frames):
    """A time the way the race shows it (f_DrawTrolleyRaceHud): 1'16"30, the last two hundredths."""
    return f"{frames // (60 * FPS)}'{frames // FPS % 60:02}\"{frames % FPS * 100 // FPS:02}"


def time_frames(text):
    """The frames of 1'16"30, 1:16.30, 76.3 or 76; None for anything else."""
    found = re.fullmatch(
        r"\s*(?:(\d+)\s*[':\u2019\u2032])?\s*(\d+)(?:\s*[\".,\u201d\u2033]\s*(\d{0,2}))?\s*", text
    )
    if not found:
        return None
    minutes, seconds, rest = found.groups()
    return (int(minutes or 0) * 60 + int(seconds)) * FPS + -(-int((rest or '').ljust(2, '0')) * FPS // 100)


def _alike(found, guard, exact):
    """Guard bytes (word, upper half, word) equal, but in another build a
    jump target or lui half may move with relinking."""
    if exact or found == guard:
        return found == guard
    if found[4:6] != guard[4:6]:
        return False
    return all(
        game_build._mask(struct.unpack_from('<I', found, at)[0])
        == game_build._mask(struct.unpack_from('<I', guard, at)[0])
        for at in (0, 6)
    )


def scalar(name, default, low, high, file, offset, guard, scale=1, about='', time=False):
    return Field(name, default, low, high, file, ((offset, 0, guard),), scale, about=about, time=time)


def clock(name, default, low, high, file, offset, guard, about):
    """A time limit: seconds here, frames in the game and in the field."""
    return scalar(name, default * FPS, low * FPS, high * FPS, file, offset, guard, about=about, time=True)


# f_UpdateTrolleyMovementAndCamera takes the faster physics once "Make a Light Alloy!" and
# "Quick! The Trolley!" are both done.
TROLLEY = (
    clock(
        N_('First time to beat'),
        76,
        10,
        599,
        MAIN,
        0x6A0C0,
        '620102a20224440300a2',
        about=N_(
            'Finish the race faster than this to win it for the first time. The number is stored when a new game '
            'starts, so existing saves keep the old one.'
        ),
    ),
    clock(
        N_('Next time to beat'),
        70,
        10,
        599,
        MINE,
        0x50C,
        '0300052402240ef8010c',
        about=N_(
            'After the first win the time to beat drops to this, until the event "Turbo Trolley" is done.'
        ),
    ),
    Field(
        N_('Top speed at first'),
        6784,
        2256,
        20000,
        MINE,
        (
            (0x532C, 1, 'd0080224822804004014'),
            (0x5338, 0, '0c80023c02240c0062a4'),
            (0x596C, 1, '040040106228d0080224'),
            (0x5980, 0, '0200401402240c0082a4'),
        ),
        about=N_(
            'The fastest the trolley can go until both "Make a Light Alloy!" and "Quick! The Trolley!" are done. '
            'It never goes slower than 2256.'
        ),
    ),
    Field(
        N_('Top speed when improved'),
        13584,
        2256,
        20000,
        MINE,
        (
            (0x52F8, 1, 'd0080224822811004014'),
            (0x5308, 0, 'b638040802247d34040c'),
            (0x59A4, 1, '040040106228d0080224'),
            (0x59B8, 0, '0200401402240c0082a4'),
        ),
        about=N_("The maximum speed after both of those events are done."),
    ),
    scalar(
        N_('Brakes at first'),
        32,
        1,
        200,
        MINE,
        0x46E4,
        '0000000042240c0022a6',
        -1,
        about=N_(
            'Speed lost every frame while a brake button (attack, dash or jump) is held, before both events are done. '
            'Higher stops sooner.'
        ),
    ),
    scalar(
        N_('Brakes when improved'),
        48,
        1,
        200,
        MINE,
        0x4EBC,
        '0000000042240c0022a6',
        -1,
        about=N_("The same value after both events are done."),
    ),
)
SEEDS = ((42, -300, -260), (200, 300, -260), (310, 0, -9360), (515, 0, -8520), (703, -400, -100))
# What each column of the seed table means.
SEED_ABOUT = (
    N_(
        'Which piece of the track the seed belongs to, counted from the start (0) to the finish (846). It can only be '
        'collected while the trolley is on that piece.'
    ),
    N_(
        "Distance to the side of the rails. 0 is the middle; the trolley collects it within 150 "
        "units."
    ),
    N_("Height above the rails. Negative numbers are higher."),
    N_("Distance in front of or behind that piece of the track."),
)
SEED_TABLE = trolley_seeds.TABLE - game_build.US_OVERLAY_BASE
LAST_NODE = 846
for i, (node, x, y) in enumerate(SEEDS):
    for (label, delta, value), about in zip(
        (
            (N_('Place on the track'), 4, node),
            (N_('Sideways'), 16, x),
            (N_('Height'), 20, y),
            (N_('Along the track'), 24, 0),
        ),
        SEED_ABOUT,
    ):
        bounds = (0, LAST_NODE) if delta == 4 else (-16000, 16000)
        TROLLEY += (
            Field(
                f'Seed {i+1} · {label}',
                value,
                *bounds,
                MINE,
                ((SEED_TABLE + i * 32 + delta, 0, ''),),
                fmt='<i',
                about=about,
            ),
        )

# The values the levels share, where they have none of their own.
KUJARA = (
    clock(
        N_('Time limit'),
        90,
        5,
        599,
        SUMMIT,
        0x19184,
        '1f004010022421202002',
        about=N_("Duration of the machine's run, the same on all ten levels."),
    ),
    # FUN_A05__8012d0c8 uses (level index + bias) * 384 or 512.
    Field(
        N_('Extra hole speed'),
        3,
        0,
        12,
        SUMMIT,
        ((0x241A0, 0, '04004014822403000224'), (0x241AC, 0, '080062148224001a0200')),
        about=N_("Added to the level number to get the speed of the holes. On level 1 they do "
                 "not move."),
    ),
)
WASHING_COLUMNS = (
    (N_('Time'), 5 * FPS, 599 * FPS, N_("Duration of the machine's run on this level.")),
    (
        N_('Hole speed'),
        0,
        20,
        N_(
            "How fast the holes slide back and forth. With 0 they do not move and never close. "
            "The game uses 0 on level 1 and up to 12 on level 10."
        ),
    ),
    (
        N_('Time open'),
        1,
        20,
        N_("How long the closing holes stay open, in movements from one side to the other."),
    ),
    (N_('Time shut'), 1, 20, N_("How long they stay closed. A Kujara thrown at a closed hole "
                                "bounces off.")),
    (
        N_('Kujara skill'),
        1,
        20,
        N_(
            "How well the Kujara escape: with higher values they run and jump faster and rest "
            "less. From 7 they sometimes dodge a jump, and from 17 they do not rest. The game "
            "uses the level number."
        ),
    ),
)
WASHING_DEFAULTS = tuple(
    (90 * FPS, speed, opened, shut, level + 1)
    for level, (speed, opened, shut) in enumerate(
        (
            (0, 4, 1),
            (4, 4, 1),
            (5, 3, 1),
            (6, 3, 2),
            (7, 2, 1),
            (8, 1, 1),
            (9, 1, 1),
            (10, 1, 1),
            (11, 1, 1),
            (12, 1, 1),
        )
    )
)
KUJARA_LEVELS = tuple(
    LevelField(
        name,
        WASHING_DEFAULTS[row][column],
        low,
        high,
        SUMMIT,
        'washing',
        row,
        column,
        about,
        time=column == 0,
    )
    for row in range(minigame_levels.LEVELS)
    for column, (name, low, high, about) in enumerate(WASHING_COLUMNS)
)

_QUEST = scalar(
    N_("Tiny Mouse's berries"),
    100,
    1,
    999,
    HARVEST,
    0xB070,
    '00000000422c52004014',
    about=N_('Berries to collect for "Tiny Mouse\'s Berry Nuts". The game stops as soon as Tomba has them.'),
)
_RECORD = Field(
    N_('Harvest record'),
    200,
    1,
    999,
    HARVEST,
    ((0xBC94, 0, '00000000422c12004010'), (0xBCD8, 0, '00000000422c04004014')),
    about=N_('The best score for "Berry Nuts Harvest". This stage always runs until the time is '
             'up.'),
)
BERRY = (
    clock(
        N_('Time limit'),
        60,
        5,
        599,
        HARVEST,
        0xBBEC,
        '0c80023c032458f843ac',
        about=N_("Duration of one game, the same for both stages."),
    ),
    _QUEST,
    _RECORD,
)
BERRY_STAGES = (
    LevelField(
        N_("Tiny Mouse's time"),
        60 * FPS,
        5 * FPS,
        599 * FPS,
        HARVEST,
        'berries',
        0,
        0,
        N_('Time for the first stage, "Tiny Mouse\'s Berry Nuts".'),
        time=True,
    ),
    _QUEST,
    LevelField(
        N_('Harvest time'),
        60 * FPS,
        5 * FPS,
        599 * FPS,
        HARVEST,
        'berries',
        1,
        0,
        N_('Time for every later game, including "Berry Nuts Harvest".'),
        time=True,
    ),
    _RECORD,
)
PROFILES = (N_('Green Pants'), N_('Fast Pants'), N_('Turbo Pants'), N_('Taboo state'))
MOVEMENT_ABOUT = (
    N_('Speed gained every frame while a direction is held. Dashing triples it.'),
    N_("Tomba's maximum speed. Dashing adds about a fifth."),
    N_('Speed lost every frame after letting go or turning back. Lower slides further.'),
    N_('Speed at the start of a jump. Higher jumps higher; some suits add to it.'),
    N_('Initial horizontal speed when starting to run. Dashing also scales this value.'),
)
PROFILE_ABOUT = N_("The row for Tomba's current pants is used. In the Taboo state that state's "
                   "row is used instead.")
MOVEMENT = ()
for i, profile in enumerate(PROFILES):
    for (name, offset, value, low, high), about in zip(
        (
            (N_('Acceleration'), 0x94D5E + i * 8, (96, 112, 112, 128)[i], 1, 512),
            (N_('Max speed'), 0x94D60 + i * 8, (6912, 7680, 8448, 8960)[i], 1024, 16000),
            (N_('Braking'), 0x94D62 + i * 8, 640, 1, 4096),
            (N_('Jump power'), 0x94D7C + i * 2, 14976 + i * 512, 7000, 24000),
            (N_('Start speed'), 0x94D5C + i * 8, 3072, 1, 12000),
        ),
        MOVEMENT_ABOUT,
    ):
        MOVEMENT += (
            scalar(
                f'{profile} · {name}',
                value,
                low,
                high,
                MAIN,
                offset,
                '',
                -1 if name == 'Jump power' else 1,
                about,
            ),
        )


def available(fields, exe):
    """The fields the open build has: a full game has values per level."""
    if not game_build.identify_bytes(exe).demo:
        return {KUJARA: KUJARA_LEVELS, BERRY: BERRY_STAGES}.get(fields, fields)
    return fields


# {table: (rows of a file, the file with other rows)}
_TABLES = {
    'washing': (minigame_levels.read_washing, minigame_levels.patch_washing),
    'berries': (
        lambda data, build: [(value,) for value in minigame_levels.read_berry_times(data, build)],
        lambda data, rows, build: minigame_levels.patch_berry_times(data, *(row[0] for row in rows), build),
    ),
}


def here(build, file, offset):
    """A US retail file offset in `build`'s copy of `file`."""
    if build.identity:
        return offset
    if file == MAIN:
        there = build.main(US_EXE_BASE + offset - EXE_HEADER)
        base = build.exe_base - EXE_HEADER
    else:
        there = build.overlay(file.split('.')[0], game_build.US_OVERLAY_BASE + offset)
        base = build.overlay_base
    if not there:
        raise ValueError(f'{file} has no code for this setting in this build.')
    return there - base


US_EXE_BASE = 0x80010000
EXE_HEADER = game_build.EXE_HEADER


def read(fields, files):
    build = game_build.identify_bytes(files[MAIN])
    if fields == MOVEMENT:
        exe = files[MAIN]
        at = lambda offset: here(build, MAIN, offset)
        if (
            exe[at(0x94D54) : at(0x94D54) + 8] != bytes.fromhex('1020301820000000')
            or exe[at(0x94D84) : at(0x94D84) + 8] != bytes.fromhex('80bd00000011c012')
            or any(at(i) != at(0x94D5C) + i - 0x94D5C for i in range(0x94D5C, 0x94D84, 2))
        ):
            raise ValueError('Unrecognized movement table.')
    if fields == TROLLEY:
        for i in range(5):
            record = struct.unpack_from('<8i', files[MINE], here(build, MINE, SEED_TABLE + i * 32))
            if any(record[n] for n in (0, 2, 3, 7)):
                raise ValueError('Unrecognized trolley seed table.')
    tables = {f.table: _TABLES[f.table][0](files[f.file], build) for f in fields if isinstance(f, LevelField)}
    out = []
    for field in fields:
        if isinstance(field, LevelField):
            value = tables[field.table][field.row][field.column]
            if not field.low <= value <= field.high:
                raise ValueError(f'Unsupported value for {field.name}.')
        else:
            value = field.read(files, build)
        out.append(value)
    return out


def patch(fields, files, values):
    read(fields, files)
    build = game_build.identify_bytes(files[MAIN])
    out = {k: bytearray(v) for k, v in files.items()}
    tables = {}
    for field, value in zip(fields, values, strict=True):
        if not field.low <= value <= field.high:
            raise ValueError(field.name)
        if isinstance(field, LevelField):
            rows = tables.setdefault(
                (field.file, field.table),
                [list(row) for row in _TABLES[field.table][0](files[field.file], build)],
            )
            rows[field.row][field.column] = value
            continue
        field.write(out[field.file], value, build)
    for (file, table), rows in tables.items():
        out[file] = bytearray(_TABLES[table][1](bytes(out[file]), [tuple(row) for row in rows], build))
    read(fields, out)
    return {k: bytes(v) for k, v in out.items() if v != files[k]}


# SHA256 prefixes of the US trail models and bone tables, in appearance order.
COSTUME_DIGESTS = (
    ('23d40929855a29ac72554080', '5a3179ed78a06e4574717ac4'),
    ('98b171f58f4e0c1aa57039b0', '94fea00eeb2310f3088b7975'),
    ('95b74bba1d205999ab15d6a2', 'd8a80002ef4702f9b8681963'),
    ('f098f7cc6db7159acb417168', '1e2312890fe7edffac890b43'),
    ('1eaa644b9e74bf30be128a90', 'd1e49e23080d4593db6c3e5a'),
    ('d8edc810e071fce916e3924c', 'd1e49e23080d4593db6c3e5a'),
    ('acf6ad799604632201d7849f', 'd1e49e23080d4593db6c3e5a'),
    ('c731935bba29dc4153b3e575', 'd1e49e23080d4593db6c3e5a'),
    ('e16d16ecd338b132553484e7', 'd1e49e23080d4593db6c3e5a'),
    ('0fdc8ec7085e2f7ac032033b', '5a3179ed78a06e4574717ac4'),
    ('3567ce26a021f799f3721ce8', '1e2312890fe7edffac890b43'),
)


def costume_changes(slot, model, skeleton):
    expected = COSTUME_DIGESTS[slot]
    return tuple(
        hashlib.sha256(data).hexdigest()[:24] != digest for data, digest in zip((model, skeleton), expected)
    )
