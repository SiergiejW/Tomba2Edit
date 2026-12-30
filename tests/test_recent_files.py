"""The recent projects and ROMs in the File menu."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu
from gui.main_window import recent

app = QApplication.instance() or QApplication([])


class Window(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self._theme_settings, self.opened = settings, []

    def open_iso_dialog(self, path=None):
        self.opened.append(("rom", path))

    def open_folder_dialog(self, folder=None):
        self.opened.append(("folder", folder))

    def open_project_file(self, path=None):
        self.opened.append(("project", path))


class RecentFiles(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.settings = QSettings(str(self.root / "ui.ini"), QSettings.Format.IniFormat)
        self.window = Window(self.settings)
        self.menu = QMenu(self.window)
        self.menu.addAction("Open")
        recent.add_to_menu(self.window, self.menu)
        self.menu.addAction("Exit")

    def file(self, name):
        path = self.root / name
        path.write_text("x")
        return str(path)

    def rows(self):
        self.menu.aboutToShow.emit()
        return [a for a in self.menu.actions() if not a.isSeparator()]

    def names(self):
        return [a.text().split("\t")[0] for a in self.rows()]

    def test_newest_first_once_each_and_no_more_than_the_limit(self):
        for number in [*range(recent.LIMIT + 2), 3]:
            recent.remember(self.settings, recent.ROMS, str(self.root / f"{number}.cue"))
        found = [Path(p).stem for p in recent.paths(self.settings, recent.ROMS)]
        self.assertEqual(found, ["3", "6", "5", "4", "2"])

    def test_sections_show_only_when_filled(self):
        self.assertEqual(self.names(), ["Open", "Exit"])
        recent.remember(self.settings, recent.ROMS, self.file("a & b.cue"))
        self.assertEqual(self.names(), ["Open", "Recent ROMs", "a && b.cue", "Exit"])
        recent.remember(self.settings, recent.PROJECTS, self.file("p.t2p"))
        self.assertEqual(
            self.names(), ["Open", "Recent Projects", "p.t2p", "Recent ROMs", "a && b.cue", "Exit"]
        )

    def test_each_kind_opens_its_own_way(self):
        project, folder, rom = self.file("p.t2p"), str(self.root), self.file("r.cue")
        for key, path in ((recent.PROJECTS, project), (recent.PROJECTS, folder), (recent.ROMS, rom)):
            recent.remember(self.settings, key, path)
        for action in self.rows()[1:-1]:
            action.trigger()
        self.assertEqual(self.window.opened, [("folder", folder), ("project", project), ("rom", rom)])

    def test_a_missing_file_leaves_the_list(self):
        recent.remember(self.settings, recent.ROMS, str(self.root / "gone.cue"))
        with patch.object(recent.QMessageBox, "warning") as warning:
            self.rows()[2].trigger()
        warning.assert_called_once()
        self.assertEqual(self.names(), ["Open", "Exit"])
        self.assertEqual(self.window.opened, [])


if __name__ == "__main__":
    unittest.main()
