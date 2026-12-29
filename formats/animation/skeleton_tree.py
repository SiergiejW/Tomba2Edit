"""How a character is put together from its body parts.

A character is a set of separate pieces, placed every frame by walking a bone tree. The tree is an
array of 8-byte records, in MAIN.EXE for Tomba (0x800A3FA8, 17 records) and in the area overlay for
everyone else:

    s16 parent      index of the bone this one hangs from, -1 for a root
    s16 x, y, z its position relative to that parent, at rest

Bone i draws sub-model i of the model archive. Tomba has 21 sub-models for 17 bones; the last four
are costume alternatives.

In RAM each bone is a 68-byte node, which is what read_nodes reads from a savestate:

    +0x00  SVECTOR  x, y, z, parent      copied from the record
    +0x08  SVECTOR  rotation             written by the animation
    +0x10  SVECTOR  blend step           added to +0x08 once a tick
    +0x18  MATRIX   3x3 rotation x4096, 2 bytes pad, 3 s32 translation
    +0x38  SVECTOR  scale, 4096 = 1.0
    +0x40  u32      pointer to this bone's sub-model

A bone is placed by

    R_local = Rx(vx) * Ry(vy) * Rz(vz)      4096 units to a turn
    M_child = M_parent * R_local
    t_child = t_parent + M_parent * local_translation / 4096

A root uses the actor's own matrix (+0x98) and position (+0xAC) as its parent.

A state saved in the middle of a move holds a blended rotation, not an exact frame. Scale is never
blended: it is written at once, and frames without a scale keep the last one.

Sea Anemones are an exception. Their joints are placed with inherited scale, but each segment is
drawn with only its own, so a stretched stalk does not widen the head. See
formats/animation/anmp_skeleton.py.
"""

import array
import struct
import sys

NODE = 0x44  # a runtime node
RECORD = 8  # a bone in the MAIN.EXE table
ONE = 4096  # 1.0, in the fixed point the GTE works in
IDENTITY = (ONE, 0, 0, 0, ONE, 0, 0, 0, ONE)

# The largest scale accepted in a live node. The largest value in any animation frame on the disc is
# 17128, in the sea anemone's. A limit of 4 * ONE is too low: it rejects the anemone's stretched
# segments, so find_node_arrays does not find it.
MOST_SCALE = 5 * ONE

# MAIN.EXE is linked to this address and has a 2048-byte header. Used to convert between RAM
# addresses and file offsets.
EXE_LOAD = 0x80010000
EXE_HEADER = 0x800


def exe_offset(address):
    return address - EXE_LOAD + EXE_HEADER


def exe_address(offset):
    return offset - EXE_HEADER + EXE_LOAD


def read_table(exe, offset, bones):
    """The bone tree: [(parent, x, y, z), ...]."""
    return [struct.unpack_from("<4h", exe, offset + i * RECORD) for i in range(bones)]


def valid_table(bones):
    """Whether a run of records can be a tree.

    A parent always comes before its children in the array.
    """
    if not bones or bones[0][0] != -1:
        return False
    for i, (parent, *_offset) in enumerate(bones):
        if parent < -1 or parent >= i:
            return False
    return True


def archive_offsets(data, at=0):
    """Where each sub-model starts, from an archive header.

    Offsets are from the start of the archive, and the first sub-model starts right after the table.
    This is used to recognise a header.
    """
    _spare, count = struct.unpack_from("<2H", data, at)
    if not 0 < count < 4096 or at + 4 + count * 4 > len(data):
        return None
    offsets = struct.unpack_from(f"<{count}I", data, at + 4)
    if offsets[0] != 4 + count * 4:
        return None  # the table must end where the data starts
    return list(offsets)


REACH = 512  # the largest allowed distance of a bone from its parent

MOST_ROOTS = 3  # see most_roots() below


def most_roots(bones):
    """How many bones without a parent a skeleton of this size may have.

    A real one has two, the upper body and the pelvis; three leaves some room. Without a limit a
    stretch of 0xFFFF filler reads as skeletons made only of roots (A02.BIN gives over 4,000 that
    way). Small tables match by accident more easily, so they are allowed fewer.
    """
    return min(MOST_ROOTS, max(2, bones // 4))


def _shorts(data):
    """The whole binary as signed 16-bit words, used by the scan.

    A record has four of them. Scanning by word covers the 8-byte stride of the tables and a
    possible 2-byte alignment without unpacking each record several times.
    """
    words = array.array("h")
    usable = len(data) // 2 * 2
    words.frombytes(bytes(data[:usable]))
    if sys.byteorder == "big":
        words.byteswap()
    return words


def tables_of_size(data, bones, words=None):
    """Every offset where a skeleton of exactly `bones` bones could start.

    Skeletons are stored one after another without their lengths; the lengths are in the game's
    code. The count therefore has to be given, from the number of limbs the animation moves. A block
    cannot be split without it: a pelvis is also a root and looks the same as the start of the next
    skeleton.

    Conditions for a run of records:
    - it starts with a root (parent -1)
    - every other bone has an earlier one as its parent
    - no bone is too far from its parent
    - most bones are offset from their parent, which excludes zero padding

    It is not checked whether the table ends there. f_InitializeMultiPartActorModel copies as many
    records as its caller asks for, so a table can be longer than what a character uses. The Donglin
    Forest koma pig (A06.BIN 0x392BC) uses four records of six.
    """
    # Two records are not enough to identify a skeleton: a search for 2 bones in A02.BIN gives 5,648
    # results, against 11 for three. The smallest table confirmed by a savestate is the armadillo's,
    # with seven.
    if bones < 3:
        return []
    if words is None:
        words = _shorts(data)
    step = 4  # one record, in words
    span = bones * step
    out = []
    limit = len(words) - span
    root_cap = most_roots(bones)
    # The disc's tables all start on a 4-byte boundary, so stepping by whole words skips false
    # matches and halves the work.
    for start in range(0, limit + 1, 2):
        if words[start] != -1:  # cheap first filter: a root?
            continue
        moved = 0
        roots = 0
        for i in range(bones):
            at = start + i * step
            parent = words[at]
            if i == 0:
                if parent != -1:
                    break
            elif not -1 <= parent <= i - 1:
                break
            roots += parent == -1
            if roots > root_cap:
                break
            x, y, z = words[at + 1], words[at + 2], words[at + 3]
            if abs(x) > REACH or abs(y) > REACH or abs(z) > REACH:
                break
            moved += (x or y or z) != 0
        else:
            if moved * 2 < bones:
                continue  # all-but-motionless: padding
            out.append(start * 2)
    return out


def read_nodes(ram, at, count):
    """The live nodes from a RAM image, one per bone."""
    out = []
    for i in range(count):
        o = at + i * NODE
        x, y, z, parent = struct.unpack_from("<4h", ram, o)
        out.append(
            {
                "parent": parent,
                "local": (x, y, z),
                "rotation": struct.unpack_from("<3h", ram, o + 8),
                "walk": struct.unpack_from("<3h", ram, o + 0x10),
                "matrix": struct.unpack_from("<9h", ram, o + 0x18),
                "world": struct.unpack_from("<3i", ram, o + 0x2C),
                "scale": struct.unpack_from("<3h", ram, o + 0x38),
                "model": struct.unpack_from("<I", ram, o + 0x40)[0],
            }
        )
    return out


def find_node_arrays(ram, least=8):
    """[(offset, count)] for every character posed in a RAM image.

    A node is recognised by three properties together: a model pointer into RAM, a scale within
    limits, and three rotation matrix rows of length 4096.
    """
    out = []
    at = 0
    while at + NODE <= len(ram):
        if _is_node(ram, at):
            start, count = at, 0
            while _is_node(ram, at):
                count += 1
                at += NODE
            if count >= least:
                out.append((start, count))
            continue
        at += 4
    return out


def _is_node(ram, at):
    if at + NODE > len(ram):
        return False
    pointer = struct.unpack_from("<I", ram, at + 0x40)[0]
    if pointer >> 24 != 0x80 or (pointer & 0x1FFFFF) >= len(ram):
        return False
    scale = struct.unpack_from("<3h", ram, at + 0x38)
    if not all(0 < v <= MOST_SCALE for v in scale):
        return False
    matrix = struct.unpack_from("<9h", ram, at + 0x18)
    for row in range(3):
        length = sum(matrix[row * 3 + k] ** 2 for k in range(3)) ** 0.5
        if not 0.9 * ONE < length < 1.1 * ONE:
            return False
    parent = struct.unpack_from("<h", ram, at + 6)[0]
    return -1 <= parent <= 255


def assemble(bones, matrices=None, root=(0, 0, 0)):
    """Place every bone: [(matrix, (x, y, z))] in world space.

    Without matrices this is the rest pose, with no rotation, as shown by a model viewer before an
    animation is applied.
    """
    placed = []
    for i, (parent, x, y, z) in enumerate(bones):
        rotation = IDENTITY if matrices is None else tuple(matrices[i])
        if parent < 0:
            # A root's own offset counts too - the game turns it by the
            # actor's matrix and adds it to the actor's position, which
            # with no actor is the offset itself.
            placed.append((rotation, (root[0] + x, root[1] + y, root[2] + z)))
            continue
        upper, origin = placed[parent]
        here = tuple(
            origin[r] + (upper[r * 3 + 0] * x + upper[r * 3 + 1] * y + upper[r * 3 + 2] * z) // ONE
            for r in range(3)
        )
        placed.append((rotation, here))
    return placed


def children(bones):
    """{parent: [child, ...]}"""
    out = {}
    for i, (parent, *_rest) in enumerate(bones):
        out.setdefault(parent, []).append(i)
    return out
