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
WALL = 620
TAIL = 36


class Take:
    def __init__(self, action):
        self.action = action
        self.events = []
        self.polys = {}
        self.impacts = []
        self.held = {}
        self.tick = 0

    def begin(self, stage, actor, models, out):
        self.world = w = stage.world
        self.models = models
        self.banks = w._maps()[1]
        self.sprites = {}
        self.first = len(w.actors)
        self.origin = w._position(actor.address)
        yaw = w.mem.read(actor.address + sim.TURN + 2, 2) & 4095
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
    """Pose Tomba from the current disc and place his hands near the captured actor.
    The contact and jump are staged, the geometry comes from the player's actual costume.
    """
    w = stage.world
    before, owners = w.snapshot(), w.part_owner.copy()
    try:
        w.add_player()
        for _ in range(6):
            w._run_player()
        w._map_cache = None
        player = w.by_address[sim.PLAYER]
        pieces = w._parts(player, w._maps()[0])
        if not pieces:
            return set()
        # The costume slot will no longer be loaded once we restore the scene.
        from formats.models.smst_parser import parse_smst
        loc, length = w.files[sim.TOMBA_SLOT]
        stage.parsed[pieces[0].source[0]] = parse_smst(bytes(w.mem.bytes(loc, length)))
        direction = w.mem.read(actor.address + sim.TURN + 2, 2)
        facing = w.mem.read(sim.PLAYER + sim.TURN + 2, 2)
        turn = actor_assembly.rot_y(direction + 2048 - facing)
        seat = w._position(sim.PLAYER)
        forward = actor_assembly.rot_y(direction)[:, 0]
        for tick, frame in enumerate(frames):
            if not frame:
                continue
            contact = np.mean([p.position for p in frame], axis=0)
            t = min(1., tick / 12.)
            base = contact + forward * (145 + (1.-t) * 150)
            base[1] -= 115 + 70 * np.sin(t * np.pi)
            frames[tick] = frame + [replace(p, matrix=turn @ p.matrix, position=base + turn @ (p.position - seat))
                                    for p in pieces]
        return {p.address for p in pieces}
    finally:
        w.restore(before)
        w.part_owner = owners

