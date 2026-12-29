"""Doors that lead somewhere else, and the tunnel that shrinks Tomba.

A door is a placement record whose slot is a row of a table in the area's NPC region, behind code
that all doors of the area share. Tomba uses it like a signpost and comes out of its other door, in
the same level or another. A door can require a state: laughing, crying or tiny. Anyone else gets
the game's own refusal.

Going through the tunnel one way makes Tomba tiny, and the other way makes him grow back.
"""

from collections import namedtuple
import math
import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import object_copy, placement, warp_sounds
from gui.i18n import N_, tr as _tr

LAUGHING, CRYING, TINY = 1, 2, 4  # bits of Tomba's status byte
CONDITIONS = (
    (0, N_("Anybody")),
    (LAUGHING, N_("Only when laughing")),
    (CRYING, N_("Only when crying")),
    (TINY, N_("Only when tiny")),
)
# What the code calls and reads: a build without one of these has no doors.
NEEDS = (0x80051B70, 0x8007778C, 0x800517F8, 0x8007A624, 0x80074590, 0x8004ED94, 0x800E7E80, 0x800BF870)
TUNNEL_NEEDS = NEEDS + (
    0x80053D90,
    0x80054D14,
    0x80058304,
    0x8004BEC4,
    0x8001CF2C,
    0x80067EF4,
    0x80044CD4,
    0x80074F24,
    0x80057FD4,
    0x801FE0E0,
    0x800ED014,
    0x800FB170,
)
_BUILD = game_build.Addresses(globals(), main=("NEEDS", "TUNNEL_NEEDS"))

SPAN = 2 * new_npc.BLOCK
MARK, TUNNEL_MARK = b"T2DOOR1\0", b"T2TINY1\0"
MARK_AT = SPAN - 8  # the rows end here
# file, group, condition, flags; hinge x and z, turn; landing x, height, depth, plane; the other door's
# row and block; arrival, area, page of its level
ROW = struct.Struct("<4B3h3hB2B3B")
ROWS = 6
USED, BACKWARDS, FAR = 1, 2, 4
LIFT = 0xF8  # the other bits: how far up the model goes, a multiple of 8
# file, group, used, -; turn; its x and z axis; a step along it
TUNNEL_ROW = struct.Struct("<4B5h")
TUNNEL_ROWS = 2
LANDING, STEP = 140, 12
TURN = 0x1000
RECORD = bytes((1, 4)) + bytes(6) + bytes((15,)) + bytes(11)  # what a signpost's record starts from

# hinge: from the middle of the door to its origin, in the model's own x and z; lift: from its foot up to it
Door = namedtuple(
    "Door", "file group condition hinge turn backwards lift", defaults=(0, (0, 0), 0.0, False, 0)
)
Tunnel = namedtuple("Tunnel", "file group turn", defaults=(0.0,))
# The destination of a door: page 0 is the game's own level, area None this level.
Link = namedtuple("Link", "handler slot area arrival page", defaults=(None, 0, 0))

_FRAME = ("addiu sp, sp, -0x20", "sw ra, 0x10(sp)", "sw s0, 0x14(sp)", "sw s1, 0x18(sp)", "addu s0, a0, zero")
_TOMBA = ("lui {0}, hi@800E7E80", "addiu {0}, {0}, lo@800E7E80")
_GONE = ("GONE:", "jal @8007A624", "addu a0, s0, zero", "beq zero, zero, END", "nop")
_END = ("END:", "lw ra, 0x10(sp)", "lw s0, 0x14(sp)", "lw s1, 0x18(sp)")


def _raw(address, lines):
    """The machine code of `lines`; "NAME:" marks a place a jump can name."""
    from psx import mips

    lines, labels = list(lines), {}
    out = [line for line in lines if not line.endswith(":")]
    count = 0
    for line in lines:
        if line.endswith(":"):
            labels[line[:-1]] = address + 4 * count
        else:
            count += 1
    for n, line in enumerate(out):
        name, _, target = line.rpartition(" ")
        if target in labels:
            line = f"{name} {labels[target]:#x}"
        out[n] = mips.assemble(game_build.localize(line), address + 4 * n)
    return struct.pack(f"<{count}I", *out)


def _assemble(address, row, rows, lines):
    code = _raw(address, lines)
    assert len(code) <= MARK_AT - row.size * rows, hex(len(code))
    return code


def _row_of(address, row, rows):
    """s1 = this record's row."""
    table = address + MARK_AT - row.size * rows
    high = (table + 0x8000) >> 16
    yield from ("lbu v0, 3(s0)", f"lui s1, {high:#x}", f"addiu s1, s1, {table - (high << 16)}")
    for shift in range(8):
        if row.size >> shift & 1:
            yield from (f"sll v1, v0, {shift}", "addu s1, s1, v1")


def _model():
    """The first run: set its model, turned by the angle in the row."""
    yield from (
        "lbu v0, 4(s0)",
        "addiu v1, zero, 1",
        "beq v0, v1, RUN",
        "nop",
        "bne v0, zero, GONE",
        "lbu a1, 0(s1)",
        "lbu a2, 1(s1)",
        "jal @80051B70",
        "addu a0, s0, zero",
        "bne v0, zero, END",
        "lhu v0, {turn}(s1)",
        "sh zero, 0x54(s0)",
        "sh zero, 0x58(s0)",
        "sh v0, 0x56(s0)",
        "sw zero, 0x40(s0)",
        "sb zero, 0x2b(s0)",
        "addiu v0, zero, 1",
        "sb v0, 0(s0)",
        "sb v0, 4(s0)",
    )


def _door_code(address, sounds=0):
    from game.levels import new_levels

    inside = (
        (
            "lbu v1, 21(s1)",
            f"sb v1, {game_build.reach(new_levels.INSIDE)}(t1)",
            # A forced page can use the current area's program. Invalidate
            # the cached area id so the disc loader reads the new page.
            "sb v1, 511(t2)",
        )
        if new_levels.available()
        else ()
    )

    def near(at, reach, below):  # Tomba's coordinate within `reach` of the door's, else AWAY
        return (
            f"lh v1, {at}(s0)",
            "nop",
            "subu v0, v0, v1",
            f"addiu v0, v0, {reach}",
            f"sltiu v0, v0, {reach + below}",
            "beq v0, zero, AWAY",
        )

    return _assemble(
        address,
        ROW,
        ROWS,
        (
            *_FRAME,
            *_row_of(address, ROW, ROWS),
            *(line.format(turn=8) for line in _model()),
            "lw a0, 0xc0(s0)",
            "lhu v0, 4(s1)",
            "lhu v1, 6(s1)",
            "sh v0, 0(a0)",
            "lbu v0, 3(s1)",
            "sh v1, 4(a0)",
            f"andi v0, v0, {LIFT}",
            "subu v0, zero, v0",
            "sh v0, 2(a0)",
            "sh zero, 0x50(s0)",
            "lui v1, 0x140",
            "ori v1, v1, 0xa0",
            "sw v1, 0x80(s0)",
            "addiu v1, zero, 0xed",
            "sh v1, 0x84(s0)",
            "sh v1, 0x86(s0)",
            "RUN:",
            "jal @8007778C",
            "addu a0, s0, zero",
            *(line.format("t0") for line in _TOMBA),
            "lui t1, 0x800c",
            "lbu v0, 0x2b(s0)",
            "lui t2, 0x1f80",
            "beq v0, zero, NOBODY",
            "addiu v1, zero, 0x45",
            "sb v1, at@800BF840(t1)",  # uses the hint "to look inside" instead of "to read signs"
            "NOBODY:",
            "lbu a3, 5(s0)",
            "lhu a0, 0x50(s0)",
            "beq a3, zero, FRESH",
            "addiu v1, zero, 1",
            "beq a3, v1, IDLE",
            "addiu v1, zero, 2",
            "beq a3, v1, FEELING",
            "addiu v1, zero, 3",
            "beq a3, v1, OPENING",
            "addiu v1, zero, 5",
            "beq a3, v1, ARRIVED",
            "addiu v1, zero, 6",
            "bne a3, v1, POSE",
            "addiu a0, a0, -0x40",
            "sh a0, 0x50(s0)",
            "bne a0, zero, POSE",
            "addiu a0, zero, 0x18",  # closing
            "beq zero, zero, SOUND",
            "addiu v0, zero, 1",
            # A Tomba who starts in the doorway has just come through it.
            "FRESH:",
            "lh v0, 0x2e(t0)",
            *near(0x2E, 240, 240),
            "lh v0, 0x36(t0)",
            *near(0x36, 240, 240),
            "lh v0, 0x32(t0)",
            *near(0x32, 400, 200),
            "addiu v0, zero, 0x400",
            "sh v0, 0x50(s0)",
            "addiu v0, zero, 15",
            "sh v0, 0x40(s0)",
            "beq zero, zero, STATE",
            "addiu v0, zero, 5",
            "AWAY:",
            "beq zero, zero, STATE",
            "addiu v0, zero, 1",
            "ARRIVED:",
            "lhu v0, 0x40(s0)",
            "nop",
            "addiu v0, v0, -1",
            "sh v0, 0x40(s0)",
            "bne v0, zero, POSE",
            "nop",
            "beq zero, zero, STATE",
            "addiu v0, zero, 6",
            "IDLE:",
            "lbu v0, 0x2b(s0)",
            "addiu v1, zero, 3",
            "bne v0, v1, POSE",
            "lbu a0, 2(s1)",
            "lbu v0, tomba@174(t0)",
            "beq a0, zero, OPEN",
            "and v0, v0, a0",
            "beq v0, zero, REFUSE",
            "andi v0, a0, 3",
            "beq v0, zero, OPEN",
            "addiu v0, v0, 0x37",  # his laugh is action 0x38, his cry 0x39
            "sb v0, 5(t0)",
            "addiu v0, zero, 2",
            "sb v0, 6(t0)",
            "addiu v0, zero, 45",
            "sh v0, 0x40(s0)",
            "beq zero, zero, STATE",
            "addiu v0, zero, 2",
            "REFUSE:",
            "addiu v0, zero, 0x2404",
            "sh v0, 4(t0)",
            "sb zero, 6(t0)",
            "sb zero, 0x61(t0)",  # he shakes his head
            "sb zero, at@800BF809(t1)",
            "sb zero, 0x137(t2)",
            "addiu a0, zero, 0x51",
            "jal @8004ED94",
            "addiu a1, zero, 0x41",
            "lbu v0, 5(s0)",
            "beq zero, zero, SOUND",
            "addiu a0, zero, 0x19",
            "FEELING:",
            "lhu v0, 0x40(s0)",
            "nop",
            "addiu v0, v0, -1",
            "sh v0, 0x40(s0)",
            "bne v0, zero, POSE",
            "lbu a0, 2(s1)",
            "addiu a1, zero, 0x41",
            "jal @8004ED94",
            "addiu a0, a0, 0x4e",
            *(("lbu a0, 2(s1)", f"jal {sounds:#x}", "addiu a0, a0, 0x7f") if sounds else ()),
            "lui t2, 0x1f80",
            "OPEN:",
            "addiu v0, zero, 2",
            "sb v0, 0x137(t2)",
            "addiu v0, zero, 3",
            "beq zero, zero, SOUND",
            "addiu a0, zero, 0x17",
            "OPENING:",
            "addiu a0, a0, 0x40",
            "sh a0, 0x50(s0)",
            "slti v0, a0, 0x400",
            "bne v0, zero, POSE",
            "lhu v0, 10(s1)",
            "lhu v1, 12(s1)",
            "lhu a1, 14(s1)",
            "lbu a2, 16(s1)",
            "sh v0, at@800BF890+2(t1)",
            "sh v1, at@800BF894+2(t1)",
            "sh a1, at@800BF898+2(t1)",
            "sb a2, at@800BFE38(t1)",
            "addiu v0, zero, 1",
            "sb v0, 0x134(t2)",
            "sb v0, at@800BF839(t1)",
            "addiu v0, zero, 2",
            "sb v0, at@800BF80F(t1)",
            "lbu a0, at@800BF870(t1)",
            "lbu v0, 3(s1)",
            "lbu a1, at@800BF871(t1)",
            f"andi v0, v0, {FAR}",
            "beq v0, zero, GO",
            "nop",
            *inside[:1],
            "lbu a0, 20(s1)",
            "lbu a1, 19(s1)",
            *inside[1:],
            "GO:",
            "sb a1, at@800BF83A(t1)",
            "sb a0, at@800BF83A+1(t1)",
            "beq zero, zero, STATE",
            "addiu v0, zero, 4",
            *_GONE,
            "SOUND:",
            "sb v0, 5(s0)",
            "addu a1, zero, zero",
            "jal @80074590",
            "addu a2, zero, zero",
            "beq zero, zero, POSE",
            "nop",
            "STATE:",
            "sb v0, 5(s0)",
            "POSE:",
            "lw a0, 0xc0(s0)",
            "lbu v0, 3(s1)",
            "lhu v1, 0x50(s0)",
            f"andi v0, v0, {BACKWARDS}",
            "beq v0, zero, TURNED",
            "sb zero, 0x2b(s0)",
            "subu v1, zero, v1",
            "TURNED:",
            "sh v1, 10(a0)",
            "jal @800517F8",
            "addu a0, s0, zero",
            *_END,
            "jr ra",
            "addiu sp, sp, 0x20",
        ),
    )


def _tunnel_code(address, sounds=0):
    # t0 = how far along the tunnel Tomba is, t3 = how far beside its axis
    where = (
        "lh v0, 0x2e(s2)",
        "lh v1, 0x2e(s0)",
        "lh a1, 6(s1)",
        "subu a2, v0, v1",
        "mult a2, a1",
        "lh v0, 0x36(s2)",
        "lh v1, 0x36(s0)",
        "mflo t0",
        "lh a0, 8(s1)",
        "subu a3, v0, v1",
        "mult a3, a0",
        "lui t2, 0x1f80",
        "mflo v0",
        "addu t0, t0, v0",
        "sra t0, t0, 12",
        "mult a2, a0",
        "lh t5, 0x32(s2)",
        "mflo t3",
        "lh v1, 0x32(s0)",
        "nop",
        "mult a3, a1",
        "subu t5, t5, v1",
        "mflo v0",
        "subu t3, t3, v0",
        "sra t3, t3, 12",
    )
    return _assemble(
        address,
        TUNNEL_ROW,
        TUNNEL_ROWS,
        (
            *_FRAME,
            "sw s2, 0x1c(sp)",
            *(line.format("s2") for line in _TOMBA),
            *_row_of(address, TUNNEL_ROW, TUNNEL_ROWS),
            *(line.format(turn=4) for line in _model()),
            "RUN:",
            "jal @8007778C",
            "addu a0, s0, zero",
            *where,
            "lbu a3, 5(s0)",
            "bgtz t0, AHEAD",
            "addu t4, t0, zero",
            "subu t4, zero, t0",
            "AHEAD:",
            "beq a3, zero, IDLE",
            "addiu v1, zero, 3",
            "beq a3, v1, UNDRESS",
            "addiu v1, zero, 4",
            "bne a3, v1, WALK",
            "lhu v0, 0x40(s0)",
            "nop",
            "addiu v0, v0, -1",
            "sh v0, 0x40(s0)",
            "bne v0, zero, POSE",
            "addu v0, zero, zero",
            "beq zero, zero, STATE",
            "sb zero, 0x137(t2)",
            # In: at a mouth, on the ground, coming closer, and not in anything else's hands.
            "IDLE:",
            "lh v1, 0x42(s0)",
            "sh t4, 0x42(s0)",
            "slt v0, t4, v1",
            "beq v0, zero, POSE",
            "slti v0, t4, 0x168",
            "beq v0, zero, POSE",
            "addiu v0, t3, 0xc0",
            "sltiu v0, v0, 0x180",
            "beq v0, zero, POSE",
            "addiu v0, t5, 0x118",
            "sltiu v0, v0, 0x140",
            "beq v0, zero, POSE",
            "lbu v0, 0x137(t2)",
            "lbu v1, 0x29(s2)",
            "bne v0, zero, POSE",
            "addiu v0, zero, 2",
            "beq v1, zero, POSE",
            "slt v1, zero, t0",
            "sb v0, 0x137(t2)",
            "sb v1, 0x46(s0)",
            "jal @80053D90",
            "addu a0, s2, zero",
            "addiu v0, zero, 0x2104",
            "sh v0, 4(s2)",
            "sh zero, 6(s2)",
            "sb zero, tomba@146(s2)",
            "addu a0, s2, zero",
            "addiu a1, zero, 4",
            "jal @80054D14",
            "addiu a2, zero, 3",
            *(
                ("lbu a0, 0x46(s0)", "addiu v0, zero, 0x83", f"jal {sounds:#x}", "subu a0, v0, a0")
                if sounds
                else ()
            ),
            "beq zero, zero, STATE",
            "addiu v0, zero, 1",
            "WALK:",
            "lbu t6, 0x46(s0)",
            "lh a1, 10(s1)",
            "beq t6, zero, STEP",
            "lh a0, 12(s1)",
            "subu a1, zero, a1",
            "subu a0, zero, a0",
            "subu t0, zero, t0",
            "STEP:",
            "lhu v0, 0x2e(s2)",
            "lhu v1, 0x36(s2)",
            "addu v0, v0, a1",
            "addu v1, v1, a0",
            "sh v0, 0x2e(s2)",
            "sh v1, 0x36(s2)",
            "addiu v0, zero, 1",
            "bne a3, v0, OUT",
            "addu a0, s2, zero",
            "bltz t0, POSE",  # not in the middle yet
            "lbu v0, tomba@174(s2)",
            "beq t6, zero, SHRINK",
            "andi v0, v0, 4",
            "beq v0, zero, STATE",
            "addiu v0, zero, 2",
            "jal @80058304",
            "addiu a1, zero, 7",
            "beq zero, zero, STATE",
            "addiu v0, zero, 2",
            "SHRINK:",
            "bne v0, zero, STATE",
            "addiu v0, zero, 2",
            "jal @80058304",
            "addiu a1, zero, 6",
            "sb zero, 6(s0)",
            "beq zero, zero, STATE",
            "addiu v0, zero, 3",
            "OUT:",
            "slti v0, t0, 0x1a0",
            "bne v0, zero, POSE",
            "addiu a1, zero, 2",
            "jal @80054D14",
            "addiu a2, zero, 6",
            "addiu v0, zero, 20",
            "sw v0, 0x40(s0)",
            "beq zero, zero, STATE",
            "addiu v0, zero, 4",
            *_GONE,
            # What he wears has no tiny model, so it comes off, and his own is read from the disc.
            "UNDRESS:",
            "lbu v1, 6(s0)",
            "addiu v0, zero, 1",
            "beq v1, v0, QUIET",
            "addiu v0, zero, 2",
            "beq v1, v0, READ",
            "addiu v0, zero, 3",
            "beq v1, v0, DRESSED",
            "lbu v0, 0x6e(s2)",
            "nop",
            "beq v0, zero, BARE",
            "nop",
            "jal @8004BEC4",
            "nop",
            "BARE:",
            "lui v1, hi@800BFE55",
            "lhu v0, tomba@17E(s2)",
            "sb zero, lo@800BFE55(v1)",
            "andi v0, v0, 0x2210",
            "bne v0, zero, STATE",
            "addiu v0, zero, 2",
            "lui t1, 0x800c",
            "addiu v0, zero, 1",
            "jal @8001CF2C",
            "sb v0, at@800BF841(t1)",
            "lui t1, 0x800c",
            "sb zero, 1(s2)",
            "sb zero, 0x6f(s2)",
            "addu a0, s2, zero",
            "jal @80067EF4",
            "sb zero, at@800BF88F(t1)",
            "beq zero, zero, NEXT",
            "nop",
            "QUIET:",
            "lui v0, hi@801FE0E0",
            "lhu v0, lo@801FE0E0(v0)",
            "nop",
            "beq v0, zero, NEXT",
            "nop",
            "jal @8001CF2C",
            "nop",
            "beq zero, zero, POSE",
            "nop",
            "READ:",
            "lhu v0, tomba@17E(s2)",
            "lui v1, hi@800FB170",
            "addiu v1, v1, lo@800FB170",
            "andi v0, v0, 15",
            "sll v0, v0, 3",
            "addu v1, v1, v0",
            "lw v0, 0(v1)",
            "lw a2, 4(v1)",
            "lui a0, hi@800ED014",
            "lw a0, lo@800ED014(a0)",
            "srl a1, v0, 11",
            "jal @80044CD4",
            "subu a2, a2, v0",
            "beq v0, zero, POSE",
            "nop",
            "NEXT:",
            "lbu v0, 6(s0)",
            "nop",
            "addiu v0, v0, 1",
            "beq zero, zero, POSE",
            "sb v0, 6(s0)",
            "DRESSED:",
            "lbu v0, 0x19b(t2)",
            "lui t1, 0x800c",
            "beq v0, zero, POSE",
            "nop",
            "jal @80074F24",
            "lbu a0, at@800BF870(t1)",
            "jal @80057FD4",
            "addu a0, s2, zero",
            "lui t1, 0x800c",
            "addiu v0, zero, 1",
            "sb v0, 1(s2)",
            "sb zero, at@800BF841(t1)",
            "addiu v0, zero, 2",
            "STATE:",
            "sb v0, 5(s0)",
            "POSE:",
            "sb zero, 0x2b(s0)",
            "jal @800517F8",
            "addu a0, s0, zero",
            *_END,
            "lw s2, 0x1c(sp)",
            "jr ra",
            "addiu sp, sp, 0x20",
        ),
    )


def _block(overlay, handler, mark=MARK):
    at = handler - new_npc.BASE
    if at < new_npc.BLOCKS_AT or at + SPAN > min(len(overlay), new_npc.REGION_END):
        return None
    return at if overlay[at + MARK_AT : at + MARK_AT + len(mark)] == mark else None


def span(overlay, handler):
    """Bytes of the NPC region this handler fills, or 0 if it is neither a door nor a tunnel."""
    return (
        SPAN
        if _block(overlay, handler) is not None or _block(overlay, handler, TUNNEL_MARK) is not None
        else 0
    )


def _row_at(overlay, handler, slot):
    at = _block(overlay, handler)
    return None if at is None or not 0 <= slot < ROWS else at + MARK_AT - (ROWS - slot) * ROW.size


def _tunnel_at(overlay, handler, slot):
    at = _block(overlay, handler, TUNNEL_MARK)
    return (
        None
        if at is None or not 0 <= slot < TUNNEL_ROWS
        else at + MARK_AT - (TUNNEL_ROWS - slot) * TUNNEL_ROW.size
    )


def _degrees(turn):
    return round(turn * 360 / TURN, 1)


def _units(turn):
    return (round(turn * TURN / 360) + TURN // 2) % TURN - TURN // 2


def read(overlay, handler, slot):
    """The Door a record with this handler and slot is, or None."""
    at = _row_at(overlay, handler, slot)
    if at is None or not overlay[at + 3] & USED:
        return None
    file, group, condition, flags, x, z, turn = ROW.unpack_from(overlay, at)[:7]
    return Door(file, group, condition, (x, z), _degrees(turn), bool(flags & BACKWARDS), flags & LIFT)


def tunnel(overlay, handler, slot):
    """The Tunnel a record with this handler and slot is, or None."""
    at = _tunnel_at(overlay, handler, slot)
    if at is None or not overlay[at + 2]:
        return None
    file, group, _used, _pad, turn = TUNNEL_ROW.unpack_from(overlay, at)[:5]
    return Tunnel(file, group, _degrees(turn))


def link(overlay, handler, slot):
    """The Link to the door this one leads to, or None."""
    at = _row_at(overlay, handler, slot)
    if at is None or not overlay[at + 3] & USED:
        return None
    flags, other, block, arrival, area, page = overlay[at + 3], *overlay[at + 17 : at + 22]
    there = new_npc.BASE + new_npc.BLOCKS_AT + block * new_npc.BLOCK
    return Link(there, other, area, arrival, page & 0x7F) if flags & FAR else Link(there, other)


def _pack(door, target, landing):
    from game.levels import new_levels

    (x, y, z), plane = landing
    x, y, z = (int(round(v)) for v in (x, y - LANDING, z))
    if not all(-32768 <= value <= 32767 for value in (x, y, z)):
        raise ValueError(_tr("The warp landing is outside the playable coordinate range."))
    if target.page >= new_levels.FORCED:
        raise ValueError(_tr("The project has too many levels for a door to lead to this one."))
    flags = USED | BACKWARDS * bool(door.backwards) | FAR * (target.area is not None) | door.lift & LIFT
    return ROW.pack(
        door.file,
        door.group,
        door.condition,
        flags,
        *(int(round(v)) for v in door.hinge),
        _units(door.turn),
        x,
        y,
        z,
        plane & 0x7F,
        target.slot,
        new_npc._block_index(target.handler),
        target.arrival,
        target.area or 0,
        new_levels.FORCED | target.page if target.area is not None else 0,
    )


def _pack_tunnel(item):
    turn = _units(item.turn)
    angle = turn * 2 * math.pi / TURN
    x, z = math.cos(angle), -math.sin(angle)
    return TUNNEL_ROW.pack(
        item.file,
        item.group,
        1,
        0,
        turn,
        round(x * 0x1000),
        round(z * 0x1000),
        round(x * STEP),
        round(z * STEP),
    )


def _reserve(overlay, count, code, mark, at_of, rows, needs):
    """(overlay with the shared code in it, [(handler, slot)] of `count` free rows)."""
    if not all(needs):
        raise ValueError(_tr("Doors are not supported in this version of the game."))
    out = bytearray(renew(new_npc._editable_overlay(overlay)))  # a block from an older version may not support lifts
    spots = []
    taken = lambda handler, slot: out[at_of(out, handler, slot) + (3 if mark == MARK else 2)]
    for block in range(new_npc.MAX_NPCS - 1):
        handler = new_npc.BASE + new_npc.BLOCKS_AT + block * new_npc.BLOCK
        if _block(out, handler, mark) is not None:
            spots += [(handler, n) for n in range(rows) if not taken(handler, n)]
    if len(spots) < count:
        used = new_npc.used_blocks(out)
        free = next((n for n in range(new_npc.MAX_NPCS - 1) if n not in used and n + 1 not in used), None)
        if free is None:
            raise ValueError(
                _tr(
                    "There is no space for more doors in this area. Its signposts, new NPCs, "
                    "warp posts and props share it."
                )
            )
        at = new_npc.BLOCKS_AT + free * new_npc.BLOCK
        handler = new_npc.BASE + at
        body = code(handler, warp_sounds.address() if warp_sounds.install(out) else 0)
        out[at : at + SPAN] = body + bytes(SPAN - len(body))
        out[at + MARK_AT : at + MARK_AT + len(mark)] = mark
        spots += [(handler, n) for n in range(rows)]
    return out, spots[:count]


def renew(overlay):
    """The overlay with the current code of its doors and tunnels."""
    out = bytearray(overlay)
    blocks = [
        (new_npc.BASE + new_npc.BLOCKS_AT + n * new_npc.BLOCK, kind)
        for n in range(new_npc.MAX_NPCS - 1)
        for kind in ((MARK, _door_code, ROW, ROWS), (TUNNEL_MARK, _tunnel_code, TUNNEL_ROW, TUNNEL_ROWS))
    ]
    for handler, (mark, code, row, rows) in blocks:
        at = _block(out, handler, mark)
        if at is not None:
            size = MARK_AT - row.size * rows
            out[at : at + size] = code(
                handler, warp_sounds.address() if warp_sounds.install(out) else 0
            ).ljust(size, b"\0")
    return bytes(out)


def reserve(overlay, count=1):
    return _reserve(overlay, count, _door_code, MARK, _row_at, ROWS, NEEDS)


def place(overlay, exe, table, spot, position, door, target, landing):
    """(overlay, MAIN.EXE) with `door` at `position`, in the row `spot` that reserve() gave. `table` is the
    overlay offset of the object table it joins; `landing` is (position, plane) of the door it leads to."""
    out = bytearray(overlay)
    at = _row_at(out, *spot)
    out[at : at + ROW.size] = _pack(door, target, landing)
    return object_copy.copy_placement(
        bytes(out), exe, table, position, slot=spot[1], handler=spot[0], record=RECORD
    )


def _table_number(overlay, exe, offset):
    """Which of MAIN.EXE's object tables the record or table at `offset` is in."""
    for number, (address, _write) in enumerate(object_copy._references(exe)):
        start = address - placement.OVERLAY_BASE
        if start == offset or any(
            row.offset == offset for row in object_copy._rows(overlay, start) if start >= 0
        ):
            return number
    raise ValueError(_tr("The game's pointer to this object's table was not found."))


def add_pair(overlay, exe, tables, doors, spots):
    """(overlay, MAIN.EXE, [(handler, slot)] * 2) with two doors leading to each other. `spots` are
    (position, landing) with landing the (position, plane) in front of that door; `tables` the overlay offsets of the object tables they join, or of records in them.
    """
    numbers = [_table_number(overlay, exe, table) for table in tables]
    out, rows = reserve(overlay, 2)
    for n in (0, 1):  # the first one can move a table
        table = object_copy._references(exe)[numbers[n]][0] - placement.OVERLAY_BASE
        out, exe = place(out, exe, table, rows[n], spots[n][0], doors[n], Link(*rows[1 - n]), spots[1 - n][1])
    return bytes(out), exe, rows


def add_tunnel(overlay, exe, table, position, item):
    """(overlay, MAIN.EXE, handler, slot) with a new tunnel at `position`."""
    out, ((handler, slot),) = _reserve(
        overlay, 1, _tunnel_code, TUNNEL_MARK, _tunnel_at, TUNNEL_ROWS, TUNNEL_NEEDS
    )
    at = _tunnel_at(out, handler, slot)
    out[at : at + TUNNEL_ROW.size] = _pack_tunnel(item)
    out, exe = object_copy.copy_placement(
        bytes(out), exe, table, position, slot=slot, handler=handler, record=RECORD
    )
    return out, exe, handler, slot


def aim(overlay, handler, slot, here, landing, door=None):
    """The overlay with that door leading to `here`, where Tomba lands at `landing`; and showing `door`."""
    old = read(overlay, handler, slot)
    out = bytearray(overlay)
    at = _row_at(out, handler, slot)
    out[at : at + ROW.size] = _pack(door or old, here, landing)
    return bytes(out)


def clear(out, handler, slot):
    """Empty that row of the bytearray `out`."""
    for find, size in ((_row_at, ROW.size), (_tunnel_at, TUNNEL_ROW.size)):
        at = find(out, handler, slot)
        if at is not None:
            out[at : at + size] = bytes(size)


def refresh(overlay, instances, landing_of):
    """The overlay with every door and tunnel as it is on screen, each door aimed at where its other one
    stands. `landing_of(instance)` is the (position, plane) in front of a door."""
    placed = {
        (i.placement.handler, i.placement.slot): i
        for i in instances
        if i.placement is not None and i.follow is None
    }
    for key, instance in placed.items():
        if instance.tunnel is not None and tunnel(overlay, *key) not in (None, instance.tunnel):
            out = bytearray(overlay)
            at = _tunnel_at(out, *key)
            out[at : at + TUNNEL_ROW.size] = _pack_tunnel(instance.tunnel)
            overlay = bytes(out)
        target = link(overlay, *key) if instance.door is not None else None
        if target is None:
            continue
        other = placed.get(target[:2]) if target.area is None else None
        if other is not None:
            landing = landing_of(other)
        else:
            row = ROW.unpack_from(overlay, _row_at(overlay, *key))
            landing = (row[7], row[8] + LANDING, row[9]), row[10]
        overlay = aim(overlay, *key, target, landing, instance.door)
    return overlay


def renumber(overlay, gone):
    """As warp_posts.renumber, for the doors."""
    out = bytearray(overlay)
    for block in new_npc.used_blocks(overlay):
        for slot in range(ROWS):
            handler = new_npc.BASE + new_npc.BLOCKS_AT + block * new_npc.BLOCK
            target = link(overlay, handler, slot)
            if target is None or target.area is None or target.page < gone:
                continue
            at = _row_at(out, handler, slot)
            out[at + 21] -= target.page if target.page == gone else 1
    return bytes(out)
