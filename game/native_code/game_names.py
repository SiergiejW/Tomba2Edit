"""Names for the FUN_, LAB_ and DAT_ addresses in the decompiled C, applied when it is shown.

They come from scripts/ghidra/tomba2_names.tsv, the list that is also imported into Ghidra. The code
keeps its original names everywhere else: this module only changes text that is about to be displayed.
"""

from bisect import bisect_right
from functools import lru_cache
import json
from pathlib import Path
import re

import resources

_PATH = Path(resources.bundled('scripts', 'ghidra', 'tomba2_names.tsv'))
# FUN_A0E__80114720, LAB_A0C__80124548, DAT_1f80024c, func_80109450. LAB_A0E__80125062_2 is 2 bytes further.
_ADDRESS = re.compile(
    r'\b(_?)(?:FUN|LAB|DAT|UNK|SUB|func|D|PTR(?:_\w+?)?)_(?:([A-Z0-9]+)__)?([0-9a-fA-F]{8})(?:_(\d))?\b(?:\._([123])_1_)?'
)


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
    try:
        own = json.loads(Path(resources.bundled('decomp', 'symbols_us.json')).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        own = {}
    return _WRONG_DATA.get(tag, {}) | {
        name: listed[at]
        for name, (image, at) in ((n, v) for n, v in own.items() if isinstance(v, list) and len(v) == 2)
        if image == tag and name.startswith('f_') and listed.get(at, name) != name
    }


def name_at(address, tag=None):
    """The name of `address` as image `tag` ('A0E', 'MAIN') has it, else MAIN.EXE's, else None."""
    lists = _lists()
    for image in (tag, 'MAIN'):
        name = lists.get(image, {}).get(address)
        if name:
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


def shown(text, tag=None):
    """`text` with each address that has a name replaced by it. `tag`: the image the code is in."""
    if not text:
        return text
    tag = tag and tag.upper()

    def name(m):
        address = int(m[3], 16) + int(m[4] or 0)
        if m[5]:  # one byte of the variable, which can have a name of its own
            byte = name_at(address + int(m[5]), m[2] or tag)
            if byte:
                return byte
        found = name_at(address, m[2] or tag)
        if not found and m[0].startswith('FUN_'):
            found = _split_from(address, m[2] or 'MAIN')
        rest = f'._{m[5]}_1_' if m[5] else ''
        return m[1] + found + rest if found else m[0]

    text = _ADDRESS.sub(name, text)
    wrong = _corrected(tag)
    if wrong:
        text = re.sub(r'\b(?:%s)\b' % '|'.join(wrong), lambda m: wrong[m[0]], text)
    return text


def data_names(text, tag=None):
    """[(name, address)] of the named data that `text` uses, in order: what shown() hides the address of."""
    out = {}
    for m in _ADDRESS.finditer(text or ''):
        address = int(m[3], 16) + int(m[4] or 0)
        if m[5] and name_at(address + int(m[5]), m[2] or tag):
            address += int(m[5])
        name = name_at(address, m[2] or tag)
        if name and not name.startswith(('f_', 'NotCode_')):
            out.setdefault(name, address)
    return list(out.items())
