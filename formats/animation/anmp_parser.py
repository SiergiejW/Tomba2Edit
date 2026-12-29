"""ANMP parser: the pose tables. TANP, BETP, ALFD, ALFP and MDAP are all this format.

The file is a u32 table of (u24 offset, u8 tag), one entry per frame, followed by the frames back to
back. The tag describes the frame's shape:

    bits 0-5   how many limbs it rotates
    bit 6      it also has a scale per limb
    bit 7      it starts with a root translation

One file can mix frames of different shapes. Every value is 12 bits, three per limb in the order X,
Y, Z:

    rotation     value / 0x1000 of a full turn, unsigned, wraps
    translation  the root's, signed, in world units
    scale        shifted left by 3 at run time, so 512 in the file is 1.0

A plain frame is (limbs + root) * 4.5 bytes, rounded up. A scaled one is 9 bytes a slot. A limb's
local rotation is Rx * Ry * Rz (FUN_80076904 and f_UpdateActorSequentialAxisPartTransforms).

The file does not say which limb is which piece of the model, or where the joints are. That is in
the bone tables read by formats/animation/skeleton_tree.py.
"""

import struct
from dataclasses import dataclass, field
from gui.i18n import tr as _tr

# Three 12-bit values per limb.
VALUES_PER_LIMB = 3
BITS_PER_VALUE = 12
VALUE_MASK = (1 << BITS_PER_VALUE) - 1

# What the tag byte means.
LIMB_COUNT_MASK = 0x3F
ROOT_SLOT_BIT = 0x80
SCALE_BIT = 0x40

# The order the three values come in.
AXIS_ORDER = ("x", "y", "z")

# A flagged frame also stores a scale for each limb: six values per slot instead of three, which
# fills whole bytes.
WIDE_VALUES_PER_LIMB = 6
WIDE_SLOT_BYTES = 9

# The file holds a scale shifted right by three - 512 is 1.0.
SCALE_SHIFT = 3


class ANMPError(ValueError):
    """Raised when a blob doesn't read as an animation table."""


@dataclass
class Frame:
    index: int
    offset: int  # bytes from the start of the blob
    tag: int
    limbs: list = field(default_factory=list)  # [(x, y, z) raw, ...]
    root: tuple = ()  # (x, y, z) signed, or () when bit 7 is clear
    scales: list = field(default_factory=list)  # [(x, y, z), ...], bit 6 only

    @property
    def limb_count(self):
        return len(self.limbs)

    @property
    def flagged(self):
        """Whether bit 6 is set, meaning the frame has scales."""
        return bool(self.tag & SCALE_BIT)

    def rotations(self):
        """Each limb's (x, y, z) in radians - the order the file has."""
        import math

        turn = VALUE_MASK + 1
        return [(x / turn * math.tau, y / turn * math.tau, z / turn * math.tau) for x, y, z in self.limbs]

    def translation(self):
        """The root's (x, y, z) in world units, or (0, 0, 0)."""
        if not self.root:
            return (0.0, 0.0, 0.0)
        x, y, z = (_signed12(v) for v in self.root)
        return (float(x), float(y), float(z))

    def scaling(self):
        """Each limb's (x, y, z) scale, 1.0 where the frame has none."""
        if not self.scales:
            return [(1.0, 1.0, 1.0)] * len(self.limbs)
        return [(x / 4096, y / 4096, z / 4096) for x, y, z in self.scales]


def _shortest_step(a, b):
    """How far to turn from raw angle `a` to raw angle `b`, the short way
    round. These are 12-bit angles that wrap, so going from 0xFF0 to
    0x010 is 32 units forwards, not 4064 units back - lerping the raw
    numbers would spin the limb most of a turn the wrong way."""
    half = (VALUE_MASK + 1) // 2
    return (b - a + half) % (VALUE_MASK + 1) - half


def blend(first, second, amount):
    """A pose part-way between two frames, as (rotations, translation, scales).

    `amount` runs from 0 at `first` to 1 at `second`. Rotations take the short way round. Frames
    with different limb counts cannot be blended, so the nearer one is returned.
    """
    import math

    if second is None or first.limb_count != second.limb_count:
        frame = first if amount < 0.5 or second is None else second
        return frame.rotations(), frame.translation(), frame.scaling()

    turn = VALUE_MASK + 1
    rotations = []
    for (ax, ay, az), (bx, by, bz) in zip(first.limbs, second.limbs):
        x = ax + _shortest_step(ax, bx) * amount
        y = ay + _shortest_step(ay, by) * amount
        z = az + _shortest_step(az, bz) * amount
        rotations.append((x / turn * math.tau, y / turn * math.tau, z / turn * math.tau))

    ta, tb = first.translation(), second.translation()
    translation = tuple(a + (b - a) * amount for a, b in zip(ta, tb))

    sa, sb = first.scaling(), second.scaling()
    scales = [tuple(a + (b - a) * amount for a, b in zip(pa, pb)) for pa, pb in zip(sa, sb)]
    return rotations, translation, scales


@dataclass
class ANMPFile:
    address: int = 0
    frames: list = field(default_factory=list)
    size: int = 0

    def __len__(self):
        return len(self.frames)

    @property
    def limb_counts(self):
        from collections import Counter

        return Counter(f.limb_count for f in self.frames)


def _signed12(value):
    """A 12-bit two's-complement value as a Python int."""
    return value - 0x1000 if value & 0x800 else value


def frame_size(tag):
    """Size in bytes of the frame that a pointer with this tag points to.

    Three 12-bit values per slot, rounded up to whole bytes. With bit 6 set there are six values per
    slot, which is exactly nine bytes.
    """
    slots = (tag & LIMB_COUNT_MASK) + (1 if tag & ROOT_SLOT_BIT else 0)
    if tag & SCALE_BIT:
        return slots * WIDE_SLOT_BYTES, slots
    return -(-(slots * VALUES_PER_LIMB * BITS_PER_VALUE) // 8), slots


def _unpack_12bit(data, at, count):
    """`count` 12-bit values from `at`, packed two to three bytes and
    big-endian within each pair - the order the game writes them and the
    Blender scripts read them (three hex digits at a time)."""
    out = []
    for i in range(count):
        bit = i * BITS_PER_VALUE
        byte = at + bit // 8
        if byte + 1 >= len(data):
            raise ANMPError(_tr('frame runs past the end of the blob at {0:#x}').format(byte))
        pair = (data[byte] << 8) | data[byte + 1]
        out.append((pair >> 4) & VALUE_MASK if bit % 8 == 0 else pair & VALUE_MASK)
    return out


def parse_anmp(data, address=0):
    """Every frame in one ANMP blob. Raises ANMPError if it isn't one."""
    if len(data) < 8:
        raise ANMPError(_tr("too short for a pointer table"))
    first = struct.unpack_from("<I", data, 0)[0] & 0xFFFFFF
    if not first or first % 4 or first > len(data):
        raise ANMPError(_tr('first pointer is {0:#x}, not a whole table').format(first))
    count = first // 4
    raw = struct.unpack_from(f"<{count}I", data, 0)

    frames = []
    for i, value in enumerate(raw):
        offset, tag = value & 0xFFFFFF, value >> 24
        size, slots = frame_size(tag)
        if not slots or offset + size > len(data):
            continue
        root, limbs, scales = (), [], []
        if tag & SCALE_BIT:
            # Nine bytes per slot: rotation, then scale. Each slot starts on a byte boundary.
            at = offset
            if tag & ROOT_SLOT_BIT:
                root = tuple(_unpack_12bit(data, at, VALUES_PER_LIMB))
                at += WIDE_SLOT_BYTES
            for _limb in range(tag & LIMB_COUNT_MASK):
                six = _unpack_12bit(data, at, WIDE_VALUES_PER_LIMB)
                limbs.append(tuple(six[:VALUES_PER_LIMB]))
                scales.append(tuple(v << SCALE_SHIFT for v in six[VALUES_PER_LIMB:]))
                at += WIDE_SLOT_BYTES
        else:
            values = _unpack_12bit(data, offset, slots * VALUES_PER_LIMB)
            if tag & ROOT_SLOT_BIT:
                root = tuple(values[:VALUES_PER_LIMB])
                values = values[VALUES_PER_LIMB:]
            limbs = [tuple(values[n : n + VALUES_PER_LIMB]) for n in range(0, len(values), VALUES_PER_LIMB)]
        frames.append(Frame(index=i, offset=offset, tag=tag, limbs=limbs, root=root, scales=scales))

    if not frames:
        raise ANMPError(_tr("no frame in the table could be read"))
    return ANMPFile(address=address, frames=frames, size=len(data))


def load_anmp(dat_file_path, address, size):
    """Read and parse the ANMP blob at `address` in the DAT."""
    if not size:
        raise ANMPError(_tr("no size for this entry, so there is no blob to read"))
    with open(dat_file_path, "rb") as f:
        f.seek(address)
        data = f.read(size)
    return parse_anmp(data, address=address)
