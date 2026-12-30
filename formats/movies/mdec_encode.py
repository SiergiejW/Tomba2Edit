"""Encodes pictures as version 2 MDEC frames, the reverse of formats/movies/mdec.py."""

import struct

import numpy as np
from formats.movies import mdec
from gui.i18n import tr as _tr

MAX_SCALE = 63
END = 0x1FF  # the DC value that ends a frame
_ESCAPE_BITS = 22
_MAX_LEVEL = 40

# [run][level] -> the code with a 0 sign bit, and its length with the sign; 0 needs an escape
_CODE = np.zeros((64, _MAX_LEVEL + 1), np.int64)
_LENGTH = np.zeros((64, _MAX_LEVEL + 1), np.int64)
for (_run, _level), (_code, _width) in zip(mdec._RUN_LEVEL, mdec._CODES):
    _CODE[_run, _level], _LENGTH[_run, _level] = _code << 1, _width + 1


def coefficients(rgb):
    """The DCT of a picture's blocks in stream order, as (blocks, 64) in zig-zag order."""
    height, width = rgb.shape[:2]
    if height % 16 or width % 16:
        raise mdec.MdecError(_tr("The picture's size must be a multiple of 16."))
    rows, columns = height // 16, width // 16
    r, g, b = (rgb[..., n].astype(np.float32) for n in range(3))
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b

    def tiles(plane, size):  # (column, row, size, size): macroblocks go down each column
        return plane.reshape(rows, size, columns, size).transpose(2, 0, 1, 3)

    def half(plane):
        return plane.reshape(rows * 8, 2, columns * 8, 2).mean(axis=(1, 3))

    pixels = np.empty((columns, rows, 6, 8, 8), np.float32)
    pixels[:, :, 0], pixels[:, :, 1] = tiles(half(cr), 8), tiles(half(cb), 8)
    luma = tiles(y, 16).reshape(columns, rows, 2, 8, 2, 8).transpose(0, 1, 2, 4, 3, 5)
    pixels[:, :, 2:6] = luma.reshape(columns, rows, 4, 8, 8)
    basis = mdec._BASIS.astype(np.float32)
    blocks = basis @ pixels.reshape(-1, 8, 8) @ basis.T
    return blocks.reshape(-1, 64)[:, mdec.ZIGZAG]


def _tokens(blocks, scale):
    """(dc of each block, block and run and level of each other coefficient) at a quantiser scale."""
    dc = np.clip(np.rint((blocks[:, 0] - 1024) / 2), -512, 510).astype(np.int64)
    size = np.abs(blocks[:, 1:]) * 8 / (scale * mdec.QUANT[mdec.ZIGZAG][1:])
    # Rounding a little down saves many small coefficients that are hardly visible.
    levels = np.minimum((size + 0.4).astype(np.int64), 511)
    block, place = np.nonzero(levels)
    before = np.concatenate(([-1], place[:-1]))
    before[np.concatenate(([True], block[1:] != block[:-1]))[: len(block)]] = -1
    value = levels[block, place]
    return dc, block, place - before[: len(place)] - 1, np.where(blocks[:, 1:][block, place] < 0, -value, value)


def _codes(run, level):
    """(code, length) of each coefficient."""
    size = np.abs(level)
    short = np.minimum(size, _MAX_LEVEL)
    length = np.where(size <= _MAX_LEVEL, _LENGTH[run, short], 0)
    code = np.where(
        length > 0,
        _CODE[run, short] | (level < 0),
        1 << 16 | run << 10 | (level & 0x3FF),
    )
    return code, np.where(length > 0, length, _ESCAPE_BITS)


def _measure(blocks, scale):
    dc, block, run, level = _tokens(blocks, scale)
    code, length = _codes(run, level)
    bits = 12 * len(dc) + int(length.sum()) + 10
    words = 2 * len(dc) + len(block)
    return 8 + (bits + 31) // 32 * 4, words, (dc, block, code, length)


def _header_words(words):
    """The MDEC data size the header holds: 32-bit words, in blocks of 32."""
    return ((words + 1) // 2 + 31) // 32 * 32


def encode(rgb, room, most_words=0xFFFF):
    """A picture as a frame of at most `room` bytes, at the best quality that fits. `most_words` is
    the largest decoded size to allow, as frame headers give it."""
    blocks = coefficients(rgb)
    low, high, best = 1, MAX_SCALE, None
    while low <= high:
        scale = (low + high) // 2
        size, words, parts = _measure(blocks, scale)
        if size <= room and _header_words(words) <= most_words:
            best, high = (scale, words, parts), scale - 1
        else:
            low = scale + 1
    if best is None:
        raise mdec.MdecError(_tr("A frame has too much detail for its place on the disc."))
    scale, words, (dc, block, code, length) = best
    return struct.pack("<4H", _header_words(words), 0x3800, scale, 2) + _pack(dc, block, code, length)


def _pack(dc, block, code, length):
    count = np.bincount(block, minlength=len(dc)) + 2
    start = np.concatenate(([0], np.cumsum(count)[:-1]))
    total = int(count.sum())
    codes, lengths = np.full(total + 1, 2, np.int64), np.full(total + 1, 2, np.int64)  # 10: end of block
    codes[start], lengths[start] = dc & 0x3FF, 10
    inner = np.ones(total, bool)
    inner[start] = inner[start + count - 1] = False
    codes[:-1][inner], lengths[:-1][inner] = code, length
    codes[-1], lengths[-1] = END, 10
    ends = np.cumsum(lengths)
    token = np.repeat(np.arange(total + 1), lengths)
    shift = ends[token] - 1 - np.arange(ends[-1])
    bits = np.zeros((ends[-1] + 31) // 32 * 32, np.uint8)
    bits[: ends[-1]] = codes[token] >> shift & 1
    return np.packbits(bits).view("<u2").byteswap().tobytes()
