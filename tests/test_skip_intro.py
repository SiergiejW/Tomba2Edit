"""Boot mods: the game's words each patch replaces and what it writes."""

from pathlib import Path
import struct
import unittest

from game.builds import game_build
from game.playtest import skip_intro
from psx.mips import assemble

ROOT = Path(__file__).resolve().parent.parent / "tomba2"
PATCHES = skip_intro.logos("SCUS_944.54") + skip_intro.STORY
FILES = {p: ROOT / p.relative for p in PATCHES}
LOGO, TITLE, GAME = PATCHES


class PatchWords(unittest.TestCase):
    def test_patch_is_the_listed_code(self):
        self.assertEqual(skip_intro.DONE, assemble("addiu v0,zero,1", 0))
        self.assertEqual(
            skip_intro.STORY_DONE,
            tuple(assemble(line, 0) for line in ("lw v1,312(s0)", "nop", "sh zero,78(v1)", "sh zero,82(v1)")),
        )

    def test_unknown_bytes_refused(self):
        for p in PATCHES:
            for data in (bytes(0x3000), bytes(100)):
                with self.assertRaises(skip_intro.SkipIntroError):
                    p.apply(data)

    def test_project_paths(self):
        self.assertEqual([p.relative for p in PATCHES], ["SCUS_944.54", "BIN/DEMO.BIN", "BIN/GAME.BIN"])

    def test_boot_name(self):
        self.assertEqual(skip_intro.boot_name(b"BOOT = cdrom:\\SCES_026.85;1\r\nTCB = 4"), "SCES_026.85")
        self.assertIsNone(skip_intro.boot_name(b""))


@unittest.skipUnless(all(f.is_file() for f in FILES.values()), "needs the retail files in tomba2/")
class RetailFiles(unittest.TestCase):
    def setUp(self):
        game_build.use(str(ROOT / "MAIN.EXE"))

    def test_retail_calls(self):
        for p, offset, text in (
            (LOGO, 0x1ABC, "jal 0x8001138C"),
            (TITLE, 0x1F4, "jal 0x80106F80"),
            (GAME, 0x2680, "jal 0x80109450"),
        ):
            data = FILES[p].read_bytes()
            self.assertFalse(p.is_applied(data))
            self.assertEqual(p.sites(data)[0][0], offset)
            self.assertEqual(struct.unpack_from("<I", data, offset)[0], assemble(text, 0x80010000))

    def test_round_trip(self):
        for p in PATCHES:
            data = FILES[p].read_bytes()
            done = p.apply(data)
            self.assertTrue(p.is_applied(done))
            self.assertEqual(p.apply(done), done)
            diff = [i for i in range(len(done)) if done[i] != data[i]]
            self.assertTrue(diff)
            self.assertTrue(
                all(any(at <= i < at + 4 * len(new) for at, _old, new in p.sites(data)) for i in diff)
            )
            self.assertEqual(p.apply(done, on=False), data)


if __name__ == "__main__":
    unittest.main()
