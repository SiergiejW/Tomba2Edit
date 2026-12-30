"""Copies of placed objects: each table the game's walker names can grow."""

import os
import struct
import unittest

from game.characters import new_npc
from game.objects import object_copy, placement, signs, warp_posts

EXE = "tomba2/MAIN.EXE"
AREAS = ("A00", "A01", "A05", "A06", "A08")


@unittest.skipUnless(os.path.isfile(EXE), "needs the extracted disc")
class CopyPlacement(unittest.TestCase):
    def test_every_table_is_named_by_the_game_and_grows(self):
        with open(EXE, "rb") as source:
            exe = source.read()
        for area in AREAS:
            with open(f"tomba2/BIN/{area}.BIN", "rb") as source:
                overlay = source.read()
            for table in placement.find_tables(overlay):
                record = table[-1]
                new, new_exe = object_copy.copy_placement(overlay, exe, record.offset, record.position)
                moved = max(object_copy.moved_slots(new_exe))[0]
                grown = [r for r in placement.find_tables(new) if r[0].offset == moved]
                self.assertEqual(len(grown[0]), len(table) + 1, (area, hex(table[0].offset)))
                last = grown[0][-1]
                self.assertEqual((last.position, last.handler), (record.position, record.handler))
                old = placement.OVERLAY_BASE + table[0].offset
                self.assertNotIn(old, [a for a, _ in object_copy._references(new_exe)])
                # a second copy stays in the same slot
                again, again_exe = object_copy.copy_placement(
                    new, new_exe, grown[0][0].offset, record.position
                )
                self.assertEqual(again_exe, new_exe)
                self.assertEqual(len(again), len(new))

    def test_a_copy_joins_the_table_of_the_section_it_stands_in(self):
        with open(EXE, "rb") as source:
            exe = source.read()
        with open("tomba2/BIN/A06.BIN", "rb") as source:
            overlay = source.read()
        tables = [t for t in placement.find_tables(overlay) if len(t) > 5]
        entrance = next(t for t in tables if any(r.position == (27191, -1704, 20632) for r in t))
        other = next(t for t in tables if t is not entrance)
        new, new_exe = object_copy.copy_placement(overlay, exe, other[0].offset, (27191, -1700, 20600))
        moved = object_copy.moved_slots(new_exe)[0][0]
        rows = object_copy._rows(new, moved)
        self.assertEqual((len(rows), rows[0].position), (len(entrance) + 1, entrance[0].position))
        self.assertEqual((rows[-1].handler, rows[-1].position), (other[0].handler, (27191, -1700, 20600)))

    def test_signpost_with_its_own_text(self):
        with open(EXE, "rb") as source:
            exe = source.read()
        with open("tomba2/BIN/A00.BIN", "rb") as source:
            overlay = source.read()
        post = next(r for t in placement.find_tables(overlay) for r in t if r.handler == signs.HANDLER)
        new, new_exe = signs.add_sign(overlay, exe, post.offset, (1, 2, 3), "Hi!\nBye.")
        mine = [
            r for t in placement.find_tables(new) for r in t if signs.custom_text(new, r.handler) is not None
        ]
        self.assertEqual((mine[0].slot, mine[0].position), (signs.OWN_SLOT, (1, 2, 3)))
        self.assertEqual(signs.custom_text(new, mine[0].handler), "Hi!\nBye.")
        edited = signs.set_text(new, mine[0].handler, "Later.")
        self.assertEqual(signs.custom_text(edited, mine[0].handler), "Later.")
        with self.assertRaises(ValueError):
            signs.encode("x" * 41)

    def test_warp_posts_point_at_each_other(self):
        with open(EXE, "rb") as source:
            exe = source.read()
        with open("tomba2/BIN/A00.BIN", "rb") as source:
            overlay = source.read()
        post = next(r for t in placement.find_tables(overlay) for r in t if r.handler == signs.HANDLER)
        new, new_exe = warp_posts.add_pair(overlay, exe, post.offset, ((10, 500, 30), 1), ((90, 700, 80), 2))
        mine = [
            r for t in placement.find_tables(new) for r in t if warp_posts.partner(new, r.handler) is not None
        ]
        self.assertEqual([r.position for r in mine], [(10, 500, 30), (90, 700, 80)])
        for here, there in (mine, mine[::-1]):
            self.assertEqual(warp_posts.partner(new, here.handler), there.handler)
            self.assertFalse(new_npc.is_generated(new, here.handler))
            at = here.handler - new_npc.BASE + warp_posts.DATA_AT
            x, y, z = struct.unpack_from("<3i", new, at)
            self.assertEqual((x >> 16, (y >> 16) + warp_posts.LANDING, z >> 16), there.position)
        mine[0].x = 40
        moved = warp_posts.refresh(new, mine, lambda _position: 7)
        at = mine[1].handler - new_npc.BASE + warp_posts.DATA_AT
        self.assertEqual((struct.unpack_from("<i", moved, at)[0] >> 16, moved[at + 12]), (40, 7))


if __name__ == "__main__":
    unittest.main()
