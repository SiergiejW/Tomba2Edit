"""Encodes samples into the SPU's ADPCM: the reverse of sfx.decode.

A waveform is 16-byte blocks: shift and filter, flags, then 28 samples of 4 bits. Every filter and
shift is tried for each block and the one with the least error is kept.

  - A block predicts from the previous two samples as the decoder rebuilt them, not as they were in the source. Otherwise the error grows along the sound.
  - The last block must have the END flag, plus REPEAT for a sound that sustains, and the block it
    returns to has LOOP. Without END the console continues with the next waveform.
"""

import struct

from formats.audio.sounds.sfx import BLOCK_SAMPLES, END, FILTERS, LOOP, REPEAT
from gui.i18n import tr as _tr

SHIFT_RANGE = range(13)  # 13..15 are invalid; the SPU treats them as 9


def _encode_block(samples, old, older, shift, filter_index):
    """(bytes of nibble data, old, older, squared error) for one try."""
    k0, k1 = FILTERS[filter_index]
    nibbles = []
    error = 0
    for wanted in samples:
        predicted = (old * k0 + older * k1) >> 6
        # The value stored in the nibble, rounded to nearest. Truncation would add a constant
        # offset, audible on quiet sounds.
        target = wanted - predicted
        step = 1 << (12 - shift)
        nibble = (target + (step >> 1)) // step if step else 0
        nibble = -8 if nibble < -8 else (7 if nibble > 7 else nibble)
        value = (nibble << (12 - shift)) + predicted
        value = -32768 if value < -32768 else (32767 if value > 32767 else value)
        older, old = old, value
        nibbles.append(nibble & 0x0F)
        difference = wanted - value
        error += difference * difference
    packed = bytearray()
    for i in range(0, len(nibbles), 2):
        low = nibbles[i]
        high = nibbles[i + 1] if i + 1 < len(nibbles) else 0
        packed.append(low | high << 4)
    return bytes(packed), old, older, error


def encode_block(samples, old=0, older=0):
    """The best 16-byte block for up to 28 samples, and the decoder
    state after it. Flags are left at zero for the caller to set."""
    block = list(samples[:BLOCK_SAMPLES])
    if len(block) < BLOCK_SAMPLES:
        block += [0] * (BLOCK_SAMPLES - len(block))

    best = None
    for filter_index in range(len(FILTERS)):
        for shift in SHIFT_RANGE:
            packed, new_old, new_older, error = _encode_block(block, old, older, shift, filter_index)
            if best is None or error < best[0]:
                best = (error, packed, new_old, new_older, shift, filter_index)
            if not error:
                break
        if best and not best[0]:
            break
    _error, packed, new_old, new_older, shift, filter_index = best
    return (bytes((filter_index << 4 | shift, 0)) + packed, new_old, new_older)


def encode(samples, loop_start=None, repeat=False):
    """A whole waveform as SPU ADPCM.

    `loop_start` is the sample the sound returns to when it sustains."""
    data = bytearray()
    old = older = 0
    count = max(1, -(-len(samples) // BLOCK_SAMPLES))
    loop_block = None if loop_start is None else min(count - 1, max(0, loop_start // BLOCK_SAMPLES))

    for index in range(count):
        chunk = samples[index * BLOCK_SAMPLES : (index + 1) * BLOCK_SAMPLES]
        block, old, older = encode_block(chunk, old, older)
        block = bytearray(block)
        if loop_block is not None and index == loop_block:
            block[1] |= LOOP
        if index == count - 1:
            block[1] |= END
            if repeat:
                block[1] |= REPEAT
        data += block
    return bytes(data)


def from_wav(blob):
    """(samples, rate) from a PCM .wav, mixed down to one channel.

    Only 8 or 16 bit PCM is accepted.
    """
    if blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        raise ValueError(_tr("That isn't a WAV file."))
    at = 12
    fmt = None
    while at + 8 <= len(blob):
        tag = blob[at : at + 4]
        size = struct.unpack_from("<I", blob, at + 4)[0]
        body = blob[at + 8 : at + 8 + size]
        if tag == b"fmt ":
            fmt = struct.unpack_from("<HHIIHH", body, 0)
        elif tag == b"data" and fmt:
            encoding, channels, rate, _bps, _align, bits = fmt
            if encoding not in (1, 0xFFFE):
                raise ValueError(_tr("That WAV is compressed. Save it as plain PCM."))
            if bits not in (8, 16):
                raise ValueError(_tr('That WAV is {0}-bit. Save it as 8- or 16-bit PCM.').format(bits))
            return _mono(body, channels, bits), rate
        at += 8 + size + (size & 1)
    raise ValueError(_tr("That WAV contains no audio."))


def _mono(body, channels, bits):
    if bits == 8:
        values = [(b - 128) << 8 for b in body]
    else:
        count = len(body) // 2
        values = list(struct.unpack_from("<%dh" % count, body, 0))
    if channels <= 1:
        return values
    out = []
    for i in range(0, len(values) - channels + 1, channels):
        out.append(sum(values[i : i + channels]) // channels)
    return out


def resample_voice(samples, rate, target):
    """Filter frequencies above the new Nyquist limit before downsampling."""
    if target >= rate or not samples:
        return resample(samples, rate, target)
    import numpy as np

    ratio = target / rate
    half = int(np.ceil(12 / ratio))
    taps = ratio * np.sinc(ratio * np.arange(-half, half + 1)) * np.hamming(2 * half + 1)
    filtered = np.convolve(samples, taps / taps.sum(), mode="full")[half : half + len(samples)]
    return resample(np.rint(filtered).clip(-32768, 32767).astype(int).tolist(), rate, target)


def resample(samples, rate, target):
    """Linear resampling. This is enough for a sound effect, because the SPU resamples again on
    playback.
    """
    if not samples or rate == target or not rate:
        return list(samples)
    count = max(1, int(len(samples) * target / rate))
    out = []
    for i in range(count):
        position = i * rate / target
        left = int(position)
        if left + 1 >= len(samples):
            out.append(samples[-1])
            continue
        fraction = position - left
        out.append(int(samples[left] * (1 - fraction) + samples[left + 1] * fraction))
    return out
