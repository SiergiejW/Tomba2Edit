"""Labels and badges over the level view."""

import math
import time

from OpenGL import GL
from OpenGL.raw.GL.VERSION.GL_1_1 import glReadPixels as read_pixels_to_buffer
from PyQt6.QtCore import QPoint, QRect, QTimer, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtOpenGL import QOpenGLBuffer, QOpenGLPaintDevice
import numpy as np

from game.objects import save_points
from gui import gl_draw
from gui.level.drawing.map_symbols import Symbol, symbol_size
from gui.level.drawing.view_constants import BADGE_REACH, UNIT_SCALE
from gui.level.drawing.view_tags import FAR, distance_opacity
from gui.widgets.halo import REACH


EASE = 48 / 255  # the most a warp's text fades in one frame
DEPTH_INTERVAL = 1 / 30  # only occlusion, never the positions of the labels
_WRAPPED = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap)
_PLAIN = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


class WarpLabel:
    """A warp's door symbol and the text beside it."""

    def __init__(self, view, instance):
        self.view, self.instance = view, instance
        self.symbol = Symbol(view)
        self.opacity = None  # of the text, None while it is not shown
        self.chosen = False
        self.text, self.rect, self.flags = '', QRect(), _PLAIN
        self._content = self._size = None

    def _font(self):
        font = QFont(self.view.font())
        font.setPixelSize(12 if self.chosen else 11)
        font.setBold(self.chosen)
        return font

    def place(self, text, chosen, x, y, gap):
        """Beside the door at `x`: right of it, or left where the right edge would cut it. If neither side
        fits, it is folded to the room there is."""
        self.chosen = chosen
        if self._content != (text, chosen):
            self._content, self.text = (text, chosen), text
            self._size = QFontMetrics(self._font()).size(0, text)
        right, left = self.view.width() - (x + gap) - 2, x - gap - 2
        width, height, self.flags = self._size.width(), self._size.height(), _PLAIN
        on_left = width > right and left > right
        if width > max(right, left):
            width, self.flags = max(60, right, left), _WRAPPED
            height = QFontMetrics(self._font()).boundingRect(QRect(0, 0, width, 10000), _WRAPPED, text).height()
        self.rect = QRect(x - gap - width if on_left else x + gap, y - height // 2, width, height)

    def contains(self, x, y):
        return bool(self.opacity) and self.rect.contains(int(x), int(y)) or self.symbol.contains(x, y)

    def paint(self, painter):
        self.symbol.paint(painter)
        if self.opacity:
            painter.setOpacity(self.opacity)
            painter.setFont(self._font())
            painter.setPen(QColor('#ff8282' if self.chosen else '#ff4545'))
            painter.drawText(self.rect, self.flags, self.text)


class ViewLabelsMixin:
    """The warp labels and badges of the LevelViewer."""

    _depth_fence = _label_mvp = _warp_depth_key = None

    def _pick_warp_label(self, x, y):
        """Pick only the text/door pixels that were visible in the last frame."""
        if not self.show_markers:
            return None
        for label in reversed(getattr(self, '_warp_texts', ())):
            if label.instance not in self.hidden_groups and label.contains(x, y):
                return label.instance
        return None

    def _finish_depth(self):
        # A drag can end with no more paints. Let tags look again even if
        # their projected positions have not changed since the last frame.
        if hasattr(self, '_tag_overlay'):
            self._tag_overlay.invalidate()
        self.update()

    def _poll_depth(self):
        """Return False if the GPU is busy. Drop obsolete reads on view/scene changes."""
        if self._warp_depth_key is not None:
            status = GL.glClientWaitSync(self._depth_fence, GL.GL_SYNC_FLUSH_COMMANDS_BIT, 0)
            if status == GL.GL_TIMEOUT_EXPIRED:
                self._depth_timer.start(20)
                return False
            packed = self._packed_depth
            self._warp_depth_key = None
            if status != GL.GL_WAIT_FAILED and self._depth_pack.bind():
                try:
                    if self._depth_pack.read(0, packed.ctypes.data, packed.nbytes):
                        # The top 24 bits are depth, the bottom eight stencil.
                        np.right_shift(packed, 8, out=packed)
                        np.divide(packed, 0xFFFFFF, out=self._warp_depth_image)
                        self._warp_depth_key = self._pending_depth_key
                        if hasattr(self, '_tag_overlay'):
                            self._tag_overlay.invalidate()
                finally:
                    self._depth_pack.release()
        GL.glDeleteSync(self._depth_fence)
        self._depth_fence = None
        self._depth_timer.stop()
        return True

    def _read_warp_depth(self):
        """Only opacity may use the last completed frame. Positions and picking stay live."""
        key = (self._label_matrix().tobytes(), self.width(), self.height())
        if self._warp_depth_key is not None and self._warp_depth_key[1:] != key[1:]:
            self._warp_depth_key = None
        if self._depth_fence is not None:
            if not self._poll_depth() or key == self._warp_depth_key:
                return self._warp_depth_image
        if self._warp_depth_key is not None:
            age = time.monotonic() - self._warp_depth_time
            if key == self._warp_depth_key and age < 0.1:
                return self._warp_depth_image
            if age < DEPTH_INTERVAL:
                # Coalesce small camera steps. Ensure even a single short
                # mouse movement gets its final depth sample after stopping.
                if not self._depth_timer.isActive():
                    self._depth_timer.start(round(1000 * DEPTH_INTERVAL) + 1)
                return self._warp_depth_image
        gl = self._overlay_gl
        viewport = gl.glGetIntegerv(GL.GL_VIEWPORT)
        width, height = int(viewport[2]), int(viewport[3])
        small_width = min(320, width)
        small_height = max(1, round(height * small_width / max(width, 1)))
        read_fbo = int(gl.glGetIntegerv(GL.GL_READ_FRAMEBUFFER_BINDING))
        draw_fbo = int(gl.glGetIntegerv(GL.GL_DRAW_FRAMEBUFFER_BINDING))
        if not hasattr(self, '_warp_depth_fbo'):
            self._warp_depth_fbo = int(GL.glGenFramebuffers(1))
            self._warp_depth_buffer = int(GL.glGenRenderbuffers(1))
            self._warp_depth_size = None
            self._depth_pack = QOpenGLBuffer(QOpenGLBuffer.Type.PixelPackBuffer)
            self._depth_pack.setUsagePattern(QOpenGLBuffer.UsagePattern.StreamRead)
            self._depth_pack.create()
            self._depth_timer = QTimer(self)
            self._depth_timer.setSingleShot(True)
            self._depth_timer.timeout.connect(self._finish_depth)
        try:
            gl.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, self._warp_depth_fbo)
            if self._warp_depth_size != (small_width, small_height):
                gl.glBindRenderbuffer(GL.GL_RENDERBUFFER, self._warp_depth_buffer)
                gl.glRenderbufferStorage(
                    GL.GL_RENDERBUFFER, GL.GL_DEPTH24_STENCIL8, small_width, small_height
                )
                gl.glFramebufferRenderbuffer(
                    GL.GL_DRAW_FRAMEBUFFER,
                    GL.GL_DEPTH_STENCIL_ATTACHMENT,
                    GL.GL_RENDERBUFFER,
                    self._warp_depth_buffer,
                )
                gl.glDrawBuffer(GL.GL_NONE)
                self._warp_depth_size = small_width, small_height
                self._warp_depth_key = None
                self._warp_depth_image = np.empty((small_height, small_width), np.float32)
                self._packed_depth = np.empty((small_height, small_width), np.uint32)
                if self._depth_pack.bind():
                    self._depth_pack.allocate(self._packed_depth.nbytes)
                    self._depth_pack.release()
            gl.glBlitFramebuffer(
                0, 0, width, height, 0, 0, small_width, small_height, GL.GL_DEPTH_BUFFER_BIT, GL.GL_NEAREST
            )
            gl.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self._warp_depth_fbo)
            gl.glReadBuffer(GL.GL_NONE)
            rect = 0, 0, small_width, small_height
            if self._warp_depth_key is None or not self._depth_pack.bind():
                # A new scene, view or size has no usable previous sample.
                GL.glReadPixels(*rect, GL.GL_DEPTH_COMPONENT, GL.GL_FLOAT, self._warp_depth_image)
                self._warp_depth_key = key
            else:
                try:
                    # Match the renderbuffer format so the driver can copy directly,
                    # without a synchronous float conversion. None is byte offset 0.
                    read_pixels_to_buffer(*rect, GL.GL_DEPTH_STENCIL, GL.GL_UNSIGNED_INT_24_8, None)
                    self._depth_fence = GL.glFenceSync(GL.GL_SYNC_GPU_COMMANDS_COMPLETE, 0)
                    self._pending_depth_key = key
                    self._depth_timer.start(20)
                finally:
                    self._depth_pack.release()
        finally:
            gl.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, read_fbo)
            gl.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, draw_fbo)
        self._warp_depth_time = time.monotonic()
        return self._warp_depth_image

    def _label_matrix(self):
        if self._label_mvp is None:
            self._label_mvp = np.array(self._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
        return self._label_mvp

    def _sync_warp_labels(self):
        """Small doors, solid nearby and faded as a whole behind distant geometry."""
        pool = self.__dict__.setdefault('_warp_pool', {})
        labels = []
        self._warp_easing = False
        if (
            self._warps
            and self.show_markers
            and self.scene is not None
            and not self.views.quad
            and self.views.mode != 6
        ):
            mvp = self._label_matrix()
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
                chosen = instance.index in self.chosen()
                label = pool.get(instance.index)
                if label is None:
                    label = pool[instance.index] = WarpLabel(self, instance.index)
                fraction, opacity = label.symbol.place(
                    'warp',
                    x - width // 2,
                    y - height,
                    width,
                    height,
                    ndc[2] * 0.5 + 0.5,
                    distance,
                    self._visible_symbol_depth(),
                    bright=chosen,
                )
                # The text is hidden when the whole door is covered. Checking only the centre pixel
                # would show it around the edge of an obstacle.
                if distance <= FAR:
                    # Eased toward its target, so a change in what the depth read-back sees is a fade, not a jump.
                    target = float(distance_opacity(distance)) * (1.0 - fraction * (1.0 - opacity))
                    step = target - (target if label.opacity is None else label.opacity)
                    if abs(step) > 1 / 255:
                        label.opacity += max(-EASE, min(EASE, step))
                        self._warp_easing = True
                    else:
                        label.opacity = target
                    label.place('\n'.join(texts), chosen, x, y - height // 2, width // 2 + 4)
                else:
                    label.opacity = None
                labels.append(label)
        shown = {label.instance for label in labels}
        for index, label in pool.items():
            if index not in shown:
                label.opacity = None
        labels.sort(key=lambda label: label.chosen)  # the selected one over the others
        self._warp_texts = labels
        if self._warp_easing:
            QTimer.singleShot(16, self.update)

    def _draw_gpu_labels(self):
        """Warps need CPU opacity for picking. Other annotations can stay on the GPU."""
        from gui.level.drawing.label_pass import LabelPass
        from gui.widgets import collision_overlay

        self._sync_badges(gpu=True)
        self._sync_collider_ids(gpu=True)
        icons = [s for s in self._badge_symbols if s.visible]
        names = getattr(getattr(self, '_tag_overlay', None), 'names', ())
        if not (icons or names):
            return True
        if len(names) > 32 or len(names) + len(icons) > 64:
            return False
        if self._label_pass is None:
            try:
                self._label_pass = LabelPass()
            except RuntimeError as error:
                print(f"Label shader unavailable, using the painter: {error}")
                self._label_pass = False
                return False
        return self._label_pass.draw(self, icons, names, collision_overlay.BURIED / UNIT_SCALE)

    def draw_labels(self):
        """Paint the badges, names and warps into the frame. As widgets each of them that moved made Qt
        put the whole window together again, which took longer than drawing the level."""
        badges = [] if self._labels_drawn else [s for s in getattr(self, '_badge_symbols', ()) if s.visible]
        tags = self.__dict__.get('_tag_overlay')
        tags = tags if tags is not None and tags.visible else None
        warps = getattr(self, '_warp_texts', ())
        info = [label for label in (self.stats_label, self.controls_label) if not label.isHidden() and label.text()]
        if not (badges or tags or warps or info):
            return
        # Build any changed raster text before starting the OpenGL painter.
        pictures = [(label.pos() - QPoint(REACH, REACH), label.graphicsEffect().pixmap()) for label in info]
        ratio = self.devicePixelRatioF()
        device = QOpenGLPaintDevice(round(self.width() * ratio), round(self.height() * ratio))
        device.setDevicePixelRatio(ratio)
        gl = self._overlay_gl
        gl.glDisable(GL.GL_CULL_FACE)  # Qt draws its shapes with either side to the front
        unit = int(gl.glGetIntegerv(GL.GL_ACTIVE_TEXTURE))
        gl.glActiveTexture(GL.GL_TEXTURE0)  # it takes this one to be chosen already
        packing = int(gl.glGetIntegerv(GL.GL_UNPACK_ALIGNMENT))
        gl.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)  # the rows of Qt's own pictures and letters
        painter = QPainter(device)
        try:
            for symbol in badges:
                symbol.paint(painter)
            if tags:
                tags.paint(painter)
            for label in warps:
                label.paint(painter)
            painter.setOpacity(1.0)
            for position, picture in pictures:
                painter.drawPixmap(position, picture)
        finally:
            painter.end()
            # What the painter changes and the level's drawing counts on.
            gl.glActiveTexture(unit)
            gl.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, packing)
            gl.glEnable(GL.GL_CULL_FACE)
            gl.glEnable(GL.GL_DEPTH_TEST)
            gl.glDepthMask(GL.GL_TRUE)
            gl.glDepthFunc(GL.GL_LESS)
            gl.glEnable(GL.GL_BLEND)
            gl.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
            if gl is not GL:
                gl_draw.check_errors()

    def _badges(self):
        """[(instance index, its box's 8 corners as GL-unit xyzw, 'timed' | 'sign' | 'save')] for
        every timed instance, signpost and save point."""
        if self._badge_cache is None:
            out, positions = [], None
            resolver = getattr(self, 'sign_resolver', None)
            for instance in self.instances:
                if instance.role == "room" or instance.flip is not None or instance.marker:
                    continue
                kind = "timed" if instance.timed else None
                handler = (
                    instance.placement.handler
                    if getattr(instance, "placement", None) is not None
                    else getattr(self.scene, "event_handlers", {}).get(instance.index)
                )
                if (
                    kind is None
                    and handler
                    and save_points.is_save(getattr(self.scene, "overlay_data", None) or b"", handler)
                ):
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
                    verts = positions[instance.first_vertex : instance.first_vertex + instance.vertex_count]
                    (x0, y0, z0), (x1, y1, z1) = verts.min(axis=0), verts.max(axis=0)
                else:
                    box = self._instance_box(instance)
                    if box is None:
                        continue
                    x0, x1, y0, y1, z0, z1 = (v / UNIT_SCALE for v in box)
                corners = np.array([(x, y, z, 1.0) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])
                out.append((instance.index, corners, kind))
            self._badge_cache = out
            if out:
                self._badge_boxes = np.stack([corners for _, corners, _ in out])
                self._badge_centres = self._badge_boxes[:, :, :3].mean(axis=1).tolist()
        return self._badge_cache

    def _sync_badges(self, gpu=False):
        """The pixel hourglass (timed), "!" (signpost) and floppy (save point) at the top right of
        each such instance, sized by distance and hidden behind geometry like the warp doors."""
        pool = self.__dict__.setdefault('_badge_symbols', [])
        used = 0
        badges = (
            self._badges()
            if self.views.mode != 6 and not self.views.quad and self.show_badges and self.scene is not None
            else ()
        )
        if badges:
            mvp = self._label_matrix()
            eye = self.camera_controls._eye()
            focal = math.hypot(*mvp[1, :3])
            width, height = max(self.width(), 1), max(self.height(), 1)
            points = self._badge_boxes
            if self._walkers:
                points = points.copy()
                for n, (index, corners, _kind) in enumerate(badges):
                    points[n, :, :3] = self._walked(corners[:, :3], index)
            clips = points @ mvp.T
            # Those with every corner off one side of the picture, or behind the camera, are left out.
            w = clips[:, :, 3:4]
            outside = (clips[:, :, :3] > w).all(axis=1) | (clips[:, :, :3] < -w).all(axis=1)
            for n in np.flatnonzero(~outside.any(axis=1)):
                index, corners, kind = badges[n]
                if index in self.hidden_groups:
                    continue
                # Only eight corners per surviving box. Do the small reductions
                # together instead of allocating several masked arrays per icon.
                front = [(x/w, y/w, z/w, w) for x, y, z, w in clips[n].tolist() if w > 1e-6]
                if not front:
                    continue
                xs, ys, zs, ws = zip(*front)
                if max(xs) < -1 or min(xs) > 1 or max(ys) < -1 or min(ys) > 1 or min(zs) > 1:
                    continue
                size = symbol_size(focal, height, sum(ws) / len(ws), 0.11, 26)
                if size < 3:
                    continue
                mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
                x = round((mx + (min(max(xs), 1.) - mx) * BADGE_REACH + 1) * .5 * width)
                y = round((1 - (my + (min(max(ys), 1.) - my) * BADGE_REACH)) * .5 * height)
                if used == len(pool):
                    pool.append(Symbol(self))
                # Tested at the box's nearest corner, so the object does not hide its own badge.
                pool[used].place(
                    kind,
                    min(max(x - size // 2, 0), width - size),
                    min(max(y - size // 2, 0), height - size),
                    size,
                    size,
                    min(zs) * 0.5 + 0.5,
                    math.dist(self._badge_centres[n], eye),
                    None if gpu else self._visible_symbol_depth(),
                )
                used += 1
        for symbol in pool[used:]:
            symbol.hide()
