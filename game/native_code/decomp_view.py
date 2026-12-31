"""US retail handler C, from Ghidra and the pinned 2Tombi2Decomp sources.

The file is Ghidra's export for MAIN.EXE and the area overlays: functions in
address order, overlay ones named FUN_Axx__<address> unless the project named
them. Missing routines are resolved by image and address in 2Tombi2Decomp.
Neither source is compiled or executed by this viewer."""

import lzma
import re
from pathlib import Path

from game.native_code import local_names
import resources

_PATH = Path(resources.bundled('decomp', 'MAIN.EXE_US_DECOMP.c'))
_index = None
_lines = None
_DEF = re.compile(r'^[A-Za-z_][^;=]*?\b([A-Za-z_]\w*)\s*\(')


def _load():
    global _index, _lines
    if _index is not None:
        return
    try:
        if _PATH.is_file():
            text = _PATH.read_text(encoding='utf-8', errors='replace')
        else:
            with lzma.open(str(_PATH) + '.xz', 'rt', encoding='utf-8', errors='replace') as stream:
                text = stream.read()
        _lines = text.split('\n')
    except OSError:
        _lines, _index = [], {}
        return
    _index = {}
    for n, line in enumerate(_lines):
        if not line or line[0] in ' \t/}{#' or line.endswith(';'):
            continue
        m = _DEF.match(line)
        if m and any(_lines[k].strip() == '{' for k in range(n + 1, min(n + 4, len(_lines)))):
            _index.setdefault(m.group(1), n)


def function_text(tag, address, symbol_name=None):
    """The C of the routine at `address` in overlay `tag` ('A02'), or None. Tries the project's own
    name for it, then Ghidra's FUN_<tag>__<address>."""
    _load()
    own = _overlay_names(tag)
    # Upstream reuses descriptive names across overlays; the monolithic Ghidra
    # export cannot disambiguate these by name. Accept only this image's map.
    named = symbol_name if address == 0 or own.get(symbol_name) == address else None
    mapped = next((name for name, at in own.items() if at == address), None)
    for name in (named, mapped, f'FUN_{tag}__{address:08x}', f'FUN_{address:08x}'):
        if name and name in _index:
            start = _index[name]
            end = start
            while end < len(_lines) and _lines[end] != '}':
                end += 1
            first = start
            while (
                first > 0
                and (_lines[first - 1].startswith('//') or not _lines[first - 1].strip())
                and start - first < 8
            ):
                first -= 1
            rows = [l for l in _lines[first : end + 1] if not l.startswith('// WARNING')]
            while rows and not rows[0].strip():  # the export's blank lines before its comment
                rows.pop(0)
            return local_names.readable(_defined('\n'.join(rows)))
    from game.native_code import matching_sources

    text = matching_sources.function_text(tag, address)
    return text and local_names.readable(text)


_SIZES = {None: 'u8', '1': 'u8', '2': 'u16', '4': 'u32', '8': 'u64'}
_FIELD_CAST = re.compile(r'\*\(undefined([1248])? \*\)&(\w+(?:(?:->|\.)\w+)*(?:->|\.)field_0x[0-9a-fA-F]+)\b')


def _defined(c):
    """Ghidra's "undefinedN" is N bytes of no known type: shown as uN, and a cast of a
    field's address as that field read at that width."""
    c = _FIELD_CAST.sub(lambda m: f'{m[2]}.{_SIZES[m[1]]}', c)
    return re.sub(r'\bundefined([1248])?\b', lambda m: _SIZES[m[1]], c)


_names = {}


def _overlay_names(tag):
    """{name: address} of the project's own names for routines of overlay `tag`."""
    if tag not in _names:
        import json

        out = {}
        try:
            data = json.loads((_PATH.parent / 'symbols_us.json').read_text(encoding='utf-8'))
            for name, value in data.items():
                if isinstance(value, list) and len(value) == 2 and value[0] == tag:
                    out[name] = value[1]
        except (OSError, ValueError):
            pass
        _names[tag] = out
    return _names[tag]


def function_name(tag, address):
    """The name of the routine at `address`: the project's own, in MAIN.EXE or overlay `tag`,
    else Ghidra's FUN_<tag>__<address> when the export has it, else None."""
    _load()
    for where in ('MAIN', tag):
        for name, at in _overlay_names(where).items():
            if at == address:
                return name
    ghidra = f'FUN_{tag}__{address:08x}'
    if ghidra in _index:
        return ghidra
    from game.native_code import matching_sources

    return matching_sources.function_name(tag, address)


def function_with_callees(tag, address, symbol_name=None, depth=2):
    """The C of the routine and, below it, of the overlay routines it calls (to `depth` levels,
    each once): what the handler actually does, as Ghidra read it. None when the export has no entry."""
    _load()
    from game.native_code import matching_sources

    names = {**matching_sources.symbols(tag), **_overlay_names(tag)}
    reverse = {v: k for k, v in names.items()}
    seen, out = set(), []

    def visit(addr, name, level):
        if addr in seen:
            return
        seen.add(addr)
        text = function_text(tag, addr, name or reverse.get(addr))
        if text is None:
            return
        out.append(text)
        if level >= depth:
            return
        for m in re.finditer(r'\b(FUN_%s__([0-9a-fA-F]{8})|[A-Za-z_]\w*)\s*\(' % tag, text):
            callee = m.group(1)
            if m.group(2):
                visit(int(m.group(2), 16), None, level + 1)
            elif callee in names:
                visit(names[callee], callee, level + 1)

    visit(address, symbol_name, 0)
    return '\n\n'.join(out) if out else None
