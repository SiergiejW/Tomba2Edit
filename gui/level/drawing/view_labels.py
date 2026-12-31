"""Labels and badges over the level view."""

import time

from OpenGL import GL
from PyQt6.QtCore import QRect, QTimer, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtOpenGL import QOpenGLPaintDevice
import numpy as np

from game.objects import save_points
from gui.level.drawing.map_symbols import Symbol, symbol_size
from gui.level.drawing.view_constants import BADGE_REACH, UNIT_SCALE
from gui.level.drawing.view_tags import FAR, distance_opacity


EASE = 48 / 255  # the most a warp's text fades in one frame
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

    def _pick_warp_label(self, x, y):
        """Pick only the text/door pixels that were visible in the last frame."""
        if not self.show_markers:
            return None
        for label in reversed(getattr(self, '_warp_texts', ())):
            if label.instance not in self.hidden_groups and label.contains(x, y):
                return label.instance
        return None

    def _read_warp_depth(self):
        """GPU-downsample depth before readback; refresh stationary views at 10 Hz."""
        key = (tuple(self._model_view_projection().data()), self.width(), self.height())
        now = time.monotonic()
        if key == getattr(self, '_warp_depth_key', None) and now - getattr(self, '_warp_depth_time', 0) < 0.1:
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
                GL.glRenderbufferStorage(
                    GL.GL_RENDERBUFFER, GL.GL_DEPTH24_STENCIL8, small_width, small_height
                )
                GL.glFramebufferRenderbuffer(
                    GL.GL_DRAW_FRAMEBUFFER,
                    GL.GL_DEPTH_STENCIL_ATTACHMENT,
                    GL.GL_RENDERBUFFER,
                    self._warp_depth_buffer,
                )
                GL.glDrawBuffer(GL.GL_NONE)
                self._warp_depth_size = small_width, small_height
            GL.glBlitFramebuffer(
                0, 0, width, height, 0, 0, small_width, small_height, GL.GL_DEPTH_BUFFER_BIT, GL.GL_NEAREST
            )
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self._warp_depth_fbo)
            GL.glReadBuffer(GL.GL_NONE)
            raw = GL.glReadPixels(0, 0, small_width, small_height, GL.GL_DEPTH_COMPONENT, GL.GL_FLOAT)
            depth = (
                np.frombuffer(raw, np.float32).reshape(small_height, small_width)
                if isinstance(raw, bytes)
                else np.asarray(raw).reshape(small_height, small_width)
            )
        finally:
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, read_fbo)
            GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, draw_fbo)
        self._warp_depth_key, self._warp_depth_time, self._warp_depth_image = key, now, depth
        return depth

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

    def draw_labels(self):
        """Paint the badges, names and warps into the frame. As widgets each of them that moved made Qt
        put the whole window together again, which took longer than drawing the level."""
        badges = [s for s in getattr(self, '_badge_symbols', ()) if s.visible]
        tags = self.__dict__.get('_tag_overlay')
        tags = tags if tags is not None and tags.visible else None
        warps = getattr(self, '_warp_texts', ())
        if not (badges or tags or warps):
            return
        ratio = self.devicePixelRatioF()
        device = QOpenGLPaintDevice(round(self.width() * ratio), round(self.height() * ratio))
        device.setDevicePixelRatio(ratio)
        GL.glDisable(GL.GL_CULL_FACE)  # Qt draws its shapes with either side to the front
        unit = int(GL.glGetIntegerv(GL.GL_ACTIVE_TEXTURE))
        GL.glActiveTexture(GL.GL_TEXTURE0)  # it takes this one to be chosen already
        packing = int(GL.glGetIntegerv(GL.GL_UNPACK_ALIGNMENT))
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)  # the rows of Qt's own pictures and letters
        painter = QPainter(device)
        try:
            for symbol in badges:
                symbol.paint(painter)
            if tags:
                tags.paint(painter)
            for label in warps:
                label.paint(painter)
        finally:
            painter.end()
            # What the painter changes and the level's drawing counts on.
            GL.glActiveTexture(unit)
            GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, packing)
            GL.glEnable(GL.GL_CULL_FACE)
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDepthMask(GL.GL_TRUE)
            GL.glDepthFunc(GL.GL_LESS)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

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
        return self._badge_cache

    def _sync_badges(self):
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
            mvp = np.array(self._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
            eye = np.asarray(self.camera_controls._eye())
            focal = np.linalg.norm(mvp[1, :3])
            width, height = max(self.width(), 1), max(self.height(), 1)
            points = np.array([corners for _index, corners, _kind in badges])
            if self._walkers:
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
                clip = clips[n]
                front = clip[:, 3] > 1e-6
                if not front.any():
                    continue
                ndc = clip[front, :3] / clip[front, 3:4]
                if (
                    ndc[:, 0].max() < -1
                    or ndc[:, 0].min() > 1
                    or ndc[:, 1].max() < -1
                    or ndc[:, 1].min() > 1
                    or ndc[:, 2].min() > 1
                ):
                    continue
                size = symbol_size(focal, height, float(np.mean(clip[front, 3])), 0.11, 26)
                if size < 3:
                    continue
                middle = ndc.mean(axis=0)
                x = round(
                    ((middle[0] + (min(ndc[:, 0].max(), 1.0) - middle[0]) * BADGE_REACH) + 1) * 0.5 * width
                )
                y = round(
                    (1 - ((middle[1] + (min(ndc[:, 1].max(), 1.0) - middle[1]) * BADGE_REACH) + 1) * 0.5)
                    * height
                )
                if used == len(pool):
                    pool.append(Symbol(self))
                # Tested at the box's nearest corner, so the object does not hide its own badge.
                pool[used].place(
                    kind,
                    min(max(x - size // 2, 0), width - size),
                    min(max(y - size // 2, 0), height - size),
                    size,
                    size,
                    ndc[:, 2].min() * 0.5 + 0.5,
                    float(np.linalg.norm(corners[:, :3].mean(axis=0) - eye)),
                    self._visible_symbol_depth(),
                )
                used += 1
        for symbol in pool[used:]:
            symbol.hide()
