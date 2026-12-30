"""What a scene that is on screen can be grown from, and what needs a whole load."""

import dataclasses
import struct
import unittest
from pathlib import Path

from game.builds import game_build
from game.objects import guests, object_copy, placement
from gui.level.loading import scene_growth

GAME = Path(__file__).resolve().parents[1] / "tomba2"


@unittest.skipUnless((GAME / "BIN/A04.BIN").exists(), "needs the extracted game")
class SceneGrowth(unittest.TestCase):
    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        self.addCleanup(game_build.use, str(GAME / "MAIN.EXE"))
        self.exe = (GAME / "MAIN.EXE").read_bytes()
        self.overlay = (GAME / "BIN/A04.BIN").read_bytes()
        self.rows = placement.records(self.overlay)

    def test_a_copied_object_is_the_only_new_row(self):
        overlay, exe = object_copy.copy_placement(
            self.overlay, self.exe, self.rows[3].offset, (5000, -7000, 5000)
        )
        same, gone, fresh = scene_growth._pairs(self.rows, placement.records(overlay))
        self.assertEqual((len(same), len(gone), len(fresh)), (len(self.rows), 0, 1))
        self.assertTrue(scene_growth._same_program(self.overlay, overlay, 4))
        self.assertTrue(scene_growth._same_exe(self.exe, exe))

    def test_a_moved_object_is_the_same_one(self):
        moved = [dataclasses.replace(r) for r in self.rows]
        moved[2].x += 40
        same, gone, fresh = scene_growth._pairs(self.rows, moved)
        self.assertEqual((len(gone), len(fresh)), (1, 1))
        again, gone, fresh = scene_growth._pairs(gone, fresh, (*scene_growth.WHERE, *scene_growth.STANDS))
        self.assertEqual((len(again), gone, fresh), (1, [], []))

    def test_other_code_is_another_program(self):
        code = bytearray(self.overlay)
        spot = 0x20000
        self.assertFalse(any(r.offset <= spot < r.offset + 24 for r in self.rows))
        struct.pack_into("<I", code, spot, struct.unpack_from("<I", code, spot)[0] ^ 1)
        self.assertFalse(scene_growth._same_program(self.overlay, bytes(code), 4))
        exe = bytearray(self.exe)
        exe[0x40000] ^= 1
        self.assertFalse(scene_growth._same_exe(self.exe, bytes(exe)))

    def test_asking_what_he_holds_on_to_changes_nothing_else(self):
        self.assertTrue(scene_growth._same_exe(self.exe, guests.ready(self.exe)))


if __name__ == "__main__":
    unittest.main()
