"""The menus, windows, status display and texts that the game draws straight on the screen, for Play Routine.

The game's own code draws them. Its GPU packets are read back and become a flat picture in front of the
viewer, a world unit for each unit below."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
import pickle
import struct
from types import SimpleNamespace

import numpy as np

from game.builds import game_build
from game.characters import showcase, sounds, tomba_moves
from game.objects import warps
from game.simulation import actor_sim as sim
from gui.i18n import N_
from gui.level.scene.shapes import drawn_model
from psx.cpu import PASS, EmuError

WIDTH, HEIGHT = 320, 240
UNIT = 4.0  # world units for a pixel
LAYER = 0.05  # between a packet and the next one, which is drawn over it
SLOTS, PACKETS = 0x800, 0x40000
WORKER = 0x1F800138  # g_CurrentCooperativeWorker
PRESSED = 0x800E7E68  # g_ButtonsPressedThisFrame
PAUSE = 0x80100660  # g_PauseMenuState; its tab is at +8, and whether the tab has the cursor at +9
EVENTS = 0x800BF8D6, 0x20  # some of src_EventStates
HINTS = 0x800BFE34  # src_UnlockedHints
UP, RIGHT, DOWN, CIRCLE, CROSS, SQUARE = 0x10, 0x20, 0x40, 0x2000, 0x4000, 0x8000
L2, R2, L1, R1 = 0x100, 0x200, 0x400, 0x800
BUDGET = 3_000_000
UPDATE_HUD = 0x80025588
ADD_ITEM = 0x8004D338  # f_AddInventoryQuantity
ITEMS = 0, 1, 2, 10, 11, 20, 30, 40, 50, 60, 70, 80
GPU_SIZE = (0x800A59A4, 1024), (0x800A59A6, 512)  # g_GpuVramWidth, g_GpuVramHeight
ALLOCATE_WINDOW = 0x8007A5A8  # f_AllocatePresentationActor
PAGE_BITS = 0x1FF
FIRST_PAGE = 0x1F  # that of the font, set by the game for each frame

# The picture of a level: the routines of a frame, and what they take from the parts of the game that do not run here.
START_CAMERA, RUN_CAMERA, CAMERA_MODE = 0x80078610, 0x8006EC44, 0x800E806C
BACKDROP, TERRAIN, DRAW_ALL = 0x8001CAC0, 0x80050DE4, 0x8003F9A8
TERRAIN_STATE = 0x800F2418, 0x20C
TOMBA_AT = 0x1F800160  # his position in whole units
LISTS = 0x800FB168, 0x800F2624, 0x800F2738  # the first actors: of the level, of texts and effects, of attacks
LIST, NEXT_ACTOR = 0x0A, 0x24  # in an actor
BESIDE = 120  # units between Tomba and an actor
DISTANCE = 350  # of the projection
THREADS = 0x80051F14, 0x80052010, 0x80044BD4  # start and end what loads or streams from the disc
TEMPLE, TEMPLE_TERRAIN, TERRAIN_SLOT = 8, 0x22, 8  # an area, the resource of its first section
CONTACTS = 0x80022A80  # f_DispatchCurrentAreaTombaContacts
INTRO_ROOM, INTRO_FRAME = 0x8010A8D4, 0x801092B4


@dataclass(frozen=True)
class Screen:
    key: str  # in data/labels/playable_routines.tsv
    name: str
    start: tuple = ()  # ((US address of a routine, its arguments), ...) called once
    frame: tuple = ()  # the same, called on every tick
    world: tuple = ()  # ((US address, size, value), ...)
    worker: tuple = ()  # ((offset, size, value), ...) in the worker that runs it
    keys: tuple = ()  # ((tick, buttons), ...)
    ticks: int = 60
    items: bool = False  # Tomba has some items and events
    level: bool = False  # it is drawn over the level
    camera: int | None = None  # its mode
    moves: tuple = ()  # ((first tick, last, buttons), ...) of Tomba in the level
    idle: tuple = ()  # routines that do nothing: the preview does their work
    beside: str = ''  # where Tomba starts in the level: eN is an entrance, N the Nth kind of actor
    area: int | None = None  # where it exists; the others are in the first level, and the level itself in all

    def fits(self, area):
        if self.area is not None:
            return area == self.area
        return area == tomba_moves.AREA or area >= 0 and self.level and (self.camera is not None or not self.start)

    def label(self, _tr=str):
        return _tr(self.name) if self.camera is None else _tr(self.name).format(self.camera)


def _pause(key, name, tab, keys=()):
    turns = tuple((6 + 4 * n, RIGHT) for n in range(tab))
    return Screen(key, name, frame=((0x800346BC, ()),), items=True, keys=turns + keys, ticks=60)


def _options(key, name, mode):
    return Screen(key, name, frame=((0x8007B45C, ()),), worker=((0x50, 2, mode),), ticks=20)


HUD = (0x800ED061, 1, 3), (0x800ED059, 1, 1), (0x800ED065, 1, 1)  # health, weapon and robe gauge are shown
SCREENS = (
    _pause('items', N_('Pause menu: items'), 0, ((20, CROSS), (28, DOWN))),
    _pause('events', N_('Pause menu: events'), 1),
    _pause('eventlist', N_('Pause menu: events'), 1, ((20, CROSS), (24, DOWN), (28, DOWN), (32, UP), (36, R2), (40, L2), (44, R1), (50, L1))),
    _pause('itemlist', N_('Pause menu: items'), 0, ((16, CROSS), (20, DOWN), (23, UP), (26, R2), (30, L2), (34, R1), (38, L1), (42, CROSS), (47, CROSS))),
    _pause('itemnote', N_('Pause menu: items'), 0, ((16, CROSS), (22, SQUARE), (40, SQUARE), (46, CIRCLE))),
    _pause('helplist', N_('Pause menu: help'), 3, ((20, CROSS), (24, DOWN), (28, DOWN), (32, UP), (36, CROSS))),
    _pause('status', N_('Pause menu: status'), 2),
    _pause('help', N_('Pause menu: help'), 3),
    _options('options', N_('Options'), 0),
    _options('message', N_('Options'), 1),
    _options('sound', N_('Options'), 2),
    _options('adjust', N_('Options'), 3),
    _options('controls', N_('Options'), 4),
    Screen('start', N_('Start menu'), frame=((0x8007EAE4, ()),), ticks=20),
    Screen('save', N_('Save point'), frame=((0x8007ED5C, (0,)),), ticks=20),
    Screen('continue', N_('Start menu'), frame=((0x8007EE74, (0,)),), ticks=20),
    Screen('quit', N_('Start menu'), frame=((0x8007EF60, (0,)),), ticks=20),
    Screen('loading', N_('Loading'), frame=((0x8007FD54, ()),)),
    Screen('warp', N_('Name of a place'), frame=((0x800737F8, (1,)),), ticks=20),
    Screen('savepoint', N_('Save point'), frame=((0x800738B0, ()),), ticks=20),
    Screen('hud', N_('Status display'), frame=((0x80025D98, ()),), world=HUD),
    Screen('hint', N_('Message on the screen'), start=((0x8007E038, (3, 1)),)),
    Screen('dialogue', N_('Dialogue'), start=((0x8007DEF8, (3, 0x80, 0)),), ticks=100),
    Screen('popup', N_('Message on the screen'), start=((0x8004EDDC, (1, 1)),), frame=((0x8004FE84, ()), (0x8004FD30, ())), ticks=100),
    Screen('level', N_('Level'), frame=((UPDATE_HUD, ()), (0x8004FE84, ())), world=HUD, level=True, ticks=40),
    Screen('walk', N_('Level: Tomba moves'), world=HUD, level=True, ticks=60,
           moves=((2, 28, tomba_moves.RIGHT), (30, 58, tomba_moves.LEFT))),
    Screen('jump', N_('Level: Tomba moves'), world=HUD, level=True, ticks=60,
           moves=((4, 14, tomba_moves.RIGHT | tomba_moves.JUMP), (30, 34, tomba_moves.ATTACK), (45, 50, tomba_moves.JUMP))),
    Screen('near', N_('Level: Tomba moves'), world=HUD, level=True, ticks=80,
           moves=((2, 26, tomba_moves.RIGHT), (28, 31, tomba_moves.ATTACK), (36, 60, tomba_moves.LEFT),
                  (44, 49, tomba_moves.LEFT | tomba_moves.JUMP), (62, 66, tomba_moves.JUMP), (72, 74, tomba_moves.ATTACK))),
    Screen('intro', N_('Story intro'), start=((START_CAMERA, ()), (INTRO_ROOM, (TERRAIN_STATE[0],))),
           frame=((INTRO_FRAME, ()),), idle=(0x8007B008, 0x80075A80), ticks=100, area=game_build.INTRO),
    Screen('finish', N_('Trolley race: menu'), frame=((0x80111484, ()),), keys=((10, DOWN), (20, DOWN)), ticks=30, area=3),
    Screen('retry', N_('Trolley race: menu'), frame=((0x80111688, ()),), keys=((10, DOWN),), ticks=30, area=3),
    Screen('berries', N_('Berry game: menu'), frame=((0x80110560, ()),), keys=((10, DOWN), (20, DOWN)), ticks=30, area=20),
    Screen('washing', N_('Kujara washing: menu'), frame=((0x8010A32C, ()),), keys=((10, DOWN), (20, DOWN)), ticks=30, area=5),
    Screen('event', N_('Message on the screen'), start=((0x80040AA4, (5, 0)),), level=True, ticks=100),
    Screen('cleared', N_('Message on the screen'), start=((0x80040AA4, (5, 1)),), level=True, ticks=100),
    Screen('health', N_('Message on the screen'), start=((0x80072114, (1,)),), level=True, ticks=50),
    Screen('lines', N_('Level change'), start=((0x8003FB84, ()),), frame=((0x8003EA88, ()),), ticks=40),
    Screen('strips', N_('Level change'), start=((0x8003FB94, ()),), frame=((0x8003EBE0, ()),), level=True, ticks=40),
    *(Screen(f'camera{mode}', N_('Camera mode {0}'), level=True, camera=mode, ticks=30)
      for mode in range(16)),
)
BY_KEY = {screen.key: screen for screen in SCREENS}


def find(key):
    """The Screen of a key, or None. near@12 is the screen near with Tomba at the place 12."""
    name, _at, place = key.partition('@')
    screen = BY_KEY.get(name)
    return replace(screen, key=key, beside=place) if screen and place else screen


def read(memory, ot, slots=SLOTS):
    """[(corners in pixels, uvs, colours, CLUT, blended, page word)] of an ordering table, in the order in which
    the GPU draws them. The clipping area of the packets is kept to."""
    out, clip, page = [], [0, 0, WIDTH - 1, HEIGHT - 1], FIRST_PAGE
    for head in reversed(struct.unpack(f'<{slots}I', memory.bytes(ot, slots * 4))):
        address, walked = head & 0xFFFFFF, 0
        while address and address != 0xFFFFFF and walked < 4096:
            walked += 1
            at = 0x80000000 | address
            try:
                tag = memory.read(at, 4)
                words = struct.unpack(f'<{tag >> 24}I', memory.bytes(at + 4, (tag >> 24) * 4))
            except EmuError:
                break
            page = _packet(words, page, clip, out)
            address = tag & 0xFFFFFF
    return out


def _packet(words, page, clip, out):
    """Adds the primitives of one packet to `out`; returns the page that the next ones use."""
    k, size = 0, len(words)
    while k < size:
        code, word = words[k] >> 24, words[k]
        if code == 0xE1:
            page = word & PAGE_BITS
        elif code == 0xE3:
            clip[0], clip[1] = word & 0x3FF, (word >> 10 & 0x3FF) & 0xFF
        elif code == 0xE4:
            clip[2], clip[3] = word & 0x3FF, (word >> 10 & 0x3FF) & 0xFF
        if code < 0x20 or code >= 0x80:
            if 0x80 <= code < 0xE0:
                break  # copies of the picture
            k += 1
            continue
        blended, k = bool(code & 2), k + 1
        plain = bool(code & 4) and bool(code & 1)  # the texture without a colour
        tint = lambda w: (1.0,) * 3 if plain else tuple((w >> s & 255) / (128 if code & 4 else 255) for s in (0, 8, 16))
        if code < 0x40:
            corners, uvs, colours, clut, own = [], [], [], sim.SOLID_CLUT, page
            for n in range(4 if code & 8 else 3):
                if code & 0x10 and n:
                    word, k = words[k] if k < size else 0, k + 1
                if k + bool(code & 4) >= size:
                    return page
                corners.append(sim._xy(words[k]))
                k += 1
                colours.append(tint(word))
                uvs.append((0, 0))
                if code & 4:
                    uvs[-1] = words[k] & 255, words[k] >> 8 & 255
                    clut = words[k] >> 16 if not n else clut
                    own = words[k] >> 16 & PAGE_BITS if n == 1 else own
                    k += 1
            if code & 4:
                page = own
            if (clut or not code & 4) and _seen(corners, clip):
                out.extend((*piece, clut, blended, own) for piece in _cut(corners, uvs, colours, clip))
        elif code < 0x60:
            points, colours = [], []
            while k < size and (len(points) < 2 or code & 8) and words[k] & 0xF000F000 != 0x50005000:
                if code & 0x10 and points:
                    word, k = words[k], k + 1
                if k >= size:
                    break
                points.append(sim._xy(words[k]))
                colours.append(tint(word))
                k += 1
            k += bool(code & 8)
            for (a, b), (c, d) in zip(zip(points, points[1:]), zip(colours, colours[1:])):
                out.append((_line(a, b), [(0, 0)] * 4, [c, d, c, d], sim.SOLID_CLUT, blended, page))
        else:
            if k + bool(code & 4) >= size:
                break
            (x, y), k = sim._xy(words[k]), k + 1
            u, v, clut = 0, 0, sim.SOLID_CLUT
            if code & 4:
                u, v, clut, k = words[k] & 255, words[k] >> 8 & 255, words[k] >> 16, k + 1
            wide = high = (0, 1, 8, 16)[code >> 3 & 3]
            if not wide:
                if k >= size:
                    break
                wide, high, k = words[k] & 0x3FF, words[k] >> 16 & 0x1FF, k + 1
            left, top = max(x, clip[0]), max(y, clip[1])
            right, bottom = min(x + wide, clip[2] + 1), min(y + high, clip[3] + 1)
            if clut and right > left and bottom > top:
                u0, u1, v0, v1 = u + left - x, u + right - x, v + top - y, v + bottom - y
                if not code & 4:
                    u0 = u1 = v0 = v1 = 0
                uvs = [(u0, v0), (u1, v0), (u0, v1), (u1, v1)]
                if code & 4:
                    uvs = showcase.inner_texels(uvs, right - left, bottom - top)
                out.append(([(left, top), (right, top), (left, bottom), (right, bottom)],
                            uvs, [tint(word)] * 4, clut, blended, page))
    return page


def _seen(corners, clip):
    xs, ys = zip(*corners)
    return max(xs) > clip[0] and min(xs) <= clip[2] and max(ys) > clip[1] and min(ys) <= clip[3] and (
        max(xs) - min(xs) < 1024 and max(ys) - min(ys) < 512)


def _cut(corners, uvs, colours, clip):
    """[(corners, uvs, colours)] of the part of a polygon that is inside the clipping area."""
    left, top, right, bottom = clip[0], clip[1], clip[2] + 1, clip[3] + 1
    xs, ys = zip(*corners)
    wide, high = max(xs) - min(xs), max(ys) - min(ys)
    if len(corners) == 4 and len({*xs}) == len({*ys}) == 2:
        uvs = showcase.inner_texels(uvs, wide, high)
    if min(xs) >= left and max(xs) <= right and min(ys) >= top and max(ys) <= bottom:
        return [(corners, uvs, colours)]
    out = []
    points = [(*corner, *uv, *colour) for corner, uv, colour in zip(corners, uvs, colours)]
    for triangle in ((0, 1, 2), (1, 3, 2)) if len(points) == 4 else ((0, 1, 2),):
        shape = [points[n] for n in triangle]
        for axis, edge, sign in ((0, left, 1), (0, right, -1), (1, top, 1), (1, bottom, -1)):
            shape, whole = [], shape
            for a, b in zip(whole, whole[1:] + whole[:1]):
                inside, after = (a[axis] - edge) * sign, (b[axis] - edge) * sign
                if inside >= 0:
                    shape.append(a)
                if inside * after < 0:
                    part = inside / (inside - after)
                    shape.append(tuple(p + (q - p) * part for p, q in zip(a, b)))
        for one, two in zip(shape[1:], shape[2:]):
            out.append(tuple([point[a:b] for point in (shape[0], one, two)] for a, b in ((0, 2), (2, 4), (4, 7))))
    return out


def _line(a, b):
    """A line of one pixel as a polygon."""
    (x0, y0), (x1, y1) = a, b
    dx, dy = (0, 1) if abs(x1 - x0) >= abs(y1 - y0) else (1, 0)
    return [(x0, y0), (x1, y1), (x0 + dx, y0 + dy), (x1 + dx, y1 + dy)]


def in_front(polygons):
    """The polygons of `read` in the axes of the preview, each one a little nearer than the one before."""
    out = []
    for n, (corners, *rest) in enumerate(polygons):
        points = [np.array(((x - WIDTH / 2) * UNIT, (HEIGHT / 2 - y) * UNIT, n * LAYER)) for x, y in corners]
        out.append((points, *rest))
    return out


class Player:
    """Runs a Screen in a stage whose level is set up."""

    def __init__(self, stage, screen):
        self.stage, self.screen, self.tick = stage, screen, 0
        world = self.world = stage.world
        self.table, self.packets = world._alloc(SLOTS * 4), world._alloc(PACKETS) & 0x7FFFFFFF
        # The game links packets by addresses without the top bit: the top byte is the length of the packet.
        self.worker = world._alloc(0x100)
        write, main = world.mem.write, game_build.current().main
        for address, value in ((sim.ORDERING_TABLE, self.table), (sim.PRIMITIVE_CURSOR, self.packets), (WORKER, self.worker)):
            write(address, 4, value)
        for offset, size, value in screen.worker:
            write(self.worker + offset, size, value)
        for address, value in GPU_SIZE:
            write(main(address), 2, value)
        world.cpu.hooks[main(ALLOCATE_WINDOW)] = self._new_window
        world.cpu.hooks[main(tomba_moves.ALLOCATE_ATTACK)] = self._new_attack
        self.moves = tomba_moves.Move('', screen.moves, screen.ticks)
        for routine in (*THREADS, *screen.idle):
            world.cpu.hooks[main(routine)] = lambda cpu: 0
        self.call(UPDATE_HUD, ())  # the menus use its pictures
        if screen.items:
            for item in ITEMS:
                self.call(ADD_ITEM, (item, 1))
            for n in range(0, EVENTS[1], 2):
                write(main(EVENTS[0]) + n, 1, 0xFF if n % 4 else 1)
            write(main(HINTS), 4, 0xFFFF)
        for address, size, value in screen.world:
            write(main(address), size, value)
        if screen.level:
            self._start_level()
        first = len(world.actors)
        for routine, arguments in screen.start:
            self.call(routine, arguments)
        for one in world.actors[first:]:
            one.handler = world.mem.read(one.address + sim.CALLBACK, 4)
        self.first = 0 if screen.level or screen.idle else first

    def _start_level(self):
        world = self.world
        control = world.cpu.gte.c
        control[24], control[25], control[29], control[30] = WIDTH // 2 << 16, HEIGHT // 2 << 16, 0x155, 0x100
        self.call(START_CAMERA, ())
        control[sim.GTE_H] = DISTANCE
        world.cpu.hooks.pop(sim.VISIBILITY, None)  # the simulator's own answer is that all can be seen
        if self.stage.area == TEMPLE:
            world._load_group(SimpleNamespace(r={4: TEMPLE_TERRAIN, 5: TERRAIN_SLOT}))
        at, size = TERRAIN_STATE
        at = game_build.current().main(at)
        world.mem.load(at, bytes(size))
        self.call(TERRAIN, ())
        world.mem.write(at, 1, 1)

    def _new_window(self, cpu):
        """A record for a text or a popup, which the simulator's lists of free records do not have."""
        cpu.r[4], cpu.r[5], cpu.r[6] = 0, cpu.r[4], 1
        address = self.world._new_record(cpu)
        self.world.mem.write(address, 1, 2)
        return address

    def _new_attack(self, cpu):
        cpu.r[4], cpu.r[5], cpu.r[6] = tomba_moves.ATTACK_POOL, 0, 2
        return self.world._new_record(cpu)

    def call(self, routine, arguments):
        build = game_build.current()
        at = build.address(routine, game_build.area_image(self.stage.area))
        self.world.cpu.call(at, arguments, budget=BUDGET, sp=sim.STACK)

    def step(self):
        """The polygons of one frame, as `read` gives them."""
        world, screen, memory = self.world, self.screen, self.world.mem
        memory.load(self.table, bytes(SLOTS * 4))
        memory.write(sim.PRIMITIVE_CURSOR, 4, self.packets)
        memory.write(PRESSED, 2, sum(keys for tick, keys in screen.keys if tick == self.tick))
        memory.write(sim.ANIMATION_FRAME, 2, self.tick)
        if screen.level:
            tomba_moves.press(world, self.moves, self.tick)
            world._run_player()
        for one in world.actors[self.first :]:
            if not one.dead and not one.player:
                one.handler = one.handler or memory.read(one.address + sim.CALLBACK, 4)
                world._run_free(one, BUDGET)
        if screen.level:
            self._place_level()
        elif screen.idle:
            self._link_actors()
        for routine, arguments in screen.frame:
            self.call(routine, arguments)
        if screen.level:
            self.call(DRAW_ALL, ())
        self.tick += 1
        return read(memory, self.table)

    def _place_level(self):
        """The camera, the terrain it sees, and the lists of actors to draw."""
        memory, main = self.world.mem, game_build.current().main
        if self.screen.camera is not None and self.tick:
            memory.write(main(CAMERA_MODE), 1, self.screen.camera)
        self.call(RUN_CAMERA, ())
        for n in range(3):
            memory.write(TOMBA_AT + 2 * n, 2, memory.read(sim.PLAYER + sim.POSITION + 2 + 4 * n, 2))
        self.call(BACKDROP, ())
        self.call(TERRAIN, ())
        self._link_actors()
        self.call(CONTACTS, ())

    def _link_actors(self):
        world, memory, main = self.world, self.world.mem, game_build.current().main
        chains = [[], [], []]
        for one in world.actors:
            if not one.dead and not one.player:
                chains[min(memory.read(one.address + LIST, 1), 2)].append(one.address)
        for head, chain in zip(LISTS, chains):
            memory.write(main(head), 4, chain[0] if chain else 0)
            for one, after in zip(chain, chain[1:] + [0]):
                memory.write(one + NEXT_ACTOR, 4, after)


def places(stage):
    """What `beside` can be in the level that is set up."""
    entrances = len(warps.spawns(stage.exe, stage.area))
    return [f'e{n}' for n in range(1, entrances)] + [str(n) for n in range(len(_kinds(stage.world)))]


def _kinds(world):
    """The first actor of each kind that has a place in the level."""
    first = {}
    for one in world.actors:
        if not one.dead and not one.player and one.handler and any(world._position(one.address)):
            first.setdefault(one.handler, one.address)
    return list(first.values())


def _stand(stage, place):
    world, kinds = stage.world, _kinds(stage.world)
    if place.startswith('e'):
        return tomba_moves.land(stage, stage.exe, int(place[1:]))
    if tomba_moves.land(stage, stage.exe) is None or not place:
        return world.by_address.get(sim.PLAYER) if not place else None
    if int(place) >= len(kinds):
        raise EmuError('the level has no such actor')
    x, y, z = world._position(kinds[int(place)])
    return tomba_moves.settle(world, (x - BESIDE, y - BESIDE, z))


def set_up(stage, screen):
    """The level with Tomba at its entrance, or only him."""
    stage.state = ()
    if screen.level or screen.area == game_build.INTRO:
        stage._run(next(iter(stage._starts())) if screen.level else list(stage._starts())[-1])
    if screen.level:
        before = stage.world.snapshot()
        if _stand(stage, screen.beside) is None and not screen.beside:
            stage.world.restore(before)
    if sim.PLAYER not in stage.world.by_address or not screen.level:
        if not screen.level and screen.area != game_build.INTRO:
            stage._run(lambda: None)
        stage.world.add_player()
        stage.world._run_player()
        stage.world._map_cache = None


@contextmanager
def _hooks(world):
    before = dict(world.cpu.hooks)
    control = list(world.cpu.gte.c)
    try:
        yield world.cpu.hooks
    finally:
        for address in set(world.cpu.hooks) - set(before):
            del world.cpu.hooks[address]
        world.cpu.hooks.update(before)
        world.cpu.gte.c[:] = control


def record(stage, screen, target=None, skip=False, ticks=None, seen=None, begins=None):
    """([polygons of each tick], [(tick, sound, pitch, volume)], [ticks at which `target` ran]). With `skip`,
    `target` returns at once. `seen` is called after each tick; the recording ends when it returns True. `begins`: the
    routine_run.InCase that `target` is put into."""
    world, frames, events, ran, player = stage.world, [], [], [], None
    now = lambda: player.tick if player else 0
    signed = lambda value: ((value + 128) & 255) - 128

    def sound(cpu):
        events.append((now(), cpu.r[4] & 255, signed(cpu.r[5]), signed(cpu.r[6])))
        return 0

    def reached(cpu):
        if begins:
            begins.enter(cpu, now())
        ran.append(now())
        return 0 if skip else held(cpu) if held else PASS

    with _hooks(world) as hooks:
        hooks[sim.PLAY_SOUND] = sound
        if target:
            held = hooks.get(target)
            hooks[target] = reached
        player = Player(stage, screen)
        for _tick in range(ticks or screen.ticks):
            frames.append(player.step())
            if seen and seen(frames[-1], events):
                break
    return frames, events, ran


def changes(stage, screen, target):
    """Whether the screen looks or sounds different when a routine does nothing."""
    set_up(stage, screen)
    before = stage.world.snapshot()
    frames, events, ran = record(stage, screen, target)
    if not ran or not any(frames):
        return False
    stage.world.restore(before)
    ticks, different = iter(frames), []

    def compare(polygons, _events):
        if pickle.dumps(polygons) != pickle.dumps(next(ticks)):
            different.append(True)
        return bool(different)

    try:
        _frames, other, _ran = record(stage, screen, target, True, seen=compare)
    except EmuError:
        return True  # the screen does not work without it
    return bool(different) or other != events


CORNERS = [(0, 0), (WIDTH, 0), (0, HEIGHT), (WIDTH, HEIGHT)]
BLACK = CORNERS, [(0, 0)] * 4, [(0.0, 0.0, 0.0)] * 4, sim.SOLID_CLUT, False, 0


class ScreenTake(showcase.Take):
    """A recorded screen, in the form of the other previews."""

    flat = True

    def __init__(self, frames, events):
        super().__init__(sounds.Action('', start=sounds.Start((0,))))
        self.draws, self.events = True, events
        for tick, polygons in enumerate(frames):
            if polygons:
                self.polys[tick] = mesh = drawn_model(in_front([BLACK, *polygons]), lambda point: point)
                self.centres[tick] = np.full((len(mesh['vertices']), 3), np.nan)
