"""The collision editor: a window of the Level Editor for the paths Tomba walks in the level on screen."""

import numpy as np
from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from formats.archive import repacker
from formats.level_collision import scld_parser, surfaces, town_collision
from formats.level_collision.scld_edit import CollisionError, Strip, Switch, Wall
from formats.level_collision.scld_geometry import FLOOR
from game.builds import game_build
from game.levels import new_levels
from game.objects import slide
from gui.i18n import N_, tr as _tr
from gui.level.collision.collision_doc import Doc, Ground
from gui.level.collision.collision_views import CollisionView, ProfileView
from gui.level.level_viewer import UNIT_SCALE

PURIFIED = new_levels.PURIFIED_OFFSET
TOOLS = (  # key, name, what to do
    (
        "select",
        N_("Select"),
        N_(
            "Click a path, an end of it, or a surface, wall or point on it: the X, Y and Z "
            "arrows move it. The arrow at an end extends the path, + adds another segment or a "
            "fork. Double-click a line for a new point, Delete removes."
        ),
    ),
    (
        "path",
        N_("New path"),
        N_(
            "Click where the path starts; its arrows move that point. Then click where the "
            "segment ends, and continue with the next one. Right-click stops. Ends and other "
            "paths are joined automatically; Shift limits the angle to 45° steps."
        ),
    ),
    (
        "floor",
        N_("Floor"),
        N_(
            "Click the points of another floor on the picked path: a platform, a step or a bridge. Right-click stops."
        ),
    ),
    ("ceiling", N_("Ceiling"), N_("Click the points of a ceiling over the picked path. Right-click stops.")),
    ("wall", N_("Wall"), N_("Click the position of the wall on the picked path, then its height.")),
    (
        "layer",
        N_("Water, pits…"),
        N_("Click the start on the picked path, at the height of its surface, then the end."),
    ),
    (
        "join",
        N_("Join paths"),
        N_(
            "Click a place on one path, then on another. Two ends are connected directly; an end "
            "on a path is reached with Up or Down; two paths that cross get both directions."
        ),
    ),
)
WAYS = (("up", N_("Up")), ("down", N_("Down")), ("auto", N_("By itself")))
HOW = (("walk", N_("Walks")), ("jump", N_("Jumps")), ("hop", N_("Hops")))
SIDES = ((0, N_("Both sides")), (1, N_("Going right only")), (-1, N_("Going left only")))


def entry_of(panel, chunk):
    """The level's collision file as an entry the main window can stage, or None."""
    found = scld_parser.find_area_scld_location(panel.idx_path, chunk)
    if not found:
        return None
    start, offset, size = found
    ids = [number for number, _at in repacker.parse_idx(panel.idx_path)[chunk]['sdat_pointers']]
    index = ids.index(game_build.slot(7))  # which file of the page it is, not its number in the game
    return {
        'kind': 'sdat',
        'area': chunk,
        'file_idx': index,
        'address': start + offset,
        'size': size,
        'key': (chunk, index),
    }


def twin_of(panel, chunk, blob):
    """The entry of the purified (or cursed) version of the same level when it has the same collision."""
    if chunk in panel.new_levels or not new_levels.supported(chunk):
        return None
    other = chunk + PURIFIED if chunk + PURIFIED < new_levels.FIRST else chunk - PURIFIED
    if other < new_levels.FIRST_AREA_CHUNK or not new_levels.supported(other):
        return None
    try:
        entry = entry_of(panel, other)
        return entry if entry and panel.window()._entry_bytes(entry) == blob else None
    except (OSError, ValueError, IndexError):
        return None


def open_editor(panel):
    """The window for the level on screen; the one already open for it comes to the front."""
    title = _tr("Collision editor")
    if panel.scene is None or panel._loading:
        return None
    if panel.scene.overlay_data and town_collision.find(panel.scene.overlay_data):
        from gui.level.collision import town_editor

        return town_editor.open_editor(panel)
    old = getattr(panel, "_collision_editor", None)
    if old is not None:
        if old.chunk == panel.chunk:
            old.raise_()
            old.activateWindow()
            return old
        if not old.close():
            return None
    entry = entry_of(panel, panel.chunk)
    if entry is None:
        QMessageBox.information(
            panel,
            title,
            _tr(
                "This level's collision is part of its code and not a list of paths, so it can't "
                "be edited here. The same applies to the ending."
            ),
        )
        return None
    try:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            window = CollisionEditor(panel, entry)
        finally:
            QApplication.restoreOverrideCursor()
    except (CollisionError, ValueError, OSError, IndexError) as exc:
        QMessageBox.warning(panel, title, str(exc))
        return None
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    panel._collision_editor = window
    window.show()
    return window


class CollisionEditor(QDialog):
    def __init__(self, panel, entry):
        super().__init__(panel)
        self.panel, self.chunk = panel, panel.chunk
        self.title = panel.level_label.text() or f"AREA_{panel.chunk:02X}"
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.blob = panel.window()._entry_bytes(entry)
        level = panel.new_levels.get(self.chunk)
        self.level = level
        self.area = panel.scene.area_index
        self.idx_path, self.build = panel.idx_path, game_build.current().name

        viewer = panel.viewer
        rooms = [i for i in viewer.instances if i.role == "room" and i.face_count and i.scene is None] or [
            i for i in viewer.instances if i.role == "room" and i.face_count
        ]
        faces = np.asarray(viewer.model_data["faces"], dtype=np.int64)
        picked = [faces[i.first_face : i.first_face + i.face_count] for i in rooms]
        ground = Ground(
            viewer._positions() * UNIT_SCALE,
            np.concatenate(picked) if picked else np.zeros((0, 3), dtype=np.int64),
        )
        self.doc = Doc(self.blob, self.area, ground, level is not None)

        self.view = CollisionView(self.doc, self)
        self.view.set_vram(viewer.vram_raw_bytes, viewer.vram_qimage)
        self.view.load_scene(panel.scene, frame=False)
        camera, seen = self.view.camera_controls, viewer.camera_controls
        camera.set_scene_radius(seen.scene_radius, seen.scene_extent)
        for name in (
            "camera_x",
            "camera_y",
            "camera_z",
            "camera_angle_h",
            "camera_angle_v",
            "orbit_distance",
        ):
            setattr(camera, name, getattr(seen, name))
        self.scene = panel.scene
        self.view.collision_edit_action.setVisible(False)
        self.view.set_hidden_groups(self._hidden(False))
        self.profile = ProfileView(self.doc, self)

        self._filling = False
        self._build()
        self.doc.changed.connect(self._changed)
        self.doc.picked.connect(self._picked)
        self.doc.said.connect(self.say)
        self._changed()
        self._picked()
        self.resize(1380, 860)
        settings = QSettings("Tomba2Edit", "Tomba2Edit")
        if settings.value("collisionEditor/geometry"):
            self.restoreGeometry(settings.value("collisionEditor/geometry"))
        if not self.doc.collision.planes:
            self.doc.use("path")

    def _hidden(self, objects):
        """The groups not drawn: rooms inside buildings, and the objects unless asked for."""
        return {
            i.index for i in self.scene.instances if i.scene is not None or not objects and i.role != "room"
        }

    # --- the window --------------------------------------------------------

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)
        bar = QHBoxLayout()
        tools = QToolBar(self)
        tools.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        group = QActionGroup(self)
        self.tools = {}
        for n, (key, name, hint) in enumerate(TOOLS, 1):
            action = QAction(_tr(name), self, checkable=True)
            action.setToolTip(f"{_tr(hint)}  ({n})")
            action.triggered.connect(lambda _=False, k=key: self._use(k))
            group.addAction(action)
            tools.addAction(action)
            self.tools[key] = action
        bar.addWidget(tools)
        bar.addStretch(1)
        self.undo_button = QPushButton(_tr("Undo"))
        self.undo_button.clicked.connect(self.doc.undo)
        self.redo_button = QPushButton(_tr("Redo"))
        self.redo_button.clicked.connect(self.doc.redo)
        self.save_button = QPushButton(_tr("Apply to level"))
        self.save_button.setToolTip(
            _tr("Apply the collision to the level. Save Project saves it, Test run lets you try "
                "it.")
        )
        self.save_button.clicked.connect(self.save)
        for button in (self.undo_button, self.redo_button, self.save_button):
            button.setAutoDefault(False)
            bar.addWidget(button)
        outer.addLayout(bar)

        options = QHBoxLayout()
        self.snap = QCheckBox(_tr("Snap to geometry"))
        self.snap.setChecked(True)
        self.snap.setToolTip(_tr("New and dragged floor points snap to the level's mesh when "
                                 "they are close to it."))
        self.snap.toggled.connect(lambda on: setattr(self.doc, "snap", on))
        self.parts = QSpinBox()
        self.parts.setRange(0, 64)
        self.parts.setSpecialValueText(_tr("Auto"))
        self.parts.setToolTip(
            _tr(
                "Number of parts in a new segment. Auto chooses it from the ground below."
            )
        )
        self.parts.valueChanged.connect(lambda n: setattr(self.doc, "parts", n))
        self.floor_box = QComboBox()
        self.layer_box = QComboBox()
        for surface in surfaces.known(self.area):
            (self.layer_box if surfaces.passes(surface.top | FLOOR) else self.floor_box).addItem(
                _tr(surface.name), surface
            )
        for box in (self.floor_box, self.layer_box):
            for n in range(box.count()):
                box.setItemData(n, _tr(box.itemData(n).hint), Qt.ItemDataRole.ToolTipRole)
        common = self.doc.common_ground()
        found = next(
            (n for n in range(self.floor_box.count()) if self.floor_box.itemData(n).top == common), 0
        )
        self.floor_box.currentIndexChanged.connect(
            lambda n: setattr(self.doc, "surface", self.floor_box.itemData(n))
        )
        self.floor_box.setCurrentIndex(found)
        self.doc.surface = self.floor_box.itemData(found)
        self.layer_box.currentIndexChanged.connect(
            lambda n: setattr(self.doc, "layer", self.layer_box.itemData(n))
        )
        self.wall_box = QComboBox()
        for side, name in SIDES:
            self.wall_box.addItem(_tr(name), side)
        self.wall_box.currentIndexChanged.connect(
            lambda n: setattr(self.doc, "wall_side", self.wall_box.itemData(n))
        )
        self.how_box = QComboBox()
        for how, name in HOW:
            self.how_box.addItem(_tr(name), how)
        self.how_box.currentIndexChanged.connect(lambda n: setattr(self.doc, "how", self.how_box.itemData(n)))
        self.option_rows = []
        for keys, label, widget in (
            (("path", "floor"), _tr("Parts per segment:"), self.parts),
            (("path", "floor"), _tr("Surface:"), self.floor_box),
            (("wall",), _tr("Stops Tomba:"), self.wall_box),
            (("layer",), _tr("What:"), self.layer_box),
            (("path", "join"), _tr("Onto another path he:"), self.how_box),
        ):
            name = QLabel(label)
            options.addWidget(name)
            options.addWidget(widget)
            self.option_rows.append((keys, name, widget))
        options.addWidget(self.snap)
        options.addStretch(1)
        self.objects = QCheckBox(_tr("Show objects"))
        self.objects.toggled.connect(
            lambda on: self.view.set_hidden_groups(self._hidden(on)) or self.view.update()
        )
        options.addWidget(self.objects)
        self.ids = QCheckBox(_tr("Collider IDs"))
        self.ids.setToolTip(_tr("Show the path number and type on every surface"))
        self.ids.toggled.connect(self.view.set_collider_ids)
        self.ids.setChecked(QSettings("Tomba2Edit", "Tomba2Edit").value("collisionEditor/ids", True, bool))
        self.view.set_collider_ids(self.ids.isChecked())
        options.addWidget(self.ids)
        self.room = QLabel()
        options.addWidget(self.room)
        outer.addLayout(options)

        middle = QSplitter(Qt.Orientation.Horizontal)
        views = QSplitter(Qt.Orientation.Vertical)
        views.addWidget(self.view)
        views.addWidget(self.profile)
        views.setStretchFactor(0, 3)
        views.setStretchFactor(1, 1)
        views.setSizes([560, 220])
        middle.addWidget(views)
        scroll = self.side_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self._side())
        scroll.setMinimumWidth(300)
        middle.addWidget(scroll)
        middle.setStretchFactor(0, 1)
        middle.setSizes([1060, 310])
        outer.addWidget(middle, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        outer.addWidget(self.hint)
        self._quiet = QTimer(self, singleShot=True)
        self._quiet.timeout.connect(self._show_hint)

        def key(sequence, work):
            QShortcut(QKeySequence(sequence), self, activated=work)

        key("Ctrl+Z", self.doc.undo)
        key("Ctrl+Y", self.doc.redo)
        key("Ctrl+Shift+Z", self.doc.redo)
        key("Delete", self.doc.remove)
        key("Return", self._stop)
        key("Enter", self._stop)
        key("Ctrl+S", self.save)

    def _side(self):
        side = QWidget()
        column = QVBoxLayout(side)
        column.setContentsMargins(4, 0, 4, 0)

        def spin(low, high, work):
            box = QSpinBox()
            box.setRange(low, high)
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda v: self._filling or work(v))
            return box

        def button(text, work, tip=""):
            made = QPushButton(text)
            made.setAutoDefault(False)
            made.setToolTip(tip)
            made.clicked.connect(lambda: work())
            return made

        def combo(rows, work):
            box = QComboBox()
            for data, name in rows:
                box.addItem(_tr(name), data)
            box.currentIndexChanged.connect(lambda n: self._filling or work(box.itemData(n)))
            return box

        path_box = self.path_group = QGroupBox(_tr("Path"))
        form = QFormLayout(path_box)
        self.path_list = QComboBox()
        self.path_list.currentIndexChanged.connect(
            lambda n: self._filling or self.doc.pick(self.path_list.itemData(n) or 0)
        )
        row = QHBoxLayout()
        row.addWidget(self.path_list, 1)
        row.addWidget(button(_tr("Show"), self.view.frame_path, _tr("Move the camera to it (F).")))
        form.addRow(_tr("Path:"), row)
        self.ends = {}
        self.links = {}
        for end, name, link in (
            ("start", _tr("Left end:"), _tr("Past it:")),
            ("end", _tr("Right end:"), _tr("Past it:")),
        ):
            boxes = [spin(0, 32767, lambda _v, e=end: self._move_end(e)) for _axis in "XZ"]
            for box, axis in zip(boxes, "XZ"):
                box.setPrefix(axis + "  ")
            row = QHBoxLayout()
            for box in boxes:
                row.addWidget(box)
            form.addRow(name, row)
            self.ends[end] = boxes
            self.links[end] = QComboBox()
            self.links[end].currentIndexChanged.connect(
                lambda n, e=end: self._filling
                or self.doc.set_link(self.doc.number, e, self.links[e].itemData(n))
            )
            form.addRow(link, self.links[end])
        row = QGridLayout()
        self.path_buttons = [
            button(
                _tr("Floors to geometry"),
                self._ground,
                _tr("Place every floor of this path on the level's mesh."),
            ),
            button(
                _tr("Active to geometry"),
                self.doc.active_to_ground,
                _tr(
                    "Place only the selected point, surface, wall or path end on the level's mesh. "
                    "With just the path selected, all its floors."
                ),
            ),
            button(
                _tr("See from the other side"),
                lambda: self.doc.reverse(self.doc.number),
                _tr(
                    "The game uses the right side of a path. This reverses the path and all "
                    "paths connected to it."
                ),
            ),
            button(
                _tr("Crossroad from active"),
                self.doc.crossroad,
                _tr(
                    "Add a path on each side of the selected point, surface, wall or path end, "
                    "reached with Up and Down. With just the path selected, at its middle."
                ),
            ),
            button(
                _tr("Add segment before"),
                lambda: self.doc.add_segment("start"),
                _tr(
                    "Add a segment at the left end of this path. If another path is connected there, "
                    "its nearest part becomes the new segment."
                ),
            ),
            button(
                _tr("Add segment after"),
                lambda: self.doc.add_segment("end"),
                _tr(
                    "Add a segment at the right end of this path. If another path is connected there, "
                    "its nearest part becomes the new segment."
                ),
            ),
            button(_tr("Delete path"), self._delete_path),
        ]
        for n, made in enumerate(self.path_buttons):
            row.addWidget(made, n // 2, n % 2)
        self.start_button = button(
            _tr("Level starts here…"),
            lambda: self.doc.use("start"),
            _tr("Click Tomba's starting position on a path."),
        )
        self.start_button.setVisible(self.level is not None)
        row.addWidget(self.start_button, 3, 1)
        form.addRow(row)
        column.addWidget(path_box)

        # A floor or ceiling.
        box = self.strip_group = QGroupBox(_tr("Surface"))
        form = QFormLayout(box)
        self.strip_role = combo(
            (
                ("floor", N_("Floor")),
                ("ceiling", N_("Ceiling")),
                ("wall", N_("Wall")),
                ("slope", N_("Steep face")),
            ),
            self.doc.turn_into,
        )
        self.strip_role.model().item(3).setEnabled(False)  # the disc has them, new ones are walls
        form.addRow(_tr("Is a:"), self.strip_role)
        self.kind_box = QComboBox()
        self.kind_box.currentIndexChanged.connect(
            lambda n: self._filling or self._surface(self.kind_box.itemData(n))
        )
        self.kind_label = QLabel(_tr("Surface:"))
        form.addRow(self.kind_label, self.kind_box)
        self.kind_hint = QLabel()
        self.kind_hint.setWordWrap(True)
        form.addRow(self.kind_hint)
        self.top_boxes = [spin(0, 15, lambda _v: self._kind()) for _n in range(2)]
        row = QHBoxLayout()
        for made, tip in zip(
            self.top_boxes,
            (
                _tr("Class, bits 8-11: footsteps, water, snow, pits"),
                _tr("High nibble, bits 12-15: slides and flags used by the level's code"),
            ),
        ):
            made.setToolTip(tip)
            row.addWidget(made)
        self.top_label = QLabel(_tr("Raw value:"))
        form.addRow(self.top_label, row)
        self.grip = QCheckBox(_tr("Grapple sticks to it"))
        self.grip.toggled.connect(lambda _on: self._filling or self._kind())
        self.low = QCheckBox(_tr("Tomba hangs lower"))
        self.low.toggled.connect(lambda _on: self._filling or self._kind())
        form.addRow(self.grip)
        form.addRow(self.low)
        self.points = QLabel()
        form.addRow(self.points)
        self.knot_y = spin(-32000, 32000, self._knot_height)
        self.knot_label = QLabel(_tr("Point's height:"))
        form.addRow(self.knot_label, self.knot_y)
        self.divide = QSpinBox()
        self.divide.setRange(1, 64)
        self.divide.setValue(4)
        self.divide_button = button(
            _tr("Divide evenly"),
            lambda: self.doc.subdivide(self.doc.thing, self.divide.value()),
            _tr("Evenly spaced points that can be moved up and down."),
        )
        row = QHBoxLayout()
        row.addWidget(self.divide)
        row.addWidget(self.divide_button, 1)
        form.addRow(row)
        self.ground_button = button(_tr("Snap to geometry"), lambda: self.doc.to_ground([self.doc.thing]))
        form.addRow(self.ground_button)
        form.addRow(button(_tr("Delete"), self.doc.remove))
        column.addWidget(box)

        box = self.wall_group = QGroupBox(_tr("Wall"))
        form = QFormLayout(box)
        self.wall_role = combo(
            (("wall", N_("Wall")), ("floor", N_("Floor")), ("ceiling", N_("Ceiling"))), self.doc.turn_into
        )
        form.addRow(_tr("Is a:"), self.wall_role)
        self.wall_against = combo(SIDES[1:], lambda v: self._wall(against=v))
        form.addRow(_tr("Stops Tomba:"), self.wall_against)
        self.wall_low = spin(-32000, 32000, lambda v: self._wall(low=-v))
        self.wall_high = spin(-32000, 32000, lambda v: self._wall(high=-v))
        form.addRow(_tr("Top:"), self.wall_high)
        form.addRow(_tr("Bottom:"), self.wall_low)
        self.wall_bits = {}
        for bit, name, tip in (
            (surfaces.CLIMB, _tr("Tomba can climb it"), _tr("Tomba holds on when he jumps at it.")),
            (
                surfaces.LEDGE,
                _tr("Tomba can climb over the top"),
                _tr("Tomba holds on to its top edge and climbs over it."),
            ),
            (surfaces.GRAPPLE, _tr("Grapple sticks to it"), ""),
            (surfaces.SLIPPERY, _tr("He slides down it"), _tr("For walls that Tomba can hold on to.")),
        ):
            check = QCheckBox(name)
            check.setToolTip(tip)
            check.toggled.connect(lambda _on: self._filling or self._wall_kind())
            self.wall_bits[bit] = check
            form.addRow(check)
        form.addRow(button(_tr("Delete"), self.doc.remove))
        column.addWidget(box)

        box = self.switch_group = QGroupBox(_tr("Way to another path"))
        form = QFormLayout(box)
        self.switch_way = combo(WAYS, lambda v: self.doc.set_switch(self.doc.thing, way=v))
        self.switch_dest = QComboBox()
        self.switch_dest.currentIndexChanged.connect(
            lambda n: self._filling or self.doc.set_switch(self.doc.thing, dest=self.switch_dest.itemData(n))
        )
        self.switch_how = combo(HOW, lambda v: self.doc.set_switch(self.doc.thing, how=v))
        form.addRow(_tr("Taken with:"), self.switch_way)
        form.addRow(_tr("Leads to:"), self.switch_dest)
        form.addRow(_tr("Tomba:"), self.switch_how)
        form.addRow(button(_tr("Delete"), self.doc.remove))
        column.addWidget(box)

        self.clear_button = button(_tr("Remove all collision"), self._clear, _tr("Start from nothing."))
        self.clear_button.setVisible(self.level is not None)
        column.addWidget(self.clear_button)
        column.addStretch(1)
        return side

    # --- what the panel does ------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        # As wide as its widest group, also a hidden one; that depends on the theme.
        side = self.side_scroll.widget()
        for widget in side.findChildren(QWidget):
            widget.ensurePolished()
        groups = (self.path_group, self.strip_group, self.wall_group, self.switch_group)
        margins = side.layout().contentsMargins()
        self.side_scroll.setMinimumWidth(
            max(300, *(group.minimumSizeHint().width() for group in groups))
            + margins.left()
            + margins.right()
            + self.side_scroll.verticalScrollBar().sizeHint().width()
        )

    def _use(self, tool):
        self.doc.use(tool)
        self.view.setFocus()

    def _stop(self):
        if not self.view.finish():
            self._use("select")

    def keyPressEvent(self, event):
        # Not shortcuts: those would take the number pad too, which turns the view.
        number = event.key() - Qt.Key.Key_1
        if 0 <= number < len(TOOLS) and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self._use(TOOLS[number][0])
        else:
            super().keyPressEvent(event)

    def reject(self):
        """Escape: first what is being drawn, then the tool, never the window."""
        if self.view.finish() or self.view._joining:
            self.view._joining = None
            self.view.update()
        elif self.doc.tool != "select":
            self._use("select")
        elif self.doc.number:
            self.doc.pick(0)

    def say(self, text):
        self.hint.setText(text)
        self.hint.setStyleSheet("font-weight: bold")
        self._quiet.start(6000)

    def _show_hint(self):
        self.hint.setStyleSheet("")
        tool = self.doc.tool
        if tool == "start":
            self.hint.setText(_tr("Click Tomba's starting position on a path."))
        elif tool in ("floor", "ceiling", "wall", "layer") and self.doc.plane is None:
            self.hint.setText(_tr("Select the path to draw on first."))
        elif tool == "layer" and self.doc.layer:
            self.hint.setText(
                _tr(self.doc.layer.hint) + " " + _tr(next(h for k, _n, h in TOOLS if k == tool))
            )
        else:
            self.hint.setText(_tr(next(h for k, _n, h in TOOLS if k == tool)))

    def _move_end(self, end):
        x, z = (box.value() for box in self.ends[end])
        self.doc.move_end(self.doc.number, end, x, z)

    def _ground(self):
        self.doc.to_ground(
            [s for s in self.doc.things()[0] if s.role == "floor" and not surfaces.passes(s.kind)]
        )

    def _delete_path(self):
        self.doc.thing = self.doc.knot = None
        self.doc.remove()

    def _clear(self):
        if (
            QMessageBox.question(
                self, self.windowTitle(), _tr("Remove every path of this level?")
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.doc.clear()
            self.doc.use("path")

    def _surface(self, surface):
        if surface is None:
            return
        thing = self.doc.thing

        def work():
            made = self.doc.plane.change_strip(thing, kind=surface.top | thing.kind & 0xFF)
            if surface.bed is not None:
                self.doc._beds(made, surface.bed)
            return made

        self.doc.change(work)

    def _kind(self):
        thing = self.doc.thing
        kind = self.top_boxes[0].value() << 8 | self.top_boxes[1].value() << 12
        if thing.kind & FLOOR:
            kind |= FLOOR
        else:
            kind |= (
                thing.kind & 0x8F
                | (surfaces.GRIP if self.grip.isChecked() else 0)
                | (surfaces.HANG_LOW if self.grip.isChecked() and self.low.isChecked() else 0)
            )
        self.doc.change(lambda: self.doc.plane.change_strip(thing, kind=kind))

    def _knot_height(self, value):
        thing, knot = self.doc.thing, self.doc.knot
        if isinstance(thing, Strip) and knot is not None:
            knots = list(thing.knots)
            knots[knot] = knots[knot][0], -value
            self.doc.thing = Strip(thing.kind, knots, thing.parts)
            self.doc.reshape(thing, knots)

    def _wall(self, **changes):
        thing = self.doc.thing
        self.doc.change(lambda: self.doc.plane.change_wall(thing, **changes))

    def _wall_kind(self):
        kind = self.doc.thing.kind
        for bit, check in self.wall_bits.items():
            kind = kind | bit if check.isChecked() else kind & ~bit
        self._wall(kind=kind)

    # --- showing the state --------------------------------------------------

    def _changed(self):
        self.setWindowTitle(_tr("Collision editor") + " - " + self.title + (" *" if self.doc.dirty else ""))
        self.undo_button.setEnabled(bool(self.doc.done))
        self.redo_button.setEnabled(bool(self.doc.undone))
        self.save_button.setEnabled(self.doc.dirty)
        try:
            size, limit = len(self.doc.collision.data()) if self.doc.collision.planes else 0, self._limit()
            self.room.setText(_tr("{0:,} of {1:,} bytes").format(size, limit))
            self.room.setStyleSheet("color: #d04040" if size > limit else "")
        except CollisionError as exc:
            self.room.setText(str(exc))

    def _limit(self):
        """How large the file may get."""
        if "_room" not in self.__dict__:
            window, entry = self.panel.window(), entry_of(self.panel, self.chunk)
            self._room = len(self.blob) + window._geometry_growth_budget(entry)
        return self._room

    def _paths(self, box, empty, now):
        box.clear()
        if empty is not None:
            box.addItem(empty, 0)
        for number, plane in self.doc.collision.shown():
            box.addItem(_tr("Path {0}").format(number), number)
        box.setCurrentIndex(max(0, box.findData(now)) if empty is not None or now else -1)

    def _picked(self):
        doc, plane, thing = self.doc, self.doc.plane, self.doc.thing
        if doc.live is not None:  # in the middle of a drag: only what moves
            if isinstance(thing, Strip) and doc.knot is not None and doc.live[0] == "strip":
                self._filling = True
                self.knot_y.setValue(-doc.live[2][doc.knot][1])
                self._filling = False
            self.profile.update()
            return
        self._filling = True
        try:
            if doc.tool in self.tools:
                self.tools[doc.tool].setChecked(True)
            for keys, label, widget in self.option_rows:
                label.setVisible(doc.tool in keys)
                widget.setVisible(doc.tool in keys)
            self._paths(self.path_list, _tr("(none picked)"), doc.number)
            for widget in (*self.path_buttons, *self.ends["start"], *self.ends["end"], *self.links.values()):
                widget.setEnabled(plane is not None)
            self.start_button.setEnabled(bool(doc.collision.planes))
            if plane is not None:
                for end, spot in (("start", (plane.x1, plane.z1)), ("end", (plane.x2, plane.z2))):
                    for box, value in zip(self.ends[end], spot):
                        box.setValue(value)
                    self._paths(self.links[end], _tr("Stop"), getattr(plane, end))
            self.strip_group.setVisible(isinstance(thing, Strip))
            self.wall_group.setVisible(isinstance(thing, Wall))
            self.switch_group.setVisible(isinstance(thing, Switch))
            if isinstance(thing, Strip):
                self._fill_strip(thing)
            elif isinstance(thing, Wall):
                self.wall_role.setCurrentIndex(0)
                self.wall_against.setCurrentIndex(self.wall_against.findData(thing.against))
                self.wall_low.setValue(-thing.low)
                self.wall_high.setValue(-thing.high)
                for bit, check in self.wall_bits.items():
                    check.setChecked(bool(thing.kind & bit))
            elif isinstance(thing, Switch):
                self.switch_way.setCurrentIndex(self.switch_way.findData(thing.way))
                self._paths(self.switch_dest, None, thing.dest)
                self.switch_how.setCurrentIndex(self.switch_how.findData(thing.how))
        finally:
            self._filling = False
        if not self._quiet.isActive():
            self._show_hint()

    def _fill_strip(self, thing):
        floor = thing.role == "floor"
        self.strip_role.setCurrentIndex(self.strip_role.findData(thing.role))
        for widget in (self.kind_label, self.kind_box, self.kind_hint):
            widget.setVisible(floor)
        for widget in (self.grip, self.low):
            widget.setVisible(thing.role == "ceiling")
        self.grip.setChecked(bool(thing.kind & (surfaces.GRIP | surfaces.HANG_LOW)))
        self.low.setChecked(bool(thing.kind & surfaces.HANG_LOW))
        self.low.setEnabled(self.grip.isChecked())
        self.top_boxes[0].setValue(thing.kind >> 8 & 15)
        self.top_boxes[1].setValue(thing.kind >> 12)
        self.kind_box.clear()
        for surface in surfaces.known(self.area):
            self.kind_box.addItem(_tr(surface.name), surface)
        found = surfaces.find(self.area, thing.kind)
        self.kind_hint.setText(_tr(found.hint) if found else _tr("A value used only by this level."))
        if found is None:
            self.kind_box.addItem(f"0x{thing.kind & surfaces.TOP:04X}", None)
        self.kind_box.setCurrentIndex(
            self.kind_box.count() - 1 if found is None else surfaces.known(self.area).index(found)
        )
        self.points.setText(_tr("{0} points").format(len(thing.knots)))
        picked = self.doc.knot is not None and self.doc.knot < len(thing.knots)
        self.knot_y.setEnabled(picked)
        self.knot_label.setEnabled(picked)
        if picked:
            self.knot_y.setValue(-thing.knots[self.doc.knot][1])
        self.ground_button.setVisible(floor and not surfaces.passes(thing.kind))

    # --- saving --------------------------------------------------------------

    def save(self):
        """Put it in the level. True when it is there."""
        from gui.level.placing import new_level

        panel, doc, title = self.panel, self.doc, _tr("Collision editor")
        if not doc.dirty:
            return True
        window = panel.window()
        try:
            data = doc.collision.data()
            if panel._loading:
                raise ValueError(_tr("Wait until the level is loaded."))
            entry = (
                entry_of(panel, self.chunk)
                if panel.idx_path == self.idx_path and game_build.current().name == self.build
                else None
            )
            if entry is None or window._entry_bytes(entry) != self.blob:
                raise ValueError(
                    _tr(
                        "The level's files changed after this window was opened, so its "
                        "collision can't be applied."
                    )
                )
            self.__dict__.pop("_room", None)
            if len(data) > self._limit():
                raise ValueError(
                    _tr(
                        "This level does not have enough free memory for this much collision: "
                        "{0:,} bytes too many."
                    ).format(len(data) - self._limit())
                )
        except (CollisionError, ValueError, OSError) as exc:
            QMessageBox.warning(self, title, str(exc))
            return False
        entries = [entry]
        twin = twin_of(panel, self.chunk, self.blob)
        if twin is not None:
            answer = QMessageBox.question(
                self,
                title,
                _tr(
                    "The other version of this level, cursed or purified, has the same "
                    "collision. Change that one too?"
                ),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return False
            if answer == QMessageBox.StandardButton.Yes:
                entries.append(twin)
        before = dict(window.pending_file_edits)
        for e in entries:
            window._stage_entry_edit(e, data, _tr("Collision"))
        start = doc.start if self.level is not None and doc.start_changed and doc.start else None

        slides = self.area not in (slide.AREA, slide.OWN) and any(
            slide.slides(r.kind)
            for plane in doc.collision.planes
            for cell in plane.cells
            for r in cell.records
        )

        def change(files):
            out = {'MAIN.EXE': slide.install(files['MAIN.EXE'], files['A05.BIN'])} if slides else {}
            if start is None:
                return out
            number, s = start
            x, z = doc.collision.planes[number - 1].at(s)
            y = doc.y_at(number, s)
            if y is None:
                raise ValueError(_tr("There is no floor at the starting position of the level."))
            dat, exe = bytearray(files['TOMBA2.DAT']), files['MAIN.EXE']
            first, last = new_levels.overlay_range(files['TOMBA2.IDX'], self.chunk)
            numbers = sorted(self.level.arrivals) or [self._first_arrival(exe)]
            dat[first:last] = new_levels.with_start(
                bytes(dat[first:last]), exe, numbers, (round(x), round(y) - 140, round(z)), number
            )
            return {**out, 'TOMBA2.DAT': bytes(dat)}

        if not new_level._rewrite(panel, change, self.chunk, title):
            window.pending_file_edits.clear()
            window.pending_file_edits.update(before)
            window._refresh_edit_status()
            return False
        self.idx_path = panel.idx_path
        self.blob = window._entry_bytes(entry_of(panel, self.chunk))
        doc.saved, doc.start_changed = data, False
        self._changed()
        self.say(
            _tr("The collision was applied to the level. Save Project to keep it.")
            if panel.has_unsaved_changes()
            else _tr("The collision was applied to the level.")
        )
        return True

    def _first_arrival(self, exe):
        """The entrance a test run opens a level with that nothing leads to."""
        from game.playtest import level_run
        from game.playtest.level_run import SCRIPTED

        rows = level_run.arrivals_for(exe, self.area)
        return next((r[0] for r in rows if r[0] not in SCRIPTED.get(self.area, ())), 0)

    def closeEvent(self, event):
        if self.doc.dirty:
            answer = QMessageBox.question(
                self,
                _tr("Collision editor"),
                _tr("Apply the changes to the level before closing?"),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if (
                answer == QMessageBox.StandardButton.Cancel
                or answer == QMessageBox.StandardButton.Yes
                and not self.save()
            ):
                event.ignore()
                return
        QSettings("Tomba2Edit", "Tomba2Edit").setValue("collisionEditor/geometry", self.saveGeometry())
        if getattr(self.panel, "_collision_editor", None) is self:
            self.panel._collision_editor = None
        event.accept()
