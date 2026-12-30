"""Exported patches applied to the original again, on a small made-up disc."""

from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

from disc import cdsector, patch_writer, variant_import
from test_disc_images import image


class DiscPatches(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.original, self.edited = self.folder / "original.bin", self.folder / "edited.bin"
        image(self.original)
        noise = random.Random(1)
        data = bytearray(self.original.read_bytes())
        for sector in (24, 27, 28):
            data[sector * 2352 : (sector + 1) * 2352] = cdsector.make(sector, noise.randbytes(2048))
        self.edited.write_bytes(data)

    def both_ways(self, name):
        patch, out = self.folder / name, self.folder / "out.bin"
        patch_writer.write_patch(str(self.original), str(self.edited), str(patch), "test")
        self.assertLess(patch.stat().st_size, self.original.stat().st_size)
        if name.endswith(".ppf"):
            out.write_bytes(self.original.read_bytes())
            variant_import.apply_ppf(str(patch), str(out))
        else:
            variant_import.apply_xdelta(str(patch), str(self.original), str(out))
        self.assertEqual(out.read_bytes(), self.edited.read_bytes())

    def test_xdelta(self):
        self.both_ways("mod.xdelta")

    @unittest.skipUnless(shutil.which("xdelta3"), "needs the xdelta3 program")
    def test_the_xdelta3_program_accepts_it(self):
        with open(self.edited, "ab") as f:
            f.write(cdsector.make(40, bytes(2048)))
        patch, out = self.folder / "mod.xdelta", self.folder / "out.bin"
        patch_writer.write_patch(str(self.original), str(self.edited), str(patch), "test")
        subprocess.run(["xdelta3", "-d", "-s", self.original, patch, out], check=True)
        self.assertEqual(out.read_bytes(), self.edited.read_bytes())

    def test_ppf(self):
        self.both_ways("mod.ppf")

    def test_longer_disc(self):
        with open(self.edited, "ab") as f:
            f.write(b"".join(cdsector.make(40 + n, bytes((n,)) * 2048) for n in range(5)))
        self.both_ways("mod.xdelta")
        self.both_ways("mod.ppf")

    def test_another_disc_is_refused(self):
        patch, other = self.folder / "mod.xdelta", self.folder / "other.bin"
        patch_writer.write_patch(str(self.original), str(self.edited), str(patch), "test")
        other.write_bytes(random.Random(2).randbytes(self.original.stat().st_size))
        with self.assertRaises(variant_import.WrongBase):
            variant_import.apply_xdelta(str(patch), str(other), str(self.folder / "out.bin"))


if __name__ == "__main__":
    unittest.main()
