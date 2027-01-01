"""The music, voices and streamed songs that a preview plays, next to its sound effects.

A preview keeps what it plays as (tick, number, pitch, volume). The number is that of a sound effect, or
one of the tuples below:
    (MUSIC, slot)                a sequence, see formats/audio/music/seq.py
    (SONG, track)                a streamed song of BGM.XA
    (VOICE, channel, sectors)    a line of VOICE.XA
    (STORY, channel, sectors)    a clip of DEMO.XA
    (STOP, kind)                 ends what plays of MUSIC or of the streams (SONG)
    (LEVEL, handle)              sets the volume of a sound effect: left in `pitch`, right in `volume`
    (END, handle)                ends a sound effect"""

import math
import struct

import numpy as np

from game.builds import game_build
from psx.cpu import PASS

MUSIC, SONG, VOICE, STORY, STOP, LEVEL, END = 'Music', 'Song', 'Voice line', 'Story', 'Stop', 'Level', 'End'
STREAMS = SONG, VOICE, STORY
RATE, TICK = 44100, 1470  # samples in a second and in a tick
# Where the files start on the disc, in the scratchpad. The preview puts numbers there that tell them apart.
BASES = {0x1F80021C: (VOICE, 32), 0x1F800224: (SONG, 8), 0x1F800220: (STORY, 8)}  # with their channels
APART = 0x100000
PLAY_SEQUENCE, ACTIVE_SEQUENCE, STOP_SEQUENCE = 0x80090560, 0x800BED80, 0x80074E48
START_RANGE, START_SONG, QUEUE_SONG = 0x8001D2A8, 0x8001D364, 0x80075070
STOP_STREAM, REQUEST_STOP = 0x8001CF2C, 0x8001CF78
SONG_TABLES = 0x8001005C  # pointers to the (first sector, sectors) of each channel's songs
SONGS = 0xF0  # greater numbers are commands
SET_VOLUME, STOP_SOUND, STOP_SOUNDS = 0x8007496C, 0x80074AF0, 0x80074B44
KEY_ON, DEFINITIONS, SOUNDS = 0x80092660, 0x800A4D18, 128
CHANNELS = {0: 6, 1: 8, 2: 4, 3: 4, 4: 2}  # {group of sounds: how many of them play at once}
FADE = 132  # samples: where a sound is cut off, so that it does not click
HANDLE = 0xA500  # of the first sound that a preview plays


def label(number):
    """What was played, for the list of a preview's sounds."""
    if isinstance(number, int):
        return f'0x{number:02X}'
    return ' '.join(str(part) for part in number[:2])


def listen(world, add):
    """{address: hook} that report music and streams to `add(number)`. The game's own code still runs."""
    memory, main = world.mem, game_build.current().main
    for n, at in enumerate(BASES, 1):
        memory.write(at, 4, n * APART)
    kinds, playing = list(BASES.values()), set()

    def start(number):
        playing.add(number[0])
        add(number)

    def stop(kind, result):
        def hook(cpu):
            if playing & {MUSIC} if kind == MUSIC else playing & set(STREAMS):
                add((STOP, kind))
                playing.difference_update({MUSIC} if kind == MUSIC else STREAMS)
            return result
        return hook

    def sequence(cpu):
        start((MUSIC, memory.read(main(ACTIVE_SEQUENCE), 2)))
        return PASS

    def song(cpu):
        if cpu.r[4] & 0xFF < SONGS:
            start((SONG, cpu.r[4] & 0xFF))
        return PASS

    def stream(cpu):
        channel, first, last = cpu.r[4] & 0xFF, cpu.r[5], cpu.r[6]
        place = first // APART - 1
        if 0 <= place < len(kinds) and kinds[place][0] != SONG and last > first + 1:
            kind, channels = kinds[place]
            start((kind, channel, first % APART // channels, (last - first) // channels))
        return PASS

    hooks = {PLAY_SEQUENCE: sequence, START_SONG: song, QUEUE_SONG: song, START_RANGE: stream,
             STOP_SEQUENCE: stop(MUSIC, PASS), STOP_STREAM: stop(SONG, 0), REQUEST_STOP: stop(SONG, PASS)}
    return {main(at): hook for at, hook in hooks.items() if main(at)}


def after(before, hook):
    """`hook`, unless the one that was there before it answers for the routine."""
    def both(cpu):
        result = PASS if before is None else before(cpu)
        return hook(cpu) if result is PASS else result
    return both


def handles(world, add, play):
    """Hooks for the sounds that the code changes while they play. `play(cpu)` records one."""
    main, known = game_build.current().main, []

    def sound(cpu):
        play(cpu)
        known.append(HANDLE + len(known))
        return known[-1]

    def level(cpu):
        if cpu.r[4] in known:
            add((LEVEL, known.index(cpu.r[4])), *(min(max(_signed(cpu.r[n]), 0), 127) for n in (5, 6)))
        return int(cpu.r[4] in known)

    def end(cpu):
        if cpu.r[4] in known:
            add((END, known.index(cpu.r[4])))
        return 0

    def end_all(cpu):
        for n in range(len(known)):
            add((END, n))
        return 0

    def key_on(cpu):
        """A voice started without f_PlaySoundEffect: the first sound with the same instrument."""
        note = [value & 0xFF for value in (cpu.r[6], cpu.r[7], world.mem.read(cpu.r[29] + 16, 4))]
        at = main(DEFINITIONS)
        for number in range(SOUNDS):
            if list(world.mem.bytes(at + 8 * number + 2, 3)) == note:
                add(number)
                break
        return 0

    from game.simulation import actor_sim as sim
    hooks = {SET_VOLUME: level, STOP_SOUND: end, STOP_SOUNDS: end_all, KEY_ON: key_on}
    return {sim.PLAY_SOUND: sound, **{main(at): hook for at, hook in hooks.items() if main(at)}}


def _signed(value):
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def mix(snd, exe, overlay, area, events, ticks, image=None):
    """Stereo PCM with the game's calls at exact tick boundaries, including overlaps."""
    out, clips, sounds = np.zeros((ticks * TICK, 2)), {}, 0
    channels, playing, again = Channels(events), [], repeated(events)
    for tick, number, pitch, volume in events:
        if isinstance(number, tuple) and number[0] in (STOP, LEVEL, END):
            continue
        key = number, pitch, volume
        if key not in clips:
            clips[key] = _samples(snd, exe, overlay, area, *key, seconds=(ticks - tick) / 30, image=image)
        samples, start = clips[key], tick * TICK
        if getattr(samples, 'forever', False) and len(samples):
            samples = np.resize(samples, out[start:].shape)
        piece = np.array(samples[:len(out) - start], dtype=float).reshape(-1, 2)
        if isinstance(number, int):
            _shape(piece, start, sounds, events)
            group = _group(snd, exe, overlay, area, number)
            plays = group and (tick, number, pitch) not in again and channels.take(sounds, tick, *group, len(piece))
            sounds += 1
            if not plays:
                continue
            playing.append((start, piece))
            continue
        else:
            kind = MUSIC if number[0] == MUSIC else SONG  # one sequence and one stream play at a time
            following = [t for t, other, *_ in events if t > tick and isinstance(other, tuple)
                         and (other == (STOP, kind) or other[0] in ((MUSIC,) if kind == MUSIC else STREAMS))]
            if following:
                piece = piece[:(min(following) - tick) * TICK]
        out[start:start + len(piece)] += piece
    for n, (start, piece) in enumerate(playing):
        end = channels.ends[n]
        if end is not None:
            piece = _cut(piece, end * TICK - start)
        out[start:start + len(piece)] += piece
    return np.clip(out, -32768, 32767).astype('<i2').tobytes()


class Channels:
    """Which sounds play at once, as f_QueueSoundEffectVoice decides: each group has a few channels, and a new sound
    takes the one of the least important sound there, or of the oldest among equals."""

    def __init__(self, events):
        self.stopped = {number[1]: tick for tick, number, *_ in events if isinstance(number, tuple) and number[0] == END}
        self.groups, self.ends = {}, []  # the tick at which another sound cut each one off, or None

    def take(self, sound, tick, group, priority, length):
        """Whether the sound gets a channel. `length` is in samples."""
        slots = self.groups.setdefault(group, [None] * CHANNELS.get(group, 1))
        rank = lambda slot: (0, -1) if slot is None or slot[2] <= tick else (slot[1], slot[0])
        at = min(range(len(slots)), key=lambda n: rank(slots[n]))
        held, since = rank(slots[at])
        if held > priority or held == priority and since == tick:
            return False
        if since >= 0:
            self.ends[slots[at][3]] = tick
        until = min(tick + -(-length // TICK), self.stopped.get(sound, math.inf))
        slots[at] = tick, priority, until, len(self.ends)
        self.ends.append(None)
        return True


def _group(snd, exe, overlay, area, number):
    """(group of channels, priority) of a sound, or None if the level does not have it."""
    from game.events.event_preview import sound_definition

    try:
        found = sound_definition(exe, overlay, snd, area, number)
    except ValueError:
        return None
    return found['partition'], found['priority']


def _cut(piece, length):
    """The sound up to there, faded out at the end."""
    piece = piece[:length].copy()
    fade = min(FADE, len(piece))
    piece[len(piece) - fade:] *= np.linspace(1, 0, fade)[:, None]
    return piece


def _shape(piece, start, number, events):
    """Applies the volumes that the code gives a sound while it plays."""
    gain = np.ones_like(piece)
    for tick, other, left, right in events:
        at = max(0, tick * TICK - start)
        if other == (END, number):
            gain[at:] = 0
        elif other == (LEVEL, number):
            gain[at:] = left / 127, right / 127
    piece *= gain


def _samples(snd, exe, overlay, area, number, pitch, volume, seconds, image):
    from game.events.event_preview import sound_samples

    silence = np.zeros((0, 2))
    if isinstance(number, int):
        try:
            return sound_samples(exe, overlay, snd, area, number, pitch, volume)[0]
        except ValueError:  # this level has no such sound: the game plays nothing either
            return silence
    if number[0] == MUSIC:
        return _sequence(snd, overlay, area, number[1], seconds)
    return _streamed(exe, image, number, seconds) if image else silence


def _sequence(snd, overlay, area, slot, seconds):
    from formats.audio.music import seq

    name = game_build.area_image(area)
    found = [(snd, at, seq.MUSIC_BANK) for known, at in seq.resident(snd) if known == slot]
    found += [(overlay, at, seq.bank_for(name)) for known, at in seq.overlay(name, overlay) if known == slot]
    if not found:
        return np.zeros((0, 2))
    data, at, bank = found[0]
    notes, _length = seq.perform(data, at)
    notes = [[start, min(end, seconds), *rest] for start, end, *rest in notes if start < seconds]
    stereo, _used = seq.render(data, at, snd, bank, notes)
    return np.frombuffer(seq.pcm(stereo), dtype='<i2').reshape(-1, 2)


def _streamed(exe, image, number, seconds):
    from formats.audio import xa
    from formats.audio.voices import voice

    if number[0] == SONG:
        channel = number[1] >> 3 & 7
        base = struct.unpack_from('<I', exe, 24)[0] - 0x800
        table = struct.unpack_from('<I', exe, game_build.current().main(SONG_TABLES) - base + 4 * channel)[0]
        first, count = struct.unpack_from('<HH', exe, table - base + 4 * (number[1] & 7))
        name, channels = 'BGM.XA', 8
    else:
        _kind, channel, first, count = number
        name, channels = ('VOICE.XA', 32) if number[0] == VOICE else ('DEMO.XA', 8)
    place = voice.find_file(image, name)
    if not place:
        return np.zeros((0, 2))
    lba, sectors = place
    needed = int(seconds * 150 / channels) + 2  # the drive reads 150 sectors a second
    wanted = range(first * channels + channel, sectors, channels)[:min(count, needed)]
    with open(image, 'rb') as source:
        samples, rate, speakers = xa.decode_channel(source, lba, wanted, frame=xa.framing(image) or xa.RAW)
    sound = np.asarray(samples, dtype=float).reshape(-1, speakers)
    at = np.arange(int(len(sound) * RATE / rate)) * rate / RATE
    return np.stack([np.interp(at, np.arange(len(sound)), sound[:, n % speakers]) for n in (0, 1)], axis=1)


def repeated(events):
    """{(tick, number, pitch)} of the sound effects that started on the tick before too. The game plays them once,
    on a hit for example, but a preview runs the routine that starts them on every tick."""
    started = {(tick, number, pitch) for tick, number, pitch, _volume in events if isinstance(number, int)}
    return {(tick, number, pitch) for tick, number, pitch in started if (tick - 1, number, pitch) in started}


def audible(events):
    """The events of `mix` that can be heard: without repeated sounds and those that the code turns down at once."""
    out, sounds, again = [], 0, repeated(events)
    for tick, number, left, right in events:
        if isinstance(number, int):
            levels = [(l, r) for _t, other, l, r in events if other == (LEVEL, sounds)]
            sounds += 1
            if (tick, number, left) in again or levels and not any(map(any, levels)):
                continue
        elif number[0] in (STOP, LEVEL, END):
            continue
        out.append((tick, number, left, right))
    return out


def sounds_alike(events, others):
    """Whether two recordings sound the same. Where nothing can be heard, stops and volumes make no difference."""
    first, second = audible(events), audible(others)
    controls = lambda every: [e for e in every if not isinstance(e[1], int) and e[1][0] in (STOP, LEVEL, END)]
    return first == second and (not first or controls(events) == controls(others))
