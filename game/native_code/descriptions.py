"""What a routine does, in a sentence or two, for the list and the title of the code view.

The text is the comment that 2Tombi2Decomp has above the function, or for a function of Sony's library a
line of data/labels/library_functions.tsv."""

from functools import lru_cache

from game.native_code import code_index, game_names, matching_sources
import resources

LIBRARIES = {
    'libapi': 'BIOS calls',
    'libc': 'C standard library',
    'libc2': 'C standard library',
    'libcard': 'memory cards',
    'libcd': 'CD drive',
    'libds': 'CD drive',
    'libetc': 'interrupts and video mode',
    'libgpu': 'drawing',
    'libgte': '3D maths',
    'libpad': 'controllers',
    'libpress': 'video decoding',
    'libsnd': 'music and instruments',
    'libspu': 'sound chip',
}


@lru_cache(maxsize=1)
def _library():
    out = {}
    try:
        with open(resources.bundled('data', 'labels', 'library_functions.tsv'), encoding='utf-8') as rows:
            for row in rows:
                if not row.startswith('#'):
                    name, text = row.rstrip('\n').split('\t')
                    out[name] = text
    except OSError:
        pass
    return out


def _of_library(name):
    library = matching_sources.libraries().get(name)
    if library is None and name not in _library():
        return None
    subject = LIBRARIES.get(library)
    return f"{_library().get(name, '')} A function of Sony's Psy-Q library{f' ({subject})' if subject else ''}.".strip()


EMPTY = 'This routine is empty in the game too: it returns at once.'


def describe(name, tag):
    """The description of a routine of the code view, or None. English only, like the code."""
    about = _describe(name, tag)
    return ' '.join(filter(None, (about, EMPTY))) if code_index.has_no_code(name, tag) else about


def _describe(name, tag):
    piece = game_names.library_owners().get(name) if tag == 'MAIN' else None
    if piece:
        shown, (_address, owner) = game_names.shown(name, tag), piece
        if '_Part' in shown:
            return f'The continuation of {owner}: Ghidra lists the pieces of this function separately. {_of_library(owner) or ""}'.strip()
        return _of_library(shown) or _library_piece(shown)
    if tag == 'MAIN' and matching_sources.libraries().get(name):
        return _of_library(name)
    address = code_index._address(name, tag)
    text = address and matching_sources.comment(tag, address)
    return game_names.from_upstream(text, tag) if text else _of_library(name) if tag == 'MAIN' else None


def _library_piece(_name):
    return "A helper inside Sony's Psy-Q library."
