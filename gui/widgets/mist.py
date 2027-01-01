"""The mist behind a model: a cloud with depth, standing in the same space as the model.

The mist is marched along each ray of the camera, so it turns, shifts and grows with the view. It
billows where it is and only drifts a little. It is drawn into a small picture first, because it has
no fine detail and the march is the expensive part. The colours follow the background
chosen for the 3D views, which is by default that of the theme.
"""

from random import choice, uniform
from time import monotonic

import numpy as np
from OpenGL import GL
from PyQt6.QtCore import QSize, QTimer
from PyQt6.QtGui import QColor, QVector3D
from PyQt6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLShader, QOpenGLVertexArrayObject

from gui import theme
from gui.gl_draw import ShaderProgram

SHRINK = 3  # screen pixels in one pixel of the mist
REPAINT = 40  # ms between frames while nothing else repaints the view
SHOOTING_REPAINT = 16  # the same while a shooting star is up
SHOOTING_EVERY = 10., 28.  # seconds between shooting stars
SHOOTING_FLIGHT = .85  # seconds from one end of the path to the other
SHOOTING_TIME = 2.4  # seconds until the trail is gone too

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

# r: how much mist is on the ray, g: how much light it catches, b: how far the layers of a sky are
# pushed up or down there, a: how much light falls there in shafts.
CLOUD = RAY + """
uniform float time, reach, scale, layered, sunny;
uniform vec3 foot;  // the ground under the model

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
// Noise that changes where it is: every corner of the lattice rises and falls in its own time.
float swell(vec3 at, float pace){
    float h = hash(at);
    return .5 + .46*sin(6.2832*h + time*pace*(.7+.6*fract(h*7.3)));
}
float living(vec3 p, float pace){
    vec3 i = floor(p), f = fract(p);
    f = f*f*(3.-2.*f);
    vec2 o = vec2(0.,1.);
    return mix(mix(mix(swell(i,pace),swell(i+o.yxx,pace),f.x),
                   mix(swell(i+o.xyx,pace),swell(i+o.yyx,pace),f.x),f.y),
               mix(mix(swell(i+o.xxy,pace),swell(i+o.yxy,pace),f.x),
                   mix(swell(i+o.xyy,pace),swell(i+1.,pace),f.x),f.y),f.z);
}
// Round puffs: high in the middle of each cell and low where the cells meet. The middles circle
// round their places, and the puffs swell and shrink.
float puffs(vec3 p, float pace){
    vec3 i = floor(p), f = fract(p);
    float near = 1.;
    for(int x=-1;x<=1;x++) for(int y=-1;y<=1;y++) for(int z=-1;z<=1;z++){
        vec3 c = vec3(x,y,z), at = i+c, h = vec3(hash(at),hash(at+37.),hash(at+71.));
        vec3 turn = sin(6.2832*h.yzx + time*pace*(.6+.8*h));
        vec3 d = c + .12 + .76*h + .14*turn - f;
        near = min(near, dot(d,d)*(1.+.22*turn.x));
    }
    return 1.-near;
}
const mat3 TILT = mat3(.36,.48,-.8, -.8,.6,0., .48,.64,.6);  // hides the lattice of the cells
float cumulus(vec3 p){
    return .47*puffs(p,.34) + .27*puffs(TILT*p*2.3+3.,.44) + .16*puffs(p.zxy*4.9+8.,.58)
         + .10*puffs(TILT*p.yzx*10.3+1.,.72);
}
void clouds(vec3 ray){
    vec3 p = ray*vec3(2.6,4.2,2.6);
    p += .2*(vec3(noise(p*1.7+4.), noise(p*1.7+13.), noise(p*1.7+29.)) - .5);  // no even circles
    // Gathers them into banks, with open sky between.
    vec3 q = p*.62+20.;
    float where = .57*living(q,.22) + .29*living(TILT*q*2.03+4.1,.3) + .14*living(q.zxy*4.11+9.7,.4);
    float full = cumulus(p), above = cumulus(p+vec3(.05,.17,.03));
    float thick = smoothstep(.0,.34, full - .40 - .95*(.62-where));
    float light = clamp(.55 + 2.6*(full-above), 0., 1.);
    // The edges of the layers wave on their own, with the soft lumps of the clouds on them.
    float wave = .65*living(ray*vec3(2.1,1.3,2.1)+40.,.33) + .35*living(ray*vec3(5.3,3.1,5.3)+60.,.5);
    color = vec4(thick, thick*light, .5 + .8*(wave-.5) + .35*(where-.5) + .4*(full-.62), 1.);
}
// Shafts of light that spread from a point high above the model. They stand in its space, in units
// of its size, and only those behind the model count, because the model is drawn over them.
float shafts(vec3 eye, vec3 ray){
    const float HIGH = 6.5;
    vec3 from = (eye-foot)/scale - vec3(0.,HIGH,0.);
    float a = dot(ray, from), clear = 1.;
    for(int i=0;i<18;i++){
        float n = float(i), h = hash(vec3(n,3.,7.)), k = hash(vec3(5.,n,2.));
        float way = 2.39996*n + .05*sin(.13*time+6.3*h), out_ = .07 + .40*sqrt((n+.5)/18.);
        vec3 down = normalize(vec3(out_*cos(way), -1., out_*sin(way)));
        // Where the ray of the camera and the middle of the shaft pass closest to each other.
        float b = dot(ray, down), c = dot(down, from), rest = max(1.-b*b, .02);
        float t = (b*c-a)/rest, s = (c-a*b)/rest;
        if(s<=0.) continue;
        float gap = length(from + ray*t - down*s) / (s*mix(.016,.050,k*k));
        float beam = exp(-gap*gap) * (.65+.35*sin(time*(.20+.25*k)+40.*h));
        beam *= smoothstep(.8,3.,s) * (1.-smoothstep(HIGH*.8,HIGH*1.35,s));
        clear *= 1. - .62*mix(1.,.55,k)*beam*smoothstep(-.2,.9,t-reach/scale);
    }
    return 1.-clear;
}
void main(){
    vec3 eye, ray;
    look(eye, ray);
    if(layered>0.){
        clouds(ray);
        if(sunny>0.) color.a = shafts(eye, ray);
        return;
    }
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
uniform vec3 ground, glow, mist, lit, grid, star, shot, beam;
uniform float plain;  // 1: one colour
uniform float floorY, size;
uniform float layered;  // 1: a sky of five layers of colour with white clouds
uniform vec3 layer0, layer1, layer2, layer3, layer4;  // from the bottom
uniform float stars, sunny, time;
uniform vec3 shotFrom, shotTo;  // the ends of a shooting star's path, as directions
uniform float shotAge, shotFlight;  // seconds since it started (negative: none), and to the end

float hash(vec3 p){
    p = fract(p*vec3(.1031,.1030,.0973));
    p += dot(p, p.yxz+33.33);
    return fract((p.x+p.y)*p.z);
}
// Four thin points that narrow in a curve from the middle. `at` is 1 at the tip of a point.
float sparkle(vec2 at){
    at = sqrt(abs(at));
    return smoothstep(0.,.45,1.-at.x-at.y);
}
// `rgb` with stars on a sphere round the camera, each twinkling in its own time.
vec3 starry(vec3 rgb, vec3 ray, float much){
    vec3 dx = dFdx(ray)*.25, dy = dFdy(ray)*.25;
    for(int k=0;k<2;k++){
        float many = k==0 ? 46. : 27.;
        vec3 cell = floor(ray*many);
        if(hash(cell+float(k)*17.) < (k==0 ? .945 : .965)) continue;
        vec3 spread = vec3(hash(cell+3.),hash(cell+5.),hash(cell+7.));
        vec3 there = normalize(cell + .3 + .4*spread);
        vec3 side = normalize(cross(there, vec3(0.,1.,.0001))), top = cross(side, there);
        float bold = step(.72, hash(cell+11.));  // a few stand out
        float size = (k==0 ? .0040 : .0062)*(.75+.5*spread.x)*(1.+.45*bold), shape = 0.;
        for(int n=0;n<4;n++){  // the points are thinner than a pixel
            vec3 off = ray + dx*(n%2==0 ? -1. : 1.) + dy*(n<2 ? -1. : 1.) - there;
            shape += .25*sparkle(vec2(dot(off,side), dot(off,top))/size);
        }
        float light = (.5+.5*spread.y)*(.72+.28*sin(time*(.7+1.9*spread.z)+40.*spread.x));
        rgb = mix(rgb, mix(star*vec3(.73,.85,1.),star,spread.z), min(shape*light*(1.+1.1*bold),1.)*much);
    }
    return rgb;
}
// `rgb` with a shooting star. The trail is widest halfway along the path and thins out to both ends.
vec3 shooting(vec3 rgb, vec3 ray, float much){
    vec3 axis = normalize(cross(shotFrom, shotTo));
    float across = dot(ray, axis), pixel = max(length(vec2(dFdx(across), dFdy(across))), .00001);
    float along = atan(dot(ray, cross(axis, shotFrom)), dot(ray, shotFrom))
                / acos(clamp(dot(shotFrom, shotTo), -1., 1.));
    if(along<=0. || along>=1.) return rgb;
    float since = shotAge - along*shotFlight;  // since the head was here
    if(since<=0.) return rgb;
    float bulge = sin(3.14159*along);
    float wide = .0018*bulge*bulge*(.35+.65*exp(-1.6*since));
    // Thinner than a pixel is drawn a pixel wide and fainter.
    float line = min(wide/pixel, 1.) * (1.-smoothstep(.25, 1.25, abs(across)/max(wide, pixel)));
    float light = exp(-3.2*since) * smoothstep(0., .02, since);
    return mix(rgb, mix(shot*vec3(.65,.80,1.), shot, exp(-5.*since)), line*light*much);
}
vec3 sky(float height){
    vec3 rgb = mix(layer0, layer1, smoothstep(.05,.30,height));
    rgb = mix(rgb, layer2, smoothstep(.20,.50,height));
    rgb = mix(rgb, layer3, smoothstep(.45,.72,height));
    return mix(rgb, layer4, smoothstep(.66,1.,height));
}
void main(){
    vec3 eye, ray;
    look(eye, ray);
    vec3 fog = texture(cloud, screen*.5+.5).rgb;
    if(plain>0.) fog = vec3(0.);
    vec3 rgb = mix(ground, plain>0. ? ground : glow, .55*exp(-1.7*dot(screen,screen)));
    vec3 shade = mist;
    if(layered>0.){
        rgb = sky(.5 + .42*screen.y + .3*(ray.y+.17) + (fog.b-.5)*.5);
        shade = mix(rgb, mist, .25) * vec3(.93,.95,.98);
        float high = smoothstep(.12,.55,.5+.42*screen.y+.3*(ray.y+.17));
        if(stars>0.) rgb = starry(rgb, ray, high);
        if(shotAge>=0.) rgb = shooting(rgb, ray, high);
    }
    rgb = mix(rgb, mix(shade,lit,clamp(fog.g/max(fog.r,.001),0.,1.)), fog.r*mix(1.,.86,layered));
    if(sunny>0.) rgb = mix(rgb, beam, .62*texture(cloud, screen*.5+.5).a);
    if(size>0.){
        float t = (floorY-eye.y)/min(-.0001,ray.y);
        vec2 at = (eye+t*ray).xz, pos = at/size;
        vec2 d = abs(fract(pos-.5)-.5) / max(fwidth(pos),vec2(.0001));
        float line = 1.-smoothstep(.05,1.,min(d.x,d.y));
        float point = 1.-smoothstep(.3,1.55,length(d));
        if(ray.y<0. && t>0.){
            rgb = mix(rgb, grid, exp(-.009*dot(pos,pos))*min(1.,line*.13+point*.27));
        }
    }
    rgb *= 1.-.12*(1.-layered)*(1.-plain)*dot(screen,screen);
    // Less than one step of colour, so that the soft gradients show no bands.
    float grain = fract(52.9829189*fract(dot(gl_FragCoord.xy,vec2(.06711056,.00583715))));
    color = vec4(rgb + (grain-.5)/255., 1.);
}
"""


# Skies in layers, from the bottom to the top: {background: colours}.
SKIES = {
    "modern_pink": ("#ffffff", "#dfe1e6", "#a9d2ee", "#fbeeb0", "#f3a0a4"),
    "modern_berry": ("#0c0a18", "#1b1c36", "#1d3c66", "#6b5233", "#5c1f3a"),
}
CLOUDS = {"modern_pink": ("#f6f3f8", "#ffffff"), "modern_berry": ("#08060f", "#2b2640")}  # in shade, lit
NIGHTS = {"modern_berry"}  # skies with stars
PLAIN_GRID = {"white": (.35, .35, .4), "black": (.6, .6, .65)}
STAR, SHOT, BEAM = (.82, .91, 1.), (.95, .98, 1.), (1., .985, .93)
SUNNY = {"modern_pink"}  # skies with shafts of light


def _rgb(name):
    c = QColor(name)
    return np.array([c.redF(), c.greenF(), c.blueF()])


def colours():
    """{uniform: (r, g, b)} for the background in use, with the colours that the user has chosen."""
    own = theme.own_colours.get(theme.background(), {})
    return {part: _rgb(own[part]) if part in own else rgb for part, rgb in usual_colours().items()}


def usual_colours():
    """The same without the colours that the user has chosen."""
    name = theme.background()
    c = theme.colours(name)
    first, second = _rgb(c['accent']), _rgb(c['accent2'])
    ground = np.array(theme.usual_background((.03, .03, .045)))
    if name in theme.PLAIN:
        return dict(ground=ground, grid=np.array(PLAIN_GRID[name]))
    mix = lambda a, b, part: a + (b - a) * part
    sky = SKIES.get(name)
    if sky:
        shade, lit = map(_rgb, CLOUDS[name])
        line = np.ones(3) if name in NIGHTS else np.zeros(3)
        out = dict({f'layer{n}': _rgb(colour) for n, colour in enumerate(sky)}, ground=ground,
                   mist=shade, lit=lit, grid=mix(first, line, .45))
        if name in NIGHTS:
            out.update(star=np.array(STAR), shot=np.array(SHOT))
        if name in SUNNY:
            out.update(beam=np.array(BEAM))
        return out
    if ground.mean() > .5:
        return dict(ground=mix(ground, first, .05), glow=mix(ground, np.ones(3), .6),
                    mist=mix(ground, first, .34), lit=mix(np.ones(3), second, .12),
                    grid=mix(first, np.zeros(3), .45))
    # A neutral grey ground looks brown between the blue billows of the default theme.
    default = name == theme.DEFAULT_THEME
    deep = np.array([.07, .16, .42] if default else [.42, .36, .62])
    if default:
        ground = ground * .3 + deep * .12
    return dict(ground=ground * .8 + deep * .07, glow=ground * .8 + mix(deep, second, .35) * .17,
                mist=mix(ground, mix(first, deep, .45), .2), lit=mix(ground, mix(first, np.ones(3), .12), .3 if default else .6),
                grid=mix(np.ones(3), mix(first, deep, .5), .35))


class Mist:
    """Draws the backdrop of one view. Made and used while its context is current."""

    def __init__(self, view):
        self.view, self.epoch = view, monotonic()
        self.buffer = None
        self.failed = False
        self.shot = None  # (start time, from, to) of the shooting star that is up
        self.shot_due = self.drawn = 0.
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

    def _shooting(self, now, unproject):
        """The uniforms of the shooting star, which now and then starts somewhere in the view and
        then keeps its place in the sky."""
        if now - self.drawn > 1.:  # the view was hidden
            self.shot, self.shot_due = None, now + uniform(*SHOOTING_EVERY)
        self.drawn = now
        if self.shot and now - self.shot[0] > SHOOTING_TIME:
            self.shot, self.shot_due = None, now + uniform(*SHOOTING_EVERY)
        if self.shot is None and now >= self.shot_due:
            x, y = uniform(-.85, .85), uniform(.5, .95)
            way = choice((-1, 1)) if abs(x) < .3 else -1 if x > 0 else 1
            ends = (x, y), (x + way * uniform(.4, .65), y - uniform(.2, .45))
            rays = [(unproject.map(QVector3D(*end, 1.)) - unproject.map(QVector3D(*end, -1.))).normalized()
                    for end in ends]
            self.shot = now, *rays
        if self.shot is None:
            return dict(shotAge=-1.)
        start, first, last = self.shot
        return dict(shotAge=float(now - start), shotFlight=SHOOTING_FLIGHT, shotFrom=first, shotTo=last)

    def draw(self, still=False, floor=None, size=0., middle=(0., 0.)):
        """`floor` and `size` place the grid, and `middle` is the x and z of the model. A `still` picture is the same each time, for a
        recording."""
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
        values = {name: QVector3D(*(float(v) for v in rgb)) for name, rgb in colours().items()}
        layered = 1. if 'layer0' in values else 0.
        sunny = float(theme.background() in SUNNY)
        unproject = view._model_view_projection().inverted()[0]
        now = 20. if still else float(monotonic() - self.epoch + 20.)
        plain = theme.background() in theme.PLAIN
        if not plain:
            self.buffer.bind()
            GL.glViewport(0, 0, small.width(), small.height())
            self._fill(self.cloud, dict(
                unproject=unproject, time=now,
                layered=layered, sunny=sunny,
                foot=QVector3D(float(middle[0]), float(floor or 0.), float(middle[1])),
                reach=float(view.camera_controls.orbit_distance),
                scale=float(view.scene_radius or 5.)))
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, int(target))
        GL.glViewport(x, y, width, height)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.buffer.texture())
        night = theme.background() in NIGHTS
        values.update(self._shooting(now, unproject) if night and not still else dict(shotAge=-1.))
        values.update(unproject=unproject, cloud=0, time=now, stars=float(night),
                      sunny=sunny, plain=float(plain),
                      size=0. if floor is None or not theme.show_grid else float(size),
                      layered=layered,
                      floorY=float(floor or 0.))
        self._fill(self.scene, values)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
        GL.glEnable(GL.GL_BLEND)
        GL.glEnable(GL.GL_DEPTH_TEST)
        if not still and not plain and view.isVisible():
            self.timer.start(SHOOTING_REPAINT if night and self.shot else REPAINT)
