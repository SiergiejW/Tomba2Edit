"""Objects taken out of a level, and the file step that brings them back."""

import os
from pathlib import Path
import struct
import tempfile
import unittest

from game.characters import new_npc
from game.objects import object_copy, pickup_edit, placement, props, removal, signs, warp_posts

EXE = "tomba2/MAIN.EXE"


def read(area):
    return Path(f"tomba2/BIN/{area}.BIN").read_bytes()


def rows(data, exe, area):
    with tempfile.TemporaryDirectory() as folder:
        overlay, main = Path(folder, "A.BIN"), Path(folder, "MAIN.EXE")
        overlay.write_bytes(data), main.write_bytes(exe)
        return [(r.position, r.handler) for r in placement.load_placements(str(overlay), str(main), area)]


@unittest.skipUnless(os.path.isfile(EXE), "needs the extracted disc")
class Removal(unittest.TestCase):
    def setUp(self):
        self.exe = Path(EXE).read_bytes()

    def test_a_table_can_be_emptied_one_by_one(self):
        overlay = read("A05")
        table = placement.find_tables(overlay)[0]
        start, left = table[0].offset, [(r.position, r.handler) for r in table]
        others = [r for r in rows(overlay, self.exe, 5) if r not in left]
        while left:
            overlay = removal.placed(overlay, self.exe, start, 5)
            left.pop(0)
            self.assertEqual(sorted(rows(overlay, self.exe, 5)), sorted(left + others))
        self.assertEqual(overlay[start], placement.END)
        self.assertEqual(len(overlay), len(read("A05")))

    def test_a_deleted_native_object_does_not_come_back_from_the_moved_tables_old_self(self):
        overlay = read("A00")
        post = next(r for t in placement.find_tables(overlay) for r in t if r.handler == signs.HANDLER)
        new, exe = signs.add_sign(overlay, self.exe, post.offset, (1, 2, 3), "Hi")
        before = rows(new, exe, 0)
        first = object_copy.moved_slots(exe)[0][0]
        after = rows(removal.placed(new, exe, first + 3 * placement.RECORD_SIZE, 0), exe, 0)
        self.assertEqual(after, before[:3] + before[4:])

    def test_an_object_two_sections_list_leaves_both(self):
        overlay = read("A08")
        listed = [bytes(overlay[r.offset : r.offset + 20]) for t in placement.find_tables(overlay) for r in t]
        twice = next(
            r
            for t in placement.find_tables(overlay)
            for r in t
            if listed.count(bytes(overlay[r.offset : r.offset + 20])) > 1
        )
        data = bytes(overlay[twice.offset : twice.offset + 20])
        new = removal.placed(overlay, self.exe, twice.offset, 8)
        self.assertNotIn(
            data, [bytes(new[r.offset : r.offset + 20]) for t in placement.find_tables(new) for r in t]
        )

    def test_what_the_editor_made_goes_too(self):
        overlay = read("A00")
        post = next(r for t in placement.find_tables(overlay) for r in t if r.handler == signs.HANDLER)
        new, exe = signs.add_sign(overlay, self.exe, post.offset, (1, 2, 3), "Hi")
        new, exe = warp_posts.add_pair(
            new, exe, object_copy.find(new, exe, signs.HANDLER), ((5, 0, 5), 0), ((9, 0, 9), 0)
        )
        table = object_copy.moved_slots(exe)[0][0]
        prop = props.Prop(18, 1, 1.0, (0, 0, 0))
        new, exe, handler, one = props.add(new, exe, table, (1, 1, 1), prop)
        new, exe, handler, two = props.add(new, exe, table, (2, 2, 2), prop)
        self.assertEqual(len(new_npc.used_blocks(new)), 4)
        at = lambda data, h, slot=None: next(
            r for r in object_copy._rows(data, table) if r.handler == h and slot in (None, r.slot)
        ).offset
        new = removal.placed(new, exe, at(new, handler, one), 0)
        self.assertIsNone(props.read(new, handler, one))
        self.assertEqual(props.read(new, handler, two), prop)
        new = removal.placed(new, exe, at(new, handler, two), 0)
        self.assertEqual(len(new_npc.used_blocks(new)), 3)
        a = next(r.handler for r in object_copy._rows(new, table) if warp_posts.partner(new, r.handler))
        b = warp_posts.partner(new, a)
        new = removal.with_handler(removal.with_handler(new, exe, a), exe, b)
        sign = next(r for r in object_copy._rows(new, table) if signs.custom_text(new, r.handler))
        new = removal.placed(new, exe, sign.offset, 0)
        self.assertEqual(new_npc.used_blocks(new), [])
        self.assertEqual(rows(new, exe, 0), rows(overlay, self.exe, 0))

    def test_scene_records_leave_every_sections_list(self):
        overlay = read("A06")
        lists = {a: new_npc.read_list(overlay, a) for a in new_npc.direct_lists(overlay)}
        first = next(iter(lists))
        record = lists[first][0]
        new = removal.scene_record(overlay, first - new_npc.BASE)
        for address, had in lists.items():
            left = new_npc.read_list(new, address)
            self.assertEqual(
                left, had[: had.index(record)] + had[had.index(record) + 1 :] if record in had else had
            )

    def test_an_emptied_pickup_table_takes_new_ones(self):
        overlay = read("A00")
        found = [t for t in placement.find_pickups(overlay, EXE) if t[0].chest][0]
        for _ in found:
            table = next(t for t in placement.find_pickups(overlay, EXE) if t[0].table == found[0].table)
            overlay = removal.pickup(overlay, self.exe, table[0])
        self.assertEqual(pickup_edit.emptied_tables(overlay, self.exe), {"chest": found[0].table})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "A00.BIN")
            path.write_bytes(overlay)
            left = placement.load_pickups(str(path), EXE)
            record = pickup_edit.new_pickup(
                "chest", left, EXE, overlay_paths=[str(path)], overlay_path=str(path), area=0
            )
        self.assertEqual((record.table, record.index), (found[0].table, 0))
        new, exe, _records = pickup_edit.stage_pickups(overlay, self.exe, left + [record])
        at = (
            struct.unpack_from("<I", exe, pickup_edit._exe_table(exe)[0] + 4 * record.table)[0]
            - placement.OVERLAY_BASE
        )
        self.assertEqual(placement._pickup(new, at).bit, record.bit)
        self.assertEqual(new[at + placement.PICKUP_SIZE], placement.END)


class FileSteps(unittest.TestCase):
    def test_other_changes_are_kept_and_clashes_refused(self):
        from gui.level.level_undo import FileStep

        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "A.BIN"))
            step = FileStep({path: b"abcdef"}, {path: b"abXYef"})
            Path(path).write_bytes(b"abXYef")
            self.assertEqual(step.undone(), {path: b"abcdef"})
            Path(path).write_bytes(b"QbXYef")
            self.assertEqual(step.undone(), {path: b"Qbcdef"})
            Path(path).write_bytes(b"abXZef")
            with self.assertRaises(ValueError):
                step.undone()
            Path(path).write_bytes(b"abcdef")
            self.assertEqual(step.flipped().undone(), {path: b"abXYef"})


if __name__ == "__main__":
    unittest.main()
