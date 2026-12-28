"""Run with python -m scripts.validate_img_colours. No disc required."""
import os
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication

from formats.images import img_colours
from psx import vram, vram_preview as preview, vram_viewer as viewer


class ImageColours(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.raw = bytearray(vram.VRAM_SIZE)
        self.red, self.blue = 0x80000, 0x80020
        struct.pack_into('<H', self.raw, self.red + 2, 31)
        struct.pack_into('<H', self.raw, self.blue + 2, 31 << 10)

    def test_adjacent_textures_keep_their_edge(self):
        left = preview.Patch(9, self.red, 0, 0, 23, 31)
        right = preview.Patch(9, self.blue, 24, 0, 24, 32)
        repeated = preview.Patch(9, self.blue, 16, 8, 1, 1)
        for regions in ([left, right] + [repeated] * 100, [right, repeated, left]):
            owners = preview.texture_map(self.raw, regions)
            self.assertTrue((owners[:32, 2304:2328] == self.red + 1).all())
            self.assertTrue((owners[:32, 2328:2352] == self.blue + 1).all())
        exact = preview.texture_map(self.raw, [left], cells=False)
        self.assertEqual(exact[0, 2327], 0)

    def test_wrapped_byte_texture_and_palette_at_zero(self):
        struct.pack_into('<H', self.raw, 2 * 201, 31 << 5)
        for row in (0, 255):
            for u in (0, 255):
                self.raw[row * 2048 + u] = 201
        patch = preview.Patch(0, 0, 255, 255, 2, 2, eight_bit=True)
        layer = np.asarray(preview.render_layer(self.raw, [patch], cells=False))
        self.assertEqual(np.count_nonzero(layer[..., 3]), 8)
        self.assertTrue((layer[layer[..., 3] != 0] == [0, 248, 0, 255]).all())

    def test_trolley_uses_overlay_at_variable_offset(self):
        with tempfile.TemporaryDirectory() as root:
            cd = Path(root)
            (cd / 'BIN').mkdir()
            rows = [(0, 0, 40, 48, 0x3fff), (40, 0, 40, 48, 0x3f7f),
                    (80, 0, 48, 48, 0x3eff)] + [(160, 0, 16, 16, 0x3e3f)] * 19
            table = b''.join(struct.pack('<5H', *r) for r in rows)
            (cd / 'BIN/A03.BIN').write_bytes(bytes(227) + table)
            owners = np.zeros((512, 4096), np.int32)
            img_colours._trolley(owners, cd)
            self.assertEqual(owners[0, 14*256+39], vram.clut_address(0x3fff) + 1)
            self.assertEqual(owners[0, 14*256+40], vram.clut_address(0x3f7f) + 1)

    def test_fallback_is_local_and_preserves_known_patches(self):
        self.raw[:32] = b'\x11' * 32
        shards = [(0, 0, 16, 1), (16, 256, 16, 1)]
        regions = [preview.Patch(0, self.red, 0, 0, 16, 1)]
        original = bytes(self.raw)
        layer, spans = img_colours.reconstruct(self.raw, regions, ('dummy', '', 8), shards)
        self.assertEqual(self.raw, original)
        self.assertTrue((layer[0, :16] == [248, 0, 0, 255]).all())
        self.assertTrue((layer[0, 16:64] == [0, 0, 248, 255]).all())
        self.assertEqual(spans, {(self.blue, 16)})
        self.assertFalse(layer[1:].any())

    def test_plain_vram_never_paints_regions_or_palette_strips(self):
        self.raw[:32] = b'\x11' * 32
        plain = viewer.VRAMViewer()
        plain.set_vram_bytes(self.raw)
        self.assertTrue(plain.view_tabs.isHidden())
        self.assertEqual(plain._image, viewer.vram_index_image(self.raw))
        plain.set_clut_address(self.blue)
        self.assertEqual(plain._image, viewer.vram_palette_image(self.raw, self.blue))
        plain.depth_box.setCurrentIndex(1)
        img = plain._image
        actual = np.frombuffer(img.constBits().asstring(img.sizeInBytes()), np.uint8)
        self.assertTrue(np.array_equal(actual, plain._through_clut().ravel()))
        plain.mode_box.setCurrentIndex(plain.mode_box.findData(viewer.MODE_DIRECT))
        self.assertEqual(plain._image, viewer.vram_direct_image(self.raw))

    def test_town_and_mine_strips_keep_their_palette(self):
        labels = np.zeros((512, 4096), np.int32)
        texels = np.zeros_like(labels, dtype=np.uint8)
        img_colours._town(labels, texels)
        self.assertTrue((labels[136:184, 4000:4048] == 0x767e0 + 1).all())
        self.assertTrue((labels[:72, 3584:3840] == 0x303f * 32 + 1).all())
        vent = labels[144:192, 2624:2688]
        vent[:] = 0x3473 * 32 + 1
        vent[-8:, :] = 0x3633 * 32 + 1
        vent[:, -16:] = 0x36f3 * 32 + 1
        img_colours._mine(labels, texels, [(576, 256, 60, 256), (624, 483, 16, 29)])
        self.assertTrue((vent == 0x3473 * 32 + 1).all())
        self.assertEqual(labels[280, 2472], 0x7f67 * 32 + 1)

    def test_img_hit_preserves_clut_and_depth_in_idx(self):
        src = viewer.VRAMViewer(textured=True)
        dst = viewer.VRAMViewer()
        src.set_area_source('test.idx', 'test.dat', 8, [(0, 0, 64, 256)])
        src._region_cache[src._area_source] = [
            preview.Patch(0, self.blue, 8, 24, 16, 8, eight_bit=True)]
        self.raw[24 * 2048 + 8] = 1
        src.set_vram_bytes(self.raw)
        src.canvas.origin = QPointF(12, 20)
        src.canvas.zoom = 3
        hit = src.texture_at(QPointF(15, 12))
        self.assertEqual(hit, (8, 17, 24, self.blue, 256))
        self.assertIsNone(src.texture_at(QPointF(0, 0)))
        dst.set_vram_bytes(self.raw)
        dst.show_texture_clut(*hit[1:])
        self.assertEqual(dst.canvas.crosshair, (16, 256))
        self.assertEqual(dst.canvas.crosshair_colours, 256)
        self.assertEqual(dst._image.pixelColor(17, 24), src._image.pixelColor(17, 24))
        self.assertIsNone(dst._layer)


if __name__ == '__main__':
    unittest.main()
