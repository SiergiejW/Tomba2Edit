"""Converts Sony SEQ music to a Standard MIDI File and back.

After its header a SEQ is already one MIDI track, so only the tempo and resolution need converting.
Two details:

    loops      are NRPN 20 and 30, which survive the trip. The export can add a marker
               beside each one for reading; the import ignores markers
    programs   index the game's sound bank, not General MIDI, so the file sounds wrong
               elsewhere until its instruments are replaced

The resolution must stay the same. A file saved with another division is rejected.
"""

import struct

from formats.audio.music import seq
from gui.i18n import tr as _tr

MTHD = b"MThd"
MTRK = b"MTrk"
TEMPO_META = 0x51
MARKER_META = 0x06
END_META = 0x2F

LOOP_MARKERS = {seq.LOOP_START: "loop start", seq.LOOP_END: "loop end"}
# NRPN used for loop markers. CC 99 selects the parameter, and its value is the marker type.
NRPN_MSB = 99


class MidiError(ValueError):
    """Raised when a file isn't a MIDI this can use."""


def _vlq(value):
    """A MIDI variable-length quantity."""
    out = bytearray([value & 0x7F])
    value >>= 7
    while value:
        out.insert(0, 0x80 | value & 0x7F)
        value >>= 7
    return bytes(out)


def _chunk(tag, payload):
    return tag + struct.pack(">I", len(payload)) + payload


def from_seq(data, at, markers=True):
    """One SEQ at `at` as a format-0 Standard MIDI File.

    Every event is written with an explicit status byte instead of running status, for compatibility
    with other programs.
    """
    resolution, microseconds = seq.header(data, at)
    events = seq.events(data, at)

    track = bytearray()
    # The SEQ header's tempo is the starting tempo; a SEQ can change it
    # later with its own FF 51, which comes through as an event below.
    track += _vlq(0) + bytes((0xFF, TEMPO_META, 3))
    track += microseconds.to_bytes(3, "big")

    for delta, status, a, b in events:
        if status == 0xFF:
            track += _vlq(delta) + bytes((0xFF, TEMPO_META, 3))
            track += int(a).to_bytes(3, "big")
            continue
        if markers and status & 0xF0 == 0xB0 and a == NRPN_MSB and b in LOOP_MARKERS:
            # Written at the same delta, so the marker lands exactly on
            # the event it describes and the event itself still gets
            # its full delta from the one before.
            name = LOOP_MARKERS[b].encode("ascii")
            track += _vlq(delta) + bytes((0xFF, MARKER_META, len(name)))
            track += name
            delta = 0
        track += _vlq(delta) + bytes((status, a))
        if status & 0xF0 not in (0xC0, 0xD0):
            track += bytes((b,))

    track += _vlq(0) + bytes((0xFF, END_META, 0))
    head = struct.pack(">HHH", 0, 1, resolution)
    return _chunk(MTHD, head) + _chunk(MTRK, bytes(track))


# ----------------------------------------------------------------------
# Reading one back
# ----------------------------------------------------------------------


def _read_chunks(blob):
    at, out = 0, []
    while at + 8 <= len(blob):
        tag = blob[at : at + 4]
        size = struct.unpack_from(">I", blob, at + 4)[0]
        out.append((tag, blob[at + 8 : at + 8 + size]))
        at += 8 + size
    return out


def read(blob):
    """(resolution, [(delta, status, a, b)]) from a MIDI file.

    Tempo is returned as seq's 0xFF event, so that both event streams have the same form. Other meta
    events, such as markers, are dropped, because the game does not support them.
    """
    chunks = _read_chunks(blob)
    if not chunks or chunks[0][0] != MTHD or len(chunks[0][1]) < 6:
        raise MidiError(_tr("This isn't a MIDI file: it has no MThd header."))
    fmt, tracks, division = struct.unpack_from(">HHH", chunks[0][1], 0)
    if division & 0x8000:
        raise MidiError(
            _tr(
                "This file uses SMPTE frames instead of ticks per beat, which a SEQ does not "
                "support."
            )
        )

    merged = []
    for tag, payload in chunks[1:]:
        if tag != MTRK:
            continue
        merged.extend(_track_events(payload))
        if fmt == 0:
            break
    if fmt == 1 and tracks > 1 and len([t for t, _ in chunks[1:] if t == MTRK]) > 1:
        raise MidiError(
            _tr(
                "This is a multi-track MIDI file. A SEQ holds exactly one "
                "track, so save it as format 0 (a single merged track) first."
            )
        )
    return division, merged


def _track_events(payload):
    # `pending` is the delta time of dropped events (markers, track names and others the game does
    # not support). It is added to the next event that is kept.
    out, pos, running, pending = [], 0, 0, 0
    end = len(payload)
    while pos < end:
        delta = 0
        while pos < end:
            byte = payload[pos]
            pos += 1
            delta = delta << 7 | byte & 0x7F
            if not byte & 0x80:
                break
        if pos >= end:
            break
        status = payload[pos]
        if status & 0x80:
            pos += 1
            if status < 0xF0:
                running = status
        else:
            status = running
        if status == 0xFF:
            kind = payload[pos]
            pos += 1
            size, shift = 0, 0
            while pos < end:
                byte = payload[pos]
                pos += 1
                size = size << 7 | byte & 0x7F
                shift += 1
                if not byte & 0x80:
                    break
            body = payload[pos : pos + size]
            pos += size
            if kind == TEMPO_META and size == 3:
                out.append((delta + pending, 0xFF, int.from_bytes(body, "big"), 0))
                pending = 0
            elif kind == END_META:
                break
            else:
                pending += delta
            continue
        if status in (0xF0, 0xF7):
            size = 0
            while pos < end:
                byte = payload[pos]
                pos += 1
                size = size << 7 | byte & 0x7F
                if not byte & 0x80:
                    break
            pos += size
            pending += delta
            continue
        if not status:
            break
        if status & 0xF0 in (0xC0, 0xD0):
            out.append((delta + pending, status, payload[pos], 0))
            pos += 1
        else:
            out.append((delta + pending, status, payload[pos], payload[pos + 1] if pos + 1 < end else 0))
            pos += 2
        pending = 0
    return out


def to_seq(blob, resolution=None):
    """A MIDI file as SEQ bytes, ready to go back on the disc.

    `resolution` is what the SEQ being replaced used; the file has to
    match it, because a delta means a different length of time at a
    different division and nothing here can retime the music safely."""
    division, events = read(blob)
    if resolution is not None and division != resolution:
        raise MidiError(
            _tr(
                "This file is {0} ticks per beat and the music it replaces is {1}. Set the "
                "sequencer's division to {2} and save it again. Converting it here would change "
                "the timing of the music."
            ).format(division, resolution, resolution)
        )

    return events_to_seq(events, division)


def events_to_seq(events, resolution, microseconds=None):
    """[(delta, status, a, b)] as SEQ bytes.

    Same event format as in seq.events and seq_notes, so the piano roll and a MIDI import use the
    same code, including running status, which is needed to stay within the byte limit.
    """
    if microseconds is None:
        microseconds = 500000
    body = bytearray()
    # Uses running status, because the sequences share a fixed region. On the US disc the ten
    # sequences fill it completely. Explicit status bytes would add a few hundred bytes to a long
    # piece.
    running = None
    for delta, status, a, b in events:
        if status == 0xFF:
            if not body:
                # A tempo event before the first note is stored in the SEQ header.
                microseconds = int(a)
                continue
            body += _vlq(delta) + bytes((0xFF, TEMPO_META, 3))
            body += int(a).to_bytes(3, "big")
            # A meta event clears it: the reader on the other side is
            # tracking the same thing and stops after one.
            running = None
            continue
        body += _vlq(delta)
        if status != running:
            body += bytes((status,))
            running = status
        body += bytes((a,))
        if status & 0xF0 not in (0xC0, 0xD0):
            body += bytes((b,))

    # End of track. read() consumes the marker without reporting it, so it is added again here. It
    # is required: the next SEQ follows directly in TOMBA2.SND, and without the marker the player
    # would continue into it.
    body += _vlq(0) + bytes((0xFF, END_META, 0))

    out = bytearray(seq.MAGIC)
    out += b"\x00\x00\x00\x01"  # version
    out += struct.pack(">H", resolution)
    out += int(microseconds).to_bytes(3, "big")
    out += b"\x01\x02"  # rhythm, as the disc's
    return bytes(out + body)
