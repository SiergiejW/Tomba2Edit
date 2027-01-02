"""The data that routines name, such as g_FireTrailData: where it is, which routines use it, and what the file
of the game has there. Also the structures, such as Tomba2PickupObject, with the places of their fields."""
from bisect import bisect_right
from functools import lru_cache
import json
from pathlib import Path
import re
import struct

from game.native_code import code_index, decomp_view, game_names, matching_sources
import resources

LONGEST = 0x400  # bytes that are shown
ROW = 16
RAM = range(0x80000000, 0x80200000)
SCRATCHPAD = range(0x1F800000, 0x1F800400)
_WORD = re.compile(r'\b[A-Za-z_]\w*')
_DATA = re.compile(r'_?(?:src|g|DAT|UNK|PTR|D)_\w+')
_COMMENT = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"', re.DOTALL)
_TEXT = re.compile(rb'[\x20-\x7e]{4,}\0')


@lru_cache(maxsize=None)
def _names(tag):
    """{name: address} of the data that image `tag` and MAIN.EXE name."""
    path, out = Path(resources.bundled('decomp', 'symbols_us.json')), {}
    own = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    for image in dict.fromkeys(('MAIN', tag)):
        out.update(matching_sources.symbols(image) or {})
        out.update({name: place[1] for name, place in own.items()
                    if isinstance(place, list) and len(place) == 2 and place[0] == image})
        out.update({name: address for address, name in game_names._lists().get(image, {}).items()
                    if image == tag or address < game_names.OVERLAY or address >= 0x80150000})
        out.update({old: out[name] for old, name in game_names._WRONG_DATA.get(image, {}).items() if name in out})
    return {name: address for name, address in out.items() if not name.startswith(('f_', 'FUN_', 'NotCode_'))}


def address_of(word, tag):
    """The address of the data that a word of the code names, or None."""
    found = game_names._ADDRESS.fullmatch(word)
    if found and not word.lstrip('_').startswith(('FUN_', 'SUB_', 'func_', 'handler_', 'inl_')):
        address = int(found[3], 16) + int(found[4] or 0)
    else:
        names = _names(tag)
        address = names.get(word, names.get(word.lstrip('_')))
    return address if address and (address in RAM or address in SCRATCHPAD) else None


def is_data(word, tag):
    """Whether a word of the code names data. The code has some variables without their address."""
    return bool(_DATA.fullmatch(word)) and word != 'PTR_AT' or address_of(word, tag) is not None


def name_of(address, tag):
    return game_names.name_at(address, tag) or _by_address(tag).get(address) or f'DAT_{address:08x}'


@lru_cache(maxsize=None)
def _by_address(tag):
    return {address: name for name, address in _names(tag).items()}


@lru_cache(maxsize=None)
def _routines(tag):
    """{address: routine} of an image and MAIN.EXE."""
    return {at: name for image in dict.fromkeys(('MAIN', tag)) for name, at in code_index.routines(image) if at}


@lru_cache(maxsize=None)
def _users(tag):
    """{address, or the name if it is unknown: [routine]} of the data that the routines of image `tag` name."""
    out, known = {}, {}
    for name, _at in code_index.routines(tag):
        rows = code_index._rows(name, tag) or ()
        for word in dict.fromkeys(_WORD.findall(_COMMENT.sub(' ', '\n'.join(rows)))):
            if word not in known:
                known[word] = address_of(word, tag) or (word if is_data(word, tag) else None)
            if known[word]:
                out.setdefault(known[word], []).append(name)
    return {address: list(dict.fromkeys(names)) for address, names in out.items()}


def users(address, tag):
    """The routines of image `tag`, then those of MAIN.EXE, that name the data at an address, or of a name."""
    found = [name for image in dict.fromkeys((tag, 'MAIN')) for name in _users(image).get(address, ())]
    return list(dict.fromkeys(found))


@lru_cache(maxsize=None)
def _starts(tag):
    return sorted(at for at in {*_by_address(tag), *_routines(tag), *_users(tag), *_users('MAIN')} if isinstance(at, int))


def size(address, tag):
    """Bytes up to the next thing that has a name or is used."""
    starts = _starts(tag)
    n = bisect_right(starts, address)
    return min(starts[n] - address, LONGEST) if n < len(starts) else LONGEST


_STRUCT = re.compile(r'(?:struct|union) (\w+) \{')
_FIELD = re.compile(r'\s+(?P<type>(?:struct |enum )?[\w ]+?) ?(?P<stars>\**) ?(?P<name>\w+)(?P<count>(?:\[\d+\])*);\s*(?P<note>//.*)?')
_UNNAMED = re.compile(r'field_?\d*_0x([0-9a-f]+)$')
_SIZES = {'undefined': 1, 'uchar': 1, 'char': 1, 'byte': 1, 'bool': 1, 'undefined1': 1, 'u_char': 1, 'u8': 1, 's8': 1,
          'short': 2, 'ushort': 2, 'undefined2': 2, 'word': 2, 'u_short': 2, 'u16': 2, 's16': 2}


@lru_cache(maxsize=1)
def _structures():
    """{name: [lines]} of the definitions in the decompiled code."""
    out, name = {}, None
    decomp_view.bodies()
    for line in decomp_view._lines:
        start = _STRUCT.match(line)
        if start:
            name = start[1]
            out[name] = []
        if name:
            out[name].append(line)
            if line.startswith('}'):
                name = None
    return out


@lru_cache(maxsize=None)
def fields(structure):
    """[(offset, size, declaration, name, note)] of a structure."""
    out, at = [], 0
    known = matching_sources.structures().get(structure, ()) if len(_structures().get(structure, ())) <= 2 else ()
    for at, label, note in known:
        kind, name = label.split()[-2 if '*' not in label else 0], re.search(r'(\w+)(?:\[\w+\])*$', label)
        size = 4 if '*' in label else _SIZES.get(kind) or (
            size_of(kind) if kind != structure and is_structure(kind) else 4)
        for count in re.findall(r'\[(\w+)\]', label):
            size *= int(count, 0) if count[0].isdigit() else 1
        out.append((at, size, label, name[1] if name else label, note and f'// {note}'))
    for line in _structures().get(structure, ())[1:-1]:
        found = _FIELD.match(line)
        if not found:
            continue
        kind = found['type'].split()[-1]
        size = 4 if found['stars'] else _SIZES.get(kind) or kind in _structures() and size_of(kind) or 4
        known = _UNNAMED.search(found['name'])
        at = int(known[1], 16) if known else at + (-at % min(size, 4) if kind not in _structures() or found['stars'] else 0)
        for count in re.findall(r'\d+', found['count']):
            size *= int(count)
        label = f"{found['type']} {found['stars']}{found['name']}{found['count']}"
        out.append((at, size, label, found['name'], found['note'] or ''))
        at += size
    return tuple(out)


def size_of(structure):
    found = fields(structure)
    return found[-1][0] + found[-1][1] if found else 0


def is_structure(word):
    return word in matching_sources.structures() or len(_structures().get(word, ())) > 2


def structure_listing(name):
    """(lines, {line: [(start, end, name of another structure)]}, {offset: line})."""
    lines, links, places = [_structures()[name][0] if name in _structures() else f'struct {name} {{'], {}, {}
    for at, size, label, field, note in fields(name):
        kind = label.split()[0]
        if kind == 'undefined' and _UNNAMED.search(field) and places and lines[-1].endswith('// unknown'):
            first = lines[-1].split()[0].split('..')[0]
            lines[-1] = f'  {first}..{at + size - 1:03X}  // unknown'
        elif kind == 'undefined' and _UNNAMED.search(field):
            lines.append(f'  {at:03X}  // unknown')
        else:
            lines.append(f'  {at:03X}  {label};{"  " + note if note else ""}')
            for word in _WORD.finditer(label):
                if is_structure(word[0]):
                    links[len(lines) - 1] = [(7 + word.start(), 7 + word.end(), word[0])]
        places.update(dict.fromkeys(range(at, at + size), len(lines) - 1))
    return lines + ['}'], links, places


@lru_cache(maxsize=None)
def structure_users(name, tag):
    """The routines of image `tag`, then those of MAIN.EXE, whose code names a structure."""
    word = re.compile(rf'\b{name}\b')
    return [other for image in dict.fromkeys((tag, 'MAIN')) for other, _at in code_index.routines(image)
            if any(map(word.search, code_index._rows(other, image) or ()))]


_ACCESS = re.compile(r'(?:\b(\w+)|\((\w+) \*\)\w+\))->(\w+)((?: /\* field_0x[0-9a-f]+)?)')
_DECLARED = re.compile(r'\b(\w+) \*(\w+)\b')


def field_links(lines):
    """{line: [(start, end, structure, offset)]} of the fields of known structures in the code of a routine."""
    kinds, out = {}, {}
    for line in lines:
        kinds.update({name: kind for kind, name in _DECLARED.findall(line) if is_structure(kind)})
    for n, line in enumerate(lines):
        for found in _ACCESS.finditer(line):
            kind = kinds.get(found[1]) if found[1] else found[2]
            if not kind or not is_structure(kind):
                continue
            there = re.search(r'field_0x([0-9a-f]+)', found[4]) or _UNNAMED.search(found[3])
            at = int(there[1], 16) if there else next((f[0] for f in fields(kind) if f[3] == found[3]), None)
            if at is not None and at < size_of(kind) and found[3] not in ('u8', 'u16', 'u32'):
                out.setdefault(n, []).append((*found.span(3), kind, at))
    return out


def listing(address, tag, data):
    """(lines, {line: [(start, end, target)]}) of the bytes at an address. A pointer to something known has a line
    of its own, and its target is the name of a routine or an address."""
    lines, links, at, row = [], {}, 0, b''

    def finish():
        nonlocal row
        if row:
            whole = [str(value) for value in struct.unpack(f'<{len(row) // 2}h', row[: len(row) // 2 * 2])]
            lines.append(f'{address + at - len(row):08X}  {row.hex(" "):<{ROW * 3}} // {", ".join(whole) or row[0]}')
            row = b''

    while at < len(data):
        text = _TEXT.match(data, at) if (address + at) % 4 == 0 or not row else None
        target = None
        if (address + at) % 4 == 0 and at + 4 <= len(data):
            pointer = struct.unpack_from('<I', data, at)[0]
            target = _routines(tag).get(pointer) or (pointer if pointer in RAM and pointer in _by_address(tag) else None)
        if target:
            finish()
            label = game_names.shown(target, tag) if isinstance(target, str) else name_of(target, tag)
            start = f'{address + at:08X}  '
            links[len(lines)] = [(len(start) + 1, len(start) + 1 + len(label), target)]
            lines.append(f'{start}&{label}')
            at += 4
        elif text:
            finish()
            lines.append(f'{address + at:08X}  "{text[0][:-1].decode("ascii")}"')
            at = text.end()
        else:
            row += data[at : at + 1]
            at += 1
            if len(row) == ROW:
                finish()
    finish()
    return lines, links
