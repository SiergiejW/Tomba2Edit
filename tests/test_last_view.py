"""A project opens on what it was saved with."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtGui import QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import QApplication, QTreeView

from gui.main_window.last_view import pick, tree_path


class LastViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tree(self, *rows):
        tree, model = QTreeView(), QStandardItemModel()
        for name, children in rows:
            item = QStandardItem(name)
            for child in children:
                item.appendRow(QStandardItem(child))
            model.appendRow(item)
        tree.setModel(model)
        self.addCleanup(tree.deleteLater)
        return tree

    def test_a_row_is_found_again_also_when_it_moved(self):
        tree = self.tree(("A", "xy"), ("B", "xy"))
        self.assertIsNone(tree_path(tree))
        self.assertTrue(pick(tree, [[1, "B"], [1, "y"]]))
        path = tree_path(tree)
        self.assertEqual(path, [[1, "B"], [1, "y"]])
        moved = self.tree(("New", "xy"), ("A", "xy"), ("B", "zxy"))
        self.assertTrue(pick(moved, path))
        self.assertEqual(tree_path(moved), [[2, "B"], [2, "y"]])

    def test_a_row_that_is_gone_picks_nothing(self):
        tree = self.tree(("A", "xy"))
        self.assertFalse(pick(tree, [[1, "B"], [0, "x"]]))
        self.assertFalse(pick(tree, None))
        self.assertIsNone(tree_path(tree))


if __name__ == "__main__":
    unittest.main()
