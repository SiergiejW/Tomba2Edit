"""What a project change means for the memory and the disc of a running test.

The game keeps the addresses of a level's files from when it loaded them, so the test disc keeps the
file positions it was built with. Changed files are written over the old ones, and the disc is built
with free space after the ones that can grow.
"""

import copy
from dataclasses import dataclass
import struct

import numpy as np

from formats.archive import format_detect, repacker
from game.builds import game_build
from game.levels import new_levels
from gui.i18n import N_, tr as _tr

DAT, IDX, IMG = 'TOMBA2.DAT', 'TOMBA2.IDX', 'TOMBA2.IMG'
WATER = (12, 34)  # the Water Temple's pages: its sections are loaded into file 8, one at a time
SECTION_SIZE = 0x11000  # file 15 is moved up by this there
SECTIONS = range(17, 21)
FIRST_ROOM = 13  # trail files from here on are the level's own
ROOM = 15  # the file an interior is loaded over
FIRST_PAGE = new_levels.FIRST_AREA_CHUNK
AREA_END = 0x801FD000
SECTOR = repacker.CD_SECTOR_SIZE
PACKET = 0x1000
# How the spare memory of a level is shared out between its files.
SHARES = {8: ('MDAT', 4), 7: ('SCLD', 2), 13: ('TXTD', 2), 12: ('SMST', 4), 14: ('ANMP', 1)}
MOST = 0x10000
MODELS = 12
PATH = 0x1F8001C8  # the address of the collision, then five into the path Tomba is on
CONVERSATION = 0x800BF843  # src_ConversationProgress, 0 when nobody talks
VISIBILITY = 0x800F2418  # 0 makes the game read the level grid's size again
LOADED = 0x1F80019B
FRAME = 0x80051E60  # f_DispatchCooperativeWorkers: starts a frame, when no level code is running
AREA, PURIFIED_BITS = 0x800BF870, 0x800BFE56
# In the order of the US version; build.main() finds them in the others.
ADDRESSES = game_build.US_FILE_TABLE, CONVERSATION, VISIBILITY, FRAME, AREA, PURIFIED_BITS
# These three are only reached through the file table, so everything inside them can move.
MOVABLE = {'MDAT': N_('Level geometry'), 'SCLD': N_('Collision'), 'TXTD': N_('Dialogue')}


class NeedsRestart(ValueError):
    """The running test has no place for the change."""


class Busy(ValueError):
    """The game is using what would change. It can be updated a moment later."""


@dataclass
class Archive:
    dat: bytes
    pages: list
    idx: bytes

    @classmethod
    def of(cls, dat, idx):
        return cls(dat, repacker._idx_chunks_from_bytes(idx, len(dat)), idx)

    def ranges(self, page):
        """{key: (start, end)}, where a key is ('file', position, slot) or ('trail', number)."""
        chunk = self.pages[page]
        start, pointers = chunk['dat_start'], chunk['sdat_pointers']
        out = {}
        for i, (slot, offset) in enumerate(pointers):
            end = start + pointers[i + 1][1] if i + 1 < len(pointers) else chunk['dat_end']
            out['file', i, slot] = (start + offset, end)
        out.update({('trail', i): r for i, r in enumerate(chunk['trail_ranges']) if r[0]})
        return out

    def get(self, page, key):
        start, end = self.ranges(page)[key]
        return self.dat[start:end]


def _grow(archive, page, key, count):
    """Insert `count` zero bytes after one file. Everything behind it moves."""
    start, at = archive.ranges(page)[key]
    kind, number = key[:2]
    for n, c in enumerate(archive.pages):
        own = n == page and kind == 'file'
        if own:
            c['sdat_pointers'] = [
                (slot, offset + count if i > number else offset)
                for i, (slot, offset) in enumerate(c['sdat_pointers'])
            ]
            c['dat_end'] += count
        elif c['dat_start'] >= at and c['dat_end'] > c['dat_start']:
            c['dat_start'] += count
            c['dat_end'] += count
        c['trail_ranges'] = [
            (s + count, e + count) if s and s >= at
            else (s, e + count) if kind == 'trail' and (s, e) == (start, at)
            else (s, e)
            for s, e in c['trail_ranges']
        ]
    archive.dat[at:at] = bytes(count)


def reserve(dat, idx, area_base):
    """(DAT, IDX) with free space after the files of every level that can grow, as far as the game's
    memory allows."""
    archive = Archive.of(bytearray(dat), idx)
    for page in range(FIRST_PAGE, len(archive.pages)):
        _reserve(archive, page, area_base)
    idx = repacker._idx_bytes_from_chunks(archive.pages, idx)
    repacker._idx_chunks_from_bytes(idx, len(archive.dat))
    return bytes(archive.dat), idx


def _reserve(archive, page, area_base):
    chunk = archive.pages[page]
    start, end = chunk['dat_start'], chunk['dat_end']
    inside = [
        s for c in archive.pages for s, _e in c['trail_ranges'] if start < s < end
    ]
    if start == end or inside:
        return
    keys = {key[2]: key for key in archive.ranges(page) if key[0] == 'file'}
    rooms = [k for k in archive.ranges(page) if k[0] == 'trail' and k[1] >= FIRST_ROOM]
    if page >= new_levels.FIRST and rooms:
        rooms.pop()  # the level's program
    sections = [k for k in rooms if page in WATER and k[1] in SECTIONS]
    rooms = [k for k in rooms if k not in sections]

    def size(key):
        a, b = archive.ranges(page)[key]
        return b - a

    used = end - start
    if ROOM in keys:
        offset = archive.ranges(page)[keys[ROOM]][0] - start + (SECTION_SIZE if page in WATER else 0)
        used = max(used, offset + max(map(size, rooms), default=0))
    free = max(0, AREA_END - area_base - used) // SECTOR
    kinds = {}
    for key in keys.values():
        kind, share = SHARES.get(key[2], ('', 0))
        if share and size(key):
            found = format_detect.best(archive.get(page, key))
            if found and found.kind == kind:
                kinds[key] = share
    if rooms and ROOM in keys and free >= 6:
        free -= 1
        for key in rooms:
            _grow(archive, page, key, SECTOR)
    for key in sections:
        space = min(SECTION_SIZE - size(key), 0x2000) // SECTOR * SECTOR
        if space > 0:
            _grow(archive, page, key, space)
    free = min(free * SECTOR, MOST)
    total = sum(kinds.values())
    left = free
    for n, (key, weight) in enumerate(kinds.items()):
        space = left if n + 1 == len(kinds) else free * weight // total & ~3
        left -= space
        if space:
            _grow(archive, page, key, space)


def _fit(data, size):
    """`data` with zeros up to `size`. A sector's padding at the end may be cut."""
    if len(data) > size and any(data[size:]):
        raise NeedsRestart(
            _tr('There is no room for {0:,} more bytes in the running test.').format(len(data) - size)
        )
    return data[:size].ljust(size, b'\0')


def changed_files(old, new):
    """[(page, key)] of the level files that differ."""
    if len(old.pages) != len(new.pages):
        raise NeedsRestart(_tr('A level was added or removed.'))
    out = []
    for page in range(len(new.pages)):
        a, b = old.ranges(page), new.ranges(page)
        if a.keys() != b.keys():
            raise NeedsRestart(_tr('The list of files in a level has changed.'))
        out += [
            (page, key)
            for key in a
            if old.dat[slice(*a[key])].rstrip(b'\0') != new.dat[slice(*b[key])].rstrip(b'\0')
        ]
    return out


def on_disc(boot, new, changed):
    """(DAT, IDX) of the test disc with the changed files, at the positions it was built with."""
    dat = bytearray(boot.dat)
    written = {}
    for page, key in changed:
        start, end = boot.ranges(page)[key]
        data = _fit(new.get(page, key), end - start)
        if written.setdefault((start, end), data) != data:
            raise NeedsRestart(_tr('A file shared by several levels now differs between them.'))
        dat[start:end] = data
    pages = copy.deepcopy(boot.pages)
    for mine, theirs in zip(pages, new.pages):
        mine['img_start'], mine['img_end'] = theirs['img_start'], theirs['img_end']
    return bytes(dat), repacker._idx_bytes_from_chunks(pages, boot.idx)


def delta(debug, base, known, desired, *, label='', strict=True):
    """([(address, bytes there, new bytes)], left) that turn the memory at `base` into `desired`.

    `known` are earlier contents of the same length. Bytes that are none of them were changed by the
    game: an error, or with strict=False they are left alone and `left` counts them.
    """
    goal = np.frombuffer(desired, np.uint8)
    mask = np.zeros(len(goal), bool)
    for data in known:
        mask |= np.frombuffer(data, np.uint8) != goal
    rows = np.flatnonzero(mask)
    changes, left = [], 0
    if not len(rows):
        return changes, left
    for run in np.split(rows, np.flatnonzero(np.diff(rows) > 16) + 1):
        first, last = int(run[0]) & ~3, min(int(run[-1]) + 4 & ~3, len(goal))  # whole words
        for a in range(first, last, PACKET):
            b = min(a + PACKET, last)
            now = np.frombuffer(debug.read(base + a, b - a), np.uint8)
            if (now == goal[a:b]).all():
                continue
            wrong = mask[a:b] & (now != goal[a:b])
            for data in known:
                wrong &= now != np.frombuffer(data, np.uint8)[a:b]
            if wrong.any() and strict:
                raise ValueError(
                    _tr('The game has other data at {0:#010x} than expected ({1}).').format(base + a, label)
                )
            result = np.where(mask[a:b], goal[a:b], now)
            if wrong.any():
                # Leave whole words alone: half of an instruction or pointer would be worse.
                words = np.unique((base + a + np.flatnonzero(wrong)) // 4)
                result = np.where(np.isin((base + a + np.arange(b - a)) // 4, words), now, result)
                left += len(words)
            if (result != now).any():
                changes.append((base + a, now.tobytes(), result.tobytes()))
    return changes, left


def file_table(debug, build):
    return struct.unpack('<64I', debug.read(build.main(game_build.US_FILE_TABLE), 256))


def loaded_page(debug, build, boot, table):
    """(area, page) of the level in memory."""
    waiting = Busy(_tr('Wait until the level finishes loading, then use Live Reload again.'))
    area = debug.read(build.main(AREA), 1)[0]
    if area >= 22 or debug.read(LOADED, 1) == b'\0':
        raise waiting
    inside = 0
    if new_levels.INSIDE and len(boot.pages) > new_levels.FIRST:
        inside = debug.read(new_levels.INSIDE, 1)[0] & 127
    purified = struct.unpack('<H', debug.read(build.main(PURIFIED_BITS), 2))[0] >> area & 1
    pages = [new_levels.native_chunk(area, version) for version in (bool(purified), not purified)]
    for page in [inside] if inside else pages:  # with time stopped, a cursed level opens its other page
        if page < len(boot.pages) and _in_place(build, boot, page, table):
            return area, page
    raise waiting


def _in_place(build, boot, page, table):
    """Are the files of a page where the game loads them?"""
    chunk = boot.pages[page]
    if chunk['dat_start'] == chunk['dat_end']:
        return False
    slots = dict(chunk['sdat_pointers'])
    if page in WATER and ROOM in slots:
        slots[ROOM] += SECTION_SIZE
    # The list of models can be at the end of its file: see add_models.
    return all(
        table[slot] == build.area_base + offset
        or slot == MODELS and build.area_base + offset < table[slot] < AREA_END
        for slot, offset in slots.items()
    )


def _path_pointers(debug, address, new):
    """Changes to the addresses that the game keeps of the path Tomba is on, for new collision data."""
    base, *kept = struct.unpack('<6I', debug.read(PATH, 24))
    if base != address:
        return []
    old = struct.unpack('<128H', debug.read(address, 256))
    new = struct.unpack('<128H', new[:256].ljust(256, b'\0')), new

    def pointers(offset, read):
        plane = address + 2 * offset
        rows = struct.unpack('<4H', read(2 * offset + 12))
        return [plane + 0x14, *(plane + 2 * row for row in rows)]

    for number in range(1, min(old[0], 127) + 1):
        if pointers(old[number], lambda at: debug.read(address + at, 8)) == kept:
            if number > new[0][0]:
                raise Busy(_tr('Tomba is on a path that was removed. Move him to another one first.'))
            want = pointers(new[0][number], lambda at: new[1][at : at + 8])
            if want == kept:
                return []
            return [(PATH + 4, struct.pack('<5I', *kept), struct.pack('<5I', *want))]
    return []


def _models(data):
    """The models of an SMST file: a 16-bit 0, their count, an offset of each, then their data."""
    count = struct.unpack_from('<H', data, 2)[0]
    offsets = struct.unpack_from(f'<{count}I', data, 4)
    ends = sorted({*offsets, len(data)})
    if offsets and (min(offsets) < 4 + 4 * count or max(offsets) >= len(data)):
        raise ValueError(_tr('The models of the level could not be read.'))
    return [data[at : ends[ends.index(at) + 1]] for at in offsets]


def add_models(debug, pointer, address, size, versions, desired):
    """[(address, bytes there, new bytes)] that add new and changed models after the ones in memory, or
    None without room for them. Objects keep pointers to their models, so nothing in use is moved. The
    game adds a model's offset to the address at `pointer`, so the list of offsets can come last."""
    base = struct.unpack('<I', debug.read(pointer, 4))[0]
    count = struct.unpack('<H', debug.read(base + 2, 2))[0]
    head = debug.read(base, 4 + 4 * count)
    old = [(base + offset) & 0xFFFFFFFF for offset in struct.unpack_from(f'<{count}I', head, 4)]
    if base == address:
        ends = [len(v.rstrip(b'\0')) for v in versions if v[: len(head)] == head]
        if not ends:
            raise ValueError(_tr('The models of the level could not be read.'))
        end = address + max(ends)
    else:
        end = base + len(head)
    end = end + 3 & ~3
    added, places = bytearray(), []
    for number, model in enumerate(_models(desired)):
        if number < count and _same(debug, old[number], model):
            places.append(old[number])
            continue
        places.append(end + len(added))
        added += model.ljust(-(-len(model) // 4) * 4, b'\0')
    if not added and places == old:
        return []
    base = end + len(added)
    added += struct.pack('<HH', 0, len(places)) + b''.join(
        struct.pack('<I', place - base & 0xFFFFFFFF) for place in places
    )
    if end + len(added) > address + size:
        return None
    changes = [
        (end + a, debug.read(end + a, len(part)), part)
        for a in range(0, len(added), PACKET)
        for part in [bytes(added[a : a + PACKET])]
    ]
    return [*changes, (pointer, debug.read(pointer, 4), struct.pack('<I', base))]


def _same(debug, address, data):
    return all(
        debug.read(address + a, min(PACKET, len(data) - a)) == data[a : a + PACKET]
        for a in range(0, len(data), PACKET)
    )


def _holds(debug, address, versions):
    """Is one of these versions of a file in memory at `address`?"""
    size = min(256, *(len(v) for v in versions))
    return size > 0 and debug.read(address, size) in [v[:size] for v in versions]


def in_memory(debug, build, boot, new, changed, seen, page, table):
    """(memory changes, what is updated, what is updated when the level loads again, whether
    something new is missing until then). `changed` is every file that differs from the boot disc, `seen`
    the earlier contents of each."""
    changes, now, later, wait = [], set(), set(), False
    for where, key in changed:
        resident = where < FIRST_PAGE
        if where != page and not resident:
            continue
        ranges = boot.ranges(where)[key]
        size = ranges[1] - ranges[0]
        if not size:
            continue
        versions = [_fit(data, size) for data in seen(where, key)]
        desired = _fit(new.get(where, key), size)
        found = format_detect.best(new.get(where, key))
        kind = found.kind if found else ''
        name = _tr(MOVABLE.get(kind, N_('Models, animations and pictures')))
        if key[0] == 'trail':
            if key[1] < FIRST_ROOM:
                raise NeedsRestart(_tr("Tomba's own model files have changed."))
            if where >= new_levels.FIRST and key == list(boot.ranges(where))[-1]:
                continue  # the level's program
            slot = 8 if where in WATER and key[1] in SECTIONS else ROOM
        else:
            slot = key[2]
        address = table[slot]
        if slot == MODELS and not resident:
            address = build.area_base + ranges[0] - boot.pages[where]['dat_start']
        limit = AREA_END if not resident else build.area_base
        if not (0x80010000 <= address and address + size <= limit) or not _holds(
            debug, address, versions + [desired]
        ):
            if resident:
                raise NeedsRestart(_tr('Files that the game loads only once have changed.'))
            later.add(name)  # another room is loaded there
            continue
        if debug.read(address, 64) == desired[:64] and _same(debug, address, desired):
            continue
        if slot == MODELS and kind == 'SMST' and not resident:
            pointer = build.main(game_build.US_FILE_TABLE) + 4 * slot
            found = add_models(debug, pointer, address, size, versions, desired.rstrip(b'\0'))
            if found is None:
                later.add(name)
                wait = True
            elif found:
                changes += found
                now.add(name)
            continue
        lengths = {len(data.rstrip(b'\0')) for data in [*versions, desired]}
        if kind not in MOVABLE and len(lengths) > 1:
            if resident:
                raise NeedsRestart(_tr('Files that the game loads only once have changed.'))
            later.add(name)
            wait = True
            continue
        if kind == 'TXTD' and debug.read(build.main(CONVERSATION), 1) != b'\0':
            raise Busy(_tr('Finish the conversation in the game, then use Live Reload again.'))
        found, _left = delta(debug, address, versions, desired, label=name)
        changes += found
        if found:
            now.add(name)
        if found and kind == 'SCLD':
            changes += _path_pointers(debug, address, desired)
        if found and kind == 'MDAT' and slot == 8:
            state = build.main(VISIBILITY)
            changes.append((state, debug.read(state, 1), b'\0'))
    return changes, now, later, wait
