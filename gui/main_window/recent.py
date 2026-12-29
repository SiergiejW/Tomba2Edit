"""The recently opened projects and ROMs at the bottom of the File menu."""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMessageBox
from gui.i18n import tr as _tr

PROJECTS = "recent/projects"
ROMS = "recent/roms"
LIMIT = 5
FOLDER_WIDTH = 260  # pixels


def _same(a, b):
    return os.path.normcase(a) == os.path.normcase(b)


def paths(settings, key):
    found = settings.value(key) or []
    # The registry gives a list of one back as a plain string.
    return [found] if isinstance(found, str) else list(found)


def remember(settings, key, path):
    path = os.path.abspath(path)
    rest = [p for p in paths(settings, key) if not _same(p, path)]
    settings.setValue(key, [path, *rest][:LIMIT])


def forget(settings, key, path):
    settings.setValue(key, [p for p in paths(settings, key) if not _same(p, path)])


def _open(window, key, path):
    if not os.path.exists(path):
        forget(window._theme_settings, key, path)
        QMessageBox.warning(
            window,
            _tr("File not found"),
            _tr("{0} no longer exists and was removed from the list.").format(path),
        )
    elif key == ROMS:
        window.open_iso_dialog(path=path)
    elif os.path.isdir(path):
        window.open_folder_dialog(path)
    else:
        window.open_project_file(path)


def add_to_menu(window, menu):
    """Put both sections at the end of `menu`, filled each time it opens."""
    end = menu.addSeparator()
    added = []

    def insert(action):
        menu.insertAction(end, action)
        added.append(action)

    def refresh():
        for action in added:
            menu.removeAction(action)
            action.deleteLater()
        added.clear()
        for key, title in ((PROJECTS, _tr("Recent Projects")), (ROMS, _tr("Recent ROMs"))):
            recent = paths(window._theme_settings, key)
            if not recent:
                continue
            line = QAction(menu)
            line.setSeparator(True)
            insert(line)
            # Not addSection(): a style sheet draws that as a bare line.
            header = QAction(title, menu)
            header.setEnabled(False)
            insert(header)
            for path in recent:
                folder, name = os.path.split(path)
                folder = menu.fontMetrics().elidedText(folder, Qt.TextElideMode.ElideMiddle, FOLDER_WIDTH)
                action = QAction(f"{name}\t{folder}".replace("&", "&&"), menu)
                action.setStatusTip(path)
                action.triggered.connect(lambda _=False, k=key, p=path: _open(window, k, p))
                insert(action)

    menu.aboutToShow.connect(refresh)
