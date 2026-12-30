"""How the enemies behave: sight range, speed, shooting and pauses.

Every value is a constant in the enemy's own code. Offsets refer to US retail overlay files; the
hex string next to each one is the code around it, checked before anything is read or written.
"""

import struct
from dataclasses import dataclass

from game.builds import game_build
from game.playtest import gameplay_settings as gs
from gui.i18n import N_

NOTICE = N_('How close Tomba has to be for it to notice him.')
STUNNED = N_('How long it lies stunned before it gets up again.')


def _same(value):
    return value


def _negative(value):
    return -value


def _double(value):
    return value * 2


def _square(value):
    return value * value


def _square_high(value):
    return value * value >> 16


def _square_low(value):
    return value * value


@dataclass(frozen=True)
class Derived(gs.Field):
    """A value the code holds in another form, such as a squared distance or a pair of opposite
    speeds. Each site is (offset, formula, guard)."""

    def _sites(self, build):
        return [(gs.here(build, self.file, offset), formula, guard) for offset, formula, guard in self.sites]

    def read(self, files, build=game_build.US):
        data = files[self.file]
        sites = self._sites(build)
        for offset, _, guard in sites:
            self.check(data, offset, guard, build)
        found = [struct.unpack_from('<H', data, offset)[0] for offset, _, _ in sites]
        for value in range(self.low, self.high + 1):
            if all(formula(value) & 0xFFFF == raw for (_, formula, _), raw in zip(sites, found, strict=True)):
                return value
        raise ValueError(f'Unsupported value for {self.name}.')

    def write(self, data, value, build):
        for offset, formula, _ in self._sites(build):
            struct.pack_into('<H', data, offset, formula(value) & 0xFFFF)


# Regular enemies have no hit counter: one capture or one throw beats them.
FIELDS = {
    'Toradako': (
        Derived(
            N_('Sight range'),
            1500,
            1000,
            4000,
            'A05.BIN',
            (
                (0x12e0c, _square_high, '18004200023c____4234'),
                (0x12e10, _square_low, '____023c423412180000'),
            ),
            about=NOTICE,
        ),
        Derived(
            N_('Shooting range'),
            960,
            600,
            4000,
            'A05.BIN',
            (
                (0x12e34, _square_high, '03004010023c0800e003'),
                (0x12e40, _square_low, '0100022442342a104300'),
            ),
            about=N_('Tomba has to be this close, and about level with it, to be shot at.'),
        ),
        gs.Field(N_('Shots in a row · close'), 3, 1, 20, 'A05.BIN', ((0x125c4, 0, '0700023c0224420002a6'),)),
        gs.Field(N_('Shots in a row · middle distance'), 2, 1, 20, 'A05.BIN', ((0x125e8, 0, '____02240224420002a6'),)),
        gs.Field(N_('Shots in a row · far'), 1, 1, 20, 'A05.BIN', ((0x125e4, 0, '060040140224____0224'),)),
        gs.Field(
            N_('Frames between shots'),
            16,
            1,
            120,
            'A05.BIN',
            (
                (0x12748, 0, '020062140224____0224'),
                (0x1297c, 0, '020062140224____0224'),
            ),
        ),
        gs.Field(
            N_('Frames between shots · close'),
            8,
            1,
            120,
            'A05.BIN',
            (
                (0x1274c, 0, '____02240224506e0408'),
                (0x12980, 0, '____02240224400002a6'),
            ),
        ),
        gs.Field(
            N_('Pause between attacks (frames)'),
            60,
            1,
            600,
            'A05.BIN',
            (
                (0x123fc, 0, '060022920324400023a6'),
                (0x12a20, 0, '060002a20224030000a2'),
            ),
        ),
        gs.Field(
            N_('Stunned (frames)'),
            100,
            1,
            900,
            'A05.BIN',
            (
                (0x13630, 0, '060003920224400002a6'),
            ),
            about=STUNNED,
        ),
    ),
    'Capper': (
        gs.Field(
            N_('Sight range'),
            2000,
            1000,
            4000,
            'A01.BIN',
            (
                (0x17d94, 1, 'ffff4430822c05004010'),
                (0x17eb8, 1, 'ffff4430822c05004010'),
                (0x18520, 1, 'ffff4430822c05004010'),
                (0x18934, 1, 'ffff4430822c05004010'),
            ),
            about=NOTICE,
        ),
        gs.Field(
            N_('Inhaling range'),
            1000,
            100,
            4000,
            'A01.BIN',
            (
                (0x17dac, 1, '03004014822c58830408'),
                (0x17ed0, 1, '03004014822ca1830408'),
                (0x18538, 1, '03004014822c3b850408'),
                (0x1894c, 1, '03004014822c40860408'),
            ),
        ),
        gs.Field(
            N_('Warning before inhaling (frames)'),
            30,
            1,
            300,
            'A01.BIN',
            (
                (0x18d88, 0, '060022920324030020a2'),
            ),
        ),
        gs.Field(N_('Inhaling time (frames)'), 60, 1, 900, 'A01.BIN', ((0x18e88, 0, '47000012032406002292'),)),
        gs.Field(
            N_('Speed'),
            2048,
            256,
            12288,
            'A01.BIN',
            (
                (0x2e29c, 0, '02030405____________'),
                (0x2e2a0, 0, '____________18000000'),
            ),
        ),
        gs.Field(N_('Walking speed after a hit'), 4864, 256, 12288, 'A01.BIN', ((0x2e29e, 0, '0405____________1800'),)),
        gs.Field(N_('Chase speed after a hit'), 8192, 256, 12288, 'A01.BIN', ((0x2e2a2, 0, '________180000000100'),)),
    ),
    'Armadillo': (
        Derived(
            N_('Sight range'),
            800,
            500,
            4000,
            'A04.BIN',
            (
                (0x2c348, _same, '050040146224ffff4230'),
                (0x2c350, _double, 'ffff4230422c0800e003'),
            ),
            about=NOTICE,
        ),
        Derived(
            N_('Rolling speed'),
            12800,
            2048,
            24576,
            'A04.BIN',
            (
                (0x2b680, _same, '____02240224440002a6'),
                (0x2b67c, _negative, '020040140224____0224'),
            ),
        ),
        gs.Field(N_('Rest after rolling (frames)'), 120, 1, 900, 'A04.BIN', ((0x2b9cc, 0, '000002a20224420002a6'),)),
        gs.Field(
            N_('Stunned (frames)'),
            100,
            1,
            900,
            'A04.BIN',
            (
                (0x2bc58, 0, '060002920324440000a6'),
            ),
            about=STUNNED,
        ),
    ),
    'Kokka Bird · Red / Blue': (
        Derived(
            N_('Sight range (steps of 256 units)'),
            5,
            1,
            20,
            'A04.BIN',
            (
                (0x259ec, _square, '6c0002a6023c2a105100'),
            ),
            about=NOTICE,
        ),
        Derived(
            N_('Flying speed'),
            3072,
            512,
            12288,
            'A04.BIN',
            (
                (0x246e8, _same, '____02240224440002a6'),
                (0x246e4, _negative, '020040140224____0224'),
            ),
        ),
        gs.Field(N_('Pause after flying (frames)'), 30, 1, 600, 'A04.BIN', ((0x247dc, 0, '060082900324400083a4'),)),
    ),
    'Pink Sea Anemone': (
        Derived(
            N_('Shooting range'),
            640,
            100,
            4000,
            'A01.BIN',
            (
                (0x14c68, _square_high, '18004200023c____4234'),
                (0x14c6c, _square_low, '____023c423412180000'),
            ),
            about=N_('Tomba has to be this close to be shot at.'),
        ),
        gs.Field(N_('Shooting time · short (frames)'), 60, 1, 900, 'A01.BIN', ((0x13a54, 0, '0500401402240b006228'),)),
        gs.Field(
            N_('Shooting time · medium (frames)'), 90, 1, 900, 'A01.BIN', ((0x13a60, 0, '020040140224____0224'),)
        ),
        gs.Field(N_('Shooting time · long (frames)'), 150, 1, 900, 'A01.BIN', ((0x13a64, 0, '____02240224400022a6'),)),
        gs.Field(N_('Frames between shots'), 4, 1, 120, 'A01.BIN', ((0x13be4, 0, '5e0062a00224420022a6'),)),
        gs.Field(
            N_('Pause between attacks (frames)'),
            90,
            1,
            900,
            'A01.BIN',
            (
                (0x13c9c, 0, '06002392422401006324'),
            ),
            about=N_('The time it spent shooting is added to this.'),
        ),
    ),
    'Blue Sea Anemone': (
        Derived(
            N_('Sight range'),
            640,
            100,
            4000,
            'A04.BIN',
            (
                (0x1fdc0, _square_high, '18004200043c____8434'),
                (0x1fdc4, _square_low, '____043c843412180000'),
            ),
            about=NOTICE,
        ),
    ),
    'Rock Crab': (
        gs.Field(N_('Time on its back (frames)'), 150, 1, 900, 'A06.BIN', ((0x24b60, 0, '010006240224400082a4'),)),
    ),
    'Flying Paon': (
        gs.Field(N_('Walking speed'), 3072, 512, 12288, 'A07.BIN', ((0x1d0b0, 0, '4c0022a602246f2d040c'),)),
    ),
    'Koma Pig · Town': (
        gs.Field(
            N_('Sight range'),
            1600,
            1100,
            4000,
            'A00.BIN',
            (
                (0x37aa0, 1, '031c0200622803004014'),
                (0x399a0, 1, '031c0200622803004014'),
                (0x39a88, 1, '031c0200622803004014'),
                (0x3abc8, 1, '031c0200622803004014'),
                (0x3c4ec, 1, '031c0200622803004014'),
                (0x3d0c8, 1, '031c0200622803004014'),
            ),
            about=NOTICE,
        ),
        gs.Field(
            N_('Charge speed'),
            7680,
            1024,
            24576,
            'A00.BIN',
            (
                (0x3b248, 0, 'a50a050c062400140200'),
                (0x3b500, 0, 'a50a050c062400140200'),
            ),
        ),
    ),
    'Koma Pig · Mine': (
        gs.Field(N_('Sight range'), 1600, 900, 4000, 'A01.BIN', ((0xe588, 1, '21204000822803004014'),), about=NOTICE),
        gs.Field(N_('Flying speed'), 112, 16, 640, 'A01.BIN', ((0xe390, 0, '4e004386022423104300'),)),
        gs.Field(N_('Fire breath (frames)'), 180, 1, 900, 'A01.BIN', ((0xed88, 0, '420043a60224420042a6'),)),
    ),
    'Koma Pig · Ranch': (
        gs.Field(
            N_('Sight range'),
            1600,
            1100,
            4000,
            'A04.BIN',
            (
                (0x1bd00, 1, '031c0200622803004014'),
                (0x1bdc4, 1, '031c0200622803004014'),
                (0x1d224, 1, '031c0200622803004014'),
                (0x1e978, 1, '031c0200622803004014'),
            ),
            about=NOTICE,
        ),
        gs.Field(N_('Walking speed'), 2048, 256, 12288, 'A04.BIN', ((0x1d120, 0, '0b00401002243800028e'),)),
        gs.Field(N_('Charge speed'), 7680, 1024, 24576, 'A04.BIN', ((0x1ec4c, 0, 'c699040c0624569f0408'),)),
    ),
    'Koma Pig · Water Temple': (
        gs.Field(N_('Sight range'), 1500, 1000, 4000, 'A08.BIN', ((0x2b9f8, 1, '031c02006228e6ff4010'),), about=NOTICE),
        gs.Field(N_('Swimming speed'), 3072, 512, 12288, 'A08.BIN', ((0x29eac, 0, '060006240224becb0408'),)),
        gs.Field(N_('Charge speed'), 7680, 1024, 24576, 'A08.BIN', ((0x2a548, 0, '7e00401c0224440002a6'),)),
        gs.Field(N_('Charge time (frames)'), 50, 1, 600, 'A08.BIN', ((0x2a554, 0, '06000292032477cd0408'),)),
        gs.Field(
            N_('Stunned (frames)'),
            100,
            1,
            900,
            'A08.BIN',
            (
                (0x2b1c0, 0, 'bf0002a20224400002a6'),
            ),
            about=STUNNED,
        ),
    ),
}
