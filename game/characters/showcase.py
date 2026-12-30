"""An isolated run of one action. Times are game ticks, including the first pose at tick zero."""
from dataclasses import replace
import numpy as np

from formats.audio.sounds import sfx_uses
from game.builds import game_build
from game.characters import sounds
from game.simulation import actor_sim as sim, actor_assembly
from gui.level.scene.axes import VIEW_AXES
from gui.level.scene.shapes import drawn_model

# The preview has no level. Cut off shots at the edge of its virtual arena.
WALL = 900
TAIL = 36


# How the game holds Tomba and the character he grabbed together. He sits on one of these types
# (actor +2) and moves with it. Any other is carried under him, turned the way he faces.
SEATS = frozenset((0x00, 0x01, 0x08, 0x10, 0x13, 0x19, 0x1B, 0x33, 0x40, 0x41, 0x5F))
SET_ANIMATION = 0x80054DAC  # f_SetTombaAnimation(tomba, animation, blend)
TRANSFORM = 0x800518FC
HOLDS = {0x45: 0x1C, 0x5F: 0x1C}  # {type: Tomba's animation}, else 0x1E
BELOW = 0x50  # from Tomba to the top of what he carries
KIND, HALF_WIDTH, REACH = 0x02, 0x62, 0x84
FACING, PITCH = sim.TURN + 2, sim.TURN + 4
BOSS_PITCH = 0xFF00
# Shadows are drawn by f_UpdateEvilPigShadowActor. No enemy or animal has one. The size is 0xA0 by
# 0xDC, or half of it for a small pig (scale +0xB8), and shrinks and fades with the height.
SCALE, SMALL = 0xB8, 0x800
SHADOW, SHADOW_EDGE = (0xA0, 0xDC), 37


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


class Take:
    def __init__(self, action, boss=False):
        self.action, self.boss = action, boss
        self.hold = self.turn = None
        self.playing = None  # what Stage.playing() gives for the first animation of the action
        self.shadows = []  # (x, y, z, half width, half depth, darkness) of each tick, or None
        self.events = []
        self.polys = {}
        self.impacts = []
        self.held = {}
        self.tick = 0

    def begin(self, stage, actor, models, out):
        self.world = w = stage.world
        self.stage, self.actor = stage, actor
        if self.action.name == sounds.GRABBED:
            self.hold = Hold(stage, actor, self.boss)
        self.models = models
        self.banks = w._maps()[1]
        self.sprites = {}
        self.first = len(w.actors)
        self.origin = w._position(actor.address)
        yaw = w.mem.read(actor.address + sim.TURN + 2, 2) & 4095
        self.small = 2 if w.mem.read(actor.address + SCALE, 2) == SMALL else 1
        self.turn = VIEW_AXES @ actor_assembly.rot_y(-yaw)
        self.body = w._parts(actor, models)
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

    def before(self):
        if self.hold:
            self.hold.before()

    def sound(self, cpu, pitched):
        if not self.drawing:
            pitch = ((cpu.r[5] + 128) & 255) - 128
            volume = 0 if pitched else ((cpu.r[6] + 128) & 255) - 128
            self.events.append((self.tick, cpu.r[4] & 255, pitch, volume))
        return 0

    def restore(self):
        if not self.held:
            return
        for address, previous in self.held.items():
            if previous is None:
                self.world.cpu.hooks.pop(address, None)
            else:
                self.world.cpu.hooks[address] = previous
        self.world.part_owner = self.owners

    def capture(self, shift, out):
        w = self.world
        self.body = out[-1]
        parts = list(self.body)
        if not self.actor.dead:
            if self.playing is None or self.playing[1] is None and self.tick < 8:
                self.playing = self.stage.playing(self.actor)
            if self.hold:
                parts.extend(self.hold.place(shift))
        self.shadows.append(self.shadow(shift) if self.boss and not self.actor.dead else None)
        painters, sprites = [], []
        for obj in w.actors[self.first:]:
            if obj.dead:
                continue
            if not obj.handler:
                obj.handler = w.mem.read(obj.address + sim.CALLBACK, 4)
            w._run_free(obj, 400000)
            if obj.dead:
                continue
            obj.ran = True
            here = w._position(obj.address)
            local = self.turn @ (here + shift - self.origin)
            kind = w.mem.read(obj.address + sim.CLASS, 1)
            if kind == 2 and np.linalg.norm(local[[0, 2]]) > WALL:
                if np.linalg.norm(local) < WALL * 2:
                    self.impacts.append((self.tick, local))
                obj.dead = True
                w.pool_used[obj.pool] -= 1
                continue
            pieces = w._parts(obj, self.models)
            if np.linalg.norm(local) < 2100:
                parts.extend(replace(p, position=p.position + shift) for p in pieces)
            if w.mem.read(obj.address + sim.BANK, 4) in self.banks:
                w._sprite(obj, self.banks)
                sprites.extend(self.sprite(obj, here))
            elif not pieces or w.mem.read(obj.address + sim.DRAW, 4):
                painters.append(obj)
        polys = []
        if painters:
            self.drawing = True
            pool = w.pool_used.copy()
            w.capture_lines(painters, keep_draws=True, counter=self.tick)
            w.pool_used = pool
            self.drawing = False
            polys = [p for child in painters for p in child.polys
                     if all(np.linalg.norm(v + shift - self.origin) < 2000 for v in p[0])]
        polys.extend(sprites)
        for start, center in self.impacts:
            age = self.tick - start
            if age < 9:
                # Short spark fan at the simulated wall, in the same space as the shot.
                for angle in np.linspace(0, 2*np.pi, 10, endpoint=False):
                    ray = np.array([np.sin(angle), np.cos(angle), -.55])
                    width = np.array([ray[1], -ray[0], 0]) * (9-age)*.62
                    base = center + ray*(5+age*7)
                    corners = [self.turn.T @ p + self.origin - shift for p in
                               (base+width, base-width, base+ray*(9-age)*3)]
                    polys.append((corners, [(0, 0)]*3, [(1., .57, .34)]*3, sim.SOLID_CLUT, True, 32))
        if polys:
            self.polys[self.tick] = drawn_model(polys, lambda v: self.turn @ (v + shift - self.origin))
        out[-1] = parts
        self.tick += 1

    def sprite(self, obj, here):
        """Bank-backed effect sprites use the actor's current sequence pointer, not an SMST."""
        from formats.sprites.sprt_parser import parse_sprt
        if not obj.frames or np.linalg.norm(here - self.origin) > 2000:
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
            yield corners, uv, [(1., 1., 1.)]*4, obj.sprite_clut or piece.clut, obj.sprite_semi, piece.pg

    def finish(self, dead, shift, out):
        if dead:
            self.body = []
        for _ in range(TAIL):
            if not any(not o.dead for o in self.world.actors[self.first:]) and not (
                    self.events and self.events[-1][0] >= self.tick or
                    self.impacts and self.impacts[-1][0] + 9 > self.tick):
                break
            out.append(self.body)
            self.capture(shift, out)

    def shadow(self, shift):
        away = self.world._position(self.actor.address) + shift - self.origin
        height = int(-away[1]) >> 4
        dark, size = min(0x80 - height, 0x80), min(0x100 - height, 0x100)
        if dark <= 0 or size <= 0:
            return None
        x, _, z = self.turn @ away
        half = [(side // self.small * size >> 11) * 4 * SHADOW_EDGE / 16 for side in SHADOW]
        return x, 0., z, *half, dark / 0x80

    def add_effects(self, model, hidden):
        """One static mesh per captured frame. The same hidden mask works when seeking backwards."""
        start = len(model['groups'])
        for tick, mesh in self.polys.items():
            if not mesh:
                continue
            group = mesh['groups'][0]
            group.index = len(model['groups'])
            group.first_vertex = len(model['vertices'])
            group.first_face = len(model['faces'])
            model['groups'].append(group)
            for key in ('vertices', 'vertex_colors', 'texture_coords', 'texture_info', 'face_flags'):
                model[key].extend(mesh[key])
            model['face_levels'].extend([0.] * group.face_count)
            model['faces'].extend([[v + group.first_vertex for v in face] for face in mesh['faces']])
            model['tri_count'] += group.tris
            model['quad_count'] += group.quads
            for index, mask in enumerate(hidden):
                if index != tick:
                    mask.add(group.index)
        return start


def add_ghost(stage, actor, frames):
    """Add Tomba to the frames of a character that is held but has no action of its own for it.
    Returns the addresses of his parts."""
    w = stage.world
    before, owners = w.snapshot(), w.part_owner.copy()
    try:
        hold = Hold(stage, actor)
        for tick, frame in enumerate(frames):
            if frame:
                frames[tick] = frame + hold.place()
        return hold.parts
    finally:
        w.restore(before)
        w.part_owner = owners
