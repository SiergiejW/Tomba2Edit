"""Self-service placement, texture preparation and cancellation regressions."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import replace

from PyQt6.QtWidgets import QApplication, QDialog
from formats.blender.obj_exchange import Face, ExchangeError, read_obj, records, export_obj, import_faces
from formats.blender.obj_placement import place, fit, bounds, subdivide
from formats.blender.obj_textures import source_packets
from gui.dialogs.geometry_import_dialog import GeometryImportDialog
from test_obj_exchange import bank


class PlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'model.obj'
        self.path.write_text('o MyCube\nv -160 70 -329\nv 40 70 -329\nv 40 270 -129\nf 1 2 3\n')

    def test_raw_load_and_named_error(self):
        with self.assertRaisesRegex(ExchangeError, 'MyCube'):
            read_obj(self.path)
        faces = read_obj(self.path, scale=1, raw_positions=True)
        self.assertEqual(faces[0].vertices[0], (-160, 70, -329))
        target = [r.face for r in records(bank(), 'SMST', 1)]
        scale, offset = fit(faces, target)
        lo, hi = bounds(place(faces, scale, offset=offset))
        self.assertTrue(all(-32768 <= v <= 32767 for v in lo + hi))

    def test_split_preserves_bounds_and_material(self):
        face = Face(
            ((0, 0, 0), (3000, 0, 0), (3000, 0, 3000), (0, 0, 3000)),
            ((0, 0), (255, 0), (255, 255), (0, 255)),
            ((9, 9, 9),) * 4,
            'paint',
            'Floor',
        )
        result = subdivide([face], 1280)
        self.assertEqual(bounds(result), bounds([face]))
        self.assertGreater(len(result), 1)
        self.assertTrue(all(f.object == 'Floor' and f.material == 'paint' for f in result))
        for f in result:
            lo, hi = bounds([f])
            self.assertLessEqual(max(hi[0] - lo[0], hi[2] - lo[2]), 1280)

    def test_dialog_original_identity_and_cancel(self):
        original = bank()
        export_obj(self.path, original, 'SMST', 1)
        called = []

        def prepare(faces, *_):
            called.append(True)
            return import_faces(faces, original, 'SMST', 1)

        dialog = GeometryImportDialog(
            self.path, [r.face for r in records(original, 'SMST', 1)], 'SMST', 1, prepare
        )
        dialog.reject()
        self.assertFalse(called)
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.prepared.data, original)

    def test_plain_colour_and_image(self):
        self.path.write_text(
            'mtllib model.mtl\no Cube\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl Red\nf 1/1 2/2 3/3\n'
        )
        mtl = self.path.with_suffix('.mtl')
        mtl.write_text('newmtl Red\nKd 1 0 0\n')
        faces = read_obj(self.path)
        blob, vram = source_packets(faces, self.path)
        self.assertEqual(len(records(blob, 'SMST', 0)), 1)
        self.assertEqual(len(vram), 1048576)
        from PIL import Image

        Image.new('RGBA', (8, 8), (0, 255, 0, 255)).save(self.path.parent / 'paint.png')
        mtl.write_text('newmtl Red\nKd 1 1 1\nmap_Kd paint.png\n')
        blob, vram = source_packets(faces, self.path)
        self.assertTrue(all(0 <= v < 8 for uv in records(blob, 'SMST', 0)[0].face.uvs for v in uv))

    def test_page_names_without_images_use_diffuse_colour(self):
        face = replace(read_obj(self.path, scale=1)[0], material='Page_0011_CLUT_79D2')
        blob, vram = source_packets([face], self.path)
        self.assertEqual(len(records(blob, 'SMST', 0)), 1)

    def test_object_selection_and_foreign_fit(self):
        self.path.write_text(self.path.read_text() + 'o Second\nf 1 2 3\n')
        target = [r.face for r in records(bank(), 'SMST', 1)]
        dialog = GeometryImportDialog(self.path, target, 'SMST', 1, lambda *args: args)
        self.assertEqual(len(dialog.chosen()), 2)
        dialog.objects.setCurrentRow(1)
        dialog.only_highlighted()
        dialog.fit_target()
        self.assertEqual([f.object for f in dialog.chosen()], ['Second'])
        self.assertEqual(dialog.preview.selected, 'Second')

    def test_texture_commit_rejects_stale_project(self):
        from game.levels.geometry_textures import commit

        cd = Path(self.temp.name)
        (cd / 'TOMBA2.IDX').write_bytes(b'changed')
        (cd / 'TOMBA2.IMG').write_bytes(b'original image')
        with self.assertRaisesRegex(ExchangeError, 'changed while importing'):
            commit(
                dict(cd=cd, original_idx=b'old', original_img=b'original image', idx=b'new', img=b'new image')
            )
        self.assertEqual((cd / 'TOMBA2.IMG').read_bytes(), b'original image')

    def test_texture_commit_restores_pair_on_write_error(self):
        from game.levels.geometry_textures import commit

        cd = Path(self.temp.name)
        idx = cd / 'TOMBA2.IDX'
        img = cd / 'TOMBA2.IMG'
        idx.write_bytes(b'old')
        img.write_bytes(b'original image')
        original_write = Path.write_bytes

        def fail_once(path, data):
            if path == idx and data == b'new':
                raise OSError('simulated disk error')
            return original_write(path, data)

        with patch.object(Path, 'write_bytes', fail_once), self.assertRaises(OSError):
            commit(
                dict(cd=cd, original_idx=b'old', original_img=b'original image', idx=b'new', img=b'new image')
            )
        self.assertEqual(idx.read_bytes(), b'old')
        self.assertEqual(img.read_bytes(), b'original image')


if __name__ == '__main__':
    unittest.main()
