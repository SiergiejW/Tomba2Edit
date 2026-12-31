"""Which model each placed object is drawn with, read from its code.

An object's record does not contain its model (see game/objects/placement.py), but its routine does.
Every object that draws a model goes through one of two routines in MAIN.EXE, with the object, an
SDAT id and a group number:

    lui   v0, %hi(0x800ECF58)     the area's file table, one pointer per SDAT id
    addiu v0, v0, %lo(0x800ECF58)
    sll   a1, a1, 2               a1 = the SDAT id
    addu  a1, a1, v0
    lw    v0, 0(a1)               the file
    sll   a2, a2, 2               a2 = the group number
    addu  a2, v0, a2
    lw    v1, 4(a2)               that group's offset, from the SMST's own table
    addu  v0, v0, v1
    sw    v0, 64(a0)              into the drawing record

find_attach() finds the two routines by that shape, so it works on every build. The group number
comes from one of three places:

    an immediate      the whole class draws one model
    table[slot]       a model per object: AREA_04's doors are the bytes
                      `15 16 18 65 23 17`
    table[overlay]    a class in MAIN.EXE that serves every area, such as the signposts
                      `61 10 60 0 14 12 ...`, a halfword per Axx.BIN

The slot is the object's byte at +3. The overlay number is a byte in MAIN.EXE's memory
(OVERLAY_NUMBER below), 0 for A00.BIN, 1 for A01.BIN and so on.

The drawing record is 68 bytes, with the matrix at +0x2C and the model pointer at +0x40.

Handlers that never reach one of these routines come back unbound, and the Level Editor shows them
as markers. Run this module as a script to compare its results with the manual corrections.
"""

import collections
import os
import struct
from dataclasses import dataclass

from formats.animation import clut_anim
from game.builds import game_build
from formats.animation import skeleton_tree as skeleton
from psx.mips import LOADS, STORES, Image
from gui.i18n import tr as _tr

# MAIN.EXE is a PS-EXE: a 0x800 header, then the body, loaded at the address in the header.
EXE_HEADER = 0x800
EXE_MAGIC = b"PS-X EXE"
EXE_ADDRESS = 0x18

# Address of the area's table with one pointer per SDAT id, and offset of the model pointer in a
# drawing record. Both are read from the attach routine; these are the expected values.
FILE_TABLE_HINT = 0x800ECF58
MODEL_FIELD = 0x40

# The number of the loaded overlay: 0 for A00.BIN, 1 for A01.BIN and so on. Checked in savestates
# from AREA_04 and AREA_05. Object classes in MAIN.EXE use it as an index into their model tables,
# because they are used in every area.
OVERLAY_NUMBER = 0x800BF870
# US retail's; another build's while it is open (game/builds/game_build.py).
_BUILD = game_build.Addresses(globals(), main=("FILE_TABLE_HINT", "OVERLAY_NUMBER"))

# The object's slot is a byte at +3 of its record - every per-slot table
# on the disc is indexed by that load.
SLOT_FIELD = 3
# The other identifying byte, which a class can also branch on, and the state byte, which every
# handler checks first. Models are attached while the object starts, so the state is set to the
# first one.
KIND_FIELD = 2
LIFECYCLE_FIELD = 4
DRAWN_FIELD = 8  # how many of its parts are drawn
FIRST_STATE = 0

# Offsets up to this are treated as the actor's identifying fields. A handler can change one before
# reading it (AREA_0A's mushrooms shift their slot right by four and store it back), so these writes
# are followed too. Stack accesses are excluded by their register.
FIELD_SPAN = 0x10
SP, RA = 29, 31
ZERO = 0
R_TYPES = frozenset(("addu", "subu", "and", "or"))
SHIFTS = frozenset(("sll", "srl", "sra"))

# How far back from a call to look for what put a value in a register,
# and how far a walk of one handler may wander from where it started.
LOOKBACK = 48
FUNCTION_SPAN = 0x8000

A0, A1, A2, A3 = 4, 5, 6, 7

# What a table is indexed by.
BY_SLOT = "slot"
BY_OVERLAY = "overlay"


class Value:
    """What a register holds, as far as the immediates say."""

    __slots__ = ()


class Const(Value):
    __slots__ = ("n",)

    def __init__(self, n):
        self.n = n

    def __repr__(self):
        return f"Const(0x{self.n:X})"


class Index(Value):
    """A number that is only known once an object is in hand - its slot,
    or which overlay is loaded."""

    __slots__ = ("kind", "shift")

    def __init__(self, kind, shift=0):
        self.kind = kind
        self.shift = shift

    def __repr__(self):
        return f"Index({self.kind}<<{self.shift})"


class Sum(Value):
    """A constant address with an index scaled onto it."""

    __slots__ = ("base", "index")

    def __init__(self, base, index):
        self.base = base
        self.index = index

    def __repr__(self):
        return f"Sum(0x{self.base:08X}, {self.index})"


class File(Value):
    """The base of one of the area's files, and anything added to it -
    a handler that resolves its own model instead of calling for one
    holds this while it walks the file's group table."""

    __slots__ = ("file_id", "offset")

    def __init__(self, file_id, offset=0):
        self.file_id = file_id
        self.offset = offset

    def __repr__(self):
        return f"File(id {self.file_id} + {self.offset})"


class Model(Value):
    """A group's offset, read from a file's own pointer table. This identifies a model."""

    __slots__ = ("file_id", "group")

    def __init__(self, file_id, group):
        self.file_id = file_id
        self.group = group

    def __repr__(self):
        return f"Model(id {self.file_id}, group {self.group})"


class Table(Value):
    """One entry per index, at `address`, `width` bytes apart."""

    __slots__ = ("address", "kind", "stride", "width", "signed")

    def __init__(self, address, kind, stride, width, signed):
        self.address = address
        self.kind = kind
        self.stride = stride
        self.width = width
        self.signed = signed

    def __repr__(self):
        return f"Table(0x{self.address:08X}, by {self.kind}, " f"{self.stride}-byte)"


@dataclass(frozen=True)
class ModelSkeletonBinding:
    """One model archive and bone table passed to the actor initializer.

    This is stronger than matching a model to a table by dimensions: all
    four values came from one call made by the game itself.
    """

    file_id: int
    limb_count: int
    source: str
    offset: int
    bones: tuple
    call: int
    target: int


def load_exe(path):
    """MAIN.EXE as an Image, loaded at the address in its header."""
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(EXE_MAGIC):
        raise ValueError(_tr('{0} is not a PS-EXE').format(os.path.basename(path)))
    return Image(data[EXE_HEADER:], struct.unpack_from("<I", data, EXE_ADDRESS)[0])


def load_overlay(path, base=None):
    """One Axx.BIN as an Image. The load address comes from the BIN
    folder the same way formats/animation/clut_anim.py gets it - every overlay
    on a disc loads at the same place, and the animation tables are what
    pin it down."""
    with open(path, "rb") as f:
        data = f.read()
    if base is None:
        base = clut_anim.folder_base(os.path.dirname(path))
    if not base:
        raise ValueError(
            _tr("the BIN folder has no information about the overlay's load address, so its code "
                "cannot be read")
        )
    return Image(data, base)


def overlay_number(path):
    """Which Axx.BIN this is, as the game counts them - A00 is 0."""
    name = os.path.basename(path).upper()
    if not name.startswith("A0") or not name.endswith(".BIN"):
        return None
    return "0123456789ABCDEFGHIJKL".find(name[2:-4])


# --------------------------------------------------------------------
# Finding the routines that attach a model
# --------------------------------------------------------------------


def _function_entry(image, address, limit=400):
    """The start of the routine containing `address`: two instructions after the previous `jr ra`."""
    for step in range(1, limit):
        at = address - step * 4
        if at not in image:
            break
        instruction = image.at(at)
        if instruction.name == "jr" and instruction.rs == 31:
            return at + 8
    return address


def find_attach(exe):
    """{entry address: the file table it reads} for every routine in MAIN.EXE that turns an SDAT id
    and a group into a model pointer.

    Such a routine forms the file table, loads a group's offset from an SMST's table (`lw` at +4)
    and stores the result in a drawing record (`sw` at +0x40). There are two on the retail disc.
    """
    out = {}
    for i in range(len(exe.data) // 4):
        address = exe.base + i * 4
        instruction = exe.at(address)
        if instruction.name != "lui":
            continue
        table = None
        for step in range(1, 6):
            following = exe.at(address + step * 4)
            if following.name == "addiu" and following.rs == instruction.rt:
                candidate = (instruction.unsigned << 16) + following.imm
                if 0x80010000 <= candidate < 0x80200000:
                    table = candidate
                break
        if table is None:
            continue
        window = [exe.at(address + k * 4) for k in range(18)]
        if not any(w.name == "lw" and w.imm == 4 for w in window):
            continue
        if not any(w.name == "sw" and w.imm == MODEL_FIELD for w in window):
            continue
        out[_function_entry(exe, address)] = table
    return out


# --------------------------------------------------------------------
# Reading a register back to the immediates that filled it
# --------------------------------------------------------------------

WRITES_RT = frozenset(
    ("lui", "addiu", "addi", "ori", "andi", "xori", "slti", "sltiu", "lb", "lbu", "lh", "lhu", "lw")
)
WRITES_RD = frozenset(
    (
        "addu",
        "add",
        "subu",
        "sub",
        "and",
        "or",
        "xor",
        "nor",
        "slt",
        "sltu",
        "sll",
        "srl",
        "sra",
        "sllv",
        "srlv",
        "srav",
        "mfhi",
        "mflo",
    )
)

# Loads, as (width, signed).
LOAD_WIDTH = {"lb": (1, True), "lbu": (1, False), "lh": (2, True), "lhu": (2, False), "lw": (4, True)}


def _writes(instruction):
    name = instruction.name
    if name in WRITES_RT:
        return instruction.rt
    if name in WRITES_RD:
        return instruction.rd
    if name in ("jal", "bltzal", "bgezal"):
        return 31
    if name == "jalr":
        return instruction.rd
    return None


# An SMST's own pointer table starts one word into it, so group k's
# offset is read from the file's base + 4 + 4k - see
# formats/models/smst_parser.py.
GROUP_TABLE = 4

# How many SDAT ids the file table covers. The disc's areas top out at
# about 45; this is only a bound on what counts as a read of it.
MAX_FILE_ID = 64


def _is_file_id(value):
    """Whether a number can be an SDAT id at all."""
    return isinstance(value, int) and 0 <= value < MAX_FILE_ID


class Reader:
    """Reads registers backwards from a point in the code."""

    def __init__(self, images, file_table=None):
        self.images = tuple(images)
        self.file_table = file_table

    def image_for(self, address):
        for image in self.images:
            if address in image:
                return image
        return None

    def read(self, address, width=1, signed=False):
        """A constant out of whichever image holds that address."""
        image = self.image_for(address)
        if image is None:
            return None
        at = address - image.base
        if at + width > len(image.data):
            return None
        code = {
            (1, False): "<B",
            (1, True): "<b",
            (2, False): "<H",
            (2, True): "<h",
            (4, True): "<I",
            (4, False): "<I",
        }[(width, signed)]
        return struct.unpack_from(code, image.data, at)[0]

    def argument(self, call, register):
        """What `register` holds when the call at `call` is made.

        The instruction after the call is checked first, because MIPS runs it before the jump, and
        the compiler often sets an argument there.
        """
        image = self.image_for(call)
        if image is not None and call + 4 in image:
            delay = image.at(call + 4)
            if _writes(delay) == register:
                return self.evaluate(delay, 0)
        return self.value(call, register)

    def value(self, address, register, depth=0):
        if register == 0:
            return Const(0)
        if depth > 8:
            return None
        image = self.image_for(address)
        if image is None:
            return None
        for step in range(1, LOOKBACK + 1):
            at = address - step * 4
            if at not in image:
                return None
            instruction = image.at(at)
            if _writes(instruction) != register:
                continue
            return self.evaluate(instruction, depth)
        return None

    def evaluate(self, instruction, depth=0):
        name = instruction.name
        at = instruction.address
        if name == "lui":
            return Const(instruction.unsigned << 16)
        if name in ("addiu", "addi"):
            if instruction.rs == 0:
                return Const(instruction.imm)
            source = self.value(at, instruction.rs, depth + 1)
            if isinstance(source, Const):
                return Const((source.n + instruction.imm) & 0xFFFFFFFF)
            if isinstance(source, Sum):
                return Sum(source.base + instruction.imm, source.index)
            return None
        if name == "ori":
            source = self.value(at, instruction.rs, depth + 1)
            if isinstance(source, Const):
                return Const(source.n | instruction.unsigned)
            return None
        if name == "sll":
            source = self.value(at, instruction.rt, depth + 1)
            if isinstance(source, Index):
                return Index(source.kind, source.shift + instruction.shift)
            if isinstance(source, Const):
                return Const((source.n << instruction.shift) & 0xFFFFFFFF)
            return None
        if name in ("addu", "add"):
            if instruction.rt == 0:
                return self.value(at, instruction.rs, depth + 1)
            if instruction.rs == 0:
                return self.value(at, instruction.rt, depth + 1)
            left = self.value(at, instruction.rs, depth + 1)
            right = self.value(at, instruction.rt, depth + 1)
            for a, b in ((left, right), (right, left)):
                if isinstance(a, Index) and isinstance(b, Const):
                    return Sum(b.n, a)
                if isinstance(a, File) and isinstance(b, Const):
                    return File(a.file_id, a.offset + b.n)
            if isinstance(left, Const) and isinstance(right, Const):
                return Const((left.n + right.n) & 0xFFFFFFFF)
            return None
        if name in LOAD_WIDTH:
            width, signed = LOAD_WIDTH[name]
            source = self.value(at, instruction.rs, depth + 1)
            if isinstance(source, Sum):
                return Table(
                    source.base + instruction.imm, source.index.kind, 1 << source.index.shift, width, signed
                )
            if isinstance(source, File):
                # A handler reading the file's own group table: group k is at 4 + 4 * k.
                offset = source.offset + instruction.imm - GROUP_TABLE
                if width == 4 and offset >= 0 and offset % 4 == 0:
                    return Model(source.file_id, offset // 4)
                return None
            if isinstance(source, Const):
                where = source.n + instruction.imm
                if where == OVERLAY_NUMBER:
                    return Index(BY_OVERLAY)
                if (
                    self.file_table is not None
                    and width == 4
                    and self.file_table <= where < self.file_table + MAX_FILE_ID * 4
                    and (where - self.file_table) % 4 == 0
                ):
                    # A read of the area's file table: which file, not
                    # what is in it. Nothing on disc holds that pointer -
                    # it is filled in when the area loads.
                    return File((where - self.file_table) // 4)
                value = self.read(where, width, signed)
                return Const(value) if value is not None else None
            # An object's slot is the byte at +3. Every per-slot table on the disc is indexed by it.
            if source is None and width == 1 and instruction.imm == SLOT_FIELD:
                return Index(BY_SLOT)
            return None
        return None


# --------------------------------------------------------------------
# Walking a handler
# --------------------------------------------------------------------

# How many entries of a switch's jump table to follow at most, and how
# far back from the `jr` to look for the table's address.
MAX_SWITCH = 64
SWITCH_LOOKBACK = 16


def jump_table(image, jr_address, low, high):
    """Where a computed `jr` can go: the targets of a switch.

    A handler is usually a switch on the object's state: a bounds check, the table's address
    (lui/addiu), the state times four added to it, a load and a jump. Most of its code is behind
    that jump.
    """
    base = None
    for step in range(1, SWITCH_LOOKBACK):
        at = jr_address - step * 4
        if at not in image:
            return []
        instruction = image.at(at)
        if instruction.name != "lw":
            continue
        # The table's address is set just above the load, as the usual lui/addiu pair. It is read
        # backwards, so the addiu is found first and stored until its lui is found.
        lower = 0
        for back in range(1, SWITCH_LOOKBACK):
            here = at - back * 4
            if here not in image:
                break
            older = image.at(here)
            if older.name == "addiu" and older.rs != 0:
                lower = older.imm
            elif older.name == "lui":
                base = (older.unsigned << 16) + lower + instruction.imm
                break
        break
    if base is None:
        return []
    out = []
    for n in range(MAX_SWITCH):
        address = base + n * 4
        if address not in image:
            break
        target = image.word(address)
        if not (low <= target <= high) or target % 4 or target not in image:
            break
        out.append(target)
    return out


# Number of call levels to follow from a handler. Many handlers call another routine for drawing
# (AREA_04's villagers are drawn by a `jal` target), so at least one is needed. Two is enough for
# all known cases and does not reach the engine's own code.
CALL_DEPTH = 0


def reachable(images, entry, span=FUNCTION_SPAN, depth=CALL_DEPTH):
    """Every instruction the routine at `entry` can run, as [(image, address), ...], with calls
    followed `depth` deep.

    It follows branches and switches, because the part that draws is often in another routine. Each
    routine is limited to `span` on either side of its entry, so that a jump into other code cannot
    lead too far.
    """

    def image_for(address):
        for image in images:
            if address in image:
                return image
        return None

    seen, out = set(), []
    todo = [(entry, depth)]
    starts = {entry}
    while todo:
        address, left = todo.pop()
        image = image_for(address)
        if image is None:
            continue
        origin = min(starts, key=lambda s: abs(s - address))
        low, high = origin - span, origin + span
        while True:
            if address in seen or address not in image:
                break
            if not low <= address <= high:
                break
            seen.add(address)
            instruction = image.at(address)
            out.append((image, address))
            name = instruction.name
            if name == "jal":
                if left > 0 and instruction.target not in starts:
                    starts.add(instruction.target)
                    todo.append((instruction.target, left - 1))
                address += 8  # over the delay slot
                continue
            if name == "jr":
                if instruction.rs != 31:  # a switch, not a return
                    todo.extend((t, left) for t in jump_table(image, address, low, high))
                break
            if name == "j":
                todo.append((instruction.target, left))
                break
            if instruction.target is not None:  # a conditional branch
                todo.append((instruction.target, left))
            address += 4
    return out


def calls_within(images, entry, targets, span=FUNCTION_SPAN, depth=CALL_DEPTH):
    """Every place reachable from `entry` that calls one of `targets`,
    as [(call address, target), ...]."""
    found = []
    for image, address in reachable(images, entry, span, depth):
        instruction = image.at(address)
        if instruction.name == "jal" and instruction.target in targets:
            found.append((address, instruction.target))
    return found


# How many instructions to follow and how many branches to decide, when a handler is run with one
# record's slot. Forty are enough for the longest known.
WALK_STEPS = 400


def _fold(name, a, b, shift):
    """One arithmetic instruction on values that are both known."""
    if name == "addiu":
        return (a + b) & 0xFFFFFFFF
    if name == "addu":
        return (a + b) & 0xFFFFFFFF
    if name == "subu":
        return (a - b) & 0xFFFFFFFF
    if name == "andi":
        return a & (b & 0xFFFF)
    if name == "ori":
        return a | (b & 0xFFFF)
    if name == "and":
        return a & b
    if name == "or":
        return a | b
    if name == "srl":
        return (a & 0xFFFFFFFF) >> shift
    if name == "sll":
        return (a << shift) & 0xFFFFFFFF
    if name == "sra":
        return ((a if a < 0x80000000 else a - (1 << 32)) >> shift) & 0xFFFFFFFF
    if name == "sltiu":
        return int((a & 0xFFFFFFFF) < (b & 0xFFFFFFFF))
    if name == "slti":
        return int(a < b)
    return None


def model_skeleton_bindings(exe_path, overlay_path, overlay_base=None):
    """The skeletons the game uses with each area's model files: ``{file_id: [ModelSkeletonBinding,
    ...]}``.

    ``f_InitializeMultiPartActorModel`` gets the number of limbs in ``a1``, the model in ``a2`` and
    the skeleton table in ``a3``. Its address differs between builds, so it is found as the routine
    whose calls all have three valid arguments. A file can have several entries, with different part
    counts.
    """
    exe = load_exe(exe_path)
    overlay = load_overlay(overlay_path, overlay_base)
    found = find_attach(exe)
    tables = collections.Counter(found.values())
    file_table = tables.most_common(1)[0][0] if tables else FILE_TABLE_HINT
    reader = Reader((exe, overlay), file_table)
    images = (("MAIN.EXE", exe), (os.path.basename(overlay_path), overlay))
    candidates = []

    for _source, image in images:
        for index in range(len(image.data) // 4):
            call = image.base + index * 4
            instruction = image.at(call)
            if instruction.name != "jal":
                continue
            count = reader.argument(call, A1)
            archive = reader.argument(call, A2)
            table = reader.argument(call, A3)
            if (
                not isinstance(count, Const)
                or not 3 <= count.n <= 64
                or not isinstance(archive, File)
                or archive.offset != 0
                or not _is_file_id(archive.file_id)
                or not isinstance(table, Const)
            ):
                continue
            table_image = reader.image_for(table.n)
            if table_image is None:
                continue
            offset = table.n - table_image.base
            end = offset + count.n * skeleton.RECORD
            if offset < 0 or end > len(table_image.data) or offset % 4:
                continue
            bones = skeleton.read_table(table_image.data, offset, count.n)
            if not skeleton.valid_table(bones):
                continue
            roots = sum(parent == -1 for parent, *_xyz in bones)
            moved = sum(bool(x or y or z) for _parent, x, y, z in bones)
            if (
                roots > skeleton.most_roots(count.n)
                or moved * 2 < count.n
                or any(abs(value) > skeleton.REACH for _parent, *xyz in bones for value in xyz)
            ):
                continue
            table_source = "MAIN.EXE" if table_image is exe else os.path.basename(overlay_path)
            candidates.append(
                ModelSkeletonBinding(
                    archive.file_id,
                    count.n,
                    table_source,
                    offset,
                    tuple(tuple(value for value in row) for row in bones),
                    call,
                    instruction.target,
                )
            )

    if not candidates:
        return {}
    # Other routines occasionally happen to receive values that look like
    # these arguments. The real initializer is the target shared by the
    # majority of validated calls in every retail build.
    targets = collections.Counter(binding.target for binding in candidates)
    initializer = targets.most_common(1)[0][0]
    out = collections.defaultdict(list)
    seen = set()
    for binding in candidates:
        key = (binding.file_id, binding.limb_count, binding.bones)
        if binding.target != initializer or key in seen:
            continue
        seen.add(key)
        out[binding.file_id].append(binding)
    return dict(out)


class CodeModels:
    """The models of every object class on one disc."""

    def __init__(self, exe_path, overlay_path, overlay_base=None, depth=CALL_DEPTH):
        self.exe = load_exe(exe_path)
        self.overlay = load_overlay(overlay_path, overlay_base)
        self.overlay_index = overlay_number(overlay_path)
        found = find_attach(self.exe)
        # By majority: the shape test picks up the odd routine that does
        # the same three things to a different table, and the file table
        # is whichever the attach routines agree on.
        counts = collections.Counter(found.values())
        table = counts.most_common(1)[0][0] if counts else FILE_TABLE_HINT
        self.attach = {a for a, t in found.items() if t == table}
        self.file_table = table
        self.reader = Reader((self.exe, self.overlay), table)
        self.depth = depth

    def models_for(self, handler):
        """Every model a class of object can attach, as [(SDAT id, group), ...], where `group` is an
        int or a Table indexed by the object's slot.

        A class can have several: AREA_1F's kind 79 uses groups 62, 63 and 64 as its state changes,
        and AREA_06's kind 26 picks one of two by its slot. With more than one, it is not known from
        the code which is shown.
        """
        if self.reader.image_for(handler) is None or not self.attach:
            return []
        found = []
        # A handler that finds its model itself instead of calling the attach routine, which most of
        # them do. It uses the same two steps: get a file from the area's table, then a group's
        # offset from the file's own table.
        for image, address in reachable(self.reader.images, handler, depth=self.depth):
            instruction = image.at(address)
            if instruction.name != "lw":
                continue
            value = self.reader.evaluate(instruction)
            if isinstance(value, Model) and _is_file_id(value.file_id):
                model = (value.file_id, value.group)
                if model not in found:
                    found.append(model)
        for call, _target in calls_within(self.reader.images, handler, self.attach, depth=self.depth):
            file_id = self.reader.argument(call, A1)
            group = self.reader.argument(call, A2)
            # An id is a small SDAT number. Any other value, such as a RAM address, means that this
            # call only looks like an attach call, so it is ignored.
            if not isinstance(file_id, Const) or not _is_file_id(file_id.n):
                continue
            if isinstance(group, Table) and group.kind == BY_OVERLAY:
                resolved = self.entry(group, self.overlay_index)
                if resolved is None:
                    continue
                group = Const(resolved)
            if isinstance(group, Const):
                model = (file_id.n, group.n)
            elif isinstance(group, Table):
                model = (file_id.n, group)
            else:
                continue
            if model not in found:
                found.append(model)
        # If a class has its own table, only the table is used, with one model per slot. Other
        # models found in the code are shared between slots: AREA_05's doors each have their own
        # model, and the same handler also uses three shared groups.
        by_slot = [m for m in found if isinstance(m[1], Table)]
        return by_slot or found

    def model_for(self, handler):
        """The one model a class draws with, or None if the code names
        none or names several."""
        found = self.models_for(handler)
        return found[0] if len(found) == 1 else None

    def draws_nothing(self, handler):
        """Whether the handler attaches a model and then sets its count of drawn parts to 0, and never to
        anything else: the place where the Kujara bath heals Tomba names a signpost's model this way."""
        image = self.reader.image_for(handler)
        if image is None:
            return False
        code = list(image.walk(handler, 1024))
        end = next((n for n, i in enumerate(code) if i.name == "jr" and i.rs == RA), None)
        code = code[:end]
        attached = [n for n, i in enumerate(code) if i.name == "jal" and i.target in self.attach]
        counts = [
            (n, i.rt) for n, i in enumerate(code) if i.name == "sb" and i.imm == DRAWN_FIELD and i.rs != SP
        ]
        return bool(attached and counts) and all(n > attached[0] and rt == ZERO for n, rt in counts)

    def entry(self, table, index):
        """One entry of a table, or None."""
        if index is None:
            return None
        return self.reader.read(table.address + index * table.stride, table.width, table.signed)

    def run_for_slot(self, handler, slot, kind=None):
        """The model a class attaches when its object's slot is `slot`, or None.

        It follows the handler with that byte known. AREA_0A's mushrooms, for example, choose one of
        three models by the top four bits of their slot. It stops at the first branch it cannot
        decide.
        """
        image = self.reader.image_for(handler)
        if image is None:
            return None
        fields = {SLOT_FIELD: slot, LIFECYCLE_FIELD: FIRST_STATE}
        if kind is not None:
            fields[KIND_FIELD] = kind
        regs, at, seen = {ZERO: 0}, handler, set()
        for _step in range(WALK_STEPS):
            if at in seen or image.at(at) is None:
                return None
            seen.add(at)
            instruction = image.at(at)
            name = instruction.name
            if name == "jal":
                if instruction.target in self.attach:
                    return self._attached(regs, image, at)
                # Any other call: run its delay slot and continue after it.
                self._step(regs, image.at(at + 4), fields)
                at += 8
                continue
            if name in ("beq", "bne", "j", "jr"):
                taken = self._branch(regs, instruction)
                if taken is None:
                    return None
                self._step(regs, image.at(at + 4), fields)
                at = taken if taken is not True else at + 8
                continue
            self._step(regs, instruction, fields)
            at += 4
        return None

    def _attached(self, regs, image, at):
        """(file, group) from the registers at an attach call, including its delay slot, where one
        of the two is usually set.
        """
        regs = dict(regs)
        self._step(regs, image.at(at + 4), {})
        file_id, group = regs.get(A1), regs.get(A2)
        if file_id is None or group is None or not _is_file_id(file_id):
            return None
        return file_id, group

    @staticmethod
    def _stored(regs, instruction, fields):
        """A write back over one of the record's own bytes."""
        if instruction.rs == SP or regs.get(instruction.rs) is not None:
            return
        if not 0 <= instruction.imm < FIELD_SPAN:
            return
        value = regs.get(instruction.rt)
        if value is None:
            fields.pop(instruction.imm, None)
        else:
            fields[instruction.imm] = value & 0xFF

    def _loaded(self, regs, instruction, fields):
        """The value read by a load: the actual word if the address is known (needed for jump
        tables), otherwise the record field at that offset.
        """
        base = regs.get(instruction.rs)
        if base is not None:
            width = {"lw": 4, "lhu": 2, "lh": 2}.get(instruction.name, 1)
            signed = instruction.name in ("lb", "lh")
            return self.reader.read(base + instruction.imm, width, signed)
        return fields.get(instruction.imm)

    def _branch(self, regs, instruction):
        """Where a branch goes: an address, True to fall through, or
        None when it cannot be decided."""
        name = instruction.name
        if name == "j":
            return instruction.target
        if name == "jr":
            # The jump table every handler opens with lands here once
            # its entry has been read.
            return regs.get(instruction.rs)
        left, right = regs.get(instruction.rs), regs.get(instruction.rt)
        if left is None or right is None:
            return None
        hit = (left == right) if name == "beq" else (left != right)
        return (instruction.address + 4 + instruction.imm * 4) if hit else True

    def _step(self, regs, instruction, fields):
        """Run one instruction for its effect on the registers."""
        if instruction is None:
            return
        name = instruction.name
        if name in STORES:
            self._stored(regs, instruction, fields)
            return
        if name is None or name in ("jal", "j", "jr", "beq", "bne"):
            return
        if name == "lui":
            regs[instruction.rt] = (instruction.imm & 0xFFFF) << 16
            return
        if name in LOADS:
            regs[instruction.rt] = self._loaded(regs, instruction, fields)
            if regs[instruction.rt] is None:
                regs.pop(instruction.rt, None)
            return
        if name in SHIFTS:
            # A shift's operand is rt and its amount is the shift field; rs is not used.
            value = regs.get(instruction.rt)
            if value is None:
                regs.pop(instruction.rd, None)
            else:
                regs[instruction.rd] = _fold(name, value, 0, instruction.shift)
            return
        target = instruction.rd if name in R_TYPES else instruction.rt
        source = regs.get(instruction.rs)
        other = regs.get(instruction.rt) if name in R_TYPES else instruction.imm
        if source is None or other is None:
            regs.pop(target, None)
            return
        value = _fold(name, source, other, instruction.shift)
        if value is None:
            regs.pop(target, None)
        else:
            regs[target] = value

    def choices(self, placement, cache=None):
        """Every model that one record's object can use, as [(SDAT id, group), ...]. A per-slot
        table is resolved with this record's slot.
        """
        if cache is None:
            cache = {}
        if placement.handler not in cache:
            cache[placement.handler] = self.models_for(placement.handler)
        out = []
        for file_id, group in cache[placement.handler]:
            if isinstance(group, Table):
                group = self.entry(group, placement.slot)
                if group is None:
                    continue
            if (file_id, group) not in out:
                out.append((file_id, group))
        if len(out) > 1:
            # A class that chooses its model by the slot is run with that slot. This is only used to
            # choose among the models already found, because one path can also end at a part of a
            # bigger object.
            settled = self.run_for_slot(placement.handler, placement.slot, placement.kind)
            if settled in out:
                return [settled]
        return out

    def bindings(self, placements):
        """{(kind, slot, handler): (SDAT id, group)} for a whole object table, in the shape of
        game.objects.placement.load_bindings, worked out from the code. A class that can attach
        several models is left out; see choices().
        """
        cache, out = {}, {}
        for placement in placements:
            found = self.choices(placement, cache)
            if len(found) == 1:
                out[placement.key()] = found[0]
        return out


def bindings_from_code(placements, exe_path, overlay_path, overlay_base=None):
    """{(kind, slot, handler): (SDAT id, group)} for one overlay."""
    return CodeModels(exe_path, overlay_path, overlay_base).bindings(placements)


# --------------------------------------------------------------------
# Checking it against the hand corrections
# --------------------------------------------------------------------


def _check(cd_folder, bin_folder, exe_path):
    from game.objects import placement

    agree = disagree = fresh = missing = 0
    for name in sorted(os.listdir(bin_folder)):
        if not name.upper().startswith("A0"):
            continue
        path = os.path.join(bin_folder, name)
        records = placement.load_placements(path)
        if not records:
            continue
        try:
            found = bindings_from_code(records, exe_path, path)
        except ValueError as e:
            print(f"{name}: {e}")
            continue
        known = placement.load_bindings(name)
        both = set(found) & set(known)
        wrong = [k for k in both if found[k] != known[k]]
        agree += len(both) - len(wrong)
        disagree += len(wrong)
        fresh += len(set(found) - set(known))
        missing += len(set(known) - set(found))
        print(
            f"{name}: {len(found)}/{len(records)} objects from code, "
            f"{len(both) - len(wrong)} agree, {len(wrong)} disagree, "
            f"{len(set(found) - set(known))} new"
        )
        for key in sorted(wrong):
            print(
                f"    {key[0]}.{key[1]} handler 0x{key[2]:08X}: " f"code {found[key]}, corrected {known[key]}"
            )
    print(
        f"\ntotal: {agree} agree, {disagree} disagree, {fresh} uncorrected, "
        f"{missing} the code does not reach"
    )


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 4:
        print(__doc__)
        print("usage: python -m game.simulation.handler_models <CD folder> " "<BIN folder> <MAIN.EXE>")
        raise SystemExit(2)
    _check(*sys.argv[1:4])
