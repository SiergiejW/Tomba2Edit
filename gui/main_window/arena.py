"""Enemy preview stage. The grid is a world plane, so it follows orbit and zoom."""
import ctypes
from time import monotonic

from OpenGL import GL
from PyQt6.QtCore import Qt
from PyQt6.QtOpenGL import QOpenGLShader, QOpenGLVertexArrayObject

from formats.models.smst_viewer import SMSTViewer
from gui.gl_draw import ShaderProgram

VERTEX = """
#version 330 core
out vec2 screen;
void main(){
    screen = vec2(gl_VertexID == 1 ? 3. : -1., gl_VertexID == 2 ? 3. : -1.);
    gl_Position = vec4(screen, 0., 1.);
}
"""

FRAGMENT = """
#version 330 core
uniform mat4 unproject;
uniform float time, floorY, size;
in vec2 screen;
out vec4 color;

float hash(vec2 p){
    vec3 a = fract(p.xyx * vec3(.1031,.11369,.13787));
    a += dot(a,a.yzx + 19.19);
    return fract((a.x + a.y)*a.z);
}
float noise(vec2 p){
    vec2 i = floor(p), f = fract(p);
    f = f*f*(3.-2.*f);
    return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),
               mix(hash(i+vec2(0,1)),hash(i+1.),f.x),f.y);
}
float fog(vec2 p){
    float s = 0., w = .52;
    for(int i=0;i<5;i++){
        s += w*noise(p);
        p = mat2(1.63,1.18,-1.18,1.63)*p + 3.7;
        w *= .51;
    }
    return s;
}
void main(){
    vec2 p = screen * 2.45;
    float mist = fog(p + vec2(.07*time, -.033*time) + fog(p*.7 + time*.044));
    float glow = exp(-1.7*dot(screen,screen));
    vec3 rgb = vec3(.046,.048,.077) + glow*vec3(.048,.038,.066)
             + vec3(.164,.069,.124)*smoothstep(.19,.87,mist);
    vec4 a = unproject*vec4(screen,-1.,1.);
    vec4 b = unproject*vec4(screen,1.,1.);
    vec3 eye = a.xyz/a.w, ray = normalize(b.xyz/b.w-eye);
    float t = (floorY-eye.y)/min(-.0001,ray.y);
    vec2 pos = (eye+t*ray).xz/max(.01,size);
    vec2 d = abs(fract(pos-.5)-.5) / max(fwidth(pos),vec2(.0001));
    float line = 1.-smoothstep(.05,1.,min(d.x,d.y));
    float dotLight = 1.-smoothstep(.3,1.55,length(d));
    if(ray.y<0. && t>0.){
        float falloff = exp(-.009*dot(pos,pos));
        rgb += falloff * (line*.116 + dotLight*.24)*vec3(.90,.73,1.);
        rgb *= 1.-.36*exp(-.65*dot(pos,pos));
    }
    color = vec4(rgb * (1.-.16*dot(screen,screen)),1.);
}
"""


class Arena(SMSTViewer):
    ghost = frozenset()
    floor_y = -1.
    grid_size = 1.

    def __init__(self, parent):
        super().__init__(parent)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.stats_label.hide()
        self.controls_label.hide()
        self.setToolTip(self.controls_label.text())
        self.epoch = monotonic()

    def initializeGL(self):
        super().initializeGL()
        self.back = ShaderProgram()
        self.triangle = QOpenGLVertexArrayObject(self)
        self.triangle.create()
        self.back.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
        self.back.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, FRAGMENT)
        self.back.link()

    def draw_backdrop(self):
        if self.transparent_background or not self.back.bind():
            return
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_DEPTH_TEST)
        self.back.setUniformValue('time', float(monotonic() - self.epoch))
        self.back.setUniformValue('unproject', self._model_view_projection().inverted()[0])
        self.back.setUniformValue('floorY', float(self.floor_y))
        self.back.setUniformValue('size', float(self.grid_size))
        self.triangle.bind()
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        self.triangle.release()
        self.back.release()
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_pass(self, transparent, blend=None):
        mask = self.hidden_groups
        self.hidden_groups = mask | self.ghost
        try:
            super()._draw_pass(transparent, blend)
        finally:
            self.hidden_groups = mask

    def _draw_between_passes(self):
        if not self.ghost:
            return
        program = self.shader_program
        program.setUniformValue('useTextures', False)
        program.setUniformValue('alpha', .21)
        GL.glDepthFunc(GL.GL_LEQUAL)
        # Fill the depth buffer first. Otherwise layers of hair and clothing
        # accumulate and make the translucent silhouette nearly opaque.
        for color in (False, True):
            GL.glColorMask(color, color, color, color)
            for group, _, offset, count, *_ in self.draw_ranges:
                if group in self.ghost and group not in self.hidden_groups:
                    GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(offset))
        GL.glDepthFunc(GL.GL_LESS)
        program.setUniformValue('useTextures', self.texture_mode_enabled and bool(self.vram_raw_bytes))
        program.setUniformValue('alpha', 1.)

