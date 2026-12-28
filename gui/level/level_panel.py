"""The Level Editor tab: pick an area, see what stands in it, move it.

The list beside the view is one row per instance - the room, then every
object the area's overlay places, then the parts of the asset pack that
are already standing where they belong. Selecting a row outlines it in
the view and fills the boxes below, and picking something in the view
selects its row; they are two ways at the same list.

An object whose model is not known is shown as a marker (see
gui/level/level_scene.py). What everything is drawn with comes off the
disc - the objects' own code, run - and a model picked by hand here can
be kept in labels/placements.json.
"""
import functools
import json
import os
from pathlib import Path
import re
import struct
import time
from math import gcd
from types import SimpleNamespace

import numpy as np
from PyQt6.QtCore import QPoint, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QPainter
from PyQt6.QtWidgets import (
    QApplication,
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox,
    QPushButton, QMenu, QSizePolicy, QSpinBox,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from formats.animation import clut_anim
from game import placement as placement_module, trolley_seeds
from formats.background import bgmp_render
from formats.geometry import mdat
from formats.background.bgmp_parser import PALETTE_STRIDE, load_bgmp
from formats.animation.clut_animation import TICK_HZ
from gui.level import level_scene
from gui.level.level_scene import (
    BOTH, COMPLETE, FRESH, TIME_STOPPED, TYPICAL, LevelScene,
    area_files, instance_color, instance_key, room_entries)
from gui.widgets.dot_delegate import DOT_COLOR
from gui.level import row_delegate
from gui.level.row_delegate import ROW_HEIGHT, RowDelegate
from gui.level import pickup_sprites
from gui.level.level_viewer import LevelViewer
from gui.widgets.texture_panel import TexturePanel
from gui.level.placement_palette import PlacementPalette
from gui import i18n
from gui.i18n import tr as _tr, N_, label as label_text
from game.level_run import NATIVE_STOPPED

COLUMNS = [N_("Instance"), N_("Model"), "X", "Y", "Z", N_("Angle")]
# How many of an interior's rows the Rooms box names.
ROOM_NAMES = 3
THROUGH = 1200.0           # how far past a passage the view goes, game units: into the space behind it


def room_row_name(instance):
    """A short name for what a room row is: a chest's contents, a model's
    given name, else its handler's decomp name made readable."""
    if instance.pickup is not None:
        return instance.label.replace("⧖ ", "")
    label = instance.label.replace("⧖ ", "").replace(_tr("{0} (draws nothing)").format(""), "")
    label = re.sub(r"(?:interior|room) \d+: ", "", label)
    handler = re.search(r"\bf_(?:Update|Handle)?([A-Za-z0-9]+?)(?:Actor)?\b", label)
    if handler:
        return re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", handler.group(1)).lower()
    model = re.match(r"(.+?) \((.+)\)$", label)
    if model and not model.group(1).startswith(("id ", "trail ")):
        return model.group(1)           # a model somebody named
    if model:
        inner = re.search(r"(0x[0-9A-F]{8})", model.group(2))
        return f"{model.group(1)}" + (f" {inner.group(1)}" if inner else "")
    return label


ROLE = Qt.ItemDataRole.UserRole

# A chest nests under the moving thing it stands in or on: the thing is no
# bigger than this across (so a room never is one), and the chest may sit
# this far above or below its box.
NEST_MAX_SIZE = 4000.0
NEST_SLACK = 150.0

# A part of an instance gets a row of its own under it: a door in the
# interior it is built into. Its key is negative, so it never collides
# with an instance index.
PART_STRIDE = 4096


class PartRow:
    """One source of a multi-part instance, listed beneath it."""
    flip = None
    role = "part"

    def __init__(self, instance, part, label):
        self.instance, self.part, self.label = instance, part, label
        self.index = -(1 + instance.index * PART_STRIDE + part)


def part_key(instance_index, part):
    return -(1 + instance_index * PART_STRIDE + part)


def part_of_key(key):
    """(instance index, part number) of a part row's key."""
    n = -key - 1
    return n // PART_STRIDE, n % PART_STRIDE

# How many frames of a moving background to render at most. Each one is
# the whole map cut tile by tile, so this is a bound on how long opening
# an area can take rather than anything the data asks for.
MAX_PHASES = 24


class StatusLine(QLabel):
    """One line that gives way to its neighbours: what does not fit is in the tooltip."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def sizeHint(self):
        # Of one line, whatever the text: a failed load's traceback made the row as tall as itself.
        return QSize(super().sizeHint().width(), self.fontMetrics().height())

    def minimumSizeHint(self):
        return QSize(0, self.fontMetrics().height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        text = self.fontMetrics().elidedText(' '.join(self.text().split()), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class LevelEditorPanel(QWidget):
    """An area, whole."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dat_path = None
        self.idx_path = None
        self.chunk = None
        self._warp_first = self._door_first = None
        self._warp_post = None
        self.overlay_for_area = lambda _chunk: None
        self.vram_for_area = lambda _chunk: None
        self._select_when_loaded = None     # (handler, slot) of an object just added
        self._shown_vram = None
        self._camera_back = None            # ((chunk, version), camera): where its first stage puts the camera
        self._come_back = None              # ((chunk, version), its scene, its view): what set_disc opens, not the first level
        # MAIN.EXE, where the routines that decide what each object is
        # drawn with live - see game/handler_models.py.
        self.exe_path = None
        self.scene = None
        self._filling = False
        self._background_cache = {}
        self._sprite_cache = {}
        self._scene_memory_cache = {}
        self._placement_dirty = False
        self._placement_files = {}

        # Pre-rendered phases of the background, flipped by a timer -
        # the same trick the BGMP viewer uses, since re-rendering a
        # 1000x300 map of 16x16 tiles every frame is not free.
        self._phases = []
        self._phase = 0
        self._phase_timer = QTimer(self)
        self._phase_timer.timeout.connect(self._next_phase)

        # The pickups animate on their own clock: their steps are in the
        # game's own ticks, and unlike the background's phases every one
        # of them is already on the card.
        self._sprite_timer = QTimer(self)
        self._sprite_timer.timeout.connect(self._next_sprite_tick)

        from gui.level import clipboard
        self.viewer = LevelViewer(self)
        self.viewer.sign_resolver = self.sign_for_instance     # signposts get the "!" badge
        self.viewer.animate_action.setToolTip(
            _tr("Animate textures, backgrounds, sprites, actor effects, and idle poses"))
        self.viewer.animate_action.toggled.connect(self._sync_motion_animation)
        self.viewer.selection_changed.connect(self._on_view_selection)
        self.viewer.warp_requested.connect(self._go_to_warp)
        self.viewer.edit_requested.connect(self._edit_instance)
        self.viewer.test_action.triggered.connect(self._test_run)
        self.viewer.test_action.setToolTip(_tr("Configure Test run. F5 repeats the last run with current edits."))
        self.viewer.edit_available = self._events_available
        self.viewer.can_duplicate = lambda instance: clipboard.why_not(instance) is None
        self.viewer.duplicate_requested.connect(self._duplicate)
        self.viewer.copy_requested.connect(self._copy)
        self.viewer.paste_requested.connect(self._paste)
        self.viewer.delete_requested.connect(self._delete)
        self._clip = None
        self.viewer.instance_moved.connect(self._on_instance_moved)
        self.viewer.part_changed.connect(self._on_part_selected)
        self.viewer.pickup_dropped.connect(self._add_pickup)
        self.viewer.mode_changed.connect(self._on_mode_changed)

        self.levels = {}
        self._level_names = {}
        self.new_levels = {}                # {chunk: new_levels.Level} the project adds
        self.linked_clone = None            # the chunk of an older project's town clone
        self.level_version = 0

        # Area or one of its rooms. Inside, the game never draws the
        # area's own mesh - a room is only the actors its scene table
        # spawns (game/actor_sim.py) - so a room is shown alone.
        self._filling_views = False
        self.view_box = QComboBox(self)
        self.view_box.setMinimumWidth(300)
        self.view_box.setMinimumContentsLength(26)
        self.view_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.view_box.setToolTip(
            _tr("Which part of the area to show. The area is the level Tomba "
            "walks around; a room is what the game draws once he walks "
            "through a door - the actors its scene table spawns, and the "
            "chests that only appear in there."))
        self.view_box.currentIndexChanged.connect(self._apply_view)
        self.view_box.activated.connect(self._on_view_chosen)

        # Which save the actors run from - see LevelScene.load.
        self.progress_box = QComboBox(self)
        self.progress_box.setMinimumWidth(170)
        self.progress_box.setMinimumContentsLength(14)
        self.progress_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for label, value in ((N_("All"), BOTH), (N_("Fresh game"), FRESH),
                             (N_("Typical for this level"), TYPICAL),
                             (N_("100% complete"), COMPLETE)):
            self.progress_box.addItem(_tr(label), value)
        self.progress_box.setToolTip(
            _tr("Which save the level is shown from.\n\n"
            "All: everything that can stand here, with ⧖ on what a fresh game does not have.\n"
            "Fresh game: a new save, with the intro played.\n"
            "Typical for this level: the items and finished events you would have on "
            "first reaching it. An estimate.\n"
            "100% complete: every item and every event."))
        self.progress_box.currentIndexChanged.connect(self._on_progress_changed)

        self.summary = StatusLine(_tr("Open a disc to pick an area."), self)

        self.table = QTableWidget(0, len(COLUMNS), self)
        self.table.setHorizontalHeaderLabels([_tr(c) for c in COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        # The name takes whatever width the numbers leave, so the list always
        # fills its pane.
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # The name and model columns are the user's to size: drag a header edge (a double-click
        # fits it to the text); the pane scrolls sideways when they are wider than it.
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.resizeSection(0, 280)
        header.resizeSection(1, 130)
        header.setMinimumSectionSize(40)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self._collapsed, self._view_hidden = set(), set()
        self._parents, self._children, self._depth = {}, {}, {}
        from PyQt6.QtGui import QKeySequence, QShortcut
        self.repeat_test = QShortcut(QKeySequence('F5'), self)
        self.repeat_test.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.repeat_test.activated.connect(lambda: self._test_run(repeat=True))
        for key, fold in (("Left", True), ("Right", False)):
            fold_key = QShortcut(QKeySequence(key), self.table)
            fold_key.setContext(Qt.ShortcutContext.WidgetShortcut)
            fold_key.activated.connect(lambda f=fold: self._step_fold(f))
        for key in ("Return", "Enter"):
            warp_key = QShortcut(QKeySequence(key), self.table)
            warp_key.setContext(Qt.ShortcutContext.WidgetShortcut)
            warp_key.activated.connect(lambda: self.warp_button.isEnabled() and self._go_to_warp())
        self.table.itemDoubleClicked.connect(self._on_row_double_clicked)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.setItemDelegateForColumn(0, RowDelegate(
            self.table, on_fold=lambda index: self._toggle_fold(index.data(ROLE))))
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.setShowGrid(False)
        self.table.setMouseTracking(True)

        self.details = QLabel(_tr(_tr("Click something in the view, or pick a row.")), self)
        self.details.setWordWrap(True)
        self.details.setMinimumHeight(72)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)

        self.model_box = QComboBox(self)
        self.model_box.setToolTip(
            _tr("Which part of the area's models this object is drawn with.\n\n"
            "Read out of the code that draws it, and yours to change. A "
            "class that attaches several models over its life is left for "
            "you to pick from."))
        self.model_box.currentIndexChanged.connect(self._on_model_changed)

        self.boxes = {}
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow(_tr("Model"), self.model_box)
        for name, limit, step in (("X", 32767, 16.0), ("Y", 32767, 16.0),
                                  ("Z", 32767, 16.0), ("Angle", 360, 5.0)):
            box = QDoubleSpinBox(self)
            box.setRange(-limit, limit)
            box.setDecimals(0)
            box.setSingleStep(step)
            box.valueChanged.connect(self._on_box_changed)
            self.boxes[name] = box
            form.addRow(_tr(name) if name == "Angle" else name, box)

        # A prop's record is the editor's own, so it has what the game's records do not.
        self.selected_form = form
        for name, limits, step in ((N_("Turn X"), (-360, 360), 5.0), (N_("Turn Z"), (-360, 360), 5.0), (N_("Size"), (1, 799), 5.0)):
            box = QDoubleSpinBox(self)
            box.setRange(*limits)
            box.setDecimals(0)
            box.setSingleStep(step)
            if name == "Size":
                box.setValue(100)
                box.setSuffix(" %")
            box.valueChanged.connect(self._on_box_changed)
            self.boxes[name] = box
            form.addRow(_tr(name), box)
            form.setRowVisible(box, False)

        edit = QGroupBox(_tr("Selected"), self)
        edit_layout = QVBoxLayout(edit)
        edit_layout.setContentsMargins(6, 6, 6, 6)
        edit_layout.addWidget(self.details)
        edit_layout.addLayout(form)
        self.events_button = QPushButton(_tr('Events / actions…'), self)
        self.events_button.setEnabled(False)
        self.events_button.clicked.connect(self._open_events)
        edit_layout.addWidget(self.events_button)
        self.npc_model_button = QPushButton(_tr('Change NPC model…'), self)
        self.npc_model_button.setEnabled(False)
        self.npc_model_button.setToolTip(
            _tr('Choose a registered NPC model. Native story actors can be explicitly '
            'converted to custom NPCs with their own editable event page.'))
        self.npc_model_button.clicked.connect(self._change_npc_model)
        edit_layout.addWidget(self.npc_model_button)
        self.warp_button = QPushButton(_tr('Go to warp destination'), self)
        self.warp_button.setEnabled(False)
        self.warp_button.clicked.connect(self._go_to_warp)
        edit_layout.addWidget(self.warp_button)
        self.redirect_button = QPushButton(_tr("Change exit destination…"), self)
        self.redirect_button.setVisible(False)
        self.redirect_button.clicked.connect(lambda: self._edit_instance(self.viewer.selected))
        edit_layout.addWidget(self.redirect_button)
        # Scripts that belong to the area rather than to anything placed:
        # the conversations area code starts (f_HandleAreaScriptActor).
        self.area_scripts_button = QPushButton(_tr('Area scripts…'), self)
        self.area_scripts_button.setEnabled(False)
        self.area_scripts_button.setToolTip(_tr('Event pages the area itself runs - conversations and cutscenes its own '
                                            'code starts, on the area script actor, which is not placed in the level.'))
        self.area_scripts_button.clicked.connect(self._open_area_scripts)
        edit_layout.addWidget(self.area_scripts_button)

        self.pickup_options = QGroupBox(_tr("Pickup"), self)
        pickup_form = QFormLayout(self.pickup_options)
        self.pickup_kind = QComboBox(self)
        self.pickup_reward = QComboBox(self)
        self.pickup_category = QComboBox(self)
        self.pickup_category.setEnabled(False)
        self.pickup_kind.currentIndexChanged.connect(self._on_pickup_option)
        self.pickup_reward.currentIndexChanged.connect(self._on_pickup_option)
        pickup_form.addRow(_tr("Type"), self.pickup_kind)
        pickup_form.addRow(_tr("Contents / item"), self.pickup_reward)
        pickup_form.addRow(_tr("Item category"), self.pickup_category)
        edit_layout.addWidget(self.pickup_options)
        self.pickup_options.hide()
        from gui.level.door_editor import DoorBox
        self.door_options = DoorBox(self)
        edit_layout.addWidget(self.door_options)
        from gui.level.machine_editor import MachineBox
        self.machine_options = MachineBox(self)
        edit_layout.addWidget(self.machine_options)
        from gui.level.save_look import SaveBox
        self.save_options = SaveBox(self)
        edit_layout.addWidget(self.save_options)

        # A03's Seeds of Strength: a position relative to one track node.
        self.seed_options = QGroupBox(_tr("Seed of Strength"), self)
        seed_form = QFormLayout(self.seed_options)
        self.seed_node = QSpinBox(self)
        self.seed_node.setToolTip(_tr('The game tests this seed only while the trolley is on '
                                      'this track node. Changing it keeps the seed where it is.'))
        self.seed_node.valueChanged.connect(self._on_seed_node)
        nearest = QPushButton(_tr("Nearest node"), self)
        nearest.setToolTip(_tr('Use the track node passing closest to the seed. A seed hung '
                               'over a jump may need a node further along.'))
        nearest.clicked.connect(self._seed_nearest_node)
        node_row = QHBoxLayout()
        node_row.addWidget(self.seed_node, 1)
        node_row.addWidget(nearest)
        seed_form.addRow(_tr("Track node"), node_row)
        self.seed_offset = QLabel(self)
        seed_form.addRow(_tr("Offset"), self.seed_offset)
        edit_layout.addWidget(self.seed_options)
        self.seed_options.hide()

        self.keep_button = QPushButton(_tr("Keep models"), self)
        self.keep_button.setToolTip(
            _tr("Write the models picked by hand into labels/placements.json, "
            "so this area opens with them next time."))
        self.keep_button.clicked.connect(self._keep_models)
        self.name_button = QPushButton(_tr("Name model..."), self)
        self.name_button.setToolTip(
            _tr("Call the selected object's model something.\n\n"
            "A whole character is named under its file id, so every "
            "object drawn from it reads the same; a single part of an "
            "asset pack is named under its own group. Kept in "
            "labels/placements.json beside the bindings."))
        self.name_button.clicked.connect(self._name_model)
        self.gif_button = QPushButton(_tr("Save GIF..."), self)
        self.gif_button.setToolTip(
            _tr("Record the selected row - an effect, a sprite, anything with an "
            "animated texture - alone and framed, as an animated GIF over one "
            "loop of it. With nothing selected, the whole view."))
        self.gif_button.clicked.connect(lambda: self.viewer.save_gif())
        from gui.level.level_undo import LevelUndo
        from PyQt6.QtGui import QKeySequence, QShortcut
        self.undo = LevelUndo(self)
        self.undo_button = QPushButton(_tr("Undo"), self)
        self.undo_button.setToolTip(_tr("Undo the last level edit (Ctrl+Z)."))
        self.undo_button.clicked.connect(self.undo.undo)
        self.redo_button = QPushButton(_tr("Redo"), self)
        self.redo_button.setToolTip(_tr("Redo (Ctrl+Y or Ctrl+Shift+Z)."))
        self.redo_button.clicked.connect(self.undo.redo)
        for keys, slot in (("Ctrl+Z", self.undo.undo), ("Ctrl+Y", self.undo.redo),
                           ("Ctrl+Shift+Z", self.undo.redo)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        for keys, slot in ((QKeySequence.StandardKey.Copy, self._copy), (QKeySequence.StandardKey.Paste, self._paste),
                           (QKeySequence.StandardKey.Delete, self._delete)):
            for widget in (self.viewer, self.table):
                shortcut = QShortcut(QKeySequence(keys), widget)
                shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                shortcut.activated.connect(slot)
        self.undo.changed = self._undo_changed
        self._undo_changed()
        self.viewer.geometry_requested.connect(self._add_geometry)
        self.viewer.collision_edit_requested.connect(self._edit_collision)
        self.viewer.edit_starting.connect(lambda: self.undo.remember())
        self.viewer.edit_cancelled.connect(self.undo.forget_last)
        self.apply_button = QPushButton(_tr("Apply changes"), self)
        self.apply_button.setToolTip(_tr("Apply level changes to the working game files for project/disc saving."))
        self.apply_button.clicked.connect(lambda: self.apply_changes(announce=True))
        self.save_button = QPushButton(_tr("Export overlay..."), self)
        self.save_button.setToolTip(
            _tr("Write a copy of this area's Axx.BIN with the positions and "
            "pickup options as they are here. Apply changes first when adding records."))
        self.save_button.clicked.connect(self._save_overlay)
        # Three per row, so the outliner column can be narrow.
        buttons = QGridLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(4)
        for i, button in enumerate((self.undo_button, self.redo_button, self.keep_button,
                                    self.name_button, self.gif_button, self.save_button)):
            buttons.addWidget(button, i // 3, i % 3)
        edit_layout.addWidget(self.apply_button)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        from gui.level.level_gallery import GalleryTab, LevelGallery
        self.gallery = LevelGallery(self)
        self.level_label = QLabel(self)
        self.level_label.setObjectName("prominentPickerLabel")
        self.progress_label = QLabel(_tr("Progress"), self)
        self.rooms_label = QLabel(_tr("Rooms"), self)
        for box, label in ((self.view_box, self.rooms_label),
                           (self.progress_box, self.progress_label)):
            label.setObjectName("prominentPickerLabel")
            box.setObjectName("prominentPicker")
            box.setCursor(Qt.CursorShape.PointingHandCursor)
        # The modes and Test run stay in the middle: both sides share what is left evenly.
        before, after = QHBoxLayout(), QHBoxLayout()
        before.addWidget(self.level_label)
        before.addWidget(self.summary, 1)
        before.addWidget(self.progress_label)
        before.addWidget(self.progress_box)
        top.addLayout(before, 1)
        top.addWidget(self.viewer.mode_bar)
        top.addLayout(after, 1)

        button = self.settings_button = QPushButton(_tr("Level settings…"), self)
        settings = QMenu(button)
        self.clone_action = settings.addAction(_tr("Clone level and link exits…"), self._clone_town)
        settings.addAction(_tr("Export level template…"), self._export_level_template)
        self.geometry_action = settings.addAction(_tr("Edit level geometry…"), self._open_geometry)
        self.added_geometry = []            # what gui/level/add_geometry.py can take back
        self.add_geometry_action = settings.addAction(_tr("Add geometry from a file…"), lambda: self._add_geometry())
        self.undo_geometry_action = settings.addAction(_tr("Undo added geometry"), self._undo_geometry)
        self.undo_geometry_action.setEnabled(False)
        settings.addAction(_tr("Edit collision…"), self._edit_collision)
        self.music_action = settings.addAction(_tr("Background music…"), self._choose_area_music)
        self.weather_action = settings.addAction(_tr("Outdoor weather…"), self._choose_area_weather)
        self.weather_action.setVisible(False)
        settings.addAction(_tr("Haze range in preview…"), self._choose_haze_range)
        # Not setMenu(): that adds an arrow, over the end of the text in some themes.
        button.clicked.connect(lambda: settings.popup(button.mapToGlobal(QPoint(0, button.height()))))
        after.addWidget(self.settings_button)
        after.addStretch(1)
        after.addWidget(self.rooms_label)
        after.addWidget(self.view_box, 2)
        # Shared by the tab over the view's edge and the View menu.
        shown = QSettings("Tomba2Edit", "Tomba2Edit").value("level/thumbnails", True, type=bool)
        self.gallery_action = QAction(_tr("Level thumbnails"), self, checkable=True)
        self.gallery_action.setChecked(shown)
        self._gallery_width = self.gallery.column_width()

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.table, 1)
        left_layout.addWidget(edit)
        left_layout.addLayout(buttons)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        self.palette = PlacementPalette(self)
        self.palette.setEnabled(False)
        # Presets left, the face/sprite texture right; the handle between
        # them drags, so the UV page can be as wide as it needs to be.
        palette_panel = self._bottom_split = QSplitter(Qt.Orientation.Horizontal, self)
        palette_box = QWidget(self)
        palette_layout = QVBoxLayout(palette_box)
        palette_layout.setContentsMargins(6, 3, 6, 0)
        palette_panel.addWidget(palette_box)
        palette_panel.setChildrenCollapsible(False)
        self.palette_label = QLabel((_tr("Add objects - drag into the level")), self)
        palette_layout.addWidget(self.palette_label)
        palette_layout.addWidget(self.palette)
        viewport_splitter = QSplitter(Qt.Orientation.Vertical, self)
        # The presets and the texture run under the thumbnails to the window's edge.
        columns = self._columns = QSplitter(Qt.Orientation.Horizontal, self)
        columns.addWidget(self.viewer)
        columns.addWidget(self.gallery)
        columns.setStretchFactor(0, 1)
        columns.setStretchFactor(1, 0)
        columns.setCollapsible(1, False)
        columns.setSizes([1200, self._gallery_width])
        viewport_splitter.addWidget(columns)
        viewport_splitter.addWidget(palette_panel)
        viewport_splitter.setStretchFactor(0, 1)
        viewport_splitter.setStretchFactor(1, 0)
        viewport_splitter.setSizes([700, 200])
        splitter.addWidget(viewport_splitter)
        # The selected face's palette and page with its UVs, as in the MDAT and
        # SMST views - beside the presets, there only while a face is selected.
        self.texture = TexturePanel(self.viewer, stem=lambda f: f"area{self.chunk:02X}_" + (f["label"].replace(" ", "_") if f.get("label")
                                                                    else f"packet{f['address']:X}"),
                                    parent=self, compact=True)
        self.texture.setMinimumWidth(240)
        self.texture.hide()
        self.viewer.face_changed.connect(self._show_face_texture)
        palette_panel.addWidget(self.texture)
        palette_panel.setStretchFactor(0, 1)
        palette_panel.setStretchFactor(1, 0)
        palette_panel.splitterMoved.connect(self._remember_texture_width)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 1490])
        if not shown:
            self._fit_gallery(False)
        self.gallery_action.toggled.connect(self._show_gallery)
        info = self.viewer.info_action
        info.setChecked(QSettings("Tomba2Edit", "Tomba2Edit").value("level/view_info", True, type=bool))
        self.viewer.views.show_info()
        info.toggled.connect(self._show_view_info)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # Across the top of both: what is open belongs to the whole tab, not
        # to the list on the left, and the view gets the width back.
        top.setContentsMargins(6, 4, 6, 4)
        top.setSpacing(6)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)
        self.gallery_tab = GalleryTab(self.gallery_action, self.viewer, self)
        self.gallery_tab.attach()
        self._enable(False)

    # --- the disc -----------------------------------------------------

    def retranslate(self, tr):
        """Notes live on the scene's objects, not on a widget."""
        self._scene_memory_cache.clear()
        if self._level_names:
            self._level_names = {k: tr(v) for k, v in self._level_names.items()}
            self._refresh_levels()
            self._show_level_name()
        if self.scene is None:
            return
        for instance in self.scene.instances:
            instance.note = tr(instance.note)
        self.scene.notes = [tr(note) for note in self.scene.notes]

    def _show_view_info(self, on):
        QSettings("Tomba2Edit", "Tomba2Edit").setValue("level/view_info", on)
        self.viewer.views.show_info()

    def _show_gallery(self, on):
        QSettings("Tomba2Edit", "Tomba2Edit").setValue("level/thumbnails", on)
        self._fit_gallery(on)

    def _fit_gallery(self, on):
        """Hidden, the view takes its whole width; shown, it comes back as wide as it was."""
        sizes = self._columns.sizes()
        if not on and sizes[1]:
            self._gallery_width = max(sizes[1], self.gallery.column_width())
        self.gallery.setVisible(on)
        if on:
            self._columns.setSizes([sum(sizes) - self._gallery_width, self._gallery_width])

    def _refresh_levels(self):
        from gui.level.level_browser import level_choices
        self.levels = level_choices(self._level_names, self._playtest_build, self.new_levels, self.linked_clone)
        self.gallery.fill(self.levels)

    def _show_level_name(self):
        title = self.levels.get((self.chunk, self.level_version))
        if title:
            name = title.replace("\n", " · ")
            self.level_label.setText(name)
            self.level_label.setToolTip(f"AREA_{self.chunk:02X} · {name}")
            self.gallery.select(self.chunk, self.level_version)

    # --- levels the project adds (game/new_levels.py) ------------------

    @property
    def exe_path(self):
        """MAIN.EXE as the level on screen sees it; `main_path` is the one every level shares."""
        if not self.main_path or self.chunk not in self.new_levels:
            return self.main_path
        from game import level_files
        return level_files.exe_for(self.main_path, self.overlay_for_area(self.chunk))

    @exe_path.setter
    def exe_path(self, path):
        self.main_path = path

    def donor(self, chunk):
        """The game's own page `chunk` is or was made from."""
        return self.new_levels[chunk].source if chunk in self.new_levels else chunk

    @property
    def native_chunk(self):
        return self.donor(self.chunk)

    def _area_of(self, chunk):
        """The resident area level `chunk` runs as."""
        donor = self.donor(chunk)
        return donor - level_scene.FIRST_AREA_CHUNK - level_scene.PURIFIED_OFFSET * (donor in level_scene.PURIFIED_CHUNKS)

    def shown_as(self, chunk, version):
        """The game's own chunk whose tile stands for this level: stopped time goes by the cursed one."""
        donor = self.donor(chunk)
        return (donor - level_scene.PURIFIED_OFFSET if version == 2 and donor in level_scene.PURIFIED_CHUNKS
                else donor)

    def copy_source(self, chunk, version):
        """The page a new level made from this version is copied from, or None."""
        from game import new_levels
        if not new_levels.available() or (chunk, version) not in self.levels:
            return None
        if chunk in self.new_levels:
            return chunk if chunk != self.linked_clone or version == 0 else None
        source = level_scene.stopped_chunk(chunk) if version == 2 else chunk
        return source if new_levels.supported(source) else None

    def can_copy(self, chunk, version):
        return self.copy_source(chunk, version) is not None

    def _find_new_levels(self):
        from game import new_levels, town_clone
        self.new_levels, self.linked_clone = {}, None
        if not self._playtest_build or not new_levels.available():
            return
        self.new_levels = new_levels.levels(Path(self.main_path).read_bytes())
        chunk = town_clone.CHUNK
        path = None if chunk in self.new_levels else self.overlay_for_area(chunk)
        if path:
            area = town_clone.template_area(Path(path).read_bytes())
            self.linked_clone = chunk
            self.new_levels[chunk] = new_levels.Level(chunk, area, False, new_levels.native_chunk(area), frozenset(),
                                                      town_clone.TEMPLATES[area] + " (clone)")

    def refresh_new_levels(self):
        """A level's name or entrances changed."""
        self._find_new_levels()
        self._level_names.update({chunk: level.name for chunk, level in self.new_levels.items()})
        self._refresh_levels()
        self._show_level_name()

    def load_level(self, chunk):
        version = next((version for key, version in self.levels if key == chunk), None)
        if version is not None and (chunk, version) != (self.chunk, self.level_version):
            self.load_area(chunk, version)

    def set_disc(self, dat_path, idx_path, overlay_for_area, vram_for_area,
                 area_names=None, exe_path=None):
        """Point the tab at an open disc. `overlay_for_area` and
        `vram_for_area` are MainWindow's - the Level Editor has no
        business working out where an Axx.BIN lives or how to decompress
        a VRAM chunk when the window already knows both."""
        self._cancel_load()
        self._warp_first = self._door_first = None
        self.scene = None
        back, self._come_back = self._come_back, None
        self.dat_path = dat_path
        self.idx_path = idx_path
        self.overlay_for_area = overlay_for_area
        self.vram_for_area = vram_for_area
        self.exe_path = exe_path
        from game import game_build
        self._playtest_build = game_build.use(exe_path).name if exe_path and os.path.isfile(exe_path) else None
        self.chunk = None
        self.level_version = 0
        self.level_label.clear()
        self._background_cache.clear()
        self._sprite_cache.clear()
        self._scene_memory_cache.clear()
        self._placement_dirty = False
        self._placement_files.clear()
        self._saved_files = {}
        self._find_new_levels()
        self._repair_legacy_pickups()
        areas = {}
        for chunk in self._areas_with_rooms():
            name = (area_names or {}).get(chunk)
            if chunk in self.new_levels:
                name = self.new_levels[chunk].name
            areas[chunk] = (label_text(name) or f'AREA_{chunk:02X}').removeprefix(f'AREA_{chunk:02X} ')
        self._level_names = areas
        self._refresh_levels()
        self._enable(bool(self.levels))
        if back is not None and back[0] in self.levels:
            _key, self.scene, view = back
            self.load_area(*back[0], keep_camera=self.scene is not None, keep_view=view)
        elif self.levels:
            self.load_area(*next((key for key in self.levels if key[0] not in self.new_levels), next(iter(self.levels))))
        else:
            self.summary.setText(_tr("This disc holds no areas with a level in them."))

    def place(self):
        """What is on screen, JSON-safe, for come_back_to()."""
        if self.chunk is None:
            return None
        waiting = self._camera_back
        camera = waiting[1] if waiting and waiting[0] == (self.chunk, self.level_version) else self.viewer.camera_controls.place()
        view = self._requested_view if self._loading else self.view_box.currentData()
        return {"chunk": self.chunk, "version": self.level_version, "edit": self.viewer.edit_mode,
                "progress": self.progress_box.currentIndex(), "view": view, "camera": camera}

    def come_back_to(self, place):
        """Have the next set_disc open what place() described; anything unreadable opens the first level."""
        self._come_back = self._camera_back = None
        try:
            key = int(place["chunk"]), int(place["version"])
            view, camera = place.get("view"), [float(v) for v in place.get("camera") or ()]
            progress, edit = int(place.get("progress", 0)), bool(place.get("edit", True))
        except (AttributeError, KeyError, TypeError, ValueError):
            return
        self._cancel_load()
        self.chunk = None                   # so that the switches below load nothing
        (self.viewer.edit_action if edit else self.viewer.preview_action).setChecked(True)
        if 0 <= progress < self.progress_box.count():
            self.progress_box.blockSignals(True)
            self.progress_box.setCurrentIndex(progress)
            self.progress_box.blockSignals(False)
        self._come_back = key, None, tuple(view) if isinstance(view, list) else view
        if len(camera) == 6:
            self._camera_back = key, camera

    def _areas_with_rooms(self):
        """Which chunks are worth opening.

        A room MDAT is the usual reason, but not the only one: the Water
        Temple's chunk has no room in it at all and still holds a
        140K asset pack and a table saying where its contents stand, so
        an asset pack counts too. What is left out is the menus, the
        cutscenes and the empty slots, which have neither."""
        out = []
        if not self.idx_path or not os.path.exists(self.idx_path):
            return out
        for chunk in range(os.path.getsize(self.idx_path) // 0x800):
            try:
                _start, files = area_files(self.idx_path, chunk)
            except (OSError, ValueError):
                continue
            pack = any(file_id == level_scene.ASSET_PACK_ID and size > 0
                       for _i, file_id, _o, size in files)
            if pack or self._has_mesh(chunk):
                out.append(chunk)
        return out

    def _has_mesh(self, chunk):
        """Whether room_entries finds any; its own meshes are the quick ones to look for."""
        try:
            if mdat.area_mdat_entries(self.idx_path, self.dat_path, chunk):
                return True
        except (OSError, ValueError, struct.error):
            return False
        return bool(room_entries(self.idx_path, self.dat_path, chunk))

    def _test_run(self, *, repeat=False):
        from gui.level.playtest import launch
        if self.scene is not None and not self._loading and self.viewer.test_action.isEnabled():
            launch(self, repeat=repeat)

    def _enable(self, on):
        self.gallery.setEnabled(on)
        self.viewer.test_action.setEnabled(on and bool(self.exe_path))
        self.settings_button.setEnabled(on)
        self.music_action.setEnabled(on and bool(self.exe_path))
        for widget in (self.table, self.model_box,
                       self.keep_button, self.save_button,
                       *self.boxes.values()):
            widget.setEnabled(on)
        self.progress_box.setEnabled(on)
        self.palette.setEnabled(on and self.viewer.edit_mode
                                and not getattr(self, "_loading", False))
        self.apply_button.setEnabled(on)

    def _on_mode_changed(self, edit):
        """Simulation <-> Edit: drop whatever the other mode was loading and
        reload this area its way, same camera, same room."""
        self.palette_label.setText(
            _tr("Add objects - drag into the level") if edit
            else _tr("Add objects - switch to Edit mode to place them"))
        self.palette.setEnabled(edit and self.scene is not None
                                and not getattr(self, "_loading", False))
        if self.chunk is not None and self.dat_path:
            self.load_area(self.chunk, keep_camera=True,
                           keep_view=self.view_box.currentData())

    # --- loading an area ----------------------------------------------

    def _on_progress_changed(self, _index):
        # Edit mode's scene holds every run, so there the choice only hides rows.
        if self.scene is not None and self._stage_progress != TIME_STOPPED and (
                self._stage_fast or not self._loading and self._progress_held()):
            self._apply_view(frame=False)
            return
        # The camera and the Rooms choice stay put: the same shot of the same
        # place under the other progress is what makes the two comparable.
        if not self._filling and self.chunk is not None and self.dat_path:
            self.load_area(self.chunk, keep_camera=True,
                           keep_view=self.view_box.currentData())

    def _progress_held(self):
        """Does the scene in hand hold the chosen progress?"""
        wanted = self.progress_box.currentData()
        return (self.scene.progress == BOTH if wanted == BOTH
                else wanted in getattr(self.scene, "held_states", ()))

    def _cancel_load(self):
        self._load_generation = getattr(self, "_load_generation", 0) + 1
        for loader in getattr(self, "_loaders", ()):
            loader.cancel()

    def load_area(self, chunk, version=None, *, keep_camera=False, keep_view=None):
        """Start a cancellable background load; the GUI remains navigable."""
        if not self.idx_path or not os.path.exists(self.idx_path) or not self.dat_path or not os.path.exists(self.dat_path):
            # No disc (or its files are gone): say so, instead of a worker traceback.
            self.summary.setText(_tr("No disc is open for the Level Editor (TOMBA2.IDX / TOMBA2.DAT not found). "
                                 "Open the disc or project again, then pick the area."))
            return
        if version is None:
            made = self.new_levels.get(chunk)
            version = 2 if made and made.stopped else int(self.donor(chunk) in level_scene.PURIFIED_CHUNKS)
            # Following a warp must never silently opt into an experimental state.
            carry = self.level_version == 2 and chunk-4 in NATIVE_STOPPED
            if (self.chunk == chunk or carry) and (chunk, self.level_version) in self.levels:
                version = self.level_version
        if (chunk, version) not in self.levels:
            self.summary.setText(_tr('This version is missing from the project.'))
            return
        if not self.apply_changes():
            return
        self._close_events()
        self.undo.clear()
        from gui.level.progressive_load import LevelLoad
        from PyQt6.QtWidgets import QApplication
        self._cancel_load()
        self._stop_cycling()
        self._sprite_timer.stop()
        # The first progressive snapshot intentionally contains only rooms
        # and markers.  It cannot yet list an interior's actors, so its Rooms
        # combo may temporarily fall back to Area.  Keep the user's requested
        # room separately until all later snapshots have had a chance to
        # provide it; never promote that temporary fallback into the request.
        self._requested_view = keep_view
        self._keep_view = keep_view
        # The scene on screen, not self.chunk: a switch made before this
        # area's first stage still shows the last area, with its VRAM.
        # Time stopped runs the purified chunk's data under the cursed key.
        data_chunk = self._stage_chunk = level_scene.stopped_chunk(chunk) if version == 2 else chunk
        same = self.scene is not None and self.scene.chunk_index == data_chunk
        keep_camera = keep_camera and same
        # A Progress switch keeps the scene in hand - and the room it shows -
        # until the other one is complete, rather than starting from markers.
        self._hold_stages = keep_camera
        self.chunk = chunk
        self._last_test_run = None
        self.level_version = version
        self._show_level_name()
        self.progress_box.setVisible(version != 2)
        self.progress_label.setVisible(version != 2)
        if self._warp_first and not self._warp_first.far and self._warp_first.chunk != chunk:
            self._warp_first = None
        if self._door_first and not self._door_first.far and self._door_first.chunk != chunk:
            self._door_first = None
        self._loading = True
        self._stage_seen = self._hold_stages
        self._stage_keep_camera = keep_camera
        self._stage_overlay = self.overlay_for_area(chunk)
        self._stage_fast = self.viewer.edit_mode
        self._stage_progress = (TIME_STOPPED if version == 2 else BOTH if self._stage_fast
                                else self.progress_box.currentData())
        self._stage_started = time.perf_counter()
        generation = self._load_generation
        self._stage_language = i18n.language     # the worker's, too
        self.summary.setText(_tr('AREA_{0:02X}: loading room and background…').format(chunk))
        self.viewer.show_status(_tr('AREA_{0:02X}: loading room and background…').format(chunk))
        # Navigation, room filtering and selection remain available. Editing
        # starts once the authoritative result arrives, so a later stage can
        # never overwrite a user's model/position change.
        self.viewer.loading = True
        self.viewer.busy_ring.set_busy(True)
        self.palette.setEnabled(False)
        self.apply_button.setEnabled(False)
        for button in (self.keep_button, self.name_button, self.save_button,
                       self.gif_button):
            button.setEnabled(False)
        for box in self.boxes.values():
            box.setEnabled(False)
        self.model_box.setEnabled(False)
        cached = self._scene_memory_cache.get(
            (data_chunk, self._stage_progress, self._stage_fast, i18n.language))
        if cached is not None:
            QTimer.singleShot(0, lambda: self._accept_stage(generation, cached))
            return
        loader = LevelLoad((self.dat_path, self.idx_path, data_chunk,
                            self._stage_overlay, self.exe_path,
                            self._stage_progress, self._stage_fast,
                            getattr(self.scene, 'kept_as', None) if same else None), self)
        if not hasattr(self, "_loaders"):
            self._loaders = []
        self._loaders.append(loader)
        loader.stage.connect(lambda payload, g=generation: self._accept_stage(g, payload))
        loader.status.connect(lambda text, g=generation: self._load_status(g, text))
        loader.failed.connect(lambda error, g=generation: self._load_failed(g, error))
        loader.finished.connect(lambda job=loader: self._release_loader(job))
        if not getattr(self, "_shutdown_hook", False):
            QApplication.instance().aboutToQuit.connect(self.shutdown_loaders)
            self._shutdown_hook = True
        loader.start()

    def _release_loader(self, loader):
        if loader in self._loaders:
            self._loaders.remove(loader)
        loader.deleteLater()

    def shutdown_loaders(self):
        """Stop the level-load workers and wait for their threads.

        A level load runs in a thread of its own for around twenty
        seconds, and Qt takes the whole process down - abort(), a crash
        report, no clean exit - if a running QThread is destroyed with
        the window. Called from the window's closeEvent and from
        aboutToQuit, whichever comes first."""
        self._cancel_load()
        for loader in list(getattr(self, "_loaders", ())):
            loader.wait()

    def _load_failed(self, generation, error):
        if generation != self._load_generation:
            return
        self._loading = False
        self.viewer.loading = False
        self.viewer.busy_ring.set_busy(False, done=False)
        self.summary.setText(_tr("Level loading failed. The last completed stage is still "
                             "available for viewing.\n") + error)
        self.viewer.show_status(_tr('AREA_{0:02X}: loading failed').format(self.chunk), done=True)
        print(error, flush=True)

    def _on_view_chosen(self, _row):
        """The user's pick, which later load stages keep."""
        self._requested_view = self._keep_view = self.view_box.currentData()

    def _load_status(self, generation, text):
        if generation == self._load_generation and self._loading:
            self.viewer.show_status(text)

    @staticmethod
    def _stage_key(instance):
        key = instance_key(instance)
        if key is not None:
            return (instance.role, instance.scene, repr(key))
        return (instance.role, instance.scene, instance.label,
                round(instance.x), round(instance.y), round(instance.z))

    def _accept_stage(self, generation, payload):
        if generation != self._load_generation:
            return
        state, vram, phases, sprites, prepared, title, complete = payload
        if self._hold_stages and not complete:
            return
        # Each stage blocks the UI while it is applied: timed, to see which.
        marks = [("start", time.perf_counter())]
        hidden = set()
        selected = None
        if self._stage_seen and self.scene is not None:
            # The room asked for - by load_area, or picked from the combo
            # meanwhile (_on_view_chosen) - never a stage's own fallback.
            self._keep_view = self._requested_view
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                old = self._instance(item.data(ROLE)) if item else None
                if old is not None and item.checkState() != Qt.CheckState.Checked:
                    hidden.add(self._stage_key(old))
            old = self._instance(self.viewer.selected)
            if old is not None:
                selected = self._stage_key(old)
        scene = LevelScene()
        scene.__dict__.update(state)
        late = i18n.translator_from(self._stage_language)
        if late:
            for instance in scene.instances:
                instance.note, instance.label = late(instance.note), late(instance.label)
            scene.notes = [late(note) for note in scene.notes]
        self.scene = scene
        self._update_area_scripts()
        # Textured VRAM colours what this stage saw drawn.
        from psx import vram_preview
        vram_preview.publish_level(self.chunk, vram_preview.scene_regions(scene))
        from psx.vram_viewer import vram_index_image
        if not self._stage_seen or vram != self._shown_vram:
            self._shown_vram = vram
            self.viewer.set_vram(vram, vram_index_image(vram) if vram else None)
            self.viewer.export_name = f"AREA_{self.chunk:02X}"
        target = getattr(self, '_warp_arrival', None)
        level = self.new_levels.get(self.chunk)
        self.viewer.opening = ((target[2], True) if target is not None and target[0] == self.chunk
                               and target[1] == scene.area_index and target[2] >= 0
                               else (min(level.arrivals) if level is not None and level.arrivals else 0, False))
        self.viewer.load_scene(scene,
            frame=not self._stage_seen and not self._stage_keep_camera,
            prepared=prepared[:4])
        back, self._camera_back = self._camera_back, None
        if back is not None and back[0] == (self.chunk, self.level_version):
            self.viewer.camera_controls.put(back[1])
        marks.append(("scene", time.perf_counter()))
        stopped = getattr(scene, "progress", None) == TIME_STOPPED and scene.area_index in NATIVE_STOPPED
        animations = prepared[4]
        if stopped and animations:
            # The overlay's palette and UV steppers test the time-stopped flag
            # (A01 801112c0, A06 80115bc8, A07/A08 Stream*AnimatedVramTiles):
            # only what actor code stepped with the flag set still moves.
            cluts, uvs, rules = animations
            stepped = set((scene.build().get("uv_frames") or {}))
            animations = ({}, {c: a for c, a in uvs.items() if c in stepped}, rules)
            phases = phases[:1]
        self.viewer.load_animations(self._stage_overlay, prepared=animations,
                                    chunk_index=scene.chunk_index)
        self._phases, self._phase = phases, 0
        from formats.models.smst_viewer import grey_palette
        self.viewer.set_palette_filter(grey_palette if stopped else None)
        self.viewer.set_background(phases[0][0] if phases else None)       # greyed by the viewer while time is stopped
        self.viewer.set_sprites(*sprites)
        marks.append(("animations+sprites", time.perf_counter()))
        self._loading = not complete
        self.viewer.loading = not complete
        self.viewer.busy_ring.set_busy(not complete)
        self._keep_view = getattr(self, "_requested_view", self._keep_view)
        self._populate()
        self._filling = True
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            instance = self._instance(item.data(ROLE))
            if instance is None:
                continue
            key = self._stage_key(instance)
            if key in hidden:
                item.setCheckState(Qt.CheckState.Unchecked)
            if key == selected:
                self.table.selectRow(row)
                self.viewer.select(instance.index)
        self._filling = False
        marks.append(("table", time.perf_counter()))
        self._apply_view(frame=False)
        marks.append(("view", time.perf_counter()))
        print(f"stage '{title}' applied in {marks[-1][1] - marks[0][1]:.2f}s: "
              + ", ".join(f"{name} {t - marks[n][1]:.2f}s"
                          for n, (name, t) in enumerate(marks[1:])))
        has_motion = self.viewer.animating or len(phases) > 1 or self.native_chunk in (8,12,15,30)
        self.viewer.animate_action.setEnabled(
            self.viewer.animate_action.isEnabled() or has_motion)
        if has_motion and self.viewer.animate_wanted:
            self.viewer.animate_action.setChecked(True)
        self._sync_motion_animation(self.viewer.animate_action.isChecked())
        self._stage_seen = True
        count = sum(i.flip is None for i in scene.instances)
        self.summary.setText(_tr('AREA_{0:02X}: {1} - {2} objects. ').format(self.chunk, _tr(title), count)
                            + (_tr('Loaded in {0:.1f}s.').format(time.perf_counter() - self._stage_started)
                               if complete else _tr("You can explore while loading continues.")))
        if complete:
            target = getattr(self, '_warp_arrival', None)
            if target is not None and target[0] == self.chunk:
                self._warp_arrival = None
                self._frame_arrival(target[1], target[2])
            self.palette.setEnabled(self.viewer.edit_mode)
            from gui.level import machine_editor
            self.palette.set_area(scene.area_index, machine_editor.welcome(self), machine_editor.outside(self))
            self.apply_button.setEnabled(True)
            self.viewer.show_status(
                _tr('AREA_{0:02X} loaded in {1:.1f}s').format(self.chunk, time.perf_counter() - self._stage_started), done=True)
            post, self._warp_post = self._warp_post, None
            if post is not None and post[0] == self.chunk:
                other = next((i for i in scene.instances if i.placement is not None and i.follow is None
                              and post[1] in (i.placement.handler, (i.placement.handler, i.placement.slot))), None)
                if other is not None:
                    self.viewer.select(other.index)
                    self._fly((other.x, other.y, other.z), self._shot_at(other.game_position))
            wanted, self._select_when_loaded = self._select_when_loaded, None
            made = next((i for i in scene.instances if wanted and i.placement is not None
                         and (i.placement.handler, i.placement.slot) == wanted), None)
            if made is not None:
                self.viewer.select(made.index)
            if self._warp_first and self._warp_first.far and self._warp_first.chunk != self.chunk:
                self.viewer.show_status(_tr("Now drop Warp pair where the other post should stand."), done=True)
            if self._door_first and self._door_first.far and self._door_first.chunk != self.chunk:
                self.viewer.show_status(_tr("Now drop the same door where the other one should stand."), done=True)
            self._remember(self._scene_memory_cache,
                           (self._stage_chunk, self._stage_progress, self._stage_fast, i18n.language),
                           payload, keep=6)
            for button in (self.keep_button, self.name_button, self.save_button,
                           self.gif_button):
                button.setEnabled(True)
        self._show_details(self.viewer.selected)

    def _load_sprites(self, scene, vram):
        """Cut every frame this level's pickups need and hang them.

        A crystal is a sprite out of the bank every area shares, not a
        model, so it cannot come through the scene's geometry - see
        gui/level/pickup_sprites.py."""
        self.viewer.set_sprites(None, ())
        self._sprite_timer.stop()
        if not vram:
            return
        cache_key = (scene.chunk_index, scene.progress, id(vram))
        cached = self._sprite_cache.get(cache_key)
        if cached is not None:
            self.viewer.set_sprites(*cached)
            return
        try:
            # Keep captured particles as deduplicated native cards, using
            # the same compact atlas as the progressive area loader.
            from gui.level.load_worker import sprites
            atlas, quads = sprites(scene, vram)
        except Exception as e:
            scene.notes.append(_tr("couldn't cut the pickup sprites: {0}").format(e))
            return
        if atlas is None or not quads:
            return
        self._remember(self._sprite_cache, cache_key, (atlas, quads))
        self.viewer.set_sprites(atlas, quads)

    def _next_sprite_tick(self):
        self.viewer.advance_sprites()

    def set_weather(self, checked):
        self.viewer.show_weather = checked
        self._sync_motion_animation(self.viewer.animate_action.isChecked())

    def _sync_motion_animation(self, checked):
        """Make Animate the master switch for every kind of level motion
        but the weather, which View > Show has of its own."""
        # The cursed areas' own snow and rain - see gui/level/native_snow.py.
        from gui.level import native_snow
        from game import area_settings, clone_environment, weather_effects, depth_cue
        overlay = getattr(self.scene, "overlay_data", b"")
        clone_weather = 0
        chunk = self.native_chunk
        enabled = area_settings.weather_enabled(overlay, chunk)
        native=None
        stopped = (getattr(self.scene, 'progress', None) == TIME_STOPPED
                   and self.scene.area_index in NATIVE_STOPPED)
        native_area = self.scene.area_index == 11 or (
            (stopped or chunk not in level_scene.PURIFIED_CHUNKS)
            and bool(depth_cue.sites(self.scene.area_index, stopped)))
        if overlay and native_area:
            try:native=weather_effects.settings(overlay,self.scene.area_index,stopped)
            except ValueError:pass
        if native is not None:
            enabled=bool(native['snow'] or native.get('clouds',False))
        self.weather_action.setText(_tr('Weather effects…'))
        if overlay and self.scene.area_index in range(9):
            try:
                _, selected, mask = clone_environment.settings(overlay, self.scene.area_index)
                if selected and mask & (2 if chunk in level_scene.PURIFIED_CHUNKS else 1):
                    clone_weather = (selected, *clone_environment.controls(overlay))
            except ValueError:
                clone_weather = 0
            if (enabled is None and native is None) or clone_weather:
                enabled = bool(clone_weather)
        self.weather_action.setVisible(enabled is not None)
        clouds=getattr(self.viewer,'native_clouds',None)
        if native is not None and native.get('clouds') and clouds is None:
            from gui.level.native_clouds import CloudSurface
            clouds=self.viewer.native_clouds=CloudSurface(self.viewer,self.view_box.currentData)
        if clouds is not None:
            clouds.configure(self.scene,bool(native and native.get('clouds') and self.viewer.show_weather and not stopped and not clone_weather))
        weather = getattr(self.viewer, "native_snow", None)
        if weather is None and (clone_weather or chunk in native_snow.EFFECTS):
            weather = self.viewer.native_snow = native_snow.WeatherOverlay(
                self.viewer, self.view_box.currentData)
        if weather is not None:
            weather.run(chunk, self.viewer.show_weather and enabled is not False and not stopped,
                        clone_weather,(dict(native,snow=False) if chunk in level_scene.PURIFIED_CHUNKS and native else native) if not clone_weather else None)
        if checked:
            if self.viewer.animating:
                self._sprite_timer.start(max(20, round(1000 / TICK_HZ)))
            if len(self._phases) > 1:
                hold = self._phases[self._phase][1]
                self._phase_timer.start(max(20, hold))
            return
        self._sprite_timer.stop()
        self._phase_timer.stop()
        self.viewer._sprite_tick = 0
        self.viewer._sprite_dirty = True
        if self._phases:
            self._phase = 0
            self.viewer.set_background(self._phases[0][0])
        self.viewer.update()

    def _load_background(self, scene, vram, overlay):
        """Render the area's BGMP, and every frame of it that moves.

        What moves is read out of the area's overlay - the same table
        the room's own animated palettes come from (see
        formats/animation/clut_anim.py) - rather than guessed at from the
        colours. Guessing was wrong in both directions: it had AREA_09's
        sky rippling when the game holds it still, and it found one of
        AREA_04's three moving palettes."""
        self._phases = []
        self._phase = 0
        cache_key = (scene.chunk_index, scene.progress, id(vram), overlay)
        cached = self._background_cache.get(cache_key)
        if cached is not None:
            self._phases = cached
            self.viewer.set_background(
                self._phases[0][0] if self._phases else None)
            if len(self._phases) > 1 and self.viewer.animate_action.isChecked():
                self._phase_timer.start(self._phases[0][1])
            return
        entry = scene.by_id.get(level_scene.BACKGROUND_ID)
        if not entry or not entry[1]:
            from game import sky_gradient
            sky = sky_gradient.image(overlay)
            if sky is not None:
                scene.notes.append(
                    _tr("no background picture: the sky is the gradient ")
                    + sky_gradient.DRAWERS[os.path.basename(overlay)[:3].upper()]
                    + " draws")
                self.viewer.set_background(sky)
                return
            scene.notes.append(
                _tr("this area holds no background - some levels are indoors "
                "and simply have none"))
            self.viewer.set_background(None)
            return
        try:
            background = load_bgmp(self.dat_path, scene.dat_start,
                                   entry[0], entry[1])
            textures = bgmp_render.BackgroundTextures(vram) if vram else None
            offset = bgmp_render.detect_page_y_offset(background, textures)
            self._phases = self._background_frames(
                background, vram, offset, overlay, scene.native_chunk)
            if scene.progress == TIME_STOPPED and scene.area_index in NATIVE_STOPPED:
                self._phases = self._phases[:1]     # the palette stepper is gated too
        except Exception as e:
            scene.notes.append(_tr("the background wouldn't draw: {0}").format(e))
            self.viewer.set_background(None)
            return
        # An area that draws a sky gradient at the back of the ordering
        # table shows it through every transparent texel of its picture -
        # the water pig boss's picture is nothing else.
        from game import sky_gradient
        sky = sky_gradient.image(overlay)
        if sky is not None and self._phases:
            self._phases = [(sky_gradient.under(picture, sky), ms)
                            for picture, ms in self._phases]
        self.viewer.set_background(self._phases[0][0] if self._phases else None)
        self._remember(self._background_cache, cache_key, self._phases)
        if len(self._phases) > 1 and self.viewer.animate_action.isChecked():
            self._phase_timer.start(self._phases[0][1])

    @staticmethod
    def _remember(cache, key, value, keep=8):
        """Small in-session LRU-ish cache; arrays and sprite atlases are big."""
        cache.pop(key, None)
        cache[key] = value
        while len(cache) > keep:
            cache.pop(next(iter(cache)))

    def _background_frames(self, background, vram, offset, overlay, chunk_index=None):
        """[(picture, milliseconds), ...] over one loop of the
        background, which for most areas is one still frame.

        A palette the overlay animates is written into a copy of the
        area's VRAM before the tiles are cut from it, exactly as the
        game writes it into the real thing - so what comes out is the
        disc's own colours rather than a rotation of the ones it starts
        with. Frames that come out identical are held rather than
        repeated, which is what keeps the count down to something worth
        rendering."""
        still = [(np.asarray(bgmp_render.render_background(
            background, bgmp_render.BackgroundTextures(vram) if vram else None,
            offset).convert("RGB"), dtype=np.uint8), 0)]
        if not vram or not overlay:
            return still
        try:
            _base, found = clut_anim.load_animations(overlay, chunk_index=chunk_index)
        except Exception:
            return still
        # Only the palettes this background actually draws through.
        wanted = {background.clut_address + index * PALETTE_STRIDE
                  for index in background.palettes_used}
        moving = [a for a in found if a.address in wanted]
        if not moving:
            return still

        period = 1
        for animation in moving:
            period = period * animation.loop_ticks // gcd(period,
                                                          animation.loop_ticks)
        runs = []
        for tick in range(period):
            state = tuple(a.frame_at(tick) for a in moving)
            if not runs or runs[-1][0] != state:
                if len(runs) >= MAX_PHASES:
                    break
                runs.append([state, 0])
            runs[-1][1] += 1

        frames = []
        for state, ticks in runs:
            patched = bytearray(vram)
            for animation, frame in zip(moving, state):
                at = animation.address
                patched[at:at + len(animation.frames[frame])] = \
                    animation.frames[frame]
            picture = bgmp_render.render_background(
                background, bgmp_render.BackgroundTextures(patched), offset)
            frames.append((np.asarray(picture.convert("RGB"), dtype=np.uint8),
                           max(20, round(ticks * 1000 / TICK_HZ))))
        return frames

    def _stop_cycling(self):
        self._phase_timer.stop()

    def _next_phase(self):
        if len(self._phases) < 2:
            self._phase_timer.stop()
            return
        self._phase = (self._phase + 1) % len(self._phases)
        picture, hold = self._phases[self._phase]
        self.viewer.set_background(picture)
        self._phase_timer.start(hold)

    # --- the list -----------------------------------------------------

    # --- nesting ------------------------------------------------------

    def _parent_map(self, instances):
        """{index: parent index} for what rides, spawns or rests on another
        row: a pickup or sprite its spawner carries (follow), a chest's
        contents (pickup_parent), and a chest standing on a moving thing -
        a platform - judged by where it is. The smallest thing it is
        inside wins, so a chest on a lift nests under the lift rather than
        under the room round both."""
        by_index = {i.index: i for i in instances}
        parents = {}
        for instance in instances:
            link = (instance.follow[0] if instance.follow else instance.rides[0] if instance.rides
                    else instance.pickup_parent)
            if link in by_index and link != instance.index:
                parents[instance.index] = link
        carriers = []
        positions = self.viewer._positions()
        for candidate in instances:
            if (candidate.role == "room" or candidate.assembly is None
                    or not candidate.vertex_count or candidate.index in parents):
                continue
            box = self.viewer._instance_box(candidate, positions)
            if box is None:
                continue
            x0, x1, y0, y1, z0, z1 = box
            if max(x1 - x0, y1 - y0, z1 - z0) > NEST_MAX_SIZE:
                continue
            carriers.append((candidate, box, (x1 - x0) * (y1 - y0) * (z1 - z0)))
        for instance in instances:
            if (instance.index in parents or instance.role == "room"
                    or not (instance.pickup is not None
                            or "chest" in instance.label.lower())):
                continue
            best = None
            for candidate, box, volume in carriers:
                x0, x1, y0, y1, z0, z1 = box
                if (candidate.index == instance.index
                        or candidate.scene != instance.scene
                        or not x0 <= instance.x <= x1
                        or not z0 <= instance.z <= z1
                        or not y0 - NEST_SLACK <= instance.y <= y1 + NEST_SLACK):
                    continue
                if best is None or volume < best[1]:
                    best = (candidate.index, volume)
            if best is not None:
                parents[instance.index] = best[0]
        # Follow links can loop (A follows B follows A): cut each loop open.
        for start in list(parents):
            seen, at = {start}, parents.get(start)
            while at is not None and at in parents:
                if at in seen:
                    del parents[start]
                    break
                seen.add(at)
                at = parents[at]
        return parents

    def _part_rows(self, instance):
        """Rows for the parts an instance is built from - none unless it has
        several, each with its own span of vertices."""
        spans = instance.spans or ()
        if (instance.role == "room" or len(instance.sources) < 2
                or len(spans) != len(instance.sources)):
            return []
        owners = getattr(instance.assembly, "owners", None) or ()
        rows = []
        for part, span in enumerate(spans):
            if not span or part >= PART_STRIDE:
                continue
            who = f"{owners[part][1]}: " if part < len(owners) else ""
            rows.append(PartRow(instance, part,
                                _tr('part {0} - {1}{2}').format(part, who, self._source_text(instance.sources[part]))))
        return rows if len(rows) > 1 else []

    def _nest(self, instances):
        """The rows in tree order - each parent followed by what is under it
        - and how deep each one sits."""
        parents = self._parent_map(instances)
        children = {}
        for index, parent in parents.items():
            children.setdefault(parent, []).append(index)
        by_index = {i.index: i for i in instances}
        # An instance's parts come first under it, before what rests on it.
        for instance in instances:
            rows = self._part_rows(instance)
            for row in rows:
                by_index[row.index] = row
                parents[row.index] = instance.index
            if rows:
                children[instance.index] = ([r.index for r in rows]
                                            + children.get(instance.index, []))
        self._parents, self._children = parents, children
        ordered, depth, seen = [], {}, set()

        def visit(instance, level):
            if instance.index in seen:
                return
            seen.add(instance.index)
            ordered.append(instance)
            depth[instance.index] = level
            for child in children.get(instance.index, ()):
                visit(by_index[child], level + 1)

        for instance in instances:
            if instance.index not in parents:
                visit(instance, 0)
        for instance in instances:       # a cycle would leave rows out
            visit(instance, 0)
        return ordered, depth

    def _tree_data(self, instance):
        """What the row delegate draws the tree from."""
        index = instance.index
        parent = self._parents.get(index)
        siblings = self._children.get(parent, ())
        # Per ancestor below the top: does its line go on past this row.
        goes_on, above, seen = [], parent, {index}
        while above is not None and above not in seen and self._parents.get(above) is not None:
            seen.add(above)
            up = self._parents[above]
            goes_on.append(self._children[up][-1] != above)
            above = up
        return {row_delegate.DEPTH: self._depth.get(index, 0),
                row_delegate.HAS_CHILDREN: bool(self._children.get(index)),
                row_delegate.FOLDED: index in self._collapsed,
                row_delegate.LAST: bool(siblings) and siblings[-1] == index,
                row_delegate.CONTINUES: tuple(reversed(goes_on))}

    def _set_tree_data(self, item, instance):
        for role, value in self._tree_data(instance).items():
            item.setData(role, value)

    def _folded_away(self, index):
        """Whether an ancestor of this row is folded."""
        seen = set()
        parent = self._parents.get(index)
        while parent is not None and parent not in seen:
            if parent in self._collapsed:
                return True
            seen.add(parent)
            parent = self._parents.get(parent)
        return False

    def _apply_folds(self):
        """Hide the rows the chosen view or a folded parent takes out."""
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            index = item.data(ROLE)
            instance = self._instance(index)
            self.table.setRowHidden(row, index in self._view_hidden
                                    or (index < 0 and self._parents.get(index) in self._view_hidden)
                                    or self._folded_away(index)
                                    or (instance is not None and instance.flip is not None))

    def _set_folded(self, index, folded):
        if not self._children.get(index) or (index in self._collapsed) == folded:
            return
        (self._collapsed.add if folded else self._collapsed.discard)(index)
        row = self._row_of(index)
        if row is not None:
            before, self._filling = self._filling, True
            try:
                self._set_tree_data(self.table.item(row, 0), self._instance(index))
            finally:
                self._filling = before
        self._apply_folds()

    def _reveal(self, index):
        """Unfold whatever hides this row."""
        parent = self._parents.get(index)
        seen = set()
        while parent is not None and parent not in seen:
            seen.add(parent)
            self._set_folded(parent, False)
            parent = self._parents.get(parent)

    def _toggle_fold(self, index):
        self._set_folded(index, index not in self._collapsed)

    def _step_fold(self, fold):
        """Left folds the selected row, or steps to its parent; Right unfolds."""
        index = self.viewer.selected
        if index is None:
            return
        if fold:
            if self._children.get(index) and index not in self._collapsed:
                self._set_folded(index, True)
            elif self._parents.get(index) is not None:
                self.viewer.select(self._parents[index])
        else:
            self._set_folded(index, False)

    def _populate(self):
        self._filling = True
        instances = [i for i in self.scene.instances if i.flip is None] if self.scene else []
        self._collapsed = set()
        self._view_hidden = set()
        self._parents, self._children, self._depth = {}, {}, {}
        if instances:
            instances, self._depth = self._nest(instances)
            # Everything with something under it opens folded.
            self._collapsed = set(self._children)
        # A ResizeToContents column re-measures every row on each setItem:
        # 2.3s of a stalled window for AREA_0A's 329 rows. Measure once.
        header = self.table.horizontalHeader()
        fitted = [c for c in range(self.table.columnCount())
                  if header.sectionResizeMode(c) == QHeaderView.ResizeMode.ResizeToContents]
        for column in fitted:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(instances))
            for row, instance in enumerate(instances):
                if isinstance(instance, PartRow):
                    name = QTableWidgetItem(label_text(instance.label))
                    name.setToolTip(label_text(instance.label))
                    self._set_tree_data(name, instance)
                    name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    name.setCheckState(Qt.CheckState.Checked)
                    name.setData(ROLE, instance.index)
                    name.setData(DOT_COLOR, instance_color(instance.instance))
                    self.table.setItem(row, 0, name)
                    self._fill_part_row(row, instance)
                    continue
                name = QTableWidgetItem(label_text(instance.label))
                name.setToolTip(label_text(instance.label))
                self._set_tree_data(name, instance)
                name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                name.setCheckState(Qt.CheckState.Checked)
                name.setData(ROLE, instance.index)
                # The modern theme's dot: the colour it is marked in in the view.
                name.setData(DOT_COLOR, instance_color(instance))
                self.table.setItem(row, 0, name)
                self._fill_row(row, instance)
        finally:
            for column in fitted:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.table.setUpdatesEnabled(True)
        self._filling = False
        self.table.clearSelection()
        self.viewer.set_hidden_groups(())
        self.model_box.clear()
        self._show_details(None)
        self._fill_views()
        self._apply_view(frame=False)

    # --- area or room -------------------------------------------------

    def _fill_views(self):
        """Area, then every interior by the game's own number (src_Interior,
        its scene index less one). One whose scene table is missing or empty,
        or whose actors draw nothing, is listed too, saying so."""
        # Open the outdoor area by default; progress switches preserve the
        # user's current room choice (see load_area).
        current = getattr(self, "_keep_view", None)
        self._filling_views = True
        self.view_box.clear()
        parts = getattr(self.scene, "area_parts", None) or []
        if parts:
            for part, name in enumerate(parts):
                self.view_box.addItem(_tr('Area - {0}').format(name) if name else
                                      _tr('Area - Part {0}').format(part + 1), ('part', part))
        else:
            self.view_box.addItem(_tr("Area"), None)
        instances = self.scene.instances if self.scene else []
        tables = getattr(self.scene, "room_tables", {}) or {}
        found = {i.scene for i in instances if i.scene is not None}
        # The gaps between rooms with something in them; an area whose only
        # table is an empty one (the bosses) has no rooms at all.
        last = max(found, default=0)
        scenes = sorted(found | {s for s in tables if s <= last})
        for scene in scenes:
            rows = [i for i in instances if i.scene == scene and i.flip is None]
            names = [label_text(room_row_name(i)) for i in rows]
            if tables.get(scene, 0) is None and not rows:
                what = _tr("no scene table - no door leads here")
            elif tables.get(scene) == 0 and not rows:
                what = _tr("empty scene table")
            else:
                shown = [n for n in dict.fromkeys(names) if n][:ROOM_NAMES]
                more = len(set(names)) - len(shown)
                what = (_tr('{0} row(s): {1}').format(len(rows), ", ".join(shown))
                        + (_tr(' +{0} more').format(more) if more > 0 else ""))
            title = getattr(self.scene, "room_names", {}).get(scene - 1)
            self.view_box.addItem(_tr('Room {0}').format(scene - 1) + (f" ({title})" if title else "") + f" - {what}", scene)
            self.view_box.setItemData(self.view_box.count() - 1,
                                      (f"{title}\n" if title else "") + ("\n".join(sorted(set(names))) or what),
                                      Qt.ItemDataRole.ToolTipRole)
        if scenes:
            self.view_box.addItem(_tr("Area and every room"), "all")
        for row in range(self.view_box.count()):
            if self.view_box.itemData(row) == current:
                self.view_box.setCurrentIndex(row)
                break
        else:
            self.view_box.setCurrentIndex(0)
        self._filling_views = False

    def _outside_area_view(self):
        """Whether the view shows a room or everything, not the area or a part of it."""
        view = self.view_box.currentData()
        return view is not None and not (isinstance(view, tuple) and view[0] == 'part')

    def _apply_view(self, *_args, frame=True):
        """Hide what is not in the chosen area or room - rows and view both
        - on top of whatever rows are unticked."""
        if self.scene is None or self._filling_views:
            return
        view = self.view_box.currentData()
        filtered = set()
        progress = self.progress_box.currentData()
        if progress not in getattr(self.scene, "held_states", ()):
            progress = None                 # All, or a scene that has only one run
        floors = (getattr(self.scene, "room_floors", None) or {}).get(view, ())
        for instance in self.scene.instances:
            if view == "all":
                shown = True
            elif isinstance(view, tuple) and view[0] == 'part':
                shown = instance.scene is None and instance.area_part == view[1]
            elif view is None:
                shown = instance.scene is None
            else:
                shown = instance.scene == view or instance.index in floors
            if not shown or (progress is not None and instance.states is not None
                             and progress not in instance.states):
                filtered.add(instance.index)
        unchecked = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            if (item.data(Qt.ItemDataRole.CheckStateRole) is not None
                    and item.data(ROLE) >= 0
                    and item.checkState() != Qt.CheckState.Checked):
                unchecked.add(item.data(ROLE))
        # A recorded effect's later frames have no row of their own.
        self._view_hidden = filtered
        self._apply_folds()
        self.viewer.set_view(*((None, view[1]) if isinstance(view, tuple) else (view,)))
        self.viewer.set_hidden_groups(filtered | unchecked)
        self._sync_hidden_parts()
        # Only an interior is framed: it is somewhere else entirely. The area,
        # alone or with its rooms, keeps the shot the user had.
        if frame and view not in (None, "all"):
            from gui.widgets.camera_controls import LEVEL_HEADING
            shot = self._room_shot(view) if isinstance(view, int) else None
            self.viewer.frame_visible(shot[1] if shot else LEVEL_HEADING)

    def _shot_at(self, point, room=None):
        """The game's camera with Tomba on the floor nearest `point` (game units), or None."""
        from game import entry_camera, level_run
        from gui.level import playtest
        try:
            rows = level_run.arrivals_for(Path(self.exe_path).read_bytes(), self.scene.area_index)
            arrival, start, plane, flags = playtest.custom_start(
                self.scene, rows, tuple(round(v) for v in point), room)
        except (OSError, TypeError, ValueError):
            return None
        if flags is None:
            flags = (rows[arrival][4] & 0x780) | (plane or 0)
        elif room is not None:
            flags |= 0x800 | (room - 1) << 12
        return entry_camera.shot(self.scene, arrival, (*start, flags))

    def _room_shot(self, room, door=None):
        """The same just inside `room`: at `door`, the one outside, or where a test run starts."""
        from game import level_run
        from gui.level import playtest
        if door is not None:
            here = np.array([door.x, door.y, door.z])
            inside = [i for i in self.scene.instances if i.scene == room and i.warp_return_position is not None]
            entry = min(inside, key=lambda i: np.linalg.norm(np.array(i.warp_return_position) - here), default=door)
            shot = self._shot_at(entry.game_position, room)
            if self._in_room(shot, room):
                return shot
        try:
            rows = level_run.arrivals_for(Path(self.exe_path).read_bytes(), self.scene.area_index)
            point, _flags = playtest.interior_start(self.scene, room, rows)
        except (OSError, TypeError, ValueError):
            return None
        shot = None if point is None else self._shot_at(point, room)
        return shot if self._in_room(shot, room) else None

    def _in_room(self, shot, room):
        """Whether the shot looks at the room itself, not at a doorway far from it."""
        if shot is None:
            return False
        verts = self.viewer._positions()
        walls = [verts[i.first_vertex:i.first_vertex + i.vertex_count]
                 for i in self.viewer.instances if i.scene == room and i.vertex_count]
        if not walls:
            return False
        walls = np.concatenate(walls)
        return bool(np.all(shot[0] >= walls.min(axis=0) - 0.5) and np.all(shot[0] <= walls.max(axis=0) + 0.5))

    def _fly(self, point, shot):
        """To `shot`, or without one close to `point` (view units) from the angle the camera has."""
        if shot is not None:
            self.viewer.fly_to_shot(shot)
        else:
            self.viewer.camera_controls.glide_to(tuple(v / 1000.0 for v in point), 2.0)

    def _sync_part_row(self, index, part):
        """Highlight the row of the part picked in the view."""
        if self._filling or index is None:
            return
        key = index if part is None else part_key(index, part)
        if self._row_of(key) is None:
            key = index
        row = self._row_of(key)
        if row is None:
            return
        self._filling = True
        try:
            self._reveal(key)
            self.table.clearSelection()
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))
        finally:
            self._filling = False

    def _on_part_selected(self, index, part):
        instance = self._instance(index)
        if instance is None:
            return
        self._sync_part_row(index, part)
        self._show_details(index)
        if part is None or not 0 <= part < len(instance.sources):
            return
        file_id, group = instance.sources[part]
        named = self.scene.named(((file_id, group),))
        text = (_tr('<b>part {0}</b>: id {1} group {2}').format(part, file_id, group)
                + (f" - {named}" if named else ""))
        owners = getattr(instance.assembly, "owners", None) or ()
        if 0 <= part < len(owners):
            # The whole actor that drew it is what the box goes round.
            number, handler, position = owners[part]
            members = self.viewer.sub_object(instance, part)
            parts = ", ".join(f"id {f} g{g}" for f, g in
                              (instance.sources[n] for n in members))
            where = ", ".join(f"{v:.0f}" for v in position)
            text = (_tr('<b>{0}</b> (actor {1}, at {2}): {3} part(s) - {4}<br>').format(handler, number, where, len(members), parts) + text)
        self.details.setText(text + _tr("<br>") + self.details.text())
        print(f"selected part: '{instance.label}' part {part} = id {file_id} "
              f"group {group}" + (f" '{named}'" if named else ""))

    def _fill_part_row(self, row, part_row):
        instance, part = part_row.instance, part_row.part
        owners = getattr(instance.assembly, "owners", None) or ()
        where = (tuple(f"{v:.0f}" for v in owners[part][2])
                 if part < len(owners) else ("", "", ""))
        for column, text in ((1, self._source_text(instance.sources[part])),
                             (2, where[0]), (3, where[1]), (4, where[2]), (5, "")):
            self.table.setItem(row, column, QTableWidgetItem(text))

    def _fill_row(self, row, instance):
        if instance.assembly is not None and len(instance.sources) > 1:
            model = _tr('{0} ({1} parts)').format(instance.name, len(instance.sources))
        elif instance.sources:
            model = " + ".join(self._source_text(s) for s in instance.sources)
        elif instance.drawn_as_sprite:
            model = "sprite"
        else:
            model = "-" if instance.role == "room" else "unknown"
        gx, gy, gz = instance.game_position
        for column, text in ((1, model), (2, f"{gx:.0f}"),
                             (3, f"{gy:.0f}"), (4, f"{gz:.0f}"),
                             (5, f"{instance.angle:.0f}")):
            item = self.table.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row, column, item)
            item.setText(text)

    def _row_of(self, index):
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(ROLE) == index:
                return row
        return None

    def _sync_hidden_parts(self):
        """Hand the viewer the parts whose eye is closed."""
        parts = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            key = item.data(ROLE) if item is not None else None
            if (key is not None and key < 0
                    and item.checkState() != Qt.CheckState.Checked):
                parts.add(part_of_key(key))
        self.viewer.set_hidden_parts(parts)

    def _on_item_changed(self, item):
        if self._filling or item.column() != 0:
            return
        if item.data(ROLE) < 0:
            self._sync_hidden_parts()
            return
        self.viewer.set_group_hidden(item.data(ROLE),
                                     item.checkState() != Qt.CheckState.Checked)

    def _on_row_selected(self):
        if self._filling:
            return
        rows = self.table.selectionModel().selectedRows()
        index = (self.table.item(rows[0].row(), 0).data(ROLE) if rows else None)
        if index is not None and index < 0:
            # A part row: its instance, then exactly that part.
            owner, part = part_of_key(index)
            self._filling = True
            try:
                if self.viewer.selected != owner:
                    self.viewer.select(owner)
                self.viewer.select_part(part, exact=True)
            finally:
                self._filling = False
            return
        self.viewer.select(index)

    def _on_row_double_clicked(self, item):
        """Frame the row's object, the way F does."""
        index = self.table.item(item.row(), 0).data(ROLE)
        if index is None:
            return
        if index < 0:
            self._on_row_selected()
        else:
            self.viewer.select(index)
        self.viewer.frame_selection()

    def _remember_texture_width(self, *_):
        if self.texture.isVisible():
            self._texture_width = self._bottom_split.sizes()[1]

    def _show_face_texture(self, face):
        if face is None:
            # No face picked (Face mode clicks a sprite and reports none): a selected
            # sprite still has its own page to show.
            face = self._sprite_polygon(self.viewer.selected)
        if face is not None and not self.texture.isVisible():
            # First showing (or after hiding): start 420 wide, then keep whatever
            # the user drags it to while it stays up.
            width = getattr(self, "_texture_width", 420)
            total = max(self._bottom_split.width(), width + 200)
            self._bottom_split.setSizes([total - width, width])
        self.texture.setVisible(face is not None)
        self.texture.show_polygon(face)

    def _sprite_polygon(self, index):
        """The texture record of a selected sprite, or None
        (gui/level/sprite_uv.py)."""
        instance = self._instance(index)
        if instance is None or self.scene is None:
            return None
        from gui.level import sprite_uv
        try:
            return (sprite_uv.polygon_for(self.scene, instance,
                                          getattr(self.viewer, "_sprite_tick", 0))
                    or sprite_uv.geometry_polygon(self.viewer, index))
        except Exception as exc:
            print(f"sprite UV preview: {exc}", flush=True)
            return None

    def _show_sprite_texture(self, index):
        """A selected sprite has no faces to pick: show the page its pieces
        come from instead."""
        polygon = self._sprite_polygon(index)
        if polygon is not None:
            self._show_face_texture(polygon)

    def _on_view_selection(self, index):
        self._show_details(index)
        self._show_sprite_texture(index)
        if self._filling:
            return
        self._filling = True
        try:
            self.table.clearSelection()
            if index is not None:
                self._reveal(index)
            row = self._row_of(index) if index is not None else None
            if row is not None:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
        finally:
            self._filling = False

    def _on_instance_moved(self, index):
        self._scene_memory_cache.clear()
        self._placement_dirty = True
        instance = self._instance(index)
        row = self._row_of(index)
        if instance is None or row is None:
            return
        self._filling = True
        self._fill_row(row, instance)
        self._fill_boxes(instance)
        self._fill_seed_options(instance)
        self._filling = False

    # --- the selected instance ----------------------------------------

    def _instance(self, index):
        instances = self.scene.instances if self.scene else []
        if index is None or not 0 <= index < len(instances):
            return None
        return instances[index]

    def _source_text(self, source):
        """'id 12 g17' - with the part's name, given in the SMST viewer, if
        it has one."""
        file_id, group = source
        name = self.scene.named((source,)) if self.scene is not None else ""
        return f"id {file_id} g{group}" + (f" '{name}'" if name else "")

    def _print_selection(self, instance):
        """Name what was picked in the level by where it is written.

        An object is a record in an overlay's placement table, so that -
        table, record number, file offset - is what identifies it; the
        model it draws with is named by the DAT ids it comes from."""
        if instance is None:
            self.pickup_options.hide()
            self.seed_options.hide()
            print("selected: nothing")
            return
        area = f"AREA_{self.chunk:02X}" if self.chunk is not None else "level"
        bits = [f"{area} {instance.role} #{instance.index}",
                f"'{instance.label}'"]
        if instance.pickup is not None:
            bits.append(instance.pickup.describe())
            bits.append(_tr('record {0} of pickup table {1} @ 0x{2:X} in the overlay').format(instance.pickup.index, instance.pickup.table, instance.pickup.offset))
        placement = instance.placement
        if placement is not None:
            bits.append(_tr('kind {0} slot {1}').format(placement.kind, placement.slot))
            bits.append(_tr('handler 0x{0:X}').format(placement.handler)
                        if isinstance(placement.handler, int)
                        else _tr('handler {0}').format(placement.handler))
            bits.append(_tr('record {0} of table {1} @ 0x{2:X} in the overlay').format(placement.index, placement.table, placement.offset))
            sign = self.sign_for(placement)
            if sign is not None:
                bits.append(_tr('signpost, shows sign text {0}: ').format(sign[0]) + repr(sign[1]))
        if instance.room is not None:
            bits.append(_tr('room MDAT {0}').format(instance.room))
        if instance.sources:
            bits.append("model " + ", ".join(self._source_text(s)
                                             for s in instance.sources))
        bits.append("at ({:.0f}, {:.0f}, {:.0f})".format(*instance.game_position)
                    + _tr(' turned {0:.0f} deg').format(instance.angle))
        print("selected: " + "  ".join(bits))

    def sign_for(self, placement):
        """(id, text) a signpost object (resident handler 0x80073CD8) shows, or None."""
        from game import signs
        overlay = getattr(self.scene, 'overlay_data', None)
        own = None if overlay is None else signs.custom_text(overlay, placement.handler)
        if own is not None:
            return signs.OWN_SLOT, own
        if placement.handler != signs.HANDLER or not self.exe_path or not self.dat_path:
            return None
        try:
            if getattr(self, '_sign_bank', None) is None:
                self._sign_bank = signs.sign_bank(self.dat_path, self.idx_path)
            from pathlib import Path
            return signs.sign_text(Path(self.exe_path).read_bytes(), self._sign_bank, placement.slot)
        except (OSError, ValueError):
            return None

    def sign_for_instance(self, instance):
        """(id, text) of a signpost object, placed or spawned from a scene table, or None."""
        from game import signs
        scene = self.scene
        placement = getattr(instance, 'placement', None)
        if placement is not None:
            return self.sign_for(placement)
        handler = getattr(scene, 'event_handlers', {}).get(instance.index)
        slot = getattr(scene, 'event_variants', {}).get(instance.index)
        if handler != signs.HANDLER or slot is None:
            return None
        return self.sign_for(SimpleNamespace(handler=handler, slot=slot))

    def _clone_town(self):
        import tempfile
        from formats.archive import project_file
        from game import town_clone
        choices = list(town_clone.TEMPLATES.values())
        chosen, ok = QInputDialog.getItem(self, _tr("Clone level and link exits"),
            _tr("Connect Coal Mining Town's walking exit to a copy of:"), choices, 0, False)
        if not ok:
            return
        from gui.level import warp_editor
        template = next(area for area, name in town_clone.TEMPLATES.items() if name == chosen)
        try:
            arrivals = warp_editor.arrivals(self, Path(self.exe_path).read_bytes(), template,
                                           2 if template == 1 else 0, 0)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr("Town clone"), str(exc))
            return
        if arrivals is None:
            return
        path, _ = QFileDialog.getSaveFileName(self,
            _tr("Create linked level project"), chosen + " clone.t2p", project_file.FILTER)
        if not path:
            return
        if not path.lower().endswith(".t2p"):
            path += ".t2p"
        window = self.window()
        try:
            with tempfile.TemporaryDirectory() as stage:
                if not window.save_translation_project(stage, announce=False, snapshot_only=True):
                    return
                root = Path(stage)
                manifest = json.loads((root / project_file.MANIFEST).read_text(encoding="utf-8"))
                cd = root / manifest["cd_folder"]
                files = town_clone.build(*[(cd / ("TOMBA2." + ext)).read_bytes()
                                           for ext in ("DAT", "IDX", "IMG")],
                                         (root / "MAIN.EXE").read_bytes(),
                                         (root / "BIN/A02.BIN").read_bytes(),
                                         (root / "BIN/A01.BIN").read_bytes() if chosen == town_clone.TEMPLATES[1] else None)
                start, end = town_clone.clone_record(files["TOMBA2.IDX"])
                data = bytearray(files["TOMBA2.DAT"])
                files["A02.BIN"], data[start:end] = town_clone.link_arrivals(
                    files["MAIN.EXE"], files["A02.BIN"], data[start:end], *arrivals)
                files["TOMBA2.DAT"] = bytes(data)
                for name, blob in files.items():
                    folder = cd if name.startswith("TOMBA2.") else root / "BIN" if name.endswith(".BIN") else root
                    (folder / name).write_bytes(blob)
                project_file.pack(stage, path, manifest)
            if window.open_project_file(path):
                if (town_clone.CHUNK, 0) in self.levels:
                    self.load_area(town_clone.CHUNK)
                    window.main_tabs.setCurrentWidget(self)
        except (ValueError, OSError, project_file.ProjectFileError) as exc:
            QMessageBox.warning(self, _tr("Town clone"), str(exc))

    def _export_level_template(self):
        import tempfile
        from formats.archive import repacker
        from game import level_template
        if self.scene is None or self._loading:
            return
        if not self.scene.overlay_path or not self.exe_path:
            QMessageBox.information(self, _tr("Level template"), _tr("Open a gameplay area first."))
            return
        path, _ = QFileDialog.getSaveFileName(self, _tr("Export level template"),
            _tr('Level {0} template.zip').format(self.scene.area_index), _tr("Level template (*.zip)"))
        if not path or not self.apply_changes():
            return
        window = self.window()
        try:
            edits = window._pack_pending_txtd_edits()
            if edits is None:
                return
            edits += window._pack_pending_file_edits()
            with tempfile.TemporaryDirectory() as stage:
                dat, idx = Path(self.dat_path), Path(self.idx_path)
                if edits:
                    packed_dat, packed_idx = Path(stage) / dat.name, Path(stage) / idx.name
                    repacker.repack_files(dat, idx, edits, packed_dat, packed_idx)
                    dat, idx = packed_dat, packed_idx
                img = window._edited_img()
                if img is None:
                    img = Path(self.dat_path).with_name("TOMBA2.IMG").read_bytes()
                level_template.export(path, dat.read_bytes(), idx.read_bytes(), img,
                    Path(self.scene.overlay_path).read_bytes(), Path(self.exe_path).read_bytes(),
                    self.native_chunk, self.scene.area_index, self.native_chunk in level_scene.PURIFIED_CHUNKS)
            self.viewer.show_status(_tr('Level template exported to {0}.').format(path), done=True)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr("Level template export failed"), str(exc))

    def can_add_geometry(self):
        from game import game_build
        return bool(self.scene and not game_build.current().demo
                    and room_entries(self.idx_path, self.dat_path, self.scene.chunk_index))

    def _add_geometry(self, point=None):
        from gui.level import add_geometry
        add_geometry.add(self, point)

    def _edit_collision(self):
        from gui.level import collision_editor
        collision_editor.open_editor(self)

    def _undo_geometry(self):
        from gui.level import add_geometry
        if self.added_geometry:
            add_geometry.undo(self)

    def refresh_geometry_actions(self):
        self.undo_geometry_action.setEnabled(bool(self.added_geometry))

    def _open_geometry(self):
        if self.scene is None or self._loading:
            return
        window = self.window()
        entries = room_entries(self.idx_path, self.dat_path, self.scene.chunk_index)
        if not entries:
            QMessageBox.information(self, _tr("Level geometry"), _tr("This area has no indexed level mesh."))
            return
        labels = []
        for n, (address, size, source) in enumerate(entries, 1):
            item = window.address_item.get(address)
            labels.append(f"{n}. {item.text() if item else source}")
        index = 0
        if len(entries) > 1:
            picked, ok = QInputDialog.getItem(self, _tr("Level geometry"), _tr("Mesh to edit:"), labels, 0, False)
            if not ok:
                return
            index = labels.index(picked)
        address = entries[index][0]
        prefer = next((loc for loc in window.address_locations.get(address, ()) if loc[0] == self.scene.chunk_index), None)
        if not window.reveal_address(address, prefer):
            QMessageBox.information(self, _tr("Level geometry"), _tr("The mesh could not be located in the Indexed View."))

    def _set_clone_environment(self, track=None, weather=None, controls=None, tracks=None, mask=None):
        from game import area_settings, clone_environment, town_clone
        path = self.scene.overlay_path
        overlay = Path(path).read_bytes()
        area = self.scene.area_index
        clone = town_clone.side(overlay) == 1
        current, previous, current_mask = clone_environment.settings(overlay, area)
        if tracks is None:
            tracks = current if track is None else (track,)*3
        if weather is not None and not clone and area+4 in area_settings.WEATHER:
            overlay = area_settings.set_weather(overlay, area+4, False)
        weather = previous if weather is None else weather
        intensity, wind = controls or clone_environment.controls(overlay)
        donor = None
        if weather:
            source = self.window().bin_file_path(clone_environment.SOURCES[weather][0])
            if source:
                donor = Path(source).read_bytes()
        main, edited = clone_environment.edit(
            Path(self.exe_path).read_bytes(), overlay, tracks[0], weather, donor, intensity, wind,
            area=None if clone else area, tracks=tracks, mask=mask or current_mask)
        self._placement_files.update(self._write_placement_files({self.exe_path: main, path: edited}))
        self.scene.overlay_data = edited
        self._scene_memory_cache.clear()
        self._sync_motion_animation(self.viewer.animate_action.isChecked())

    def _choose_haze_range(self):
        scale, ok = QInputDialog.getDouble(
            self, _tr("Haze range in preview…"),
            _tr("Distance multiplier (1 = game range)"),
            self.viewer.haze_scale, 0.1, 50.0, 1)
        if ok:
            self.viewer.haze_scale = scale
            self.viewer.update()

    def _choose_area_weather(self):
        if self.scene is None or self._loading:
            return
        try:
            from game import depth_cue
            overlay=Path(self.scene.overlay_path).read_bytes()
            stopped = (getattr(self.scene, 'progress', None) == TIME_STOPPED
                       and self.scene.area_index in NATIVE_STOPPED)
            native_area = self.scene.area_index == 11 or (
                (stopped or self.native_chunk not in level_scene.PURIFIED_CHUNKS)
                and bool(depth_cue.sites(self.scene.area_index, stopped)))
            if native_area:
                self._native_weather_dialog(overlay)
            else:self._clone_weather_dialog(overlay)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr("Level weather"), str(exc))

    def _native_weather_dialog(self,overlay):
        from PyQt6.QtWidgets import QDialog,QDialogButtonBox,QSpinBox,QCheckBox
        from game import weather_effects,clone_environment,depth_cue
        area=self.scene.area_index
        stopped = getattr(self.scene,'progress',None)==TIME_STOPPED and area in depth_cue.BLACK
        current=weather_effects.settings(overlay,area,stopped)
        dialog=QDialog(self);dialog.setWindowTitle(_tr('Weather effects'))
        form=QFormLayout(dialog)
        snow=QCheckBox(_tr('Snow (cursed version)') if area==4 else _tr('Snow'));snow.setChecked(current['snow'])
        if area in (4,11) and not stopped:form.addRow(snow)
        fog=QCheckBox(_tr('Black distance haze') if stopped else _tr('Distance haze'))
        fog.setChecked(current['fog'])
        clouds=QCheckBox(_tr('Blowing snow clouds'));clouds.setChecked(current.get('clouds',False))
        if area!=11:form.addRow(fog)
        if area==4 and not stopped:
            form.addRow(clouds)
        if area in (1,3,4,5) and not stopped:
            custom=QPushButton(_tr('Custom snow / rain…'))
            custom.clicked.connect(lambda:(dialog.reject(),self._clone_weather_dialog(overlay)))
            form.addRow(custom)
        elif area==11:
            count=QSpinBox();count.setRange(1,1024);count.setValue(current['count'])
            speed=QSpinBox();speed.setRange(0,127);speed.setValue(current['speed'])
            form.addRow(_tr('Snowflakes'),count);form.addRow(_tr('Fall speed'),speed)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);form.addRow(buttons)
        if not dialog.exec() or not self.apply_changes():return
        # Applying pending object edits can also rewrite this overlay.
        overlay=Path(self.scene.overlay_path).read_bytes()
        changed=weather_effects.edit(overlay,area,snow=snow.isChecked(),fog=fog.isChecked(),
            clouds=clouds.isChecked(),stopped=stopped,
            count=count.value() if area==11 else None,speed=speed.value() if area==11 else None)
        # Native weather replaces a previously installed custom precipitation hook.
        if area==4 and not stopped:
            _,custom,mask=clone_environment.settings(overlay,area)
            if custom and (snow.isChecked() or clouds.isChecked()):
                self._set_clone_environment(weather=0)
                latest=Path(self.scene.overlay_path).read_bytes()
                changed=weather_effects.edit(latest,area,snow=snow.isChecked(),fog=fog.isChecked(),clouds=clouds.isChecked())
        self._placement_files.update(self._write_placement_files({self.scene.overlay_path:changed}))
        self.scene.overlay_data=changed
        self._scene_memory_cache.clear()
        self._sync_motion_animation(self.viewer.animate_action.isChecked())
        self.viewer.update()

    def _clone_weather_dialog(self, overlay):
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QSpinBox
        from game import clone_environment, area_settings
        dialog = QDialog(self)
        dialog.setWindowTitle(self.weather_action.text())
        form = QFormLayout(dialog)
        effect = QComboBox()
        effect.addItems([_tr(name) for name in clone_environment.WEATHER])
        area = self.scene.area_index
        _, active, mask = clone_environment.settings(overlay, area)
        if area_settings.weather_enabled(overlay, area+4):
            active = 1 if area == 4 else 2
            mask = 1
        effect.setCurrentIndex(active)
        intensity, wind = clone_environment.controls(overlay)
        density = QComboBox()
        density.addItems([_tr('Light'), _tr('Normal'), _tr('Heavy')])
        density.setCurrentIndex(intensity)
        drift = QSpinBox()
        drift.setRange(-40, 40)
        drift.setValue(wind)
        drift.setToolTip(_tr('Extra drift along world X per frame. Zero uses the original direction.'))
        versions = QComboBox()
        versions.addItems([_tr('Cursed'), _tr('Uncursed'), _tr('Cursed and uncursed')])
        versions.setCurrentIndex(mask-1)
        form.addRow(_tr('Outdoor weather'), effect)
        form.addRow(_tr('Intensity'), density)
        form.addRow(_tr('Wind adjustment'), drift)
        form.addRow(_tr('Version'), versions)
        for control in (density, drift, versions):
            control.setEnabled(bool(effect.currentIndex()))
            effect.currentIndexChanged.connect(lambda index, widget=control: widget.setEnabled(bool(index)))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() and self.apply_changes():
            self._set_clone_environment(weather=effect.currentIndex(), controls=(density.currentIndex(), drift.value()),
                                        mask=versions.currentIndex()+1)
            self.viewer.show_status(_tr('Level weather set to {0}.').format(effect.currentText()), done=True)

    def _choose_area_music(self):
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox
        from formats.audio import audio_names
        from game import area_settings, clone_environment
        if self.scene is None or self._loading:
            return
        try:
            area = self.scene.area_index
            exe = Path(self.exe_path).read_bytes()
            offsets = [area_settings.music_offset(exe, area, purified) for purified in (False, True)]
            defaults = [exe[offset] for offset in offsets] + [area_settings.STOPPED]
            tracks = (-1,)*3
            if area in range(9):
                tracks = clone_environment.settings(Path(self.scene.overlay_path).read_bytes(), area)[0]
            names = audio_names.load("SCUS_944.54")["music"]
            labels = {}
            for track in area_settings.TRACKS:
                channel, ordinal = divmod(track, 8)
                known = area_settings.SAME_IN_US[track]
                name = names.get(f"BGM.XA:{known // 8}:{known % 8 + 1}", _tr("Unnamed track"))
                labels[track] = _tr('{0}  (channel {1}, track {2})').format(name, channel, ordinal+1)
            dialog = QDialog(self)
            dialog.setWindowTitle(_tr('Background music'))
            form = QFormLayout(dialog)
            boxes = []
            from gui.level.track_listener import TrackListener
            listen = TrackListener(self, dialog)
            names_by_state = (_tr('Cursed'), _tr('Uncursed'), _tr('Time stopped'))
            for state, current, default in zip(names_by_state, tracks, defaults):
                box = QComboBox()
                box.addItem(_tr('Default • {0}').format(labels.get(default, str(default))), -1)
                for number, label in labels.items():
                    box.addItem(label, number)
                box.setCurrentIndex(box.findData(current))
                boxes.append(box)
                form.addRow(state, listen.row(box, default))
            boxes[2].setEnabled(area in range(9))
            form.addRow(listen.status)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            if not dialog.exec() or not self.apply_changes():
                return
            choices = tuple(box.currentData() for box in boxes)
            if area in range(9):
                self._set_clone_environment(tracks=choices)
            else:
                main = bytearray(Path(self.exe_path).read_bytes())
                for offset, choice in zip(offsets, choices):
                    if choice >= 0:
                        main[offset] = choice
                self._placement_files.update(self._write_placement_files({self.exe_path: main}))
            self.viewer.show_status(_tr('Background music updated.'), done=True)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr("Background music"), str(exc))

    def _edit_instance(self, index):
        instance = self._instance(index)
        if instance is None or self._loading:
            return
        if instance.door is not None:
            return self.viewer.show_status(_tr('Drag the door to move it; turn it and choose who it lets through in Selected.'),
                                           done=True)
        if instance.warp_destinations and instance.warp_destinations[0][0] == 'level':
            return self.viewer.show_status(_tr('Drag the post to move it. Its other end is in {0}.').format(
                instance.warp_destinations[0][3]), done=True)
        if instance.editable_town_exit:
            return self._redirect_town_exit()
        if instance.linked_clone_exit:
            return self._edit_clone_link()
        if instance.warp_destinations and instance.warp_destinations[0][0] == 'post':
            from gui.level import warp_editor
            other = self._instance(instance.warp_destinations[0][1])
            if other is None:
                return
            pair = (instance, other)
            spots = warp_editor.posts(self, self.scene, [item.game_position for item in pair])
            if spots:
                self.undo.remember()
                for item, (position, _plane) in zip(pair, spots):
                    item.game_position = position
                    item.to_record()
                    self.viewer.refresh_instance(item.index)
                    self._on_instance_moved(item.index)
                self._filling = True
                self._fill_boxes(instance)
                self._filling = False
            return
        self._open_events()

    def _edit_clone_link(self):
        from game import town_clone
        from gui.level import warp_editor
        if not self.apply_changes():
            return
        try:
            paths = [self.overlay_for_area(chunk) for chunk in (6, town_clone.CHUNK)]
            if not all(paths):
                raise ValueError(_tr('The linked clone could not be loaded.'))
            town, clone = (Path(path).read_bytes() for path in paths)
            exe = Path(self.exe_path).read_bytes()
            selected = warp_editor.arrivals(self, exe, town_clone.template_area(clone),
                                            town_clone.linked_arrival(town), town_clone.linked_arrival(clone))
            if selected is None:
                return
            files = dict(zip(paths, town_clone.link_arrivals(exe, town, clone, *selected)))
            self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
            self.load_area(self.chunk, keep_camera=True, keep_view=None)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr('Edit two-way exit'), str(exc))

    def _redirect_town_exit(self):
        from game import area_settings, warps
        if self.scene is None or self.scene.area_index != 2 or self._loading:
            return
        try:
            path = self.scene.overlay_path
            current = area_settings.town_exit(Path(path).read_bytes())
            if current is None:
                raise ValueError(_tr("This overlay has an unfamiliar walking exit."))
            exe = Path(self.exe_path).read_bytes()
            areas = [i for i in range(warps.AREAS) if area_settings.arrivals(exe, i)]
            names = [_tr('{0} (area {1})').format(warps.area_name(i), i) for i in areas]
            name, ok = QInputDialog.getItem(self, _tr("Change exit destination"), _tr("Area:"), names,
                areas.index(current[0]) if current[0] in areas else 0, False)
            if not ok:
                return
            area = areas[names.index(name)]
            rows = area_settings.arrivals(exe, area)
            labels = [f"{n} · {section or name}  ({x}, {y}, {z})"
                      for n, x, y, z, flags, section in rows]
            initial = current[1] if area == current[0] and current[1] < len(rows) else 0
            picked, ok = QInputDialog.getItem(self, _tr("Change exit destination"),
                                             _tr("Arrival point:"), labels, initial, False)
            if not ok or not self.apply_changes():
                return
            overlay = area_settings.redirect_town_exit(Path(path).read_bytes(),
                Path(self.exe_path).read_bytes(), area, labels.index(picked))
            self._placement_files.update(self._write_placement_files({path: overlay}))
            self._scene_memory_cache.clear()
            self.load_area(self.chunk, keep_camera=True, keep_view=None)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr("Change exit destination"), str(exc))

    def _frame_arrival(self, area, arrival):
        """Fly the camera to where Tomba arrives (native spawn record `arrival`
        of resident area `area`), close enough to see his surroundings."""
        from game import warps
        from pathlib import Path
        if self.chunk == self.linked_clone and area == self.chunk - 4:
            area = self.scene.area_index
        if area >= warps.AREAS or not self.exe_path:
            return
        rows = warps.spawns(Path(self.exe_path).read_bytes(), area)
        if not 0 <= arrival < len(rows):
            return
        from gui.level.level_scene import view_point
        position = view_point(rows[arrival][1:4])
        room, part = warps.room_of(rows[arrival][4]), self.scene.arrival_part(arrival, position)
        view = room + 1 if room is not None else None if part is None else ('part', part)
        row = self.view_box.findData(view) if view is not None else 0
        if row >= 0 and row != self.view_box.currentIndex():
            self.view_box.setCurrentIndex(row)
            self._apply_view(frame=False)
        from game import entry_camera
        self._fly(position, entry_camera.shot(self.scene, arrival) if area == self.scene.area_index else None)
        self.summary.setText(_tr('Arrival {0}: {1}.').format(arrival, rows[arrival][5] or "area"))

    def _go_through(self, door, area, arrival):
        """Fly to the other side of a passage: straight on from where Tomba stands in front of it."""
        from game import warps
        from pathlib import Path
        rows = warps.spawns(Path(self.exe_path).read_bytes(), area) if self.exe_path else []
        here = np.array(door.game_position, dtype=float)
        ahead = here - np.array(rows[arrival][1:4], dtype=float) if arrival < len(rows) else np.zeros(3)
        ahead[1] = 0.0
        length = float(np.linalg.norm(ahead))
        if length:
            here += ahead / length * THROUGH
        from gui.level.level_scene import view_point
        self._fly(view_point(here), self._shot_at(here))

    def _go_to_warp(self, destination=None):
        from game import new_levels, warps
        instance = self._instance(self.viewer.selected)
        if instance is None or not instance.warp_destinations:
            return
        if destination is None or isinstance(destination, bool):
            choices = instance.warp_destinations
            if len(choices) > 1:
                menu = QMenu(self)
                for choice in choices:
                    action = menu.addAction(warps.destination_label(choice))
                    action.triggered.connect(lambda checked=False, d=choice: self._go_to_warp(d))
                menu.exec(self.warp_button.mapToGlobal(self.warp_button.rect().bottomLeft()))
                return
            destination = choices[0]
        kind, number, arrival, name = destination
        if kind in ('door', 'post'):
            # Another door of the same area: select it and fly to it.
            other = self._instance(number)
            if other is not None:
                self.viewer.select(number)
                self._fly((other.x, other.y, other.z), self._shot_at(other.game_position))
            return
        if kind == 'interior':
            row = self.view_box.findData(number + 1)
            if row >= 0:
                shot = self._room_shot(number + 1, instance)
                self.view_box.setCurrentIndex(row)
                self._apply_view(frame=shot is None)
                if shot is not None:
                    self.viewer.fly_to_shot(shot)
            else:
                self.summary.setText(_tr('Room {0} is not available in this scene.').format(number))
            return
        if arrival == -1 and number == self.scene.area_index:
            target = instance.warp_return_position
            part = None
            if target is not None and getattr(self.scene, "area_parts", None):
                nearest = min((i for i in self.scene.instances if i.scene is None and i.area_part is not None),
                              key=lambda i: np.linalg.norm(np.array([i.x, i.y, i.z]) - target), default=None)
                if nearest is not None:
                    part = ('part', nearest.area_part)
            row = self.view_box.findData(part)
            self.view_box.setCurrentIndex(max(row, 0))
            self._apply_view(frame=False)
            if target is not None:
                self._fly(target, self._shot_at((target[2], -target[1], target[0])))
            return
        if kind == 'level':
            chunk = number if number in self.new_levels else warps.destination_chunk(
                number - level_scene.FIRST_AREA_CHUNK, self.native_chunk, {key[0] for key in self.levels})
            if chunk is None or number >= new_levels.FIRST and number not in self.new_levels:
                self.summary.setText(_tr('The level of the other post is no longer in the project.'))
                return
            self._warp_post = (chunk, arrival)
            self.load_area(chunk, keep_view=None)
            return
        if kind == 'part':
            self._frame_arrival(number, arrival)
            return
        if kind == 'through':
            self._go_through(instance, number, arrival)
            return
        available = {key[0] for key in self.levels}
        chunk = warps.destination_chunk(number, self.native_chunk, available)
        purified = self.native_chunk in level_scene.PURIFIED_CHUNKS
        for level in self.new_levels.values():
            if level.area == number and (level.always or level.purified == purified) and (
                    arrival in level.arrivals or level.chunk == self.chunk):
                chunk = level.chunk             # its own sections, or an entrance given to it
                if arrival in level.arrivals:
                    break
        if chunk is None:
            self.summary.setText(_tr('Destination area {0} is not available on this disc.').format(number))
            return
        if chunk == self.chunk and self.scene is not None and not getattr(self, '_loading', False) and arrival >= 0:
            # Same level: no reload, just show where the warp ends.
            self._frame_arrival(number, arrival)
            return
        self._warp_arrival = (chunk, number, arrival)
        self.load_area(chunk, keep_view=None)

    def _show_details(self, index):
        instance = self._instance(index)
        paired = instance and (instance.linked_clone_exit or
                               (instance.warp_destinations and instance.warp_destinations[0][0] == 'post'))
        self.redirect_button.setVisible(bool(paired or getattr(instance, "editable_town_exit", False)))
        self.redirect_button.setText(_tr('Edit two-way exit') if paired else _tr('Change exit destination…'))
        self.warp_button.setEnabled(bool(instance and instance.warp_destinations) and not getattr(self, "_loading", False))
        self.events_button.setEnabled(instance is not None and bool(self.exe_path)
                                      and bool(self.scene and self.scene.overlay_path)
                                      and not getattr(self, '_loading', False))
        self.npc_model_button.setEnabled(
            instance is not None and getattr(instance, 'native_scene_offset', None) is not None
            and bool(self.exe_path) and bool(self.scene and self.scene.overlay_path)
            and not getattr(self, '_loading', False))
        self._update_area_scripts()
        self._print_selection(instance)
        self.door_options.fill(instance)
        self.machine_options.fill(instance)
        self.save_options.fill(instance)
        if instance is None:
            self.details.setText(_tr("Click something in the view, or pick a row."))
            for box in self.boxes.values():
                box.setEnabled(False)
            self.model_box.setEnabled(False)
            return
        key = instance_key(instance)
        where = (self.scene.binding_source.get(key)
                 if key is not None else None)
        told = {"code": _tr("read out of the handler's own code"),
                "corrected": _tr("corrected by hand")}.get(where)
        self.details.setText(instance.describe()
                             + (_tr('<br><i>model {0}</i>').format(told) if told else ""))
        self._filling = True
        self.model_box.clear()
        if instance.role == "room":
            self.model_box.setEnabled(False)
        else:
            for label, source in self.scene.model_choices():
                self.model_box.addItem(label, source)
            # Walked rather than findData()'d: the data is a Python
            # tuple, and findData compares the variants it is wrapped in
            # rather than the tuples themselves, so it never matches.
            for row in range(self.model_box.count()):
                if self.model_box.itemData(row) == instance.source:
                    self.model_box.setCurrentIndex(row)
                    break
            self.model_box.setEnabled(not getattr(self, "_loading", False))
        self._fill_boxes(instance)
        for box in self.boxes.values():
            box.setEnabled(instance.movable and not instance.authored
                           and not getattr(self, "_loading", False))
        if instance.pickup is not None:
            self.boxes["Angle"].setEnabled(
                self.scene.can_rotate_pickup(instance.pickup)
                and not getattr(self, "_loading", False))
            self.boxes["Angle"].setToolTip(
                _tr("Town chest rotation uses the game's 256 direction steps.")
                if self.scene.can_rotate_pickup(instance.pickup) else
                _tr("The game determines this pickup's rotation from collision."))
            self.model_box.setEnabled(False)
        if getattr(instance, 'native_scene_offset', None) is not None:
            # Scene records store position only; rotation is the NPC's code.
            self.boxes['Angle'].setEnabled(False)
            self.boxes['Angle'].setToolTip(_tr('This NPC’s scene record stores position; rotation is controlled by its native actions.'))
            self.model_box.setEnabled(False)
        made = instance.prop or instance.door or instance.tunnel or instance.machine
        if instance.placement is not None and made is None:
            ignored = _tr("The game's own code for this object ignores this angle.")
            used = placement_module.turns(os.path.basename(self.scene.overlay_path or ""), instance.placement)
            for box, on in zip(("Angle", "Turn Z"), used):
                self.boxes[box].setEnabled(self.boxes[box].isEnabled() and on)
                self.boxes[box].setToolTip("" if on else ignored)
        else:
            self.boxes["Turn Z"].setToolTip("")
        if instance.seed is not None:
            self.boxes['Angle'].setEnabled(False)
            self.model_box.setEnabled(False)
        self._fill_pickup_options(instance)
        self._fill_seed_options(instance)
        self._filling = False

    def _fill_boxes(self, instance):
        """The boxes hold the game's own axes - the numbers in its records
        and RAM - not the viewer's."""
        for name, value in zip(("X", "Y", "Z"), instance.game_position):
            self.boxes[name].setValue(value)
        self.boxes["Angle"].setValue(instance.angle)
        prop = instance.prop
        for name in ("Turn X", "Turn Z", "Size"):
            self.selected_form.setRowVisible(self.boxes[name], prop is not None)
        two = (instance.prop or instance.door or instance.tunnel or instance.machine) is None and instance.placement is not None and instance.pickup is None
        if two:
            self.selected_form.setRowVisible(self.boxes["Turn Z"], True)
            self.boxes["Turn Z"].setValue(instance.placement.angle2)
        self.selected_form.labelForField(self.boxes["Angle"]).setText(
            _tr("Turn Y") if prop is not None or two else _tr("Angle"))
        if prop is not None:
            self.boxes["Turn X"].setValue(prop.turns[0])
            self.boxes["Turn Z"].setValue(prop.turns[2])
            self.boxes["Size"].setValue(prop.scale * 100)

    def _events_available(self):
        """Whether the Events window can open on an instance right now -
        what the right-click Edit entry needs, before anything is selected."""
        return (bool(self.exe_path) and bool(self.scene and self.scene.overlay_path)
                and not getattr(self, '_loading', False))

    def _open_events(self):
        instance = self._instance(self.viewer.selected)
        if instance is None or not self.apply_changes():
            return
        from gui.level.event_editor import EventEditor
        # Not modal: its previews play in this panel's viewport, which has
        # to stay visible beside it. One at a time.
        self._close_events()
        try:
            editor = EventEditor(self, instance)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('Could not read native events'), str(exc))
            return
        editor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        editor.destroyed.connect(lambda *_: setattr(self, '_event_editor', None))
        self._event_editor = editor
        editor.show()

    def _update_area_scripts(self):
        from game import event_script
        scene = self.scene
        self.area_scripts_button.setEnabled(
            bool(self.exe_path) and bool(scene and getattr(scene, 'overlay_path', None))
            and getattr(scene, 'area_index', None) in event_script.CONVERSATION_COUNT
            and not getattr(self, '_loading', False))

    def _open_area_scripts(self):
        """The Event Editor on the area script actor."""
        if self.scene is None or not self.apply_changes():
            return
        from game import event_script
        from gui.level.event_editor import EventEditor
        self._close_events()
        area = SimpleNamespace(label=_tr('Area scripts - AREA_{0:02X}').format(self.chunk), placement=None,
                               pickup=None, index=-1, scene=None, angle=0.0)
        try:
            editor = EventEditor(self, area, handler=event_script.AREA_SCRIPT_ACTOR)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('Could not read native events'), str(exc))
            return
        editor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        editor.destroyed.connect(lambda *_: setattr(self, '_event_editor', None))
        self._event_editor = editor
        editor.show()

    def _undo_changed(self):
        self.undo_button.setEnabled(bool(self.undo.undo_stack))
        self.redo_button.setEnabled(bool(self.undo.redo_stack))

    def _close_events(self):
        """Close the Events window, putting back anything it previewed."""
        editor = getattr(self, '_event_editor', None)
        self._event_editor = None
        if editor is not None:
            try:
                editor.stop_preview()
                editor.close()
            except RuntimeError:
                pass

    def stop_event_preview(self):
        editor = getattr(self, '_event_editor', None)
        if editor is not None:
            try:
                editor.stop_preview()
            except RuntimeError:
                self._event_editor = None

    def _on_box_changed(self, _value):
        if self._filling:
            return
        self._scene_memory_cache.clear()
        instance = self._instance(self.viewer.selected)
        if instance is None or not instance.movable:
            return
        self.undo.remember(("box", instance.index))
        try:
            if instance.pickup is not None:
                requested = tuple(self.boxes[n].value() for n in ("X", "Y", "Z"))
                previous = tuple(round(v) for v in instance.game_position)
                changed = {at for at, (old, new) in enumerate(zip(previous, requested))
                           if old != new}
                if changed:
                    # A height edit must not choose another collision lane.
                    # Rotation-only edits likewise leave the position alone.
                    axis = ("vertical" if changed == {1} else
                            "horizontal" if 1 not in changed else "free")
                    point = level_scene.view_point(requested)
                    self.scene.move_pickup(instance, point, axis=axis)
                if self.scene.can_rotate_pickup(instance.pickup):
                    self.scene.rotate_pickup(instance, self.boxes["Angle"].value())
            else:
                instance.game_position = tuple(self.boxes[n].value() for n in ("X", "Y", "Z"))
                instance.angle = self.boxes["Angle"].value()
                if instance.prop is not None:
                    instance.prop = instance.prop._replace(
                        turns=tuple(self.boxes[n].value() for n in ("Turn X", "Angle", "Turn Z")),
                        scale=self.boxes["Size"].value() / 100)
                elif instance.placement is not None:
                    instance.placement.angle2 = int(self.boxes["Turn Z"].value())
                instance.to_record()
        except ValueError as exc:
            self._filling = True
            self._fill_boxes(instance)
            self._filling = False
            self.viewer.show_status(str(exc), done=True)
            return
        self._placement_dirty = True
        self.viewer.refresh_instance(instance.index)
        row = self._row_of(instance.index)
        self._filling = True
        try:
            self._fill_boxes(instance)
            self._fill_seed_options(instance)
            if row is not None:
                self._fill_row(row, instance)
        finally:
            self._filling = False

    def _on_model_changed(self, _index):
        if self._filling or self.scene is None:
            return
        self._scene_memory_cache.clear()
        instance = self._instance(self.viewer.selected)
        if instance is None or instance.role == "room":
            return
        source = self.model_box.currentData()
        if source == instance.source:
            return
        made = next((kind for kind in ('prop', 'door', 'tunnel') if getattr(instance, kind) is not None), None)
        if made and source is None:
            return
        self.undo.remember()
        if instance.door is not None:
            from gui.level.door_editor import restyled
            instance.door = restyled(self.scene, instance.door, source)
            instance.angle = instance.door.turn
            instance.offsets = (level_scene.door_offset(instance.door),)
        elif instance.tunnel is not None:
            instance.tunnel = instance.tunnel._replace(file=source[0], group=source[1])
        instance.source = source
        if made:
            if instance.prop is not None:
                instance.prop = instance.prop._replace(file=source[0], group=source[1])
            self._placement_dirty = True
            self._rebuild()
            return
        key = instance_key(instance)
        if key is not None:
            self.scene.bindings[key] = source
        # The scene's arrays are laid out instance by instance, so a
        # different model means different geometry in the middle of
        # them: everything downstream of it moves, and the whole scene
        # is rebuilt rather than patched.
        self._rebuild()

    def _rebuild(self, frame=False):
        """Rebuild the scene around a change, leaving the camera, the
        selection and the hidden rows where the user had them."""
        self.scene.__dict__.pop("_built_model", None)
        selected = self.viewer.selected
        unchecked = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if (item is not None and item.data(Qt.ItemDataRole.CheckStateRole) is not None
                    and item.checkState() != Qt.CheckState.Checked):
                unchecked.add(item.data(ROLE))
        self._keep_view = self.view_box.currentData()
        self.viewer.load_scene(self.scene, frame=frame)
        self._populate()
        self._filling = True
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if (item.data(ROLE) in unchecked
                    and item.data(Qt.ItemDataRole.CheckStateRole) is not None):
                item.setCheckState(Qt.CheckState.Unchecked)
        self._filling = False
        self._apply_view(frame=False)
        if selected is not None:
            self.viewer.select(selected)

    # --- saving -------------------------------------------------------

    def _catalog(self):
        from game import pickup_edit
        return pickup_edit.reward_catalog(
            self.exe_path, self.scene.overlay_path, self.scene.area_index)

    def _fill_pickup_options(self, instance):
        record = instance.pickup
        self.pickup_options.setVisible(record is not None)
        if record is None:
            return
        self.pickup_kind.clear()
        self.pickup_reward.clear()
        self.pickup_category.clear()
        category = "chest" if record.chest else self._pickup_category(record)
        if record.chest:
            for value, label in placement_module.CHEST_KINDS.items():
                self.pickup_kind.addItem(_tr(label).capitalize(), value)
            self.pickup_kind.setCurrentIndex(self.pickup_kind.findData(record.art_reward))
        else:
            self.pickup_kind.addItem(category.capitalize(), category)
        self.pickup_kind.setEnabled(record.chest and not getattr(self, "_loading", False))
        selected = record.contents if record.chest else record.art_reward
        for entry in self._catalog():
            if not record.chest and entry.category != category:
                continue
            row = self.pickup_reward.count()
            self.pickup_reward.addItem(entry.label, entry.reward)
            if not entry.available:
                self.pickup_reward.model().item(row).setEnabled(False)
                self.pickup_reward.setItemData(row, entry.reason, Qt.ItemDataRole.ToolTipRole)
        match = self.pickup_reward.findData(selected)
        if match < 0:
            self.pickup_reward.addItem(_tr('Reward {0}').format(selected), selected)
            match = self.pickup_reward.count() - 1
        self.pickup_reward.setCurrentIndex(match)
        entry = next((e for e in self._catalog() if e.reward == selected), None)
        self.pickup_category.addItem(entry.item_type if entry else _tr("Native pickup"))
        self.pickup_reward.setEnabled(not getattr(self, "_loading", False))

    def _fill_seed_options(self, instance):
        track = getattr(self.scene, "trolley_track", None)
        shown = instance.seed is not None and bool(track)
        self.seed_options.setVisible(shown)
        if not shown:
            return
        was = self.seed_node.blockSignals(True)
        self.seed_node.setRange(0, len(track) - 1)
        self.seed_node.setValue(instance.seed[1])
        self.seed_node.blockSignals(was)
        self.seed_node.setEnabled(not getattr(self, "_loading", False))
        at = tuple(int(round(v)) for v in instance.game_position)
        try:
            node, offset = trolley_seeds.read(self.scene.overlay_data)[instance.seed[0]]
        except (ValueError, IndexError):
            node = offset = None
        if node != instance.seed[1] or trolley_seeds.position(track, node, offset) != at:
            _node, offset = trolley_seeds.solve(track, at, instance.seed[1])
        self.seed_offset.setText(", ".join(map(str, offset)))

    def _set_seed_node(self, node):
        instance = self._instance(self.viewer.selected)
        if instance is None or instance.seed is None or node == instance.seed[1]:
            return
        self.undo.remember(("seed node", instance.index))
        instance.seed = (instance.seed[0], node)
        self._scene_memory_cache.clear()
        self._placement_dirty = True
        self._filling = True
        try:
            self._fill_seed_options(instance)
        finally:
            self._filling = False

    def _on_seed_node(self, node):
        if not self._filling:
            self._set_seed_node(node)

    def _seed_nearest_node(self):
        instance = self._instance(self.viewer.selected)
        track = getattr(self.scene, "trolley_track", None)
        if instance is not None and instance.seed is not None and track:
            self._set_seed_node(trolley_seeds.nearest_node(track, instance.game_position))

    def _pickup_category(self, record):
        if record.chest:
            return "chest"
        entry = next((e for e in self._catalog() if e.reward == record.art_reward), None)
        return entry.category if entry else "item"

    def _on_pickup_option(self, _index):
        if self._filling or self.scene is None or getattr(self, "_loading", False):
            return
        instance = self._instance(self.viewer.selected)
        if instance is None or instance.pickup is None:
            return
        record = instance.pickup
        reward = self.pickup_reward.currentData()
        if reward is None:
            return
        try:
            reward = self._resolve_reward(reward)
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't select this item"), str(exc))
            self._show_details(instance.index)
            return
        self.undo.remember()
        if record.chest:
            kind = self.pickup_kind.currentData()
            if kind is not None:
                record.reward = (record.reward & 0x80) | kind
            record.config = (record.config & ~placement_module.CONTENTS_MASK) | reward
        else:
            record.reward = (record.reward & 0x80) | reward
        self.scene.refresh_pickup(instance)
        self._placement_dirty = True
        self._refresh_edited_scene(instance.index)

    def _refresh_edited_scene(self, selected):
        self._scene_memory_cache.clear()
        self._sprite_cache.clear()
        self._rebuild()
        self._load_sprites(self.scene, self.viewer.vram_raw_bytes)
        self.viewer.select(selected)
        self._show_details(selected)
        self._sync_motion_animation(self.viewer.animate_action.isChecked())

    def _choose_npc_model(self, title):
        from pathlib import Path
        from PyQt6.QtWidgets import QApplication
        from game import new_npc, npc_resources
        scene = self.scene
        overlay = Path(scene.overlay_path).read_bytes()
        choices = npc_resources.registered_models(overlay)
        labels = [m.describe() + ' - registered' for m in choices]
        spawner = scene._scene_spawner()
        if spawner:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                handlers, _table, _pointer = new_npc.probe(scene, spawner)
                names = {h: scene.handler_name(h) for h in handlers}
                native = new_npc.model_choices(Path(self.exe_path).read_bytes(), overlay,
                                               handlers, names)
            finally:
                QApplication.restoreOverrideCursor()
            # Zippo's visible conversation size differs from his hidden
            # initializer. His registered recipe carries that full setup.
            from game import game_build
            native = [m for m in native if m.handler != game_build.current().main(0x80071A3C)]
            choices.extend(native)
            labels.extend(m.describe() for m in native)
        host = self.window()
        more = _tr('More NPC models / import from IDX…')
        if hasattr(host, 'open_npc_catalogue'):
            labels.append(more)
        if not labels:
            raise ValueError(_tr('No reusable NPC models were found in this area.'))
        label, ok = QInputDialog.getItem(self, title, _tr('NPC model:'), labels, 0, False)
        if not ok:
            return None
        if label == more:
            if self.chunk in self.new_levels:
                raise ValueError(_tr("Models from other areas can only be brought into the game's own levels. "
                                     "Bring this one into the original, then duplicate it."))
            return host.open_npc_catalogue(self.chunk)
        return choices[labels.index(label)]

    def _change_npc_model(self):
        import struct
        from pathlib import Path
        from game import new_npc
        instance = self._instance(self.viewer.selected)
        if instance is None or getattr(instance, 'native_scene_offset', None) is None:
            return
        record_at = instance.native_scene_offset
        try:
            if not self.apply_changes():
                return
            model = self._choose_npc_model(_tr('Change NPC model'))
            if model is None:
                return
            # Importing a recipe can rebuild the level and rebase its files.
            scene = self.scene
            overlay_path = scene.overlay_path
            overlay = Path(overlay_path).read_bytes()
            handler = struct.unpack_from('<I', overlay, record_at + 12)[0]
            if new_npc.is_generated(overlay, handler):
                overlay = new_npc.change_model(Path(self.exe_path).read_bytes(), overlay,
                                              handler, model)
                message = _tr('NPC model changed; its custom event pages were preserved.')
            else:
                answer = QMessageBox.question(
                    self, _tr('Convert this story actor to a custom NPC?'),
                    _tr('Replace this actor with {0} at the same position?\n\nThe original native dialogue, quest behavior and spawn conditions will be replaced by a custom NPC with a new editable event page. Other actors using the original handler keep their behavior.').format(model.name),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
                overlay, handler, _variant = new_npc.replace_npc(overlay, record_at, model)
                message = _tr('Actor converted to a custom NPC. Open Events to edit its dialogue.')
            self._placement_files.update(self._write_placement_files({overlay_path: overlay}))
            self._scene_memory_cache.clear()
            self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())
            self.viewer.show_status(message, done=True)
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't change the NPC model"), str(exc))

    def _add_npc(self, point):
        """Drop a new NPC: pick one of the area's models, write its handler
        and scene record into the overlay (game/new_npc.py), reload."""
        import struct
        from pathlib import Path
        from PyQt6.QtWidgets import QApplication
        from game import new_npc
        scene = self.scene
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New NPCs go in the Area view, not inside a room."))
            if not scene.overlay_path:
                raise ValueError(_tr("This area has no overlay."))
            if not self.apply_changes():
                return
            model = self._choose_npc_model('New NPC')
            if model is None:
                return
            # The IDX catalogue can import resources and rebuild this scene.
            scene = self.scene
            overlay_path = scene.overlay_path
            exe = Path(self.exe_path).read_bytes()
            overlay = Path(overlay_path).read_bytes()
            spawner = scene._scene_spawner()
            if not spawner:
                raise ValueError(_tr("This area's scene spawner was not found."))
            self.viewer.show_status(_tr("Reading the area's NPC models..."))
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                handlers, table, pointer = new_npc.probe(scene, spawner)
            finally:
                QApplication.restoreOverrideCursor()
            if table is None:
                raise ValueError(_tr("This area's scene record lists were not found."))
            pos, _plane = scene.pickup_position(point, 0, snap_ground=True, view=None)
            position = level_scene.view_point(pos)
            template = next((r for r in new_npc.read_list(overlay, pointer)
                             if struct.unpack_from("<I", r, 12)[0] == model.handler), None)
            overlay, handler, variant = new_npc.add_npc(
                overlay, table - new_npc.BASE, 0, model, position, template=template)
            self._placement_files.update(self._write_placement_files({overlay_path: overlay}))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            self.viewer.status.settle()
            QMessageBox.information(self, _tr("Couldn't place an NPC"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())
        self.viewer.show_status(
            _tr('NPC added (variant {0}); select it and open Events to edit its talk.').format(variant), done=True)

    def _copyable(self, instance):
        """Whether the area's own lists hold a record to copy for `instance`, pickups aside."""
        return (instance is not None and instance.scene is None and instance.flip is None
                and not (instance.warp_destinations and instance.warp_destinations[0][0] in ('post', 'level'))
                and (instance.placement is not None
                     or getattr(instance, "native_scene_offset", None) is not None))

    def _template_objects(self):
        """[(record, bytes, table offset), ...] a new level can take from the one it was made from."""
        from game import new_levels
        path = self.overlay_for_area(self.native_chunk)
        if self.chunk not in self.new_levels or self.chunk == self.linked_clone or not path:
            return []
        return new_levels.from_template(*(Path(p).read_bytes() for p in (
            self.scene.overlay_path, self.exe_path, path, self.main_path)))

    def _choose_copy(self, category):
        """The object to copy: the selected one for "copy", else picked from a list."""
        selected = self._instance(self.viewer.selected)
        if category == "copy" and self._copyable(selected):
            return selected
        overlay = Path(self.scene.overlay_path).read_bytes()
        choices = {}
        for instance in self.scene.instances:
            if not self._copyable(instance):
                continue
            record = instance.placement
            if record is not None:
                key = record.handler, record.kind, record.slot
            else:
                at = instance.native_scene_offset
                key = overlay[at:at + 4] + overlay[at + 12:at + 16]
            choices.setdefault(key, [instance, 0])[1] += 1
        for record, data, table in self._template_objects():
            key = record.handler, record.kind, record.slot
            if key not in choices:
                called = self.scene.file_named(self.scene.bindings.get(record.key()))
                record.offset = table
                choices[key] = [SimpleNamespace(label=f"{record.name()} {called}".strip(), placement=record,
                                                template=data), 1]
        if not choices:
            raise ValueError(_tr("This area has nothing of that sort to copy."))
        names = {f"{n}. {i.label}" + (f"   (x{count})" if count > 1 else ""): i
                 for n, (i, count) in enumerate(sorted(choices.values(), key=lambda c: c[0].label), 1)}
        name, ok = QInputDialog.getItem(self, _tr("Copy an object"),
                                        _tr("Another one of:"), list(names), 0, False)
        return names[name] if ok else None

    def _duplicate(self, index, point):
        """Right-click Duplicate: a copy of that object beside it."""
        kept = self._clip
        self._copy(index)
        self._paste(point)
        self._clip = kept

    def _copy(self, index=None):
        """Ctrl+C: the selected object, to paste here or in another level."""
        from gui.level import clipboard
        if self.scene is None:
            return
        self._clip = None
        try:
            if getattr(self, "_loading", False):
                raise ValueError(_tr("Wait until the level has finished loading."))
            self._clip = clipboard.take(self, self._instance(self.viewer.selected if index is None else index))
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't copy this"), str(exc))
            return
        self.viewer.show_status(_tr('Copied {0}. Ctrl+V puts it under the cursor.').format(self._clip.label), done=True)

    def _paste(self, point=None):
        """Ctrl+V: what was copied, under the cursor or in the middle of the view."""
        from PyQt6.QtGui import QCursor
        from gui.level import clipboard
        if self.scene is None:
            return
        try:
            if self._clip is None:
                raise ValueError(_tr("Nothing has been copied yet. Select an object and press Ctrl+C."))
            if getattr(self, "_loading", False):
                raise ValueError(_tr("Wait until the level has finished loading."))
            if not self.viewer.edit_mode:
                raise ValueError(_tr("Turn on Edit mode first."))
            if point is None:
                at = self.viewer.mapFromGlobal(QCursor.pos())
                at = at if self.viewer.rect().contains(at) else self.viewer.rect().center()
                point = self.viewer.placement_point(at.x(), at.y())
            if point is None:
                raise ValueError(_tr("There is no place for it there."))
            if self._clip.kind == 'pickup':
                done = clipboard.put(self, self._clip, tuple(point))
            else:
                with self.undo.files():
                    done = clipboard.put(self, self._clip, tuple(point))
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't paste this"), str(exc))
            return
        if done:
            self.viewer.show_status(_tr('Pasted {0}.').format(self._clip.label), done=True)

    def _delete(self, index=None):
        """Del: the selected object leaves the level - see gui/level/deletion.py."""
        from gui.level import deletion
        if self.scene is None:
            return
        try:
            if getattr(self, "_loading", False):
                self.viewer.show_status(_tr("Wait until the level has finished loading."))
                return
            if not self.viewer.edit_mode:
                raise ValueError(_tr("Turn on Edit mode first."))
            said = deletion.delete(self, self._instance(self.viewer.selected if index is None else index))
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't delete this"), str(exc))
            return
        if said:
            self.viewer.show_status(said, done=True)

    def working_files(self):
        """{path: bytes} of the files this level's objects are in."""
        from game import level_files
        paths = [level_files.main_of(self.exe_path), self.scene.overlay_path]
        return {path: Path(path).read_bytes() for path in paths if path and os.path.isfile(path)}

    def write_files(self, files):
        self._placement_files.update(self._write_placement_files(files))

    def reload_files(self):
        """Read the level again after its files changed, in the room it shows."""
        self._scene_memory_cache.clear()
        self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())

    def _add_copy(self, category, point, source=None):
        """Drop another of one of the area's objects - see game/object_copy.py."""
        from game import new_npc, object_copy
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            source = source or self._choose_copy(category)
            if source is None:
                return
            scene = self.scene
            overlay_path = scene.overlay_path
            overlay = Path(overlay_path).read_bytes()
            position = level_scene.view_point(scene.pickup_position(point, 0, snap_ground=True, view=None)[0])
            files = {}
            if source.placement is not None:
                exe = Path(self.exe_path).read_bytes()
                overlay, exe = object_copy.copy_placement(overlay, exe, source.placement.offset, position,
                                                           record=getattr(source, 'template', None))
                files[self.exe_path] = exe
            else:
                spawner = scene._scene_spawner()
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    _handlers, table, _pointer = new_npc.probe(scene, spawner)
                finally:
                    QApplication.restoreOverrideCursor()
                if table is None:
                    raise ValueError(_tr("This area's scene record lists were not found."))
                overlay = object_copy.copy_scene_record(overlay, table - new_npc.BASE,
                                                        source.native_scene_offset, position)
            files[overlay_path] = overlay
            self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr('Added another {0}.').format(source.label), done=True)

    def _add_sign(self, point):
        """A new signpost with the user's own text, or new text for the selected
        one that was made here - see game/signs.py."""
        from game import signs
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            scene = self.scene
            overlay = Path(scene.overlay_path).read_bytes()
            selected = self._instance(self.viewer.selected)
            record = getattr(selected, "placement", None)
            old = None if record is None else signs.custom_text(overlay, record.handler)
            sources = [p for p in scene.placements
                       if p.handler == signs.HANDLER or signs.custom_text(overlay, p.handler) is not None]
            like = sources[0].offset if sources else None
            data = None
            if not sources:
                like, data = next(((table, data) for record, data, table in self._template_objects()
                                   if record.handler == signs.HANDLER), (None, None))
            if old is None and like is None:
                raise ValueError(_tr("This area has no signpost to model a new one on."))
            text, ok = QInputDialog.getMultiLineText(
                self, _tr("Signpost text"), _tr("What the signpost says:"), old or "")
            if not ok:
                return
            files = {}
            if old is not None:
                files[scene.overlay_path] = signs.set_text(overlay, record.handler, text)
            else:
                position = scene.beside(point, level_scene.SIGN_ASIDE)
                files[scene.overlay_path], files[self.exe_path] = signs.add_sign(
                    overlay, Path(self.exe_path).read_bytes(), like, position, text, data)
            self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the signpost"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr("Signpost text saved."), done=True)

    def _add_house(self, category, point):
        """Drop a door that leads somewhere, the shrinking tunnel or a machine - see door_editor.py, machine_editor.py."""
        from game import machines
        from gui.level import door_editor, machine_editor
        try:
            if category in machines.KEYS:
                machine_editor.add(self, category, point)
            elif category == 'tunnel':
                door_editor.add_tunnel(self, point)
            else:
                door_editor.add(self, category, point)
        except (ValueError, OSError) as exc:
            self._door_first = None
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))

    def _add_save(self, point):
        """Another of the area's save points. The game keeps where Tomba stands when it saves, not where the point is."""
        from game import object_copy, save_points
        from gui.level import clipboard
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            scene = self.scene
            points = [p for p in scene.placements if save_points.is_save(scene.overlay_data, p.handler)]
            near = min(points, key=lambda p: sum((a - b) ** 2 for a, b in zip(p.position, level_scene.view_point(point))), default=None)
            data = None if near is None else bytearray(
                Path(scene.overlay_path).read_bytes()[near.offset:near.offset + placement_module.RECORD_SIZE])
            data = data or next((bytearray(data) for record, data, _table in self._template_objects()
                                 if save_points.HANDLER and record.handler == save_points.HANDLER), None)
            if data is None:
                raise ValueError(_tr("This area has no save point to make another one of."))
            position = scene.beside(point, level_scene.SIGN_ASIDE)
            if scene.planes:
                struct.pack_into("<h", data, 10, round((scene.path_at(point)[2] + 180) % 360 - 180))
            overlay, exe = object_copy.copy_placement(
                Path(scene.overlay_path).read_bytes(), Path(self.exe_path).read_bytes(),
                clipboard.table_near(self, position), position, record=bytes(data))
            self._placement_files.update(self._write_placement_files({scene.overlay_path: overlay, self.exe_path: exe}))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr("Save point added."), done=True)

    def _add_prop(self, point):
        """Stand any model of the area there - see game/props.py."""
        from game import props
        from gui.level import clipboard, own_prop
        from gui.level.prop_dialog import PropDialog
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path:
                raise ValueError(_tr("This area has no overlay."))
            shelf, levels = self._model_shelf()
            dialog = PropDialog(self.scene, self.viewer.vram_raw_bytes, self, shelf, levels)
            if not dialog.exec() or not self.apply_changes():
                return
            scene = self.scene
            position = clipboard.ground(scene, point)
            place = lambda source: props.add(
                Path(scene.overlay_path).read_bytes(), Path(self.exe_path).read_bytes(), clipboard.table_near(self, position),
                position, props.Prop(*source, 1.0, (0.0, 0.0, 0.0)))
            place((0, 0))                               # is there room for one more?
            staged = dict(self.window().pending_file_edits)
            if dialog.file:
                source = own_prop.from_file(self, dialog.file, level_scene.view_point(position))
                if source is None:
                    return
            else:
                source = dialog.source() if dialog.page() is None else own_prop.of_level(self, dialog.page(), dialog.source()[1])
            brought = self.window().pending_file_edits != staged
            overlay, exe, handler, slot = place(source)
            self._placement_files.update(self._write_placement_files({scene.overlay_path: overlay, self.exe_path: exe}))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the object"), str(exc))
            return
        self._select_when_loaded = (handler, slot)
        if brought:
            from gui.level import new_level
            new_level._rewrite(self, lambda _files: {}, self.chunk, _tr("Couldn't add the object"))
        else:
            self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr('Prop added. Turn it, resize it or change its model in Selected.'), done=True)

    def _model_shelf(self):
        """(bring_model.Shelf, [(name, page), ...] of the levels with models to take); (None, []) where none can be added."""
        from game import game_build
        from gui.level.bring_model import Shelf
        if game_build.current().demo:
            return None, []
        shelf = Shelf(self)
        try:
            own = shelf.pages(self.chunk)
        except ValueError:
            return None, []
        return shelf, [(name.replace('\n', ' · '), chunk) for (chunk, version), name in self.levels.items()
                       if version != 2 and chunk not in own and shelf.pack(chunk)[1]]

    def _sign_source(self, scene):
        """(offset, record bytes or None) of a signpost to model a warp post on."""
        from game import signs
        source = next(((p.offset, None) for p in scene.placements if p.handler == signs.HANDLER), None)
        source = source or next(((table, data) for record, data, table in self._template_objects()
                                 if record.handler == signs.HANDLER), None)
        if source is None:
            raise ValueError(_tr("This area has no signpost to model a warp post on."))
        return source

    def _warp_levels(self):
        """[(name, (chunk, version)), ...] a post in this level can lead to."""
        from game import warp_posts
        own = self.scene.overlay_path
        return [(name.replace('\n', ' · '), key) for key, name in self.levels.items()
                if self._area_of(key[0]) in range(warp_posts.AREAS)
                and key[0] != self.linked_clone and self.overlay_for_area(key[0]) not in (None, own)]

    def _add_warp(self, point):
        """Two drops make a pair of linked warp posts - see game/warp_posts.py."""
        from game import warp_posts
        from gui.level import warp_editor
        try:
            if self._outside_area_view():
                raise ValueError(_tr("New objects go in the Area view, not inside a room."))
            if not self.scene.overlay_path or not self.apply_changes():
                return
            scene = self.scene
            if scene.area_index >= warp_posts.AREAS:
                raise ValueError(_tr("Warp posts work in the nine main areas only."))
            source, data = self._sign_source(scene)
            spot = (scene.beside(point, level_scene.SIGN_ASIDE), scene.path_at(point)[1])
            first = self._warp_first
            if first is not None and first.far and first.chunk != self.chunk:
                self._link_levels(first, spot, source, data)
                self._warp_first = None
            elif first is None or first.far:
                kind = warp_editor.ask_kind(self, self._warp_levels())
                if kind is None:
                    self._warp_first = None
                    return
                self._warp_first = SimpleNamespace(chunk=self.chunk, version=self.level_version, spot=spot,
                                                   source=source, data=data, far=kind != 'here')
                if kind != 'here':
                    self.load_area(kind[0], version=kind[1], keep_view=None)
                    return
                self.viewer.show_status(_tr("First warp post set - now drop Warp pair where it should lead."),
                                        done=True)
                return
            else:
                self._warp_first = None
                spots = warp_editor.posts(self, scene, (first.spot[0], spot[0]))
                if not spots:
                    return
                original = Path(scene.overlay_path).read_bytes()
                previous = Path(self.exe_path).read_bytes()
                overlay, exe = warp_posts.add_pair(original, previous, source, *spots, record=data)
                files = {scene.overlay_path: overlay, self.exe_path: exe}
                from game import town_clone
                if (previous != exe and town_clone.side(original) is not None
                        and scene.area_index == town_clone.template_area(original)):
                    sibling = self.overlay_for_area(4 + scene.area_index if town_clone.side(original)
                                                    else town_clone.CHUNK)
                    if not sibling:
                        raise ValueError(_tr('The linked clone could not be loaded.'))
                    files[sibling] = warp_posts.mirror_table_move(Path(sibling).read_bytes(), previous, exe)
                self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't add the warp posts"), str(exc))
            return
        self.load_area(self.chunk, keep_camera=True, keep_view=None)
        self.viewer.show_status(_tr("Added a pair of warp posts."), done=True)

    def _landing(self, overlay_path, area, spot):
        """The arrival whose section a post at `spot` (position, plane) stands in."""
        from game import level_files, warps
        from game.level_run import outdoor_arrival
        exe = Path(level_files.exe_for(self.main_path, overlay_path)).read_bytes()
        return outdoor_arrival(warps.spawns(exe, area), area, spot[0], spot[1])

    def _link_levels(self, first, spot, source, data):
        """One post in each of two levels, each leading to the other."""
        from game import level_files, new_levels, placement, signs, town_clone, warp_posts
        far, near = self.overlay_for_area(first.chunk), self.scene.overlay_path
        if far is None or far == near:
            raise ValueError(_tr("Both levels share the same objects. Choose a different one."))
        main = self.main_path
        before = {path: Path(path).read_bytes() for path in (far, near, main)}
        if any(town_clone.side(before[path]) is not None for path in (far, near)):
            raise ValueError(_tr("The linked clone's levels can't hold posts to other levels."))
        # The first level may have changed since its post was set.
        found = next((r.offset for r in placement.records(before[far]) if r.handler == signs.HANDLER), None)
        ends = [(far, first.spot, *((found, None) if found is not None else (first.source, first.data)),
                 first.chunk), (near, spot, source, data, self.chunk)]
        links = []
        for path, at, _source, _data, chunk in ends:
            area = self._area_of(chunk)
            links.append(warp_posts.Link(area, self._landing(path, area, at), chunk if chunk in self.new_levels else 0,
                                         warp_posts.free_handler(before[path])))
        try:
            if new_levels.installed(before[main]):
                self._placement_files.update(self._write_placement_files({main: new_levels.install(before[main])}))
            for n, (path, at, like, record, _chunk) in enumerate(ends):
                exe = level_files.exe_for(main, path)
                overlay, changed = warp_posts.add_link(Path(path).read_bytes(), Path(exe).read_bytes(), like, at[0],
                                                       links[1 - n], ends[1 - n][1], record)
                self._placement_files.update(self._write_placement_files({path: overlay, exe: changed}))
        except (ValueError, OSError):
            self._placement_files.update(self._write_placement_files(before))
            raise

    def _aim_far_posts(self, overlay, plane_of):
        """{path: bytes} of other levels whose posts lead to one that moved here."""
        from game import warp_posts
        files = {}
        for instance in self.scene.instances:
            if instance.door is not None and instance.follow is None:
                self._aim_far_door(overlay, instance, files)
        for record in self.scene.placements:
            far = warp_posts.link(overlay, record.handler)
            if far is None:
                continue
            path = self.overlay_for_area(far.page or far.area + level_scene.FIRST_AREA_CHUNK)
            if path is None:
                continue
            old = files.get(path) or Path(path).read_bytes()
            spot = record.position, plane_of(record.position)
            here = warp_posts.Link(self.scene.area_index, self._landing(self.scene.overlay_path, self.scene.area_index, spot),
                                   self.chunk if self.chunk in self.new_levels else 0, record.handler)
            new = warp_posts.aim(old, far.handler, here, spot)
            if new != old:
                files[path] = new
        return files

    def _aim_far_door(self, overlay, instance, files):
        from game import warp_doors
        record = instance.placement
        far = warp_doors.link(overlay, record.handler, record.slot)
        path = None if far is None or far.area is None else self.overlay_for_area(
            far.page or far.area + level_scene.FIRST_AREA_CHUNK)
        if path is None:
            return
        old = files.get(path) or Path(path).read_bytes()
        back = warp_doors.link(old, far.handler, far.slot)
        area = self.scene.area_index
        if back is None or (back.handler, back.slot, back.area) != (record.handler, record.slot, area):
            return
        spot = self.scene.door_landing(instance)
        here = warp_doors.Link(record.handler, record.slot, area, self._landing(self.scene.overlay_path, area, spot),
                               self.chunk if self.chunk in self.new_levels else 0)
        new = warp_doors.aim(old, far.handler, far.slot, here, spot)
        if new != old:
            files[path] = new

    def _add_to_files(self, category, point):
        """What is written into the level's files, and read again from there."""
        from game import machines
        if category == "npc":
            return self._add_npc(point)
        if category == "warp":
            return self._add_warp(point)
        if category == "sign":
            return self._add_sign(point)
        if category == "save":
            return self._add_save(point)
        if category in machines.KEYS or category == "tunnel" or category.endswith("_door"):
            return self._add_house(category, point)
        if category == "prop":
            return self._add_prop(point)
        if category == "copy":
            return self._add_copy(category, point)

    def _add_pickup(self, category, point):
        if (self.scene is None or not self.viewer.edit_mode
                or getattr(self, "_loading", False)):
            return
        from game import machines
        if (category in ("npc", "warp", "sign", "save", "prop", "copy", "tunnel") or category in machines.KEYS
                or category.endswith("_door")):
            with self.undo.files():
                return self._add_to_files(category, point)
        from game import pickup_edit
        try:
            overlays = self._all_overlay_paths()
            reward = pickup_edit.default_reward(category, self._catalog())
            # The active scene can contain unsaved additions, so it also
            # participates in native persistence-bit allocation.
            record = pickup_edit.new_pickup(
                category, self.scene.pickups, self.exe_path,
                overlay_paths=overlays,
                table=self.scene.pickup_table_for_view(self.view_box.currentData()),
                overlay_path=self.scene.overlay_path, area=self.scene.area_index,
                reward=4 if reward >= 256 else reward)
            old_instances = len(self.scene.instances)
            self.undo.remember()
            instance = self.scene.add_pickup(
                record, point=point, view=self.view_box.currentData())
            try:
                resolved = self._resolve_reward(reward)
                if record.chest:
                    record.config = (record.config & ~placement_module.CONTENTS_MASK) | resolved
                else:
                    record.reward = resolved
                self.scene.refresh_pickup(instance)
                self.pickups_fit()
            except (ValueError, OSError):
                self.scene.pickups.remove(record)
                del self.scene.instances[old_instances:]
                self.scene.__dict__.pop("_built_model", None)
                self.undo.forget_last()
                raise
        except (ValueError, OSError) as exc:
            QMessageBox.information(self, _tr("Couldn't place this object"), str(exc))
            return
        self._placement_dirty = True
        self._refresh_edited_scene(instance.index)
        self.viewer.show_status(_tr("Placed. Change its type or contents in Selected."), done=True)

    def pickups_fit(self):
        """Whether the game has memory for all pickups of the scene; ValueError says what is in the way."""
        from game import pickup_edit
        pickup_edit.stage_pickups(Path(self.scene.overlay_path).read_bytes(), Path(self.exe_path).read_bytes(), self.scene.pickups)

    def is_new(self, record):
        """Whether the level's files don't have that pickup yet."""
        from game import pickup_edit
        return record.index >= pickup_edit.written(
            Path(self.scene.overlay_path).read_bytes(), Path(self.exe_path).read_bytes(), record.table)

    def take_off(self, record):
        """Take a pickup out of the scene that no file has yet; its label."""
        scene = self.scene
        gone = next(i for i in scene.instances if i.pickup is record)
        kept = [i for i in scene.instances if i is not gone and i.pickup_parent != gone.index]
        number = {i.index: n for n, i in enumerate(kept)}
        for n, instance in enumerate(kept):
            instance.index = n
            if instance.pickup_parent is not None:
                instance.pickup_parent = number.get(instance.pickup_parent)
        scene.instances[:] = kept
        scene.pickups[:] = [r for r in scene.pickups if r is not record]
        for other in scene.pickups:
            if other.table == record.table and other.index > record.index:
                other.index -= 1
        scene.__dict__.pop("_built_model", None)
        self._placement_dirty = True
        return gone.label

    def has_unsaved_changes(self):
        """Level edits not yet in a saved project. Staged files stay in
        _placement_files for the whole session (Build ROM needs them), so
        their mere presence says nothing about whether they were saved."""
        return bool(self._placement_dirty
                    or self._placement_files != getattr(self, "_saved_files", {}))

    def mark_saved(self):
        self._saved_files = dict(self._placement_files)

    def unsaved_summary(self):
        """'' or a phrase naming the unsaved level files, for a prompt."""
        if not self.has_unsaved_changes():
            return ""
        saved = getattr(self, "_saved_files", {})
        names = sorted(n for n, data in self._placement_files.items() if saved.get(n) != data)
        if self._placement_dirty:
            return _tr("unapplied changes to the current level")
        return _tr('{0} edited level file(s) ({1}{2})').format(len(names), ', '.join(names[:4]), '...' if len(names) > 4 else '')

    def _repair_legacy_pickups(self):
        """Move a project saved with the first, crashing item layout into
        the free RAM window (game/pickup_edit.py)."""
        if not self.exe_path or not os.path.isfile(self.exe_path):
            return
        from game import pickup_edit
        overlays, read = self._all_overlay_paths(), functools.lru_cache(None)(Path.read_bytes)
        try:
            files = pickup_edit.repair_legacy_layout(self.exe_path, overlays, read)
            if files:
                self._placement_files.update(self._write_placement_files(files))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(
                self, _tr("Item placements need attention"),
                _tr("This project's added items use an old layout that crashes the game, and it couldn't be repaired automatically:\n\n{0}").format(exc))
            return
        if not files:
            # Older custom tables drew every added item with the shared icon;
            # give it the area's own ground sprite where the area has one.
            try:
                art = pickup_edit.refresh_custom_presentation(self.exe_path, overlays, read)
                if art:
                    self._placement_files.update(self._write_placement_files(art))
            except (ValueError, OSError):
                return
            return
        QMessageBox.information(
            self, _tr("Item placements repaired"),
            _tr("This project's added items were stored in RAM the game also "
            "uses, which made levels crash on load. They have been moved to "
            "free memory; nothing you placed was lost.\n\n"
            "Save the project and rebuild the ROM to use the fix."))

    def _all_overlay_paths(self):
        return list(dict.fromkeys(filter(None, (
            self.overlay_for_area(chunk) for chunk in (*range(
                level_scene.FIRST_AREA_CHUNK,
                level_scene.FIRST_AREA_CHUNK + placement_module.AREA_COUNT), *self.new_levels)))))

    @staticmethod
    def _write_placement_files(files):
        """Stage every file first and restore originals if a replace fails.
        Returns {name: bytes} as written, for _placement_files."""
        import tempfile
        from game import level_files
        files = level_files.shared(files)
        staged, committed = [], []
        try:
            for path, data in files.items():
                with open(path, "rb") as source:
                    old = source.read()
                with tempfile.NamedTemporaryFile(dir=os.path.dirname(path),
                        prefix=".placement-", delete=False) as output:
                    output.write(data)
                    staged.append((path, output.name, old))
            for path, temporary, old in staged:
                os.replace(temporary, path)
                committed.append((path, old))
        except OSError:
            for path, old in committed:
                with open(path, "wb") as output:
                    output.write(old)
            raise
        finally:
            for path, temporary, old in staged:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return {level_files.key(path): bytes(data) for path, data in files.items()}

    def _resolve_reward(self, reward):
        """Virtual inventory choices become native selectors in a saved bundle."""
        if reward < 256:
            return reward
        from game import pickup_edit
        from formats.sprites import pickup_art
        bundle = pickup_edit.ensure_custom_rewards(
            self.exe_path, self._all_overlay_paths(), item_ids=(reward - 256,))
        self._placement_files.update(self._write_placement_files(bundle.files))
        with open(self.scene.overlay_path, "rb") as source:
            self.scene.overlay_data = source.read()
        self.scene.reward_art = pickup_art.reward_art(
            self.exe_path, overlay=self.scene.overlay_data, area=self.scene.area_index)
        self._scene_memory_cache.clear()
        return bundle.item_rewards[reward - 256]

    def disc_replacements(self):
        """Current staged files, including edits restored from a project."""
        from game import level_files
        # A new level's own files are inside TOMBA2.DAT.
        replacements = {name: data for name, data in self._placement_files.items() if '/' not in name}
        # Folder projects hold the full overlay files; their source image
        # still has the unedited originals. Include those files on rebuild.
        if self.dat_path:
            for root in (os.path.dirname(self.dat_path),
                         os.path.dirname(os.path.dirname(self.dat_path))):
                folder = os.path.join(root, "BIN")
                if os.path.isdir(folder):
                    for name in os.listdir(folder):
                        path = os.path.join(folder, name)
                        if name.upper().endswith(".BIN") and os.path.isfile(path):
                            with open(path, "rb") as source:
                                replacements[name] = source.read()
        main = level_files.main_of(self.exe_path)
        if main and os.path.isfile(main):
            with open(main, "rb") as source:
                replacements["MAIN.EXE"] = source.read()
        return replacements

    def apply_changes(self, announce=False):
        """Stage native records before an area switch, project save or export."""
        # A playing event preview has moved an NPC on screen only; put it
        # back before anything reads positions to write them.
        self.stop_event_preview()
        if not self._placement_dirty or self.scene is None:
            return True
        from game import pickup_edit
        try:
            overlay_path = self.scene.overlay_path
            with open(overlay_path, "rb") as source:
                old_overlay = source.read()
            with open(self.exe_path, "rb") as source:
                old_exe = source.read()
            overlay = placement_module.patch(old_overlay, self.scene.placements)
            import struct
            native=bytearray(overlay)
            for instance in self.scene.instances:
                offset=getattr(instance,'native_scene_offset',None)
                if offset is None:continue
                if offset<0 or offset+16>len(native):raise ValueError(_tr('Scene placement offset is outside the area file.'))
                expected=getattr(self.scene,'event_handlers',{}).get(instance.index)
                if expected is not None and struct.unpack_from('<I',native,offset+12)[0]!=expected:
                    raise ValueError(_tr('The NPC scene binding changed. Reload the area before applying its position.'))
                struct.pack_into('<hhh',native,offset+4,*(int(round(v))-s for v,s in zip(instance.game_position,instance.scene_shift)))
            from game import new_npc
            native = self._stage_seeds(bytearray(new_npc.follow_sections(old_overlay, bytes(native))))
            from game import machines, props, warp_doors, warp_posts
            plane_of = lambda at: self.scene.pickup_position(level_scene.view_point(at), 0, view=None)[1]
            overlay = warp_posts.refresh(bytes(native), self.scene.placements, plane_of)
            overlay = machines.refresh(props.refresh(overlay, self.scene.instances), self.scene.instances, plane_of)
            overlay = warp_doors.refresh(overlay, self.scene.instances, self.scene.door_landing)
            aimed = self._aim_far_posts(overlay, plane_of)
            dropped = []
            while True:
                try:
                    staged = pickup_edit.stage_pickups(overlay, old_exe, self.scene.pickups)
                    break
                except pickup_edit.NoRoom as exc:       # what doesn't fit must not keep the rest from being saved
                    fresh = [r for r in self.scene.pickups if r.table == exc.table and self.is_new(r)]
                    if not fresh:
                        raise
                    dropped += [self.take_off(r) for r in fresh]
                    said = str(exc)
            if dropped:
                self.undo.clear()
                self._refresh_edited_scene(None)
                QMessageBox.warning(self, _tr("Couldn't place this object"), _tr(
                    "These new items were taken out again, as there is no memory for them: {0}.").format(", ".join(dropped)) + "\n\n" + said)
            overlay, exe, records = staged
            self._placement_files.update(self._write_placement_files(
                {overlay_path: overlay, self.exe_path: exe, **aimed}))
            updated = {(r.table, r.index): r for r in records}
            for before in self.scene.pickups:
                before.__dict__.update(updated[before.table, before.index].__dict__)
            self.scene.overlay_data = overlay
            self._placement_dirty = False
            self._scene_memory_cache.clear()
            if announce:
                self.viewer.show_status(_tr("Level changes applied. Save Project or Build ROM to keep them."), done=True)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, _tr("Couldn't apply level changes"), str(exc))
            return False
        return True

    def _stage_seeds(self, overlay):
        """A03's seed table with every moved Seed of Strength solved onto its
        node; an untouched seed keeps its record byte for byte."""
        track = getattr(self.scene, "trolley_track", None)
        seeds = {i.seed[0]: i for i in self.scene.instances if i.seed is not None}
        if not seeds or not track:
            return overlay
        records = trolley_seeds.read(overlay)
        for number, instance in seeds.items():
            node, offset = records[number]
            at = tuple(int(round(v)) for v in instance.game_position)
            if node != instance.seed[1] or trolley_seeds.position(track, node, offset) != at:
                records[number] = trolley_seeds.solve(track, at, instance.seed[1])
            instance.note = level_scene.seed_note(*records[number])
        return bytearray(trolley_seeds.write(overlay, records))

    def _keep_models(self):
        """Write the models the objects are set to into
        labels/placements.json.

        Taken off the instances rather than out of `bindings`: what the
        combo box changes is the object on screen, and this is what
        makes that stick."""
        if self.scene is None or not self.scene.overlay_path:
            QMessageBox.information(
                self, _tr("Nothing to keep"),
                _tr("This area has no overlay, so there are no objects to "
                "remember models for."))
            return
        for instance in self.scene.instances:
            key = instance_key(instance)
            if key is not None:
                self.scene.bindings[key] = instance.sources
        if self._store_bindings():
            name = os.path.basename(self.scene.overlay_path)
            QMessageBox.information(
                self, _tr("Kept"),
                _tr('{0} correction(s) for this area are now in labels/placements.json.').format(len(placement_module.load_bindings(name, section=placement_module.CORRECTED))))

    def _store_bindings(self):
        """Put this area's models in labels/placements.json, leaving
        every other area's alone. True if it was written.

        Only what differs from what the code says is kept, so the file
        stays a list of what somebody actually put right."""
        name = os.path.basename(self.scene.overlay_path)
        code = getattr(self.scene, "code_bindings", {}) or {}
        path = placement_module.bindings_path()
        corrections = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                for overlay in (json.load(f).get(placement_module.CORRECTED) or {}):
                    corrections[overlay] = placement_module.load_bindings(
                        overlay, section=placement_module.CORRECTED)
        except (OSError, ValueError):
            pass
        # One model per record, which is what the file holds and what
        # picking one in the box means. A record left with the several
        # the code named is not a correction, so it is not written.
        corrections[name] = {key: models[0]
                             for key, models in self.scene.bindings.items()
                             if len(models or ()) == 1
                             and tuple(code.get(key, ())) != tuple(models)}
        try:
            placement_module.save_bindings(
                corrections, section=placement_module.CORRECTED)
        except OSError as e:
            QMessageBox.warning(self, _tr("Couldn't write that"),
                                _tr("labels/placements.json wouldn't save:\n\n{0}").format(e))
            return False
        return True

    def _name_model(self):
        """Put a name on what the selected object is drawn with."""
        instance = self._instance(self.viewer.selected)
        if instance is None or not instance.sources:
            QMessageBox.information(
                self, _tr("Nothing to name"),
                _tr("Pick something with a model first - a marker has none "
                "to call anything."))
            return
        file_id, group = instance.sources[0]
        whole = len({f for f, _g in instance.sources}) == 1 and len(instance.sources) > 1
        key = str(file_id) if whole else f"{file_id}:{group}"
        what = (_tr('every part of id {0}').format(file_id) if whole
                else _tr('id {0} group {1}').format(file_id, group))
        names = placement_module.load_model_names()
        text, ok = QInputDialog.getText(
            self, _tr("Name this model"), _tr('What is {0}?').format(what),
            text=names.get(key, ""))
        if not ok:
            return
        text = text.strip()
        if text:
            names[key] = text
        else:
            names.pop(key, None)
        placement_module.save_model_names(names)
        self.scene.model_names = names
        self._rebuild()

    def _save_overlay(self):
        if self.scene is None or not self.scene.overlay_path:
            QMessageBox.information(self, _tr("No overlay"),
                                    _tr("This area has no overlay to write."))
            return
        name = os.path.basename(self.scene.overlay_path)
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save the patched overlay"), name, _tr("Overlay (*.BIN);;All files (*)"))
        if not path:
            return
        if not self.apply_changes():
            return
        try:
            with open(self.scene.overlay_path, "rb") as f:
                data = f.read()
            with open(path, "wb") as f:
                f.write(data)
        except OSError as e:
            QMessageBox.critical(self, _tr("Couldn't write it"), str(e))
            return
        QMessageBox.information(
            self, _tr("Saved"),
            _tr('Wrote {0} object record(s) and {1} pickup(s) into a copy of {2}. New pickup tables also require the updated MAIN.EXE; use Save Project or Build ROM to keep both.').format(len(self.scene.placements), len(self.scene.pickups), name))
