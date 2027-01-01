"""Batch the non-interactive icons and collider names against the current scene depth."""

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QVector4D
from PyQt6.QtOpenGL import QOpenGLShader, QOpenGLTexture, QOpenGLVertexArrayObject

from gui import gl_draw
from gui.level.drawing import view_tags


_VERTEX = """
#version 330 core
uniform sampler2D scene;
uniform vec4 screen; // logical viewport, coarse depth grid
uniform vec4 terms;  // z/w = x + y/w, close tolerance, buried distance
uniform int firstTag;
uniform vec4 rows[192]; // 64 x (rectangle, atlas rectangle, depth/opacity/overlap mask)
out vec2 uv;
flat out float opacity;
flat out int tag;

// Probe the same coarse grid as the CPU picker, without reading pixels back.
float depthAt(vec2 cell) {
    return textureLod(scene, (cell + 0.5) / screen.zw, 0.0).r;
}

float iconOpacity(vec4 box, vec2 data) {
    int hidden = 0;
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 3; ++i) {
            vec2 p = floor((box.xy + box.zw * vec2(i,j) * .25) * screen.zw / screen.xy);
            p.y = screen.w - 1.0 - p.y;
            if (data.x > depthAt(p) + 0.000002) ++hidden;
        }
    return hidden > 4 ? data.y : 1.0;
}

float nameOpacity(int i) {
    vec4 box = rows[i * 3];
    vec4 data = rows[i * 3 + 2];
    vec2 p = (box.xy + .5 * box.zw) / screen.xy;
    vec2 cell = floor(vec2(p.x, 1.0 - p.y) * screen.zw);
    float front = 0.0;
    for (int y = -1; y <= 1; ++y)
        for (int x = -1; x <= 1; ++x)
            front = max(front, depthAt(cell + vec2(x,y)));
    float w = terms.y / min(2.0 * front - 1.0 - terms.x, -1e-9);
    float d = max(data.x - w - terms.z, 0.0) / terms.w;
    return data.y / (1.0 + d*d);
}

void main() {
    int id = gl_VertexID / 6;
    int k = gl_VertexID % 6;
    vec2 corner = vec2(k == 1 || k == 4 || k == 5, k == 2 || k == 3 || k == 5);
    vec4 box = rows[id * 3], tile = rows[id * 3 + 1], data = rows[id * 3 + 2];
    tag = int(id >= firstTag);
    if (tag == 0) {
        opacity = iconOpacity(box, data.xy);
    } else {
        // A hidden name must not suppress a farther one. Reproduce the
        // nearest-first decisions for the preceding overlapping labels.
        uint accepted = 0u;
        int start = data.z == 0.0 && data.w == 0.0 ? id : firstTag;
        for (int i = start; i <= id; ++i) {
            uvec2 mask = uvec2(rows[i * 3 + 2].zw);
            uint overlaps = mask.x | (mask.y << 16u);
            opacity = (overlaps & accepted) == 0u ? nameOpacity(i) : 0.0;
            if (opacity >= FAINT) accepted |= 1u << uint(i - firstTag);
            else opacity = 0.0;
        }
        opacity = round(opacity * 100.0) * .01;
    }
    uv = tile.xy + tile.zw * corner;
    vec2 pos = (box.xy + box.zw * corner) / screen.xy;
    gl_Position = vec4(pos * vec2(2,-2) + vec2(-1,1), 0, 1);
}
"""

_FRAGMENT = """
#version 330 core
uniform sampler2D atlas;
in vec2 uv;
flat in float opacity;
flat in int tag;
out vec4 color;
void main() {
    vec4 ink = texture(atlas, uv / vec2(textureSize(atlas, 0)));
    float a = ink.a * opacity;
    // Text over the translucent black rectangle, both drawn at this opacity.
    float background = tag == 1 ? (170.0 / 255.0) * opacity : 0.0;
    color = vec4(ink.rgb * a, a + background * (1.0 - a));
}
"""


def _texture(fmt, width, height):
    texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
    texture.setFormat(fmt)
    texture.setSize(width, height)
    texture.setMinMagFilters(QOpenGLTexture.Filter.Nearest, QOpenGLTexture.Filter.Nearest)
    texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
    texture.allocateStorage()
    return texture


class LabelPass:
    """Keep one small atlas per viewer. Only new icon sizes or new names need rasterization."""

    def __init__(self):
        self.program = program = gl_draw.ShaderProgram()
        vertex = _VERTEX.replace('FAINT', str(view_tags.FAINTEST))
        if not (program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex)
                and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAGMENT)
                and program.link()):
            raise RuntimeError(program.log())
        self.vao = QOpenGLVertexArrayObject()
        self.vao.create()
        self.rows_location = program.uniformLocation('rows')
        self.depth = None
        self.atlas = _texture(QOpenGLTexture.TextureFormat.RGBA8_UNorm, 1024, 1024)
        self.tiles = {}
        self.x = self.y = self.row = 0

    def _tile(self, key, picture):
        if key in self.tiles:
            return self.tiles[key]
        image = picture().convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = image.width(), image.height()
        if w > self.atlas.width() or h > self.atlas.height():
            return None
        if self.x + w > self.atlas.width():
            self.x, self.y, self.row = 0, self.y + self.row, 0
        if self.y + h > self.atlas.height():
            # Retry from an empty atlas next frame, even if this tile is tall.
            self.tiles.clear()
            self.x = self.y = self.row = 0
            return None
        self.atlas.setData(self.x, self.y, 0, w, h, 1, QOpenGLTexture.PixelFormat.RGBA,
                           QOpenGLTexture.PixelType.UInt8, image.constBits())
        tile = self.tiles[key] = (self.x, self.y, w, h)
        self.x += w
        self.row = max(self.row, h)
        return tile

    def _text(self, text, rgb):
        image = QImage(self.metrics.horizontalAdvance(text) + 6, 14, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setFont(self.font)
        painter.setPen(QColor.fromRgbF(*(min(1.0, max(0.0, c)) for c in rgb)))
        painter.drawText(QRectF(image.rect()), Qt.AlignmentFlag.AlignCenter, text)
        painter.end()
        return image

    def draw(self, view, icons, names, reach):
        font = QFont(view.font())
        font.setPixelSize(11)
        if font != getattr(self, 'font', None):
            self.font, self.metrics = font, QFontMetrics(font)
            self.tiles.clear()
            self.x = self.y = self.row = 0
        rows = np.zeros((len(icons) + len(names), 3, 4), np.float32)
        for i, symbol in enumerate(icons):
            tile = self._tile(symbol._look, symbol._pixmap.toImage)
            if tile is None:
                return False
            rows[i, 0] = symbol.rect.getRect()
            rows[i, 1] = tile
            rows[i, 2, :2] = symbol.depth, symbol.fade
        earlier = []
        for i, (x, y, w, opacity, text, rgb) in enumerate(names, len(icons)):
            tile = self._tile((text, tuple(rgb)), lambda: self._text(text, rgb))
            if tile is None:
                return False
            half = 4 + 3.5 * len(text)
            mask = sum(1 << n for n, (ox, oy, oh) in enumerate(earlier)
                       if abs(x - ox) < half + oh and abs(y - oy) < 15)
            earlier.append((x, y, half))
            rows[i, 0] = x - tile[2] / 2, y - 7, tile[2], 14
            rows[i, 1] = tile
            # Two exactly representable halves, including on drivers that flush subnormals.
            rows[i, 2] = w, opacity, mask & 0xFFFF, mask >> 16

        gl = view._overlay_gl
        program = self.program
        x, y, width, height = gl.glGetIntegerv(GL.GL_VIEWPORT)
        if not width or not height:
            return False
        size = min(320, width)
        mvp = view._label_matrix()
        ratio = float(mvp[2, :3] @ mvp[3, :3]) / float(mvp[3, :3] @ mvp[3, :3])
        rest = float(mvp[2, 3] - ratio * mvp[3, 3])
        unit = gl.glGetIntegerv(GL.GL_ACTIVE_TEXTURE)
        gl.glActiveTexture(GL.GL_TEXTURE0)
        previous_depth = gl.glGetIntegerv(GL.GL_TEXTURE_BINDING_2D)
        if self.depth is None or (width, height) != (self.depth.width(), self.depth.height()):
            self.depth = _texture(QOpenGLTexture.TextureFormat.D24, width, height)
        self.depth.bind()
        gl.glCopyTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, x, y, width, height)
        gl.glActiveTexture(GL.GL_TEXTURE1)
        previous_atlas = gl.glGetIntegerv(GL.GL_TEXTURE_BINDING_2D)
        self.atlas.bind()
        gl.glDisable(GL.GL_CULL_FACE)
        gl.glDisable(GL.GL_DEPTH_TEST)
        gl.glEnable(GL.GL_BLEND)
        gl.glBlendFunc(GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        program.bind()
        self.vao.bind()
        try:
            program.setUniformValue('scene', 0)
            program.setUniformValue('atlas', 1)
            program.setUniformValue('firstTag', len(icons))
            grid_height = max(1, round(height * size / width))
            program.setUniformValue('screen', QVector4D(view.width(), view.height(), size, grid_height))
            program.setUniformValue('terms', QVector4D(ratio, rest, view_tags.CLOSE, reach))
            gl.glUniform4fv(self.rows_location, len(rows) * 3, rows.ravel())
            gl.glDrawArrays(GL.GL_TRIANGLES, 0, len(rows) * 6)
        finally:
            self.vao.release()
            program.release()
            gl.glBindTexture(GL.GL_TEXTURE_2D, previous_atlas)
            gl.glActiveTexture(GL.GL_TEXTURE0)
            gl.glBindTexture(GL.GL_TEXTURE_2D, previous_depth)
            gl.glActiveTexture(unit)
            gl.glEnable(GL.GL_DEPTH_TEST)
            gl.glEnable(GL.GL_CULL_FACE)
            gl.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        gl_draw.check_errors()
        return True
