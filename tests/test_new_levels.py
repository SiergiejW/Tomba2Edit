import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from game.builds import game_build
from game.levels import bare_level, level_files, new_levels
from game.objects import pickup_edit, placement, warps
from psx.cpu import CPU

GAME = Path(__file__).resolve().parents[1] / 'tomba2'
LBA = {'IDX': 0x1000, 'DAT': 0x100000, 'IMG': 0x200000}


@unittest.skipUnless(
    (GAME / 'MAIN.EXE').exists() and (GAME / 'BIN/A00.BIN').exists(), 'Local US retail required'
)
class NewLevelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archives = [(GAME / f'CD/TOMBA2.{x}').read_bytes() for x in ('DAT', 'IDX', 'IMG')]
        game_build.use(str(GAME / 'MAIN.EXE'))
        cls.exe = (GAME / 'MAIN.EXE').read_bytes()
        cls.overlays = {
            name: (GAME / 'BIN' / name).read_bytes()
            for name in map(new_levels.overlay_name, range(placement.AREA_COUNT))
        }

    def add(self, source, name='Mine', arrivals=(), bare=False, always=True, onto=None, stopped=False, texts=True):
        dat, idx, img, exe = (
            (onto[x] for x in ('TOMBA2.DAT', 'TOMBA2.IDX', 'TOMBA2.IMG', 'MAIN.EXE'))
            if onto
            else (*self.archives, self.exe)
        )
        return new_levels.add(
            dat, idx, img, exe, self.overlays, source, name, arrivals, bare, always, stopped, texts
        )

    def drop(self, files, chunk):
        return new_levels.remove(
            *(files[x] for x in ('TOMBA2.DAT', 'TOMBA2.IDX', 'TOMBA2.IMG', 'MAIN.EXE')), chunk
        )

    def overlay(self, files, chunk):
        return new_levels.stored_overlay(files['TOMBA2.DAT'], files['TOMBA2.IDX'], chunk)

    def folder(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / 'CD').mkdir()
        for name, data in files.items():
            (root / ('' if name == 'MAIN.EXE' else 'CD') / name).write_bytes(data)
        return root

    def test_add_and_remove_leave_the_others_alone(self):
        one = self.add(13, 'First', (0,))
        both = self.add(5, 'Second', bare=True, onto=one)
        self.assertEqual(
            [(n, level.name, level.source) for n, level in new_levels.levels(both['MAIN.EXE']).items()],
            [(48, 'First', 13), (49, 'Second', 5)],
        )
        left = self.drop(both, 48)
        self.assertEqual(
            [(n, level.name) for n, level in new_levels.levels(left['MAIN.EXE']).items()], [(48, 'Second')]
        )
        self.assertEqual(self.overlay(left, 48), self.overlay(both, 49))
        none = self.drop(left, 48)
        self.assertEqual(
            [none['TOMBA2.' + x] == y for x, y in zip(('DAT', 'IDX', 'IMG'), self.archives)], [True] * 3
        )
        self.assertEqual(new_levels.levels(none['MAIN.EXE']), {})

    def test_only_added_levels_can_be_removed(self):
        with self.assertRaises(ValueError):
            self.drop(self.add(13), 13)

    def test_a_copy_of_a_copy_is_as_large_as_the_copy(self):
        one = self.add(13)
        two = self.add(48, 'Again', onto=one)
        self.assertEqual(new_levels.levels(two['MAIN.EXE'])[49].source, 13)
        self.assertEqual(self.overlay(two, 49)[:0x40000], self.overlay(one, 48)[:0x40000])
        self.assertEqual(
            len(two['TOMBA2.DAT']) - len(one['TOMBA2.DAT']), len(one['TOMBA2.DAT']) - len(self.archives[0])
        )

    def test_an_entrance_opens_one_level(self):
        one = self.add(13, 'First', (0,))
        with self.assertRaises(ValueError):
            self.add(13, 'Second', (0, 1), onto=one)
        both = self.add(13, 'Second', (1,), onto=one)
        run = new_levels.levels(new_levels.for_test(both['MAIN.EXE'], 48, 1))  # a test run takes it over
        self.assertIn(1, run[48].arrivals)
        self.assertNotIn(1, run[49].arrivals)
        renamed = new_levels.change(both['MAIN.EXE'], 48, name='Zażółć')
        self.assertEqual(new_levels.levels(renamed)[48].name, 'Zażółć')

    def test_what_cannot_be_copied(self):
        for source, bare in ((0, False), (3, False), (26, False), (29, False), (25, True)):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.add(source, bare=bare)

    def test_a_full_copy_keeps_the_objects_and_a_bare_one_only_doors(self):
        for source in (5, 6, 13, 27):
            area = source - 4 if source < 26 else source - 26
            original = placement.records(self.overlays[new_levels.overlay_name(area)])
            full = new_levels.placements(self.overlay(self.add(source), 48))
            bare = new_levels.placements(self.overlay(self.add(source, bare=True), 48))
            with self.subTest(source=source):
                self.assertGreater(len(full), 5)
                self.assertLessEqual(len(full), len(original))
                self.assertLess(len(bare), len(full))
                self.assertEqual(
                    {r.kind for r in bare}, {5: {12, 23}, 6: {12}, 13: {9, 12}, 27: {12, 23}}[source]
                )

    def test_a_bare_level_has_every_door_and_nobody_in_it(self):
        for source, doors in ((4, 6), (8, 7), (9, 11), (30, 7)):
            area = source - 4 if source < 26 else source - 26
            overlay = self.overlay(self.add(source, bare=True), 48)
            with self.subTest(source=source):
                self.assertEqual(len(new_levels.placements(overlay)), doors)
                lists = bare_level.scene_lists(overlay, area).values()
                self.assertGreater(max(scene for scene, _rows in lists), 0)
                self.assertFalse(
                    [row for _scene, rows in lists for row in rows if row[1] == bare_level.NPC_POOL]
                )
        self.assertEqual(
            [
                row[2]
                for scene, rows in bare_level.scene_lists(overlay, 4).values()
                if not scene
                for row in rows
                if row[1] == 4
            ],
            [73, 68],
        )  # the lift back and the temple door
        for area in range(placement.AREA_COUNT):
            original = self.overlays[new_levels.overlay_name(area)]
            if area not in (3, 21):
                self.assertIn(
                    0, {scene for scene, _rows in bare_level.scene_lists(original, area).values()}, area
                )

    def test_empty_texts_keep_their_numbers(self):
        from formats.text import txtd, txtd_edit

        for source in (5, 9, 13):
            whole, empty = (self.add(source, bare=True, texts=texts) for texts in (True, False))
            self.assertEqual(len(whole['TOMBA2.DAT']), len(empty['TOMBA2.DAT']))
            self.assertEqual(whole['TOMBA2.IDX'], empty['TOMBA2.IDX'])
            start = new_levels.chunk_bytes(whole['TOMBA2.IDX'], 48)
            geometry = whole['TOMBA2.DAT'][start[2] : start[3]]
            at = start[2] + new_levels._file_span(geometry, whole['TOMBA2.IDX'], 48, 13)[0]
            read = []
            for files in (whole, empty):
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / 'DAT'
                    path.write_bytes(files['TOMBA2.DAT'])
                    read.append(txtd.preview(str(path), at, verbose=False)['entries'])
                    original = new_levels.chunk_bytes(files['TOMBA2.IDX'], source)
                    self.assertEqual(  # the template keeps its own
                        files['TOMBA2.DAT'][original[2] : original[3]], self.archives[0][original[2] : original[3]]
                    )
            old, new = read
            self.assertEqual([g['entry_amount'] for g in old], [g['entry_amount'] for g in new])
            self.assertEqual([e['text'] for e in old[0]['entries']], [e['text'] for e in new[0]['entries']])
            texts = {e['text'] for g in new[1:] for e in g['entries'] if not txtd_edit.is_end(e)}
            self.assertEqual(texts, {'{$END}\n\n{$FF}'})

    def test_a_text_added_to_an_empty_level_is_saved(self):
        from formats.archive import repacker
        from formats.text import txtd, txtd_edit, txtd_packer

        files, line = self.add(5, bare=True, texts=False), 'Hello! ' * 2400 + '{$END}\n\n{$FF}'
        with tempfile.TemporaryDirectory() as folder:
            paths = [str(Path(folder) / name) for name in ('DAT', 'IDX', 'DAT2', 'IDX2')]
            for path, name in zip(paths, ('TOMBA2.DAT', 'TOMBA2.IDX')):
                Path(path).write_bytes(files[name])

            def where(idx, dat):
                start = new_levels.chunk_bytes(idx, 48)
                return start[2] + new_levels._file_span(dat[start[2] : start[3]], idx, 48, 13)[0]

            data = txtd.preview(paths[0], where(files['TOMBA2.IDX'], files['TOMBA2.DAT']), verbose=False)
            number = txtd_edit.add_entry(data, 1)
            data['entries'][1]['entries'][number]['text'] = line
            page = files['TOMBA2.IDX'][48 * 2048 :]
            (count,) = struct.unpack_from('<I', page, 16)
            slot = next(n for n in range(count) if page[20 + 4 * n + 3] == 13)
            edit = {'area': 48, 'file_idx': slot, 'data': txtd_packer.pack_txtd(data)}
            repacker.repack_files(paths[0], paths[1], [edit], paths[2], paths[3])
            dat, idx = (Path(path).read_bytes() for path in paths[2:])
            self.assertGreater(len(dat), len(files['TOMBA2.DAT']))
            again = txtd.preview(paths[2], where(idx, dat), verbose=False)
            self.assertEqual(again['entries'][1]['entries'][number]['text'], line)
            made = new_levels.stored_overlay(dat, idx, 48)
            self.assertEqual(made[: len(self.overlay(files, 48))], self.overlay(files, 48))

    def test_the_bare_ranch_has_no_poles(self):
        from formats.level_drawmaps import drwa_parser as drwa

        for source in (8, 30):
            files = [self.add(source, bare=bare) for bare in (False, True)]
            parts = []
            for made in files:
                at = 48 * 0x800
                (count,) = struct.unpack_from('<I', made['TOMBA2.IDX'], at + 16)
                rows = [
                    (v >> 24, v & 0xFFFFFF)
                    for v in struct.unpack_from(f'<{count}I', made['TOMBA2.IDX'], at + 20)
                ]
                start = next(where for number, where in rows if number == 8)
                end = min(where for _n, where in rows if where > start)
                low = new_levels.repacker._idx_chunks_from_bytes(made['TOMBA2.IDX'], len(made['TOMBA2.DAT']))[
                    48
                ]['dat_start']
                parts.append(made['TOMBA2.DAT'][low + start : low + end])
            full, bare = parts
            with self.subTest(source=source):
                self.assertEqual(len(full), len(bare))
                self.assertNotEqual(full, bare)
                self.assertEqual(bare_level.without_poles(full), bare)
                self.assertEqual(bare_level.without_poles(bare), bare)

    def test_edits_go_to_the_level_and_not_to_the_shared_program(self):
        root = self.folder(self.add(13))
        files = level_files.LevelFiles(str(root / 'CD/TOMBA2.DAT'))
        self.addCleanup(files.close)
        self.assertIsNone(files.overlay(13))
        path = files.overlay(48)
        self.assertEqual(Path(path).name, 'A09.BIN')
        self.assertEqual(files.edits(), [])
        view = level_files.exe_for(str(root / 'MAIN.EXE'), path)
        self.assertNotEqual(view, str(root / 'MAIN.EXE'))
        self.assertEqual(
            level_files.exe_for(str(root / 'MAIN.EXE'), str(GAME / 'BIN/A09.BIN')), str(root / 'MAIN.EXE')
        )
        shared, overlay = (root / 'MAIN.EXE').read_bytes(), Path(path).read_bytes()
        edited = bytearray(new_levels.view(shared, overlay))
        address = min(new_levels.words(overlay))
        at = new_levels._at(address)
        edited[at : at + 4] = struct.pack('<I', 0x80123456)
        main, own = new_levels.split(bytes(edited), shared, overlay)
        self.assertEqual(main, shared)
        self.assertEqual(new_levels.words(own)[address], 0x80123456)

    def test_pickups_in_a_level_that_had_none(self):
        root = self.folder(self.add(13, bare=True))
        files = level_files.LevelFiles(str(root / 'CD/TOMBA2.DAT'))
        self.addCleanup(files.close)
        path = files.overlay(48)
        exe = level_files.exe_for(str(root / 'MAIN.EXE'), path)
        records = []
        for category in ('crystal', 'chest', 'apple'):
            records.append(
                pickup_edit.new_pickup(
                    category, records, exe, [path], position=(100, 0, 100), overlay_path=path, area=9
                )
            )
        before = Path(path).read_bytes()
        overlay, main, _done = pickup_edit.stage_pickups(before, Path(exe).read_bytes(), records)
        self.assertEqual(new_levels.words(overlay), new_levels.words(before))  # the settings block survives
        found = [r for table in new_levels.pickups(overlay, main) for r in table]
        self.assertEqual(sorted((r.x, r.z, r.bit) for r in found), sorted((r.x, r.z, r.bit) for r in records))

    def test_the_games_loader(self):
        files = self.add(6, 'Water', (5,))
        cpu, reads = self.machine(files)
        made = self.overlay(files, 48)
        own = new_levels.words(made)
        page = lambda: reads[0][1] // 0x800
        self.load(cpu, reads, 2, 5)
        self.assertEqual(page(), 48)
        self.assertEqual(cpu.mem.bytes(new_levels.BASE, len(made)), made)
        self.assertTrue(all(cpu.mem.read(at, 4) == word for at, word in own.items()))
        self.load(cpu, reads, 2, 1)  # a warp within the level stays in it
        self.assertEqual(page(), 48)
        self.load(cpu, reads, 1, 0)
        self.assertEqual(page(), 5)
        self.assertTrue(
            all(
                cpu.mem.read(at, 4) == struct.unpack_from('<I', files['MAIN.EXE'], new_levels._at(at))[0]
                for at in own
            )
        )
        self.load(cpu, reads, 2, 1)
        self.assertEqual(page(), 6)

    def test_time_stands_still_only_in_a_level_made_so(self):
        files = self.add(28, 'Still', (5,), stopped=True)  # area 2's purified page
        (level,) = new_levels.levels(files['MAIN.EXE']).values()
        self.assertTrue(level.stopped and level.always)
        cpu, reads = self.machine(files)
        flag = game_build.here(new_levels.TIME)
        time = lambda: cpu.mem.read(flag, 1)
        self.load(cpu, reads, 2, 5)
        self.assertEqual((reads[0][1] // 0x800, time()), (level.chunk, new_levels.STOPPED))
        self.load(cpu, reads, 2, 1)  # still inside
        self.assertEqual(time(), new_levels.STOPPED)
        self.load(cpu, reads, 1, 0)
        self.assertEqual(time(), 0)
        cpu.mem.write(flag, 1, 1)  # the story's own stopped time stays
        for area, arrival in ((2, 5), (1, 0)):
            self.load(cpu, reads, area, arrival)
            self.assertEqual(time(), 1)

    def test_no_instruction_uses_a_value_still_loading(self):
        from game.characters import new_npc
        from game.objects import warp_posts

        at = new_npc.BASE + new_npc.BLOCKS_AT
        for start, code in (
            (new_levels.CODE, new_levels._loader()[0]),
            (at, warp_posts._stub(at)),
            (at, warp_posts._stub(at, True)),
        ):
            words = struct.unpack(f'<{len(code) // 4}I', code)
            for n, word in enumerate(words):
                if not 0x20 <= word >> 26 <= 0x26:
                    continue
                target, after = word >> 16 & 31, [n + 1]
                before = words[n - 1] if n else 0
                if before >> 26 in (1, 4, 5, 6, 7):  # in a branch's delay slot
                    after.append(n + ((before & 0xFFFF) ^ 0x8000) - 0x8000)
                elif before >> 26 in (2, 3) or before >> 26 == 0 and before & 63 in (8, 9):
                    after = []
                for m in after:
                    then = words[m]
                    op = then >> 26
                    reads = {then >> 21 & 31} if op not in (2, 3, 15) else set()
                    if op in (0, 4, 5) or op >= 0x28:
                        reads.add(then >> 16 & 31)
                    self.assertNotIn(target, reads - {0}, (hex(start + 4 * n), hex(start + 4 * m)))

    def machine(self, files):
        cpu, reads = CPU(), []
        cpu.mem.load(0x80010000, files['MAIN.EXE'][0x800:])
        for kind, at in (('IDX', 0x800BE0F0), ('IMG', 0x800BE0F8), ('DAT', 0x800BE100)):
            cpu.mem.write(game_build.here(at), 4, LBA[kind])
        cpu.mem.write(0x1F800138, 4, 0x801FE000)

        def read(state):
            to, sector, size = state.r[4:7]
            kind = max((k for k in LBA if LBA[k] <= sector), key=LBA.get)
            at = (sector - LBA[kind]) * 2048
            if kind != 'IMG':
                cpu.mem.load(to, files['TOMBA2.' + kind][at : at + size])
            reads.append((kind, at))
            return 0

        cpu.hooks[game_build.here(0x8001DC40)] = read
        for address in (game_build.here(0x80044E84), game_build.here(0x80051FB4), *new_levels.FLUSH):
            cpu.hooks[address] = lambda state: 0
        return cpu, reads

    def load(self, cpu, reads, area, arrival):
        reads.clear()
        cpu.mem.write(game_build.here(0x800BF870), 1, area)
        cpu.mem.write(game_build.here(0x800BF871), 1, arrival)
        cpu.mem.write(game_build.here(0x800BFE56), 2, 0)
        cpu.mem.write(0x801FE000 + 109, 1, 2)
        cpu.mem.write(0x801FE000 + 110, 1, area)
        cpu.mem.load(new_levels.BASE, self.overlays[new_levels.overlay_name(area)])
        cpu.call(new_levels.CODE, (), sp=0x801FFF00)

    def test_a_file_that_cannot_be_replaced_puts_the_others_back(self):
        from gui.level.placing import new_level
        from gui.main_window import project

        root = self.folder({'A.DAT': b'old a', 'B.DAT': b'old b'}) / 'CD'
        where = {name: root / name for name in ('A.DAT', 'B.DAT')}
        before, real = {name: path.read_bytes() for name, path in where.items()}, project._replace

        def replace(source, destination):
            if Path(source).read_bytes() == b'new b':
                raise PermissionError('in use')
            return real(source, destination)

        with patch.object(project, '_replace', replace), self.assertRaises(OSError):
            new_level._swap(where, before, {'A.DAT': b'new a', 'B.DAT': b'new b'})
        self.assertEqual({name: path.read_bytes() for name, path in where.items()}, before)
        self.assertEqual(sorted(p.name for p in root.iterdir()), ['A.DAT', 'B.DAT'])
        new_level._swap(where, before, {'A.DAT': b'new a', 'B.DAT': b'new b'})
        self.assertEqual(where['B.DAT'].read_bytes(), b'new b')

    def test_exits_of_every_area_can_be_listed(self):
        for area in range(placement.AREA_COUNT):
            with self.subTest(area=area):
                warps.listed_exits(self.exe, self.overlays[new_levels.overlay_name(area)], area)


if __name__ == '__main__':
    unittest.main()
