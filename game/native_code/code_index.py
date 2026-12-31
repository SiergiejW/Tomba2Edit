"""What the decompiled C of an overlay is connected to: its routines, who
calls whom, and which assets a routine names by a constant.

Everything is read out of the export (decomp_view) by pattern - nothing here
is a written description. SOP and OPN are not in the export; theirs comes from
2Tombi2Decomp. US retail only, like both."""

import re

from game.native_code import decomp_view as dv
from game.native_code import local_names
from game.native_code import matching_sources

# call -> (argument position, kind). Only a constant in that position counts:
# an expression (uVar5) names no asset until the game runs.
ASSET_CALLS = {
    'f_SetTombaAnimationIfChanged': (1, 'Tomba animation'),
    'f_SetActorAnimation': (1, 'Animation'),
    'f_SetActorAnimationIfChanged': (1, 'Animation'),
    'f_SetActorModelResources': (1, 'Model'),
    'f_SetActorPartModel': (1, 'Model'),
    'f_PlaySoundEffect': (0, 'Sound effect'),
    'f_SpawnTransientEffect': (0, 'Effect'),
    'f_SpawnTransientEffectAtFixedPosition': (0, 'Effect'),
    'f_LoadResourceChunkIntoGroup': (0, 'Area file'),
    'f_LoadIndexedAreaPoolResource': (0, 'Area file'),
    'f_StartIndexedAreaPoolLoad': (0, 'Area file'),
    'f_LoadIndexedDiscResource': (1, 'Disc file'),
    'f_SpawnPersistentPickupPlacementTable': (0, 'Pickup table'),
}
_CALL = re.compile(r'\b([A-Za-z_]\w*)\s*\(')
_NOT_CALLS = {'if', 'while', 'for', 'switch', 'return', 'sizeof'}
_cache = {}


_ANCHOR = re.compile(r'FUN_(?:([A-Z0-9]+)__)?[0-9a-f]{8}')
_UPSTREAM = re.compile(r'func_(80[0-9A-Fa-f]{6})')


def _images():
    """{routine: the image it is in}. The export lists one image after another,
    so a name of no known image is in the one around it."""
    if 'images' not in _cache:
        dv._load()
        names, out, here = list(dv._index), {}, 'MAIN'
        at = [
            (n, m[1] or 'MAIN')
            for n, m in ((n, _ANCHOR.fullmatch(name)) for n, name in enumerate(names))
            if m
        ]
        for (n, tag), (stop, following) in zip([(0, 'MAIN')] + at, at + [(len(names), None)]):
            here = tag
            for name in names[n:stop]:
                if (
                    following not in (tag, None)
                    and not _ANCHOR.fullmatch(name)
                    and any(
                        name in known(following) and name not in known(tag)
                        for known in (dv._overlay_names, matching_sources.symbols)
                    )
                ):
                    here = following  # past the border already
                out[name] = here
        _cache['images'] = out
    return _cache['images']


def _outside(tag):
    """{name: lines} of the routines of an image the export lacks."""
    key = ('outside', tag)
    if key not in _cache:
        _cache[key] = (
            {}
            if tag is None or tag in _images().values()
            else {name: body.split('\n') for name, body in matching_sources.functions(tag).values()}
        )
    return _cache[key]


def _rows(name, tag=None):
    """The routine's lines as shown, or None. `tag`: the image being read."""
    own = _outside(tag).get(name)
    if own is not None:
        return own
    dv._load()
    start = dv._index.get(name)
    if start is None:
        return None
    end = start
    while end < len(dv._lines) and dv._lines[end] != '}':
        end += 1
    return [l for l in dv._lines[start : end + 1] if not l.startswith('// WARNING')]


def _address(name, tag):
    m = re.fullmatch(r'FUN_(?:\w+?__)?([0-9a-fA-F]{8})', name)
    if m:
        return int(m[1], 16)
    return dv._overlay_names(tag).get(name) or matching_sources.symbols(tag).get(name)


def routines(tag):
    """[(name, address or None)] of the routines overlay `tag` defines, by address."""
    key = ('routines', tag)
    if key not in _cache:
        found = [(name, _address(name, tag)) for name, image in _images().items() if image == tag] or [
            (name, at) for at, (name, _body) in matching_sources.functions(tag).items()
        ]
        place, last = {}, 0  # one of no known address stays behind the one before it
        for name, at in found:
            place[name] = last = at or last
        _cache[key] = sorted(found, key=lambda r: place[r[0]])
    return _cache[key]


def text(name, tag=None):
    rows = _rows(name, tag)
    return None if rows is None else local_names.readable(dv._defined('\n'.join(rows)))


def _resolve(name, outside):
    """What a called name goes by here: 2Tombi2Decomp calls MAIN.EXE's by address."""
    if name in outside or name in dv._index:
        return name
    m = _UPSTREAM.fullmatch(name)
    found = m and dv.function_name('MAIN', int(m[1], 16))
    return found if found in dv._index else None


def callees(name, tag=None):
    """Routines `name` calls that have their C here, first call first."""
    rows = _rows(name, tag)
    if rows is None:
        return []
    out, outside = [], _outside(tag)
    head = next((n for n, line in enumerate(rows) if not line.startswith('//')), 0)
    for line in rows[head + 1 :]:
        for m in _CALL.finditer(line):
            callee = None if m[1] in _NOT_CALLS else _resolve(m[1], outside)
            if callee and callee != name and callee not in out:
                out.append(callee)
    return out


def callers(tag):
    """{routine: [routines of `tag` that call it]}."""
    key = ('callers', tag)
    if key not in _cache:
        out = {}
        for name, _ in routines(tag):
            for callee in callees(name, tag):
                out.setdefault(callee, []).append(name)
        _cache[key] = out
    return _cache[key]


def _split_args(s):
    args, depth, cur = [], 0, ''
    for ch in s:
        if ch in '([':
            depth += 1
        elif ch in ')]':
            if depth == 0:
                break
            depth -= 1
        if ch == ',' and depth == 0:
            args.append(cur.strip())
            cur = ''
        else:
            cur += ch
    args.append(cur.strip())
    return args


def _constant(arg):
    arg = re.sub(r'^\((?:u?(?:int|short|char|byte)|ushort|uchar|schar)\)\s*', '', arg)
    if re.fullmatch(r'-?(0x[0-9a-fA-F]+|\d+)', arg):
        return int(arg, 0)
    if re.fullmatch(r"'\\0'", arg):
        return 0
    return None


def assets(name, tag=None):
    """[(kind, number, line within the routine)] named by constant, in code order."""
    out = []
    for n, line in enumerate(_rows(name, tag) or ()):
        for m in _CALL.finditer(line):
            spec = ASSET_CALLS.get(m[1])
            if spec is None:
                continue
            args = _split_args(line[m.end() :])
            if spec[0] < len(args):
                value = _constant(args[spec[0]])
                if value is not None and (spec[1], value) not in [(k, v) for k, v, _ in out]:
                    out.append((spec[1], value, n))
    return out


_SET_TOMBA = re.compile(r'\bf_SetTombaAnimation(?:IfChanged)?\s*\([^,]+,\s*(0x[0-9a-fA-F]+|\d+)\s*[,)]')


def tomba_animation_users():
    """{animation id: {routine: calls}} for every constant id the game hands
    f_SetTombaAnimation[IfChanged], with the routine that does it. Ids chosen
    by a variable or a table are not in it."""
    if 'tomba' not in _cache:
        import bisect

        dv._load()
        starts = sorted((line, name) for name, line in dv._index.items())
        at = [s[0] for s in starts]
        out = {}
        for n, line in enumerate(dv._lines):
            m = _SET_TOMBA.search(line)
            if m:
                i = bisect.bisect_right(at, n) - 1
                if i >= 0:
                    who = out.setdefault(int(m[1], 0), {})
                    who[starts[i][1]] = who.get(starts[i][1], 0) + 1
        _cache['tomba'] = out
    return _cache['tomba']
