"""Geometry interchange regressions: binary identity, isolation and rejection."""

import dataclasses
from pathlib import Path
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from formats.blender import obj_exchange as exchange
from formats.models.smst_edit import bodies_of, rebuild
from formats.level_geometry.mdat import parse_mdat, exportMDAT
from formats.models.smst_parser import set_pending_source
from psx import gpu_packet


def triangle(x=0, z=0):
    raw = bytearray(36)
    raw[3], raw[7] = 0x34, 0x80
    raw[0:3] = b'\x03\x04\x05'  # Unused nibbles must survive an unchanged face.
    gpu_packet.write_vertices(raw, 0, 'tri', [(x, 0, z), (x + 90, 0, z), (x, 80, z + 60)])
    gpu_packet.write_uvs(raw, 0, 'tri', [(0, 0), (255, 0), (0, 255)])
    gpu_packet.write_colors(raw, 0, 'tri', [(15, 0, 9), (4, 8, 12), (0, 15, 1)])
    return bytes(raw)


def bank():
    bodies = []
    for i in range(3):
        bodies.append(struct.pack('<HH', 1, 0) + bytes([i + 1]) * 12 + triangle(i * 100) + b'KEEP')
    return rebuild(b'', bodies)


def mdat():
    out = bytearray(struct.pack('<HH', 5, 5) + struct.pack('<25H', *([0xFFFF] * 25)) + b'\x91\x27')
    for cell in (6, 7, 11, 12):
        struct.pack_into('<H', out, 4 + cell * 2, len(out) // 4)
        out += struct.pack('<HH', 1, 0) + triangle(cell % 5 * 640 + 250, cell // 5 * 640 + 250)
    return bytes(out) + b'TAIL'


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'mesh.obj'

    def test_smst_identity_keeps_unknown_header_and_tail(self):
        original = bank()
        exchange.export_obj(self.path, original, 'SMST', 1)
        result = exchange.import_obj(self.path, original, 'SMST', 1)
        self.assertTrue(result.unchanged)
        self.assertEqual(original, result.data)

    def test_face_and_corner_reordering_is_lossless(self):
        original = mdat()
        faces = [r.face for r in exchange.records(original, 'MDAT')]
        faces = [
            dataclasses.replace(
                f,
                vertices=f.vertices[1:] + f.vertices[:1],
                uvs=f.uvs[1:] + f.uvs[:1],
                colors=f.colors[1:] + f.colors[:1],
            )
            for f in faces[::-1]
        ]
        exchange.write_obj(self.path, faces)
        self.assertEqual(original, exchange.import_obj(self.path, original, 'MDAT').data)

    def test_optional_missing_colors_keep_unchanged_packets(self):
        original = bank()
        face = exchange.records(original, 'SMST', 1)[0].face
        exchange.write_obj(self.path, [dataclasses.replace(face, colors=(None,) * 3)])
        self.assertEqual(original, exchange.import_obj(self.path, original, 'SMST', 1).data)

    def test_changed_vertices_touch_only_selected_body(self):
        original = bank()
        f = exchange.records(original, 'SMST', 1)[0].face
        changed = dataclasses.replace(f, vertices=tuple((x + 20, y, z) for x, y, z in f.vertices))
        exchange.write_obj(self.path, [changed])
        result = exchange.import_obj(self.path, original, 'SMST', 1)
        before, after = bodies_of(original), bodies_of(result.data)
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[2], after[2])
        self.assertNotEqual(before[1], after[1])
        self.assertEqual(before[1][:16], after[1][:16])
        self.assertEqual(before[1][-4:], after[1][-4:])

    def test_new_topology_and_budget(self):
        original = bank()
        f = exchange.records(original, 'SMST', 1)[0].face
        other = dataclasses.replace(f, vertices=tuple((x + 20, y, z) for x, y, z in f.vertices))
        exchange.write_obj(self.path, [f, other])
        with self.assertRaisesRegex(exchange.ExchangeError, 'extra bytes'):
            exchange.import_obj(self.path, original, 'SMST', 1)
        result = exchange.import_obj(self.path, original, 'SMST', 1, max_growth=36)
        self.assertEqual(len(result.data), len(original) + 36)
        self.assertEqual(bodies_of(original)[2], bodies_of(result.data)[2])

    def test_sector_padding_is_owned_only_by_the_edited_part(self):
        original = bank()
        f = exchange.records(original, 'SMST', 1)[0].face
        exchange.write_obj(self.path, [f, f])
        result = exchange.import_obj(self.path, original, 'SMST', 1, max_growth=2048, growth_alignment=2048)
        self.assertEqual(len(result.data) - len(original), 2048)
        before, after = bodies_of(original), bodies_of(result.data)
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[2], after[2])
        self.assertEqual(len(after[1]) - len(before[1]), 2048)

    def test_mdat_replacement_rebins_and_preserves_tail(self):
        original = mdat()
        f = exchange.records(original, 'MDAT')[0].face
        changed = dataclasses.replace(f, vertices=tuple((x + 640, y, z) for x, y, z in f.vertices))
        exchange.write_obj(self.path, [changed])
        result = exchange.import_obj(self.path, original, 'MDAT')
        model = parse_mdat(result.data)
        self.assertEqual(len(model['polygons']), 1)
        self.assertEqual(model['entries'][0]['cell'], 7)
        self.assertIn(b'TAIL', result.data)
        self.assertEqual(len(result.data), len(original))

    def test_staged_mdat_visible_to_other_readers(self):
        original = mdat()
        set_pending_source(lambda address: original if address == 1234 else None)
        self.addCleanup(set_pending_source, None)
        parsed = exportMDAT(1234, 'does-not-exist')
        self.assertEqual(parsed['address'], 1234)
        self.assertEqual(parsed['entries'][0]['address'], 1234 + 56)

    def test_shrink_then_regrow_uses_existing_allocation(self):
        for original, kind, part, faces in [
            (bank(), 'SMST', 1, []),
            (mdat(), 'MDAT', None, [exchange.records(mdat(), 'MDAT')[0].face]),
        ]:
            with self.subTest(kind=kind):
                library = exchange.records(original, kind, part)
                exchange.write_obj(self.path, faces)
                small = exchange.import_obj(self.path, original, kind, part).data
                exchange.export_obj(self.path, original, kind, part)
                restored = exchange.import_obj(
                    self.path, small, kind, part, material_library=library, cell_size=640
                ).data
                self.assertEqual(restored, original)

    def test_malformed_inputs_rejected(self):
        bad = ['v nan 0 0', 'v 328 0 0', 'v 0 0 0\nf 0 0 0', 'v 0 0 0\nf 1 1 1 1 1', 'vt 1.1 0']
        for text in bad:
            with self.subTest(text=text):
                self.path.write_text(text)
                with self.assertRaises(exchange.ExchangeError):
                    exchange.read_obj(self.path)

    def test_foreign_material_rejected(self):
        original = bank()
        f = exchange.records(original, 'SMST', 1)[0].face
        exchange.write_obj(self.path, [dataclasses.replace(f, material='UninstalledTexture')])
        with self.assertRaisesRegex(exchange.ExchangeError, 'Unknown material'):
            exchange.import_obj(self.path, original, 'SMST', 1)

    def test_cell_holds_at_most_255_of_each(self):
        original = mdat()
        f = exchange.records(original, 'MDAT')[0].face
        exchange.write_obj(self.path, [f] * 256)
        with self.assertRaisesRegex(exchange.ExchangeError, 'at most 255'):
            exchange.import_obj(self.path, original, 'MDAT', max_growth=100000)

    def test_denser_scenery_is_reported_not_refused(self):
        original = mdat()
        faces = [r.face for r in exchange.records(original, 'MDAT')]
        exchange.write_obj(self.path, faces * 250)
        result = exchange.import_obj(self.path, original, 'MDAT', max_growth=100000)
        self.assertEqual(result.triangles, 1000)
        self.assertIn('Denser than the original', result.warning)
        self.assertIn(result.warning, result.note)
        # Every cell still holds its original packet, so none is new.
        self.assertEqual(result.new_cells, ())

    def test_cells_the_level_never_had_are_reported_for_the_drwb(self):
        from formats.level_drawmaps.drwb_parser import reveal

        original = mdat()
        f = exchange.records(original, 'MDAT')[0].face
        moved = dataclasses.replace(f, vertices=tuple((x + 1280, y, z) for x, y, z in f.vertices))
        exchange.write_obj(self.path, [f, moved])
        result = exchange.import_obj(self.path, original, 'MDAT', max_growth=100000)
        self.assertEqual(result.new_cells, ((3, 1),))
        mask = bytearray(52 * 52)
        mask[3 * 52 + 1] = 0x01
        mask[1 * 52 + 1] = 0x21
        opened = reveal(bytes(mask), result.new_cells)
        self.assertEqual(opened[3 * 52 + 1], 0xF1)
        self.assertEqual(opened[1 * 52 + 1], 0x21)

    def test_wider_camera_density_window(self):
        original = bytearray(struct.pack('<HH', 10, 10) + struct.pack('<100H', *([0xFFFF] * 100)))
        for cell in (0, 8):
            struct.pack_into('<H', original, 4 + cell * 2, len(original) // 4)
            original += struct.pack('<HH', 800, 0) + triangle((cell % 10) * 640 + 40, 40) * 800
        # No 7-cell window sees both piles; a wider view can see both.
        self.assertEqual(exchange._packet_pressure(bytes(original), 'MDAT', None), 64000)

    def test_repeated_smst_part_cannot_claim_the_whole_frame(self):
        original = bank()
        f = exchange.records(original, 'SMST', 1)[0].face
        exchange.write_obj(self.path, [f] * 110)
        with self.assertRaisesRegex(exchange.ExchangeError, 'density limit'):
            exchange.import_obj(self.path, original, 'SMST', 1, max_growth=100000)

    def test_texture_allocations_keep_loadimage_word_aligned(self):
        from game.levels.texture_migrate import source_rect
        from formats.textures.img_writer import add_shards, IMGWriteError

        for box in [(0, 0, 27, 44), (4, 0, 255, 34), (100, 3, 100, 3)]:
            x, y, w, h = source_rect(5, box)
            self.assertEqual((w * h) % 2, 0)
            self.assertGreaterEqual(x, 5 * 64)
            self.assertLessEqual(x + w, 6 * 64)
            self.assertLessEqual((x - 5 * 64) * 4, box[0])
            self.assertGreaterEqual((x + w - 5 * 64) * 4 - 1, box[2])
        with self.assertRaisesRegex(IMGWriteError, '32-bit aligned'):
            add_shards(bytes(2048), [(600, 440, 15, 35, bytes(15 * 35 * 2))])

    def test_area_budget_includes_other_edits_and_reuses_sector_slack(self):
        from gui.main_window.files import FileEditsMixin

        idx = bytearray(5 * 2048)
        struct.pack_into('<II', idx, 4 * 2048 + 8, 0x38000, 0xA5800)
        Path(self.temp.name, 'TOMBA2.IDX').write_bytes(idx)
        entry = {'kind': 'sdat', 'area': 4, 'key': (4, 15), 'size': 37576}
        fake = SimpleNamespace(
            _entry_of=lambda item: entry,
            dat_file=str(Path(self.temp.name, 'TOMBA2.DAT')),
            pending_file_edits={},
            _pages_of=lambda e: [e['area']],
            _native_chunk=lambda page: page,
        )
        budget = lambda: FileEditsMixin._geometry_growth_budget(fake, None)
        with patch(
            'game.builds.game_build.current', return_value=SimpleNamespace(demo=False, area_base=0x8018A000)
        ):
            self.assertEqual(budget(), 22528)
            fake.pending_file_edits[(4, 4)] = {
                'area': 4,
                'key': (4, 4),
                'size': 141496,
                'data': bytes(160752),
            }
            self.assertEqual(budget(), 2048)
            fake.pending_file_edits[(4, 15)] = dict(entry, data=bytes(37672))
            self.assertEqual(budget(), 1952)
            entry['area'] = 0x0C  # the Water Temple's rooms are not in its level data
            self.assertEqual(budget(), 0)

    def test_native_blender_roundtrip_retail_targets(self):
        # Run native_roundtrip.py with Blender first. No copyrighted test data
        # is checked into the repository; these assertions use local fixtures.
        root = Path(__file__).resolve().parents[1]
        dat = root / 'tomba2/CD/TOMBA2.DAT'
        if not dat.exists():
            self.skipTest('Local US retail disc unavailable')
        data = dat.read_bytes()
        for kind, at, size, part in [('MDAT', 0x53724, 0x228B8, None), ('SMST', 0x90418, 0x92C8, 61)]:
            obj = root / 'work/blender_geometry' / f'{kind}_blender.obj'
            if not obj.exists():
                self.skipTest('Run the native Blender smoke export first')
            blob = data[at : at + size]
            result = exchange.import_obj(obj, blob, kind, part)
            self.assertEqual(blob, result.data)


if __name__ == '__main__':
    unittest.main()
