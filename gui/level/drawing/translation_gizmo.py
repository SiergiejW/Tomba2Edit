"""Native-axis 3D translation arrows; Qt handles only labels and mouse input."""

import numpy as np
from functools import lru_cache
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygon, QVector4D, QRegion
from PyQt6.QtWidgets import QWidget
from gui.i18n import tr as _tr

LOCKED = '#9aa0a6'
AXES = (
    ('X', (0.0, 0.0, 1.0), '#ef6262'),
    ('Y', (0.0, -1.0, 0.0), '#6fcf78'),
    ('Z', (1.0, 0.0, 0.0), '#64a7ff'),
)
# The square between two arrows moves along both; it has the third one's colour.
PLANES = (('XY', 'X', 'Y', '#64a7ff'), ('XZ', 'X', 'Z', '#6fcf78'), ('ZY', 'Z', 'Y', '#ef6262'))
SQUARE = (0.2, 0.42)  # where it starts and ends, of an arrow's length


def square_mesh(corners, color):
    a, b, c, d = (np.asarray(p, dtype=np.float32) / 1000.0 for p in corners)
    tint = np.array(QColor(color).getRgbF()[:3], dtype=np.float32)
    return np.array((a, b, c, a, c, d), dtype=np.float32), np.tile(tint, (6, 1))


def inside(point, polygon):
    """Is a widget point in a convex polygon of widget points?"""
    turns = []
    for a, b in zip(polygon, np.roll(polygon, -1, axis=0)):
        turns.append((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]))
    return all(t >= 0 for t in turns) or all(t <= 0 for t in turns)


def arrow_mesh(anchor, axis, length, color, segments=16):
    vertices, colors = _unit_arrow(tuple(axis), color, segments)
    positions = vertices * float(length) + np.asarray(anchor, dtype=np.float32) / 1000.0
    return positions.astype(np.float32, copy=False), colors


@lru_cache(maxsize=32)
def _unit_arrow(axis, color, segments):
    """Solid capped shaft and cone in world space, with flat face shading."""
    anchor, length = np.zeros(3), 1.0
    axis = np.asarray(axis, dtype=float)
    side = np.cross(axis, (0.0, 1.0, 0.0) if abs(axis[1]) < 0.9 else (1.0, 0.0, 0.0))
    side /= np.linalg.norm(side)
    up = np.cross(axis, side)
    anchor = np.asarray(anchor, dtype=float)
    neck = anchor + axis * length * 0.76
    tip = anchor + axis * length
    base_color = np.array(QColor(color).getRgbF()[:3])
    light = np.array((0.3, 0.7, 0.6))
    light /= np.linalg.norm(light)
    vertices, colors = [], []

    def triangle(a, b, c):
        normal = np.cross(b - a, c - a)
        normal /= max(np.linalg.norm(normal), 1e-12)
        shade = 0.58 + 0.42 * max(0.0, np.dot(normal, light))
        vertices.extend((a, b, c))
        colors.extend([base_color * shade] * 3)

    for k in range(segments):
        a, b = 2 * np.pi * k / segments, 2 * np.pi * (k + 1) / segments
        r0, r1 = side * np.cos(a) + up * np.sin(a), side * np.cos(b) + up * np.sin(b)
        p0, p1 = anchor + r0 * length * 0.025, anchor + r1 * length * 0.025
        q0, q1 = neck + r0 * length * 0.025, neck + r1 * length * 0.025
        triangle(p0, p1, q1)
        triangle(p0, q1, q0)
        triangle(anchor, p1, p0)
        c0, c1 = neck + r0 * length * 0.085, neck + r1 * length * 0.085
        triangle(c0, c1, tip)
        triangle(neck, c1, c0)
    return np.asarray(vertices, dtype=np.float32) / 1000.0, np.asarray(colors, dtype=np.float32)


class TranslationGizmo(QWidget):
    def __init__(self, viewer):
        super().__init__(viewer)
        self.viewer = viewer
        self.lines = []
        self.drag = None
        self.locked = False
        self.origin = None
        self.mesh = None
        self._mesh_key = None
        self._sync_key = None
        self._program = None
        self.hover_axis = None
        self.squares = []  # [(name, two axes, corners on screen)]
        self.axes = AXES
        self._axes_key = None
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.hide()

    def project(self, point, matrix):
        p = matrix * QVector4D(*(float(v) / 1000 for v in point), 1.0)
        if p.w() <= 0:
            return None
        return np.array(
            ((p.x() / p.w() + 1) * self.viewer.width() / 2, (1 - p.y() / p.w()) * self.viewer.height() / 2)
        )

    def _aligned(self, instance):
        """AXES turned to the collision the instance stands on; held while it is dragged."""
        key = (instance.index, instance.x, instance.y, instance.z)
        if self.drag is None and key != self._axes_key:
            self._axes_key = key
            find = getattr(getattr(self.viewer, 'scene', None), 'collision_direction', None)
            along = find(instance) if find is not None else None
            if along is None:
                self.axes = AXES
            else:
                dx, dz = along
                self.axes = (('X', (dz, 0.0, dx), AXES[0][2]), AXES[1], ('Z', (dx, 0.0, -dz), AXES[2][2]))
        return self.axes

    def sync(self):
        v = self.viewer
        instance = next((i for i in v.instances if i.index == v.selected), None)
        if instance is None or instance.role == 'room' or getattr(v, 'loading', False):
            self.mesh = None
            self._sync_key = None
            self.hide()
            return
        editable = (
            instance.movable
            and not instance.authored
            and (
                instance.pickup is not None
                or instance.placement is not None
                or instance.native_scene_offset is not None
                or instance.seed is not None
            )
            and v.edit_mode
        )
        # Something the game's code places is shown, not draggable: the same
        # axes, greyed, with a padlock; clicks go through to the view.
        self.locked = not editable
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self.locked)
        self.setGeometry(v.rect())
        self.setToolTip(
            _tr(
                "Drag X, Y or Z, or the square between two of them, to move the starting "
                "position. X is along Tomba's path, Z is across it. Esc cancels. The entity's "
                "own actions can move it after it spawns."
            )
        )
        matrix = v._model_view_projection()
        anchor = np.array((instance.x, instance.y, instance.z))
        key = (
            tuple(matrix.data()) if matrix is not None else None,
            tuple(anchor),
            instance.index,
            editable,
            v.width(),
            v.height(),
            self.hover_axis,
        )
        if key == self._sync_key and self.mesh is not None:
            return
        self._sync_key = key
        start = self.project(anchor, matrix)
        self.origin = start
        if start is None:
            self.mesh = None
            self.hide()
            return
        lines = []
        mask = QRegion()
        meshes = []
        axes = self._aligned(instance)
        projected = [
            (name, axis, color, self.project(anchor + np.array(axis) * 100, matrix))
            for name, axis, color in axes
        ]
        # All three arrows share one world-space scale. Dividing by each
        # axis's projected length made an almost head-on arrow enormous.
        scale = max(
            (np.linalg.norm(unit - start) / 100 for _, _, _, unit in projected if unit is not None), default=0
        )
        if scale < 1e-8:
            self.mesh = None
            self.hide()
            return
        world_length = 72 / scale
        for name, axis, color, unit in projected:
            if self.locked:
                color = LOCKED
            elif name == self.hover_axis:
                color = QColor(color).lighter(155).name()
            if unit is None:
                continue
            delta = unit - start
            length = np.linalg.norm(delta)
            if length < 1:
                continue
            pixels_per_unit = length / 100
            end = self.project(anchor + np.array(axis) * world_length, matrix)
            if end is None:
                continue
            lines.append((name, np.array(axis), color, start, end, pixels_per_unit))
            meshes.append(arrow_mesh(anchor, axis, world_length, color))
            direction = (end - start) / max(np.linalg.norm(end - start), 1e-9)
            label = end + np.array((-direction[1], direction[0])) * 10
            mask = mask.united(QRegion(round(label[0]) - 2, round(label[1]) - 16, 20, 22))
            # A narrow input region keeps navigation and selection available
            # everywhere except the visible handles.
            for step in np.linspace(0.15, 1, 20):
                pos = start + (end - start) * step
                mask = mask.united(QRegion(round(pos[0]) - 7, round(pos[1]) - 7, 14, 14))
        self.squares = []
        by_name = {name: np.array(axis) for name, axis, _c in axes}
        for name, first, second, color in (() if self.locked else PLANES):
            a, b = by_name[first] * world_length, by_name[second] * world_length
            low, high = SQUARE
            corners = [
                anchor + a * low + b * low,
                anchor + a * high + b * low,
                anchor + a * high + b * high,
                anchor + a * low + b * high,
            ]
            screen = [self.project(c, matrix) for c in corners]
            if any(p is None for p in screen):
                continue
            screen = np.array(screen)
            x, y = screen[:, 0], screen[:, 1]
            # When seen edge-on it cannot be dragged, because one pixel would be a very large
            # distance.
            if abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2 < 30:
                continue
            if name == self.hover_axis:
                color = QColor(color).lighter(155).name()
            meshes.append(square_mesh(corners, color))
            self.squares.append((name, (by_name[first], by_name[second]), screen))
            mask = mask.united(QRegion(QPolygon([QPoint(round(p[0]), round(p[1])) for p in screen])))
        self.lines = lines
        self.mesh = (
            (np.concatenate([m[0] for m in meshes]), np.concatenate([m[1] for m in meshes]))
            if meshes
            else None
        )
        if self.locked:
            mask = mask.united(QRegion(round(start[0]) + 4, round(start[1]) - 2, 64, 24))
        if getattr(v, "views", None) and v.views.quad:
            mask = mask.intersected(QRegion(v.views.rect(v.views.active)))
            if mask.isEmpty():
                self.hide()
                return
        self.setMask(mask)
        self.setVisible(bool(lines))
        self.raise_()
        self.update()

    def draw_gl(self):
        """Final overlay pass, with its own depth so solid arrows overlap in 3D."""
        if self.mesh is None:
            return
        from OpenGL import GL
        from PyQt6.QtOpenGL import (
            QOpenGLBuffer,
            QOpenGLShader,
            QOpenGLShaderProgram,
            QOpenGLVertexArrayObject,
        )

        if self._program is None:
            program = QOpenGLShaderProgram()
            program.addShaderFromSourceCode(
                QOpenGLShader.ShaderTypeBit.Vertex,
                '''
                #version 330 core
                layout(location=0) in vec3 position;
                layout(location=1) in vec3 color;
                uniform mat4 mvp;
                out vec3 tint;
                void main() { gl_Position=mvp*vec4(position,1.0); tint=color; }
            ''',
            )
            program.addShaderFromSourceCode(
                QOpenGLShader.ShaderTypeBit.Fragment,
                '''
                #version 330 core
                in vec3 tint;
                out vec4 result;
                void main() { result=vec4(tint,1.0); }
            ''',
            )
            if not program.link():
                raise RuntimeError(program.log())
            self._program = program
            self._vao = QOpenGLVertexArrayObject()
            self._vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            self._cbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        key = (tuple(self.viewer._model_view_projection().data()), self.mesh[0].tobytes(), self.locked)
        if key != self._mesh_key:
            self._count = self.viewer._upload_lines(self.mesh, self._vao, self._vbo, self._cbo)
            self._mesh_key = key
        program = self._program
        if not program.bind():
            return
        program.setUniformValue('mvp', self.viewer._model_view_projection())
        depth, cull = GL.glIsEnabled(GL.GL_DEPTH_TEST), GL.glIsEnabled(GL.GL_CULL_FACE)
        mask = GL.glGetBooleanv(GL.GL_DEPTH_WRITEMASK)
        func = GL.glGetIntegerv(GL.GL_DEPTH_FUNC)
        GL.glDepthMask(GL.GL_TRUE)
        # Scene depth has already been consumed by marker visibility and labels.
        GL.glClear(GL.GL_DEPTH_BUFFER_BIT)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDisable(GL.GL_CULL_FACE)
        self._vao.bind()
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, self._count)
        self._vao.release()
        program.release()
        GL.glDepthMask(bool(mask))
        GL.glDepthFunc(int(func))
        if not depth:
            GL.glDisable(GL.GL_DEPTH_TEST)
        if cull:
            GL.glEnable(GL.GL_CULL_FACE)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for name, axis, color, start, end, scale in self.lines:
            p.setPen(QPen(QColor(color), 3))
            direction = (end - start) / np.linalg.norm(end - start)
            side = np.array((-direction[1], direction[0]))
            p.drawText(QPointF(*(end + side * 10)), name)
        if self.locked and self.lines and self.origin is not None:
            x, y = self.origin[0] + 8, self.origin[1] + 8
            p.setPen(QPen(QColor('#161616'), 4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(x + 2, y - 6, 8, 10), 0, 180 * 16)
            p.setBrush(QColor('#161616'))
            p.drawRoundedRect(QRectF(x, y + 1, 12, 9), 2, 2)
            p.setPen(QPen(QColor(LOCKED), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(x + 2, y - 6, 8, 10), 0, 180 * 16)
            p.setBrush(QColor(LOCKED))
            p.drawRoundedRect(QRectF(x, y + 1, 12, 9), 2, 2)
            p.setPen(QColor(LOCKED))
            p.drawText(QPointF(x + 17, y + 10), _tr('locked'))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self.drag is not None:
            self.cancel()
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        point = np.array((event.position().x(), event.position().y()))
        picked = self._hit_axis(point)
        for name, pair, _screen in self.squares:
            if name != picked:
                continue
            i = self.viewer.instances[self.viewer.selected]
            getattr(self.viewer, 'edit_starting', None) and self.viewer.edit_starting.emit()
            anchor = np.array((i.x, i.y, i.z))
            self.drag = (
                i,
                (name, pair, None, None, None, None),
                point,
                anchor,
                None if i.pickup is None else i.pickup.plane,
                i.angle,
            )
            self._set_hover(name)
            self._plane_start = self.viewer._plane_point(point[0], point[1], anchor, np.cross(*pair))
            self.grabMouse()
            self.viewer.setFocus()
            event.accept()
            return
        for line in self.lines:
            if line[0] != picked:
                continue
            _, axis, _, start, end, scale = line
            d = end - start
            t = np.clip(np.dot(point - start, d) / np.dot(d, d), 0.15, 1)
            if np.linalg.norm(point - (start + t * d)) <= 9:
                i = self.viewer.instances[self.viewer.selected]
                getattr(self.viewer, 'edit_starting', None) and self.viewer.edit_starting.emit()
                self.drag = (
                    i,
                    line,
                    point,
                    np.array((i.x, i.y, i.z)),
                    None if i.pickup is None else i.pickup.plane,
                    i.angle,
                )
                self._set_hover(line[0])
                self._axis_start = self._axis_parameter(point, self.drag[3], axis)
                self.grabMouse()
                self.viewer.setFocus()
                event.accept()
                return
        event.ignore()

    def mouseMoveEvent(self, event):
        if self.drag is None:
            point = np.array((event.position().x(), event.position().y()))
            self._set_hover(self._hit_axis(point) if not self.locked else None)
            event.ignore()
            return
        i, line, initial, anchor, plane, angle = self.drag
        name, axis, color, start, end, scale = line
        point = np.array((event.position().x(), event.position().y()))
        if len(name) == 2:
            now = self.viewer._plane_point(point[0], point[1], anchor, np.cross(*axis))
            if now is None or self._plane_start is None:
                event.accept()
                return
            step = now - self._plane_start
            target = anchor + sum(np.dot(step, a) * a for a in axis)
        else:
            direction = (end - start) / np.linalg.norm(end - start)
            distance = self._axis_parameter(point, anchor, axis)
            amount = (
                distance - self._axis_start
                if distance is not None and self._axis_start is not None
                else np.dot(point - initial, direction) / scale
            )
            target = anchor + axis * amount
        try:
            if i.pickup is not None:
                move = self.viewer.scene.move_pickup
                # Across the path a pickup can only hop to another one; along it, it keeps its own.
                if name != 'Y':
                    move(i, (target[0], i.y, target[2]), axis='free' if 'Z' in name else 'horizontal')
                if 'Y' in name:
                    move(i, target, axis='vertical')
            else:
                if np.max(np.abs(target)) > 32767:
                    raise ValueError(_tr('Coordinate outside native range'))
                i.x, i.y, i.z = target
                i.to_record()
            self.viewer.refresh_instance(i.index)
        except ValueError:
            pass
        event.accept()

    def _hit_axis(self, point):
        for name, _pair, screen in self.squares:
            if inside(point, screen):
                return name
        hits = []
        for name, axis, color, start, end, scale in self.lines:
            delta = end - start
            t = np.clip(np.dot(point - start, delta) / np.dot(delta, delta), 0.15, 1)
            distance = np.linalg.norm(point - (start + t * delta))
            if distance <= 9:
                hits.append((distance, name))
        return min(hits)[1] if hits else None

    def _set_hover(self, name):
        if name == self.hover_axis:
            return
        self.hover_axis = name
        self.setCursor(Qt.CursorShape.PointingHandCursor if name else Qt.CursorShape.ArrowCursor)
        self.viewer.update()

    def leaveEvent(self, event):
        if self.drag is None:
            self._set_hover(None)
        super().leaveEvent(event)

    def _axis_parameter(self, point, anchor, axis):
        """Closest point on the world axis to the perspective cursor ray."""
        ray = getattr(self.viewer, '_ray', lambda x, y: None)(*point)
        if ray is None:
            return None
        origin, direction = ray
        b = float(np.dot(axis, direction))
        denominator = 1 - b * b
        if denominator < 1e-4:
            return None
        offset = origin - anchor / 1000.0
        return (np.dot(axis, offset) - b * np.dot(direction, offset)) / denominator * 1000.0

    def cancel(self):
        if self.drag is None:
            return
        getattr(self.viewer, 'edit_cancelled', None) and self.viewer.edit_cancelled.emit()
        i, line, initial, anchor, plane, angle = self.drag
        i.x, i.y, i.z = anchor
        i.angle = angle
        if i.pickup is not None:
            i.pickup.plane = plane
        if i.pickup is not None:
            self.viewer.scene._move_pickup_contents(i)
        i.to_record()
        self.viewer.refresh_instance(i.index)
        getattr(self.viewer, 'group_end', bool)()
        self.drag = None
        self.releaseMouse()
        self._set_hover(None)

    def mouseReleaseEvent(self, event):
        if self.drag is None:
            event.ignore()
            return
        i = self.drag[0]
        self.drag = None
        self.releaseMouse()
        self.viewer.instance_moved.emit(i.index)
        event.accept()
