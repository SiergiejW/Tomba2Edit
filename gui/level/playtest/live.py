"""Live Reload: puts project changes into a running DuckStation test, without a restart.

The project is built as for a new test and compared with the files of the last one. The differences are
written into the game's memory between two frames, so Tomba and the progress stay as they are, and into
the test disc, for when the game loads a level again.
"""

from dataclasses import dataclass, field
import socket
import struct

from game.builds import game_build
from game.levels import new_levels
from game.objects import pickup_edit, placement
from gui.i18n import tr as _tr
from gui.level.playtest import live_actors, live_disc, live_level
from gui.level.playtest.live_level import DAT, IDX, IMG, Busy, NeedsRestart

MAIN = 'MAIN.EXE'
FRAME = 0x80051E60  # f_DispatchCooperativeWorkers: starts a frame, when no level code is running
DISC_FILES = 0x800BE100  # (first sector, size) of the files the game opened when it started
DISC_FILES_SIZE = 0x200


def local_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Debugger:
    """A GDB client for DuckStation's debug server. Connecting pauses the game."""

    def __init__(self, sock):
        self.sock = sock

    def _byte(self):
        value = self.sock.recv(1)
        if not value:
            raise ConnectionError('DuckStation disconnected.')
        return value

    def command(self, message, reply=True):
        payload = message.encode('ascii')
        self.sock.sendall(b'$' + payload + b'#%02x' % (sum(payload) & 255))
        if reply:
            return self.reply()

    def reply(self):
        for _ in range(16):
            if self._byte() == b'$':
                break
        else:
            raise ValueError('Missing debugger reply.')
        data = bytearray()
        while len(data) <= 0x4000:
            char = self._byte()
            if char == b'#':
                if int(self._byte() + self._byte(), 16) != sum(data) & 255:
                    raise ValueError('Bad debugger checksum.')
                self.sock.sendall(b'+')
                return bytes(data)
            data.extend(char)
        raise ValueError('Oversized debugger reply.')

    def read(self, address, count):
        return bytes.fromhex(self.command(f'm{address:x},{count:x}').decode('ascii'))

    def write(self, address, data):
        if self.command(f'M{address:x},{len(data):x}:{data.hex()}') != b'OK':
            raise ValueError('DuckStation rejected the update.')

    def run_to(self, address):
        """Let the game run until it gets to `address`."""
        if self.command(f'Z1,{address:x},4') != b'OK':
            raise ValueError('DuckStation rejected the breakpoint.')
        try:
            self.command('c', reply=False)
            self.reply()
        finally:
            self.command(f'z1,{address:x},4')


def apply_verified(debug, changes):
    """Write [(address, bytes there, new bytes)] and read them back. On an error it is all undone."""
    changed = []
    try:
        for address, old, new in changes:
            if debug.read(address, len(old)) != old:
                raise ValueError(_tr('The game changed the data during the update.'))
            changed.append((address, old))
            debug.write(address, new)
            if debug.read(address, len(new)) != new:
                raise ValueError(_tr('DuckStation did not take the update.'))
    except (OSError, ValueError):
        for address, old in reversed(changed):
            debug.write(address, old)
        raise


@dataclass
class Result:
    now: list = field(default_factory=list)  # changed in the running game
    later: list = field(default_factory=list)  # changed on the test disc only

    def message(self):
        if not self.now and not self.later:
            return _tr('No new changes. F5 starts a fresh test.')
        parts = []
        if self.now:
            parts.append(_tr('Updated in the running game: {0}.').format(', '.join(self.now)))
        if self.later:
            parts.append(_tr('After you enter the level again: {0}.').format(', '.join(self.later)))
        return ' '.join(parts)


def prepare(files, run, original):
    """Make room for later changes in the files of a new test. `original` reads a file of the disc."""
    if run.area < 0 or not pickup_edit.window_supported():
        return
    build = game_build.current()
    if run.chunk is None:
        # The memory behind a level's program is free up to here. New objects and scripts use it.
        name = new_levels.overlay_name(run.area)
        program = files.get(name) or original(name)
        files[name] = program.ljust(pickup_edit.WINDOW_END - build.overlay_base, b'\0')
    from game.playtest.level_run import purified_mask

    purified = purified_mask(run.area, run.version) >> run.area & 1
    page = run.chunk or new_levels.native_chunk(run.area, bool(purified))
    dat, idx = (files.get(name) or original(name) for name in (DAT, IDX))
    files[DAT], files[IDX] = live_level.reserve(dat, idx, page, build.area_base)


@dataclass
class Session:
    process: object
    port: int
    project: str
    source: str
    selection: tuple  # (emulator, LevelRun)
    files: dict  # the project's files of the last update
    sectors: dict  # its replaced voices and music
    movies: object
    disc: object
    boot: dict = None  # the files the test disc was built with

    def alive(self):
        return bool(self.port and self.disc and self.process.poll() is None)

    def __post_init__(self):
        self._original = {}
        if self.boot is None:
            self.boot = {name: self.disc.read(name) for name in self.disc.records if self._used(name)}

    @staticmethod
    def _used(name):
        return name in (DAT, IDX, MAIN) or name.endswith('.BIN')

    def _file(self, files, name):
        """A file of the project, or the disc's own where the project does not change it."""
        if name in files:
            return files[name]
        if name not in self._original:
            self._original[name] = live_disc.read_file(self.source, name)
        return self._original[name]

    def update(self, files, sectors, movies):
        """Bring the running game up to date with `files`. Raises ValueError or OSError if that is not
        possible, and then the game is as before."""
        old = self.files
        changed = {
            name
            for name in old.keys() | files.keys()
            if self._file(old, name) != self._file(files, name)
        }
        if movies != self.movies:
            raise NeedsRestart(_tr('A movie was replaced.'))
        if not changed and sectors == self.sectors:
            return Result()

        writes, later, level_files, archives = [], [], [], None
        if changed & {DAT, IDX}:
            before, after = (
                live_level.Archive.of(self._file(f, DAT), self._file(f, IDX)) for f in (old, files)
            )
            boot = live_level.Archive.of(self.boot[DAT], self.boot[IDX])
            archives = boot, before, after
            level_files = live_level.changed_files(before, after)
            dat, idx = live_level.on_disc(boot, after, live_level.changed_files(boot, after))
            writes += self.disc.changes(DAT, dat) + self.disc.changes(IDX, idx)
        sizes = []
        for name in sorted(changed - {DAT, IDX, MAIN}):
            data = self._file(files, name)
            if name.endswith('.BIN'):
                data = data.ljust(len(self.boot[name]), b'\0')
            size = self.disc.records[name][1]
            if -(-len(data) // live_disc.DATA) > self.disc.sectors(name):
                raise NeedsRestart(_tr('{0} no longer fits on the test disc.').format(name))
            if len(data) > size:
                sizes.append((name, len(data)))
            writes += self.disc.changes(name, data)
            if name == IMG:
                later.append(_tr('Textures'))
            elif name == 'TOMBA2.SND':
                later.append(_tr('Music and sound effects'))
        writes += self._voices(sectors)

        build = game_build.identify_bytes(self.boot[MAIN])
        if not self.disc.attach(self.process):
            raise NeedsRestart(_tr('The disc of the running test was not found in the memory of DuckStation.'))
        with socket.create_connection(('127.0.0.1', self.port), timeout=5) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            debug = Debugger(sock)
            debug.command('?')
            try:
                debug.run_to(build.main(FRAME))
                changes, now, more = self._memory(debug, build, files, changed, level_files, archives, sizes)
                before = self.disc.write(writes)
                try:
                    apply_verified(debug, changes)
                except (OSError, ValueError):
                    self.disc.undo(before)
                    raise
            finally:
                debug.command('c', reply=False)
        self.files, self.sectors = files, sectors
        return Result(sorted(now), sorted({*later, *more}))

    def _voices(self, sectors):
        """The disc sectors of replaced voices and music, with the original ones where that was undone."""
        out = [(lba, data) for lba, data in sectors.items() if self.sectors.get(lba) != data]
        gone = sorted(self.sectors.keys() - sectors.keys())
        if gone:
            with open(self.source, 'rb') as f:
                for lba in gone:
                    f.seek(lba * live_disc.SECTOR)
                    out.append((lba, f.read(live_disc.SECTOR)))
        return out

    def _memory(self, debug, build, files, changed, level_files, archives, sizes):
        """(memory changes, names of what changes now, names of what changes on the next load)."""
        now, later = set(), set()
        changes = []
        if MAIN in changed:
            versions = [self.boot[MAIN], self._file(self.files, MAIN)]
            desired = self._file(files, MAIN)
            if any(len(v) != len(desired) for v in versions):
                raise NeedsRestart(_tr('MAIN.EXE has a different size.'))
            start = game_build.EXE_HEADER
            found, left = live_level.delta(
                debug, build.exe_base, [v[start:] for v in versions], desired[start:], strict=False
            )
            changes += found
            if found:
                now.add(_tr('Game settings and texts'))
            if left:
                raise NeedsRestart(_tr('The game has already changed the same values in MAIN.EXE.'))
        programs = [name for name in changed if name.endswith('.BIN')]
        if not programs and not level_files:
            return changes, now, later

        if archives is None:
            boot = live_level.Archive.of(self.boot[DAT], self.boot[IDX])
            before = after = boot
        else:
            boot, before, after = archives
        table = live_level.file_table(debug, build)
        area, page = live_level.loaded_page(debug, build, boot, table)
        found, here, more = live_level.in_memory(
            debug, build, boot, before, after, level_files, page, table
        )
        changes += found
        now |= here
        later |= more
        for name, size in sizes:
            changes.append(self._size(debug, build, name, size))

        name = new_levels.overlay_name(area)
        if page >= new_levels.FIRST:
            key = list(after.ranges(page))[-1]
            if (page, key) not in level_files:
                return changes, now, later
            versions = [boot.get(page, key), before.get(page, key)]
            desired = after.get(page, key)
        elif name in changed:
            versions = [self.boot[name], self._file(self.files, name)]
            desired = self._file(files, name)
        else:
            return changes, now, later
        found, more = self._program(debug, build, files, area, name, versions, desired)
        return changes + found, now | {_tr('Objects and behaviour')}, later | more

    def _size(self, debug, build, name, size):
        """A program that got longer: its size in the game's own list of disc files."""
        address = build.main(DISC_FILES)
        lba, before = self.disc.records[name]
        found = []
        if address:
            table = debug.read(address, DISC_FILES_SIZE)
            row = struct.pack('<I', lba)
            found = [
                i
                for i in range(0, len(table) - 7, 4)
                if table[i : i + 4] == row and struct.unpack_from('<I', table, i + 4)[0] in range(before, 0x80000)
            ]
        if len(found) != 1:
            raise NeedsRestart(_tr('{0} no longer fits on the test disc.').format(name))
        at = found[0] + 4
        return address + at, table[at : at + 4], struct.pack('<I', size)

    def _program(self, debug, build, files, area, name, versions, desired):
        """The level's program: objects, scripts and code."""
        size = max(map(len, [*versions, desired]))
        previous = versions[1]
        limit = max(len(versions[0]), pickup_edit.WINDOW_END - build.overlay_base)
        if size > (limit if pickup_edit.window_supported() else len(versions[0])):
            raise NeedsRestart(_tr("The level's program has become too long."))
        padded = [v.ljust(size, b'\0') for v in versions]
        goal = desired.ljust(size, b'\0')
        rows = []
        if build.identity:
            rows = list(live_actors.actors(debug))
            spans = _spans(padded[1], goal)
            for at in live_actors.scripts(rows):
                if any(a <= at - build.overlay_base < b for a, b in spans):
                    raise Busy(_tr('Finish the conversation in the game, then use Live Reload again.'))
        changes, left = live_level.delta(debug, build.overlay_base, padded, goal, strict=False)
        later = set()
        if left:
            later.add(_tr('Values the game has already changed'))
        if build.identity:
            main = self._file(files, MAIN)
            changes += live_actors.plan(rows, area, name, main, previous, desired)
        keys = [{(r.offset, r.key()) for r in placement.records(data)} for data in (previous, desired)]
        if keys[0] != keys[1]:
            later.add(_tr('Added and removed objects'))
        return changes, later


def _spans(old, new):
    """[(start, end)] of the parts that differ, joined where only a few bytes are the same."""
    import numpy as np

    rows = np.flatnonzero(np.frombuffer(old, np.uint8) != np.frombuffer(new, np.uint8))
    if not len(rows):
        return []
    return [(int(r[0]), int(r[-1]) + 1) for r in np.split(rows, np.flatnonzero(np.diff(rows) > 32) + 1)]
