"""The small rules behind the level editor's newer tools."""

import os
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


class Outline(unittest.TestCase):
    def test_a_quad_goes_round(self):
        from gui.widgets.texture_panel import outline

        square = [(0, 0), (8, 0), (8, 8), (0, 8)]
        around = {frozenset((square[n], square[(n + 1) % 4])) for n in range(4)}
        for order in ((0, 1, 3, 2), (0, 1, 2, 3), (0, 2, 1, 3), (3, 1, 0, 2)):
            ring = outline([square[n] for n in order])
            self.assertEqual({frozenset((ring[n], ring[(n + 1) % 4])) for n in range(4)}, around, order)
        self.assertEqual(outline([(0, 0), (1, 0), (0, 1)]), [(0, 0), (1, 0), (0, 1)])


class StartRow(unittest.TestCase):
    def test_choices_act_like_a_list(self):
        from gui.level.playtest.playtest import Choices

        row, seen = Choices(), []
        row.currentIndexChanged.connect(lambda *_: seen.append(row.currentData()))
        row.addItem("Arrival", "entry")
        row.addItem("Object", "object", "14.0 Door")
        self.assertEqual((row.count(), row.currentData(), row.findData("object")), (2, "entry", 1))
        row.setCurrentIndex(1)
        self.assertEqual((row.currentText(), seen[-1]), ("Object", "object"))


class Times(unittest.TestCase):
    def test_a_time_reads_like_the_game(self):
        from gui.main_window.gameplay import TimeBox

        box = TimeBox()
        box.setRange(0, 60 * 60 * 30)
        box.setValue(76 * 30)
        self.assertEqual(box.text(), "1'16\"00")
        for value in (0, 1, 29, 30, 1799, 1800, 2289):
            box.setValue(value)
            self.assertEqual(box.valueFromText(box.text()), value)


class Formats(unittest.TestCase):
    def test_native_formats_are_left_alone(self):
        from formats.blender import foreign

        self.assertEqual(Path(foreign.as_native("a/model.glb")), Path("a/model.glb"))
        for kind in ("glb", "obj", "fbx", "dae", "blend"):
            self.assertIn("*." + kind, foreign.file_filter())
        with self.assertRaises(ValueError):
            foreign.as_native("a/model.xyz")


class Paste(unittest.TestCase):
    def test_floor_far_to_the_side_is_another_floor(self):
        from gui.level import clipboard
        from gui.level.scene.axes import view_point

        point = view_point((100, -50, 200))
        floor = {}
        scene = SimpleNamespace(pickup_position=lambda *_a, **_k: (view_point(floor["at"]), 0))
        floor["at"] = (110, 0, 200)
        self.assertEqual(tuple(clipboard.ground(scene, point, 30)), (110, -30, 200))
        floor["at"] = (900, 0, 200)
        self.assertEqual(tuple(clipboard.ground(scene, point, 30)), (100, -50, 200))


class Reveal(unittest.TestCase):
    def test_statuses(self):
        from game.playtest import test_state

        names = [row[1] for row in test_state.STATUSES]
        self.assertIn("Oily Smear", names)
        self.assertEqual(len(names), len(set(names)))


if __name__ == "__main__":
    unittest.main()
