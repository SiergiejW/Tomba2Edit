"""Reads and decodes CD-XA audio: BGM.XA, VOICE.XA, DEMO.XA and the sound of the STR movies.

The audio is in Mode 2 Form 2 sectors, with 2324 bytes of data instead of 2048, and several channels
are interleaved in one file. So it can only be read from a raw 2352-byte track: an .iso or files
copied to a folder have lost part of every sector.

A sector holds 18 sound groups of 128 bytes: a 16-byte header, then 8 units of 28 samples in 4-bit
ADPCM, 4032 samples in all. The header stores its 8 parameters twice.
"""

import array
import struct

from disc import cdsector

SECTOR = 2352
SUBHEADER = 16  # after the 12-byte sync and 4-byte header
PAYLOAD = 24  # Form 2 payload starts here
FORM2_LEN = 2324
GROUPS = 18
GROUP_LEN = 128
UNITS = 8  # sound units per group, 4-bit
UNIT_SAMPLES = 28
SAMPLES_PER_SECTOR = GROUPS * UNITS * UNIT_SAMPLES  # 4032

# The four ADPCM predictors, as sixty-fourths.
FILTERS = ((0, 0), (60, 0), (115, -52), (98, -55))


def coding(byte):
    """Decodes a sector's coding byte: (channels, rate, bits)."""
    return (2 if byte & 3 else 1, 18900 if (byte >> 2) & 3 else 37800, 8 if (byte >> 4) & 3 else 4)


# Sector layout of a source: (stride, payload offset, has subheader). A disc track has whole
# 2352-byte sectors, each with its file and channel number. A correctly extracted VOICE.XA contains
# only the payloads, without channel numbers, but the interleave is fixed, so the channel is
# calculated from the sector's position.
RAW = (SECTOR, PAYLOAD, True)
FLAT = (FORM2_LEN, 0, False)
CHANNELS = 32
READ_AT_ONCE = 512


def framing(path):
    """The layout of this file, from its size.

    A flat file whose length divides by 2324 is a correct Form 2 extraction. If it divides by 2048,
    it was extracted as an ordinary file, 276 bytes of every sector are missing and it cannot be
    decoded. The caller rejects it.
    """
    import os

    size = os.path.getsize(path)
    if size % SECTOR == 0:
        return RAW
    if size % FORM2_LEN == 0:
        return FLAT
    return None


def sectors(image, lba, count):
    """Yield (index, subheader, payload) for a run of raw sectors.

    `image` is an open file on a 2352-byte-per-sector track."""
    for first in range(0, count, READ_AT_ONCE):
        want = min(READ_AT_ONCE, count - first)
        image.seek((lba + first) * SECTOR)
        run = image.read(want * SECTOR)
        for n in range(len(run) // SECTOR):
            raw = run[n * SECTOR : (n + 1) * SECTOR]
            yield first + n, raw[SUBHEADER : SUBHEADER + 8], raw[PAYLOAD : PAYLOAD + FORM2_LEN]
        if len(run) < want * SECTOR:
            return


def channel_map(image, lba, count, frame=RAW):
    """{(file, channel): [sector index, ...]} for one XA file.

    Only Form 2 audio sectors are listed; padding and the video sectors of an STR are left out. A
    flat extraction has no subheaders, so the interleave position is used.
    """
    stride, _off, has_sub = frame
    if not has_sub:
        out = {}
        for i in range(count):
            out.setdefault((1, i % CHANNELS), []).append(i)
        return out
    out = {}
    for i, sub, _payload in sectors(image, lba, count):
        fileno, chan, submode = sub[0], sub[1], sub[2]
        if not (submode & 0x20) or not (submode & 0x04):
            continue  # not Form 2, or not audio
        out.setdefault((fileno, chan), []).append(i)
    return out


def decode_sector(payload, state=None, stereo=False):
    """One sector's payload as 16-bit samples, and the filter state for the next sector of the same
    channel. Without that state a clip clicks at every sector.

    In stereo (BGM.XA and DEMO.XA) even units are left and odd ones right, each with its own
    history, so the state is two pairs. The samples come out interleaved, as in a WAV. The voice
    track is mono.
    """
    if stereo:
        return _decode_stereo(payload, state)
    old, older = state or (0, 0)
    out = []
    for g in range(GROUPS):
        base = g * GROUP_LEN
        header = payload[base : base + 16]
        data = payload[base + 16 : base + GROUP_LEN]
        for unit in range(UNITS):
            # The parameters in use are the second copy of each pair.
            param = header[4 + unit] if unit < 4 else header[12 + unit - 4]
            shift = param & 0x0F
            filt = param >> 4
            if filt >= len(FILTERS):
                filt = 0  # a stream can contain an unused index
            if shift > 12:
                # Only happens with data that is not XA audio, such as video sectors or data past
                # the end of the file. Clamped, because a negative shift raises an exception.
                shift = 12
            k0, k1 = FILTERS[filt]
            for s in range(UNIT_SAMPLES):
                byte = data[s * 4 + (unit >> 1)]
                nibble = (byte >> (4 * (unit & 1))) & 0x0F
                if nibble > 7:
                    nibble -= 16
                sample = nibble << (12 - shift)
                sample += (old * k0 + older * k1 + 32) >> 6
                sample = -32768 if sample < -32768 else (32767 if sample > 32767 else sample)
                older, old = old, sample
                out.append(sample)
    return out, (old, older)


def _peaks(payloads, before):
    """The loudest sample of each mono sector. `before` has the sector ahead of each one on its
    channel, or b"": the decoder's state is taken from its last group, and nothing older than that
    can still be heard.

    Every sector is decoded at once, one numpy step per sample. Those steps release the GIL, so the
    window keeps responding while a worker does this.
    """
    import numpy as np

    size = GROUPS * GROUP_LEN
    lead = [(b[size - GROUP_LEN : size] if len(b) >= size else bytes(GROUP_LEN)) for b in before]
    raw = np.frombuffer(b"".join(a + p[:size] for a, p in zip(lead, payloads)), np.uint8)
    raw = raw.reshape(len(payloads), GROUPS + 1, GROUP_LEN)
    old = np.zeros(len(payloads), np.int32)
    older, peak = old.copy(), old.copy()
    filters = np.array([FILTERS[f] if f < len(FILTERS) else FILTERS[0] for f in range(16)], np.int32)
    for g in range(GROUPS + 1):
        for unit in range(UNITS):
            param = raw[:, g, 4 + unit if unit < 4 else 12 + unit - 4]
            up = 12 - np.minimum(param & 15, 12).astype(np.int32)
            k0, k1 = filters[param >> 4].T
            nibbles = raw[:, g, 16 + (unit >> 1) :: 4][:, :UNIT_SAMPLES] >> (4 * (unit & 1)) & 15
            nibbles = ((nibbles.astype(np.int32) ^ 8) - 8) << up[:, None]
            for s in range(UNIT_SAMPLES):
                sample = np.clip(nibbles[:, s] + ((old * k0 + older * k1 + 32) >> 6), -32768, 32767)
                old, older = sample, old
                if g:
                    np.maximum(peak, np.abs(sample), out=peak)
    return peak


def peaks(payloads, before):
    """_peaks() in parts, so that a long track does not need all its samples at once."""
    out = []
    for at in range(0, len(payloads), 4096):
        out.extend(int(v) for v in _peaks(payloads[at : at + 4096], before[at : at + 4096]))
    return out


def _decode_stereo(payload, state=None):
    """A stereo sector: units alternate speakers, output interleaved."""
    oldl, olderl, oldr, olderr = state or (0, 0, 0, 0)
    out = []
    for g in range(GROUPS):
        base = g * GROUP_LEN
        header = payload[base : base + 16]
        data = payload[base + 16 : base + GROUP_LEN]
        for pair in range(UNITS // 2):
            params = []
            for unit in (pair * 2, pair * 2 + 1):
                p = header[4 + unit] if unit < 4 else header[12 + unit - 4]
                shift = p & 0x0F
                filt = p >> 4
                if filt >= len(FILTERS):
                    filt = 0
                if shift > 12:
                    shift = 12
                params.append((shift, FILTERS[filt]))
            for s in range(UNIT_SAMPLES):
                byte = data[s * 4 + pair]
                for side in (0, 1):
                    nibble = (byte >> (4 * side)) & 0x0F
                    if nibble > 7:
                        nibble -= 16
                    shift, (k0, k1) = params[side]
                    if side == 0:
                        old, older = oldl, olderl
                    else:
                        old, older = oldr, olderr
                    v = (nibble << (12 - shift)) + ((old * k0 + older * k1 + 32) >> 6)
                    v = -32768 if v < -32768 else (32767 if v > 32767 else v)
                    if side == 0:
                        olderl, oldl = oldl, v
                    else:
                        olderr, oldr = oldr, v
                    out.append(v)
    return out, (oldl, olderl, oldr, olderr)


def decode_channel(image, lba, indices, limit=None, frame=RAW, overrides=None):
    """Decode one channel's sectors into (samples, rate).

    `indices` are sector numbers within the file, from channel_map. `overrides` is {absolute lba:
    raw 2352-byte sector}, voice edits that are staged but not yet saved
    (voice_edit.VoiceEditStore); they are used in place of the image's own.
    """
    stride, payload_at, has_sub = frame
    samples = []
    state = None
    rate = 18900 if not has_sub else 37800
    speakers = 1
    for n, index in enumerate(indices):
        if limit is not None and n >= limit:
            break
        abs_lba = lba + index
        raw = overrides.get(abs_lba) if overrides else None
        if raw is None:
            image.seek(abs_lba * stride)
            raw = image.read(stride)
        if len(raw) < stride:
            break
        if has_sub:
            speakers, rate, bits = coding(raw[SUBHEADER + 3])
            if bits != 4:
                continue  # 8-bit XA is not used on this disc
        block, state = decode_sector(raw[payload_at : payload_at + FORM2_LEN], state, speakers == 2)
        samples.extend(block)
    return samples, rate, speakers


def _clamp16(v):
    return -32768 if v < -32768 else (32767 if v > 32767 else v)


def _encode_unit(samples, old, older):
    """The (filter, shift, nibbles, old, older) that reproduces 28 samples best.

    It tries all 4 filters and 13 shifts and keeps the one with the smallest error. Each sample is
    run through the decoder's own maths, because the decoder predicts from what it decoded and not
    from the source.
    """
    best = None
    for filt, (k0, k1) in enumerate(FILTERS):
        for shift in range(13):
            o, ol = old, older
            scale = 1 << (12 - shift)
            nibbles = []
            err = 0
            for s in samples:
                predicted = (o * k0 + ol * k1 + 32) >> 6
                diff = s - predicted
                nib = (diff + (scale >> 1)) // scale
                nib = -8 if nib < -8 else (7 if nib > 7 else nib)
                decoded = _clamp16((nib << (12 - shift)) + predicted)
                err += (decoded - s) ** 2
                nibbles.append(nib & 0x0F)
                ol, o = o, decoded
            if best is None or err < best[0]:
                best = (err, filt, shift, nibbles, o, ol)
                if err == 0:
                    break
        if best and best[0] == 0:
            break
    return best[1], best[2], best[3], best[4], best[5]


def encode_sector(samples, state=None):
    """Encode SAMPLES_PER_SECTOR (4032) mono samples, padded with silence if short, into one
    sector's ADPCM groups. The exact inverse of decode_sector.

    Returns (2304 bytes of groups, new (old, older) state). The caller pads it to a full Form 2
    payload, whose last 20 bytes stay zero.
    """
    if len(samples) < SAMPLES_PER_SECTOR:
        samples = list(samples) + [0] * (SAMPLES_PER_SECTOR - len(samples))
    old, older = state or (0, 0)
    payload = bytearray(GROUPS * GROUP_LEN)
    pos = 0
    for g in range(GROUPS):
        base = g * GROUP_LEN
        header = bytearray(16)
        data = bytearray(112)
        for pair in range(4):
            pair_nibbles = [None, None]
            for half in range(2):
                unit = pair * 2 + half
                chunk = samples[pos : pos + UNIT_SAMPLES]
                pos += UNIT_SAMPLES
                filt, shift, nibbles, old, older = _encode_unit(chunk, old, older)
                param = (filt << 4) | shift
                if unit < 4:
                    header[unit] = param
                    header[4 + unit] = param
                else:
                    header[8 + (unit - 4)] = param
                    header[12 + (unit - 4)] = param
                pair_nibbles[half] = nibbles
            lo, hi = pair_nibbles
            for s in range(UNIT_SAMPLES):
                data[s * 4 + pair] = (hi[s] << 4) | lo[s]
        payload[base : base + 16] = header
        payload[base + 16 : base + GROUP_LEN] = data
    return bytes(payload), (old, older)


def encode_full_sector(original_sector, samples, state=None):
    """A raw 2352-byte Mode 2 Form 2 sector with new audio. The sync, header and subheader are kept
    from `original_sector`, so it still names the same file and channel; the payload and checksum
    are new.

    `samples` should be SAMPLES_PER_SECTOR long. Shorter is padded with silence, and longer has to
    be cut by the caller.
    """
    sector = bytearray(original_sector)
    body, new_state = encode_sector(samples[:SAMPLES_PER_SECTOR], state)
    payload = body + b"\0" * (FORM2_LEN - len(body))
    sector[PAYLOAD : PAYLOAD + FORM2_LEN] = payload
    sector = cdsector.rebuild_form2(sector)
    return bytes(sector), new_state


def encode_stream(frames, sectors, progress=None):
    """A whole clip as `sectors` sectors of ADPCM groups (2304 bytes each).

    `frames` is an int16 array, (n,) mono or (n, 2) stereo; short is padded with silence, long is
    cut. encode_sector() tries everything and would take minutes on a piece of music, so here the
    work is split:

        the filter     chosen for all units at once, by how well each predicts the
                       source, with the smallest step that leaves some headroom
        the nibbles    one sample after another against the decoder's own output, at
                       that step and the next finer one, keeping the closer

    The result is almost as good and takes seconds. `progress(done, total)` is called now and then
    with the units coded.
    """
    import numpy as np

    frames = np.asarray(frames, dtype=np.int16)
    speakers = 2 if frames.ndim == 2 and frames.shape[1] == 2 else 1
    per_sector = SAMPLES_PER_SECTOR // speakers
    held = np.zeros((sectors * per_sector, speakers), np.int64)
    usable = frames.reshape(-1, speakers)[: len(held)]
    held[: len(usable)] = usable
    units = len(held) // UNIT_SAMPLES  # per speaker
    nibbles = np.zeros((speakers, units, UNIT_SAMPLES), np.uint8)
    params = np.zeros((speakers, units), np.uint8)
    total, done = speakers * units, 0
    for speaker in range(speakers):
        x = held[:, speaker]
        before = np.concatenate(([0], x[:-1]))
        earlier = np.concatenate(([0, 0], x[:-2]))
        best = None
        for number, (k0, k1) in enumerate(FILTERS):
            left = (x - ((before * k0 + earlier * k1 + 32) >> 6)).reshape(units, UNIT_SAMPLES)
            reach = np.abs(left).max(axis=1)
            # step 2**e; a nibble spans -8..7 of them and 6.5 is kept for the source
            step = np.clip(np.ceil(np.log2(np.maximum(reach, 1) / 6.5)), 0, 12).astype(np.int64)
            score = step * (1 << 40) + (left * left).sum(axis=1)
            if best is None:
                best, which, steps = score, np.zeros(units, np.int64), step
            else:
                better = score < best
                best = np.where(better, score, best)
                which = np.where(better, number, which)
                steps = np.where(better, step, steps)
        samples = x.tolist()
        chosen, exponents = which.tolist(), steps.tolist()
        out, head = nibbles[speaker], params[speaker]
        old = older = 0
        at = 0
        for unit in range(units):
            k0, k1 = FILTERS[chosen[unit]]
            chunk = samples[at : at + UNIT_SAMPLES]
            kept = None
            for e in (exponents[unit], exponents[unit] - 1):
                if e < 0:
                    break
                half = (1 << e) >> 1
                o, ol, wrong, row = old, older, 0, []
                for s in chunk:
                    predicted = (o * k0 + ol * k1 + 32) >> 6
                    nib = (s - predicted + half) >> e
                    if nib > 7:
                        nib = 7
                    elif nib < -8:
                        nib = -8
                    value = (nib << e) + predicted
                    if value > 32767:
                        value = 32767
                    elif value < -32768:
                        value = -32768
                    wrong += (value - s) * (value - s)
                    ol, o = o, value
                    row.append(nib & 15)
                if kept is None or wrong < kept[0]:
                    kept = (wrong, row, o, ol, e)
            out[unit] = kept[1]
            old, older = kept[2], kept[3]
            head[unit] = (chosen[unit] << 4) | (12 - kept[4])
            at += UNIT_SAMPLES
            if progress and unit % 4096 == 0:
                progress(done + unit, total)
        done += units
    # Into the groups' own order. Mono: eight units a group, one after
    # another. Stereo: four moments a group, left in the even unit and
    # right in the odd.
    if speakers == 2:
        placed = np.stack([nibbles[0], nibbles[1]], axis=1).reshape(sectors, GROUPS, 4, 2, UNIT_SAMPLES)
        placed = placed.reshape(sectors, GROUPS, UNITS, UNIT_SAMPLES)
        heads = np.stack([params[0], params[1]], axis=1).reshape(sectors, GROUPS, UNITS)
    else:
        placed = nibbles[0].reshape(sectors, GROUPS, UNITS, UNIT_SAMPLES)
        heads = params[0].reshape(sectors, GROUPS, UNITS)
    body = np.zeros((sectors, GROUPS, GROUP_LEN), np.uint8)
    body[:, :, 0:4] = body[:, :, 4:8] = heads[:, :, 0:4]
    body[:, :, 8:12] = body[:, :, 12:16] = heads[:, :, 4:8]
    for pair in range(UNITS // 2):
        body[:, :, 16 + pair : GROUP_LEN : 4] = placed[:, :, 2 * pair] | (placed[:, :, 2 * pair + 1] << 4)
    if progress:
        progress(total, total)
    return [body[n].tobytes() for n in range(sectors)]


def with_audio(original_sector, body):
    """`original_sector` (2352 bytes) with a new `body`: same address, file, channel and coding, new
    checksum.
    """
    sector = bytearray(original_sector)
    sector[PAYLOAD : PAYLOAD + FORM2_LEN] = body + b"\0" * (FORM2_LEN - len(body))
    return cdsector.rebuild_form2(sector)


def wav_bytes_raw(pcm, rate, channels=1):
    """A WAV from existing PCM bytes, for a CD audio track that needs no decoding."""
    byte_rate = rate * channels * 2
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(pcm))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, channels, rate, byte_rate, channels * 2, 16)
        + b"data"
        + struct.pack("<I", len(pcm))
        + pcm
    )


def wav_bytes(samples, rate, channels=1):
    """16-bit PCM as the bytes of a WAV file.

    The player opens it from memory, so decoded audio uses the same controls as a track read from
    the disc.
    """
    body = array.array("h", samples).tobytes()
    byte_rate = rate * channels * 2
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(body))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, channels, rate, byte_rate, channels * 2, 16)
        + b"data"
        + struct.pack("<I", len(body))
        + body
    )


def write_wav(path, samples, rate, channels=1):
    """Write mono 16-bit PCM out as a plain WAV."""
    with open(path, "wb") as f:
        f.write(wav_bytes(samples, rate, channels))
    return path
