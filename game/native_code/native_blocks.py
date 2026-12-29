"""Shows a "Run native code" routine as a block of simple actions, RPG Maker style.

The routine runs every tick until it returns non-zero, and keeps its place in a byte of the actor.
Values of that byte are the block's steps. A path that returns 0 without moving on is a wait or a
loop, and what it writes and calls are its actions, grouped by purpose (place, move, animation,
items, camera, ...). Anything not understood is counted as "internal values" and explained in the
tooltip.
"""

import re
from collections import Counter, namedtuple

from game.builds import game_build
from game.events import event_script as script
from gui.i18n import tr as _tr, N_

Row = namedtuple('Row', 'depth kind text tip')
Block = namedtuple('Block', 'title rows')
Action = namedtuple('Action', 'kind text tip')

MAX_ROWS = 80
PLAYER = 0x800E7E80
CAMERA = (0x800E8008, 0x800E80A8)
SPAWNED = 0x800BF844
_BUILD = game_build.Addresses(globals(), main=('PLAYER', 'CAMERA', 'SPAWNED'))
STEP_FIELDS = (0x04, 0x05, 0x06, 0x78, 0x79)
POSITION = {0x2C: 'X', 0x2E: 'X', 0x30: 'height', 0x32: 'height', 0x34: 'depth', 0x36: 'depth'}
MOTION = frozenset((0x44, 0x46, 0x48, 0x4A, 0x4C, 0x4E, 0x50, 0x52, 0x54, 0x58, 0x64, 0x66, 0x68))
TIMERS = (0x40, 0x42, 0x72)  # +0x72 is also the command's first operand
FACING = 0x56
FIELDS = {
    0x72: 'command parameter',
    0x03: 'variant',
    0x0C: 'kind',
    0x2E: 'X',
    0x32: 'height',
    0x36: 'depth',
    0x56: 'facing',
    0x40: 'timer',
    0x2B: 'item contact',
    0x5E: 'behaviour',
    0x60: 'item it hands back',
    0x06: 'step',
    0x78: 'step',
    0x79: 'sub-step',
}
MATH = (
    'rand',
    'rsin',
    'rcos',
    'ratan2',
    'SquareRoot0',
    'SquareRoot12',
    'ApplyMatrix',
    'RotMatrix',
    'SetRotMatrix',
    'SetTransMatrix',
    'MulMatrix',
)
# Descriptions of calls whose result is used in a test.
ASKS = {
    'f_IsEventPresentationComplete': 'the event banner has finished',
    'f_StepActorYawTowardAngle': 'the turn is done',
    'f_StepWrappedAngleToward': 'the turn is done',
}
KINDS = ('item', 'event', 'message', 'anim', 'sound', 'camera', 'spawn', 'move', 'run', 'state')


# The builder above writes English, and its logic reads that English. These
# patterns turn finished rows into the current language at the end.
_PATTERNS = [
    (re.compile(p), t)
    for p, t in (
        (r'Set a timer of (\d+) ticks', N_('Set a timer of {0} ticks')),
        (r'Change how (.+) behaves', N_('Change how {0} behaves')),
        (r'Update how (.+) is moving \(speed, path\)', N_('Update how {0} is moving (speed, path)')),
        (r'Update internal values \((\d+)\)', N_('Update internal values ({0})')),
        (r'Set position of (.+): (.+)', N_('Set position of {0}: {1}')),
        (r'Move (.+) \((.+)\)', N_('Move {0} ({1})')),
        (r'Turn (.+) to (\d+)°', N_('Turn {0} to {1}°')),
        (r'Turn (.+)', N_('Turn {0}')),
        (r'Area routine: (.+)', N_('Area routine: {0}')),
        (r'Add (\S+) to (.+)', N_('Add {0} to {1}')),
        (r'Subtract (\S+) from (.+)', N_('Subtract {0} from {1}')),
        (r'Set flags (\S+) in (.+)', N_('Set flags {0} in {1}')),
        (r'Set (.+) to (.+)', N_('Set {0} to {1}')),
        (r'(X|height|depth) (\S+)', N_('{0} {1}')),
        (r'(\d+) ticks have passed', N_('{0} ticks have passed')),
        (r'fewer than (\d+) ticks have passed', N_('fewer than {0} ticks have passed')),
        (r'(\d+) ticks have run out', N_('{0} ticks have run out')),
        (r'(\d+) ticks have not run out', N_('{0} ticks have not run out')),
        (r'there is no spawned pickup', N_('there is no spawned pickup')),
        (r'there is a spawned pickup', N_('there is a spawned pickup')),
        (r'Tomba has no (.+)', N_('Tomba has no {0}')),
        (r'Tomba has (.+)', N_('Tomba has {0}')),
        (r'(.+) passes its flag test', N_('{0} passes its flag test')),
        (r'(.+) fails its flag test', N_('{0} fails its flag test')),
        (
            r'the (.+) of (this actor|the new actor|the spawned pickup|its linked actor|another object) ([=!<>]+) (-?\d+)',
            N_('the {0} of {1} {2} {3}'),
        ),
        (
            r'the (.+) of (this actor|the new actor|the spawned pickup|its linked actor|another object)',
            N_('the {0} of {1}'),
        ),
        (r'(facing|movement|internal) check ([A-Z]) passes', N_('{0} check {1} passes')),
        (r'(facing|movement|internal) check ([A-Z]) fails', N_('{0} check {1} fails')),
        (r'not yet: (.+)', N_('not yet: {0}')),
        (r'Tomba’s (.+)', N_('Tomba’s {0}')),
        (r'Repeat every tick until (.+):', N_('Repeat every tick until {0}:')),
        (r'Wait until (.+)', N_('Wait until {0}')),
        (r'If (.+):', N_('If {0}:')),
        (r'Go to step (\d+)', N_('Go to step {0}')),
        (r'Step (\d+)', N_('Step {0}')),
        (r'… (\d+) more rows \(see the Native code tab\)', N_('… {0} more rows (see the Native code tab)')),
    )
]
_WORDS = (
    N_('this actor'),
    N_('the new actor'),
    N_('the spawned pickup'),
    N_('its linked actor'),
    N_('another object'),
    N_('Move the camera'),
    N_('Remember the new actor as the spawned pickup'),
    N_('Set up the new actor'),
    N_("Run an area routine without a known name"),
    N_('it is done'),
    N_('the event banner has finished'),
    N_('the turn is done'),
    N_('Otherwise:'),
    N_('In any other case'),
    N_("Every tick (without an end condition here):"),
    N_('Go on to the next row'),
    N_('Take this command’s jump'),
    N_('Wait or check, then go on'),
    N_('Script routine (could not be read)'),
    N_('the timer has run out'),
    N_('the timer has not run out'),
    N_('a value of Tomba’s'),
    N_('Tomba’s facing'),
    N_('a worked-out state'),
    N_('a worked-out value'),
    N_('X'),
    N_('height'),
    N_('depth'),
    N_('facing'),
    N_('movement'),
    N_('internal'),
    N_('command parameter'),
    N_('variant'),
    N_('kind'),
    N_('timer'),
    N_('item contact'),
    N_('behaviour'),
    N_('item it hands back'),
    N_('step'),
    N_('sub-step'),
)


def _loc(text):
    """A row of words in the current language; what it can't place stays."""
    if not text:
        return text
    for rx, template in _PATTERNS:
        m = rx.fullmatch(text)
        if m:
            return _tr(template).format(*(_loc(g) for g in m.groups()))
    for sep in (' and ', ', ', ' + '):
        if sep in text:
            pieces = text.split(sep)
            done = [_loc(p) for p in pieces]
            if done != pieces:
                return (_tr(sep) if sep == ' and ' else sep).join(done)
    return _tr(text)


def _spawned(value):
    return value[0] == 'ret' and ('Spawn' in value[1] or 'Allocate' in value[1] or 'Create' in value[1])


def _const(value):
    if value[0] != 'c':
        return None
    return value[1] - 0x100000000 if value[1] >= 0x80000000 else value[1]


def _parts(value):
    """Every leaf field and global an expression reads."""
    if value[0] in ('f', 'g'):
        yield value
    elif value[0] == 'op':
        yield from _parts(value[2])
        yield from _parts(value[3])
    elif value[0] == 'cmp':
        yield from _parts(value[2])
        yield from _parts(value[3])


def _words(name):
    """f_IsEventPresentationComplete -> 'is event presentation complete'."""
    name = re.sub(r'^f_', '', name)
    return ' '.join(w.lower() for w in re.findall(r'[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+|[A-Z]+', name))


def _who(base):
    if base == ('arg',):
        return 'this actor'
    if _spawned(base):
        return 'the new actor'
    if base[0] == 'g' and base[1] == SPAWNED:
        return 'the spawned pickup'
    if base[0] == 'f' and base[1] == ('arg',):
        return 'its linked actor'
    return 'another object'


def _value(value):
    """A value in words, or None when it is something worked out."""
    n = _const(value)
    if n is not None:
        return str(n) if -0x10000 <= n < 0x10000 else None
    if value[0] == 'f' and value[2] in FIELDS:
        return f'the {FIELDS[value[2]]} of {_who(value[1])}'
    if value[0] == 'g':
        return _global_name(value[1])
    return None


def _change(value):
    """('Add', 3) for a value that is its old self plus something fixed."""
    if value[0] == 'op' and value[1] in ('+', '|') and _const(value[3]) is not None and value[2][0] == 'g':
        n = _const(value[3])
        if value[1] == '|':
            return 'Set flags', f'0x{n:X}'
        return ('Add', n) if n >= 0 else ('Subtract', -n)
    return None


def _global_name(address):
    if PLAYER <= address < PLAYER + 0xC0:
        part = POSITION.get(address - PLAYER) or POSITION.get(address - PLAYER - 2)
        return (
            f'Tomba’s {part}'
            if part
            else 'a value of Tomba’s' if address - PLAYER != FACING else 'Tomba’s facing'
        )
    if address == SPAWNED:
        return 'the spawned pickup'
    name = script._global(address)
    return None if name.startswith('game byte') else name


class _Reader:
    """Turns the writes, calls and tests of one routine into words."""

    def __init__(self, exe, overlay, plain_call, name_unknown):
        self.exe, self.overlay = exe, overlay
        self.checks = {}  # an unexplained test, named by letter so its two sides pair up
        self.plain_call, self.name_unknown = plain_call, name_unknown

    # --- actions -------------------------------------------------------

    def actions(self, effects, step):
        """Grouped actions of one path, and the step it moves to (None: stays)."""
        out, places, motion, internal, moved_to = [], {}, {}, [], None
        spawn_setup = []

        def place(who, part, value):
            slot = places.get(who)
            if slot is None:
                slot = places[who] = {}
                out.append(('place', who))
            slot[part] = value

        for e in effects:
            if e[0] == 'call':
                out.extend(self.call(*e[1:]))
                continue
            if e[0] == 'global':
                _, address, size, value = e
                if PLAYER <= address < PLAYER + 0xC0:
                    off = address - PLAYER
                    part = POSITION.get(off) or POSITION.get(off - 2)
                    if part:
                        place('Tomba', part, value)
                    elif off == FACING:
                        out.append(self.turn('Tomba', value))
                    else:
                        internal.append(f'Tomba +0x{off:02X}')
                elif CAMERA[0] <= address < CAMERA[1]:
                    out.append(Action('camera', 'Move the camera', ''))
                else:
                    name = _global_name(address)
                    said = _value(value)
                    change = _change(value)
                    if address == SPAWNED:
                        out.append(Action('state', 'Remember the new actor as the spawned pickup', ''))
                    elif name is not None and change:
                        out.append(
                            Action(
                                'event' if name.startswith('event ') else 'state',
                                f'{change[0]} {change[1]} {"in" if change[0] == "Set flags" else "to"} {name}',
                                _exact(value),
                            )
                        )
                    elif name is None:
                        internal.append(f'0x{address:08X}')
                    elif name.startswith('event '):
                        n = _const(value)
                        state = script.event_value(n & 0xFF) if n is not None else None
                        out.append(
                            Action('event', f'Set {name} to {state or "a worked-out state"}', _exact(value))
                        )
                    else:
                        out.append(Action('state', f'Set {name} to {said or "a worked-out value"}', ''))
                continue
            _, base, off, value = e
            who = _who(base)
            if base == ('arg',) and off == step:
                n = _const(value)
                if n is None and value[0] == 'op' and value[1] == '+':
                    moved_to = 'next'
                else:
                    moved_to = n if n is not None else 'next'
            elif off in POSITION:
                place(who, POSITION[off], value)
            elif off == FACING:
                out.append(self.turn(who, value))
            elif off in MOTION and not _spawned(base):
                if who not in motion:
                    motion[who] = []
                    out.append(('motion', who))
                motion[who].append(f'+0x{off:02X}')
            elif base == ('arg',) and off in TIMERS and _const(value) is not None and _const(value) > 1:
                out.append(Action('timer', f'Set a timer of {_const(value)} ticks', f'field +0x{off:02X}'))
            elif base == ('arg',) and off in TIMERS:
                continue
            elif _spawned(base):
                if off == 0x1C and _const(value) is not None:
                    spawn_setup.append(f'behaviour 0x{value[1]:08X}')
                else:
                    spawn_setup.append(f'+0x{off:02X}')
            elif off in (0x5E, 0x60) and base[0] == 'g':
                out.append(Action('item', f'Change how {who} behaves', f'+0x{off:02X}'))
            else:
                internal.append(f'{who} +0x{off:02X}')
        done = []
        for entry in out:
            if isinstance(entry, Action):
                done.append(entry)
            elif entry[0] == 'place':
                done.append(self.placing(entry[1], places[entry[1]]))
            else:
                done.append(
                    Action(
                        'move',
                        f'Update how {entry[1]} is moving (speed, path)',
                        'fields ' + ', '.join(sorted(set(motion[entry[1]]))),
                    )
                )
        if spawn_setup:
            done.append(Action('spawn', 'Set up the new actor', ', '.join(spawn_setup)))
        if internal:
            done.append(
                Action(
                    'state',
                    f'Update internal values ({len(set(internal))})',
                    ', '.join(sorted(set(internal))),
                )
            )
        merged = {}
        for a in done:
            had = merged.get(a.text)
            tip = ', '.join(t for t in dict.fromkeys((had.tip if had else '', a.tip)) if t)
            merged[a.text] = Action(a.kind, a.text, tip)
        return list(merged.values()), moved_to

    def placing(self, who, parts):
        said = {part: _value(v) for part, v in parts.items()}
        if all(v is not None for v in said.values()):
            text = ', '.join(f'{p} {said[p]}' for p in ('X', 'height', 'depth') if p in said)
            return Action('move', f'Set position of {who}: {text}', '')
        return Action(
            'move', f'Move {who} ({", ".join(p for p in ("X", "height", "depth") if p in parts)})', ''
        )

    def turn(self, who, value):
        n = _const(value)
        if n is not None:
            return Action('move', f'Turn {who} to {(n & 0xFFF) * 360 / 4096:.0f}°', '')
        return Action('move', f'Turn {who}', '')

    def call(self, name, target, args, sub):
        consts = [_const(a) if a[0] == 'c' else None for a in args]
        consts = [None if v is None else v & 0xFFFFFFFF for v in consts]
        where = '' if target is None else f'{name} at 0x{target:08X}'
        bare = name.lstrip('f_') if name.startswith('f_') else name
        if (
            bare in MATH
            or name in MATH
            or (name.startswith('0x') and target is not None and 0x80080000 <= target < script.BASE)
        ):
            return []
        said = None if target is None else self.plain_call(name, consts)
        if said == '':
            return []
        if said is not None and said != name:
            return [Action(_kind(said), said[:1].upper() + said[1:], where)]
        if name in ASKS:
            return []
        if sub:
            inner = []
            for conds, effects, _result in sub:
                inner.extend(self.actions(effects, None)[0])
            inner = list(dict.fromkeys(inner))
            if inner:
                return inner
        if name.startswith('f_'):
            return [Action('run', _words(name)[:1].upper() + _words(name)[1:], where)]
        own = None if target is None else self.name_unknown(target)
        if own:
            return [Action('run', f'Area routine: {_words(own.replace("_", " ")) or own}', where)]
        return [Action('run', "Run an area routine without a known name", where)]

    # --- tests ---------------------------------------------------------

    def condition(self, cond, timer=None):
        """(sentence, exact test) for (left, relation, right)."""
        left, op, right = cond
        exact = f'{_exact(left)} {op} {_exact(right)}'
        n = _const(right)
        positive = op in ('!=', '>=', '>')
        if left[0] == 'ret':
            asked = (
                ASKS.get(left[1])
                or f'“{_words(left[1]) if left[1].startswith("f_") else "an area routine"}” says yes'
            )
            if n == 0 and op in ('==', '!='):
                return (asked if op == '!=' else f'not yet: {asked}'), exact
        reads = list(_parts(left))
        counting = n == 0 or (left[0] == 'op' and left[1] == '+' and _const(left[3]) == 1)
        if counting and any(v[0] == 'f' and v[2] in TIMERS and v[1] == ('arg',) for v in reads):
            if left[0] == 'op' and _const(left[3]) == 1 and left[1] == '+' and n is not None and n > 1:
                return f'{n} ticks have passed' if positive else f'fewer than {n} ticks have passed', exact
            length = f'{timer} ticks have' if timer else 'the timer has'
            return (f'{length} run out' if op in ('==', '<', '<=') else f'{length} not run out'), exact
        if left[0] == 'g' and left[1] == SPAWNED and n == 0 and op in ('==', '!='):
            return f'there is {"no" if op == "==" else "a"} spawned pickup', exact
        if left[0] == 'g':
            name = _global_name(left[1])
            if name and name.startswith('count of ') and n == 0:
                return f'Tomba {"has no" if op == "==" else "has"} {name[9:]}', exact
            if name and name.startswith('event ') and n is not None and op in ('==', '!='):
                return f'{name} {"is" if op == "==" else "is not"} {script.event_value(n & 0xFF)}', exact
            if name and n is not None:
                return f'{name} {op} {n}', exact
        if left[0] == 'op' and left[1] == '&' and left[2][0] == 'g':
            name = _global_name(left[2][1])
            if name:
                return f'{name} {"passes" if op == "==" else "fails"} its flag test', exact
        if left[0] == 'f' and left[2] in FIELDS and n is not None:
            return f'the {FIELDS[left[2]]} of {_who(left[1])} {op} {n}', exact
        if any((v[0] == 'f' and (v[2] in POSITION or v[2] in MOTION or v[2] == FACING)) for v in reads):
            what = 'facing' if any(v[0] == 'f' and v[2] == FACING for v in reads) else 'movement'
        else:
            what = 'internal'
        key = (_exact(left), _exact(right), op in ('==', '!='), op in ('<', '>='))
        letter = self.checks.setdefault(key, chr(ord('A') + len(self.checks) % 26))
        return f'{what} check {letter} {"passes" if positive else "fails"}', exact


def _exact(value):
    from game.native_code import native_decode

    try:
        return native_decode.text(value, script._global)
    except (TypeError, IndexError, KeyError):
        return '?'


def _kind(said):
    low = said.lower()
    for kind, words in (
        ('anim', ('animation',)),
        ('sound', ('sound', 'music', 'vibrate')),
        ('camera', ('camera',)),
        ('message', ('message',)),
        ('item', ('give', 'take', 'pickup')),
        ('event', ('event',)),
        ('spawn', ('spawn', 'create')),
        ('move', ('turn', 'move', 'face')),
    ):
        if any(w in low for w in words):
            return kind
    return 'run'


def _switch(paths):
    """The actor byte (or other value) the routine's steps are told apart by."""
    first = Counter(c[0] for p in paths for c in p['conds'] if c[1] == '==' and c[2][0] == 'c')
    steps = [v for v in first if v[0] == 'f' and v[1] == ('arg',) and v[2] in STEP_FIELDS]
    return max(steps, key=first.get) if steps else None


def _common(lists):
    return [a for a in lists[0] if all(a in other for other in lists[1:])] if lists else []


def _result_words(result):
    n = _const(result)
    return {1: None, 2: 'Go on to the next row', 3: 'Take this command’s jump'}.get(n, None)


class _Writer:
    def __init__(self, reader):
        self.reader, self.rows, self.timer = reader, [], None

    def row(self, depth, kind, text, tip=''):
        self.rows.append(Row(depth, kind, text, tip))

    def act(self, depth, actions):
        for a in actions:
            self.row(depth, a.kind, a.text, a.tip)
            if a.kind == 'timer':
                self.timer = int(re.search(r'\d+', a.text).group())

    def sentence(self, conds):
        said = [self.reader.condition(c, self.timer) for c in conds]
        # A counter that is read twice can have two values; the later test is used.
        said = [
            x
            for n, x in enumerate(said)
            if not any(
                y[0] == x[0].replace(' run out', ' not run out') != x[0]
                or x[0] == y[0].replace(' run out', ' not run out') != y[0]
                for y in said[n + 1 :]
            )
        ]
        return ' and '.join(dict.fromkeys(s for s, _ in said)), ' and '.join(e for _, e in said)

    def step(self, depth, items, number):
        """The paths of one step: [(conds, actions, next step, result)]."""
        # A spawn that failed is only tried again next tick.
        items = [i for i in items if not any(_spawned(c[0]) and c[1] == '==' for c in i[0])]
        items = [([c for c in conds if not _spawned(c[0])], a, n, r) for conds, a, n, r in items]
        if not items:
            return
        loops = [i for i in items if i[2] is None and _const(i[3]) == 0]
        exits = [i for i in items if i not in loops]
        if loops and exits:
            every = _common([i[1] for i in loops])
            shared = _common([i[0] for i in exits])
            until, exact = self.sentence(shared) if shared else ('it is done', '')
            if every:
                self.row(depth, 'wait', f'Repeat every tick until {until}:', exact)
                self.act(depth + 1, every)
            else:
                self.row(depth, 'wait', f'Wait until {until}', exact)
            items = [
                ([c for c in conds if c not in shared], [x for x in a if x not in every], n, r)
                for conds, a, n, r in exits
            ]
        elif loops:
            self.row(depth, 'wait', "Every tick (without an end condition here):")
            depth, items = depth + 1, loops
        self.branches(depth, items, number)

    def branches(self, depth, items, number):
        every = _common([i[1] for i in items])
        outcomes = {(tuple(x for x in i[1] if x not in every), i[2], _const(i[3])) for i in items}
        if len(outcomes) == 1:
            _c, actions, target, result = items[0]
            self.act(depth, actions)
            self.after(depth, target, result, number)
            return
        before = []
        shown = set()
        for conds, actions, target, result in items:
            key = (tuple(conds), tuple(actions), target, _const(result))
            if key in shown:
                continue
            shown.add(key)
            keep = 0
            while keep < min(len(conds), len(before)) and conds[keep] == before[keep]:
                keep += 1
            fresh = conds[keep:]
            if fresh:
                said, exact = self.sentence(fresh)
                self.row(depth + (1 if keep else 0), 'if', f'If {said}:', exact)
            elif not conds:
                self.row(depth, 'if', 'Otherwise:')
            inner = depth + 1 + (1 if keep and fresh else 0)
            self.act(inner, actions)
            self.after(inner, target, result, number)
            before = conds

    def after(self, depth, target, result, number):
        if isinstance(target, int) and number is not None and target != number + 1:
            self.row(depth, 'flow', f'Go to step {target + 1}')
        words = _result_words(result)
        if words:
            self.row(depth, 'flow', words)


def build(exe, overlay, address, plain_call=None, name_unknown=None):
    """The routine at `address` as a Block; empty rows when nothing was read."""
    from game.events import event_preview
    from game.native_code import native_decode

    plain_call = plain_call or event_preview._plain_call
    if name_unknown is None:

        def name_unknown(target):
            from game.native_code import fun_names

            if target < script.BASE:
                return None
            return fun_names.name_for(exe, overlay, '', target)

    try:
        paths = native_decode.structured(exe, overlay, address, plain_call, script._symbol, script._global)
    except (ValueError, IndexError, KeyError, TypeError, RecursionError):
        paths = []
    if not paths:
        return Block(_tr('Script routine (could not be read)'), [])
    reader = _Reader(exe, overlay, plain_call, name_unknown)
    switch = _switch(paths)
    step = switch[2] if switch else None
    phases = {}
    for p in paths:
        conds, number = list(p['conds']), None
        if switch:
            for c in conds:
                if c[0] == switch and c[1] == '==' and c[2][0] == 'c':
                    number = c[2][1]
                    break
            conds = [c for c in conds if c[0] != switch]
        actions, target = reader.actions(p['effects'], step)
        if target == 'next':
            target = None if number is None else number + 1
        phases.setdefault(number, []).append((conds, actions, target, p['result']))
    writer = _Writer(reader)
    numbered = sorted(n for n in phases if n is not None)
    for number in numbered:
        if len(numbered) > 1:
            writer.row(0, 'step', f'Step {number + 1}')
        writer.step(1 if len(numbered) > 1 else 0, phases[number], number)
    if None in phases:
        if numbered:
            writer.row(0, 'step', 'In any other case')
        writer.step(1 if numbered else 0, phases[None], None)
    rows = writer.rows
    if len(rows) > MAX_ROWS:
        rows = rows[:MAX_ROWS] + [
            Row(0, 'flow', f'… {len(rows) - MAX_ROWS} more rows (see the Native code tab)', '')
        ]
    rows = [Row(r.depth, r.kind, _loc(r.text), r.tip) for r in rows]
    return Block(_loc(_title(writer.rows)), rows)


def _title(rows):
    seen = {}
    for r in rows:
        if (
            r.kind in KINDS
            and r.kind != 'state'
            and not r.text.startswith(('Set up', 'Update', 'Run an area'))
        ):
            seen.setdefault(r.kind, r.text)
    picked = [seen[k] for k in KINDS if k in seen][:2]
    if picked:
        return ' + '.join(picked)
    for r in rows:
        if r.kind in ('state', 'wait', 'timer'):
            return r.text.rstrip(':')
    return 'Wait or check, then go on'
