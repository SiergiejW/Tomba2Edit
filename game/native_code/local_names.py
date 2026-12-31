"""Readable names for the variables the decompiler numbered (iVar4, param_1, local_20).

The compiler kept no names, so these are derived from what the code does with a variable: the field
it is read from, the routine whose result it holds, the parameter it is passed as, how it counts.
Ghidra also reuses one variable for unrelated values. Those are separated first: an assignment and
the uses it can reach form one group, and each group gets its own name. In the previews, storage
and type provide a last resort. The declaration shows the original name in a comment.

data/labels/local_names.tsv has names chosen by hand, which take precedence.
"""

from collections import Counter
from functools import lru_cache
import re

from game.native_code import game_names
import resources

GENERATED = re.compile(
    r'(?:[a-zA-Z]+Var\d+|param_\d+|local_(?:res)?[0-9a-f]+|[a-zA-Z]+StackX?_?[0-9a-f]+'
    r'|unaff_(?:s\d|retaddr)|extraout_var(?:_\d+)?|in_(?:(?:stack|register)_[0-9a-f]+|[avtk]\d|hi|lo|at|zero)'
    r'|(?:a|r0|r1|v0)(?:_\d\d)?|arg\d+|(?:temp|var)_[a-z]\w*)$'
)
_TOKEN = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[A-Za-z_]\w*|\d\w*(?:\.\d+)?'
    r'|->|<<=|>>=|\+\+|--|&&|\|\||[-+*/%&|^=!<>]=|<<|>>|\S',
    re.S,
)
_TYPE_WORD = re.compile(
    r'(?:void|char|short|int|long|float|double|signed|unsigned|struct|union|enum|const|volatile|bool|byte'
    r'|ushort|uint|ulong|uchar|schar|wchar_t|word|dword|code|undefined\d?|[us]\d+|u_\w+|Tomba2\w+|[A-Z][A-Z0-9_]{2,})$'
)
_KEYWORDS = {
    *'if else for while do switch case default break continue return goto sizeof'.split(),
    *'void char short int long float double signed unsigned struct union enum const volatile static'.split(),
    *'bool byte ushort uint ulong uchar code true false register extern typedef'.split(),
}

# Actor layout, by offset: what the game's own movement and state code uses each field for.
ACTOR = {
    0x02: 'kind', 0x03: 'variant', 0x04: 'state', 0x05: 'phase', 0x06: 'subphase', 0x07: 'step',
    0x10: 'linked_actor', 0x1C: 'callback', 0x28: 'object_flags',
    0x2C: 'pos_x', 0x2E: 'pos_x', 0x30: 'pos_y', 0x32: 'pos_y', 0x34: 'pos_z', 0x36: 'pos_z',
    0x29: 'ground_contact', 0x2B: 'item_contact', 0x38: 'animation_controller', 0x3C: 'model_resource',
    0x40: 'timer', 0x42: 'action_timer', 0x44: 'speed', 0x46: 'animation_id',
    0x48: 'velocity_x', 0x4A: 'velocity_y', 0x4C: 'velocity_z',
    0x54: 'rot_x', 0x56: 'yaw', 0x58: 'rot_z', 0x68: 'item_id', 0x6A: 'interior_id',
    0x6C: 'script_command', 0x70: 'script_active', 0x71: 'script_flags', 0x72: 'script_arg_1',
    0x76: 'script_arg_3', 0x78: 'script_step', 0x79: 'animation_complete', 0x7C: 'animation_table',
    0x2A: 'zone', 0x5F: 'contact_side', 0x80: 'radius', 0x82: 'width', 0x84: 'height_offset', 0x86: 'height',
    0xB8: 'scale_x', 0xBA: 'scale_y', 0xBC: 'scale_z',
    **{at: f'model_part_{(at - 0xC0) // 4}' for at in range(0xC0, 0x100, 4)},
}  # fmt: skip
# Fields the pickup layout names after pickups, although every actor uses them.
_FIELDS = {
    'lifecycle_state': 'state', 'pickup_phase': 'phase', 'special_phase': 'subphase', 'effect_phase': 'step',
    'action_phase': 'phase', 'action_subphase': 'subphase', 'health_timer': 'timer', 'state_timer': 'timer',
    'linked_object': 'linked_actor', 'reward_type': 'variant', 'lifecycle_callback': 'callback',
    'position_x': 'pos_x', 'position_y': 'pos_y', 'position_z': 'pos_z', 'facing_yaw': 'yaw',
    'effect_enabled': 'field_60', 'effect_id': 'field_62', 'effect_flags': 'field_64',
    'pickup_behavior': 'field_5e', 'linked_reward_flags': 'field_5f', 'reward_delay': 'field_74',
    'interior_only': 'field_be', 'forward_speed': 'speed',
}  # fmt: skip
_RETURNS = {
    'rsin': 'sine', 'rcos': 'cosine', 'csin': 'sine', 'ccos': 'cosine', 'ratan2': 'angle',
    'SquareRoot0': 'distance', 'SquareRoot12': 'distance', 'f_IntegerSquareRootRounded': 'distance',
    'f_ApproximateVectorLength3D': 'distance', 'rand': 'random', 'strlen': 'length', 'VSync': 'vsync_count',
    'f_TestAndQueueActorForRender': 'visible', 'f_AllocateActorModelPart': 'part',
    'f_StartEvent': 'started', 'open': 'file', 'CdControl': 'ok', 'TestEvent': 'event_fired',
}  # fmt: skip
_ARGUMENTS = {
    'rsin': ('angle',), 'rcos': ('angle',), 'ratan2': ('atan_y', 'atan_x'),
    'LoadImage': ('rect', 'pixels'), 'StoreImage': ('rect', 'pixels'), 'MoveImage': ('rect', 'x', 'y'),
    'ClearImage': ('rect', 'red', 'green', 'blue'), 'memcpy': ('dest', 'source', 'size'),
    'memset': ('dest', 'value', 'size'), 'bzero': ('dest', 'size'), 'strlen': ('text',),
    'strcpy': ('dest', 'source'), 'strcmp': ('text', 'other_text'), 'RotMatrix': ('rotation', 'matrix'),
    'TransMatrix': ('matrix', 'translation'), 'ScaleMatrix': ('matrix', 'scale'),
    'SetRotMatrix': ('matrix',), 'SetTransMatrix': ('matrix',), 'gte_SetRotMatrix': ('matrix',),
    'gte_SetTransMatrix': ('matrix',), 'MulMatrix0': ('matrix_a', 'matrix_b', 'matrix_out'),
    'gte_ldv0': ('vertex',), 'gte_ldv3': ('vertex_a', 'vertex_b', 'vertex_c'),
    'gte_stsxy3_gt3': ('packet',), 'gte_stsxy3_gt4': ('packet',), 'gte_stopz': ('gte_result',), 'gte_stflg': ('gte_result',),
    'gte_stotz': ('depth',), 'gte_stFLAG': ('gte_flags',), 'AddPrim': ('ot', 'packet'), 'addPrim': ('ot', 'packet'),
    'f_PlaySoundEffect': ('sound_id', 'pitch_offset', 'volume_offset'), 'f_SetActorAnimation': ('actor', 'animation_id', 'blend_frames'),
    'f_SetActorAnimationIfChanged': ('actor', 'animation_id', 'blend_frames'),
    'f_SpawnTransientEffect': ('effect_id',), 'f_SpawnTransientEffectAtFixedPosition': ('effect_id', 'position'),
    'f_SpawnTransientEffectAtShortPosition': ('effect_id', 'position'),
    'f_SpawnFlaggedTransientEffectAtFixedPosition': ('effect_id', 'position', 'draw_depth'),
    'f_SetCameraFocusPosition': ('position',), 'f_StartEvent': ('event_id',),
}  # fmt: skip
_BY_TYPE = {
    'RECT': 'rect', 'MATRIX': 'matrix', 'SVECTOR': 'vector', 'VECTOR': 'vector', 'CVECTOR': 'color',
    'DVECTOR': 'screen_pos', 'Tomba2PickupObject': 'actor', 'Tomba2PlayerActor': 'tomba',
    'Tomba2UiRect': 'ui_rect', 'Tomba2UiRenderStyle': 'style', 'Tomba2PauseMenuState': 'menu', 'Tomba2DialogueActor': 'dialogue',
}  # fmt: skip


_BINARY = set('+ - * / % & | ^ << >> < > <= >= == != && || ?'.split())


class _Unreadable(Exception):
    """The C has a construct the flow reader does not know."""


def _snake(name):
    name = re.sub(r'([a-z0-9])([A-Z])|([A-Z])(?=[A-Z][a-z])', lambda m: (m[1] or m[3]) + '_' + (m[2] or ''), name)
    return re.sub(r'\W+|_+', '_', name).strip('_').lower()


def _from_routine(name):
    """What the result of routine `name` is, from its name."""
    if name in _RETURNS:
        return _RETURNS[name]
    m = re.match(r'f_([A-Z][a-z]+)(\w*)$', name)
    if not m:
        return None
    verb, words = m[1], re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', m[2])
    for n, word in enumerate(words):  # the object of the verb ends at the first preposition
        if word in ('From', 'To', 'Toward', 'At', 'For', 'By', 'With', 'In', 'On', 'Against', 'Along', 'And', 'If', 'Into', 'Or'):
            words = words[:n]
            break
    if verb in ('Test', 'Is'):
        for part, short in (('Overlap', 'overlaps'), ('Visib', 'visible'), ('AngleSide', 'angle_side')):
            if part in m[2]:
                return short
    noun = '_'.join(w.lower() for w in words[-2:])
    if verb in ('Test', 'Is', 'Can', 'Has', 'Was', 'Should', 'Check'):
        return {'Can': 'can_', 'Has': 'has_'}.get(verb, 'is_') + '_'.join(w.lower() for w in words[-4:]) if noun else None
    if verb == 'Count':
        return noun + '_count' if noun else None
    if verb == 'Try':
        return 'succeeded'
    if verb in ('Get', 'Find', 'Calculate', 'Spawn', 'Allocate', 'Create', 'Select', 'Resolve', 'Read', 'Step', 'Query',
                'Classify', 'Project', 'Compute', 'Load', 'Clamp', 'Interpolate', 'Probe'):  # fmt: skip
        return noun or None
    return 'result'


@lru_cache(maxsize=1)
def _chosen():
    """{(image, routine, original): [name of each group, in code order]} of the names chosen by hand."""
    out = {}
    try:
        with open(resources.bundled('data', 'labels', 'local_names.tsv'), encoding='utf-8') as rows:
            for row in rows:
                cells = row.rstrip('\n').split('\t')
                if len(cells) >= 4 and not row.startswith('#'):
                    out[tuple(cells[:3])] = cells[3].split(',')
    except OSError:
        pass
    return out


@lru_cache(maxsize=None)
def _parameters(routine, depth=2, tag=None):
    """The names of the routine's parameters. A numbered one is named by what the routine does with
    it, following `depth` levels of calls, else None."""
    if routine in _ARGUMENTS:
        return _ARGUMENTS[routine]
    from game.native_code import decomp_view as dv

    at = dv.body_line(routine, tag)
    if at is None:
        return ()
    head = ''
    for line in dv._lines[at : at + 8]:
        if line.strip() == '{':
            break
        head += line
    inside = head[head.find('(') + 1 : head.rfind(')')]
    own = {}
    if depth and 'param_' in inside:
        end = at
        while end < len(dv._lines) - 1 and dv._lines[end] != '}':
            end += 1
        rows = [line for line in dv._lines[at : end + 1] if not line.startswith('//')]
        try:
            r = _Routine(dv._defined('\n'.join(rows)))
            namer = _Namer(r, r.groups(), depth - 1, tag)
            names = namer.run()
            for k in reversed(range(len(namer.groups))):
                if namer.groups[k][0] in r.params:
                    own[namer.groups[k][0]] = names.get(k)
        except (_Unreadable, IndexError, KeyError, RecursionError):
            pass
    out = []
    for cell in inside.split(','):
        m = re.search(r'(\w+)\s*(?:\[\w*\])?\s*$', cell)
        name = m[1] if m else ''
        if GENERATED.match(name) or name in ('void', '') or len(name) < 3:
            kind = re.match(r'\s*(?:struct )?(\w+)', cell)
            name = own.get(name) or (_BY_TYPE.get(kind[1]) if kind and '*' in cell else None)
            # 'actor_b' only says that the callee has two
            name = name and re.sub(r'(?<=\w\w)_[b-w]$', '', name)
        out.append(name and _snake(name))
    return tuple(out)


class _Routine:
    def __init__(self, text):
        self.text = text
        found = [m for m in _TOKEN.finditer(text) if not m[0].startswith(('//', '/*'))]
        self.tokens = [m[0] for m in found]
        self.at = [m.start() for m in found]
        self.match = self._brackets()
        try:
            self.body = self.tokens.index('{')
        except ValueError:
            raise _Unreadable from None
        # 2Tombi2Decomp's short names were chosen by its author; in the export they are Ghidra's.
        self.kept = {'a', 'r0', 'r1', 'v0'} if text.startswith('// 2Tombi2Decomp') else set()
        self.name, self.params = self._head()
        self.types = dict(self.params)
        self.declared = {}  # name -> token index of its declaration
        self.nodes = []  # [events, successors]
        self.labels, self.jumps = {}, []
        self.breaks, self.continues = [], []
        self._declarations()

    # ---- reading

    def _brackets(self):
        pairs, stack = {}, []
        for n, t in enumerate(self.tokens):
            if t in ('(', '[', '{'):
                stack.append(n)
            elif t in (')', ']', '}'):
                if not stack:
                    raise _Unreadable
                pairs[stack.pop()] = n
        if stack:
            raise _Unreadable
        return pairs

    def _head(self):
        T = self.tokens
        opening = next((n for n in range(self.body) if T[n] == '('), None)
        if opening is None or not opening:
            raise _Unreadable
        out, start, end = {}, opening + 1, self.match[opening]
        for n in range(opening + 1, end + 1):
            if n == end or T[n] == ',':
                words = [t for t in T[start:n] if re.match(r'[A-Za-z_]|\*', t)]
                if len(words) > 1 and GENERATED.match(words[-1]) and words[-1] not in self.kept:
                    out[words[-1]] = ' '.join(words[:-1])
                start = n + 1
        return T[opening - 1], out

    def _declaration_end(self, n):
        """The token after the declaration at `n`, or None when it is not one."""
        T, k = self.tokens, n
        words = 0
        while re.match(r'[A-Za-z_]\w*$', T[k]) and T[k] not in ('return', 'goto', 'case', 'else', 'do', 'default'):
            words += 1
            k += 1
        stars = 0
        while T[k] == '*':
            stars += 1
            k += 1
        if stars:
            if not words or not re.match(r'[A-Za-z_]\w*$', T[k]):
                return None
            k += 1
        elif words < 2:
            return None
        return k if T[k] in (';', '=', '[', ',') else None

    def _declarations(self):
        T, n = self.tokens, self.body + 1
        while n < len(T):
            k = self._declaration_end(n)
            if k is None:
                break
            name = T[k - 1]
            end = k
            while T[end] != ';':
                end = self.match.get(end, end) + 1
            if GENERATED.match(name) and name not in self.kept and T[k] in (';', '['):
                self.types[name] = ' '.join(T[n : k - 1])
                self.declared[name] = (n, k - 1, T[k] == ';' and end == k)
            elif T[k] in ('=', ','):
                break  # initialised, or several in one: read as ordinary statements
            n = end + 1
        self.first = n

    # ---- flow

    def _node(self, before, start=None, end=None):
        events = self._events(start, end) if start is not None else []
        self.nodes.append([events, set()])
        here = len(self.nodes) - 1
        for p in before:
            self.nodes[p][1].add(here)
        return here

    def _events(self, start, end):
        """[(order, token, name, 'use' | 'def' | 'both', certain)] of tokens[start:end] as they happen."""
        T, out = self.tokens, []
        short = any(t in ('&&', '||', '?') for t in T[start:end])
        for n in range(start, end):
            name = T[n]
            if name not in self.types or (n and T[n - 1] in ('->', '.')):
                continue
            before = T[n - 1] if n > start else ''
            after = T[n + 1] if n + 1 < len(T) else ''
            if after == '=' and before in ('', '(', ',', '=', '&&', '||', '?', ':'):
                stop, k = end, n + 2
                while k < end:
                    if T[k] in (')', ',', ';', ']') or T[k] in ('&&', '||', ':'):
                        if T[k] not in ('&&', '||', ':'):
                            stop = k
                            break
                    k = self.match.get(k, k) + 1
                out.append((stop - 0.5 + (end - n) * 1e-6, n, name, 'def', not short))
            elif after in ('++', '--') or before in ('++', '--') or (
                after in ('+=', '-=', '*=', '/=', '%=', '&=', '|=', '^=', '<<=', '>>=') and before in ('', '(', ',')
            ):
                out.append((n, n, name, 'both', not short))
            else:
                out.append((n, n, name, 'use', True))
        return sorted(out)

    def _until(self, n, mark=';'):
        T = self.tokens
        while T[n] != mark:
            n = self.match.get(n, n) + 1
            if n >= len(T):
                raise _Unreadable
        return n

    def _block(self, n, end, before):
        while n < end:
            n, before = self._statement(n, before)
        return before

    def _statement(self, n, before):
        """(the token after the statement at `n`, the nodes it can leave from)."""
        T = self.tokens
        t = T[n]
        if t == ';':
            return n + 1, before
        if t == '{':
            return self.match[n] + 1, self._block(n + 1, self.match[n], before)
        if t in ('case', 'default'):
            raise _Unreadable  # only inside a switch, which reads them itself
        if T[n + 1] == ':' and re.match(r'[A-Za-z_]', t):
            here = self._node(before)
            self.labels[t] = here
            if T[n + 2] in ('}', 'case', 'default'):
                return n + 2, [here]
            return self._statement(n + 2, [here])
        if t == 'if':
            close = self.match[n + 1]
            test = self._node(before, n + 2, close)
            after, out = self._statement(close + 1, [test])
            if after < len(T) and T[after] == 'else':
                after, other = self._statement(after + 1, [test])
                return after, list({*out, *other})
            return after, list({*out, test})
        if t == 'while':
            close = self.match[n + 1]
            test = self._node(before, n + 2, close)
            after, out = self._loop(close + 1, [test], test)
            leave = self.breaks.pop()
            for p in out:
                self.nodes[p][1].add(test)
            endless = ''.join(T[n + 2 : close]) in ('true', '1')
            return after, leave + ([] if endless else [test])
        if t == 'do':
            head, test = self._node(before), self._node([])
            after, out = self._loop(n + 1, [head], test)
            leave = self.breaks.pop()
            if T[after] != 'while':
                raise _Unreadable
            close = self.match[after + 1]
            self.nodes[test][0] = self._events(after + 2, close)
            for p in out:
                self.nodes[p][1].add(test)
            self.nodes[test][1].add(head)
            endless = ''.join(T[after + 2 : close]) in ('true', '1')
            return close + 2, leave + ([] if endless else [test])
        if t == 'for':
            close = self.match[n + 1]
            a = self._until(n + 2)
            b = self._until(a + 1)
            test = self._node([self._node(before, n + 2, a)], a + 1, b)
            step = self._node([], b + 1, close)
            after, out = self._loop(close + 1, [test], step)
            leave = self.breaks.pop()
            for p in out:
                self.nodes[p][1].add(step)
            self.nodes[step][1].add(test)
            return after, leave + ([] if a + 1 == b else [test])
        if t == 'switch':
            close = self.match[n + 1]
            test = self._node(before, n + 2, close)
            if T[close + 1] != '{':
                raise _Unreadable
            k, end = close + 2, self.match[close + 1]
            self.breaks.append([])
            out, default = [], False
            while k < end:
                if T[k] in ('case', 'default'):
                    default |= T[k] == 'default'
                    k = self._until(k, ':') + 1
                    out = list({*out, test})
                else:
                    k, out = self._statement(k, out)
            return end + 1, list({*out, *self.breaks.pop(), *([] if default else [test])})
        end = self._until(n)
        if t == 'goto':
            self.jumps.append((self._node(before), T[n + 1]))
            return end + 1, []
        if t in ('break', 'continue'):
            stack = self.breaks if t == 'break' else self.continues
            if not stack:
                raise _Unreadable
            here = self._node(before)
            stack[-1].append(here) if t == 'break' else self.nodes[here][1].add(stack[-1])
            return end + 1, []
        if t == 'return':
            self._node(before, n + 1, end)
            return end + 1, []
        return end + 1, [self._node(before, n, end)]

    def _loop(self, n, before, again):
        self.breaks.append([])
        self.continues.append(again)
        after, out = self._statement(n, before)
        self.continues.pop()
        return after, out

    def groups(self):
        """{name: [[tokens of one group], ...]}, in code order. Also sets self.undefined: names
        used where no assignment reaches."""
        T = self.tokens
        entry = self._node([])
        self._block(self.first, self.match[self.body], [entry])
        for source, label in self.jumps:
            if label not in self.labels:
                raise _Unreadable
            self.nodes[source][1].add(self.labels[label])
        whole = self._whole()
        parent = {}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        self.undefined = set()
        # One bit for each assignment; the value on entry is an assignment too.
        ids, masks = [], {}

        def new(key, name):
            ids.append(key)
            masks[name] = masks.get(name, 0) | 1 << (len(ids) - 1)
            parent.setdefault(key, key)
            return 1 << (len(ids) - 1)

        live = [v for v in self.types if v not in whole]
        begin = 0
        for v in live:
            begin |= new(('entry', v), v)
        bits = {}
        for events, _ in self.nodes:
            for _o, n, v, kind, _c in events:
                parent.setdefault(n, n)
                if v not in whole and kind != 'use':
                    bits[n] = new(n, v)
        inputs = [0] * len(self.nodes)
        inputs[entry] = begin

        def leave(node, state, visit=None):
            for _o, n, v, kind, certain in self.nodes[node][0]:
                if v in whole:
                    continue
                if visit and kind != 'def':
                    visit(n, v, state & masks[v])
                if kind != 'use':
                    state = (state & ~masks[v] if certain else state) | bits[n]
            return state

        reached, work = {entry}, [entry]
        while work:
            node = work.pop()
            state = leave(node, inputs[node])
            for s in self.nodes[node][1]:
                merged = inputs[s] | state
                if merged != inputs[s] or s not in reached:
                    inputs[s] = merged
                    reached.add(s)
                    work.append(s)

        def join(n, v, state):
            sources = []
            while state:
                low = state & -state
                sources.append(ids[low.bit_length() - 1])
                state ^= low
            real = [s for s in sources if s != ('entry', v) or v in self.params]
            if not real:
                self.undefined.add(v)
                real = [('entry', v)]
            for s in real:
                parent[find(s)] = find(n)

        for node in range(len(self.nodes)):
            leave(node, inputs[node], join)
        out = {}
        for n, t in enumerate(T):
            if n >= self.first and t in self.types and n in parent:
                root = 'all' if t in whole else find(n)
                out.setdefault(t, {}).setdefault(root, []).append(n)
        for v in self.params:  # the group that has the value passed in comes first
            if v in live and v in out:
                root = find(('entry', v))
                if root in out[v]:
                    out[v] = {root: out[v].pop(root), **out[v]}
        return {v: list(g.values()) for v, g in out.items()}

    def _whole(self):
        """Variables that are never divided: arrays, structures, and those whose address is taken."""
        T, out = self.tokens, set()
        for v, (_n, k, plain) in self.declared.items():
            if not plain:
                out.add(v)
        for n in range(self.first, len(T)):
            if T[n] in self.types:
                if T[n + 1] == '.':
                    out.add(T[n])
                if T[n - 1] == '&' and self.at[n] == self.at[n - 1] + 1:
                    out.add(T[n])
        return out


class _Namer:
    def __init__(self, routine, groups, depth=2, tag=None):
        self.r = routine
        self.depth = depth
        self.tag = tag
        self.T = routine.tokens
        self.match = routine.match
        self.groups = [(v, g) for v, gs in groups.items() for g in gs]
        self.group_of = {n: k for k, (_v, g) in enumerate(self.groups) for n in g}
        self.names = {}
        self.angles = {
            int(at, 16)
            for at in re.findall(r'\br(?:sin|cos)\([^;]*?(?:field_| )0x(4[8ac])\)', routine.text)
        }
        self.walking = set()
        self.actors = self._actors()
        for k in list(self.actors):
            if self._walks(k):
                self.actors.discard(k)
                self.walking.add(k)

    # ---- what a variable is a pointer to

    def _type(self, k):
        return self.r.types[self.groups[k][0]]

    def _offset_after(self, n):
        """Offset in `(v + 0x2e)` when token n is v, else None."""
        T = self.T
        if T[n + 1] == '+' and T[n + 3] == ')' and re.match(r'(?:0x[0-9a-f]+|\d+)$', T[n + 2], re.I):
            return int(T[n + 2], 0)
        return None

    def _call_argument(self, n):
        """(routine, position) when token n is a whole argument of a call, casts and & aside."""
        T = self.T
        left = n - 1
        while T[left] in ('&', '-') and T[left - 1] in ('(', ',', ')') or (T[left] == ')' and self._is_cast_end(left)):
            left = left - 1 if T[left] in ('&', '-') else self._opening(left) - 1
        if T[left] not in ('(', ',') or T[n + 1] not in (',', ')'):
            return None
        place, k = 0, left
        while k > 0:
            if T[k] == ',':
                place += 1
            elif T[k] in (')', ']'):
                k = self._opening(k)
            elif T[k] == '(':
                break
            elif T[k] in (';', '{', '}'):
                return None
            k -= 1
        name = T[k - 1]
        if re.match(r'[A-Za-z_]\w*$', name) and name not in _KEYWORDS and not _TYPE_WORD.match(name):
            return name, place
        return None

    def _opening(self, close):
        if not hasattr(self, '_back'):
            self._back = {b: a for a, b in self.match.items()}
        return self._back[close]

    def _is_cast_end(self, close):
        a = self._opening(close)
        inside = self.T[a + 1 : close]
        return bool(inside) and all(t == '*' or _TYPE_WORD.match(t) for t in inside)

    def _actors(self):
        """Groups that point to an actor."""
        out = set()
        for k, (v, group) in enumerate(self.groups):
            kind = self._type(k)
            if re.search(r'Tomba2(PickupObject|PlayerActor) \*$', kind):
                out.add(k)
                continue
            if '*' in kind and not re.match(r'(void|undefined1?|uchar|byte|char|u8|s8) \*$', kind):
                continue
            seen = set()
            for n in group:
                at = self._offset_after(n)
                if at is not None:
                    seen.add(at)
                elif self.T[n + 1] == '[' and self.T[n + 3] == ']' and self.T[n + 2].isdigit():
                    seen.add(int(self.T[n + 2]))
                call = self._call_argument(n)
                if call:
                    given = _parameters(call[0], self.depth, self.tag)
                    if call[1] < len(given) and given[call[1]] in ('actor', 'controller', 'tomba', 'pickup'):
                        out.add(k)
            # State bytes or a collision size together with a position are the actor layout and no other.
            if seen & {4, 5, 6, 0x80, 0x82, 0x84, 0x86} and seen & {0x2C, 0x2E, 0x30, 0x32, 0x34, 0x36}:
                out.add(k)
        return out

    def _walks(self, k):
        """Whether the pointer moves by one slot at a time, so it is no longer the actor's start."""
        if self._first(self.groups[k][0]) == k and self.groups[k][0] in self.r.params:
            return False
        for n in self.groups[k][1]:
            span = self._assigned(n)
            if span and self.T[n - 1] in (';', '{', '}', ':'):
                a, b = self._strip(*span)
                if b - a > 1 and self.group_of.get(a + (self.T[a] == '&')) == k and self.T[a + 1] in ('+', '-', self.T[n]):
                    return True
        return False

    # ---- what an expression is

    def _strip(self, a, b):
        T = self.T
        while a < b:
            if T[a] == '(' and self.match[a] == b - 1:
                a, b = a + 1, b - 1
            elif T[a] == '(' and self._is_cast_end(self.match[a]) and self.match[a] + 1 < b:
                if self._split(self.match[a] + 1, b, _BINARY):
                    break  # the cast is of the first operand only
                a = self.match[a] + 1
            else:
                break
        return a, b

    def _split(self, a, b, operators):
        """Positions of the binary operators in tokens[a:b], outside brackets."""
        T, out, k = self.T, [], a
        while k < b:
            if k > a and T[k] in operators:
                p = T[k - 1]
                if re.match(r'\w', p) or p == ']' or (p == ')' and not self._is_cast_end(k - 1)):
                    out.append(k)
            k = self.match.get(k, k) + 1
        return out

    def _field(self, base, offset):
        if base in self.actors:
            if offset in self.angles:
                return 'angle'
            return ACTOR.get(offset, f'field_{offset:x}')
        return f'field_{offset:x}' if offset else None

    def _describe(self, a, b, depth=0):
        """A name for the value of tokens[a:b], None when nothing tells, ('group', k) for a copy,
        or 'constant'."""
        T = self.T
        a, b = self._strip(a, b)
        if a >= b or depth > 8:
            return None
        size = b - a
        if size == 1:
            t = T[a]
            if a in self.group_of:
                return ('group', self.group_of[a])
            if re.match(r"[\d']", t) or t in ('true', 'false', 'NULL'):
                return 'constant'
            return self._global(t)
        if T[a] in ('-', '~') and not self._split(a, b, {'+', '-', '*', '/', '&', '|', '>>', '<<'}):
            return self._describe(a + 1, b, depth + 1)
        for logical in ({'&&', '||'}, {'==', '!=', '<', '>', '<=', '>='}):
            if self._split(a, b, logical):
                return self._condition(a, b)
        if T[a] == '!':
            return 'condition'
        found = self._split(a, b, {'|', '^'})
        if found:
            return self._one_of(a, b, found, depth) or 'bits'
        found = self._split(a, b, {'&'})
        if found:
            inner = self._describe(a, found[-1], depth + 1)
            return inner if inner != 'constant' else None
        for operators in ({'<<', '>>'},):
            found = self._split(a, b, operators)
            if found:
                return self._describe(a, found[-1], depth + 1)
        found = self._split(a, b, {'+', '-'})
        if found:
            return self._sum(a, b, found, depth)
        found = self._split(a, b, {'*', '/', '%'})
        if found:
            last = found[-1]
            left, right = self._describe(a, last, depth + 1), self._describe(last + 1, b, depth + 1)
            if right == 'constant':
                return left if left != 'constant' else None
            if left == 'constant':
                return right
            if T[last] == '*' and left and left == right:
                return 'squared'
            if T[last] == '%':
                return left
            return self._scaled(left, right)
        if T[a] == '*':  # a read through a pointer
            return self._read(a + 1, b, depth)
        if T[a] == '&':
            inner = self._access(a + 1, b)
            return inner and inner + '_ptr'
        if re.match(r'[A-Za-z_]', T[a]) and T[a + 1] == '(' and self.match[a + 1] == b - 1:
            if re.match(r'(CONCAT|SUB|ZEXT|SEXT)\d', T[a]):
                return None
            return _from_routine(game_names.shown(T[a], self.tag) if T[a].startswith(('FUN_', 'func_')) else T[a])
        return self._access(a, b)

    def _scaled(self, left, right):
        """speed * sine and the like: the part of a length along one axis."""
        for one, other in ((left, right), (right, left)):
            one, other = self._resolved(one), self._resolved(other)
            if one in ('sine', 'cosine'):
                return 'offset_z' if one == 'sine' else 'offset_x'
        return None

    def _resolved(self, d):
        return self.names.get(d[1]) if isinstance(d, tuple) else d

    def _one_of(self, a, b, found, depth):
        edges = [a - 1, *found, b]
        got = {self._describe(p + 1, q, depth + 1) for p, q in zip(edges, edges[1:])} - {None, 'constant'}
        return got.pop() if len(got) == 1 else None

    def _sum(self, a, b, found, depth):
        T = self.T
        edges = [a - 1, *found, b]
        parts = [self._describe(p + 1, q, depth + 1) for p, q in zip(edges, edges[1:])]
        real = [(p, T[e] if e >= a else '+') for p, e in zip(parts, edges) if p != 'constant']
        if not real:
            return None
        if len(real) == 1:
            axis = re.match(r'(?:\w*_)?pos_([xyz])$', self._resolved(real[0][0]) or '')
            return 'delta_' + axis[1] if axis and real[0][1] == '-' else real[0][0]
        named = [(self._resolved(p), sign) for p, sign in real]
        if all(p == 'squared' for p, _ in named):
            return 'distance_squared'
        if len(named) == 2 and named[1][1] == '-':
            for p, _ in named:
                axis = p and re.match(r'(?:\w*_)?pos_([xyz])$', p)
                if axis:
                    return 'delta_' + axis[1]
            if any(p in ('yaw', 'angle') or (p or '').endswith('_yaw') for p, _ in named):
                return 'delta_angle'
            first = named[0][0]
            if first and first == named[1][0]:
                return first + '_delta'
        # A position with an offset is still that position.
        for p, _ in named:
            if p and re.match(r'(?:\w*_)?pos_[xyz]$', p):
                return re.search(r'pos_[xyz]$', p)[0]
        return None

    def _condition(self, a, b):
        ends = self._split(a, b, {'==', '!='})
        if len(ends) == 1 and not self._split(a, b, {'&&', '||', '<', '>', '<=', '>='}):
            other = self._describe(ends[0] + 1, b)
            left = self._resolved(self._describe(a, ends[0]))
            if left and left != 'constant' and other == 'constant' and self.T[ends[0]] == '!=':
                if self.T[ends[0] + 1 : b] in (['0'], ["'\\0'"]) and not left.startswith(('is_', 'has_')):
                    return 'has_' + left
        return 'condition'

    def _global(self, name):
        if name.startswith(('DAT_', 'PTR_', 'LAB_', 'D_', 'UNK_')):
            name = game_names.shown(name, self.tag)
        m = re.match(r'(?:src|g)_(?:sp_)?(\w+)$', name)
        if not m or re.match(r'(DAT|PTR|UNK|LAB)_', m[1]):
            return None
        short = _snake(m[1])
        return {'pos_x': 'tomba_pos_x', 'pos_y': 'tomba_pos_y', 'pos_z': 'tomba_pos_z',
                'tomba_rot_y': 'tomba_yaw', 'render_ordering_tables': 'ordering_tables',
                'ui_primitive_cursor': 'packet'}.get(short, short)  # fmt: skip

    def _read(self, a, b, depth):
        """The value that *tokens[a:b] reads."""
        T = self.T
        a, b = self._strip(a, b)
        if a >= b:
            return None
        if T[a] == '&':
            return self._access(a + 1, b)
        found = self._split(a, b, {'+', '-'})
        if len(found) == 1:
            left = self._strip(a, found[0])
            offset = T[found[0] + 1 : b]
            if left[1] - left[0] == 1 and left[0] in self.group_of:
                if len(offset) == 1 and re.match(r'(?:0x[0-9a-f]+|\d+)$', offset[0]) and T[found[0]] == '+':
                    k = self.group_of[left[0]]
                    return self._field(k, int(offset[0], 0) * self._width(k, a))
            # The actor being updated, which the scratchpad points to.
            if T[left[0] : left[1]] == ['DAT_1f800218'] and len(offset) == 1 and offset[0].startswith('0x'):
                return ACTOR.get(int(offset[0], 16))
        if b - a == 1 and a in self.group_of:
            k = self.group_of[a]
            if k in self.actors:
                return 'actor_flags'
            return self._element(k)
        return None

    def _width(self, k, a):
        """Bytes that adding 1 to the variable moves it, unless it is cast to a number first."""
        kind = self._type(k)
        if '*' not in kind or self.T[a] == '(' and '*' not in self.T[a : self.match[a]]:
            return 1
        if kind.count('*') > 1:
            return 4
        return {'short': 2, 'ushort': 2, 'undefined2': 2, 'u16': 2, 's16': 2, 'int': 4, 'uint': 4, 'undefined4': 4,
                'u32': 4, 's32': 4, 'long': 4}.get(kind.split()[0], 1)  # fmt: skip

    def _element(self, k):
        name = self.names.get(k)
        if not name or self._sources(k)[1]:
            return None
        m = re.match(r'(\w+?)_(?:ptr|list|table)$', name)
        return m[1] if m else None

    def _access(self, a, b):
        """The field or element that tokens[a:b] names."""
        T = self.T
        a, b = self._strip(a, b)
        if b - a > 2 and T[b - 2] == '.' and re.match(r'u(8|16|32|64)$', T[b - 1]):
            b -= 2  # decomp_view's notation for the width of a read
        for n in range(b - 2, a, -1):
            if T[n] in ('->', '.'):
                if n + 2 != b:
                    break
                field = T[n + 1]
                m = re.match(r'field(?:\d+)?_0x([0-9a-f]+)$', field)
                if m:
                    base = self.group_of.get(n - 1)
                    known = base in self.actors or T[n - 1] in ('actor', 'controller', 'tomba') or T[n] == '->'
                    if known and int(m[1], 16) in self.angles:
                        return 'angle'
                    return ACTOR.get(int(m[1], 16), f'field_{m[1]}') if known else f'field_{m[1]}'
                if re.match(r'_\d_\d_$', field):
                    return self._access(a, n) if n - a > 1 else self._global(T[a])
                return _FIELDS.get(field, field if len(field) > 2 or T[n] == '->' else None)
        if T[b - 1] == ']':
            opening = self._opening(b - 1)
            inside = T[opening + 1 : b - 1]
            if opening == a + 1:
                if a in self.group_of:
                    k = self.group_of[a]
                    if len(inside) == 1 and re.match(r'(?:0x[0-9a-f]+|\d+)$', inside[0]):
                        if k in self.actors:
                            return self._field(k, int(inside[0], 0) * self._width(k, a))
                    return self._element(k)
                found = self._global(T[a])
                return found
        if b - a == 1:
            return self._global(T[a])
        return None

    # ---- evidence

    def _assigned(self, n):
        """(start, end) of the value assigned at token n, or None."""
        T = self.T
        if T[n + 1] != '=':
            return None
        k = n + 2
        while T[k] not in (';', ',', ')', ']'):
            k = self.match.get(k, k) + 1
        return n + 2, k

    def _sources(self, k):
        """(names of the values assigned to group k, whether it is stepped by a constant, constants only)."""
        found, step, constants = [], None, []
        for n in self.groups[k][1]:
            T = self.T
            if T[n + 1] in ('++', '--') or T[n - 1] in ('++', '--'):
                step = 1
                continue
            span = self._assigned(n)
            if not span or T[n - 1] in ('->', '.', '*'):
                continue
            a, b = self._strip(*span)
            tokens = T[a:b]
            own = [m for m in range(a, b) if self.group_of.get(m) == k]
            if own:
                m = re.fullmatch(r'\w+ [+-] (-? ?)(0x[0-9a-f]+|\d+)', ' '.join(tokens))
                if m and own == [a]:
                    step = int(m[2], 0)
                continue  # what it was, changed: says nothing new
            what = self._describe(a, b)
            if what == 'constant':
                constants.append(' '.join(tokens))
            elif isinstance(what, tuple):
                if what[1] != k:
                    found.append(self.names.get(what[1]) or what)
            else:
                found.append(what)
        return found, step, constants

    def _sink(self, k):
        """What group k is stored to or passed as: the most frequent, None on a tie of nothing."""
        T, votes = self.T, Counter()
        for n in self.groups[k][1]:
            call = self._call_argument(n)
            if call:
                given = _parameters(call[0], self.depth, self.tag)
                if call[1] < len(given) and given[call[1]]:
                    votes[given[call[1]]] += 2
            left = n - 1
            while T[left] == ')' and self._is_cast_end(left):
                left = self._opening(left) - 1
            if T[left] == '=' and T[n + 1] == ';':
                start = left
                while start > 0 and T[start - 1] not in (';', '{', '}', ':', 'else', '='):
                    start = self._opening(start - 1) if T[start - 1] in (')', ']') else start - 1
                if T[start] == '*':
                    what = self._read(start + 1, left, 0)
                else:
                    what = self._access(start, left)
                if what and what != 'constant':
                    votes[what] += 1
        return votes.most_common(1)[0][0] if votes else None

    def _returned(self, k):
        return any(self.T[n - 1] == 'return' or
                   (self.T[n - 1] == ')' and self.T[self._opening(n - 1) - 1] == 'return')
                   for n in self.groups[k][1])  # fmt: skip

    def _compared(self, k):
        """Whether the variable is tested against a bound, as a loop counter is."""
        T = self.T
        return any(T[n + 1] in ('<', '>', '<=', '>=', '!=', '==') or T[n - 1] in ('<', '>', '<=', '>=')
                   for n in self.groups[k][1])  # fmt: skip

    def _indexes(self, k):
        T = self.T
        return any(T[n - 1] == '[' or T[n + 1] == '*' or T[n - 1] == '+' or T[n + 1] == '+' for n in self.groups[k][1])

    def _pointer(self, k):
        """A name for a pointer from what is done through it."""
        T = self.T
        kind = self._type(k)
        base = kind.split()[0]
        stepped = self._sources(k)[1]
        written = read = 0
        for n in self.groups[k][1]:
            if T[n - 1] == '*' or T[n + 1] == '[':
                end = self.match[n + 1] + 1 if T[n + 1] == '[' else n + 1
                if T[end] == '=':
                    written += 1
                else:
                    read += 1
        if base in _BY_TYPE and kind.count('*') == 1:
            return _BY_TYPE[base]
        if stepped and written and not read:
            return 'dest'
        if stepped and read and not written:
            return 'source'
        return None

    def _candidate(self, k):
        v = self.groups[k][0]
        kind = self._type(k)
        parameter = v in self.r.params and self.groups[k][1] and k == self._first(v)
        sources, step, constants = self._sources(k)
        pending = [s for s in sources if isinstance(s, tuple) or s is None]
        named = list(dict.fromkeys(s for s in sources if isinstance(s, str)))
        if k in self.walking or (step and any(n.endswith('_ptr') for n in named)):
            return 'slot'
        if parameter:
            sink = self._sink(k)
            if k in self.actors:
                return sink if sink in ('tomba', 'controller', 'effect', 'pickup', 'parent') else 'actor'
            if '*' in kind:
                return self._pointer(k) or (sink if sink != 'constant' else None)
            return sink
        if named and not pending:
            if len(named) == 1:
                name = named[0]
            elif all(n.startswith(('is_', 'has_', 'can_', 'condition')) for n in named):
                name = 'condition'
            elif len(named) == 2 and max(map(len, named)) <= 14:
                name = f'{named[0]}_or_{named[1]}'
            else:
                name = self._sink(k)
            if name and constants and name in ('condition',) and kind != 'bool':
                name = 'result' if self._returned(k) else name
            if name:
                return name
        if '*' in kind:
            if k in self.actors:
                return 'other_actor' if self._has_actor() else 'actor'
            return self._pointer(k) or (self._sink(k) if not named else None)
        if k in self.actors:
            return 'other_actor' if self._has_actor() else 'actor'
        if step and constants and self._compared(k):
            return 'i' if abs(step) == 1 else 'offset'
        sink = self._sink(k)
        if sink:
            return sink
        if constants and not pending and not named:
            if self._returned(k):
                return 'result'
            if kind == 'bool':
                return 'flag'
        return None

    def _first(self, v):
        return next(k for k, (w, _g) in enumerate(self.groups) if w == v)

    def _has_actor(self):
        return 'actor' in self.T or 'actor' in self.names.values()

    def _stack_neighbours(self, final):
        """Coordinates of a vector on the stack: the shorts after a named buffer."""
        by_offset = {}
        for k, (v, _g) in enumerate(self.groups):
            m = re.match(r'(?:local|a[a-zA-Z]*Stack)_([0-9a-f]+)$', v)
            if m:
                by_offset[int(m[1], 16)] = k
        for at, k in by_offset.items():
            name = final.get(k)
            if name not in ('position', 'point', 'vector', 'offset', 'rotation', 'fixed_position', 'translation'):
                continue
            for steps in ((2, 6, 10), (4, 8)):
                near = [by_offset.get(at - s) for s in steps]
                if all(n is not None and not final.get(n) for n in near):
                    for n, axis in zip(near, 'xyz' if len(steps) == 3 else 'yz'):
                        final[n] = f'{name}_{axis}'
                    break

    def run(self):
        for _ in range(4):  # a copy takes the name its source got the round before
            before = dict(self.names)
            for k in range(len(self.groups)):
                name = self._candidate(k)
                if name and name != 'constant':
                    self.names[k] = name
                elif k not in before:
                    self.names.pop(k, None)
            if self.names == before:
                break
        final = dict(self.names)
        for k, (v, _g) in enumerate(self.groups):
            base = self._type(k).split()
            if k not in final and base and base[0] in _BY_TYPE and '*' not in base[1:]:
                final[k] = _BY_TYPE[base[0]]
        self._stack_neighbours(final)
        places = Counter()
        for k, (v, _g) in enumerate(self.groups):  # names chosen by hand
            chosen = _chosen().get((self.tag, self.r.name, v))
            if chosen:
                final[k] = chosen[min(places[v], len(chosen) - 1)]
            places[v] += 1
        return self._unique(final)

    def _role(self, k):
        """Only use these weaker hints after propagating the more specific names between groups."""
        v, uses = self.groups[k]
        T, kind = self.T, self._type(k)
        if v.startswith(('in_', 'unaff_', 'extraout_')):
            return _storage(v, kind)
        if not uses:
            return 'unused_input' if v in self.r.params else 'unused_local'
        if self._returned(k):
            return 'result'
        for n in uses:
            if T[n - 1] == '[' and T[n + 1] == ']':
                return 'index'
            if T[n - 2:n] == ['switch', '(']:
                return 'selector'
            if T[n - 1] in ('<<', '>>'):
                return 'shift_count'
            if T[n - 1] == '&' and T[n - 2] not in ('(', ',', '=', ';'):
                return 'mask'
        if '*' in kind:
            return _storage(v, kind)
        for n in uses:
            span = self._assigned(n)
            if not span:
                continue
            a, b = self._strip(*span)
            if T[a:a+2] == ['(', '*'] and T[self.match[a]+1] == '(' and T[b-1] == ')':
                return 'callback_result'
            for ops, roles in (
                ({'&', '|', '^'}, {'&': 'masked_bits', '|': 'combined_bits', '^': 'toggled_bits'}),
                ({'<<', '>>'}, {'<<': 'shifted_left', '>>': 'shifted_right'}),
                ({'+', '-'}, {'+': 'sum', '-': 'difference'}),
                ({'*', '/', '%'}, {'*': 'product', '/': 'quotient', '%': 'remainder'}),
            ):
                found = self._split(a, b, ops)
                if found:
                    return roles[T[found[-1]]]
            if T[a] == '*':
                return 'loaded_value'
            if T[a] == '&':
                return 'address'
            if T[a + 1] == '(' and T[b - 1] == ')':
                return 'call_result'
        if any(T[n + 1] in ('&', '|', '^') for n in uses):
            return 'bits'
        return _storage(v, kind)

    def _unique(self, final):
        """One name per variable: groups of one variable may share a name, two variables may not."""
        T = self.T
        taken = _KEYWORDS | {
            t for n, t in enumerate(T) if t not in self.r.types and not (n and T[n - 1] in ('->', '.'))
        }
        owner, out = {}, {}
        for k, (v, _g) in enumerate(self.groups):
            name = _snake(final.get(k) or '')
            if not re.match(r'[a-z]', name) or len(name) > 32 or GENERATED.fullmatch(name):
                if not self.tag:
                    continue
                name = self._role(k)
            elif name.startswith('field_'):
                name = 'member_' + name[6:]
            if name == 'actor' and (name in taken or owner.get(name, v) != v):
                name = 'other_actor'
            pick, n = name, 2
            while pick in taken or owner.get(pick, v) != v:
                if name == 'i' and n < 6:
                    pick = 'ijkmn'[n - 1]
                else:  # a letter, because field_44_2 would read as another field
                    pick = f'{name}_{chr(ord("a") + n - 1)}' if n <= 26 else f'{name}_{n}'
                n += 1
            owner[pick] = v
            out[k] = pick
        return out


def _storage(v, kind=''):
    if v.startswith('unaff_'):
        return 'saved_' + v[6:]
    if v.startswith('in_stack_'):
        return 'stack_input_' + format(int(v[9:], 16), 'x')
    if v.startswith('in_'):
        return 'incoming_' + v[3:]
    if v.startswith('extraout_'):
        return 'return_high_bits'
    base = kind.split()[0] if kind else ''
    word = {'u8': 'byte', 'byte': 'byte', 'uchar': 'byte', 'char': 'char', 'u16': 'word', 'ushort': 'word',
            'u32': 'dword', 'uint': 'unsigned', 'int': 'int', 'short': 'short', 'bool': 'flag',
            'code': 'callback'}.get(base, _BY_TYPE.get(base, 'data'))
    if v.startswith('a') and 'Stack' in v:
        return word + '_buffer'
    if '*' in kind:
        return word + ('_ptr_ptr' if kind.count('*') > 1 else '_ptr')
    if v.startswith(('param_', 'arg')):
        return word + '_input'
    return word + '_value'


def _rewrite(r, namer, names):
    edits = []  # (start, end, new text)
    shown = {}
    for k, (v, group) in enumerate(namer.groups):
        name = names.get(k, v)
        shown.setdefault(v, []).append(name)
        edits += [(r.at[n], r.at[n] + len(v), name) for n in group if name != v]
    for v, (_n, at, plain) in r.declared.items():
        all_names = list(dict.fromkeys(shown.get(v, [v])))
        if all_names == [v]:
            continue
        stars = 0
        while r.tokens[at - 1 - stars] == '*':
            stars += 1
        text = (', ' + '*' * stars).join(all_names)
        edits.append((r.at[at], r.at[at] + len(v), text))
        end = r.text.find('\n', r.at[at])
        if end != -1 and re.fullmatch(r'[^;]*;\s*', r.text[r.at[at]:end]):
            edits.append((end, end, f'  // {v}'))
        else:
            edits.append((r.at[at] + len(v), r.at[at] + len(v), f' /* {v} */'))
    for n in range(r.body):
        t = r.tokens[n]
        if t in r.params and shown.get(t, [t])[0] != t:
            edits.append((r.at[n], r.at[n] + len(t), f'{shown[t][0]} /* {t} */'))
    # A parameter reused for other values: C has no second declaration for it, so say it.
    for v in r.params:
        extra = list(dict.fromkeys(shown.get(v, [])))[1:]
        if extra and r.tokens[r.body - 1] == ')':
            at = r.at[r.body] + 1
            edits.append((at, at, f'  /* {shown[v][0]} is reused as {", ".join(extra)} */'))
    text, last, out = r.text, 0, []
    for a, b, new in sorted(edits, key=lambda e: (e[0], e[1])):
        out += [text[last:a], new]
        last = b
    return ''.join(out) + text[last:]


@lru_cache(maxsize=512)
def readable(text, tag=None):
    """The C of one routine with its numbered variables named. `tag`: the
    image it is in. Unchanged when it cannot be read."""
    try:
        r = _Routine(text)
        if r.types:
            groups = r.groups()
            if tag:
                for v in r.types:
                    groups.setdefault(v, [[]])
            namer = _Namer(r, groups, tag=tag)
            text = _rewrite(r, namer, namer.run())
        for (image, routine, name), chosen in _chosen().items():
            if (image, routine) == (tag, r.name) and not GENERATED.match(name):  # one that Ghidra did not number
                text = re.sub(rf'\b{name}\b', chosen[0], text)
        return text
    except (_Unreadable, IndexError, KeyError, RecursionError):
        return text
