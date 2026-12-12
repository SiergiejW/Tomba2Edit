"""What the decompiled C of an overlay is connected to: its routines, who
calls whom, and which assets a routine names by a constant.

Everything is read out of the export (decomp_view) by pattern - nothing here
is a written description. US retail only, like the export."""
import re

from game import decomp_view as dv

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


def _body(name):
    dv._load()
    start = dv._index.get(name)
    if start is None:
        return None
    end = start
    lines = dv._lines
    while end < len(lines) and lines[end] != '}':
        end += 1
    return start, end


def _address(name, tag):
    m = re.fullmatch(r'FUN_(\w+?)__([0-9a-fA-F]{8})', name)
    if m:
        return int(m[2], 16)
    return dv._overlay_names(tag).get(name) or dv._overlay_names('MAIN').get(name)


def routines(tag):
    """[(name, address or None)] of the routines overlay `tag` defines, by address."""
    key = ('routines', tag)
    if key not in _cache:
        dv._load()
        own = dv._overlay_names(tag)
        found = []
        for name in dv._index:
            if name.startswith(f'FUN_{tag}__') or name in own:
                found.append((name, _address(name, tag)))
        found.sort(key=lambda r: (r[1] is None, r[1] or 0, r[0]))
        _cache[key] = found
    return _cache[key]


def text(name):
    span = _body(name)
    if span is None:
        return None
    rows = [l for l in dv._lines[span[0]:span[1] + 1] if not l.startswith('// WARNING')]
    return dv._defined('\n'.join(rows))


def callees(name):
    """Routines `name` calls that the export defines, first call first."""
    span = _body(name)
    if span is None:
        return []
    out = []
    for line in dv._lines[span[0] + 1:span[1]]:
        for m in _CALL.finditer(line):
            callee = m[1]
            if callee not in _NOT_CALLS and callee != name and callee in dv._index and callee not in out:
                out.append(callee)
    return out


def callers(tag):
    """{routine: [routines of `tag` that call it]}."""
    key = ('callers', tag)
    if key not in _cache:
        out = {}
        for name, _ in routines(tag):
            for callee in callees(name):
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


def assets(name):
    """[(kind, number, line within the routine)] named by constant, in code order."""
    span = _body(name)
    if span is None:
        return []
    out = []
    rows = [l for l in dv._lines[span[0]:span[1] + 1] if not l.startswith('// WARNING')]
    for n, line in enumerate(rows):
        for m in _CALL.finditer(line):
            spec = ASSET_CALLS.get(m[1])
            if spec is None:
                continue
            args = _split_args(line[m.end():])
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
