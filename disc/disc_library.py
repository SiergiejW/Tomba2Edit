"""Lists the discs already sitting in the project's iso/ folder, so one can be picked from a menu.

Raw dumps are found through their .cue: the data track is the one marked MODE2/2352. Folders with
only extracted files (BIN/CD/MOVIE) are left out, because their voice track is not usable.
"""

import os
import resources

_EXTS = (".bin", ".img", ".car")

# A raw PSX data track is hundreds of megabytes. A smaller file with one of these names is something
# else, such as a .BIN overlay from an extracted CD folder.
_MIN_TRACK_SIZE = 50_000_000

# How deep under one top-level folder to look for a raw dump - some of
# the rips this project keeps nest one folder deeper than themselves
# (Fooname/Fooname/Foo (Track 1).bin), so 1 is not enough.
_MAX_DEPTH = 4

DEFAULT_ROOT = resources.beside_app("iso")


def _data_track_from_cue(cue_path):
    """The data track's own file, out of a .cue - the FILE line most
    recently seen before a MODE2/2352 TRACK line names it, so a
    multi-track dump (game data + CD audio) doesn't hand back the audio
    track by mistake. None if the cue has no such track, or can't be
    read at all."""
    from disc.source_disc import data_track, SourceDiscError

    try:
        return data_track(cue_path)
    except (SourceDiscError, OSError):
        return None


def _find_in(folder):
    """The best raw-dump data track under `folder`, or None.

    A .cue anywhere in the subtree wins outright, read for its own
    data track. Failing that (a dump with no cue at all), the largest
    big-enough .bin/.img is used, since that is overwhelmingly the
    data track over any CD-audio track beside it."""
    candidates = []
    for base, dirs, files in os.walk(folder):
        depth = base[len(folder) :].count(os.sep)
        if depth >= _MAX_DEPTH:
            dirs[:] = []
        for fname in files:
            full = os.path.join(base, fname)
            ext = os.path.splitext(fname)[1].lower()
            if ext == ".cue":
                track = _data_track_from_cue(full)
                if track and os.path.getsize(track) >= _MIN_TRACK_SIZE:
                    return track
            elif ext in _EXTS:
                try:
                    size = os.path.getsize(full)
                except OSError:
                    continue
                if size >= _MIN_TRACK_SIZE:
                    candidates.append((size, full))
    if not candidates:
        return None
    track1 = [
        c
        for c in candidates
        if "track 1" in os.path.basename(c[1]).lower() or "track01" in os.path.basename(c[1]).lower()
    ]
    return max(track1 or candidates)[1]


def find_discs(root=DEFAULT_ROOT):
    """[(label, path)]: one raw data track per top-level folder of `root`, labelled by the folder's
    name.
    """
    if not root or not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        if not os.path.isdir(folder):
            continue
        found = _find_in(folder)
        if found:
            out.append((name, found))
    return out
