"""Native contact volumes. Offsets refer to US retail overlay files.

The cylinder tests use actor +80 for the horizontal radius, +84 for the
vertical offset, +86 for the height. +82 normally holds twice the radius.
Some initializers reuse a register for several of those stores. Keep these
coupled, including when a boss reinitializes after its introductory scene.
"""
from dataclasses import dataclass
import struct

from game.builds import game_build
from game.characters import behaviour
from game.playtest import gameplay_settings as gs
from gui.i18n import N_

BOSSES = ('Flame Pig', 'Ice Pig', 'Ghost Pig', 'Earth Pig', 'Water Pig', 'Last Evil Pig')
# Area, code offsets of addiu immediates (or s16 table entries), values.
# An omitted diameter means the game doubles the radius itself.
@dataclass(frozen=True)
class Volume:
    area: int
    sites: tuple
    defaults: tuple
    kind: str = 'code'

    @property
    def file(self):
        return game_build.area_image(self.area) + '.BIN'


def regular(area, values, *starts):
    return Volume(area, tuple(tuple(start + 8*i for i in range(4)) for start in starts), values)


def shared(area, radius, height, *starts):
    return Volume(area, tuple((s, s+8, s+8, s+20) for s in starts), (radius, radius*2, radius*2, height))


VOLUMES = dict(zip(BOSSES, (
    regular(10, (90, 180, 170, 270), 0x6348, 0x64F4),
    regular(11, (90, 180, 170, 270), 0x6D30, 0x6EF8),
    regular(12, (90, 180, 170, 270), 0x80FC, 0x8294),
    regular(13, (100, 200, 170, 420), 0x6FD0, 0x717C, 0x7750),
    shared(14, 95, 340, 0x6AC8, 0x6C58),
    shared(15, 70, 240, 0x9528, 0x96B4),
), strict=True))
VOLUMES.update({
    'Flying Spiker': regular(8, (110, 220, 170, 205), 0x2F4EC),
    'Crab': Volume(8, ((0x2C868, 0x2C86C, 0x2C874, 0x2C868),), (120, 240, 100, 120)),
    'Rock Crab': regular(6, (140, 280, 136, 196), 0x25290, 0x24BF8),
    'Koma Pig · Town': regular(0, (56, 112, 140, 240), 0x37700),
    'Koma Pig · Mine': regular(1, (56, 112, 140, 240), 0xD61C),
    'Koma Pig · Ranch': regular(4, (56, 112, 140, 240), 0x1B378),
    'Koma Pig · Forest': regular(6, (96, 192, 160, 256), 0x26AD0),
    'Koma Pig · Water Temple': Volume(8, ((0x3DEEC, None, 0x3DEEE, 0x3DEF0),),
                                      (120, 240, 60, 120), 'swimming'),
    'Kujara · Summit': Volume(5, ((0x1CE38, 0x1CE3C, 0x1CE44, 0x1CE3C),), (72, 144, 80, 144)),
    'Ghost Guard': regular(6, (80, 160, 100, 200), 0x29854),
    'Ghost': Volume(6, ((0x26034, 0x26044, 0x2604C, 0x26054),), (80, 160, 100, 200)),
    'Banshee': regular(6, (160, 320, 96, 224), 0x29E58),
    'Capper': Volume(1, ((0x193D8, 0x193E0, 0x193E8, 0x193E8),), (120, 240, 60, 60)),
    'Toradako': Volume(5, ((0x11A5C, 0x11A64, 0x11A5C, 0x11A64),), (96, 192, 96, 192)),
    'Armadillo': Volume(4, ((0x38E68, 0x38E6A, 0x38E6C, 0x38E6E),), (128, 256, 96, 146), 'armadillo'),
    'Kokka Bird · Red / Blue': Volume(4, ((0x23F80, None, 0x23F84, 0x23F80),),
                                      (60, 120, 40, 60), 'birds'),
    'Blue Sea Anemone': regular(4, (80, 160, 80, 150), 0x1F3C0),
    'Pink Sea Anemone': regular(1, (80, 160, 80, 150), 0x1380C),
    'Flying Paon': regular(7, (288, 576, 384, 400), 0x1DCF4),
    'Giant Ice Pig': Volume(4, (), (), 'scale'),
})
ANIMALS = 'Kujara · Summit', 'Flying Paon'
ENEMIES = tuple(name for name in VOLUMES if name not in (*BOSSES, *ANIMALS))

COLUMNS = (N_('Radius'), N_('Diameter'), N_('Vertical offset'), N_('Height'))
CLOTHES = (gs.scalar(N_('Suit jump adjustment'), 6464, 0, 10000, gs.MAIN, 0x467AC,
                     '0000000042244a0082a4',
                     about=N_('Added to vertical velocity by special suits. Higher values reduce jump height.')),)

# f_UpdateEvilPigBattleActor initializes +6E. Each successful bag capture
# decrements it, and f_SelectNextEvilPigAttack uses it to choose a pattern.
# f_UpdateEvilPigRushAttack sets +44 (speed) and +40 (countdown).
EXTRA = {}
for index, (captures, rush) in enumerate((
    (0x6494, 0x4040), (0x6E98, 0x49E0), (0x8234, 0x5CB8),
    (0x711C, 0x390C), (0x6BF8, 0x4544), (0x9654, 0x65E8),
)):
    volume = VOLUMES[BOSSES[index]]
    EXTRA[volume] = (
        gs.scalar(N_('Captures to win'), 5 if index == 5 else 3, 1, 10, volume.file,
                  captures, '040002a20224050000a2', about=N_('Number of successful captures in the Pig Bag.')),
        gs.scalar(N_('Rush speed'), 12288, 1024, 24576, volume.file, rush, '020006240224801f033c',
                  about=N_('Starting speed of the straight rush attack.')),
        gs.scalar(N_('Rush frames'), 40, 1, 150, volume.file, rush + 0x14C, '060082920324400083a6',
                  about=N_('Rush duration in frames. Contact can end the rush early.')),
    )
EXTRA[VOLUMES['Flying Spiker']] = (
    gs.Field(N_('Detection frames'), 60, 1, 300, 'A08.BIN',
             ((0x2F82C, 0, '060002920324070000a2'), (0x2F8F4, 0, '060002a20224400002a6'))),
    gs.scalar(N_('Fast vertical speed'), 6144, 4096, 16000, 'A08.BIN', 0x2F964, '02004014022400100224'),
)
EXTRA[VOLUMES['Crab']] = (
    gs.scalar(N_('Idle delay (frames)'), 30, 1, 300, 'A08.BIN', 0x2D000, '040007240224ebd70408'),
    gs.scalar(N_('Patrol timer (frames)'), 150, 1, 600, 'A08.BIN', 0x2D060, '070002920324400003a6'),
)
# A06 chase states 8012FE60 and 80130468 change +44 by equal
# and opposite steps. The return towards the linked actor is separate.
EXTRA[VOLUMES['Koma Pig · Forest']] = (
    gs.Field(N_('Chase acceleration'), 56, 1, 512, 'A06.BIN',
             ((0x27000, 0, '000000004224440022a6'), (0x276FC, 0, '000000004224440022a6'))),
    gs.Field(N_('Chase braking'), 56, 1, 512, 'A06.BIN',
             ((0x2702C, 0, '000000004224440022a6'), (0x27924, 0, '031502006324440023a6')), scale=-1),
    gs.scalar(N_('Return acceleration'), 384, 1, 1024, 'A06.BIN', 0x27C94, '000000004224440002a6'),
)
EXTRA[VOLUMES['Ghost Guard']] = (
    gs.scalar(N_('Entrance speed'), 3072, 256, 6144, 'A06.BIN', 0x28E9C, '400002a60224440002a6'),
    gs.scalar(N_('Idle delay (frames)'), 60, 1, 300, 'A06.BIN', 0x29108, '060043920224400042a6'),
    gs.scalar(N_('Movement speed'), 6144, 512, 12288, 'A06.BIN', 0x29120, '060043a2022453c90408'),
)
# 80133644 adds +50 to +4A each frame, then caps downward velocity at 0x4800.
EXTRA[VOLUMES['Banshee']] = (
    gs.scalar(N_('Initial fall speed'), 5632, 1, 16000, 'A06.BIN', 0x2A6FC, '2120000202244a0002a6'),
    gs.scalar(N_('Fall acceleration'), 1408, 1, 4096, 'A06.BIN', 0x2A704, '4a0002a60224500002a6'),
)
EXTRA[VOLUMES['Kujara · Summit']] = (
    gs.scalar(N_('Spin jump power'), 8192, 1024, 12288, 'A05.BIN', 0x1C07C, '08006010022479940408', scale=-1),
    gs.scalar(N_('Animation 9 delay (frames)'), 90, 1, 300, 'A05.BIN', 0x1CFC8, '060002a2022410df010c'),
)
EXTRA[VOLUMES['Giant Ice Pig']] = (
    gs.scalar(N_('Initial scale · 1'), 4608, 2048, 8192, 'A04.BIN', 0x29624, '77c9040802240afa4290'),
    gs.scalar(N_('Initial scale · 2'), 4608, 2048, 8192, 'A04.BIN', 0x2963C, '000e02240224b80002a6'),
    gs.scalar(N_('Frozen scale'), 3584, 2048, 8192, 'A04.BIN', 0x29648, '050060120224b80002a6'),
)
EXTRA.update({VOLUMES[name]: fields for name, fields in behaviour.FIELDS.items()})


def fields_for(volume):
    """Expose each independent literal once, in all the initialization paths."""
    fields = []
    first = volume.sites[0] if volume.sites else ()
    for index, offset in enumerate(first):
        if offset is None or first.index(offset) != index:
            continue
        names = [name for name, pos in zip(COLUMNS, first) if pos == offset]
        if volume.kind == 'birds' and index == 0:
            names = [N_('Radius and upper reach')]
        fields.append(gs.Field(' / '.join(names), volume.defaults[index], 1, 2048, volume.file,
                               tuple((row[index], 0, '') for row in volume.sites)))
    return tuple(fields) + EXTRA.get(volume, ())


def read_volume(volume, files):
    build = game_build.identify_bytes(files[gs.MAIN])
    if not game_build.layout_name(files[gs.MAIN]) or build.demo:
        raise ValueError('Unrecognized character layout.')
    data = files[volume.file]
    for row in volume.sites:
        at = [gs.here(build, volume.file, n) if n is not None else None for n in row]
        start = at[0]
        if any(n is not None and (n < 4 or n + 4 > len(data) or n-start != raw-row[0])
               for n, raw in zip(at, row)):
            raise ValueError('Invalid character field location.')
        if volume.kind == 'code':
            # Verify the literal actually feeds the corresponding sh to the actor.
            bases = set()
            for i, site in enumerate(at):
                word = struct.unpack_from('<I', data, site)[0]
                reg = (word >> 16) & 31
                if word >> 21 != 0x120 or not reg:
                    raise ValueError('Unexpected contact initializer.')
                for pos in range(site + 4, min(site + 68, len(data)-3), 4):
                    store = struct.unpack_from('<I', data, pos)[0]
                    if store >> 26 == 41 and store & 0x1fffff == reg << 16 | (128 + i * 2):
                        bases.add(store >> 21 & 31)
                        break
                    if store >> 16 == word >> 16:
                        raise ValueError('Contact register reused.')
                else:
                    raise ValueError('Contact store not found.')
            if len(bases) != 1:
                raise ValueError('Inconsistent contact stores.')
        else:
            guard = {
                'armadillo': (8, '6000c0006000c000'),
                'swimming': (6, '46008c00c80078005a009600'),
                'birds': (8, '2138a0001800bfaf000011a2'),
            }[volume.kind]
            pos, expected = start + guard[0], bytes.fromhex(guard[1])
            if data[pos:pos+len(expected)] != expected or (
                volume.kind == 'birds' and (data[start+2:start+4], data[start+6:start+8]) != (b'\x05$', b'\x06$')
            ):
                raise ValueError('Unrecognized contact table.')
    return gs.read(fields_for(volume), files)


def patch_volume(volume, files, values):
    read_volume(volume, files)
    changed = gs.patch(fields_for(volume), files, values)
    if read_volume(volume, files | changed) != list(values):
        raise ValueError('Contact field verification failed.')
    return changed
