import struct
import unittest
from pathlib import Path

from game.builds import game_build
from game.playtest import level_run, test_state, skip_intro

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


class RegionalTests(unittest.TestCase):
    def test_disc_versions(self):
        for build in level_run.SERIALS:
            with self.subTest(build=build):
                counts = {a: len(level_run.versions_for(a, build)) for a in range(-1, 22)}
                if build.endswith('-demo'):
                    self.assertEqual([a for a in counts if counts[a]], [-1, 0])
                    self.assertEqual(sum(counts.values()), 2)
                else:
                    self.assertEqual(sum(counts.values()), 38)
        self.assertFalse(level_run.versions_for(0, 'unknown'))

    def test_ranch_manual_spawn(self):
        from gui.level.playtest.playtest import custom_start
        from types import SimpleNamespace

        point = (19968, -9406, 4735)
        scene = SimpleNamespace(
            area_index=4, planes=[SimpleNamespace(index=43)], _scld_project=lambda entry, pos: (point, -9277)
        )
        entries = [(7, *point, 44, ''), (1, 0, 0, 0, 1, '')]
        self.assertEqual(custom_start(scene, entries, point, None), (1, point, 44, None))
        with self.assertRaises(ValueError):
            custom_start(scene, entries, (0, 0, 0), None)


@unittest.skipUnless((ROOT / 'BIN/SOP.BIN').exists(), 'Local US retail required')
class TestRuns(unittest.TestCase):
    def setUp(self):
        game_build.use(str(ROOT / 'MAIN.EXE'))
        self.main = (ROOT / 'MAIN.EXE').read_bytes()

    def build(self, area, version=0, state=None, arrival=0):
        files = {'MAIN.EXE': self.main}
        level_run.LevelRun(area, arrival, version, False, state=state).patch(
            files, lambda patch: (ROOT / patch.relative).read_bytes()
        )
        return files

    def test_retail_versions(self):
        count = 0
        for area in range(-1, 22):
            for version in level_run.versions_for(area):
                with self.subTest(area=area, version=version):
                    files = self.build(area, version)
                    self.assertEqual(self.main, files['MAIN.EXE'])
                    self.assertNotIn('SOP.BIN', files)
                    if area == -1:
                        self.assertFalse(skip_intro.GAME.is_applied(files['GAME.BIN']))
                    count += 1
        self.assertEqual(count, 38)
        for area in (3, 9, 15, 20, 21, 22):
            with self.assertRaises(ValueError):
                self.build(area, 2)

    def test_a_skipped_boss_intro_starts_the_fight(self):
        for number, area in enumerate(level_run.BOSSES):
            bag = level_run.FIRST_BAG + number
            state = test_state.State({0: 1, 10: 1, 5: 1, bag: 1})
            built = {}
            for skip, items in ((True, {0: 1, 10: 1, 5: 1}), (False, state.items)):
                files = {'MAIN.EXE': self.main}
                level_run.LevelRun(area, 0, 0, False, state=state, skip_boss_intro=skip).patch(
                    files, lambda patch: (ROOT / patch.relative).read_bytes()
                )
                self.assertEqual(files['SOP.BIN'], self.build(area, state=test_state.State(items))['SOP.BIN'])
                built[skip] = files['GAME.BIN']
            store = struct.pack('<II', 0x24090000 | 1 << number, 0xA1090000 | level_run.FIGHTS_STARTED)
            self.assertIn(store, built[True])
            self.assertNotIn(store, built[False])
            self.assertIn(bag, state.items)
        self.build(6)  # other levels have no such option

    def test_special_entrances(self):
        for area in range(9, 21):
            entries = level_run.arrivals_for(self.main, area)
            self.assertTrue(entries)
            self.build(area, arrival=len(entries) - 1)
            with self.assertRaises(ValueError):
                self.build(area, arrival=len(entries))

    def test_room_handoff_for_native_selection(self):
        rows = level_run.arrivals_for(self.main, 6)
        row = next(r for r in rows if r[4] & 0x800)
        files = self.build(6, arrival=row[0])
        self.assertIn('SOP.BIN', files)
        self.assertEqual(files['MAIN.EXE'], self.main)
        self.assertEqual(files['GAME.BIN'][0x2618 + 116 : 0x2618 + 120], bytes((1, 32, 0, 0)))

    def test_state_only_changes_test_loaders(self):
        state = test_state.State()
        state.complete(test_state.catalogue(str(ROOT / 'MAIN.EXE'), unused=False))
        self.assertEqual((len(state.items), len(state.events)), (166, 138))
        files = self.build(2, 1, state)
        self.assertEqual(self.main, files['MAIN.EXE'])
        intro = (ROOT / 'BIN/SOP.BIN').read_bytes()
        self.assertEqual(len(intro), len(files['SOP.BIN']))
        self.assertNotEqual(intro, files['SOP.BIN'])
        self.assertNotIn('SOP.BIN', self.build(-1, state=state))
        state.fresh(items=False)
        self.assertEqual(len(state.items), 166)
        self.assertFalse(state.events)
        state.fresh()
        self.assertEqual(self.build(2, state=state), self.build(2))

    def test_invalid_state(self):
        for state in (
            test_state.State({92: 100}),
            test_state.State(events={139}),
            test_state.State(status=255),
        ):
            with self.assertRaises(ValueError):
                self.build(2, state=state)

    def test_donglin_crystal_avoids_scripted_entry(self):
        point = (9088, -5862, 9973)
        rows = level_run.arrivals_for(self.main, 6)
        self.assertEqual(level_run.outdoor_arrival(rows, 6, point, 14), 17)
        for index in (0, 17):
            files = {'MAIN.EXE': self.main}
            level_run.LevelRun(6, index, 1, False, point, plane=14).patch(
                files, lambda patch: (ROOT / patch.relative).read_bytes()
            )
            after = level_run.arrivals_for(files['MAIN.EXE'], 6)
            self.assertEqual(after[17][1:4], point)
            self.assertEqual(after[17][4], rows[17][4])
            self.assertEqual(after[:17], rows[:17])
            self.assertEqual(files['GAME.BIN'], self.build(6, 1, arrival=17)['GAME.BIN'])

    def test_uncursed_ranch_magic_wings(self):
        from gui.level.playtest.playtest import object_start, collision_plane
        from types import SimpleNamespace

        point = (19968, -9406, 4735)
        rows = level_run.arrivals_for(self.main, 4)
        scene = SimpleNamespace(
            area_index=4,
            planes=[SimpleNamespace(index=43)],
            can_rotate_pickup=lambda record: False,
            _scld_project=lambda entry, pos: (point, -9277),
        )
        obj = SimpleNamespace(game_position=point, pickup=SimpleNamespace(plane=44))
        self.assertEqual(object_start(scene, obj, rows), (1, point, 44))
        self.assertEqual(collision_plane(scene, point), 44)
        self.assertIsNone(collision_plane(scene, rows[0][1:4]))
        files = {'MAIN.EXE': self.main}
        level_run.LevelRun(4, 7, 1, False, point, plane=44).patch(
            files, lambda patch: (ROOT / patch.relative).read_bytes()
        )
        after = level_run.arrivals_for(files['MAIN.EXE'], 4)
        self.assertEqual(after[0], rows[0])
        self.assertEqual(after[7], rows[7])
        self.assertEqual(after[1][1:5], (*point, 44))
        self.assertEqual(files['GAME.BIN'], self.build(4, 1, arrival=1)['GAME.BIN'])

    def test_outdoor_spawn_skips_interior_and_keeps_facing(self):
        rows = level_run.arrivals_for(self.main, 6)
        self.assertNotEqual(level_run.outdoor_arrival(rows, 6, rows[6][1:4]), 6)
        files = {'MAIN.EXE': self.main}
        level_run.LevelRun(6, 17, 1, False, (9088, -5862, 9973), plane=15).patch(
            files, lambda patch: (ROOT / patch.relative).read_bytes()
        )
        self.assertEqual(level_run.arrivals_for(files['MAIN.EXE'], 6)[17][4], (rows[17][4] & ~127) | 15)

    def test_interior_without_an_existing_arrival_uses_native_flags(self):
        import struct
        from psx.cpu import CPU

        point = (9629, -4868, 8328)
        run = level_run.LevelRun(6, 0, 1, False, point, interior=0, interior_flags=0x83)
        files = {'MAIN.EXE': self.main}
        run.patch(files, lambda patch: (ROOT / patch.relative).read_bytes())
        record = level_run.arrivals_for(files['MAIN.EXE'], 6)[17]
        self.assertEqual(record[1:4], point)
        self.assertEqual(record[4], 0x883)
        cpu = CPU()
        base = struct.unpack_from('<I', self.main, 24)[0]
        cpu.mem.load(base, files['MAIN.EXE'][0x800:])
        cpu.mem.write(0x800BF870, 1, 6)
        cpu.mem.write(0x800BF871, 1, 17)
        cpu.hooks[0x80048D3C] = lambda c: 0
        cpu.call(0x800783DC, (), sp=0x801FF000)
        self.assertEqual(cpu.mem.read(0x800BF816, 1), 1)
        self.assertEqual(cpu.mem.read(0x800BF817, 1), 0)
        self.assertEqual(cpu.mem.read(0x800E7E80 + 0x2A, 1), 3)
        # A temporary test arrival never modifies the project's source bytes.
        self.assertEqual(self.main, (ROOT / 'MAIN.EXE').read_bytes())
