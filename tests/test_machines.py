"""Swings, barrels, plants and blocks put into the levels whose program runs them."""

import unittest
from pathlib import Path

from game.builds import game_build
from game.characters import new_npc
from game.levels import new_levels
from game.objects import machines, object_copy, placement, removal
from tests.test_warp_doors import load_delays

GAME = Path(__file__).resolve().parents[1] / "tomba2"
AREAS = "0123456789ABCDEFGHIJKL"


def read(area):
    return (GAME / f"BIN/A0{AREAS[area]}.BIN").read_bytes()


@unittest.skipUnless((GAME / "BIN/A00.BIN").exists(), "needs the extracted game")
class Machines(unittest.TestCase):
    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        self.exe = (GAME / "MAIN.EXE").read_bytes()

    def table(self, area):
        return new_levels.object_tables(self.exe, area)[0][0] - placement.OVERLAY_BASE

    def test_the_code_waits_for_what_it_loads(self):
        base = new_npc.BASE + new_npc.BLOCKS_AT
        for family in (machines.MOVES, machines.GROWS, machines.SUMMIT):
            code = machines._code(base, family)
            self.assertLessEqual(len(code), family.rows)
            self.assertEqual(load_delays(code, base), [], family.letter)

    def test_each_goes_in_and_reads_back(self):
        """At the height the editor gives, which is no whole number."""
        for machine in machines.ALL:
            with self.subTest(machine=machine.key, area=machine.area):
                overlay = read(machine.area)
                chosen = machines.Choice(640, None, False)
                new, _exe, handler = machines.add(
                    overlay,
                    self.exe,
                    self.table(machine.area),
                    (4000, -1000.4, 4000),
                    3,
                    machine,
                    30.5,
                    chosen,
                )
                self.assertIs(machines.read(new, handler), machine)
                if machine.key == "lift":
                    self.assertEqual(machines.choice(new, handler).reach, 640)
                if machine.key == "bundle":
                    self.assertFalse(machines.choice(new, handler).burns)
                self.assertEqual(len(new_npc.used_blocks(new)), 1)
                record = next(r for t in placement.find_tables(new) for r in t if r.handler == handler)
                self.assertEqual(record.position, (4000, -1000, 4000))
                self.assertEqual(
                    new_npc.used_blocks(removal.placed(new, _exe, record.offset, machine.area)), []
                )

    def test_blocks_keep_what_is_hidden_in_them(self):
        overlay, exe, handlers = read(5), self.exe, []
        stone = next(m for m in machines.ALL if m.key == "stone")
        ice = next(m for m in machines.ALL if m.key == "ice")
        table = self.table(5)
        for n, (machine, gift) in enumerate(((stone, (30, 700)), (ice, None), (ice, (31, 702)))):
            overlay, exe, handler = machines.add(
                overlay, exe, table, (3000 + 500 * n, 0, 0), 0, machine, 0, machines.Choice(0, gift)
            )
            table = object_copy.moved_slots(exe)[0][0] if object_copy.moved_slots(exe) else table
            handlers.append(handler)
        self.assertEqual([machines.choice(overlay, h).gift for h in handlers], [(30, 700), None, (31, 702)])
        self.assertEqual(machines.gifts(overlay), {700, 702})
        again, free = machines.renumber(overlay, 900)
        self.assertEqual((machines.gifts(again), free), ({900, 901}, 902))
        self.assertEqual(len(new_npc.used_blocks(overlay)), 1)

    def test_a_block_holds_five_and_the_sixth_starts_another(self):
        overlay, exe, rope = read(0), self.exe, next(m for m in machines.ALL if m.key == "rope")
        table = self.table(0)
        for n in range(6):
            overlay, exe, _handler = machines.add(overlay, exe, table, (n * 100, 0, 0), 0, rope)
            table = object_copy.moved_slots(exe)[0][0]
        self.assertEqual(len(new_npc.used_blocks(overlay)), 2)


if __name__ == "__main__":
    unittest.main()
