"""The mist behind a model: a cloud with depth, standing in the same space as the model.

The mist is marched along each ray of the camera, so it turns, shifts and grows with the view. It
billows where it is and only drifts a little. It is drawn into a small picture first, because it has
no fine detail and the march is the expensive part. The colours follow the theme.
"""

from time import monotonic

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QSize, QTimer
from PyQt6.QtGui import QColor, QMatrix2x2, QVector3D, QVector4D
from PyQt6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLShader, QOpenGLVertexArrayObject

from gui import theme
from gui.gl_draw import ShaderProgram

SHRINK = 3  # screen pixels in one pixel of the mist
REPAINT = 40  # ms between frames while nothing else repaints the view

VERTEX = """
#version 330 core
out vec2 screen;
void main(){
    screen = vec2(gl_VertexID == 1 ? 3. : -1., gl_VertexID == 2 ? 3. : -1.);
    gl_Position = vec4(screen, 0., 1.);
}
"""

RAY = """
#version 330 core
uniform mat4 unproject;
in vec2 screen;
out vec4 color;
void look(out vec3 eye, out vec3 ray){
    vec4 a = unproject*vec4(screen,-1.,1.);
    vec4 b = unproject*vec4(screen,1.,1.);
    eye = a.xyz/a.w;
    ray = normalize(b.xyz/b.w-eye);
}
"""

# r: how much mist is on the ray, g: how much light it catches.
CLOUD = RAY + """
uniform float time, reach, scale;

float hash(vec3 p){
    p = fract(p*.3183099+.1);
    p *= 17.;
    return fract(p.x*p.y*p.z*(p.x+p.y+p.z));
}
float noise(vec3 p){
    vec3 i = floor(p), f = fract(p);
    f = f*f*(3.-2.*f);
    return mix(mix(mix(hash(i),hash(i+vec3(1,0,0)),f.x),
                   mix(hash(i+vec3(0,1,0)),hash(i+vec3(1,1,0)),f.x),f.y),
               mix(mix(hash(i+vec3(0,0,1)),hash(i+vec3(1,0,1)),f.x),
                   mix(hash(i+vec3(0,1,1)),hash(i+1.),f.x),f.y),f.z);
}
float layers(vec3 p){
    return .57*noise(p) + .29*noise(p.yzx*2.03+4.1) + .14*noise(p.zxy*4.11+9.7);
}
float billow(vec3 p){
    // Two copies of the cloud pass through each other in opposite directions, and each is bent by
    // a slowly turning field: the shapes roll and dissolve, and the whole stays where it is.
    vec3 bend = vec3(noise(p*.8+vec3(0.,.13*time,3.)), noise(p*.8+vec3(7.,2.,-.11*time)),
                     noise(p*.8+vec3(.12*time,9.,5.))) - .5;
    vec3 go = vec3(.10,.17,-.08)*time;
    return .5*(layers(p+1.5*bend+go) + layers(p*1.07-1.5*bend.zxy-go+11.));
}
void main(){
    vec3 eye, ray;
    look(eye, ray);
    const int STEPS = 14;
    float far = 5.2, each = far/float(STEPS), clear = 1., light = 0.;
    for(int i=0;i<STEPS;i++){
        float t = (float(i)+.5)*each;
        vec3 p = eye/scale + ray*(reach/scale + .3 + t);
        float fade = smoothstep(0.,.9,t) * (1.-smoothstep(far*.7,far,t));
        float full = billow(p*.95 + vec3(.022*time,0.,.012*time));
        float thick = smoothstep(.46,.70,full) * fade;
        float stop = 1.-exp(-thick*each*1.05);
        // The rim of a billow is bright and its core is in its own shade.
        light += clear*stop*mix(1.,.05,smoothstep(.47,.64,full));
        clear *= 1.-stop;
    }
    color = vec4(1.-clear, light, 0., 1.);
}
"""

SCENE = RAY + """
uniform sampler2D cloud;
uniform vec3 ground, glow, mist, lit, grid;
uniform float floorY, size;
uniform vec4 shadow;   // x, z and the two half widths
uniform mat2 turned;
uniform float dark, soft;

void main(){
    vec3 eye, ray;
    look(eye, ray);
    vec2 fog = texture(cloud, screen*.5+.5).rg;
    vec3 rgb = mix(ground, glow, .55*exp(-1.7*dot(screen,screen)));
    rgb = mix(rgb, mix(mist,lit,clamp(fog.g/max(fog.r,.001),0.,1.)), fog.r);
    if(size>0.){
        float t = (floorY-eye.y)/min(-.0001,ray.y);
        vec2 at = (eye+t*ray).xz, pos = at/size;
        vec2 d = abs(fract(pos-.5)-.5) / max(fwidth(pos),vec2(.0001));
        float line = 1.-smoothstep(.05,1.,min(d.x,d.y));
        float point = 1.-smoothstep(.3,1.55,length(d));
        if(ray.y<0. && t>0.){
            rgb *= 1.-soft*exp(-.65*dot(pos,pos));
            rgb = mix(rgb, grid, exp(-.009*dot(pos,pos))*min(1.,line*.13+point*.27));
            vec2 s = turned*(at-shadow.xy)/max(shadow.zw,vec2(.0001));
            rgb *= 1.-dark*(1.-smoothstep(.35,1.,length(s)));
        }
    }
    rgb *= 1.-.12*dot(screen,screen);
    // Less than one step of colour, so that the soft gradients show no bands.
    float grain = fract(52.9829189*fract(dot(gl_FragCoord.xy,vec2(.06711056,.00583715))));
    color = vec4(rgb + (grain-.5)/255., 1.);
}
"""


def _rgb(name):
    c = QColor(name)
    return np.array([c.redF(), c.greenF(), c.blueF()])


def colours():
    """{uniform: (r, g, b)} for the theme in use."""
    c = theme.colours()
    first, second = _rgb(c['accent']), _rgb(c['accent2'])
    ground = np.array(theme.view_background((.03, .03, .045)))
    mix = lambda a, b, part: a + (b - a) * part
    if ground.mean() > .5:
        return dict(ground=mix(ground, first, .05), glow=mix(ground, np.ones(3), .6),
                    mist=mix(ground, first, .34), lit=mix(np.ones(3), second, .12),
                    grid=mix(first, np.zeros(3), .45))
    violet = np.array([.42, .36, .62])
    return dict(ground=ground * .8 + violet * .07, glow=ground * .8 + mix(violet, second, .35) * .17,
                mist=mix(ground, mix(first, violet, .45), .2), lit=mix(ground, mix(first, np.ones(3), .12), .6),
                grid=mix(np.ones(3), mix(first, violet, .5), .35))


class Mist:
    """Draws the backdrop of one view. Made and used while its context is current."""

    def __init__(self, view):
        self.view, self.epoch = view, monotonic()
        self.buffer = None
        self.failed = False
        self.triangle = QOpenGLVertexArrayObject(view)
        self.triangle.create()
        self.cloud, self.scene = self._program(CLOUD), self._program(SCENE)
        self.timer = QTimer(view)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(view.update)

    def _program(self, fragment):
        program = ShaderProgram()
        kinds = QOpenGLShader.ShaderTypeBit
        if not (program.addShaderFromSourceCode(kinds.Vertex, VERTEX)
                and program.addShaderFromSourceCode(kinds.Fragment, fragment) and program.link()):
            print('mist:', program.log())
            self.failed = True
        return program

    def _fill(self, program, values):
        program.bind()
        for name, value in values.items():
            program.setUniformValue(name, value)
        self.triangle.bind()
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        self.triangle.release()
        program.release()

    def draw(self, still=False, floor=None, size=0., shadow=None):
        """`floor` and `size` place the grid. `shadow` is (x, z, half width, half depth, darkness,
        2x2 rotation). A `still` picture is the same each time, for a recording."""
        if self.failed:
            return
        view = self.view
        target = GL.glGetIntegerv(GL.GL_FRAMEBUFFER_BINDING)
        x, y, width, height = (int(v) for v in GL.glGetIntegerv(GL.GL_VIEWPORT))
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_BLEND)
        small = QSize(max(1, width // SHRINK), max(1, height // SHRINK))
        if self.buffer is None or self.buffer.size() != small:
            self.buffer = QOpenGLFramebufferObject(small)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.buffer.texture())
            for side in (GL.GL_TEXTURE_MIN_FILTER, GL.GL_TEXTURE_MAG_FILTER):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, side, GL.GL_LINEAR)
            for side in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, side, GL.GL_CLAMP_TO_EDGE)
        unproject = view._model_view_projection().inverted()[0]
        self.buffer.bind()
        GL.glViewport(0, 0, small.width(), small.height())
        self._fill(self.cloud, dict(
            unproject=unproject, time=20. if still else float(monotonic() - self.epoch + 20.),
            reach=float(view.camera_controls.orbit_distance), scale=float(view.scene_radius or 5.)))
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, int(target))
        GL.glViewport(x, y, width, height)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.buffer.texture())
        values = {name: QVector3D(*(float(v) for v in rgb)) for name, rgb in colours().items()}
        values.update(unproject=unproject, cloud=0, size=0. if floor is None else float(size),
                      floorY=float(floor or 0.), dark=0., soft=.25)
        if shadow:
            *place, dark, turned = shadow
            values.update(shadow=QVector4D(*place), dark=float(dark), soft=0.,
                          turned=QMatrix2x2([float(v) for v in np.ravel(turned)]))
        self._fill(self.scene, values)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
        GL.glEnable(GL.GL_BLEND)
        GL.glEnable(GL.GL_DEPTH_TEST)
        if not still and view.isVisible():
            self.timer.start(REPAINT)
