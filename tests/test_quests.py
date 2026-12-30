"""The quest table: moving quests in the pause menu and finding where the game uses them."""

from pathlib import Path
import struct
import unittest

from game.builds import game_build
from game.events import quests
from game.events.quests import NO_PLACE, Quest

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "tomba2/MAIN.EXE"


def quest(number, right, order):
    return Quest(number, right, 0, 2, order, 0, 0, 0)


class Order(unittest.TestCase):
    def setUp(self):
        self.quests = [quest(1, False, 0), quest(2, False, 1), quest(3, False, 2), quest(4, True, 0)]
        self.quests.append(quest(5, True, NO_PLACE))

    def order(self, right, quests_):
        column = [q for q in quests_ if q.right_column == right and q.order != NO_PLACE]
        return [q.number for q in sorted(column, key=lambda q: q.order)]

    def test_move_within_a_column(self):
        self.assertEqual(self.order(False, quests.moved(self.quests, 3, False, 0)), [3, 1, 2])

    def test_move_to_the_other_column_closes_the_gap(self):
        out = quests.moved(self.quests, 1, True, None)
        self.assertEqual(self.order(True, out), [4, 1])
        self.assertEqual([q.order for q in out if not q.right_column], [0, 1])

    def test_a_quest_without_a_place_stays(self):
        self.assertIsNone(quests.moved(self.quests, 5, False, 0))
        self.assertEqual(quests.moved(self.quests, 1, True, 0)[4].order, NO_PLACE)


class Calls(unittest.TestCase):
    def test_the_number_is_found_in_the_delay_slot_or_before(self):
        jal, nop = 0x0C010000, 0
        self.assertEqual(quests._argument([jal, 0x24040007], 0), (7, 1))
        self.assertEqual(quests._argument([0x24040009, nop, jal, nop], 2), (9, 0))

    def test_a_loaded_number_is_not_guessed(self):
        self.assertIsNone(quests._argument([0x24040009, 0x90440000, 0x0C010000, 0], 2))

    def test_the_register_an_instruction_changes(self):
        self.assertEqual(quests._written(0x8C420000), 2)  # lw v0, 0(v0)
        self.assertEqual(quests._written(0x00431021), 2)  # addu v0, v0, v1
        self.assertIsNone(quests._written(0xA0430000))  # sb v1, 0(v0)

    def test_change_refuses_a_changed_program(self):
        use = quests.Use("A00.BIN", 0, quests.START, 7, 4, True)
        self.assertEqual(quests.change_use(struct.pack("<4H", 18, 0, 7, 0), use, 9)[4:6], b"\x09\0")
        with self.assertRaises(ValueError):
            quests.change_use(bytes(8), use, 9)


class Releases(unittest.TestCase):
    def tearDown(self):
        game_build.use(None)

    def test_every_language_has_the_same_places(self):
        found = {}
        for name in ("us-retail", "eu-retail", "de-retail", "jp-retail"):
            folder = ROOT / "work/version_support" / name
            if not (folder / "BIN/A00.BIN").exists():
                self.skipTest("Local releases required")
            game_build.use(str(folder / "MAIN.EXE"))
            programs = {p.name: p.read_bytes() for p in (folder / "BIN").glob("A??.BIN")}
            uses = quests.find_uses((folder / "MAIN.EXE").read_bytes(), programs)
            found[name] = sorted((u.image, u.kind, u.quest) for rows in uses.values() for u in rows)
        for name, places in found.items():
            self.assertEqual(places, found["us-retail"], name)


@unittest.skipUnless(EXE.exists() and (ROOT / "tomba2/BIN/A00.BIN").exists(), "Local US retail required")
class Retail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        game_build.use(str(EXE))
        cls.exe = EXE.read_bytes()
        cls.quests, cls.amounts = quests.read(cls.exe)

    def test_writing_what_was_read_changes_nothing(self):
        self.assertEqual(len(self.quests), quests.COUNT)
        self.assertEqual(quests.write(self.exe, self.quests, self.amounts), self.exe)

    def test_ap_amounts(self):
        self.assertEqual((self.amounts[0], self.amounts[2], self.amounts[15]), (0, 2000, 100000))

    def test_uses_in_the_town(self):
        overlay = (ROOT / "tomba2/BIN/A00.BIN").read_bytes()
        uses = quests.find_uses(self.exe, {"A00.BIN": overlay})
        kinds = {(u.kind, u.image) for u in uses[4]}
        self.assertIn((quests.START, "MAIN.EXE"), kinds)
        self.assertIn((quests.COMPLETE, "A00.BIN"), kinds)
        house = [u for u in uses[69] if u.kind == quests.START and u.image == "A00.BIN"]
        found = quests.objects_of(self.exe, overlay, house)
        self.assertTrue(any(record.handler == 0x80138FC8 for rows in found.values() for record, _tests in rows))


class NewQuest(unittest.TestCase):
    def test_the_unused_record_goes_last(self):
        rows = [quest(n, n > 40, n - 41 if n > 40 else n - 1) for n in range(1, 139)]
        self.assertIsNone(quests.free(rows))
        rows[quests.FREE - 1] = quest(quests.FREE, True, NO_PLACE)
        self.assertEqual(quests.free(rows), quests.FREE)
        out = quests.with_new(rows)
        self.assertEqual(out[quests.FREE - 1].order, 98)
        self.assertIsNone(quests.free(out))
        self.assertEqual([a for a, b in zip(out, rows) if a != b], [out[quests.FREE - 1]])


if __name__ == "__main__":
    unittest.main()
