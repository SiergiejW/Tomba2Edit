"""Compare the complete prepared test build before changing emulated RAM."""
from dataclasses import dataclass
import hashlib
import socket
import struct

from game.builds import game_build
from game.playtest import gameplay_settings as gs


def local_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Debugger:
    """Small acknowledged GDB remote client for DuckStation's emulated PSX RAM."""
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
        if not reply:
            return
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


@dataclass(frozen=True)
class Snapshot:
    source: str
    other: dict
    address: int
    table: bytes
    main: bytes
    overlays: dict

    @classmethod
    def capture(cls, files, source, voice):
        if voice or gs.MAIN not in files:
            return None
        main = files[gs.MAIN]
        if not game_build.layout_name(main):
            return None
        build = game_build.identify_bytes(main)
        try:
            gs.read(gs.MOVEMENT, files)
            start = gs.here(build, gs.MAIN, 0x94D5C)
        except (ValueError, KeyError, IndexError, struct.error):
            return None
        end = start + 40
        address = build.exe_base + start - gs.EXE_HEADER
        if not 0x80010000 <= address <= 0x801fffd8:
            return None
        other = {k: hashlib.sha256(v).digest() for k, v in files.items() if k != gs.MAIN}
        other[gs.MAIN] = hashlib.sha256(main[:start] + main[end:]).digest()
        overlays = {}
        if build.identity:
            for area in range(22):
                name = game_build.area_image(area) + '.BIN'
                if name in files:
                    overlays[name] = (area, bytes(files[name]))
        return cls(str(source), other, address, main[start:end], bytes(main), overlays)


def apply_verified(debug, changes):
    changed = []
    try:
        for address, old, new in changes:
            if debug.read(address, len(old)) != old:
                raise ValueError('Actor changed during reload.')
            changed.append((address, old))
            debug.write(address, new)
            if debug.read(address, len(new)) != new:
                raise ValueError('Could not verify the updated values.')
    except (OSError, ValueError):
        for address, old in reversed(changed):
            debug.write(address, old)
        raise


@dataclass
class Session:
    process: object
    port: int
    snapshot: Snapshot
    project: str

    def update(self, new):
        old = self.snapshot
        if (not self.port or not new or not old or self.process.poll() is not None
                or old.source != new.source or old.address != new.address):
            return False
        files = {k for k in old.other.keys() | new.other.keys() if old.other.get(k) != new.other.get(k)}
        if len(files) > 1 or not files.issubset(old.overlays.keys() & new.overlays.keys()):
            return False
        if not files and old.table == new.table:
            return 'unchanged'
        with socket.create_connection(('127.0.0.1', self.port), timeout=1.5) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            debug = Debugger(sock)
            try:
                # The connection pauses emulation. Compare the entire previous
                # table before the first write, including unchanged profiles.
                debug.command('?')
                if debug.read(old.address, len(old.table)) != old.table:
                    raise ValueError('Movement table differs from the last test.')
                changes = []
                if files:
                    from gui.level.playtest import live_actors
                    name = next(iter(files))
                    area, before = old.overlays[name]
                    changes = live_actors.plan(debug, area, name, old.main, before, new.overlays[name][1])
                    if not changes:
                        return False
                if old.table != new.table:
                    changes.append((old.address, old.table, new.table))
                apply_verified(debug, changes)
                self.snapshot = new
            finally:
                debug.command('c', reply=False)
        return 'actors' if files else 'movement'
