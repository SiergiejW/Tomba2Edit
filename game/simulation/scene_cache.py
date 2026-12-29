"""Keeps finished levels on disk, so opening one again is instant.

Running an area's code takes seconds, and the result is always the same. The built scene is saved
under a key made of everything it came from: the disc files (size and modified time) and the source
of every module that builds one. If any of them changes, so does the key.

The files are in the system temp folder, and only the newest CACHE_KEEP are kept.
"""

import hashlib
import os
import pickle
import shutil
import sys
import tempfile
import resources

CACHE = os.path.join(tempfile.gettempdir(), "tomba2-scene-cache")
# A cached scene has no `world`, because the simulation is not saved. Code that needs the actors
# turns the cache off first.
enabled = True
# Enough for all five scenes of every level at once, with Simulation's beside them.
CACHE_KEEP = 384
# Bigger than this and reading it back costs more than running the area.
CACHE_MAX_BYTES = 256 << 20
_code = None


def _stamp(path):
    """A file by where it is, how big it is and when it changed. The path is
    normalised, so the same file spelled two ways is one key."""
    name = os.path.normcase(os.path.abspath(path))
    try:
        info = os.stat(path)
        return f"{name}:{info.st_size}:{info.st_mtime_ns}"
    except OSError:
        return f"{name}:-"


def _code_stamp():
    """Every module that builds a scene, by size and modified time. Of gui, only
    the scene itself: a change to a window must not cost every level its cache."""
    global _code
    if _code is None and getattr(sys, "frozen", False):
        # A built exe has no source files, so the exe itself is used for the key.
        _code = hashlib.sha1(_stamp(sys.executable).encode()).hexdigest()[:16]
    if _code is None:
        root = resources.ROOT
        parts = []
        parts += [
            _stamp(os.path.join(root, "gui", *name))
            for name in (("level", "level_scene.py"), ("i18n", "__init__.py"))
        ]
        for folder in ("game", "formats", "psx"):
            for base, _dirs, names in os.walk(os.path.join(root, folder)):
                if "__pycache__" in base:
                    continue
                parts += [_stamp(os.path.join(base, n)) for n in sorted(names) if n.endswith(".py")]
        # Each build's address map decides what its code runs as.
        maps = os.path.join(root, "decomp", "builds")
        if os.path.isdir(maps):
            parts += [_stamp(os.path.join(maps, n)) for n in sorted(os.listdir(maps))]
        _code = hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]
    return _code


def key(*parts):
    """A name for the scene these inputs build. A part that names a file is
    keyed by its size and modified time, so editing the disc loads afresh."""
    stamps = [_stamp(p) if isinstance(p, str) and os.path.isfile(p) else str(p) for p in parts]
    return hashlib.sha1("|".join(stamps).encode()).hexdigest()[:24] + "-" + _code_stamp()


def read(name):
    """The scene's state dict, or None."""
    if not enabled:
        return None
    path = os.path.join(CACHE, name + ".pickle")
    try:
        with open(path, "rb") as f:
            return pickle.load(f)
    except (OSError, pickle.PickleError, AttributeError, EOFError, ValueError, ImportError):
        return None  # ImportError: kept by another numpy version


def kept(name):
    """Is there a scene under `name`, without reading it?"""
    return enabled and os.path.exists(os.path.join(CACHE, name + ".pickle"))


def write(name, state):
    """Save this state under `name`. Errors are ignored."""
    if not enabled:
        return False
    path = os.path.join(CACHE, name + ".pickle")
    try:
        os.makedirs(CACHE, exist_ok=True)
        raw = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
        if len(raw) > CACHE_MAX_BYTES:
            return False
        # Interactive background loads and bulk preloading may finish the
        # same scene concurrently. Each writer owns its temporary file.
        with tempfile.NamedTemporaryFile(dir=CACHE, suffix=".part", delete=False) as f:
            temporary = f.name
            f.write(raw)
        os.replace(temporary, path)
        _prune()
        return True
    except (OSError, pickle.PickleError, TypeError, AttributeError, RecursionError):
        return False


def copy_out(name, path):
    """Put the file kept under `name` at `path`; False if there is none."""
    if not kept(name):
        return False
    try:
        shutil.copyfile(os.path.join(CACHE, name + ".pickle"), path)
        return True
    except OSError:
        return False


def copy_in(name, path):
    """Keep the pickle at `path` under `name`, as write() does."""
    try:
        if not enabled or os.path.getsize(path) > CACHE_MAX_BYTES:
            return
        os.makedirs(CACHE, exist_ok=True)
        part = os.path.join(CACHE, f"{name}.{os.getpid()}.part")
        shutil.copyfile(path, part)
        os.replace(part, os.path.join(CACHE, name + ".pickle"))
        _prune()
    except OSError:
        pass


def _prune():
    files = [os.path.join(CACHE, n) for n in os.listdir(CACHE) if n.endswith(".pickle")]
    for path in sorted(files, key=lambda p: os.path.getmtime(p), reverse=True)[CACHE_KEEP:]:
        try:
            os.remove(path)
        except OSError:
            pass
