"""Labels and badges over the level view."""

import time

from OpenGL import GL
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QLabel
import numpy as np

from game.objects import save_points
from gui.level.drawing.map_symbols import Symbol, symbol_size
from gui.level.drawing.view_constants import BADGE_REACH, UNIT_SCALE


class ViewLabelsMixin:
    """The warp labels and badges of the LevelViewer."""

    def _pick_warp_label(self, x, y):
        """Pick only the text/door pixels that were visible in the last frame."""
        if not self.show_markers:
            return None
        for label in reversed(getattr(self, '_warp_text_widgets', ())):
            if label.warp_instance in self.hidden_groups:
                continue
            if (
                not label.isHidden() and label.geometry().contains(int(x), int(y))
            ) or label.warp_symbol.contains(x, y):
                return label.warp_instance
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
                fraction, opacity = symbol.place(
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
                    style = (
                        'color: #ff8282; background: transparent; font-size: 12px; font-weight: bold;'
                        if chosen
                        else 'color: #ff4545; background: transparent; font-size: 11px;'
                    )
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
                    symbol.raise_()
                    label.raise_()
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
