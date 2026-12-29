"""Snow in the cursed Kujara Ranch (US retail A04) and rain in the cursed Water Temple (A08), as the
game draws them. Neither falls indoors.

Area effect 0x500 (spawned by the ranch's scene controller 0x801169E8) has two routines:

  update 0x8013AB0C, the wind. Every tick the effect drifts by (-8, +8, w), so the flakes blow along X
      and fall. Every 150 / 300 / 450 ticks (random) it rolls: three times in four a gust (sound 0x81),
      else calm. In a gust the flake count climbs 3 a tick to 1024 and w leans to -40, one step every
      4 ticks. When calm the count sinks to 341 and w eases back to -8.
  draw 0x8013B118 -> FUN_A04__8013AD90, the flakes. One fixed pseudo-random sequence (LCG seed
      0x8A7210CA, multiplier 0x7D2B89DD, +1) places count+1 points in a 2048-unit cube ahead of the
      camera (its corner at camera - 1024 + forward * 2048). Each point is that random offset plus the
      drift, wrapped to the cube, so the snow stays put in the world and repeats every 2048 units.
      Points at world depth (z) 10001 and on are skipped, except below height -8999 up to z 11500.
      Each is a white TILE (0x60FFFFFF): 2 x 2 pixels when nearer than 1536, else 1 x 1, on a 320-wide
      screen, never blended.

The editor's Animate switch runs it.
"""

import random

import numpy as np

M = 0x7D2B89DD
SEED = -0x758DEF36
CUBE = 0x7FF
FIRST = (0x12, 0x18BE, 0xB5AF)  # the vector the loop's pipelined first projection uses


def _s32(v):
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


def _s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


class KujaraSnow:
    """The effect's state (actor +0x2C/+0x2E/+0x30 drift, +0x50 timer, +0x52 count, +0x54 wind, +0x05 phase)."""

    def __init__(self, seed=0):
        self.rand = random.Random(seed)
        self.x = self.y = self.z = 0
        self.timer, self.count, self.wind, self.phase = 0, 0x155, 0, 0
        self.cloud_fade = 4096

    def _rand(self):
        return self.rand.randrange(0x8000)  # the PSX rand(): 0..0x7FFF

    def tick(self):
        """One game tick of update 0x8013AB0C (the cursed, near-the-ranch branch)."""
        if self.phase == 0:
            if self.count > 0x155:
                self.count -= 3
            if self.wind < -8 and (self.timer & 3) == 0:
                self.wind += 1
        else:
            if self.count < 0x400:
                self.count += 3
            if self.wind > -0x28 and (self.timer & 3) == 0:
                self.wind -= 1
        self.x = _s16(self.x - 8)
        self.y = _s16(self.y + 8)
        self.z = _s16(self.z + self.wind)
        self.timer = _s16(self.timer - 1)
        if self.timer < 0:
            self.phase = 1 if self._rand() < 0x6001 else 0  # the gust plays sound 0x81 here
            roll = (self._rand() >> 10) & 0xF
            self.timer = 0x96 if roll <= 3 else 300 if roll <= 9 else 0x1C2
        # A04's drawer advances +0x58 after its update: calm thins the
        # clouds by 0xCC; a gust thickens them by 0x80 (0x8013B3D8 onward).
        if self.phase == 0 and self.cloud_fade < 4096:
            self.cloud_fade += 0xCC
        elif self.phase and self.cloud_fade > 0:
            self.cloud_fade -= 0x80

    def flakes(self, camera, forward):
        """[(world x, height, depth)] of the points drawn this tick, for a camera at `camera` (game units)
        looking along `forward` (a unit vector, game axes). Mirrors FUN_A04__8013AD90 step for step,
        including its one-behind projection (each pass projects the point the pass before kept)."""
        origin = [int(camera[k]) - 0x400 + int(forward[k] * 0x800) for k in range(3)]
        origin = [_s16(v) for v in origin]
        dx, dy, dz = (_s16(self.x - origin[0]), _s16(self.y - origin[1]), _s16(self.z - origin[2]))
        held = ((dx + FIRST[0]) & CUBE, (dy + FIRST[1]) & CUBE, (dz + FIRST[2]) & CUBE)
        out = []
        state = SEED
        for _ in range(max(self.count, -1) + 1):
            first = _s32(state * M + 1)
            state = _s32(first * M + 1)
            ly = ((state >> 16) + dy) & CUBE
            state = _s32(state * M + 1)
            lz = ((state >> 16) + dz) & CUBE
            depth = origin[2] + lz
            if isinstance(self, CloneSnow) or depth < 0x2711 or (origin[1] + ly < -8999 and depth < 0x2CED):
                out.append((origin[0] + held[0], origin[1] + held[1], origin[2] + held[2]))
                held = (((first >> 16) + dx) & CUBE, ly, lz)
        return out


class TempleRain:
    """Area effect 0x901: update 0x8011B398 drifts it by (-12, +101, +56) a tick; draw 0x80116904
    places 32 drops of one LCG sequence in the same camera cube as the snow, each a half-transparent
    line from white to grey reaching twice the last tick's motion back."""

    count = 32
    DRIFT = (-12, 101, 56)

    def __init__(self):
        self.x = self.y = self.z = 0

    def tick(self):
        self.x, self.y, self.z = (_s16(v + d) for v, d in zip((self.x, self.y, self.z), self.DRIFT))

    def drops(self, camera, forward):
        """[(head, tail)] in game (x, height, depth) for a camera as KujaraSnow.flakes takes it."""
        origin = [_s16(int(camera[k]) - 0x400 + int(forward[k] * 0x800)) for k in range(3)]
        drift = (self.x, self.y, self.z)
        state, out = 0, []
        for _ in range(self.count):
            point = []
            for k in range(3):
                point.append(origin[k] + (((state >> 16) + _s16(drift[k] - origin[k])) & CUBE))
                state = _s32(state * M + 1)
            out.append((tuple(point), tuple(v - 2 * d for v, d in zip(point, self.DRIFT))))
        return out


class IcePigSnow:
    """A0B 0x80112880 / 0x801110BC: 513 points, vertical drift, its own seed."""

    def __init__(self, count=513, speed=8):
        self.x = self.y = self.z = 0
        self.count, self.speed = count, speed
        seed = 0x0FEDCBA7
        first = _s32(seed * M + 1)
        second = _s32(first * M + 1)
        held = (seed >> 16, first >> 16, second >> 16)
        state = _s32(second * M + 1)
        points = []
        for _ in range(count):
            points.append(held)
            first = _s32(state * M + 1)
            second = _s32(first * M + 1)
            state = _s32(second * M + 1)
            held = (first >> 16, second >> 16, state >> 16)
        self.points = np.asarray(points, dtype=np.int32)

    def tick(self):
        self.y = _s16(self.y + self.speed)

    def flakes(self, camera, forward):
        origin = np.asarray([_s16(int(camera[k]) - 0x400 + int(forward[k] * 0x800)) for k in range(3)])
        delta = np.asarray([_s16(v - int(o)) for v, o in zip((self.x, self.y, self.z), origin)])
        return ((self.points + delta) & CUBE) + origin


from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QWidget

# By chunk: the cursed areas only.
EFFECTS = {8: KujaraSnow, 12: TempleRain, 15: IcePigSnow, 30: KujaraSnow}


class CloneSnow(KujaraSnow):
    def tick(self):
        self.x, self.y, self.z = (
            _s16(value + delta) for value, delta in zip((self.x, self.y, self.z), self.drift)
        )


class WeatherOverlay(QWidget):
    """Paints the area's weather over a LevelViewer, projected with its own camera, ticking at 30
    Hz. `view` is the choice in the Rooms box: a room's scene number, "all", or something
    outdoors.
    """

    def __init__(self, viewer, view):
        super().__init__(viewer)
        self.viewer = viewer
        self.view = view
        self.effect = None
        self._rooms = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.hide()

    def run(self, chunk, on, clone_weather=0, native=None):
        kind = EFFECTS.get(chunk)
        if clone_weather:
            from game.levels import clone_environment

            if getattr(self.effect, 'settings', None) != clone_weather:
                weather, intensity, wind = clone_weather
                count = clone_environment.COUNTS[weather][intensity]
                drift = clone_environment.drift(weather, wind)
                if weather == 1:
                    self.effect = CloneSnow()
                    self.effect.drift = drift
                    self.effect.count = count - 1
                else:
                    self.effect = TempleRain()
                    self.effect.count = count
                    self.effect.DRIFT = drift
                self.effect.settings = clone_weather
        elif kind is None:
            on = False
        elif type(self.effect) is not kind or hasattr(self.effect, 'settings'):
            self.effect = kind()
        if isinstance(self.effect, IcePigSnow) and native:
            values = (native.get('count', 513), native.get('speed', 8))
            if (self.effect.count, self.effect.speed) != values:
                self.effect = IcePigSnow(*values)
        self.snow_enabled = True if native is None else native['snow']
        self._rooms = None
        if on:
            self._fit()
            self.show()
            self.raise_()
            self.timer.start(33)
        else:
            self.timer.stop()
            self.hide()

    def _tick(self):
        if self.viewer.animate_action.isChecked():
            self.effect.tick()
            clouds = getattr(self.viewer, 'native_clouds', None)
            if clouds is not None:
                clouds.advance()
        self._fit()
        self.update()

    def _fit(self):
        pane = self.viewer.views.weather
        if pane is not None:
            self.setGeometry(pane)

    def _room_boxes(self):
        """[(low, high)] in GL units of every room, to keep the weather out of them."""
        scene = self.viewer.scene
        if self._rooms is None or self._rooms[0] is not scene:
            points, rooms = self.viewer._positions(), {}
            for i in scene.instances:
                if (getattr(i, "scene", 0) or 0) > 0 and i.vertex_count:
                    rooms.setdefault(i.scene, []).append(
                        points[i.first_vertex : i.first_vertex + i.vertex_count]
                    )
            self._rooms = scene, [(v.min(axis=0), v.max(axis=0)) for v in map(np.concatenate, rooms.values())]
        return self._rooms[1]

    def paintEvent(self, _event):
        from gui.level.level_viewer import UNIT_SCALE

        view = self.view()
        if self.effect is None or self.viewer.scene is None or isinstance(view, int) or not self.snow_enabled:
            return  # one room: indoors
        views = self.viewer.views
        if views.weather is None:
            return
        cam = self.viewer.camera_controls
        e, f = cam._eye(), cam._forward()
        camera = (e[2] * UNIT_SCALE, -e[1] * UNIT_SCALE, e[0] * UNIT_SCALE)  # GL -> game axes
        forward = (f[2], -f[1], f[0])
        rain = isinstance(self.effect, TempleRain)
        shapes = (
            self.effect.drops(camera, forward)
            if rain
            else [(p,) for p in self.effect.flakes(camera, forward)]
        )
        if not len(shapes):
            return
        world = np.array([[(p[2], -p[1], p[0]) for p in s] for s in shapes], dtype=np.float64) / UNIT_SCALE
        if view == "all":
            for low, high in self._room_boxes():
                world = world[~((world[:, 0] >= low) & (world[:, 0] <= high)).all(axis=1)]
        before, views.drawing = views.drawing, 5  # the perspective pane's own camera, whichever is active
        try:
            mvp = np.array(self.viewer._model_view_projection().data(), dtype=np.float64).reshape(4, 4).T
        finally:
            views.drawing = before
        clip = np.concatenate([world, np.ones(world.shape[:2] + (1,))], axis=2) @ mvp.T
        w, h = self.width(), self.height()
        scale = max(1, round(w / 320))  # the game's pixels on a 320-wide screen
        eye = np.array(e)
        with QPainter(self) as painter:
            self._draw_particles(painter, rain, clip, world, eye, f, w, h, scale)

    def _draw_particles(self, painter, rain, clip, world, eye, f, w, h, scale):
        from gui.level.level_viewer import UNIT_SCALE

        painter.setOpacity(self.viewer.weather_opacity)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale *= self.viewer.particle_scale
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255))
        for ends, point in zip(clip, world[:, 0] if len(world) else ()):
            if (ends[:, 3] <= 1e-6).any():
                continue
            on_screen = [QPointF((x / cw + 1) * 0.5 * w, (1 - y / cw) * 0.5 * h) for x, y, _z, cw in ends]
            head = on_screen[0]
            if not (0 <= head.x() < w and 0 <= head.y() < h):
                continue
            if rain:
                tail = head + (on_screen[1] - head) * self.viewer.particle_scale
                shade = QLinearGradient(head, tail)
                shade.setColorAt(0, QColor(255, 255, 255, 128))
                shade.setColorAt(1, QColor(128, 128, 128, 128))
                painter.setPen(QPen(QBrush(shade), scale))
                painter.drawLine(head, tail)
            else:
                near = np.dot(point - eye, np.asarray(f)) * UNIT_SCALE < 0x600
                size = (2 if near else 1) * scale
                painter.drawRect(QRectF(head.x(), head.y(), size, size))
