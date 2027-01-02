"""Makes the game's code go to a routine that it would only run later in the story.

On the way from an actor to the routine, each branch that leads away from it is turned, as if its condition was
met. The branches are read from the code in memory, so this works in every release."""

from contextlib import contextmanager

from psx.cpu import PASS

ONCE, EACH = 'steer', 'steer-each'  # until the routine has run once, or on every tick
LONGEST = 6000  # instructions of a routine that are read
NEAR_JUMP = 24  # instructions before a jump through a table that are read for the address of the table
CASES = 128
PAIR = 200  # instructions between the two halves of an address, at most
BLOCK = 0x200  # bytes of a table or script before the address of a routine
SET_UP = 3  # ticks in which an actor that another one creates sets itself up
ALWAYS, NEVER = 0x10000000, 0


def signed(word):
    return (word & 0xFFFF) - ((word & 0x8000) << 1)


class Code:
    """The instructions of one routine and where each one leads."""

    def __init__(self, read, start):
        self.start, self.words, self.after, self.branches, self.tables = start, {}, {}, {}, {}
        self.slots = {}  # {address: instruction that runs together with the jump before it}
        waiting = [start]
        while waiting and len(self.words) < LONGEST:
            at = waiting.pop()
            if at in self.words:
                continue
            word = self.words[at] = read(at, 4)
            code, kind = word >> 26, word & 63
            if code in (1, 4, 5, 6, 7):
                taken, other = at + 4 + 4 * signed(word), at + 8
                self.after[at] = (taken,) if word >> 16 == ALWAYS >> 16 else (taken, other)
                if len(self.after[at]) > 1:
                    self.branches[at] = taken, other
            elif code == 2:
                self.after[at] = (at & 0xF0000000 | (word & 0x3FFFFFF) << 2,)
            elif code == 3 or code == 0 and kind == 9:
                self.after[at] = (at + 8,)
            elif code == 0 and kind == 8:
                register = word >> 21 & 31
                self.after[at] = () if register == 31 else self._table(read, at, register)
                if self.after[at]:
                    self.tables[at] = register, self.after[at]
            else:
                self.after[at] = (at + 4,)
            if 1 <= code <= 7 or code == 0 and kind in (8, 9):
                self.slots[at + 4] = read(at + 4, 4)
            waiting += self.after[at]

    def _table(self, read, at, register):
        """The places a jump through a table can lead to."""
        high, low, count, added = None, None, CASES, ()
        for place in range(at - 4, at - 4 * NEAR_JUMP, -4):
            word = read(place, 4)
            code, rs, rt = word >> 26, word >> 21 & 31, word >> 16 & 31
            if code == 35 and rt == register and low is None:
                low = signed(word)
            elif code == 0 and word & 63 == 33 and not added and low is not None:
                added = rs, rt
            elif code == 9 and low is not None and high is None and rs == rt and rs:
                low += signed(word)
            elif code == 15 and low is not None and high is None:
                high = (word & 0xFFFF) << 16
            elif code == 11:
                count = min(count, word & 0xFFFF)
                break
        if low is None:
            return ()
        # The address of the table may be in a register from earlier on.
        bases = [high] if high is not None else [self._kept(read, at, one) for one in added]
        for base in bases:
            out = [] if base is None else self._places(read, base + low, count, at)
            if out:
                return out
        return ()

    def _places(self, read, table, count, at):
        out = []
        for n in range(count):
            place = read(table + 4 * n, 4)
            if place & 3 or abs(place - at) > 4 * LONGEST:
                break
            out.append(place)
        return tuple(dict.fromkeys(out))

    def _kept(self, read, at, register):
        """The address that was last put into a register before `at`."""
        low = None
        for place in range(at - 4, max(self.start, at - 4 * LONGEST) - 4, -4):
            word = read(place, 4)
            code, rs, rt = word >> 26, word >> 21 & 31, word >> 16 & 31
            if low is None and code == 9 and rt == register and rs:
                low, register = signed(word), rs
            elif low is not None and code == 15 and rt == register:
                return ((word & 0xFFFF) << 16) + low
        return None

    def refers(self, address):
        """Where the address is put together from its halves."""
        high, out, words = (address + 0x8000) >> 16 & 0xFFFF, [], {**self.slots, **self.words}
        for at, word in words.items():
            if word >> 26 == 9 and word & 0xFFFF == address & 0xFFFF and any(
                    words.get(at - 4 * n, 0) & 0xFC00FFFF == 0x3C000000 | high for n in range(1, PAIR)):
                out.append(at)
        return out

    def calls(self, address):
        target = address >> 2 & 0x3FFFFFF
        return [at for at, word in self.words.items() if word >> 26 in (2, 3) and word & 0x3FFFFFF == target]

    def is_timed(self, at, clock):
        """Whether the branch at `at` tests what was last read from the address `clock`."""
        for place in range(at - 4, max(self.start, at - 4 * NEAR_JUMP) - 4, -4):
            word = self.words.get(place) or self.slots.get(place, 0)
            if 32 <= word >> 26 <= 37:
                high = (clock + 0x8000) >> 16 & 0xFFFF
                return word & 0xFFFF == clock & 0xFFFF and any(
                    self.words.get(place - 4 * n, self.slots.get(place - 4 * n, 0)) == 0x3C000000 | high
                    | (word >> 21 & 31) << 16 for n in range(1, PAIR))
        return False

    def turns(self, goals):
        """({address of a branch: the instruction that always goes towards the goals},
        {address of a jump through a table: (register, {place: the next place to use instead})})"""
        goals = [at if at in self.words else at - 4 for at in goals]
        leads, before = {at: 0 for at in goals}, {}
        for at, places in self.after.items():
            for place in places:
                before.setdefault(place, []).append(at)
        waiting = list(goals)
        for at in waiting:
            for one in before.get(at, ()):
                if one not in leads:
                    leads[one] = leads[at] + 1
                    waiting.append(one)
        if self.start not in leads:
            return None
        words, tables = {}, {}
        for at, (taken, other) in self.branches.items():
            if at in leads and at not in goals and (taken in leads) != (other in leads):
                words[at] = ALWAYS | self.words[at] & 0xFFFF if taken in leads else NEVER
        for at, (register, places) in self.tables.items():
            good = [place for place in places if place in leads]
            if good and len(good) < len(places):
                tables[at] = register, set(good), min(good, key=leads.get)
        return words, tables


CROWD = 24  # new actors: a branch that the game enters once would create one in every frame


class Call:
    """Makes a routine go to one of the calls in its code. Tests of the frame counter stay, so what the game does
    on every 8th frame is still done on every 8th."""

    def __init__(self, world, start, callee, place, count, clock, each):
        """The call is number `place` of the `count` calls of `callee` in the C code. If the program has
        another number of them, any of them will do. Without `each`, the routine goes there once, unless the
        frame counter decides how often."""
        self.world, self.start, self.kept = world, start, {}
        code = Code(world.mem.read, start)
        goals = sorted(code.calls(callee))
        if len(goals) == count:
            goals = goals[place : place + 1]
        found = goals and code.turns(goals)
        self.goals = goals if found else []
        self.turned, self.tables = found or ({}, {})
        timed = {at for at in self.turned if code.is_timed(at, clock)}
        self.turned = {at: word for at, word in self.turned.items() if at not in timed}
        self.each, self.done = each or bool(timed), False
        self.usual = {at: world.mem.read(at, 4) for at in self.turned}
        self.on, self.actors = False, self._actors()

    def _actors(self):
        return sum(not actor.dead for actor in self.world.actors)

    def _write(self, words):
        for at, word in words.items():
            self.world.mem.write(at, 4, word)
            self.world.cpu._cache.pop(at, None)

    def turn(self):
        """Do it in the call of the routine that now begins."""
        if self.each and self._actors() > self.actors + CROWD:
            self.each, self.done = False, True
        self.on = self.each or not self.done
        self._write(self.turned if self.on else self.usual)

    @contextmanager
    def hooked(self, reached):
        """While it is open, `reached` is called at the call."""
        hooks = self.world.cpu.hooks

        def arrive(cpu, before):
            if self.on:
                self.on, self.done = False, True
                self._write(self.usual)
                reached()
            return PASS if before is None else before(cpu)

        def choose(cpu, before, register, good, best):
            if self.on and cpu.r[register] not in good:
                cpu.r[register] = best
            return PASS if before is None else before(cpu)

        runs = {at: (choose, table) for at, table in self.tables.items()}
        runs.update({at: (arrive, ()) for at in self.goals})
        kept = {at: hooks.get(at) for at in runs}
        for at, (run, more) in runs.items():
            hooks[at] = lambda cpu, run=run, before=kept[at], more=more: run(cpu, before, *more)
        try:
            yield
        finally:
            self.on = False
            self._write(self.usual)
            for at, before in kept.items():
                if before is None:
                    hooks.pop(at, None)
                else:
                    hooks[at] = before


def _stations(read, path, held):
    """[(routine, goals, turns, whether the next one is only installed by it)] for the steps of the path."""
    out = []
    for start, after in zip(path, path[1:]):
        code = Code(read, start)
        goals, installs = code.calls(after) or [after] * (after in code.words), False  # or it is a part of this one
        if not goals:
            goals, installs = code.refers(after), True
        if not goals:
            goals = [at for place in held(after) for back in range(0, BLOCK, 2) for at in code.refers(place - back)]
        turns = goals and code.turns(goals)
        if not turns:
            return None
        out.append((start, goals, turns, installs))
    return out


def can(world, path, held=lambda _address: ()):
    """Whether the code of each routine of the path leads to the next one."""
    return bool(_stations(world.mem.read, path, held))


@contextmanager
def steer(world, path, each=False, held=lambda _address: ()):
    """While it is open, the code of the routines at the addresses `path` goes to the last of them."""
    stations = _stations(world.mem.read, path, held)
    if not stations:
        yield False
        return
    cpu, hooks, kept, done = world.cpu, world.cpu.hooks, {}, [False]

    def write(words):
        for at, word in words.items():
            world.mem.write(at, 4, word)
            cpu._cache.pop(at, None)

    def hook(at, run):
        before = hooks.get(at)
        kept.setdefault(at, before)

        def both(cpu):
            value = PASS if before is None else before(cpu)
            if value is PASS:
                run(cpu)
            return value

        hooks[at] = both

    owner, usual = path[0], {}
    counts = {owner: SET_UP + 1}
    for n, (start, goals, (turned, tables), installs) in enumerate(stations):
        here = {at: world.mem.read(at, 4) for at in turned}
        usual.update(here)
        on = [False]

        def enter(_cpu, owner=owner, start=start, turned=turned, on=on):
            if start == owner:
                counts[owner] = counts.get(owner, 0) + 1
            on[0] = counts.get(owner, 0) > SET_UP and not done[0]
            if on[0]:
                write(turned)

        def arrive(_cpu, here=here, on=on, last=n == len(stations) - 1):
            if on[0]:
                on[0] = False
                write(here)
                done[0] = last and not each

        def choose(cpu, register, good, best, on=on):
            if on[0] and cpu.r[register] not in good:
                cpu.r[register] = best

        for at, (register, good, best) in tables.items():
            hook(at, lambda cpu, r=register, g=good, b=best, choose=choose: choose(cpu, r, g, b))
        for at in goals:
            hook(at, arrive)
        hook(start, enter)
        if installs:
            owner = path[n + 1]
    try:
        yield True
    finally:
        for at, before in kept.items():
            if before is None:
                hooks.pop(at, None)
            else:
                hooks[at] = before
        write(usual)
