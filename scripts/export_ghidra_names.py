"""Write scripts/ghidra/tomba2_names.tsv, the function and data names for scripts/ghidra/ImportTomba2Names.java.

Usage: python scripts/export_ghidra_names.py

Names come from decomp/symbols_us.json, from 2Tombi2Decomp for addresses without a name there, and
from scripts/ghidra/function_names.tsv for functions that neither names.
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
# Names of 2Tombi2Decomp that say something else than the code does, and the right ones.
CORRECTED = {
    # the wheelbarrow and its load of sand
    ('A02', 0x801278D8): ('f_InitializeBlastTheRockActor', 'f_InitializeWheelbarrowActor'),
    ('A02', 0x80127EDC): ('f_UpdateBlastTheRockActor', 'f_UpdateWheelbarrowActor'),
    # these draw the four-point polygons of a model, after the routine that draws its triangles
    ('A04', 0x8013F6E4): ('f_UpdateThirdReadyOrNotKujaraDialogue', 'f_DrawOverlayFoggedGt4Batch'),
    ('A05', 0x8013AF0C): ('f_UpdateThreeSistersCutsceneActorC', 'f_DrawOverlayFoggedGt4Batch'),
    ('A07', 0x801313A0): ('f_UpdateCircusLockerNpcActor', 'f_DrawOverlayGt4Batch'),
    ('A08', 0x801411D8): ('f_UpdateWaterTempleRaftNpcActor', 'f_DrawOverlayGt4Batch'),
    ('A0L', 0x80112FBC): ('f_DispatchEndingAreaCameraSequence', 'f_DrawOverlayGt4Batch'),
}
GENERIC = re.compile(r'(FUN|func|sub|LAB|SUB)_', re.I)


def code_addresses(image):
    """The addresses that 2Tombi2Decomp lists as functions."""
    with zipfile.ZipFile(ROOT / 'decomp/2Tombi2Decomp.zip') as archive:
        text = archive.read(f'config/symbol_addrs_{image.lower()}.txt').decode('utf-8')
    listed = {int(at, 16) for at in re.findall(r'=\s*(0x[0-9a-fA-F]+)\s*;[^\n]*type:func', text)}
    return listed | set(matching_sources.functions(image))


def names():
    """[(image, address, 'func' or 'data', name, source, wrong name it replaces or '')], one per address."""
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
            (image, at, 'func' if at in code or name.startswith('f_') else 'data', name, 'Tomba2Edit', '')
            for at, name in mine.items()
        ]
        used = set(mine.values())
        for name, at in matching_sources.symbols(image).items():
            if at in mine or name in used or GENERIC.match(name) or re.match(r'jtbl_|D_', name):
                continue
            wrong, right = CORRECTED.get((image, at), ('', name))
            source = 'Tomba2Edit' if name == wrong else '2Tombi2Decomp'
            if name != wrong:
                wrong, right = '', name
            rows.append((image, at, 'func' if at in code else 'data', right, source, wrong))
    named, used = {row[:2] for row in rows}, {(row[0], row[3]) for row in rows}
    for line in (ROOT / 'scripts/ghidra/function_names.tsv').read_text(encoding='utf-8').splitlines():
        image, at, name, _reason = line.split('\t')
        if (image, int(at, 16)) not in named and (image, name) not in used:
            rows.append((image, int(at, 16), 'func', name, 'Tomba2Edit', ''))
    return sorted(rows)


if __name__ == '__main__':
    target = ROOT / 'scripts/ghidra/tomba2_names.tsv'
    rows = names()
    target.write_text(''.join(f'{i}\t{a:08x}\t{k}\t{n}\t{s}\t{w}'.rstrip() + '\n' for i, a, k, n, s, w in rows), encoding='utf-8', newline='\n')
    print(f'{len(rows)} names -> {target}')
