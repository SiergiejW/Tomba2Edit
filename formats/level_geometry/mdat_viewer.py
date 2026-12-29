# mdat_viewer.py
import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader, QOpenGLVertexArrayObject, QOpenGLBuffer
from PyQt6.QtGui import QMatrix4x4, QImage, QAction, QVector2D, QVector4D
from OpenGL import GL
import formats.level_geometry.mdat as mdat
from psx import draw_order
from formats.blender import gltf_export
from game.visuals import texture_window
from formats.animation.clut_animation import ClutAnimationMixin
from gui.widgets.origin_axes import OriginAxes
from gui import gl_profile
from gui import theme
from gui.dialogs import export_dialog
from gui.widgets import collision_overlay, polygon_pick
from gui.widgets.collision_options import CollisionOptions, add_menu_button
from gui.widgets.camera_controls import (
    CONTROLS_HINT,
    LEVEL_HEADING,
    LEVEL_PITCH,
    CameraControls,
    CameraEventMixin,
    navigating,
    scene_of,
)
from formats.level_collision.scld_parser import load_scld
from formats.level_collision.scld_render import UNIT_SCALE, room_bounds, entries_in_bounds
import ctypes
from PyQt6.QtWidgets import QVBoxLayout, QLabel, QToolBar, QMessageBox, QStyle
from gui.i18n import tr as _tr

# The selection outline: yellow for the selected polygon, darker amber for the other polygons of its
# drawmap entry.
OUTLINE_WIDTH = 2.0
POLYGON_OUTLINE = (1.0, 0.92, 0.15)
ENTRY_OUTLINE = (0.80, 0.50, 0.05)


class MDATViewer(ClutAnimationMixin, CameraEventMixin, QOpenGLWidget):
    # (entry index or None, polygon index or None) whenever the
    # selection changes, so a list beside the view can follow a pick
    # made in the view itself.
    selection_changed = pyqtSignal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model_data = None
        self.source = None
        self.blob = None
        # Size of the visible room in GL units. Used for the clip planes and the camera steps.
        self.scene_radius = 0.0
        # The world origin - see gui/widgets/origin_axes.py.
        self.show_origin = False
        self.origin_axes = OriginAxes()
        self.vao = QOpenGLVertexArrayObject()
        self.vertex_buffer = QOpenGLBuffer()
        self.color_buffer = QOpenGLBuffer()
        self.index_buffer = QOpenGLBuffer()
        self.shader_program = QOpenGLShaderProgram()
        self.texcoord_buffer = QOpenGLBuffer()
        self.window_buffer = QOpenGLBuffer()
        self.level_buffer = QOpenGLBuffer()
        self.vram_texture = None  # OpenGL texture ID
        # The palettes are read straight out of this at export time, and
        # a model can be exported before the view has ever been painted.
        self.vram_raw_bytes = bytearray()
        # Set by MainWindow from the tree row. Used as the default file name in save dialogs.
        self.export_name = None
        # Initialize the camera controls
        self.camera_controls = CameraControls(self)

        self.collision_data = None
        self.collision = collision_overlay.Overlay()
        self.show_collision = False
        self.clut_quad_tex = None
        self.clut_tri_tex = None
        self.clut_map = {}  # address -> GL texture ID
        self.clut_index_groups = {}  # address -> list of indices
        self.clut_transparency = {}  # address -> whether its faces blend

        # Animated textures - see formats/animation/clut_animation.py.
        self.uv_offsets = {}  # CLUT address -> (du, dv) in atlas units
        self.init_clut_animation()

        # What is picked out of the drawmap - an entry, and optionally
        # one polygon inside it. Both are indices into model_data.
        self.selected_entry = None
        self.selected_polygon = None
        self.outline_vao = QOpenGLVertexArrayObject()
        self.outline_vbo = QOpenGLBuffer()
        self.outline_cbo = QOpenGLBuffer()
        self.outline_vertex_count = 0
        self._outline_arrays = None  # built on the CPU, uploaded in paintGL
        self._face_polygon = None  # triangle -> polygon, for picking
        self._pick_vertices = None
        self._pick_faces = None

        self.toolbar = QToolBar(self)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.toolbar.setObjectName("viewerToolbar")

        # Texture mode button
        self.texture_mode_enabled = True  # Default to textured mode
        self.texture_mode_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogYesButton), _tr("Texture Mode"), self
        )
        self.texture_mode_action.setCheckable(True)
        self.texture_mode_action.setChecked(True)  # Start as enabled
        self.texture_mode_action.toggled.connect(self.toggle_texture_mode)
        self.toolbar.addAction(self.texture_mode_action)

        # Culling toggle. On by default, so that the walls nearest to the camera do not cover the
        # room.
        self.culling_enabled = True  # Track state
        self.culling_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload), _tr("Backface Culling"), self
        )
        self.culling_action.setCheckable(True)
        self.culling_action.setChecked(True)
        self.culling_action.toggled.connect(self.toggle_culling)
        self.toolbar.addAction(self.culling_action)

        # Collision overlay toggle - off by default, drawn once its SCLD
        # data has been loaded via load_collision_data().
        self.collision_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning), _tr("Show Collision"), self
        )
        self.collision_action.setCheckable(True)
        self.collision_action.setChecked(False)
        self.collision_action.setToolTip(
            _tr(
                "Draw the SCLD collision that falls inside this room. The Collision options "
                "button next to this one sets what is shown and the colours. The level editor "
                "and the SCLD viewer have the same menu."
            )
        )
        self.collision_action.toggled.connect(self.toggle_collision)
        self.toolbar.addAction(self.collision_action)
        self.collision_options = CollisionOptions.shared()
        self.collision_options.changed.connect(self._collision_style_changed)
        add_menu_button(
            self.toolbar,
            self.collision_options.menu(self),
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
        )

        self.toolbar.addAction(self.make_animate_action())

        frame_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
            _tr("Frame Level"),
            self,
        )
        frame_action.setToolTip(_tr("Show the whole room"))
        frame_action.triggered.connect(lambda: self.frame_level())
        self.toolbar.addAction(frame_action)

        self.origin_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowUp), _tr("Origin"), self
        )
        self.origin_action.setCheckable(True)
        self.origin_action.setChecked(self.show_origin)
        self.origin_action.setToolTip(
            _tr(
                "Mark the world origin: X red, Y green, Z blue, with the negative half of each "
                "axis dimmed. A room and its collision both use this origin, so it helps to "
                "check why they do not match."
            )
        )
        self.origin_action.toggled.connect(self.toggle_origin)
        self.toolbar.addAction(self.origin_action)

        # Export button
        self.export_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton), _tr("Export glTF"), self
        )
        self.export_action.triggered.connect(self.export_to_glb)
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

        # Stats overlay: triangle and quad count, and the camera position, updated every frame in
        # paintGL().
        self.stats_label = QLabel(self)
        self.stats_label.setObjectName("viewerOverlay")
        self.stats_label.raise_()

        # Controls hint overlay - static, bottom-right corner.
        self.controls_label = QLabel(self)
        self.controls_label.setObjectName("viewerOverlay")
        self.controls_label.setText(_tr("Left-click: select polygon\n") + _tr(CONTROLS_HINT))
        self.controls_label.raise_()
        from gui.widgets.camera_controls import install_orbit_view

        install_orbit_view(
            self,
            "mdat",
            False,
            lambda: (
                np.array(self.model_data["vertices"], dtype=np.float32) / UNIT_SCALE
                if self.model_data and self.model_data.get("vertices")
                else None
            ),
            _tr("Left-click: select polygon\n"),
        )

        # Layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)  # No margins
        layout.setSpacing(0)  # no space between the toolbars
        layout.addWidget(self.toolbar)
        layout.addStretch()

    def export_to_glb(self):
        """Write the level geometry out with its palettes baked in.

        No skeleton here - an MDAT (and the SCLD that reuses this view)
        is scenery, so it exports as one static mesh split by palette."""
        if not self.model_data:
            QMessageBox.warning(self, _tr("Nothing to export"), _tr("No model is loaded."))
            return
        file_path, unlit = export_dialog.ask_model_path(self, _tr("Save model"), self.export_name or "model")
        if not file_path:
            return
        try:
            write = gltf_export.write_gltf if file_path.lower().endswith(".gltf") else gltf_export.write_glb
            write(
                file_path, self.model_data, self.vram_raw_bytes, name=self.export_name or "model", unlit=unlit
            )
        except Exception as e:
            QMessageBox.critical(self, _tr("Export failed"), _tr("Couldn't write it:\n\n{0}").format(e))
            return
        cluts = len({e[1] for e in self.model_data.get("texture_info") or ()})
        QMessageBox.information(
            self, _tr("Exported"), _tr('Wrote the model and {0} baked palette texture(s).').format(cluts)
        )

    def toggle_origin(self, checked):
        self.show_origin = checked
        self.update()

    def toggle_culling(self, checked):
        # Applied in paintGL, because this can be set before the widget has an OpenGL context.
        self.culling_enabled = checked
        self.update()

    def toggle_texture_mode(self, checked):
        self.texture_mode_enabled = checked
        self.update()

    def toggle_collision(self, checked):
        self.show_collision = checked
        self.update()

    def _collision_style_changed(self):
        if self.collision_data is not None:
            self._prepare_collision_buffers()
            self.update()

    def load_collision_data(self, dat_file_path, dat_start, offset, size):
        """Load and buffer the SCLD collision data for the area currently
        on screen, so toggling "Show Collision" is instant. Safe to call
        with no matching SCLD (e.g. an area that has none) - just clears
        any previous overlay."""
        self.collision_data = None
        self.collision.clear()
        if dat_start is None:
            self.update()
            return False
        try:
            self.collision_data = load_scld(dat_file_path, dat_start, offset, size)
            self._prepare_collision_buffers()
            self.update()
            return True
        except Exception as e:
            print(f"Error loading collision data: {e}")
            return False

    def _prepare_collision_buffers(self):
        """Build the collision overlay for the room on screen, the level
        editor's way - gui/widgets/collision_overlay.py. One SCLD covers more world
        than a room, and a long entry can pass through several, so entries
        are cut against the room's bounds and then sample by sample."""
        entries = self.collision_data.entries if self.collision_data else []
        bounds = room_bounds(self.model_data.get("vertices") if self.model_data else None)
        lines = collision_overlay.add_scld(
            collision_overlay.Lines(),
            entries_in_bounds(entries, bounds),
            bounds=bounds,
            style=self.collision_options.style,
            all_entries=entries,
        )
        self.collision.set(lines, UNIT_SCALE)

    # --- picking out of the drawmap -----------------------------------

    def select(self, entry=None, polygon=None):
        """Select a drawmap entry, one polygon inside one, or neither.

        Passing a polygon selects its entry too - a polygon is only ever
        looked at as part of the entry it was read from."""
        polygons = (self.model_data or {}).get("polygons") or ()
        if polygon is not None and 0 <= polygon < len(polygons):
            entry = polygons[polygon]["entry"]
        else:
            polygon = None
        entries = (self.model_data or {}).get("entries") or ()
        if entry is not None and not 0 <= entry < len(entries):
            entry = None
        self.selected_entry = entry
        self.selected_polygon = polygon
        self._build_outline()
        self.update()
        self.selection_changed.emit(entry, polygon)

    def picked_polygon(self):
        """The selected polygon's record, or None."""
        polygons = (self.model_data or {}).get("polygons") or ()
        if self.selected_polygon is None:
            return None
        return polygons[self.selected_polygon]

    def _build_outline(self):
        """The line segments the selection is drawn with. Left on the
        CPU - a file can be picked in the tree before Qt has given this
        widget a context, and paintGL uploads it."""
        positions, colors = [], []
        model = self.model_data
        entries = (model or {}).get("entries") or ()
        polygons = (model or {}).get("polygons") or ()
        chosen = []
        if self.selected_entry is not None and self.selected_entry < len(entries):
            entry = entries[self.selected_entry]
            for i in range(entry["first_polygon"], entry["first_polygon"] + entry["polygon_count"]):
                if i != self.selected_polygon:
                    chosen.append((polygons[i], ENTRY_OUTLINE))
        if self.selected_polygon is not None and self.selected_polygon < len(polygons):
            chosen.append((polygons[self.selected_polygon], POLYGON_OUTLINE))

        for polygon, color in chosen:
            first, count = polygon["first_vertex"], polygon["vertex_count"]
            ring = model["vertices"][first : first + count]
            for i, point in enumerate(ring):
                nxt = ring[(i + 1) % count]
                positions.extend(point)
                positions.extend(nxt)
                colors.extend(color)
                colors.extend(color)

        self._outline_arrays = (
            np.array(positions, dtype=np.float32) / UNIT_SCALE,
            np.array(colors, dtype=np.float32),
        )

    def _sync_outline(self):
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

    def _model_view_projection(self):
        """The same matrix paintGL draws with, so a click can be turned
        back into a ray through the room."""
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
        """The polygon under the widget point, or None.

        Tested against the triangles on the CPU, so it does not need an OpenGL context.
        """
        model = self.model_data
        if not model or not model.get("polygons"):
            return None
        ray = polygon_pick.ray_through(self._model_view_projection(), x, y, self.width(), self.height())
        if ray is None:
            return None
        if self._face_polygon is None:
            self._build_face_index()
        return polygon_pick.nearest_polygon(
            ray[0],
            ray[1],
            self._pick_vertices,
            self._pick_faces,
            self._face_polygon,
            mvp=self._model_view_projection(),
        )

    def sight_distance(self, eye, forward):
        """How far off the surface straight ahead is, or None: where the wheel stops."""
        if not self.model_data or not self.model_data.get("polygons"):
            return None
        if self._face_polygon is None:
            self._build_face_index()
        hit = polygon_pick.nearest_face(
            eye, forward, self._pick_vertices, self._pick_faces, mvp=self._model_view_projection()
        )
        return None if hit is None else hit[1]

    def _build_face_index(self):
        """Arrays the ray test needs, and which triangle belongs to which
        polygon - a quad contributes two."""
        model = self.model_data
        self._pick_vertices = np.array(model["vertices"], dtype=np.float64) / UNIT_SCALE
        self._pick_faces, self._face_polygon = polygon_pick.build_face_index(
            model["faces"], model["polygons"], len(model["faces"])
        )

    def describe_selection(self):
        """The picked polygon as one addressable line, or None."""
        polygon = self.picked_polygon()
        if polygon is None:
            return None
        entries = (self.model_data or {}).get("entries") or ()
        entry = entries[polygon["entry"]] if polygon["entry"] < len(entries) else None
        owner = _tr('entry {0}').format(polygon['entry'])
        if entry is not None:
            owner += f" (@ 0x{entry['address']:X})"
        return polygon_pick.describe_polygon(polygon, owner=owner)

    def keyPressEvent(self, event):
        """F frames what is picked, the way every viewport does."""
        if event.key() == Qt.Key.Key_F and not event.isAutoRepeat():
            self.frame_selection()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        # Left-click selects a polygon. With the navigation key held the drag moves the camera
        # instead (see gui/widgets/camera_controls.py).
        if event.button() == Qt.MouseButton.LeftButton and not navigating(event):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            point = event.position().toPoint()
            self.select(polygon=self.pick(point.x(), point.y()))
            line = self.describe_selection()
            print(f"selected: {line}" if line else "selected: nothing")
            return
        super().mousePressEvent(event)

    def extract_clut_from_vram(self, clut_address, transparent=False):
        """One 16-colour palette, as the hardware reads it.

        The PSX decides transparency for each TEXEL. The top bit of a palette entry, STP, sets
        whether it can blend:

            word == 0x0000            never drawn
            STP set, primitive blends drawn over what is behind it, blended
            STP set, primitive opaque drawn opaque
            STP clear                 drawn opaque, ALWAYS

        So a primitive marked semi-transparent is only transparent where its palette has STP set.
        The boss pigs' faces are all marked, but their palettes mostly have STP clear, so they are
        solid. The water pig's mostly have it set.
        """
        # Direct linear address usage (NO x, y calculation here!)
        addr = clut_address  # linear address directly!
        raw = bytes(self.vram_raw_bytes[addr : addr + 32])
        return self.palette_texture(raw, transparent)

    @staticmethod
    def palette_texture(raw, transparent=False):
        """32 raw VRAM bytes as the 16 RGBA entries the shader samples. An animated palette's bytes
        come from the overlay (formats/animation/clut_anim.py) and go through here too.
        """
        clut = []
        for i in range(16):
            at = i * 2
            if at + 1 >= len(raw):
                word = 0
            else:
                word = raw[at] | (raw[at + 1] << 8)
            R = (word & 0x1F) * 8
            G = ((word >> 5) & 0x1F) * 8
            B = ((word >> 10) & 0x1F) * 8
            if word == 0:
                A = 0
            elif transparent and (word & 0x8000):
                A = 128
            else:
                A = 255
            clut.append([R, G, B, A])
        return np.array(clut, dtype=np.uint8)

    def set_vram_image(self, qimage, raw_vram=None):
        self.makeCurrent()

        if qimage.format() != QImage.Format.Format_RGBA8888:
            qimage = qimage.convertToFormat(QImage.Format.Format_RGBA8888)

        ptr = qimage.bits()
        ptr.setsize(qimage.sizeInBytes())
        self.vram_qimage = qimage
        # Store raw VRAM
        self.vram_raw_bytes = raw_vram if raw_vram else bytearray()
        if raw_vram is not None:
            self.vram_raw_bytes = raw_vram
        else:
            print("❌ WARNING: raw_vram missing when setting VRAM! CLUTs will fail.")
            self.vram_raw_bytes = bytearray()

        self.vram_bytes = ptr.asstring()
        self.vram_width = qimage.width()
        self.vram_height = qimage.height()

        # Upload as OpenGL index texture
        self.index_texture = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.index_texture)
        GL.glTexImage2D(
            GL.GL_TEXTURE_2D,
            0,
            GL.GL_RGBA,
            qimage.width(),
            qimage.height(),
            0,
            GL.GL_RGBA,
            GL.GL_UNSIGNED_BYTE,
            self.vram_bytes,
        )

        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        print("VRAM image uploaded as 32-bit RGBA texture (used as index map).")

    def upload_clut(self, clut_array):
        tex_id = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
        GL.glTexImage1D(GL.GL_TEXTURE_1D, 0, GL.GL_RGBA, 16, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, clut_array)
        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        return tex_id

    @staticmethod
    def _replace_clut(tex_id, clut_array):
        """Replace the 16 entries of a palette texture.

        The draw calls are grouped by palette (see prepare_buffers), so an animation only changes
        the texture and no buffer is rebuilt.
        """
        GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
        GL.glTexSubImage1D(GL.GL_TEXTURE_1D, 0, 0, 16, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, clut_array)

    def animated_clut_addresses(self):
        """ClutAnimationMixin's hook - every palette this room draws
        through. The groups are built by prepare_buffers()."""
        return self.clut_map.keys()

    def animation_source(self):
        """Hook of ClutAnimationMixin: where to search for UV animations."""
        return self.vram_raw_bytes, self.model_data

    def apply_uv_offsets(self, offsets):
        """Used by ClutAnimationMixin to shift a group's UVs. Done with one uniform per group,
        because the draw calls are already grouped by palette, so the buffers do not change.
        """
        self.uv_offsets.update(offsets)
        self.update()

    def _bind_uv_offset(self, clut_address):
        du, dv = self.uv_offsets.get(clut_address, (0.0, 0.0))
        self.shader_program.setUniformValue("uvOffset", QVector2D(du, dv))

    def apply_clut_palettes(self, palettes):
        """Put animated palettes on screen (called by ClutAnimationMixin). Only the 16 entries of a
        palette's texture change, so no buffer is rebuilt.
        """
        if not self.isValid():
            return
        self.makeCurrent()
        for address, raw in palettes:
            tex_id = self.clut_map.get(address)
            if tex_id is None:
                continue
            transparent = self.clut_transparency.get(address, False)
            self._replace_clut(
                tex_id,
                (
                    self.palette_texture(raw, transparent)
                    if raw is not None
                    else self.extract_clut_from_vram(address, transparent)
                ),
            )
        self._update_stats_label()
        self.update()

    def load_mdat_data(self, dat_file_path, dat_start, offset, size=None):
        """Load the MDAT at `offset` of the DAT file and show it."""
        clut_quad = np.random.randint(0, 256, (16, 4), dtype=np.uint8)  # RGBA
        clut_tri = np.random.randint(0, 256, (16, 4), dtype=np.uint8)
        self.makeCurrent()
        self.clut_tri_tex = self.upload_clut(clut_tri)
        self.clut_quad_tex = self.upload_clut(clut_quad)
        address = dat_start + offset
        print("at", address, f"({dat_start})")

        try:
            from formats.level_drawmaps.drwa_parser import blob_extent
            from formats.models.smst_parser import read_smst_bytes

            if size is None:
                with open(dat_file_path, 'rb') as stream:
                    size = blob_extent(stream, address)
            self.blob = read_smst_bytes(dat_file_path, address, size)
            self.source = (dat_file_path, address, size)
            self.model_data = mdat.parse_mdat(self.blob, address)
            self.prepare_buffers()  # <- use self.
            self.frame_level()
            self._update_stats_label()
            self.update()
            return True
        except Exception as e:
            print(f"Error loading MDAT data: {e}")
            self.source = self.blob = self.model_data = None
            return False

    def show_blob(self, blob):
        model = mdat.parse_mdat(blob, self.source[1] if self.source else 0)
        self.blob, self.model_data = bytes(blob), model
        self.select()
        self.prepare_buffers()
        self._update_stats_label()
        self.update()
        return True

    def prepare_buffers(self):
        if not self.model_data or not self.model_data.get("vertices"):
            return

        try:
            # The old room's palette textures are gone, so drop what was bound to them.
            # load_animations() binds again once the groups below exist.
            self.clear_clut_animations()
            self.uv_offsets = {}
            # Selections index the old model's arrays, so they go too.
            self.selected_entry = self.selected_polygon = None
            self._face_polygon = None
            self._build_outline()

            self.clut_map = {}
            self.clut_index_groups = {}

            index_offset = 0
            indices = []
            vertices = np.array(
                [
                    [v[0] / UNIT_SCALE, v[1] / UNIT_SCALE, v[2] / UNIT_SCALE]
                    for v in self.model_data['vertices']
                ],
                dtype=np.float32,
            ).flatten()

            colors = np.array(self.model_data['vertex_colors'], dtype=np.float32).flatten()

            tex_coords = np.array(
                [[t[0], t[1]] for t in self.model_data['texture_coords']], dtype=np.float32
            ).flatten()

            for i, face in enumerate(self.model_data['faces']):
                tex_info = self.model_data['texture_info'][i]
                clut_address = tex_info[1]

                if clut_address not in self.clut_index_groups:
                    self.clut_index_groups[clut_address] = []

                    # Generate a fake CLUT (16 random RGBA values)
                    _, clut_address, is_transparent = tex_info[0], tex_info[1], tex_info[2]
                    clut_array = self.extract_clut_from_vram(clut_address, is_transparent)
                    # print(f" CLUT 0x{clut_address:X}: {clut_array}")
                    self.clut_map[clut_address] = self.upload_clut(clut_array)
                    if not hasattr(self, 'clut_transparency'):
                        self.clut_transparency = {}
                    self.clut_transparency[clut_address] = is_transparent

                self.clut_index_groups[clut_address].extend(face)

            # Flatten all indices to a single buffer, keep per-group offsets
            index_offsets = {}
            group_indices = []
            for clut_address, face_indices in self.clut_index_groups.items():
                face_indices = np.array(face_indices, dtype=np.uint32)
                index_offsets[clut_address] = len(group_indices) * 4  # byte offset
                group_indices.extend(face_indices)

            all_indices = np.array(group_indices, dtype=np.uint32)

            self.index_buffer.create()
            self.index_buffer.bind()
            self.index_buffer.allocate(all_indices.tobytes(), all_indices.nbytes)

            self.index_offsets = index_offsets
            self.index_counts = {k: len(v) for k, v in self.clut_index_groups.items()}

            self.vao.bind()

            # Vertex buffer
            self.vertex_buffer.create()
            self.vertex_buffer.bind()
            self.vertex_buffer.allocate(vertices.tobytes(), vertices.nbytes)
            GL.glEnableVertexAttribArray(0)
            GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)

            # Color buffer
            self.color_buffer.create()
            self.color_buffer.bind()
            self.color_buffer.allocate(colors.tobytes(), colors.nbytes)
            GL.glEnableVertexAttribArray(1)
            GL.glVertexAttribPointer(1, 3, GL.GL_FLOAT, GL.GL_FALSE, 0, None)

            # Texture coord buffer
            self.texcoord_buffer.create()
            self.texcoord_buffer.bind()
            self.texcoord_buffer.allocate(tex_coords.tobytes(), tex_coords.nbytes)
            GL.glEnableVertexAttribArray(2)
            GL.glVertexAttribPointer(2, 2, GL.GL_FLOAT, GL.GL_FALSE, 0, None)

            # Which texture window each vertex's face is drawn through.
            windows = texture_window.vertex_flags(self.model_data)
            self.window_buffer.create()
            self.window_buffer.bind()
            self.window_buffer.allocate(windows.tobytes(), windows.nbytes)
            GL.glEnableVertexAttribArray(3)
            GL.glVertexAttribPointer(3, 1, GL.GL_FLOAT, GL.GL_FALSE, 0, None)

            # Which coplanar faces each one is drawn over - psx/draw_order.py.
            levels = draw_order.vertex_levels(self.model_data)
            self.level_buffer.create()
            self.level_buffer.bind()
            self.level_buffer.allocate(levels.tobytes(), levels.nbytes)
            GL.glEnableVertexAttribArray(4)
            GL.glVertexAttribPointer(4, 1, GL.GL_FLOAT, GL.GL_FALSE, 0, None)

            # bind index buffer while VAO is bound
            self.index_buffer.bind()

            self.vao.release()

        except Exception as e:
            print(f"Error preparing buffers: {e}")

    def initializeGL(self):
        """Initialize OpenGL"""
        GL.glClearColor(0.1, 0.1, 0.1, 1.0)
        GL.glEnable(GL.GL_DEPTH_TEST)
        # GL.glEnable(GL.GL_CULL_FACE)
        # GL.glCullFace(GL.GL_BACK)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

        # Initialize shaders
        self.shader_program = QOpenGLShaderProgram()
        if not self.shader_program.addShaderFromSourceCode(
            QOpenGLShader.ShaderTypeBit.Vertex,
            """
                #version 330 core
                layout(location = 0) in vec3 position;
                layout(location = 1) in vec3 color;
                layout(location = 2) in vec2 texCoord;
                layout(location = 3) in float flags;
                // See psx/draw_order.py.
                layout(location = 4) in float level;
                uniform mat4 modelViewProjection;
                out vec3 fragColor;
                out vec2 fragTexCoord;
                flat out int fragFlags;
                const float DEPTH_TIE = 4.76837158e-7;
                void main() {
                    gl_Position = modelViewProjection * vec4(position, 1.0);
                    gl_Position.z -= level * DEPTH_TIE * gl_Position.w;
                    fragColor = color;
                    fragTexCoord = texCoord;
                    fragFlags = int(flags + 0.5);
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
                out vec4 outColor;
                
                uniform sampler2D indexTexture;
                uniform sampler1D clutTexture;
                uniform bool useTextures;  // <---- NEW UNIFORM
                uniform float alpha;
                // Whole frames along the texture page, for the surfaces
                // that animate by UV - see formats/animation/uv_anim.py. Zero
                // for everything else.
                uniform vec2 uvOffset;
                // Faces drawn through a texture window - see
                // game/visuals/texture_window.py and SMSTViewer's shader.
                flat in int fragFlags;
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

                void main() {
                    if (useTextures) {
                        // Round to the whole 4-bit index the atlas
                        // encodes, then read the middle of that palette
                        // entry rather than its edge - same reasoning as
                        // psx.vram.atlas_uv, one level down.
                        float index = floor(texture(indexTexture, windowUv(fragTexCoord + uvOffset)).r * 15.0 + 0.5);
                        vec4 clutColor = texture(clutTexture, (index + 0.5) / 16.0);
                        if (clutColor.a < 0.01)
                            discard;
                        outColor = clutColor * vec4(fragColor, 1.0);
                        outColor.a *= alpha;
                    } else {
                        outColor = vec4(fragColor, alpha);  // Just vertex color
                    }
                }
                """,
        ):
            print("Fragment shader compilation failed:", self.shader_program.log())

        if not self.shader_program.link():
            print("Shader program linking failed:", self.shader_program.log())

        # Initialize VAO and buffers
        self.vao.create()
        self.vertex_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.color_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.index_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.IndexBuffer)
        self.texcoord_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.window_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.level_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)

    def resizeGL(self, w, h):
        """Handle window resize"""
        self.camera_controls.display_center = [w // 2, h // 2]
        GL.glViewport(0, 0, w, h)
        self._place_labels()

    def frame_level(self, heading=LEVEL_HEADING, pitch=LEVEL_PITCH):
        """Show the whole room, from an angle that suits a level. The distance is measured from the
        geometry, because rooms differ greatly in size, and it also sets the camera's step (see
        gui/widgets/camera_controls.py).
        """
        vertices = self.model_data.get("vertices") if self.model_data else None
        scene = scene_of(np.array(vertices, dtype=np.float32) / UNIT_SCALE if vertices else ())
        if scene is None:
            return
        centre, radius = scene
        self.scene_radius = radius
        self.camera_controls.glide_frame(centre, radius, heading, pitch)
        self.update()

    def frame_selection(self):
        """Ease the camera onto what is picked, keeping the angle it is
        looked at from: the polygon, else the entry it belongs to, else
        the whole level. What F does in every view."""
        self.camera_controls.glide_to_points(self._selection_points())
        self.update()

    def _picked_points(self):
        """The picked polygon's or entry's vertices, or None."""
        if self.selected_polygon is None and self.selected_entry is None:
            return None
        return self._selection_points()

    def _selection_points(self):
        """The vertices of the selection, in view units: the polygon, or its entry's polygons, or
        every vertex of the level.
        """
        model = self.model_data or {}
        vertices = model.get("vertices")
        if vertices is None:
            return None
        array = np.array(vertices, dtype=np.float32)
        polygons = model.get("polygons") or ()
        chosen = []
        if self.selected_polygon is not None and self.selected_polygon < len(polygons):
            chosen = [polygons[self.selected_polygon]]
        elif self.selected_entry is not None:
            entries = model.get("entries") or ()
            if self.selected_entry < len(entries):
                entry = entries[self.selected_entry]
                chosen = list(
                    polygons[entry["first_polygon"] : entry["first_polygon"] + entry["polygon_count"]]
                )
        index = (
            np.concatenate(
                [
                    np.arange(p["first_vertex"], p["first_vertex"] + p["vertex_count"])
                    for p in chosen
                    if p.get("vertex_count")
                ]
            )
            if chosen
            else np.array([], dtype=int)
        )
        if not index.size:
            return array / UNIT_SCALE
        return array[index] / UNIT_SCALE

    def _update_stats_label(self):
        """Triangle and quad count and the camera position, updated every frame from paintGL()."""
        tri_count = self.model_data.get('tri_count', 0) if self.model_data else 0
        quad_count = self.model_data.get('quad_count', 0) if self.model_data else 0
        cam = self.camera_controls
        line = _tr('Tris: {0}  Quads: {1}').format(tri_count, quad_count)
        if self.clut_animations or self.uv_animations:
            drawn = sum(
                len(self.clut_index_groups.get(a, ())) // 3
                for a in set(self.clut_animations) | set(self.uv_animations)
            )
            parts = []
            if self.clut_animations:
                parts.append(_tr('{0} palette(s)').format(len(self.clut_animations)))
            if self.uv_animations:
                parts.append(f"{len(self.uv_animations)} UV")
            line += _tr('  Animated: {0}, {1} tri(s)').format(', '.join(parts), drawn)
            if self.anim_timer.isActive():
                line += _tr('  tick {0}').format(self.anim_tick)
        self.stats_label.setText(line + "\n" + cam.status_text())
        self._place_labels()

    def paintGL(self):
        if self._outline_arrays is not None:
            self._sync_outline()
        GL.glClearColor(*theme.view_background((0.1, 0.1, 0.1)), 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        if self.culling_enabled:
            GL.glEnable(GL.GL_CULL_FACE)
            GL.glCullFace(GL.GL_BACK)
        else:
            GL.glDisable(GL.GL_CULL_FACE)
        self._update_stats_label()
        if not self.model_data:
            print("❌ No model data to draw.")
            return

        # Camera setup
        # Clip planes off the room's own size: the disc's levels differ
        # by more than an order of magnitude, and a fixed 0.1-100
        # frustum clips the big ones away entirely.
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
        model_view_projection = projection * view

        if not self.shader_program.bind():
            print("❌ Shader bind failed.")
            return
        self.shader_program.setUniformValue("modelViewProjection", model_view_projection)
        self.shader_program.setUniformValue("alpha", 1.0)

        self.vao.bind()

        self.shader_program.setUniformValue("useTextures", self.texture_mode_enabled)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.index_texture)
        self.shader_program.setUniformValue("indexTexture", 0)

        GL.glActiveTexture(GL.GL_TEXTURE1)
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

        # First Pass: Opaque objects
        GL.glDepthMask(GL.GL_TRUE)

        current_tex_id = None
        for clut_address, tex_id in self.clut_map.items():
            if tex_id != current_tex_id:
                GL.glActiveTexture(GL.GL_TEXTURE1)
                GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
                self.shader_program.setUniformValue("clutTexture", 1)
                current_tex_id = tex_id

            offset = self.index_offsets[clut_address]
            count = self.index_counts[clut_address]

            # Check if this CLUT is transparent or not
            # You need to store transparency per CLUT! We'll fix that in a second!

            self._bind_uv_offset(clut_address)
            is_transparent = self.clut_transparency.get(clut_address, False)

            if not is_transparent:
                GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(offset))

        # Second pass: the semi-transparent faces, in the PSX's "add" mode, B + F. The palette gives
        # blended texels an alpha of 0.5, so SRC_ALPHA would halve their brightness.
        GL.glDepthMask(GL.GL_FALSE)
        GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)

        current_tex_id = None
        for clut_address, tex_id in self.clut_map.items():
            if tex_id != current_tex_id:
                GL.glActiveTexture(GL.GL_TEXTURE1)
                GL.glBindTexture(GL.GL_TEXTURE_1D, tex_id)
                self.shader_program.setUniformValue("clutTexture", 1)
                current_tex_id = tex_id

            offset = self.index_offsets[clut_address]
            count = self.index_counts[clut_address]

            self._bind_uv_offset(clut_address)
            is_transparent = self.clut_transparency.get(clut_address, False)

            if is_transparent:
                GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(offset))

        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)  # Restore normal alpha blending
        GL.glDepthMask(GL.GL_TRUE)  # Restore normal state

        self.vao.release()

        if self.show_collision and self.collision.has_lines():
            # Collision is often inside solid walls, so it is drawn a second time behind them with a
            # lower opacity - gui/widgets/collision_overlay.py.
            self.shader_program.setUniformValue("useTextures", False)
            self.collision.draw(self.shader_program)

        if self.outline_vertex_count:
            # Over everything, depth test off: a selected polygon is
            # usually the one you cannot see, and an outline that hides
            # behind the wall in front of it is no use for finding it.
            self.shader_program.setUniformValue("useTextures", False)
            self.shader_program.setUniformValue("alpha", 1.0)
            GL.glDisable(GL.GL_DEPTH_TEST)
            gl_profile.set_line_width(OUTLINE_WIDTH)
            self.outline_vao.bind()
            GL.glDrawArrays(GL.GL_LINES, 0, self.outline_vertex_count)
            self.outline_vao.release()
            gl_profile.set_line_width(1.0)
            GL.glEnable(GL.GL_DEPTH_TEST)

        if self.show_origin:
            self.shader_program.setUniformValue("useTextures", False)
            self.shader_program.setUniformValue("alpha", 1.0)
            self.origin_axes.draw(radius)

        self.shader_program.release()

    def save_gif(self):
        from gui.widgets import view_gif

        view_gif.save_view(self, self.export_name or "room")
