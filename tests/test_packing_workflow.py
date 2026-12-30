"""Packing cache, quad preservation, defaults and cancellation."""

import unittest
from pathlib import Path
from collections import Counter
from unittest.mock import patch
import tempfile
import numpy as np
from PyQt6.QtWidgets import QApplication

from game.levels.level_textures import Space, _price, _attempt
from formats.blender.obj_exchange import Face, ExchangeError
from formats.blender.obj_placement import subdivide
from formats.blender.gltf_import import read_gltf
from gui.dialogs.geometry_import_dialog import GeometryImportDialog


class PackingWorkflowTests(unittest.TestCase):
    def test_cache_invalidates_only_changed_page(self):
        free = np.zeros((512, 1024), bool)
        free[:20, :128] = True
        space = Space(free)
        with patch.object(space, '_fits', wraps=space._fits) as fits:
            before = space.count(4, 4)
            calls = fits.call_count
            self.assertEqual(space.count(4, 4), before)
            self.assertEqual(fits.call_count, calls)
            space.take(0, 0, 4, 4)
            self.assertLess(space.count(4, 4), before)
            self.assertEqual(fits.call_count, calls + 1)

    def test_infeasible_layout_loses_to_feasible_layout(self):
        tile = (0, (0, 0, 255, 255), [16])
        blocked = Space(np.zeros((512, 1024), bool))
        open_space = Space(np.ones((512, 1024), bool))
        self.assertGreater(_price([tile], blocked), _price([tile], open_space))

    def test_cancel_before_placement(self):
        with self.assertRaisesRegex(ValueError, 'cancelled'):
            _attempt(
                b'', [(0, (0, 0, 0, 0), [], {})], np.ones((512, 1024), bool), None, 1, cancelled=lambda: True
            )

    def test_progress_dialog_cancels_worker(self):
        import time
        from PyQt6.QtCore import QTimer
        from gui.dialogs.import_worker import run_import
        from PyQt6.QtWidgets import QPushButton

        app = QApplication.instance() or QApplication([])

        def task(progress, cancelled):
            for _ in range(200):
                if cancelled():
                    raise ExchangeError('Import cancelled')
                progress('Testing cancellation')
                time.sleep(0.001)

        QTimer.singleShot(20, lambda: app.activeModalWidget().findChild(QPushButton).click())
        with self.assertRaisesRegex(ExchangeError, 'cancelled'):
            run_import(task, None, reporting=True)

    def test_large_quad_stays_quads(self):
        face = Face(
            ((0, 0, 0), (4096, 0, 0), (4096, 128, 4096), (0, 0, 4096)),
            ((0, 0), (240, 0), (240, 240), (0, 240)),
            ((8, 8, 8),) * 4,
            'paint',
            'ground',
        )
        made = subdivide([face], 1280)
        self.assertTrue(all(len(f.vertices) == 4 for f in made))
        self.assertTrue(all(f.material == face.material for f in made))

    def test_foreign_defaults_keep_exported_placement(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'mesh.obj'
            path.write_text('o Chair\nv 1 2 3\nv 2 2 3\nv 1 3 3\nf 1 2 3\n')
            target = [
                Face(
                    ((1000, 0, 1000), (1100, 0, 1000), (1000, 100, 1000)),
                    ((0, 0),) * 3,
                    (None,) * 3,
                    'T2_34_00_0000_0000',
                )
            ]
            dialog = GeometryImportDialog(path, target, 'SMST', 0, lambda *a: None)
            self.assertEqual(dialog.scale.value(), 100)
            self.assertEqual(dialog.yaw.value(), 0)
            self.assertEqual([s.value() for s in dialog.offset], [0, 0, 0])
            self.assertEqual(dialog.placed()[0].vertices[0], (100, 200, 300))

    @unittest.skipUnless((Path.home() / 'Downloads/swap.glb').exists(), 'local supplied GLB')
    def test_supplied_glb_pairing_preserves_every_triangle_corner(self):
        path = str(Path.home() / 'Downloads/swap.glb')
        triangles = read_gltf(path, pair=False, colors=tuple)
        paired = read_gltf(path, colors=tuple)

        def key(face, indices):
            corners = tuple((face.vertices[i], face.uvs[i], face.colors[i]) for i in indices)
            return face.object, face.material, min(corners[i:] + corners[:i] for i in range(3))

        original = Counter(key(f, (0, 1, 2)) for f in triangles)
        restored = Counter(
            key(f, indices)
            for f in paired
            for indices in (((0, 1, 2),) if len(f.vertices) == 3 else ((0, 1, 2), (0, 2, 3)))
        )
        self.assertEqual(original, restored)
        self.assertEqual(sum(len(f.vertices) == 4 for f in paired), 1118)


if __name__ == '__main__':
    unittest.main()
