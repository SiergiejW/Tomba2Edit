"""Which routines lead to a routine: the ones that call it, install it as an actor's update routine,
or use a script or table that contains its address. The BINs tab uses this to find the actor of a
routine in the level editor. The addresses are those of US retail, like the code."""

from bisect import bisect_right
from collections import deque
from functools import lru_cache
from pathlib import Path
import re
import struct

import numpy as np

from game.builds import game_build
from game.native_code import code_index
import resources

OVERLAY = 0x80108F9C
PAIR = 200  # the most instructions between a lui and its addiu
JR_RA = (0x03E00008).to_bytes(4, 'little')
BLOCK = 0x800  # the longest script or table that is searched back to its start
_WORD = re.compile(r'\b[A-Za-z_]\w*|\b0x80[0-9a-f]{6}\b')
_PLACE = re.compile(r'_?(?:LAB|DAT|UNK|PTR(?:_\w+?)?)_(?:[A-Z0-9]+__)?(80[0-9a-f]{6})(?:_(\d))?|(0x80[0-9a-f]{6})')


def playable():
    """{(image, routine): how Play Routine runs it} of the routines that show something in the release in use."""
    return _playable_in(game_build.current().name)


@lru_cache(maxsize=None)
def _playable_in(release):
    missing = _missing().get(release, ())
    return {key: way for key, (way, _actor) in _playable_rows().items() if key not in missing}


def is_missing(image, name):
    """Whether the routine has a preview, but not in the release in use."""
    return (image, name) in _missing().get(game_build.current().name, ())


@lru_cache(maxsize=None)
def _missing():
    """{release: {(image, routine)}} of the previews that a release does not have: the demos, for example, lack
    many actors."""
    out = {}
    for release, *node in _rows('previews_missing_in_releases.tsv'):
        out.setdefault(release, set()).add(tuple(node))
    return out


def _rows(file):
    path = Path(resources.bundled('data', 'labels', file))
    lines = path.read_text(encoding='utf-8').splitlines() if path.is_file() else ()
    return [line.split('\t') for line in lines if line and line[0] != '#']


def runs(image, name):
    """Whether a preview runs the routine, and not only an asset that it names."""
    return playable().get((image, name), 'asset') != 'asset'


def shown_with(image, name):
    """The actor for a routine as routine_run.written gives it, or '' if any search finds one or the release
    in use lacks it."""
    return '' if is_missing(image, name) else _playable_rows().get((image, name), ('', ''))[1]


@lru_cache(maxsize=None)
def without_preview():
    """{(image, routine): why} of the routines that scripts/find_playable_routines.py found nothing to show for:
    'unused' (nothing calls it), 'situation' (its code shows or plays something, but in no situation that was
    tried), or 'nothing' and 'unseen' (running it changed no picture or sound)."""
    return {(image, name): why for image, name, why in _rows('routines_without_preview.tsv')}


@lru_cache(maxsize=None)
def _playable_rows():
    """{(image, routine): (way, actor)}"""
    return {(image, name): (way, *actor, '')[:2] for image, name, way, *actor in _rows('playable_routines.tsv')}


def is_unused(programs, own, address):
    """Whether a routine of program `own`, loaded at OVERLAY, starts after the end of another one and no
    program refers to it."""
    at = address - OVERLAY
    after_return = at >= 8 and own[at - 8 : at - 4] == JR_RA
    return after_return and not any(is_referenced(data, address) for data in programs)


def is_referenced(data, address):
    """Whether program `data` calls `address`, jumps to it, or points to it."""
    target = (address & 0x0FFFFFFF) >> 2
    words = np.frombuffer(data, '<u4', len(data) // 4)
    return bool(np.isin(words, (0x0C000000 | target, 0x08000000 | target)).any()) or is_pointed_to(data, address)


def is_pointed_to(data, address):
    """Whether program `data` contains `address` as a pointer or a lui/addiu pair, as it does for the
    routine of an actor."""
    words = np.frombuffer(data, '<u4', len(data) // 4)
    if (words == address).any():
        return True
    lui = 0x3C000000 | (address + 0x8000) >> 16 & 0xFFFF
    for at in np.nonzero((words >> 26 == 9) & (words & 0xFFFF == address & 0xFFFF))[0]:
        if (words[max(0, at - PAIR) : at] & 0xFC00FFFF == lui).any():
            return True
    return False


@lru_cache(maxsize=None)
def _routines(image):
    """({name}, {address: name}) of an image."""
    rows = code_index.routines(image)
    return {name for name, _ in rows}, {at: name for name, at in rows if at}


@lru_cache(maxsize=None)
def _mentions(image):
    """({(image, name): routines that mention it}, {data address: routines that use it}) in an image."""
    names, by_address = _routines(image)
    main_names, main_addresses = _routines('MAIN')
    routines, data = {}, {}
    for user in names:
        rows = code_index._rows(user, image) or ()
        head = next((n for n, line in enumerate(rows) if line == '{'), 0)
        for word in set(_WORD.findall('\n'.join(rows[head:]))):
            if word in names:
                found = image, word
            elif word in main_names:
                found = 'MAIN', word
            else:
                m = _PLACE.fullmatch(word)
                if not m:
                    continue
                at = int(m[3], 16) if m[3] else int(m[1], 16) + int(m[2] or 0)
                if at in by_address:
                    found = image, by_address[at]
                elif at in main_addresses:
                    found = 'MAIN', main_addresses[at]
                else:
                    data.setdefault(at, set()).add(user)
                    continue
            if found != (image, user):
                routines.setdefault(found, set()).add(user)
    return routines, data


def _places(program, address):
    """The addresses in `program` that hold `address`. Scripts hold them at any even offset."""
    word, at = struct.pack('<I', address), -1
    while (at := program.find(word, at + 1)) >= 0:
        if at % 2 == 0:
            yield OVERLAY + at


def _users_of_data(image, program, address):
    """The routines that use the script or table in which `address` is stored."""
    used = _mentions(image)[1]
    end = OVERLAY + len(program)
    pointed = {at for (at,) in struct.iter_unpack('<I', program[: len(program) & ~3]) if OVERLAY <= at < end}
    starts = sorted({at for at in used if OVERLAY <= at < end} | (pointed - set(_routines(image)[1])))
    out, seen, waiting = set(), {address}, [address]
    while waiting:
        for place in _places(program, waiting.pop()):
            n = bisect_right(starts, place) - 1
            if n < 0 or place - starts[n] > BLOCK or starts[n] in seen:
                continue
            seen.add(starts[n])
            out |= used.get(starts[n], set())
            waiting.append(starts[n])
    return out


def ways(image, name, actors, overlay, program=None):
    """[path] from each member of `actors` that leads to routine `name` of `image` to that routine,
    without looking past the first actor on each way. actors: {(image, routine name)}. overlay: the
    image of the level. program: its bytes, to search scripts and tables too. A path is a list of
    (image, routine name). If `actors` is None, the paths start at the routines nothing else calls."""
    found, start = [], (image, name)
    after, waiting = {start: None}, deque([start])

    def path(node):
        out = []
        while node is not None:
            out.append(node)
            node = after[node]
        return out

    while waiting:
        node = waiting.popleft()
        if actors is not None and node in actors:
            found.append(path(node))
            continue
        users = set()
        for where in {node[0], overlay}:
            users |= {(where, user) for user in _mentions(where)[0].get(node, ())}
        address = code_index._address(node[1], node[0])
        if not users and program and address:
            users = {(overlay, user) for user in _users_of_data(overlay, program, address)}
        if not users and actors is None:
            found.append(path(node))
        for user in sorted(users - after.keys()):
            after[user] = node
            waiting.append(user)
    return found


def nearest(image, name, actors, overlay, program=None):
    """The members of `actors` that lead to a routine: the starts of ways()."""
    return [path[0] for path in ways(image, name, actors, overlay, program)]
