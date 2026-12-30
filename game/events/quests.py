"""The game's quests ("events"): their table in MAIN.EXE, and where the game starts, completes and
checks them.

A record has 12 bytes: the pause menu column, the AP tiers (start in the high four bits, completion
in the low), the place in the column, whether the name has two lines, and pointers to the name in
the popup and in the pause menu. AP rewards are one of 16 amounts in a table of their own.
"""

from dataclasses import dataclass, replace
import struct

from game.builds import game_build
from game.events import event_script

COUNT = event_script.EVENT_COUNT
AMOUNTS = 16
NO_PLACE = 255
FREE = 63  # "(Open)": a record the game never uses, with no place in the menu
_RECORD = struct.Struct("<4B2I")

# US addresses
_TABLE, _AMOUNTS = 0x800A33C8, 0x800A3B38
_START, _COMPLETE = 0x80040B48, 0x80040C00
_STATES = 0x800BF8B4  # a byte for each quest: 0 not started, 255 completed

REACH = 64  # instructions followed from where a register gets the upper half of an address

START, COMPLETE, CHECK = "start", "complete", "check"
_COMMANDS = {18: START, 19: COMPLETE}
_CHECK_COMMAND = 44


@dataclass(frozen=True)
class Quest:
    number: int
    right_column: bool
    start_tier: int
    complete_tier: int
    order: int
    two_lines: int
    popup_name: int  # address
    menu_name: int


@dataclass(frozen=True)
class Use:
    """One place in a program that starts, completes or checks a quest."""

    image: str  # MAIN.EXE or an overlay
    address: int
    kind: str
    quest: int
    offset: int  # in the file, of the half-word with the quest's number; None if it can't be changed
    script: bool


def _here(address):
    """A US address in the open build; None where the build has no such thing."""
    try:
        return game_build.here(address)
    except ValueError:
        return None


def _offset(exe, address):
    """The place in MAIN.EXE of a US address in the open build."""
    base = struct.unpack_from("<I", exe, 24)[0]
    here = _here(address)
    at = (here or 0) - base + 0x800
    if not here or not 0x800 <= at < len(exe):
        raise ValueError("this build's quest table is not known")
    return at


def text_offset(exe, address):
    """Where a name's address is in the file, as the MAIN.EXE editor identifies its texts."""
    return address - struct.unpack_from("<I", exe, 24)[0] + 0x800


def read(exe):
    """([Quest], [16 AP amounts])"""
    table = _offset(exe, _TABLE)
    out = []
    for number in range(1, COUNT + 1):
        right, tiers, order, lines, popup, menu = _RECORD.unpack_from(exe, table + number * _RECORD.size)
        out.append(Quest(number, bool(right), tiers >> 4, tiers & 15, order, lines, popup, menu))
    return out, list(struct.unpack_from("<%di" % AMOUNTS, exe, _offset(exe, _AMOUNTS)))


def write(exe, quests, amounts):
    """MAIN.EXE with the quests' records and the AP amounts. Pointers to names are not changed."""
    out = bytearray(exe)
    table = _offset(exe, _TABLE)
    for quest in quests:
        at = table + quest.number * _RECORD.size
        old = _RECORD.unpack_from(exe, at)
        right = (old[0] or 1) if quest.right_column else 0  # some builds use other values than 1
        tiers = quest.start_tier << 4 | quest.complete_tier
        out[at : at + 4] = bytes((right, tiers, quest.order, quest.two_lines))
    struct.pack_into("<%di" % AMOUNTS, out, _offset(exe, _AMOUNTS), *amounts)
    return bytes(out)


def moved(quests, number, right, place):
    """The quests with one moved to a column and a place in it (None: the end); the others keep their
    order. None if the quest is one of those without a place (255)."""
    quest = quests[number - 1]
    if quest.order == NO_PLACE:
        return None
    out = {q.number: q for q in quests}
    for side in {quest.right_column, right}:
        column = [q for q in quests if q.right_column == side and q.order != NO_PLACE and q is not quest]
        column.sort(key=lambda q: (q.order, q.number))
        if side == right:
            column.insert(len(column) if place is None else place, replace(quest, right_column=right))
        for order, q in enumerate(column):
            out[q.number] = replace(q, order=order)
    return [out[q.number] for q in quests]


def free(quests):
    """The number of the unused record that can become a new quest, or None once it has a place."""
    return FREE if quests[FREE - 1].order == NO_PLACE else None


def with_new(quests):
    """The quests with the unused one at the end of the right column, as the game's last quests are."""
    column = [q.order for q in quests if q.right_column and q.order != NO_PLACE]
    out = list(quests)
    out[FREE - 1] = replace(out[FREE - 1], right_column=True, order=max(column, default=-1) + 1)
    return out


def _argument(words, at):
    """(value, word index) of the constant in a0 at the call at word `at`, or None."""
    for n in (at + 1, *range(at - 1, max(at - 14, -1), -1)):
        word = words[n]
        op, rs, rt, rd = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
        if op in (8, 9, 13) and rs == 0 and rt == 4:
            return word & 0xFFFF, n
        if (op in range(8, 16) or op in range(32, 39)) and rt == 4 or op == 0 and rd == 4 and word:
            return None
        if op == 3:  # another call
            return None
    return None


def _written(word):
    """The register an instruction changes, or None."""
    op = word >> 26
    if op == 0:
        return word >> 11 & 31
    if 8 <= op <= 15 or 32 <= op <= 38:
        return word >> 16 & 31
    return None


def _next(words, start, n):
    """[(the words that can run after n and its delay slot, whether a call comes first)], or None if
    the word n does not jump."""
    word = words[n]
    op, low = word >> 26, word & 0xFFFF
    target = n + 1 + (low ^ 0x8000) - 0x8000
    jump = ((start + n * 4 & 0xF0000000 | (word & 0x3FFFFFF) << 2) - start) // 4
    if op == 2:
        return [(jump, False)]
    if op == 3 or op == 0 and word & 63 == 9:  # a call returns behind its delay slot
        return [(n + 2, True)]
    if op == 0 and word & 63 == 8:
        return []
    if op == 4 and not word >> 16 & 0x3FF:  # beq zero, zero
        return [(target, False)]
    if op in (1, 4, 5, 6, 7):
        return [(n + 2, False), (target, False)]
    return None


def _loaded_bytes(words, start, states):
    """{(word, address)} of the quests' states read as single bytes, through a register that still
    has the upper half of the address on some path from where it was set."""
    out = set()
    halves = {states + 1 + 0x8000 >> 16, states + COUNT + 0x8000 >> 16}
    for first, word in enumerate(words):
        if word >> 26 != 15 or word & 0xFFFF not in halves:
            continue
        register, value = word >> 16 & 31, (word & 0xFFFF) << 16

        def step(n):
            """Whether the register keeps its value behind the word n."""
            word = words[n]
            if word >> 26 == 36 and word >> 21 & 31 == register:  # lbu
                address = value + ((word & 0xFFFF) ^ 0x8000) - 0x8000
                if states < address <= states + COUNT:
                    out.add((n, address))
            return _written(word) != register

        # In the delay slot of a jump, the next word is where that goes.
        ways = _next(words, start, first - 1) if first else None
        todo, seen = [n for n, _call in ways] if ways is not None else [first + 1], set()
        while todo and len(seen) < REACH:
            n = todo.pop(0)
            if n in seen or not 0 <= n < len(words) - 1:
                continue
            seen.add(n)
            ways = _next(words, start, n)
            if ways is None:
                if step(n):
                    todo.append(n + 1)
            elif step(n + 1):
                saved = 16 <= register <= 23 or register == 30
                todo += [m for m, call in ways if saved or not call]
    return out


def find_uses(exe, overlays):
    """{quest number: [Use]} in MAIN.EXE and {name: bytes} overlays. Quests whose number the code
    computes are not found."""
    out = {}
    base = struct.unpack_from("<I", exe, 24)[0]
    calls = {}
    for address, kind in ((_START, START), (_COMPLETE, COMPLETE)):
        here = _here(address)
        if here:
            calls[3 << 26 | here >> 2 & 0x3FFFFFF] = kind
    states = _here(_STATES) or 0
    images = [("MAIN.EXE", exe[0x800:], base, 0x800)]
    images += [(name, data, event_script.BASE, 0) for name, data in overlays.items()]
    for name, data, start, skipped in images:
        words = struct.unpack("<%dI" % (len(data) // 4), data[: len(data) // 4 * 4])
        for n, word in enumerate(words):
            if word in calls and 0 < n < len(words) - 1:
                found = _argument(words, n)
                if found and 1 <= found[0] <= COUNT:
                    use = Use(name, start + n * 4, calls[word], found[0], skipped + found[1] * 4, False)
                    out.setdefault(use.quest, []).append(use)
        for n, address in sorted(_loaded_bytes(words, start, states) if states else ()):
            use = Use(name, start + n * 4, CHECK, address - states, None, False)
            out.setdefault(use.quest, []).append(use)
        if skipped:
            continue  # the scripts of MAIN.EXE do not name quests
        read_data = event_script.reader(exe, data)
        for at in range(0, len(data) - 8, 4):
            head, first, second, third = struct.unpack_from("<Hhhh", data, at)
            code = head & 0x7FF
            if head & 0x1800 or not (code in _COMMANDS or code == _CHECK_COMMAND):
                continue
            quest = first if code in _COMMANDS else second
            if not 1 <= quest <= COUNT:
                continue
            if second not in (0, 1) if code in _COMMANDS else not (0 <= first <= 3 and -128 <= third <= 255):
                continue
            try:
                event_script.read_graph(read_data, start + at)
            except ValueError:
                continue  # data that only looks like a command
            kind = _COMMANDS.get(code, CHECK)
            out.setdefault(quest, []).append(
                Use(name, start + at, kind, quest, at + (2 if code in _COMMANDS else 4), True)
            )
    return out


def change_use(data, use, quest):
    """The program with the quest of one use replaced."""
    if use.offset is None:
        raise ValueError("the quest's number is part of an address here")
    if struct.unpack_from("<H", data, use.offset)[0] != use.quest:
        raise ValueError("the program has changed since it was read")
    out = bytearray(data)
    struct.pack_into("<H", out, use.offset, quest)
    return bytes(out)


def objects_of(exe, overlay, uses):
    """{address of a use: [(placement, [condition text])]}: the level's objects whose code or script
    has it, and the tests the game makes before it gets there."""
    from game.objects import placement

    out = {}
    first = {}
    for record in placement.records(overlay):
        first.setdefault(record.handler, record)
    read_data = event_script.reader(exe, overlay)
    for handler, record in first.items():
        try:
            flow = event_script.Flow(exe, overlay, handler)
            bindings = event_script.discover(exe, overlay, handler, flow=flow)
        except (ValueError, struct.error, IndexError, KeyError):
            continue
        for use in uses:
            caller = None
            if not use.script and use.address in flow.seen:
                caller = use.address
            elif use.script:
                for binding in bindings:
                    commands = event_script.read_graph(read_data, binding.script)
                    if any(c.address == use.address for c in commands):
                        caller = binding.caller
                        break
            if caller is None:
                continue
            try:
                tests = event_script.page_conditions(exe, overlay, handler, caller, flow=flow)
            except (ValueError, struct.error, IndexError, KeyError):
                tests = []
            out.setdefault(use.address, []).append((record, [event_script.plain_condition(t) for t in tests]))
    return out


def in_area_scripts(exe, overlay, area, use):
    """Whether a script use is in one of the level's conversations, which no placed object has."""
    requests = list(range(event_script.CONVERSATION_COUNT.get(area, 0)))
    read_data = event_script.reader(exe, overlay)
    return any(
        command.address == use.address
        for binding in event_script.conversations(exe, overlay, area, [], requests)
        for command in event_script.read_graph(read_data, binding.script)
    )
