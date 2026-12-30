"""Lets objects of one level work in another.

An object's behaviour and its contact with Tomba are in the code of its level. A guest is copied
with that code (game/objects/transplant.py), placed in the memory after the visited level's program.
HOST makes sure each program only sees its own objects. The shared program asks one area at a time
how Tomba moves with what he holds; `ready` makes it ask the object first.
"""

from collections import namedtuple
import struct

from game.builds import build_layouts, game_build
from game.objects import placement, transplant
from gui.i18n import tr as _tr

TOUCHES, GRABS = 0x8009D1D4, 0x8009D22C  # by area: what Tomba and his weapons meet; what he can hold on to
TOMBA, WEAPONS = 0x800E7E80, 0x800E7FD8
SET_MODEL, SET_ONLY_MODEL, PLAY_SOUND, DESTROY, SPAWN_EFFECT = (
    0x80051B04,
    0x80051B70,
    0x80074590,
    0x8007A624,
    0x8003116C,
)
PACK = 12  # the file an area's own models are in
FILES_AT = 0x800ECF58  # where the game has the addresses of a level's files, a word each
AREA_SOUNDS = 0x80  # from here on a sound is one of the area's own bank
SPAWN_LOOSE, SPAWN_NEAR, SPAWN_FLAGGED, SPAWN_FLYING, SPAWN_HIT = (
    0x800310F4,
    0x80031220,
    0x800312D4,
    0x800313A0,
    0x80031470,
)
AREA_EFFECTS, PUFF = 0x100, 0x24  # the same of an effect; the one every area has in its place
# Per area: against the objects of classes 2 and 9 (Tomba, then weapons), those of class 4 (Tomba, weapons), and
# what of class 4 he can hold on to.
Contacts = namedtuple("Contacts", "quest actors static active grab")
CONTACT_0 = (0x801130C4, 0x8011334C, 0x80113700, 0x801138E8, 0x80113DD8)
CONTACT_1 = (0x8010F40C, 0x8010F690, 0x8010F87C, 0x8010FD5C, 0x80110214)
CONTACT_4 = (0x8010F1CC, 0x8010F75C, 0x8010FBEC, 0x8010FF6C, 0x801103F0)
CONTACT_5 = (0x8010D490, 0x8010D720, 0x8010DB50, 0x8010DDAC, 0x8010E36C)
CONTACT_6 = (0x8010F91C, 0x8010FECC, 0x801102A4, 0x8011065C, 0x80110B7C)
CONTACT_8 = (0x8010E4CC, 0x8010E7C0, 0x8010EA88, 0x8010ED98, 0x8010F8D4)
# The resident program's calls into the level: how Tomba moves with an object he holds, stands on,
# or swings from.
CLINGS, SWAYS, CARRIES = 0x800633D0, 0x80064C94, 0x800642DC
CLIMBS = 0x80065374  # how he climbs the object he holds, the whole routine
# Whether what an item is used on is near: a rule per item and area, and a routine per area that finds it.
FINDS_TARGET, OVERLAPS, FLOWER = 0x80035640, 0x8002300C, 0x32
AREA = 0x800BF870
CALLS = ("cling", "sway", "carry", "climb")
HELD = "lw t8, tomba@158(s0)"  # what he holds
ANSWERS = {1, 4, 10, 15}  # the areas for which the game uses the first result
MARK, MARK_AT = b"T2GUEST", 0x1F8  # in a block whose handlers' CALLS stand CALLS_AT before it
CALLS_AT = 0x10
_BUILD = game_build.Addresses(
    globals(),
    main=(
        "TOUCHES",
        "GRABS",
        "TOMBA",
        "WEAPONS",
        "SET_MODEL",
        "SET_ONLY_MODEL",
        "PLAY_SOUND",
        "DESTROY",
        "SPAWN_EFFECT",
        "SPAWN_LOOSE",
        "SPAWN_NEAR",
        "SPAWN_FLAGGED",
        "SPAWN_FLYING",
        "SPAWN_HIT",
        "FILES_AT",
        "CLINGS",
        "SWAYS",
        "CARRIES",
        "CLIMBS",
        "AREA",
        "FINDS_TARGET",
        "OVERLAPS",
    ),
    overlay={f"CONTACT_{area}": f"A0{area}" for area in (0, 1, 4, 5, 6, 8)},
)

MAGIC = b"T2HOSTED"
ENTRY = struct.Struct("<8I")  # first, last, quest, actors, static, active, grab, what it is
MOST = 8
CODE_AT = len(MAGIC) + (MOST + 1) * ENTRY.size
GUARD = 0x40

Package = namedtuple("Package", "number start end area kind tail made", defaults=(0,))
MADE = 2  # the version of the editor's guests; machines.RENEWED: the first one each kind was complete in


def name_of(area):
    return "A%02X" % area if area < 16 else "A0" + "GHIJKLMNOPQRSTUV"[area - 16]


def program(overlay, area):
    """The transplant.Program of level program `area`, as the game ships it, from its overlay."""
    size = build_layouts.OVERLAY_SIZES.get(game_build.current().name, {}).get(name_of(area))
    if not size or len(overlay) < size:
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    data = bytearray(overlay[:size])
    host = find_host(overlay)
    if host is not None:  # its touch and grab routines without the way to the guests
        for at, words in _thunks(overlay, host):
            data[at : at + 8] = words
    return transplant.Program(data, placement.OVERLAY_BASE)


def contacts(source, area, kinds, classes=(4,)):
    """(roots, keep, Contacts) of what area `area` does when Tomba or a weapon meets one of `kinds`."""
    routines = globals().get(f"CONTACT_{area}")
    if not routines:
        return [], {}, Contacts(0, 0, 0, 0, 0)
    found, keep = [], {}
    for name, address in zip(Contacts._fields, routines):
        wanted = 4 in classes if name in ("actors", "active", "grab") else bool({2, 9} & set(classes))
        if wanted and address:
            tables = [
                t
                for t in source.function(address).tables.values()
                if (t.low, t.count) != transplant.WEAPON_KINDS
            ]
            if tables:
                table = tables[0]
                wanted = any(
                    0 <= k - table.low < table.count
                    and source.word(table.at + 4 * (k - table.low)) != table.default
                    for k in kinds
                )
                keep[address] = set(kinds)
        found.append(address if wanted else 0)
    return [a for a in found if a], keep, Contacts(*found)


# --- what he holds on to --------------------------------------------------


def rides(exe, area, ride, address):
    """The four words of CALLS for an object of area `area`."""
    words = [address if ride == name else 0 for name in CALLS]
    if words[0] and area in ANSWERS:
        words[0] |= 1
    return words


def ready(exe):
    """A MAIN.EXE that checks the object Tomba holds before it calls the level's code, and that can
    water a flower in every level.
    """
    return _waters(_climbs(_holds(exe)))


def _climbs(exe):
    """The same for the climb. It is only the level's number the game goes by: on another level's block Tomba would
    be moved by what the level climbs itself, to a place that is none."""
    from game.objects.machines import _assemble, _halves

    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    at = CLIMBS - base + placement.EXE_TEXT
    old = struct.unpack_from("<32I", exe, at)
    if old[2] >> 16 == 0x8C98:  # done before: lw t8
        return exe
    if old[0] != 0x27BDFFE8 or old[3] != 0x24020005 or any(old[n] >> 26 != 3 for n in (18, 22, 26)):
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    halves = [_halves((old[n] & 0x3FFFFFF) << 2 | 0x80000000) for n in (18, 22, 26)]
    if len({high for high, _low in halves}) > 1:
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    (high, a), (_h, b), (_h, c) = halves
    area = _halves(AREA)
    code = _assemble(
        [
            "addiu sp, sp, -0x18",
            "sw ra, 0x10(sp)",
            "lw t8, 0x158(a0)",
            f"jal {CLINGS + 4 * 16:#x}",
            "addu t9, zero, zero",
            "beq t9, zero, LEVEL",
            f"lui v0, {area[0]:#x}",
            f"lw t9, {4 * CALLS.index('climb') - CALLS_AT}(t9)",
            "addiu v0, zero, 2",
            "bne t9, zero, GO",
            "addiu v1, zero, 1",
            "sb v0, 5(a0)",
            "sb v1, 6(a0)",
            "sb zero, 0x164(a0)",
            "beq zero, zero, END",
            "sw zero, 0x158(a0)",  # no result: he falls
            "LEVEL:",
            f"lbu v1, {area[1]}(v0)",
            f"lui t0, {high:#x}",
            "beq v1, zero, GO",
            f"addiu t9, t0, {a}",
            "addiu v0, zero, 5",
            "beq v1, v0, GO",
            f"addiu t9, t0, {b}",
            "addiu v0, zero, 6",
            "bne v1, v0, END",
            f"addiu t9, t0, {c}",
            "GO:",
            "jalr ra, t9",
            "nop",
            "END:",
            "lw ra, 0x10(sp)",
            "nop",
            "jr ra",
            "addiu sp, sp, 0x18",
        ],
        CLIMBS,
    )
    if len(code) > 4 * 32:
        raise AssertionError(hex(len(code)))
    out = bytearray(exe)
    out[at : at + 4 * 32] = code.ljust(4 * 32, b"\0")
    return bytes(out)


def _waters(exe):
    """The game lets water be used on a magic flower in the five levels that have one: now also in the others."""
    from game.objects.machines import _assemble, _halves

    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    at_of = lambda address: address - base + placement.EXE_TEXT
    word = lambda address: struct.unpack_from("<I", exe, at_of(address))[0]
    low = lambda w: (w & 0xFFFF) - ((w & 0x8000) << 1)
    old = [word(FINDS_TARGET + 4 * n) for n in range(62)]
    refused = ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    if old[0] == 0x27BDFFE0:  # done before
        return exe
    if (old[0], old[5], old[10], old[61]) != (0x27BDFFE8, 0x90A20011, 0x94A2002E, 0x27BD0018):
        raise refused
    state, rules, finders = ((old[a] & 0xFFFF, low(old[b])) for a, b in ((1, 2), (15, 16), (24, 25)))
    if rules[0] != finders[0]:
        raise refused
    # the rest goes where the second switch of _holds was
    more, tomba = SWAYS - 4 + 0x40, _halves(TOMBA)
    lines = [
        "addiu sp, sp, -0x20",
        "sw ra, 0x18(sp)",
        "sw s0, 0x10(sp)",
        "sw s1, 0x14(sp)",
        f"lui a1, {state[0]:#x}",
        f"addiu a1, a1, {state[1]}",
        "lbu v0, 17(a1)",
        "lhu v1, 46(a1)",
        "andi v0, v0, 4",
        "andi v1, v1, 0x200",
        "or v0, v0, v1",
        "bne v0, zero, NO",
        f"lui v1, {rules[0]:#x}",
        "sll s0, a0, 2",
        "addu s0, s0, v1",
        "lbu v0, 0(a1)",
        f"lbu t0, {rules[1]}(s0)",
        "sll t1, v0, 2",
        "bne v0, t0, ELSEWHERE",
        "addu t1, t1, v1",
        f"lw t9, {finders[1]}(t1)",
        "nop",
        "jalr ra, t9",
        "nop",
        "beq v0, zero, NO",
        "lbu v1, 12(v0)",
        f"lbu t0, {rules[1] + 1}(s0)",
        "lbu t1, 2(v0)",
        "bne v1, t0, NO",
        f"lbu t2, {rules[1] + 2}(s0)",
        f"lbu t3, {rules[1] + 3}(s0)",
        "bne t1, t2, NO",
        "lbu t1, 3(v0)",
        "addiu t4, zero, 255",
        "beq t3, t4, YES",
        "nop",
        "beq t3, t1, YES",
        "nop",
        "NO:",
        "beq zero, zero, END",
        "addu v0, zero, zero",
        "YES:",
        "lui t0, 0x1f80",
        "sw v0, 0x80(t0)",
        "addiu v0, zero, 1",
        "END:",
        "lw ra, 0x18(sp)",
        "lw s0, 0x10(sp)",
        "lw s1, 0x14(sp)",
        "jr ra",
        "addiu sp, sp, 0x20",
        "ELSEWHERE:",
        f"lbu t2, {rules[1] + 2}(s0)",
        f"addiu t3, zero, {FLOWER:#x}",
        "bne t2, t3, NO",
        "lui t0, 0x1f80",
        "lw s0, 0x14c(t0)",
        "lhu s1, 0x152(t0)",
        "nop",
        "NEXT:",
        "beq s1, zero, NO",
        "addiu s1, s1, -1",
        "lw a1, 0(s0)",
        "addiu s0, s0, 4",
        "lbu t0, 0(a1)",
        f"j {more:#x}",
        "lbu t1, 2(a1)",
    ]
    place = lambda tag: FINDS_TARGET + 4 * sum(
        not line.endswith(":") for line in lines[: lines.index(tag + ":")]
    )
    first = _assemble(lines, FINDS_TARGET)
    second = _assemble(
        [
            "andi t0, t0, 1",
            "beq t0, zero, AGAIN",
            f"addiu t2, zero, {FLOWER:#x}",
            "bne t1, t2, AGAIN",
            "lh a2, 0x80(a1)",
            f"lui a0, {tomba[0]:#x}",
            f"jal {OVERLAPS:#x}",
            f"addiu a0, a0, {tomba[1]}",
            "bne v0, zero, FOUND",
            "lw v0, -4(s0)",
            "AGAIN:",
            f"j {place('NEXT'):#x}",
            "nop",
            "FOUND:",
            "addiu t0, zero, 2",
            f"j {place('YES'):#x}",
            "sb t0, 0x2b(v0)",
        ],
        more,
    )
    if len(first) > 4 * 62 or any(exe[at_of(more) : at_of(more) + len(second)]):
        raise AssertionError((len(first), len(second)))
    out = bytearray(exe)
    out[at_of(FINDS_TARGET) : at_of(FINDS_TARGET) + 4 * 62] = first.ljust(4 * 62, b"\0")
    out[at_of(more) : at_of(more) + len(second)] = second
    # the switches by area, one of each water. An area without a case uses the seventh area's rule,
    # which only handles a flower. Code that checks for an object of its own area then also checks
    # for a flower, as in the first area.
    put, jump, switches = (
        lambda address, w: struct.pack_into("<I", out, at_of(address), w),
        lambda to: 0x08000000 | to >> 2 & 0x3FFFFFF,
        0,
    )
    for at in range(FINDS_TARGET + 4 * 62, FINDS_TARGET + 0xA00, 4):
        if word(at) != 0x2C620009 or word(at + 4) >> 16 != 0x1040 or word(at + 8) >> 16 != 0x3C02:
            continue
        none, table = at + 8 + 4 * low(word(at + 4)), ((word(at + 8) & 0xFFFF) << 16) + low(word(at + 12))
        cases = [word(table + 4 * n) for n in range(9)]
        if word(cases[7] + 16) != 0x24070013 or word(cases[7] + 20) != jump(none):
            continue
        switches += 1
        put(at + 4, 0x10400000 | (cases[7] - at - 8) // 4 & 0xFFFF)
        for n, case in enumerate(cases):
            if case == none:
                put(table + 4 * n, cases[7])
        goes_on = next(
            a + 4
            for a in range(cases[1], cases[1] + 0x60, 4)
            if word(a) == 0x00408021 and word(a + 4) >> 16 == 0x1600
        )
        for case in (cases[4], cases[6]):
            if case != none:
                if word(case + 16) != jump(none):
                    raise refused
                put(case + 16, jump(goes_on))
    if switches != 4:
        raise refused
    return bytes(out)


def _holds(exe):
    from game.objects.machines import _assemble, _halves

    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    at_of = lambda address: address - base + placement.EXE_TEXT
    word = lambda address: struct.unpack_from("<I", exe, at_of(address))[0]
    signed = lambda w: (w & 0xFFFF) - ((w & 0x8000) << 1)
    target = lambda w: (w & 0x3FFFFFF) << 2 | 0x80000000
    if word(CLINGS) >> 16 == 0x3C19:  # done before: lui t9
        out = bytearray(exe)
        out[at_of(CLINGS + 20) : at_of(CLINGS + 24)] = _assemble(
            [HELD], CLINGS + 20
        )  # Japan's was wrong at first
        return bytes(out)

    def cases(address, count):
        """(the table, {area: what its case calls}) of the switch whose `lui` is at `address`."""
        table = ((word(address) & 0xFFFF) << 16) + signed(word(address + 4))
        found = [word(table + 4 * n) for n in range(count)]
        return table, [target(word(c)) if word(c) >> 26 == 3 else 0 for c in found]

    clings, clung = cases(CLINGS, 16)
    sways, swayed = cases(SWAYS, 13)
    clung = [c | 1 if c and area in ANSWERS else c for area, c in enumerate(clung)]
    town, forest, last = (target(word(CARRIES + d)) for d in (0x18, 0x34, 0x50))
    if (
        any(word(CARRIES + d) >> 26 != 3 for d in (0x18, 0x34, 0x50))
        or not clung[0]
        or not swayed[0]
        or swayed[2]
    ):
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    (marked,) = struct.unpack("<I", MARK[:4])
    after, given = CLINGS + 0xAC, CLINGS + 0xC8  # address after the first switch
    way = lambda name: 4 * CALLS.index(name) - CALLS_AT

    high, low = _halves(clings - way("cling"))
    first = _assemble(
        [
            f"lui t9, {high:#x}",
            "sll v1, v1, 2",
            "addu t9, t9, v1",
            f"addiu t9, t9, {low}",
            "jal FIND",
            HELD,
            f"lw t9, {way('cling')}(t9)",
            "nop",
            f"beq t9, zero, {after:#x}",
            "sll t0, t9, 31",
            "bne t0, zero, HEEDED",
            "addu a0, s0, zero",
            "jalr ra, t9",
            "nop",
            f"beq zero, zero, {after:#x}",
            "nop",
            # t8 what he holds: t9 becomes the block of its handler when that is a guest's
            "FIND:",
            f"lui t3, {marked >> 16:#x}",
            "sltiu t0, t8, 2",
            "bne t0, zero, NONE",
            f"ori t3, t3, {marked & 0xFFFF:#x}",
            "lw t1, 0x1c(t8)",
            "nop",
            "lw t1, 4(t1)",
            "nop",
            "srl t0, t1, 26",
            "addiu t0, t0, -2",
            "bne t0, zero, NONE",
            "sll t1, t1, 6",
            "srl t1, t1, 4",
            f"lw t2, {MARK_AT:#x}(t1)",
            "nop",
            "bne t2, t3, NONE",
            "nop",
            "jr ra",
            "addu t9, t1, zero",
            "NONE:",
            "jr ra",
            "nop",
            "HEEDED:",
            "addiu t9, t9, -1",
            "jalr ra, t9",
            "nop",
            "addiu v1, zero, 1",
            f"beq v0, v1, {given:#x}",
            "addiu v0, zero, 1",
        ],
        CLINGS,
    )
    find = CLINGS + 4 * 16
    if len(first) > 0xAC:
        raise AssertionError(hex(len(first)))
    first += bytes(0xAC - len(first))
    high, low = _halves(sways - way("sway"))
    end = SWAYS + 0x88
    second = _assemble(
        [
            "bne v0, zero, IN",
            "sll v1, v1, 2",
            "addiu v1, zero, 8",  # areas after the end of the table have no result, like 2
            "IN:",
            f"lui t9, {high:#x}",
            "addu t9, t9, v1",
            f"addiu t9, t9, {low}",
            f"jal {find:#x}",
            "addu t8, s1, zero",
            f"lw t9, {way('sway')}(t9)",
            "nop",
            f"beq t9, zero, {end + 4:#x}",
            "nop",
            "jalr ra, t9",
            "addu a0, s0, zero",
            f"j {end:#x}",
            "nop",
        ],
        SWAYS - 4,
    )
    second += bytes(0x8C - len(second))
    halves = [_halves(a) for a in (town, forest, last)]
    if len({h for h, _l in halves}) > 1:
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    (high, a), (_h, b), (_h, c) = halves
    area = _halves(AREA)
    end = CARRIES + 0x68
    third = _assemble(
        [
            "addu t9, zero, zero",
            f"jal {find:#x}",
            "addu t8, s1, zero",
            "beq t9, zero, LEVEL",
            f"lui v0, {area[0]:#x}",
            f"lw t9, {way('carry')}(t9)",
            "beq zero, zero, GO",
            "nop",
            "LEVEL:",
            f"lbu v1, {area[1]}(v0)",
            f"lui t0, {high:#x}",
            "addiu v0, zero, 6",
            "beq v1, zero, GO",
            f"addiu t9, t0, {a}",
            "beq v1, v0, GO",
            f"addiu t9, t0, {b}",
            "addiu v0, zero, 15",
            f"bne v1, v0, {end:#x}",
            f"addiu t9, t0, {c}",
            "GO:",
            f"beq t9, zero, {end:#x}",
            "addu a0, s0, zero",
            "jalr ra, t9",
            "addu a1, s1, zero",
            f"j {end:#x}",
            "nop",
        ],
        CARRIES,
    )
    if len(third) != 0x60:
        raise AssertionError(hex(len(third)))
    out = bytearray(exe)
    for address, data in (
        (CLINGS, first),
        (SWAYS - 4, second),
        (CARRIES, third),
        (clings, struct.pack("<16I", *clung)),
        (sways, struct.pack("<13I", *swayed)),
    ):
        out[at_of(address) : at_of(address) + len(data)] = data
    return bytes(out)


# --- the way in -----------------------------------------------------------


def _host_code(address, table, touch, grab, first_words):
    """The code behind the table, and where its two ways in are. first_words: the two instructions each of the
    level's own routines began with."""
    from game.objects.machines import _assemble, _halves

    table_high, table_low = _halves(table)
    tomba_high, tomba_low = _halves(TOMBA)
    weapons_high, weapons_low = _halves(WEAPONS)

    def call(offset, tag):
        return [
            f"lw t9, {offset}(s3)",
            "nop",
            f"beq t9, zero, {tag}",
            f"lui a0, {tomba_high:#x}",
            "jalr ra, t9",
            f"addiu a0, a0, {tomba_low}",
            f"{tag}:",
        ]

    def show(list_, count, pointer, end, tag):
        """The next package's objects of one list, alone in it."""
        return [
            f"addu a0, {pointer}, zero",
            f"addu a1, {end}, zero",
            "lw a2, 0(s3)",
            "jal GATHER",
            "lw a3, 4(s3)",
            f"subu t0, {end}, v0",
            f"sh t0, {count:#x}(s0)",
            "sll t1, v0, 2",
            f"addu t1, {pointer}, t1",
            f"sw t1, {list_:#x}(s0)",
            f"addu {end}, v0, zero",
        ]

    saved = [f"s{n}" for n in range(8)]
    enter = [
        "addiu sp, sp, -0x38",
        "sw ra, 0x10(sp)",
        *(f"sw {r}, {0x14 + 4 * n:#x}(sp)" for n, r in enumerate(saved)),
    ]
    leave = [
        "lw ra, 0x10(sp)",
        *(f"lw {r}, {0x14 + 4 * n:#x}(sp)" for n, r in enumerate(saved)),
        "jr ra",
        "addiu sp, sp, 0x38",
    ]
    lines = [
        # a0 a list, a1 how many: the objects run from a2 to a3 go last; v0 is how many are left before them
        "GATHER:",
        "addu v0, a1, zero",
        "addu t0, zero, zero",
        "NEXT:",
        "slt t1, t0, v0",
        "beq t1, zero, GATHERED",
        "sll t2, t0, 2",
        "addu t2, a0, t2",
        "lw t3, 0(t2)",
        "nop",
        "lw t4, 0x1c(t3)",
        "nop",
        "sltu t5, t4, a2",
        "bne t5, zero, OTHER",
        "sltu t5, t4, a3",
        "beq t5, zero, OTHER",
        "nop",
        "addiu v0, v0, -1",
        "sll t5, v0, 2",
        "addu t5, a0, t5",
        "lw t6, 0(t5)",
        "sw t3, 0(t5)",
        "beq zero, zero, NEXT",
        "sw t6, 0(t2)",
        "OTHER:",
        "addiu t0, t0, 1",
        "beq zero, zero, NEXT",
        "nop",
        "GATHERED:",
        "jr ra",
        "nop",
        # a0 a list, a1 how many: v0 is how many are no guests, the first ones
        "SPLIT:",
        "addu t7, ra, zero",
        f"lui t8, {table_high:#x}",
        f"addiu t8, t8, {table_low}",
        "PART:",
        "lw a2, 0(t8)",
        "lw a3, 4(t8)",
        "beq a2, zero, PARTED",
        "nop",
        "jal GATHER",
        "nop",
        "addu a1, v0, zero",
        "beq zero, zero, PART",
        f"addiu t8, t8, {ENTRY.size}",
        "PARTED:",
        "addu v0, a1, zero",
        "jr t7",
        "nop",
        "TOUCH:",
        *enter,
        "lui s0, 0x1f80",
        "lw s2, 0x148(s0)",
        "lhu s1, 0x150(s0)",
        "lw s6, 0x13c(s0)",
        "lhu s5, 0x144(s0)",
        "addu a0, s2, zero",
        "jal SPLIT",
        "addu a1, s1, zero",
        "sh v0, 0x150(s0)",
        "addu a0, s6, zero",
        "jal SPLIT",
        "addu a1, s5, zero",
        "sh v0, 0x144(s0)",
        "jal OWN_TOUCH",
        "nop",
        f"lui s3, {table_high:#x}",
        f"addiu s3, s3, {table_low}",
        "addu s4, s1, zero",
        "addu s7, s5, zero",
        "EACH:",
        "lw v0, 0(s3)",
        "nop",
        "beq v0, zero, TOUCHED",
        "nop",
        *show(0x148, 0x150, "s2", "s4", "B"),
        *show(0x13C, 0x144, "s6", "s7", "A"),
        f"lui t0, {tomba_high:#x}",
        f"lbu t0, {tomba_low}(t0)",
        "addiu t1, zero, 6",
        "beq t0, zero, WEAPON",
        "nop",
        "beq t0, t1, WEAPON",
        "addiu t1, zero, 2",
        "beq t0, t1, SOLID",
        "nop",
        *call(8, "SOLID"),
        f"lui t0, {weapons_high:#x}",
        f"lbu t0, {weapons_low}(t0)",
        "nop",
        "sltiu t0, t0, 2",
        "beq t0, zero, WEAPON",
        "nop",
        *call(12, "WEAPON"),
        *call(16, "THROWN"),
        *call(20, "THROWN2"),
        "beq zero, zero, EACH",
        f"addiu s3, s3, {ENTRY.size}",
        "TOUCHED:",
        "sw s2, 0x148(s0)",
        "sh s1, 0x150(s0)",
        "sw s6, 0x13c(s0)",
        "sh s5, 0x144(s0)",
        *leave,
        "GRAB:",
        *enter,
        "lui s0, 0x1f80",
        "lw s2, 0x14c(s0)",
        "lhu s1, 0x152(s0)",
        "addu s5, a0, zero",
        "addu a0, s2, zero",
        "jal SPLIT",
        "addu a1, s1, zero",
        "sh v0, 0x152(s0)",
        "jal OWN_GRAB",
        "addu a0, s5, zero",
        f"lui s3, {table_high:#x}",
        f"addiu s3, s3, {table_low}",
        "addu s4, s1, zero",
        "addu s7, v0, zero",
        "HOLD:",
        "lw t0, 0(s3)",
        "bne s7, zero, HELD",
        "nop",
        "beq t0, zero, HELD",
        "nop",
        *show(0x14C, 0x152, "s2", "s4", "C"),
        "lw t9, 24(s3)",
        "nop",
        "beq t9, zero, NONE",
        "nop",
        "jalr ra, t9",
        "addu a0, s5, zero",
        "addu s7, v0, zero",
        "NONE:",
        "beq zero, zero, HOLD",
        f"addiu s3, s3, {ENTRY.size}",
        "HELD:",
        "sw s2, 0x14c(s0)",
        "sh s1, 0x152(s0)",
        "addu v0, s7, zero",
        *leave,
    ]
    code = _assemble(lines + ["OWN_TOUCH:", "OWN_GRAB:"], address)
    # the level's own two routines: how they began, then on into them
    own = address + len(code)
    tail = struct.pack(
        "<8I",
        *first_words[0],
        0x08000000 | touch + 8 >> 2 & 0x3FFFFFF,
        0,
        *first_words[1],
        0x08000000 | grab + 8 >> 2 & 0x3FFFFFF,
        0,
    )
    marks = {
        name: address + 4 * sum(not l.endswith(":") for l in lines[: lines.index(name + ":")])
        for name in ("TOUCH", "GRAB")
    }
    second = 0x0C000000 | own + 16 >> 2 & 0x3FFFFFF
    at = lines.index("jal OWN_GRAB")
    code = bytearray(code)
    struct.pack_into("<I", code, 4 * sum(not l.endswith(":") for l in lines[:at]), second)
    return bytes(code) + tail, marks["TOUCH"], marks["GRAB"]


def _thunks(overlay, host):
    """[(overlay offset, the 8 bytes that were there)] of the two routines the host at that offset is led into from."""
    (count,) = struct.unpack_from("<I", overlay, host + CODE_AT - 4)
    out = []
    for n in range(2):
        at = host + CODE_AT + count + 16 * n
        (jump,) = struct.unpack_from("<I", overlay, at + 8)
        out.append(
            (((jump & 0x3FFFFFF) << 2 | 0x80000000) - 8 - placement.OVERLAY_BASE, bytes(overlay[at : at + 8]))
        )
    return out


def find_host(overlay):
    """Overlay offset of the table of guests, or None."""
    at = overlay.find(MAGIC)
    return at if at >= 0 else None


def rooms(overlay, exe, area):
    """[(start, end)] overlay offsets free for guests, the best first."""
    from game.objects import object_copy, pickup_edit

    layout = build_layouts.WINDOWS.get(game_build.current().name)
    size = build_layouts.OVERLAY_SIZES.get(game_build.current().name, {}).get(name_of(area))
    if not layout or not size:
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    behind = size + GUARD + 15 & ~15, layout[0] - placement.OVERLAY_BASE
    limit = pickup_edit.tables_limit(exe)
    window = object_copy.free_from(exe, overlay), limit
    return [r for r in (behind, window) if r[1] - r[0] >= 0x100]


def packages(overlay):
    """The Packages the overlay holds."""
    host, out = find_host(overlay), []
    if host is None:
        return out
    for n in range(MOST):
        first, last, *_calls, what = ENTRY.unpack_from(overlay, host + len(MAGIC) + n * ENTRY.size)
        if not first:
            break
        out.append(
            Package(
                n,
                first - placement.OVERLAY_BASE,
                last - placement.OVERLAY_BASE,
                what & 0x1F,
                what >> 8 & 0xFF,
                what >> 16,
                what >> 5 & 7,
            )
        )
    return out


def deaf(overlay, package):
    """Whether an earlier version of the editor made it with something missing (no weapon hits it, its shots do
    nothing): a new object does not use its code."""
    from game.objects import machines

    entry = ENTRY.unpack_from(overlay, find_host(overlay) + len(MAGIC) + package.number * ENTRY.size)
    if package.made < machines.RENEWED.get(machines.ALL[package.kind].key, 0):
        return True
    return (
        package.area == 5
        and machines.ALL[package.kind].head[1] == 4
        and not entry[2 + Contacts._fields.index("active")]
    )


def spans(overlay):
    """[(start, end)] of what guests take of the memory window grown tables share."""
    layout = build_layouts.WINDOWS.get(game_build.current().name)
    host = find_host(overlay)
    if host is None or layout is None:
        return []
    from game.objects import pickup_edit

    taken = [(p.start, p.end) for p in packages(overlay)] + [(host, host + _host_size(overlay, host))]
    return [s for s in taken if s[0] >= pickup_edit.TABLES_OFFSET]


def no_room(overlay, fits):
    """What to say when a list of objects finds no room in that window. fits(spans): whether it would with only those
    spans of guests taken."""
    from game.objects import machines

    host, taken = find_host(overlay), spans(overlay)
    known = [p for p in packages(overlay) if (p.start, p.end) in taken]
    left = lambda gone: [
        s for s in taken if s != (gone.start, gone.end) and (len(packages(overlay)) > 1 or s[0] != host)
    ]
    enough = [p for p in known if fits(left(p))] or known
    if not enough:
        return _tr(
            "The memory for lists of added items and objects, which is shared by all levels, is "
            "full. Delete all added items and objects of one level first."
        )
    return _tr(
        "This level does not have enough memory for another list of items or objects. First "
        "delete all objects of one of these kinds:"
    ) + "".join(f"\n- {name}" for name in dict.fromkeys(_tr(machines.ALL[p.kind].label) for p in enough))


def _host_size(overlay, host):
    return CODE_AT + struct.unpack_from("<I", overlay, host + CODE_AT - 4)[0] + 32


def _word_of(exe, address):
    base = struct.unpack_from("<I", exe, placement.EXE_BASE_AT)[0]
    return struct.unpack_from("<I", exe, address - base + placement.EXE_TEXT)[0]


def _spot(overlay, exe, area, size):
    """Overlay offset where `size` bytes fit, or None."""
    taken = [(p.start, p.end) for p in packages(overlay)]
    host = find_host(overlay)
    if host is not None:
        taken.append((host, host + _host_size(overlay, host)))
    for n, (start, end) in enumerate(rooms(overlay, exe, area)):
        if (
            n == 0
            and end > start
            and start < build_layouts.WINDOWS[game_build.current().name][0] - placement.OVERLAY_BASE
        ):
            at = start
            while True:
                over = [b for a, b in taken if at < b and at + size > a]
                if not over:
                    break
                at = max(over) + 15 & ~15
            if at + size <= end:
                return at
        else:  # from the top down: tables grow up from below
            at = end - size & ~15
            while True:
                over = [a for a, b in taken if at < b and at + size > a]
                if not over:
                    break
                at = min(over) - size & ~15
            if at >= start:
                return at
    return None


def own(overlay, exe, area):
    """((the level's touch routine, its grab routine), the two words each begins with), or () for
    one that cannot be extended for guests: it has to start by reserving stack space and saving a
    register, or be only a return.
    """
    routines = [_word_of(exe, table + 4 * area) for table in (TOUCHES, GRABS)]
    inside = lambda a: placement.OVERLAY_BASE <= a < placement.OVERLAY_BASE + len(overlay)
    first = [
        struct.unpack_from("<2I", overlay, a - placement.OVERLAY_BASE) if inside(a) else () for a in routines
    ]
    return routines, [
        w if w and (w[0] >> 16 == 0x27BD and w[1] >> 26 == 43 or w == (0x03E00008, 0x1021)) else ()
        for w in first
    ]


def welcome(overlay, exe, area):
    """Whether objects of other levels can work in that level, room aside."""
    known = game_build.current().name in build_layouts.OVERLAY_SIZES and all(
        (TOUCHES, GRABS, CLINGS, SWAYS, CARRIES, CLIMBS)
    )
    return known and (find_host(overlay) is not None or all(own(overlay, exe, area)[1]))


def _host(out, exe, area):
    """Make the bytearray `out` ready for guests; the offset of their table."""
    host = find_host(out)
    if host is not None:
        return host
    (touch, grab), first = own(out, exe, area)
    if not all(first):
        raise ValueError(_tr("Tomba cannot grab or hit objects in this level, so its objects "
                             "cannot do it either."))
    trial, _touch, _grab = _host_code(placement.OVERLAY_BASE, 0x80140000, touch, grab, first)
    host = _spot(out, exe, area, CODE_AT + len(trial))
    if host is None:
        raise ValueError(_tr("This level does not have enough memory for an object from another "
                             "level."))
    if len(out) < host + CODE_AT + len(trial):
        out.extend(bytes(host + CODE_AT + len(trial) - len(out)))
    address = placement.OVERLAY_BASE + host
    code, to_touch, to_grab = _host_code(address + CODE_AT, address + len(MAGIC), touch, grab, first)
    out[host : host + CODE_AT + len(code)] = MAGIC + bytes(CODE_AT - len(MAGIC)) + code
    struct.pack_into("<I", out, host + CODE_AT - 4, len(code) - 32)
    for at, to in ((touch, to_touch), (grab, to_grab)):
        struct.pack_into("<2I", out, at - placement.OVERLAY_BASE, 0x08000000 | to >> 2 & 0x3FFFFFF, 0)
    return host


# --- one kind of guest ----------------------------------------------------


def _helpers(address, models, reads, home=False):
    """(bytes, {resident routine: the routine a guest calls instead}): its models ({(file, number):
    the number in file PACK}) with their numbers in this level. Unless it is at `home`, its
    area's sounds and effects are left out, because another area's are loaded. reads: {an
    address: the value read there}.
    """
    from game.objects.machines import _assemble, _halves

    table = b"".join(bytes((*old, new)) for old, new in sorted(models.items())) + b"\xff"
    table += bytes(-len(table) % 4)
    values = b"".join(struct.pack("<I", value) for value in reads.values())
    high, low = _halves(address)
    spawns = [
        spawn
        for spawn in (SPAWN_EFFECT, SPAWN_LOOSE, SPAWN_NEAR, SPAWN_FLAGGED, SPAWN_FLYING, SPAWN_HIT)
        if spawn
    ]
    lines = [
        "FIND:",
        f"lui t1, {high:#x}",
        f"addiu t1, t1, {low}",
        "addiu t3, zero, 0xff",
        "LOOK:",
        "lbu t2, 0(t1)",
        "lbu t0, 1(t1)",
        "beq t2, t3, FOUND",
        "addiu t1, t1, 3",
        "bne t2, a1, LOOK",
        "nop",
        "bne t0, a2, LOOK",
        "nop",
        "lbu a2, -1(t1)",
        f"addiu a1, zero, {PACK}",
        "FOUND:",
        "jr t9",
        "nop",
        "MODEL:",
        *_far("t9", SET_MODEL),
        "beq zero, zero, FIND",
        "nop",
        "ONLY:",
        *_far("t9", SET_ONLY_MODEL),
        "beq zero, zero, FIND",
        "nop",
        "SOUND:",
        f"sltiu t0, a0, {AREA_SOUNDS}",
        "bne t0, zero, PLAY",
        "nop",
        "jr ra",
        "addu v0, zero, zero",
        "PLAY:",
        f"j {PLAY_SOUND:#x}",
        "nop",
        *(
            line
            for n, spawn in enumerate(spawns)
            for line in (
                f"EFFECT{n}:",
                f"sltiu t0, a0, {AREA_EFFECTS}",
                f"bne t0, zero, SHOW{n}",
                "nop",
                f"addiu a0, zero, {PUFF}",
                f"SHOW{n}:",
                f"j {spawn:#x}",
                "nop",
            )
        ),
    ]
    code = _assemble(lines, address + len(table))
    where = (
        lambda name: address
        + len(table)
        + 4 * sum(not l.endswith(":") for l in lines[: lines.index(name + ":")])
    )
    spots = {read: address + len(table) + len(code) + 4 * n for n, read in enumerate(reads)}
    away = (
        {}
        if home
        else {PLAY_SOUND: where("SOUND"), **{spawn: where(f"EFFECT{n}") for n, spawn in enumerate(spawns)}}
    )
    return table + code + values, {SET_MODEL: where("MODEL"), SET_ONLY_MODEL: where("ONLY"), **away, **spots}


def _far(register, address):
    from game.objects.machines import _halves

    high, low = _halves(address)
    return [f"lui {register}, {high:#x}", f"addiu {register}, {register}, {low}"]


def settle(
    overlay,
    exe,
    area,
    source,
    source_area,
    roots,
    keep,
    calls,
    models,
    what,
    tail,
    tail_size,
    cut=(),
    reads=None,
    swaps=None,
    stay=(),
):
    """(overlay, Package, moved) with a new package: the routines `roots` of `source`, and `tail(address, moved)`,
    `tail_size` bytes that belong to them, behind it. moved gives an address of theirs its new one. A value of
    `reads` may be a function of the tail's address; swaps: {a routine: how far into the tail the one is
    that does its work, or the address of a resident one}; stay: as for Program.closure."""
    files = [at for at in reads or {} if 0 <= at - FILES_AT < 0x100]
    if files:  # a routine may find them all from the first one's address: none is missing between them
        reads = {**dict.fromkeys(range(min(files), max(files), 4), 0), **reads}
    out = bytearray(overlay)
    window_end = build_layouts.WINDOWS[game_build.current().name][0] - placement.OVERLAY_BASE
    if len(out) < window_end:
        out.extend(bytes(window_end - len(out)))
    host = _host(out, exe, area)
    known = packages(out)
    if len(known) >= MOST:
        raise ValueError(
            _tr("This level can have at most {0} kinds of objects from other levels.").format(MOST)
        )
    closure = source.closure(roots, keep, cut, stay)
    base = placement.OVERLAY_BASE
    helpers = len(_helpers(base, models, dict.fromkeys(reads or {}, 0))[0])
    size = (closure.size + 15 & ~15) + helpers + 15 + tail_size & ~15
    at = _spot(out, exe, area, size)
    if at is None:
        raise ValueError(_tr("This level does not have enough memory for an object from another "
                             "level."))
    if len(out) < at + size:
        out.extend(bytes(at + size - len(out)))
    help_at, tail_at = at + (closure.size + 15 & ~15), at + size - tail_size
    values = {
        read: value(base + tail_at) if callable(value) else value
        for read, value in sorted((reads or {}).items())
    }
    helper, instead = _helpers(base + help_at, models, values, area == source_area)
    instead.update((address, DESTROY) for address in cut)  # an actor that would run it goes at once
    instead.update(
        (address, base + tail_at + far if far < 0x80000000 else far) for address, far in (swaps or {}).items()
    )
    closure.cut -= set(swaps or {})
    named = {
        to for f in closure.functions.values() for at, to in f.spans if at == FILES_AT
    }  # reads that start from the first file's
    if named & set(values):
        files = [at for at in values if 0 <= at - FILES_AT < 0x100]
        first = files[0]
        if not named <= set(files) or files != list(range(first, first + 4 * len(files), 4)):
            raise AssertionError(sorted(map(hex, named)))
        instead[FILES_AT] = instead[first] - (first - FILES_AT)
    code, moved = closure.place(base + at, instead)
    out[at : at + size] = bytes(size)
    out[at : at + len(code)] = code
    out[help_at : help_at + len(helper)] = helper
    out[tail_at : tail_at + tail_size] = tail(base + tail_at, moved)
    entry = [
        base + at,
        base + at + size,
        *(moved(c) if c else 0 for c in calls),
        source_area | MADE << 5 | what << 8 | tail_at - at << 16,
    ]
    ENTRY.pack_into(out, host + len(MAGIC) + len(known) * ENTRY.size, *entry)
    return bytes(out), packages(out)[-1], moved


def meets(overlay, package, at):
    """The overlay with the routine at that offset asked when Tomba meets a thing of class 4 of `package`."""
    out = bytearray(overlay)
    entry = find_host(out) + len(MAGIC) + package.number * ENTRY.size
    struct.pack_into(
        "<I", out, entry + 4 * (2 + Contacts._fields.index("actors")), placement.OVERLAY_BASE + at
    )
    return bytes(out)


def dismiss(out, number):
    """Take package `number` out of the bytearray `out`, and the way in with the last one."""
    host, known = find_host(out), packages(out)
    gone = known[number]
    out[gone.start : gone.end] = bytes(gone.end - gone.start)
    at = host + len(MAGIC)
    rest = out[at + (number + 1) * ENTRY.size : at + MOST * ENTRY.size]
    out[at + number * ENTRY.size : at + MOST * ENTRY.size] = rest + bytes(ENTRY.size)
    if len(known) == 1:
        for spot, words in _thunks(out, host):
            out[spot : spot + 8] = words
        size = _host_size(out, host)
        out[host : host + size] = bytes(size)
