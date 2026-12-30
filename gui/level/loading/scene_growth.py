"""Updates a level that is already loaded when a few objects are added, moved or removed.

Running every actor takes about ten seconds. Here the scene on screen is taken from
game/simulation/scene_cache.py, removed rows are dropped, moved ones moved, and only new ones are
run. When that cannot be done safely, `grown` returns None and the level is loaded in full. The
result is not saved as the level's scene; the next opening runs everything.
"""

from collections import defaultdict
import dataclasses
import hashlib
import itertools
import struct
import zlib

import numpy as np

from formats.sprites import object_sprites
from game.builds import build_layouts, game_build
from game.characters import new_npc
from game.levels import new_levels
from game.objects import guests, machines, placement, props, save_points, warp_doors, warp_posts
from game.simulation import actor_assembly, actor_sim, handler_models, scene_cache
from game.simulation.scene_cache import key as cache_key
from gui.level.scene.constants import EVENTS_DONE, RESIDENT_CHUNK
from gui.level.scene.files import area_files, scene_name
from gui.level.scene.instance import machine_name

PACK = 12
WHERE = ("index", "table", "offset", "last")  # of a row: where it is kept, not what it is
STANDS = ("x", "y", "z", "angle", "angle2")
SETTLE = 16


def files_of(dat_path, idx_path, chunk):
    """{(page, number in it): a hash} of the files a level is made of."""
    out = {}
    with open(dat_path, "rb") as f:
        for page in (chunk, RESIDENT_CHUNK):
            start, files = area_files(idx_path, page)
            for number, file_id, offset, size in files:
                f.seek(start + offset)
                out[page, number, file_id] = hashlib.sha1(
                    f.read(size).rstrip(b"\0")
                ).digest()  # the last one is filled up to a sector
    return out


def made_of(dat_path, idx_path, chunk, exe_path):
    """What `grown` later compares a level with."""
    with open(exe_path, "rb") as f:
        return {"files": files_of(dat_path, idx_path, chunk), "exe": zlib.compress(f.read(), 1)}


def _changed(old, new):
    """The offsets of the words two images differ in, or None when they are not one size."""
    if len(old) != len(new):
        return None
    size = len(old) & ~3
    if old[size:] != new[size:]:
        return None
    return (np.nonzero(np.frombuffer(old[:size], "<u4") != np.frombuffer(new[:size], "<u4"))[0] * 4).tolist()


def _same_program(old, new, area):
    """Whether two overlays of a level run the same outside their tables and what the editor put behind them."""
    size = build_layouts.OVERLAY_SIZES.get(game_build.current().name, {}).get(guests.name_of(area))
    if not size or min(len(old), len(new)) < size or new_levels.is_level(old) != new_levels.is_level(new):
        return False
    size &= ~3
    free = []
    for data in (old, new):
        # with the old self of a table that moved, which records() leaves out
        for row in itertools.chain(placement.records(data), *placement.find_tables(data)):
            free.append((row.offset, row.offset + placement.RECORD_SIZE + 1))
        host = guests.find_host(data)
        if host is not None:
            free += [(at, at + 8) for at, _words in guests._thunks(data, host)]
    return all(any(a - 3 <= at < b for a, b in free) for at in _changed(old[:size], new[:size]))


def _same_exe(old, new):
    """The same for MAIN.EXE: a table may have moved, and Tomba's code checks the object he holds
    (guests.ready).
    """
    if old == new:
        return True
    try:
        old, new = guests.ready(old), guests.ready(new)
    except (ValueError, AssertionError, struct.error, StopIteration, IndexError):
        pass
    at = _changed(old, new)
    if at is None:
        return False
    word = lambda data, n: struct.unpack_from("<I", data, n)[0]
    inside = lambda w: placement.OVERLAY_BASE <= w < 0x80200000
    moved = (
        lambda a, b: inside(a)
        and inside(b)
        or a >> 16 == b >> 16
        and a >> 26 == 9
        or a >> 26 == b >> 26 == 15
    )  # addiu, lui
    return all(moved(word(old, n), word(new, n)) for n in at)


def _npc_lists(overlay):
    """The scene records of NPCs that the editor keeps behind the program, which _same_program() does not see."""
    moved = {a: new_npc.read_list(overlay, a) for a in new_npc.direct_lists(overlay) if new_npc._is_own(a)}
    return bytes(overlay[new_npc.LIST_AT : new_npc.BLOCKS_AT]).rstrip(b"\0"), moved


def _is(row, without=WHERE):
    return tuple(getattr(row, f.name) for f in dataclasses.fields(row) if f.name not in without)


def _pairs(old, new, without=WHERE):
    """([(old row, the same one now)], the old left over, the new left over)."""
    waiting, same, fresh = defaultdict(list), [], []
    for row in old:
        waiting[_is(row, without)].append(row)
    for row in new:
        there = waiting.get(_is(row, without))
        if there:
            same.append((there.pop(0), row))
        else:
            fresh.append(row)
    left = {id(row) for rows in waiting.values() for row in rows}
    return same, [row for row in old if id(row) in left], fresh


def _made(overlay, row):
    """What the editor made that row: (prop, door, tunnel, the look of a save point, (machine, its settings))."""
    machine = machines.read(overlay, row.handler)
    return (
        props.read(overlay, row.handler, row.slot),
        warp_doors.read(overlay, row.handler, row.slot),
        warp_doors.tunnel(overlay, row.handler, row.slot),
        save_points.look(overlay, row.handler),
        (machine, machines.choice(overlay, row.handler)) if machine is not None else None,
    )


def _drop(scene, gone):
    """Take the instances with those numbers out, and what hangs on them."""
    parents = lambda i: [p[0] for p in (i.follow, i.rides, i.flip) if p is not None] + (
        [i.pickup_parent] if i.pickup_parent is not None else []
    )
    while True:
        more = {
            i.index for i in scene.instances if i.index not in gone and any(p in gone for p in parents(i))
        }
        if not more:
            break
        gone |= more
    left = [i for i in scene.instances if i.index not in gone]
    to = {i.index: n for n, i in enumerate(left)}
    for i in left:
        i.index = to[i.index]
        i.follow = i.follow and (to[i.follow[0]], *i.follow[1:])
        i.rides = i.rides and (to[i.rides[0]], *i.rides[1:])
        i.flip = i.flip and (to[i.flip[0]], *i.flip[1:])
        i.flip_frames = tuple(to[n] for n in i.flip_frames if n in to)
        i.pickup_parent = to[i.pickup_parent] if i.pickup_parent is not None else None
        i.warp_destinations = tuple(
            (d[0], to.get(d[1], -1), *d[2:]) if d[0] == "post" else d for d in i.warp_destinations or ()
        )
    scene.instances = left
    scene.lines = [line for line in scene.lines if line.owner is None or line.owner in to]
    for line in scene.lines:
        line.owner = to.get(line.owner)
    for name in ("captured_billboards", "captured_billboard_blends", "event_handlers", "event_variants"):
        kept = getattr(scene, name, None)
        if kept:
            setattr(scene, name, {to[n]: value for n, value in kept.items() if n in to})
    scene.room_floors = {
        room: tuple(to[n] for n in floors if n in to) for room, floors in scene.room_floors.items()
    }


def _runs(scene, idx_path, rows, pickups):
    """`rows` and `pickups` of `scene`, run in a scene that contains only them."""
    from gui.level.level_scene import LevelScene
    from gui.level.scene.constants import DRAWN_END, DRAWN_ID, FRESH, PURIFIED_CHUNKS

    alone = LevelScene()
    alone.__dict__.update(scene.__dict__)
    alone.models = {n: m for n, m in scene.models.items() if not DRAWN_ID <= n < DRAWN_END}
    alone.content, alone.notes, alone.bindings = dict(scene.content), [], dict(scene.bindings)
    alone.binding_source, alone.room_names = dict(scene.binding_source), dict(scene.room_names)
    alone.placements, alone.pickups, alone.progress, alone.grows = rows, pickups, FRESH, True
    alone.sprite_classes = {
        **scene.sprite_classes,
        **object_sprites.by_handler(scene.overlay_data, [r.handler for r in rows]),
    }
    known = {row.key() for row in scene.placements_before}
    if any(row.key() not in known and not any(_made(scene.overlay_data, row)) for row in rows):
        alone._bind(scene.overlay_path, scene.exe_path)
    world = actor_sim.World(
        scene.exe_path,
        scene.overlay_path,
        scene.dat_path,
        idx_path,
        scene.chunk_index,
        handler_models.overlay_number(scene.overlay_path),
        purified=scene.native_chunk in PURIFIED_CHUNKS,
    )
    world.static_edit = True
    world.start_workers()
    for row in rows:
        if world.spawns(row):
            world.place(row, actor_assembly.degrees_to_units)
    world.run(SETTLE, workers=False)
    for pickup in world.tag_chests([p for p in pickups if p.chest]):
        world.place_chest(pickup)
    world.run(2, workers=False)
    world.harvest()
    alone.world = world
    alone._build_instances()
    return alone


def grown(args, after):
    """The LevelScene of `args` (as LevelScene.load has them), made of the one kept under `after`; None when it takes
    a whole load."""
    from gui.level.level_scene import LevelScene
    from gui.level.scene.constants import BOTH, MOUSE_AREA
    from gui.level.scene.axes import view_position

    dat_path, idx_path, chunk, overlay_path, exe_path, progress = args
    state = scene_cache.read(after) if after and progress == BOTH and overlay_path and exe_path else None
    if not state or not state.get("made") or state.get("chunk_index") != chunk:
        return None
    game_build.use(exe_path)
    scene = LevelScene()
    scene.__dict__.update(state)
    with open(overlay_path, "rb") as f:
        overlay = f.read()
    with open(exe_path, "rb") as f:
        exe = f.read()
    before, area = scene.overlay_data, scene.area_index
    if handler_models.overlay_number(overlay_path) < 0 or not _same_program(before, overlay, area):
        return None
    if _npc_lists(before) != _npc_lists(overlay):
        return None
    if not _same_exe(zlib.decompress(scene.made["exe"]), exe):
        return None
    made = made_of(dat_path, idx_path, chunk, exe_path)
    old_files, files = scene.made["files"], made["files"]
    changed = {k for k in files if files[k] != old_files.get(k)}
    if set(files) != set(old_files) or any(
        file_id != game_build.slot(PACK) or page != chunk for page, _n, file_id in changed
    ):
        return None

    rows = placement.load_placements(overlay_path, exe_path, area)
    pickups = placement.load_pickups(overlay_path, exe_path)
    same, gone, fresh = _pairs(scene.placements, rows)
    for pair in list(same):  # the same row, and what it leads to was changed
        if _made(before, pair[0]) != _made(overlay, pair[1]):
            same.remove(pair)
            gone.append(pair[0])
            fresh.append(pair[1])
    moved, gone, fresh = _pairs(gone, fresh, (*WHERE, *STANDS))
    for pair in list(moved):
        if any(_made(overlay, pair[1])):
            moved.remove(pair)
            gone.append(pair[0])
            fresh.append(pair[1])
    # doors and posts are named by where the others lead
    linked = lambda data, row: (
        warp_doors.read(data, row.handler, row.slot) is not None
        or warp_posts.partner(data, row.handler) is not None
        or warp_posts.link(data, row.handler) is not None
    )
    if any(linked(before, r) for r in gone) or any(linked(overlay, r) for r in fresh):
        return None
    if len(fresh) + len(gone) > 12:
        return None
    # what a row of the game's own let go stands apart from it, known by its name alone
    apart = set()
    for row in gone + [old for old, _new in moved]:
        if any(_made(before, row)):
            continue
        name = f"{row.kind}.{row.slot} "
        own = [
            i.index
            for i in scene.instances
            if i.role == "spawned" and i.label.replace("⧖ ", "").startswith(name) and i.follow is None
        ]
        if own and row in gone and any(r.kind == row.kind and r.slot == row.slot for r, _new in same + moved):
            return None
        apart.update(own if row in gone else ())

    now = {id(old): new for old, new in same + moved}
    shift = {id(old) for old, _new in moved}
    kept_pickups, gone_pickups, fresh_pickups = _pairs(scene.pickups, pickups)
    now.update((id(old), new) for old, new in kept_pickups)
    # the cache wrote rows and instances together: they are the same objects
    if any(
        i.placement is not None and id(i.placement) not in {id(r) for r in scene.placements}
        for i in scene.instances
    ):
        by_offset = {r.offset: r for r in scene.placements}
        for i in scene.instances:
            if i.placement is not None:
                i.placement = by_offset.get(i.placement.offset)
    lost = set(apart)
    for i in scene.instances:
        for name in ("placement", "pickup"):
            row = getattr(i, name)
            if row is None:
                continue
            if id(row) not in now:
                lost.add(i.index)
                continue
            setattr(i, name, now[id(row)])
            if id(row) in shift and i.role == "object":
                i.x, i.y, i.z = view_position(now[id(row)])
                i.angle = float(now[id(row)].angle)
    _drop(scene, lost)

    scene.placements_before, scene.placements, scene.pickups = scene.placements, rows, pickups
    scene.overlay_data, scene.dat_path, scene.exe_path, scene.overlay_path = (
        overlay,
        dat_path,
        exe_path,
        overlay_path,
    )
    scene.made, scene._built_model = made, None
    start, entries = area_files(idx_path, chunk)
    scene.dat_start, scene.files, scene.by_id = start, entries, {}
    scene.dat_end = start + max((offset + size for _n, _id, offset, size in entries), default=0)
    for number, file_id, offset, size in entries:
        scene.by_id.setdefault(file_id, (offset, size))
    start, entries = area_files(idx_path, RESIDENT_CHUNK)
    scene.resident = {}
    for number, file_id, offset, size in entries:
        scene.resident.setdefault(file_id, (start, (offset, size)))
    if changed:
        scene.models.pop(game_build.slot(PACK), None)
        scene.models.pop(PACK, None)
        scene.content.pop(game_build.slot(PACK), None)
        scene.content.pop(PACK, None)

    if fresh or fresh_pickups:
        count = len(scene.instances)
        scene._merge(_runs(scene, idx_path, fresh, fresh_pickups), None)
        for i in scene.instances[count:]:
            if i.role != "pickup" and not (i.marker and i.warp_labels):
                i.states = frozenset() if i.gone else frozenset((*scene.held_states, EVENTS_DONE))
            if scene.area_parts and i.scene is None and area == MOUSE_AREA:
                i.area_part = 1
    del scene.placements_before
    if scene.area_parts and area != MOUSE_AREA:
        scene._area_parts(scene.instances)
    numbers = defaultdict(int)
    order = {id(row): n for n, row in enumerate(rows)}
    for i in sorted(
        (
            i
            for i in scene.instances
            if i.role == "object" and i.machine is not None and i.placement is not None
        ),
        key=lambda i: order.get(id(i.placement), len(order)),
    ):
        machine = i.machine[0]
        numbers[machine.key] += 1
        i.label = machine_name(machine, numbers[machine.key])
    scene.kept_as = cache_key("grown", after, scene_name(*args, True))
    scene_cache.write(scene.kept_as, {k: v for k, v in scene.__dict__.items() if k != "world"})
    return scene
