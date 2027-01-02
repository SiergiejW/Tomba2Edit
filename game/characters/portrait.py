"""Models and animations of the characters listed in the Characters tab.

The game's own code sets the character up in its area, and the parts are read from the actor it
makes. This also works for a character put together from several model files.
"""

import copy
import struct
from dataclasses import replace
from types import SimpleNamespace

import numpy as np

from formats.animation.sequences import SequenceError, read_clip
from formats.level_geometry.mdat import exportMDAT
from formats.models.smst_parser import SMSTGroup, parse_smst
from game.builds import game_build
from game.characters import dialogues, new_npc, stats
from game.events import event_preview
from game.objects import placement
from game.simulation import actor_assembly, actor_models, actor_sim
from gui.i18n import N_
from gui.i18n import tr as _tr
from gui.level.scene.axes import VIEW_AXES, view_position
from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.level.scene.files import area_files, room_entries
from psx.cpu import PASS
from psx.mips import Image

MAX_TICKS = 240
ZIPPO = 0x80071A3C
REST_CLIP = 0x7B  # in an actor: the animation it goes back to
SILENT = 60  # ticks a line without a voice is up, at least
MINER = 0x8011E0C0  # picks the miner by slot
RANCH_KUJARA = 0x80137748  # leans on a slope
CAMERA_MODE, CAMERA_STEP = 0x800E806C, 0x800E806E
CAMERA_ARRIVED, CAMERA_TICKS = 3, 20
TOMBA_TURN, TOMBA_READY, TURNING, TURN_TICKS = 0x800E7E85, 0x800BF80E, 0x1E, 16  # his state, and that he has turned
CONVERSE, CONVERSED, TALK_TICKS = 0x80070724, 0x800BF843, 40  # f_ConfigureScriptActorConversation; 1: it is over
ACT_BUDGET = 400000
SETTLE = 12  # frames until an actor has built its model

# US retail update routines; the bosses are in dialogues.ACTORS
ENEMIES = {
    'Flying Spiker': (0x801383F0,),
    'Crab': (0x801356F8,),
    'Rock Crab': (0x8012E194,),
    'Koma Pig · Town': (0x80145230,),
    'Koma Pig · Mine': (0x80119778,),
    'Koma Pig · Ranch': (0x80124394,),
    'Koma Pig · Forest': (0x80130F1C,),
    'Koma Pig · Water Temple': (0x801327A8,),
    'Kujara · Summit': (0x80125BA4,),
    'Ghost Guard': (0x8013275C,),
    'Ghost': (0x8012EF54,),
    'Banshee': (0x80134564,),
    'Capper': (0x801222FC,),
    'Toradako': (0x8011A95C,),
    'Armadillo': (0x80133A88,),
    'Kokka Bird · Red / Blue': (0x80131F6C, 0x8012CBD4),
    'Blue Sea Anemone': (0x801280AC,),
    'Pink Sea Anemone': (0x8011C4D0,),
    'Flying Paon': (0x80126BD8,),
    'Giant Ice Pig': (0x801337DC,),
}
# (area, routine, slot) of characters that share a routine or are missing from dialogues.ACTORS
OTHERS = {
    'Zippo': ((0, ZIPPO, None),),
    'Parrot': ((7, 0x80118EDC, None),),
    **{f'Tiny Mouse · Village {n}': ((20, 0x80114994, None),) for n in (1, 2, 3, 4, 6)},
    'Trolley operator': ((2, 0x8011E47C, None),),
    'Miner · Mine entrance': ((1, MINER, 0),),
    'Miner · Chains': ((1, MINER, 0x6A),),
    'Rare lifeform collector': ((5, 0x80115198, None),),
    'Thirsty Traveller': ((1, 0x80120308, None),),
    'Starving Traveller': ((8, 0x8012CA40, None),),
    'Traveller · Rucksack': ((8, 0x8012CA40, None),),
    'Mermaid': ((8, 0x80130070, 1),),
    'Mermaid · Shy': ((8, 0x80130070, 0),),
    'Hidden villager': ((1, 0x8011AB80, None),),
    'Circus villager · Bridge': ((7, 0x80120A00, None),),
    'Circus villager · Training': ((7, 0x80120D64, None),),
    **{
        name: ((6, 0x8013AA14, slot),)
        for slot, name in enumerate(
            (
                'Forest guide',
                'Donglin villager · House',
                'Fruit seller',
                'Donglin villager · Laughter',
                'Donglin villager · Ghosts',
                'Firefly researcher',
            )
        )
    },
}

# Several characters, or versions of one, under one name: (name, area, routine, slot[, part model or state])
GROUPS = {
    dialogues.PASSERS_BY: (
        ('Miner 1', 2, 0x8011D4E8, 0x00),
        ('Miner 2', 2, 0x8011D4E8, 0x61),
        ('Miner 3', 2, 0x8011D4E8, 0x44),
    ),
    'Party guests': (
        ('Charles', 21, 0x8010DB68, None),
        ('Zippo', 21, 0x8010D8F0, None),
        ('Gran', 21, 0x8010FA48, None),
        ('Ark', 21, 0x8010FC58, None),
        ('Miner', 21, 0x8010FDB4, None),
        ('Koma', 21, 0x8010FF10, None),
        ('Ima', 21, 0x80110094, None),
        ('Rioma', 21, 0x80110218, None),
        ('Pham', 21, 0x8011039C, None),
    ),
    'Kujara · Summit': (
        (N_('In the level'), 4, RANCH_KUJARA, None),
        (N_('Unwashed'), 5, 0x80125BA4, None),
        (N_('Washed'), 5, 0x8011F7A4, None),
        (N_('Sheared'), 5, 0x8011DDC0, 4),
    ),
    'Capper': (
        (N_('Burning'), 1, 0x801222FC, None),
        (N_('Put out'), 1, 0x801222FC, None, 0x2D),
        (N_('On a pipe'), 1, 0x8011B91C, None),
        (N_('On a pipe, flattened'), 1, 0x8011B91C, None, 0x12),
        (N_('On a pipe, flattened, put out'), 1, 0x8011B91C, None, 0x2B),
    ),
    'Oily Traveller': (
        (N_('Oily'), 5, 0x80115E04, None),
        (N_('Clean'), 5, 0x80115E04, None, ((0x800BF911, 0xFF),)),
    ),
    'Pham’s daughters': (
        ('Koma', 5, 0x801171BC, None),
        ('Ima', 5, 0x801174AC, None),
        ('Rioma', 5, 0x80117984, None),
    ),
}
# (name, area, US routine, slot) of the actors in front of the pictures of a ghost. They have no model:
# the picture is a part of the level.
STICKERS = (
    ('Donglin Forest 1', 6, 0x80122038, 0),
    ('Donglin Forest 2', 6, 0x80122038, 1),
    ('Donglin Forest 3', 6, 0x80122038, 2),
    ('Kujara Ranch', 4, 0x8011EBD8, 0),
    ('Circus Village', 7, 0x8011B3B8, 0),
)
STICKER_REACH = 300  # from the actor to the middle of a face of its picture
# {name: number in its group of the version whose code runs its actions}, if not the first
ACTING = {'Kujara · Summit': 1}
# {(area, routine): routine that creates it}, for an actor that needs data from there
SPAWNERS = {(2, 0x8011D4E8): 0x8011D788}
# {(area, routine): ((address, value), ...)}: the state of the game the actor needs
STATE = {
    (2, 0x8011D4E8): ((0x800BF9F9, 3),),  # progress of the town: enough for all three miners
    (7, 0x80129900): ((0x800BF8D9, 0xFF), (0x800BF8DC, 0xFF)),  # after "A Pig Tribe Clown Statue"
    (5, 0x8011DDC0): ((actor_sim.INSIDE, 1), (0x800BF8CD, 0xFF)),  # after "Static Explosion"
}
VERSION_FILE, SET_PART_MODEL = 12, 0x80051B04
TINT_MODE = 2  # in this render mode a colour is added to the model

# {(area, routine): model file of its room}, for rooms that load it only at some point of the story.
# It is an index into the resources at the end of the area's IDX chunk, loaded into file slot 15.
ROOM_FILES = {
    (1, 0x8011A27C): 22,
    (1, 0x8011AB80): 24,
    (1, 0x80120308): 26,
    (5, 0x80113D24): 22,
    (5, 0x80115198): 28,
    (5, 0x80115E04): 26,
    (5, 0x8011A260): 30,
    (5, 0x801204E8): 32,
    (8, 0x8013C8A8): 28,
}
ROOM_SLOT = 15

# {name: (((offset in the actor, value), ...), ticks to run first)}, for an enemy placed as a variant
# that only sits there, and for one placed above the ground
PREPARE = {
    'Koma Pig · Town': (((3, 0),), 60),
    'Rock Crab': (((3, 0),), 0),
    # Its full size: its introduction, which sets it up, starts from a sixteenth of it.
    'Ghost Guard': (tuple((0xB8 + n, value) for n, value in enumerate((0, 0x10) * 3)), 0),
}
JUMP = 300  # more in one tick is not movement: the code moved the actor to its path
FAR = 1700  # end of a recording, so that the character stays large enough to see


class NoModel(ValueError):
    """The character's code did not build a model that can be shown."""


def battle(name, area):
    """The routine a boss fights with. A boss is set up with that of its introduction."""
    if name not in stats.BOSSES:
        return None
    return game_build.current().address(places(name)[0][1], game_build.area_image(area))


def members(name):
    """Names of the characters in a group, or []."""
    return [member[0] for member in (STICKERS if name == dialogues.STICKER else GROUPS.get(name, ()))]


def places(name, member=0):
    """[(area, US routine, slot or None)] where the character can be read."""
    if name == dialogues.STICKER:
        return [STICKERS[member][1:]]
    if name in GROUPS:
        return [GROUPS[name][member][1:4]]
    if name in ENEMIES:
        return [(stats.VOLUMES[name].area, handler, None) for handler in ENEMIES[name]]
    found = [
        (area, handler, None)
        for area, actors in dialogues.ACTORS.items()
        for handler in actors.get(name, ())
    ]
    return list(OTHERS.get(name, ())) + found


class Waits:
    """Ends what the code of an actor waits for, and what a preview does not run: the camera on its way to a
    place, a conversation, and Tomba turning to somebody."""

    def __init__(self, world, shown):
        """`shown`: the address of the actor that runs. Tomba turns by himself."""
        self.world, self.hooks, self.shown = world, world.cpu.hooks, shown
        self.reset()
        self.converse, self.open = game_build.current().main(CONVERSE), False

    def reset(self):
        self.sent = self.talked = self.turned = 0  # ticks since each began, 0: it is not on

    def begin(self):
        self.held, self.open = self.hooks.get(self.converse), True
        self.hooks[self.converse] = self._talk
        return self

    __enter__ = begin

    def _talk(self, cpu):
        self.talked = 1
        return self.held(cpu) if self.held else PASS

    def step(self):
        memory, main = self.world.mem, game_build.current().main
        if not memory.read(main(CAMERA_MODE), 1) & 0x3F:
            self.sent = 0
        elif self.sent == CAMERA_TICKS:
            memory.write(main(CAMERA_STEP), 1, CAMERA_ARRIVED)
        else:
            self.sent += 1
        if self.talked > TALK_TICKS:
            memory.write(main(CONVERSED), 1, 1)
            self.talked = 0
        elif self.talked:
            self.talked += 1
        state, ready = main(TOMBA_TURN), main(TOMBA_READY)
        if memory.read(state, 1) != TURNING or self.shown == actor_sim.PLAYER:
            return
        if not memory.read(state + 1, 1):  # sent now
            memory.write(state + 1, 1, 1)
            memory.write(ready, 1, 0)
            self.turned = 0
        self.turned += 1
        if self.turned == TURN_TICKS:
            memory.write(ready, 1, 1)

    def end(self, *_):
        if not self.open:
            return
        self.open = False
        if self.held:
            self.hooks[self.converse] = self.held
        else:
            del self.hooks[self.converse]

    __exit__ = end


class Stage:
    """One area in which characters are set up. Keep it for the next character of the same area."""

    def __init__(self, exe, overlay, dat, idx, area, purified=False):
        self.area, self.purified = area, purified
        self.idx = str(idx)
        with open(overlay, 'rb') as file:
            self.overlay = file.read()
        with open(exe, 'rb') as file:
            self.exe = file.read()
        self.chunk = chunk = area + 4 + (PURIFIED_OFFSET if purified else 0)
        self.world = world = actor_sim.World(
            str(exe), str(overlay), str(dat), str(idx), chunk, max(area, 0), purified=purified
        )
        world.static_edit = True
        world.start_workers()
        self.spawner = actor_sim.find_scene_spawner(self.overlay)
        try:
            self.records = placement.load_placements(str(overlay), str(exe), area)
        except (OSError, ValueError):
            self.records = []
        self.empty = world.snapshot()
        self.registers = [(each, list(each)) for each in (world.cpu.r, world.cpu.gte.c, world.cpu.gte.d)]
        self.parsed = {}
        self.tables = {}  # {routine: its table of animations, when only its code names it}
        self.seen = {}  # {state: {routine: [start that made it]}}
        self.state = ()  # ((address, value), ...) set before the actors are made

    def _clear_registers(self):
        """What the last run left in them would change the next one: some routines read a register before they
        set it."""
        for registers, values in self.registers:
            registers[:] = values

    def _starts(self):
        """The ways the game fills the area: its placement table and each of its scenes."""
        world = self.world
        yield self._place_all
        if not self.records and not self.spawner:  # the intro, and the trolley race, which Tomba's own code sets up
            controller = actor_sim.find_scene_controller(self.overlay)
            yield world.add_player if controller is None else lambda: world.run_controller(controller)
        if self.spawner:
            world.restore(self.empty)
            for scene in [s for s in range(actor_sim.MAX_SCENES) if world._scene_listed(self.spawner, s)]:
                yield lambda s=scene: world.enter_scene(self.spawner, self.area, s)

    def _place_all(self):
        for record in self.records:
            if self.world.spawns(record):
                self.world.place(record, actor_assembly.degrees_to_units)

    def _bare(self, handler, slot, room_file=None):
        """An empty actor with this routine, for one that only an event makes."""
        world = self.world
        address = world._bare_world(self.empty)
        self._clear_registers()
        if room_file is not None:
            world._load_group(SimpleNamespace(r={4: room_file, 5: ROOM_SLOT}))
        self._set_state()
        world.mem.write(address + actor_sim.CALLBACK, 4, handler)
        world.mem.write(address + actor_sim.SLOT, 1, slot or 0)
        actor = actor_sim.Actor(address, handler)
        world.actors.append(actor)
        world.by_address[address] = actor

    def prepared(self, handler):
        """The actor with this routine, if it needs a model file of its room or a state of the game that is
        listed here. None for any other."""
        us = game_build.current().us(handler, game_build.area_image(self.area)) if handler else None
        listed = any((self.area, us) in table for table in (ROOM_FILES, STATE, SPAWNERS))
        return self.find(us, bare=True) if listed else None

    def _run(self, start):
        """Every actor `start` makes that has a model: [(routine it began with, actor)]."""
        world = self.world
        world.restore(self.empty)
        self._clear_registers()
        world.pool_used.clear()
        self._set_state()
        start()
        world.run(SETTLE, workers=False)
        world._map_cache = None
        models, _banks = world._maps()
        out = []
        for actor in world.actors:
            if not actor.dead and world._parts(actor, models):
                out.append(({actor.handler, *(actor.born or ())[:1]}, actor))
        return out

    def _set_state(self):
        for at, value in self.state:
            self.world.mem.write(game_build.current().address(at), 1, value)

    def _made(self, start, handler, slot):
        for handlers, actor in self._run(start):
            number = self.world.mem.read(actor.address + actor_sim.SLOT, 1) & 0x7F
            if handler in handlers and slot in (None, number):
                return actor
        return None

    def find(self, us_handler, slot=None, bare=False, state=()):
        """The character's actor, ready to be posed, or None. `bare` also tries the routine alone."""
        handler = game_build.current().address(us_handler, game_build.area_image(self.area))
        if not handler:
            return None
        self.state = state
        starts = [
            lambda r=record: self.world.place(r, actor_assembly.degrees_to_units)
            for record in self.records
            if record.handler == handler
        ]
        actor = next(filter(None, (self._made(s, handler, slot) for s in starts[:4])), None)
        if actor is None:
            if state not in self.seen:
                seen = self.seen[state] = {}
                for start in self._starts():
                    for handlers, _actor in self._run(start):
                        for each in handlers:
                            seen.setdefault(each, []).append(start)
            made = (self._made(s, handler, slot) for s in dict.fromkeys(self.seen[state].get(handler, ())))
            actor = next(filter(None, made), None)
        if actor is None and bare:
            key = self.area, us_handler
            spawner = SPAWNERS.get(key)
            made_by = game_build.current().address(spawner, game_build.area_image(self.area)) if spawner else handler
            self.state = (*STATE.get(key, ()), *state)
            start = lambda: self._bare(made_by, 0 if spawner else slot, ROOM_FILES.get(key))
            actor = self._made(start, handler, slot if spawner else None)
        if actor is not None and us_handler == ZIPPO:
            # He is small until he comes out of Tomba's pocket.
            for n in range(3):
                self.world.mem.write(actor.address + 0xB8 + 2 * n, 2, 0xC00)
        if actor is not None and us_handler == RANCH_KUJARA:
            for axis in (0, 2):  # stand it upright
                self.world.mem.write(actor.address + actor_sim.TURN + 2 * axis, 2, 0)
        return actor

    def swap_part(self, actor, model):
        """Give the first part another model of VERSION_FILE, as the game does for a Capper."""
        world = self.world
        part = world.mem.read(actor.address + actor_sim.PARTS, 4)
        routine = game_build.current().address(SET_PART_MODEL)
        world.cpu.call(routine, (part, VERSION_FILE, model), budget=100000, sp=actor_sim.STACK)

    def clips(self, actor):
        """[(number, ticks)] of the actor's animations."""
        world = self.world
        table = self._table(actor)
        if not table:
            return []
        ram, found = bytes(world.mem.ram), []
        for number in range(256):
            clip = self._clip(ram, table, number)
            if clip is None:
                break
            found.append((number, clip.duration))
        return found

    def _table(self, actor):
        """Its table of animations, or 0. Some characters keep other things at +0x7C, such as the place
        they return to, so a table found in the code is not written there."""
        table = self.world.mem.read(actor.address + 0x7C, 4)
        if actor_sim._in_ram(table):
            return table
        if actor.handler not in self.tables:
            self.tables[actor.handler] = self._literal_table(actor)
        return self.tables[actor.handler]

    def _clip(self, ram, table, number):
        pointer = self.world.mem.read(table + number * 4, 4)
        if not actor_sim._in_ram(pointer):
            return None
        try:
            return read_clip(ram, actor_sim.RAM_BASE, pointer, actor_sim._ANY_POSE)
        except (SequenceError, struct.error, IndexError):
            return None

    def _literal_table(self, actor):
        """The table a character gets when a conversation starts, if its code names only one."""
        ram, base = self.world.mem.ram, 0x80000000
        images = (
            Image(bytes(ram[0x10000 : actor_sim.OVERLAY_BASE - base]), 0x80010000),
            Image(bytes(ram[actor_sim.OVERLAY_BASE - base : actor_sim.AREA_BASE - base]), actor_sim.OVERLAY_BASE),
        )
        found = {}
        new_npc._scan(images, actor.handler, actor_models.DEPTH, set(), found)
        tables = list(dict.fromkeys(found.get('tables', ())))
        return tables[0] if len(tables) == 1 else 0

    def playing(self, actor, wanted=None):
        """(address of the ANMP in TOMBA2.DAT, clip number, address of a step in it) of the
        animation the actor plays now, or of clip `wanted`. Each is None if it is not known."""
        read = self.world.mem.read
        anmp = self.dat_address(read(actor.address + actor_sim.BANK, 4))
        step = read(actor.address + actor_sim.ANIM_STEP, 4) & 0xFFFFFF | 0x80000000
        table = self._table(actor)
        if table:
            ram = bytes(self.world.mem.ram)
            for number in range(256):
                clip = self._clip(ram, table, number)
                if clip is None:
                    break
                if number == wanted or wanted is None and any(each.address == step for each in clip.steps):
                    return anmp, number, clip.steps[0].address
        return anmp, None, step if actor_sim._in_ram(step) else None

    def dat_address(self, address):
        """The place in TOMBA2.DAT of a file loaded at this RAM address, or None."""
        world = self.world
        for slot, (start, _size) in world.files.items():
            if start != address:
                continue
            if slot in world.trail_slots:
                return world.trail[world.trail_slots[slot]]
            for chunk in (self.chunk, 2, 1, 0):
                base, files = area_files(self.idx, chunk)
                for _index, file_id, offset, _size in files:
                    if file_id == slot:
                        return base + offset
        return None

    def frames(self, actor, number=None):
        """([parts of each tick], tick the animation loops from or None). Without a number, the pose
        the actor stands in."""
        world = self.world
        models, _banks = world._maps()
        still = [world._parts(actor, models)]
        transform = world._transform_of(actor.handler)
        table = self._table(actor)
        if number is None or transform is None or not table:
            return still, None
        clip = self._clip(bytes(world.mem.ram), table, number)
        if clip is None:
            return still, None
        before = world.snapshot()
        try:
            call = lambda routine, *more: world.cpu.call(
                routine, (actor.address, *more), budget=200000, sp=actor_sim.STACK
            )
            world.mem.write(actor.address + 0x7C, 4, table)
            call(event_preview.START_ANIMATION, number, 0)
            out = []
            for _tick in range(min(max(1, clip.duration), MAX_TICKS)):
                call(transform)
                out.append(world._parts(actor, models))
                call(actor_sim.ADVANCE_SKELETAL)
        finally:
            world.restore(before)
        loop = clip.starts[clip.loop_start] if clip.loop_start is not None and clip.duration <= MAX_TICKS else None
        return out, loop

    def speak(self, actor, acting, ticks):
        """The same as frames(), for a line that is up for `ticks`: the animations of a dialogues.Acting,
        joined as f_RunScriptedPresentationAnimationCommand joins them. It ends in the rest animation,
        which loops."""
        world, at = self.world, actor.address
        models, _banks = world._maps()
        transform = world._transform_of(actor.handler)
        table = acting.table if acting.table and actor_sim._in_ram(acting.table) else self._table(actor)
        still = [world._parts(actor, models)] * max(ticks, SILENT)
        if transform is None or not table:
            return still, None
        ram = bytes(world.mem.ram)
        clips = {}

        def clip_of(number):
            if number not in clips:
                clips[number] = self._clip(ram, table, number)
            return clips[number]

        rest = world.mem.read(at + REST_CLIP, 1)
        rest = next((n for n in (rest, 0) if clip_of(n)), None)
        named = lambda number: rest if number is None or not clip_of(number) else number
        clip, before = named(acting.clip), named(acting.before)
        if clip is None:
            return still, None
        world_before = world.snapshot()
        try:
            call = lambda routine, *more: world.cpu.call(routine, (at, *more), budget=200000, sp=actor_sim.STACK)
            start = lambda number, ease: call(event_preview.START_ANIMATION, number, ease)
            world.mem.write(at + 0x7C, 4, table)
            out = []

            def run(count, seen=True):
                for _tick in range(count):
                    call(transform)
                    if seen:
                        out.append(world._parts(actor, models))
                    call(actor_sim.ADVANCE_SKELETAL)

            ease = 0
            if before is not None and before != clip:
                start(before, 0)
                run(min(clip_of(before).duration, MAX_TICKS), seen=False)
                ease = acting.ease
            start(clip, ease)
            whole = min(clip_of(clip).duration, MAX_TICKS) + ease
            ticks = max(ticks, SILENT if clip == rest else whole)
            if acting.once and rest is not None and clip != rest and whole < ticks:
                run(whole)
                start(rest, acting.ease)
                clip = rest
            run(ticks - len(out))
            if rest is None:
                return out, len(out) - 1
            ease = 0 if clip == rest and clip_of(rest).loop_start is None else acting.ease
            if clip != rest or ease:
                start(rest, ease)
            first, idle = len(out) + ease, clip_of(rest)
            run(ease + min(max(1, idle.duration), MAX_TICKS))
            looped = idle.loop_start is not None and idle.duration <= MAX_TICKS
            return out, first + idle.starts[idle.loop_start] if looped else len(out) - 1
        finally:
            world.restore(world_before)

    def act(self, actor, start, prepare=((), 0), recording=None, handler=None, still=False):
        """The parts at each tick of an action (`sounds.Start`), run by the character's own code, or by
        the routine `handler`. `still` allows an actor without parts."""
        world, at = self.world, actor.address
        read, write = world.mem.read, world.mem.write
        before, waits = world.snapshot(), Waits(world, at)
        try:
            actor = world.by_address[at]
            if handler:
                actor.handler = handler
                write(at + actor_sim.CALLBACK, 4, handler)
            if recording is not None:
                recording.stands(self, actor)
            changes, ticks = prepare
            for offset, value in changes:
                write(at + offset, 1, value)
            for _tick in range(ticks):
                self._put_tomba(at, 5000, 0)
                world._run_free(actor, ACT_BUDGET)
            for n, value in enumerate((*start.state, 0, 0)[:4]):
                write(at + 4 + n, 1, value)
            height = actor_sim.POSITION + 6
            write(at + height, 2, read(at + height, 2) - start.raised & 0xFFFF)
            for offset, value in start.set:
                write(at + offset, 1, value)
            for address, size, value in start.world:
                write(game_build.current().main(address), size, value)
            stays = {tuple(start.state[:2]), *start.through}
            models, _banks = world._maps()
            first = last = world._position(at)
            shift, out = np.zeros(3), []
            self._put_tomba(at, start.ahead, start.above)
            if recording is not None:
                recording.begin(self, actor, models, out)
            waits.begin()
            for _tick in range(start.ticks):
                write(actor_sim.ANIMATION_FRAME, 2, _tick)  # some code acts on every 8th frame, for example
                if recording is not None:
                    recording.before()
                waits.step()
                world._run_free(actor, ACT_BUDGET)
                state = tuple(read(at + 4 + n, 1) for n in range(2))
                gone = actor.dead or state in start.unseen
                if actor.dead or _tick and state not in stays:
                    break
                here = world._position(at)
                if np.linalg.norm(here - last) > JUMP:
                    shift = shift + last - here
                last = here
                if start.lands and (here + shift)[1] > first[1]:
                    break
                if np.linalg.norm(here + shift - first) > FAR:
                    break
                out.append([] if gone else [
                    replace(part, position=part.position + shift) for part in world._parts(actor, models)
                ])
                if recording is not None:
                    recording.capture(shift, out)
            if recording is not None:
                recording.failed = actor.failed
                recording.finish(gone, shift, out)
        finally:
            if recording is not None:
                recording.restore()
            waits.end()
            world.restore(before)
        if not any(out) and not still:
            raise NoModel(_tr('This action could not be shown.'))
        return out

    def _put_tomba(self, at, ahead, above):
        """Tomba in front of the actor and in the same part of the level."""
        if at == actor_sim.PLAYER:
            return
        read, write = self.world.mem.read, self.world.mem.write
        yaw = (read(at + actor_sim.TURN + 2, 2) & 4095) * np.pi / 2048
        spot = self.world._position(at) + (np.cos(yaw) * ahead, 0, -np.sin(yaw) * ahead)
        spot[1] -= above
        zone = read(at + actor_sim.ZONE_FIELD, 1) & 127
        write(actor_sim.ZONE, 1, zone)
        write(actor_sim.PLAYER + actor_sim.ZONE_FIELD, 1, zone)
        for n, value in enumerate(spot):
            write(actor_sim.PLAYER + 0x2E + 4 * n, 2, int(value) & 0xFFFF)
            write(event_preview.TOMBA_SCRATCH + 2 * n, 2, int(value) & 0xFFFF)

    def model(self, actor, frames, empty=False):
        """(model for SMSTViewer, [transforms of each frame], pivots, [parts hidden in each frame],
        [{part: its colour} of each frame]). The character stands at the origin and faces the camera.
        A part that fades is in the model twice: solid, and see-through for the frames with a colour. `empty` allows
        an actor without parts, which is drawn by its effects alone."""
        solid = lambda p: (p.address, p.source, False)
        drawn = lambda p: (p.address, p.source, p.fade is not None)
        order = list(dict.fromkeys(solid(p) for parts in frames for p in parts))
        order += dict.fromkeys(drawn(p) for parts in frames for p in parts if p.fade is not None)
        blends = {drawn(p): p.blend for parts in frames for p in parts}
        groups, out = [], dict(vertices=[], vertex_colors=[], texture_coords=[], faces=[], texture_info=[],
                               face_flags=[], face_levels=[], tri_count=0, quad_count=0, groups=[])
        for key in order:
            groups.append(self._append(out, key[1], blends.get(key)))
        self._tint(actor, out)
        for group in groups:
            if order[group.index][2]:
                first = group.first_vertex
                out['vertex_colors'][first : first + group.vertex_count] = [[1.0] * 3] * group.vertex_count
        if not out['faces'] and not empty:
            raise NoModel(_tr('No model could be read for this character.'))
        poses, hidden, fades = [], [], []
        nothing = np.eye(3), np.zeros(3)
        origin = self.world._position(actor.address)
        yaw = self.world.mem.read(actor.address + actor_sim.TURN + 2, 2) & 4095
        turn = VIEW_AXES @ actor_assembly.rot_y(-yaw)
        for parts in frames:
            at = {drawn(p): p for p in parts}
            poses.append([
                (turn @ at[key].matrix @ VIEW_AXES, turn @ (at[key].position - origin))
                if key in at else nothing
                for key in order
            ])
            hidden.append({n for n, key in enumerate(order) if key not in at})
            fades.append({n: at[key].fade for n, key in enumerate(order) if key[2] and key in at})
        return out, poses, np.zeros((len(order), 3)), hidden, fades

    def _tint(self, actor, out):
        read, at = self.world.mem.read, actor.address
        if read(at + actor_sim.RENDER_MODE, 1) & actor_sim.RENDER_MODE_MASK != TINT_MODE:
            return
        # Under 0x81 the game darkens by the distance from 0x7F.
        added = [read(at + actor_sim.TINT + n, 1) for n in range(3)]
        added = [(value - 0x7F if value <= 0x80 else value) / 0x80 for value in added]
        out['vertex_colors'] = [
            [f'{min(2.0, max(0.0, float(c) + more)):.6f}' for c, more in zip(color, added)]
            for color in out['vertex_colors']
        ]

    def _append(self, out, source, blend):
        file_id, number = source
        if file_id not in self.parsed:
            slots = {actor_sim.TRAIL_ID + trail: slot for slot, trail in self.world.trail_slots.items()}
            address, size = self.world.files[slots.get(file_id, file_id)]
            self.parsed[file_id] = parse_smst(bytes(self.world.mem.bytes(address, size)))
        model = self.parsed[file_id]
        group = copy.copy(model['groups'][number])
        first, face = group.first_vertex, group.first_face
        shift = len(out['vertices']) - first
        for name in ('vertices', 'vertex_colors', 'texture_coords'):
            out[name].extend(model[name][first : first + group.vertex_count])
        at = len(out['faces'])
        for n in range(face, face + group.face_count):
            out['faces'].append([v + shift for v in model['faces'][n]])
            page, clut, semi, mode = model['texture_info'][n]
            out['texture_info'].append((page, clut, semi if blend is None else blend, mode))
            for name, empty in (('face_flags', 0), ('face_levels', 0.0)):
                values = model.get(name) or ()
                out[name].append(values[n] if n < len(values) else empty)
        group.index, group.first_vertex, group.first_face = len(out['groups']), first + shift, at
        out['groups'].append(group)
        out['tri_count'] += group.tris
        out['quad_count'] += group.quads
        return group


def sticker(files, area, member):
    """(model, chunk) of a picture of a ghost: the faces of the level at its actor that share the texture
    of the nearest one. It faces the camera."""
    exe, overlay, dat, idx = map(str, files)
    _name, _area, routine, slot = STICKERS[member]
    handler = game_build.current().address(routine, game_build.area_image(area))
    record = next(
        (r for r in placement.load_placements(overlay, exe, area) if r.handler == handler and r.slot == slot), None
    )
    if record is None:
        raise NoModel(_tr('No model could be read for this character.'))
    chunk, at = area + 4, np.array(view_position(record))
    near = []
    for address, _size, _where in room_entries(idx, dat, chunk):
        level = exportMDAT(address, dat)
        vertices = np.array(level['vertices'], dtype=float).reshape(-1, 3)
        for face in level['polygons']:
            first = face['first_vertex']
            corners = vertices[first : first + face['vertex_count']]
            away = np.linalg.norm(corners.mean(axis=0) - at)
            if away < STICKER_REACH:
                near.append((away, face, corners, level))
    if not near:
        raise NoModel(_tr('No model could be read for this character.'))
    near.sort(key=lambda row: row[0])
    look = lambda face: (face['page'], face['clut'])
    near = [row for row in near if look(row[1]) == look(near[0][1])]
    points = np.concatenate([corners for _away, _face, corners, _level in near])
    corners = near[0][2]
    across = np.cross(corners[2] - corners[0], corners[1] - corners[0])  # out of the side that is drawn
    heading = np.arctan2(across[0], across[2])  # turned about the upright axis, as the walls stand
    cos, sin = np.cos(heading), np.sin(heading)
    turn = np.array([[cos, 0, -sin], [0, 1, 0], [sin, 0, cos]])
    middle = (points.min(axis=0) + points.max(axis=0)) / 2
    out = dict(vertices=[], vertex_colors=[], texture_coords=[], faces=[], texture_info=[],
               face_flags=[], face_levels=[], tri_count=0, quad_count=0, groups=[])
    for _away, face, corners, level in near:
        first, count = face['first_vertex'], face['vertex_count']
        shift = len(out['vertices']) - first
        out['vertices'].extend(((corners - middle) @ turn.T).tolist())
        for name in ('vertex_colors', 'texture_coords'):
            out[name].extend(level[name][first : first + count])
        for n in range(face['first_face'], face['first_face'] + face['face_count']):
            out['faces'].append([v + shift for v in level['faces'][n]])
            out['texture_info'].append(level['texture_info'][n])
            out['face_flags'].append(0)
            out['face_levels'].append(0.0)
        out['tri_count' if count == 3 else 'quad_count'] += 1
    out['groups'].append(SMSTGroup(
        0, 0, out['tri_count'], out['quad_count'], 0,
        vertex_count=len(out['vertices']), face_count=len(out['faces']),
    ))
    return out, chunk


def moved(poses, hidden, loop, motion):
    """The poses and hidden parts of an animation while the character moves, seen from the side."""
    path = motion.path()
    middle = path[-1][0] / 2
    side = actor_assembly.rot_y(1024)
    out, unseen, tick = [], [], 0
    for along, up in path:
        shift = side @ np.array([0.0, 0.0, along - middle]) + np.array([0.0, up, 0.0])
        out.append([(side @ matrix, side @ offset + shift) for matrix, offset in poses[tick]])
        unseen.append(hidden[tick])
        tick = tick + 1 if tick + 1 < len(poses) else loop or 0
    return out, unseen


def from_the_side(poses):
    """The same poses seen from the side, if the character moves forward or back."""
    way = np.array([[offset for _matrix, offset in pose] for pose in poses]).mean(axis=1)
    if np.ptp(way[:, 2]) < 120 and np.ptp(way[:, 0]) < 120:
        return poses
    side = actor_assembly.rot_y(1024)
    return [[(side @ matrix, side @ offset) for matrix, offset in pose] for pose in poses]


class Stages:
    """Finds a character in all of its areas, and keeps the area used last."""

    def __init__(self, files):
        """`files`(area) gives the paths of MAIN.EXE, the overlay, TOMBA2.DAT and TOMBA2.IDX."""
        self.files, self.kept = files, {}

    def stage(self, area, purified):
        key = area, purified
        if key not in self.kept:
            self.kept = {k: v for k, v in self.kept.items() if k[0] == area}
            self.kept[key] = Stage(*self.files(area), area, purified)
        return self.kept[key]

    def speaker(self, name, acting, purified, areas, member=0):
        """(stage, actor, Acting) of a character who says a line: as it is in the level of the line, if it can
        be read there. The characters of a level share a table of animations, so their numbers are only kept
        in that level. Zippo has one of his own everywhere."""
        if name == 'Zippo':
            stage, actor = self.find(name, {0} & set(areas) or areas, member)
            return stage, actor, replace(acting, table=None)
        if acting.handler and acting.area in areas:
            slots = [slot for area, handler, slot in places(name, member) if (area, handler) == (acting.area, acting.handler)]
            stage = self.stage(acting.area, purified and acting.area + 4 + PURIFIED_OFFSET in PURIFIED_CHUNKS)
            for bare in (False, True):
                actor = stage.find(acting.handler, slots[0] if slots else None, bare)
                if actor is not None and stage.world.mem.read(actor.address + actor_sim.PART_COUNT, 1) >= 2:
                    return stage, actor, acting
        try:
            stage, actor = self.find(name, {acting.area} & set(areas) or areas, member)
        except NoModel:
            stage, actor = self.find(name, areas, member)
        if stage.area != acting.area:
            acting = replace(acting, clip=None, before=None, table=None)
        return stage, actor, acting

    def find(self, name, areas=None, member=0):
        """(stage, actor) of a character, in one of `areas` if they are given."""
        found = [p for p in places(name, member) if areas is None or p[0] in areas]
        # A villager in one piece is a sign or a statue that uses the same routine.
        least = 1 if name in ENEMIES else 2
        version = (*GROUPS.get(name, ((),) * (member + 1))[member][4:], None)[0]
        state = version if isinstance(version, tuple) else ()
        for bare in (False, True):
            for where, handler, slot in found:
                for purified in (False, True):
                    if purified and where + 4 + PURIFIED_OFFSET not in PURIFIED_CHUNKS:
                        continue
                    stage = self.stage(where, purified)
                    actor = stage.find(handler, slot, bare, state)
                    if actor is not None and stage.world.mem.read(actor.address + actor_sim.PART_COUNT, 1) >= least:
                        if isinstance(version, int):
                            stage.swap_part(actor, version)
                        return stage, actor
        raise NoModel(_tr('No model could be read for this character.'))
