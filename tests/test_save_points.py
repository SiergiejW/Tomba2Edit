"""Save points that look like those of another level."""

import unittest
from pathlib import Path

from game.builds import game_build
from game.characters import new_npc
from game.levels import new_levels
from game.objects import object_copy, placement, save_points
from tests.test_warp_doors import load_delays

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / "tomba2"
RELEASES = ROOT / "work/version_support"


@unittest.skipUnless((GAME / "BIN/A00.BIN").exists(), "needs the extracted game")
class SavePoints(unittest.TestCase):
    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        self.addCleanup(game_build.use, str(GAME / "MAIN.EXE"))
        self.exe = (GAME / "MAIN.EXE").read_bytes()

    def saves(self, overlay):
        return [r for r in placement.records(overlay) if save_points.is_save(overlay, r.handler)]

    def test_a_look_is_shared_changed_and_given_back(self):
        overlay = (GAME / "BIN/A00.BIN").read_bytes()
        first, second = (r.offset for r in self.saves(overlay))
        one, handler = save_points.restyle(overlay, self.exe, first, 1, 87)
        self.assertEqual(save_points.look(one, handler), (1, 87))
        both, again = save_points.restyle(one, self.exe, second, 1, 87)
        self.assertEqual(handler, again)
        self.assertEqual(
            [r.slot for r in self.saves(both)], [r.slot for r in self.saves(overlay)]
        )  # the number it saves
        other, moss = save_points.restyle(both, self.exe, first, 3, 88)
        self.assertNotEqual(moss, handler)
        for at in (first, second):
            other, _handler = save_points.restyle(other, self.exe, at)
        self.assertEqual({r.handler for r in self.saves(other)}, {save_points.HANDLER})
        self.assertEqual(new_npc.used_blocks(other), [])

    def test_a_table_that_moved_has_no_second_self(self):
        overlay = (GAME / "BIN/A04.BIN").read_bytes()
        only = self.saves(overlay)[0]
        grown, exe = object_copy.copy_placement(overlay, self.exe, only.offset, (5000, -7000, 5000))
        rows = self.saves(grown)
        self.assertEqual(len(rows), 2)
        changed, _handler = save_points.restyle(grown, exe, rows[0].offset, 0, 58)
        self.assertEqual(len(self.saves(changed)), 2)

    def test_the_code_waits_for_what_it_loads(self):
        exes = [
            GAME / "MAIN.EXE",
            *(
                p
                for name in ("eu-retail", "jp-retail", "de-retail", "proto-0928")
                for p in (RELEASES / name).rglob("MAIN.EXE")
            ),
        ]
        for path in exes:
            game_build.use(str(path))
            with self.subTest(path=path.parent.name):
                self.assertTrue(save_points.HANDLER and save_points.MODELS and save_points.AREA)
                address = new_npc.BASE + new_npc.BLOCKS_AT
                code = save_points._stub(address, 5)
                self.assertLessEqual(len(code), save_points.MARK_AT)
                self.assertEqual(load_delays(code, address), [])
                models = (
                    placement.EXE_TEXT
                    + save_points.MODELS
                    - int.from_bytes(path.read_bytes()[0x18:0x1C], "little")
                )
                self.assertEqual(path.read_bytes()[models : models + 6], bytes((61, 0, 10, 0, 60, 0)))


if __name__ == "__main__":
    unittest.main()
