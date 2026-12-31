"""The level map's reading of the programs, and the text file of an exported patch."""

import struct
import unittest

from game.levels import level_map
from game.levels.level_map import Way
from game.objects import warps
from gui.dialogs import mod_details


def li(register, value):
    return 0x24000000 | register << 16 | value


class Coded(unittest.TestCase):
    def program(self, *words):
        return struct.pack(f"<{len(words)}I", *words)

    def store(self, base, register):
        high = (warps.DESTINATION + 0x8000) >> 16
        return 0x3C000000 | base << 16 | high, 0xA4000000 | base << 21 | register << 16 | warps.DESTINATION & 0xFFFF

    def test_a_fixed_destination_is_read(self):
        lui, sh = self.store(3, 2)
        self.assertEqual(level_map.coded(self.program(lui, li(2, 0x80C), sh)), {(8, 12)})

    def test_a_changed_register_does_not_count(self):
        lui, sh = self.store(3, 2)
        load = 0x94000000 | 4 << 21 | 2 << 16  # lhu v0, 0(a0)
        self.assertEqual(level_map.coded(self.program(lui, li(2, 0x80C), load, sh)), set())

    def test_another_address_does_not_count(self):
        lui, sh = self.store(3, 2)
        self.assertEqual(level_map.coded(self.program(lui, li(2, 0x80C), sh + 2)), set())


class DeadEnds(unittest.TestCase):
    def test_levels_without_a_way_in_or_out(self):
        ways = [Way(4, 5, 0, level_map.OBJECT, None), Way(5, 4, 0, level_map.EDGE, None), Way(5, 6, 0, level_map.MADE, None)]
        self.assertEqual(level_map.dead_ends([4, 5, 6, 7], ways), ([6, 7], [7]))


class Readme(unittest.TestCase):
    def test_the_details_and_the_disc_are_in_it(self):
        about = {"title": "Pigs", "version": "1.1", "author": "Someone", "description": "More pigs."}
        text = mod_details.readme(about, "pigs.xdelta", "Tomba! 2 (USA)", "ab" * 16)
        for part in ("Pigs", "Version 1.1", "By Someone", "More pigs.", "Tomba! 2 (USA)", "ab" * 16, "pigs.xdelta"):
            self.assertIn(part, text)

    def test_the_file_name(self):
        self.assertEqual(mod_details.file_name({"title": "Pigs: 2/3?", "version": "1.0"}), "Pigs 23 1.0")
        self.assertEqual(mod_details.file_name({}), "")


if __name__ == "__main__":
    unittest.main()
