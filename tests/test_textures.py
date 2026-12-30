"""Writing art into an IMG chunk, and moving a texture's UVs with it."""

import struct
import unittest

from formats.textures import img_codec, img_writer
from game.levels import texture_migrate


def pixels(w, h, seed):
    return bytes((seed + i * 7) & 0xFF for i in range(w * h * 2))


def empty_chunk():
    return struct.pack('<I', 0) + bytes(0x800 - 4)


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.img, self.idx = b'', b''
        for seed in (1, 90):
            chunk = img_writer.add_shards(empty_chunk(), [(100, 10, 8, 6, pixels(8, 6, seed))])
            self.idx += struct.pack('<2I', len(self.img), len(self.img) + len(chunk)).ljust(0x800, b'\0')
            self.img += chunk

    def test_unused_bytes_at_the_end_are_no_problem(self):
        self.assertEqual(img_writer.check(self.idx, self.img), [])
        self.assertEqual(img_writer.check(self.idx, self.img + bytes(range(256)) * 8), [])

    def test_files_of_two_discs_are_a_problem(self):
        self.assertTrue(img_writer.check(self.idx, empty_chunk() + self.img))
        self.assertTrue(img_writer.check(self.idx, self.img[:-0x800]))


class PaintTests(unittest.TestCase):
    def setUp(self):
        self.chunk = img_writer.add_shards(
            empty_chunk(), [(100, 10, 8, 6, pixels(8, 6, 1)), (104, 12, 8, 6, pixels(8, 6, 90))]
        )

    def vram(self, chunk):
        out = {}
        for (x, y, w, h, _packed), data in img_codec.decompress_chunk(chunk):
            for row in range(h):
                for col in range(w):
                    at = (row * w + col) * 2
                    out[(x + col, y + row)] = data[at : at + 2]
        return out

    def test_inside_existing_shards_adds_none(self):
        new = pixels(4, 2, 200)
        painted = img_writer.paint(self.chunk, [(104, 12, 4, 2, new)])
        self.assertEqual(len(img_codec.read_chunk_header(painted)[0]), 2)
        after, before = self.vram(painted), self.vram(self.chunk)
        for (x, y), value in after.items():
            if 104 <= x < 108 and 12 <= y < 14:
                at = ((y - 12) * 4 + x - 104) * 2
                self.assertEqual(value, new[at : at + 2])
            else:
                self.assertEqual(value, before[(x, y)])

    def test_overlapping_shards_both_get_the_pixels(self):
        painted = img_writer.paint(self.chunk, [(104, 12, 4, 2, pixels(4, 2, 200))])
        first, second = img_codec.decompress_chunk(painted)
        self.assertEqual(first[1][(2 * 8 + 4) * 2 : (2 * 8 + 8) * 2], second[1][:8])

    def test_uncovered_rectangle_is_appended(self):
        painted = img_writer.paint(self.chunk, [(300, 40, 4, 2, pixels(4, 2, 5))])
        shards = img_codec.read_chunk_header(painted)[0]
        self.assertEqual(len(shards), 3)
        self.assertEqual(shards[2][:4], (300, 40, 4, 2))

    def test_chunk_past_what_the_game_reads_is_refused(self):
        many = [(n * 2, 0, 2, 1, bytes(4)) for n in range(167)]
        with self.assertRaisesRegex(img_writer.IMGWriteError, 'reads only'):
            img_writer.add_shards(empty_chunk(), many)


class MoveTests(unittest.TestCase):
    def test_offset_follows_the_rectangle_actually_copied(self):
        # Three halfwords at a page's right edge: the copy starts one
        # halfword early to keep the width even, and the UVs must too.
        box = (244, 0, 255, 3)
        self.assertEqual(texture_migrate.source_rect(0, box), (60, 0, 4, 4))
        move = texture_migrate.Move(0, box, [], 1, 64 + 10, 5)
        self.assertEqual((move.du, move.dv), ((10 - 60) * 4, 5))


if __name__ == '__main__':
    unittest.main()
