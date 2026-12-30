"""The Level Editor tab: shows the objects of an area and moves them.

The list next to the view has a row for the room, for every object the overlay places, and for the
SMST parts that are already at their final position. Selecting a row outlines it in the view and
fills the boxes below; clicking something in the view selects its row.

An object whose model is not known is shown as a marker (see gui/level/level_scene.py). A model
selected by hand can be saved in data/labels/placements.json.
"""

import os
from pathlib import Path
import struct
from types import SimpleNamespace

import numpy as np
from PyQt6.QtCore import QItemSelectionModel, QPoint, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QPainter
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QMenu,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from game.objects import placement as placement_module
from formats.level_geometry import mdat
from gui.level.scene.constants import BOTH, COMPLETE, FRESH, TIME_STOPPED, TYPICAL
from gui.level.scene.files import area_files, room_entries
from gui.level.scene.instance import instance_key
from gui.level.browser.row_delegate import ROW_HEIGHT, RowDelegate
from gui.level.level_viewer import LevelViewer
from gui.widgets.texture_panel import TexturePanel
from gui.level.placing.placement_palette import PlacementPalette
from gui.i18n import tr as _tr, N_, label as label_text
from gui.level.browser.list_rows import ROLE
from gui.level.loading.panel_loading import LoadingMixin
from gui.level.browser.object_list import ObjectListMixin
from gui.level.placing.area_options import AreaOptionsMixin
from gui.level.placing.add_objects import AddObjectsMixin
from gui.level.saving import SavingMixin
from gui.level.scene import addresses
from gui.level.scene.axes import door_offset, view_point
from gui.level.scene.constants import FIRST_AREA_CHUNK, PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.level.scene.files import stopped_chunk

COLUMNS = [N_("Instance"), N_("Model"), "X", "Y", "Z", N_("Angle")]
THROUGH = 1200.0  # how far past a passage the view goes, game units: into the space behind it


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
        text = self.fontMetrics().elidedText(
            ' '.join(self.text().split()), Qt.TextElideMode.ElideRight, self.width()
        )
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class LevelEditorPanel(
    SavingMixin, AddObjectsMixin, AreaOptionsMixin, ObjectListMixin, LoadingMixin, QWidget
):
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
        self._select_when_loaded = None  # (handler, slot) of an object just added
        self._select_places = None  # game positions of objects just pasted
        self._load_held = False  # see clipboard.put_all()
        self._shown_vram = None
        self._camera_back = None  # ((chunk, version), camera): where its first stage puts the camera
        self._come_back = (
            None  # ((chunk, version), its scene, its view): what set_disc opens, not the first level
        )
        # MAIN.EXE, with the routines that choose each object's model - see
        # game/simulation/handler_models.py.
        self.exe_path = None
        self.scene = None
        self._filling = False
        self._background_cache = {}
        self._sprite_cache = {}
        self._scene_memory_cache = {}
        self._placement_dirty = False
        self._placement_files = {}
        self.quiet_errors = None  # a list during an autosave, which shows no messages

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
        self.viewer.sign_resolver = self.sign_for_instance  # signposts get the "!" badge
        self.viewer.animate_action.setToolTip(
            _tr("Animate textures, backgrounds, sprites, actor effects, and idle poses")
        )
        self.viewer.animate_action.toggled.connect(self._sync_motion_animation)
        self.viewer.selection_changed.connect(self._on_view_selection)
        self.viewer.warp_requested.connect(self._go_to_warp)
        self.viewer.edit_requested.connect(self._edit_instance)
        self.viewer.test_action.triggered.connect(self._test_run)
        self.viewer.live_action.triggered.connect(self._live_reload)
        self.viewer.test_action.setToolTip(
            _tr("Configure Test run. F5 repeats the last run with current edits.")
        )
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
        self.new_levels = {}  # {chunk: new_levels.Level} the project adds
        self.linked_clone = None  # the chunk of an older project's town clone
        self.level_version = 0

        # The area or one of its rooms. Inside a room the game does not draw the area's mesh, only
        # the actors spawned by the room's scene table (game/simulation/actor_sim.py), so a room is
        # shown alone.
        self._filling_views = False
        self.view_box = QComboBox(self)
        self.view_box.setMinimumWidth(300)
        self.view_box.setMinimumContentsLength(26)
        self.view_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.view_box.setToolTip(
            _tr(
                "The part of the area to show. The area is the level itself. A room is shown "
                "when Tomba goes through a door, with the actors from its scene table and the "
                "chests that are only in that room."
            )
        )
        self.view_box.currentIndexChanged.connect(self._apply_view)
        self.view_box.activated.connect(self._on_view_chosen)

        # Which save the actors run from - see LevelScene.load.
        self.progress_box = QComboBox(self)
        self.progress_box.setMinimumWidth(170)
        self.progress_box.setMinimumContentsLength(14)
        self.progress_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        for label, value in (
            (N_("All"), BOTH),
            (N_("Fresh game"), FRESH),
            (N_("Typical for this level"), TYPICAL),
            (N_("100% complete"), COMPLETE),
        ):
            self.progress_box.addItem(_tr(label), value)
        self.progress_box.setToolTip(
            _tr(
                "The game progress used to show the level.\n\nAll: every object that can appear "
                "here, with ⧖ on those that are not in a fresh game.\nFresh game: a new save "
                "after the intro.\nTypical for this level: estimated items and finished events "
                "when you first reach it.\n100% complete: every item and every event."
            )
        )
        self.progress_box.currentIndexChanged.connect(self._on_progress_changed)

        self.summary = StatusLine(_tr("Open a disc to pick an area."), self)

        self.table = QTableWidget(0, len(COLUMNS), self)
        self.table.setHorizontalHeaderLabels([_tr(c) for c in COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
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
        self.table.setItemDelegateForColumn(
            0, RowDelegate(self.table, on_fold=lambda index: self._toggle_fold(index.data(ROLE)))
        )
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.setShowGrid(False)
        self.table.setMouseTracking(True)

        self.details = QLabel(_tr(_tr("Select an object in the view or in the list.")), self)
        self.details.setWordWrap(True)
        self.details.setMinimumHeight(72)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.model_box = QComboBox(self)
        self.model_box.setToolTip(
            _tr(
                "The model of this object.\n\nFound in the object's code. You can change it. If "
                "the code uses several models, choose one of them."
            )
        )
        self.model_box.currentIndexChanged.connect(self._on_model_changed)

        self.boxes = {}
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow(_tr("Model"), self.model_box)
        for name, limit, step in (
            ("X", 32767, 16.0),
            ("Y", 32767, 16.0),
            ("Z", 32767, 16.0),
            ("Angle", 360, 5.0),
        ):
            box = QDoubleSpinBox(self)
            box.setRange(-limit, limit)
            box.setDecimals(0)
            box.setSingleStep(step)
            box.valueChanged.connect(self._on_box_changed)
            self.boxes[name] = box
            form.addRow(_tr(name) if name == "Angle" else name, box)

        # A prop's record is the editor's own, so it has what the game's records do not.
        self.selected_form = form
        for name, limits, step in (
            (N_("Turn X"), (-360, 360), 5.0),
            (N_("Turn Z"), (-360, 360), 5.0),
            (N_("Size"), (1, 799), 5.0),
        ):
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
            _tr(
                'Choose a registered NPC model. Native story actors can be explicitly '
                'converted to custom NPCs with their own editable event page.'
            )
        )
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
        # Scripts that belong to the area and not to a placed object: conversations started by area
        # code (f_HandleAreaScriptActor).
        self.area_scripts_button = QPushButton(_tr('Area scripts…'), self)
        self.area_scripts_button.setEnabled(False)
        self.area_scripts_button.setToolTip(
            _tr(
                "Event pages of the area itself: conversations and cutscenes started by its own "
                "code. They use the area script actor, which is not an object in the level."
            )
        )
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
        from gui.level.placing.door_editor import DoorBox

        self.door_options = DoorBox(self)
        edit_layout.addWidget(self.door_options)
        from gui.level.placing.machine_editor import MachineBox

        self.machine_options = MachineBox(self)
        edit_layout.addWidget(self.machine_options)
        from gui.level.placing.save_look import SaveBox

        self.save_options = SaveBox(self)
        edit_layout.addWidget(self.save_options)

        self.keep_button = QPushButton(_tr("Keep models"), self)
        self.keep_button.setToolTip(
            _tr(
                "Save the models selected by hand to data/labels/placements.json, so that they "
                "are used the next time this area is opened."
            )
        )
        self.keep_button.clicked.connect(self._keep_models)
        self.name_button = QPushButton(_tr("Name model..."), self)
        self.name_button.setToolTip(
            _tr(
                "Name the selected object's model.\n\nFor a whole character the name belongs to "
                "its file, so every object with that model has the same name. For a part of an "
                "asset pack it belongs to that part. Names are saved in "
                "data/labels/placements.json."
            )
        )
        self.name_button.clicked.connect(self._name_model)
        self.gif_button = QPushButton(_tr("Save GIF..."), self)
        self.gif_button.setToolTip(
            _tr(
                "Record one loop of the selected row (an effect, a sprite or an animated "
                "texture) as an animated GIF, without the rest of the level. If nothing is "
                "selected, the whole view is recorded."
            )
        )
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
        for keys, slot in (
            ("Ctrl+Z", self.undo.undo),
            ("Ctrl+Y", self.undo.redo),
            ("Ctrl+Shift+Z", self.undo.redo),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        for keys, slot in (
            (QKeySequence.StandardKey.Copy, self._copy),
            (QKeySequence.StandardKey.Paste, self._paste),
            (QKeySequence.StandardKey.Delete, self._delete),
            ("Ctrl+D", self._duplicate),
        ):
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
        self.apply_button.setToolTip(
            _tr("Apply level changes to the working game files for project/disc saving.")
        )
        self.apply_button.clicked.connect(lambda: self.apply_changes(announce=True))
        self.save_button = QPushButton(_tr("Export overlay..."), self)
        self.save_button.setToolTip(
            _tr(
                "Write a copy of this area's Axx.BIN with the current positions and pickup "
                "options. Apply changes first when adding records."
            )
        )
        self.save_button.clicked.connect(self._save_overlay)
        # Three per row, so the outliner column can be narrow.
        buttons = QGridLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(4)
        for i, button in enumerate(
            (
                self.undo_button,
                self.redo_button,
                self.keep_button,
                self.name_button,
                self.gif_button,
                self.save_button,
            )
        ):
            buttons.addWidget(button, i // 3, i % 3)
        edit_layout.addWidget(self.apply_button)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        from gui.level.browser.level_gallery import GalleryTab, LevelGallery

        self.gallery = LevelGallery(self)
        self.level_label = QLabel(self)
        self.level_label.setObjectName("prominentPickerLabel")
        self.progress_label = QLabel(_tr("Progress"), self)
        self.rooms_label = QLabel(_tr("Rooms"), self)
        for box, label in ((self.view_box, self.rooms_label), (self.progress_box, self.progress_label)):
            label.setObjectName("prominentPickerLabel")
            box.setObjectName("prominentPicker")
            box.setCursor(Qt.CursorShape.PointingHandCursor)
        # The modes and Test run stay in the middle: both sides share what is left evenly.
        before, after = QHBoxLayout(), QHBoxLayout()
        before.addWidget(self.level_label)
        before.addWidget(self.summary, 1)
        self.memory_button = QPushButton(self)
        self.memory_button.setFlat(True)
        self.memory_button.hide()
        self.memory_button.clicked.connect(self._open_memory)
        before.addWidget(self.memory_button)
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
        self.added_geometry = []  # what gui/level/placing/add_geometry.py can take back
        self.add_geometry_action = settings.addAction(
            _tr("Add geometry from a file…"), lambda: self._add_geometry()
        )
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
        self.texture = TexturePanel(
            self.viewer,
            stem=lambda f: f"area{self.chunk:02X}_"
            + (f["label"].replace(" ", "_") if f.get("label") else f"packet{f['address']:X}"),
            parent=self,
            compact=True,
        )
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
        # Above both parts, because the open area applies to the whole tab. This also gives the view
        # more width.
        top.setContentsMargins(6, 4, 6, 4)
        top.setSpacing(6)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)
        self.gallery_tab = GalleryTab(self.gallery_action, self.viewer, self)
        self.gallery_tab.attach()
        self._enable(False)

    # --- the disc -----------------------------------------------------

    def retranslate(self, tr):
        """Notes are stored on the scene's objects, not on a widget."""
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
        """The view uses the full width while this is hidden. When it is shown again, it gets its
        previous width.
        """
        sizes = self._columns.sizes()
        if not on and sizes[1]:
            self._gallery_width = max(sizes[1], self.gallery.column_width())
        self.gallery.setVisible(on)
        if on:
            self._columns.setSizes([sum(sizes) - self._gallery_width, self._gallery_width])

    def _refresh_levels(self):
        from gui.level.browser.level_browser import level_choices

        self.levels = level_choices(
            self._level_names, self._playtest_build, self.new_levels, self.linked_clone
        )
        self.gallery.fill(self.levels)

    def _show_level_name(self):
        title = self.levels.get((self.chunk, self.level_version))
        if title:
            name = title.replace("\n", " · ")
            self.level_label.setText(name)
            self.level_label.setToolTip(f"AREA_{self.chunk:02X} · {name}")
            self.gallery.select(self.chunk, self.level_version)

    # --- levels the project adds (game/levels/new_levels.py) ------------------

    @property
    def exe_path(self):
        """MAIN.EXE as the level on screen sees it; `main_path` is the one every level shares."""
        if not self.main_path or self.chunk not in self.new_levels:
            return self.main_path
        from game.levels import level_files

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
        return donor - FIRST_AREA_CHUNK - PURIFIED_OFFSET * (donor in PURIFIED_CHUNKS)

    def shown_as(self, chunk, version):
        """The game's chunk whose tile is used for this level; stopped time uses the cursed one."""
        donor = self.donor(chunk)
        return donor - PURIFIED_OFFSET if version == 2 and donor in PURIFIED_CHUNKS else donor

    def copy_source(self, chunk, version):
        """The page a new level made from this version is copied from, or None."""
        from game.levels import new_levels

        if not new_levels.available() or (chunk, version) not in self.levels:
            return None
        if chunk in self.new_levels:
            return chunk if chunk != self.linked_clone or version == 0 else None
        source = stopped_chunk(chunk) if version == 2 else chunk
        return source if new_levels.supported(source) else None

    def can_copy(self, chunk, version):
        return self.copy_source(chunk, version) is not None

    def _find_new_levels(self):
        from game.levels import new_levels, town_clone

        self.new_levels, self.linked_clone = {}, None
        if not self._playtest_build or not new_levels.available():
            return
        self.new_levels = new_levels.levels(Path(self.main_path).read_bytes())
        chunk = town_clone.CHUNK
        path = None if chunk in self.new_levels else self.overlay_for_area(chunk)
        if path:
            area = town_clone.template_area(Path(path).read_bytes())
            self.linked_clone = chunk
            self.new_levels[chunk] = new_levels.Level(
                chunk,
                area,
                False,
                new_levels.native_chunk(area),
                frozenset(),
                town_clone.TEMPLATES[area] + " (clone)",
            )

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

    def set_disc(self, dat_path, idx_path, overlay_for_area, vram_for_area, area_names=None, exe_path=None):
        """Connect the tab to an open disc. `overlay_for_area` and `vram_for_area` are functions of
        MainWindow that find an area's overlay and unpack its VRAM chunk.
        """
        self._cancel_load()
        self._warp_first = self._door_first = None
        self._live_session = None
        self._last_test_run = None
        self.scene = None
        back, self._come_back = self._come_back, None
        self.dat_path = dat_path
        self.idx_path = idx_path
        self.overlay_for_area = overlay_for_area
        self.vram_for_area = vram_for_area
        self.exe_path = exe_path
        from game.builds import game_build

        self._playtest_build = (
            game_build.use(exe_path).name if exe_path and os.path.isfile(exe_path) else None
        )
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
        self._repair_moved_seeds()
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
            self.load_area(
                *next((key for key in self.levels if key[0] not in self.new_levels), next(iter(self.levels)))
            )
        else:
            self.summary.setText(_tr("No areas with a level were found on this disc."))

    def place(self):
        """What is on screen, JSON-safe, for come_back_to()."""
        if self.chunk is None:
            return None
        waiting = self._camera_back
        camera = (
            waiting[1]
            if waiting and waiting[0] == (self.chunk, self.level_version)
            else self.viewer.camera_controls.place()
        )
        view = self._requested_view if self._loading else self.view_box.currentData()
        return {
            "chunk": self.chunk,
            "version": self.level_version,
            "edit": self.viewer.edit_mode,
            "progress": self.progress_box.currentIndex(),
            "view": view,
            "camera": camera,
        }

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
        self.chunk = None  # so that the switches below load nothing
        (self.viewer.edit_action if edit else self.viewer.preview_action).setChecked(True)
        if 0 <= progress < self.progress_box.count():
            self.progress_box.blockSignals(True)
            self.progress_box.setCurrentIndex(progress)
            self.progress_box.blockSignals(False)
        self._come_back = key, None, tuple(view) if isinstance(view, list) else view
        if len(camera) == 6:
            self._camera_back = key, camera

    def _areas_with_rooms(self):
        """The chunks that can be opened: those with a room MDAT or an asset pack."""
        out = []
        if not self.idx_path or not os.path.exists(self.idx_path):
            return out
        for chunk in range(os.path.getsize(self.idx_path) // 0x800):
            try:
                _start, files = area_files(self.idx_path, chunk)
            except (OSError, ValueError):
                continue
            pack = any(file_id == addresses.ASSET_PACK_ID and size > 0 for _i, file_id, _o, size in files)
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

    def _live_reload(self):
        from gui.level.playtest.playtest import live_reload
        live_reload(self)

    def _test_run(self, *, repeat=False):
        from gui.level.playtest.playtest import launch

        if self.scene is not None and not self._loading and self.viewer.test_action.isEnabled():
            launch(self, repeat=repeat)

    def _enable(self, on):
        self.gallery.setEnabled(on)
        self.viewer.test_action.setEnabled(on and bool(self.exe_path))
        self.settings_button.setEnabled(on)
        self.music_action.setEnabled(on and bool(self.exe_path))
        for widget in (self.table, self.model_box, self.keep_button, self.save_button, *self.boxes.values()):
            widget.setEnabled(on)
        self.progress_box.setEnabled(on)
        self.palette.setEnabled(on and self.viewer.edit_mode and not getattr(self, "_loading", False))
        self.apply_button.setEnabled(on)

    def _on_mode_changed(self, edit):
        """Simulation <-> Edit: drop whatever the other mode was loading and
        reload this area its way, same camera, same room."""
        self.palette_label.setText(
            _tr("Add objects - drag into the level")
            if edit
            else _tr("Add objects - switch to Edit mode to place them")
        )
        self.palette.setEnabled(edit and self.scene is not None and not getattr(self, "_loading", False))
        if self.chunk is not None and self.dat_path:
            self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())

    # --- loading an area ----------------------------------------------

    def _on_progress_changed(self, _index):
        # Edit mode's scene holds every run, so there the choice only hides rows.
        if (
            self.scene is not None
            and self._stage_progress != TIME_STOPPED
            and (self._stage_fast or not self._loading and self._progress_held())
        ):
            self._apply_view(frame=False)
            return
        # The camera and the Rooms choice are kept, so that the same place can be compared under
        # different progress.
        if not self._filling and self.chunk is not None and self.dat_path:
            self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())

    def _progress_held(self):
        """Does the scene in hand hold the chosen progress?"""
        wanted = self.progress_box.currentData()
        return (
            self.scene.progress == BOTH
            if wanted == BOTH
            else wanted in getattr(self.scene, "held_states", ())
        )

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
        (gui/level/drawing/sprite_uv.py)."""
        instance = self._instance(index)
        if instance is None or self.scene is None:
            return None
        from gui.level.drawing import sprite_uv

        try:
            return sprite_uv.polygon_for(
                self.scene, instance, getattr(self.viewer, "_sprite_tick", 0)
            ) or sprite_uv.geometry_polygon(self.viewer, index)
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
            for other in self.viewer.also:
                row = self._row_of(other)
                if row is not None:
                    self.table.selectionModel().select(
                        self.table.model().index(row, 0),
                        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                    )
        finally:
            self._filling = False

    def _on_instance_moved(self, index):
        self._scene_memory_cache.clear()
        self._placement_dirty = True
        self.viewer.group_end()
        instance = self._instance(index)
        if instance is None:
            return
        self._filling = True
        self._fill_chosen_rows()
        self._fill_boxes(instance)
        self._filling = False

    def _fill_chosen_rows(self):
        for index in self.viewer.chosen():
            row = self._row_of(index)
            if row is not None:
                self._fill_row(row, self._instance(index))

    def _picked(self, index=None):
        """The objects a command is for: all selected ones, or only `index` if it is not one of them."""
        rows = self.viewer.chosen()
        return [self._instance(i) for i in (rows if index is None or index in rows else [index])]

    # --- the selected instance ----------------------------------------

    def _instance(self, index):
        instances = self.scene.instances if self.scene else []
        if index is None or not 0 <= index < len(instances):
            return None
        return instances[index]

    def _source_text(self, source):
        """'id 12 g17', with the part's name from the SMST viewer if it has one."""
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
            print("selected: nothing")
            return
        area = f"AREA_{self.chunk:02X}" if self.chunk is not None else "level"
        bits = [f"{area} {instance.role} #{instance.index}", f"'{instance.label}'"]
        if instance.pickup is not None:
            bits.append(instance.pickup.describe())
            bits.append(
                _tr('record {0} of pickup table {1} @ 0x{2:X} in the overlay').format(
                    instance.pickup.index, instance.pickup.table, instance.pickup.offset
                )
            )
        placement = instance.placement
        if placement is not None:
            bits.append(_tr('kind {0} slot {1}').format(placement.kind, placement.slot))
            bits.append(
                _tr('handler 0x{0:X}').format(placement.handler)
                if isinstance(placement.handler, int)
                else _tr('handler {0}').format(placement.handler)
            )
            bits.append(
                _tr('record {0} of table {1} @ 0x{2:X} in the overlay').format(
                    placement.index, placement.table, placement.offset
                )
            )
            sign = self.sign_for(placement)
            if sign is not None:
                bits.append(_tr('signpost, shows sign text {0}: ').format(sign[0]) + repr(sign[1]))
        if instance.room is not None:
            bits.append(_tr('room MDAT {0}').format(instance.room))
        if instance.sources:
            bits.append("model " + ", ".join(self._source_text(s) for s in instance.sources))
        bits.append(
            "at ({:.0f}, {:.0f}, {:.0f})".format(*instance.game_position)
            + _tr(' turned {0:.0f} deg').format(instance.angle)
        )
        print("selected: " + "  ".join(bits))

    def sign_for(self, placement):
        """(id, text) a signpost object (resident handler 0x80073CD8) shows, or None."""
        from game.objects import signs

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
        from game.objects import signs

        scene = self.scene
        placement = getattr(instance, 'placement', None)
        if placement is not None:
            return self.sign_for(placement)
        handler = getattr(scene, 'event_handlers', {}).get(instance.index)
        slot = getattr(scene, 'event_variants', {}).get(instance.index)
        if handler != signs.HANDLER or slot is None:
            return None
        return self.sign_for(SimpleNamespace(handler=handler, slot=slot))

    def _edit_instance(self, index):
        instance = self._instance(index)
        if instance is None or self._loading:
            return
        if instance.door is not None:
            return self.viewer.show_status(
                _tr("Drag the door to move it; its angle and the characters that can use it are "
                    "set in Selected."),
                done=True,
            )
        if instance.warp_destinations and instance.warp_destinations[0][0] == 'level':
            return self.viewer.show_status(
                _tr('Drag the post to move it. Its other end is in {0}.').format(
                    instance.warp_destinations[0][3]
                ),
                done=True,
            )
        if instance.editable_town_exit:
            return self._redirect_town_exit()
        if instance.linked_clone_exit:
            return self._edit_clone_link()
        if instance.warp_destinations and instance.warp_destinations[0][0] == 'post':
            from gui.level.placing import warp_editor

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
        from game.levels import town_clone
        from gui.level.placing import warp_editor

        if not self.apply_changes():
            return
        try:
            paths = [self.overlay_for_area(chunk) for chunk in (6, town_clone.CHUNK)]
            if not all(paths):
                raise ValueError(_tr('The linked clone could not be loaded.'))
            town, clone = (Path(path).read_bytes() for path in paths)
            exe = Path(self.exe_path).read_bytes()
            selected = warp_editor.arrivals(
                self,
                exe,
                town_clone.template_area(clone),
                town_clone.linked_arrival(town),
                town_clone.linked_arrival(clone),
            )
            if selected is None:
                return
            files = dict(zip(paths, town_clone.link_arrivals(exe, town, clone, *selected)))
            self._placement_files.update(self._write_placement_files(files))
            self._scene_memory_cache.clear()
            self.load_area(self.chunk, keep_camera=True, keep_view=None)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr('Edit two-way exit'), str(exc))

    def _redirect_town_exit(self):
        from game.levels import area_settings
        from game.objects import warps

        if self.scene is None or self.scene.area_index != 2 or self._loading:
            return
        try:
            path = self.scene.overlay_path
            current = area_settings.town_exit(Path(path).read_bytes())
            if current is None:
                raise ValueError(_tr("This overlay has an unknown walking exit."))
            exe = Path(self.exe_path).read_bytes()
            areas = [i for i in range(warps.AREAS) if area_settings.arrivals(exe, i)]
            names = [_tr('{0} (area {1})').format(warps.area_name(i), i) for i in areas]
            name, ok = QInputDialog.getItem(
                self,
                _tr("Change exit destination"),
                _tr("Area:"),
                names,
                areas.index(current[0]) if current[0] in areas else 0,
                False,
            )
            if not ok:
                return
            area = areas[names.index(name)]
            rows = area_settings.arrivals(exe, area)
            labels = [f"{n} · {section or name}  ({x}, {y}, {z})" for n, x, y, z, flags, section in rows]
            initial = current[1] if area == current[0] and current[1] < len(rows) else 0
            picked, ok = QInputDialog.getItem(
                self, _tr("Change exit destination"), _tr("Arrival point:"), labels, initial, False
            )
            if not ok or not self.apply_changes():
                return
            overlay = area_settings.redirect_town_exit(
                Path(path).read_bytes(), Path(self.exe_path).read_bytes(), area, labels.index(picked)
            )
            self._placement_files.update(self._write_placement_files({path: overlay}))
            self._scene_memory_cache.clear()
            self.load_area(self.chunk, keep_camera=True, keep_view=None)
        except (OSError, ValueError) as exc:
            QMessageBox.information(self, _tr("Change exit destination"), str(exc))

    def _frame_arrival(self, area, arrival):
        """Fly the camera to where Tomba arrives (native spawn record `arrival`
        of resident area `area`), close enough to see his surroundings."""
        from game.objects import warps
        from pathlib import Path

        if self.chunk == self.linked_clone and area == self.chunk - 4:
            area = self.scene.area_index
        if area >= warps.AREAS or not self.exe_path:
            return
        rows = warps.spawns(Path(self.exe_path).read_bytes(), area)
        if not 0 <= arrival < len(rows):
            return
        from gui.level.scene.axes import view_point

        position = view_point(rows[arrival][1:4])
        room, part = warps.room_of(rows[arrival][4]), self.scene.arrival_part(arrival, position)
        view = room + 1 if room is not None else None if part is None else ('part', part)
        row = self.view_box.findData(view) if view is not None else 0
        if row >= 0 and row != self.view_box.currentIndex():
            self.view_box.setCurrentIndex(row)
            self._apply_view(frame=False)
        from game.simulation import entry_camera

        self._fly(position, entry_camera.shot(self.scene, arrival) if area == self.scene.area_index else None)
        self.summary.setText(_tr('Arrival {0}: {1}.').format(arrival, rows[arrival][5] or "area"))

    def _go_through(self, door, area, arrival):
        """Move to the other side of a passage, in the direction from Tomba's position in front of
        it.
        """
        from game.objects import warps
        from pathlib import Path

        rows = warps.spawns(Path(self.exe_path).read_bytes(), area) if self.exe_path else []
        here = np.array(door.game_position, dtype=float)
        ahead = here - np.array(rows[arrival][1:4], dtype=float) if arrival < len(rows) else np.zeros(3)
        ahead[1] = 0.0
        length = float(np.linalg.norm(ahead))
        if length:
            here += ahead / length * THROUGH
        from gui.level.scene.axes import view_point

        self._fly(view_point(here), self._shot_at(here))

    def _go_to_warp(self, destination=None):
        from game.levels import new_levels
        from game.objects import warps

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
                nearest = min(
                    (i for i in self.scene.instances if i.scene is None and i.area_part is not None),
                    key=lambda i: np.linalg.norm(np.array([i.x, i.y, i.z]) - target),
                    default=None,
                )
                if nearest is not None:
                    part = ('part', nearest.area_part)
            row = self.view_box.findData(part)
            self.view_box.setCurrentIndex(max(row, 0))
            self._apply_view(frame=False)
            if target is not None:
                self._fly(target, self._shot_at((target[2], -target[1], target[0])))
            return
        if kind == 'level':
            chunk = (
                number
                if number in self.new_levels
                else warps.destination_chunk(
                    number - FIRST_AREA_CHUNK, self.native_chunk, {key[0] for key in self.levels}
                )
            )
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
        purified = self.native_chunk in PURIFIED_CHUNKS
        for level in self.new_levels.values():
            if (
                level.area == number
                and (level.always or level.purified == purified)
                and (arrival in level.arrivals or level.chunk == self.chunk)
            ):
                chunk = level.chunk  # its own sections, or an entrance given to it
                if arrival in level.arrivals:
                    break
        if chunk is None:
            self.summary.setText(_tr('Destination area {0} is not available on this disc.').format(number))
            return
        if (
            chunk == self.chunk
            and self.scene is not None
            and not getattr(self, '_loading', False)
            and arrival >= 0
        ):
            # Same level: only move to the warp's destination, without loading.
            self._frame_arrival(number, arrival)
            return
        self._warp_arrival = (chunk, number, arrival)
        self.load_area(chunk, keep_view=None)

    def _show_details(self, index):
        instance = self._instance(index)
        paired = instance and (
            instance.linked_clone_exit
            or (instance.warp_destinations and instance.warp_destinations[0][0] == 'post')
        )
        self.redirect_button.setVisible(bool(paired or getattr(instance, "editable_town_exit", False)))
        self.redirect_button.setText(_tr('Edit two-way exit') if paired else _tr('Change exit destination…'))
        self.warp_button.setEnabled(
            bool(instance and instance.warp_destinations) and not getattr(self, "_loading", False)
        )
        self.events_button.setEnabled(
            instance is not None
            and bool(self.exe_path)
            and bool(self.scene and self.scene.overlay_path)
            and not getattr(self, '_loading', False)
        )
        self.npc_model_button.setEnabled(
            instance is not None
            and getattr(instance, 'native_scene_offset', None) is not None
            and bool(self.exe_path)
            and bool(self.scene and self.scene.overlay_path)
            and not getattr(self, '_loading', False)
        )
        self._update_area_scripts()
        self._print_selection(instance)
        self.door_options.fill(instance)
        self.machine_options.fill(instance)
        self.save_options.fill(instance)
        if instance is None:
            self.details.setText(_tr("Select an object in the view or in the list."))
            for box in self.boxes.values():
                box.setEnabled(False)
            self.model_box.setEnabled(False)
            return
        key = instance_key(instance)
        where = self.scene.binding_source.get(key) if key is not None else None
        told = {"code": _tr("found in the handler's code"), "corrected": _tr("corrected by hand")}.get(
            where
        )
        several = len(self.viewer.chosen())
        self.details.setText(
            (
                "<b>"
                + _tr("{0} objects selected").format(several)
                + "</b><br>"
                + _tr("Moving, copying, duplicating and deleting are for all of them. The rest is for this one:")
                + "<br>"
                if several > 1
                else ""
            )
            + instance.describe()
            + (_tr('<br><i>model {0}</i>').format(told) if told else "")
        )
        self._filling = True
        self.model_box.clear()
        if instance.role == "room":
            self.model_box.setEnabled(False)
        else:
            for label, source in self.scene.model_choices():
                self.model_box.addItem(label, source)
            # Searched by hand, because findData() does not compare Python tuples correctly.
            for row in range(self.model_box.count()):
                if self.model_box.itemData(row) == instance.source:
                    self.model_box.setCurrentIndex(row)
                    break
            self.model_box.setEnabled(not getattr(self, "_loading", False))
        self._fill_boxes(instance)
        for box in self.boxes.values():
            box.setEnabled(
                instance.movable and not instance.authored and not getattr(self, "_loading", False)
            )
        if instance.pickup is not None:
            self.boxes["Angle"].setEnabled(
                self.scene.can_rotate_pickup(instance.pickup) and not getattr(self, "_loading", False)
            )
            self.boxes["Angle"].setToolTip(
                _tr("Town chest rotation uses the game's 256 direction steps.")
                if self.scene.can_rotate_pickup(instance.pickup)
                else _tr("The game determines this pickup's rotation from collision.")
            )
            self.model_box.setEnabled(False)
        if getattr(instance, 'native_scene_offset', None) is not None:
            # Scene records store position only; rotation is the NPC's code.
            self.boxes['Angle'].setEnabled(False)
            self.boxes['Angle'].setToolTip(
                _tr("This NPC’s scene record only contains its position. Its rotation is set by "
                    "its native actions.")
            )
            self.model_box.setEnabled(False)
        made = instance.prop or instance.door or instance.tunnel or instance.machine
        if instance.placement is not None and made is None:
            ignored = _tr("The game's code for this object ignores this angle.")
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
        self._filling = False

    def _fill_boxes(self, instance):
        """The boxes show the game's own axes, as in its records and RAM, and not the viewer's."""
        for name, value in zip(("X", "Y", "Z"), instance.game_position):
            self.boxes[name].setValue(value)
        self.boxes["Angle"].setValue(instance.angle)
        prop = instance.prop
        for name in ("Turn X", "Turn Z", "Size"):
            self.selected_form.setRowVisible(self.boxes[name], prop is not None)
        two = (
            (instance.prop or instance.door or instance.tunnel or instance.machine) is None
            and instance.placement is not None
            and instance.pickup is None
        )
        if two:
            self.selected_form.setRowVisible(self.boxes["Turn Z"], True)
            self.boxes["Turn Z"].setValue(instance.placement.angle2)
        self.selected_form.labelForField(self.boxes["Angle"]).setText(
            _tr("Turn Y") if prop is not None or two else _tr("Angle")
        )
        if prop is not None:
            self.boxes["Turn X"].setValue(prop.turns[0])
            self.boxes["Turn Z"].setValue(prop.turns[2])
            self.boxes["Size"].setValue(prop.scale * 100)

    def _events_available(self):
        """Whether the Events window can be opened for an instance. Needed by the right-click Edit
        entry before a selection exists.
        """
        return (
            bool(self.exe_path)
            and bool(self.scene and self.scene.overlay_path)
            and not getattr(self, '_loading', False)
        )

    def _open_events(self):
        instance = self._instance(self.viewer.selected)
        if instance is None or not self.apply_changes():
            return
        from gui.level.events.event_editor import EventEditor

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
        from game.events import event_script

        scene = self.scene
        self.area_scripts_button.setEnabled(
            bool(self.exe_path)
            and bool(scene and getattr(scene, 'overlay_path', None))
            and getattr(scene, 'area_index', None) in event_script.CONVERSATION_COUNT
            and not getattr(self, '_loading', False)
        )

    def memory_rooms(self, chunk):
        """[Room] of a level: how much of the memory for added content is used."""
        from game.levels import level_files, level_memory

        path = self.overlay_for_area(chunk)
        if not path or not self.main_path:
            return []
        exe = Path(level_files.exe_for(self.main_path, path)).read_bytes()
        with open(self.idx_path, "rb") as idx:
            idx.seek(chunk * 0x800)
            head = idx.read(8)
        textures = max(int.from_bytes(head[4:], "little") - int.from_bytes(head[:4], "little"), 0)
        entry = {"kind": "sdat", "area": chunk, "size": 0, "address": 0, "key": None, "trail": None}
        budget = getattr(self.window(), "_geometry_growth_budget", None)
        # The Water Temple loads its sections one at a time, so this sum does not apply to it.
        free = None if budget is None or self._area_of(chunk) == 8 else budget(entry)
        return level_memory.program_rooms(
            exe, Path(path).read_bytes(), self._area_of(chunk)
        ) + level_memory.file_rooms(free, textures)

    def show_memory(self):
        """The fullest kind of memory of the level, on the button over the view."""
        from gui.dialogs.level_memory import amount

        try:
            rooms = self.memory_rooms(self.chunk)
        except (OSError, ValueError, IndexError):
            rooms = []
        self.memory_button.setVisible(bool(rooms))
        if rooms:
            fullest = max(rooms, key=lambda room: room.share)
            self.memory_button.setText(_tr("Memory: {0}%").format(round(fullest.share * 100)))
            self.memory_button.setToolTip("\n".join(f"{_tr(r.label)}: {amount(r)}" for r in rooms))

    def _open_memory(self):
        from gui.dialogs.level_memory import MemoryDialog

        if self.apply_changes():
            MemoryDialog(self).exec()
            self.show_memory()

    def _open_area_scripts(self):
        """The Event Editor on the area script actor."""
        if self.scene is None or not self.apply_changes():
            return
        from game.events import event_script
        from gui.level.events.event_editor import EventEditor

        self._close_events()
        area = SimpleNamespace(
            label=_tr('Area scripts - AREA_{0:02X}').format(self.chunk),
            placement=None,
            pickup=None,
            index=-1,
            scene=None,
            angle=0.0,
        )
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
        # Reopening the files keeps the old scene on screen while no level is chosen yet.
        if self.scene is not None and self.chunk is not None and not getattr(self, "_loading", False):
            self.show_memory()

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
        self.viewer.group_begin()
        try:
            if instance.pickup is not None:
                requested = tuple(self.boxes[n].value() for n in ("X", "Y", "Z"))
                previous = tuple(round(v) for v in instance.game_position)
                changed = {at for at, (old, new) in enumerate(zip(previous, requested)) if old != new}
                if changed:
                    # A height edit must not choose another collision lane.
                    # Rotation-only edits likewise leave the position alone.
                    axis = "vertical" if changed == {1} else "horizontal" if 1 not in changed else "free"
                    point = view_point(requested)
                    self.scene.move_pickup(instance, point, axis=axis)
                if self.scene.can_rotate_pickup(instance.pickup):
                    self.scene.rotate_pickup(instance, self.boxes["Angle"].value())
            else:
                instance.game_position = tuple(self.boxes[n].value() for n in ("X", "Y", "Z"))
                instance.angle = self.boxes["Angle"].value()
                if instance.prop is not None:
                    instance.prop = instance.prop._replace(
                        turns=tuple(self.boxes[n].value() for n in ("Turn X", "Angle", "Turn Z")),
                        scale=self.boxes["Size"].value() / 100,
                    )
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
        self.viewer.group_end()
        self._filling = True
        try:
            self._fill_boxes(instance)
            self._fill_chosen_rows()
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
        made = next(
            (kind for kind in ('prop', 'door', 'tunnel') if getattr(instance, kind) is not None), None
        )
        if made and source is None:
            return
        self.undo.remember()
        if instance.door is not None:
            from gui.level.placing.door_editor import restyled

            instance.door = restyled(self.scene, instance.door, source)
            instance.angle = instance.door.turn
            instance.offsets = (door_offset(instance.door),)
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
        # The scene's arrays are stored instance by instance, so a different model moves everything
        # after it. The whole scene is rebuilt.
        self._rebuild()

    def _rebuild(self, frame=False):
        """Rebuild the scene around a change, leaving the camera, the
        selection and the hidden rows where the user had them."""
        self.scene.__dict__.pop("_built_model", None)
        selected, also = self.viewer.selected, list(self.viewer.also)
        unchecked = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if (
                item is not None
                and item.data(Qt.ItemDataRole.CheckStateRole) is not None
                and item.checkState() != Qt.CheckState.Checked
            ):
                unchecked.add(item.data(ROLE))
        self._keep_view = self.view_box.currentData()
        self.viewer.load_scene(self.scene, frame=frame)
        self._populate()
        self._filling = True
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item.data(ROLE) in unchecked and item.data(Qt.ItemDataRole.CheckStateRole) is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        self._filling = False
        self._apply_view(frame=False)
        if selected is not None:
            self.viewer.select(selected, also)

    # --- saving -------------------------------------------------------

    def _catalog(self):
        from game.objects import pickup_edit

        return pickup_edit.reward_catalog(self.exe_path, self.scene.overlay_path, self.scene.area_index)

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

    def working_files(self):
        """{path: bytes} of the files this level's objects are in."""
        from game.levels import level_files

        paths = [level_files.main_of(self.exe_path), self.scene.overlay_path]
        return {path: Path(path).read_bytes() for path in paths if path and os.path.isfile(path)}

    def write_files(self, files):
        self._placement_files.update(self._write_placement_files(files))

    def reload_files(self):
        """Read the level again after its files changed, in the room it shows."""
        self._scene_memory_cache.clear()
        self.load_area(self.chunk, keep_camera=True, keep_view=self.view_box.currentData())
