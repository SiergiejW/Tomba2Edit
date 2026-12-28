"""The sitting slide in every level.

A floor of class 0 with high nibble 2 or 3 sits Tomba down and slides him (f_TryStartTombaContactAction, action
0x33), but the code of that action is only in the programs of areas 5 and 0x12: anywhere else he sits for good.
`install` puts area 5's routine into MAIN.EXE, in library routines nothing on the disc calls, and both places
that run a level's own actions call it there. Area 0x12 keeps its own.

The original throws Tomba up where a slide ends at speed. That is seen in area 0x12; area 5's slide ends at a
ledge he falls off. The copy never does it: he slows down on the ground and stands up.
"""
import hashlib
import struct

from game import build_layouts, game_build, placement
from gui.i18n import tr as _tr

AREA, OWN = 5, 0x12
# US addresses and sizes; near enough for branches to reach from one to another.
PIECES = ((0x800836B8, 0x31C), (0x8007AE30, 0x1D8), (0x800812D8, 0x180), (0x8008C7C0, 0x1A0))
ANY, JAL = (0, 0), (0x0C000000, 0xFC000000)
# lui v0; lbu v1, area(v0); addiu v0, zero, 5; bne; addiu v0, zero, 0x12; jal; addu a0, s0, zero; j; nop; bne; nop; jal
SITE = ((0x3C020000, 0xFFFF0000), (0x90430000, 0xFFFF0000), 0x24020000 | AREA, (0x14620005, 0xFFFFFFFF), 0x24020000 | OWN,
        JAL, 0x02002021, (0x08000000, 0xFC000000), 0, (0x14620000, 0xFFFF0000), 0, JAL)
BEQ, NOP, JR_RA = 0x10620005, 0, 0x03E00008
THROWN, NEVER = 0x28421500, 0x28427FFF      # slti v0, v0, speed: slower than this is not thrown up


def slides(kind):
    """Does Tomba sit down and slide on a floor of this kind, by the resident program alone?"""
    return bool(kind & 1) and kind & 0xF00 == 0 and kind >> 12 in (2, 3)


def _unknown():
    return ValueError(_tr("The slide cannot be added: the editor does not know this version of the game, or another edit uses its place in MAIN.EXE."))


def _words(data, header=0):
    return struct.unpack_from(f"<{(len(data) - header) // 4}I", data, header)


def _target(word):
    return 0x80000000 | (word & 0x3FFFFFF) << 2


def _sites(words, done=False):
    from game.skip_intro import find
    pattern = list(SITE)
    if done:
        pattern[2], pattern[3] = 0x24020000 | OWN, BEQ
    return find(words, pattern)


def pieces():
    """[(address, size)] in the open build."""
    out = []
    for address, size in PIECES:
        first, last = game_build.here(address), game_build.here(address + size - 4)
        if last - first != size - 4:
            raise _unknown()
        out.append((first, size))
    return out


def installed(exe):
    return len(_sites(_words(exe, placement.EXE_TEXT), True)) == 2


def _routine(overlay, start):
    """(words, address of its jump table, the table) of the routine at `start`."""
    words, base = _words(overlay), game_build.current().overlay_base
    at = (start - base) // 4
    if not 0 <= at < len(words):
        raise _unknown()
    end = far = at
    while end <= far or words[end - 2] != JR_RA:
        word = words[end]
        if word >> 26 in (1, 4, 5, 6, 7) and not word & 0x8000:
            far = max(far, end + 1 + (word & 0xFFFF))
        end += 1
        if end - at > 0x400:
            raise _unknown()
    body, table = words[at:end], None
    for n, word in enumerate(body[1:], 1):
        before = body[n - 1]
        if word >> 26 == 9 and before >> 26 == 15 and word >> 16 & 31 == word >> 21 & 31 == before >> 16 & 31:
            address = (before << 16) + ((word & 0xFFFF) ^ 0x8000) - 0x8000 & 0xFFFFFFFF
            if base <= address < base + len(overlay):
                if table:
                    raise _unknown()
                table = n - 1, address
    if not table:
        raise _unknown()
    rows = []
    for word in words[(table[1] - base) // 4:]:
        if not start <= word < start + 4 * len(body):
            break
        rows.append(word)
    return body, table[0], rows


def _scatter(start, body, table_at, rows, places):
    """{address: word}: the routine laid over `places`, each part jumping on to the next."""
    room = [(a, size // 4) for a, size in places]
    first, count = room[0]
    table = first + 4 * (count - len(rows))
    room[0] = first, count - len(rows)
    jumps = lambda w: w >> 26 in (1, 2, 3, 4, 5, 6, 7) or w >> 26 == 0 and w & 63 in (8, 9)
    where, links, n = [], [], 0
    for address, count in room:
        left = len(body) - n
        take = left if left <= count else count - 2
        if take < left and jumps(body[n + take - 1]):
            take -= 1                                       # its delay slot goes along with it
        where += [address + 4 * k for k in range(take)]
        n += take
        if n == len(body):
            break
        links.append((address + 4 * take, n))
    else:
        raise _unknown()

    def moved(old):
        at, odd = divmod(old - start, 4)
        if odd or not 0 <= at < len(body):
            raise _unknown()
        return where[at]
    out = {}
    for n, word in enumerate(body):
        op, here = word >> 26, where[n]
        if op in (1, 4, 5, 6, 7):
            step = (moved(start + 4 * (n + 1 + ((word & 0xFFFF) ^ 0x8000) - 0x8000)) - here - 4) // 4
            if not -0x8000 <= step < 0x8000:
                raise _unknown()
            word = word & 0xFFFF0000 | step & 0xFFFF
        elif op == 2 or op == 3 and start <= _target(word) < start + 4 * len(body):
            word = op << 26 | moved(_target(word)) >> 2 & 0x3FFFFFF
        elif op == 3 and _target(word) >= game_build.current().overlay_base:
            raise _unknown()                                # another level has something else there
        out[here] = word
    high, low = game_build.halves(table)
    out[where[table_at]] = body[table_at] & 0xFFFF0000 | high
    out[where[table_at + 1]] = body[table_at + 1] & 0xFFFF0000 | low & 0xFFFF
    out.update({table + 4 * k: moved(row) for k, row in enumerate(rows)})
    for address, n in links:
        out[address], out[address + 4] = 2 << 26 | where[n] >> 2 & 0x3FFFFFF, NOP
    return out


def install(exe, overlay):
    """MAIN.EXE with the slide for every level; `overlay` is area 5's program."""
    if installed(exe):
        return exe
    words, base = _words(exe, placement.EXE_TEXT), struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    sites, places = _sites(words), pieces()
    routines = {_target(words[n + 5]) for n in sites}
    if len(sites) != 2 or len(routines) != 1:
        raise _unknown()
    if digest(exe) != build_layouts.SLIDE_CODE.get(game_build.current().name):
        raise _unknown()
    start = routines.pop()
    body, table_at, rows = _routine(overlay, start)
    if body.count(THROWN) != 1:
        raise _unknown()
    body = [NEVER if word == THROWN else word for word in body]
    code = _scatter(start, body, table_at, rows, places)
    out = bytearray(exe)
    for address, word in code.items():
        struct.pack_into("<I", out, address - base + placement.EXE_TEXT, word)
    for n in sites:
        at = placement.EXE_TEXT + 4 * n
        struct.pack_into("<2I", out, at + 8, 0x24020000 | OWN, BEQ)
        struct.pack_into("<I", out, at + 20, 3 << 26 | places[0][0] >> 2 & 0x3FFFFFF)
    return bytes(out)


def digest(exe):
    """Of what the pieces hold."""
    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    out = hashlib.sha256()
    for address, size in pieces():
        at = address - base + placement.EXE_TEXT
        out.update(exe[at:at + size])
    return out.hexdigest()
