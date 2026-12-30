import tempfile
import unittest
from pathlib import Path
from dataclasses import dataclass
from types import SimpleNamespace
from gui.level.level_undo import LevelUndo


@dataclass
class Record:
    x: int = 0


class Thing:
    def __init__(self, index, record):
        self.index, self.x, self.y, self.z, self.angle, self.placement = index, 0.0, 0.0, 0.0, 0.0, record


class Panel:
    def __init__(self):
        self.records = [Record(), Record()]
        self.scene = SimpleNamespace(
            instances=[Thing(0, self.records[0]), Thing(1, self.records[1])],
            pickups=[],
            placements=list(self.records),
            bindings={},
        )
        self.viewer = SimpleNamespace(selected=0)
        self._placement_dirty = False
        self.rebuilt = []

    def working_files(self):
        return {}

    def stop_event_preview(self):
        pass

    def _refresh_edited_scene(self, selected):
        self.rebuilt.append(selected)


class LevelUndoTests(unittest.TestCase):
    def test_move_undo_redo_keeps_record_identity(self):
        panel = Panel()
        undo = LevelUndo(panel)
        thing, record = panel.scene.instances[0], panel.records[0]
        undo.remember()
        thing.x = 50.0
        record.x = 50
        undo.undo()
        self.assertEqual((thing.x, record.x), (0.0, 0))
        self.assertIs(thing.placement, record)  # links survive
        undo.redo()
        self.assertEqual((thing.x, record.x), (50.0, 50))
        self.assertTrue(panel._placement_dirty)
        self.assertEqual(panel.rebuilt, [0, 0])

    def test_added_pickup_is_removed_by_undo(self):
        panel = Panel()
        undo = LevelUndo(panel)
        undo.remember()
        extra = Record(7)
        panel.scene.pickups.append(extra)
        panel.scene.instances.append(Thing(2, extra))
        undo.undo()
        self.assertEqual(len(panel.scene.instances), 2)
        self.assertEqual(panel.scene.pickups, [])

    def test_an_object_written_into_the_files_is_one_step(self):
        with tempfile.TemporaryDirectory() as folder:
            main, here, there = (str(Path(folder, name)) for name in ("MAIN.EXE", "A00.BIN", "A01.BIN"))
            write = lambda files: [Path(path).write_bytes(data) for path, data in files.items()]
            read = lambda: [Path(path).read_bytes() for path in (main, here, there)]
            write({main: b"main", here: b"here", there: b"there"})
            panel = Panel()
            undo = panel.undo = LevelUndo(panel)
            panel._loading, panel.chunk, panel.levels = False, 4, {(4, 0): "", (5, 0): ""}
            panel.scene.overlay_path, panel.exe_path = here, main
            panel.overlay_for_area = {4: here, 5: there}.get
            panel.working_files = lambda: {path: Path(path).read_bytes() for path in (main, here)}
            panel.write_files, panel.reload_files = write, undo.clear
            moved = []
            undo.remember()
            panel.apply_changes = lambda: moved or (write({here: b"HERE"}), moved.append(1))
            with undo.files():  # a pair: its other half stands in another level
                write({main: b"MAIN", there: b"there and more"})
                undo.clear()  # as reading the level again does
            self.assertEqual(len(undo.undo_stack), 2)
            undo.undo()
            self.assertEqual(read(), [b"main", b"HERE", b"there"])
            undo.undo()
            self.assertEqual(read(), [b"main", b"here", b"there"])
            undo.redo()
            undo.redo()
            self.assertEqual(read(), [b"MAIN", b"HERE", b"there and more"])
            undo.clear()  # the first edit of all, with the archives rewritten in the middle
            with undo.files():
                write({here: b"new"})
                with undo.archives():
                    undo.clear()
                    undo.rebuilt += 1
            self.assertEqual(len(undo.undo_stack), 1)
            undo.undo()
            self.assertEqual(read()[1], b"HERE")
            undo.redo()
            with undo.files():  # read anew by something else
                write({main: b"else"})
                undo.clear()
                undo.rebuilt += 1
            self.assertEqual(undo.undo_stack, [])

    def test_box_edits_coalesce_and_cancelled_drags_leave_nothing(self):
        panel = Panel()
        undo = LevelUndo(panel)
        for _ in range(5):
            undo.remember(("box", 0))
        self.assertEqual(len(undo.undo_stack), 1)
        undo.remember()
        undo.forget_last()
        self.assertEqual(len(undo.undo_stack), 1)


if __name__ == '__main__':
    unittest.main()
