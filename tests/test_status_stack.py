"""The message stack in the level view's corner."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QWidget

from gui.level.drawing import status_stack as module

app = QApplication.instance() or QApplication([])


class Stack(unittest.TestCase):
    def setUp(self):
        self.view = QWidget()
        self.view.resize(400, 300)
        self.stack = module.StatusStack(self.view)
        self.now = 100.0
        clock = patch.object(module.time, "monotonic", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def run_for(self, seconds):
        for _ in range(round(seconds / 0.05)):
            self.now += 0.05
            self.stack._tick()

    def texts(self):
        return [label.text() for label in self.stack.labels]

    def test_newest_on_top_and_tight(self):
        self.stack.show("one")
        self.stack.show("two")
        top, under = self.stack.labels
        self.assertEqual(self.texts(), ["two", "one"])
        self.assertEqual(under.y(), top.y() + top.height() + module.GAP)

    def test_a_pushed_message_fades_after_a_second_and_goes_after_three(self):
        self.stack.show("one")
        self.stack.show("two")
        old = self.stack.labels[1]
        self.run_for(0.9)
        self.assertEqual(old.fade.opacity(), 1.0)
        self.run_for(1.1)
        self.assertAlmostEqual(old.fade.opacity(), 0.5, delta=0.06)
        self.run_for(1.1)
        self.assertEqual(self.texts(), ["two"])  # still loading: it stays
        self.run_for(30)
        self.assertEqual(self.texts(), ["two"])

    def test_six_at_most(self):
        for n in range(9):
            self.stack.show(str(n))
        self.assertEqual(self.texts(), ["8", "7", "6", "5", "4", "3"])

    def test_done_fades_by_itself(self):
        self.stack.show("done", done=True)
        self.run_for(module.DONE + module.FADE + 0.1)
        self.assertEqual(self.texts(), [])
        self.assertFalse(self.stack._timer.isActive())

    def test_same_text_is_not_stacked(self):
        self.stack.show("a", done=True)
        self.run_for(5)
        self.stack.show("a", done=True)
        self.assertEqual(self.texts(), ["a"])
        self.assertEqual(self.stack.labels[0].fade.opacity(), 1.0)

    def test_a_blocked_window_does_not_use_up_the_time(self):
        self.stack.show("one")
        self.stack.show("two")
        self.now += 10
        self.stack._tick()
        self.assertEqual(self.texts(), ["two", "one"])


if __name__ == "__main__":
    unittest.main()
