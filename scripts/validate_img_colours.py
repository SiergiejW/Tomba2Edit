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

from formats.textures import img_codec, img_colours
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
            rows = [(0, 0, 40, 48, 0x3FFF), (40, 0, 40, 48, 0x3F7F), (80, 0, 48, 48, 0x3EFF)] + [
                (160, 0, 16, 16, 0x3E3F)
            ] * 19
            table = b''.join(struct.pack('<5H', *r) for r in rows)
            (cd / 'BIN/A03.BIN').write_bytes(bytes(227) + table)
            owners = np.zeros((512, 4096), np.int32)
            img_colours._trolley(owners, cd)
            self.assertEqual(owners[0, 14 * 256 + 39], vram.clut_address(0x3FFF) + 1)
            self.assertEqual(owners[0, 14 * 256 + 40], vram.clut_address(0x3F7F) + 1)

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

    def test_animation_uses_first_frame_and_keeps_adjacent_art(self):
        labels = np.zeros((512, 4096), np.int32)
        lava = labels[:256, 2560:2816]
        lava[:64, :64] = self.red + 1
        lava[64:72, 64:72] = self.blue + 1
        missing = labels == 0
        labels[missing] = self.blue + 1
        shards = [(576, 0, 256, 256), (816, 204, 16, 52)]
        # A custom first-frame CLUT in the local bank should propagate.
        local = vram.clut_address(0x3F33)
        self.raw[local + 2] = 31
        lava[:64, :64] = local + 1
        img_colours._animation_sheets(labels, missing, self.raw, shards, 14, Path('.'))
        self.assertEqual(lava[64, 64], self.blue + 1)
        self.assertEqual(lava[127, 255], local + 1)
        self.assertEqual(lava[255, 127], local + 1)
        self.assertEqual(lava[255, 128], self.blue + 1)

    def test_shared_model_needs_identical_art_and_palette_and_keeps_local_uvs(self):
        # A tiny DAT containing one model for the other half of a shared sheet.
        with tempfile.TemporaryDirectory() as root:
            cd = Path(root)
            idx, dat, img = (cd / ('TOMBA2.' + ext) for ext in ('IDX', 'DAT', 'IMG'))
            clut = 0x7FE3
            packet = bytearray(44)
            packet[3] = 60
            struct.pack_into('<BBHBBHBBBB', packet, 8, 0, 0, clut, 15, 0, 24, 0, 7, 15, 7)
            dat.write_bytes(struct.pack('<HHIHH12x', 0, 1, 8, 0, 1) + packet)
            indices = bytearray(128 * 256)
            indices[:8] = b'\x11' * 8
            palette = bytes(2) + b'\x1f' + bytes(29)
            art = img_codec.compress(indices, 64)
            bank = img_codec.compress(palette, 16)
            header = struct.pack('<I', 2)
            header += struct.pack('<4HI', 512, 256, 64, 256, len(art))
            header += struct.pack('<4HI', 560, 511, 16, 1, len(bank))
            img.write_bytes(header.ljust(2048, b'\0') + art + bank)
            table = bytearray(33 * 2048)
            struct.pack_into('<6I', table, 32 * 2048, 0, img.stat().st_size, 0, dat.stat().st_size, 1, 0)
            idx.write_bytes(table)
            raw = viewer.decode_vram_bytes(img.read_bytes())
            labels = np.zeros((512, 4096), np.int32)
            labels[256, 2048] = self.blue + 1
            img_colours._shared_models(labels, raw, (idx, dat, 10))
            self.assertEqual(labels[256, 2048], self.blue + 1)
            self.assertEqual(labels[263, 2063], clut * 32 + 1)
            self.assertEqual(labels[263, 2064], 0)
            for offset in (256 * 2048 + 1024, clut * 32 + 2):
                edited = raw.copy()
                edited[offset] ^= 1
                labels.fill(0)
                img_colours._shared_models(labels, edited, (idx, dat, 10))
                self.assertFalse(labels.any())

    def test_town_roof_matches_intro_without_repainting_sign_or_local_uvs(self):
        from unittest.mock import patch

        labels = np.zeros((512, 4096), np.int32)
        shards = [(576, 256, 64, 256), (624, 464, 16, 48)]
        roof = 0x7E27 * 32
        self.raw[roof + 2] = 9
        labels[344, 2304] = self.red + 1
        with patch.object(img_colours.zlib, 'crc32', return_value=0x9FAE677A):
            img_colours._animation_sheets(labels, labels == 0, self.raw, shards, 4, Path('no-disc'))
        self.assertEqual(labels[344, 2304], self.red + 1)
        self.assertEqual(labels[407, 2367], roof + 1)
        self.assertEqual(np.count_nonzero(labels), 64 * 64)
        labels.fill(0)
        img_colours._animation_sheets(labels, labels == 0, self.raw, shards, 4, Path('no-disc'))
        self.assertFalse(labels.any())

    def test_kujara_icons_follow_the_art_not_the_neighbouring_sprite(self):
        texels = np.zeros((512, 4096), np.uint8)
        # Substitute signatures for synthetic pictures, keeping the real
        # placement, bank validation and gap handling.
        from unittest.mock import patch

        for area, x, y, clut in (
            (8, 72, 0, 0x7CA7),
            (0x1E, 72, 0, 0x7CA7),
            (9, 192, 160, 0x7AA7),
            (0x1F, 192, 184, 0x7AA7),
        ):
            labels = np.zeros_like(texels, np.int32)
            shards = [(576, 256, 64, 256), (624, 464, 16, 48)]
            self.raw[clut * 32 + 2] = 9
            x += 2304
            y += 256
            labels[y, x] = self.red + 1
            with patch.object(img_colours.zlib, 'crc32', return_value=0x64C89787):
                img_colours._animation_sheets(
                    labels, labels == 0, self.raw, shards, area, Path('no-disc'), texels
                )
            self.assertEqual(labels[y, x], self.red + 1)
            self.assertEqual(labels[y + 23, x + 23], clut * 32 + 1)
            self.assertEqual(labels[y, x + 24], 0)
            labels.fill(0)
            img_colours._animation_sheets(
                labels, labels == 0, self.raw, shards, area, Path('no-disc'), texels
            )
            self.assertEqual(labels[y + 23, x + 23], 0)

    def test_water_temple_waves_stop_at_the_adjacent_tiles(self):
        shards = [(576, 256, 256, 256), (688, 496, 80, 16)]
        for word in (0x7FAD, 0x7D6D, 0x7D2F):
            self.raw[word * 32 + 2] = 31
        for area in (12, 0x22):
            labels = np.zeros((512, 4096), np.int32)
            labels[320, 2561] = self.blue + 1
            img_colours._animation_sheets(labels, labels == 0, self.raw, shards, area, Path('.'))
            self.assertEqual(labels[320, 2561], self.blue + 1)
            self.assertEqual(labels[471, 2799], 0x7FAD * 32 + 1)
            self.assertEqual(labels[472, 2799], 0)
            self.assertEqual(labels[471, 2800], 0)
            self.assertEqual(labels[319, 2816], 0x7D6D * 32 + 1)
            self.assertEqual(labels[320, 2816], 0x7D2F * 32 + 1)

    def test_resident_effect_reads_exe_and_skips_absent_demo_page(self):
        with tempfile.TemporaryDirectory() as root:
            cd = Path(root) / 'CD'
            cd.mkdir()
            record = struct.pack('<HHbbbbBBBB', 0x7D78, 30, -5, 5, -5, 5, 165, 213, 0x83, 0xC0)
            (cd.parent / 'MAIN.EXE').write_bytes(bytes(60) + record)
            for word in (0x7C38, 0x7D78, 0x3C23):
                self.raw[word * 32 + 2] = 31
            labels = np.zeros((512, 4096), np.int32)
            shards = [(896, 288, 64, 224), (896, 496, 16, 16)]
            img_colours._animation_sheets(labels, labels == 0, self.raw, shards, 1, cd)
            self.assertEqual(labels[288, 3584], 0x7D78 * 32 + 1)
            self.assertEqual(labels[287, 3584], 0)
            self.assertEqual(labels[64, 2048], 0)

    def test_firefly_stream_moves_with_overlay_and_requires_end_marker(self):
        with tempfile.TemporaryDirectory() as root:
            cd = Path(root)
            (cd / 'BIN').mkdir()
            overlay = cd / 'BIN/A06.BIN'
            frames = struct.pack('<HHbbbbBBBB', 0x327F, 14, -5, 7, -3, 3, 115, 177, 0x85, 2)
            overlay.write_bytes(bytes(104) + frames)
            self.assertFalse(img_colours._effect_streams(cd, 10))
            frames += struct.pack('<bbbbBBBB', -24, 24, -24, 24, 69, 181, 0x87, 0xC5)
            overlay.write_bytes(bytes(104) + frames)
            self.assertEqual(img_colours._effect_streams(cd, 10)[14, 115, 177], 0x327F)
            labels = np.zeros((512, 4096), np.int32)
            self.raw[0x327F * 32 + 2] = 31
            shards = [(896, 0, 128, 256), (1008, 192, 16, 64)]
            img_colours._animation_sheets(labels, labels == 0, self.raw, shards, 0x20, cd)
            self.assertTrue((labels[176:224, 3648:3728] == 0x327F * 32 + 1).all())
            self.assertEqual(labels[224, 3727], 0)
            self.assertEqual(labels[223, 3728], 0)

    def test_sky_gaps_keep_their_own_row_and_skip_flat_masks(self):
        labels = np.zeros((512, 4096), np.int32)
        for word in (0x3EBF, 0x3FBF):
            self.raw[word * 32 + 2] = 31
        labels[:16, 3952:3984] = self.blue + 1
        shards = [(896, 0, 128, 192), (992, 249, 32, 7)]
        img_colours._animation_sheets(labels, labels == 0, self.raw, shards, 19, Path('.'))
        self.assertEqual(labels[15, 3936], 0x3EBF * 32 + 1)
        self.assertEqual(labels[16, 4016], 0x3FBF * 32 + 1)
        self.assertEqual(labels[0, 3952], self.blue + 1)
        self.raw[self.red : self.red + 32] = b'\xff' * 32
        pixels = np.ones_like(labels, dtype=np.uint8)
        img_colours._fill_sheet(labels, pixels, self.raw, (0, 0, 16, 8), (0, 256, 32, 1))
        self.assertTrue((labels[:8, :64] == self.blue + 1).all())

    def test_town_and_mine_strips_keep_their_palette(self):
        labels = np.zeros((512, 4096), np.int32)
        texels = np.zeros_like(labels, dtype=np.uint8)
        img_colours._town(labels, texels)
        self.assertTrue((labels[136:184, 4000:4048] == 0x767E0 + 1).all())
        self.assertTrue((labels[:72, 3584:3840] == 0x303F * 32 + 1).all())
        vent = labels[144:192, 2624:2688]
        vent[:] = 0x3473 * 32 + 1
        vent[-8:, :] = 0x3633 * 32 + 1
        vent[:, -16:] = 0x36F3 * 32 + 1
        img_colours._mine(labels, texels, [(576, 256, 60, 256), (624, 483, 16, 29)])
        self.assertTrue((vent == 0x3473 * 32 + 1).all())
        self.assertEqual(labels[280, 2472], 0x7F67 * 32 + 1)

    def test_fast_room_packets_match_mesh_order_and_uvs(self):
        from formats.level_geometry import mdat

        # Two cells pointing to a quad and a triangle in reverse file order.
        data = bytearray(8 + 4 + 36 + 4 + 44)
        struct.pack_into("<4H", data, 0, 1, 2, 12, 2)
        for offset, tri in ((8, True), (48, False)):
            struct.pack_into("<2H", data, offset, int(tri), int(not tri))
            at = offset + 7
            data[at] = 0x34 if tri else 0x3C
            struct.pack_into("<BBHBBB", data, at + 5, 200, 21, 0x7463, 222, 15, 0x38)
            data[at + 13:at + 17] = bytes([4, 5, 6, 7])
            data[at + 31:at + 33] = bytes([8, 9])
        expected = mdat.exportMDAT(0, data)["polygons"]
        actual = list(mdat.texture_polygons(data))
        self.assertEqual(len(actual), 2)
        self.assertEqual(actual, [{key: p[key] for key in ("entry", "page", "clut", "texels")} for p in expected])

    def test_late_img_preview_cannot_replace_new_selection_or_disc(self):
        from unittest.mock import patch
        from formats.textures import img_browser

        # Control completion order, including a result queued just before cancel.
        with tempfile.TemporaryDirectory() as root, patch.object(img_browser, "QThreadPool"):
            cd = Path(root)
            (cd / "TOMBA2.IDX").write_bytes(struct.pack("<II", 0, 2048).ljust(4096, b"\0"))
            (cd / "TOMBA2.IMG").write_bytes(bytes(2048))
            browser = img_browser.IMGBrowser()
            browser.load(root)
            browser.table.selectRow(0)
            first = browser._pending
            browser.table.selectRow(1)
            second = browser._pending
            self.assertTrue(first.cancelled.is_set())
            browser._preview_ready(first, None, "stale")
            self.assertIs(browser._pending, second)
            browser.table.selectRow(2)
            self.assertTrue(second.cancelled.is_set())
            self.assertIsNone(browser.viewer.vram_bytes)
            browser.table.selectRow(0)
            last = browser._pending
            browser.load(None)
            self.assertTrue(last.cancelled.is_set())
            browser._preview_ready(last, None, "stale")
            self.assertNotIn("stale", browser.viewer.info_label.text())
            self.assertFalse(browser._previews)

    def test_img_hit_preserves_clut_and_depth_in_idx(self):
        src = viewer.VRAMViewer(textured=True)
        dst = viewer.VRAMViewer()
        src.set_area_source('test.idx', 'test.dat', 8, [(0, 0, 64, 256)])
        src._region_cache[src._area_source] = [preview.Patch(0, self.blue, 8, 24, 16, 8, eight_bit=True)]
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
