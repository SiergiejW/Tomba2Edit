"""Reads and writes the memory of an emulator that this program started, on Windows and Linux.

macOS gives no program the memory of another one without a signed permission.
"""

import ctypes
import sys

SUPPORTED = sys.platform == 'win32' or sys.platform.startswith('linux')

if sys.platform == 'win32':
    from ctypes import wintypes

    class _Region(ctypes.Structure):
        _fields_ = [
            ('base', ctypes.c_void_p),
            ('allocation', ctypes.c_void_p),
            ('allocation_protect', wintypes.DWORD),
            ('partition', wintypes.WORD),
            ('size', ctypes.c_size_t),
            ('state', wintypes.DWORD),
            ('protect', wintypes.DWORD),
            ('type', wintypes.DWORD),
        ]


class WindowsMemory:
    def __init__(self, process):
        self.kernel = kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.handle = wintypes.HANDLE(int(process._handle))  # Popen's own, with full access
        copy = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        kernel.ReadProcessMemory.argtypes = copy + [ctypes.POINTER(ctypes.c_size_t)]
        kernel.WriteProcessMemory.argtypes = copy + [ctypes.POINTER(ctypes.c_size_t)]
        kernel.VirtualQueryEx.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_Region), ctypes.c_size_t
        ]
        kernel.VirtualQueryEx.restype = ctypes.c_size_t

    def regions(self, least):
        """[(address, size)] of private writable memory of at least `least` bytes."""
        address, region, out = 0, _Region(), []
        while self.kernel.VirtualQueryEx(self.handle, address, ctypes.byref(region), ctypes.sizeof(region)):
            start = region.base or 0
            committed, private, writable = 0x1000, 0x20000, 0x04
            if (region.state, region.type, region.protect) == (committed, private, writable):
                if region.size >= least:
                    out.append((start, region.size))
            address = start + region.size
            if address >= 1 << 47:
                break
        return out

    def read(self, address, count):
        buffer, done = ctypes.create_string_buffer(count), ctypes.c_size_t()
        if not self.kernel.ReadProcessMemory(self.handle, address, buffer, count, ctypes.byref(done)):
            raise ctypes.WinError(ctypes.get_last_error())
        return buffer.raw[: done.value]

    def write(self, address, data):
        done = ctypes.c_size_t()
        if not self.kernel.WriteProcessMemory(self.handle, address, data, len(data), ctypes.byref(done)):
            raise ctypes.WinError(ctypes.get_last_error())
        if done.value != len(data):
            raise OSError('Only a part of the sector was written.')


class LinuxMemory:
    """Linux lets a program into the memory of the processes it started, through /proc."""

    def __init__(self, pid):
        self.pid = pid

    def regions(self, least):
        out = []
        with open(f'/proc/{self.pid}/maps') as f:
            for line in f:
                span, access, _offset, _device, inode = line.split()[:5]
                start, end = (int(part, 16) for part in span.split('-'))
                if access == 'rw-p' and inode == '0' and end - start >= least:
                    out.append((start, end - start))
        return out

    def read(self, address, count):
        with open(f'/proc/{self.pid}/mem', 'rb', buffering=0) as f:
            f.seek(address)
            out = b''
            while len(out) < count and (part := f.read(count - len(out))):
                out += part
        return out

    def write(self, address, data):
        with open(f'/proc/{self.pid}/mem', 'r+b', buffering=0) as f:
            f.seek(address)
            done = 0
            while done < len(data):
                done += f.write(data[done:])


def _family(pid):
    """A process and all it started: an AppImage may run the program as a child."""
    out = [pid]
    for parent in out:
        try:
            with open(f'/proc/{parent}/task/{parent}/children') as f:
                out += map(int, f.read().split())
        except OSError:
            pass  # it has ended
    return out


def memories(process):
    """The memory to search for a running Popen `process`."""
    if sys.platform == 'win32':
        return [WindowsMemory(process)]
    return [LinuxMemory(pid) for pid in _family(process.pid)]
