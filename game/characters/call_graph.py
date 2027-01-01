"""Which routine of a level uses which, read from the machine code in memory.

A routine uses another one if it calls it, puts its address together, or reads a table that holds its address."""

from collections import deque

from game.builds import game_build
from game.characters import routine_run, steering
from game.native_code import code_index

ADDIU, LUI, CALLS = 9, 15, (2, 3)
PAIR = 60  # instructions between the two halves of an address, at most
PROGRAM = range(0x80010000, 0x800F0000)


class Graph:
    """names: {address: (image, routine)}; users: {address: {addresses of the routines that use it}}"""

    def __init__(self, stage):
        read = stage.world.mem.read
        image, self.names, self.users = game_build.area_image(stage.area), {}, {}
        for where in (image, 'MAIN'):
            for name, _address in code_index.routines(where):
                address = routine_run.address_of((where, name))
                if address:
                    self.names.setdefault(address, (where, name))
        base = game_build.current().overlay_base
        overlay, tables = range(base, base + len(stage.overlay)), {}
        for user in self.names:
            code = steering.Code(read, user)
            words = {**code.slots, **code.words}
            for at, word in words.items():
                if word >> 26 in CALLS:
                    self._add(0x80000000 | (word & 0x3FFFFFF) << 2, user)
                elif word >> 26 == ADDIU:
                    address = _put_together(words, at, word)
                    if address in self.names:
                        self._add(address, user)
                    elif address and (address in overlay or address in PROGRAM):
                        tables.setdefault(address, set()).add(user)
        for address in self.names:
            for place in routine_run.held_at(stage, address):
                start = next((place - n for n in range(0, steering.BLOCK, 2) if place - n in tables), None)
                for user in tables.get(start, ()):
                    self._add(address, user)

    def _add(self, address, user):
        if address in self.names and address != user:
            self.users.setdefault(address, set()).add(user)

    def paths(self, target, starts, most=8, depth=9):
        """The shortest paths to `target` from up to `most` of the addresses `starts`."""
        out, after, waiting = [], {target: None}, deque([(target, 1)])
        while waiting and len(out) < most:
            address, steps = waiting.popleft()
            if address in starts and address != target:
                path = [address]
                while after[path[-1]] is not None:
                    path.append(after[path[-1]])
                out.append(path)
            elif steps < depth:
                for user in sorted(self.users.get(address, ())):
                    if user not in after:
                        after[user] = address
                        waiting.append((user, steps + 1))
        return out


def _put_together(words, at, word):
    """The address whose lower half the instruction at `at` adds, or None."""
    for n in range(1, PAIR):
        upper = words.get(at - 4 * n, 0)
        if upper >> 26 == LUI and upper >> 16 & 31 == word >> 21 & 31:
            return ((upper & 0xFFFF) << 16) + steering.signed(word) & 0xFFFFFFFF
    return None
