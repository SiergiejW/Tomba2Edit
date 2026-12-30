import struct
import unittest
from pathlib import Path

from game.builds import game_build
from game.levels import area_settings, clone_environment, minigame_levels
from game.objects import warps
from game.playtest import gameplay_settings as gs
from game.playtest.level_run import LevelRun

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


@unittest.skipUnless((ROOT / 'BIN/A0K.BIN').exists(), 'Local US retail required')
class GameplayTests(unittest.TestCase):
    def setUp(self):
        self.files = {name: (ROOT / 'BIN' / name).read_bytes() for name in (gs.MINE, gs.SUMMIT, gs.HARVEST)}
        self.files[gs.MAIN] = (ROOT / gs.MAIN).read_bytes()
        self.build = game_build.use(str(ROOT / gs.MAIN))

    def test_roundtrip(self):
        for fields in (gs.MOVEMENT, gs.TROLLEY, gs.KUJARA, gs.BERRY):
            defaults = [f.default for f in fields]
            self.assertEqual(gs.read(fields, self.files), defaults)
            self.assertEqual(gs.patch(fields, self.files, defaults), {})
            for bound in ('low', 'high'):
                values = [getattr(f, bound) for f in fields]
                edited = self.files | gs.patch(fields, self.files, values)
                self.assertEqual(gs.read(fields, edited), values)
                self.assertEqual(edited | gs.patch(fields, edited, defaults), self.files)

    def test_every_setting_is_explained(self):
        for fields in (gs.MOVEMENT, gs.TROLLEY, gs.KUJARA, gs.KUJARA_LEVELS, gs.BERRY, gs.BERRY_STAGES):
            self.assertEqual([f.name for f in fields if not f.about], [])

    def test_values_per_level(self):
        for shared, fields in ((gs.KUJARA, gs.KUJARA_LEVELS), (gs.BERRY, gs.BERRY_STAGES)):
            self.assertIs(gs.available(shared, self.files[gs.MAIN]), fields)
            defaults = [f.default for f in fields]
            self.assertEqual(gs.read(fields, self.files), defaults)
            self.assertEqual(gs.patch(fields, self.files, defaults), {})
            for values in (
                [f.low for f in fields],
                [f.high for f in fields],
                [f.low + n % (f.high - f.low + 1) for n, f in enumerate(fields)],
            ):
                edited = self.files | gs.patch(fields, self.files, values)
                self.assertEqual(gs.read(fields, edited), values)
                again = edited | gs.patch(fields, edited, defaults)
                self.assertEqual(gs.read(fields, again), defaults)

    def test_levels_keep_an_earlier_shared_edit(self):
        edited = self.files | gs.patch(gs.KUJARA, self.files, [45 * gs.FPS, 5])
        rows = minigame_levels.read_washing(edited[gs.SUMMIT], self.build)
        self.assertEqual([row[0] for row in rows], [45 * gs.FPS] * 10)
        self.assertEqual([row[1] for row in rows], [0, *range(6, 15)])
        edited = self.files | gs.patch(gs.BERRY, self.files, [30 * gs.FPS, 100, 200])
        self.assertEqual(
            minigame_levels.read_berry_times(edited[gs.HARVEST], self.build), (30 * gs.FPS, 30 * gs.FPS)
        )

    def _holes(self, overlay, level, hole, frames=260):
        """The hole's place, open flag and wait over `frames` runs of the game's own routine."""
        from psx.cpu import CPU

        actor, part, main = 0x80180000, 0x80181000, self.files[gs.MAIN]
        cpu, here = CPU(), game_build.here
        cpu.mem.load(self.build.exe_base, main[0x800:])
        cpu.mem.load(self.build.overlay_base, overlay)
        cpu.hooks[here(0x80051B04)] = cpu.hooks[here(0x80074590)] = lambda _cpu: 0  # model swap, sound
        for at, size, value in (
            (here(0x800BF9CA), 1, level),
            (here(0x800BF858), 4, 2700),
            (actor + 3, 1, hole),
            (actor + 200, 4, part),
        ):
            cpu.mem.write(at, size, value)
        seen = []
        for _ in range(frames):
            cpu.call(here(0x8012D0C8, 'A05'), (actor,), sp=0x801FF000)
            seen.append(
                (cpu.mem.read(actor + 0x30, 4), cpu.mem.read(actor + 0x5E, 1), cpu.mem.read(actor + 0x4A, 2))
            )
        return seen

    def test_washing_code_runs_like_the_game(self):
        original = self.files[gs.SUMMIT]
        rows = minigame_levels.read_washing(original, self.build)
        # Only the first level's time differs, so the holes must move as they always did.
        same = minigame_levels.patch_washing(original, [(91 * gs.FPS, *rows[0][1:]), *rows[1:]], self.build)
        for level, hole in ((0, 2), (1, 0), (1, 2), (3, 5), (5, 3), (9, 1), (9, 4)):
            self.assertEqual(
                self._holes(same, level, hole), self._holes(original, level, hole), (level, hole)
            )
        self.assertGreater(len(set(self._holes(original, 9, 1))), 20)
        faster = minigame_levels.patch_washing(
            original, [(90 * gs.FPS, n + 1, 1, 1, n + 1) for n in range(10)], self.build
        )
        self.assertEqual(
            [self._holes(faster, n, 0, 1)[0][2] for n in range(10)], [(n + 1) * 384 for n in range(10)]
        )

    def test_refuse_changed_minigame_code(self):
        for name, address, fields in (
            (gs.SUMMIT, 0x8012D124, gs.KUJARA_LEVELS),
            (gs.HARVEST, 0x80111E70, gs.BERRY_STAGES),
        ):
            offset = game_build.overlay_offset(name.split('.')[0], address)
            broken = bytearray(self.files[name])
            broken[offset] ^= 1
            with self.assertRaises(ValueError):
                gs.read(fields, self.files | {name: bytes(broken)})

    def test_refuse_mismatched_caps_and_modified_code(self):
        for offset in (0x52F8, 0x530A):
            broken = bytearray(self.files[gs.MINE])
            broken[gs.here(self.build, gs.MINE, offset)] ^= 1
            with self.assertRaises(ValueError):
                gs.read(gs.TROLLEY, self.files | {gs.MINE: broken})

    def test_all_main_areas_and_versions(self):
        main = self.files[gs.MAIN]
        donor = (ROOT / 'BIN/A08.BIN').read_bytes()
        for area in range(9):
            original = (ROOT / f'BIN/A0{area}.BIN').read_bytes()
            main, overlay = clone_environment.edit(
                main, original, 1, 2, donor, area=area, tracks=(1, 2, 3), mask=2
            )
            self.assertEqual(clone_environment.settings(overlay, area), ((1, 2, 3), 2, 2))
            self.assertEqual(bool(area_settings.arrivals(main, area)), area != 3)

    def test_test_run_is_scoped_to_one_arrival(self):
        original = self.files[gs.MAIN]
        files = {gs.MAIN: original}
        LevelRun(2, 0, 1, False, (10600, -2000, 3400)).patch(
            files, lambda patch: (ROOT / patch.relative).read_bytes()
        )
        base = self.build.exe_base - 2048
        offset = struct.unpack_from('<I', original, warps.POINTERS - base + 8)[0] - base
        self.assertEqual(
            files[gs.MAIN],
            original[:offset] + struct.pack('<hhh', 10600, -2000, 3400) + original[offset + 6 :],
        )
        self.assertIn('GAME.BIN', files)
        self.assertIn('DEMO.BIN', files)
