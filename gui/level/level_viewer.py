"""Draws a level: background, room and everything standing in it.

It builds on formats/models/smst_viewer.py, which already draws textured PSX polygons with the four
blend modes and animated palettes and UVs. Here a group is an instance with its own transform, and a
level adds three things:

    the background  the area's BGMP behind everything
    the markers     where an object stands whose model is not known
    picking         click an instance to select it, again for its part

See gui/level/level_scene.py for how the scene is put together.
"""

import ctypes
import math

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QColor, QIcon, QVector2D, QVector3D
from PyQt6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLVertexArrayObject
from PyQt6.QtWidgets import QStyle, QToolBar, QWidget

from game.simulation import walks
from game.visuals import depth_cue
from formats.audio import transport_icons
from gui.widgets.camera_controls import GLIDE_FRAMES, LEVEL_HEADING, LEVEL_PITCH, scene_of
from formats.models.smst_viewer import SMSTViewer, WEIGHTS
from gui.widgets import silhouette
from gui import gl_profile, gl_draw
from gui import theme
from gui.widgets import collision_overlay, polygon_pick
from gui.level.drawing.view_tags import TagOverlay
from dataclasses import replace
from gui.widgets.collision_options import CollisionOptions, add_menu_button
from gui.i18n import tr as _tr
from gui.i18n import N_
from gui.level.drawing.view_constants import (
    BADGE_HEIGHT,
    BADGE_WIDTH,
    MARKER_WIDTH,
    UNIT_SCALE,
    controls_text,
)
from gui.level.drawing.view_export import ViewExportMixin
from gui.level.drawing.view_picking import PickingMixin
from gui.level.drawing.view_labels import ViewLabelsMixin

# The selected instance's box, and the marker an unbound object gets.
SELECTION_WIDTH = 2.0

# A selection box is drawn in the colour of its instance (level_scene.instance_color), and the box
# around one part in white.
#
# An object with geometry gets a silhouette in the class colour instead (gui/widgets/silhouette.py).
PART_COLOR = (1.0, 1.0, 1.0)
# The object's own ring while one of its parts is picked.
PARENT_OUTLINE = (0.55, 0.55, 0.55)
PART_PAD = 6.0
# Half the width a stretched sprite quad gets when its corners meet in a
# line - kind 0x14's other branch writes them 4 either side.
ROPE_HALF_WIDTH = 4.0
# The resident handler of the winged save-point sign (writes the save spot, unlocks the warp destination).


def hourglass(x, y):
    """(triangle points, outline segment points) for a badge whose top left
    is at pixel (x, y), y counted up from the bottom."""
    w, h = BADGE_WIDTH, BADGE_HEIGHT
    top = [(x, y), (x + w, y), (x + w / 2, y - h / 2)]
    bottom = [(x + w / 2, y - h / 2), (x + w, y - h), (x, y - h)]
    edges = [p for tri in (top, bottom) for a, b in zip(tri, tri[1:] + tri[:1]) for p in (a, b)]
    return top + bottom, edges


# F frames the selection no closer than this, world units.
FRAME_MIN_RADIUS = 150.0

# The vertical field of view every view here draws with. Kept here as
# well as in paintGL's matrix because the background has to be hung at
# the same angles the geometry is seen through.
FIELD_OF_VIEW = 45.0

# How many degrees of looking up and down the background's full height covers, with the horizon in
# the middle. MORE degrees show less of the picture with bigger texels. This is for a strip
# BACKGROUND_ROWS tall; a shorter one covers less, so texels are the same size in every area.
BACKGROUND_PITCH_SPAN = 145.0
BACKGROUND_ROWS = 1152


def clamped_background_pitch(camera_pitch, vertical_span, field_of_view=FIELD_OF_VIEW):
    """Stop the background at its top and bottom edge. The camera can look further, but the picture
    stays at its last full view.
    """
    limit = max(vertical_span / 2.0 - field_of_view / 2.0, 0.0)
    return max(-limit, min(limit, float(camera_pitch)))


class LevelViewer(ViewLabelsMixin, PickingMixin, ViewExportMixin, SMSTViewer):
    """One area on screen, and what is picked out of it."""

    HAS_LOOKS = False
    shared_palettes = True
    IDS_BY_VIEW = True  # whether the Num views turn the collider IDs on and off

    # The index of the selected instance, or None.
    selection_changed = pyqtSignal(object)
    warp_requested = pyqtSignal(object)
    edit_requested = pyqtSignal(object)  # right-click Edit: the instance index
    # An instance was moved. Updates the panel's position boxes.
    instance_moved = pyqtSignal(object)
    # (instance, part) when a part of the selection is picked; part is None when the whole is
    # selected again.
    part_changed = pyqtSignal(object, object)
    face_changed = pyqtSignal(object)  # the selected triangle or quad, or None
    pickup_dropped = pyqtSignal(str, object)
    duplicate_requested = pyqtSignal(int)
    copy_requested = pyqtSignal(int)
    paste_requested = pyqtSignal(object)  # (drop point)
    delete_requested = pyqtSignal(int)
    geometry_requested = pyqtSignal(object)  # (point)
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
        self.opening = (0, False)  # arrival, whether to go right up to it: see open_level
        self._wire_rooms = set()
        self._area_clear, self._sky_anchors = None, ()
        from gui.level.drawing.translation_gizmo import TranslationGizmo

        self.translation_gizmo = TranslationGizmo(self)
        self.selected = None
        self.also = []  # rows of the other selected objects
        self._follow = None  # see group_begin()
        self.edit_starting.connect(self.group_begin)
        self._moving = None
        self._context_press = None
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        # The SMST viewer's grid is not used, because a level has a position for every part.
        self.spread = False
        self.spread_action.setVisible(False)
        self.export_action.setText(_tr("Export level as 3D model…"))
        self.gif_action.setText(_tr("Save level view as GIF…"))
        for action in self.toolbar.actions():
            if action.text() == _tr("Frame Model"):
                action.setText(_tr("Frame Level"))
                self.frame_action = action
        self.controls_label.setText(controls_text())
        # Keep Qt's font metrics, translation and wrapping, but never dirty the
        # main window's backing store for a change of camera coordinates.
        # QWidget.grab() prepares the layout of its containing window, even
        # when hidden. Give the two labels their own offscreen layout root.
        self._info_layout = QWidget(self, Qt.WindowType.Tool)
        self._info_layout.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self._info_layout.hide()
        for label in (self.stats_label, self.controls_label):
            label.setParent(self._info_layout)
            label.graphicsEffect().setEnabled(False)
            label.show()

        # Progress of a load, and the result of an edit.
        from gui.level.drawing.status_stack import StatusStack

        self.status = StatusStack(self)
        from gui.widgets.busy_ring import BusyRing

        self.busy_ring = BusyRing(self)

        # Simulation: the area as it runs in the game. Edit: a fast load without running actor code
        # or recording. New pickups can only be added in this mode.
        self.edit_mode = False
        self.mode_bar = QToolBar(self)
        self.mode_bar.setObjectName("viewerToolbar")
        self.mode_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        modes = QActionGroup(self)
        modes.setExclusive(True)
        self.preview_action = QAction(_tr("Simulation mode"), self)
        self.preview_action.setToolTip(
            _tr(
                "The area as in the running game: the code of every actor is run, and effects "
                "and idle poses are recorded. Slow to load; objects cannot be added in this mode."
            )
        )
        self.edit_action = QAction(_tr("Edit mode"), self)
        self.edit_action.setToolTip(
            _tr(
                "Edit everything in the level: move, change and duplicate objects, and add "
                "items, NPCs, enemies, signposts and warps from the palette. Geometry, music "
                "and weather are under Level settings."
            )
        )
        self.test_action = QAction(_tr("Test run"), self)
        self.test_action.setIcon(transport_icons.icon("play", QColor("#ffffff")))
        self.live_action = QAction(_tr("Live Reload"), self)
        self.live_action.setToolTip(_tr(
            "Put the changes into the running test: Tomba stays where he is. Starts a test if none is running."
        ))
        for action in (self.edit_action, self.test_action, self.live_action, self.preview_action):
            self.mode_bar.addAction(action)
        for action in (self.edit_action, self.preview_action):
            action.setCheckable(True)
            modes.addAction(action)
            self.mode_bar.widgetForAction(action).setProperty("mode", True)  # gui/theme.py: brighter when on
        self.mode_bar.setIconSize(QSize(12, 12))  # no taller than the text: all three line up
        self.edit_action.setChecked(True)
        self.mode_bar.widgetForAction(self.test_action).setProperty("run", True)  # gui/theme.py: green
        self.mode_bar.widgetForAction(self.test_action).setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        from gui.level.view_layout import ViewLayout

        self.info_action = QAction(_tr("Info and controls"), self, checkable=True)
        self.info_action.setToolTip(
            _tr("Object counts, camera position and the mouse controls along the bottom of the view.")
        )
        self.views = ViewLayout(self)
        self.test_action.setEnabled(False)
        self.edit_mode = True
        self.edit_action.toggled.connect(self._set_edit_mode)
        # Below the main toolbar row (index 0 in the base viewer's layout).
        self.layout().insertWidget(self.layout().indexOf(self.toolbar) + 1, self.mode_bar)
        # The Camera menu is under View - see gui/main_window/edit_menu.py.
        self.toolbar.removeAction(self.camera_action)
        # The toolbar buttons are in the View menu. The level tab's top row
        # (gui/level/level_panel.py) has the mode bar.
        self.toolbar.hide()

        self.gif_action.setToolTip(
            _tr(
                "Record one loop of the selected row (an effect, a sprite, palettes, UV strips "
                "or texture cells) as an animated GIF, without the rest of the level. If nothing "
                "is selected, the whole view is recorded."
            )
        )
        self.show_markers = True
        self.marker_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogInfoView), _tr("Symbols"), self
        )
        self.marker_action.setCheckable(True)
        self.marker_action.setChecked(True)
        self.marker_action.setToolTip(
            _tr(
                "Markers and lines drawn over the level: warp doors and their destinations, "
                "timed (hourglass), signpost (!) and save-point badges, markers for objects "
                "without a known model, and lines drawn by the actors' code (ropes, chains, "
                "fishing lines). This turns all of them on or off."
            )
        )
        self.marker_action.toggled.connect(self._toggle_markers)
        self.toolbar.insertAction(self.export_action, self.marker_action)

        self.show_background = True
        self.background_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DesktopIcon), _tr("Background"), self
        )
        self.background_action.setCheckable(True)
        self.background_action.setChecked(True)
        self.background_action.setToolTip(
            _tr(
                "Draw the area's background picture (BGMP) behind the room.\n\nThe picture is a "
                "tall strip around the camera: looking up shows its top and looking down shows "
                "its bottom. It repeats horizontally and keeps its proportions."
            )
        )
        self.background_action.toggled.connect(self._toggle_background)
        self.toolbar.insertAction(self.marker_action, self.background_action)

        from icons.icons import icon_DRWB

        self.drawmap_action = QAction(QIcon(icon_DRWB), "DRWA / DRWB", self)
        self.drawmap_action.setCheckable(True)
        self.drawmap_action.setEnabled(False)
        self.drawmap_action.setToolTip(
            _tr(
                "Simulate game visibility using the camera and drawmap cells. The camera pivot "
                "is used as Tomba's position. Applies to level geometry only."
            )
        )
        self.drawmap_action.toggled.connect(self._configure_drawmap)
        self.toolbar.insertAction(self.background_action, self.drawmap_action)
        for action in (self.texture_mode_action, self.colours_action, self.wireframe_action):
            action.toggled.connect(lambda _on: self.views.follow_ticks())
        self._drawmap = None
        self._drawmap_buffer = QOpenGLBuffer()
        self._drawmap_bound = False

        self.sprite_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView), _tr("Pickups"), self
        )
        self.sprite_action.setCheckable(True)
        self.sprite_action.setChecked(True)
        self.sprite_action.setToolTip(
            _tr(
                "Draw the crystals and apples. Fire, glare, steam and other sprite effects "
                "remain visible when this is off.\n\nThey are sprites from the bank shared by all "
                "areas, with an animation and palette for each reward - see "
                "gui/level/drawing/pickup_sprites.py. Chests are models and are not affected."
            )
        )
        self.sprite_action.toggled.connect(self._toggle_sprites)
        self.toolbar.insertAction(self.background_action, self.sprite_action)

        self.show_badges = True
        self.badge_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload),
            _tr("Timed", "viewport toggle"),
            self,
        )
        self.badge_action.setCheckable(True)
        self.badge_action.setChecked(True)
        self.badge_action.setToolTip(
            _tr(
                "Mark objects that depend on progress or time with an hourglass: they only "
                "appear after an event, or in one phase of a scene."
            )
        )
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
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveNetIcon), _tr("Show collision"), self
        )
        self.collision_action.setCheckable(True)
        self.collision_action.setChecked(True)
        self.collision_action.setToolTip(
            _tr("Draw the area's collision as lines. Click a line to see its record.")
        )
        self.collision_action.toggled.connect(self._toggle_collision)
        self.toolbar.insertAction(self.sprite_action, self.collision_action)
        self.collision_options = CollisionOptions.shared()
        self.collision_options.changed.connect(self._collision_style_changed)
        collision_menu = self.collision_options.menu(self)
        self.collision_edit_action = QAction(_tr("Edit collision…"), self)
        self.collision_edit_action.triggered.connect(lambda: self.collision_edit_requested.emit())
        self.collider_ids_action = QAction(_tr("Collider IDs"), self, checkable=True)
        self.collider_ids_action.setToolTip(
            _tr("Show the path number and type on every surface")
        )
        self.collider_ids_action.toggled.connect(self.set_collider_ids)
        self.collider_ids_action.triggered.connect(lambda on: on and self.collision_action.setChecked(True))
        self.collider_ids_action.setChecked(True)  # as in every Num 5 view
        self.collision_action.setIconVisibleInMenu(False)  # it would hide the tick
        collision_menu.insertActions(
            collision_menu.actions()[0],
            (self.collision_action, self.collider_ids_action, self.collision_edit_action),
        )
        self.collision_menu_action = add_menu_button(
            self.toolbar,
            collision_menu,
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
            before=self.sprite_action,
            text=N_("Collision"),
        )

        self.show_lines = True
        self.lines_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight),
            _tr("Lines", "viewport toggle"),
            self,
        )
        self.lines_action.setCheckable(True)
        self.lines_action.setChecked(True)
        self.lines_action.setToolTip(
            _tr(
                "Draw the lines made by the actors' code: ropes, chains, fishing lines.\n\nThey "
                "are not part of any model. The editor runs each actor's draw routine and reads "
                "the lines from its output - see game/simulation/actor_sim.py."
            )
        )
        self.lines_action.toggled.connect(self._toggle_lines)
        self.toolbar.insertAction(self.collision_action, self.lines_action)

        self.toolbar.removeAction(self.orbit_action)
        self.orbit_action.setToolTip(
            _tr(
                "Middle-drag orbits around the selected object instead of the middle of the view."
            )
        )
        self.orbit_action.setChecked(True)  # always on: no button for it
        # The badges and lines follow the one Symbols button; their own buttons are gone.
        self.toolbar.removeAction(self.orbit_view_action)  # a level is flown through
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
        self._badge_cache = None  # [(instance index, box corners)]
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
        self.part = None  # the part of the area shown, of scene.area_parts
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

        # The background has a separate shader program, because it is an ordinary RGB picture and
        # not indices with a palette.
        self.background_program = None
        self.background_vao = QOpenGLVertexArrayObject()
        self.background_vbo = QOpenGLBuffer()
        self.background_texture = None

        # The pickups drawn as billboards - see gui/level/drawing/pickup_sprites.py.
        self.show_sprites = True
        self.show_pickups = True
        self.sprite_vao = QOpenGLVertexArrayObject()
        self.sprite_vbo = QOpenGLBuffer()  # centres
        self.sprite_obo = QOpenGLBuffer()  # corner offsets
        self.sprite_ubo = QOpenGLBuffer()  # texture coordinates
        self.sprite_texture = None
        self.sprite_count = 0
        self._sprite_ranges = []
        self._sprite_atlas = None  # RGBA array, None for none
        self._sprite_atlas_dirty = False
        self._sprite_quads = []  # see set_sprites()
        self._flips = []  # see load_scene()
        self._flip_rows = []  # (head, frames, every one of them)
        self._walkers = {}  # row that goes about: where it was recorded, see _sync_walks()
        self._walk_kept, self._walk_now = {}, {}
        self._walk_in_place = False  # while one is recorded as a GIF
        self._sprite_tick = 0
        self._sprite_dirty = False
        self._background_image = None  # (h, w, 3) uint8, or None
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
        """Show a gui.level.level_scene.LevelScene. `frame` moves the camera back over the whole
        level; leave it off when the scene is only rebuilt after a change.
        """
        self._moving = None
        self._context_press = None
        self.unsetCursor()
        self.scene = scene
        from game.visuals import sky_gradient

        self._area_clear, self._sky_anchors = sky_gradient.backdrop_data(scene)
        # The frame instances of each recorded effect, in order. One is shown per tick.
        self._flips = [i.flip_frames for i in scene.instances if getattr(i, "flip_frames", ())]
        self._walkers = {
            i.index: (i.x, i.y, i.z, i.angle) for i in scene.instances if getattr(i, "walk", None) is not None
        }
        self._stood = {i.index: (i.x, i.y, i.z, i.angle) for i in scene.instances}
        self._walk_kept, self.carries = {}, {}
        self._flip_rows = [(f[0], f, frozenset(f)) for f in self._flips]
        # Whether any code-drawn line is a frame of a recorded clip: then the
        # lines are rebuilt as the clock steps (A08's ripple rings).
        self._line_flips = any(getattr(line, "period", None) for line in getattr(scene, "lines", None) or ())
        self.selected, self.also, self._follow = None, [], None
        self.hidden_groups = set()
        self.highlighted_group = None
        self.pose = None
        self.pose_pivots = None
        self.model_data = scene.build() if scene is not None else None
        self._wire_rooms = {
            i.index
            for i in self.instances
            if i.role == "room" or "EnvironmentActor" in (getattr(i, "label", "") or "")
        }
        from gui.level.drawing.drawmap_preview import REACH

        area = getattr(scene, 'area_index', None)
        self.drawmap_action.setEnabled(
            area is not None
            and 0 <= area < len(REACH)
            and bool(REACH[area])
            and any(room.get('entries') for _, room in getattr(scene, 'rooms', ()))
        )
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
            self._arrays, self.draw_ranges, self._clut_arrays, self._clut_transparency = prepared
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
            from gui.level.drawing.drawmap_preview import DrawmapPreview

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
                GL.glVertexAttrib1f(5, 0.0)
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
            luma = (
                (
                    77 * (image[..., 0] >> 3).astype(int)
                    + 150 * (image[..., 1] >> 3).astype(int)
                    + 29 * (image[..., 2] >> 3).astype(int)
                )
                >> 8
            ).astype(np.uint8) << 3
            image = np.dstack([luma, luma, luma]).astype(np.uint8)
        self._background_image = image
        self._background_dirty = True
        self.update()

    def set_sprites(self, atlas, quads):
        """Hang a set of billboards in the level.

        `atlas` is one RGBA array holding every frame, `quads` a list of
        (x, y, z, [Placed per tick-step], ticks per step, loops) in world
        units - what gui/level/drawing/pickup_sprites.py builds."""
        self._sprite_atlas = atlas
        self._sprite_atlas_dirty = True
        self._sprite_quads = list(quads)
        self._sprite_tick = 0
        self._sprite_dirty = True
        self.update()

    def advance_sprites(self, ticks=1):
        """Advance every pickup's animation, and redraw if a frame changed."""
        if not (self._sprite_quads or self._flips):
            return
        self._sprite_tick += ticks
        self._sprite_dirty = True
        if getattr(self, "_line_flips", False):
            self.rebuild_code_lines()
        self.update()

    @property
    def animating(self):
        """Whether the tick timer is needed: for a sprite with several steps, or a recorded effect."""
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
        """`carries` for this tick: every walker's visible pose, and the positions of its pieces."""
        from gui.level.scene.instance import game_state

        shown, self._walk_now = {}, {}
        tick = self._sprite_tick
        for index, home in self._walkers.items():
            i = self.instances[index]
            if (
                i.assembly is not i.walk.assembly
                or (i.x, i.y, i.z, i.angle) != home
                or len(i.flip_frames) != len(i.walk)
            ):
                continue  # an event has hold of it
            at = self.instances[i.flip_frames[tick % len(i.walk)]]
            state = (tick, self._walk_in_place)
            kept = self._walk_kept.get(index)
            if kept is None or kept[0] != state:
                rows = i.walk.carry(tick, *at.assembly._move(game_state(at)), UNIT_SCALE)
                if self._walk_in_place:
                    rows = walks.in_place(rows)
                ends = np.maximum.accumulate([sum(span) if span else 0 for span in at.spans])
                kept = self._walk_kept[index] = (
                    state,
                    rows,
                    (ends.astype(np.float32), rows[:-1].astype(np.float32)),
                )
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
        program.setUniformValue("flatColor", QVector3D(0.57, 0.81, 0.94))
        program.setUniformValue("alpha", 1.0)
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
        GL.glDepthMask(GL.GL_FALSE)
        try:
            for group, _, offset, count, *_ in self.draw_ranges:
                if group in rooms:
                    gl_draw.draw_elements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(offset))
        finally:
            GL.glDepthMask(GL.GL_TRUE)
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
            program.setUniformValue("useFlat", False)
            program.setUniformValue("useTextures", self.texture_mode_enabled and bool(self.vram_raw_bytes))

    def uv_offset_for(self, group_index, clut):
        """A UV animation moves only the room's own faces. Other things can use the same page and
        palette, such as the Water Temple's captured falls, which already have their own frames
        (see formats/animation/uv_anim.py).
        """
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
                run = self.instances[index].spans or ()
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
            self.shader_program.setUniformValue(
                f"{name}Spans[{number}]", QVector2D(float(first), float(count))
            )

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
        style = replace(
            self.collision_options.style, numbers=True, kinds=True
        )  # the names show or not on their own
        # The load worker built the default style's lines; any other is built here.
        lines = (
            getattr(self.scene, "_prepared_collision", {}).get(
                self.view if self.part is None else ('part', self.part)
            )
            if style == collision_overlay.IDS
            else None
        )
        if lines is None:
            lines = self.scene.collision(self.view, self._room_bounds(), style, self.part)
        self.collision.set(lines, UNIT_SCALE)
        self._collision_lines = lines

    def set_collider_ids(self, checked):
        self.show_collider_ids = checked
        self.update()

    def _sync_collider_ids(self, gpu=False):
        lines = getattr(self, "_collision_lines", None)
        overlay = self.__dict__.get("_tag_overlay")
        if (
            self.views.mode == 6
            or self.views.quad
            or not self.show_collider_ids
            or not self.show_collision
            or self.scene is None
            or not getattr(lines, 'labels', None)
        ):
            if overlay is not None:
                overlay.hide()
            return
        if overlay is None:
            overlay = self._tag_overlay = TagOverlay(self)
        mvp = self._label_matrix()
        overlay.sync(
            lines.labels,
            UNIT_SCALE,
            mvp,
            max(self.width(), 1),
            max(self.height(), 1),
            None if gpu else self._visible_symbol_depth,
            collision_overlay.BURIED / UNIT_SCALE,
            gpu=gpu,
        )

    def set_face_mode(self, checked):
        self.face_mode = checked
        self.selected_face = None
        self.face_changed.emit(None)
        self._build_selection()
        self._update_stats_label()
        self.update()

    def _select_face(self, face):
        """In face mode, also select the clicked triangle or quad and show its number."""
        if not self.face_mode:
            return
        polygons = (self.model_data or {}).get("polygons") or ()
        self.selected_face = None
        if face is not None:
            self.selected_face = next(
                (p for p in polygons if 0 <= face - p["first_face"] < p["face_count"]), None
            )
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
        self._code_line_arrays = self._line_arrays([l for l in lines if not getattr(l, "blended", False)])
        self._code_blend_arrays = self._line_arrays([l for l in lines if getattr(l, "blended", False)])

    @staticmethod
    def _line_arrays(lines):
        return (
            np.array([p for l in lines for p in (l.a, l.b)], dtype=np.float32).reshape(-1, 3) / UNIT_SCALE,
            np.array([c for l in lines for c in (l.color_a, l.color_b)], dtype=np.float32).reshape(-1, 3),
        )

    def _room_bounds(self):
        """{scene: (low, high)} round each room's instances, world units."""
        verts = self._positions() * UNIT_SCALE
        found = {}
        for instance in self.instances:
            scene = getattr(instance, "scene", None)
            if scene is None:
                continue
            if instance.vertex_count:
                points = verts[instance.first_vertex : instance.first_vertex + instance.vertex_count]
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
            self.views.zoom(p, (event.angleDelta().y() or event.pixelDelta().y()) / 120.0)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        if (
            event.modifiers() == Qt.KeyboardModifier.KeypadModifier
            and Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9
        ):
            self.views.choose(event.key() - Qt.Key.Key_0)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.translation_gizmo.drag is not None:
            self.translation_gizmo.cancel()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._moving is not None:
            self._finish_move(cancel=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_F and not event.isAutoRepeat():
            self.frame_selection()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.isAutoRepeat():
            # Enter on a selected warp goes to where it leads (a menu if it has several).
            chosen = (
                self.instances[self.selected]
                if self.selected is not None and self.selected < len(self.instances)
                else None
            )
            destinations = getattr(chosen, 'warp_destinations', ()) if chosen is not None else ()
            if destinations:
                self.warp_requested.emit(destinations[0] if len(destinations) == 1 else None)
                event.accept()
                return
        super().keyPressEvent(event)

    def _orbit_target(self):
        """The selection's centre in view units if Orbit selection is on, otherwise None."""
        if not self.orbit_action.isChecked():
            return None
        box = self._selection_box()
        if box is None:
            return None
        x0, x1, y0, y1, z0, z1 = box
        return ((x0 + x1) / 2 / UNIT_SCALE, (y0 + y1) / 2 / UNIT_SCALE, (z0 + z1) / 2 / UNIT_SCALE)

    def _selection_box(self):
        """(x0, x1, y0, y1, z0, z1) around the selection or its picked part, or None."""
        face = self.selected_face
        if face is not None and self._pick_vertices is not None:
            ring = (
                self._pick_vertices[face["first_vertex"] : face["first_vertex"] + face["vertex_count"]]
                * UNIT_SCALE
            )
            (x0, y0, z0), (x1, y1, z1) = ring.min(axis=0), ring.max(axis=0)
            return x0, x1, y0, y1, z0, z1
        if self.selected is None or self.selected >= len(self.instances):
            return None
        instance = self.instances[self.selected]
        box = self._part_box(instance, self.selected_part) or self._instance_box(instance)
        if box is None and instance.vertex_count:
            verts = (
                self._positions()[instance.first_vertex : instance.first_vertex + instance.vertex_count]
                * UNIT_SCALE
            )
            low, high = verts.min(axis=0), verts.max(axis=0)
            box = (low[0], high[0], low[1], high[1], low[2], high[2])
        return box

    def frame_selection(self):
        """Move the camera to the selection or its picked part, with the same angle."""
        box = self._selection_box()
        if box is None:
            return
        x0, x1, y0, y1, z0, z1 = box
        centre = ((x0 + x1) / 2 / UNIT_SCALE, (y0 + y1) / 2 / UNIT_SCALE, (z0 + z1) / 2 / UNIT_SCALE)
        if self.selected is not None:
            centre = tuple(map(float, self._walked(np.array(centre), self.selected)))
        radius = max(math.dist((x0, y0, z0), (x1, y1, z1)) / 2, FRAME_MIN_RADIUS) / UNIT_SCALE
        self.views.frame(centre, radius * 1.25)
        self.camera_controls.glide_to(centre, radius)

    def frame_visible(self, heading=LEVEL_HEADING):
        """Move the camera to what is visible, for example a room without the area around it."""
        if not self.model_data:
            return
        verts = self._positions()
        points = []
        for instance in self.instances:
            if instance.index in self.hidden_groups:
                continue
            if instance.vertex_count:
                points.append(verts[instance.first_vertex : instance.first_vertex + instance.vertex_count])
            elif instance.role != "room":
                points.append(np.array([[instance.x, instance.y, instance.z]], dtype=np.float32) / UNIT_SCALE)
        found = scene_of(np.concatenate(points)) if points else None
        if found is None:
            # An empty room, so the camera is not moved.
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
        self._marker_arrays = (
            self.scene.markers(self.hidden_groups) if self.scene else (np.zeros(0, np.float32),) * 2
        )
        positions, colors = self._marker_arrays
        self._marker_arrays = (positions / UNIT_SCALE, colors)

    # --- geometry -----------------------------------------------------

    def _positions(self):
        """Every vertex in GL units, with its instance's transform applied. Replaces the spread and
        pose of the SMST viewer.
        """
        if self.scene is None or not self.model_data:
            return np.zeros((0, 3), dtype=np.float32)
        return self.scene.positions(self.model_data) / UNIT_SCALE

    def refresh_moving(self, indices):
        """Update only the vertices of these instances, for playback. Picking and the selection box
        are updated on the next refresh_instance().
        """
        model = self.model_data
        if self.scene is None or not model or self._arrays is None:
            return
        rest = getattr(self, "_rest_vertices", None)
        cache = getattr(self, "_moving_positions", None)
        if (
            cache is None
            or rest is None
            or len(cache) != len(model["vertices"])
            or getattr(self, "_moving_model", None) is not model["vertices"]
        ):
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

    def chosen(self):
        """The rows of all selected objects, the one the panel shows first."""
        return [] if self.selected is None else [self.selected, *self.also]

    def toggle(self, index):
        """Ctrl+click: add an object to the selection or take it out."""
        if index is None or not 0 <= index < len(self.instances) or self.instances[index].role == "room":
            return
        rows = [i for i in self.chosen() if self.instances[i].role != "room"]
        rows = [i for i in rows if i != index] if index in rows else [index, *rows]
        self.select(rows[0] if rows else None, rows[1:])

    def group_begin(self):
        """Remember where the selected objects are: until group_end() the others follow the first."""
        self._follow = None
        if not self.also or self.selected is None:
            return
        first, held = self.instances[self.selected], {}
        for index in self.also:
            i = self.instances[index]
            if i.movable and not i.authored and i.pickup_parent not in (self.selected, *self.also):
                held[index] = i.x, i.y, i.z, i.angle, i.pickup and i.pickup.plane
        self._follow = (first.x, first.y, first.z), held

    def group_end(self):
        self._follow = None

    def _bring_group(self, index):
        """Move the other selected objects by as much as the first one moved since group_begin()."""
        if self._follow is None or index != self.selected:
            return
        start, held = self._follow
        first = self.instances[index]
        dx, dy, dz = (now - was for now, was in zip((first.x, first.y, first.z), start))
        for row, (x, y, z, angle, plane) in held.items():
            i, target = self.instances[row], (x + dx, y + dy, z + dz)
            if max(map(abs, target)) > 32767:
                continue
            i.x, i.y, i.z, i.angle = x, y, z, angle
            if i.pickup is not None:
                i.pickup.plane = plane
                try:
                    if dx or dz:
                        self.scene.move_pickup(i, (target[0], y, target[2]))
                    if dy:
                        self.scene.move_pickup(i, target, axis="vertical")
                except ValueError:
                    pass  # no path there: it stays
                self.scene._move_pickup_contents(i)
            else:
                i.x, i.y, i.z = target
            i.to_record()
            self._bring_companions(row)

    def _corners(self, quad):
        """A captured card's corners, GL units, where its row has them now."""
        row = self.instances[quad.index] if 0 <= quad.index < len(self.instances) else None
        corners = getattr(row, "quad", None) or quad.corners
        return self._walked(np.asarray(corners, dtype=np.float64) / UNIT_SCALE, quad.index)

    def refresh_instance(self, index=None):
        """Update after an instance was moved. Fast, because only the vertices change, like a pose
        in the SMST viewer.
        """
        self._bring_companions(index)
        self._bring_group(index)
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
        from game.simulation import entry_camera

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
        self.camera_controls.glide_shot(
            aim,
            heading,
            min(max(pitch + 10.0, 15.0), 40.0),
            min(max(distance * 1.3, 2.0), 4.0),
            frames=frames,
        )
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

    def select(self, index, also=()):
        """Select one object, and with `also` more of them (chosen())."""
        if index is not None and not 0 <= index < len(self.instances):
            index = None
        self.selected = index
        self.also = [i for i in also if i != index and 0 <= i < len(self.instances)] if index is not None else []
        self._follow = None
        self.selected_part = None
        self.selected_face = None
        self._part_exact = False
        self._build_selection()
        self.update()
        self.face_changed.emit(None)
        self.selection_changed.emit(index)

    def _build_selection(self):
        """A box around each selected instance, in its class's colour, and a white one around the
        picked part. Drawn over everything, so that it is visible behind walls.
        """
        positions, colors = [], []
        for instance in [self.instances[i] for i in self.chosen() if i < len(self.instances)]:
            outlined = (
                self._outline_ranges(instance)
                or self._outline_sprites(instance)
                or any(q.index == instance.index for q in self._sprite_quads)
            )
            box = None if outlined else self._instance_box(instance)
            if box is not None:
                from gui.level.scene.instance import instance_color

                self._box_lines(box, instance_color(instance), positions, colors)
            part = self._part_box(instance, self.selected_part) if instance.index == self.selected else None
            if part is not None and not self._outline_ranges(instance):
                self._box_lines(part, PART_COLOR, positions, colors)
        face = self.selected_face
        if face is not None and self._pick_vertices is not None:
            ring = [
                tuple(v * UNIT_SCALE)
                for v in self._pick_vertices[
                    face["first_vertex"] : face["first_vertex"] + face["vertex_count"]
                ]
            ]
            for n, corner in enumerate(ring):
                positions.extend(corner)
                positions.extend(ring[(n + 1) % len(ring)])
                colors.extend((1.0, 1.0, 0.2) * 2)
        self._selection_arrays = (
            np.array(positions, dtype=np.float32) / UNIT_SCALE,
            np.array(colors, dtype=np.float32),
        )

    def _outline_ranges(self, instance):
        """The draw ranges (group, clut, offset, count) of an instance's faces, used for its
        outline. Empty for a room or a marker.
        """
        if instance.role == "room":
            return []
        return [(r[0], r[1], r[2], r[3]) for r in self.draw_ranges if r[0] == instance.index and r[3]]

    def _outline_sprites(self, instance):
        """The (first row, count) runs of an instance's visible billboards, such as a crystal or an
        apple.
        """
        return list((getattr(self, "_sprite_spans", None) or {}).get(instance.index, ()))

    def _selected_part_spans(self, instance):
        """The vertex runs of the picked part, or of the actor's pieces if it was picked in the
        view. [] if none is picked.
        """
        part = self.selected_part
        spans = instance.spans or ()
        if part is None or not 0 <= part < len(spans):
            return []
        members = [part] if getattr(self, "_part_exact", False) else self.sub_object(instance, part)
        return [tuple(spans[n]) for n in members if 0 <= n < len(spans) and spans[n]]

    def _frame_shown(self, instance):
        """The instance standing for `instance` this tick: a recorded animation
        is a run of instances shown one at a time."""
        for _head, frames, every in self._flip_rows:
            if instance.index in every:
                return self.instances[frames[self._sprite_tick % len(frames)]]
        return instance

    def _draw_selection_outline(self):
        for index in reversed(self.chosen()):
            self._ring_object(index)

    def _ring_object(self, index):
        """A selected object's silhouette ringed in its class colour, over
        everything: faces (cut-out texels left out) and billboards alike are
        masked into the stencil, then redrawn shifted every way outside it.
        With a part picked the object is ringed in grey and the part in
        its colour. Needs the mesh shader bound with the matrix set."""
        if index >= len(self.instances):
            return
        instance = self.instances[index]
        if instance.index in self.hidden_groups:
            return
        instance = self._frame_shown(instance)
        ranges = self._outline_ranges(instance)
        sprites = self._outline_sprites(instance)
        if not (ranges or sprites):
            return
        from gui.level.scene.instance import instance_color

        mesh, billboard = self.shader_program, self.sprite_program
        textured = self.texture_mode_enabled and bool(self.vram_raw_bytes) and self.index_texture is not None
        camera = self._camera_axes()
        part_spans = self._selected_part_spans(instance) if ranges and index == self.selected else []
        state = {"colour": QVector3D(*instance_color(instance)), "keep": []}

        offsets = silhouette.offsets(self.width(), self.height())

        def draw_mesh(instanced):
            if not ranges or not mesh.bind():
                return
            mesh.setUniformValue("useFlat", True)
            mesh.setUniformValue("flatColor", state["colour"])
            mesh.setUniformValue("useTextures", textured)
            mesh.setUniformValue("texelClass", 0)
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
                    GL.glDrawElementsInstanced(
                        GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(first), len(offsets)
                    )
                else:
                    gl_draw.draw_elements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(first))
            self.vao.release()
            self._set_carry(None)
            self._set_spans("keep", [])
            mesh.setUniformValue("useFlat", False)
            mesh.setUniformValue("clipOffset", QVector2D(0.0, 0.0))
            mesh.setUniformValue("outlineInstances", False)
            mesh.release()

        def draw_billboards(instanced):
            if not sprites or part_spans or self.sprite_texture is None or not billboard.bind():
                return
            right, up = camera
            billboard.setUniformValue("modelViewProjection", self._model_view_projection())
            billboard.setUniformValue("right", QVector3D(*right))
            billboard.setUniformValue("up", QVector3D(*up))
            billboard.setUniformValue("atlas", 0)
            billboard.setUniformValue("useFlat", True)
            billboard.setUniformValue("flatColor", state["colour"])
            billboard.setUniformValue("outlineInstances", instanced)
            if instanced:
                billboard.setUniformValueArray("outlineOffsets", offsets)
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.sprite_texture)
            self.sprite_vao.bind()
            for first, count in sprites:
                if instanced:
                    GL.glDrawArraysInstanced(GL.GL_TRIANGLES, first, count, len(offsets))
                else:
                    GL.glDrawArrays(GL.GL_TRIANGLES, first, count)
            self.sprite_vao.release()
            billboard.setUniformValue("useFlat", False)
            billboard.setUniformValue("clipOffset", QVector2D(0.0, 0.0))
            billboard.setUniformValue("outlineInstances", False)
            billboard.release()

        def draw(instanced):
            draw_mesh(instanced)
            draw_billboards(instanced)

        def ring(colour, keep):
            state["colour"], state["keep"] = colour, keep
            silhouette.ring(draw)

        with silhouette.stencil():
            if part_spans:
                ring(QVector3D(*PARENT_OUTLINE), [])
                ring(QVector3D(*instance_color(instance)), part_spans)
            else:
                ring(QVector3D(*instance_color(instance)), [])
        # The caller finishes with the mesh shader bound.
        mesh.bind()
        gl_draw.check_errors()

    @staticmethod
    def _box_lines(box, color, positions, colors):
        x0, x1, y0, y1, z0, z1 = box
        corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        for a, b in (
            (0, 1),
            (0, 2),
            (0, 4),
            (1, 3),
            (1, 5),
            (2, 3),
            (2, 6),
            (3, 7),
            (4, 5),
            (4, 6),
            (5, 7),
            (6, 7),
        ):
            positions.extend(corners[a])
            positions.extend(corners[b])
            colors.extend(color)
            colors.extend(color)

    @staticmethod
    def sub_object(instance, part):
        """The pieces drawn by the same actor as piece `part` (a chest and its ice cube, the frozen
        Toradako), or only that piece.
        """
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
        pieces = [
            positions[spans[n][0] : spans[n][0] + spans[n][1]]
            for n in ([part] if getattr(self, "_part_exact", False) else self.sub_object(instance, part))
            if 0 <= n < len(spans) and spans[n]
        ]
        verts = np.concatenate(pieces) * UNIT_SCALE if pieces else np.zeros((0, 3))
        if not len(verts):
            return None
        low, high = verts.min(axis=0), verts.max(axis=0)
        return (
            low[0] - PART_PAD,
            high[0] + PART_PAD,
            low[1] - PART_PAD,
            high[1] + PART_PAD,
            low[2] - PART_PAD,
            high[2] + PART_PAD,
        )

    def select_part(self, part, exact=False):
        """Pick one source of the selected instance. `exact` draws the box around that source only
        and not around its actor, for example for a door that is part of an interior.
        """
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
                instance.first_vertex : instance.first_vertex + instance.vertex_count
            ] * UNIT_SCALE
            low, high = verts.min(axis=0), verts.max(axis=0)
            pad = max(20.0, float(np.max(high - low)) * 0.06)
            return (low[0] - pad, high[0] + pad, low[1] - pad, high[1] + pad, low[2] - pad, high[2] + pad)
        r = 110.0
        return (
            instance.x - r,
            instance.x + r,
            instance.y - r,
            instance.y + r * 2,
            instance.z - r,
            instance.z + r,
        )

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

    # --- GL -----------------------------------------------------------

    def initializeGL(self):
        super().initializeGL()
        self._overlay_gl = gl_draw.overlay_functions()
        self._label_pass = None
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
            """,
        )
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
            """,
        )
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
            """
            + depth_cue.GLSL
            + """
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
            """,
        )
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
            """,
        )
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
            print(
                f"Sprite atlas {width}x{height} is over the GPU's {limit}; " "sprites not drawn.", flush=True
            )
            return
        self.sprite_texture = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.sprite_texture)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        GL.glTexImage2D(
            GL.GL_TEXTURE_2D,
            0,
            GL.GL_RGBA,
            width,
            height,
            0,
            GL.GL_RGBA,
            GL.GL_UNSIGNED_BYTE,
            np.ascontiguousarray(atlas).tobytes(),
        )
        for name, value in (
            (GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST),
            (GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST),
            (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE),
            (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE),
        ):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, name, value)

    def _sync_sprites(self):
        """Lay this tick's frame of every pickup out as two triangles."""
        self._sync_sprite_atlas()
        if not self._sprite_dirty:
            return
        self._sprite_dirty = False
        by_blend = {None: [], 0: [], 1: [], 2: [], 3: []}
        instances = self.instances
        atlas_height, atlas_width = self._sprite_atlas.shape[:2] if self._sprite_atlas is not None else (1, 1)
        # Which rows of by_blend each instance's sprites took, for the
        # selection outline.
        taken, current = [], None
        for quad in self._sprite_quads:
            if current is not None:
                taken.append((current[0], current[1], current[2], len(by_blend[current[1]]) - current[2]))
            current = (quad.index, quad.blend, len(by_blend[quad.blend]))
            if quad.index in self.hidden_groups or (quad.pickup and not self.show_pickups):
                continue
            placed = quad.frame_now(self._sprite_tick)
            if placed is None:
                continue
            if quad.cards is not None:
                # Each polygon as the game drew it, sheared or not, still
                # turned to the camera: offsets in its plane, not the world's.
                at = instances[quad.index] if 0 <= quad.index < len(instances) else quad
                for card, shift, offsets, fractions in quad.cards[quad.step_now(self._sprite_tick)]:
                    # Each about its own centre, where it stands.
                    x, y, z = self._walked(
                        np.array((at.x + shift[0], at.y + shift[1], at.z + shift[2])) / UNIT_SCALE, quad.index
                    )
                    # Half a texel inside its picture: on the very edge the
                    # nearest texel can be the atlas's transparent padding,
                    # a see-through seam where A01's two steam puffs meet.
                    hu, hv = 0.5 / atlas_width, 0.5 / atlas_height
                    u0, u1 = card.u0 + hu, card.u1 - hu
                    v0, v1 = card.v0 + hv, card.v1 - hv
                    corners = [
                        (ox / UNIT_SCALE, oy / UNIT_SCALE, u0 + fu * (u1 - u0), v0 + fv * (v1 - v0))
                        for (ox, oy), (fu, fv) in zip(offsets, fractions)
                    ]
                    # The PSX's v0 v1 on top, v2 v3 below.
                    for n in ((0, 1, 2, 1, 3, 2) if len(corners) == 4 else (0, 1, 2)):
                        by_blend[quad.blend].append((x, y, z, *corners[n]))
                continue
            if quad.corners is not None:
                corners = self._corners(quad) * UNIT_SCALE
                by_blend[quad.blend].extend(self._stretched(corners, placed))
                continue
            # Updated live, so that the picture moves with a dragged pickup or with an apple on a
            # seesaw.
            at = instances[quad.index] if 0 <= quad.index < len(instances) else quad
            x, y, z = self._walked(np.array((at.x, at.y, at.z)) / UNIT_SCALE, quad.index)
            units = quad.units / UNIT_SCALE
            left = -placed.origin_x * units
            right = (placed.width - placed.origin_x) * units
            top = placed.origin_y * units
            bottom = (placed.origin_y - placed.height) * units
            # Counter-clockwise as seen from the camera, because GL treats that as front-facing.
            # Otherwise they disappear when culling is on.
            for ox, oy, u, v in (
                (left, top, placed.u0, placed.v0),
                (left, bottom, placed.u0, placed.v1),
                (right, bottom, placed.u1, placed.v1),
                (left, top, placed.u0, placed.v0),
                (right, bottom, placed.u1, placed.v1),
                (right, top, placed.u1, placed.v0),
            ):
                by_blend[quad.blend].append((x, y, z, ox, oy, u, v))
        if current is not None:
            taken.append((current[0], current[1], current[2], len(by_blend[current[1]]) - current[2]))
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
                self._sprite_spans.setdefault(index, []).append((firsts[blend] + start, count))
        if not rows:
            self.sprite_count = 0
            self._sprite_ranges = []
            return
        data = np.array(rows, dtype=np.float32)
        if not self.sprite_vao.isCreated():
            self.sprite_vao.create()
        self.sprite_vao.bind()
        for buffer, columns, location in (
            (self.sprite_vbo, (0, 3), 0),
            (self.sprite_obo, (3, 5), 1),
            (self.sprite_ubo, (5, 7), 2),
        ):
            first, last = columns
            part = np.ascontiguousarray(data[:, first:last])
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            buffer.allocate(part.tobytes(), part.nbytes)
            GL.glEnableVertexAttribArray(location)
            GL.glVertexAttribPointer(location, last - first, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.sprite_vao.release()
        self.sprite_count = len(rows)
        self._sprite_ranges = ranges

    @staticmethod
    def _stretched(corners, placed):
        """Sprite rows for a picture stretched across four corners: the PSX's v0 v1 at the top, v2
        v3 at the bottom, with the whole frame. A pair at the same point (a rope that the game
        widens per frame) gets two crossed ribbons, so that it is visible from every side.
        """
        c = [np.asarray(p, dtype=np.float64) / UNIT_SCALE for p in corners]
        uvs = ((placed.u0, placed.v0), (placed.u1, placed.v0), (placed.u0, placed.v1), (placed.u1, placed.v1))
        if np.allclose(c[0], c[1]) and np.allclose(c[2], c[3]):
            half = ROPE_HALF_WIDTH / UNIT_SCALE
            quads = [
                (c[0] - axis, c[0] + axis, c[2] - axis, c[2] + axis)
                for axis in (np.array([half, 0.0, 0.0]), np.array([0.0, 0.0, half]))
            ]
        else:
            quads = [tuple(c)]
        rows = []
        for v0, v1, v2, v3 in quads:
            for point, (u, v) in (
                (v0, uvs[0]),
                (v2, uvs[2]),
                (v3, uvs[3]),
                (v0, uvs[0]),
                (v3, uvs[3]),
                (v1, uvs[1]),
            ):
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
        up = (math.sin(v) * math.sin(h), math.cos(v), -math.sin(v) * math.cos(h))
        return right, up

    def _draw_between_passes(self):
        """The pickups are drawn after the room's solid faces and before its blended ones, as in the
        game, so that an apple inside AREA_09's ice is behind the ice.
        """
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
        program.setUniformValue("flatColor", QVector3D(0.0, 0.0, 0.0))
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
        GL.glEnable(GL.GL_POLYGON_OFFSET_LINE)
        GL.glPolygonOffset(-1.0, -1.0)
        GL.glDepthMask(GL.GL_FALSE)
        try:
            self._draw_pass(transparent=False)
            self._draw_pass(transparent=True)
        finally:
            GL.glDepthMask(GL.GL_TRUE)
            GL.glPolygonOffset(0.0, 0.0)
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
        # A billboard always faces the camera, so culling is not needed.
        culling = GL.glIsEnabled(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_CULL_FACE)
        right, up = self._camera_axes()
        self.sprite_program.setUniformValue("modelViewProjection", self._model_view_projection())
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
        """Upload one line overlay into its VAO and set its vertex count."""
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
            GL.glVertexAttribPointer(location, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        vao.release()
        return positions.size // 3

    def _sync_lines(self):
        if self._marker_arrays is not None:
            self.marker_count = self._upload_lines(
                self._marker_arrays, self.marker_vao, self.marker_vbo, self.marker_cbo
            )
            self._marker_arrays = None
        if self._selection_arrays is not None:
            self.selection_count = self._upload_lines(
                self._selection_arrays, self.selection_vao, self.selection_vbo, self.selection_cbo
            )
            self._selection_arrays = None
        if self._code_line_arrays is not None:
            self.code_line_count = self._upload_lines(
                self._code_line_arrays, self.code_line_vao, self.code_line_vbo, self.code_line_cbo
            )
            self._code_line_arrays = None
        if self._code_blend_arrays is not None:
            self.code_blend_count = self._upload_lines(
                self._code_blend_arrays, self.code_blend_vao, self.code_blend_vbo, self.code_blend_cbo
            )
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
        GL.glTexImage2D(
            GL.GL_TEXTURE_2D,
            0,
            GL.GL_RGB,
            width,
            height,
            0,
            GL.GL_RGB,
            GL.GL_UNSIGNED_BYTE,
            np.ascontiguousarray(image).tobytes(),
        )
        for name, value in (  # The picture is PSX art: its pixels stay pixels.
            (GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST),
            (GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST),
            # Repeats sideways as the camera turns. Vertical
            # movement is bounded before sampling, with this
            # clamp retained only as a rounding safeguard.
            (GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT),
            (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE),
        ):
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
        if (
            self.show_weather
            and getattr(self.scene, 'progress', None) == 'stopped'
            and self.scene.area_index in (0, 1, 2, 5, 6, 7, 8)
            and self.view in (None, 'all')
        ):
            GL.glClearColor(0.0, 0.0, 0.0, 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            return
        room = self.view is not None and self.view != "all"
        if self.show_background and not room and self._area_clear is not None:
            from game.visuals import sky_gradient

            # A04's tilemap is purified-only. The blue gradient is drawn
            # exclusively in the distant section past location 0x2B.
            if self._background_image is None or (
                self.scene.native_chunk == 8
                and not sky_gradient.ranch_gradient(self.camera_controls._eye(), self._sky_anchors)
            ):
                GL.glClearColor(*(c / 255.0 for c in self._area_clear), 1.0)
                GL.glClear(GL.GL_COLOR_BUFFER_BIT)
                return
        self._sync_background()
        if room or not self.show_background or self.background_texture is None:
            # The clear colour without a background picture: black, because the model viewer's grey
            # looks like a background that failed to load. A room is always black. The bright theme
            # uses its light background for an area.
            GL.glClearColor(*(theme.ROOM_VIEW if room else theme.view_background((0.0, 0.0, 0.0))), 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            return
        height, width = self._background_image.shape[:2]
        if not self.background_program.bind():
            return
        # The background is a tall strip (AREA_04's is 576 by 1152) hung around the camera. Its
        # height covers the whole sweep from looking up to looking down, and it repeats sideways as
        # the camera turns. The width of one copy follows from the picture's shape, so texels stay
        # square.
        vertical = BACKGROUND_PITCH_SPAN * height / BACKGROUND_ROWS
        horizontal = vertical * width / max(height, 1)
        aspect = self.width() / max(self.height(), 1)
        half = math.tan(math.radians(FIELD_OF_VIEW) / 2)
        # How far the picture moves when the camera turns. At the camera's own rate it would go
        # around almost four times per turn, which looks too fast, so it is scaled to exactly one
        # copy per full turn.
        parallax = horizontal / 360.0
        pitch = clamped_background_pitch(self.camera_controls.camera_angle_v, vertical)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDepthMask(GL.GL_FALSE)
        self.background_program.setUniformValue("halfFov", QVector2D(half * aspect, half))
        self.background_program.setUniformValue(
            "look", QVector2D(-self.camera_controls.camera_angle_h * parallax, pitch)
        )
        self.background_program.setUniformValue("span", QVector2D(horizontal, vertical))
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
            sx, sy = w / max(1, self.width()), h / max(1, self.height())
            GL.glEnable(GL.GL_SCISSOR_TEST)
            GL.glScissor(
                x + round(r.x() * sx),
                y + h - round((r.bottom() + 1) * sy),
                round(r.width() * sx),
                round(r.height() * sy),
            )
        try:
            self.translation_gizmo.draw_gl()
        finally:
            if views.quad:
                GL.glDisable(GL.GL_SCISSOR_TEST)
        if not self._grabbing:
            self.draw_labels()
        # Blending leaves holes in the alpha, which a picture of the window shows as wrong colours.
        GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_TRUE)
        GL.glClearColor(0.0, 0.0, 0.0, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)

    _grabbing = False  # a picture for export: without the labels

    def grabFramebuffer(self):
        self._grabbing = True
        try:
            return super().grabFramebuffer()
        finally:
            self._grabbing = False

    def _paint_views(self):
        self.views.paint()
        clouds = getattr(self, 'native_clouds', None)
        if clouds is not None and self.views.weather is not None:
            self.views.draw_pane(5, clouds.draw_gl)
        falling = getattr(self, 'native_snow', None)
        if falling is not None and self.views.weather is not None and not self._grabbing:
            self.views.draw_pane(5, falling.draw_gl)
        # A single perspective with no warp picking can draw the labels
        # directly. The painter fallback shares a single depth sample.
        self._symbol_depth = None
        self._label_mvp = None
        self._labels_drawn = False
        if (
            not self._grabbing and self.views.mode == 5 and not self._warps
            and self._overlay_gl is not GL and self._label_pass is not False
            and self.devicePixelRatioF() == 1
        ):
            self._labels_drawn = self._draw_gpu_labels()
        if not self._labels_drawn:
            self._sync_badges()
            self._sync_collider_ids()
        self._sync_warp_labels()

    def _visible_symbol_depth(self):
        if self._symbol_depth is None:
            self._symbol_depth = self._read_warp_depth()
        return self._symbol_depth

    def _clut_from_vram(self, address, transparent=False):
        palette = super()._clut_from_vram(address, transparent)
        # Preserve STP even on opaque packets. Alpha 254 still sorts as
        # opaque, and the shader sets the output alpha independently.
        # A palette here is shared by semi and opaque faces, so it keeps STP
        # as alpha 128 (127 where the opaque draw must read 254, see the
        # shader's stpOpaque).
        if (
            depth_cue.uses_palette(getattr(self.scene, 'area_index', None), address)
            and len(self.vram_raw_bytes) >= address + 32
        ):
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
                from game.visuals import sky_gradient

                if sky_gradient.ranch_gradient(self.camera_controls._eye(), self._sky_anchors):
                    palette = 0
            program.setUniformValue('hazePalette', palette)
        if profile:
            program.setUniformValue('hazeRange', QVector2D(profile.start, profile.span))
            # Billboards sample palette RGB directly; model colours use
            # the existing packed-nibble / 9 scale in MDAT and SMST.
            color = profile.color
            if program is self.sprite_program:
                color = tuple(c * 9 / 8 for c in color)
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
        if not (markers or self.selection_count or collision or lines or outlined):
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
            self.collision.draw(self.shader_program, mvp=mvp, gl=self._overlay_gl)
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
            # Drawn over everything, without the depth test, because the selected object can be
            # behind a wall.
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
        """One line, top left; `done` lets it fade. See gui/level/drawing/status_stack.py."""
        self.status.show(text, done)

    def _place_labels(self):
        super()._place_labels()
        self._stats_widths = None
        # Text can change on the trailing stats timer after navigation stops.
        self.update()
        if getattr(self, "status", None) is not None:
            self.status.place()
        if getattr(self, "busy_ring", None) is not None:
            self.busy_ring.place()

    def _set_stats_text(self, text):
        """A new tick or angle usually fits the exact same lines as the last one."""
        label = self.stats_label
        given, shown, order = getattr(label, "arranged", (None, None, ()))
        if given == text:
            return
        if given and not label.wordWrap() and label.text() == shown:
            lines = text.split("\n")
            if len(lines) == len(order):
                metrics = label.fontMetrics()
                old = given.split("\n")
                if self._stats_widths is None:
                    self._stats_widths = [metrics.horizontalAdvance(line) for line in old]
                if all(
                    line == previous or metrics.horizontalAdvance(line) == width
                    for line, previous, width in zip(lines, old, self._stats_widths)
                ):
                    shown = "\n".join(lines[i] for i in order)
                    label.setText(shown)
                    label.arranged = text, shown, order
                    self.update()
                    return
        super()._set_stats_text(text)

    def _update_stats_label(self):
        """Counts the objects of the level, and how many of them can be drawn. The SMST viewer
        counts parts.
        """
        if self.stats_label.isHidden():
            return
        instances = self.instances
        objects = [i for i in instances if i.role in ("object", "pickup")]
        drawn = sum(1 for i in objects if i.face_count)
        model = self.model_data or {}
        line = _tr("Objects: {0}/{1} placed  Tris: {2}  Quads: {3}").format(
            drawn, len(objects), model.get('tri_count', 0), model.get('quad_count', 0)
        )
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
        self._set_stats_text(text)
