"""The one-line description in the level tab's top row."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])
from gui.level.level_panel import StatusLine


class OneLine(unittest.TestCase):
    def test_a_traceback_does_not_make_the_row_taller(self):
        label = StatusLine("Ready")
        one = label.sizeHint().height()
        label.setText("Level loading failed.\n" + "  File \"x.py\", line 1\n" * 30)
        self.assertEqual(label.sizeHint().height(), one)
        self.assertEqual(label.minimumSizeHint().height(), one)
        self.assertIn("line 1", label.toolTip())


if __name__ == "__main__":
    unittest.main()
