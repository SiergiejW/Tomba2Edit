"""One sound effect as the console plays it: the game's volume and pitch
arithmetic, then the sound chip's decoding, interpolation, envelope and reverb.

The game side is ported from MAIN.EXE; the chip side follows the psx-spx
hardware reference. 44100 Hz, stereo, 16 bit.
"""
import struct

import numpy as np

from formats.audio import sfx
from formats.audio.spu_tables import GAUSS, REVERB_FIR

RATE = 44100
VBLANK = 53693175 / (3413 * 263)    # NTSC refreshes per second
# f_UpdateAudioSystem counts a voice down once a game frame (2 refreshes) and
# keys partition 4 off on the 254th.
TIMED_PARTITION = 4
TIMED_SAMPLES = round(254 * 2 / VBLANK * RATE)
HELD_SECONDS = 6.0          # how long a looping sound is held before key-off
TAIL_SECONDS = 2.0          # room for the release and the reverb to die away
MAIN_VOLUME = 0x3FFF        # f_ApplyFullExternalAudioVolume
REVERB_DEPTH = 0x4000       # f_InitializeAudioSystem
REVERB_MODE = 2             # libspu "studio A"
REVERB_AREAS = 0x800ACB94   # libspu: work area start per mode, 8-byte units
REVERB_PRESETS = 0x800ACBC4  # libspu: 68 bytes per mode, mask then 32 registers
TONE_REVERB = 4             # VagAtr mode


def effect_volumes(volume, vab_volume, program, tone):
    """libsnd's voice volume registers (_SsVmKeyOnNow, 0x80094C10) for a sound
    effect. `program` and `tone` are (volume, pan)."""
    level = volume * (vab_volume * 0x3FFF) // 0x3F01
    left = right = level * program[0] * tone[0] // 0x3F01
    for pan in (tone[1], program[1]):
        if pan < 64:
            right = right * pan // 63
        else:
            left = left * (127 - pan) // 63
    return left, right


def definition_volume(volume, offset=0):
    """The key-on volume of f_PlaySoundEffect with the effects option at 9."""
    signed = ((volume + 128) & 0xFF) - 128
    return max(0, min(0x7F, signed + offset))


def waveform(snd, offset, size, count):
    """The first `count` samples the chip decodes: it runs the loop again with
    the predictor carried over, so a loop is decoded, not copied."""
    out, old, older, at, start = [], 0, 0, offset, offset
    while len(out) < count and at + sfx.BLOCK <= len(snd):
        shift, flags = snd[at] & 0x0F, snd[at + 1]
        if shift > 12:
            shift = 9
        k0, k1 = sfx.FILTERS[min(snd[at] >> 4, 4)]
        if flags & sfx.LOOP:
            start = at
        for byte in snd[at + 2:at + sfx.BLOCK]:
            for nibble in (byte & 0x0F, byte >> 4):
                if nibble > 7:
                    nibble -= 16
                value = (nibble << (12 - shift)) + ((old * k0 + older * k1) >> 6)
                value = max(-32768, min(32767, value))
                older, old = old, value
                out.append(value)
        if flags & sfx.END:
            if not flags & sfx.REPEAT:
                break           # the chip mutes the voice here
            at = start
        else:
            at += sfx.BLOCK
    return np.asarray(out[:count], dtype=np.int64)


def interpolate(samples, pitch, count):
    """`count` outputs at a pitch register value, 4-point Gaussian."""
    position = np.arange(count, dtype=np.int64) * pitch
    position = position[(position >> 12) < len(samples)]
    index = (position >> 12) + 3
    step = (position >> 4) & 0xFF
    padded = np.concatenate((np.zeros(3, dtype=np.int64), samples))
    gauss = np.asarray(GAUSS, dtype=np.int64)
    out = (gauss[0xFF - step] * padded[index - 3]) >> 15
    out += (gauss[0x1FF - step] * padded[index - 2]) >> 15
    out += (gauss[0x100 + step] * padded[index - 1]) >> 15
    out += (gauss[step] * padded[index]) >> 15
    return out


def envelope(adsr1, adsr2, key_off, count):
    """The ADSR level for each of up to `count` samples, keyed off at sample
    `key_off` (None: never). Stops once a released voice is silent."""
    adsr = adsr1 | adsr2 << 16
    sustain = min(0x7FFF, ((adsr & 0xF) + 1) * 0x800)
    # phase: (shift, step, exponential, decreasing, the step can freeze)
    phases = (
        ((adsr >> 10) & 0x1F, (adsr >> 8) & 3, bool(adsr & 0x8000), False,
         (adsr >> 8) & 0x7F == 0x7F),
        ((adsr >> 4) & 0xF, 0, True, True, False),
        ((adsr >> 24) & 0x1F, (adsr >> 22) & 3, bool(adsr & 1 << 31),
         bool(adsr & 1 << 30), (adsr >> 22) & 0x7F == 0x7F),
        ((adsr >> 16) & 0x1F, 0, bool(adsr & 1 << 21), True,
         (adsr >> 16) & 0x1F == 0x1F),
    )
    levels = np.zeros(count, dtype=np.int64)
    n = level = counter = phase = 0
    release_at = count if key_off is None else min(key_off, count)
    while n < count:
        if phase < 3 and n >= release_at:
            phase, counter = 3, 0
        shift, step, exponential, decreasing, frozen = phases[phase]
        change = 7 - step
        if decreasing:
            change = ~change
        change <<= max(0, 11 - shift)
        increment = 0x8000 >> max(0, shift - 11)
        if exponential and not decreasing and level > 0x6000:
            if shift < 10:
                change >>= 2
            elif shift >= 11:
                increment >>= 2
            else:
                change >>= 1
                increment >>= 1
        elif exponential and decreasing:
            change = change * level >> 15
        if not frozen:
            increment = max(increment, 1)
        # Samples until the counter reaches bit 15 and the level steps.
        wait = -(-(0x8000 - counter) // increment) if increment else count
        end = n + wait - 1          # the sample on which it steps
        limit = release_at if phase < 3 else count
        if end >= limit:
            levels[n:limit] = level
            counter += increment * (limit - n)
            n = limit
            continue
        levels[n:end] = level
        level = max(0, min(0x7FFF, level + change))
        levels[end] = level
        n, counter = end + 1, 0
        if phase == 0 and level >= 0x7FFF:
            phase = 1
        elif phase == 1 and level <= sustain:
            phase = 2
        elif phase == 3 and level <= 0:
            return levels[:n]
    return levels


def reverb_preset(exe):
    """({register values}, buffer length in samples) of the game's reverb."""
    base = struct.unpack_from("<I", exe, 0x18)[0] - 0x800
    start = struct.unpack_from("<I", exe, REVERB_AREAS - base + REVERB_MODE * 4)[0]
    registers = struct.unpack_from("<32H", exe, REVERB_PRESETS - base + REVERB_MODE * 68 + 4)
    return registers, (0x10000 - start) * 4


def _clamp(value):
    return -32768 if value < -32768 else 32767 if value > 32767 else value


def reverb(exe, stereo):
    """The wet signal (n, 2) for a 44100 Hz input (n, 2)."""
    registers, size = reverb_preset(exe)
    signed = [value - 0x10000 if value & 0x8000 else value for value in registers]
    (_d1, _d2, iir, comb1, comb2, comb3, comb4, wall, apf1, apf2) = signed[:10]
    volume_in = signed[30:]
    # Addresses are in 8-byte units: 4 samples.
    (d_apf1, d_apf2) = (registers[0] * 4, registers[1] * 4)
    (ls, rs, lc1, rc1, lc2, rc2, dls, drs, ld, rd, lc3, rc3, lc4, rc4,
     dld, drd, la1, ra1, la2, ra2) = (value * 4 for value in registers[10:30])
    fir = np.asarray(REVERB_FIR, dtype=np.int64)
    low = [np.clip(np.convolve(stereo[:, side], fir) >> 15, -32768, 32767)[::2].tolist()
           for side in (0, 1)]
    buffer = [0] * size
    wet = np.zeros((len(low[0]) * 2, 2), dtype=np.int64)
    sides = ((ls, dls, ld, drd, (lc1, lc2, lc3, lc4), la1, la2),
             (rs, drs, rd, dld, (rc1, rc2, rc3, rc4), ra1, ra2))
    for tick in range(len(low[0])):
        for side, (same, d_same, diff, d_diff, combs, a1, a2) in enumerate(sides):
            sample = low[side][tick] * volume_in[side] >> 15
            for target, source in ((same, d_same), (diff, d_diff)):
                last = buffer[(tick + target - 1) % size]
                value = _clamp(sample + (buffer[(tick + source) % size] * wall >> 15) - last)
                buffer[(tick + target) % size] = _clamp((value * iir >> 15) + last)
            out = _clamp(sum(volume * buffer[(tick + at) % size] >> 15 for volume, at in
                             zip((comb1, comb2, comb3, comb4), combs)))
            for at, distance, gain in ((a1, d_apf1, apf1), (a2, d_apf2, apf2)):
                delayed = buffer[(tick + at - distance) % size]
                out = _clamp(out - (gain * delayed >> 15))
                buffer[(tick + at) % size] = out
                out = _clamp((out * gain >> 15) + delayed)
            wet[tick * 2, side] = out
    for side in (0, 1):
        # Zeros between the 22050 Hz samples halve the level, hence >> 14.
        full = np.clip(np.convolve(wet[:, side], fir) >> 14, -32768, 32767)
        wet[:, side] = full[:len(wet)]
    return wet * REVERB_DEPTH >> 15


def render(exe, snd, offset, size, pitch, volumes, adsr1, adsr2, wet, key_off=None):
    """(n, 2) int16 of one voice from key-on until it and its reverb are silent."""
    looping = sfx.loops(snd, offset, size)
    if key_off is None and looping:
        key_off = int(HELD_SECONDS * RATE)
    if looping:
        count = key_off + int(TAIL_SECONDS * RATE)
    else:
        count = (sfx.length(size) * 0x1000) // max(1, pitch) + 1
    samples = waveform(snd, offset, size, (count * pitch >> 12) + 1)
    voice = interpolate(samples, pitch, count)
    level = envelope(adsr1, adsr2, key_off, len(voice))
    voice = voice[:len(level)] * level >> 15
    # The register holds half the volume the chip applies.
    out = np.stack([voice * (2 * volume) >> 15 for volume in volumes], axis=1)
    out = np.concatenate((out, np.zeros((int(TAIL_SECONDS * RATE), 2), dtype=np.int64)))
    if wet:
        out = out + reverb(exe, out)[:len(out)]
    out = np.clip(out, -32768, 32767) * (2 * MAIN_VOLUME) >> 15
    audible = np.flatnonzero(np.abs(out).max(axis=1) > 1)
    return out[:audible[-1] + 1 if len(audible) else 1].astype("<i2")
