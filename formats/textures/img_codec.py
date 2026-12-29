"""The compression of TOMBA2.IMG, both ways.

Thanks to vervalkon (Tomba Club) for working out the instruction format.

A chunk holds one area's VRAM as rectangular shards, each compressed on its own. A shard is a stream
of instruction bytes:

    bits 7..3   amount, 0-31
    bits 2..0   how

`how` 0 means the next `amount` bytes are literal. Anything else copies `amount` bytes from earlier
in the output, starting this far back (magic = width * 2, one row):

    how  1  ->  1
    how  2  ->  magic
    how  3  ->  magic + 1
    how  4  ->  magic + 2
    how  5  ->  magic + 3
    how  6  ->  magic - 1
    how  7  ->  magic - 2

Copies may overlap what is being written, so they are made a byte at a time.

A copy must never read from before the start of the output: decompress() gives zeros there, but the
console gives whatever was in VRAM. compress() never writes one.
"""

import struct

# Longest run of one instruction (the amount field is 5 bits).
MAX_RUN = 31

# The seven copy distances, indexed by `how`. Entry 0 is the literal
# case and is never used as a distance.
_HOW_COUNT = 8


def distances(width):
    """The copy distance each `how` selects, for a shard of this width.

    Index 0 is the literal instruction and is None."""
    magic = width * 2
    return [None, 1, magic, magic + 1, magic + 2, magic + 3, magic - 1, magic - 2]


def decompress(data, offset, packed_size, width):
    """One shard's pixels, reading `packed_size` bytes from `offset`.

    `packed_size` is the space reserved for the shard, which can be larger than its data. Decoding
    stops after that many bytes.
    """
    back = distances(width)
    out = bytearray()
    pos = offset
    end = offset + packed_size
    while pos < end:
        control = data[pos]
        pos += 1
        amount = control >> 3
        how = control & 0x07
        if how == 0:
            out += data[pos : pos + amount]
            pos += amount
            continue
        start = len(out) - back[how]
        for i in range(amount):
            src = start + i
            out.append(out[src] if 0 <= src < len(out) else 0)
    return bytes(out)


def compress(pixels, width):
    """`pixels` as an instruction stream this module can decompress.

    At each position it takes the longest of the seven copies, or literals where no copy saves
    anything. A copy pays off from two bytes up.
    """
    back = distances(width)
    out = bytearray()
    literal = bytearray()
    size = len(pixels)
    pos = 0

    def flush():
        while literal:
            take = literal[:MAX_RUN]
            del literal[:MAX_RUN]
            out.append((len(take) << 3) | 0)
            out.extend(take)

    while pos < size:
        best_len = 0
        best_how = 0
        limit = min(MAX_RUN, size - pos)
        for how in range(1, _HOW_COUNT):
            src = pos - back[how]
            # Never before the start of the output. The disc never does
            # it, so what the console would make of it is unknown, and
            # the one time this emitted one the game read the VRAM that
            # was already there instead of the zero this module assumes.
            # It cost a palette its transparent entry and drew the model
            # with a bright green hole. See the header.
            if src < 0 or src >= pos:
                continue
            n = 0
            while n < limit:
                i = src + n
                byte = pixels[i] if 0 <= i < size else 0
                if i >= pos and i >= size:
                    break
                if byte != pixels[pos + n]:
                    break
                n += 1
            if n > best_len:
                best_len = n
                best_how = how

        if best_len >= 2:
            flush()
            out.append((best_len << 3) | best_how)
            pos += best_len
        else:
            literal.append(pixels[pos])
            pos += 1
            if len(literal) == MAX_RUN:
                flush()
    flush()
    return bytes(out)


def reads_before_start(packed, width):
    """Whether a stream copies from before the start of its own output.

    A shard must not do this - see the header. Checked for everything that is written, because the
    error is only visible in the game.
    """
    back = distances(width)
    pos = 0
    out = 0
    while pos < len(packed):
        control = packed[pos]
        pos += 1
        amount = control >> 3
        how = control & 0x07
        if how == 0:
            pos += amount
            out += amount
        else:
            if out - back[how] < 0:
                return True
            out += amount
    return False


def read_chunk_header(data):
    """(x, y, width, height, packed size) per shard, and where the
    shard data starts.

    The header is a count followed by that many 12-byte records, padded
    out to 0x800."""
    count = struct.unpack_from("<I", data, 0)[0]
    shards = [struct.unpack_from("<HHHHI", data, 4 + i * 12) for i in range(count)]
    return shards, 0x800


def decompress_chunk(data):
    """Every shard of an IMG chunk as (header, pixels)."""
    shards, pos = read_chunk_header(data)
    out = []
    for x, y, width, height, packed in shards:
        out.append(((x, y, width, height, packed), decompress(data, pos, packed, width)))
        pos += packed
    return out
