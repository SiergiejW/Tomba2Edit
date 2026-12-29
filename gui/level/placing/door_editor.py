"""Putting doors that lead somewhere, and the tunnel that shrinks Tomba, into a level."""

import math
from pathlib import Path
from types import SimpleNamespace

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QListView,
    QListWidget,
    QListWidgetItem,
)

from game.levels import level_files, new_levels, town_clone
from game.objects import door_models, object_copy, placement, removal, warp_doors, warp_posts
from gui.i18n import tr as _tr
from gui.level import clipboard
from gui.level.placing import warp_editor
from gui.level.placing.bring_model import Shelf
from gui.level.scene.constants import DOOR_ASIDE, FIRST_AREA_CHUNK

PICTURE = 96


def name(condition, number):
    if condition == warp_doors.LAUGHING:
        return _tr("Laughing door {0}").format(number)
    if condition == warp_doors.CRYING:
        return _tr("Crying door {0}").format(number)
    if condition == warp_doors.TINY:
        return _tr("Tiny door {0}").format(number)
    return _tr("Door {0}").format(number)


def icon(image):
    image = image.convert('RGBA')
    return QIcon(
        QPixmap.fromImage(
            QImage(
                image.tobytes(), image.width, image.height, image.width * 4, QImage.Format.Format_RGBA8888
            ).copy()
        )
    )


def ask_model(parent, shelf, models):
    """One of `models`, picked by its picture; None when cancelled."""
    models = [model for model in models if shelf.ware(model) is not None]
    if not models:
        raise ValueError(_tr("These doors were not found in this version of the game."))
    if len(models) == 1:
        return models[0]
    dialog, form, buttons = warp_editor._dialog(parent, _tr('Choose a door'))
    box = QListWidget()
    box.setViewMode(QListView.ViewMode.IconMode)
    box.setMovement(QListView.Movement.Static)
    box.setResizeMode(QListView.ResizeMode.Adjust)
    box.setIconSize(QSize(PICTURE, PICTURE))
    box.setGridSize(QSize(PICTURE + 34, PICTURE + 46))
    box.setWordWrap(True)
    box.setMinimumSize(700, 460 if len(models) > 5 else 170)
    for model in models:
        parsed = shelf.pack(model.chunk)[2]
        row = QListWidgetItem(
            icon(door_models.picture(parsed, model.group, shelf.vram(model.chunk), PICTURE)),
            _tr(model.label),
            box,
        )
        row.setData(Qt.ItemDataRole.UserRole, model)
        row.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
    box.setCurrentRow(0)
    box.itemDoubleClicked.connect(dialog.accept)
    form.addRow(box)
    form.addRow(buttons)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(_tr('Add'))
    return box.currentItem().data(Qt.ItemDataRole.UserRole) if dialog.exec() and box.currentItem() else None


def _spot(scene, point):
    """Where a door dropped at view `point` stands: position, landing (position, plane), turn of the path."""
    lane, plane, along = scene.path_at(point)
    return SimpleNamespace(position=scene.beside(point, DOOR_ASIDE), landing=(lane, plane), along=along)


def _door(shelf, model, condition, source, along):
    return door_models.door(shelf.ware(model)[0], source, condition, along)


def add(panel, category, point):
    """Two drops make a pair of doors."""
    condition, models = door_models.KINDS[category]
    if panel._outside_area_view():
        raise ValueError(_tr("New objects go in the Area view, not inside a room."))
    if not panel.scene.overlay_path or not panel.apply_changes():
        return
    if panel.scene.area_index >= warp_posts.AREAS:
        raise ValueError(_tr("Doors only work in the nine main areas."))
    spot, first = _spot(panel.scene, point), panel._door_first
    if first is None or first.category != category or first.far and first.chunk == panel.chunk:
        shelf = Shelf(panel)
        model = ask_model(panel, shelf, models)
        if model is None:
            return
        warp_doors.reserve(Path(panel.scene.overlay_path).read_bytes())
        kind = warp_editor.ask_kind(
            panel,
            panel._warp_levels(),
            _tr('Add a pair of doors'),
            _tr("Destination of the door"),
            _tr(
                "The other level then opens. Drop the same door there, at the position of the "
                "second door."
            ),
        )
        if kind is None:
            panel._door_first = None
            return
        panel._door_first = SimpleNamespace(
            category=category,
            model=model,
            chunk=panel.chunk,
            version=panel.level_version,
            spot=spot,
            far=kind != 'here',
            path=panel.scene.overlay_path,
        )
        if kind != 'here':
            panel.load_area(kind[0], version=kind[1], keep_view=None)
        else:
            panel.viewer.show_status(
                _tr("First door placed. Now drop the same door at the destination."), done=True
            )
        return
    panel._door_first = None
    ends = [(first.chunk, first.spot), (panel.chunk, spot)]
    if first.far:
        _link(panel, first.model, condition, ends)
    else:
        if first.spot.position == spot.position:
            raise ValueError(_tr('Place the two doors at different positions.'))
        _pair(panel, first.model, condition, ends)


def _pair(panel, model, condition, ends):
    scene, path = panel.scene, panel.scene.overlay_path
    overlay, exe = Path(path).read_bytes(), Path(panel.exe_path).read_bytes()
    warp_doors.reserve(overlay, 2)
    tables = [clipboard.table_near(panel, spot.position) for _chunk, spot in ends]
    shelf = Shelf(panel)
    before = {path: overlay, panel.exe_path: exe}

    def build():
        source = shelf.source(model, panel.chunk)
        doors = [_door(shelf, model, condition, source, spot.along) for _chunk, spot in ends]
        new, changed, rows = warp_doors.add_pair(
            overlay, exe, tables, doors, [(spot.position, spot.landing) for _chunk, spot in ends]
        )
        files = {path: new, panel.exe_path: changed}
        if (
            changed != exe
            and town_clone.side(overlay) is not None
            and scene.area_index == town_clone.template_area(overlay)
        ):
            sibling = panel.overlay_for_area(
                4 + scene.area_index if town_clone.side(overlay) else town_clone.CHUNK
            )
            if not sibling:
                raise ValueError(_tr('The linked clone could not be loaded.'))
            files[sibling] = warp_posts.mirror_table_move(Path(sibling).read_bytes(), exe, changed)
        return files, rows[1]

    _finish(panel, shelf, model, [panel.chunk], build, before, _tr('Added a pair of doors.'))


def _link(panel, model, condition, ends):
    far, near = (panel.overlay_for_area(chunk) for chunk, _spot_ in ends)
    if far is None or far == near:
        raise ValueError(_tr("Both levels share the same objects. Choose a different one."))
    main = panel.main_path
    before = {path: Path(path).read_bytes() for path in (far, near, main)}
    if any(town_clone.side(before[path]) is not None for path in (far, near)):
        raise ValueError(_tr("A linked clone's levels can't have doors to other levels."))
    rows = [warp_doors.reserve(before[path])[1][0] for path in (far, near)]
    shelf = Shelf(panel)

    def build():
        links = []
        for (chunk, spot), path, row in zip(ends, (far, near), rows):
            area = panel._area_of(chunk)
            links.append(
                warp_doors.Link(
                    *row,
                    area,
                    panel._landing(path, area, spot.landing),
                    chunk if chunk in panel.new_levels else 0,
                )
            )
        if new_levels.installed(before[main]):
            panel._placement_files.update(
                panel._write_placement_files({main: new_levels.install(before[main])})
            )
        for n, ((chunk, spot), path) in enumerate(zip(ends, (far, near))):
            exe_path = level_files.exe_for(main, path)
            exe = Path(exe_path).read_bytes()
            overlay, _rows = warp_doors.reserve(Path(path).read_bytes())
            door = _door(shelf, model, condition, shelf.source(model, chunk), spot.along)
            new, changed = warp_doors.place(
                overlay,
                exe,
                _table(bytes(overlay), exe, panel._area_of(chunk), spot.position),
                rows[n],
                spot.position,
                door,
                links[1 - n],
                ends[1 - n][1].landing,
            )
            panel._placement_files.update(panel._write_placement_files({path: new, exe_path: changed}))
        return {}, rows[1]

    _finish(
        panel,
        shelf,
        model,
        [chunk for chunk, _spot_ in ends],
        build,
        before,
        _tr('Added a pair of doors between two levels.'),
    )


def _table(overlay, exe, area, position):
    """Overlay offset of the area's object table with the object nearest to `position`."""
    starts = [
        address - placement.OVERLAY_BASE for address, _sites in new_levels.object_tables(exe, area) if address
    ]
    if not starts:
        raise ValueError(_tr("The game's pointer to this object's table was not found."))

    def away(start):
        return min(
            (
                sum((a - b) ** 2 for a, b in zip(row.position, position))
                for row in object_copy._rows(overlay, start)
            ),
            default=math.inf,
        )

    return min(starts, key=away)


def add_tunnel(panel, point):
    if panel._outside_area_view():
        raise ValueError(_tr("New objects go in the Area view, not inside a room."))
    if not panel.scene.overlay_path or not panel.apply_changes():
        return
    scene, path = panel.scene, panel.scene.overlay_path
    overlay, exe = Path(path).read_bytes(), Path(panel.exe_path).read_bytes()
    position, _plane, along = scene.path_at(point)
    table = clipboard.table_near(panel, position)
    model, shelf = door_models.TUNNEL, Shelf(panel)
    if shelf.ware(model) is None:
        raise ValueError(_tr("The tunnel was not found in this version of the game."))
    warp_doors.add_tunnel(overlay, exe, table, position, warp_doors.Tunnel(0, 0, along))  # is there room?

    def build():
        new, changed, handler, slot = warp_doors.add_tunnel(
            overlay, exe, table, position, warp_doors.Tunnel(*shelf.source(model, panel.chunk), along)
        )
        return {path: new, panel.exe_path: changed}, (handler, slot)

    _finish(
        panel,
        shelf,
        model,
        [panel.chunk],
        build,
        {path: overlay, panel.exe_path: exe},
        _tr("Added the tunnel. Tomba shrinks in one direction and grows in the other. Its angle "
            "can be changed in Selected."),
    )


def _finish(panel, shelf, model, chunks, build, before, said, paints=()):
    """Give the levels the model, write what `build` makes and show it."""
    brought = shelf.bring(model, chunks, paints)
    try:
        files, wanted = build()
        if files:
            panel._placement_files.update(panel._write_placement_files(files))
    except (ValueError, OSError):
        panel._placement_files.update(panel._write_placement_files(before))
        raise
    panel._scene_memory_cache.clear()
    panel._select_when_loaded = wanted
    if brought:
        from gui.level.placing import new_level

        new_level._rewrite(panel, lambda _files: {}, panel.chunk, _tr("Couldn't add the object"))
    else:
        panel.load_area(panel.chunk, keep_camera=True, keep_view=None)
    panel.viewer.show_status(said, done=True)


def restyled(scene, door, source):
    """`door` showing the model `source`, standing and opening as it did."""
    old, new = (
        door_models.corners(scene.model(file), group) for file, group in ((door.file, door.group), source)
    )
    if not len(new):
        raise ValueError(_tr("This model has no visible geometry."))
    along = door.turn - (90.0 if door_models.is_across(old) else 0.0)
    was = door_models.door(old, source, door.condition, along)
    return door_models.door(new, source, door.condition, along, was.backwards == door.backwards)


def without(panel, instance, files):
    """`files` ({overlay path: bytes}, the door `instance` gone) without the door it leads to. Whether there was one."""
    path, record = panel.scene.overlay_path, instance.placement
    target = warp_doors.link(Path(path).read_bytes(), record.handler, record.slot)
    if target is None:
        return False
    there = (
        path if target.area is None else panel.overlay_for_area(target.page or target.area + FIRST_AREA_CHUNK)
    )
    if there is None or target.area is not None and there == path:
        return False
    theirs = files.get(there) or Path(there).read_bytes()
    back = warp_doors.link(theirs, target.handler, target.slot)
    if (
        back is None
        or (back.handler, back.slot) != (record.handler, record.slot)
        or (back.area not in (None, panel.scene.area_index))
    ):
        return False
    rest = removal.with_handler(
        theirs, Path(level_files.exe_for(panel.main_path, there)).read_bytes(), target.handler, target.slot
    )
    if rest is None:
        return False
    files[there] = rest
    return True


class DoorBox(QGroupBox):
    """Who a door lets through and which way it swings."""

    def __init__(self, panel):
        super().__init__(_tr("Door"), panel)
        self.panel = panel
        form = QFormLayout(self)
        self.condition = QComboBox(self)
        for value, label in warp_doors.CONDITIONS:
            self.condition.addItem(_tr(label), value)
        self.condition.setToolTip(
            _tr("Other characters get the message \"You can't enter in your present state!\".")
        )
        self.other_way = QCheckBox(_tr("Swings the other way"), self)
        form.addRow(_tr("Lets through"), self.condition)
        form.addRow(self.other_way)
        self._filling = False
        self.condition.activated.connect(self._changed)
        self.other_way.clicked.connect(self._changed)
        self.hide()

    def fill(self, instance):
        door = instance.door if instance is not None and instance.follow is None else None
        self.setVisible(door is not None)
        if door is not None:
            self.condition.setCurrentIndex(max(0, self.condition.findData(door.condition)))
            self.other_way.setChecked(door.backwards)
            self.setEnabled(not getattr(self.panel, '_loading', False))

    def _changed(self, *_):
        panel = self.panel
        instance = panel._instance(panel.viewer.selected)
        if instance is None or instance.door is None:
            return
        panel.undo.remember()
        instance.door = instance.door._replace(
            condition=self.condition.currentData(), backwards=self.other_way.isChecked()
        )
        panel._placement_dirty = True
        panel._scene_memory_cache.clear()
