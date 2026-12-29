"""A sequence as editable notes, and back again.

Notes have an absolute tick and a length. Every other event is kept beside them at its own tick, so
program changes, loops and tempo stay where they were.

Note-offs are written as note-on with velocity zero, like the game's own sequences. That lets
running status save a byte per event, which matters because space is tight.
"""

NOTE_OFF = 0x80
NOTE_ON = 0x90


class Note:
    """One note, in ticks."""

    __slots__ = ("tick", "length", "channel", "key", "velocity")

    def __init__(self, tick, length, channel, key, velocity):
        self.tick = tick
        self.length = max(1, length)
        self.channel = channel
        self.key = key
        self.velocity = velocity

    def __repr__(self):
        return (
            f"Note(tick={self.tick}, length={self.length}, "
            f"ch={self.channel}, key={self.key}, vel={self.velocity})"
        )

    def copy(self):
        return Note(self.tick, self.length, self.channel, self.key, self.velocity)

    def as_tuple(self):
        return (self.tick, self.length, self.channel, self.key, self.velocity)


def to_notes(events):
    """(notes, others) from seq.events' output.

    `others` is [(tick, status, a, b)], all events that are not notes. A note that is still on at
    the end is closed there.
    """
    notes, others = [], []
    open_notes = {}
    tick = 0
    for delta, status, a, b in events:
        tick += delta
        kind = status & 0xF0
        if status == 0xFF:
            others.append((tick, status, a, b))
            continue
        channel = status & 0x0F
        if kind == NOTE_ON and b:
            # A second note-on for a sounding key ends the first note, as on the hardware. On the
            # same tick it is the same note struck twice (slot 2 on the US disc does this) and
            # counts as one, because a note of length zero could not be written back.
            previous = open_notes.get((channel, a))
            if previous is not None and previous.tick == tick:
                previous.velocity = b
                continue
            if previous is not None:
                open_notes.pop((channel, a))
                previous.length = max(1, tick - previous.tick)
            note = Note(tick, 1, channel, a, b)
            notes.append(note)
            open_notes[(channel, a)] = note
        elif kind in (NOTE_OFF, NOTE_ON):
            note = open_notes.pop((channel, a), None)
            if note is not None:
                note.length = max(1, tick - note.tick)
        else:
            others.append((tick, status, a, b))
    for note in open_notes.values():
        note.length = max(1, tick - note.tick)
    notes.sort(key=lambda n: (n.tick, n.channel, n.key))
    return notes, others


def to_events(notes, others):
    """Back to [(delta, status, a, b)], sorted and re-delta'd."""
    timed = []
    for tick, status, a, b in others:
        # Order 1: channel events (program change, volume, loop marker) are placed before the notes
        # of the same tick.
        timed.append((tick, 1, status, a, b))
    for note in notes:
        timed.append((note.tick, 2, NOTE_ON | note.channel & 0x0F, note.key, note.velocity))
        # Order 0: a note ending at the same tick another starts must
        # come first, or the new one is cut short by the old one's off.
        timed.append((note.tick + max(1, note.length), 0, NOTE_ON | note.channel & 0x0F, note.key, 0))
    timed.sort(key=lambda item: (item[0], item[1]))

    out, last = [], 0
    for tick, _order, status, a, b in timed:
        out.append((tick - last, status, a, b))
        last = tick
    return out


def span(notes, others=()):
    """The last tick anything happens on."""
    end = 0
    for note in notes:
        end = max(end, note.tick + note.length)
    for tick, *_rest in others:
        end = max(end, tick)
    return end


def timeline(events, resolution, tempo):
    """[(seconds, tick)] as the sequence actually plays.

    The tempo can change part way, and a loop sends the tick back while the seconds go on. Both are
    followed the same way as in seq.perform, so the playhead stays with the sound.
    """
    from formats.audio.music import seq

    per_tick = tempo / 1e6 / max(1, resolution)
    out = [(0.0, 0)]
    time, tick, i = 0.0, 0, 0
    nrpn = None
    loop_at = loop_tick = None
    loop_left, passes = 0, 1
    while i < len(events) and time < seq.MAX_SECONDS:
        delta, status, a, b = events[i]
        i += 1
        time += delta * per_tick
        tick += delta
        if status == 0xFF:
            per_tick = a / 1e6 / max(1, resolution)
        elif status & 0xF0 == 0xB0:
            if a == 99:
                nrpn = b
                if b == seq.LOOP_END and loop_at is not None:
                    jumped = False
                    if loop_left in seq.FOREVER:
                        if passes < seq.LOOP_PASSES:
                            passes += 1
                            jumped = True
                        else:
                            break
                    elif loop_left > 1:
                        loop_left -= 1
                        jumped = True
                    if jumped:
                        out.append((time, tick))
                        i, tick = loop_at, loop_tick
                        out.append((time, tick))
                        continue
            elif a == 6 and nrpn == seq.LOOP_START:
                loop_at, loop_tick, loop_left, nrpn = i, tick, b, None
        out.append((time, tick))
    return out


def tick_at(points, seconds):
    """Where the playhead belongs at `seconds`, from timeline()."""
    if not points:
        return 0
    low, high = 0, len(points) - 1
    if seconds <= points[0][0]:
        return points[0][1]
    if seconds >= points[high][0]:
        return points[high][1]
    while low < high - 1:
        middle = (low + high) // 2
        if points[middle][0] <= seconds:
            low = middle
        else:
            high = middle
    (t0, k0), (t1, k1) = points[low], points[high]
    if t1 <= t0 or k1 < k0:
        return k0
    return int(k0 + (k1 - k0) * (seconds - t0) / (t1 - t0))


def seconds_at(points, tick):
    """The first moment when the sequence reaches `tick`, for seeking."""
    for seconds, where in points:
        if where >= tick:
            return seconds
    return points[-1][0] if points else 0.0


def channels_used(notes):
    return sorted({note.channel for note in notes})


def key_range(notes, pad=2):
    """(lowest, highest) key to show, with a small margin."""
    if not notes:
        return 48, 72
    low = min(note.key for note in notes)
    high = max(note.key for note in notes)
    if high - low < 11:
        middle = (low + high) // 2
        low, high = middle - 6, middle + 6
    return max(0, low - pad), min(127, high + pad)
