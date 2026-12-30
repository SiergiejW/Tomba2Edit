"""Taking a routine out of one level's program and making it run in another's.

`Program` reads the machine code of one overlay: what a routine calls, the tables it reads, the pointers in
them. `closure` gathers everything a few entry points need, `Closure.place` writes it for another address.
"""

import bisect
import struct
from collections import namedtuple

STORES, LOADS = (40, 41, 42, 43, 46, 58), (32, 33, 34, 35, 36, 37, 38, 50)
TEMPORARY = (*range(1, 16), 24, 25, 31)
FULL = 0x400  # an offset this far from its base is not into the same table
MOST = 0x4000

# runs: the [(start, end)] of it that can be reached; what is between them is not taken along
Function = namedtuple("Function", "start end calls refs spans tables bytes runs")
Table = namedtuple("Table", "at count low default")
WEAPON_KINDS = 0, 11


def _signed(value):
    return value - 0x10000 if value & 0x8000 else value


def _within(spans):
    """Whether an address is in one of the `spans`, as a function."""
    return lambda address: any(a <= address < b for a, b in spans)


class Program:
    def __init__(self, image, base):
        self.image, self.base, self.end = bytes(image), base, base + len(image) // 4 * 4
        self.words = struct.unpack_from(f"<{len(image) // 4}I", image)
        self._functions, self._edges = {}, None

    def inside(self, address):
        return self.base <= address < self.end

    def word(self, address):
        return self.words[(address - self.base) // 4]

    @property
    def edges(self):
        """Every address the program names anywhere, sorted: where one table ends another begins."""
        if self._edges is None:
            found, high = set(), {}
            for n, w in enumerate(self.words):
                op, s, t, low = w >> 26, w >> 21 & 31, w >> 16 & 31, w & 0xFFFF
                if self.inside(w):
                    found.add(w)
                if op == 15:
                    high[t] = low << 16
                elif s in high and (op == 9 or op in LOADS or op in STORES):
                    found.add(high[s] + _signed(low) & 0xFFFFFFFF)
                elif op == 3:
                    found.add((w & 0x3FFFFFF) << 2 | 0x80000000)
            self._edges = sorted(a for a in found if self.inside(a))
        return self._edges

    def starts(self, address):
        """Whether a routine starts there: it makes room on the stack, or something calls it."""
        return (
            not address & 3
            and self.inside(address)
            and self.word(address) >> 16 == 0x27BD
            and self.word(address) & 0x8000
        )

    # --- one routine ------------------------------------------------------

    def function(self, start, keep=None):
        """The Function at `start`. With `keep` only those cases of its first switch are followed."""
        key = start, None if keep is None else frozenset(keep)
        if key not in self._functions:
            self._functions[key] = self._read(start, keep)
        return self._functions[key]

    def _read(self, start, keep):
        state, todo = {start: {}}, [start]
        calls, refs, spans, tables, narrow, wide = {}, {}, set(), {}, set(), set()

        def merge(at, regs):
            old = state.get(at)
            if old is None:
                state[at] = dict(regs)
                todo.append(at)
                return
            grown = False
            for r, values in regs.items():
                if not values <= old.get(r, frozenset()):
                    old[r] = old.get(r, frozenset()) | values
                    grown = True
            if grown:
                todo.append(at)

        def step(at, regs):
            """What one instruction does to the registers: {register: {(address, whole, lui)}}."""
            w = self.word(at)
            op, s, t, d, low = w >> 26, w >> 21 & 31, w >> 16 & 31, w >> 11 & 31, w & 0xFFFF
            if op == 15:
                regs[t] = frozenset({(low << 16, "high", at)})
            elif op in (8, 9):
                out = set()
                for value, state_, lui in regs.get(s, ()):
                    if state_ == "high":
                        address = value + _signed(low) & 0xFFFFFFFF
                        refs[lui, at] = address
                        out.add((address, "whole", 0))
                    elif state_ == "whole":
                        spans.add((value, value + _signed(low)))
                        out.add((value, "whole", 0))
                regs[t] = frozenset(out)
            elif op in LOADS or op in STORES:
                seen = set()
                for value, state_, lui in regs.get(s, ()):
                    if state_ == "high":
                        address = value + _signed(low) & 0xFFFFFFFF
                        refs[lui, at] = address
                        seen.add((address, "word", 0))
                    elif state_ == "whole":
                        spans.add((value, value + _signed(low)))
                        seen.add((value + _signed(low), "word", 0))
                (narrow if op in (32, 36) else wide).update(address for address, _state, _lui in seen)
                if op in LOADS and op != 50:
                    regs[t] = frozenset(seen) if op == 35 else frozenset()
            elif op == 0:
                kind = w & 63
                if kind == 33:
                    regs[d] = frozenset(
                        v for r in (s, t) for v in regs.get(r, ()) if v[1] != "word" or 0 in (s, t)
                    )
                elif kind not in (8, 9):
                    regs[d] = frozenset()
            elif op in (10, 11, 12, 13, 14):
                regs[t] = frozenset()
            elif op in (16, 18) and s in (0, 2):
                regs[t] = frozenset()

        while todo:
            at = todo.pop()
            if not self.inside(at):
                raise ValueError(f"{start:#x} runs out of the program")
            regs = dict(state[at])
            w = self.word(at)
            op = w >> 26
            jump = op in (1, 2, 3, 4, 5, 6, 7) or op == 0 and w & 63 in (8, 9)
            if not jump:
                step(at, regs)
                merge(at + 4, regs)
                continue
            s, t, aim = w >> 21 & 31, w >> 16 & 31, regs.get(w >> 21 & 31, frozenset())
            step(at + 4, regs)
            state.setdefault(at + 4, {})
            if op in (1, 4, 5, 6, 7):
                merge(at + 4 + _signed(w & 0xFFFF) * 4, regs)
                if not (op == 4 and s == t == 0):
                    merge(at + 8, regs)
            elif op == 2:
                merge((w & 0x3FFFFFF) << 2 | 0x80000000, regs)
            elif op == 3 or w & 63 == 9:
                if op == 3:
                    calls[at] = (w & 0x3FFFFFF) << 2 | 0x80000000
                merge(at + 8, {r: v for r, v in regs.items() if r not in TEMPORARY})
            elif s != 31:
                for address, kind, _lui in aim:
                    if kind != "word" or not self.inside(address):
                        continue
                    table = self._table(at, address)
                    tables[at] = table
                    for n in range(table.count):
                        if keep is None or _whole(table) or n + table.low in keep:
                            merge(self.word(address + 4 * n), regs)
        end = max(state) + 4
        return Function(min(state), end, calls, refs, spans, tables, narrow - wide, _runs(state))

    def _table(self, jump, address):
        """The jump table read by the `jr` at `jump`: its length is in the test before it."""
        count = low = default = None
        for at in range(jump - 4, jump - 72, -4):
            w = self.word(at)
            if count is None and w >> 26 == 11:
                count, tested = w & 0xFFFF, w >> 21 & 31
                for back in range(at - 4, at - 24, -4):
                    b = self.word(back)
                    if b >> 26 == 9 and b >> 16 & 31 == tested:
                        low = -_signed(b & 0xFFFF)
                        break
                break
            if default is None and w >> 26 == 4:
                default = at + 4 + _signed(w & 0xFFFF) * 4
        if count is None or default is None:
            raise ValueError(f"no bounds for the switch at {jump:#x}")
        return Table(address, count, low if low and low > 0 else 0, default)

    # --- everything it needs ----------------------------------------------

    def closure(self, roots, keep=None, cut=(), stay=()):
        """The Closure of the routines `roots`. keep: {routine: the cases of its switch to take along}; calls of
        what is in `cut` are left out. stay: the spans that are used where they are (Closure.unchanged)."""
        keep, stays = keep or {}, _within(stay)
        functions, blocks, todo, tables = {}, [], [r for r in roots if not stays(r)], {}
        cut = set(cut)

        def want(first, last, single=False):
            """Copy the table around first..last too; `single`: it is read byte by byte, so it
            contains no address.
            """
            n = bisect.bisect_right(self.edges, first) - 1
            begin = self.edges[n] if n >= 0 else self.base
            n = bisect.bisect_right(self.edges, last)
            stop = self.edges[n] if n < len(self.edges) else self.end
            # a table that leads to the data after it, entry by entry; it is split where code refers
            # to one of the entries
            before = self.word(stop - 4) if not begin & 3 and not stop & 3 else 0
            while stop < self.end and begin < before <= self.word(stop) < begin + MOST and stop < before:
                before, stop = self.word(stop), stop + 4
            if single:
                stop = next(
                    (
                        at
                        for at in range(last + 4 & ~3, stop - 3, 4)
                        if self.inside(self.word(at)) and self.starts(self.word(at))
                    ),
                    stop,
                )
            if stop - begin > MOST:
                raise ValueError(f"a table of {stop - begin} bytes at {begin:#x}")
            data.append((begin & ~3, stop + 3 & ~3))

        data, seen = [], set()
        while todo or data:
            while todo:
                start = todo.pop()
                if start in functions:
                    continue
                f = functions[start] = self.function(start, keep.get(start))
                todo += [c for c in f.calls.values() if self.inside(c) and c not in cut and not stays(c)]
                switches = {t.at for t in f.tables.values()}
                tables.update({t.at: (t, start) for t in f.tables.values()})
                for address in set(f.refs.values()):
                    if not self.inside(address) or address in switches or stays(address):
                        continue
                    if self.starts(address):
                        if address not in cut:
                            todo.append(address)
                        continue
                    ends = [b for a, b in f.spans if a == address and abs(b - a) < FULL]
                    want(
                        min(ends + [address]),
                        max(ends + [address]),
                        address in f.bytes and not any(b != address for b in ends),
                    )
            if data:
                begin, stop = data.pop()
                if (begin, stop) in seen:
                    continue
                seen.add((begin, stop))
                blocks.append((begin, stop))
                for at in range(begin, stop, 4):
                    value = self.word(at)
                    if self.inside(value) and not stays(value):
                        if self.starts(value):
                            if value not in cut:
                                todo.append(value)
                        elif not any(f.start <= value < f.end for f in functions.values()):
                            want(value, value)
        parts = list(blocks)
        for table, _start in tables.values():
            blocks.append((table.at, table.at + 4 * table.count))
        blocks += [run for f in functions.values() for run in f.runs]
        joined = []
        for begin, stop in sorted(blocks):
            if joined and begin <= joined[-1][1]:
                joined[-1][1] = max(joined[-1][1], stop)
            else:
                joined.append([begin, stop])
        return Closure(self, functions, [tuple(b) for b in joined], tables, keep, cut, parts, stays)


def _whole(table):
    """Whether it is a switch on what a thing was hit with: whatever is left out for that thing, this stays."""
    return (table.low, table.count) == WEAPON_KINDS


def _runs(addresses):
    """[(start, end)] of the instructions at `addresses`."""
    out = []
    for at in sorted(addresses):
        if out and out[-1][1] == at:
            out[-1][1] += 4
        else:
            out.append([at, at + 4])
    return tuple(map(tuple, out))


class Closure:
    def __init__(self, program, functions, blocks, tables, keep, cut, parts, stays):
        self.program, self.functions, self.blocks, self.tables = program, functions, blocks, tables
        self.keep, self.cut, self.parts, self.stays = keep, cut, parts, stays
        self.size = sum(b - a for a, b in blocks)
        self._holds = _within([run for f in functions.values() for run in f.runs])

    def code(self, f):
        """The addresses of the instructions of a Function that are taken along."""
        return [at for a, b in f.runs for at in range(a, b, 4)]

    def outside(self):
        """The addresses of the resident program and of memory it uses."""
        inside = self.program.inside
        return (
            {a for f in self.functions.values() for a in f.refs.values() if not inside(a)},
            {c for f in self.functions.values() for c in f.calls.values() if not inside(c)},
        )

    def unchanged(self, changed):
        """The spans of its routines and tables that neither hold nor lead to one of the addresses `changed`."""
        word = self.program.word
        nodes = [((f.start, f.end), {*f.calls.values(), *f.refs.values()}) for f in self.functions.values()]
        nodes += [((a, b), {word(at) for at in range(a, b, 4)}) for a, b in self.parts]
        gone, more = set(changed), True
        while more:
            more = [n for n in nodes if any(n[0][0] <= at < n[0][1] for at in gone) or n[1] & gone]
            nodes = [n for n in nodes if n not in more]
            # what leads into the middle of one leads to it
            gone |= {to for n in more for m in nodes for to in m[1] if n[0][0] <= to < n[0][1]} | {
                n[0][0] for n in more
            }
        return tuple(span for span, _to in nodes)

    def place(self, address, instead=None):
        """(bytes, {old address: new} as a function) with everything moved to `address`. instead: {resident routine
        or address: what to call or read in its place}."""
        instead, spots, at = instead or {}, [], address
        for begin, stop in self.blocks:
            spots.append((begin, stop, at))
            at += stop - begin
        firsts = [s[0] for s in spots]

        def moved(old):
            n = bisect.bisect_right(firsts, old) - 1
            if n >= 0 and old < spots[n][1]:
                return old - spots[n][0] + spots[n][2]
            return old if self.stays(old) else None

        program, out = self.program, bytearray(at - address)
        for begin, stop, new in spots:
            out[new - address : new - address + stop - begin] = program.image[
                begin - program.base : stop - program.base
            ]
        put = lambda old, word: struct.pack_into("<I", out, moved(old) - address, word & 0xFFFFFFFF)
        for begin, stop, _new in spots:
            for old in range(begin, stop, 4):
                if self._holds(old):
                    continue
                target = instead.get(
                    program.word(old), moved(program.word(old)) if program.inside(program.word(old)) else None
                )
                if target is not None:
                    put(old, target)
        for table, start in self.tables.values():
            keep = self.keep.get(start)
            for n in range(table.count):
                case = program.word(table.at + 4 * n)
                if keep is not None and not _whole(table) and n + table.low not in keep:
                    case = table.default
                put(table.at + 4 * n, moved(case))
        highs = {}
        for f in self.functions.values():
            for old in self.code(f):
                word = program.word(old)
                if word >> 26 in (1, 4, 5, 6, 7):
                    target = moved(old + 4 + _signed(word & 0xFFFF) * 4)
                    put(old, word & 0xFFFF0000 | (target - moved(old) - 4 >> 2) & 0xFFFF)
                elif word >> 26 == 2:
                    target = moved((word & 0x3FFFFFF) << 2 | 0x80000000)
                    put(old, 0x08000000 | target >> 2 & 0x3FFFFFF)
                elif word >> 26 == 3:
                    call = (word & 0x3FFFFFF) << 2 | 0x80000000
                    target = instead.get(call, moved(call) if program.inside(call) else call)
                    if call in self.cut or target is None:
                        put(old, 0x00001021)  # it gives back 0
                    else:
                        put(old, 0x0C000000 | target >> 2 & 0x3FFFFFF)
            for (lui, low), old in f.refs.items():
                target = instead.get(old, moved(old) if program.inside(old) else old)
                if target is None:
                    raise ValueError(f"{low:#x} reads {old:#x}, which was not taken along")
                high = target + 0x8000 >> 16
                if highs.setdefault(lui, high) != high:
                    raise ValueError(f"the halves of {old:#x} at {lui:#x} do not fit together")
                put(lui, program.word(lui) & 0xFFFF0000 | high)
                put(low, program.word(low) & 0xFFFF0000 | target & 0xFFFF)
        return bytes(out), moved
