"""Run with python -m scripts.validate_img_colours. No disc required."""
import os
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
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


if __name__ == '__main__':
    unittest.main()
