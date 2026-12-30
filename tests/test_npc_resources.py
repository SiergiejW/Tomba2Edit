import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from game.characters import npc_resources as R
from game.objects import pickup_edit
from game.characters.npc_catalogue import SequenceGraph, SequenceRecord


def fixture():
    step = 0x80120000
    graph = SequenceGraph((step,), (SequenceRecord(step, struct.pack('<4H', 0, 0, 0, 0x8001)),))
    return SimpleNamespace(
        name='Example NPC',
        chunk=4,
        handler=0x80121978,
        parts=1,
        model_data=b'model',
        animation_data=b'poses',
        bones_data=struct.pack('<4h', -1, 0, 0, 0),
        sequences=graph,
        scale=(4096, 4096, 4096),
        transform=0x800518FC,
        box=(80, 160, 128, 224),
    )


class NpcRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.build = patch.object(R.game_build, 'current', return_value=SimpleNamespace(name='us-retail'))
        self.build.start()
        self.addCleanup(self.build.stop)

    def test_registration_relocates_native_data_and_survives_script_allocation(self):
        recipe = fixture()
        old = bytes(pickup_edit.EVENT_START - R.BASE)
        registered, model = R.register_recipe(old, recipe, 32, 33)
        self.assertEqual(R.registered_models(registered), [model])
        self.assertEqual((model.file_id, model.anim_file, model.parts), (32, 33, 1))
        self.assertEqual(registered[model.layout - R.BASE : model.layout - R.BASE + 8], recipe.bones_data)
        pointer = struct.unpack_from('<I', registered, model.anim_table - R.BASE)[0]
        self.assertEqual(pointer, model.anim_table + 4)
        self.assertEqual(
            registered[pointer - R.BASE : pointer - R.BASE + 8], recipe.sequences.records[0].data
        )
        # A later event page must allocate after the complete registration,
        # including the zero tail of its native skeleton and sequence data.
        from game.events import event_script

        next_page = event_script._allocate(registered, 24, None, 0, None)
        self.assertGreaterEqual(next_page, R.BASE + len(registered))
        again, same = R.register_recipe(registered, recipe, 32, 33)
        self.assertEqual((again, same), (registered, model))

    def test_corrupt_registration_refuses_to_become_a_model(self):
        registered, _model = R.register_recipe(bytes(pickup_edit.EVENT_START - R.BASE), fixture(), 32, 33)
        corrupt = bytearray(registered)
        corrupt[-1] = 0
        with self.assertRaisesRegex(R.NpcResourceError, 'boundaries'):
            R.registered_models(corrupt)

    def test_extension_capacity_checked_before_mutation(self):
        old = bytearray(pickup_edit.WINDOW_END - R.BASE)
        old[-1] = 1
        expected = bytes(old)
        with self.assertRaisesRegex(ValueError, 'full'):
            R.register_recipe(old, fixture(), 32, 33)
        self.assertEqual(bytes(old), expected)

    def test_commit_checks_all_inputs_before_writing(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / 'a', Path(td) / 'b'
            a.write_bytes(b'old a')
            b.write_bytes(b'changed b')
            prepared = R.PreparedImport({a: b'new a', b: b'new b'}, {a: b'old a', b: b'old b'}, None, '')
            with self.assertRaisesRegex(R.NpcResourceError, 'changed'):
                R.commit(prepared)
            self.assertEqual(a.read_bytes(), b'old a')
            self.assertEqual(b.read_bytes(), b'changed b')

    def test_commit_rolls_back_already_replaced_files(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / 'a', Path(td) / 'b'
            originals = {a: b'old a', b: b'old b'}
            for p, data in originals.items():
                p.write_bytes(data)
            prepared = R.PreparedImport({a: b'new a', b: b'new b'}, originals, None, '')
            replace = R.os.replace

            def fail_second(source, target):
                if Path(target) == b:
                    raise OSError('second file failed')
                return replace(source, target)

            with patch.object(R.os, 'replace', side_effect=fail_second):
                with self.assertRaisesRegex(OSError, 'second file'):
                    R.commit(prepared)
            for p, data in originals.items():
                self.assertEqual(p.read_bytes(), data)
            self.assertEqual(sorted(p.name for p in Path(td).iterdir()), ['a', 'b'])


GAME = Path(__file__).resolve().parents[1] / 'tomba2'
EXE, DAT, IDX, IMG, A00, A01 = (
    GAME / p
    for p in ('MAIN.EXE', 'CD/TOMBA2.DAT', 'CD/TOMBA2.IDX', 'CD/TOMBA2.IMG', 'BIN/A00.BIN', 'BIN/A01.BIN')
)


@unittest.skipUnless(all(p.is_file() for p in (EXE, DAT, IDX, IMG, A00, A01)), 'Local US retail required')
class DestinationSpaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from formats.archive import repacker
        from game.characters import npc_catalogue
        from psx import vram_map

        repacker.debug_print = lambda *a, **k: None
        R.game_build.use(str(EXE))
        cls.shards = vram_map.chunk_shards(IDX, IMG)
        cls.recipes = sorted(
            npc_catalogue.catalogue(EXE, A00, DAT, IDX, 4),
            key=lambda r: len(r.model_data) + len(r.animation_data),
        )

    def foreign(self, source, target):
        """The smallest character of the town whose art the other area does not have."""
        from game.levels import texture_migrate as T

        return next(
            r
            for r in self.recipes
            if list(map(len, T.already_there(r.model_data, source, target)))
            != list(map(len, T.survey(r.model_data)))
        )

    def loaded(self, idx, img, chunk):
        from psx import vram_map
        from psx.vram_viewer import decode_vram_bytes

        def one(n):
            start, end = struct.unpack_from('<II', idx, n * 2048)
            return decode_vram_bytes(img[start:end]) if end > start else None

        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / 'a', Path(td) / 'b'
            a.write_bytes(idx)
            b.write_bytes(img)
            return bytes(vram_map.loaded_vram(vram_map.chunk_shards(a, b), one, chunk))

    def test_resident_chunks_are_the_ones_no_area_writes_over(self):
        from psx import vram_map as V

        areas = V.claims_of(self.shards, [c for c in self.shards if c > 3])
        for chunk in self.shards:
            if chunk < 4:
                mine = V.claims_of(self.shards, (chunk,))
                self.assertEqual(chunk in V.ALWAYS_RESIDENT, not (mine & areas).any())
                self.assertIn(int((mine & areas).sum()), (0, int(mine.sum())))

    def test_free_space_keeps_off_what_the_game_writes_itself(self):
        from psx import vram_map as V

        for chunk in (4, 5, 8, 9, 12, 27, 30):
            free = V.free_for(self.shards, (chunk,))
            self.assertTrue(free.any())
            self.assertFalse(
                (
                    free
                    & (V.display_map() | V.runtime_map((chunk,)) | V.claims_of(self.shards, (0, 1, chunk)))
                ).any()
            )
        self.assertTrue((V.runtime_map((4,)) == V.runtime_map((26,))).all())
        self.assertFalse(V.free_for(self.shards, (4,))[256, 944:960].any())

    def test_art_loaded_once_at_boot_keeps_off_every_later_chunk(self):
        from psx import vram_map as V

        later = V.claims_of(self.shards, [c for c in self.shards if c > 1])
        self.assertTrue((V.free_for(self.shards, (4,)) & later).any())
        for chunk in V.ALWAYS_RESIDENT:
            free = V.free_for(self.shards, (4,), into=chunk)
            self.assertTrue(free.any())
            self.assertFalse((free & later).any())
        self.assertTrue((V.free_for(self.shards, (4,), into=4) == V.free_for(self.shards, (4,))).all())

    def test_import_needs_only_the_games_files_and_serves_the_purified_area_too(self):
        from formats.archive import repacker
        from game.levels import texture_migrate

        source = self.loaded(IDX.read_bytes(), IMG.read_bytes(), 4)
        recipe = self.foreign(source, self.loaded(IDX.read_bytes(), IMG.read_bytes(), 5))
        got = R.prepare_import(EXE, A01, DAT, IDX, IMG, 5, recipe)
        self.assertEqual(got.chunks, (5, 27))
        self.assertIn('Copied', got.report)
        dat, idx, img = (got.files[p] for p in (DAT, IDX, IMG))
        chunks = repacker.parse_idx_bytes(idx)
        for chunk in got.chunks:
            files = dict(R._entry_bytes(dat, chunks[chunk]))
            model = files[got.model.file_id][: len(recipe.model_data)]
            self.assertEqual(files[got.model.anim_file][: len(recipe.animation_data)], recipe.animation_data)
            _n, bad = texture_migrate.verify(recipe.model_data, model, source, self.loaded(idx, img, chunk))
            self.assertFalse(bad)
        with tempfile.TemporaryDirectory() as td:
            again = {p: Path(td) / p.name for p in got.files}
            for p, data in got.files.items():
                again[p].write_bytes(data)
            second = R.prepare_import(EXE, *(again[p] for p in (A01, DAT, IDX, IMG)), 5, recipe)
            self.assertEqual(second.files, second.originals)

    def test_smaller_textures_only_when_whole_ones_do_not_fit(self):
        from game.levels import texture_migrate as T

        recipe = self.recipes[-1]
        source = self.loaded(IDX.read_bytes(), IMG.read_bytes(), 4)
        whole, vram = T.shrunk(recipe.model_data, source, 16)
        self.assertFalse(T.verify(recipe.model_data, whole, source, vram)[1])

        def cells(blob):
            return sum(
                w * h
                for page in T.survey(blob)[0]
                for box, _p in T.clusters(blob, page)
                for _x, _y, w, h in [T.source_rect(page, box)]
            )

        half, _vram = T.shrunk(recipe.model_data, source, 8)
        self.assertLess(cells(half), cells(whole) * 0.4)


if __name__ == '__main__':
    unittest.main()
