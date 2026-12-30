"""Encoding movie frames and replacing the pictures of a small made-up movie."""

from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np
from disc import cdsector
from formats.movies import mdec, mdec_encode, movie_import, psxstr

WIDTH, HEIGHT, CHUNKS = 64, 48, 2


def picture(shift=0):
    """A smooth picture with one hard edge."""
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
    out = np.stack((x * 4 % 256, y * 5 % 256, (x + y + shift) * 2 % 256), axis=2).astype(np.uint8)
    out[10:30, 20:40] = (250, 240, 20)
    return out


def psnr(a, b):
    return 10 * np.log10(255**2 / max(((a.astype(float) - b) ** 2).mean(), 1e-9))


def movie_file(path, frames):
    """Raw sectors of a movie with no sound, and one sector that belongs to no frame."""
    out = b""
    for number, rgb in enumerate(frames, 1):
        room = CHUNKS * (psxstr.FLAT_SECTOR - psxstr.SECTOR_HEADER)
        frame = mdec_encode.encode(rgb, room)
        for chunk in range(CHUNKS):
            size = room // CHUNKS
            head = struct.pack(
                "<IHHIIHH8sI", psxstr.VIDEO_MAGIC, chunk, CHUNKS, number, len(frame), WIDTH, HEIGHT, frame[:8], 0
            )
            user = head + frame[chunk * size : (chunk + 1) * size].ljust(size, b"\0")
            out += cdsector.make(len(out) // 2352, user)
    out += cdsector.make(len(out) // 2352, bytes(2048))
    path.write_bytes(out)


class Encoder(unittest.TestCase):
    def test_a_decoded_frame_looks_like_the_picture(self):
        frame = mdec_encode.encode(picture(), 8000)
        self.assertGreater(psnr(mdec.decode(frame, WIDTH, HEIGHT), picture()), 30)

    def test_a_smaller_place_gives_a_smaller_frame(self):
        noise = np.random.default_rng(1).integers(0, 255, (HEIGHT, WIDTH, 3), np.uint8)
        frame = mdec_encode.encode(noise, 1500)
        self.assertLessEqual(len(frame), 1500)
        self.assertEqual(mdec.decode(frame, WIDTH, HEIGHT).shape, (HEIGHT, WIDTH, 3))

    def test_too_small_a_place_is_refused(self):
        noise = np.random.default_rng(1).integers(0, 255, (HEIGHT, WIDTH, 3), np.uint8)
        with self.assertRaises(mdec.MdecError):
            mdec_encode.encode(noise, 60)

    def test_the_size_must_fit_macroblocks(self):
        with self.assertRaises(mdec.MdecError):
            mdec_encode.encode(np.zeros((50, 64, 3), np.uint8), 8000)


class Replace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "OLD.STR"
        movie_file(self.source, [picture(n * 9) for n in range(3)])
        self.movie = movie_import.open_replaced("OLD.STR", str(self.source))

    def test_new_pictures_in_the_same_sectors(self):
        self.assertEqual(len(self.movie.frames), 3)
        target = self.folder / "NEW.STR"
        new = [255 - picture(n * 9) for n in range(2)]  # one short: the last frame becomes black
        movie_import.replace(self.movie, str(target), pictures=new)
        self.assertTrue(movie_import.fits(self.movie, str(target)))
        out = movie_import.open_replaced("OLD.STR", str(target))
        for n in range(2):
            self.assertGreater(psnr(out.frame(n), new[n]), 28)
        self.assertLess(out.frame(2).max(), 8)

    def test_sectors_keep_valid_checksums(self):
        target = self.folder / "NEW.STR"
        movie_import.replace(self.movie, str(target), pictures=[picture(50)] * 3)
        data = target.read_bytes()
        self.assertEqual(bytes(cdsector.rebuild_many(data)), data)
        self.assertEqual(data[-2352:], self.source.read_bytes()[-2352:])

    def test_another_size_does_not_fit(self):
        other = self.folder / "OTHER.STR"
        other.write_bytes(self.source.read_bytes()[:-2352])
        self.assertFalse(movie_import.fits(self.movie, str(other)))


if __name__ == "__main__":
    unittest.main()
