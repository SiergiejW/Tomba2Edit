"""Where one piece of music ends and the next begins.

A channel of BGM.XA is not one song. Channel 1, for instance, is five of
them laid end to end across its 5,902 sectors, and playing the channel
whole runs them together. Nothing in the sectors themselves says where
the joins are: the subheaders carry one file number, one channel, one
coding byte and no flags from the first sector to the last, and the only
EOF bit in the file is on the very last sector. The audio is not marked
either - a join is roughly a sector of near-silence, but "near" is a
threshold, and picking one is guesswork.

The game does not guess, because it has a table. MAIN.EXE holds, for
each channel in turn, a list of (start, length) pairs in sectors as
16-bit words:

    channel 0   (0,1652) (1652,1659) (3311,703) (4014,1614) (5628,265)
    channel 1   (0,1656) (1656,1653) (3309,1589) (4898,730) (5628,274)
    ...

Each list begins at 0, each start is the previous start plus its length,
and the last one ends exactly on the number of audio sectors that
channel actually has - 5893 and 5902 for those two. Thirty-two tracks
across the eight channels, and every total closes.

That last property is what finds the table, rather than an address
hardcoded from one disc: the sector counts are read off the image first,
and the table is wherever in MAIN.EXE a run of pairs happens to
reproduce all eight of them. A wrong offset cannot survive that - it
would have to hit eight consecutive sums by accident.

DEMO.XA has no such table. Its channels hold one clip each and then pad
out with silence to a common length, so they are split on the padding
instead, which is exact: those sectors are all-zero ADPCM, not merely
quiet.
"""
import struct

import numpy as np

from formats.audio import xa
from gui.i18n import tr as _tr

PAIR = 4                # (start, length), two 16-bit words
PAD_RUN = 32            # silent sectors that mean padding, not a rest


def parse(exe, offset, counts):
    """Read one (start, length) list per channel, or None.

    `counts` is each channel's audio sector count, in channel order.
    Returns [[(start, length), ...], ...] only if every list starts at 0,
    runs without a gap or an overlap, and closes exactly on its count."""
    out = []
    for total in counts:
        tracks = []
        position = 0
        while position < total:
            if offset + PAIR > len(exe):
                return None
            start, length = struct.unpack_from("<HH", exe, offset)
            if start != position or length == 0:
                return None
            tracks.append((start, length))
            position += length
            offset += PAIR
        if position != total:
            return None
        out.append(tracks)
    return out


def parse_loose(exe, offset, counts):
    """The same lists where a track may stop short of the next one's
    start - which is what this editor leaves behind when a replaced
    piece of music is shorter than the one it replaced (see
    formats/audio/music_edit.py). The starts still say where each slot
    is; only the sums no longer close, so more is asked of the shape:
    most channels hold several tracks and their last one starts well in."""
    out = []
    for n, total in enumerate(counts):
        tracks, end = [], 0
        while True:
            if offset + PAIR > len(exe):
                return None
            start, length = struct.unpack_from("<HH", exe, offset)
            if tracks and start == 0:
                break                           # the next channel's list
            if (not tracks and start) or length < 2 or start < end or start + length > total:
                if tracks and n == len(counts) - 1:
                    break                       # whatever follows the table
                return None
            tracks.append((start, length))
            end = start + length
            offset += PAIR
        out.append(tracks)
    several = [t for t, total in zip(out, counts) if len(t) > 1 and t[-1][0] >= total // 4]
    return out if len(several) * 2 >= len(counts) else None


FIXED, ROW = 0x85C, 5      # the Japanese game and the first prototype: five pairs a channel, unused ones zero


def parse_fixed(exe, counts):
    """The lists of a build that keeps them in fixed rows, or None. A replaced
    piece may be shorter than its slot, so the starts are what is checked."""
    if len(counts) != 8 or FIXED + 8 * ROW * PAIR > len(exe):
        return None
    out = []
    for n, total in enumerate(counts):
        row = list(struct.iter_unpack("<HH", exe[FIXED + n * ROW * PAIR:FIXED + (n + 1) * ROW * PAIR]))
        used = [pair for pair in row if pair[1]]
        ends = [start for start, _length in used[1:]] + [total]
        if (not used or used[0][0] or row[:len(used)] != used
                or any(start + length > end for (start, length), end in zip(used, ends))):
            return None
        out.append(used)
    return out if sum(map(len, out)) > len(out) else None


def _starts(exe, counts):
    """The offsets a table can be at: its first track starts at 0 and is no longer than its channel."""
    if not counts:
        return range(0, len(exe) - PAIR, 2)
    words = np.frombuffer(exe, "<u2", len(exe) // 2)
    fits = (words[:-1] == 0) & (words[1:] >= 1) & (words[1:] <= counts[0])
    return [int(n) * 2 for n in np.flatnonzero(fits) if n * 2 < len(exe) - PAIR]


def find_table(exe, counts):
    """(offset, tracks) for the first place the whole table parses -
    exactly if anywhere does, else as an edited one."""
    fixed = parse_fixed(exe, counts)
    if fixed is not None:
        return FIXED, fixed
    for reader in (parse, parse_loose):
        for offset in _starts(exe, counts):
            tracks = reader(exe, offset, counts)
            if tracks is not None:
                return offset, tracks
    return None


def slots(tracks, counts):
    """[[(start, length, room), ...], ...]: `room` is the sectors a track
    has to itself, up to where the next one starts - its length, unless
    it was shortened."""
    out = []
    for listed, total in zip(tracks, counts):
        ends = [start for start, _length in listed[1:]] + [total]
        out.append([(start, length, end - start) for (start, length), end in zip(listed, ends)])
    return out


class TableError(ValueError):
    """Raised when MAIN.EXE's track table is not where it was."""


def set_lengths(exe, lengths):
    """`exe` with new track lengths.

    `lengths` is {file offset of a (start, length) pair: (start, sectors)}.
    The game plays a track from its start to start + (length - 2) and,
    if the piece loops, seeks back to the start when the drive passes
    that (f_StartStreamedAudioTrack and f_RunStreamedAudioPlaybackWorker
    in the decomp) - so the length IS the loop point. The start is
    checked, not written: a table that moved is refused, not guessed at."""
    out = bytearray(exe)
    for at, (start, sectors) in lengths.items():
        if at + PAIR > len(out) or struct.unpack_from("<H", out, at)[0] != start:
            raise TableError(_tr("MAIN.EXE's music table is not where it was when the music was replaced."))
        struct.pack_into("<H", out, at + 2, sectors)
    return bytes(out)


def is_silent(payload):
    """True if every sample nibble in the sector is zero.

    Exact digital silence, which is what a channel pads with once its
    clip has finished - as opposed to quiet music, which this will not
    match. Only the 112 sample bytes of each group are looked at; the
    16-byte headers keep their filter and shift bytes even when there is
    nothing to decode."""
    for group in range(xa.GROUPS):
        base = group * xa.GROUP_LEN
        if any(payload[base + 16:base + xa.GROUP_LEN]):
            return False
    return True


def trim_padding(image, lba, indices):
    """Drop the padding a channel ends with.

    Cutting at the last sector that is not all-zero would stop too early:
    a channel's final sector is its EOF terminator and carries one stray
    sound group, a click rather than audio, and the sector before it
    sometimes carries another. So the cut is made at the start of the
    last long run of silence instead, and whatever follows that run goes
    with it.

    Long is PAD_RUN sectors, about 1.7 seconds. The threshold is on how
    many sectors are silent, not on how quiet they are - each one is
    exactly zero, and music does not contain seconds of digital zero."""
    run = 0
    for position in range(len(indices) - 1, -1, -1):
        image.seek((lba + indices[position]) * xa.SECTOR)
        raw = image.read(xa.SECTOR)
        silent = len(raw) == xa.SECTOR and is_silent(
            raw[xa.PAYLOAD:xa.PAYLOAD + xa.FORM2_LEN])
        if silent:
            run += 1
        elif run >= PAD_RUN:
            return indices[:position + 1]
        else:
            run = 0
    return indices[:0] if run >= PAD_RUN else indices


def pieces(image, lba, sectors, exe=None):
    """The pieces of music in one XA file, as dicts:

        channel, ordinal    which, as the disc numbers them
        indices             the sectors the game plays, for xa.decode_channel
        room                every sector the track has to itself - what a
                            replacement may fill
        entry               where MAIN.EXE keeps this track's (start, length)
                            pair, as a file offset - or None where there
                            is no table, and so no length to change

    With a table the channels are split into their tracks; without one
    each channel is a single piece with its trailing padding removed."""
    chans = xa.channel_map(image, lba, sectors)
    order = sorted(chans)
    counts = [len(chans[key]) for key in order]

    tracks = None
    if exe:
        found = find_table(exe, counts)
        if found:
            at, tracks = found[0], slots(found[1], counts)
            fixed = at == FIXED

    out = []
    for n, key in enumerate(order):
        indices = chans[key]
        channel = key[1]
        if tracks is None:
            kept = trim_padding(image, lba, indices)
            out.append(dict(channel=channel, ordinal=0, indices=kept, room=indices, entry=None, start=0))
            continue
        if fixed:
            at = FIXED + n * ROW * PAIR
        for ordinal, (start, length, room) in enumerate(tracks[n]):
            out.append(dict(channel=channel, ordinal=ordinal, indices=indices[start:start + length],
                            room=indices[start:start + room], entry=at, start=start))
            at += PAIR
    return out


def split(image, lba, sectors, exe=None):
    """[(channel, ordinal, indices)] - pieces(), for what only plays them."""
    return [(p["channel"], p["ordinal"], p["indices"]) for p in pieces(image, lba, sectors, exe)]
