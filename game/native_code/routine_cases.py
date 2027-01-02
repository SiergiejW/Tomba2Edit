"""The cases of a routine: each `case N:` and `if (phase == N)` of its code, with the values in memory that lead
there, and each call that it only makes under some condition, so that Play Routine can show it."""
import ast
from dataclasses import dataclass
import functools
import re

from game.native_code import code_index, game_names, local_names, routine_groups

# The bytes of an actor that hold its state. The pickup and the player layout name them differently.
OFFSETS = {'field_0x2': 2, 'reward_type': 3, 'lifecycle_state': 4, 'pickup_phase': 5, 'special_phase': 6, 'effect_phase': 7,
           'pickup_behavior': 0x5E, 'linked_reward_flags': 0x5F, 'object_flags': 0x28,
           'health_timer': 0x40, 'effect_enabled': 0x60, 'effect_id': 0x62, 'effect_flags': 0x64,
           'state': 4, 'subState': 5, 'action_state': 5, 'action_phase': 6, 'action_subphase': 7}
NAMES = {2: 'kind', 3: 'variant', 4: 'state', 5: 'phase', 6: 'subphase', 7: 'step', 0x78: 'script step', 0x5E: 'behavior'}
WIDE = {'health_timer', 'effect_enabled', 'effect_id', 'effect_flags'}  # fields of 2 bytes
SIZES = {'u8': 1, 'byte': 1, 'char': 1, 'uchar': 1, 'undefined1': 1, 's8': 1,
         'u16': 2, 's16': 2, 'short': 2, 'ushort': 2, 'undefined2': 2, 'u32': 4, 'int': 4, 'uint': 4, 's32': 4}
NOT_SET = {'src_CurrentArea'}  # another level would need its own files

_CAST = re.compile(r'^\((?:u8|s8|byte|char|uchar|u16|s16|short|ushort|u32|s32|int|uint)\)')
_VALUE = r"(?:-?0x[0-9a-fA-F]+|-?\d+|'(?:\\x[0-9a-fA-F]+|\\.|[^'])')"
_IF = re.compile(r'^\s*(?:\} )?(?:else )?if \((.*)\) \{?$')
_CASE = re.compile(rf'^\s*case ({_VALUE}):')
_TEST = re.compile(rf'^(.+?) (==|!=) ({_VALUE})$')
_CALL = re.compile(r'\b([A-Za-z_]\w*)\s*\(')
_LOOP = re.compile(r'do \{|(?:while|for) ?\(.*\) \{')
_LEAVES = re.compile(r'\b(return|break|continue|goto (\w+))\b')
_RANGE = re.compile(rf'^(?:({_VALUE}) < (.+)|(.+) < ({_VALUE}))$')
_ASSIGNED = re.compile(r'^\s*(\w+) = (.+);$')


@dataclass(frozen=True)
class Set:
    """One value. `base`: the number of the argument that points to the actor, 'global', or 'argument'
    for an argument itself (`at` is its number then)."""

    base: object
    at: int
    size: int
    value: int


@dataclass(frozen=True)
class Case:
    line: int  # in the text of the routine, from 0
    label: str
    sets: tuple = ()
    call: tuple | None = None  # ((image, called routine), its place among the calls of that routine, how many there are)
    under: int | None = None  # the line of the condition that the call depends on


def _number(text):
    return ord(ast.literal_eval(text)) if text[0] == "'" and text != "'\\0'" else 0 if text[0] == "'" else int(text, 0)


def _arguments(text):
    """{name: (number, type, whether it is a pointer)}"""
    head = re.sub(r'//.*|/\*.*?\*/', '', text.split('{', 1)[0])
    inside = re.sub(r'\s+', ' ', head[head.find('(') + 1 : head.rfind(')')])
    if inside.strip() == 'void':
        return {}
    out = {}
    for n, part in enumerate(inside.split(',')):
        found = re.match(r'\s*(?:struct |unsigned )?(\w+)\s*(\**)\s*(\w+)\s*$', part)
        if found:
            out[found[3]] = n, found[1], bool(found[2])
    return out


class _Reader:
    def __init__(self, name, tag):
        self.text = code_index.text(name, tag) or ''
        self.arguments = _arguments(self.text)
        self.globals = {re.sub(r' .*', '', label): address for label, address in game_names.data_names(self.text, tag)}
        self.areas = {}  # {line: the level a `case` is for}
        self.known = {}  # {line: the sets of the conditions around it}
        self.values = {}  # {a local variable: the expression it was last set to}

    def place(self, text, depth=0):
        """(base, at, size, label) of an expression, or None."""
        text = text.strip()
        while _CAST.match(text) or text.startswith('(') and text.endswith(')') and _whole(text):
            text = _CAST.sub('', text) if _CAST.match(text) else text[1:-1]
        found = re.fullmatch(r'(\w+)->(\w+)((?:\.[us]\d+)?)', text) or re.fullmatch(r'\*\((\w+) \*\)&(\w+)->(\w+)', text)
        if found and '&' in text:
            size, name, field = SIZES.get(found[1]), found[2], found[3]
        elif found:
            size, name, field = int(found[3][2:]) // 8 if found[3] else 1 + (found[2] in WIDE), found[1], found[2]
        if found:
            at = OFFSETS.get(field)
            if at is None and re.fullmatch(r'field_0x[0-9a-f]+', field):
                at = int(field[6:], 16)
            return self._in_actor(name, at, size)
        found = re.fullmatch(r'\*\((\w+) \*\)\((?:\(int\))?(\w+) \+ (0x[0-9a-f]+|\d+)\)', text)
        if found:
            kind, pointer = self.arguments.get(found[2], (0, '', False))[1:]
            plain = '(int)' in text or not pointer or SIZES.get(kind) == 1
            return self._in_actor(found[2], int(found[3], 0), SIZES.get(found[1])) if plain else None
        found = re.fullmatch(r'(\w+)\[(0x[0-9a-fA-F]+|\d+)\]', text)
        if found:
            size = SIZES.get(self.arguments.get(found[1], (0, '', 0))[1])
            return self._in_actor(found[1], int(found[2], 0) * size, size) if size else None
        if text in self.values and depth < 4:
            return self.place(self.values[text], depth + 1)
        if text in self.arguments and not self.arguments[text][2] and text not in self.values:
            number = self.arguments[text][0]
            return ('argument', number, 4, text) if number < 4 else None
        if text in self.globals and text not in NOT_SET:
            return 'global', self.globals[text], 1, re.sub(r'^(src|g)_', '', text)
        return None

    def _in_actor(self, name, at, size):
        if name not in self.arguments and name in self.values:
            name = self.values[name]
        if at is None or size is None or name not in self.arguments or self.arguments[name][0] > 3:
            return None
        return self.arguments[name][0], at, size, NAMES.get(at) or local_names.ACTOR.get(at, f'+{at:02X}').replace('_', ' ')

    def read(self):
        lines = self.text.split('\n')
        frames, out = [], []  # (indent, whether a line of the same indent is inside, sets, label, switch)
        for n, line in enumerate(lines):
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip())
            label_line = re.match(r'^\s*(case .*|default):', line)
            while frames and (indent < frames[-1][0] or indent == frames[-1][0] and (
                    not label_line if frames[-1][3] == '' else not frames[-1][1] or label_line)):
                frames.pop()
            self.known[n] = tuple({(one.base, one.at): one for frame in frames for one in frame[2] or ()}.values())
            case, test = _CASE.match(line), _IF.match(_statement(lines, n))
            switch = re.match(r'^\s*switch ?\((.*)\) \{', line)
            if switch:
                frames.append((indent, False, None, '', 'src_CurrentArea' in switch[1] or self.place(switch[1])))
            elif case:
                above = next((frame for frame in reversed(frames) if frame[3] == ''), None)
                place = above[4] if above else None
                if place is True:
                    self.areas[n], place = _number(case[1]), None
                self._add(out, frames, n, indent, False, place, _number(case[1]), body=True)
            elif test:
                texts = [_bare(_balanced(part)) for part in test[1].split(' && ')] if '||' not in test[1] else []
                parts = [(self.place(part[1]), part[2], _number(part[3])) for part in map(_TEST.match, texts) if part]
                if test.string != line:
                    parts = [part for part in parts if part[0]]
                alone = ' && ' not in test[1]
                leaves = n + 1 < len(lines) and re.match(r'\s*(return|goto|break)\b', lines[n + 1])
                for place, sign, value in parts:
                    if sign == '==' or leaves and alone:
                        self._add(out if alone else [], frames, n, indent, sign == '!=', place, value)
                    elif value == 0 and place and not leaves:
                        self._add([], frames, n, indent, False, place, 1)
                for part in filter(None, map(_RANGE.match, texts if not leaves else ())):
                    place = self.place(part[2] or part[3])
                    value = _number(part[1]) + 1 if part[1] else _number(part[4]) - 1
                    if place and value >= 0:
                        self._add([], frames, n, indent, False, place, value)
            found = _ASSIGNED.match(line)
            if found:
                # A value that the routine works out is not one to set.
                self.values[found[1]] = found[2] if found[2] != found[1] else ''
        return out

    def _add(self, out, frames, n, indent, beside, place, value, body=False):
        sets, label = (), f'? {value}'
        if place:
            base, at, size, word = place
            sets, label = (Set(base, at, size, value),), f'{word} {value}'
            outer = [frame for frame in frames if frame[3]]
            if all(frame[2] for frame in outer):
                known = {}
                for frame in outer:
                    known.update({(one.base, one.at): (one, frame[3]) for one in frame[2]})
                known[base, at] = sets[0], label
                out.append(Case(n, ' > '.join(text for _one, text in known.values()), tuple(one for one, _text in known.values())))
        frames.append((indent, beside, sets, label, None))


def _calls(name, tag, lines, known):
    """[Case] of the calls that the routine does not always make. `known`: _Reader.known."""
    places, found = {}, []
    called = {match[1] for line in lines for match in _CALL.finditer(line)}
    called = {one: image for one in called for image in ('MAIN', tag) if code_index._address(one, image)}
    called.pop(name, None)
    # `leaves`: the ways past the next lines: the label of a goto, the indent at which a loop ends, '' for a return
    frames, whole, leaves, indent, start = [], True, set(), 0, 0
    begin = next((n for n, line in enumerate(lines) if line.startswith('{')), len(lines))
    for n, line in enumerate(lines[begin + 1 :], begin + 1):
        code = re.sub(r'//.*|/\*.*?\*/', '', line).rstrip()
        if not code.strip():
            continue
        if whole:
            indent, start = len(code) - len(code.lstrip()), n
            while frames and indent <= frames[-1][0]:
                leaves.discard(frames.pop()[0])
            if re.match(r'\w+:$', code):
                leaves.discard(code[:-1])
        inside = [frame for frame in frames if not frame[2]]
        for match in _CALL.finditer(code):
            if match[1] in called:
                place = places.setdefault(match[1], [])
                place.append(n)
                if inside or leaves:
                    found.append((n, match[1], len(place) - 1, inside[-1][1] if inside else None))
        whole = code[-1] in ';{}:'
        for match in _LEAVES.finditer(code):
            around = [frame[0] for frame in frames if frame[2] or frame[3]]
            leaves.add(match[2] or ('' if match[1] == 'return' or not around else around[-1]))
        if code.endswith('{') or re.match(r'\s*(?:case .*|default):$', code):
            first = lines[start].strip()
            frames.append((indent, start, bool(_LOOP.search(first)), first.startswith('switch')))
    out = []
    for n, callee, place, under in found:
        image = called[callee]
        if routine_groups.group(callee, image)[0] != routine_groups.LIBRARY:
            out.append(Case(n, game_names.shown(callee, image) + '()', known.get(n, ()), call=((image, callee), place, len(places[callee])), under=under))
    return out


def _statement(lines, n):
    """The line, and for a condition also the lines that it goes on in."""
    text = lines[n]
    if re.match(r'\s*(?:\} )?(?:else )?if \(', text):
        while text.count('(') > text.count(')') and n + 1 < len(lines):
            n += 1
            text += ' ' + lines[n].strip()
    return text


def _balanced(text):
    """A part of a condition without the brackets that close or open in another part."""
    text = text.strip()
    while text.startswith('(') and text.count('(') > text.count(')'):
        text = text[1:]
    while text.endswith(')') and text.count(')') > text.count('('):
        text = text[:-1]
    return text


def _bare(text):
    text = text.strip()
    while text.startswith('(') and text.endswith(')') and _whole(text):
        text = text[1:-1]
    return text


def _whole(text):
    """Whether the first bracket is closed by the last one."""
    depth = 0
    for n, char in enumerate(text):
        depth += (char == '(') - (char == ')')
        if not depth:
            return n == len(text) - 1
    return False


@functools.lru_cache(maxsize=64)
def _read(name, tag):
    reader = _Reader(name, tag)
    cases = reader.read()
    return tuple(cases + _calls(name, tag, reader.text.split('\n'), reader.known)), reader.areas


def cases(name, tag):
    """[Case] of a routine: the values that it tests, then the calls, each in the order of its code."""
    return _read(name, tag)[0]


def areas(name, tag):
    """{line: number} of the levels that the cases of `switch (src_CurrentArea)` are for."""
    return _read(name, tag)[1]


def body(lines, line):
    """The lines of a `case`, from its own up to the end of its code. Cases that share their code have it all."""
    indent = lambda text: len(text) - len(text.lstrip())
    edge, n, started = indent(lines[line]), line + 1, False
    while n < len(lines) and (not lines[n].strip() or indent(lines[n]) > edge or indent(lines[n]) == edge):
        label = re.match(r'\s*(case .*|default):', lines[n]) and indent(lines[n]) == edge
        if label and started or lines[n].strip() == '}' and indent(lines[n]) <= edge:
            break
        started = started or not label and bool(lines[n].strip())
        n += 1
    return range(line, n)


def span(line):
    """(start, end) of the part of a line of code that names the case."""
    found = re.search(r'case [^:]+(?=:)', line)
    if found:
        return found.span()
    found = re.search(r'if \((.*)\) \{?$', line)
    return found.span(1) if found else None
