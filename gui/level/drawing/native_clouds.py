"""Kujara's authored blowing snow/cloud sheets, captured from its weather drawer.

Capture runs off the UI thread. The viewport draws the native geometry,
palettes, UV scroll and PSX blend modes; it is not a full-screen haze filter.
"""

from threading import Thread
import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QVector2D
from PyQt6.QtOpenGL import QOpenGLBuffer, QOpenGLVertexArrayObject
from game.builds import game_build
from game.simulation import actor_sim, environment_meshes
from gui import gl_draw


class CloudFrames(list):
    def __init__(self, levels):
        super().__init__(levels[2048])
        self.levels = levels

    def sample(self, frame, depth, clear):
        if clear:
            return self.levels['clear'][frame]
        value = min(4096, max(0, depth))
        low = int(value // 512) * 512
        high = min(4096, low + 512)
        first, second = self.levels[low][frame], self.levels[high][frame]
        if high == low or len(first) != len(second):
            return first
        fraction = (value - low) / (high - low)
        # Position, palette and UV topology are native and fixed for a
        # scroll frame. Interpolate only the native depth-cued colours.
        return [
            (a[0], a[1], (np.asarray(a[2]) * (1 - fraction) + np.asarray(b[2]) * fraction).tolist(), *a[3:])
            for a, b in zip(first, second)
        ]


def capture(scene):
    from pathlib import Path

    world = actor_sim.World(
        scene.exe_path,
        scene.overlay_path,
        scene.dat_path,
        str(Path(scene.dat_path).with_suffix('.IDX')),
        scene.chunk_index,
        4,
        purified=scene.native_chunk == 30,
    )
    world.static_edit = True
    world.spawn_area_effects()
    world.run(2, workers=False)
    actor = next(a for a in world.actors if a.handler == game_build.here(0x8013AB0C, 'A04'))
    actor.position = None
    levels = {}
    for depth in (*range(0, 4097, 512), 'clear'):
        result = []
        for frame in range(16):
            polygons = []
            for zone in (0, 44):
                actor.silent = {}
                actor.polys = ()
                world.mem.write(actor.address + 5, 1, 0 if depth == 'clear' else 1)
                world.mem.write(actor.address + 0x58, 2, 4096 if depth == 'clear' else depth + 128)
                world.mem.write(actor.address + 0x56, 2, frame * 4)
                world.mem.write(actor_sim.TOMBA_ZONE, 1, zone)
                world.capture_lines([actor])
                polygons.extend(actor.polys)
            result.append(tuple(polygons))
        levels[depth] = result
    return CloudFrames(levels)


class CloudSurface(QObject):
    loaded = pyqtSignal(object, object)

    def __init__(self, viewer, view):
        super().__init__(viewer)
        self.viewer, self.view = viewer, view
        self.enabled = False
        self.frames = []
        self.tick = 0
        self.key = None
        self._uploaded = None
        self._palette_key = None
        self._palettes = {}
        self.vao = QOpenGLVertexArrayObject()
        self.buffers = [QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer) for _ in range(3)]
        self.loaded.connect(self._accept)

    def configure(self, scene, on):
        self.enabled = on
        if not on or scene is None:
            return
        key = (scene.overlay_path, hash(scene.overlay_data), scene.chunk_index)
        if self.key == key:
            return
        self.key = key
        self.frames = []
        self._uploaded = None
        self._palette_key = None

        def build():
            try:
                frames = capture(scene)
            except Exception as exc:
                print(f'Native cloud capture: {exc}')
                frames = []
            try:
                self.loaded.emit(key, frames)
            except RuntimeError:
                pass

        Thread(target=build, daemon=True).start()

    def _accept(self, key, frames):
        if key == self.key:
            self.frames = frames
            self.tick = 0
            self._uploaded = None
            self.viewer.update()

    def advance(self):
        if self.enabled and self.frames:
            self.tick += 1
            self.viewer.update()

    def draw_gl(self):
        v = self.viewer
        if not self.enabled or not self.frames or isinstance(self.view(), int) or not v.index_texture:
            return
        frame = self.tick % len(self.frames)
        effect = getattr(getattr(v, 'native_snow', None), 'effect', None)
        depth = getattr(effect, 'cloud_fade', 2048)
        clear = depth >= 4096 and not getattr(effect, 'phase', 1)
        state = (frame, depth, clear)
        polygons = (
            self.frames.sample(frame, depth, clear) if hasattr(self.frames, 'sample') else self.frames[frame]
        )
        if self._uploaded != state:
            positions, colors, uvs, ranges = [], [], [], []
            for corners, texels, shades, clut, semi, page in polygons:
                first = len(positions)
                for n in ((0, 1, 2, 1, 3, 2) if len(corners) == 4 else (0, 1, 2)):
                    x, y, z = corners[n]
                    positions.append((z / 1000.0, -y / 1000.0, x / 1000.0))
                    colors.append(shades[n])
                    from psx.vram import atlas_uv

                    uvs.append(atlas_uv(*texels[n], page & 31))
                ranges.append(
                    (
                        environment_meshes.clut_address(clut),
                        semi,
                        (page >> 5) & 3,
                        first,
                        len(positions) - first,
                    )
                )
            if not self.vao.isCreated():
                self.vao.create()
            self.vao.bind()
            for loc, values in enumerate((positions, colors, uvs)):
                data = np.asarray(values, dtype=np.float32)
                buffer = self.buffers[loc]
                if not buffer.isCreated():
                    buffer.create()
                buffer.bind()
                buffer.allocate(data.tobytes(), data.nbytes)
                GL.glEnableVertexAttribArray(loc)
                GL.glVertexAttribPointer(loc, 2 if loc == 2 else 3, GL.GL_FLOAT, False, 0, None)
            self.vao.release()
            self.ranges = ranges
            self._uploaded = state
        key = id(v.vram_raw_bytes)
        if key != self._palette_key:
            if self._palettes:
                GL.glDeleteTextures(list(self._palettes.values()))
            self._palettes = {}
            self._palette_key = key
        for clut, *_ in self.ranges:
            if clut not in self._palettes:
                self._palettes[clut] = v._upload_clut(v._clut_from_vram(clut, True))
        p = v.shader_program
        if not p.bind():
            return
        p.setUniformValue('modelViewProjection', v._model_view_projection())
        p.setUniformValue('hazeMode', 0)
        p.setUniformValue('hazePalette', 0)
        p.setUniformValue('stpOpaque', False)
        for name, value in [
            ('useTextures', True),
            ('useFlat', False),
            ('outlineInstances', False),
            ('windowed', False),
            ('hiddenCount', 0),
            ('keepCount', 0),
            ('indexTexture', 0),
            ('clutTexture', 1),
            ('alpha', v.weather_opacity),
        ]:
            p.setUniformValue(name, value)
        p.setUniformValue('uvOffset', QVector2D(0.0, 0.0))
        p.setUniformValue('clipOffset', QVector2D(0.0, 0.0))
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, v.index_texture)
        cull = GL.glIsEnabled(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthMask(False)
        self.vao.bind()
        # Clouds bind individual 16-colour palettes. Attribute 6 is disabled
        # in this VAO and its generic value is undefined after mesh draws.
        GL.glVertexAttrib1f(6, 0.0)
        GL.glActiveTexture(GL.GL_TEXTURE1)
        bound = None
        for texel_class in (1, 2):
            p.setUniformValue('texelClass', texel_class)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendEquation(GL.GL_FUNC_ADD)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
            mode = None
            if texel_class == 1:
                p.setUniformValue('blendWeight', 1.0)
            for clut, semi, blend, first, count in self.ranges:
                if texel_class == 2 and not semi:
                    continue
                if texel_class == 2 and mode != blend:
                    v._set_blend(blend)
                    p.setUniformValue('blendWeight', {0: 0.5, 1: 1.0, 2: 1.0, 3: 0.25}[blend])
                    mode = blend
                    # Add/subtract normally ignore alpha. Keep their equation
                    # but scale the source contribution by preview opacity.
                    if blend in (1, 2):
                        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE)
                if bound != clut:
                    gl_draw.bind_texture(GL.GL_TEXTURE_1D, self._palettes[clut])
                    bound = clut
                gl_draw.draw_arrays(GL.GL_TRIANGLES, first, count)
        self.vao.release()
        p.setUniformValue('alpha', 1.0)
        p.setUniformValue('texelClass', 0)
        p.setUniformValue('blendWeight', 1.0)
        p.release()
        GL.glDepthMask(True)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendEquation(GL.GL_FUNC_ADD)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        if cull:
            GL.glEnable(GL.GL_CULL_FACE)
        gl_draw.check_errors()
