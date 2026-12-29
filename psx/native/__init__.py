"""The optional C core of psx/cpu.py. `library()` is None when it was not
built (python -m psx.native.build) or TOMBA_PYTHON_CPU is set."""

import ctypes
import os
import sys

VERSION = 1
NAME = "_r3000" + {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), NAME)
U32 = ctypes.c_uint32
Byte = ctypes.c_uint8


class State(ctypes.Structure):
    _fields_ = [
        ("r", U32 * 32),
        ("hi", U32),
        ("lo", U32),
        ("cop0", U32 * 32),
        ("d", U32 * 32),
        ("c", U32 * 32),
        ("pc", U32),
        ("npc", U32),
        ("word", U32),
        ("cur", U32),
        ("steps", ctypes.c_int64),
        ("budget", ctypes.c_int64),
        ("unmapped", U32),
        ("skip_hook", U32),
        ("capture", U32),
        ("watch", U32),
        ("watch_hit", U32),
        ("pad", U32),
        ("ram", ctypes.POINTER(Byte)),
        ("scratch", ctypes.POINTER(Byte)),
        ("hooked", ctypes.POINTER(Byte)),
    ]


_library = False


def library():
    global _library
    if _library is False:
        _library = None
        if not os.environ.get("TOMBA_PYTHON_CPU"):
            try:
                lib = ctypes.CDLL(PATH)
                if lib.r3000_version() == VERSION and lib.r3000_state_size() == ctypes.sizeof(State):
                    lib.r3000_run.argtypes = [ctypes.POINTER(State)]
                    _library = lib
            except (OSError, AttributeError):
                pass
    return _library


_spu = False
SPU_PATH = os.path.join(os.path.dirname(PATH), "_spu" + os.path.splitext(PATH)[1])


def spu_library():
    """The compiled reverb loop (spu.c), or None."""
    global _spu
    if _spu is False:
        _spu = None
        try:
            lib = ctypes.CDLL(SPU_PATH)
            if lib.spu_version() == 1:
                lib.spu_reverb.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_void_p,
                ]
                _spu = lib
        except (OSError, AttributeError):
            pass
    return _spu
