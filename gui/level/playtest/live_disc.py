"""The disc image of a running test, changed while the emulator reads it.

DuckStation opens the image so that no other program can open it for writing. A view of the file that
was mapped earlier still works, so the image is mapped before the emulator starts. The game reads the
changed sectors the next time it loads them.
"""

import mmap
import os
import threading

import numpy as np

from disc import cdsector
from disc.iso9660 import ISO9660Reader
from formats.archive.bin_writer import _records

SECTOR, DATA_AT, DATA = cdsector.SECTOR, cdsector.DATA_AT, cdsector.DATA_LEN


class _WindowsView:
    """A writable view of a file that keeps no handle open. Python's mmap keeps one."""

    def __init__(self, path):
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.restype = kernel.CreateFileMappingW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR] + [wintypes.DWORD] * 2 + [ctypes.c_void_p] + [
            wintypes.DWORD
        ] * 2 + [wintypes.HANDLE]
        kernel.CreateFileMappingW.argtypes = [wintypes.HANDLE, ctypes.c_void_p] + [wintypes.DWORD] * 3 + [
            wintypes.LPCWSTR
        ]
        kernel.MapViewOfFile.restype = ctypes.c_void_p
        kernel.MapViewOfFile.argtypes = [wintypes.HANDLE] + [wintypes.DWORD] * 3 + [ctypes.c_size_t]
        kernel.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        read_write, share, existing = 0xC0000000, 7, 3
        file = kernel.CreateFileW(str(path), read_write, share, None, existing, 0, None)
        if file == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            size = os.path.getsize(path)
            mapping = kernel.CreateFileMappingW(file, None, 4, 0, 0, None)  # PAGE_READWRITE
            if not mapping:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                self.address = kernel.MapViewOfFile(mapping, 2, 0, 0, 0)  # FILE_MAP_WRITE
                if not self.address:
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                kernel.CloseHandle(mapping)
        finally:
            kernel.CloseHandle(file)
        self.array = np.frombuffer((ctypes.c_ubyte * size).from_address(self.address), np.uint8)
        self._unmap = kernel.UnmapViewOfFile

    def close(self):
        self.array = None
        self._unmap(self.address)


class _View:
    def __init__(self, path):
        with open(path, 'r+b') as f:
            self._map = mmap.mmap(f.fileno(), 0)
        self.array = np.frombuffer(self._map, np.uint8)

    def close(self):
        self.array = None
        self._map.close()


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
        self.records = records(path)
        self.lock = threading.Lock()
        self.view = (_WindowsView if os.name == 'nt' else _View)(path)

    def close(self):
        with self.lock:
            view, self.view = self.view, None
            if view is not None:
                view.close()

    def _raw(self, lba, count):
        if self.view is None:
            raise OSError('The test disc is closed.')
        raw = self.view.array[lba * SECTOR : (lba + count) * SECTOR]
        if len(raw) != count * SECTOR:
            raise ValueError('Sector outside the test disc.')
        return raw.reshape(count, SECTOR)

    def sectors(self, name):
        return -(-self.records[name][1] // DATA)

    def read(self, name):
        with self.lock:
            lba, size = self.records[name]
            return self._raw(lba, self.sectors(name))[:, DATA_AT : DATA_AT + DATA].tobytes()[:size]

    def changes(self, name, data):
        """[(sector, raw bytes)] that make `name` hold `data`, which fits the file's sectors."""
        lba = self.records[name][0]
        count = -(-len(data) // DATA)
        if count > self.sectors(name):
            raise ValueError(f'{name} is too large.')
        wanted = np.frombuffer(data.ljust(count * DATA, b'\0'), np.uint8).reshape(count, DATA)
        with self.lock:
            raw = self._raw(lba, count)
            rows = np.flatnonzero((raw[:, DATA_AT : DATA_AT + DATA] != wanted).any(axis=1))
            if not len(rows):
                return []
            block = raw[rows].copy()
        block[:, DATA_AT : DATA_AT + DATA] = wanted[rows]
        built = cdsector.rebuild_many(block.tobytes())
        return [(lba + int(row), built[i * SECTOR : (i + 1) * SECTOR]) for i, row in enumerate(rows)]

    def write(self, sectors):
        """Write [(sector, raw bytes)]. Returns the same list with the earlier bytes."""
        old = []
        with self.lock:
            for lba, raw in sectors:
                row = self._raw(lba, 1)[0]
                old.append((lba, row.tobytes()))
                row[:] = np.frombuffer(raw, np.uint8)
        return old
