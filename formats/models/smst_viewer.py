"""SMST viewer: a model in 3D, part by part.

It works like formats/level_geometry/mdat_viewer.py, plus a list of parts that can be hidden, shown
alone or highlighted, and a Spread button that lays the parts out on a grid.
"""

import ctypes
import math

import numpy as np
from OpenGL import GL
from gui import gl_draw
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QImage, QMatrix4x4, QVector2D, QVector3D, QVector4D
from PyQt6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLVertexArrayObject
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import QLabel, QMessageBox, QStyle, QToolBar, QVBoxLayout

from gui import gl_profile
from gui.widgets.camera_controls import (
    CONTROLS_HINT,
    MODEL_HEADING,
    MODEL_LIFT,
    MODEL_PITCH,
    CameraControls,
    CameraEventMixin,
    navigating,
    scene_of,
)
from psx import draw_order
from game.visuals import texture_window, depth_cue
from formats.archive.format_detect import FormatError
from formats.animation.clut_animation import ClutAnimationMixin
from gui.widgets.origin_axes import OriginAxes
from formats.blender import gltf_export
from gui import theme
from gui.dialogs import export_dialog
from gui.widgets import polygon_pick, silhouette
from game import labels
from game.objects import placement
from formats.models.smst_parser import parse_smst, read_smst_bytes
from gui.i18n import tr as _tr
from gui.widgets.model_looks import ModelLooks
from gui.widgets.halo import Halo

# World units per GL unit. A level is thousands of units across and uses 1000
# (formats/level_collision/scld_render.UNIT_SCALE). A character is about 200, so it needs a smaller
# value.
UNIT_SCALE = 100.0

# Distance between the parts when spread out, as a multiple of the largest part.
SPREAD_GAP = 1.35

# The PSX's four semi-transparency modes, held in bits 5-6 of a face's
# texture-page byte. B is what is already in the framebuffer, F the
# incoming pixel. They apply only where the face's draw code sets the
# semi-transparency bit AND the texel's palette entry sets STP.
HALF = 0  # B/2 + F/2
ADD = 1  # B + F
SUBTRACT = 2  # B - F
QUARTER = 3  # B + F/4

# The weight of a blended texel in each mode. It depends on the texel, so it is passed to the
# shader; the blend function does the other part.
WEIGHTS = {HALF: 0.5, ADD: 1.0, SUBTRACT: 1.0, QUARTER: 0.25}
# _draw_pass's blend for every blended range in order, each its own mode.
ORDERED = "ordered"

# The selection: yellow for the picked polygon, orange for the silhouette of its part.
POLYGON_OUTLINE = (1.0, 1.0, 0.2)
PART_OUTLINE = (1.0, 0.55, 0.0)
POLYGON_FILL = 0.35  # how strongly the picked polygon is tinted

# Placeholder for a part without geometry in the spread view. Grey, so that it is not mistaken for
# geometry.
EMPTY_MARKER_COLOR = (0.42, 0.45, 0.50)
# How much of its grid cell the marker fills.
EMPTY_MARKER_SIZE = 0.4

# PSX draw modes, by the packet's type byte, with the same names as in
# formats/level_geometry/mdat_panel.py.
BLEND_NAMES = {0: "half", 1: "add", 2: "subtract", 3: "quarter"}


def _runs_text(numbers, limit=6):
    """[72, 73, 74, 75, 76, 77] as "72-77" - part numbers for the stats
    line, where an asset pack's animated water is a run of neighbours
    and listing them one by one fills the overlay."""
    runs = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    text = [f"{a}" if a == b else f"{a}-{b}" for a, b in runs[:limit]]
    if len(runs) > limit:
        text.append("...")
    return ", ".join(text) or "-"


def grey_palette(array):
    """A palette the way the game greys it while time is stopped: each colour's
    5-bit luminance, (77 R + 150 G + 29 B) >> 8, in all three channels (matches
    99.7% of the 4,349 palette words that changed between two DuckStation states)."""
    out = array.copy()
    luma = (
        (
            77 * (out[:, 0] >> 3).astype(int)
            + 150 * (out[:, 1] >> 3).astype(int)
            + 29 * (out[:, 2] >> 3).astype(int)
        )
        >> 8
    ).astype(np.uint8) << 3
    out[:, 0] = out[:, 1] = out[:, 2] = luma
    return out


def _palette_layout(cluts, ranges, indices, vertex_count, max_width):
    """Assign a texel offset per vertex. Fall back to separate textures if
    two faces share a vertex but need different palettes."""
    if len(cluts) < 2 or len(cluts) * 16 > max_width:
        return None
    offsets = {address: i * 16 for i, address in enumerate(cluts)}
    bases = np.zeros(vertex_count, dtype=np.float32)
    per_index = np.repeat(
        np.array([offsets[r[1]] for r in ranges], dtype=np.float32), [r[3] for r in ranges]
    )
    bases[indices] = per_index
    if not np.array_equal(bases[indices], per_index):
        return None
    return offsets, bases


class SMSTViewer(ClutAnimationMixin, CameraEventMixin, QOpenGLWidget):
    _rest_of = _rest_vertices = None  # the vertex list of the model, and the same as an array
    # (group index, polygon index), either of which may be None, so a
    # list beside the view can follow a pick in it.
    selection_changed = pyqtSignal(object, object)
    HAS_LOOKS = True  # the level view has Num keys and a menu of its own
    looks = None

    def __init__(self, parent=None, orbit=("smst", True)):
        """`orbit`: the name Orbit view is remembered under, and whether it starts on."""
        super().__init__(parent)
        # The alpha buffer is for the transparent background of an exported GIF. It is added to the
        # application's own format, because a bare QSurfaceFormat() would also reset the OpenGL
        # version. See gui/gl_profile.py.
        self.setFormat(gl_profile.surface_format(alpha_buffer_size=8))
        self.model_data = None
        self.source = None
        self.blob = None
        self.camera_controls = CameraControls(self)
        # ANMP GIF export can request an alpha clear instead of the normal
        # neutral viewer backdrop.  Geometry still uses the same renderer.
        self.transparent_background = False
        self.misty = True
        self.stand_middle = 0.0, 0.0  # x and z of what stands on the floor
        self.floor_y = None  # height of the floor grid, in GL units
        self.grid_size = 1.0
        self.recording = False  # a GIF is being made: the mist must not move
        self._mist = None

        self.vao = QOpenGLVertexArrayObject()
        self.vertex_buffer = QOpenGLBuffer()
        self.color_buffer = QOpenGLBuffer()
        self.texcoord_buffer = QOpenGLBuffer()
        self.window_buffer = QOpenGLBuffer()
        self.level_buffer = QOpenGLBuffer()
        self.palette_buffer = QOpenGLBuffer()
        self._palette_offsets = {}
        self.index_buffer = QOpenGLBuffer()
        self.shader_program = gl_draw.ShaderProgram()

        self.index_texture = None
        self.vram_raw_bytes = bytearray()
        # The skeleton used by this area's models, set by MainWindow, so that an export is rigged.
        # None if it is not known.
        self.export_bones = None
        self.export_name = None
        self.vram_qimage = None
        self.clut_map = {}  # CLUT address -> GL texture id

        # A QOpenGLWidget has no usable context until Qt has painted it
        # once, and a file can be selected in the tree well before that -
        # so everything here is worked out on the CPU when it's asked
        # for and uploaded from _sync_gl() at the top of paintGL.
        self._arrays = None  # (positions, colors, texcoords, indices)
        self._clut_arrays = {}  # CLUT address -> 16x4 uint8
        self._clut_transparency = {}  # CLUT address -> whether it blends
        # Palettes whose 16 entries have changed since the last paint -
        # what an animation leaves behind, flushed by _sync_gl.
        self._cluts_dirty = set()
        self._geometry_dirty = False
        # Only the vertex positions changed - see refresh_positions. This happens on every animation
        # frame, so the full rebuild is skipped.
        self._positions_dirty = False
        self._vram_dirty = False

        # One entry per (part, CLUT) run of indices: everything paintGL
        # needs to draw that run and decide whether to draw it at all.
        self.draw_ranges = []
        self.hidden_groups = set()
        self.carries = {}  # group: where it is drawn instead, see _set_carry()
        self.highlighted_group = None

        # One polygon picked out of the model, and the outline it is
        # drawn with - see gui/widgets/polygon_pick.py, which MDAT shares.
        self.selected_polygon = None
        self.outline_vao = QOpenGLVertexArrayObject()
        self.outline_vbo = QOpenGLBuffer()
        self.outline_cbo = QOpenGLBuffer()
        self.outline_vertex_count = 0
        self.outline_runs = ()  # (GL mode, first vertex, count, alpha), the last on top
        self._outline_arrays = None
        # The placeholders for parts with no geometry, drawn only while
        # spread out - see _empty_marker_lines.
        self.marker_vao = QOpenGLVertexArrayObject()
        self.marker_vbo = QOpenGLBuffer()
        self.marker_cbo = QOpenGLBuffer()
        self.marker_vertex_count = 0
        self._marker_arrays = None
        self._spread_step = 1.0
        # Rebuilt lazily, and thrown away whenever the pose or the
        # spread moves the vertices out from under it.
        self._pick_vertices = None
        self._pick_faces = None
        self._face_polygon = None
        # An animation frame's transforms, or None for the rest pose -
        # see set_pose and formats/animation/anmp_viewer.py.
        self.pose = None
        self.pose_pivots = None
        # Which group the animation's first limb drives. Normally 0 -
        # limb i is group i - but an asset pack holds several objects
        # and an animation may drive one of them: the Machine
        # Animation's two limbs are an oven's base and lid, groups 12
        # and 13 of a twenty-group room. See ANMPViewer's First group.
        self.pose_first_group = 0
        # {spare part: the limb it replaces}. A spare has no transform in the animation, so it uses
        # the transform of that limb.
        self.pose_spares = {}
        # On by default, because in the file all parts are at the origin and overlap.
        self.spread = True
        # How big the loaded model is, in GL units - the clip planes are
        # set from it. A character is about 1.5 across and a level asset
        # pack over 200, and a fixed 0.1-100 frustum can only show one
        # of those.
        self.scene_radius = 0.0

        self.texture_mode_enabled = True
        self.culling_enabled = True
        # The world origin, drawn over the model - see gui/widgets/origin_axes.py.
        self.show_origin = False
        self.origin_axes = OriginAxes()

        # Animated textures - see formats/animation/clut_animation.py. An asset pack
        # animates the same way its area's room does, and out of the
        # same table: parts 72-77 of AREA_04's Fishermen's Town pack are
        # its water.
        self.uv_offsets = {}  # CLUT address -> (du, dv) in atlas units
        self.init_clut_animation()

        self.toolbar = QToolBar(self)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.toolbar.setObjectName("viewerToolbar")

        self.texture_mode_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogYesButton), _tr("Texture Mode"), self
        )
        self.texture_mode_action.setCheckable(True)
        self.texture_mode_action.setChecked(True)
        self.texture_mode_action.toggled.connect(self.toggle_texture_mode)
        self.toolbar.addAction(self.texture_mode_action)
        self.colours_action = QAction(_tr("Vertex Colors"), self, checkable=True, checked=True)
        self.wireframe_action = QAction(_tr("Wireframe"), self, checkable=True)

        self.culling_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload), _tr("Backface Culling"), self
        )
        self.culling_action.setCheckable(True)
        self.culling_action.setChecked(self.culling_enabled)
        self.culling_action.toggled.connect(self.toggle_culling)
        self.toolbar.addAction(self.culling_action)

        self.spread_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
            _tr("Spread Parts"),
            self,
        )
        self.spread_action.setCheckable(True)
        self.spread_action.setChecked(self.spread)
        self.spread_action.setToolTip(
            _tr(
                "Show the parts on a grid. An SMST does not contain the positions of its parts "
                "(they are in the animation data), so without this they are all at the origin."
            )
        )
        self.spread_action.toggled.connect(self.toggle_spread)
        self.toolbar.addAction(self.spread_action)

        frame_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
            _tr("Frame Model"),
            self,
        )
        frame_action.triggered.connect(lambda: self.frame_model())
        self.toolbar.addAction(frame_action)

        self.origin_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowUp), _tr("Origin"), self
        )
        self.origin_action.setCheckable(True)
        self.origin_action.setChecked(self.show_origin)
        self.origin_action.setToolTip(
            _tr(
                "Mark the world origin: X red, Y green, Z blue, with the negative half of each "
                "axis dimmed. Every part of an SMST is modelled around its own origin, so "
                "without a skeleton they are all at this point."
            )
        )
        self.origin_action.toggled.connect(self.toggle_origin)
        self.toolbar.addAction(self.origin_action)
        self.toolbar.addAction(self.make_animate_action())

        # Kept as an attribute so a view that embeds this one can take
        # it away: the ANMP viewer offers its own export, which writes
        # the animation as well, and two Export buttons on one screen
        # is one too many.
        self.export_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton), _tr("Export glTF"), self
        )
        self.export_action.triggered.connect(self.export_to_gltf)
        self.toolbar.addAction(self.export_action)

        # Everything the view animates - palettes, UV strips, whole cells -
        # as the view draws it, one game frame a tick (gui/widgets/view_gif.py).
        self.gif_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay), _tr("Save GIF"), self
        )
        self.gif_action.setToolTip(
            _tr(
                "Record one loop of all animations in this view (palettes, UV strips and texture "
                "cells) as an animated GIF, from the current camera position."
            )
        )
        self.gif_action.triggered.connect(self.save_gif)
        self.toolbar.addAction(self.gif_action)
        from gui.widgets.camera_controls import install_camera_tools

        install_camera_tools(self, self._picked_points)

        self.stats_label = QLabel(self)
        self.stats_label.setObjectName("viewerOverlay")
        Halo(self.stats_label)
        self.stats_label.raise_()

        self.controls_label = QLabel(self)
        self.controls_label.setObjectName("viewerOverlay")
        self.controls_label.setText(_tr(CONTROLS_HINT))
        Halo(self.controls_label)
        self.controls_label.raise_()
        from gui.widgets.camera_controls import install_orbit_view

        install_orbit_view(self, *orbit, lambda: self._positions() if self.model_data else None)

        if self.HAS_LOOKS:
            self.looks = ModelLooks(self)
            self.toolbar.insertWidget(self.culling_action, self.looks.button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        layout.setSpacing(0)  # no space between the toolbars
        layout.addWidget(self.toolbar)
        layout.addStretch()

    # --- loading -----------------------------------------------------

    def set_vram(self, vram_bytes, qimage):
        """The VRAM this model's textures are cut out of. Handed the
        area's own VRAM with AREA_01's merged in - a trail model's
        pages are only ever in AREA_01's (see smst_parser)."""
        self.vram_raw_bytes = vram_bytes or bytearray()
        if qimage is not None and qimage.format() != QImage.Format.Format_RGBA8888:
            qimage = qimage.convertToFormat(QImage.Format.Format_RGBA8888)
        self.vram_qimage = qimage
        self._vram_dirty = True
        self.update()

    def load_smst_data(self, dat_file_path, address, size):
        """Load the SMST at `address`. On an error it prints the reason and returns False."""
        try:
            # The model and the raw copy kept for pasting (formats/models/smst_edit.py) must come
            # from the same bytes, or a second paste would lose the first.
            blob = read_smst_bytes(dat_file_path, address, size)
            self.model_data = parse_smst(blob, address=address)
        except (FormatError, OSError, ValueError) as e:
            print(f"Error loading SMST data at 0x{address:X}: {e}")
            self.model_data = None
            self.draw_ranges = []
            self.source = None
            self.blob = None
            self.update()
            return False
        self.source = (dat_file_path, address, size)
        self.blob = blob

        self._settle(reset_view=True)
        name = self._model_name()
        named = f' "{name}"' if name else ""
        print(
            f"selected: SMST @ 0x{address:X}{named}  size 0x{size:X}  "
            f"{len(self.model_data['groups'])} group(s)  "
            f"{self.model_data['tri_count']} tris  "
            f"{self.model_data['quad_count']} quads"
        )
        self.frame_model()
        return True

    def _model_name(self):
        """This model's own name, if it has been given one - see
        formats/models/smst_viewer.SMSTPanel._name_of, which does the same
        lookup for one of its parts."""
        if not self.blob:
            return ""
        content = labels.content_key(self.blob)
        if not content:
            return ""
        return placement.model_name(placement.load_model_names(), content)

    def _part_name(self, group_index):
        """One part's own name, the same way."""
        if not self.blob:
            return ""
        content = labels.content_key(self.blob)
        if not content:
            return ""
        return placement.model_name(placement.load_model_names(), content, group_index)

    def show_blob(self, blob):
        """Draw an SMST that is in memory and not on the disc, such as the result of a paste before
        saving. The camera and the hidden parts stay as they are.
        """
        try:
            model = parse_smst(bytes(blob), address=self.model_data["address"] if self.model_data else 0)
        except (FormatError, ValueError) as e:
            print(f"Error reading the edited SMST: {e}")
            return False
        self.blob = bytes(blob)
        self.model_data = model
        self._settle(reset_view=False)
        return True

    def _settle(self, reset_view):
        """Rebuild everything that hangs off model_data.

        `reset_view` is for a genuinely new file; a paste keeps the
        camera, the hidden parts and the pose it already had."""
        if reset_view:
            self.hidden_groups = set()
            self.highlighted_group = None
            self.pose = None
            self.pose_pivots = None
        else:
            # The parts are the same parts, but a polygon index is not
            # the same polygon any more.
            self.hidden_groups = {g for g in self.hidden_groups if g < len(self.model_data["groups"])}
        self.selected_polygon = None
        self._outline_arrays = (np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32))
        self._invalidate_pick_cache()
        self.prepare_buffers()
        self.update()

    @property
    def groups(self):
        return self.model_data["groups"] if self.model_data else []

    # --- geometry ----------------------------------------------------

    def _spread_offsets(self):
        """Where each part goes when they are spread out: a square grid in reading order, with cells
        as big as the biggest part.

        Empty parts take a cell too, so parts can be found by counting. Those are drawn as an
        outline (see _empty_marker_lines).
        """
        groups = list(self.groups)
        drawn = [g for g in groups if not g.empty]
        if not drawn:
            return {}
        # Based on the 90th percentile of part sizes. An asset pack has a few very large parts, such
        # as a water surface, and spacing the grid for those would make all other parts too small.
        step = max(float(np.percentile([g.radius * 2 for g in drawn], 90)) * SPREAD_GAP, 1.0)
        columns = max(1, math.ceil(math.sqrt(len(groups))))
        rows = math.ceil(len(groups) / columns)
        self._spread_step = step
        offsets = {}
        for n, group in enumerate(groups):
            cx, cy, cz = group.centre
            col, row = n % columns, n // columns
            offsets[group.index] = (
                (col - (columns - 1) / 2) * step - cx,
                ((rows - 1) / 2 - row) * step - cy,
                -cz,
            )
        return offsets

    def _empty_marker_lines(self):
        """A square outline in the cell of each empty part.

        Only when spread out. An empty part has no vertices, so its offset is the centre of its
        cell.
        """
        if not self.spread or not self.model_data:
            return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)
        empties = [g for g in self.groups if g.empty]
        if not empties:
            return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)
        offsets = self._spread_offsets()
        half = getattr(self, "_spread_step", 1.0) * 0.5 * EMPTY_MARKER_SIZE
        positions, colors = [], []
        for group in empties:
            at = offsets.get(group.index)
            if at is None:
                continue
            x, y, z = at
            corners = [
                (x - half, y - half, z),
                (x + half, y - half, z),
                (x + half, y + half, z),
                (x - half, y + half, z),
            ]
            # The square with its diagonals. Without them it could be mistaken for a flat part.
            pairs = [(0, 1), (1, 2), (2, 3), (3, 0), (0, 2), (1, 3)]
            for a, b in pairs:
                positions.extend(corners[a])
                positions.extend(corners[b])
                colors.extend(EMPTY_MARKER_COLOR * 2)
        return (np.array(positions, dtype=np.float32) / UNIT_SCALE, np.array(colors, dtype=np.float32))

    def set_pose(self, transforms, pivots):
        """Pose the parts from an animation frame.

        `transforms` is one (rotation, offset) per group, and `pivots`
        the point each group turns about - see formats/animation/anmp_skeleton.py.
        None puts the model back in its rest pose. Spread and pose are
        mutually exclusive: a model laid out on a grid isn't a pose."""
        self.pose = transforms
        self.pose_pivots = pivots
        if transforms is not None and self.spread:
            self.spread_action.setChecked(False)  # rebuilds on its own
            return
        if self.model_data:
            self.refresh_positions()
        self.update()

    def refresh_positions(self):
        """Recompute only the vertex positions for a new pose. Colours, UVs, indices and palettes do
        not change between frames, and rebuilding them would make playback slow.
        """
        if self._arrays is None:
            self.prepare_buffers()
            return
        positions, colors, tex_coords, indices, windows, levels = self._arrays
        self._arrays = (self._positions().flatten(), colors, tex_coords, indices, windows, levels)
        self._positions_dirty = True
        # The vertices moved, so the picking arrays and the outline are outdated.
        self._invalidate_pick_cache()
        self._build_outline()

    def _positions(self):
        """Every vertex in GL units, with the spread or the pose applied."""
        vertices = self.model_data["vertices"]
        if self._rest_of is not vertices:  # converting the list takes longer than posing it
            self._rest_of, self._rest_vertices = vertices, np.array(vertices, dtype=np.float32)
        verts = self._rest_vertices.copy()
        if self.pose is not None:
            for group in self.groups:
                if not group.vertex_count:
                    continue
                which = group.index - self.pose_first_group
                if not 0 <= which < len(self.pose):
                    # A spare part moves with whatever it replaces.
                    which = self.pose_spares.get(group.index)
                if which is None or not 0 <= which < len(self.pose):
                    continue
                rotation, offset = self.pose[which]
                pivot = self.pose_pivots[which]
                at = group.first_vertex
                block = verts[at : at + group.vertex_count].astype(np.float64)
                verts[at : at + group.vertex_count] = ((block - pivot) @ rotation.T + offset).astype(
                    np.float32
                )
        elif self.spread:
            offsets = self._spread_offsets()
            for group in self.groups:
                offset = offsets.get(group.index)
                if offset is None or not group.vertex_count:
                    continue
                at = group.first_vertex
                verts[at : at + group.vertex_count] += np.array(offset, dtype=np.float32)
        return verts / UNIT_SCALE

    def prepare_buffers(self):
        """Work the vertex, colour, UV and index arrays out on the CPU.
        Uploading them is _sync_gl()'s job, since there may not be a
        context yet when a file is picked in the tree."""
        self.draw_ranges = []
        self._arrays = self._rest_of = None
        self._geometry_dirty = self._positions_dirty = False  # an earlier model may not have been drawn yet
        self._invalidate_pick_cache()
        # The spread grid is worked out in here, so the placeholders
        # standing on it are rebuilt at the same time.
        self._marker_arrays = self._empty_marker_lines()
        # The old model's palette textures are gone, so drop what was bound to them.
        # load_animations() binds again once the groups below exist.
        self.clear_clut_animations()
        self.uv_offsets = {}
        self._clut_arrays = {}
        self._clut_transparency = {}
        self._cluts_dirty = set()
        if not self.model_data or not self.model_data.get("vertices"):
            return

        # Indices are grouped by part and then by CLUT, so a part is one continuous range and can be
        # hidden by skipping its draw calls.
        indices = []
        ranges = []
        faces = self.model_data["faces"]
        info = self.model_data["texture_info"]
        for group in self.groups:
            by_clut = {}
            runs = []  # semi-transparent faces, in their order
            for f in range(group.first_face, group.first_face + group.face_count):
                entry = info[f]
                clut, transparent = entry[1], entry[2]
                blend = entry[3] if len(entry) > 3 else 0
                # Split by blend mode as well as by palette: the mode is
                # per face, and the four of them cannot be drawn in one
                # call because each needs its own blend function.
                key = (clut, transparent, blend)
                if transparent:
                    # Kept in draw order: the PSX blends one after another,
                    # clamping each time - a town fire's smoke subtracted
                    # from all its flames at once muddied them.
                    if runs and runs[-1][0] == key:
                        runs[-1][1].extend(faces[f])
                    else:
                        runs.append((key, list(faces[f])))
                    continue
                by_clut.setdefault(key, []).extend(faces[f])
            for (clut, transparent, blend), face_indices in list(by_clut.items()) + runs:
                ranges.append((group.index, clut, len(indices) * 4, len(face_indices), transparent, blend))
                indices.extend(face_indices)
                if clut not in self._clut_arrays:
                    shared = transparent or self.shared_palettes
                    self._clut_transparency[clut] = shared
                    self._clut_arrays[clut] = self._clut_from_vram(clut, shared)

        self.draw_ranges = ranges
        self._arrays = (
            self._positions().flatten(),
            np.array(self.model_data["vertex_colors"], dtype=np.float32).flatten(),
            np.array(self.model_data["texture_coords"], dtype=np.float32).flatten(),
            np.array(indices, dtype=np.uint32),
            texture_window.vertex_flags(self.model_data),
            draw_order.vertex_levels(self.model_data),
        )
        self._geometry_dirty = True

    def _sync_gl(self):
        """Upload everything that changed since the last frame. Called from paintGL, where the
        OpenGL context is always current.
        """
        if self._vram_dirty:
            self._vram_dirty = False
            if self.index_texture is not None:
                GL.glDeleteTextures([self.index_texture])
                self.index_texture = None
            if self.vram_qimage is not None:
                ptr = self.vram_qimage.bits()
                ptr.setsize(self.vram_qimage.sizeInBytes())
                self.index_texture = GL.glGenTextures(1)
                GL.glBindTexture(GL.GL_TEXTURE_2D, self.index_texture)
                GL.glTexImage2D(
                    GL.GL_TEXTURE_2D,
                    0,
                    GL.GL_RGBA,
                    self.vram_qimage.width(),
                    self.vram_qimage.height(),
                    0,
                    GL.GL_RGBA,
                    GL.GL_UNSIGNED_BYTE,
                    ptr.asstring(),
                )
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)

        if self._cluts_dirty:
            # An animation changed a palette. Only the 16 entries of its texture are updated.
            # Skipped when the geometry is rebuilt below, because that uploads all palettes.
            if not self._geometry_dirty:
                for address in self._cluts_dirty:
                    tex_id = self.clut_map.get(address)
                    array = self._clut_arrays.get(address)
                    if tex_id is None or array is None:
                        continue
                    GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
                    offset = self._palette_offsets.get(address, 0)
                    GL.glTexSubImage1D(GL.GL_TEXTURE_1D, 0, offset, 16, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, array)
            self._cluts_dirty = set()

        if self._positions_dirty and not self._geometry_dirty:
            # The cheap path: same mesh, moved.
            self._positions_dirty = False
            if self._arrays is not None and self.vertex_buffer.isCreated():
                positions = self._arrays[0]
                self.vao.bind()
                self.vertex_buffer.bind()
                self.vertex_buffer.allocate(positions.tobytes(), positions.nbytes)
                GL.glEnableVertexAttribArray(0)
                GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
                self.index_buffer.bind()
                self.vao.release()
                return

        if not self._geometry_dirty:
            return
        self._geometry_dirty = False
        self._positions_dirty = False

        positions, colors, tex_coords, indices, windows, levels = self._arrays
        if self.clut_map:
            GL.glDeleteTextures(list(set(self.clut_map.values())))
        layout = _palette_layout(
            self._clut_arrays, self.draw_ranges, indices, positions.size // 3,
            GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE),
        )
        if layout is None:
            self._palette_offsets = {}
            bases = np.zeros(positions.size // 3, dtype=np.float32)
            self.clut_map = {address: self._upload_clut(array) for address, array in self._clut_arrays.items()}
        else:
            self._palette_offsets, bases = layout
            atlas = self._upload_clut(np.concatenate(list(self._clut_arrays.values())))
            self.clut_map = dict.fromkeys(self._clut_arrays, atlas)
        if not self.index_buffer.isCreated():
            self.index_buffer.create()
        self.index_buffer.bind()
        self.index_buffer.allocate(indices.tobytes(), indices.nbytes)

        self.vao.bind()
        for buffer, array, size, location in (
            (self.vertex_buffer, positions, 3, 0),
            (self.color_buffer, colors, 3, 1),
            (self.texcoord_buffer, tex_coords, 2, 2),
            (self.window_buffer, windows, 1, 3),
            (self.level_buffer, levels, 1, 4),
            (self.palette_buffer, bases, 1, 6),
        ):
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            buffer.allocate(array.tobytes(), array.nbytes)
            GL.glEnableVertexAttribArray(location)
            GL.glVertexAttribPointer(location, size, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.index_buffer.bind()
        self.vao.release()

    def _clut_from_vram(self, address, transparent=False):
        """One 16-colour palette from VRAM, in the PSX's 5-bit BGR555, the same as
        MDATViewer.extract_clut_from_vram.

        The PSX decides transparency for each TEXEL. The top bit of a palette entry, STP, sets
        whether it can blend:

            word == 0x0000            never drawn
            STP set, primitive blends drawn over what is behind it, blended
            STP set, primitive opaque drawn opaque
            STP clear                 drawn opaque, ALWAYS

        So a primitive marked semi-transparent is only transparent where its palette has STP set.
        """
        if address < 0:
            # Captured untextured GPU polygons share the ordinary textured
            # draw path with an all-white synthetic palette. Their packet
            # colour is therefore shown directly, including its blend bit.
            alpha = 128 if transparent else 255
            return np.full((16, 4), (255, 255, 255, alpha), dtype=np.uint8)
        return self._filtered(
            self._clut_from_bytes(bytes(self.vram_raw_bytes[address : address + 32]), transparent)
        )

    # True where one palette is used by both semi-transparent and opaque faces (the level view). STP
    # is then always kept, and each draw call sets whether it is used.
    shared_palettes = False
    palette_filter = None  # e.g. grey_palette: the time-stopped look

    def _filtered(self, array):
        return self.palette_filter(array) if self.palette_filter else array

    def set_palette_filter(self, function):
        """Show every palette changed by `function` (RGBA 16x4 -> RGBA 16x4), or unchanged."""
        if function is None and self.palette_filter is None:
            return
        # Not skipped when it is the same filter again: each load stage brings its own (ungreyed)
        # palettes with it, and they must go through it afresh.
        self.palette_filter = function
        for address in list(self._clut_arrays):
            self._clut_arrays[address] = self._clut_from_vram(
                address, self._clut_transparency.get(address, False)
            )
            self._cluts_dirty.add(address)
        self.update()

    @staticmethod
    def _clut_from_bytes(raw, transparent=False):
        """32 raw BGR555 bytes as the 16 RGBA entries used by the shader. Separate from
        _clut_from_vram, because the bytes of an animated palette come from the area's overlay
        (see formats/animation/clut_anim.py).
        """
        clut = []
        for i in range(16):
            at = i * 2
            if at + 1 >= len(raw):
                word = 0
            else:
                word = raw[at] | (raw[at + 1] << 8)
            r = (word & 0x1F) * 8
            g = ((word >> 5) & 0x1F) * 8
            b = ((word >> 10) & 0x1F) * 8
            if word == 0:
                alpha = 0
            elif transparent and (word & 0x8000):
                alpha = 128
            else:
                alpha = 255
            clut.append([r, g, b, alpha])
        return np.array(clut, dtype=np.uint8)

    @staticmethod
    def _upload_clut(clut_array):
        tex_id = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
        GL.glTexImage1D(GL.GL_TEXTURE_1D, 0, GL.GL_RGBA, len(clut_array), 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, clut_array)
        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        return tex_id

    # --- animated palettes -------------------------------------------

    def animated_clut_addresses(self):
        """ClutAnimationMixin's hook - every palette this model draws
        through. The groups are built by prepare_buffers()."""
        return self._clut_arrays.keys()

    def animation_source(self):
        """Hook of ClutAnimationMixin: where to search for UV animations."""
        return self.vram_raw_bytes, self.model_data

    def apply_uv_offsets(self, offsets):
        """ClutAnimationMixin's hook - shift a group's UVs. A uniform set
        per draw range, so no geometry is rebuilt to make water flow."""
        self.uv_offsets.update(offsets)
        self.update()

    def uv_offset_for(self, _group_index, clut):
        """How far a range drawn with this palette is shifted. Every part
        of a model steps together; the Level Editor draws more than one
        thing at once and overrides this."""
        return self.uv_offsets.get(clut, (0.0, 0.0))

    def apply_clut_palettes(self, palettes):
        """ClutAnimationMixin's hook - put palettes on screen.

        Written to the CPU-side arrays and left for _sync_gl, the way
        everything else in this view is: a file can be picked in the
        tree long before Qt has given the widget a context, so nothing
        here touches GL outside a paint."""
        for address, raw in palettes:
            if address not in self._clut_arrays:
                continue
            transparent = self._clut_transparency.get(address, False)
            self._clut_arrays[address] = (
                self._filtered(self._clut_from_bytes(raw, transparent))
                if raw is not None
                else self._clut_from_vram(address, transparent)
            )
            self._cluts_dirty.add(address)
        self.update()

    # --- what's on screen --------------------------------------------

    def toggle_texture_mode(self, checked):
        self.texture_mode_enabled = checked
        self.update()

    def toggle_origin(self, checked):
        self.show_origin = checked
        self.update()

    def toggle_culling(self, checked):
        # Applied in paintGL, because there may be no OpenGL context yet.
        self.culling_enabled = checked
        self.update()

    def toggle_spread(self, checked):
        self.spread = checked
        if self.model_data:
            self.prepare_buffers()
            self.frame_model()
        self.update()

    def set_group_hidden(self, index, hidden):
        if hidden:
            self.hidden_groups.add(index)
        else:
            self.hidden_groups.discard(index)
        self.update()

    def set_hidden_groups(self, hidden):
        self.hidden_groups = set(hidden)
        self.update()

    def save_gif(self):
        from gui.widgets import view_gif

        view_gif.save_view(self, self.export_name or "model")

    def set_highlighted_group(self, index):
        self.highlighted_group = index
        self.update()

    # --- picking one polygon ------------------------------------------

    @property
    def polygons(self):
        return (self.model_data or {}).get("polygons") or ()

    def picked_polygon(self):
        """The picked polygon's record, or None.

        Not called `selected`: LevelViewer subclasses this and keeps the
        instance it has selected in `self.selected`, which shadowed the
        method and turned every call into "int is not callable" the
        moment anything was picked in the level editor."""
        if self.selected_polygon is None:
            return None
        return self.polygons[self.selected_polygon]

    def select(self, polygon=None):
        """Pick one polygon, or nothing.

        Picking one highlights the part it belongs to as well, since a
        polygon is only ever looked at as part of its group."""
        if polygon is not None and not 0 <= polygon < len(self.polygons):
            polygon = None
        self.selected_polygon = polygon
        group = self.polygons[polygon]["group"] if polygon is not None else None
        self._build_outline()
        self.update()
        self.selection_changed.emit(group, polygon)

    def drop_polygon(self):
        """Forget the picked polygon and keep the highlighted part. Nothing is emitted."""
        self.selected_polygon = None
        self._build_outline()
        self.update()

    def describe_selection(self):
        """The picked polygon as one addressable line, or None."""
        polygon = self.picked_polygon()
        if polygon is None:
            return None
        model = self.model_data
        where = f"SMST @ 0x{model['address']:X}"
        group = model["groups"][polygon["group"]]
        name = self._part_name(group.index)
        label = (
            _tr('group {0} ("{1}")').format(group.index, name)
            if name
            else _tr('group {0}').format(group.index)
        )
        owner = f"{label} (@ 0x{model['address'] + group.offset:X})"
        return f"{where}  {polygon_pick.describe_polygon(polygon, owner=owner)}"

    def _invalidate_pick_cache(self):
        self._pick_vertices = None
        self._face_polygon = None

    def _model_view_projection(self):
        """The same matrix paintGL draws with, so a click can be turned
        back into a ray through the model."""
        radius = self.scene_radius or 5.0
        projection = QMatrix4x4()
        projection.perspective(
            45.0, self.width() / max(self.height(), 1), max(0.01, radius / 500), max(100.0, radius * 10)
        )
        view = QMatrix4x4()
        view.rotate(self.camera_controls.camera_angle_v, 1.0, 0.0, 0.0)
        view.rotate(self.camera_controls.camera_angle_h, 0.0, 1.0, 0.0)
        view.translate(
            self.camera_controls.camera_x, self.camera_controls.camera_y, self.camera_controls.camera_z
        )
        return projection * view

    def pick(self, x, y):
        """Which polygon is under the widget point, or None."""
        if not self.polygons:
            return None
        ray = polygon_pick.ray_through(self._model_view_projection(), x, y, self.width(), self.height())
        if ray is None:
            return None
        hit = self._nearest_face(*ray)
        return None if hit is None else int(self._face_polygon[hit[0]])

    def _nearest_face(self, origin, direction):
        """(triangle, distance) of the nearest one drawn along a ray, or None."""
        if self._pick_vertices is None:
            # The posed or spread positions and not the rest ones, so that picking matches the
            # screen.
            self._pick_vertices = self._positions().astype(np.float64)
            self._pick_faces, self._face_polygon = polygon_pick.build_face_index(
                self.model_data["faces"], self.polygons, len(self.model_data["faces"])
            )
        # A hidden part is not on screen, so it cannot be clicked through
        # the gap where it is not being drawn.
        drawable = None
        if self.hidden_groups:
            hidden = np.array([p["group"] in self.hidden_groups for p in self.polygons], dtype=bool)
            drawable = ~hidden[self._face_polygon]
        return polygon_pick.nearest_face(
            origin,
            direction,
            self._pick_vertices,
            self._pick_faces,
            drawable,
            mvp=self._model_view_projection(),
        )

    def sight_distance(self, eye, forward):
        """How far off the surface straight ahead is, or None: where the wheel stops."""
        hit = self._nearest_face(eye, forward) if self.polygons else None
        return None if hit is None else hit[1]

    def keyPressEvent(self, event):
        """F frames what is picked, the way every viewport does."""
        if event.key() == Qt.Key.Key_F and not event.isAutoRepeat():
            self.frame_selection()
            return
        if self.looks and self.looks.key(event):
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        # Left-click selects a polygon. With the navigation key held the drag moves the camera
        # instead (see gui/widgets/camera_controls.py).
        if event.button() == Qt.MouseButton.LeftButton and not navigating(event):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            point = event.position().toPoint()
            self.select(self.pick(point.x(), point.y()))
            line = self.describe_selection()
            print(f"selected: {line}" if line else "selected: nothing")
            return
        super().mousePressEvent(event)

    def _build_outline(self):
        """The picked polygon, filled and outlined. Stored on the CPU, because there may be no GL context yet, and uploaded by paintGL.
        """
        positions, colors, self.outline_runs = [], [], ()
        polygon = self.picked_polygon()
        if polygon is not None:
            verts = self._pick_vertices if self._pick_vertices is not None else self._positions()
            first = polygon["first_vertex"]
            for n in range(first + 1, first + polygon["vertex_count"] - 1):
                for corner in (first, n, n + 1):
                    positions.extend(verts[corner])
            filled = len(positions) // 3
            positions.extend(polygon_pick.outline_segments(polygon, verts))
            ring = len(positions) // 3 - filled
            colors = POLYGON_OUTLINE * (filled + ring)
            self.outline_runs = (
                (GL.GL_TRIANGLES, 0, filled, POLYGON_FILL),
                (GL.GL_LINES, filled, ring, 1.0),
            )
        self._outline_arrays = (np.array(positions, dtype=np.float32), np.array(colors, dtype=np.float32))

    def _sync_outline(self):
        if self._outline_arrays is None:
            return
        positions, colors = self._outline_arrays
        self._outline_arrays = None
        self.outline_vertex_count = positions.size // 3
        if not self.outline_vertex_count:
            return
        if not self.outline_vao.isCreated():
            self.outline_vao.create()
        self.outline_vao.bind()
        for buffer, array, location in ((self.outline_vbo, positions, 0), (self.outline_cbo, colors, 1)):
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            buffer.allocate(array.tobytes(), array.nbytes)
            GL.glEnableVertexAttribArray(location)
            GL.glVertexAttribPointer(location, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.outline_vao.release()

    def outlined_part(self):
        """The part drawn with a silhouette: the highlighted one, or the picked polygon's."""
        polygon = self.picked_polygon()
        part = polygon["group"] if polygon is not None else self.highlighted_group
        return None if part in self.hidden_groups else part

    def _draw_silhouette(self, textured):
        """A line around the selected part, over everything, as around an object in the level editor."""
        part = self.outlined_part()
        ranges = [r for r in self.draw_ranges if r[0] == part]
        if not ranges:
            return
        program = self.shader_program
        shifts = silhouette.offsets(self.width(), self.height())

        def draw(instanced):
            program.setUniformValue("outlineInstances", instanced)
            for group, clut, first, count, *_rest in ranges:
                program.setUniformValue("uvOffset", QVector2D(*self.uv_offset_for(group, clut)))
                GL.glBindTexture(GL.GL_TEXTURE_1D, self.clut_map.get(clut) or 0)
                GL.glDrawElementsInstanced(
                    GL.GL_TRIANGLES,
                    count,
                    GL.GL_UNSIGNED_INT,
                    ctypes.c_void_p(first),
                    len(shifts) if instanced else 1,
                )

        program.setUniformValue("useTextures", textured)
        program.setUniformValue("useFlat", True)
        program.setUniformValue("flatColor", QVector3D(*PART_OUTLINE))
        program.setUniformValueArray("outlineOffsets", shifts)
        self._set_carry(self.carries.get(part))
        GL.glActiveTexture(GL.GL_TEXTURE1)
        self.vao.bind()
        with silhouette.stencil():
            silhouette.ring(draw)
        self.vao.release()
        self._set_carry(None)
        program.setUniformValue("uvOffset", QVector2D(0.0, 0.0))
        program.setUniformValue("outlineInstances", False)
        program.setUniformValue("useFlat", False)

    def _draw_outline(self):
        """The selection, drawn untextured and on top of the model."""
        self._sync_outline()
        if not self.outline_vertex_count:
            return
        self.shader_program.setUniformValue("useTextures", False)
        culling = GL.glIsEnabled(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_DEPTH_TEST)
        self.outline_vao.bind()
        for mode, first, count, alpha in self.outline_runs:
            if count:
                self.shader_program.setUniformValue("alpha", alpha)
                GL.glDrawArrays(mode, first, count)
        self.outline_vao.release()
        self.shader_program.setUniformValue("alpha", 1.0)
        GL.glEnable(GL.GL_DEPTH_TEST)
        if culling:
            GL.glEnable(GL.GL_CULL_FACE)

    def _sync_markers(self):
        if self._marker_arrays is None:
            return
        positions, colors = self._marker_arrays
        self._marker_arrays = None
        self.marker_vertex_count = positions.size // 3
        if not self.marker_vertex_count:
            return
        if not self.marker_vao.isCreated():
            self.marker_vao.create()
        self.marker_vao.bind()
        for buffer, array, location in ((self.marker_vbo, positions, 0), (self.marker_cbo, colors, 1)):
            if not buffer.isCreated():
                buffer.create()
            buffer.bind()
            buffer.allocate(array.tobytes(), array.nbytes)
            GL.glEnableVertexAttribArray(location)
            GL.glVertexAttribPointer(location, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)
        self.marker_vao.release()

    def _draw_empty_markers(self):
        """Placeholders for parts without geometry in the spread view.

        Depth-tested, unlike the selection outline, so parts in front cover them.
        """
        self._sync_markers()
        if not self.marker_vertex_count:
            return
        self.shader_program.setUniformValue("useTextures", False)
        self.shader_program.setUniformValue("alpha", 1.0)
        self.marker_vao.bind()
        GL.glDrawArrays(GL.GL_LINES, 0, self.marker_vertex_count)
        self.marker_vao.release()

    def export_to_gltf(self):
        """Export the model, rigged if its skeleton is known.

        The skeleton is the one found by the ANMP viewer for this area.
        """
        if not self.model_data:
            QMessageBox.warning(self, _tr("Nothing to export"), _tr("No SMST is loaded."))
            return
        file_path, unlit = export_dialog.ask_model_path(self, _tr("Save model"), self.export_name or "model")
        if not file_path:
            return
        try:
            write = gltf_export.write_gltf if file_path.lower().endswith(".gltf") else gltf_export.write_glb
            write(
                file_path,
                self.model_data,
                self.vram_raw_bytes,
                groups=self.groups,
                bones=self.export_bones,
                name=self.export_name or "model",
                skip=self.hidden_groups,
                unlit=unlit,
            )
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write it:\n\n{0}").format(e))
            return
        rigged = _tr(" with its skeleton") if self.export_bones else ""
        QMessageBox.information(
            self,
            _tr("Exported"),
            _tr('Wrote the model{0} and {1} baked palette texture(s).').format(
                rigged, len({e[1] for e in self.model_data.get('texture_info') or ()})
            ),
        )

    # --- camera ------------------------------------------------------

    def frame_model(self, heading=MODEL_HEADING, pitch=MODEL_PITCH):
        """Show the whole model, from an angle that suits a character. The size found here also sets
        the camera's step and speed (see gui/widgets/camera_controls.py).
        """
        scene = scene_of(self._positions()) if self.model_data else None
        if scene is None:
            return
        centre, radius = scene
        self.scene_radius = radius
        self.stand_on(self._shown_points())
        self.camera_controls.glide_frame(centre, radius, heading, pitch, lift=MODEL_LIFT)
        self.update()

    def frame_selection(self):
        """Move the camera to the picked polygon with the same angle, or to the highlighted part, or to
        everything shown. Used by F in every view.
        """
        self.camera_controls.glide_to_points(self._selection_points())
        self.update()

    def _picked_points(self):
        """The vertices of the picked polygon or the highlighted part, or None without either."""
        if self.highlighted_group is None and self.selected_polygon is None:
            return None
        points = self._selection_points()
        return None if points is None or len(points) == len(self._positions()) else points

    def _selection_points(self):
        """The vertices, in GL units, of the picked polygon, or of the highlighted part, or of every part
        that is shown."""
        positions = self._positions()
        polygon = self.picked_polygon()
        if polygon is not None:
            return positions[polygon["first_vertex"] : polygon["first_vertex"] + polygon["vertex_count"]]
        group = next((g for g in self.groups if g.index == self.highlighted_group), None)
        if group is None and self.highlighted_group is not None:
            groups = list(self.groups)
            if 0 <= self.highlighted_group < len(groups):
                group = groups[self.highlighted_group]
        if group is not None and group.vertex_count:
            return positions[group.first_vertex : group.first_vertex + group.vertex_count]
        return self._shown_points()

    # --- GL ----------------------------------------------------------

    def _set_depth_cue(self, program):
        """LevelViewer supplies area haze; standalone model views leave it off."""
        program.setUniformValue('hazeMode', 0)
        if program is self.shader_program:
            program.setUniformValue('plainTextures', not self.colours_action.isChecked())

    def initializeGL(self):
        GL.glClearColor(0.1, 0.1, 0.1, 1.0)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

        self.shader_program = gl_draw.ShaderProgram()
        if not self.shader_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Vertex,
            """
                #version 330 core
                """
            + depth_cue.GLSL
            + """
                layout(location = 0) in vec3 position;
                layout(location = 1) in vec3 color;
                layout(location = 2) in vec2 texCoord;
                layout(location = 3) in float flags;
                // How many coplanar faces this one is drawn over - see
                // psx/draw_order.py; DEPTH_TIE is its step.
                layout(location = 4) in float level;
                layout(location = 5) in float hiddenCell;
                layout(location = 6) in float paletteBase;
                uniform mat4 modelViewProjection;
                // A shift in NDC units, for a selection outline drawn as
                // the silhouette moved a few pixels each way.
                uniform vec2 clipOffset;
                // An actor going about: where each of its pieces has got to,
                // three rows of a matrix each, up to which vertex.
                uniform int carryCount;
                uniform float carryEnds[48];
                uniform vec4 carryRows[144];
                uniform bool outlineInstances;
                uniform vec2 outlineOffsets[32];
                // Vertex runs (first, count) left out, or the only ones kept
                // (when keepCount > 0): a hidden part, or one part's silhouette.
                uniform vec2 hiddenSpans[16];
                uniform int hiddenCount;
                uniform vec2 keepSpans[16];
                uniform int keepCount;
                out vec3 fragColor;
                out vec3 originalColor;
                out vec2 fragTexCoord;
                flat out int fragFlags;
                flat out int fragPalette;
                const float DEPTH_TIE = 4.76837158e-7;
                void main() {
                    vec3 at = position;
                    if (carryCount > 0) {
                        int n = 0;
                        while (n < carryCount - 1 && float(gl_VertexID) >= carryEnds[n]) n++;
                        vec4 from = vec4(position, 1.0);
                        at = vec3(dot(carryRows[n * 3], from), dot(carryRows[n * 3 + 1], from),
                                  dot(carryRows[n * 3 + 2], from));
                    }
                    gl_Position = modelViewProjection * vec4(at, 1.0);
                    vec2 shift = clipOffset;
                    if (outlineInstances) shift += outlineOffsets[gl_InstanceID];
                    gl_Position.xy += shift * gl_Position.w;
                    gl_Position.z -= level * DEPTH_TIE * gl_Position.w;
                    originalColor = color;
                    fragColor = mix(color, hazeColor,
                        hazeAmount(at, gl_Position.w, int(flags + 0.5)));
                    fragTexCoord = texCoord;
                    fragFlags = int(flags + 0.5);
                    fragPalette = int(paletteBase);
                    float vid = float(gl_VertexID);
                    bool drop = hiddenCell > 0.5;
                    for (int i = 0; i < hiddenCount; i++)
                        if (vid >= hiddenSpans[i].x && vid < hiddenSpans[i].x + hiddenSpans[i].y)
                            drop = true;
                    if (keepCount > 0) {
                        bool inside = false;
                        for (int i = 0; i < keepCount; i++)
                            if (vid >= keepSpans[i].x && vid < keepSpans[i].x + keepSpans[i].y)
                                inside = true;
                        drop = drop || !inside;
                    }
                    // Off the screen: a triangle of three such vertices is clipped.
                    if (drop) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
                }
                """,
        ):
            print("Vertex shader compilation failed:", self.shader_program.log())

        if not self.shader_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Fragment,
            """
                #version 330 core
                in vec2 fragTexCoord;
                in vec3 fragColor;
                in vec3 originalColor;
                uniform float weatherOpacity;
                out vec4 outColor;

                uniform sampler2D indexTexture;
                uniform sampler1D clutTexture;
                uniform bool useTextures;
                uniform float alpha;
                uniform float hiddenFadeRange;
                // Fades what is hidden by how far behind it is, too: the depth of
                // the picture and how depth goes with distance; 0 leaves it out.
                uniform float buriedRange;
                uniform sampler2D sceneDepth;
                uniform vec2 sceneDepthOrigin;
                uniform vec2 depthTerms;
                // Which texels this pass wants: 0 all, 1 only the ones
                // the hardware draws opaque, 2 only the ones it blends.
                // A semi-transparent face carries both - the palette
                // decides per texel - and a blend function is per draw,
                // so they are drawn in separate passes.
                uniform int texelClass;
                // What weight a blended texel gets, which is the part of
                // the PSX's blend mode that a blend function cannot say.
                uniform float blendWeight;
                uniform bool stpOpaque;
                // The textures by themselves, without vertex colours or haze.
                uniform bool plainTextures;
                // Whole frames along the texture page, for the surfaces
                // that animate by UV - see formats/animation/uv_anim.py.
                uniform vec2 uvOffset;
                // Faces drawn through a texture window, and each window's
                // (cell u, cell v, scroll u, scroll v) in texels - see
                // game/visuals/texture_window.py.
                flat in int fragFlags;
                flat in int fragPalette;
                """
            + depth_cue.PALETTE_GLSL
            + """
                uniform bool windowed;
                uniform int windowFastFlag;
                uniform int windowSlowFlag;
                uniform vec4 windowFast;
                uniform vec4 windowSlow;
                uniform int windowFastSkip;
                uniform int windowSlowSkip;
                uniform bool windowFastAdd;
                uniform bool windowSlowAdd;
                uniform bool windowFastModels;
                uniform bool windowSlowModels;
                uniform int windowModelBit;

                bool takes(int flag, int skip, bool models) {
                    return (fragFlags & flag) != 0
                        && (skip == 0 || (fragFlags & skip) != skip)
                        && (models || (fragFlags & windowModelBit) == 0);
                }

                vec2 windowUv(vec2 uv) {
                    if (!windowed)
                        return uv;
                    vec4 w;
                    bool add;
                    if (takes(windowFastFlag, windowFastSkip, windowFastModels)) {
                        w = windowFast;
                        add = windowFastAdd;
                    } else if (takes(windowSlowFlag, windowSlowSkip, windowSlowModels)) {
                        w = windowSlow;
                        add = windowSlowAdd;
                    } else
                        return uv;
                    vec2 size = vec2(4096.0, 512.0);
                    vec2 texel = floor(uv * size);
                    vec2 page = floor(texel / 256.0) * 256.0;
                    // Added to the uv bytes, or an E2 window's cell.
                    vec2 local = add ? mod(texel - page + w.xy, 256.0)
                                     : w.xy + mod(texel - page + w.zw, 64.0);
                    return (page + local + 0.5) / size;
                }

                // One flat colour over everything drawn: the selection
                // outline and the mask it is cut from.
                uniform bool useFlat;
                uniform vec3 flatColor;

                void main() {
                    if (useFlat) {
                        // Cut-out texels stay out of the silhouette.
                        if (useTextures) {
                            float i = floor(texture(indexTexture, windowUv(fragTexCoord + uvOffset)).r * 15.0 + 0.5);
                            if (texelFetch(clutTexture, fragPalette + int(i), 0).a < 0.01)
                                discard;
                        }
                        outColor = vec4(flatColor, 1.0);
                        return;
                    }
                    if (useTextures) {
                        // The atlas holds each 4-bit index as index * 17
                        // over 255, so this comes back a whisker either
                        // side of a whole number - round it to one, then
                        // read the MIDDLE of that palette entry. Sampling
                        // at index / 16.0 is the entry's own edge, and a
                        // whisker short of it is the entry before.
                        float index = floor(texture(indexTexture, windowUv(fragTexCoord + uvOffset)).r * 15.0 + 0.5);
                        vec4 clutColor = texelFetch(clutTexture, fragPalette + int(index), 0);
                        if (clutColor.a < 0.01)
                            discard;
                        // Alpha 0.5 out of the palette means the entry
                        // set its STP bit and the hardware blends it;
                        // 1.0 means it does not, whatever the primitive
                        // asked for.
                        // A palette shared with semi-transparent faces still
                        // carries STP; an opaque face ignores it.
                        if (stpOpaque && clutColor.a < 0.9)
                            clutColor.a = clutColor.a < 0.499 ? 254.0 / 255.0 : 1.0;
                        bool blended = clutColor.a < 0.9;
                        if (texelClass == 1 && blended) discard;
                        if (texelClass == 2 && !blended) discard;
                        vec3 fogged = tintedPalette(clutColor, fragFlags) * fragColor;
                        outColor = vec4(mix(clutColor.rgb * originalColor, fogged, weatherOpacity), 1.0);
                        if (plainTextures) outColor.rgb = clutColor.rgb;
                        outColor.a = (blended ? blendWeight : 1.0) * alpha;
                    } else {
                        float fade = hiddenFadeRange > 0.0
                            ? 1.0 / (1.0 + pow((1.0 / gl_FragCoord.w) / hiddenFadeRange, 2.0)) : 1.0;
                        if (buriedRange > 0.0) {
                            float front = texelFetch(sceneDepth, ivec2(gl_FragCoord.xy - sceneDepthOrigin), 0).r * 2.0 - 1.0;
                            float behind = max(1.0 / gl_FragCoord.w - depthTerms.y / (front - depthTerms.x), 0.0);
                            fade /= 1.0 + pow(behind / buriedRange, 2.0);
                        }
                        outColor = vec4(mix(originalColor, fragColor, weatherOpacity), alpha * fade);
                        if (plainTextures) outColor.rgb = vec3(0.7);
                    }
                }
                """,
        ):
            print("Fragment shader compilation failed:", self.shader_program.log())

        if not self.shader_program.link():
            print("Shader program linking failed:", self.shader_program.log())

        self.vao.create()
        self.vertex_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.color_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.texcoord_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.window_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.level_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.palette_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.index_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.IndexBuffer)

    def resizeGL(self, w, h):
        self.camera_controls.display_center = [w // 2, h // 2]
        GL.glViewport(0, 0, w, h)
        self._place_labels()

    def _update_stats_label(self):
        model = self.model_data
        cam = self.camera_controls
        parts = len(self.groups)
        shown = parts - len(self.hidden_groups)
        line = _tr('Parts: {0}/{1}  Tris: {2}  Quads: {3}').format(
            shown,
            parts,
            model.get('tri_count', 0) if model else 0,
            model.get('quad_count', 0) if model else 0,
        )
        moving = set(self.clut_animations) | set(self.uv_animations)
        if moving:
            animated = sorted({group for group, clut, _o, _c, _t, _b in self.draw_ranges if clut in moving})
            what = []
            if self.clut_animations:
                what.append(_tr('{0} palette(s)').format(len(self.clut_animations)))
            if self.uv_animations:
                what.append(f"{len(self.uv_animations)} UV")
            line += _tr('  Animated: {0} on part(s) {1}').format(', '.join(what), _runs_text(animated))
        self._set_stats_text(line + "\n" + cam.status_text())

    def draw_backdrop(self):
        """Anything that goes behind the model, drawn after the clear
        and before the geometry: the mist here (gui/widgets/mist.py), and the
        area's background picture in gui/level/level_viewer.py."""
        if not self.misty or self.transparent_background:
            return
        if self._mist is None:
            from gui.widgets.mist import Mist

            self._mist = Mist(self)
        self._mist.draw(still=self.recording, **self.backdrop())

    def backdrop(self):
        """More arguments of Mist.draw()."""
        return dict(floor=self.floor_y, size=self.grid_size, middle=self.stand_middle)

    def stand_on(self, points):
        """Put the floor grid under these points."""
        points = np.asarray(points, dtype=float).reshape(-1, 3)
        heights = points[:, 1]
        if len(heights):
            self.stand_middle = tuple((points[:, ::2].min(axis=0) + points[:, ::2].max(axis=0)) / 2)
            self.floor_y = heights.min() - 0.02
            self.grid_size = max(0.55, np.ptp(heights) * 0.31)

    def _shown_points(self):
        """The vertices of the parts that are not hidden, or all of them when every part is."""
        positions = self._positions()
        shown = [
            positions[g.first_vertex : g.first_vertex + g.vertex_count]
            for g in self.groups
            if g.vertex_count and g.index not in self.hidden_groups
        ]
        return np.concatenate(shown) if shown else positions

    def paintGL(self):
        self._sync_gl()
        # Reset the state the passes below expect. An overlay may have left blending on or depth
        # writes off, and without depth writes glClear does not clear the depth either.
        GL.glDepthMask(GL.GL_TRUE)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendEquation(GL.GL_FUNC_ADD)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glClearColor(*theme.view_background((0.1, 0.1, 0.1)), 0.0 if self.transparent_background else 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        self.draw_backdrop()
        if self.culling_enabled:
            GL.glEnable(GL.GL_CULL_FACE)
            GL.glCullFace(GL.GL_BACK)
        else:
            GL.glDisable(GL.GL_CULL_FACE)
        self._refresh_stats()
        if not self.model_data or not self.draw_ranges:
            return

        radius = self.scene_radius or 5.0
        if not self.shader_program.bind():
            return
        self.shader_program.setUniformValue("modelViewProjection", self._model_view_projection())
        self._set_depth_cue(self.shader_program)

        # No VRAM means no palettes, and an untextured model is far more
        # use than a model that discards every fragment it draws.
        textured = self.texture_mode_enabled and bool(self.vram_raw_bytes)
        self.shader_program.setUniformValue("useTextures", textured)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.index_texture or 0)
        self.shader_program.setUniformValue("indexTexture", 0)
        self.shader_program.setUniformValue("clutTexture", 1)
        windows = self.texture_windows
        self.shader_program.setUniformValue("windowed", bool(windows))
        self.shader_program.setUniformValue("windowFast", QVector4D(*windows.get(1, (0.0, 0.0, 0.0, 0.0))))
        self.shader_program.setUniformValue("windowSlow", QVector4D(*windows.get(2, (0.0, 0.0, 0.0, 0.0))))
        by_mode = {rule.mode: rule for rule in self.window_rules}
        for mode, name in ((1, "Fast"), (2, "Slow")):
            rule = by_mode.get(mode)
            self.shader_program.setUniformValue(f"window{name}Flag", rule.flag if rule else 0)
            self.shader_program.setUniformValue(f"window{name}Skip", rule.skip if rule else 0)
            self.shader_program.setUniformValue(f"window{name}Add", bool(rule and rule.add))
            self.shader_program.setUniformValue(f"window{name}Models", bool(rule and rule.models))
        self.shader_program.setUniformValue("windowModelBit", texture_window.MODEL)

        self.vao.bind()
        self.shader_program.setUniformValue("texelClass", 0)
        self.shader_program.setUniformValue("blendWeight", 1.0)
        if self.looks and self.looks.lines_only:
            self.looks.draw_lines()
        else:
            self._draw_faces()
            if self.looks and self.wireframe_action.isChecked():
                self.looks.draw_lines()
                self.shader_program.setUniformValue("useTextures", textured)
        self.vao.release()
        self._draw_empty_markers()
        # A saved GIF shows the model without the selection.
        if not (self.transparent_background or getattr(self, "recording", False)):
            self._draw_silhouette(textured)
            self._draw_outline()
        if self.show_origin:
            # Drawn without a texture and at full alpha, because the marker is not part of the
            # model.
            self.shader_program.setUniformValue("useTextures", False)
            self.shader_program.setUniformValue("alpha", 1.0)
            self.origin_axes.draw(radius)
        self.shader_program.release()
        if not self.transparent_background:
            # Blending leaves holes in the alpha, which show as wrong colours.
            GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_TRUE)
            GL.glClearColor(0.0, 0.0, 0.0, 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)

    def _draw_faces(self):
        """The model in the order of the game: solid faces, then those that blend."""
        self._draw_pass(transparent=False)

        # A semi-transparent face still has mostly solid texels, because the palette decides per
        # texel. Its opaque texels are drawn first, with depth writing, like ordinary geometry.
        modes = sorted({r[5] for r in self.draw_ranges if r[4]})
        if modes:
            self.shader_program.setUniformValue("texelClass", 1)
            self._draw_pass(transparent=True)

        # Extra objects of the view are drawn here, after the solid faces and before the blended
        # ones, so that a sprite inside a transparent surface is drawn correctly.
        self._draw_between_passes()

        if modes:
            # Then the texels that really do blend, each face with its own
            # of the PSX's four modes, in the order they were drawn.
            # Treating them all as additive washed out everything that
            # asked for the half-and-half mix (the boss pigs, 70% HALF).
            GL.glDepthMask(GL.GL_FALSE)
            self.shader_program.setUniformValue("texelClass", 2)
            self._draw_pass(transparent=True, blend=ORDERED)
            GL.glBlendEquation(GL.GL_FUNC_ADD)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
            GL.glDepthMask(GL.GL_TRUE)
            self.shader_program.setUniformValue("texelClass", 0)
            self.shader_program.setUniformValue("blendWeight", 1.0)

    def _draw_between_passes(self):
        """Hook for a view that draws its own objects between the solid and the blended faces. It
        must restore the shader, the VAO and texture unit 0.
        """

    @staticmethod
    def _set_blend(mode):
        """Put OpenGL into one of the PSX's four blend modes.

        The palette hands each texel an alpha of 0.5 when its STP bit is
        set and 1.0 when it is not, so the fixed-function blend does the
        rest: a texel the hardware would leave opaque comes through at
        full weight in every mode below."""
        GL.glBlendEquation(GL.GL_FUNC_ADD)
        if mode == ADD:  # B + F
            GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)
        elif mode == SUBTRACT:  # B - F
            # Only the colour: without its alpha the picture has a hole there.
            GL.glBlendEquationSeparate(GL.GL_FUNC_REVERSE_SUBTRACT, GL.GL_FUNC_ADD)
            GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)
        elif mode == QUARTER:  # B + F/4
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE)
        else:  # HALF: B/2 + F/2
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

    def _set_carry(self, carry):
        """Draw the following faces moved by (vertex ends, (n, 3, 4) matrices), one run of vertices
        each; None: not moved.
        """
        program = self.shader_program
        program.setUniformValue("carryCount", 0 if carry is None else len(carry[0]))
        if carry is not None:
            ends, rows = carry
            GL.glUniform1fv(program.uniformLocation("carryEnds"), len(ends), ends)
            GL.glUniform4fv(program.uniformLocation("carryRows"), len(ends) * 3, rows)

    def _draw_pass(self, transparent, blend=None):
        """Draw the ranges of one kind. `blend` ORDERED draws every
        blended range in buffer order, each with its own mode."""
        carried = None
        bound = None
        shifted = None
        mode = None
        self.shader_program.setUniformValue("alpha", 1.0)
        GL.glActiveTexture(GL.GL_TEXTURE1)
        # Every range in this pass treats the shared palette's STP bit alike.
        if self.shared_palettes:
            self.shader_program.setUniformValue("stpOpaque", not transparent)
        first = pending = 0
        animated = self.uv_offsets
        for group_index, clut, offset, count, is_transparent, face_blend in self.draw_ranges:
            if is_transparent != transparent or group_index in self.hidden_groups:
                continue
            if blend is not ORDERED and blend is not None and face_blend != blend:
                continue
            uv = self.uv_offset_for(group_index, clut) if animated else (0.0, 0.0)
            carry = self.carries.get(group_index)
            tex_id = self.clut_map.get(clut)
            change_blend = blend is ORDERED and face_blend != mode
            # Only merge neighbours in the index buffer, in original PSX order.
            if pending:
                if (offset == first + pending * 4 and not change_blend
                        and uv == shifted and carry is carried and tex_id == bound):
                    pending += count
                    continue
                gl_draw.draw_elements(GL.GL_TRIANGLES, pending, GL.GL_UNSIGNED_INT, ctypes.c_void_p(first))
            first, pending = offset, count
            if change_blend:
                self._set_blend(face_blend)
                self.shader_program.setUniformValue("blendWeight", WEIGHTS[face_blend])
                mode = face_blend
            if uv != shifted:
                self.shader_program.setUniformValue("uvOffset", QVector2D(*uv))
                shifted = uv
            if carry is not carried:
                self._set_carry(carry)
                carried = carry
            if tex_id and tex_id != bound:
                gl_draw.bind_texture(GL.GL_TEXTURE_1D, tex_id)
                bound = tex_id
        if pending:
            gl_draw.draw_elements(GL.GL_TRIANGLES, pending, GL.GL_UNSIGNED_INT, ctypes.c_void_p(first))
        if carried is not None:
            self._set_carry(None)
        gl_draw.check_errors()
