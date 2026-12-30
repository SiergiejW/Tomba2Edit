import unittest
from pathlib import Path

from game.playtest import level_run, test_state, typical_state
from psx.cpu import CPU

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


@unittest.skipUnless((ROOT / 'MAIN.EXE').is_file(), 'Local US retail required')
class TypicalState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = (ROOT / 'MAIN.EXE').read_bytes()
        cls.sop = (ROOT / 'BIN/SOP.BIN').read_bytes()

    def run_game(self, state):
        """The memory the patched intro leaves behind; item routines are stubbed."""
        cpu = CPU()
        cpu.mem.load(0x80010000, self.main[0x800:])
        cpu.mem.load(test_state.BASE_SOP, test_state.patch(self.sop, state, self.main))
        for item, count in test_state.FRESH_ITEMS.items():
            cpu.mem.write(test_state.INVENTORY + item, 1, count)

        def change(sign):
            def hook(c, *_):
                at = test_state.INVENTORY + c.r[4]
                c.mem.write(at, 1, c.mem.read(at, 1) + sign * c.r[5])
                return 0

            return hook

        cpu.hooks[test_state.ADD_ITEM] = change(1)
        cpu.hooks[test_state.REMOVE_ITEM] = change(-1)
        cpu.hooks[test_state.EVENT_AP] = lambda *_: 10
        cpu.call(test_state.HELPER, sp=0x801FF000)
        return cpu.mem

    def test_every_level(self):
        known = {i for i, _n, _s in test_state.catalogue(str(ROOT / 'MAIN.EXE'))}
        for area in range(0, 22):
            for version in level_run.versions_for(area):
                with self.subTest(area=area, version=version):
                    state = typical_state.typical(area, version)
                    self.assertLessEqual(set(state.items), known)
                    self.assertIn(state.equipment[0], state.items)
                    self.assertIn(state.equipment[1], state.items)
                    test_state.patch(self.sop, state, self.main)
        self.assertTrue(typical_state.typical(0, 0).is_fresh())

    def test_worn_items_reach_the_save_block(self):
        state = test_state.State({0: 1, 3: 1, 10: 1, 12: 1, 16: 1}, {5}, 0, 6, (3, 12, 16))
        mem = self.run_game(state)
        self.assertEqual(bytes(mem.bytes(test_state.EQUIPPED, 4)), bytes((3, 2, 0, 16)))
        self.assertEqual(mem.read(test_state.INVENTORY + 16, 1), 1)
        # What the area loader picks the costume's model by: 3 is the Pig Suit.
        self.assertEqual(mem.read(test_state.BASE + 0x2E, 2) & 0xF, 3)
        self.assertEqual(mem.read(test_state.EVENTS + 5, 1), test_state.DONE)

    def test_bad_equipment(self):
        for worn in ((10, 10, 0), (0, 13, 0), (0, 10, 3)):
            with self.assertRaises(ValueError):
                test_state.patch(self.sop, test_state.State(equipment=worn), self.main)


if __name__ == '__main__':
    unittest.main()
