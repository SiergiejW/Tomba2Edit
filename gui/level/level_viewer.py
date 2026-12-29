"""The level, drawn: background, room, and everything standing in it.

Built on formats/models/smst_viewer.py rather than beside it. That view
already draws a pile of textured PSX polygons grouped by palette, with
the four blend modes done properly and the animated palettes and UVs
wired in - and a level is the same polygons, so the only things that
differ are what a "group" is (an instance, not a model's part), where
the vertices end up (each instance carries a transform), and the three
things a level has that a model does not:

    the background  the area's BGMP, drawn as a picture behind
                    everything, cycling its palettes if they cycle
    the markers     where an object stands whose model we don't know
    picking         click an instance to select it, again for its part

See gui/level/level_scene.py for how the scene is put together, and
game/placement.py for where the objects' positions come from.
"""
import ctypes
import math
import time

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction, QActionGroup, QColor, QIcon, QPainter, QMatrix4x4, QVector2D, QVector3D, QVector4D)
from PyQt6.QtOpenGL import (
    QOpenGLBuffer, QOpenGLShader,
    QOpenGLVertexArrayObject,
)
from PyQt6.QtWidgets import (QFileDialog, QGraphicsOpacityEffect, QLabel,
                             QMenu, QMessageBox, QStyle, QToolBar)

from game import game_build, depth_cue, save_points, walks
from formats.audio import transport_icons
from formats.models import gltf_export
from gui.widgets.camera_controls import (
    CONTROLS_HINT, GLIDE_FRAMES, LEVEL_HEADING, LEVEL_PITCH, navigating, scene_of,
)
from formats.models.smst_viewer import SMSTViewer, WEIGHTS
from gui import gl_profile, gl_draw
from gui import theme
from gui.widgets import collision_overlay, export_dialog, polygon_pick
from gui.level.view_tags import TagOverlay
from dataclasses import replace
from gui.widgets.collision_options import CollisionOptions, add_menu_button
from gui.level.map_symbols import Symbol, symbol_size
from gui.i18n import tr as _tr
from gui.i18n import N_

# World units per GL unit. A room is thousands of units across, so it
# gets the level scale formats/collision/scld_render.py uses rather than the
# SMST viewer's character-sized one.
UNIT_SCALE = 1000.0

# The selected instance's box, and the marker an unbound object gets.
SELECTION_WIDTH = 2.0

# A selection box is drawn in its instance's colour - the dot in the list,
# the marker in the view (level_scene.instance_color) - and the box round one
# part of it in white.
#
# An object with geometry is outlined instead, like an Unreal selection: its
# silhouette is masked into the stencil buffer, then redrawn in the class
# colour shifted OUTLINE_WIDTH pixels each way, outside the mask only.
OUTLINE_WIDTH = 2.0
OUTLINE_STEPS = 16
PART_COLOR = (1.0, 1.0, 1.0)
# The object's own ring while one of its parts is picked.
PARENT_OUTLINE = (0.55, 0.55, 0.55)
PART_PAD = 6.0
# Half the width a stretched sprite quad gets when its corners meet in a
# line - kind 0x14's other branch writes them 4 either side.
ROPE_HALF_WIDTH = 4.0
# The hourglass drawn on anything gated or timed, in pixels - GL triangles,
# not a QPainter, which left its own state behind. Set inside the thing it
# marks rather than off its corner: BADGE_REACH of the way from the middle
# of it towards the top right.
BADGE_WIDTH, BADGE_HEIGHT = 6.0, 8.0
BADGE_REACH = 0.4
BADGE_COLOR = (1.0, 0.84, 0.0)
BADGE_OUTLINE = (0.0, 0.0, 0.0)
# The resident handler of the winged save-point sign (writes the save spot, unlocks the warp destination).


def hourglass(x, y):
    """(triangle points, outline segment points) for a badge whose top left
    is at pixel (x, y), y counted up from the bottom."""
    w, h = BADGE_WIDTH, BADGE_HEIGHT
    top = [(x, y), (x + w, y), (x + w / 2, y - h / 2)]
    bottom = [(x + w / 2, y - h / 2), (x + w, y - h), (x, y - h)]
    edges = [p for tri in (top, bottom)
             for a, b in zip(tri, tri[1:] + tri[:1]) for p in (a, b)]
    return top + bottom, edges
# F frames the selection no closer than this, world units.
FRAME_MIN_RADIUS = 150.0

# What export groups each kind under.
EXPORT_GROUPS = {
    "object": N_("Objects"), "character": N_("Characters"), "chest": N_("Chests"),
    "item": N_("Items"), "prop": N_("Spawned props"), "scenery": N_("Scenery"),
    "area": N_("Area"),
}

# A whole character is one file's many groups; the asset pack is props.
CHARACTER_PARTS = 8
ASSET_PACK = 12
# Slot 12 on every build but the demos (game/game_build.py).
_BUILD = game_build.Addresses(globals(), slots=("ASSET_PACK",))


def selection_kind(instance):
    """What an instance is, for its colour and its export group."""
    if instance.role == "room":
        return "area"
    if instance.role == "pickup":
        pickup = instance.pickup
        return "chest" if pickup is not None and pickup.chest else "item"
    if instance.drawn_as_sprite:
        return "item"
    files = {f for f, _g in instance.sources}
    if (len(instance.sources) >= CHARACTER_PARTS and len(files) == 1
            and ASSET_PACK not in files):
        return "character"
    if getattr(instance, "scene", None) is not None:
        return "room"
    if instance.role == "scenery":
        return "scenery"
    return "object" if instance.role == "object" else "prop"
MARKER_WIDTH = 2.0
# View units (1000 game units): how far behind code-drawn polygons a real object may be and still win the click.
DRAWN_PICK_SLACK = 0.6

# How near a click has to land, in pixels, to pick an object that has no
# geometry to hit - a marker is a few lines and a ray rarely meets one.
MARKER_PICK_PIXELS = 18.0
MARKER_SURFACE_SLACK = 0.35        # world units (game units / 1000)

# The vertical field of view every view here draws with. Kept here as
# well as in paintGL's matrix because the background has to be hung at
# the same angles the geometry is seen through.
FIELD_OF_VIEW = 45.0

# How many degrees of looking up and down the background's full height
# covers: the horizon sits in the middle of it, with as much sky above as
# ground below. It is also how big the picture reads - the 45-degree field
# of view above shows this fraction of it - so MORE degrees puts less of
# the picture on screen and bigger texels on it. Given for a strip
# BACKGROUND_ROWS tall; a shorter one covers proportionally less, so every
# area's texels come out the same size.
BACKGROUND_PITCH_SPAN = 145.0
BACKGROUND_ROWS = 1152


def clamped_background_pitch(camera_pitch, vertical_span,
                             field_of_view=FIELD_OF_VIEW):
    """Stop a BGMP at its top/bottom without stretching its edge texel.

    The background may scroll only while a full viewport still fits inside
    the picture. Beyond that point the level camera can continue looking,
    but the picture holds on its last complete window just as a bounded
    backdrop does.
    """
    limit = max(vertical_span / 2.0 - field_of_view / 2.0, 0.0)
    return max(-limit, min(limit, float(camera_pitch)))

def controls_text():
    *rows, last = _tr(CONTROLS_HINT).split("\n")
    return "\n".join((_tr("Left-click: select | click it again: the part under the cursor | F: frame it"),
                      *rows, _tr("Num 0-9: change the view") + " | " + last))


class LevelViewer(SMSTViewer):
    """One area on screen, and what is picked out of it."""

    shared_palettes = True
    IDS_BY_VIEW = True          # whether the Num views turn the collider IDs on and off

    # The index of the selected instance, or None.
    selection_changed = pyqtSignal(object)
    warp_requested = pyqtSignal(object)
    edit_requested = pyqtSignal(object)         # right-click Edit: the instance index
    # An instance that has just been moved, so the panel's position boxes
    # can follow it.
    instance_moved = pyqtSignal(object)
    # (instance, part) when a part of the selection is picked, part None
    # when it goes back to the whole.
    part_changed = pyqtSignal(object, object)
    face_changed = pyqtSignal(object)           # the selected triangle or quad, or None
    pickup_dropped = pyqtSignal(str, object)
    duplicate_requested = pyqtSignal(int, object)      # (instance index, drop point)
    copy_requested = pyqtSignal(int)
    paste_requested = pyqtSignal(object)               # (drop point)
    delete_requested = pyqtSignal(int)
    geometry_requested = pyqtSignal(object)            # (point)
    collision_edit_requested = pyqtSignal()
    # Around a drag, so the panel's undo takes one step per drag.
    edit_starting = pyqtSignal()
    edit_cancelled = pyqtSignal()
    edit_failed = pyqtSignal(str)
    # True for Edit mode, False for Simulation.
    mode_changed = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene = None
        self.opening = (0, False)       # arrival, whether to go right up to it: see open_level
        self._wire_rooms = set()
        self._area_clear, self._sky_anchors = None, ()
        from gui.level.translation_gizmo import TranslationGizmo
        self.translation_gizmo = TranslationGizmo(self)
        self.selected = None
        self._moving = None
        self._context_press = None
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        # An SMST is laid out on a grid because nothing says where its
        # parts go; a level says exactly where everything goes.
        self.spread = False
        self.spread_action.setVisible(False)
        self.export_action.setText(_tr("Export level as 3D model…"))
        self.gif_action.setText(_tr("Save level view as GIF…"))
        for action in self.toolbar.actions():
            if action.text() == _tr("Frame Model"):
                action.setText(_tr("Frame Level"))
                self.frame_action = action
        self.controls_label.setText(controls_text())

        # What a load is doing, and what an edit just did.
        from gui.level.status_stack import StatusStack
        self.status = StatusStack(self)
        from gui.widgets.busy_ring import BusyRing
        self.busy_ring = BusyRing(self)

        # Simulation: the area as the game runs it. Edit: a fast load - no actor
        # code run, nothing recorded - and the only mode that takes new pickups.
        self.edit_mode = False
        self.mode_bar = QToolBar(self)
        self.mode_bar.setObjectName("viewerToolbar")
        self.mode_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        modes = QActionGroup(self)
        modes.setExclusive(True)
        self.preview_action = QAction(_tr("Simulation mode"), self)
        self.preview_action.setToolTip(
            _tr("The area as the game runs it: every actor's code run, effects "
            "and idle poses recorded. Slow to load; nothing can be added."))
        self.edit_action = QAction(_tr("Edit mode"), self)
        self.edit_action.setToolTip(
            _tr("Edit everything in the level: move, change and duplicate objects, and add "
            "items, NPCs, enemies, signposts and warps from the palette. Geometry, music "
            "and weather are under Level settings."))
        self.test_action = QAction(_tr("Test run"), self)
        self.test_action.setIcon(transport_icons.icon("step_forward", QColor("#ffffff")))
        for action in (self.edit_action, self.test_action, self.preview_action):
            self.mode_bar.addAction(action)
        for action in (self.edit_action, self.preview_action):
            action.setCheckable(True)
            modes.addAction(action)
            self.mode_bar.widgetForAction(action).setProperty("mode", True)     # gui/theme.py: brighter when on
        self.mode_bar.setIconSize(QSize(12, 12))        # no taller than the text: all three line up
        self.edit_action.setChecked(True)
        self.mode_bar.widgetForAction(self.test_action).setProperty("run", True)       # gui/theme.py: green
        self.mode_bar.widgetForAction(self.test_action).setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        from gui.level.view_layout import ViewLayout
        self.info_action = QAction(_tr("Info and controls"), self, checkable=True)
        self.info_action.setToolTip(_tr("Object counts, camera position and the mouse controls along the bottom of the view."))
        self.views = ViewLayout(self)
        self.test_action.setEnabled(False)
        self.edit_mode = True
        self.edit_action.toggled.connect(self._set_edit_mode)
        # Below the main toolbar row (index 0 in the base viewer's layout).
        self.layout().insertWidget(self.layout().indexOf(self.toolbar) + 1,
                                   self.mode_bar)
        # The Camera menu is under View - see gui/main_window/edit_menu.py.
        self.toolbar.removeAction(self.camera_action)
        # Every toolbar button lives in the View menu now; the level tab's own top row
        # (gui/level/level_panel.py) takes the mode bar.
        self.toolbar.hide()

        self.gif_action.setToolTip(
            _tr("Record the selected row alone, framed, over one loop of whatever "
            "moves it - a recorded effect, a sprite, palettes, UV strips, "
            "texture cells - as an animated GIF. With nothing selected, the "
            "whole view."))
        self.show_markers = True
        self.marker_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogInfoView),
            _tr("Symbols"), self)
        self.marker_action.setCheckable(True)
        self.marker_action.setChecked(True)
        self.marker_action.setToolTip(
            _tr("Everything drawn over the level that is not the level: warp doors and their destinations, "
            "timed (hourglass), signpost (!) and save-point badges, markers for the objects whose model "
            "isn't known, and the lines the actors' own code draws (ropes, chains, fishing lines). "
            "One switch for all of them."))
        self.marker_action.toggled.connect(self._toggle_markers)
        self.toolbar.insertAction(self.export_action, self.marker_action)

        self.show_background = True
        self.background_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DesktopIcon),
            _tr("Background"), self)
        self.background_action.setCheckable(True)
        self.background_action.setChecked(True)
        self.background_action.setToolTip(
            _tr("Draw the area's BGMP behind the room.\n\n"
            "It is a tall strip rather than geometry, hung round the "
            "camera: look up and you see the top of it, level and you get "
            "the horizon in the middle, down and you get the ground. It "
            "repeats sideways as you turn, and keeps its own proportions "
            "rather than being stretched to the window."))
        self.background_action.toggled.connect(self._toggle_background)
        self.toolbar.insertAction(self.marker_action, self.background_action)

        from icons.icons import icon_DRWB
        self.drawmap_action = QAction(QIcon(icon_DRWB), "DRWA / DRWB", self)
        self.drawmap_action.setCheckable(True)
        self.drawmap_action.setEnabled(False)
        self.drawmap_action.setToolTip(_tr(
            "Simulate game visibility using the camera and drawmap cells. "
            "The camera pivot stands in for Tomba. Applies to level geometry only."))
        self.drawmap_action.toggled.connect(self._configure_drawmap)
        self.toolbar.insertAction(self.background_action, self.drawmap_action)
        self.colours_action = QAction(_tr("Vertex Colors"), self, checkable=True, checked=True)
        self.wireframe_action = QAction(_tr("Wireframe"), self, checkable=True)
        for action in (self.texture_mode_action, self.colours_action, self.wireframe_action):
            action.toggled.connect(lambda _on: self.views.follow_ticks())
        self._drawmap = None
        self._drawmap_buffer = QOpenGLBuffer()
        self._drawmap_bound = False

        self.sprite_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
            _tr("Pickups"), self)
        self.sprite_action.setCheckable(True)
        self.sprite_action.setChecked(True)
        self.sprite_action.setToolTip(
            _tr("Draw the crystals and apples. Fire, glare, steam and other "
            "sprite effects remain visible when this is off.\n\n"
            "They are sprites out of the bank every area shares rather "
            "than models, animated and recoloured per reward the way the "
            "game does it - see gui/level/pickup_sprites.py. Chests are "
            "models and are drawn with the rest of the level."))
        self.sprite_action.toggled.connect(self._toggle_sprites)
        self.toolbar.insertAction(self.background_action, self.sprite_action)

        self.show_badges = True
        self.badge_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload),
            _tr("Timed", "viewport toggle"), self)
        self.badge_action.setCheckable(True)
        self.badge_action.setChecked(True)
        self.badge_action.setToolTip(
            _tr("Mark everything gated or timed with an hourglass - what only "
            "stands once an event is done, or only in one phase of a scene."))
        self.badge_action.toggled.connect(self._toggle_badges)
        self.toolbar.insertAction(self.sprite_action, self.badge_action)

        # View > Show and Edit > Select Triangles and Quads - see gui/main_window/edit_menu.py.
        self.show_weather = True
        self.haze_scale = depth_cue.PREVIEW_SCALE
        self.weather_opacity = 0.70
        self.particle_scale = 0.50
        self.show_collider_ids = False
        self.face_mode = True
        self.selected_face = None

        self.show_collision = True
        self.collision_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveNetIcon),
            _tr("Show collision"), self)
        self.collision_action.setCheckable(True)
        self.collision_action.setChecked(True)
        self.collision_action.setToolTip(
            _tr("Draw the area's collision as lines. Click a line for what the record is."))
        self.collision_action.toggled.connect(self._toggle_collision)
        self.toolbar.insertAction(self.sprite_action, self.collision_action)
        self.collision_options = CollisionOptions.shared()
        self.collision_options.changed.connect(self._collision_style_changed)
        collision_menu = self.collision_options.menu(self)
        self.collision_edit_action = QAction(_tr("Edit collision…"), self)
        self.collision_edit_action.triggered.connect(lambda: self.collision_edit_requested.emit())
        self.collider_ids_action = QAction(_tr("Collider IDs"), self, checkable=True)
        self.collider_ids_action.setToolTip(_tr("Write on every surface the number of its path and what it is"))
        self.collider_ids_action.toggled.connect(self.set_collider_ids)
        self.collider_ids_action.triggered.connect(lambda on: on and self.collision_action.setChecked(True))
        self.collider_ids_action.setChecked(True)               # as in every Num 5 view
        self.collision_action.setIconVisibleInMenu(False)       # it would hide the tick
        collision_menu.insertActions(collision_menu.actions()[0], (
            self.collision_action, self.collider_ids_action, self.collision_edit_action))
        self.collision_menu_action = add_menu_button(
            self.toolbar, collision_menu, self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
            before=self.sprite_action, text=N_("Collision"))

        self.show_lines = True
        self.lines_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight),
            _tr("Lines", "viewport toggle"), self)
        self.lines_action.setCheckable(True)
        self.lines_action.setChecked(True)
        self.lines_action.setToolTip(
            _tr("Draw the lines the actors' own code draws - ropes, chains, "
            "fishing lines.\n\nNo model holds them: they are read back out "
            "of the primitives each actor's draw routine puts out when it is "
            "run - see game/actor_sim.py."))
        self.lines_action.toggled.connect(self._toggle_lines)
        self.toolbar.insertAction(self.collision_action, self.lines_action)

        self.toolbar.removeAction(self.orbit_action)
        self.orbit_action.setToolTip(
            _tr("Middle-drag circles the selected object instead of whatever is "
            "in the middle of the view. Off, orbiting works as usual even "
            "with something still selected."))
        self.orbit_action.setChecked(True)      # always on: no button for it
        # The badges and lines follow the one Symbols button; their own buttons are gone.
        self.toolbar.removeAction(self.orbit_view_action)     # a level is flown through
        self.camera_controls.orbit_view = False
        self.toolbar.removeAction(self.badge_action)
        self.toolbar.removeAction(self.lines_action)
        self.camera_controls.orbit_target = self._orbit_target

        # Line overlays, both built on the CPU and uploaded from paintGL
        # for the same reason everything else here is: an area can be
        # picked before Qt has given this widget a context.
        self.marker_vao = QOpenGLVertexArrayObject()
        self.marker_vbo = QOpenGLBuffer()
        self.marker_cbo = QOpenGLBuffer()
        self.marker_count = 0
        self._badge_cache = None            # [(instance index, box corners)]
        self._warps = []
        self.badge_vao = QOpenGLVertexArrayObject()
        self.badge_vbo = QOpenGLBuffer()
        self.badge_cbo = QOpenGLBuffer()
        self._marker_arrays = None
        self.selection_vao = QOpenGLVertexArrayObject()
        self.selection_vbo = QOpenGLBuffer()
        self.selection_cbo = QOpenGLBuffer()
        self.selection_count = 0
        self._selection_arrays = None
        self.collision = collision_overlay.Overlay()
        # What the panel's Show box is on: None the area, a scene number one
        # room, "all" both. Collision and the background follow it.
        self.view = None
        self.part = None                # the part of the area shown, of scene.area_parts
        self.code_line_vao = QOpenGLVertexArrayObject()
        self.code_line_vbo = QOpenGLBuffer()
        self.code_line_cbo = QOpenGLBuffer()
        self.code_line_count = 0
        self._code_line_arrays = None
        # The semi-transparent ones, added to what is behind them.
        self.code_blend_vao = QOpenGLVertexArrayObject()
        self.code_blend_vbo = QOpenGLBuffer()
        self.code_blend_cbo = QOpenGLBuffer()
        self.code_blend_count = 0
        self._code_blend_arrays = None

        # The background: its own tiny program, since it is an ordinary
        # RGB picture rather than the index-and-palette pair everything
        # else in this view samples.
        self.background_program = None
        self.background_vao = QOpenGLVertexArrayObject()
        self.background_vbo = QOpenGLBuffer()
        self.background_texture = None

        # The pickups drawn as billboards - see gui/level/pickup_sprites.py.
        self.show_sprites = True
        self.show_pickups = True
        self.sprite_vao = QOpenGLVertexArrayObject()
        self.sprite_vbo = QOpenGLBuffer()      # centres
        self.sprite_obo = QOpenGLBuffer()      # corner offsets
        self.sprite_ubo = QOpenGLBuffer()      # texture coordinates
        self.sprite_texture = None
        self.sprite_count = 0
        self._sprite_ranges = []
        self._sprite_atlas = None       # RGBA array, None for none
        self._sprite_atlas_dirty = False
        self._sprite_quads = []         # see set_sprites()
        self._flips = []                # see load_scene()
        self._flip_rows = []            # (head, frames, every one of them)
        self._walkers = {}              # row that goes about: where it was recorded, see _sync_walks()
        self._walk_kept, self._walk_now = {}, {}
        self._walk_in_place = False     # while one is recorded as a GIF
        self._sprite_tick = 0
        self._sprite_dirty = False
        self._background_image = None       # (h, w, 3) uint8, or None
        self._background_dirty = False

        # Picking, and dragging what was picked.
        self._pick_vertices = None
        self._pick_faces = None
        self._face_instance = None
        self._room_rows = None
        self._drawn_rows = None
        self._drag = None
        self._last_face = None
        self.selected_part = None

    # --- loading ------------------------------------------------------

    def load_scene(self, scene, frame=True, prepared=None):
        """Show a gui.level.level_scene.LevelScene.

        `frame` puts the camera back over the whole level. Off when the
        scene is being rebuilt around a change the user has just made -
        binding an object to a different model rebuilds every array, but
        it is still the same level and they are still looking at the
        part of it they were looking at."""
        self._moving = None
        self._context_press = None
        self.unsetCursor()
        self.scene = scene
        from game import sky_gradient
        self._area_clear, self._sky_anchors = sky_gradient.backdrop_data(scene)
        # Each recorded effect's frame instances, in order - one shows a tick.
        self._flips = [i.flip_frames for i in scene.instances
                       if getattr(i, "flip_frames", ())]
        self._walkers = {i.index: (i.x, i.y, i.z, i.angle) for i in scene.instances
                         if getattr(i, "walk", None) is not None}
        self._stood = {i.index: (i.x, i.y, i.z, i.angle) for i in scene.instances}
        self._walk_kept, self.carries = {}, {}
        self._flip_rows = [(f[0], f, frozenset(f)) for f in self._flips]
        # Whether any code-drawn line is a frame of a recorded clip: then the
        # lines are rebuilt as the clock steps (A08's ripple rings).
        self._line_flips = any(getattr(line, "period", None)
                               for line in getattr(scene, "lines", None) or ())
        self.selected = None
        self.hidden_groups = set()
        self.highlighted_group = None
        self.pose = None
        self.pose_pivots = None
        self.model_data = scene.build() if scene is not None else None
        self._wire_rooms = {i.index for i in self.instances if i.role == "room"
                            or "EnvironmentActor" in (getattr(i, "label", "") or "")}
        from gui.level.drawmap_preview import REACH
        area = getattr(scene, 'area_index', None)
        self.drawmap_action.setEnabled(
            area is not None and 0 <= area < len(REACH) and bool(REACH[area])
            and any(room.get('entries') for _,room in getattr(scene, 'rooms', ())))
        self._configure_drawmap()
        self._badge_cache = None
        self._warp_depth_key = None
        self._face_instance = None
        self._room_rows = None
        # A drag in progress refers to the instance list being replaced,
        # so it cannot survive the reload - dragging on into the new
        # scene indexes a list that may be shorter.
        self._drag = None
        self.selected_part = None
        if prepared is None:
            self.prepare_buffers()
        else:
            self.clear_clut_animations()
            self.uv_offsets = {}
            self._invalidate_pick_cache()
            (self._arrays, self.draw_ranges, self._clut_arrays,
             self._clut_transparency) = prepared
            self._cluts_dirty = set(self._clut_arrays)
            self._geometry_dirty = True
        self.rebuild_markers()
        self.rebuild_code_lines()
        self._rebuild_collision()
        self._build_selection()
        if frame:
            self.open_level()
        self.update()

    def _configure_drawmap(self):
        self._drawmap = None
        if self.drawmap_action.isEnabled() and self.drawmap_action.isChecked():
            from gui.level.drawmap_preview import DrawmapPreview
            self._drawmap = DrawmapPreview(self.scene, self.model_data)
        self._warp_depth_key = None
        self.update()

    def _sync_gl(self):
        super()._sync_gl()
        if not self.vao.isCreated():
            return
        preview = None if self.views.ortho else self._drawmap
        if preview is None or isinstance(self.view, int) or not preview.grids:
            if self._drawmap_bound:
                self.vao.bind()
                GL.glDisableVertexAttribArray(5)
                GL.glVertexAttrib1f(5, 0.)
                self.vao.release()
                self._drawmap_bound = False
            return
        if not preview.update(self.camera_controls) and self._drawmap_bound:
            return
        self.vao.bind()
        buffer = self._drawmap_buffer
        if not buffer.isCreated():
            buffer.create()
            buffer.setUsagePattern(QOpenGLBuffer.UsagePattern.DynamicDraw)
        buffer.bind()
        buffer.allocate(preview.vertices.tobytes(), preview.vertices.nbytes)
        GL.glEnableVertexAttribArray(5)
        GL.glVertexAttribPointer(5, 1, GL.GL_UNSIGNED_BYTE, False, 0, None)
        buffer.release()
        self.vao.release()
        self._drawmap_bound = True

    def set_background(self, image):
        """The picture to draw behind the room, as an (h, w, 3) uint8
        array, or None for none. Drawn as it is: AREA_0A's black above and
        below its trees is the art fading out, not a gap to fill."""
        if image is not None and self.palette_filter is not None:
            # Time stopped: the sky greys like everything else (the same luminance the palettes get).
            image = np.asarray(image)
            luma = ((77 * (image[..., 0] >> 3).astype(int) + 150 * (image[..., 1] >> 3).astype(int)
                     + 29 * (image[..., 2] >> 3).astype(int)) >> 8).astype(np.uint8) << 3
            image = np.dstack([luma, luma, luma]).astype(np.uint8)
        self._background_image = image
        self._background_dirty = True
        self.update()

    def set_sprites(self, atlas, quads):
        """Hang a set of billboards in the level.

        `atlas` is one RGBA array holding every frame, `quads` a list of
        (x, y, z, [Placed per tick-step], ticks per step, loops) in world
        units - what gui/level/pickup_sprites.py builds."""
        self._sprite_atlas = atlas
        self._sprite_atlas_dirty = True
        self._sprite_quads = list(quads)
        self._sprite_tick = 0
        self._sprite_dirty = True
        self.update()

    def advance_sprites(self, ticks=1):
        """Move every pickup's animation on, and redraw if any of them
        actually changed frame."""
        if not (self._sprite_quads or self._flips):
            return
        self._sprite_tick += ticks
        self._sprite_dirty = True
        if getattr(self, "_line_flips", False):
            self.rebuild_code_lines()
        self.update()

    @property
    def animating(self):
        """Whether anything wants the tick timer: a sprite with several
        steps, or a recorded effect."""
        return bool(self._flips) or any(len(q.steps) > 1 for q in self._sprite_quads)

    def _flip_hidden(self):
        """Every recorded effect's frames but the one showing this tick - all
        of them where its first frame's row is hidden."""
        out = set()
        for head, frames, every in self._flip_rows:
            now = frames[self._sprite_tick % len(frames)]
            if len(every) > 1 or head in self.hidden_groups:
                out |= every if head in self.hidden_groups else every - {now}
        return out

    def _sync_walks(self):
        """`carries` for this tick: every walker's shown pose, and where its pieces are."""
        from gui.level.level_scene import game_state
        shown, self._walk_now = {}, {}
        tick = self._sprite_tick
        for index, home in self._walkers.items():
            i = self.instances[index]
            if (i.assembly is not i.walk.assembly or (i.x, i.y, i.z, i.angle) != home
                    or len(i.flip_frames) != len(i.walk)):
                continue                # an event has hold of it
            at = self.instances[i.flip_frames[tick % len(i.walk)]]
            state = (tick, self._walk_in_place)
            kept = self._walk_kept.get(index)
            if kept is None or kept[0] != state:
                rows = i.walk.carry(tick, *at.assembly._move(game_state(at)), UNIT_SCALE)
                if self._walk_in_place:
                    rows = walks.in_place(rows)
                ends = np.maximum.accumulate([sum(span) if span else 0 for span in at.spans])
                kept = self._walk_kept[index] = (
                    state, rows, (ends.astype(np.float32), rows[:-1].astype(np.float32)))
            self._walk_now[index] = kept[1]
            shown[at.index] = kept[2]
        self.carries = shown

    def _walked(self, points, index):
        """GL points of row `index`, or of what it rides, where they are this tick."""
        points = np.asarray(points, dtype=np.float64)
        if not self._walkers or not 0 <= index < len(self.instances):
            return points
        follow = getattr(self.instances[index], "follow", None)
        index = follow[0] if follow else index
        if index not in self._walkers:
            return points
        self._sync_walks()
        rows = self._walk_now.get(index)
        return points if rows is None else walks.carried(points, rows[-1])

    def _walked_vertices(self):
        """The ray test's vertices, every walker's where it is this tick."""
        self._sync_walks()
        if not self.carries:
            return self._pick_vertices
        out = self._pick_vertices.copy()
        for index, rows in self._walk_now.items():
            for span, row in zip(self._frame_shown(self.instances[index]).spans, rows):
                if span:
                    part = slice(span[0], span[0] + span[1])
                    out[part] = walks.carried(out[part], row)
        return out

    def _draw_pass(self, transparent, blend=None):
        self._sync_walks()
        if self.views.wire:
            # Wire only the level. Models and sprites retain the usual PSX passes.
            rooms = self._wire_rooms
            hidden = self.hidden_groups
            self.hidden_groups = hidden | rooms | self._flip_hidden()
            try:
                super()._draw_pass(transparent, blend)
            finally:
                self.hidden_groups = hidden
            if not transparent:
                self._wire_level(rooms - hidden)
            return
        if not self._flips:
            return super()._draw_pass(transparent, blend)
        kept = self.hidden_groups
        self.hidden_groups = kept | self._flip_hidden()
        try:
            super()._draw_pass(transparent, blend)
        finally:
            self.hidden_groups = kept

    def _wire_level(self, rooms):
        program = self.shader_program
        program.setUniformValue("useTextures", False)
        program.setUniformValue("useFlat", True)
        program.setUniformValue("flatColor", QVector3D(.57, .81, .94))
        program.setUniformValue("alpha", 1.)
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
        GL.glDepthMask(GL.GL_FALSE)
        try:
            for group, _, offset, count, *_ in self.draw_ranges:
                if group in rooms:
                    gl_draw.draw_elements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT,
                                          ctypes.c_void_p(offset))
        finally:
            GL.glDepthMask(GL.GL_TRUE)
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
            program.setUniformValue("useFlat", False)
            program.setUniformValue("useTextures", self.texture_mode_enabled and bool(self.vram_raw_bytes))

    def uv_offset_for(self, group_index, clut):
        """A UV animation moves the room's own faces and nothing else.

        The frames it steps through are a run of cells on one texture page
        (formats/animation/uv_anim.py); a level draws other things on that page with
        the same palette - the Water Temple's captured falls, which already
        carry the frames they were recorded in - and shifting those too
        would move them twice."""
        rows = self.instances
        if group_index < len(rows) and getattr(rows[group_index], "role", None) != "room":
            return (0.0, 0.0)
        return self.uv_offsets.get(clut, (0.0, 0.0))

    def _toggle_sprites(self, checked):
        self.show_pickups = checked
        self._sprite_dirty = True
        self.update()

    def set_hidden_groups(self, hidden):
        super().set_hidden_groups(hidden)
        self._sprite_dirty = True
        self.rebuild_markers()
        self.rebuild_code_lines()

    def set_hidden_parts(self, parts):
        """{(instance index, part number)} to leave out of the drawing."""
        self._hidden_parts = set(parts)
        self.update()

    def _upload_part_masks(self):
        """Tell the mesh shader which vertex runs are hidden, and that no
        part is being singled out."""
        spans = []
        for index, part in getattr(self, "_hidden_parts", ()):
            if 0 <= index < len(self.instances):
                run = (self.instances[index].spans or ())
                if 0 <= part < len(run) and run[part]:
                    spans.append(run[part])
        if not self.shader_program.bind():
            return
        self._set_spans("hidden", spans)
        self._set_spans("keep", [])
        self.shader_program.release()

    def _set_spans(self, name, spans):
        spans = spans[:16]
        self.shader_program.setUniformValue(f"{name}Count", len(spans))
        for number, (first, count) in enumerate(spans):
            self.shader_program.setUniformValue(f"{name}Spans[{number}]",
                                                QVector2D(float(first), float(count)))

    def set_group_hidden(self, index, hidden):
        super().set_group_hidden(index, hidden)
        self._sprite_dirty = True
        self.rebuild_markers()
        self.rebuild_code_lines()

    def _toggle_badges(self, checked):
        self.show_badges = checked
        self.update()

    def _toggle_collision(self, checked):
        self.show_collision = checked
        self._rebuild_collision()
        self.update()

    def _rebuild_collision(self):
        if not self.show_collision or self.scene is None:
            self.collision.clear()
            return
        style = replace(self.collision_options.style, numbers=True, kinds=True)     # the names show or not on their own
        # The load worker built the default style's lines; any other is built here.
        lines = (getattr(self.scene, "_prepared_collision", {}).get(self.view if self.part is None else ('part', self.part))
                 if style == collision_overlay.IDS else None)
        if lines is None:
            lines = self.scene.collision(self.view, self._room_bounds(), style, self.part)
        self.collision.set(lines, UNIT_SCALE)
        self._collision_lines = lines

    def set_collider_ids(self, checked):
        self.show_collider_ids = checked
        self.update()

    def _sync_collider_ids(self):
        lines = getattr(self, "_collision_lines", None)
        overlay = self.__dict__.get("_tag_overlay")
        if (self.views.mode == 6 or self.views.quad or not self.show_collider_ids
                or not self.show_collision or self.scene is None or not getattr(lines, 'labels', None)):
            if overlay is not None:
                overlay.hide()
            return
        if overlay is None:
            overlay = self._tag_overlay = TagOverlay(self)
        mvp = np.array(self._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
        overlay.sync(lines.labels, UNIT_SCALE, mvp, max(self.width(), 1), max(self.height(), 1),
                     self._visible_symbol_depth, collision_overlay.BURIED / UNIT_SCALE)

    def set_face_mode(self, checked):
        self.face_mode = checked
        self.selected_face = None
        self.face_changed.emit(None)
        self._build_selection()
        self._update_stats_label()
        self.update()

    def _select_face(self, face):
        """In face mode, also select the clicked triangle or quad, and say which it is."""
        if not self.face_mode:
            return
        polygons = (self.model_data or {}).get("polygons") or ()
        self.selected_face = None
        if face is not None:
            self.selected_face = next((p for p in polygons if 0 <= face - p["first_face"] < p["face_count"]), None)
        self._build_selection()
        line = self.describe_face()
        if line:
            print(f"selected: {line}")
        self.face_changed.emit(self.selected_face)
        self._update_stats_label()
        self.update()

    def describe_face(self):
        face = self.selected_face
        if face is None:
            return None
        return f"{self.export_name or 'area'}  {polygon_pick.describe_polygon(face, owner=face['owner'])}"

    def _collision_style_changed(self):
        self._rebuild_collision()
        self.update()

    def set_view(self, view, part=None):
        """Follow the panel's Show box - see self.view and self.part."""
        self.view, self.part = view, part
        self._rebuild_collision()
        self.rebuild_code_lines()
        self.update()

    def _toggle_lines(self, checked):
        self.show_lines = checked
        self.update()

    def _visible_line_records(self):
        """The code-drawn lines that show: an owned line with its row, a
        loose one with its room."""
        out = []
        hidden = self.hidden_groups
        tick = self._sprite_tick
        for line in getattr(self.scene, "lines", None) or ():
            period = getattr(line, "period", None)
            if period and tick % period != line.frame:
                continue
            if line.owner is not None:
                if line.owner in hidden:
                    continue
            elif not (self.view == "all" or line.scene == self.view):
                continue
            out.append(line)
        return out

    def rebuild_code_lines(self):
        lines = self._visible_line_records()
        self._code_line_arrays = self._line_arrays(
            [l for l in lines if not getattr(l, "blended", False)])
        self._code_blend_arrays = self._line_arrays(
            [l for l in lines if getattr(l, "blended", False)])

    @staticmethod
    def _line_arrays(lines):
        return (np.array([p for l in lines for p in (l.a, l.b)],
                         dtype=np.float32).reshape(-1, 3) / UNIT_SCALE,
                np.array([c for l in lines for c in (l.color_a, l.color_b)],
                         dtype=np.float32).reshape(-1, 3))

    def _room_bounds(self):
        """{scene: (low, high)} round each room's instances, world units."""
        verts = self._positions() * UNIT_SCALE
        found = {}
        for instance in self.instances:
            scene = getattr(instance, "scene", None)
            if scene is None:
                continue
            if instance.vertex_count:
                points = verts[instance.first_vertex:
                               instance.first_vertex + instance.vertex_count]
            else:
                points = np.array([[instance.x, instance.y, instance.z]])
            low, high = points.min(axis=0), points.max(axis=0)
            if scene in found:
                low = np.minimum(low, found[scene][0])
                high = np.maximum(high, found[scene][1])
            found[scene] = (low, high)
        return found

    def enterEvent(self, event):
        # Keys go where the mouse is, so F frames a selection picked in the
        # list without clicking the view first.
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().enterEvent(event)

    def focusOutEvent(self, event):
        self.views.pan = None
        super().focusOutEvent(event)

    def wheelEvent(self, event):
        p = event.position()
        if self.views.focus(p.x(), p.y()):
            self.views.zoom(p, (event.angleDelta().y() or event.pixelDelta().y()) / 120.)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        if (event.modifiers() == Qt.KeyboardModifier.KeypadModifier
                and Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9):
            self.views.choose(event.key() - Qt.Key.Key_0)
            event.accept()
            return
        if event.key()==Qt.Key.Key_Escape and self.translation_gizmo.drag is not None:
            self.translation_gizmo.cancel();event.accept();return
        if event.key() == Qt.Key.Key_Escape and self._moving is not None:
            self._finish_move(cancel=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_F and not event.isAutoRepeat():
            self.frame_selection()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.isAutoRepeat():
            # Enter on a selected warp goes to where it leads (a menu if it has several).
            chosen = (self.instances[self.selected] if self.selected is not None
                      and self.selected < len(self.instances) else None)
            destinations = getattr(chosen, 'warp_destinations', ()) if chosen is not None else ()
            if destinations:
                self.warp_requested.emit(destinations[0] if len(destinations) == 1 else None)
                event.accept()
                return
        super().keyPressEvent(event)

    def _orbit_target(self):
        """The selection's centre, in view units, while Orbit selection is
        on - or None."""
        if not self.orbit_action.isChecked():
            return None
        box = self._selection_box()
        if box is None:
            return None
        x0, x1, y0, y1, z0, z1 = box
        return ((x0 + x1) / 2 / UNIT_SCALE, (y0 + y1) / 2 / UNIT_SCALE,
                (z0 + z1) / 2 / UNIT_SCALE)

    def _selection_box(self):
        """(x0, x1, y0, y1, z0, z1) round what is selected - the picked
        part of it if there is one - or None."""
        face = self.selected_face
        if face is not None and self._pick_vertices is not None:
            ring = self._pick_vertices[face["first_vertex"]:face["first_vertex"] + face["vertex_count"]] * UNIT_SCALE
            (x0, y0, z0), (x1, y1, z1) = ring.min(axis=0), ring.max(axis=0)
            return x0, x1, y0, y1, z0, z1
        if self.selected is None or self.selected >= len(self.instances):
            return None
        instance = self.instances[self.selected]
        box = (self._part_box(instance, self.selected_part)
               or self._instance_box(instance))
        if box is None and instance.vertex_count:
            verts = self._positions()[instance.first_vertex:
                                      instance.first_vertex
                                      + instance.vertex_count] * UNIT_SCALE
            low, high = verts.min(axis=0), verts.max(axis=0)
            box = (low[0], high[0], low[1], high[1], low[2], high[2])
        return box

    def frame_selection(self):
        """Ease the camera onto what is selected - the picked part of it if
        there is one - keeping the angle it is looked at from."""
        box = self._selection_box()
        if box is None:
            return
        x0, x1, y0, y1, z0, z1 = box
        centre = ((x0 + x1) / 2 / UNIT_SCALE, (y0 + y1) / 2 / UNIT_SCALE,
                  (z0 + z1) / 2 / UNIT_SCALE)
        if self.selected is not None:
            centre = tuple(map(float, self._walked(np.array(centre), self.selected)))
        radius = max(math.dist((x0, y0, z0), (x1, y1, z1)) / 2,
                     FRAME_MIN_RADIUS) / UNIT_SCALE
        self.views.frame(centre, radius * 1.25)
        self.camera_controls.glide_to(centre, radius)

    def frame_visible(self, heading=LEVEL_HEADING):
        """Put the camera over what is showing - a room rather than the
        area around it."""
        if not self.model_data:
            return
        verts = self._positions()
        points = []
        for instance in self.instances:
            if instance.index in self.hidden_groups:
                continue
            if instance.vertex_count:
                points.append(verts[instance.first_vertex:
                                    instance.first_vertex + instance.vertex_count])
            elif instance.role != "room":
                points.append(np.array([[instance.x, instance.y, instance.z]],
                                       dtype=np.float32) / UNIT_SCALE)
        found = scene_of(np.concatenate(points)) if points else None
        if found is None:
            # An empty room: nothing to frame, so the shot stays.
            return
        centre, radius = found
        self.scene_radius = radius
        self.views.frame(centre, radius)
        self.camera_controls.glide_frame(centre, radius, heading, LEVEL_PITCH)
        self.update()

    def rebuild_markers(self):
        self._warps = [i for i in self.instances if getattr(i, 'warp_labels', ())]
        if self._warps:
            self._warp_points = np.array([(i.x, i.y, i.z, UNIT_SCALE) for i in self._warps]) / UNIT_SCALE
        self._marker_arrays = (self.scene.markers(self.hidden_groups)
                               if self.scene
                               else (np.zeros(0, np.float32),) * 2)
        positions, colors = self._marker_arrays
        self._marker_arrays = (positions / UNIT_SCALE, colors)

    # --- geometry -----------------------------------------------------

    def _positions(self):
        """Every vertex in GL units, with each instance's transform on
        it. Replaces the SMST viewer's spread/pose - a level says where
        its parts go, so there is nothing to lay out or animate here."""
        if self.scene is None or not self.model_data:
            return np.zeros((0, 3), dtype=np.float32)
        return self.scene.positions(self.model_data) / UNIT_SCALE

    def refresh_moving(self, indices):
        """Just these instances' vertices, for playback: the rest of the
        level keeps the positions it already has. Picking and the
        selection box catch up on the next refresh_instance()."""
        model = self.model_data
        if self.scene is None or not model or self._arrays is None:
            return
        rest = getattr(self, "_rest_vertices", None)
        cache = getattr(self, "_moving_positions", None)
        if (cache is None or rest is None or len(cache) != len(model["vertices"])
                or getattr(self, "_moving_model", None) is not model["vertices"]):
            rest = self._rest_vertices = np.asarray(model["vertices"], dtype=np.float32)
            cache = self._moving_positions = self._positions().astype(np.float32)
            self._moving_model = model["vertices"]
        for index in indices:
            if 0 <= index < len(self.scene.instances):
                self.scene.place_instance(self.scene.instances[index], rest, cache, UNIT_SCALE)
        positions, colors, tex_coords, indices_, windows, levels = self._arrays
        self._arrays = (cache.flatten(), colors, tex_coords, indices_, windows, levels)
        self._positions_dirty = True
        self.update()

    def _bring_companions(self, index):
        """Move the other rows of what `index` shows by as much as it moved since the last time."""
        if index is None or not hasattr(self.scene, "companions") or not 0 <= index < len(self.instances):
            return
        place = lambda i: (i.x, i.y, i.z, i.angle)
        instance = self.instances[index]
        now, before = place(instance), self._stood.get(index)
        self._stood[index] = now
        if before is None or before == now:
            return
        for other in self.scene.companions(instance):
            other.x, other.y, other.z, other.angle = (v + b - a for v, a, b in zip(place(other), before, now))
            if other.pickup is not None:
                self.scene._move_pickup_contents(other)
            self._stood[other.index] = place(other)

    def _corners(self, quad):
        """A captured card's corners, GL units, where its row has them now."""
        row = self.instances[quad.index] if 0 <= quad.index < len(self.instances) else None
        corners = getattr(row, "quad", None) or quad.corners
        return self._walked(np.asarray(corners, dtype=np.float64) / UNIT_SCALE, quad.index)

    def refresh_instance(self, index=None):
        """Rebuild after an instance has been moved - the cheap path, the
        same one a pose takes in the SMST viewer: same mesh, moved."""
        self._bring_companions(index)
        self._moving_positions = None
        self.refresh_positions()
        self.rebuild_markers()
        self._build_selection()
        self._badge_cache = None
        self._face_instance = None
        self._room_rows = None
        self._sprite_dirty = True
        self.update()

    def open_level(self):
        """The first look at a level: the game's own where Tomba arrives.
        `opening` = (arrival, whether to look from a little further back, as after a warp)."""
        self.frame_level()
        from game import entry_camera
        arrival, close = self.opening
        if self.scene is None:
            return
        if close:
            shot = entry_camera.shot(self.scene, arrival)
            if shot is not None:
                self.fly_to_shot(shot, frames=0)
            return
        shot = entry_camera.opening(self.scene, arrival, FIELD_OF_VIEW)
        if shot is not None:
            self.camera_controls.glide_shot(*shot, frames=0)

    def fly_to_shot(self, shot, frames=GLIDE_FRAMES):
        """The game's camera (entry_camera.shot), a little further back and higher up."""
        aim, heading, pitch, distance = shot
        self.camera_controls.glide_shot(aim, heading, min(max(pitch + 10.0, 15.0), 40.0),
                                        min(max(distance * 1.3, 2.0), 4.0), frames=frames)
        self.update()

    def frame_level(self):
        scene = scene_of(self._positions())
        if scene is None:
            return
        centre, radius = scene
        self.scene_radius = radius
        self.views.frame(centre, radius)
        self.camera_controls.glide_frame(centre, radius, LEVEL_HEADING, LEVEL_PITCH)
        self.update()

    def frame_model(self, *_args, **_kwargs):
        """The toolbar's Frame button, which on a level frames the level."""
        self.frame_level()

    # --- selection ----------------------------------------------------

    @property
    def instances(self):
        return (self.model_data or {}).get("groups") or ()

    def select(self, index):
        if index is not None and not 0 <= index < len(self.instances):
            index = None
        self.selected = index
        self.selected_part = None
        self.selected_face = None
        self._part_exact = False
        self._build_selection()
        self.update()
        self.face_changed.emit(None)
        self.selection_changed.emit(index)

    def _build_selection(self):
        """A box round the selected instance, in its class's colour, and a
        white one round the picked part of it. Drawn over everything: the
        thing you are looking for is usually the one behind a wall."""
        positions, colors = [], []
        instance = (self.instances[self.selected]
                    if self.selected is not None
                    and self.selected < len(self.instances) else None)
        if instance is not None:
            outlined = (self._outline_ranges(instance)
                        or self._outline_sprites(instance)
                        or any(q.index == instance.index
                               for q in self._sprite_quads))
            box = None if outlined else self._instance_box(instance)
            if box is not None:
                from gui.level.level_scene import instance_color
                self._box_lines(box, instance_color(instance), positions, colors)
            part = self._part_box(instance, self.selected_part)
            if part is not None and not self._outline_ranges(instance):
                self._box_lines(part, PART_COLOR, positions, colors)
        face = self.selected_face
        if face is not None and self._pick_vertices is not None:
            ring = [tuple(v * UNIT_SCALE) for v in
                    self._pick_vertices[face["first_vertex"]:face["first_vertex"] + face["vertex_count"]]]
            for n, corner in enumerate(ring):
                positions.extend(corner)
                positions.extend(ring[(n + 1) % len(ring)])
                colors.extend((1.0, 1.0, 0.2) * 2)
        self._selection_arrays = (
            np.array(positions, dtype=np.float32) / UNIT_SCALE,
            np.array(colors, dtype=np.float32))

    def _outline_ranges(self, instance):
        """The draw ranges (group, clut, offset, count) of an instance's
        faces - what its outline is cut from. Empty for a room or a bare
        marker."""
        if instance.role == "room":
            return []
        return [(r[0], r[1], r[2], r[3]) for r in self.draw_ranges
                if r[0] == instance.index and r[3]]

    def _outline_sprites(self, instance):
        """The (first row, count) runs of an instance's billboards - a
        crystal, an apple - that are being drawn."""
        return list((getattr(self, "_sprite_spans", None) or {})
                    .get(instance.index, ()))

    def _selected_part_spans(self, instance):
        """The vertex runs of the picked part - or of the actor's pieces
        when it was picked in the view - or [] with none picked."""
        part = self.selected_part
        spans = instance.spans or ()
        if part is None or not 0 <= part < len(spans):
            return []
        members = ([part] if getattr(self, "_part_exact", False)
                   else self.sub_object(instance, part))
        return [tuple(spans[n]) for n in members
                if 0 <= n < len(spans) and spans[n]]

    def _frame_shown(self, instance):
        """The instance standing for `instance` this tick: a recorded animation
        is a run of instances shown one at a time."""
        for _head, frames, every in self._flip_rows:
            if instance.index in every:
                return self.instances[frames[self._sprite_tick % len(frames)]]
        return instance

    def _draw_selection_outline(self):
        """The selected object's silhouette ringed in its class colour, over
        everything: faces (cut-out texels left out) and billboards alike are
        masked into the stencil, then redrawn shifted every way outside it.
        With a part picked the object is ringed in grey and the part in
        its colour. Needs the mesh shader bound with the matrix set."""
        if self.selected is None or self.selected >= len(self.instances):
            return
        instance = self.instances[self.selected]
        if instance.index in self.hidden_groups:
            return
        instance = self._frame_shown(instance)
        ranges = self._outline_ranges(instance)
        sprites = self._outline_sprites(instance)
        if not (ranges or sprites):
            return
        from gui.level.level_scene import instance_color
        mesh, billboard = self.shader_program, self.sprite_program
        width, height = max(self.width(), 1), max(self.height(), 1)
        textured = (self.texture_mode_enabled and bool(self.vram_raw_bytes)
                    and self.index_texture is not None)
        camera = self._camera_axes()
        part_spans = self._selected_part_spans(instance) if ranges else []
        state = {"colour": QVector3D(*instance_color(instance)), "keep": []}

        offsets=[QVector2D(math.cos(step*2*math.pi/OUTLINE_STEPS)*distance*2/width,
                          math.sin(step*2*math.pi/OUTLINE_STEPS)*distance*2/height)
                 for distance in (OUTLINE_WIDTH*.5,OUTLINE_WIDTH) for step in range(OUTLINE_STEPS)]

        def draw_mesh(offset, instanced=False):
            if not ranges or not mesh.bind():
                return
            mesh.setUniformValue("useFlat", True)
            mesh.setUniformValue("flatColor", state["colour"])
            mesh.setUniformValue("useTextures", textured)
            mesh.setUniformValue("texelClass", 0)
            mesh.setUniformValue("clipOffset", offset)
            mesh.setUniformValue("outlineInstances", instanced)
            if instanced:
                mesh.setUniformValueArray("outlineOffsets", offsets)
            self._set_spans("keep", state["keep"])
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.index_texture or 0)
            self.vao.bind()
            bound = shifted = None
            for group, clut, first, count in ranges:
                uv = self.uv_offset_for(group, clut)
                if uv != shifted:
                    mesh.setUniformValue("uvOffset", QVector2D(*uv))
                    shifted = uv
                self._set_carry(self.carries.get(group))
                tex_id = self.clut_map.get(clut)
                if tex_id and tex_id != bound:
                    GL.glActiveTexture(GL.GL_TEXTURE1)
                    GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
                    bound = tex_id
                if instanced:
                    GL.glDrawElementsInstanced(GL.GL_TRIANGLES,count,GL.GL_UNSIGNED_INT,
                                               ctypes.c_void_p(first),len(offsets))
                else:
                    gl_draw.draw_elements(GL.GL_TRIANGLES,count,GL.GL_UNSIGNED_INT,ctypes.c_void_p(first))
            self.vao.release()
            self._set_carry(None)
            self._set_spans("keep", [])
            mesh.setUniformValue("useFlat", False)
            mesh.setUniformValue("clipOffset", QVector2D(0.0, 0.0))
            mesh.setUniformValue("outlineInstances", False)
            mesh.release()

        def draw_billboards(offset, instanced=False):
            if (not sprites or part_spans or self.sprite_texture is None
                    or not billboard.bind()):
                return
            right, up = camera
            billboard.setUniformValue("modelViewProjection",
                                      self._model_view_projection())
            billboard.setUniformValue("right", QVector3D(*right))
            billboard.setUniformValue("up", QVector3D(*up))
            billboard.setUniformValue("atlas", 0)
            billboard.setUniformValue("useFlat", True)
            billboard.setUniformValue("flatColor", state["colour"])
            billboard.setUniformValue("clipOffset", offset)
            billboard.setUniformValue("outlineInstances", instanced)
            if instanced:
                billboard.setUniformValueArray("outlineOffsets", offsets)
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.sprite_texture)
            self.sprite_vao.bind()
            for first, count in sprites:
                if instanced:
                    GL.glDrawArraysInstanced(GL.GL_TRIANGLES,first,count,len(offsets))
                else:
                    GL.glDrawArrays(GL.GL_TRIANGLES, first, count)
            self.sprite_vao.release()
            billboard.setUniformValue("useFlat", False)
            billboard.setUniformValue("clipOffset", QVector2D(0.0, 0.0))
            billboard.setUniformValue("outlineInstances", False)
            billboard.release()

        def draw(offset, instanced=False):
            draw_mesh(offset,instanced)
            draw_billboards(offset,instanced)

        def ring(colour, keep):
            """One silhouette, masked then ringed."""
            state["colour"], state["keep"] = colour, keep
            GL.glClear(GL.GL_STENCIL_BUFFER_BIT)
            GL.glStencilFunc(GL.GL_ALWAYS, 1, 0xFF)
            GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_REPLACE)
            GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE)
            draw(QVector2D(0.0, 0.0))
            GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
            # The same shapes shifted every way, where the silhouette is not.
            GL.glStencilFunc(GL.GL_NOTEQUAL, 1, 0xFF)
            GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_KEEP)
            draw(QVector2D(0.0,0.0),instanced=True)

        depth = GL.glIsEnabled(GL.GL_DEPTH_TEST)
        cull = GL.glIsEnabled(GL.GL_CULL_FACE)
        blend = GL.glIsEnabled(GL.GL_BLEND)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)
        GL.glClearStencil(0)
        GL.glEnable(GL.GL_STENCIL_TEST)
        GL.glStencilMask(0xFF)
        if part_spans:
            ring(QVector3D(*PARENT_OUTLINE), [])
            ring(QVector3D(*instance_color(instance)), part_spans)
        else:
            ring(QVector3D(*instance_color(instance)), [])
        GL.glDisable(GL.GL_STENCIL_TEST)
        if depth:
            GL.glEnable(GL.GL_DEPTH_TEST)
        if cull:
            GL.glEnable(GL.GL_CULL_FACE)
        if blend:
            GL.glEnable(GL.GL_BLEND)
        # The caller finishes with the mesh shader bound.
        mesh.bind()
        gl_draw.check_errors()

    @staticmethod
    def _box_lines(box, color, positions, colors):
        (x0, x1, y0, y1, z0, z1) = box
        corners = [(x, y, z) for x in (x0, x1)
                   for y in (y0, y1) for z in (z0, z1)]
        for a, b in ((0, 1), (0, 2), (0, 4), (1, 3), (1, 5), (2, 3),
                     (2, 6), (3, 7), (4, 5), (4, 6), (5, 7), (6, 7)):
            positions.extend(corners[a])
            positions.extend(corners[b])
            colors.extend(color)
            colors.extend(color)

    @staticmethod
    def sub_object(instance, part):
        """The pieces the same actor drew as piece `part` - the chest in an
        ice cube, the Toradako frozen in one - or just that piece."""
        owners = getattr(instance.assembly, "owners", None) or ()
        if part is None or not 0 <= part < len(owners):
            return [part]
        who = owners[part][0]
        return [n for n, owner in enumerate(owners) if owner[0] == who]

    def _part_box(self, instance, part):
        """The box round the sub-object one source of an instance belongs
        to, or None."""
        spans = instance.spans or ()
        if part is None or not 0 <= part < len(spans) or not spans[part]:
            return None
        positions = self._positions()
        pieces = [positions[spans[n][0]:spans[n][0] + spans[n][1]]
                  for n in ([part] if getattr(self, "_part_exact", False)
                            else self.sub_object(instance, part))
                  if 0 <= n < len(spans) and spans[n]]
        verts = np.concatenate(pieces) * UNIT_SCALE if pieces else np.zeros((0, 3))
        if not len(verts):
            return None
        low, high = verts.min(axis=0), verts.max(axis=0)
        return (low[0] - PART_PAD, high[0] + PART_PAD, low[1] - PART_PAD,
                high[1] + PART_PAD, low[2] - PART_PAD, high[2] + PART_PAD)

    def select_part(self, part, exact=False):
        """Pick one source of the selected instance. `exact` boxes just that
        source rather than the actor that drew it - for a door built into
        an interior's own actor."""
        self._part_exact = exact and part is not None
        self.selected_part = part
        self._build_selection()
        self.update()
        self.part_changed.emit(self.selected, part)

    def _part_under(self, index):
        """Which source of an instance the last picked face belongs to."""
        instance = self.instances[index]
        if self._last_face is None or not instance.spans:
            return None
        vertex = int(self._pick_faces[self._last_face][0])
        for number, span in enumerate(instance.spans):
            if span and span[0] <= vertex < span[0] + span[1]:
                return number
        return None

    def _instance_box(self, instance, positions=None):
        """(x0, x1, y0, y1, z0, z1) round an instance in world units, or
        None. An object with no geometry gets a box round its marker.
        `positions` is _positions() when a caller boxes many instances."""
        if instance.role == "room":
            return None
        if instance.vertex_count:
            verts = (self._positions() if positions is None else positions)[
                instance.first_vertex:
                instance.first_vertex + instance.vertex_count] * UNIT_SCALE
            low, high = verts.min(axis=0), verts.max(axis=0)
            pad = max(20.0, float(np.max(high - low)) * 0.06)
            return (low[0] - pad, high[0] + pad, low[1] - pad, high[1] + pad,
                    low[2] - pad, high[2] + pad)
        r = 110.0
        return (instance.x - r, instance.x + r, instance.y - r,
                instance.y + r * 2, instance.z - r, instance.z + r)

    # --- picking ------------------------------------------------------

    def _model_view_projection(self):
        return self.views.matrix(super()._model_view_projection())

    def _ray(self, x, y):
        """(origin, unit direction) through a widget point, in GL units,
        or None. Same unprojection MDATViewer.pick does."""
        self.views.focus(x, y)
        inverse, ok = self._model_view_projection().inverted()
        if not ok:
            return None

        def unproject(z):
            point = inverse.map(QVector4D(
                2.0 * x / max(self.width(), 1) - 1.0,
                1.0 - 2.0 * y / max(self.height(), 1), z, 1.0))
            if not point.w():
                return None
            return np.array([point.x() / point.w(), point.y() / point.w(),
                             point.z() / point.w()], dtype=np.float64)

        near, far = unproject(-1.0), unproject(1.0)
        if near is None or far is None:
            return None
        direction = far - near
        length = np.linalg.norm(direction)
        if length < 1e-9:
            return None
        return near, direction / length

    def _invalidate_pick_cache(self):
        """Clear the face->instance map along with the vertex arrays.

        SMSTViewer.prepare_buffers() invalidates the arrays the ray test
        uses; this class derives one more thing from them, and pick()
        rebuilds on _face_instance alone. Without this override the
        arrays go to None while _face_instance stays set, so the rebuild
        is skipped and the ray test subscripts None."""
        super()._invalidate_pick_cache()
        self._face_instance = None
        self._room_rows = None

    def _build_face_index(self):
        """Which instance each triangle belongs to, and the arrays the
        ray test needs."""
        self._pick_vertices = self._positions().astype(np.float64)
        self._pick_faces = np.array(self.model_data["faces"], dtype=np.int64)
        lookup = np.zeros(len(self._pick_faces), dtype=np.int64)
        for instance in self.instances:
            lookup[instance.first_face:
                   instance.first_face + instance.face_count] = instance.index
        self._face_instance = lookup

    def pick(self, x, y):
        """Which instance is under the widget point, or None. What a machine draws apart from it is that machine."""
        index = self._pick(x, y)
        instance = next((i for i in self.instances if i.index == index), None) if index is not None else None
        rides = getattr(instance, "rides", None)
        return rides[0] if rides else index

    def _pick(self, x, y):
        """The row under the widget point.

        Two passes. The geometry is tested first, against the triangles
        rather than by reading an id buffer back - the same reasoning as
        MDATViewer.pick. Anything an object with no model is drawn with
        is a handful of lines that a ray will not meet, so those are
        picked by how near the click lands to where they stand."""
        # Warp text is a visible selection target even when its controller
        # has no geometry, or the label is drawn over nearby scenery.
        self._last_face = None
        warp = self._pick_warp_label(x, y)
        if warp is not None:
            return warp
        if not self.model_data or not self.instances:
            return None
        ray = self._ray(x, y)
        if ray is None:
            return None
        origin, direction = ray

        hit_instance, hit_distance = None, np.inf
        self._last_face = None
        if len(self.model_data.get("faces") or ()):
            if self._face_instance is None or self._pick_vertices is None:
                self._build_face_index()
            vertices, faces = self._walked_vertices(), self._pick_faces
            a = vertices[faces[:, 0]]
            edge1 = vertices[faces[:, 1]] - a
            edge2 = vertices[faces[:, 2]] - a
            pvec = np.cross(direction, edge2)
            det = np.einsum("ij,ij->i", edge1, pvec)
            live = np.abs(det) > 1e-12
            inv = np.zeros_like(det)
            inv[live] = 1.0 / det[live]
            tvec = origin - a
            u = np.einsum("ij,ij->i", tvec, pvec) * inv
            qvec = np.cross(tvec, edge1)
            v = np.einsum("j,ij->i", direction, qvec) * inv
            t = np.einsum("ij,ij->i", edge2, qvec) * inv
            # Only a face turned towards the camera, by GL's own rule
            # (counter-clockwise on screen): a click passes through a back
            # face - a room's culled outer wall - to whatever it shows.
            # The old "det < 0" test had the sign inverted and kept exactly
            # the culled faces.
            front = polygon_pick.front_facing(self._model_view_projection(),
                                              vertices, faces, det)
            hit = (live & front & (u >= -1e-6) & (v >= -1e-6)
                   & (u + v <= 1 + 1e-6) & (t > 1e-6))
            if not self.views.ortho and self._drawmap is not None and not isinstance(self.view, int):
                hit &= ~self._drawmap.faces
            hidden = self.hidden_groups | self._flip_hidden()
            if hidden:
                hit &= ~np.isin(self._face_instance,
                                np.fromiter(hidden, dtype=np.int64))
            if hit.any():
                # A room is picked only when the ray meets nothing else: a
                # click into it lands on its floor or far wall before, or
                # beside, what stands inside, and that is what was meant.
                rooms = getattr(self, "_room_rows", None)
                if rooms is None:
                    # An interior's shell is an actor of its own (A08's
                    # f_UpdateWaterTempleInteriorEnvironmentActor).
                    rooms = self._room_rows = np.fromiter(
                        (i.index for i in self.instances
                         if getattr(i, "role", None) == "room"
                         or "EnvironmentActor" in (getattr(i, "label", "") or "")),
                        dtype=np.int64)
                if len(rooms):
                    inside = hit & ~np.isin(self._face_instance, rooms)
                    if inside.any():
                        hit = inside
                # Polygons an actor's draw routine put out (glare, flames, a chain's glow) are copied in as
                # models of their own; they sit over the real object, so one the ray meets within a little of
                # a real object's surface is not what was meant - the object is (a chest in its flames).
                drawn = getattr(self, "_drawn_rows", None)
                if drawn is None:
                    from gui.level.level_scene import DRAWN_ID, DRAWN_END
                    drawn = self._drawn_rows = np.fromiter(
                        (i.index for i in self.instances
                         if i.sources and DRAWN_ID <= i.sources[0][0] < DRAWN_END), dtype=np.int64)
                if len(drawn):
                    real = hit & ~np.isin(self._face_instance, drawn)
                    if real.any() and (np.where(real, t, np.inf).min()
                                       <= np.where(hit, t, np.inf).min() + DRAWN_PICK_SLACK):
                        hit = real
                which = int(np.argmin(np.where(hit, t, np.inf)))
                hit_instance = int(self._face_instance[which])
                # A recorded effect's frame is its first frame's row.
                flip = getattr(self.instances[hit_instance], "flip", None)
                if flip is not None:
                    hit_instance, self._last_face = flip[0], None
                hit_distance = float(t[which])
                self._last_face = None if hit_instance in self._walkers else which

        near = None if self.views.mode == 6 else self._pick_marker(x, y, origin, direction)
        if near is not None:
            index, distance = near
            # A marker in front of whatever the ray hit wins; one behind
            # it is something else's, standing further away.
            # (A sign stands against its wall: the wall's face is a hair nearer than the sign's own
            # point, so a marker within a little of the surface still wins.)
            if hit_instance is None or distance < hit_distance + MARKER_SURFACE_SLACK:
                self._last_face = None
                return index
        sprite = self._pick_sprite(x, y, origin, direction)
        if sprite is not None and (hit_instance is None or sprite[1] < hit_distance):
            self._last_face = None
            return sprite[0]
        return hit_instance

    def sight_distance(self, eye, forward):
        """How far off what is straight ahead is, or None: where the wheel stops."""
        if self.scene is None or not self.model_data:
            return None
        seen = self._model_view_projection().map(QVector4D(*(eye + forward), 1.0))
        found = []
        if seen.w() > 0:
            sprite = self._pick_sprite((seen.x() / seen.w() + 1) / 2 * self.width(),
                                       (1 - seen.y() / seen.w()) / 2 * self.height(), eye, forward)
            if sprite is not None:
                found.append(sprite[1])
        if len(self.model_data.get("faces") or ()):
            if self._face_instance is None or self._pick_vertices is None:
                self._build_face_index()
            drawn = np.ones(len(self._pick_faces), dtype=bool)
            if self._drawmap is not None and not isinstance(self.view, int):
                drawn &= ~self._drawmap.faces
            hidden = self.hidden_groups | self._flip_hidden()
            if hidden:
                drawn &= ~np.isin(self._face_instance, list(hidden))
            hit = polygon_pick.nearest_face(eye, forward, self._walked_vertices(), self._pick_faces,
                                            drawn, mvp=self._model_view_projection())
            if hit is not None:
                found.append(hit[1])
        return min(found) if found else None

    def _pick_sprite(self, x, y, origin, direction):
        """Pick the visible billboard rectangle under the cursor."""
        if not self._sprite_quads:
            return None
        matrix = self._model_view_projection()
        right, up = (np.asarray(v, dtype=np.float64) for v in self._camera_axes())
        hidden = self.hidden_groups | self._flip_hidden()
        best = None
        for quad in self._sprite_quads:
            if (quad.index in hidden
                    or (quad.pickup and not self.show_pickups)):
                continue
            placed = quad.frame_now(self._sprite_tick)
            if placed is None:
                continue
            if quad.corners is not None:
                corners = list(self._corners(quad))
            else:
                at = (self.instances[quad.index]
                      if 0 <= quad.index < len(self.instances) else quad)
                centre = self._walked(np.array((at.x, at.y, at.z)) / UNIT_SCALE, quad.index)
                units = quad.units / UNIT_SCALE
                left = -placed.origin_x * units
                right_px = (placed.width - placed.origin_x) * units
                top = placed.origin_y * units
                bottom = (placed.origin_y - placed.height) * units
                corners = [centre + right * ox + up * oy
                           for ox, oy in ((left, top), (left, bottom),
                                          (right_px, bottom), (right_px, top))]
            screen = []
            for point in corners:
                q = matrix.map(QVector4D(*point, 1.0))
                if q.w() <= 0 or (self.views.ortho and abs(q.z()) > q.w()):
                    screen = []
                    break
                screen.append(((q.x() / q.w() * .5 + .5) * self.width(),
                               (.5 - q.y() / q.w() * .5) * self.height()))
            if not screen:
                continue
            if not (min(p[0] for p in screen) <= x <= max(p[0] for p in screen)
                    and min(p[1] for p in screen) <= y <= max(p[1] for p in screen)):
                continue
            centre = np.mean(corners, axis=0)
            distance = float(np.dot(centre - origin, direction))
            if distance > 0 and (best is None or distance < best[1]):
                best = (quad.index, distance)
        return best

    def _pick_marker(self, x, y, origin, direction):
        """(instance, distance along the ray) for the nearest marker the
        click landed on, or None."""
        matrix = self._model_view_projection()
        best = None
        for instance in self.instances:
            if (not instance.marked or instance.face_count
                    or instance.index in self.hidden_groups):
                continue
            point = matrix.map(QVector4D(instance.x / UNIT_SCALE,
                                         instance.y / UNIT_SCALE,
                                         instance.z / UNIT_SCALE, 1.0))
            if point.w() <= 0 or (self.views.ortho and abs(point.z()) > point.w()):
                continue
            sx = (point.x() / point.w() * 0.5 + 0.5) * self.width()
            sy = (0.5 - point.y() / point.w() * 0.5) * self.height()
            if math.hypot(sx - x, sy - y) > MARKER_PICK_PIXELS:
                continue
            here = np.array([instance.x, instance.y, instance.z],
                            dtype=np.float64) / UNIT_SCALE
            distance = float(np.dot(here - origin, direction))
            if best is None or distance < best[1]:
                best = (instance.index, distance)
        return best

    # --- moving what is picked ----------------------------------------

    def _plane_point(self, x, y, anchor, normal):
        """Where the ray through a widget point meets a plane through
        `anchor`, in world units, or None."""
        ray = self._ray(x, y)
        if ray is None:
            return None
        origin, direction = ray
        denominator = float(np.dot(direction, normal))
        if abs(denominator) < 1e-6:
            return None
        anchor = np.asarray(anchor, dtype=np.float64) / UNIT_SCALE
        t = float(np.dot(anchor - origin, normal)) / denominator
        if t <= 0:
            return None
        return (origin + direction * t) * UNIT_SCALE

    def surface_point(self, x, y):
        """The point on visible level geometry under the pointer, or None."""
        ray = self._ray(x, y)
        if ray is None or self.scene is None:
            return None
        origin, direction = ray
        if self.model_data and len(self.model_data.get("faces") or ()):
            if self._face_instance is None or self._pick_vertices is None:
                self._build_face_index()
            vertices, faces = self._pick_vertices, self._pick_faces
            a = vertices[faces[:, 0]]
            e1, e2 = vertices[faces[:, 1]] - a, vertices[faces[:, 2]] - a
            cross = np.cross(direction, e2)
            det = np.einsum("ij,ij->i", e1, cross)
            live = np.abs(det) > 1e-12
            inv = np.divide(1.0, det, out=np.zeros_like(det), where=live)
            delta = origin - a
            u = np.einsum("ij,ij->i", delta, cross) * inv
            q = np.cross(delta, e1)
            v = np.einsum("j,ij->i", direction, q) * inv
            t = np.einsum("ij,ij->i", e2, q) * inv
            hit = live & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)
            if not self.views.ortho and self._drawmap is not None and not isinstance(self.view, int):
                hit &= ~self._drawmap.faces
            hidden = self.hidden_groups | self._flip_hidden()
            if hidden:
                hit &= ~np.isin(self._face_instance, list(hidden))
            if hit.any():
                return (origin + direction * float(t[hit].min())) * UNIT_SCALE
        return None

    def placement_point(self, x, y):
        """A point on visible level geometry under a palette drop."""
        point = self.surface_point(x, y)
        if point is not None or self.scene is None:
            return point
        # Dropping into empty space requires a visible object/level anchor;
        # native collision projection then chooses a valid lane or floor.
        visible = [i for i in self.instances if i.index not in self.hidden_groups]
        if not visible:
            return None
        anchor = np.mean([(i.x, i.y, i.z) for i in visible], axis=0)
        right, up = self._camera_axes()
        return self._plane_point(x, y, anchor, np.cross(right, up))

    def _set_edit_mode(self, on):
        self.edit_mode = on
        self.mode_changed.emit(on)

    def dragEnterEvent(self, event):
        from gui.level.placement_palette import MIME
        if (event.mimeData().hasFormat(MIME) and self.scene is not None
                and self.edit_mode and not getattr(self, "loading", False)):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        from gui.level.placement_palette import MIME
        if (not event.mimeData().hasFormat(MIME) or self.scene is None
                or not self.edit_mode or getattr(self, "loading", False)):
            event.ignore()
            return
        kind = bytes(event.mimeData().data(MIME)).decode("ascii", errors="replace")
        from gui.level.placement_palette import PRESETS
        if kind not in {preset[0] for preset in PRESETS}:
            event.ignore()
            return
        p = event.position()
        point = self.placement_point(p.x(), p.y())
        if point is None:
            event.ignore()
            return
        self.pickup_dropped.emit(kind, tuple(point))
        event.acceptProposedAction()

    def begin_move(self, mode="free"):
        instance = next((i for i in self.instances if i.index == self.selected), None)
        if (instance is None or not instance.movable or instance.authored
                or getattr(self, "loading", False)):
            return
        from PyQt6.QtGui import QCursor
        cursor = self.mapFromGlobal(QCursor.pos())
        anchor = np.array((instance.x, instance.y, instance.z), dtype=float)
        right, up = self._camera_axes()
        normal = np.cross(right, up)
        start = self._plane_point(cursor.x(), cursor.y(), anchor, normal)
        self.edit_starting.emit()
        self._moving = (instance.index, mode, anchor, normal, start,
                        None if instance.pickup is None else instance.pickup.plane)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.controls_label.setText(_tr("Move: follow mouse | Left-click: place | Esc/right-click: cancel"))
        self._place_labels()

    def drop_to_ground(self):
        """Put the selected object's lowest point on the ground straight under it."""
        instance = next((i for i in self.instances if i.index == self.selected), None)
        if (instance is None or not instance.movable or instance.authored
                or getattr(self, "loading", False)):
            return
        drop = self.scene.ground_drop(instance)
        if drop is None:
            self.show_status(_tr("There is no ground under this object."), done=True)
            return
        self.edit_starting.emit()
        try:
            if instance.pickup is not None:
                self.scene.move_pickup(instance, (instance.x, instance.y - drop, instance.z), axis="vertical")
            else:
                instance.y -= drop
                instance.to_record()
        except ValueError as error:
            self.edit_cancelled.emit()
            self.show_status(str(error), done=True)
            return
        self.refresh_instance(instance.index)
        self.instance_moved.emit(instance.index)

    def _finish_move(self, cancel=False):
        if self._moving is None:
            return
        index, mode, anchor, normal, start, plane = self._moving
        self._moving = None
        instance = self.instances[index]
        if cancel:
            self.edit_cancelled.emit()
            instance.x, instance.y, instance.z = anchor
            if plane is not None:
                instance.pickup.plane = plane
                if instance.pickup.chest:
                    instance.angle = self.scene.chest_heading(instance.pickup)
                self.scene._move_pickup_contents(instance)
            instance.to_record()
            self.refresh_instance(index)
        else:
            self.instance_moved.emit(index)
        self.unsetCursor()
        self.controls_label.setText(controls_text())
        self._place_labels()

    def mouseMoveEvent(self, event):
        if self.views.pan is not None:
            delta = event.position() - self.views.pan
            self.views.pan = event.position()
            self.views.shift(delta.x(), delta.y())
            event.accept()
            return
        if self._moving is not None:
            index, mode, anchor, normal, start, plane = self._moving
            p = event.position()
            point = self._plane_point(p.x(), p.y(), anchor, normal)
            if point is not None:
                target = anchor + point - (start if start is not None else anchor)
                if mode == "vertical":
                    target[0], target[2] = anchor[0], anchor[2]
                elif mode == "horizontal":
                    target[1] = anchor[1]
                instance = self.instances[index]
                try:
                    if instance.pickup is not None:
                        self.scene.move_pickup(instance, target, axis=mode)
                    else:
                        instance.x, instance.y, instance.z = target
                        instance.to_record()
                    self.refresh_instance(index)
                except ValueError:
                    pass  # Keep the last valid point while outside collision.
            event.accept()
            return
        if self._context_press is not None:
            point, index = self._context_press
            if (event.position().toPoint() - point).manhattanLength() > 6:
                self._context_press = None
                if self.views.ortho:
                    self.views.pan = event.position()
                else:
                    self.camera_controls.begin_look()
            event.accept()
            return
        super().mouseMoveEvent(event)

    # Set by the panel: whether an instance's editor window can open now.
    edit_available = None

    def _can_edit(self):
        check = self.edit_available
        return bool(check and check())

    # Set by the panel: whether an instance has a record to duplicate.
    can_duplicate = None

    def _duplicable(self, instance):
        check = self.can_duplicate
        return bool(check and instance is not None and check(instance))

    def mouseReleaseEvent(self, event):
        if self.views.pan is not None:
            self.views.pan = None
            event.accept()
            return
        if self._context_press is not None and event.button() == Qt.MouseButton.RightButton:
            point, index = self._context_press
            self._context_press = None
            if index != self.selected:      # already selected: its picked face stays
                self.select(index)
            menu = QMenu(self)
            instance = self.instances[index]
            if self._can_edit():
                action = menu.addAction(_tr('Edit'))
                action.triggered.connect(lambda checked=False, i=index: self.edit_requested.emit(i))
                menu.addSeparator()
            if not getattr(self, "loading", False) and self.edit_mode:
                menu.addAction(_tr("Copy") + "\tCtrl+C", lambda i=index: self.copy_requested.emit(i))
                here = self.placement_point(point.x(), point.y())
                menu.addAction(_tr("Paste") + "\tCtrl+V", lambda: self.paste_requested.emit(here))
                menu.addAction(_tr("Delete") + "\tDel", lambda i=index: self.delete_requested.emit(i))
                if here is not None:
                    menu.addAction(_tr("Add geometry here…"), lambda: self.geometry_requested.emit(tuple(here)))
                menu.addAction(_tr("Edit collision…"), lambda: self.collision_edit_requested.emit())
                menu.addSeparator()
            if self._duplicable(instance) and not getattr(self, "loading", False) and self.edit_mode:
                action = menu.addAction(_tr("Duplicate"))
                # The copy lands beside the original, not on top of it.
                spot = self.placement_point(point.x() + 70, point.y())
                action.triggered.connect(
                    lambda checked=False, i=index, s=spot: s is not None
                    and self.duplicate_requested.emit(i, tuple(s)))
                menu.addSeparator()
            destinations = getattr(instance, 'warp_destinations', ())
            if destinations:
                from game.warps import destination_label
                if len(destinations) == 1:
                    action = menu.addAction(_tr('Go to warp destination'))
                    action.triggered.connect(lambda checked=False, d=destinations[0]: self.warp_requested.emit(d))
                else:
                    submenu = menu.addMenu(_tr('Go to warp destination'))
                    for destination in destinations:
                        action = submenu.addAction(destination_label(destination))
                        action.triggered.connect(lambda checked=False, d=destination: self.warp_requested.emit(d))
            if instance.movable and not instance.authored:
                for title, mode in ((_tr("Move"), "free"), (_tr("Move vertically"), "vertical"),
                                    (_tr("Move horizontally"), "horizontal")):
                    action = menu.addAction(title)
                    action.triggered.connect(lambda checked=False, m=mode: self.begin_move(m))
                menu.addAction(_tr("Drop to ground"), self.drop_to_ground)
            menu.exec(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mousePressEvent(self, event):
        """Pick, never move: a click selects the instance under the
        cursor, and a second click on it goes one deeper - the part under
        the cursor - then back to the whole.

        With the navigation key held the press is the camera's instead -
        that is how a trackpad orbits - and nothing is picked."""
        p = event.position()
        if (self.views.focus(p.x(), p.y()) and self._moving is None
                and (event.button() == Qt.MouseButton.MiddleButton or navigating(event))):
            self.views.pan = p
            event.accept()
            return
        if self._moving is not None and event.button() in (
                Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._finish_move(cancel=event.button() == Qt.MouseButton.RightButton)
            event.accept()
            return
        if (event.button() == Qt.MouseButton.RightButton and not navigating(event)
                and not getattr(self, "loading", False)):
            p = event.position().toPoint()
            index = self.pick(p.x(), p.y())
            instance = next((i for i in self.instances if i.index == index), None)
            if instance is not None and ((instance.movable and not instance.authored) or getattr(instance, 'warp_destinations', ())
                                         or self._can_edit() or self._duplicable(instance)):
                self._context_press = (p, index)
                event.accept()
                return
        if self.views.ortho and event.button() == Qt.MouseButton.RightButton:
            self.views.pan = event.position()
            event.accept()
            return
        if (event.button() != Qt.MouseButton.LeftButton
                or navigating(event)):
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = event.position().toPoint()
        index = self.pick(point.x(), point.y())
        face = self._last_face
        if index is not None and index == self.selected:
            part = self._part_under(index)
            self.select_part(None if part == self.selected_part else part)
            self._select_face(face)
            return
        self.select(index)
        self._select_face(face)
        if index is None and self.show_collision and getattr(self, "_collision_lines", None):
            hit = collision_overlay.pick_sample(
                self._collision_lines, self._model_view_projection(), UNIT_SCALE,
                point.x(), point.y(), self.width(), self.height())
            if hit is not None:
                print(f"selected: {self.export_name or 'area'}  "
                      + collision_overlay.sample_text(*hit))

    # --- what the toolbar toggles -------------------------------------

    def _toggle_markers(self, checked):
        """The one Symbols button: markers and warps, the timed / sign / save badges, the code-drawn lines."""
        self.show_markers = self.show_badges = self.show_lines = checked
        for action in (self.badge_action, self.lines_action):
            action.blockSignals(True)
            action.setChecked(checked)
            action.blockSignals(False)
        self.update()

    def _toggle_background(self, checked):
        self.show_background = checked
        self.update()

    # --- animated GIFs ----------------------------------------------------

    def _gif_tick(self, tick):
        """Every clock at game tick `tick`: palettes, UV strips and cells, and
        the sprites' and recorded effects' own."""
        from gui.widgets import view_gif
        view_gif.set_anim_tick(self, tick)
        self._sprite_tick = tick
        self._sprite_dirty = True

    def _gif_ticks(self, keep=None):
        """One loop, in ticks, of everything animating in `keep` (instance
        indices), or in the whole view."""
        from gui.widgets import view_gif
        periods = [len(f) for f in self._flips if keep is None or f[0] in keep]
        for quad in self._sprite_quads:
            if (keep is None or quad.index in keep) and len(quad.steps) > 1:
                periods.append(sum(max(t, 1) for _p, t in quad.steps))
        if keep is None:
            periods += view_gif.animation_ticks(self)
        else:
            cluts = {r[1] for r in self.draw_ranges if r[0] in keep}
            flags = (self.model_data or {}).get("face_flags") or ()
            faces = {f for i in keep for f in range(self.instances[i].first_face,
                                                     self.instances[i].first_face
                                                     + self.instances[i].face_count)}
            windowed = any(flags[f] & rule.flag for f in faces if f < len(flags)
                           for rule in getattr(self, "window_rules", ()) or ())
            periods += view_gif.animation_ticks(self, cluts, windows=windowed)
        return view_gif.lcm(periods)

    def _rip(self, index, one=False):
        """[(RGBA image, ms)] of the selected row as a sprite rip - its own
        pixels, transparent - or None when it is not a sprite: a billboard's
        steps out of the atlas, or a recorded effect's screen-facing quads
        out of VRAM (formats/sprites/sprite_rip.py)."""
        from formats.sprites import sprite_rip
        from gui.level.level_scene import CLIP_HZ
        from formats.animation.clut_animation import TICK_HZ
        for quad in self._sprite_quads:
            if quad.index == index and quad.cards is not None:
                # Captured cards: laid out flat as the game's screen had them.
                polygons = (getattr(self.scene, "captured_billboards", {}) or {}).get(index)
                return sprite_rip.rip_polygons(polygons, getattr(self, "vram_raw_bytes", None),
                                               1000.0 / CLIP_HZ) if polygons else None
            if quad.index == index and quad.corners is None:
                return sprite_rip.rip_atlas(self._sprite_atlas, quad.steps,
                                            1000.0 / TICK_HZ)
        instance = self.instances[index]
        frames = getattr(instance, "flip_frames", ()) or (index,)
        polys = getattr(self.scene, "drawn_polys", {}) or {}
        found = []
        for number in frames:
            sources = self.instances[number].sources
            found.append(polys.get(sources[0][0], ()) if sources else ())
        if not any(found):
            return None
        if one:
            found = sprite_rip.follow_one(found)
            if found is None:
                return None
        return sprite_rip.rip_polygons(found, getattr(self, "vram_raw_bytes", None),
                                       1000.0 / CLIP_HZ, centred=one)

    def _save_rip(self, index, name):
        """Offer a sprite rip when the row is a sprite. True if that was
        chosen (and saved, or cancelled), False to record the view instead."""
        from PyQt6.QtWidgets import QFileDialog, QInputDialog
        from formats.sprites import sprite_rip
        frames = self._rip(index)
        if not frames:
            return False
        rip = _tr("Sprite rip - its own pixels, transparent background")
        single = _tr("Sprite rip of one of them - followed, centred")
        options = [rip]
        alone = self._rip(index, one=True)
        if alone:
            options.insert(0, single)
        options.append(_tr("The view - rendered in 3D, framed on it"))
        choice, ok = QInputDialog.getItem(
            self, _tr("Save GIF"), _tr("This row is a sprite. Save it as:"), options, 0, False)
        if not ok:
            return True
        if choice == single:
            frames = alone
        elif choice != rip:
            return False
        label = "".join(c if c.isalnum() or c in "._-" else "_"
                        for c in self.instances[index].label)
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Save sprite rip"), f"{name}_{index:03d}_{label}"[:80] + ".gif",
            "GIF image (*.gif)")
        if path:
            sprite_rip.save_gif(path, frames)
            print(f"wrote {path}: {len(frames)} frame(s)")
        return True

    def save_gif(self):
        """The selected row alone, framed, over one loop of whatever moves it
        - its recorded effect, its sprite, its palettes, UVs and cells - or
        the whole view when nothing is selected."""
        from gui.widgets import view_gif
        name = self.export_name or "level"
        index = self.selected
        if index is not None and self._save_rip(index, name):
            return
        if index is None:
            ticks = self._gif_ticks()
            frames = (view_gif.record(self, ticks, self._gif_tick) if ticks > 1 else [])
            self._gif_tick(0)
            view_gif.save(self, frames, name)
            return
        instance = self.instances[index]
        keep = {index, *getattr(instance, "flip_frames", ())}
        keep |= {i.index for i in self.instances
                 if getattr(i, "follow", None) and i.follow[0] in keep}
        ticks = self._gif_ticks(keep)
        if ticks <= 1:
            view_gif.save(self, [], name)
            return
        cc = self.camera_controls
        camera = (cc.camera_x, cc.camera_y, cc.camera_z, cc.camera_angle_h,
                  cc.camera_angle_v, getattr(cc, "orbit_distance", None))
        kept = (set(self.hidden_groups), self.show_markers, self.show_badges,
                self.show_background, self.show_collision)
        try:
            self.show_markers = self.show_badges = False
            self.show_background = self.show_collision = False
            self.set_hidden_groups({i.index for i in self.instances} - keep)
            self.selected = None
            self._build_selection()
            # Framed on every frame of it at once - a rising bubble leaves
            # its first frame's box.
            cc._glide = None
            self._walk_in_place = True
            self.frame_visible()
            glide = getattr(cc, "_glide", None)
            if glide:
                target = glide[1]
                cc.camera_x, cc.camera_y, cc.camera_z = target[:3]
                if len(target) == 5:
                    cc.camera_angle_h, cc.camera_angle_v = target[3:]
                cc.stop_glide()
            frames = view_gif.record(self, ticks, self._gif_tick)
        finally:
            self._walk_in_place = False
            (hidden, self.show_markers, self.show_badges, self.show_background,
             self.show_collision) = kept
            self.set_hidden_groups(hidden)
            self.selected = index
            self._build_selection()
            (cc.camera_x, cc.camera_y, cc.camera_z, cc.camera_angle_h,
             cc.camera_angle_v, distance) = camera
            if distance is not None:
                cc.orbit_distance = distance
            self._gif_tick(0)
            self.update()
        label = "".join(c if c.isalnum() or c in "._-" else "_" for c in instance.label)
        view_gif.save(self, frames, f"{name}_{index:03d}_{label}"[:80])

    def export_to_gltf(self):
        """Write the level out with everything standing where it does, one
        object per instance - the area, each placed object, each character
        posed as it is here, each chest and item - grouped the way the
        view colours them. What is hidden stays out, so a room exports on
        its own."""
        if not self.model_data or not self.model_data.get("vertices"):
            QMessageBox.warning(self, _tr("Nothing to export"), _tr("No level is loaded."))
            return
        path, unlit = export_dialog.ask_model_path(
            self, _tr("Save level"), self.export_name or "level", text=False)
        if not path:
            return
        try:
            written, groups = gltf_export.write_scene_glb(
                path, self.export_objects(), self.vram_raw_bytes,
                name=self.export_name or "level", unlit=unlit)
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write it:\n\n{0}").format(e))
            return
        QMessageBox.information(
            self, _tr("Exported"),
            _tr('Wrote {0} object(s) in {1} group(s), each on its own origin: models, sprites as cards, lines as edges, markers as empties.').format(written, groups))

    def export_objects(self):
        """Everything showing, for gltf_export.write_scene_glb: each instance
        on its own origin - split per actor and per file where its code
        built it out of several - the sprites as cards of the frame showing,
        the code-drawn lines per row, markers as empties, and the collision
        when it is on."""
        from gui.level.level_scene import game_state, view_point
        model = self.model_data or {}
        verts = self._positions() * UNIT_SCALE if model.get("vertices") else None
        out = []
        for instance in self.instances:
            if instance.index in self.hidden_groups:
                continue
            kind = selection_kind(instance)
            scene = getattr(instance, "scene", None)
            group = (_tr('Interior {0}').format(scene - 1) if kind == "room" and scene is not None
                     else _tr(EXPORT_GROUPS.get(kind, "Objects")))
            label = f"{instance.index:03d} {instance.label}"
            origin = ((0.0, 0.0, 0.0) if instance.role == "room"
                      else (instance.x, instance.y, instance.z))
            if instance.face_count and verts is not None:
                for suffix, spans, where in self._export_pieces(
                        instance, game_state, view_point):
                    out.append({"name": label + suffix, "group": group,
                                "origin": where or origin,
                                "model": self._export_model(instance, verts, spans)})
            elif instance.marked and not instance.drawn_as_sprite:
                out.append({"name": label, "group": _tr("Markers"), "origin": origin})
        out.extend(self._export_sprites())
        out.extend(self._export_lines())
        if self.show_collision and self.scene is not None:
            lines = self.scene.collision(self.view, self._room_bounds(),
                                         self.collision_options.style, self.part)
            for layer, points, colors in (
                    ("surface", lines.surface + lines.faint, lines.surface_colors + lines.faint_colors),
                    ("vertical", lines.vertical, lines.vertical_colors)):
                if points:
                    out.append({"name": _tr('collision {0}').format(layer), "group": _tr("Collision"),
                                "origin": (0.0, 0.0, 0.0), "lines": (points, colors)})
        return out

    def _export_pieces(self, instance, game_state, view_point):
        """[(name suffix, [(first vertex, count)], origin or None)]: the
        instance whole, or one piece per (actor, file) where it is several -
        a creature and the block it is frozen in come out apart."""
        whole = [("", [(instance.first_vertex, instance.vertex_count)], None)]
        spans, sources = instance.spans or (), instance.sources
        if not spans or len(spans) != len(sources):
            return whole
        owners = getattr(instance.assembly, "owners", None) or ()
        pieces = {}
        for number, span in enumerate(spans):
            if not span:
                continue
            owner = owners[number][0] if number < len(owners) else 0
            pieces.setdefault((owner, sources[number][0]), []).append((number, span))
        if len(pieces) < 2:
            return whole
        state = game_state(instance) if owners else None
        out = []
        for (_owner, file_id), members in pieces.items():
            number = members[0][0]
            if number < len(owners):
                suffix = f" / {owners[number][1]} id {file_id}"
                where = view_point(instance.assembly.owner_position(state, number))
            else:
                suffix, where = f" / id {file_id}", None
            out.append((suffix, [span for _n, span in members], where))
        return out

    def _export_model(self, instance, verts, spans):
        """A model dict out of the scene arrays for the vertices in `spans`."""
        model = self.model_data
        keep = [v for first, count in spans for v in range(first, first + count)]
        remap = {old: new for new, old in enumerate(keep)}
        faces, info = [], []
        for f in range(instance.first_face, instance.first_face + instance.face_count):
            face = model["faces"][f]
            if face[0] in remap:
                faces.append([remap[v] for v in face])
                info.append(model["texture_info"][f])
        return {"vertices": verts[keep].tolist(),
                "vertex_colors": [model["vertex_colors"][v] for v in keep],
                "texture_coords": [model["texture_coords"][v] for v in keep],
                "faces": faces, "texture_info": info}

    def _export_sprites(self):
        """Each pickup and sprite object as a card of the frame showing now."""
        atlas = self._sprite_atlas
        if atlas is None or not self.show_sprites:
            return []
        height, width = atlas.shape[:2]
        instances, out = self.instances, []
        for quad in self._sprite_quads:
            if (quad.index in self.hidden_groups
                    or (quad.pickup and not self.show_pickups)):
                continue
            placed = quad.frame_now(self._sprite_tick)
            if placed is None:
                continue
            at = instances[quad.index] if 0 <= quad.index < len(instances) else quad
            if quad.cards is not None:
                # A card each, at its own centre, sized to its corners' box.
                for n, (card, shift, offsets, _f) in enumerate(
                        quad.cards[quad.step_now(self._sprite_tick)]):
                    x0, x1 = int(round(card.u0 * width)), int(round(card.u1 * width))
                    y0, y1 = int(round(card.v0 * height)), int(round(card.v1 * height))
                    xs, ys = [o[0] for o in offsets], [o[1] for o in offsets]
                    if x1 <= x0 or y1 <= y0:
                        continue
                    out.append({
                        "name": f"{quad.index:03d} {getattr(at, 'label', 'sprite')} {n}",
                        "group": _tr("Sprites"),
                        "origin": (at.x + shift[0], at.y + shift[1], at.z + shift[2]),
                        "sprite": (atlas[y0:y1, x0:x1], max(xs) - min(xs),
                                   max(ys) - min(ys), -min(xs), max(ys))})
                continue
            x0, x1 = int(round(placed.u0 * width)), int(round(placed.u1 * width))
            y0, y1 = int(round(placed.v0 * height)), int(round(placed.v1 * height))
            if x1 <= x0 or y1 <= y0:
                continue
            units = quad.units
            out.append({
                "name": f"{quad.index:03d} {getattr(at, 'label', 'sprite')}",
                "group": _tr("Items") if getattr(at, "pickup", None) is not None else _tr("Sprites"),
                "origin": (at.x, at.y, at.z),
                "sprite": (atlas[y0:y1, x0:x1], placed.width * units,
                           placed.height * units, placed.origin_x * units,
                           placed.origin_y * units)})
        return out

    def _export_lines(self):
        """The code-drawn lines, one object per row that owns them."""
        owned = {}
        for line in self._visible_line_records():
            owned.setdefault(line.owner, []).append(line)
        out = []
        for owner, lines in owned.items():
            points = [p for line in lines for p in (line.a, line.b)]
            colors = [c for line in lines for c in (line.color_a, line.color_b)]
            instance = (self.instances[owner]
                        if owner is not None and owner < len(self.instances) else None)
            out.append({
                "name": (_tr('{0:03d} {1} lines').format(owner, instance.label) if instance is not None
                         else "lines"),
                "group": _tr("Lines"),
                "origin": ((instance.x, instance.y, instance.z)
                           if instance is not None else points[0]),
                "lines": (points, colors)})
        return out

    # --- GL -----------------------------------------------------------

    def initializeGL(self):
        super().initializeGL()
        self.marker_vao.create()
        self.marker_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.marker_cbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.selection_vao.create()
        self.selection_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.selection_cbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)

        self.background_program = gl_draw.ShaderProgram()
        self.background_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Vertex,
            """
            #version 330 core
            layout(location = 0) in vec2 corner;
            out vec2 screen;
            void main() {
                screen = corner;
                gl_Position = vec4(corner, 0.0, 1.0);
            }
            """)
        self.background_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Fragment,
            """
            #version 330 core
            in vec2 screen;
            out vec4 outColor;
            uniform sampler2D picture;
            // tan(half the field of view), across and up, so a screen
            // position can be turned back into the angle it looks along.
            uniform vec2 halfFov;
            // Where the camera is pointing, in degrees.
            uniform vec2 look;
            // How many degrees the picture covers, across and up.
            uniform vec2 span;

            void main() {
                // The angle this pixel looks along, which is what
                // decides where in the picture it lands: up at the top
                // of it, down at the bottom, and round it as you turn.
                //
                // Both terms are subtracted. The view matrix rotates the
                // world by +h about Y, which puts a point at world
                // azimuth t on screen at s = -(t + h - 180): so the
                // azimuth under a pixel is t = 180 - h - s, and the
                // picture has to run the same way round in BOTH terms.
                // Adding the screen term came out mirrored.
                float yaw = look.x - degrees(atan(screen.x * halfFov.x));
                float pitch = look.y - degrees(atan(screen.y * halfFov.y));
                vec2 uv = vec2(yaw / span.x, 0.5 + pitch / span.y);
                outColor = vec4(texture(picture, uv).rgb, 1.0);
            }
            """)
        if not self.background_program.link():
            print("Background shader failed:", self.background_program.log())
        self.background_vao.create()
        self.background_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        corners = np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype=np.float32)
        self.background_vao.bind()
        self.background_vbo.create()
        self.background_vbo.bind()
        self.background_vbo.allocate(corners.tobytes(), corners.nbytes)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.background_vao.release()

        self.sprite_program = gl_draw.ShaderProgram()
        self.sprite_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Vertex,
            """
            #version 330 core
            """ + depth_cue.GLSL + """
            layout(location = 0) in vec3 centre;
            layout(location = 1) in vec2 offset;
            layout(location = 2) in vec2 corner;
            out vec2 uv;
            out vec3 hazeModulation;
            uniform mat4 modelViewProjection;
            // The camera's own axes in world space, so a quad can be
            // turned to face it without a matrix per sprite.
            uniform vec3 right;
            uniform vec3 up;
            // A shift in NDC units: the selection outline's rings.
            uniform vec2 clipOffset;
            uniform bool outlineInstances;
            uniform vec2 outlineOffsets[32];
            void main() {
                uv = corner;
                vec3 at = centre + right * offset.x + up * offset.y;
                gl_Position = modelViewProjection * vec4(at, 1.0);
                hazeModulation = mix(vec3(1.0), hazeColor,
                    weatherOpacity * hazeAmount(at, gl_Position.w, 0));
                vec2 shift = clipOffset;
                if (outlineInstances) shift += outlineOffsets[gl_InstanceID];
                gl_Position.xy += shift * gl_Position.w;
            }
            """)
        self.sprite_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Fragment,
            """
            #version 330 core
            in vec2 uv;
            in vec3 hazeModulation;
            out vec4 outColor;
            uniform sampler2D atlas;
            uniform float blendWeight;
            // 0 every texel; 1 only those without the STP bit, opaque;
            // 2 only those with it, blended (psx_vram.STP_ALPHA).
            uniform int stpPass;
            uniform bool useFlat;
            uniform vec3 flatColor;
            void main() {
                vec4 texel = texture(atlas, uv);
                if (useFlat) {
                    if (texel.a < 0.5) discard;
                    outColor = vec4(flatColor, 1.0);
                    return;
                }
                // A sprite is a cutout, not a blend: the PSX draws these
                // with the transparent index simply not written, so a
                // hard test keeps the edges crisp and lets the depth
                // buffer sort them against the room.
                if (texel.a < 0.5) discard;
                // A semi-transparent draw blends only the texels whose
                // colour has its STP bit; the rest land opaque.
                bool stp = texel.a < 254.5 / 255.0;
                if ((stpPass == 1 && stp) || (stpPass == 2 && !stp)) discard;
                outColor = vec4(texel.rgb * hazeModulation, stpPass == 1 ? 1.0 : blendWeight);
            }
            """)
        if not self.sprite_program.link():
            print("Sprite shader failed:", self.sprite_program.log())
        self.sprite_vao.create()

    def _sync_sprite_atlas(self):
        if not self._sprite_atlas_dirty:
            return
        self._sprite_atlas_dirty = False
        if self.sprite_texture is not None:
            GL.glDeleteTextures([self.sprite_texture])
            self.sprite_texture = None
        atlas = self._sprite_atlas
        if atlas is None:
            return
        height, width = atlas.shape[:2]
        limit = int(GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE))
        if max(width, height) > limit:
            print(f"Sprite atlas {width}x{height} is over the GPU's {limit}; "
                  "sprites not drawn.", flush=True)
            return
        self.sprite_texture = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.sprite_texture)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, width, height, 0,
                        GL.GL_RGBA, GL.GL_UNSIGNED_BYTE,
                        np.ascontiguousarray(atlas).tobytes())
        for name, value in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST),
                            (GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST),
                            (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE),
                            (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, name, value)

    def _sync_sprites(self):
        """Lay this tick's frame of every pickup out as two triangles."""
        self._sync_sprite_atlas()
        if not self._sprite_dirty:
            return
        self._sprite_dirty = False
        by_blend = {None: [], 0: [], 1: [], 2: [], 3: []}
        instances = self.instances
        atlas_height, atlas_width = (self._sprite_atlas.shape[:2]
                                     if self._sprite_atlas is not None else (1, 1))
        # Which rows of by_blend each instance's sprites took, for the
        # selection outline.
        taken, current = [], None
        for quad in self._sprite_quads:
            if current is not None:
                taken.append((current[0], current[1], current[2],
                              len(by_blend[current[1]]) - current[2]))
            current = (quad.index, quad.blend, len(by_blend[quad.blend]))
            if (quad.index in self.hidden_groups
                    or (quad.pickup and not self.show_pickups)):
                continue
            placed = quad.frame_now(self._sprite_tick)
            if placed is None:
                continue
            if quad.cards is not None:
                # Each polygon as the game drew it, sheared or not, still
                # turned to the camera: offsets in its plane, not the world's.
                at = (instances[quad.index] if 0 <= quad.index < len(instances)
                      else quad)
                for card, shift, offsets, fractions in quad.cards[quad.step_now(self._sprite_tick)]:
                    # Each about its own centre, where it stands.
                    x, y, z = self._walked(np.array((at.x + shift[0], at.y + shift[1], at.z + shift[2]))
                                           / UNIT_SCALE, quad.index)
                    # Half a texel inside its picture: on the very edge the
                    # nearest texel can be the atlas's transparent padding,
                    # a see-through seam where A01's two steam puffs meet.
                    hu, hv = 0.5 / atlas_width, 0.5 / atlas_height
                    u0, u1 = card.u0 + hu, card.u1 - hu
                    v0, v1 = card.v0 + hv, card.v1 - hv
                    corners = [(ox / UNIT_SCALE, oy / UNIT_SCALE,
                                u0 + fu * (u1 - u0), v0 + fv * (v1 - v0))
                               for (ox, oy), (fu, fv) in zip(offsets, fractions)]
                    # The PSX's v0 v1 on top, v2 v3 below.
                    for n in ((0, 1, 2, 1, 3, 2) if len(corners) == 4 else (0, 1, 2)):
                        by_blend[quad.blend].append((x, y, z, *corners[n]))
                continue
            if quad.corners is not None:
                corners = self._corners(quad) * UNIT_SCALE
                by_blend[quad.blend].extend(self._stretched(corners, placed))
                continue
            # Live, so a dragged pickup - or an apple riding a seesaw -
            # takes its picture with it.
            at = (instances[quad.index] if 0 <= quad.index < len(instances)
                  else quad)
            x, y, z = self._walked(np.array((at.x, at.y, at.z)) / UNIT_SCALE, quad.index)
            units = quad.units / UNIT_SCALE
            left = -placed.origin_x * units
            right = (placed.width - placed.origin_x) * units
            top = placed.origin_y * units
            bottom = (placed.origin_y - placed.height) * units
            # Counter-clockwise seen from the camera, which is what GL
            # calls front-facing - wound the other way they are back
            # faces and vanish the moment culling is on.
            for ox, oy, u, v in ((left, top, placed.u0, placed.v0),
                                 (left, bottom, placed.u0, placed.v1),
                                 (right, bottom, placed.u1, placed.v1),
                                 (left, top, placed.u0, placed.v0),
                                 (right, bottom, placed.u1, placed.v1),
                                 (right, top, placed.u1, placed.v0)):
                by_blend[quad.blend].append((x, y, z, ox, oy, u, v))
        if current is not None:
            taken.append((current[0], current[1], current[2],
                          len(by_blend[current[1]]) - current[2]))
        rows, ranges = [], []
        for blend in (None, 0, 1, 2, 3):
            group = by_blend[blend]
            if group:
                ranges.append((blend, len(rows), len(group)))
                rows.extend(group)
        firsts = {blend: first for blend, first, _count in ranges}
        self._sprite_spans = {}
        for index, blend, start, count in taken:
            if count:
                self._sprite_spans.setdefault(index, []).append(
                    (firsts[blend] + start, count))
        if not rows:
            self.sprite_count = 0
            self._sprite_ranges = []
            return
        data = np.array(rows, dtype=np.float32)
        if not self.sprite_vao.isCreated():
            self.sprite_vao.create()
        self.sprite_vao.bind()
        for buffer, columns, location in ((self.sprite_vbo, (0, 3), 0),
                                          (self.sprite_obo, (3, 5), 1),
                                          (self.sprite_ubo, (5, 7), 2)):
            first, last = columns
            part = np.ascontiguousarray(data[:, first:last])
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            buffer.allocate(part.tobytes(), part.nbytes)
            GL.glEnableVertexAttribArray(location)
            GL.glVertexAttribPointer(location, last - first, GL.GL_FLOAT,
                                     GL.GL_FALSE, 0, None)
        self.sprite_vao.release()
        self.sprite_count = len(rows)
        self._sprite_ranges = ranges

    @staticmethod
    def _stretched(corners, placed):
        """Sprite rows for a picture stretched across four corners - the
        PSX's v0 v1 on top, v2 v3 below - once over the whole frame. A pair
        that meets in a point (a rope the game widens per frame) gets two
        crossed ribbons so it reads from any side."""
        c = [np.asarray(p, dtype=np.float64) / UNIT_SCALE for p in corners]
        uvs = ((placed.u0, placed.v0), (placed.u1, placed.v0),
               (placed.u0, placed.v1), (placed.u1, placed.v1))
        if np.allclose(c[0], c[1]) and np.allclose(c[2], c[3]):
            half = ROPE_HALF_WIDTH / UNIT_SCALE
            quads = [(c[0] - axis, c[0] + axis, c[2] - axis, c[2] + axis)
                     for axis in (np.array([half, 0.0, 0.0]), np.array([0.0, 0.0, half]))]
        else:
            quads = [tuple(c)]
        rows = []
        for v0, v1, v2, v3 in quads:
            for point, (u, v) in ((v0, uvs[0]), (v2, uvs[2]), (v3, uvs[3]),
                                  (v0, uvs[0]), (v3, uvs[3]), (v1, uvs[1])):
                rows.append((point[0], point[1], point[2], 0.0, 0.0, u, v))
        return rows

    def _camera_axes(self):
        """The camera's right and up, in world space.

        The view turns the world by the pitch about X and then the
        heading about Y, so its rows are where those axes point."""
        if self.views.ortho:
            from gui.level.view_layout import AXES
            return AXES[self.views.pane]
        h = math.radians(self.camera_controls.camera_angle_h)
        v = math.radians(self.camera_controls.camera_angle_v)
        right = (math.cos(h), 0.0, math.sin(h))
        up = (math.sin(v) * math.sin(h), math.cos(v),
              -math.sin(v) * math.cos(h))
        return right, up

    def _draw_between_passes(self):
        """The pickups, after the room's solid faces and before its blended
        ones: an apple inside AREA_09's ice is behind the ice, the way the
        game draws it, rather than floating in front of it."""
        if self.views.look[2] and not self.views.wire:
            self._draw_wireframe()
        # Upload first: the count is only known once they are.
        self._sync_sprites()
        if not self.sprite_count:
            return
        self.vao.release()
        self.draw_sprites()
        if self.shader_program.bind():
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.index_texture or 0)
            self.vao.bind()

    def _draw_wireframe(self):
        """The edges of everything drawn, in black over its own faces."""
        program = self.shader_program
        program.setUniformValue("useTextures", False)
        program.setUniformValue("useFlat", True)
        program.setUniformValue("flatColor", QVector3D(0., 0., 0.))
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
        GL.glEnable(GL.GL_POLYGON_OFFSET_LINE)
        GL.glPolygonOffset(-1., -1.)
        GL.glDepthMask(GL.GL_FALSE)
        try:
            self._draw_pass(transparent=False)
            self._draw_pass(transparent=True)
        finally:
            GL.glDepthMask(GL.GL_TRUE)
            GL.glPolygonOffset(0., 0.)
            GL.glDisable(GL.GL_POLYGON_OFFSET_LINE)
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
            program.setUniformValue("useFlat", False)
            program.setUniformValue("useTextures", self.texture_mode_enabled and bool(self.vram_raw_bytes))

    def draw_sprites(self):
        """The pickups, after the room so they sort against it."""
        self._sync_sprites()
        if not (self.sprite_count and self.sprite_texture is not None):
            return
        if not self.sprite_program.bind():
            return
        # A billboard is a picture, not a surface: it has no back to
        # cull, and it is turned to the camera every frame anyway.
        culling = GL.glIsEnabled(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_CULL_FACE)
        right, up = self._camera_axes()
        self.sprite_program.setUniformValue("modelViewProjection",
                                            self._model_view_projection())
        self.sprite_program.setUniformValue("right", QVector3D(*right))
        self.sprite_program.setUniformValue("up", QVector3D(*up))
        self.sprite_program.setUniformValue("atlas", 0)
        self._set_depth_cue(self.sprite_program)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.sprite_texture)
        self.sprite_vao.bind()
        was_blend = GL.glIsEnabled(GL.GL_BLEND)
        for blend, first, count in self._sprite_ranges:
            GL.glDisable(GL.GL_BLEND)
            GL.glDepthMask(GL.GL_TRUE)
            self.sprite_program.setUniformValue("blendWeight", 1.0)
            self.sprite_program.setUniformValue("stpPass", 0 if blend is None else 1)
            GL.glDrawArrays(GL.GL_TRIANGLES, first, count)
            if blend is None:
                continue
            GL.glEnable(GL.GL_BLEND)
            GL.glDepthMask(GL.GL_FALSE)
            self._set_blend(blend)
            self.sprite_program.setUniformValue("blendWeight", float(WEIGHTS[blend]))
            self.sprite_program.setUniformValue("stpPass", 2)
            GL.glDrawArrays(GL.GL_TRIANGLES, first, count)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glBlendEquation(GL.GL_FUNC_ADD)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        if was_blend:
            GL.glEnable(GL.GL_BLEND)
        else:
            GL.glDisable(GL.GL_BLEND)
        self.sprite_vao.release()
        self.sprite_program.release()
        if culling:
            GL.glEnable(GL.GL_CULL_FACE)

    @staticmethod
    def _upload_lines(arrays, vao, vbo, cbo):
        """Put one line overlay into its VAO, and say how many vertices
        it holds."""
        positions, colors = arrays
        if not vao.isCreated():
            vao.create()
        vao.bind()
        for buffer, array, location in ((vbo, positions, 0), (cbo, colors, 1)):
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            buffer.allocate(array.tobytes(), array.nbytes)
            GL.glEnableVertexAttribArray(location)
            GL.glVertexAttribPointer(location, 3, GL.GL_FLOAT, GL.GL_FALSE,
                                     0, None)
        vao.release()
        return positions.size // 3

    def _sync_lines(self):
        if self._marker_arrays is not None:
            self.marker_count = self._upload_lines(
                self._marker_arrays, self.marker_vao, self.marker_vbo,
                self.marker_cbo)
            self._marker_arrays = None
        if self._selection_arrays is not None:
            self.selection_count = self._upload_lines(
                self._selection_arrays, self.selection_vao, self.selection_vbo,
                self.selection_cbo)
            self._selection_arrays = None
        if self._code_line_arrays is not None:
            self.code_line_count = self._upload_lines(
                self._code_line_arrays, self.code_line_vao, self.code_line_vbo,
                self.code_line_cbo)
            self._code_line_arrays = None
        if self._code_blend_arrays is not None:
            self.code_blend_count = self._upload_lines(
                self._code_blend_arrays, self.code_blend_vao, self.code_blend_vbo,
                self.code_blend_cbo)
            self._code_blend_arrays = None

    def _sync_background(self):
        if not self._background_dirty:
            return
        self._background_dirty = False
        if self.background_texture is not None:
            GL.glDeleteTextures([self.background_texture])
            self.background_texture = None
        image = self._background_image
        if image is None:
            return
        height, width = image.shape[:2]
        self.background_texture = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.background_texture)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB, width, height, 0,
                        GL.GL_RGB, GL.GL_UNSIGNED_BYTE,
                        np.ascontiguousarray(image).tobytes())
        for name, value in (# The picture is PSX art: its pixels stay pixels.
                            (GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST),
                            (GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST),
                            # Repeats sideways as the camera turns. Vertical
                            # movement is bounded before sampling, with this
                            # clamp retained only as a rounding safeguard.
                            (GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT),
                            (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, name, value)

    def draw_backdrop(self):
        """The SMST viewer's hook: the area's background, drawn flat
        across the view after the clear and before anything else."""
        if self.views.ortho:
            self.views.grid()
            return
        # f_DrawCurrentAreaTilemapLayer skips the outdoor tilemap while
        # time is stopped. Leave the far geometry against black even in
        # the editor's light theme. The preview switch restores the BGMP.
        if (self.show_weather and getattr(self.scene, 'progress', None) == 'stopped'
                and self.scene.area_index in (0, 1, 2, 5, 6, 7, 8)
                and self.view in (None, 'all')):
            GL.glClearColor(0., 0., 0., 1.)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            return
        room = self.view is not None and self.view != "all"
        if self.show_background and not room and self._area_clear is not None:
            from game import sky_gradient
            # A04's tilemap is purified-only. The blue gradient is drawn
            # exclusively in the distant section past location 0x2B.
            if (self._background_image is None or
                    (self.scene.native_chunk == 8 and
                     not sky_gradient.ranch_gradient(self.camera_controls._eye(), self._sky_anchors))):
                GL.glClearColor(*(c / 255. for c in self._area_clear), 1.)
                GL.glClear(GL.GL_COLOR_BUFFER_BIT)
                return
        self._sync_background()
        if room or not self.show_background or self.background_texture is None:
            # Nothing behind the level: black rather than the model viewer's
            # grey, which looks like a background that failed to load - and
            # a room is always black, the sky outside is not in it. The
            # bright theme takes its light ground for an area.
            GL.glClearColor(*(theme.ROOM_VIEW if room
                              else theme.view_background((0.0, 0.0, 0.0))), 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            return
        height, width = self._background_image.shape[:2]
        if not self.background_program.bind():
            return
        # The picture is a tall strip - AREA_04's is 576 by 1152 - and
        # it is hung round the camera rather than pasted flat: its
        # height covers a whole look-up-to-look-down sweep, so the top
        # of it is the sky and the bottom the ground, and it repeats
        # sideways as the camera turns. How wide that makes one copy
        # follows from the picture's own shape, which is what keeps the
        # texels square instead of stretched.
        vertical = BACKGROUND_PITCH_SPAN * height / BACKGROUND_ROWS
        horizontal = vertical * width / max(height, 1)
        aspect = self.width() / max(self.height(), 1)
        half = math.tan(math.radians(FIELD_OF_VIEW) / 2)
        # How far the picture slides as the camera turns. Hung at the
        # camera's own rate it goes round nearly four times in one turn,
        # which is what makes it look like it is racing - so instead the
        # turn is scaled to put exactly one copy of it round the whole
        # circle. It still moves with the level rather than against it,
        # just at the pace a distant backdrop should.
        parallax = horizontal / 360.0
        pitch = clamped_background_pitch(
            self.camera_controls.camera_angle_v, vertical)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDepthMask(GL.GL_FALSE)
        self.background_program.setUniformValue(
            "halfFov", QVector2D(half * aspect, half))
        self.background_program.setUniformValue(
            "look", QVector2D(-self.camera_controls.camera_angle_h * parallax,
                              pitch))
        self.background_program.setUniformValue(
            "span", QVector2D(horizontal, vertical))
        self.background_program.setUniformValue("picture", 0)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.background_texture)
        self.background_vao.bind()
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
        self.background_vao.release()
        self.background_program.release()
        GL.glDepthMask(GL.GL_TRUE)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def paintGL(self):
        views = self.views
        self._paint_views()
        self.translation_gizmo.sync()
        if views.quad:
            r = views.rect(views.active)
            x, y, w, h = map(int, GL.glGetIntegerv(GL.GL_VIEWPORT))
            sx, sy = w/max(1, self.width()), h/max(1, self.height())
            GL.glEnable(GL.GL_SCISSOR_TEST)
            GL.glScissor(x+round(r.x()*sx), y+h-round((r.bottom()+1)*sy),
                         round(r.width()*sx), round(r.height()*sy))
        try:
            self.translation_gizmo.draw_gl()
        finally:
            if views.quad:
                GL.glDisable(GL.GL_SCISSOR_TEST)
        # Blending leaves holes in the alpha, which a picture of the window shows as wrong colours.
        GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_TRUE)
        GL.glClearColor(0., 0., 0., 1.)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)

    def _paint_views(self):
        self.views.paint()
        clouds=getattr(self,'native_clouds',None)
        if clouds is not None and self.views.weather is not None:
            self.views.draw_pane(5, clouds.draw_gl)
        # Share one depth read, and only request it once a symbol is on screen.
        self._symbol_depth = None
        self._sync_badges()
        self._sync_collider_ids()
        self._sync_warp_labels()

    def _visible_symbol_depth(self):
        if self._symbol_depth is None:
            self._symbol_depth = self._read_warp_depth()
        return self._symbol_depth

    def _pick_warp_label(self, x, y):
        """Pick only the text/door pixels actually visible in the last frame."""
        if not self.show_markers:
            return None
        for label in reversed(getattr(self, '_warp_text_widgets', ())):
            if label.warp_instance in self.hidden_groups:
                continue
            if ((not label.isHidden() and label.geometry().contains(int(x), int(y)))
                    or label.warp_symbol.contains(x, y)):
                return label.warp_instance
        return None

    def _read_warp_depth(self):
        """GPU-downsample depth before readback; refresh stationary views at 10 Hz."""
        key = (tuple(self._model_view_projection().data()), self.width(), self.height())
        now = time.monotonic()
        if (key == getattr(self, '_warp_depth_key', None)
                and now - getattr(self, '_warp_depth_time', 0) < 0.1):
            return self._warp_depth_image
        viewport = GL.glGetIntegerv(GL.GL_VIEWPORT)
        width, height = int(viewport[2]), int(viewport[3])
        small_width = min(320, width)
        small_height = max(1, round(height * small_width / max(width, 1)))
        read_fbo = int(GL.glGetIntegerv(GL.GL_READ_FRAMEBUFFER_BINDING))
        draw_fbo = int(GL.glGetIntegerv(GL.GL_DRAW_FRAMEBUFFER_BINDING))
        if not hasattr(self, '_warp_depth_fbo'):
            self._warp_depth_fbo = GL.glGenFramebuffers(1)
            self._warp_depth_buffer = GL.glGenRenderbuffers(1)
            self._warp_depth_size = None
        try:
            GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, self._warp_depth_fbo)
            if self._warp_depth_size != (small_width, small_height):
                GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, self._warp_depth_buffer)
                GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_DEPTH24_STENCIL8, small_width, small_height)
                GL.glFramebufferRenderbuffer(GL.GL_DRAW_FRAMEBUFFER, GL.GL_DEPTH_STENCIL_ATTACHMENT,
                                             GL.GL_RENDERBUFFER, self._warp_depth_buffer)
                GL.glDrawBuffer(GL.GL_NONE)
                self._warp_depth_size = small_width, small_height
            GL.glBlitFramebuffer(0, 0, width, height, 0, 0, small_width, small_height,
                                 GL.GL_DEPTH_BUFFER_BIT, GL.GL_NEAREST)
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self._warp_depth_fbo)
            GL.glReadBuffer(GL.GL_NONE)
            raw = GL.glReadPixels(0, 0, small_width, small_height, GL.GL_DEPTH_COMPONENT, GL.GL_FLOAT)
            depth = np.frombuffer(raw, np.float32).reshape(small_height, small_width) if isinstance(raw, bytes) else np.asarray(raw).reshape(small_height, small_width)
        finally:
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, read_fbo)
            GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, draw_fbo)
        self._warp_depth_key, self._warp_depth_time, self._warp_depth_image = key, now, depth
        return depth

    @staticmethod
    def _warp_text_opacity(distance):
        """Fade the destination label in between 8000 and 4000 game units."""
        amount = min(1.0, max(0.0, (8.0 - distance) / 4.0))
        return amount * amount * (3.0 - 2.0 * amount)

    def _sync_warp_labels(self):
        """Small doors, solid nearby and faded as a whole behind distant geometry."""
        widgets = getattr(self, '_warp_text_widgets', [])
        used = 0
        self._warp_easing = False
        if (self._warps and self.show_markers and self.scene is not None
                and not self.views.quad and self.views.mode != 6):
            mvp = np.array(self._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
            eye = np.asarray(self.camera_controls._eye())
            focal = np.linalg.norm(mvp[1, :3])
            clip = self._warp_points @ mvp.T
            visible = (clip[:, 3] > 0) & (np.abs(clip[:, :3]) <= clip[:, 3:4]).all(axis=1)
            for n in np.flatnonzero(visible):
                instance = self._warps[n]
                if instance.index in self.hidden_groups:
                    continue
                texts = instance.warp_labels
                origin = self._warp_points[n, :3]
                point = clip[n]
                ndc = point[:3] / point[3]
                # Compact symbols, capped at 32 pixels even at close range.
                height = symbol_size(focal, self.height(), point[3], 0.14, 32)
                if height < 3:
                    continue
                width = max(2, round(height * 30 / 36))
                x = round((ndc[0] + 1) * self.width() / 2)
                y = round((1 - ndc[1]) * self.height() / 2)
                distance = float(np.linalg.norm(origin - eye))
                # The selected warp fades with distance and obstruction like the rest, but is drawn
                # last (on top of the other warps) and a little brighter and bolder.
                chosen = instance.index == self.selected
                if used == len(widgets):
                    label = QLabel(self)
                    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    label.setStyleSheet('color: #ff4545; background: transparent; font-size: 11px;')
                    # Opacity is an effect, set before the label is ever shown: a stylesheet's
                    # alpha is applied late, which let the first frame draw at full strength.
                    effect = QGraphicsOpacityEffect(label)
                    effect.setOpacity(0.0)
                    label.setGraphicsEffect(effect)
                    label.warp_effect = effect
                    label.warp_symbol = Symbol(self)
                    widgets.append(label)
                label = widgets[used]
                label.warp_instance = instance.index
                symbol = label.warp_symbol
                fraction, opacity = symbol.place('warp', x - width // 2, y - height, width, height,
                                                 ndc[2] * 0.5 + 0.5, distance,
                                                 self._visible_symbol_depth(), bright=chosen)
                # Text follows the whole door's obstruction, rather than a
                # single centre pixel that can peek around an obstacle.
                if distance <= 8.0:
                    text_opacity = self._warp_text_opacity(distance) * (1.0 - fraction * (1.0 - opacity))
                    # Eased toward its target, so a change in what the depth read-back sees is a fade, not a jump.
                    target = 255.0 * text_opacity
                    shown = getattr(label, 'warp_shown', None)
                    if shown is None or getattr(label, 'warp_shown_for', None) != instance.index:
                        shown = target
                    elif abs(target - shown) > 1.0:
                        shown += max(-48.0, min(48.0, target - shown))
                        self._warp_easing = True
                    else:
                        shown = target
                    label.warp_shown, label.warp_shown_for = shown, instance.index
                    alpha = max(0, min(255, round(shown)))
                    style = ('color: #ff8282; background: transparent; font-size: 12px; font-weight: bold;'
                             if chosen else
                             'color: #ff4545; background: transparent; font-size: 11px;')
                    if label.styleSheet() != style:
                        label.setStyleSheet(style)
                    label.warp_effect.setOpacity(alpha / 255.0)
                    text = '\n'.join(texts)
                    # Text that would run off the right edge goes to the left of
                    # the door, and if neither side fits it is folded to the room there is.
                    room_right = self.width() - (x + width // 2 + 4) - 2
                    room_left = x - width // 2 - 4 - 2
                    # Measure once per text/style, not on every pixel of camera motion.
                    if getattr(label, 'warp_content', None) != (text, chosen):
                        label.warp_content = text, chosen
                        label.warp_wrap = None
                        label.setWordWrap(False)
                        label.setMinimumSize(0, 0)
                        label.setMaximumSize(16777215, 16777215)
                        label.setText(text)
                        label.adjustSize()
                        label.warp_size = label.size()
                    natural = label.warp_size.width()
                    room = max(room_right, room_left)
                    wrap = max(60, room) if natural > room else None
                    if wrap != label.warp_wrap:
                        label.warp_wrap = wrap
                        label.setWordWrap(wrap is not None)
                        if wrap is None:
                            label.setFixedSize(label.warp_size)
                        else:
                            label.setFixedWidth(wrap)
                            label.setFixedHeight(label.heightForWidth(wrap))
                    left = x + width // 2 + 4
                    if natural > room_right and room_left > room_right:
                        left = x - width // 2 - 4 - label.width()
                    label.move(left, y - height // 2 - label.height() // 2)
                    label.setVisible(alpha > 0)
                else:
                    label.hide()
                    label.warp_shown = None
                if chosen:
                    symbol.raise_(); label.raise_()
                used += 1
        for label in widgets[used:]:
            label.hide()
            label.warp_shown = None
            label.warp_symbol.hide()
        self._warp_text_widgets = widgets
        if self._warp_easing:
            QTimer.singleShot(16, self.update)

    def _badges(self):
        """[(instance index, its box's 8 corners as GL-unit xyzw, 'timed' | 'sign' | 'save')] for
        every timed instance, signpost and save point."""
        if self._badge_cache is None:
            out, positions = [], None
            resolver = getattr(self, 'sign_resolver', None)
            for instance in self.instances:
                if (instance.role == "room" or instance.flip is not None or instance.marker):
                    continue
                kind = "timed" if instance.timed else None
                handler = (instance.placement.handler if getattr(instance, "placement", None) is not None
                           else getattr(self.scene, "event_handlers", {}).get(instance.index))
                if kind is None and handler and save_points.is_save(getattr(self.scene, "overlay_data", None) or b"", handler):
                    kind = "save"
                if kind is None and resolver is not None:
                    try:
                        kind = "sign" if resolver(instance) is not None else None
                    except Exception:
                        kind = None
                if kind is None:
                    continue
                if instance.vertex_count:
                    if positions is None:
                        positions = self._positions()
                    verts = positions[instance.first_vertex:
                                      instance.first_vertex + instance.vertex_count]
                    (x0, y0, z0), (x1, y1, z1) = verts.min(axis=0), verts.max(axis=0)
                else:
                    box = self._instance_box(instance)
                    if box is None:
                        continue
                    x0, x1, y0, y1, z0, z1 = (v / UNIT_SCALE for v in box)
                corners = np.array([(x, y, z, 1.0) for x in (x0, x1)
                                    for y in (y0, y1) for z in (z0, z1)])
                out.append((instance.index, corners, kind))
            self._badge_cache = out
        return self._badge_cache

    def _sync_badges(self):
        """The pixel hourglass (timed), "!" (signpost) and floppy (save point) at the top right of
        each such instance, sized by distance and hidden behind geometry like the warp doors."""
        pool = self.__dict__.setdefault('_badge_symbols', [])
        used = 0
        badges = self._badges() if self.views.mode != 6 and not self.views.quad and self.show_badges and self.scene is not None else ()
        if badges:
            mvp = np.array(self._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
            eye = np.asarray(self.camera_controls._eye())
            focal = np.linalg.norm(mvp[1, :3])
            width, height = max(self.width(), 1), max(self.height(), 1)
            for index, corners, kind in badges:
                if index in self.hidden_groups:
                    continue
                points = corners
                if self._walkers:
                    points = corners.copy()
                    points[:, :3] = self._walked(corners[:, :3], index)
                clip = points @ mvp.T
                front = clip[:, 3] > 1e-6
                if not front.any():
                    continue
                ndc = clip[front, :3] / clip[front, 3:4]
                if (ndc[:, 0].max() < -1 or ndc[:, 0].min() > 1 or ndc[:, 1].max() < -1
                        or ndc[:, 1].min() > 1 or ndc[:, 2].min() > 1):
                    continue
                size = symbol_size(focal, height, float(np.mean(clip[front, 3])), 0.11, 26)
                if size < 3:
                    continue
                middle = ndc.mean(axis=0)
                x = round(((middle[0] + (min(ndc[:, 0].max(), 1.0) - middle[0]) * BADGE_REACH) + 1) * 0.5 * width)
                y = round((1 - ((middle[1] + (min(ndc[:, 1].max(), 1.0) - middle[1]) * BADGE_REACH) + 1) * 0.5) * height)
                if used == len(pool):
                    pool.append(Symbol(self))
                # Tested at the box's nearest corner, so the object does not hide its own badge.
                pool[used].place(kind, min(max(x - size // 2, 0), width - size),
                                 min(max(y - size // 2, 0), height - size), size, size,
                                 ndc[:, 2].min() * 0.5 + 0.5,
                                 float(np.linalg.norm(corners[:, :3].mean(axis=0) - eye)),
                                 self._visible_symbol_depth())
                used += 1
        for symbol in pool[used:]:
            symbol.hide()

    def _clut_from_vram(self, address, transparent=False):
        palette = super()._clut_from_vram(address, transparent)
        # Preserve STP even on opaque packets. Alpha 254 still sorts as
        # opaque, and the shader sets the output alpha independently.
        # A palette here is shared by semi and opaque faces, so it keeps STP
        # as alpha 128 (127 where the opaque draw must read 254, see the
        # shader's stpOpaque).
        if (depth_cue.uses_palette(getattr(self.scene, 'area_index', None), address)
                and len(self.vram_raw_bytes) >= address + 32):
            words = np.frombuffer(self.vram_raw_bytes, '<u2', 16, address)
            palette[words >= 0x8000, 3] = 127 if transparent else 254
        return palette

    def _set_depth_cue(self, program):
        profile = depth_cue.profile(self.scene) if self.show_weather else None
        if self.views.ortho or isinstance(self.view, int):
            profile = None
        program.setUniformValue('hazeMode', profile.mode if profile else 0)
        program.setUniformValue('hazeScale', float(self.haze_scale))
        program.setUniformValue('weatherOpacity', float(self.weather_opacity))
        if program is self.shader_program:
            program.setUniformValue('plainTextures', not self.views.look[1] and not self.views.wire)
            palette = profile.palette if profile else 0
            if palette == 4:
                # The same zone branch that draws the gradient skips
                # the depth-sorted palette moves but retains vertex cueing.
                from game import sky_gradient
                if sky_gradient.ranch_gradient(self.camera_controls._eye(), self._sky_anchors):
                    palette = 0
            program.setUniformValue('hazePalette', palette)
        if profile:
            program.setUniformValue('hazeRange', QVector2D(profile.start, profile.span))
            # Billboards sample palette RGB directly; model colours use
            # the existing packed-nibble / 9 scale in MDAT and SMST.
            color = profile.color
            if program is self.sprite_program:
                color = tuple(c * 9/8 for c in color)
            program.setUniformValue('hazeColor', QVector3D(*color))
            if profile.mode == 5:
                x, _, z = self.camera_controls._forward()
                program.setUniformValue('hazeForward', QVector2D(x, z).normalized())
            program.setUniformValue('hazeEye', QVector3D(*self.camera_controls._eye()))

    def _paint_level(self):
        self._sync_lines()
        self._upload_part_masks()
        textured = self.texture_mode_enabled
        # In a wire view the models are drawn as ever.
        self.texture_mode_enabled = self.views.wire or self.views.look[0]
        try:
            super().paintGL()
        finally:
            self.texture_mode_enabled = textured
        if not (self.model_data and self.draw_ranges):
            # Nothing was drawn, so the mid-pass hook never ran.
            self.draw_sprites()
        # Clean view (Num 6): no annotations, but selection and its handles stay.
        clean = self.views.shown == 6
        collision = not clean and self.show_collision and self.collision.has_lines()
        lines = not clean and self.show_lines and (self.code_line_count or self.code_blend_count)
        markers = not clean and self.show_markers and self.marker_count
        outlined = self.selected is not None and self.model_data
        if not (markers or self.selection_count or collision or lines
                or outlined):
            return
        if not self.shader_program.bind():
            return
        mvp = self._model_view_projection()
        self.shader_program.setUniformValue("modelViewProjection", mvp)
        self.shader_program.setUniformValue("useTextures", False)
        # Editor annotations, collision and selection handles stay readable.
        self.shader_program.setUniformValue('plainTextures', False)
        self.shader_program.setUniformValue('hazeMode', 0)
        self.shader_program.setUniformValue("alpha", 1.0)
        if collision:
            self.collision.draw(self.shader_program, mvp=mvp)
        if lines:
            gl_profile.set_line_width(MARKER_WIDTH)
            if self.code_line_count:
                self.code_line_vao.bind()
                GL.glDrawArrays(GL.GL_LINES, 0, self.code_line_count)
                self.code_line_vao.release()
            if self.code_blend_count:
                # A PSX semi-transparent line adds itself to the screen.
                blend = GL.glIsEnabled(GL.GL_BLEND)
                GL.glEnable(GL.GL_BLEND)
                GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)
                GL.glDepthMask(GL.GL_FALSE)
                self.code_blend_vao.bind()
                GL.glDrawArrays(GL.GL_LINES, 0, self.code_blend_count)
                self.code_blend_vao.release()
                GL.glDepthMask(GL.GL_TRUE)
                GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
                if not blend:
                    GL.glDisable(GL.GL_BLEND)
        if markers:
            gl_profile.set_line_width(MARKER_WIDTH)
            blend = GL.glIsEnabled(GL.GL_BLEND)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
            GL.glDepthMask(GL.GL_FALSE)
            self.marker_vao.bind()
            for func, alpha, fade in ((GL.GL_LESS, 1.0, 0.0), (GL.GL_GREATER, 0.5, 12.0)):
                GL.glDepthFunc(func)
                self.shader_program.setUniformValue("alpha", alpha)
                self.shader_program.setUniformValue("hiddenFadeRange", fade)
                GL.glDrawArrays(GL.GL_LINES, 0, self.marker_count)
            self.marker_vao.release()
            self.shader_program.setUniformValue("hiddenFadeRange", 0.0)
            self.shader_program.setUniformValue("alpha", 1.0)
            GL.glDepthFunc(GL.GL_LESS)
            GL.glDepthMask(GL.GL_TRUE)
            if not blend:
                GL.glDisable(GL.GL_BLEND)
        if self.selection_count:
            # Over everything, depth test off: what you have just picked
            # is often the thing behind the wall you are looking at.
            GL.glDisable(GL.GL_DEPTH_TEST)
            gl_profile.set_line_width(SELECTION_WIDTH)
            self.selection_vao.bind()
            GL.glDrawArrays(GL.GL_LINES, 0, self.selection_count)
            self.selection_vao.release()
            GL.glEnable(GL.GL_DEPTH_TEST)
        if not self.views.quad or self.views.pane == self.views.active:
            self._draw_selection_outline()
        gl_profile.set_line_width(1.0)
        self.shader_program.release()

    def show_status(self, text, done=False):
        """One line, top left; `done` lets it fade. See gui/level/status_stack.py."""
        self.status.show(text, done)

    def _place_labels(self):
        super()._place_labels()
        if getattr(self, "status", None) is not None:
            self.status.place()
        if getattr(self, "busy_ring", None) is not None:
            self.busy_ring.place()

    def _update_stats_label(self):
        """The SMST viewer counts parts; a level counts what stands in
        it, and how much of that we can actually draw."""
        if self.stats_label.isHidden():
            return
        instances = self.instances
        objects = [i for i in instances if i.role in ("object", "pickup")]
        drawn = sum(1 for i in objects if i.face_count)
        model = self.model_data or {}
        line = _tr("Objects: {0}/{1} placed  Tris: {2}  Quads: {3}").format(
            drawn, len(objects), model.get('tri_count', 0), model.get('quad_count', 0))
        moving = set(self.clut_animations) | set(self.uv_animations)
        if moving:
            what = []
            if self.clut_animations:
                what.append(_tr("{0} palette(s)").format(len(self.clut_animations)))
            if self.uv_animations:
                what.append(f"{len(self.uv_animations)} UV")
            line += "  " + _tr("Animated: {0}").format(", ".join(what))
            if self.anim_timer.isActive():
                line += _tr(', tick {0}').format(self.anim_tick)
        if self.face_mode:
            line += "\n" + (self.describe_face() or _tr("Click a triangle or quad to select it"))
        text = line + "\n" + self.camera_controls.status_text()
        # place_info can reorder and wrap the lines. Compare its original
        # input so animation-only repaints don't keep redoing the layout.
        if text != getattr(self.stats_label, 'arranged', (None,))[0]:
            self.stats_label.setText(text)
            self._place_labels()
