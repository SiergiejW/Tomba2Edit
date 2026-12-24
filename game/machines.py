"""Swings, barrels, chains, water plants, blocks: things Tomba grabs, rides or breaks, standing where they are put.

They run on the program of the level they come from - so does Tomba's grip on them - and can stand there
and in levels made from it. The game's own ones are bound to their place: one is awake only while Tomba
is in its part of the level, another reads its height or its path from a list. A new one's record leads
to a row in the area's NPC region, whose code calls the original routine with that put right. What a new
water plant does is kept out of the event that counts them, and a new block gives what its own row says.
"""
from collections import namedtuple
import struct

from game import game_build, new_npc, object_copy, placement
from gui.i18n import N_, tr as _tr

PLACE = 0x800E7EAA                          # which part of the level Tomba is in
RESOLVE, POSE = 0x8004766C, 0x800517F8
BARRELS, SWING, PLATFORM, ROPE, BOARD = 0x8012EB54, 0x80133C14, 0x80136158, 0x80131D08, 0x80133D6C
BARREL_KINDS, SWING_HEIGHTS = 0x8014A334, 0x8014A6E4
SEESAW_PLANT, ITS_PLANT = 0x8014A34C, 0x282 # the word that gives a seesaw its water plant, at that plant's own place
CHAIN, LIFT = 0x8012A454, 0x8011D520
PLANT, PLANT_SPOTS, SURFACE = 0x8013259C, 0x8014A6B4, 0x80048750
PLANT_RANCH, PLANT_SUMMIT, PLANT_FOREST, PLANT_TEMPLE = 0x8011CF80, 0x80127340, 0x8011DF04, 0x8011C754
STONE, ICE, HELD, BUNDLE = 0x8012B824, 0x8012ABFC, 0x8013466C, 0x8012D67C
GIVES = 0x8013C528                          # what a broken stone block gives: the seventh of the area's hidden things
LOOK = 0x8004A828                           # dresses an actor as the pickup its slot names
PURIFIED, TIME, PLANTS, PLANTS_BROKEN, OTHER_BITS = 0x800BFE56, 0x800BF873, 0x800BF9CC, 0x800BFA31, 0x800BFD34
_BUILD = game_build.Addresses(globals(), main=(
    "PLACE", "RESOLVE", "POSE", "SURFACE", "LOOK", "PURIFIED", "TIME", "PLANTS", "PLANTS_BROKEN", "OTHER_BITS"), overlay={
    **dict.fromkeys(("PLANT_SUMMIT", "STONE", "ICE", "HELD", "BUNDLE", "GIVES"), "A05"),
    "PLANT": "A00", "PLANT_SPOTS": "A00", "PLANT_RANCH": "A04", "PLANT_FOREST": "A06", "PLANT_TEMPLE": "A08",
    **dict.fromkeys(("BARRELS", "SWING", "PLATFORM", "ROPE", "BOARD", "BARREL_KINDS", "SWING_HEIGHTS", "SEESAW_PLANT"), "A00"), "CHAIN": "A01", "LIFT": "A06"})

MARK = b"T2MACHN"                           # and which FAMILY the block is of
MARK_AT = new_npc.BLOCK - 8
STUB = 12
# the original routine; the place it is told, its slot, path, flags; how much higher it stands than the
# original of that slot; which machine; how far it climbs, in STEPs
ROW = struct.Struct("<IBBBBhBB")
SIZE = STUB + ROW.size
USED, FIXED, FORGETS, CLIMBS, BARE = 1, 2, 4, 8, 16
STEP, REACH = 16, 1200
# rows of plants, blocks and bundles: the original routine; the pickup it gives as the game writes one (behaviour,
# reward, save bit); its slot, which of the area's hidden things (a plant: its path);
# which machine; flags
GIFT_ROW = struct.Struct("<IBBhBBBB")
HOLDS, DOUSED, FAR, GREEN = 2, 4, 8, 0x20   # GREEN is the summit's bit in PURIFIED
WHOLE = 0x40                                # an ice block stands on any ground, not on snow and ice alone
# the slot a plant of the first level goes on with: tied to no pump, breaks no quest's plant, drops nothing
LONE = 0x56
POPS = 12                                   # the behaviour of what comes out of a block

# where: how far behind the path and above the floor a new one goes; config: the kind of barrel, whose slot
# is any that no code names; head: type, alloc, kind of its record
Machine = namedtuple("Machine", "key label area routine head place flags slot config aside up")
ALL = (
    Machine("swing", N_("Swing"), 0, "SWING", (1, 4, 4), 0x22, FIXED, 0, None, 0, 450),
    Machine("barrel", N_("Wooden barrel"), 0, "BARRELS", (3, 4, 0), 0x0E, FORGETS, None, 7, 640, 350),
    Machine("barrel_swing", N_("Tipping wooden barrel"), 0, "BARRELS", (3, 4, 0), 0x0E, FORGETS, None, 3, 650, 0),
    Machine("seesaw", N_("Seesaw"), 0, "BARRELS", (3, 4, 0), 2, FORGETS | BARE, None, 1, 735, -380),
    Machine("rope", N_("Rope"), 0, "ROPE", (2, 4, 1), 0, 0, 0, None, 0, 0),
    Machine("board", N_("Springboard"), 0, "BOARD", (2, 4, 5), 0, 0, 0, None, 0, 300),
    Machine("platform", N_("Swinging platform"), 0, "PLATFORM", (1, 4, 8), 0x1E, 0, 0, None, 0, 300),
    Machine("chain", N_("Hanging chain"), 1, "CHAIN", (1, 4, 23), 0, 0, 10, None, 0, 300),
    Machine("lift", N_("Climbing swing"), 6, "LIFT", (1, 4, 2), 0, CLIMBS, 1, None, 0, 450),
    Machine("plant", N_("Water plant"), 0, "PLANT", (1, 4, 3), 0, FIXED, 5, None, 0, 0),
    Machine("small_plant", N_("Small water plant"), 0, "PLANT", (1, 4, 3), 0, FIXED, 1, None, 0, 0),
    Machine("plant", N_("Water plant"), 4, "PLANT_RANCH", (1, 4, 3), 0, 0, 6, None, 0, 0),
    Machine("plant", N_("Water plant"), 5, "PLANT_SUMMIT", (1, 4, 3), 0, GREEN, 7, None, 0, 0),
    Machine("plant", N_("Water plant"), 6, "PLANT_FOREST", (1, 4, 3), 0, 0, 8, None, 0, 0),
    Machine("plant", N_("Water plant"), 8, "PLANT_TEMPLE", (1, 4, 3), 0, 0, 9, None, 0, 0),
    Machine("stone", N_("Stone block"), 5, "STONE", (1, 4, 0x30), 0, 0, 0, None, 0, 160),
    Machine("ice", N_("Ice block"), 5, "ICE", (1, 4, 0x2F), 0, HOLDS, 0, None, 0, 160),
    Machine("bundle", N_("Hanging bundle"), 5, "BUNDLE", (0, 4, 65), 0, FAR, 2, None, 0, 450),
)

KEYS = tuple(dict.fromkeys(m.key for m in ALL if m.key != "small_plant"))       # as the palette has them

# How a block of rows is built: the letter behind MARK, where its rows start, where a row keeps its flags.
Family = namedtuple("Family", "letter rows flags row")
MOVES, GROWS, SUMMIT = Family(b"\0", 0x180, 7, ROW), Family(b"P", 0x100, 11, GIFT_ROW), Family(b"S", 0x180, 11, GIFT_ROW)


def family(machine):
    return SUMMIT if machine.area == 5 else GROWS if machine.routine.startswith("PLANT") else MOVES


def of_area(area):
    """The machines level program `area` has, in the open build."""
    return [m for m in ALL if m.area == area and globals()[m.routine] and all((PLACE, RESOLVE, POSE))]


def _assemble(lines, address):
    from psx import mips
    labels, count, out = {}, 0, []
    for line in lines:
        if line.endswith(":"):
            labels[line[:-1]] = address + 4 * count
        else:
            count += 1
    for line in lines:
        if line.endswith(":"):
            continue
        head, _, target = line.rpartition(" ")
        if target in labels:
            line = f"{head} {labels[target]:#x}"
        out.append(mips.assemble(game_build.localize(line), address + 4 * len(out)))
    return struct.pack(f"<{count}I", *out)


def _moves():
    high, low = _halves(SEESAW_PLANT)
    return [
        "addiu sp, sp, -0x30", "sw ra, 0x10(sp)", "sw s0, 0x14(sp)", "sw s1, 0x18(sp)", "sw s2, 0x1c(sp)",
        "addu s0, a0, zero", "addu s1, t0, zero", "lui t1, hi@800E7EAA", "lbu s2, lo@800E7EAA(t1)",
        "lbu v0, 4(s1)", "lbu v1, 4(s0)", "lui t2, 0x1f80", "sw v1, 0x20(sp)",
        "lbu t3, 0x207(t2)", "beq v0, zero, HERE", "sw t3, 0x2c(sp)", "sb v0, lo@800E7EAA(t1)", "sb v0, 0x207(t2)",
        "HERE:", "bne v1, zero, CALL", "lbu v0, 5(s1)", "nop", "sb v0, 3(s0)",
        "CALL:", "lw v0, 0x2c(s0)", "lw v1, 0x34(s0)", "sw v0, 0x24(sp)", "sw v1, 0x28(sp)", "lhu v0, 0x32(s0)", "lhu v1, 8(s1)", "lw t0, 0(s1)", "subu v0, v0, v1", "sh v0, 0x32(s0)",
        "lbu v0, 7(s1)", f"lui t1, {high:#x}", f"andi v0, v0, {BARE}", "beq v0, zero, GO", "addiu v0, zero, -1", f"sh v0, {low}(t1)",
        "GO:", "jalr ra, t0", "addu a0, s0, zero",
        "lbu t4, 7(s1)", f"lui t1, {high:#x}", f"andi v0, t4, {BARE}", "beq v0, zero, BACK", f"addiu v0, zero, {ITS_PLANT:#x}", f"sh v0, {low}(t1)",
        "BACK:", "lw v0, 0x2c(sp)", "lui t1, hi@800E7EAA", "lui t2, 0x1f80", "sb s2, lo@800E7EAA(t1)", "sb v0, 0x207(t2)", "lw v1, 0x20(sp)", "lhu v0, 0x32(s0)", "sltiu v1, v1, 2",
        "beq v1, zero, END", "lhu v1, 8(s1)", "nop", "addu v0, v0, v1", "sh v0, 0x32(s0)",
        "lbu v1, 4(s0)", "addiu v0, zero, 1", "bne v1, v0, END",
        f"andi v1, t4, {FORGETS}", "beq v1, zero, KEEPS", f"andi v1, t4, {FIXED}",
        "lhu v0, 0x62(s0)", "nop", "ori v0, v0, 0xff00", "sh v0, 0x62(s0)",
        "KEEPS:", "lw v0, 0x20(sp)", f"andi t3, t4, {CLIMBS}", "beq t3, zero, STAYS", "lbu t3, 11(s1)", "bne v0, zero, STAYS",
        "lhu t0, 0x32(s0)", "sll t3, t3, 4", "subu v0, t0, t3", "sh v0, 0x60(s0)",
        "STAYS:", "beq v1, zero, END", "lbu v0, 6(s1)", "lw v1, 0x20(sp)", "sb v0, 0x2a(s0)",
        "bne v1, zero, PLACED", "lw v0, 0x24(sp)", "lw v1, 0x28(sp)", "sw v0, 0x2c(s0)", "sw v1, 0x34(s0)", "PLACED:",
        "jal @8004766C", "addu a0, s0, zero", "jal @800517F8", "addu a0, s0, zero",
        "END:", "lw ra, 0x10(sp)", "lw s0, 0x14(sp)", "lw s1, 0x18(sp)", "lw s2, 0x1c(sp)", "jr ra", "addiu sp, sp, 0x30"]


def _grows():
    far = {name: globals()[name] - PURIFIED for name in ("PLANTS", "PLANTS_BROKEN")}
    return [
        "addiu sp, sp, -0x38", "sw ra, 0x10(sp)", "sw s0, 0x14(sp)", "sw s1, 0x18(sp)", "sw s2, 0x1c(sp)",
        "addu s0, a0, zero", "addu s1, t0, zero", "lui s2, hi@800BFE56", "addiu s2, s2, lo@800BFE56",
        f"lhu v0, {far['PLANTS']}(s2)", f"lbu v1, {far['PLANTS_BROKEN']}(s2)", "sw v0, 0x20(sp)", "sw v1, 0x24(sp)",
        "lbu v1, 4(s0)", f"sh zero, {far['PLANTS']}(s2)", "bne v1, zero, CALL", "sw v1, 0x34(sp)",
        "lbu v0, 8(s1)", "lw v1, 0x2c(s0)", "sb v0, 3(s0)", "lw v0, 0x30(s0)", "sw v1, 0x28(sp)", "lw v1, 0x34(s0)",
        "sw v0, 0x2c(sp)", "sw v1, 0x30(sp)",
        "CALL:", "lw t0, 0(s1)", "nop", "jalr ra, t0", "addu a0, s0, zero",
        "lw v0, 0x20(sp)", "lw v1, 0x24(sp)", f"sh v0, {far['PLANTS']}(s2)", f"sb v1, {far['PLANTS_BROKEN']}(s2)",
        "lbu v0, 11(s1)", "lw v1, 0x34(sp)", f"andi v0, v0, {FIXED}", "bne v1, zero, END", "lw v1, 0x28(sp)", "beq v0, zero, END",
        "lw v0, 0x2c(sp)", "sw v1, 0x2c(s0)", "lw v1, 0x30(sp)", "sw v0, 0x30(s0)", "sw v1, 0x34(s0)",
        f"addiu v0, zero, {LONE}", "sb v0, 3(s0)", "jal @80048750", "addu a0, s0, zero",
        "lbu v1, 9(s1)", "lui t3, 0x1f80", "beq v0, zero, END", "sb v1, 0x2a(s0)", "lhu v0, 0x1a0(t3)", "lhu v1, 0x1a2(t3)", "sh v0, 0x56(s0)", "andi v1, v1, 0xfff",
        "sh v1, 0x58(s0)",
        "END:", "lw ra, 0x10(sp)", "lw s0, 0x14(sp)", "lw s1, 0x18(sp)", "lw s2, 0x1c(sp)", "jr ra", "addiu sp, sp, 0x38"]


def _halves(address):
    high = (address + 0x8000) >> 16
    return high, address - (high << 16)


def _summit():
    (gives, give), (held, hold) = _halves(GIVES), _halves(HELD)
    far = {name: globals()[name] - PURIFIED for name in ("PLANTS", "PLANTS_BROKEN", "TIME")}
    return [
        "addiu sp, sp, -0x30", "sw ra, 0x10(sp)", "sw s0, 0x14(sp)", "sw s1, 0x18(sp)", "sw s2, 0x1c(sp)",
        "addu s0, a0, zero", "addu s1, t0, zero", "lui s2, hi@800BFE56", "addiu s2, s2, lo@800BFE56",
        f"lui t1, {gives:#x}", f"lw v0, {give}(t1)", "lw v1, 4(s1)", "sw v0, 0x20(sp)", f"sw v1, {give}(t1)",
        f"lhu v0, {far['PLANTS']}(s2)", f"lbu v1, {far['PLANTS_BROKEN']}(s2)", "sh v0, 0x24(sp)", "sb v1, 0x26(sp)",
        f"sh zero, {far['PLANTS']}(s2)",
        "lhu v0, 0(s2)", f"lbu v1, {far['TIME']}(s2)", "sh v0, 0x28(sp)", "sb v1, 0x2a(sp)", "lbu t2, 11(s1)",
        "andi v0, v0, 0xffdf", f"andi v1, t2, {GREEN}", "or v0, v0, v1", "sh v0, 0(s2)",
        "lbu v1, 4(s0)", "lbu v0, 2(s0)", "sw v1, 0x2c(sp)", "addiu t0, zero, 0x37", "beq v0, t0, INNER", "lw t0, 0(s1)",
        "bne v1, zero, CALL", "lbu v0, 8(s1)", "lbu v1, 9(s1)", "sb v0, 3(s0)", "sb v1, 0x5e(s0)",
        f"andi v0, t2, {DOUSED}", "beq v0, zero, CALL", "addiu v0, zero, 1", "beq zero, zero, CALL", f"sb v0, {far['TIME']}(s2)",
        "INNER:", f"lui t0, {held:#x}", f"addiu t0, t0, {hold}",
        "CALL:", "lui t3, 0x1f80", "lbu v1, 0x207(t3)", f"andi v0, t2, {FAR}", "beq v0, zero, GO", "sb v1, 0x2b(sp)",
        "addiu v0, zero, 9", "sb v0, 0x207(t3)",
        "GO:", "jalr ra, t0", "addu a0, s0, zero",
        f"lui t1, {gives:#x}", "lw v0, 0x20(sp)", "lhu v1, 0x24(sp)", f"sw v0, {give}(t1)", f"sh v1, {far['PLANTS']}(s2)",
        "lbu v0, 0x26(sp)", "lhu v1, 0x28(sp)", f"sb v0, {far['PLANTS_BROKEN']}(s2)", "sh v1, 0(s2)",
        "lbu v0, 0x2a(sp)", "lbu v1, 0x2b(sp)", f"sb v0, {far['TIME']}(s2)", "lui t3, 0x1f80", "sb v1, 0x207(t3)",
        "lw v1, 0x2c(sp)", "lbu v0, 2(s0)", "bne v1, zero, END", "addiu v1, zero, 0x37", "beq v0, v1, DRESS", "lw v0, 0x10(s0)",
        "lbu v1, 11(s1)", "beq v0, zero, END", f"andi v1, v1, {HOLDS}", "beq v1, zero, END", f"addiu v1, s1, {-STUB}",
        "beq zero, zero, END", "sw v1, 0x1c(v0)",
        "DRESS:", "lbu v0, 5(s1)", "nop", "sb v0, 3(s0)", "jal @8004A828", "addu a0, s0, zero", "addiu v0, zero, 0x10", "sb v0, 3(s0)",
        "END:", "lw ra, 0x10(sp)", "lw s0, 0x14(sp)", "lw s1, 0x18(sp)", "lw s2, 0x1c(sp)", "jr ra", "addiu sp, sp, 0x30"]


def _code(address, kind=MOVES):
    return _assemble({MOVES: _moves, GROWS: _grows, SUMMIT: _summit}[kind](), address)


def _rows(kind):
    return (MARK_AT - kind.rows) // SIZE


def _family_of(overlay, block):
    """The Family of the handler block at overlay offset `block`, or None."""
    mark = bytes(overlay[block + MARK_AT:block + MARK_AT + 8])
    return next((k for k in (MOVES, GROWS, SUMMIT) if mark == MARK + k.letter), None)


def _find(overlay, handler):
    """(overlay offset, Family) of the row whose stub is `handler`, or None."""
    at = handler - new_npc.BASE
    inside = at - new_npc.BLOCKS_AT
    if inside < 0 or at + SIZE > min(len(overlay), new_npc.REGION_END):
        return None
    block = new_npc.BLOCKS_AT + inside // new_npc.BLOCK * new_npc.BLOCK
    kind = _family_of(overlay, block)
    if kind is None:
        return None
    number, rest = divmod(at - block - kind.rows, SIZE)
    if rest or not 0 <= number < _rows(kind):
        return None
    return (at + STUB, kind) if overlay[at + STUB + kind.flags] & USED else None


def block_of(overlay, handler):
    """The handler block a machine's row is in, or None."""
    return None if _find(overlay, handler) is None else handler - (handler - new_npc.BASE - new_npc.BLOCKS_AT) % new_npc.BLOCK


def read(overlay, handler):
    """The Machine a record with this handler is, or None."""
    found = _find(overlay, handler)
    number = None if found is None else overlay[found[0] + 10]
    return ALL[number] if number is not None and number < len(ALL) else None


# What the person chooses about one: how far it climbs; the pickup in it, (reward, save bit) or None; whether it burns.
Choice = namedtuple("Choice", "reach gift burns", defaults=(REACH, None, True))


def choice(overlay, handler):
    """The Choice made for that machine."""
    at, kind = _find(overlay, handler)
    row = kind.row.unpack_from(overlay, at)
    if kind is MOVES:
        return Choice(row[7] * STEP if row[4] & CLIMBS else 0)
    return Choice(0, None if row[3] < 0 or not row[1] else (row[2], row[3]), not row[7] & DOUSED)


def _slot(overlay, machine):
    """The slot that makes the original routine this machine."""
    if machine.config is None:
        return machine.slot
    table = BARREL_KINDS - placement.OVERLAY_BASE
    slot = next((n for n in range(12, 256) if overlay[table + n] == machine.config), None)
    if slot is None:
        raise ValueError(_tr("This machine was not found in this version of the game."))
    return slot


def _pack(overlay, machine, height, plane, chosen):
    routine, number = globals()[machine.routine], ALL.index(machine)
    if family(machine) is MOVES:
        lift = 0
        if machine.flags & FIXED:
            lift = round(height) - struct.unpack_from("<h", overlay, SWING_HEIGHTS - placement.OVERLAY_BASE)[0]
        return ROW.pack(routine, machine.place, _slot(overlay, machine), plane & 0x7F, USED | machine.flags, lift, number,
                        max(1, min(255, round(chosen.reach / STEP))) if machine.flags & CLIMBS else 0)
    slot, which, gift = machine.slot, plane & 0x7F if machine.area != 5 else 0, (0, 0, 0)
    if machine.key in ("stone", "ice"):
        # a block with nothing in it "gave" its pickup already: the bit is one of the area's own number, 5
        gift = (POPS, *chosen.gift) if chosen.gift else (POPS, 0, (TIME - 3 - OTHER_BITS) * 8)
        if machine.key == "ice":
            slot, which = WHOLE | (0x10 if chosen.gift else 0), 6
    flags = USED | machine.flags | (0 if chosen.burns or machine.key != "bundle" else DOUSED)
    return GIFT_ROW.pack(routine, *gift, slot, which, number, flags)


def slot_of(overlay, handler):
    """The slot the record of that machine has to have."""
    at, kind = _find(overlay, handler)
    return kind.row.unpack_from(overlay, at)[2 if kind is MOVES else 4]


def add(overlay, exe, table, position, plane, machine, angle=0, chosen=Choice()):
    """(overlay, MAIN.EXE, handler) with a new `machine` at `position` over the path `plane`."""
    out, spot, kind = new_npc._editable_overlay(overlay), None, family(machine)
    used = new_npc.used_blocks(out)
    for block in used:
        at = new_npc.BLOCKS_AT + block * new_npc.BLOCK
        if _family_of(out, at) == kind:
            spot = next((s for s in range(at + kind.rows, at + kind.rows + _rows(kind) * SIZE, SIZE)
                         if not out[s + STUB + kind.flags]), None)
            if spot is not None:
                break
    if spot is None:
        free = next((n for n in range(new_npc.MAX_NPCS) if n not in used), None)
        if free is None:
            raise ValueError(_tr("This area has no room for another one. Its signposts, new NPCs, doors, warp posts and props "
                                 "share the space."))
        at = new_npc.BLOCKS_AT + free * new_npc.BLOCK
        code = _code(new_npc.BASE + at, kind)
        assert len(code) <= kind.rows, hex(len(code))
        out[at:at + new_npc.BLOCK] = code + bytes(new_npc.BLOCK - len(code))
        out[at + MARK_AT:at + MARK_AT + 8] = MARK + kind.letter
        spot = at + kind.rows
    from psx import mips
    address, block = new_npc.BASE + spot, new_npc.BASE + spot - (spot - new_npc.BLOCKS_AT) % new_npc.BLOCK
    high, low = _halves(address + STUB)
    stub = [mips.assemble(line, address + 4 * n) for n, line in enumerate(
        (f"lui t0, {high:#x}", f"j {block:#x}", f"addiu t0, t0, {low}"))]
    out[spot:spot + SIZE] = struct.pack("<3I", *stub) + _pack(out, machine, position[1], plane, chosen)
    first, alloc, group = machine.head
    record = bytearray(20)
    record[0], record[1], record[8] = first, alloc, group
    struct.pack_into("<h", record, 10, round(angle))
    out, exe = object_copy.copy_placement(bytes(out), exe, table, position, slot=slot_of(out, address), handler=address, record=bytes(record))
    return out, exe, address


def change(overlay, handler, plane, height, machine, chosen):
    """The overlay with that machine's row made again; `machine` is of the same family. The routine takes its
    slot from the row, whatever its record says."""
    out, (at, kind) = bytearray(overlay), _find(overlay, handler)
    out[at:at + kind.row.size] = _pack(overlay, machine, height, plane, chosen)
    return bytes(out)


def clear(out, handler):
    """Empty that machine's row in the bytearray `out`; the block too when it was the last."""
    found = _find(out, handler)
    if found is None:
        return
    (at, kind), block = found, block_of(out, handler) - new_npc.BASE
    out[at - STUB:at - STUB + SIZE] = bytes(SIZE)
    if not any(out[block + kind.rows:block + kind.rows + _rows(kind) * SIZE]):
        out[block:block + new_npc.BLOCK] = bytes(new_npc.BLOCK)


def refresh(overlay, instances, plane_of):
    """The overlay with every machine's row as it is on screen."""
    for instance in instances:
        record = instance.placement
        if instance.machine is not None and record is not None and read(overlay, record.handler) is not None:
            overlay = change(overlay, record.handler, plane_of(record.position), record.position[1], *instance.machine)
    return overlay


def renumber(overlay, first):
    """The overlay with its hidden pickups on save bits of their own, from `first` up; and the next free one."""
    out = bytearray(overlay)
    for handler in _all(overlay, SUMMIT):
        if choice(overlay, handler).gift:
            struct.pack_into("<h", out, _find(overlay, handler)[0] + 6, first)
            first += 1
    return bytes(out), first


def _all(overlay, wanted):
    """The handlers of every row in the blocks of that Family."""
    for block in range(new_npc.MAX_NPCS):
        at = new_npc.BLOCKS_AT + block * new_npc.BLOCK
        if at + new_npc.BLOCK <= len(overlay) and _family_of(overlay, at) == wanted:
            spots = (new_npc.BASE + s for s in range(at + wanted.rows, at + wanted.rows + _rows(wanted) * SIZE, SIZE))
            yield from (handler for handler in spots if _find(overlay, handler))


def gifts(overlay):
    """The save bits of the pickups this overlay's blocks hold."""
    return {gift[1] for handler in _all(overlay, SUMMIT) if (gift := choice(overlay, handler).gift)}
