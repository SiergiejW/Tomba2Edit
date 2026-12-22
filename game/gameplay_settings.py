"""Minigame and movement fields, as US retail offsets translated to the open build."""
import hashlib
import struct
from dataclasses import dataclass

from game import game_build, trolley_seeds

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

    def read(self, files, build=game_build.US):
        data = files[self.file]
        values = set()
        for offset, bias, guard in self.sites:
            offset = here(build, self.file, offset)
            if guard and not _alike(data[offset-4:offset] + data[offset+2:offset+8],
                                    bytes.fromhex(guard), build.identity):
                raise ValueError(f'{self.file} has incompatible code for {self.name}.')
            raw = struct.unpack_from(self.fmt, data, offset)[0] - bias
            value, remainder = divmod(raw, self.scale)
            if remainder or not self.low <= value <= self.high:
                raise ValueError(f'Unsupported value for {self.name}.')
            values.add(value)
        if len(values) != 1:
            raise ValueError(f'Inconsistent values for {self.name}.')
        return values.pop()


def _alike(found, guard, exact):
    """Guard bytes (word, upper half, word) equal, but in another build a
    jump target or lui half may move with relinking."""
    if exact or found == guard:
        return found == guard
    if found[4:6] != guard[4:6]:
        return False
    return all(game_build._mask(struct.unpack_from('<I', found, at)[0])
               == game_build._mask(struct.unpack_from('<I', guard, at)[0]) for at in (0, 6))


def scalar(name, default, low, high, file, offset, guard, scale=1):
    return Field(name, default, low, high, file, ((offset, 0, guard),), scale)


TROLLEY = (
    scalar('New game target (s)', 76, 10, 599, MAIN, 0x6a0c0, '620102a20224440300a2', 30),
    scalar('Second target (s)', 70, 10, 599, MINE, 0x50c, '0300052402240ef8010c', 30),
    Field('Standard speed cap', 13584, 2256, 20000, MINE, (
        (0x52f8, 1, 'd0080224822811004014'), (0x5308, 0, 'b638040802247d34040c'),
        (0x59a4, 1, '040040106228d0080224'), (0x59b8, 0, '0200401402240c0082a4'))),
    Field('Upgraded speed cap', 6784, 2256, 20000, MINE, (
        (0x532c, 1, 'd0080224822804004014'), (0x5338, 0, '0c80023c02240c0062a4'),
        (0x596c, 1, '040040106228d0080224'), (0x5980, 0, '0200401402240c0082a4'))),
    scalar('Standard braking', 48, 1, 200, MINE, 0x4ebc, '0000000042240c0022a6', -1),
    scalar('Upgraded braking', 32, 1, 200, MINE, 0x46e4, '0000000042240c0022a6', -1),
)
SEEDS = ((42,-300,-260), (200,300,-260), (310,0,-9360), (515,0,-8520), (703,-400,-100))
SEED_TABLE = trolley_seeds.TABLE - game_build.US_OVERLAY_BASE
LAST_NODE = 846
for i, (node, x, y) in enumerate(SEEDS):
    for label, delta, value in [('Track node',4,node), ('X',16,x), ('Y',20,y), ('Z',24,0)]:
        bounds = (0, LAST_NODE) if delta == 4 else (-16000, 16000)
        TROLLEY += (Field(f'Seed {i+1} · {label}', value, *bounds, MINE,
                          ((SEED_TABLE + i*32 + delta, 0, ''),), fmt='<i'),)

KUJARA = (
    scalar('Time limit (s)', 90, 5, 599, SUMMIT, 0x19184, '1f004010022421202002', 30),
    # FUN_A05__8012d0c8 uses (level index + bias) * 384 or 512.
    Field('Speed bonus (levels)', 3, 0, 12, SUMMIT, (
        (0x241a0, 0, '04004014822403000224'), (0x241ac, 0, '080062148224001a0200'))),
)
BERRY = (
    scalar('Time limit (s)', 60, 5, 599, HARVEST, 0xbbec, '0c80023c032458f843ac', 30),
    scalar('Quest score target', 100, 1, 999, HARVEST, 0xb070, '00000000422c52004014'),
)
PROFILES = ('Pants 1', 'Pants 2', 'Pants 3', 'Status override')
MOVEMENT = ()
for i, profile in enumerate(PROFILES):
    for name, offset, value, low, high in (
        ('Acceleration', 0x94d5e+i*8, (96,112,112,128)[i], 1, 512),
        ('Max speed', 0x94d60+i*8, (6912,7680,8448,8960)[i], 1024, 16000),
        ('Braking', 0x94d62+i*8, 640, 1, 4096),
        ('Jump power', 0x94d7c+i*2, 14976+i*512, 7000, 24000),
    ):
        MOVEMENT += (scalar(f'{profile} · {name}', value, low, high, MAIN, offset, '',
                            -1 if name == 'Jump power' else 1),)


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
        if (exe[at(0x94d54):at(0x94d54)+8] != bytes.fromhex('1020301820000000')
                or exe[at(0x94d84):at(0x94d84)+8] != bytes.fromhex('80bd00000011c012')
                or any(exe[at(i):at(i)+2] != b'\x00\x0c' for i in range(0x94d5c,0x94d7c,8))):
            raise ValueError('Unrecognized movement table.')
    if fields == TROLLEY:
        for i in range(5):
            record = struct.unpack_from('<8i', files[MINE], here(build, MINE, SEED_TABLE+i*32))
            if any(record[n] for n in (0,2,3,7)):
                raise ValueError('Unrecognized trolley seed table.')
    return [field.read(files, build) for field in fields]


def patch(fields, files, values):
    read(fields, files)
    build = game_build.identify_bytes(files[MAIN])
    out = {k: bytearray(v) for k,v in files.items()}
    for field, value in zip(fields, values, strict=True):
        if not field.low <= value <= field.high:
            raise ValueError(field.name)
        for offset, bias, _ in field.sites:
            struct.pack_into(field.fmt, out[field.file], here(build, field.file, offset),
                             value*field.scale+bias)
    read(fields, out)
    return {k: bytes(v) for k,v in out.items() if v != files[k]}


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
    return tuple(hashlib.sha256(data).hexdigest()[:24] != digest
                 for data, digest in zip((model, skeleton), expected))


