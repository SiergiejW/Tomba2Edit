"""The working files of the levels a project adds (game/new_levels.py).

Their overlays live inside TOMBA2.DAT. While a project is open each one is a file of its own, under
its template's name so everything that goes by name still works, with MAIN.EXE beside it the way
that level sees it. Edits to that MAIN.EXE are sorted into what everyone shares and what is the
level's own when they are written."""
import os
from pathlib import Path
import tempfile

from game import new_levels, town_clone

_VIEWS = {}         # view of MAIN.EXE -> (MAIN.EXE, overlay)
_STAMPS = {}        # overlay -> what its view was made from
_OWN = {}           # overlay -> its page


class LevelFiles:
    def __init__(self, dat):
        self.dat = Path(dat)
        self.paths = {}
        self._work = None

    def _stored(self, chunk):
        idx = self.dat.with_suffix('.IDX').read_bytes()
        where = new_levels.overlay_range(idx, chunk) if (chunk + 1) * 0x800 <= len(idx) else None
        if where is None:
            return None, b''
        with self.dat.open('rb') as stream:
            stream.seek(where[0])
            return where[0], stream.read(where[1] - where[0])

    def overlay(self, chunk):
        """The file of level `chunk`'s overlay, or None."""
        if chunk not in self.paths:
            _at, data = self._stored(chunk)
            if new_levels.is_level(data):
                area = new_levels.template_area(data)
            elif town_clone.side(data) == 1:
                area = town_clone.template_area(data)
            else:
                return None
            if self._work is None:
                self._work = tempfile.TemporaryDirectory(prefix='tomba-levels-')
            folder = Path(self._work.name) / f'LEVEL_{chunk:02X}'
            folder.mkdir()
            path = folder / new_levels.overlay_name(area)
            path.write_bytes(data)
            self.paths[chunk] = str(path)
            _OWN[str(path)] = chunk
        return self.paths[chunk]

    def edits(self):
        """What a repack needs to put the changed ones back."""
        out = []
        for chunk, path in self.paths.items():
            at, stored = self._stored(chunk)
            edited = Path(path).read_bytes()
            if at is not None and edited != stored:
                out.append({'trail': at, 'data': edited})
        return out

    def close(self):
        for path in self.paths.values():
            _OWN.pop(path, None)
            _STAMPS.pop(path, None)
            _VIEWS.pop(os.path.join(os.path.dirname(path), 'MAIN.EXE'), None)
        self.paths.clear()
        if self._work is not None:
            self._work.cleanup()
            self._work = None


def own(path):
    """The page of a new level's overlay file, None for the game's own files."""
    return _OWN.get(str(path))


def main_of(path):
    """The shared MAIN.EXE behind a level's view of it."""
    return _VIEWS.get(str(path), (path,))[0]


def exe_for(exe_path, overlay_path):
    """MAIN.EXE as the level at `overlay_path` sees it; the shared one for the game's own levels."""
    main = main_of(exe_path)
    if not main or own(overlay_path) is None:
        return main
    overlay_path = str(overlay_path)

    def stamp(path):
        found = os.stat(path)
        return str(path), found.st_mtime_ns, found.st_size

    made_from = stamp(main), stamp(overlay_path)
    view = os.path.join(os.path.dirname(overlay_path), 'MAIN.EXE')
    if _STAMPS.get(overlay_path, (None,))[0] != made_from:
        data = Path(overlay_path).read_bytes()
        level = new_levels.is_level(data)
        if level:
            made = new_levels.view(Path(main).read_bytes(), data)
            if not os.path.isfile(view) or Path(view).read_bytes() != made:
                Path(view).write_bytes(made)
            _VIEWS[view] = str(main), overlay_path
        _STAMPS[overlay_path] = made_from, level
    return view if _STAMPS[overlay_path][1] else main


def shared(files):
    """`files` ({path: bytes}) as they go to disk: a level's MAIN.EXE taken apart."""
    out = dict(files)
    for view in [path for path in files if str(path) in _VIEWS]:
        main, overlay = _VIEWS[str(view)]
        edited = out.pop(view)
        out[main], out[overlay] = new_levels.split(
            edited, out.get(main) or Path(main).read_bytes(), out.get(overlay) or Path(overlay).read_bytes())
    return out


def key(path):
    """A name for `path` no other project file has."""
    chunk = own(path)
    return os.path.basename(path) if chunk is None else f'LEVEL_{chunk:02X}/{os.path.basename(path)}'
