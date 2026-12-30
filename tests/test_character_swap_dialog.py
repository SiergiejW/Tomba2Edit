"""The character window: one set of ticks for every body, and tables shown whole."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import unittest
from unittest.mock import patch
from game.characters import body_parts, costume_originals, costumes

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'
FILES = dict(exe='MAIN.EXE', dat='CD/TOMBA2.DAT', idx='CD/TOMBA2.IDX', img='CD/TOMBA2.IMG', a0f='BIN/A0F.BIN')


@unittest.skipUnless(all((ROOT / f).is_file() for f in FILES.values()), 'Local US retail required')
class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication, QWidget
        from game.characters import character_swap as cs
        from gui.dialogs import character_swap_dialog as module

        cls.app = QApplication.instance() or QApplication([])

        class Host(QWidget):
            def overlay_for_area(self, chunk):
                return chunk < 26

        paths = {k: ROOT / f for k, f in FILES.items()}
        exe, dat, idx = (paths[k].read_bytes() for k in ('exe', 'dat', 'idx'))
        sources = [body_parts.installed(exe, dat, idx, 0), costume_originals.tabby(dat, idx, paths['a0f'].read_bytes())]
        cls.host = Host()
        with patch.object(module.CharacterSwapDialog, '_refresh_preview', lambda *a, **k: None):
            cls.dialog = module.CharacterSwapDialog(
                cls.host, paths, sources, costumes.costume_skeletons(exe, dat, idx)
            )
        cls.dialog._refresh_preview = lambda *a, **k: None
        cls.cs = cs

    def test_ticks_stay_when_another_body_is_picked(self):
        d = self.dialog
        d.source_box.setCurrentIndex(1)
        d.merge.setChecked(False)
        d.dress.setChecked(True)
        d._dress_colours[0] = (200, 30, 30)
        d.skeleton_box.setCurrentIndex(1)
        d.source_box.setCurrentIndex(0)
        self.assertEqual((d.merge.isChecked(), d.dress.isChecked()), (False, True))
        self.assertFalse(d.plan_for(self.cs.COSTUMES[0]).merge_extras)
        self.assertEqual(d.skeleton_box.currentIndex(), 0)  # the skeleton is each body's own
        d.source_box.setCurrentIndex(1)
        self.assertEqual((d.skeleton_box.currentIndex(), d._dress_colours), (1, {0: (200, 30, 30)}))

    def test_tables_show_every_row(self):
        d = self.dialog
        d.show()
        self.app.processEvents()
        for table in (d.bones, d.costumes, d.others):
            last = table.visualRect(table.model().index(table.rowCount() - 1, 0))
            self.assertGreater(last.height(), 0)
            self.assertLessEqual(last.bottom(), table.viewport().height())
        from PyQt6.QtCore import QPoint

        top = lambda w: w.mapTo(d, QPoint(0, 0)).y()
        self.assertLess(top(d.merge), top(d.bones))
        self.assertLess(top(d.bones), top(d.costumes))
        self.assertLess(top(d.costumes), top(d.others))
        d.hide()


if __name__ == '__main__':
    unittest.main()
