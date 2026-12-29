"""What the bare terrain of a level keeps: the ground, its ledges, and every way in or out.

A level stands its objects up from two places: the table of placement records MAIN.EXE names, and the
lists its own program walks, one per scene. Scene 0 is the area, the others are its rooms.
"""

import struct
from types import SimpleNamespace

from game.builds import game_build
from game.characters import new_npc
from game.objects import placement, warps

COMPANION = 0x80071A3C  # flies with Tomba in every level
NPC_POOL = 9
A01_LISTS, A05_LISTS, A09_LISTS, A0K_LISTS = (
    0x80110D88,
    0x80111B48,
    0x80109EAC,
    0x80110AFC,
)  # missed by find_scene_spawner
# Invisible: they make a ledge that is drawn with the terrain solid.
A05_LEDGES, A08_LEDGES, A0A_LEDGES, A0B_LEDGES, A0D_LEDGES = (
    0x80129730,
    0x80124A94,
    0x80116194,
    0x80114CEC,
    0x801173CC,
)
PIT = 0x8012A454  # A01's scenery handler; from slot 11 on it is a fall into another section
PIT_SLOTS = range(11, 18)
_BUILD = game_build.Addresses(
    globals(),
    main=('COMPANION',),
    overlay={
        'A01_LISTS': 'A01',
        'A05_LISTS': 'A05',
        'A09_LISTS': 'A09',
        'A0K_LISTS': 'A0K',
        'PIT': 'A01',
        'A05_LEDGES': 'A05',
        'A08_LEDGES': 'A08',
        'A0A_LEDGES': 'A0A',
        'A0B_LEDGES': 'A0B',
        'A0D_LEDGES': 'A0D',
    },
)
RANCH = 4
# The ranch draws its poles with the terrain, and an object makes each one climbable: (low, high) corners, view units.
POLES = (
    ((6200, 7000, 5300), (6720, 10500, 5830)),
    *(
        ((z - 70, 6200, x - 90), (z + 70, 9800, x + 90))
        for z, x in ((10204, 5580), (12193, 5505), (13728, 5430), (15647, 5075))
    ),
)


def _handler(row):
    return struct.unpack_from('<I', row, 12)[0]


def _leads(exe, overlay, area, rows):
    """A test for (handler, pool, slot): is it a door, a passage or a warp? Some doors only have a
    destination when their code runs, so all `rows` (handler, pool, slot, reward) of a kind are
    checked together.
    """
    known, links = {}, {}

    def goes(handler, slot, reward):
        try:
            return bool(warps.destinations(exe, overlay, handler, reward, area=area, slot=slot))
        except (ValueError, IndexError, KeyError, struct.error):
            return False

    for handler, pool, slot, reward in rows:
        # Not one the editor added: its code is not copied.
        if (
            pool == NPC_POOL
            or known.get(handler)
            or not placement.OVERLAY_BASE <= handler < new_npc.BASE + min(len(overlay), new_npc.REGION)
        ):
            continue
        if handler not in links:
            links[handler] = warps.door_link_field(exe, overlay, handler) is not None
        known[handler] = links[handler] or goes(handler, slot, reward)
    return lambda handler, pool, slot: pool != NPC_POOL and (
        known.get(handler, False) or area == 1 and handler == PIT and slot in PIT_SLOTS
    )


def _rows(overlay, pointer):
    """The rows of the list at `pointer`, None if it holds none. Some have no handler."""
    if not placement.OVERLAY_BASE <= pointer < placement.OVERLAY_BASE + len(overlay):
        return None
    try:
        rows = new_npc.read_list(overlay, pointer)
    except ValueError:
        return None
    end = placement.OVERLAY_BASE + len(overlay)
    return (
        rows
        if len(rows) < 64 and all(not h or not h & 3 and 0x80010000 <= h < end for h in map(_handler, rows))
        else None
    )


def scene_lists(overlay, area):
    """{offset of a list: (scene, rows)} the area's program stands its objects up from."""
    from game.simulation import actor_sim

    named = {1: A01_LISTS, 5: A05_LISTS, 9: A09_LISTS, 20: A0K_LISTS}.get(area)
    spawner = named or actor_sim.find_scene_spawner(overlay)
    if not spawner:
        return {}

    def read(address, size):
        at = address - placement.OVERLAY_BASE
        return (
            int.from_bytes(overlay[at : at + size], 'little')
            if 0 <= at <= len(overlay) - size
            else 0xFFFFFFFF
        )

    reader = actor_sim.World.__new__(actor_sim.World)
    reader.mem = SimpleNamespace(read=read)
    out = {}
    for table in reader._scene_tables(spawner):
        for scene in range(actor_sim.MAX_SCENES):
            pointer = read(table + scene * 4, 4)
            rows = _rows(overlay, pointer)
            if rows is not None:
                out.setdefault(pointer - placement.OVERLAY_BASE, (scene, rows))
    for address in new_npc.direct_lists(overlay, spawner):
        out.setdefault(address - placement.OVERLAY_BASE, (0, _rows(overlay, address)))
    return out


def strip(exe, overlay, area, records, manager):
    """(the overlay with its scene lists cut down, {offset of a record in `records` that stays}, whether
    any door is among what stays)."""
    out, size = bytearray(overlay), new_npc.RECORD
    lists = scene_lists(overlay, area)
    rows = [(r.handler, r.alloc, r.slot, r.slot) for r in records]
    rows += [
        (_handler(row), row[1], row[2], row[3])
        for scene, found in lists.values()
        if not scene
        for row in found
    ]
    leads = _leads(exe, overlay, area, rows)
    for at, (scene, found) in lists.items():
        kept = [
            row
            for row in found
            if row[1] != NPC_POOL
            and (scene or _handler(row) in (COMPANION, manager) or leads(_handler(row), row[1], row[2]))
        ]
        if len(kept) < len(found):
            out[at : at + len(found) * size] = b''.join(kept).ljust(len(found) * size, bytes([placement.END]))
    ledges = {5: A05_LEDGES, 8: A08_LEDGES, 10: A0A_LEDGES, 11: A0B_LEDGES, 13: A0D_LEDGES}.get(area)
    doors = {r.offset for r in records if leads(r.handler, r.alloc, r.slot)}
    return bytes(out), doors | {r.offset for r in records if r.handler == ledges}, bool(doors)


def without_poles(mdat):
    """The ranch's terrain without its climbing poles, with the same size."""
    from formats.level_drawmaps import drwa_parser as drwa

    rows, columns = drwa.HEADER.unpack_from(mdat)
    grid = list(struct.unpack_from(f'<{rows * columns}H', mdat, drwa.HEADER_SIZE))
    order = sorted((value, cell) for cell, value in enumerate(grid) if 0 < value < drwa.EMPTY)
    if not order:
        return mdat

    def pole(record, corners):
        points = [
            struct.unpack_from('<h', record, x)
            + tuple(-n for n in struct.unpack_from('<h', record, y))
            + struct.unpack_from('<h', record, z)
            for x, y, z in corners
        ]
        return any(all(low[n] <= p[n] <= high[n] for p in points for n in range(3)) for low, high in POLES)

    start = order[0][0] * drwa.POINTER_UNIT
    out = bytearray(mdat[:start])
    for value, cell in order:
        at = value * drwa.POINTER_UNIT
        tris, quads = drwa.GROUP_HEADER.unpack_from(mdat, at)
        at += drwa.GROUP_HEADER_SIZE
        kept = []
        for count, size, corners in (
            (tris, drwa.TRI_SIZE, drwa.TRI_VERTS),
            (quads, drwa.QUAD_SIZE, drwa.QUAD_VERTS),
        ):
            faces = [mdat[at + n * size : at + (n + 1) * size] for n in range(count)]
            kept.append([face for face in faces if not pole(face, corners)])
            at += count * size
        grid[cell] = len(out) // drwa.POINTER_UNIT if any(kept) else drwa.EMPTY
        if any(kept):
            out += drwa.GROUP_HEADER.pack(*map(len, kept)) + b''.join(kept[0] + kept[1])
    struct.pack_into(f'<{len(grid)}H', out, drwa.HEADER_SIZE, *grid)
    return bytes(out).ljust(len(mdat), b'\0')
