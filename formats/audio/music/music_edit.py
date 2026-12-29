"""Replaces one of the music tracks in BGM.XA.

The game plays a track by seeking to its first sector and reading. When it passes `start + (length -
2)` it seeks back to the beginning, so the whole track loops with a short gap. MAIN.EXE holds the
(start, length) of all 32 tracks.

    shorter than the slot   the length in the table is reduced too, so the loop comes at
                            the end of the music and not after the leftover silence
    longer                  it is cut with a fade, and the user is told first. A slot
                            lasts as long as the drive takes to pass it, 88 seconds for
                            most, whatever the audio quality

The audio is XA ADPCM, 37800 Hz stereo, 2016 frames a sector. The rest of the slot is filled with
silence.

Edited sectors are kept with the replaced voices (formats/audio/voices/voice_edit.py), and the new
lengths in that store's `meta`. Build ROM writes both.
"""

import math

from formats.audio import audio_import, xa
from formats.audio.music import bgm
from gui.i18n import tr as _tr

RATE = 37800
FRAMES = xa.SAMPLES_PER_SECTOR // 2  # stereo frames in a sector
LENGTHS = "bgm_lengths"  # the store's meta key
SILENT = bytes(xa.GROUPS * xa.GROUP_LEN)


def conform(frames, rate):
    """Any audio converted to the disc's format: stereo, 37800 Hz, without silence at the end."""
    return audio_import.trim_end(audio_import.resample(audio_import.stereo(frames), rate, RATE))


def seconds(piece):
    """Length of audio that fits in the slot. The game never reaches the last sector of a range, so
    it is not counted.
    """
    return max(0, len(piece["room"]) - 1) * FRAMES / RATE


def fit(frames, piece):
    """(frames that fit the slot, whether they had to be cut). A cut
    piece fades over its last second."""
    most = max(0, len(piece["room"]) - 1) * FRAMES
    if len(frames) <= most:
        return frames, False
    return audio_import.fade_out(frames[:most], RATE), True


def stage(store, image, lba, piece, frames, progress=None):
    """Encode `frames` into the piece's slot and stage its sectors. They must be conformed and no
    longer than fit() allows. Returns the number of sectors written.
    """
    slot = piece["room"]
    used = max(1, math.ceil(len(frames) / FRAMES))
    if used > len(slot) - 1:
        raise ValueError(_tr("The music is too long for this slot."))
    bodies = xa.encode_stream(frames, used, progress) + [SILENT] * (len(slot) - used)
    store.set_image(image)
    with open(image, "rb") as f:
        for index, body in zip(slot, bodies):
            f.seek((lba + index) * xa.SECTOR)
            original = f.read(xa.SECTOR)
            if len(original) != xa.SECTOR:
                raise ValueError(_tr('Sector {0} is past the end of the disc image.').format(lba + index))
            store.sectors[lba + index] = xa.with_audio(original, body)
    if piece["entry"] is not None:
        # with the slot's start, so the table can be checked before it is written
        store.meta.setdefault(LENGTHS, {})[str(piece["entry"])] = [piece["start"], used + 1]
    return used


def unstage(store, lba, piece):
    """Take a replacement back out: the disc's own music again."""
    for index in piece["room"]:
        store.sectors.pop(lba + index, None)
    store.meta.get(LENGTHS, {}).pop(str(piece["entry"]), None)


def staged(store, lba, piece):
    """Whether the piece's slot is waiting to be written."""
    return store is not None and bool(piece["room"]) and lba + piece["room"][0] in store.sectors


def staged_length(store, piece):
    """The sectors a replaced piece now plays, or None if it is the disc's own."""
    if store is None:
        return None
    found = store.meta.get(LENGTHS, {}).get(str(piece["entry"]))
    return found[1] if found else None


def count(store):
    """Replaced pieces of music waiting in the store."""
    return len(store.meta.get(LENGTHS, {})) if store is not None else 0


def patch_exe(exe, store):
    """`exe` with the staged pieces' lengths in its track table."""
    lengths = {int(at): tuple(pair) for at, pair in store.meta.get(LENGTHS, {}).items()}
    return bgm.set_lengths(exe, lengths) if lengths else exe
