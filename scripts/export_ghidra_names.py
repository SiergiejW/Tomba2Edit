"""Write scripts/ghidra/tomba2_names.tsv, the function and data names for scripts/ghidra/ImportTomba2Names.java.

Usage: python scripts/export_ghidra_names.py

Names come from decomp/symbols_us.json, and from 2Tombi2Decomp for addresses without a name there.
"""

import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.native_code import matching_sources  # noqa: E402

IMAGES = ['MAIN', 'BOOT', 'GAME', 'DEMO', 'OPN', 'SOP', 'CRD', *('A0' + c for c in '0123456789ABCDEFGHIJKL')]
GENERIC = re.compile(r'(FUN|func|sub|LAB|SUB)_', re.I)


def code_addresses(image):
    """The addresses that 2Tombi2Decomp lists as functions."""
    with zipfile.ZipFile(ROOT / 'decomp/2Tombi2Decomp.zip') as archive:
        text = archive.read(f'config/symbol_addrs_{image.lower()}.txt').decode('utf-8')
    listed = {int(at, 16) for at in re.findall(r'=\s*(0x[0-9a-fA-F]+)\s*;[^\n]*type:func', text)}
    return listed | set(matching_sources.functions(image))


def names():
    """[(image, address, 'func' or 'data', name, source)], one per address."""
    own = {}
    for name, (image, address) in json.loads(
        (ROOT / 'decomp/symbols_us.json').read_text(encoding='utf-8')
    ).items():
        if not GENERIC.match(name):
            own.setdefault(image, {}).setdefault(address, name)
    rows = []
    for image in IMAGES:
        mine = own.get(image, {})
        code = code_addresses(image)
        rows += [
            (image, at, 'func' if at in code or name.startswith('f_') else 'data', name, 'Tomba2Edit')
            for at, name in mine.items()
        ]
        used = set(mine.values())
        for name, at in matching_sources.symbols(image).items():
            if at in mine or name in used or GENERIC.match(name) or re.match(r'jtbl_|D_', name):
                continue
            rows.append((image, at, 'func' if at in code else 'data', name, '2Tombi2Decomp'))
    return sorted(rows)


if __name__ == '__main__':
    target = ROOT / 'scripts/ghidra/tomba2_names.tsv'
    rows = names()
    target.write_text(''.join(f'{i}\t{a:08x}\t{k}\t{n}\t{s}\n' for i, a, k, n, s in rows), encoding='utf-8', newline='\n')
    print(f'{len(rows)} names -> {target}')
