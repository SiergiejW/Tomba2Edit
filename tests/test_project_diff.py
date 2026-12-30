"""Splitting, comparing and merging projects, on small made-up game files."""

import json
import os
import tempfile
import unittest

from formats.archive import project_diff as diff
from formats.archive import repacker


def game(files=None, shared=None, img=None, programs=None, levels=2):
    """files: {(level, index): (id, bytes)}; every level uses the same shared files."""
    files = {(0, 0): (13, b"AAAA" * 8), (0, 1): (8, b"BBBB" * 4), (1, 0): (7, b"CCCC" * 9)} | (files or {})
    shared = shared or [b"SHARED-1", b"SHARED-2" * 3]
    img = {0: b"\1" * 0x800, 1: b"\2" * 0x1000} | (img or {})
    dat, image, chunks = bytearray(), bytearray(), []
    for level in range(levels):
        start, pointers, index = len(dat), [], 0
        while (level, index) in files:
            identity, data = files[level, index]
            pointers.append((identity, len(dat) - start))
            dat += data + bytes(-len(data) % 4)
            index += 1
        dat += bytes(-len(dat) % 0x800)
        first = len(image)
        image += img.get(level, b"")
        chunks.append(
            dict(img_start=first, img_end=len(image), dat_start=start, dat_end=len(dat), sdat_pointers=pointers)
        )
    ranges = []
    for data in shared:
        ranges.append((len(dat), len(dat) + len(data)))
        dat += data + bytes(-len(data) % 0x800)
    for chunk in chunks:
        chunk["trail_ranges"] = list(ranges)
    out = dict(zip(diff.DATA, (bytes(dat), repacker.build_idx_bytes(chunks), bytes(image))))
    return diff.Game(out | {"MAIN.EXE": bytes(64), "A00.BIN": bytes(range(64))} | (programs or {}))


class ProjectDiff(unittest.TestCase):
    def test_putting_the_parts_together_gives_the_same_files(self):
        base = game()
        self.assertEqual(diff.with_changes(base, {}), base.files)

    def test_a_longer_file_is_one_difference(self):
        base, other = game(), game({(0, 0): (13, b"longer" * 500)})
        self.assertEqual(list(diff.differences(base, other)), [("file", 0, 0)])

    def test_restoring_every_part_gives_the_original(self):
        base = game()
        other = game({(0, 0): (13, b"longer" * 500), (1, 1): (9, b"new!")}, [b"x" * 3000, b"SHARED-2" * 3], levels=3)
        back = {key: before for key, (before, _after) in diff.differences(base, other).items()}
        self.assertEqual(diff.with_changes(other, back), base.files)

    def test_changes_in_different_parts_are_joined(self):
        base = game()
        mine = game({(0, 0): (13, b"mine" * 700)})
        theirs = game({(1, 0): (7, b"them" * 9)}, img={1: b"\3" * 0x1800})
        changes, conflicts = diff.merge(base, mine, theirs)
        self.assertEqual(conflicts, {})
        merged = diff.Game(diff.with_changes(mine, changes))
        self.assertEqual(merged.parts["file", 0, 0][1], b"mine" * 700)
        self.assertTrue(merged.parts["file", 1, 0][1].startswith(b"them" * 9))
        self.assertEqual(merged.parts["img", 1], b"\3" * 0x1800)

    def test_one_program_changed_in_two_places(self):
        def edited(at):
            data = bytearray(range(64))
            data[at] = 0xFF
            return game(programs={"A00.BIN": bytes(data)})

        changes, conflicts = diff.merge(game(), edited(4), edited(40))
        self.assertEqual(conflicts, {})
        self.assertEqual([n for n, b in enumerate(changes["program", "A00.BIN"]) if b != n], [4, 40])
        changes, conflicts = diff.merge(game(), edited(4), edited(5))
        self.assertEqual((changes, list(conflicts)), ({}, [("program", "A00.BIN")]))

    def test_the_same_change_is_not_a_conflict(self):
        same = game({(0, 1): (8, b"same" * 4)})
        self.assertEqual(diff.merge(game(), same, same), ({}, {}))

    def test_a_new_level_is_one_part(self):
        base, other = game(), game({(2, 0): (8, b"level" * 4)}, levels=3)
        changes, conflicts = diff.merge(base, game({(0, 1): (8, b"mine" * 4)}), other)
        self.assertEqual((list(changes), conflicts), ([("level", 2)], {}))
        merged = diff.Game(diff.with_changes(game(), changes))
        self.assertEqual(diff.differences(other, merged), {})

    def test_a_program_the_project_does_not_have_is_unchanged(self):
        other = game()
        del other.parts["program", "A00.BIN"]
        self.assertEqual(diff.differences(game(), other), {})

    def test_merging_dictionaries(self):
        self.assertEqual(diff.merge_dicts({"a": 1, "b": 2}, {"a": 5, "b": 2}, {"a": 1, "c": 3}), {"a": 5, "c": 3})
        self.assertIsNone(diff.merge_dicts({"a": 1}, {"a": 2}, {"a": 3}))

    def test_writing_into_a_project_folder(self):
        base, other = game(), game({(0, 0): (13, b"other" * 600)}, programs={"A01.BIN": b"1234"})
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "cd"))
            manifest = {"cd_folder": "cd", "main_exe": "MAIN.EXE", "overlays": ["BIN/A00.BIN"]}
            with open(os.path.join(folder, diff.MANIFEST), "w", encoding="utf-8") as f:
                json.dump(manifest, f)
            diff.write_files(folder, base.files)
            self.assertEqual(diff.differences(base, diff.read_project(folder)), {})
            diff.write_files(folder, other.files)
            self.assertEqual(diff.differences(other, diff.read_project(folder)), {})


class Texts(unittest.TestCase):
    def packed(self, *texts):
        from formats.text import txtd_packer

        entries = [{"adr": 0, "extra": n, "text": text + "{$FF}"} for n, text in enumerate(texts)]
        entries.append({"adr": 0xFFFF, "extra": 0xFFFF, "text": "END!"})
        return txtd_packer.pack_txtd(
            {
                "master_headers": [{"adr": 0, "extra": 0}],
                "entries": [{"master_adr": 0, "entry_amount": len(entries), "entries": entries}],
            }
        )

    def texts(self, data):
        return [e["text"] for e in diff.text_entries(diff.TXTD, diff.read_texts(diff.TXTD, data))][:2]

    def test_different_entries_are_joined(self):
        base, mine, theirs = self.packed("One", "Two"), self.packed("Mine", "Two"), self.packed("One", "Their text")
        merged = diff.merge_texts(diff.TXTD, base, mine, theirs)
        self.assertEqual(self.texts(merged), ["Mine{$FF}", "Their text{$FF}"])

    def test_the_same_entry_is_a_conflict(self):
        base, mine, theirs = self.packed("One", "Two"), self.packed("Mine", "Two"), self.packed("Theirs", "Two")
        self.assertIsNone(diff.merge_texts(diff.TXTD, base, mine, theirs))


if __name__ == "__main__":
    unittest.main()
