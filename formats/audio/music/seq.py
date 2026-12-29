"""Reads and plays the sequenced music in TOMBA2.SND and the overlays.

TOMBA2.SND opens with u16 sector numbers: where each area's part starts, after the resident one. The
resident part holds ten SEQs, the effects VAB and the music VAB, with the offsets in its last
sector. Each area's part is its own VAB.

Sounds 0x70-0x79 play slots 2-13, the pause menu uses 0 and 1, GAME.BIN 8 and 9. Slots 10-12 are
filled per area: A05, A0A-A0F and A0K have SEQs of their own on the music VAB, A0L on its area's
VAB.

A SEQ is "pQES", a version, then big-endian: resolution (u16), tempo in microseconds per quarter (3
bytes), rhythm (2 bytes) and one MIDI track. NRPN 20 and 30 mark a loop's start and end; the count
is 0 or 127 for ever.
"""

import struct
from dataclasses import dataclass

import numpy as np

from formats.audio.sounds import sfx, spu
from gui.i18n import N_

MAGIC = b"pQES"
HEADER = 15
SECTOR = 0x800
RATE = 44100  # the SPU's; a tone at its centre note plays at it
RESIDENT_SEQS = 10
# Resident SEQ offsets are listed in this slot order.
RESIDENT_ORDER = (3, 2, 1, 0, 4, 5, 6, 7, 8, 9)
MUSIC_BANK = 1  # sfx.find_banks order: effects, music, one per area
FIRST_AREA_BANK = 2
LOOP_START, LOOP_END = 20, 30
FOREVER = (0, 127)
LOOP_PASSES = 2  # how often an endless loop is played through
RELEASE_LIMIT = 3.0  # seconds a released note may ring on
MAX_SECONDS = 600.0

RESIDENT_USES = {
    0: N_("Pause menu opens"),
    1: N_("Pause menu closes"),
    2: N_("Event discovered"),
    3: N_("Event cleared"),
    4: N_("Sound 0x72: windmill cutscene"),
    5: N_("Sound 0x73: scripted"),
    6: N_("Sound 0x74: Let's make a pot"),
    7: N_("Sound 0x75: scripted"),
    8: N_("Game start"),
    9: N_("Loading between areas"),
}
AREA_USES = {
    10: N_("Sound 0x76/0x7A: area"),
    11: N_("Sound 0x77/0x7B: area"),
    12: N_("Sound 0x78/0x7C: area"),
}

# f_OpenSequencedMusicSlot's calls in the overlays: SEQ address -> slot.
OVERLAY_SLOTS = {
    "A05": {0x801406AC: 11, 0x80140508: 12},
    "A0A": {0x801271F4: 10},
    "A0B": {0x801246AC: 10},
    "A0C": {0x801261E0: 10},
    "A0D": {0x80125160: 10},
    "A0E": {0x80125474: 10},
    "A0F": {0x80129134: 10},
    "A0K": {0x8011D5D0: 12, 0x8011D774: 11},
    "A0L": {0x801179E0: 10, 0x80118AA8: 11, 0x80119AA0: 12},
}
# Overlays whose SEQs play on their own area's VAB, by area number.
AREA_VAB = {"A0L": 0x15}


@dataclass
class Tone:
    volume: int
    pan: int
    center: int
    shift: int
    low: int
    high: int
    bend_down: int
    bend_up: int
    adsr1: int
    adsr2: int
    program: int
    vag: int


def resident(snd):
    """[(slot, offset)] of the SEQs in TOMBA2.SND."""
    span = struct.unpack_from("<H", snd, 0)[0]
    offsets = struct.unpack_from(f"<{RESIDENT_SEQS}I", snd, (span - 1) * SECTOR)
    return sorted((slot, at) for slot, at in zip(RESIDENT_ORDER, offsets) if snd[at : at + 4] == MAGIC)


def overlay(name, data, build=None):
    """[(slot or None, offset)] of the SEQs in an overlay."""
    from game.builds import game_build

    build = build or game_build.current()
    name = name.upper()[:3]
    known = {build.overlay(name, at): slot for at, slot in OVERLAY_SLOTS.get(name, {}).items()}
    out, at = [], data.find(MAGIC)
    while at >= 0:
        out.append((known.get(build.overlay_base + at), at))
        at = data.find(MAGIC, at + 4)
    return out


def bank_for(name):
    """The sfx bank an overlay's SEQs play on."""
    area = AREA_VAB.get(name.upper()[:3])
    return MUSIC_BANK if area is None else FIRST_AREA_BANK + area


def header(data, at):
    """(ticks per quarter, microseconds per quarter)."""
    resolution = struct.unpack_from(">H", data, at + 8)[0]
    return resolution or 480, int.from_bytes(data[at + 10 : at + 13], "big") or 500000


def events(data, at):
    """[(delta ticks, status, a, b)] up to the end of the track."""
    out, pos, running, end = [], at + HEADER, 0, len(data)
    while pos < end:
        delta = 0
        while pos < end:
            byte = data[pos]
            pos += 1
            delta = delta << 7 | byte & 0x7F
            if not byte & 0x80:
                break
        if pos >= end:
            break
        status = data[pos]
        if status & 0x80:
            pos += 1
            if status < 0xF0:
                running = status
        else:
            status = running
        if status == 0xFF:
            kind = data[pos] if pos < end else 0x2F
            if kind != 0x51:
                break
            out.append((delta, 0xFF, int.from_bytes(data[pos + 1 : pos + 4], "big"), 0))
            pos += 4
            continue
        if not status:
            break
        if status & 0xF0 in (0xC0, 0xD0):
            out.append((delta, status, data[pos], 0))
            pos += 1
        else:
            out.append((delta, status, data[pos], data[pos + 1] if pos + 1 < end else 0))
            pos += 2
    return out


def length(data, at):
    """How many bytes the SEQ at `at` actually occupies.

    The distance to the next SEQ is not the same thing: they are laid
    out with slack between them, and repacking against that slack would
    spend a budget on padding. This walks the track the way events()
    does and stops after the end marker."""
    pos, running, end = at + HEADER, 0, len(data)
    while pos < end:
        while pos < end:
            byte = data[pos]
            pos += 1
            if not byte & 0x80:
                break
        if pos >= end:
            break
        status = data[pos]
        if status & 0x80:
            pos += 1
            if status < 0xF0:
                running = status
        else:
            status = running
        if status == 0xFF:
            kind = data[pos] if pos < end else 0x2F
            if kind != 0x51:
                # End of track: the marker and its length byte.
                return min(end, pos + 2) - at
            pos += 4
            continue
        if not status:
            break
        pos += 1 if status & 0xF0 in (0xC0, 0xD0) else 2
    return min(pos, end) - at


def instruments(snd, bank):
    """{program: (volume, pan, [Tone])} of one VAB. Each program with tones
    has a block of 16 VagAtr after the program table, in program order."""
    base = sfx.find_banks(snd)[bank]["offset"]
    count = struct.unpack_from("<H", snd, base + 18)[0]
    programs = base + sfx.HEADER
    tones = programs + sfx.PROGRAM_TABLE
    out, block = {}, 0
    for program in range(128):
        entry = programs + program * 16
        used = snd[entry]
        if not used:
            continue
        if block >= count:
            break
        found = []
        for t in range(min(used, 16)):
            (
                _prior,
                _mode,
                volume,
                pan,
                center,
                shift,
                low,
                high,
                _vw,
                _vt,
                _pw,
                _pt,
                down,
                up,
                _r1,
                _r2,
                adsr1,
                adsr2,
                prog,
                vag,
            ) = struct.unpack_from("<16BHHhh", snd, tones + block * sfx.TONE_TABLE + t * 32)
            if vag > 0:
                found.append(Tone(volume, pan, center, shift, low, high, down, up, adsr1, adsr2, prog, vag))
        out[program] = (snd[entry + 1], snd[entry + 4], found)
        block += 1
    return out


def note_pitch(key, tone):
    """The pitch register at key-on (libsnd's note2pitch, 0x800943C0): no bend
    yet, and a tone shift above 127 counts as 127."""
    return sfx.pitch_register(key, 0, tone.center, min(tone.shift, 127))


def bent_pitch(key, bend, tone):
    """The pitch register after a bend byte (libsnd's _SsVmPBVoice, 0x800950E0)."""
    offset, fine = bend - 64, 0
    if offset > 0:
        semitones, rest = divmod(offset * tone.bend_up, 63)
        key, fine = key + semitones, rest * 2
    elif offset < 0:
        total = offset * tone.bend_down
        semitones = int(total / 64)
        key, fine = key + semitones - 1, (total - semitones * 64) * 2 + 127
    return sfx.pitch_register(key, fine, tone.center, tone.shift)


def perform(data, at):
    """([start s, end s, key, velocity, channel state, bends], length s) for
    every note the SEQ plays - an endless loop LOOP_PASSES times. `bends` is
    [(s, value)] of the pitch bends that reach the note while it sounds. The
    state's "changes" are [(s, volume, pan, expression)] set while it does."""
    resolution, tempo = header(data, at)
    track = events(data, at)
    channels = [{"program": 0, "volume": 127, "expression": None, "pan": 64} for _ in range(16)]
    per_tick = tempo / 1e6 / resolution
    notes, sounding = [], {}
    time, i, nrpn = 0.0, 0, None
    loop_at, loop_left, passes = None, 0, 1
    while i < len(track) and time < MAX_SECONDS:
        delta, status, a, b = track[i]
        i += 1
        time += delta * per_tick
        kind, channel = status & 0xF0, status & 0x0F
        state = channels[channel]
        if status == 0xFF:
            per_tick = a / 1e6 / resolution
        elif kind == 0x90 and b:
            # A repeated note adds a voice; one note-off releases them all.
            note = [time, None, a, b, dict(state, changes=[]), []]
            notes.append(note)
            sounding.setdefault((state["program"], a), []).append(note)
        elif kind == 0x80 or kind == 0x90:
            for note in sounding.pop((state["program"], a), ()):
                note[1] = time
        elif kind == 0xB0:
            if a == 99:
                nrpn = b
                if b == LOOP_END and loop_at is not None:
                    if loop_left in FOREVER:
                        if passes < LOOP_PASSES:
                            passes += 1
                            i = loop_at
                        else:
                            break
                    elif loop_left > 1:
                        loop_left -= 1
                        i = loop_at
            elif a == 6 and nrpn == LOOP_START:
                loop_at, loop_left, nrpn = i, b, None
            elif a in (7, 10, 11):
                state[{7: "volume", 10: "pan", 11: "expression"}[a]] = b
                # libsnd rewrites the sounding voices of the program too.
                for group in sounding.values():
                    for note in group:
                        if note[4]["program"] == state["program"]:
                            note[4]["changes"].append(
                                (time, state["volume"], state["pan"], state["expression"])
                            )
        elif kind == 0xC0:
            state["program"] = a
        elif kind == 0xE0:
            # libsnd reads only the high byte, and moves every sounding
            # voice of the channel's program.
            for group in sounding.values():
                for note in group:
                    if note[4]["program"] == state["program"]:
                        note[5].append((time, b))
    for group in sounding.values():
        for note in group:
            note[1] = time
    return notes, time


def played(data, at, snd, bank):
    """{(bank, vag)} of the waveforms the SEQ sounds."""
    programs = instruments(snd, bank)
    notes, _length = perform(data, at)
    return {
        (bank, tone.vag)
        for _s, _e, key, _v, state, _b in notes
        for tone in programs.get(state["program"], (0, 0, ()))[2]
        if tone.low <= key <= tone.high
    }


def note_volumes(velocity, channel_volume, pan, expression, vab_volume, program, tone):
    """The voice volume registers of a music note (_SsVmKeyOn, then
    _SsVmKeyOnNow): as for an effect, then the channel's pan, then squared.
    CC11 replaces the program's volume."""
    level = velocity * channel_volume // 127
    volume = program[0] if expression is None else expression
    left, right = spu.effect_volumes(level, vab_volume, (volume, program[1]), tone)
    if pan < 64:
        right = right * pan // 63
    else:
        left = left * (127 - pan) // 63
    return left * left // 0x3FFF, right * right // 0x3FFF


def render(data, at, snd, bank, notes=None, only=None, reverb=True):
    """(stereo float32 (n, 2), {(bank, vag) played}) for the SEQ at `at`, as
    the console plays it with the music option at its maximum. Given `notes`
    they are played instead, `only` limits them to one waveform, and without
    `reverb` they stay dry."""
    if notes is None:
        notes, _length = perform(data, at)
    programs = instruments(snd, bank)
    start_of_bank = sfx.find_banks(snd)[bank]["offset"]
    vab_volume = snd[start_of_bank + 24]
    where = {(b, v): (o, s) for b, v, o, s in sfx.samples(snd)}
    reverbed = _reverb_tones(snd, bank) if reverb else ()
    cache, voices, used, pieces, length = {}, {}, set(), [], 0
    for start, end, key, velocity, state, bends in notes:
        volume, pan, tones = programs.get(state["program"], (127, 64, ()))
        for tone in tones:
            if (
                not tone.low <= key <= tone.high
                or (bank, tone.vag) not in where
                or only not in (None, tone.vag)
            ):
                continue
            offset, size = where[(bank, tone.vag)]
            held = int((end - start) * RATE)
            looped = sfx.loops(snd, offset, size)
            pitch = note_pitch(key, tone)
            if bends:
                pitch = np.full(held + int(RELEASE_LIMIT * RATE), pitch, dtype=np.int64)
                for when, bend in bends:
                    pitch[int((when - start) * RATE) :] = bent_pitch(key, bend, tone)
            count = held + int(RELEASE_LIMIT * RATE)
            if not looped:
                count = min(count, sfx.length(size) * 0x1000 // max(1, int(np.min(pitch))) + 1)
            need = (int(np.sum(pitch[:count])) if bends else count * pitch) // 0x1000 + 1
            if len(cache.get(tone.vag, ())) < need and (looped or tone.vag not in cache):
                cache[tone.vag] = spu.waveform(snd, offset, size, need)
            # Music repeats itself: the same note is only worked out once.
            same = None if bends else (tone.vag, pitch, tone.adsr1, tone.adsr2, held)
            mono = voices.get(same)
            if mono is None:
                mono = spu.voice(cache[tone.vag][:need], pitch, tone.adsr1, tone.adsr2, held, count)
                if same:
                    voices[same] = mono
            if not len(mono):
                continue
            sound = np.empty((len(mono), 2), dtype=np.int32)
            states = [(start, state["volume"], state["pan"], state["expression"])]
            for when, channel_volume, channel_pan, expression in states + state["changes"]:
                registers = note_volumes(
                    velocity,
                    channel_volume,
                    channel_pan,
                    expression,
                    vab_volume,
                    (volume, pan),
                    (tone.volume, tone.pan),
                )
                since = int((when - start) * RATE)
                for side in (0, 1):
                    sound[since:, side] = mono[since:] * (2 * registers[side]) >> 15
            first = int(start * RATE)
            pieces.append((first, sound, tone.vag in reverbed))
            length = max(length, first + len(sound))
            used.add((bank, tone.vag))
    if not pieces:
        return np.zeros((0, 2), dtype=np.float32), used
    length += int(spu.TAIL_SECONDS * RATE)
    dry = np.zeros((length, 2), dtype=np.int64)
    wet = np.zeros((length, 2), dtype=np.int64) if any(p[2] for p in pieces) else None
    for first, sound, wetted in pieces:
        dry[first : first + len(sound)] += sound
        if wetted:
            wet[first : first + len(sound)] += sound
    out = spu.mix(dry, wet)
    audible = np.flatnonzero(np.abs(out).max(axis=1) > 1)
    out = out[: audible[-1] + 1 if len(audible) else 0]
    return out.astype(np.float32) / 32768.0, used


def _reverb_tones(snd, bank):
    """The waveforms of a bank whose tone sends them through reverb."""
    base = sfx.find_banks(snd)[bank]["offset"]
    count = struct.unpack_from("<H", snd, base + 18)[0]
    tones = base + sfx.HEADER + sfx.PROGRAM_TABLE
    out = set()
    for n in range(count * 16):
        at = tones + n * 32
        if snd[at + 1] & spu.TONE_REVERB:
            out.add(struct.unpack_from("<h", snd, at + 22)[0])
    return out


def pcm(stereo):
    """Interleaved 16-bit little-endian PCM bytes."""
    return (np.clip(stereo, -1.0, 1.0) * 32767).astype("<i2").tobytes()
