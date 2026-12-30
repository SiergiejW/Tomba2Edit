"""Adding a level made from another one, and changing or removing it (game/levels/new_levels.py)."""

import json
import os
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
)

from formats.archive import project_file
from game.levels import new_levels
from game.objects import warp_doors, warp_posts
from game.playtest.level_run import arrivals_for
from gui.i18n import tr as _tr


def _note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    palette = label.palette()
    ink = palette.color(label.foregroundRole())
    ink.setAlphaF(0.7)
    palette.setColor(label.foregroundRole(), ink)
    label.setPalette(palette)
    return label


class LevelDialog(QDialog):
    """Name, entrances and, for a new level, the template and the amount to copy."""

    def __init__(self, panel, template=None, level=None):
        super().__init__(panel)
        self.panel, self.level = panel, level
        self.exe = Path(panel.main_path).read_bytes()
        self.setWindowTitle(_tr('Level properties') if level else _tr('Add new level'))
        self.resize(560, 620)
        form = QFormLayout(self)
        self.template = QComboBox(self)
        for (chunk, version), name in panel.levels.items():
            if panel.can_copy(chunk, version):
                self.template.addItem(name.replace('\n', ' · '), (chunk, version))
        self.name = QLineEdit(self)
        self.name.setMaxLength(51)
        if level is None:
            form.addRow(_tr('Made from'), self.template)
        form.addRow(_tr('Name'), self.name)
        self.full = QRadioButton(_tr('Full copy'), self)
        self.bare = QRadioButton(_tr('Bare terrain'), self)
        self.full.setChecked(True)
        group = QButtonGroup(self)
        if level is None:
            column = QVBoxLayout()
            for button, text in (
                (
                    self.full,
                    _tr(
                        "All contents of the level. Its crystals and chests are counted "
                        "separately from the original's."
                    ),
                ),
                (
                    self.bare,
                    _tr(
                        "Terrain, collision, textures and background, with all doors, passages "
                        "and rooms. Townspeople, creatures, items and other objects are not "
                        "copied."
                    ),
                ),
            ):
                group.addButton(button)
                column.addWidget(button)
                column.addWidget(_note(text))
            self.blank = QCheckBox(_tr("Empty dialogue texts"), self)
            self.blank.setToolTip(
                _tr("The texts keep their numbers and have nothing in them, ready to be written in the IDX tab.")
            )
            column.addWidget(self.blank)
            self.bare.toggled.connect(self._bare_toggled)
            self._bare_toggled(False)
            form.addRow(_tr('Start with'), column)
        else:
            self.full.hide()
            self.bare.hide()
        self.arrivals = QListWidget(self)
        form.addRow(_tr('Opens at'), self.arrivals)
        self.hint = _note('')
        form.addRow('', self.hint)
        self.always = QCheckBox(_tr("While the area is cursed and after it is purified"), self)
        self.always.setChecked(level is None or level.always)
        form.addRow('', self.always)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self._named = ''
        if level is None:
            row = next((n for n in range(self.template.count()) if self.template.itemData(n) == template), 0)
            self.template.setCurrentIndex(max(row, 0))
            self.template.currentIndexChanged.connect(self._fill)
        else:
            self.name.setText(level.name)
        self.name.textChanged.connect(self._check)
        self.arrivals.itemChanged.connect(self._check)
        self.always.toggled.connect(self._fill)
        self._fill()

    def _bare_toggled(self, on):
        """The people of a full copy say the original's lines."""
        self.blank.setEnabled(on)
        self.blank.setChecked(on)

    def source(self):
        return self.level.chunk if self.level else self.panel.copy_source(*self.template.currentData())

    def stopped(self):
        return self.template.currentData()[1] == 2

    def _area(self):
        """(area, uncursed) the level runs as."""
        chunk = self.source()
        made = self.panel.new_levels.get(chunk)
        if made:
            return made.area, made.purified
        purified = chunk >= new_levels.native_chunk(0, True)
        return chunk - new_levels.native_chunk(0, purified), purified

    def _fill(self, *_):
        if not self.level and not self.template.currentData():
            return
        area, purified = self._area()
        if self.level is None and self.name.text() == self._named:
            original = self.template.currentText().split(' · ')[0]
            self._named = _tr('{0} copy').format(original)[:51]
            self.name.setText(self._named)
        self.bare.setEnabled(area != new_levels.OUTRO)  # one scripted scene, nothing without its script
        if area == new_levels.OUTRO:
            self.full.setChecked(True)
        both = 1 <= area <= 8 and area != 3
        self.always.setVisible(both)
        ticked = (
            self.chosen()
            if self.arrivals.count() and getattr(self, '_shown', None) == (area, purified)
            else self.level.arrivals if self.level else ()
        )
        self._shown = area, purified
        self.arrivals.blockSignals(True)
        self.arrivals.clear()
        rows = arrivals_for(self.exe, area) or [(0, 0, 0, 0, 0, _tr('Scripted entrance'))]
        for number, x, y, z, _flags, section in rows:
            text = f'#{number}  {section}' + (f'  ({x}, {y}, {z})' if (x, y, z) != (0, 0, 0) else '')
            item = QListWidgetItem(text, self.arrivals)
            item.setData(Qt.ItemDataRole.UserRole, number)
            item.setCheckState(Qt.CheckState.Checked if number in ticked else Qt.CheckState.Unchecked)
            other = self._taken(area, purified, number)
            if other is not None:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setText(text + '  - ' + _tr('opens {0}').format(other.name))
        self.arrivals.blockSignals(False)
        self._check()

    def _taken(self, area, purified, arrival):
        always = self.always.isChecked()
        for level in self.panel.new_levels.values():
            if (
                level.area == area
                and arrival in level.arrivals
                and not (self.level and level.chunk == self.level.chunk)
                and (always or level.always or level.purified == purified)
            ):
                return level
        return None

    def chosen(self):
        return frozenset(
            item.data(Qt.ItemDataRole.UserRole)
            for item in map(self.arrivals.item, range(self.arrivals.count()))
            if item.checkState() == Qt.CheckState.Checked
        )

    def _check(self, *_):
        self.hint.setText(
            _tr(
                "Every warp to a ticked entrance opens this level instead of the original. Warps "
                "between this level's sections are not affected."
            )
            if self.chosen()
            else _tr(
                "Tick the entrances that should open this level instead of the original. If none "
                "is ticked, it only opens in a Test run."
            )
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(self.name.text().strip()))


def _swap(where, before, changed):
    """Put the `changed` files in place, all of them or none."""
    from gui.main_window.project import _replace

    fresh, done = {name: where[name].with_name(name + '.new') for name in changed}, []
    try:
        for name, data in changed.items():
            fresh[name].write_bytes(data)
        for name, path in fresh.items():
            _replace(path, where[name])
            done.append(name)
    except OSError:
        for name in done:
            fresh[name].write_bytes(before[name])
            _replace(fresh[name], where[name])
        raise
    finally:
        for path in fresh.values():
            path.unlink(missing_ok=True)


def _rewrite(panel, change, show, title=None):
    """Save the work into the open working copy, let `change(files)` rewrite the archives, and reopen it
    with page `show` on screen. True when it was done."""
    with panel.undo.archives():
        return _rewritten(panel, change, show, title)


def _rewritten(panel, change, show, title):
    from gui.main_window.npcs import remap_project_state

    window = panel.window()
    if not panel.apply_changes():
        return False
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    error = None
    try:
        active, before = panel.chunk, Path(panel.idx_path).read_bytes()
        state = window._translation_project_state()
        root = window._npc_project_root()
        if not window.save_translation_project(str(root), announce=False):
            return False
        manifest = json.loads((root / project_file.MANIFEST).read_text(encoding='utf-8'))
        cd = root / (manifest.get('cd_folder') or '')
        where = {name: cd / name for name in ('TOMBA2.DAT', 'TOMBA2.IDX', 'TOMBA2.IMG')}
        where['MAIN.EXE'] = root / manifest['main_exe']
        where.update({path.name.upper(): path for path in (root / 'BIN').glob('A0?.BIN')})
        panel._cancel_load()  # a loader may still be reading them
        try:
            files = {name: path.read_bytes() for name, path in where.items()}
            _swap(where, files, change(files))
            state['img_dirty'] = True  # the archives go on the disc together
        except (ValueError, KeyError, OSError) as exc:
            error, show = exc, active
        state = remap_project_state(state, before, where['TOMBA2.IDX'].read_bytes())
        manifest = window._npc_write_manifest(root, state)
        version = panel.level_version if show == active else 0
        same = show == active and not panel._loading
        panel._come_back = (
            (show, version),
            panel.scene if same else None,
            panel.view_box.currentData() if same else None,
        )
        window._npc_reload_project(root, manifest, state)
        panel._come_back = None
        panel.load_level(show)
        if window._project_file_path or window._project_is_scratch():
            # Not in the user's project until it is saved.
            panel._placement_files['MAIN.EXE'] = where['MAIN.EXE'].read_bytes()
        window.main_tabs.setCurrentWidget(panel)
    finally:
        QApplication.restoreOverrideCursor()
    if error is not None:
        QMessageBox.warning(window, title or _tr('Add new level'), str(error))
    return error is None


def add(panel, template=None):
    """Ask for a new level and put it in the project."""
    if not panel.main_path or not new_levels.available():
        QMessageBox.information(
            panel, _tr('Add new level'), _tr('New levels need a full version of the game, not a demo.')
        )
        return
    if panel._loading:
        return
    dialog = LevelDialog(panel, template or (panel.chunk, panel.level_version))
    if not dialog.exec():
        return
    source, name, arrivals = dialog.source(), dialog.name.text().strip(), dialog.chosen()
    texts = not dialog.blank.isChecked()
    bare, always, stopped = dialog.bare.isChecked(), dialog.always.isChecked(), dialog.stopped()

    def change(files):
        overlays = {n: data for n, data in files.items() if n.endswith('.BIN')}
        return new_levels.add(
            files['TOMBA2.DAT'],
            files['TOMBA2.IDX'],
            files['TOMBA2.IMG'],
            files['MAIN.EXE'],
            overlays,
            source,
            name,
            arrivals,
            bare,
            always,
            stopped,
            texts,
        )

    page = os.path.getsize(panel.idx_path) // 0x800
    if _rewrite(panel, change, page):
        panel.viewer.show_status(
            (
                _tr('{0} added. Save Project to keep it.')
                if panel.has_unsaved_changes()
                else _tr('{0} added.')
            ).format(name),
            done=True,
        )


def properties(panel, chunk):
    """Rename a level or change the entrances that open it."""
    dialog = LevelDialog(panel, level=panel.new_levels[chunk])
    if not dialog.exec() or not panel.apply_changes():
        return
    try:
        main = new_levels.change(
            Path(panel.main_path).read_bytes(),
            chunk,
            name=dialog.name.text().strip(),
            arrivals=dialog.chosen(),
            always=dialog.always.isChecked(),
        )
        panel._placement_files.update(panel._write_placement_files({panel.main_path: main}))
    except (ValueError, OSError) as exc:
        QMessageBox.warning(panel, _tr('Level properties'), str(exc))
        return
    panel.refresh_new_levels()


def remove(panel, chunk):
    level = panel.new_levels[chunk]
    if (
        QMessageBox.question(
            panel,
            _tr('Remove level'),
            _tr("Remove {0} from the project? All objects placed in it are removed too.").format(level.name),
            defaultButton=QMessageBox.StandardButton.No,
        )
        != QMessageBox.StandardButton.Yes
    ):
        return

    def change(files):
        # Warp posts and doors name the page they lead to.
        fix = lambda overlay: warp_doors.renumber(warp_posts.renumber(overlay, chunk), chunk)
        dat, idx, out = bytearray(files['TOMBA2.DAT']), files['TOMBA2.IDX'], {}
        for page in new_levels.levels(files['MAIN.EXE']):
            start, end = new_levels.overlay_range(idx, page)
            dat[start:end] = fix(bytes(dat[start:end]))
        for name, data in files.items():
            if name.endswith('.BIN') and (fixed := fix(data)) != data:
                out[name] = fixed
        return {**out, **new_levels.remove(bytes(dat), idx, files['TOMBA2.IMG'], files['MAIN.EXE'], chunk)}

    active = panel.chunk
    show = level.source if active == chunk else active - (active > chunk)
    panel.added_geometry.clear()  # the pages it names may move
    if _rewrite(panel, change, show):
        panel.viewer.show_status(_tr('{0} removed.').format(level.name), done=True)
