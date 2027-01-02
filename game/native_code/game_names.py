"""Names for the FUN_, LAB_ and DAT_ addresses in the decompiled C, applied when it is shown.

They come from scripts/ghidra/tomba2_names.tsv, the list that is also imported into Ghidra. The code
keeps its original names everywhere else: this module only changes text that is about to be displayed.
"""

from bisect import bisect_right
from functools import lru_cache
import json
from pathlib import Path
import re

from game.native_code import code_index, matching_sources
from game.native_code import decomp_view as dv
import resources

OVERLAY = 0x80108F9C  # where the overlays are loaded
_PATH = Path(resources.bundled('scripts', 'ghidra', 'tomba2_names.tsv'))
# FUN_A0E__80114720, LAB_A0C__80124548, DAT_1f80024c, func_80109450. LAB_A0E__80125062_2 is 2 bytes further.
_ADDRESS = re.compile(
    r'\b(_?)(?:FUN|LAB|DAT|UNK|SUB|func|handler|inl(?:_list\w*?)?|D|PTR(?:_[\w<>]+?)?)_(?:([A-Z0-9]+)__)?'
    r'(?:0x)?([0-9a-fA-F]{8})(?:_(\d)|(?:_[a-f0-9]{4}){1,2}|_([a-z]\w*))?\b(?:\._([123])_1_)?'
)

# Ghidra gives each detached switch arm a namespace in C but only its
# unqualified name in the index. The second caseD_0 belongs to another switch.
_CASES = {
    'switchD_8001caf8::caseD_0': 'f_UpdateArea0TiledBackgroundCase',
    'switchD_8001caf8::caseD_1': 'f_FinishTiledBackgroundSwitch',
    'switchD_8001dd00::caseD_0': 'f_HandleActorImpactCase',
    'switchD_8003d5c4::caseD_20': 'f_AdvancePrimitiveColorStream',
}
_CASE_NAMES = dict(zip(('caseD_0', 'caseD_1', 'caseD_0 (2)', 'caseD_20'), _CASES.values()))
_CASE = re.compile(r'\b(?:switchD_\w+::)?caseD_\w+\b')
# f_UpdateTombaLedgeHangAction selects an overlay using src_CurrentArea.
_LEDGE = {0x8010AC3C: 'A01', 0x801161EC: 'A04', 0x80114784: 'A06',
          0x801136C4: 'A08', 0x8010B42C: 'A0A', 0x8010CDA4: 'A0C'}
_CD_BRANCHES = {
    0x8008BB94: 'f_ReportCdDirectoryNotFound', 0x8008C0E0: 'f_ContinueCdDirectoryCache',
    0x8008CA44: 'f_ContinueCdReadOtherMode', 0x8008CA50: 'f_ContinueCdRead',
    0x8008DA1C: 'f_FinishStreamCdInterrupt', 0x8008D4BC: 'f_ResumeStreamCdEmulation',
}

_WORD = re.compile(r'\b[A-Za-z_]\w*\b')
_WRONG_DATA = {}  # {image: {a wrong name of data: the right one}}, filled by _lists()


@lru_cache(maxsize=1)
def _lists():
    out = {}
    try:
        for line in _PATH.read_text(encoding='utf-8').splitlines():
            image, address, kind, name, _source, *wrong = line.split('\t')
            out.setdefault(image, {})[int(address, 16)] = name
            if kind == 'data' and wrong:
                _WRONG_DATA.setdefault(image, {})[wrong[0]] = name
    except OSError:
        pass
    return out


@lru_cache(maxsize=None)
def _corrected(tag):
    """{name in the code: the name in the list}, where the two differ."""
    listed = _lists().get(tag, {})
    # An overlay also calls the routines of MAIN.EXE. A name it has itself comes first.
    main = {n: v for n, v in _corrected('MAIN').items() if (tag, n) not in dv.bodies()} if _is_overlay(tag) else {}
    upstream = {n: v for n, v in _upstream(tag).items() if n in code_index._outside(tag)}
    try:
        own = json.loads(Path(resources.bundled('decomp', 'symbols_us.json')).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        own = {}
    return main | upstream | library_parts(tag) | _WRONG_DATA.get(tag, {}) | {
        name: listed[at]
        for name, (image, at) in ((n, v) for n, v in own.items() if isinstance(v, list) and len(v) == 2)
        if image == tag and name.startswith('f_') and listed.get(at, name) != name
    }


def _is_overlay(tag):
    return bool(tag) and tag not in ('MAIN', 'BOOT')


@lru_cache(maxsize=None)
def _upstream(tag):
    """{name in 2Tombi2Decomp: the name in the list}, where the two differ."""
    out = {}
    for image in ('MAIN', tag) if _is_overlay(tag) else (tag,):
        listed = _lists().get(image, {})
        for name, at in matching_sources.symbols(image or '').items():
            out.pop(name, None)
            if listed.get(at, name) != name and not name.startswith('func_'):
                out[name] = listed[at]
    return out


@lru_cache(maxsize=None)
def library_owners():
    """{piece of a library function: (address, name of that function)}."""
    out = {}
    try:
        with open(resources.bundled('data', 'labels', 'library_parts.tsv'), encoding='utf-8') as rows:
            for row in rows:
                if not row.startswith('#'):
                    piece, address, owner = row.split()
                    out[piece] = int(address, 16), name_at(int(owner[5:], 16), 'MAIN') if owner.startswith('func_') else owner
    except OSError:
        pass
    return out


@lru_cache(maxsize=None)
def library_parts(tag):
    """{piece: the name it is shown with}. A piece at the start of a function has the function's name."""
    out, count = {}, {}
    for piece, (address, owner) in library_owners().items() if tag == 'MAIN' else ():
        whole = name_at(address, tag)
        count[owner] = count.get(owner, 1) + (not whole)
        out[piece] = whole or f'{owner}_Part{count[owner]}'
    return out


def name_at(address, tag=None):
    """The name of `address` as image `tag` ('A0E', 'MAIN') has it, else MAIN.EXE's, else None."""
    lists = _lists()
    for image in ((tag,) if tag == 'BOOT' else (tag, 'MAIN')):
        name = lists.get(image, {}).get(address)
        # MAIN.EXE calls into the overlays, and names what one of them has at the address.
        if name and not (image != tag and tag and name.startswith('f_') and address >= OVERLAY):
            return name
    return None


@lru_cache(maxsize=None)
def _functions(image):
    return sorted(at for at, name in _lists().get(image, {}).items() if name.startswith('f_'))


def _split_from(address, image):
    """The export has some functions in two parts, the second as FUN_...: the name for that part."""
    starts = _functions(image)
    n = bisect_right(starts, address) - 1
    return _lists()[image][starts[n]] + '_Rest' if n >= 0 else None


def shown(text, tag=None, labeler=None):
    """`text` with each address that has a name replaced by it. `tag`: the image the code is in."""
    if not text:
        return text
    tag = tag and tag.upper()
    if text in _CASE_NAMES:
        return _CASE_NAMES[text]
    labels = set(re.findall(r'^\s*(LAB_\w+):', text, re.M)) if 'LAB_' in text else set()

    def name(m):
        if m[0] in labels:
            return m[0]
        address = int(m[3], 16) + int(m[4] or 0)
        if m[0].startswith('func_'):
            if address in _CD_BRANCHES and tag != 'BOOT':
                return _CD_BRANCHES[address]
            if tag == 'MAIN' and address in _LEDGE:
                image = _LEDGE[address]
                found = name_at(address, image)
                if found:
                    return f'{found}_{image}'
        if m[6]:  # one byte of the variable, which can have a name of its own
            byte = name_at(address + int(m[6]), m[2] or tag)
            if byte:
                return byte
        found = name_at(address, m[2] or tag)
        if not found and m[0].startswith('D_') and tag:
            bank = 'Scratchpad' if address >> 16 == 0x1F80 else 'Memory'
            found = f'g_{bank}_{address:08X}'
        if not found and m[0].startswith(('inl_', 'func_', 'handler_')) and tag:
            found = f'f_{tag}Routine_{address:08X}'
        if not found and m[0].startswith('FUN_'):
            found = _split_from(address, m[2] or 'MAIN')
        if found and m[5] and m[5] != 'inl':
            found += '_' + m[5]
        rest = f'._{m[6]}_1_' if m[6] else ''
        return m[1] + found + rest if found else m[0]

    wrong = _upstream(tag) if text.startswith('// 2Tombi2Decomp') else _corrected(tag)

    def symbols(code):
        if 'caseD_' in code:
            code = _CASE.sub(lambda m: _CASES.get(m[0], _CASE_NAMES.get(m[0], m[0])), code)
        if wrong:
            code = _WORD.sub(lambda m: wrong.get(m[0], m[0]), code)
        return _ADDRESS.sub(name, code)

    if any(mark in text for mark in ('//', '/*', '"', "'")):
        from game.native_code.matching_sources import _NON_CODE

        parts, last = [], 0
        for m in _NON_CODE.finditer(text):
            parts.extend((symbols(text[last:m.start()]), m[0]))
            last = m.end()
        text = ''.join(parts) + symbols(text[last:])
    else:
        text = symbols(text)
    if '{' in text or '(' in text or 'field_0x' in text:
        from game.native_code.preview_names import annotate

        return annotate(text, labeler)
    return text


def from_upstream(text, tag):
    """A comment of 2Tombi2Decomp with the names this program uses."""
    names = _upstream(tag)
    text = _WORD.sub(lambda m: names.get(m[0], m[0]), text)
    return _ADDRESS.sub(lambda m: name_at(int(m[3], 16), m[2] or tag) or m[0], text)


def data_names(text, tag=None):
    """[(name, address)] of the named data that `text` uses, in order: what shown() hides the address of."""
    out = {}
    from game.native_code.matching_sources import _NON_CODE

    code = _NON_CODE.sub(' ', text or '')
    labels = set(re.findall(r'^\s*(LAB_\w+):', code, re.M))
    for m in _ADDRESS.finditer(code):
        if m[0] in labels:
            continue
        address = int(m[3], 16) + int(m[4] or 0)
        if m[6] and name_at(address + int(m[6]), m[2] or tag):
            address += int(m[6])
        name = shown(m[0], tag).lstrip('_').split('.')[0] if m[0].startswith('D_') else name_at(address, m[2] or tag)
        if name and not name.startswith(('f_', 'NotCode_')):
            out.setdefault(name, address)
    return list(out.items())
