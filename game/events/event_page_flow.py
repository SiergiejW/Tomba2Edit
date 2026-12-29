"""Conservative native control flow for one NPC's scene-record variant.

Only the selected actor's identity byte is fixed. Quest flags, interaction,
phase and counters remain unknown, so their possible pages remain reachable.
No translated condition text or observed single-frame state is used as proof.
"""

from collections import defaultdict, deque
from copy import copy
import struct


def specialise(flow, start, variant, budget=200000):
    from game.events.event_script import _dest, CALLER_SAVED

    actor = ('actor', 0)
    successors = defaultdict(list)
    jump_loads = {}
    for target, preds in flow.preds.items():
        for source, call in preds:
            successors[source].append((target, call))
    for at in flow.seen:
        image = flow.image(at)
        i = image.at(at)
        if i.name == 'jr' and i.rs != 31:
            targets = flow._table(image, at, i.rs)
            if targets:
                load = next(
                    (
                        image.at(at - n * 4)
                        for n in range(1, 16)
                        if at - n * 4 in image
                        and image.at(at - n * 4).name == 'lw'
                        and image.at(at - n * 4).rt == i.rs
                    ),
                    None,
                )
                if load:
                    jump_loads.setdefault(load.address, set()).update(targets)
    registers = [None] * 32
    registers[0], registers[4] = 0, actor
    states = {start: (tuple(registers), None)}
    work = deque([start])
    edges = defaultdict(set)
    visited = set()

    def merge(old, new):
        if old is None:
            return new
        regs = [a if a == b else None for a, b in zip(old[0], new[0])]
        pending = old[1]
        if pending != new[1]:
            if pending and new[1] and pending[0] == new[1][0]:
                pending = (pending[0], None)
            else:
                for load in (pending, new[1]):
                    if load:
                        regs[load[0]] = None
                pending = None
        return tuple(regs), pending

    def add(a, b):
        if isinstance(a, int) and isinstance(b, int):
            return (a + b) & 0xFFFFFFFF
        if isinstance(b, tuple):
            a, b = b, a
        if isinstance(a, tuple) and isinstance(b, int):
            return ('actor', a[1] + signed(b))
        return None

    def signed(value):
        return value - 0x100000000 if value & 0x80000000 else value

    def execute(i, state):
        regs, pending = state
        rs, rt = regs[i.rs], regs[i.rt]
        out = list(regs)
        dest, value, load = _dest(i), None, None
        n = i.name
        if n == 'lui':
            value = i.unsigned << 16
        elif n in ('addiu', 'addi'):
            value = add(rs, i.imm & 0xFFFFFFFF)
        elif n in ('addu', 'add'):
            value = add(rs, rt)
        elif n in ('or', 'xor', 'and', 'subu', 'sub', 'nor', 'slt', 'sltu'):
            if n == 'or' and rt == 0:
                value = rs
            elif n == 'or' and rs == 0:
                value = rt
            elif isinstance(rs, int) and isinstance(rt, int):
                value = {
                    'or': lambda: rs | rt,
                    'xor': lambda: rs ^ rt,
                    'and': lambda: rs & rt,
                    'subu': lambda: rs - rt,
                    'sub': lambda: rs - rt,
                    'nor': lambda: ~(rs | rt),
                    'slt': lambda: int(signed(rs) < signed(rt)),
                    'sltu': lambda: int(rs < rt),
                }[n]() & 0xFFFFFFFF
        elif n in ('ori', 'andi', 'xori', 'slti', 'sltiu') and isinstance(rs, int):
            value = {
                'ori': lambda: rs | i.unsigned,
                'andi': lambda: rs & i.unsigned,
                'xori': lambda: rs ^ i.unsigned,
                'slti': lambda: int(signed(rs) < i.imm),
                'sltiu': lambda: int(rs < (i.imm & 0xFFFFFFFF)),
            }[n]()
        elif n in ('sll', 'srl', 'sra') and isinstance(rt, int):
            value = {
                'sll': lambda: rt << i.shift,
                'srl': lambda: rt >> i.shift,
                'sra': lambda: signed(rt) >> i.shift,
            }[n]() & 0xFFFFFFFF
        elif n in ('lb', 'lbu', 'lh', 'lhu', 'lw', 'lwl', 'lwr'):
            address = add(rs, i.imm & 0xFFFFFFFF)
            if address == ('actor', 3) and n in ('lb', 'lbu'):
                value = variant if n == 'lbu' or variant < 128 else variant - 256
                value &= 0xFFFFFFFF
            elif n == 'lw' and isinstance(address, int) and i.address in jump_loads:
                data = flow.read(address, 4)
                # Only immutable code pointers used by native jump tables.
                if data and len(data) == 4:
                    target = struct.unpack('<I', data)[0]
                    if target in jump_loads[i.address]:
                        value = target
            load = (dest, value)
        elif n in ('sb', 'sh', 'sw', 'swl', 'swr') and isinstance(rs, tuple):
            width = {'sb': 1, 'sh': 2, 'sw': 4, 'swl': 4, 'swr': 4}[n]
            if rs[1] + i.imm <= 3 < rs[1] + i.imm + width:
                # Identity modified by this handler: do not claim a fixed slot.
                raise ValueError('The handler changes the scene-record variant.')
        if pending:
            if pending[0] != dest:
                out[pending[0]] = pending[1]
            elif load is not None:
                # Do not infer a branch from consecutive loads to the same GPR.
                out[pending[0]] = pending[1] if regs[pending[0]] == pending[1] else None
        if dest and load is None:
            out[dest] = value
        out[0] = 0
        return tuple(out), load

    def branch(i, regs):
        a, b = regs[i.rs], regs[i.rt]
        if i.name in ('beq', 'bne') and a is not None and b is not None:
            return (a == b) if i.name == 'beq' else (a != b)
        if isinstance(a, int):
            a = signed(a)
            return {
                'blez': lambda: a <= 0,
                'bgtz': lambda: a > 0,
                'bltz': lambda: a < 0,
                'bgez': lambda: a >= 0,
            }.get(i.name, lambda: None)()
        return None

    try:
        while work:
            budget -= 1
            if budget <= 0:
                return None
            at = work.popleft()
            image = flow.image(at)
            if image is None:
                continue
            state = states[at]
            instruction = image.at(at)
            visited.add(at)
            result = execute(instruction, state)
            source = at
            choices = successors[at]
            if instruction.name in (
                'beq',
                'bne',
                'blez',
                'bgtz',
                'bltz',
                'bgez',
                'j',
                'jal',
                'jr',
                'jalr',
                'bltzal',
                'bgezal',
            ):
                source = at + 4
                visited.add(source)
                edges[source].add((at, False))
                result = execute(image.at(source), result)
                choices = successors[source]
                take = branch(instruction, state[0])
                if take is not None:
                    target = instruction.target if take else at + 8
                    choices = [(t, c) for t, c in choices if t == target]
                elif instruction.name == 'jr' and instruction.rs != 31:
                    target = state[0][instruction.rs]
                    if isinstance(target, int) and any(t == target for t, _ in choices):
                        choices = [(t, c) for t, c in choices if t == target]
            for target, call in choices:
                edges[target].add((source, call))
                propagated = result
                if call:
                    regs = list(result[0])
                    if result[1]:
                        regs[result[1][0]] = result[1][1]
                    for r in CALLER_SAVED:
                        regs[r] = None
                    propagated = tuple(regs), None
                combined = merge(states.get(target), propagated)
                if states.get(target) != combined:
                    states[target] = combined
                    work.append(target)
    except (ValueError, IndexError, KeyError, TypeError):
        return None
    result = copy(flow)
    result.preds = {at: list(preds) for at, preds in edges.items()}
    result.seen = visited
    result.calls = [(at, reg) for at, reg in flow.calls if at in visited]
    result.stub_sites = {at: chain for at, chain in flow.stub_sites.items() if at in visited}
    return result
