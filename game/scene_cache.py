"""A finished level kept on disc, so opening it again is instant.

Running an area's own code is what a level costs - seconds of it. Nothing
about that changes between two openings of the same area, so the built scene
is written out under a key of everything it was made from: the disc files it
read (size and modified time) and the source of every module that builds one.
Edit the disc or the code and the key changes, so a stale scene is never
served; there is nothing to invalidate by hand.

Kept in the system temp folder, newest CACHE_KEEP files, so it never grows
without bound and never lands in the project.
"""
import hashlib
import os
import pickle
import shutil
import sys
import tempfile

CACHE = os.path.join(tempfile.gettempdir(), "tomba2-scene-cache")
# A kept scene has no `world` - the simulation itself is not carried over -
# so anything that wants to look at the actors turns this off first.
enabled = True
# Edit mode's five scenes a level (each save and their merge) for every playable
# area fit at once, with Simulation's beside them. The old 64-entry limit evicted early areas while a translation project
# was still being explored, turning an exact result back into a cold load.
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
        # A built exe carries no sources: the exe itself is the code.
        _code = hashlib.sha1(_stamp(sys.executable).encode()).hexdigest()[:16]
    if _code is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        parts = []
        parts += [_stamp(os.path.join(root, "gui", *name)) for name in (
            ("level", "level_scene.py"), ("i18n", "__init__.py"))]
        for folder in ("functions", "game", "formats", "psx"):
            for base, _dirs, names in os.walk(os.path.join(root, folder)):
                if "__pycache__" in base:
                    continue
                parts += [_stamp(os.path.join(base, n))
                          for n in sorted(names) if n.endswith(".py")]
        # Each build's address map decides what its code runs as.
        maps = os.path.join(root, "decomp", "builds")
        if os.path.isdir(maps):
            parts += [_stamp(os.path.join(maps, n)) for n in sorted(os.listdir(maps))]
        _code = hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]
    return _code


def key(*parts):
    """A name for the scene these inputs build. A part that names a file is
    keyed by its size and modified time, so editing the disc loads afresh."""
    stamps = [_stamp(p) if isinstance(p, str) and os.path.isfile(p) else str(p)
              for p in parts]
    return (hashlib.sha1("|".join(stamps).encode()).hexdigest()[:24]
            + "-" + _code_stamp())


def read(name):
    """The scene's state dict, or None."""
    if not enabled:
        return None
    path = os.path.join(CACHE, name + ".pickle")
    try:
        with open(path, "rb") as f:
            return pickle.load(f)
    except (OSError, pickle.PickleError, AttributeError, EOFError, ValueError, ImportError):
        return None        # ImportError: kept by another numpy version


def kept(name):
    """Is there a scene under `name`, without reading it?"""
    return enabled and os.path.exists(os.path.join(CACHE, name + ".pickle"))


def write(name, state):
    """Keep this state under `name`, quietly doing nothing if it can't be."""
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
