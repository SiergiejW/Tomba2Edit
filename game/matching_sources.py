"""Offline, image-qualified C from the pinned US 2Tombi2Decomp snapshot.

This is a display source, not a compiler or a replacement for native game code.
INCLUDE_ASM declarations deliberately have no C body here.
"""
from functools import lru_cache
import json
from pathlib import Path
import re
import zipfile


_PATH = Path(__file__).resolve().parents[1] / 'decomp/2Tombi2Decomp.zip'
_NON_CODE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
# The declarations between ")" and "{" are K&R parameters; a ":" before the name is a goto label.
_FUNCTION = re.compile(r'^[A-Za-z_][^;:{}=]*?\b([A-Za-z_]\w*)\s*\([^;{}]*\)\s*'
                       r'(?:[A-Za-z_][^;{}()=]*;\s*)*\{', re.M)
_SYMBOL = re.compile(r'^\s*(\w+)\s*=\s*(0x[0-9a-fA-F]+)\s*;', re.M)
_ADDRESS_NAME = re.compile(r'(?:func_|FUN_(?:[A-Za-z0-9]+__)?)((?:80)[0-9a-fA-F]{6})$')


def definitions(text):
    """Yield complete definitions, ignoring braces in comments and literals."""
    masked = _NON_CODE.sub(lambda m: re.sub(r'[^\n]', ' ', m[0]), text)
    for match in _FUNCTION.finditer(masked):
        depth = 1
        end = match.end()
        while end < len(masked) and depth:
            if masked[end] == '{':
                depth += 1
            elif masked[end] == '}':
                depth -= 1
            end += 1
        if not depth:
            yield match[1], text[match.start():end].strip()


@lru_cache(maxsize=None)
def _image(tag):
    tag = tag.upper()
    if not re.fullmatch(r'A0[0-9A-L]|MAIN|BOOT|GAME|DEMO|OPN|SOP|CRD', tag):
        return {}, {}
    program = tag.lower()
    functions, symbols = {}, {}
    try:
        with zipfile.ZipFile(_PATH) as archive:
            provenance = json.loads(archive.read('provenance.json'))
            symbol_path = f'config/symbol_addrs_{program}.txt'
            symbols.update((m[1], int(m[2], 16)) for m in _SYMBOL.finditer(
                archive.read(symbol_path).decode('utf-8')))
            for path in sorted(archive.namelist()):
                if not path.startswith(f'src/{program}/') or not path.endswith('.c'):
                    continue
                for name, body in definitions(archive.read(path).decode('utf-8')):
                    address = symbols.get(name)
                    if address is None:
                        match = _ADDRESS_NAME.fullmatch(name)
                        if match:
                            address = int(match[1], 16)
                    if address is None:
                        continue
                    symbols[name] = address
                    header = (f'// 2Tombi2Decomp (US retail), {path}\n'
                              f'// Commit: {provenance["commit"]}\n')
                    functions.setdefault(address, (name, header + body))
    except (OSError, zipfile.BadZipFile, KeyError, ValueError):
        return {}, {}
    return functions, symbols


def function_text(tag, address):
    entry = _image(tag.upper())[0].get(address)
    return entry[1] if entry else None


def handler_text(tag, address):
    """The matching C of a routine of the open build, in overlay `tag` or MAIN.EXE, or None."""
    from game import game_build
    build = game_build.current()
    image = 'MAIN' if address < build.overlay_base else tag.upper()
    us = build.us(address, image)
    return None if us is None else function_text(image, us)


def function_name(tag, address):
    entry = _image(tag.upper())[0].get(address)
    return entry[0] if entry else None


def functions(tag):
    """{address: (name, C)} of the routines the snapshot has the C of."""
    return _image(tag.upper())[0]


def symbols(tag):
    return _image(tag.upper())[1]
