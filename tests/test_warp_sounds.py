import unittest
from pathlib import Path

from formats.audio.sounds import sfx
from game.builds import game_build
from game.levels import new_levels
from game.objects import placement, warp_doors, warp_sounds

GAME = Path(__file__).resolve().parents[1] / "tomba2" / "MAIN.EXE"
DISC = Path(__file__).resolve().parents[1] / "work" / "version_support" / "us-retail"


@unittest.skipUnless((DISC / "TOMBA2.SND").exists(), "needs the US disc's files")
class WarpSounds(unittest.TestCase):
    def setUp(self):
        game_build.use(str(DISC / "MAIN.EXE"))
        self.addCleanup(game_build.use, str(GAME))
        self.exe = (DISC / "MAIN.EXE").read_bytes()
        self.overlay = (DISC / "BIN" / "A00.BIN").read_bytes()
        self.snd = (DISC / "TOMBA2.SND").read_bytes()

    def source(self, name):
        return self.snd if name == "TOMBA2.SND" else (DISC / name).read_bytes()

    def with_doors(self, condition):
        table = placement.records(self.overlay)[0].offset
        spots = [(4300, -912, 4078), (8800, -912, 4078)]
        return warp_doors.add_pair(
            self.overlay,
            self.exe,
            [table, table],
            [warp_doors.Door(12, 15, condition, (140, 0), 0.0)] * 2,
            [(spot, ((spot[0], -912, 3968), 1)) for spot in spots],
        )

    def test_a_plain_door_leaves_the_sound_file_alone(self):
        overlay, exe, _rows = self.with_doors(0)
        self.assertNotIn("TOMBA2.SND", warp_sounds.finish({"MAIN.EXE": exe, "A00.BIN": overlay}, self.source))

    def test_a_laughing_door_brings_its_voice(self):
        overlay, exe, _rows = self.with_doors(warp_doors.LAUGHING)
        self.assertEqual(warp_sounds.uses(overlay), {warp_sounds.LAUGH})
        files = warp_sounds.finish({"MAIN.EXE": exe, new_levels.overlay_name(0): overlay}, self.source)
        before, after = sfx.find_banks(self.snd), sfx.find_banks(files["TOMBA2.SND"])
        grown = sfx.AREA_BANK_BASE
        self.assertEqual(after[grown]["vags"], before[grown]["vags"] + 1)
        self.assertEqual(
            [b["vags"] for n, b in enumerate(after) if n != grown],
            [b["vags"] for n, b in enumerate(before) if n != grown],
        )

    def test_every_bank_still_fits_the_sound_chip(self):
        snd = warp_sounds.add(self.snd, {area: {0, 1, 2, 3} for area in range(9)})
        sizes = {}
        for bank, _index, _at, size in sfx.samples(snd):
            sizes[bank] = sizes.get(bank, 0) + size
        shared = sum(size for bank, size in sizes.items() if bank < sfx.AREA_BANK_BASE)
        for area in range(9):
            self.assertLessEqual(shared + sizes[sfx.AREA_BANK_BASE + area], warp_sounds.SPU_BYTES)


if __name__ == "__main__":
    unittest.main()
