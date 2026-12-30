"""Changes for actors that already exist in a running test.

An actor copies its position and size when it is created, so the new values in the level's program
only reach the next one. These are written into the actors that are there now.
"""
import struct

from game.builds import game_build
from game.characters import stats
from game.objects import placement
from game.playtest import gameplay_settings as gs
from game.simulation import actor_sim as sim

# f_InitializeActorPools, in the same order as actor_sim.POOL_SIZES. US addresses, as below.
POOLS = ((0x800ED8D8, 0x88), (0x800EF478, 0xC4), (0x800FE198, 0xD0),
         (0x800FB858, 0x108), (0x800FB218, 0x140))
JAPANESE = {0x140: 0x120}  # the record that is shorter there
SCRIPT = 0x6C  # the event script command an actor is at

# The per-frame callback can differ from the original placement handler.
CALLBACKS = {
    'Flame Pig': (0x8010F238, 0x8010F714),
    'Ice Pig': (0x8010FC1C, 0x80110118),
    'Ghost Pig': (0x80110FE8, 0x801114C4),
    'Earth Pig': (0x8010FEBC,),
    'Water Pig': (0x8010F9B4, 0x8010FE74),
    'Last Evil Pig': (0x801123F0, 0x8011290C),
    'Flying Spiker': (0x801383F0,), 'Crab': (0x801356F8,), 'Rock Crab': (0x8012E194,),
    'Koma Pig · Town': (0x80145230,), 'Koma Pig · Mine': (0x80119778,),
    'Koma Pig · Ranch': (0x80124394,), 'Koma Pig · Forest': (0x80130F1C,),
    'Koma Pig · Water Temple': (0x801327A8,), 'Kujara · Summit': (0x80125BA4,),
    'Ghost Guard': (0x8013275C,), 'Ghost': (0x8012EF54,), 'Banshee': (0x80134564,),
    'Capper': (0x801222FC,), 'Toradako': (0x8011A95C,), 'Armadillo': (0x80133A88,),
    'Blue Sea Anemone': (0x801280AC,), 'Flying Paon': (0x80126BD8,),
}


def pools(build):
    """[(address, stride)] in `build`, or [] if they are not known there."""
    found = [(build.main(base), JAPANESE.get(n, n) if build.japanese else n) for base, n in POOLS]
    return found if all(base for base, _stride in found) else []


def actors(debug, build=None):
    for (base, stride), count in zip(pools(build or game_build.current()), sim.POOL_SIZES):
        size = count * stride
        data = b''.join(debug.read(base+i, min(size-i, 4096)) for i in range(0, size, 4096))
        if len(data) != size:
            raise ValueError('Incomplete actor pool.')
        for i in range(0, size, stride):
            row = data[i:i+stride]
            # The battle actor is already initialized but stays in state
            # zero while the introductory dialogue runs.
            if row[sim.CLASS] and row[sim.LIFECYCLE] < sim.DESTROY_STATE:
                yield base+i, struct.unpack_from('<I', row, sim.CALLBACK)[0], row


def cylinder(volume, data, build=game_build.US):
    values = [struct.unpack_from('<h', data, gs.here(build, volume.file, at))[0] if at is not None else None
              for at in volume.sites[0]]
    if values[1] is None:
        values[1] = values[0] * 2
    return struct.pack('<4h', *values)


def scripts(rows):
    """Addresses of the event script commands that actors are at."""
    return [struct.unpack_from('<I', row, SCRIPT)[0] for _base, _handler, row in rows]


def plan(rows, area, name, main, before, after, build=game_build.US):
    """[(address, bytes there, new bytes)] for the actors whose record or size differs. An actor that
    has moved or changed since it was created is left alone."""
    result = []
    for actor, callbacks in CALLBACKS.items():
        volume = stats.VOLUMES[actor]
        if volume.area != area:
            continue
        try:
            for data in (before, after):
                stats.read_volume(volume, {gs.MAIN: main, name: data})  # an error if the code differs
            old, new = cylinder(volume, before, build), cylinder(volume, after, build)
        except (ValueError, struct.error, IndexError):
            continue
        callbacks = [build.overlay(game_build.area_image(area), a) for a in callbacks]
        if old != new:
            result += [
                (base + 0x80, old, new)
                for base, handler, row in rows
                if handler in callbacks and row[0x80:0x88] == old
            ]
    records = {r.offset: r for r in placement.records(before)}
    for record in placement.records(after):
        old = records.get(record.offset)
        if old is None or old.key() != record.key() or old.position == record.position:
            continue
        matching = [
            (base, row)
            for base, handler, row in rows
            if row[sim.LIFECYCLE]
            and (row[sim.KIND], row[sim.SLOT], handler) == old.key()
            and tuple(v >> 16 for v in struct.unpack_from('<3i', row, sim.POSITION)) == old.position
        ]
        if len(matching) == 1:
            base, row = matching[0]
            there = bytes(row[sim.POSITION : sim.POSITION + 12])
            result.append((base + sim.POSITION, there, struct.pack('<3i', *(v << 16 for v in record.position))))
    return result
