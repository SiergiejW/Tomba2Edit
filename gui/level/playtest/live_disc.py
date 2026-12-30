"""The disc of a running test, changed while the emulator reads it.

DuckStation lets no other program write to an open image, so a test makes it load the whole image into
its memory first. The changed sectors are written into that copy, and the game reads them the next time
it loads them. The image file stays as it was built.
"""

import mmap

import numpy as np

from disc import cdsector
from disc.iso9660 import ISO9660Reader
from formats.archive.bin_writer import _records
from gui.level.playtest import process_memory

SECTOR, DATA_AT, DATA = cdsector.SECTOR, cdsector.DATA_AT, cdsector.DATA_LEN
GAP, LARGEST = 32, 2048  # sectors
FIRST = 16  # the volume descriptor: no other sector is the same


def records(path):
    """{FILENAME: (first sector, size)} of a raw data track."""
    with open(path, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as whole:
        return {name: row[:2] for name, row in _records(ISO9660Reader(whole), whole).items()}


def read_file(path, name):
    lba, size = records(path)[name]
    count = -(-size // DATA)
    raw = np.fromfile(path, np.uint8, count * SECTOR, offset=lba * SECTOR)
    return raw.reshape(-1, SECTOR)[:, DATA_AT : DATA_AT + DATA].tobytes()[:size]


class Disc:
    def __init__(self, path):
        self.path = str(path)
        self.records = records(path)
        self.image = np.memmap(self.path, np.uint8, 'r')
        self.changed = {}  # sector -> raw bytes, where the emulator's copy differs from the file
        self.memory = self.address = None

    def close(self):
        self.image = None

    def attach(self, process):
        """Find the image in the emulator's memory. False if it is not there."""
        if self.address is not None:
            return True
        first = self._file(FIRST, 1).tobytes()
        checks = [
            lba + sector
            for lba, size in self.records.values()
            for sector in (0, -(-size // DATA) - 1)
            if size and (lba + sector + 1) * SECTOR <= len(self.image)
        ]
        # The buffer can start a little into its region.
        for memory in process_memory.memories(process):
            for start, size in memory.regions(len(self.image)):
                at = memory.read(start, min(size, FIRST * SECTOR + SECTOR + 0x2000)).find(first)
                base = start + at - FIRST * SECTOR
                if at >= 0 and all(
                    memory.read(base + lba * SECTOR, SECTOR) == self._file(lba, 1).tobytes() for lba in checks
                ):
                    self.memory, self.address = memory, base
                    return True
        return False

    def _file(self, lba, count):
        raw = self.image[lba * SECTOR : (lba + count) * SECTOR]
        if len(raw) != count * SECTOR:
            raise ValueError('Sector outside the test disc.')
        return raw.reshape(count, SECTOR)

    def sectors(self, name):
        return -(-self.records[name][1] // DATA)

    def read(self, name):
        lba, size = self.records[name]
        count = self.sectors(name)
        data = self._file(lba, count)[:, DATA_AT : DATA_AT + DATA].copy()
        for sector, raw in self.changed.items():
            if lba <= sector < lba + count:
                data[sector - lba] = np.frombuffer(raw, np.uint8)[DATA_AT : DATA_AT + DATA]
        return data.tobytes()[:size]

    def changes(self, name, data):
        """[(sector, raw bytes)] that make `name` hold `data`, which fits the file's sectors."""
        lba, size = self.records[name]
        count = -(-len(data) // DATA)
        if count > self.sectors(name):
            raise ValueError(f'{name} is too large.')
        now = np.frombuffer(self.read(name).ljust(self.sectors(name) * DATA, b'\0'), np.uint8)
        now = now.reshape(-1, DATA)[:count]
        wanted = np.frombuffer(data.ljust(count * DATA, b'\0'), np.uint8).reshape(count, DATA)
        rows = np.flatnonzero((now != wanted).any(axis=1))
        if not len(rows):
            return []
        block = self._file(lba, count)[rows].copy()
        block[:, DATA_AT : DATA_AT + DATA] = wanted[rows]
        built = cdsector.rebuild_many(block.tobytes())
        return [(lba + int(row), built[i * SECTOR : (i + 1) * SECTOR]) for i, row in enumerate(rows)]

    def _current(self, lba):
        return self.changed.get(lba) or self._file(lba, 1).tobytes()

    def write(self, sectors):
        """Write [(sector, raw bytes)] into the emulator's copy. On an error it is as before."""
        wanted, done = dict(sectors), []
        # One write for each group of nearby sectors: every call takes about 2 ms.
        groups = []
        for lba in sorted(wanted):
            if groups and lba - groups[-1][-1] <= GAP and lba - groups[-1][0] < LARGEST:
                groups[-1].extend(range(groups[-1][-1] + 1, lba + 1))
            else:
                groups.append([lba])
        try:
            for group in groups:
                old = [self._current(lba) for lba in group]
                address = self.address + group[0] * SECTOR
                if self.memory.read(address, len(group) * SECTOR) != b''.join(old):
                    raise ValueError(f'Sector {group[0]} of the test disc is not where it was.')
                done.append((group, old))
                self._put(group, [wanted.get(lba, raw) for lba, raw in zip(group, old)])
        except (OSError, ValueError):
            self.undo(done)
            raise
        return done

    def _put(self, group, raws):
        self.memory.write(self.address + group[0] * SECTOR, b''.join(raws))
        self.changed.update(zip(group, raws))

    def undo(self, done):
        for group, old in reversed(done):
            self._put(group, old)
