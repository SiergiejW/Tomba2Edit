"""An isolated run of one action. Times are game ticks, including the first pose at tick zero."""
from contextlib import contextmanager
from dataclasses import replace
import struct

import numpy as np

from formats.audio.sounds import sfx_uses
from game.builds import game_build
from game.characters import audio, sounds
from game.simulation import actor_sim as sim, actor_assembly
from gui.level.scene.axes import VIEW_AXES
from gui.level.scene.shapes import camera_facing_frames, drawn_model

# The preview has no level. A shot that gets this far is told by the game's terrain tests that it met a wall,
# and what happens then is its own code. One that never asks flies on and is dropped at twice the distance.
WALL = 900
TERRAIN = (0x800495DC, 0x80047468)  # f_ClassifyActorDirectionalTerrain: AlongFacing, Contact
TAIL = 36
# Effects are drawn this far from the character. The fireballs and sparks of the Evil Pigs need up to 5700;
# what the game has not placed yet is over 12000 away.
TRAIL = 3, 0x801113B4, 0x80108FDC  # area, draw routine of a spark, its colours (US addresses)
TRAIL_LENGTH = 16
LINE_WIDTH = 6  # world units
FAR = 6000


# How the game holds Tomba and the character he grabbed together. He sits on one of these types
# (actor +2) and moves with it. Any other is carried under him, turned the way he faces.
SEATS = frozenset((0x00, 0x01, 0x08, 0x10, 0x13, 0x19, 0x1B, 0x33, 0x40, 0x41, 0x5F))
SET_ANIMATION = 0x80054DAC  # f_SetTombaAnimation(tomba, animation, blend)
TRANSFORM = 0x800518FC
HOLDS = {0x45: 0x1C, 0x5F: 0x1C}  # {type: Tomba's animation}, else 0x1E
BELOW = 0x50  # from Tomba to the top of what he carries
KIND, OWNER, HALF_WIDTH, REACH = 0x02, 0x10, 0x62, 0x84
FACING, PITCH = sim.TURN + 2, sim.TURN + 4
BOSS_PITCH = 0xFF00
# The shadow of a boss is an actor, f_UpdateEvilPigShadowActor. The size is 0xA0 by 0xDC, or half of it
# for a small pig (scale +0xB8), and shrinks and fades with the height.
SCALE, SMALL = 0xB8, 0x800
SHADOW = (0xA0, 0xDC)
SHADOW_STRENGTH = .6  # of the game's: the preview is darker than its levels, where a full one is black
SHADOW_MODEL = 0x8009FAE8  # one square of 0x24 bytes, drawn by 0x80027768: see shadow()
# Any other shadow is drawn with its character by f_DrawClass2And9ActorRenderQueue (0x8002AE0C), while one of
# these bits of its render kind is set: it is 0x50 wide, or as wide as the actor's radius. It stays under the
# feet. Koma Pigs in the town and on the ranch have one, and clear the bit when they leave the ground.
FIXED_SHADOW, OWN_SHADOW, FIXED_WIDTH = 0x40, 0x80, 0x50
RADIUS, FEET, MIDDLE = 0x80, 0x86, 0x84
PALER = {1: .5, 2: .5, 7: .75}  # {area: how dark its shadows are}


def inner_texels(uv, width, height):
    """The corners of a sprite, moved to just inside its own pixels. Its far corner names the pixel after
    the last one, and atlas_uv adds half a pixel to each: without this a line of the neighbour shows."""
    axes = []
    for values in zip(*uv):
        low, high = min(values), max(values)
        if high - low not in (width, height) and low + 256 - high in (width, height):
            values = [v + 256 if v == low else v for v in values]  # it ends at the edge of the page
            low, high = high, low + 256
        axes.append([v - .48 if v == low else v - .52 for v in values])
    return list(zip(*axes))


class Hold:
    """Tomba holding a character, placed by the rules of f_SynchronizeTombaAndGrabTarget and
    f_UpdateHeldGrabTargetTransform. His model and pose come from the game that is open."""

    def __init__(self, stage, actor, boss=False):
        self.world, self.at = w, at = stage.world, actor.address
        read, build = w.mem.read, game_build.current()
        kind = read(at + KIND, 1)
        self.sits, self.facing = kind in SEATS and not boss, read(at + FACING, 2)
        self.pitch = BOSS_PITCH if boss else 0
        w.add_player()
        for _ in range(4):
            w._run_player()
        w._map_cache = None
        self.player, self.models = w.by_address[sim.PLAYER], w._maps()[0]
        self.transform = build.main(TRANSFORM)
        animate = build.main(SET_ANIMATION)
        if animate:
            w.cpu.call(animate, (sim.PLAYER, HOLDS.get(kind, 0x1E), 0), budget=200000, sp=sim.STACK)
        pieces = w._parts(self.player, self.models)
        self.parts = {p.address for p in pieces}
        if pieces:
            # The costume is no longer loaded once the scene is restored.
            from formats.models.smst_parser import parse_smst

            start, length = w.files[sim.TOMBA_SLOT]
            stage.parsed[pieces[0].source[0]] = parse_smst(bytes(w.mem.bytes(start, length)))

    def before(self):
        """What Tomba's code writes before the character's code runs."""
        if not self.sits:
            self.world.mem.write(self.at + FACING, 2, self.facing)
            self.world.mem.write(self.at + PITCH, 2, self.pitch)

    def place(self, shift=0):
        """His parts, once the character's code has run."""
        if not self.parts or not self.transform:
            return []
        w, at = self.world, self.at
        read, write = w.mem.read, w.mem.write
        reach = sim.s16(read(at + REACH, 2))
        facing, pitch = self.facing, self.pitch
        away = np.array([0., -reach - BELOW, 0.])
        if self.sits:
            facing, lean = read(at + FACING, 2) & 4095, sim.s16(read(at + PITCH, 2))
            reach += read(sim.PLAYER + HALF_WIDTH, 2) // 2
            up, turn = (lean + 0x400) * np.pi / 2048, facing * np.pi / 2048
            ahead = -np.cos(up) * reach
            away = np.array([np.cos(turn) * ahead, -np.sin(up) * reach, -np.sin(turn) * ahead])
            pitch = lean >> 1 & 0xFFFF
        for n, value in enumerate(w._position(at) + away):
            write(sim.PLAYER + sim.POSITION + 2 + 4 * n, 2, int(value) & 0xFFFF)
        write(sim.PLAYER + FACING, 2, facing)
        write(sim.PLAYER + PITCH, 2, pitch)
        call = lambda routine: w.cpu.call(routine, (sim.PLAYER,), budget=300000, sp=sim.STACK)
        call(self.transform)
        pieces = w._parts(self.player, self.models)
        call(sim.ADVANCE_SKELETAL)
        return [replace(p, position=p.position + shift) for p in pieces]


class Swallowed(Hold):
    """Tomba in the suction of the blue sea anemone. Its code moves and shrinks him, and his own
    code animates him."""

    STATE = ((0, 6), (5, 0x18), (6, 4))  # what f_TestActorCylinderOverlap's caller sets in him
    INSIDE = 6  # step of the anemone in which he is no longer drawn

    def __init__(self, stage, actor, ahead):
        super().__init__(stage, actor)
        stage._put_tomba(self.at, ahead, 0)
        for offset, value in self.STATE:
            self.world.mem.write(sim.PLAYER + offset, 1, value)

    def before(self):
        pass

    def place(self, shift=0):
        w = self.world
        if self.player.dead or w.mem.read(self.at + 6, 1) >= self.INSIDE:
            return []
        w._run_player()
        return [replace(p, position=p.position + shift) for p in w._parts(self.player, self.models)]


class Vanishing(Hold):
    """Tomba caught by the hands of the Donglin pig, which then makes him invisible. Until it touches him he
    stands there: the preview has no floor for his own code. The change is that code (action 0x3A)."""

    IDLE, CHANGE, HIDDEN = 2, 0x3A, 2  # his animation, his action, its step in which he is not drawn
    REACHING, CAUGHT = 2, 0x29  # the step of the hands in which they fly at him, and their mark that they met him
    OVERLAP, SILENCE = 0x80022F04, 0x8001CF2C  # f_TestActorCylinderOverlap, f_StopVoicePlayback
    LETTERBOX = 0x1F800137

    def __init__(self, stage, actor, ahead):
        super().__init__(stage, actor)
        w, build = self.world, game_build.current()
        for n, value in enumerate((1, 0, 0, 0)):
            w.mem.write(sim.PLAYER + 4 + n, 1, value)
        w.mem.write(self.LETTERBOX, 1, 0)
        stage._put_tomba(self.at, ahead, 0)
        animate, self.overlap, self.silence = map(build.main, (SET_ANIMATION, self.OVERLAP, self.SILENCE))
        if animate:
            w.cpu.call(animate, (sim.PLAYER, self.IDLE, 0), budget=200000, sp=sim.STACK)
        self.gone = False

    def before(self):
        w = self.world
        hands = w.by_address.get(w.mem.read(self.at + OWNER, 4))
        if hands and self.overlap and w.mem.read(hands.address + 5, 1) == self.REACHING:
            w.cpu.call(self.overlap, (sim.PLAYER, hands.address), budget=100000, sp=sim.STACK)
            if w.cpu.r[2]:
                w.mem.write(hands.address + self.CAUGHT, 1, 1)

    def place(self, shift=0):
        w = self.world
        if self.gone or not self.transform:
            return []
        if w.mem.read(sim.PLAYER + 5, 1) == self.CHANGE:
            previous = w.cpu.hooks.get(self.silence)
            w.cpu.hooks[self.silence] = lambda cpu: 0  # it waits for the CD
            try:
                w._run_player()
            finally:
                if previous is None:
                    del w.cpu.hooks[self.silence]
                else:
                    w.cpu.hooks[self.silence] = previous
            self.gone = self.player.dead or w.mem.read(sim.PLAYER + 6, 1) >= self.HIDDEN
        else:
            for routine in (self.transform, sim.ADVANCE_SKELETAL):
                w.cpu.call(routine, (sim.PLAYER,), budget=300000, sp=sim.STACK)
        return [replace(p, position=p.position + shift) for p in w._parts(self.player, self.models)]


def _strip(line):
    """A drawn line as a narrow polygon."""
    a, b, first, last, blended = line
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    along = (b - a)[:2]
    length = np.linalg.norm(along)
    x, y = (-along[1] / length, along[0] / length) if length else (1, 0)
    side = np.array([x, y, 0]) * LINE_WIDTH / 2
    corners = tuple(tuple(v) for v in (a - side, a + side, b - side, b + side))
    return corners, ((0, 0),) * 4, (first, first, last, last), sim.SOLID_CLUT, blended, 0


class Take:
    flat = False  # it is a picture of the screen, not a scene

    def __init__(self, action, boss=False):
        self.action, self.boss = action, boss
        self.hold = self.turn = None
        self.playing = None  # what Stage.playing() gives for the first animation of the action
        self.animations = []  # (tick, that) for each animation the action changes to
        self._step = None
        self.floor = None  # of a boss: how far it is under the place where the action starts
        self.shadows = []  # the polygon of the shadow at each tick, or None
        self.events = []
        self.polys = {}
        self.centres = {}  # tick: the point each vertex of its effects turns about, nan for a solid shape
        self.impacts = []  # (tick, where) of the shots that met the wall
        self.held = {}
        self.still = None  # the shadow, when it is the same at every tick
        self.tick = 0
        self.trails = {}  # {address of a spark: its last places}
        self.roped = set()  # addresses of the sprites that also draw something with their draw routine
        self.draws = False  # the actor's own lines, polygons and sprites are effects too

    def stands(self, stage, actor):
        """Before anything moves it: the preview shows everything from here, as Stage.model() does."""
        self.origin = stage.world._position(actor.address)
        yaw = stage.world.mem.read(actor.address + FACING, 2) & 4095
        self.turn = VIEW_AXES @ actor_assembly.rot_y(-yaw)

    def begin(self, stage, actor, models, out):
        self.world = w = stage.world
        self.stage, self.actor = stage, actor
        if self.action.name == sounds.GRABBED:
            self.hold = Hold(stage, actor, self.boss)
        elif self.action.name == sounds.SWALLOWS:
            self.hold = Swallowed(stage, actor, self.action.start.ahead)
        elif self.action.name == sounds.VANISHES:
            self.hold = Vanishing(stage, actor, self.action.start.ahead)
        self.models = models
        self.banks = w._maps()[1]
        self.sprites = {}
        self.first = len(w.actors)
        # What it made before the action and still leads, such as the hands of the Donglin pig.
        self.led = [a for a in w.actors
                    if a is not actor and not a.dead and w.mem.read(a.address + OWNER, 4) == actor.address
                    and (w._parts(a, models) or w.mem.read(a.address + sim.BANK, 4) in self.banks)]
        self.small = 2 if w.mem.read(actor.address + SCALE, 2) == SMALL else 1
        self.body = w._parts(actor, models)
        if self.boss:
            # The floor is under the lowest point of the pose he stands in.
            shape, (pose,), *_more = stage.model(actor, [self.body])
            vertices = np.array(shape['vertices'], dtype=float)
            self.floor = -min(
                (vertices[g.first_vertex:g.first_vertex + g.vertex_count] @ turn.T + place)[:, 1].min()
                for g, (turn, place) in zip(shape['groups'], pose) if g.vertex_count)
        self.owners = w.part_owner.copy()
        self.drawing = False
        if self.action.name in (sounds.GONE, sounds.TRANSFORM):
            # Give a one-tick transformation a visible lead-in.
            out.extend([self.body] * 10)
            self.tick = len(out)
        for address, pitched in ((sim.PLAY_SOUND, False),
                                 (game_build.current().main(sfx_uses.PLAY_PITCHED), True)):
            if address:
                self.held[address] = w.cpu.hooks.get(address)
                w.cpu.hooks[address] = lambda cpu, only=pitched: self.sound(cpu, only)
        for address, hook in audio.listen(w, self.played).items():
            self.held[address] = before = w.cpu.hooks.get(address)
            w.cpu.hooks[address] = audio.after(before, hook)

    def before(self):
        if self.hold:
            self.hold.before()

    def played(self, number):
        self.events.append((self.tick, number, 0, 0))

    def sound(self, cpu, pitched):
        if not self.drawing:
            pitch = ((cpu.r[5] + 128) & 255) - 128
            volume = 0 if pitched else ((cpu.r[6] + 128) & 255) - 128
            self.events.append((self.tick, cpu.r[4] & 255, pitch, volume))
        return 0

    def cut(self, ticks):
        """Forget the first ticks."""
        self.polys, self.centres = ({tick - ticks: value for tick, value in kept.items() if tick >= ticks}
                                    for kept in (self.polys, self.centres))
        del self.shadows[:ticks]
        self.events, self.impacts = ([(each[0] - ticks, *each[1:]) for each in kept if each[0] >= ticks]
                                     for kept in (self.events, self.impacts))
        before = [each for each in self.animations if each[0] <= ticks][-1:]
        self.animations = [(max(0, tick - ticks), playing)
                           for tick, playing in before + [each for each in self.animations if each[0] > ticks]]
        self.playing = self.animations[0][1] if self.animations else self.playing

    def restore(self):
        if not self.held:
            return
        for address, previous in self.held.items():
            if previous is None:
                self.world.cpu.hooks.pop(address, None)
            else:
                self.world.cpu.hooks[address] = previous
        self.world.part_owner = self.owners

    def _note_animation(self, tick):
        """Adds the animation the actor plays now, if it is another one than before."""
        read, at = self.world.mem.read, self.actor.address
        step = read(at + sim.BANK, 4), read(at + sim.ANIM_STEP, 4)
        if step == self._step:
            return
        self._step = step
        playing = self.stage.playing(self.actor)
        if playing[1] is not None and (not self.animations or self.animations[-1][1] != playing):
            self.animations.append((tick, playing))

    def capture(self, shift, out):
        w = self.world
        self.body = out[-1]
        parts = list(self.body)
        if not self.actor.dead:
            if self.playing is None or self.playing[1] is None and self.tick < 8:
                self.playing = self.stage.playing(self.actor)
            self._note_animation(len(out) - 1)
            if self.hold:
                parts.extend(self.hold.place(shift))
        shadow = self.shadow if self.boss else self.own_shadow
        self.shadows.append(None if self.actor.dead or not self.body else shadow(shift))
        painters, sprites = [], []
        if self.draws and not self.actor.dead:
            if w.mem.read(self.actor.address + sim.BANK, 4) in self.banks:
                w._sprite(self.actor, self.banks)
                sprites.extend(self.sprite(self.actor, w._position(self.actor.address)))
            else:
                painters.append(self.actor)
        for obj in self.led + w.actors[self.first:]:
            if obj.dead or obj.player:
                continue
            if not obj.handler:
                obj.handler = w.mem.read(obj.address + sim.CALLBACK, 4)
            shot = w.mem.read(obj.address + sim.CLASS, 1) == 2
            there = self.turn @ (w._position(obj.address) + shift - self.origin)
            far = np.linalg.norm(there[[0, 2]]) if shot else 0
            if far > WALL * 2:
                obj.dead = True
                w.pool_used[obj.pool] -= 1
                continue
            state, kind = (w.mem.read(obj.address + at, 1) for at in (4, sim.CLASS))
            with self.wall(far > WALL):
                w._run_free(obj, 400000)
            if far > WALL and state == 1 and (obj.dead or w.mem.read(obj.address + 4, 1) != state):
                self.impacts.append((self.tick, there))
            if not obj.dead and kind and not w.mem.read(obj.address + sim.CLASS, 1):
                obj.dead = True  # f_DestroyActor has cleared it
                w.pool_used[obj.pool] -= 1
            if obj.dead:
                continue
            obj.ran = True
            if obj in self.led and not self.body:
                continue  # not drawn, like the character
            here = w._position(obj.address)
            local = self.turn @ (here + shift - self.origin)
            pieces = w._parts(obj, self.models)
            if np.linalg.norm(local) < FAR:
                parts.extend(replace(p, position=p.position + shift) for p in pieces)
            if w.mem.read(obj.address + sim.BANK, 4) in self.banks:
                w._sprite(obj, self.banks)
                sprites.extend(self.sprite(obj, here))
                if obj.address in self.roped:
                    painters.append(obj)
            elif not pieces or w.mem.read(obj.address + sim.DRAW, 4):
                painters.append(obj)
        polys = [(self.shadows[-1], None)] if self.shadows[-1] else []
        polys.extend((strip, None) for child in painters for strip in self._trail(child))
        if painters:
            self.drawing = True
            pool = w.pool_used.copy()
            w.capture_lines(painters, keep_draws=True, counter=self.tick,
                            effects=[one for one in painters if not w._parts(one, self.models)])
            w.pool_used = pool
            self.drawing = False
            for child in painters:
                near = [p for p in child.polys
                        if all(np.linalg.norm(v + shift - self.origin) < FAR for v in p[0])]
                polys.extend(self.facing(near, w._position(child.address)))
                polys.extend((strip, None) for strip in map(_strip, child.lines)
                             if all(np.linalg.norm(v + shift - self.origin) < FAR for v in strip[0]))
        polys.extend(sprites)
        if polys:
            into = lambda v: self.turn @ (v + shift - self.origin)
            self.polys[self.tick] = drawn_model([poly for poly, _centre in polys], into)
            self.centres[self.tick] = [
                np.full(3, np.nan) if centre is None else into(centre)
                for poly, centre in polys for _corner in poly[0]
            ]
        out[-1] = parts
        self.tick += 1

    def _trail(self, child):
        """The streak behind a spark of the trolley race. The game joins the last places of the spark on the
        screen, so they are not in what its draw routine projects."""
        w, build = self.world, game_build.current()
        area = w.area_number
        if area != TRAIL[0] or w.mem.read(child.address + sim.DRAW, 4) != build.address(TRAIL[1], game_build.area_image(area)):
            return
        places = self.trails.setdefault(child.address, [])
        places.append(w._position(child.address))
        del places[:-TRAIL_LENGTH]
        colours = build.address(TRAIL[2], game_build.area_image(area))
        for n, (new, old) in enumerate(zip(places[::-1], places[-2::-1])):
            first, last = (sim._rgb(w.mem.read(colours + 4 * k, 4) & 0xFFFFFF) for k in (n, n + 1))
            yield _strip((old, new, last, first, True))

    @contextmanager
    def wall(self, there):
        """The game's terrain tests find a wall while this is open, if one is `there`."""
        hooks, tests = self.world.cpu.hooks, [game_build.current().main(a) for a in TERRAIN]
        held = {address: hooks.get(address) for address in tests if address and there}
        hooks.update({address: lambda cpu: 1 for address in held})
        try:
            yield
        finally:
            for address, hook in held.items():
                if hook is None:
                    del hooks[address]
                else:
                    hooks[address] = hook

    def facing(self, polys, here):
        """[(polygon, the point it turns about to face the camera, None for a solid shape)] of an effect at `here`.
        The capture camera looks along the level's Z, so a flat card is turned to the viewer's axes here."""
        flat = [camera_facing_frames([[p]]) for p in polys]
        for poly, card in zip(polys, flat):
            if not card:
                yield poly, None
                continue
            depth = poly[0][0][2]
            centre = here
            if abs(here[2] - depth) > 2:
                centre = np.mean([v for p, other in zip(polys, flat) if other and abs(p[0][0][2] - depth) <= 2
                                  for v in p[0]], axis=0)
            corners = [centre + self.turn.T @ (np.subtract(v, centre) * (1, -1, 0)) for v in poly[0]]
            yield (corners, *poly[1:]), centre

    def sprite(self, obj, here):
        """Bank-backed effect sprites use the actor's current sequence pointer, not an SMST."""
        from formats.sprites.sprt_parser import parse_sprt
        if not obj.frames or np.linalg.norm(here - self.origin) > FAR:
            return
        if obj.bank not in self.sprites:
            address, length = self.world.files[obj.bank]
            self.sprites[obj.bank] = parse_sprt(bytes(self.world.mem.bytes(address, length))).sprites
        frames = self.sprites[obj.bank]
        index = obj.frames[0][0]
        if not 0 <= index < len(frames):
            return
        for piece in frames[index].pieces:
            x, y, right, bottom = piece.rect
            corners = [here + self.turn.T @ (u*5, -v*5, 0)
                       for u, v in ((x, y), (right, y), (x, bottom), (right, bottom))]
            uv = [(piece.tlX, piece.tlY), (piece.trX, piece.trY),
                  (piece.blX, piece.blY), (piece.brX, piece.brY)]
            uv = inner_texels(uv, right - x, bottom - y)
            yield (corners, uv, [(1., 1., 1.)]*4, obj.sprite_clut or piece.clut, obj.sprite_semi, piece.pg), here

    def finish(self, dead, shift, out):
        if dead:
            self.body = []
        for _ in range(TAIL):
            if not any(not o.dead for o in self.world.actors[self.first:]) and not (
                    self.events and self.events[-1][0] >= self.tick):
                break
            out.append(self.body)
            self.capture(shift, out)

    def shadow(self, shift):
        """The game's own shadow square on the floor under the character, or None when it is too high."""
        here = self.world._position(self.actor.address)
        floor = self.origin[1] + self.floor - shift[1]
        height = int(floor - here[1]) >> 4
        dark, size = min(0x80 - height, 0x80), min(0x100 - height, 0x100)
        model = game_build.current().main(SHADOW_MODEL)
        if dark <= 0 or size <= 0 or not model:
            return None
        wide, deep = (side // self.small * size >> 11 for side in SHADOW)
        return self.square(model, here * (1, 0, 1) + (0, floor, 0), np.eye(3), wide, deep, dark / 0x80)

    def own_shadow(self, _shift=0):
        """The shadow the game draws with the character itself, or None when it has none now."""
        read, at = self.world.mem.read, self.actor.address
        kind, model = read(at + sim.RENDER_KIND, 1), game_build.current().main(SHADOW_MODEL)
        if not kind & (FIXED_SHADOW | OWN_SHADOW) or not model:
            return None
        side = FIXED_WIDTH if kind & FIXED_SHADOW else sim.s16(read(at + RADIUS, 2))
        feet = sim.s16(read(at + FEET, 2)) - sim.s16(read(at + MIDDLE, 2))
        turn = actor_assembly.rot_xyz([sim.s16(read(at + sim.TURN + 2 * n, 2)) for n in range(3)])
        middle = self.world._position(at) + (0, feet, 0)
        return self.square(model, middle, turn, side >> 3, side >> 3, PALER.get(self.stage.area, 1.))

    def square(self, model, middle, turn, wide, deep, dark):
        data = bytes(self.world.mem.bytes(model, 0x24))
        clut, page = (struct.unpack_from('<H', data, at)[0] for at in (2, 6))
        uv = [tuple(data[at:at + 2]) for at in (0, 4, 8, 10)]
        # The corners: x at +0x1C, +0x1D, +0x20, +0x21 and z in the last byte of each colour, 1/4 unit.
        corners = [middle + turn @ (x * wide / 4, 0, z * deep / 4) for x, z in zip(
            struct.unpack('4b', bytes(data[at] for at in (0x1C, 0x1D, 0x20, 0x21))),
            struct.unpack('4b', data[0x0F:0x1C:4]))]
        # Darker colours subtract less from the floor.
        colours = [tuple(c * dark / 0x80 * SHADOW_STRENGTH for c in data[at:at + 3]) for at in range(0x0C, 0x1C, 4)]
        return corners, uv, colours, clut, True, page & 0x7F

    def stand(self, stage, actor):
        """The shadow under a character that only plays an animation."""
        if self.boss:
            return
        self.world, self.stage, self.actor = stage.world, stage, actor
        shadow = self.own_shadow()
        if shadow:
            self.stands(stage, actor)
            self.still = drawn_model([shadow], lambda v: self.turn @ (v - self.origin))

    def add_effects(self, model, hidden):
        """One static mesh per captured frame. The same hidden mask works when seeking backwards.
        Returns {group: the points its vertices turn about}."""
        cards, ticks = {}, {}
        if self.still:
            self.polys = {None: self.still}
            self.centres = {None: np.full((len(self.still['vertices']), 3), np.nan)}
        for tick, mesh in self.polys.items():
            ticks.setdefault(id(mesh), set()).add(tick)
        for tick, mesh in self.polys.items():
            if not mesh or id(mesh) not in ticks:
                continue
            shown = ticks.pop(id(mesh))  # a picture that stays is one mesh in several ticks
            group = mesh['groups'][0]
            group.index, group.centre, group.radius = len(model['groups']), (0.0, 0.0, 0.0), 0.0
            group.first_vertex = len(model['vertices'])
            group.first_face = len(model['faces'])
            model['groups'].append(group)
            for key in ('vertices', 'vertex_colors', 'texture_coords', 'texture_info', 'face_flags'):
                model[key].extend(mesh[key])
            model['face_levels'].extend([0.] * group.face_count)
            model['faces'].extend([[v + group.first_vertex for v in face] for face in mesh['faces']])
            model['tri_count'] += group.tris
            model['quad_count'] += group.quads
            cards[group.index] = np.array(self.centres[tick])
            for index, mask in enumerate(hidden):
                if tick is not None and index not in shown:
                    mask.add(group.index)
        return cards
