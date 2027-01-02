"""What the decompiled C of an overlay is connected to: its routines, who
calls whom, and which assets a routine names by a constant.

Everything is read out of the export (decomp_view) by pattern - nothing here
is a written description. SOP and OPN are not in the export; theirs comes from
2Tombi2Decomp. US retail only, like both."""

import ast
from functools import lru_cache
import re

from game.native_code import decomp_view as dv
from game.native_code import local_names
from game.native_code import matching_sources
import resources

# call -> (argument position, kind). Only a constant in that position counts:
# an expression (uVar5) names no asset until the game runs.
ASSET_CALLS = {
    'f_SetTombaAnimationIfChanged': (1, 'Tomba animation'),
    'f_SetTombaAnimation': (1, 'Tomba animation'),
    'f_StartTombaScriptedAnimation': (1, 'Tomba animation'),
    'f_StartActorSkeletalAnimation': (2, 'Animation'),
    'f_StartActorSkeletalAnimationBlend': (2, 'Animation'),
    'f_SetActorAnimation': (1, 'Animation'),
    'f_SetActorAnimationIfChanged': (1, 'Animation'),
    'f_SetActorModelResources': (1, 'Animation file'),
    'f_SetActorPartModel': (1, 'Model'),
    'f_InitializeSinglePartActorModel': (1, 'Model'),
    'f_PlaySoundEffect': (0, 'Sound effect'),
    'f_PlaySoundEffectWithPitchOffset': (0, 'Sound effect'),
    'f_SpawnTransientEffect': (0, 'Effect'),
    'f_SpawnTransientEffectAtFixedPosition': (0, 'Effect'),
    'f_SpawnFlaggedTransientEffectAtFixedPosition': (0, 'Effect'),
    'f_SpawnTransientEffectAtShortPosition': (0, 'Effect'),
    'f_SpawnMovingTransientEffectAtFixedPosition': (0, 'Effect'),
    'f_InitializeMultiPartActorModel': (2, 'Model'),
    'f_LoadResourceChunkIntoGroup': (0, 'Area file'),
    'f_LoadIndexedAreaPoolResource': (0, 'Area file'),
    'f_StartIndexedAreaPoolLoad': (0, 'Area file'),
    'f_LoadIndexedDiscResource': (1, 'Disc file'),
    'f_SpawnPersistentPickupPlacementTable': (0, 'Pickup table'),
    'f_PlaySequencedMusic': (0, 'Music'),
    'f_StartStreamedAudioTrack': (0, 'Song'),
    'f_ControlStreamedAudioTrack': (0, 'Song'),
    'f_QueueBackgroundTrackAfterFade': (0, 'Song'),
    'f_PlayOrStopVoiceLine': (0, 'Voice line'),
    'f_QueueResourceMessage': (0, 'Message'),
    **dict.fromkeys(('f_AddItemWithMessage', 'f_AddItemWithoutMessage', 'f_RemoveItemWithMessage', 'f_RemoveItemWithoutMessage',
                     'f_RemoveItemWithAltMessage', 'f_QueueItemMessage', 'f_FindConfiguredItemUseTarget'), (0, 'Item')),
    **dict.fromkeys(('f_StartEvent', 'f_UpdateEvent', 'f_CompleteEvent', 'f_GetEventAPReward'), (0, 'Event')),
    'f_UnlockWarpDestinationAndAreaDoor': (0, 'Level'),
}
NO_ASSET = {'Song': (0xFE, 0xFF), 'Music': (0xFF,)}  # numbers that stop what plays
_LEVEL = re.compile(r"\bsrc_CurrentArea\b[^=!&|]{0,3}[=!]= (0x[0-9a-fA-F]+|\d+|'(?:\\x?\w+|[^'])')")
_FILE = re.compile(r'(?<![&\w])DAT_(800ec[0-9a-f]{3}|800ed0[0-4][0-9a-f])\b(?!\)?\[)')
_WARP = re.compile(r'\bsrc_WarpDestination = (0x[0-9a-fA-F]+|\d+);')
_CALL = re.compile(r'\b([A-Za-z_]\w*)\s*\(')
_NOT_CALLS = {'if', 'while', 'for', 'switch', 'return', 'sizeof'}
_cache = {}


_UPSTREAM = re.compile(r'func_(80[0-9A-Fa-f]{6})')


def _outside(tag):
    """{name: lines} of the routines that only 2Tombi2Decomp has: all of SOP and OPN, some of the others."""
    key = ('outside', tag)
    if key not in _cache:
        mine = [name for image, name in dv.bodies() if image == tag]
        out = {}
        if tag:
            have = {_address(name, tag) for name in mine}
            for at, (name, body) in matching_sources.functions(tag).items():
                if at not in have and name not in mine:
                    out[name] = body.split('\n')
        _cache[key] = out
    return _cache[key]


def _rows(name, tag=None):
    """The routine's lines as shown, or None. `tag`: the image being read."""
    own = _outside(tag).get(name)
    if own is not None:
        return own
    start = dv.body_line(name, tag)
    if start is None:
        return None
    end = start
    while end < len(dv._lines) and dv._lines[end] != '}':
        end += 1
    return [l for l in dv._lines[start : end + 1] if not l.startswith('// WARNING')]


@lru_cache(maxsize=1)
def _own_addresses():
    """{(image, routine): address} where the C has a name at another address than the symbol lists."""
    out = {}
    try:
        with open(resources.bundled('data', 'labels', 'routine_addresses.tsv'), encoding='utf-8') as rows:
            for row in rows:
                if not row.startswith('#'):
                    image, name, address = row.split()
                    out[image, name] = int(address, 16)
        with open(resources.bundled('data', 'labels', 'library_parts.tsv'), encoding='utf-8') as rows:
            for row in rows:
                if not row.startswith('#'):
                    name, address, _owner = row.split()
                    out['MAIN', name] = int(address, 16)
    except OSError:
        pass
    return out


def _address(name, tag):
    if (tag, name) in _own_addresses():
        return _own_addresses()[tag, name]
    m = re.fullmatch(r'FUN_(?:\w+?__)?([0-9a-fA-F]{8})', name)
    if m:
        return int(m[1], 16)
    own = dv._overlay_names(tag).get(name)
    if own:
        return own
    at = matching_sources.symbols(tag).get(name)
    # 2Tombi2Decomp has some names at the address of another routine
    return None if at and (tag, f'FUN_{tag}__{at:08x}') in dv.bodies() else at


def routines(tag):
    """[(name, address or None)] of the routines overlay `tag` defines, by address."""
    key = ('routines', tag)
    if key not in _cache:
        found = [(name, _address(name, tag)) for image, name in dv.bodies() if image == tag]
        found += [(name, _address(name, tag)) for name in _outside(tag)]
        place, last = {}, 0  # one of no known address stays behind the one before it
        for name, at in found:
            place[name] = last = at or last
        _cache[key] = sorted(found, key=lambda r: place[r[0]])
    return _cache[key]


def text(name, tag=None):
    rows = _rows(name, tag)
    if rows is None:
        return None
    ends = ends_only(tag)
    if ends:
        rows = [f'{row}  // the end of this function' if n and any(m[1] in ends for m in _CALL.finditer(row)) else row
                for n, row in enumerate(rows)]
    return local_names.readable(dv._defined('\n'.join(rows)), tag)


def has_no_code(name, tag):
    """Whether the C of a routine only returns."""
    code = re.sub(r'//[^\n]*|/\*.*?\*/', '', '\n'.join(_rows(name, tag) or ()), flags=re.DOTALL)
    return ''.join(code.partition('{')[2].split()) in ('}', 'return;}')


@lru_cache(maxsize=None)
def ends_only(tag):
    """Pieces of MAIN.EXE's functions that Ghidra cut off and that only restore registers and return."""
    if tag != 'MAIN':
        return frozenset()
    from game.native_code import game_names  # it imports this module

    pieces = game_names.library_owners()
    return frozenset(name for name, _at in routines(tag) if has_no_code(name, tag)
                     and ('_Part' in game_names.shown(name, tag) if name in pieces
                          else game_names.shown(name, tag).endswith('_Rest') or 'caseD_' in name))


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
            if callee and callee != name and callee not in out and callee not in ends_only(tag):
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


def assets(name, tag=None, each=False):
    """[(kind, number, line within the routine)] named by constant, in code order. Each asset is listed
    once, or with `each` at every place."""
    out = []
    for n, line in enumerate(_rows(name, tag) or ()):
        for m in _CALL.finditer(line):
            spec = ASSET_CALLS.get(m[1])
            if spec is None:
                continue
            args = _split_args(line[m.end() :])
            if spec[0] < len(args):
                value = _constant(args[spec[0]])
                if value in NO_ASSET.get(spec[1], ()):
                    continue
                if value is None and spec[1] == 'Model':
                    value = _file_slot(args[spec[0]])
                if value is not None and (each or (spec[1], value) not in [(k, v) for k, v, _ in out]):
                    out.append((spec[1], value, n))
        slots = [('Level file', (int(m[1], 16) - FILE_TABLE) // 4) for m in _FILE.finditer(line)] if n else []
        for kind, slot in slots:
            if 0 <= slot < 64 and ('Model', slot, n) not in out and (each or (kind, slot) not in [(k, v) for k, v, _ in out]):
                out.append((kind, slot, n))
        levels = [('Level', _character(m[1])) for m in _LEVEL.finditer(line)]
        levels += [('Level', int(m[1], 0) >> 8) for m in _WARP.finditer(line)]
        out += [(*level, n) for level in levels if each or level not in [(k, v) for k, v, _ in out]]
    return out


def _character(text):
    """The number that a C constant stands for: 0x0f or '\\x0f'."""
    return ord(ast.literal_eval(text.replace("'\\0'", "'\\x00'"))) if text[0] == "'" else int(text, 0)


# How many tables of effects there are, by the high byte of an effect number: table 0 is in MAIN.EXE,
# the others are in the overlays. An entry has 12 bytes and begins with the address of a routine.
EFFECT_TABLES = (
    0x800A20B4, 0x8014BD54, 0x8013882C, 0x801389E4, 0x8011BC4C, 0x80143C1C, 0x8014034C, 0x8014C868,
    0x80132DE0, 0x80145138, 0x8010E578, 0x8011EB94, 0x8011C09C, 0x8011DCB8, 0x8011CBD8, 0x8011CF0C,
    0x801208D4, 0x8010D5D8, 0x8010C65C, 0x8010CACC, 0x8010D8AC, 0x8011FC0C, 0x801158A0,
)


def effect_entry(number):
    """(image or None, address) of the table entry of an effect. None: the overlay of the open level."""
    table = number >> 8
    if not 0 <= table < len(EFFECT_TABLES):
        return None
    return (None if table else 'MAIN'), EFFECT_TABLES[table] + (number & 0xFF) * 12


def routine_at(address, image):
    """The routine of an image at an address of the US release, or None."""
    return next((name for name, at in routines(image) if at == address), None)


FILE_TABLE = 0x800ECF58  # one pointer for each file slot of the level


def _file_slot(text):
    """The file slot whose pointer a call is given, such as DAT_800ecf94, or None."""
    m = re.search(r'\bDAT_(800ec[0-9a-f]{3}|800ed0[0-4][0-9a-f])$', text.strip())
    slot = m and (int(m[1], 16) - FILE_TABLE) // 4
    return slot if m and 0 <= slot < 64 else None


def skeleton_of_model(name, tag, line):
    """(number of parts, address of the table that joins them) of the model that a call on this line of
    the routine builds, or None."""
    rows = _rows(name, tag) or ()
    text = ' '.join(rows[line : line + 3])
    m = re.search(r'\bf_InitializeMultiPartActorModel\s*\(', text)
    args = _split_args(text[m.end():]) if m else ()
    count = _constant(args[1]) if len(args) > 3 else None
    table = re.search(r'_(80[0-9a-f]{6})(?:_\d)?$', args[3].strip()) if count else None
    return (count, int(table[1], 16)) if table else None


def part_of_model(name, tag, line, slot=None):
    """The part of the model that this line of the routine names, or None. `slot`: that of a level file, whose
    offsets of the parts come after their number."""
    rows = _rows(name, tag) or ()
    if slot is not None:
        m = re.search(rf'DAT_{FILE_TABLE + 4 * slot:08x} \+ (0x[0-9a-f]+|\d+)\)', rows[line]) if line < len(rows) else None
        return int(m[1], 0) // 4 - 1 if m and int(m[1], 0) % 4 == 0 and int(m[1], 0) else None
    m = re.search(r'\bf_(?:SetActorPart|InitializeSinglePartActor)Model\s*\(', rows[line]) if line < len(rows) else None
    args = _split_args(rows[line][m.end():]) if m else ()
    return _constant(args[2]) if len(args) > 2 else None


_SET_TOMBA = re.compile(r'\bf_SetTombaAnimation(?:IfChanged)?\s*\([^,]+,\s*(0x[0-9a-fA-F]+|\d+)\s*[,)]')


def tomba_animation_users():
    """{animation id: {routine: calls}} for every constant id the game hands
    f_SetTombaAnimation[IfChanged], with the routine that does it. Ids chosen
    by a variable or a table are not in it."""
    if 'tomba' not in _cache:
        import bisect

        dv._load()
        starts = sorted((line, name) for name, line in dv._defs)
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
