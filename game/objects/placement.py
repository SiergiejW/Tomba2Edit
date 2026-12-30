"""Positions of a level's objects: signs, doors, chests and others.

An MDAT is only the room. The objects in it are parts of the area's SMST, each modelled around its
own origin, and a table in the area's overlay (Axx.BIN) has their positions.
"""

import json
import os
import struct
from dataclasses import dataclass


from game.builds import game_build
from gui.i18n import tr as _tr, N_

RECORD = struct.Struct("<BBhhhBBhhhI")
RECORD_SIZE = RECORD.size  # 20

# Offsets of a record's fields, for writing changes.
POSITION_AT = 2
ANGLE_AT, ANGLE2_AT = 10, 12

# The range of an overlay's own addresses, the same as in formats/animation/clut_anim.py. The
# overlays load just after MAIN.EXE, and none of them is 0x46000 long.
RAM_LOW = 0x80010000
RAM_HIGH = 0x80200000

# The object_flags byte a table ends on, where a record would start.
END = 0xFF

# What the identifying bytes can be, from all 689 records of the 31 tables. The type is the low
# nibble, because bit 0x80 is a flag the game keeps.
TYPE_MASK = 0x7F
MAX_TYPE = 8
MIN_ALLOC, MAX_ALLOC = 2, 9
MAX_CONDITION = 2

# Where MAIN.EXE keeps the tables, for tables_from_exe(). A PS-EXE
# holds its load address at 0x18 and its code from 0x800 on.
EXE_MAGIC = b"PS-X EXE"
EXE_BASE_AT = 0x18
EXE_TEXT = 0x800

# The array the walker at 0x80072A78 indexes by area, and the second
# tables five areas pick by which section of themselves they are in.
# AREA_03 is the only area with no table at all.
AREA_TABLES = 0x800A4C28
AREA_COUNT = 22
SECTIONS = {
    1: (0x80134918,),
    5: (0x8013C1A4,),
    6: (0x80143ACC, 0x80143AE0),
    8: (0x801432B8, 0x80143470, 0x80143614),
    21: (0x80115018, 0x801150F4, 0x80115180, 0x801151F8, 0x80115310),
}

# Load address of an overlay, the same as in gui.main_window.
OVERLAY_BASE = 0x80108F9C

# The crystals and apples, a separate system from the table above. MAIN.EXE has an array of pointers
# to their tables, and f_SpawnPersistentPickupPlacementTable reads the one used by the area. The
# index is a table number and not an area, so the overlay of a table is found by parsing it - see
# find_pickups().
PICKUP_TABLES = 0x800A3EE0
PICKUP_TABLE_COUNT = 42
# How far past the overlay base a table can be, and the shortest run a scan
# for tables by shape takes as one.
OVERLAY_REACH = 0x80000
MIN_PICKUPS = 2

# US retail's; another build's while it is open (game/builds/game_build.py).
_BUILD = game_build.Addresses(
    globals(), main=("AREA_TABLES", "OVERLAY_BASE", "PICKUP_TABLES"), per_area=("SECTIONS",)
)

#     u8  type      \  what the actor is allocated as. 0xFF here ends
#     u8  alloc     /  the table; alloc is 2 or 5 on the whole disc
#     u8  persist   bit 0x80 counts it against the apples rather than
#                   the chests; the low bits are the third argument
#     u8  reward    which pickup it is. 4 is the orange crystal
#     i16 x, y, z
#     i16 bit       which bit of the collected-items bitmap is its own
#     u8  plane     which of the area's collision planes it stands on -
#                   the actor's +0x2A, which f_ResolveActorAreaPlanePosition
#                   projects it onto
#     u8  behaviour  1 drops it onto the ground; 0 leaves it where the
#                   record says
#     u16 config
PICKUP = struct.Struct("<BBBBhhhhBBH")
PICKUP_SIZE = PICKUP.size  # 16
APPLE = 0x80

# A reward's top bit is a flag the spawner keeps, not part of the number.
PICKUP_REWARD_MASK = 0x7F

# An alloc of 2 is a chest. The spawner branches on it: a different
# handler, and `config` splits into the item inside and an effect id.
CHEST_ALLOC = 2
CONTENTS_BITS = 12
CONTENTS_MASK = (1 << CONTENTS_BITS) - 1

# Which chest is which, by the field that means `reward` on everything
# else. Red and green were confirmed from savestates, blue and white by
# eye once the models were drawn.
CHEST_KINDS = {0: N_("red chest"), 1: N_("green chest"), 2: N_("blue chest"), 3: N_("white chest")}

# Values found in the disc's pickup records, used to tell a table from other data. The save-bit
# indices in a table are in order, so a table of one overlay is not accepted for another overlay.
PICKUP_MAX_TYPE = 4
PICKUP_ALLOC = (2, 5)
PICKUP_MAX_BIT = 1023

# Minimum number of records in a table. Two, because AREA_08's fourth table and AREA_17's have three
# records and AREA_18's has two. With the identifying bytes checked, no other data of that length is
# accepted.
MIN_RECORDS = 2

# An angle is in whole degrees, so anything outside a turn and a bit is
# not one. Records on the disc run from -177 to 315.
MAX_ANGLE = 400

# Rotations are held in 4096ths, the PSX's usual fixed point.
ONE = 4096


class PlacementError(ValueError):
    """Raised when something can't be read for placements."""


@dataclass
class Placement:
    """One object standing in a level."""

    index: int  # which record of the table this is
    table: int  # which of the overlay's tables it is in
    offset: int  # offset in the overlay
    object_flags: int  # the actor's type, and 0x80 kept as a flag
    alloc: int  # which allocation list it goes on
    x: int
    y: int
    z: int
    kind: int
    slot: int
    angle: int  # degrees about Y
    angle2: int  # a second turn, in degrees
    condition: int  # 1 skips it purified, 2 skips it indoors
    handler: int
    last: bool = False  # whether the 0xFF terminator follows it

    @property
    def type(self):
        return self.object_flags & TYPE_MASK

    @property
    def position(self):
        return self.x, self.y, self.z

    def key(self):
        """What a binding is looked up by - see load_bindings()."""
        return self.kind, self.slot, self.handler

    def name(self):
        return f"{self.kind}.{self.slot}"

    def describe(self):
        return _tr('kind {0} slot {1}, turned {2} deg, handler 0x{3:08X}').format(
            self.kind, self.slot, self.angle, self.handler
        )


def _record(data, offset):
    """The record at `offset`, or None if what is there isn't one."""
    if offset < 0 or offset + RECORD_SIZE > len(data):
        return None
    object_flags, alloc, x, y, z, kind, slot, angle, angle2, condition, handler = RECORD.unpack_from(
        data, offset
    )
    if object_flags == END or object_flags & TYPE_MASK > MAX_TYPE:
        return None
    if not MIN_ALLOC <= alloc <= MAX_ALLOC:
        return None
    if handler & 3 or not RAM_LOW <= handler < RAM_HIGH:
        return None
    if not -MAX_ANGLE <= angle <= MAX_ANGLE:
        return None
    if not -MAX_ANGLE <= angle2 <= MAX_ANGLE:
        return None
    if not 0 <= condition <= MAX_CONDITION:
        return None
    return Placement(
        index=0,
        table=0,
        offset=offset,
        object_flags=object_flags,
        alloc=alloc,
        x=x,
        y=y,
        z=z,
        kind=kind,
        slot=slot,
        angle=angle,
        angle2=angle2,
        condition=condition,
        handler=handler,
    )


def find_tables(data):
    """[[Placement, ...], ...] for every table of records in an overlay.

    It looks at every second byte, because the 20-byte records can start halfway through a word
    (A00.BIN's do, at 0x3DA20). A run is a table only if it ends in 0xFF. This finds exactly the 31
    tables the game uses; see tables_from_exe().

    An overlay often has several, one for each state of the area, such as cursed and purified.
    """
    tables, at = [], 0
    while at + RECORD_SIZE <= len(data):
        if _record(data, at) is None:
            at += 2
            continue
        run, end = [], at
        while (record := _record(data, end)) is not None:
            run.append(record)
            end += RECORD_SIZE
        closed = end < len(data) and data[end] == END
        if closed and len(run) >= MIN_RECORDS:
            run[-1].last = True
            for i, record in enumerate(run):
                record.index = i
                record.table = len(tables)
            tables.append(run)
        at = max(end, at + 2)
    return tables


@dataclass
class Pickup:
    """One crystal or apple in a level."""

    index: int  # which record of the table this is
    table: int  # which entry of MAIN.EXE's array it came from
    offset: int  # offset in the overlay
    x: int
    y: int
    z: int
    type: int
    alloc: int
    persist: int
    reward: int  # which pickup it is - 4 is the orange crystal
    bit: int  # its own bit of the collected-items bitmap
    plane: int  # which of the area's collision planes it is on
    behaviour: int
    config: int

    @property
    def chest(self):
        """Whether it is a chest and not an item on the ground. The spawner uses a different handler
        for chests and reads two more fields from `config`. For a chest, `reward` is the type of
        chest: 0 red, 1 green.
        """
        return self.alloc == CHEST_ALLOC

    @property
    def contents(self):
        """The contents of a chest, as a reward number like a loose pickup's `reward`. It is not an
        item id; the item is found through formats.sprites.pickup_art.
        """
        return self.config & CONTENTS_MASK

    @property
    def effect(self):
        """The chest's effect id, the top nibble of the same field."""
        return self.config >> CONTENTS_BITS

    @property
    def art_reward(self):
        """The reward with its flag bit taken off - what indexes the
        table in formats/sprites/pickup_art.py. The spawner masks it the same
        way before looking anything up."""
        return self.reward & PICKUP_REWARD_MASK

    @property
    def apple(self):
        """Whether it is counted with the apples or with the chests. The two are numbered
        separately.
        """
        return bool(self.persist & APPLE)

    @property
    def position(self):
        return self.x, self.y, self.z

    def name(self, art=None):
        """The kind of pickup, then which one it is. `art` is this reward's entry from
        formats.sprites.pickup_art, for example a hundred-AP crystal for reward 4. Without it the
        number is shown. Chests do not use that table.
        """
        if self.chest:
            what = CHEST_KINDS.get(
                self.reward & PICKUP_REWARD_MASK, _tr('chest kind {0}').format(self.reward)
            )
            holds = art.grants if art is not None else _tr('reward {0}').format(self.contents)
            return f"{what}: {holds} #{self.bit}"
        what = art.label() if art is not None else _tr('reward {0}').format(self.reward)
        return f"{what} #{self.bit}"

    def describe(self, art=None):
        if self.chest:
            what = CHEST_KINDS.get(
                self.reward & PICKUP_REWARD_MASK, _tr('chest kind {0}').format(self.reward)
            )
            holds = (
                _tr('{0} (reward {1})').format(art.grants, self.contents)
                if art is not None
                else _tr('reward {0}').format(self.contents)
            )
            ground = _tr(" dropped to the ground") if self.behaviour else ""
            return _tr('{0}, holds {1}, effect {2}, chest bit {3}, plane {4}{5}').format(
                what, holds, self.effect, self.bit, self.plane, ground
            )
        bits = [
            _tr('reward {0}').format(self.reward),
            _tr('{0} bit {1}').format('apple' if self.apple else 'chest', self.bit),
            _tr('plane {0}').format(self.plane),
        ]
        if art is not None:
            bits.insert(0, art.grants)
            frames = "/".join(str(f.frame) for f in art.frames)
            if frames:
                bits.append(_tr('sprite {0}').format(frames) + (" looping" if art.loops else ""))
            where = art.clut_xy
            if where:
                bits.append(_tr('palette at VRAM {0},{1}').format(where[0], where[1]))
        return ", ".join(bits)


def _pickup(data, offset, *, scan=False):
    """The pickup record at `offset`, or None if what is there isn't one."""
    if offset < 0 or offset + PICKUP_SIZE > len(data):
        return None
    kind, alloc, persist, reward, x, y, z, bit, plane, behaviour, config = PICKUP.unpack_from(data, offset)
    # The type has the same 0x80 flag as in a placement record, so it is masked before the check.
    # The spawner passes it to the allocator unchanged, and the handler tests the bit separately.
    # 0xFF still ends a table, because 0x7F is not a type.
    if kind == END or kind & TYPE_MASK > PICKUP_MAX_TYPE:
        return None
    if alloc not in PICKUP_ALLOC:
        return None
    if not 0 <= bit <= PICKUP_MAX_BIT:
        return None
    if not (abs(x) <= 32768 and abs(y) <= 32768 and abs(z) <= 32768):
        return None
    # A pointer proves a table's location; zero is a legitimate edited
    # coordinate there. Shape scans still need the original stronger test.
    if scan and not (0 < abs(x) < 32000 and abs(y) < 32000 and 0 < abs(z) < 32000):
        return None
    return Pickup(
        index=0,
        table=0,
        offset=offset,
        x=x,
        y=y,
        z=z,
        type=kind,
        alloc=alloc,
        persist=persist,
        reward=reward,
        bit=bit,
        plane=plane,
        behaviour=behaviour,
        config=config,
    )


def pickup_addresses(exe_path):
    """Every address in MAIN.EXE's array of pickup tables, in order."""
    try:
        with open(exe_path, "rb") as f:
            exe = f.read()
    except OSError:
        return []
    if len(exe) < EXE_TEXT or exe[:8] != EXE_MAGIC:
        return []
    base = struct.unpack_from("<I", exe, EXE_BASE_AT)[0]
    at = PICKUP_TABLES - base + EXE_TEXT
    if at < 0 or at + PICKUP_TABLE_COUNT * 4 > len(exe):
        return []
    return list(struct.unpack_from(f"<{PICKUP_TABLE_COUNT}I", exe, at))


def find_pickups(data, exe_path):
    """[[Pickup, ...], ...] for the tables in MAIN.EXE's array that belong to THIS overlay.

    All overlays load at the same address, so an area's own entries are those that read as a table
    there, with their save bits numbered in order. On other builds another area's entry can land
    inside one of this area's tables and look like its end. No real table starts inside another, so
    those are dropped.
    """
    addresses = pickup_addresses(exe_path)
    if not _pointer_array(addresses):
        # The demos keep no such array (game/builds/game_build.py): the
        # tables are found by their shape instead.
        return scan_pickups(data)
    tables = []
    for number, address in enumerate(addresses):
        if not address:
            continue
        at, run = address - OVERLAY_BASE, []
        if at < 0:
            continue
        while (record := _pickup(data, at)) is not None:
            run.append(record)
            at += PICKUP_SIZE
        if not run or at >= len(data) or data[at] != END:
            continue
        if not all(_ordered(r.bit for r in run if r.apple is which) for which in (True, False)):
            continue
        for i, record in enumerate(run):
            record.index, record.table = i, number
        tables.append(run)
    spans = [(t[0].offset, t[-1].offset + PICKUP_SIZE) for t in tables]
    from game.objects import pickup_tables

    return pickup_tables.merged(
        data, [t for t in tables if not any(lo < t[0].offset < hi for lo, hi in spans)]
    )


def _pointer_array(addresses):
    """Whether what was read for the array of pickup tables is one: every
    entry null or a pointer into the overlay window."""
    return bool(addresses) and all(
        not a or OVERLAY_BASE <= a < OVERLAY_BASE + OVERLAY_REACH for a in addresses
    )


def scan_pickups(data):
    """find_pickups() without MAIN.EXE's array: every run of pickup records
    that ends on 0xFF with its save bits in order, found by shape the way
    find_tables() finds placements."""
    placed = {
        offset
        for table in find_tables(data)
        for record in table
        for offset in range(record.offset, record.offset + RECORD_SIZE)
    }
    tables, at = [], 0
    while at + PICKUP_SIZE <= len(data):
        if at in placed or _pickup(data, at, scan=True) is None:
            at += 2
            continue
        run, end = [], at
        while (record := _pickup(data, end, scan=True)) is not None and end not in placed:
            run.append(record)
            end += PICKUP_SIZE
        if (
            len(run) >= MIN_PICKUPS
            and end < len(data)
            and data[end] == END
            and all(_ordered(r.bit for r in run if r.apple is which) for which in (True, False))
        ):
            for i, record in enumerate(run):
                record.index, record.table = i, len(tables)
            tables.append(run)
        at = max(end, at + 2)
    return tables


def _ordered(values):
    values = list(values)
    return all(b > a for a, b in zip(values, values[1:]))


def load_pickups(overlay_path, exe_path):
    """Every crystal and apple placed by one area's overlay. [] if either file is missing, for
    example without a BIN folder.
    """
    try:
        with open(overlay_path, "rb") as f:
            data = f.read()
    except OSError:
        return []
    return [r for table in find_pickups(data, exe_path) for r in table]


def patch_pickups(data, pickups):
    """Patch existing records, including their reward and collision plane.

    Growing a table additionally requires MAIN.EXE pointer updates; use
    game.objects.pickup_edit.stage_pickups for records added in the editor.
    """
    from game.objects.pickup_edit import pack_pickup

    out = bytearray(data)
    for pickup in pickups:
        if pickup.offset < 0 or pickup.offset + PICKUP_SIZE > len(out):
            raise PlacementError(_tr("New pickups must be saved with MAIN.EXE's table pointers."))
        out[pickup.offset : pickup.offset + PICKUP_SIZE] = pack_pickup(pickup)
    return bytes(out)


def tables_from_exe(exe_path, area):
    """[overlay offset, ...] of the tables MAIN.EXE gives one area, in the game's order.

    The routine at 0x80072A78 reads a pointer per area from the array at 0x800A4C28. Five areas have
    a second table for some of their sections; those addresses are in SECTIONS, because the routine
    has them in its code. Needs a MAIN.EXE of the retail build, and serves to check find_tables().
    """
    try:
        with open(exe_path, "rb") as f:
            exe = f.read()
    except OSError:
        return []
    if len(exe) < EXE_TEXT or exe[:8] != EXE_MAGIC:
        return []
    base = struct.unpack_from("<I", exe, EXE_BASE_AT)[0]
    at = AREA_TABLES - base + EXE_TEXT + area * 4
    if not 0 <= area < AREA_COUNT or at + 4 > len(exe):
        return []
    primary = struct.unpack_from("<I", exe, at)[0]
    addresses = ([primary] if primary else []) + list(SECTIONS.get(area, ()))
    return [address - OVERLAY_BASE for address in addresses]


def load_placements(overlay_path, exe_path=None, area=None):
    """Every object one area's overlay places, in table order. With MAIN.EXE and the area number,
    also those of a table only one record is left in, which its shape does not tell.

    Returns [] if there is no table, as in some small areas, or no overlay, as for a disc without a
    BIN folder.
    """
    try:
        with open(overlay_path, "rb") as f:
            data = f.read()
    except OSError:
        return []
    found = records(data)
    from game.levels import new_levels

    if (
        exe_path
        and area is not None
        and AREA_TABLES
        and 0 <= area < AREA_COUNT
        and not new_levels.is_level(data)
    ):
        with open(exe_path, "rb") as f:
            exe = f.read()
        known = {r.offset for r in found}
        for address, _sites in new_levels.object_tables(exe, area):
            at = address - OVERLAY_BASE
            lone = _record(data, at) if address and at not in known else None
            if lone is not None and data[at + RECORD_SIZE : at + RECORD_SIZE + 1] == bytes([END]):
                lone.last, lone.table = True, max((r.table for r in found), default=-1) + 1
                known.add(at)
                found.append(lone)
    return _own_objects(data, found)


def records(data):
    """load_placements() of an overlay already read."""
    from game.levels import new_levels

    if new_levels.is_level(data):
        return _own_objects(data, new_levels.placements(data))
    tables = find_tables(data)
    # A table grown by game/objects/object_copy.py leaves its old self behind: drop it.
    from game.objects import pickup_edit

    moved = [t for t in tables if t[0].offset >= pickup_edit.TABLES_OFFSET]
    same = lambda a, b: (a.object_flags, a.alloc, a.kind, a.slot, a.handler) == (
        b.object_flags,
        b.alloc,
        b.kind,
        b.slot,
        b.handler,
    )
    tables = [
        t for t in tables if t in moved or not any(len(m) >= len(t) and all(map(same, t, m)) for m in moved)
    ]
    return _own_objects(data, [record for table in tables for record in table])


def _own_objects(data, found):
    """`found` without the records that only start one of the level's own pickup tables."""
    from game.objects import pickup_tables

    starts = pickup_tables.handlers(data)
    return [r for r in found if r.handler not in starts] if starts else found


def patch(data, placements):
    """`data` with each placement's position and angle written back.

    Only the six position bytes and the four angle bytes are touched -
    everything else in a record is what the game runs the object with,
    and none of it is this editor's to change."""
    out = bytearray(data)
    for placement in placements:
        struct.pack_into(
            "<hhh", out, placement.offset + POSITION_AT, int(placement.x), int(placement.y), int(placement.z)
        )
        struct.pack_into("<h", out, placement.offset + ANGLE_AT, int(placement.angle))
        struct.pack_into("<h", out, placement.offset + ANGLE2_AT, int(placement.angle2))
    return bytes(out)


# --------------------------------------------------------------------
# Which part of the asset pack an object is drawn with
# --------------------------------------------------------------------

BINDINGS_FILE = "placements.json"


def bindings_path():
    """In the labels folder and found in the same way, so that a built exe reads it from its bundle.
    game.labels.NOT_LABELS excludes it from the labels loader.
    """
    from game import labels

    return os.path.join(labels.labels_dir(), BINDINGS_FILE)


# Models selected by hand in the Level Editor. They have priority over the code's.
CORRECTED = "corrections"

# Names, stored under the file's content hash, as in game/labels.py. A file id cannot be used,
# because "file 12" is a different asset pack in every area. A whole file is stored under its hash
# and one part of it under "hash:group", because each group of an asset pack is a different object.
NAMED = "model_names"


def _read_bindings(path=None):
    try:
        with open(path or bindings_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _image(overlay_name, handler):
    """The image that contains a handler: its overlay or MAIN.EXE."""
    if game_build.US_OVERLAY_BASE <= handler < game_build.US_AREA_BASE:
        return os.path.splitext(overlay_name)[0].upper()
    return game_build.MAIN


def _rows_to_bindings(rows, overlay_name=""):
    # Kept under US retail's handler addresses, looked up by the open build's.
    build = game_build.current()
    out = {}
    for row in rows or ():
        try:
            handler = int(row["handler"], 16)
            here = build.address(handler, _image(overlay_name, handler))
            if not here:
                continue
            out[(int(row["kind"]), int(row["slot"]), here)] = (int(row["file"]), int(row["group"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _us_handler(overlay_name, handler):
    build = game_build.current()
    image = (
        os.path.splitext(overlay_name)[0].upper()
        if build.overlay_base <= handler < build.area_base
        else game_build.MAIN
    )
    return build.us(handler, image) or handler


_TURNS = {}


def turns(overlay_name, record):
    """(whether the game turns this object about Y, about Z) by its record's angles."""
    used = _turns(overlay_name, record)[0]
    return "y" in used, "z" in used


def still(overlay_name, record, pieces):
    """({part that does not turn with the object: whether its position still moves with it}, for Y
    and for Z).
    """
    _used, *rows = _turns(overlay_name, record)
    return tuple(
        {**dict.fromkeys(row[1], False), **dict.fromkeys(row[2], True)} if row and row[0] == pieces else {}
        for row in rows
    )


def _turns(overlay_name, record):
    """[angles used, [parts, those that stay, those moved without turning] about Y, the same about
    Z] from object_turns.json.

    Made by running every area with each angle changed and comparing the result. An object that is
    not listed turns as a whole about both axes.
    """
    if not _TURNS:
        with open(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "object_turns.json"), encoding="utf-8"
        ) as f:
            _TURNS.update(json.load(f))
    name = os.path.splitext(os.path.basename(overlay_name or ""))[0].upper()
    key = f"{record.kind}.{record.slot} {hex(_us_handler(overlay_name or '', record.handler))}"
    return _TURNS.get(name, {}).get(key, ["yz", None, None])


def load_bindings(overlay_name, path=None, section=None):
    """{(kind, slot, handler): (file id, group)} for one overlay.

    Both sections of the file by default, with corrections on top of what was learned; `section`
    reads just one. If the file or the overlay's entry is missing or unreadable, nothing is known
    and the objects are shown as markers.
    """
    data = _read_bindings(path)
    sections = (section,) if section else (CORRECTED,)
    out = {}
    for name in sections:
        out.update(_rows_to_bindings((data.get(name) or {}).get(overlay_name), overlay_name))
    return out


def load_model_names(path=None):
    """{"12:7": name} and {"36": name} - whatever has been named."""
    rows = _read_bindings(path).get(NAMED) or {}
    return {str(k): str(v) for k, v in rows.items() if v}


def save_model_names(names, path=None):
    """Rewrite the names, leaving every other section alone."""
    path = path or bindings_path()
    data = _read_bindings(path)
    data[NAMED] = {str(k): str(v) for k, v in sorted(names.items()) if v}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    return path


def model_name(names, content, group=None):
    """What to call one model, most specific first: the part's own name,
    else the whole file's, else nothing.

    `content` is the file's hash - see game.labels.content_key."""
    if not content:
        return ""
    if group is not None:
        own = names.get(f"{content}:{group}")
        if own:
            return own
    return names.get(str(content), "")


def name_key(content, group=None):
    """The key one name is stored under."""
    return f"{content}:{group}" if group is not None else str(content)


def _bindings_to_rows(overlays):
    rows = {}
    for name, bindings in sorted(overlays.items()):
        # A binding of None is "this object has no model" - which is
        # what an object starts as, so writing it down would only be
        # recording that nothing is known.
        rows[name] = [
            {
                "kind": kind,
                "slot": slot,
                "handler": f"0x{_us_handler(name, handler):08X}",
                "file": source[0],
                "group": source[1],
            }
            for (kind, slot, handler), source in sorted(bindings.items())
            if source is not None
        ]
    return rows


def save_bindings(overlays, path=None, section=CORRECTED):
    """Rewrite one section of data/labels/placements.json, keeping the others."""
    path = path or bindings_path()
    data = _read_bindings(path)
    data[section] = _bindings_to_rows(overlays)
    data["note"] = _tr(
        "Models picked by hand in the Level Editor (\"corrections\"), "
        "over what the objects' own code attaches, and names given "
        "to models."
    )
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    return path
