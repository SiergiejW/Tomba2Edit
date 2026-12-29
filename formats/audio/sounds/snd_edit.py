"""Edits TOMBA2.SND and keeps the edits in a project.

The whole edited file is stored in the project, so music can be edited without the disc. Build ROM
writes it as a replacement file.

The ten resident sequences are stored one after another from 0x30 to the first VAB. They can grow or
shrink, but together they must fit there: 9,860 bytes on the US disc. compute() reports what is
left.
"""

import struct

from formats.audio.music import seq
from formats.audio.sounds import sfx
from gui.i18n import tr as _tr

SECTOR = seq.SECTOR
TABLE_ENTRIES = seq.RESIDENT_SEQS
# Where the first sequence begins. Fixed: the file opens with the span
# table and the sequences start immediately after it.
FIRST_SEQ = 0x30


# Fills the space left after a shorter overlay sequence. The game does not read past the end marker.
# It also marks how much space the original sequence had, because the disc's own padding is zeros.
SPARE = 0xFF


class SndEditError(Exception):
    """Raised when an edit can't be applied, before anything changes."""


def table_offset(data):
    """Where the resident sequence offsets are listed."""
    span = struct.unpack_from("<H", data, 0)[0]
    return (span - 1) * SECTOR


def seq_region(data):
    """(first byte, last byte + 1) the resident sequences may occupy.

    They end where the first VAB begins, and that VAB cannot move."""
    banks = sfx.find_banks(data)
    if not banks:
        raise SndEditError(_tr("This TOMBA2.SND has no VAB and cannot be edited."))
    return FIRST_SEQ, banks[0]["offset"]


def overlay_room(data, at):
    """How many bytes the sequence at `at` of an overlay has: what follows it is code and data."""
    end = at + seq.length(data, at)
    spare = end
    while spare < len(data) and data[spare] == SPARE:
        spare += 1
    return min(max(spare, _aligned(end)), len(data)) - at


class SndEdits:
    """The disc's TOMBA2.SND with staged replacements over the top."""

    def __init__(self):
        self.from_project = False
        self.data = None  # the file as the project holds it
        self.sequences = {}  # slot -> replacement SEQ bytes
        self.sounds = {}  # (bank, index) -> replacement VAG bytes
        self.tone_shifts = {}  # (bank, index) -> added centre-note semitones
        self.overlays = {}  # (overlay, offset) -> bytes filling its sequence's whole place
        self._offsets = {}  # slot -> where it is in self.data

    # -- loading -------------------------------------------------------

    def set_source(self, data, *, from_project=False):
        """Take a TOMBA2.SND. Staged edits are dropped: a sequence slot
        on a different disc is a different piece of music."""
        self.from_project = from_project
        self.data = bytes(data) if data else None
        self.sequences.clear()
        self.overlays.clear()
        self.sounds.clear()
        self.tone_shifts.clear()
        self._offsets = dict(seq.resident(self.data)) if self.data else {}

    def loaded(self):
        return self.data is not None

    def needs_export(self):
        return self.from_project or bool(self.sequences or self.sounds)

    def slots(self):
        return sorted(self._offsets)

    # -- reading -------------------------------------------------------

    def sequence(self, slot):
        """The bytes of one sequence: the staged replacement or the disc's original."""
        if slot in self.sequences:
            return self.sequences[slot]
        at = self._offsets.get(slot)
        if at is None:
            return None
        return self.data[at : at + seq.length(self.data, at)]

    def is_edited(self, slot):
        return slot in self.sequences

    def count(self):
        return len(self.sequences) + len(self.overlays) + len(self.sounds)

    # -- the sounds ----------------------------------------------------

    def waveforms(self):
        """[(bank, index, offset, length)] for every sound in the file."""
        return sfx.samples(self.data) if self.data else []

    def sound(self, bank, index):
        """One waveform's bytes - staged replacement or the disc's."""
        if (bank, index) in self.sounds:
            return self.sounds[(bank, index)]
        for b, i, at, size in self.waveforms():
            if (b, i) == (bank, index):
                return self.data[at : at + size]
        return None

    def sound_is_edited(self, bank, index):
        return (bank, index) in self.sounds

    def _tone_centers(self, bank, index):
        header = sfx.find_banks(self.data)[bank]
        start = header["offset"] + sfx.HEADER + sfx.PROGRAM_TABLE
        return [
            at + 4
            for at in range(start, start + header["programs"] * sfx.TONE_TABLE, 32)
            if struct.unpack_from("<h", self.data, at + 22)[0] == index
        ]

    def full_length_rate(self, bank, index, rate, source_rate, count, room, *, initial_shift=0):
        """Highest whole-semitone playback rate whose complete waveform fits."""
        centers = self._tone_centers(bank, index)
        if not centers:
            return None
        current = self.tone_shifts.get((bank, index), 0)
        maximum = min(127 - self.data[at] for at in centers) - current - initial_shift
        capacity = room // sfx.BLOCK * sfx.BLOCK_SAMPLES
        for steps in range(1, maximum + 1):
            hz = round(rate * 2 ** (-steps / 12))
            if hz > 0 and max(1, count * hz // source_rate) <= capacity:
                return hz, steps
        return None

    def stage_sound(self, bank, index, blob, *, lower_by=0):
        """Replace one waveform. Raises if the bank's sounds would no
        longer fit in front of the next one."""
        if self.data is None:
            raise SndEditError(_tr("No TOMBA2.SND is loaded."))
        if self.sound(bank, index) is None:
            raise SndEditError(_tr('There is no sound {0} in bank {1}.').format(index, bank))
        if not blob or len(blob) % sfx.BLOCK or len(blob) // 8 > 0xFFFF:
            raise SndEditError(_tr("A waveform must fit the VAB size entry in whole ADPCM blocks."))
        shift = self.tone_shifts.get((bank, index), 0) + lower_by
        if lower_by:
            centers = self._tone_centers(bank, index)
            if not centers or any(not 0 <= self.data[at] + shift <= 127 for at in centers):
                raise SndEditError(_tr("This tone cannot represent that playback rate."))
        was = self.sounds.get((bank, index))
        self.sounds[(bank, index)] = bytes(blob)
        state = self.compute_sounds(bank)
        if state["free"] < 0:
            if was is None:
                self.sounds.pop((bank, index), None)
            else:
                self.sounds[(bank, index)] = was
            raise SndEditError(
                _tr(
                    "That sound is {0} byte(s) too big. The bank's waveforms share {1} bytes "
                    "before the next one begins, and the banks cannot move. Use a shorter "
                    "sample. A lower sample rate does not help, because it is resampled to the "
                    "rate of the slot."
                ).format(-state['free'], state['capacity'])
            )
        if lower_by:
            self.tone_shifts[bank, index] = shift
        return state

    def clear_sound(self, bank, index):
        self.tone_shifts.pop((bank, index), None)
        self.sounds.pop((bank, index), None)

    def compute_sounds(self, bank):
        """{"used", "capacity", "free"} for one bank's waveform area."""
        members, start, end = _group_of(self.data, bank)
        used = sum(
            len(self.sounds[b, i]) if (b, i) in self.sounds else size
            for b, i, _at, size in self.waveforms()
            if b in members
        )
        return {"used": used, "capacity": end - start, "free": (end - start) - used}

    # -- staging -------------------------------------------------------

    def stage_sequence(self, slot, blob):
        """Replace one sequence. Raises if it isn't a SEQ, or if the set
        of them would no longer fit."""
        if self.data is None:
            raise SndEditError(_tr("No TOMBA2.SND is loaded."))
        if slot not in self._offsets:
            raise SndEditError(_tr('There is no sequence in slot {0}.').format(slot))
        if not blob or blob[:4] != seq.MAGIC:
            raise SndEditError(_tr("That isn't a SEQ: it must start with \"pQES\"."))
        was = self.sequences.get(slot)
        self.sequences[slot] = bytes(blob)
        state = self.compute()
        if state["free"] < 0:
            if was is None:
                self.sequences.pop(slot, None)
            else:
                self.sequences[slot] = was
            raise SndEditError(
                _tr(
                    'That sequence is {0} byte(s) too big. All ten share {1} bytes in front of the sound bank, and the bank cannot be moved. Shorten it, or shorten another one.'
                ).format(-state['free'], state['capacity'])
            )
        return state

    def would_fit(self, slot, blob):
        """The budget with `blob` in `slot`, without staging it. Used by the editor on every change."""
        was, had = self.sequences.get(slot), slot in self.sequences
        self.sequences[slot] = bytes(blob)
        try:
            return self.compute()
        finally:
            if had:
                self.sequences[slot] = was
            else:
                self.sequences.pop(slot, None)

    def clear_sequence(self, slot):
        self.sequences.pop(slot, None)

    def clear(self):
        self.sequences.clear()

    # -- the overlays' own ----------------------------------------------

    def fits_overlay(self, data, at, blob):
        """{"used", "capacity", "free"} of a sequence of an overlay."""
        room = overlay_room(data, at)
        return {"used": len(blob), "capacity": room, "free": room - len(blob)}

    def stage_overlay(self, name, data, at, blob):
        """Replace the sequence at `at` of the overlay `name` (A0C), whose bytes are `data`."""
        if not blob or blob[:4] != seq.MAGIC:
            raise SndEditError(_tr("That isn't a SEQ: it must start with \"pQES\"."))
        state = self.fits_overlay(data, at, blob)
        if state["free"] < 0:
            raise SndEditError(
                _tr(
                    "That sequence is {0} byte(s) too big. The space for it in {1} is {2} bytes, "
                    "and the data around it cannot be moved. Shorten it."
                ).format(-state["free"], name, state["capacity"])
            )
        self.overlays[name, at] = bytes(blob) + bytes([SPARE]) * state["free"]
        return state

    def overlay(self, name, data):
        """An overlay's bytes with its staged sequences in them."""
        out = None
        for (owner, at), blob in self.overlays.items():
            if owner == name and data:
                if data[at : at + 4] != seq.MAGIC:
                    raise SndEditError(_tr("{0}.BIN no longer has a sequence at 0x{1:X}.").format(name, at))
                out = out or bytearray(data)
                out[at : at + len(blob)] = blob
        return bytes(out) if out is not None else data

    def patch_overlays(self, files, read):
        """Put the staged sequences into `files`, {"A0C.BIN": bytes}; `read(name)` gets one not in it."""
        for name in {owner for owner, _at in self.overlays}:
            key = next((k for k in files if k.upper() == f"{name}.BIN"), f"{name}.BIN")
            data = files.get(key) or read(key)
            if not data:
                raise SndEditError(
                    _tr("{0} could not be read, so its edited sequence cannot be saved.").format(key)
                )
            files[key] = self.overlay(name, data)
        return files

    # -- budget --------------------------------------------------------

    def compute(self):
        """{"used", "capacity", "free"} for the sequence region."""
        start, end = seq_region(self.data)
        used = 0
        for slot in self.slots():
            blob = self.sequence(slot)
            used += _aligned(len(blob or b""))
        capacity = end - start
        return {"used": used, "capacity": capacity, "free": capacity - used}

    # -- writing -------------------------------------------------------

    def rebuild(self):
        """TOMBA2.SND with the staged sequences in it.

        The sequences keep their order and the offset table is rewritten to match. Everything from
        the first VAB on stays as it is.
        """
        if self.data is None:
            raise SndEditError(_tr("No TOMBA2.SND is loaded."))
        if not self.sequences and not self.sounds:
            return self.data

        if not self.sequences:
            out = bytearray(self.data)
            self._rebuild_sounds(out)
            return bytes(out)

        state = self.compute()
        if state["free"] < 0:
            raise SndEditError(
                _tr('The sequences need {0} bytes and only {1} are available.').format(
                    state['used'], state['capacity']
                )
            )

        start, end = seq_region(self.data)
        out = bytearray(self.data)
        # In file order, which is also the order of the offset table.
        order = sorted(self._offsets, key=lambda s: self._offsets[s])
        written, at = {}, start
        region = bytearray()
        for slot in order:
            blob = self.sequence(slot) or b""
            written[slot] = at
            region += blob + bytes(_aligned(len(blob)) - len(blob))
            at += _aligned(len(blob))
        region += bytes((end - start) - len(region))
        out[start:end] = region

        table = table_offset(self.data)
        for position, slot in enumerate(seq.RESIDENT_ORDER):
            if slot in written:
                struct.pack_into("<I", out, table + position * 4, written[slot])

        self._rebuild_sounds(out)
        return bytes(out)

    def _rebuild_sounds(self, out):
        """Write each edited group's waveforms back in place.

        The game finds them by the size table, so that is made from the lengths really written. A
        waveform is a whole number of 16-byte blocks and the table counts in units of eight.
        """
        if not self.sounds:
            return
        for (bank, index), shift in self.tone_shifts.items():
            for at in self._tone_centers(bank, index):
                out[at] = self.data[at] + shift
        touched = {bank for bank, _index in self.sounds}
        for members, start, end in groups(self.data):
            if not touched & set(members):
                continue
            state = self.compute_sounds(members[0])
            if state["free"] < 0:
                raise SndEditError(
                    _tr('The sounds in bank {0} need {1} bytes and only {2} are available.').format(
                        members[0], state['used'], state['capacity']
                    )
                )

            region = bytearray()
            lengths = {}
            for bank, index, _at, size in self.waveforms():
                if bank not in members:
                    continue
                blob = self.sounds.get((bank, index), self.data[_at : _at + size])
                lengths.setdefault(bank, []).append(len(blob))
                region += blob
            out[start : start + len(region)] = region

            body = start
            for bank in members:
                header = sfx.find_banks(self.data)[bank]
                size = sum(lengths[bank])
                struct.pack_into("<I", out, header["offset"] + 12, header["head"] + size)
                if len(members) > 1:
                    # Resident footer: ten SEQs, two VHs, then the two VBs.
                    struct.pack_into("<I", out, end + 4 * (TABLE_ENTRIES + len(members) + bank), body)
                body += size
                table = _size_table(self.data, bank)
                for position, size in enumerate(lengths.get(bank, []), start=1):
                    struct.pack_into("<H", out, table + position * 2, size // 8)


def _aligned(size):
    """Sequences start on a four-byte boundary, as the disc has them."""
    return (size + 3) & ~3


# ---------------------------------------------------------------------- The sounds
# ----------------------------------------------------------------------
#
# A VAB's waveforms lie end to end after its header, whose size table gives their lengths. Replacing
# one means rewriting all that follow. They have to fit before the next bank's header, which cannot
# move because the file's sector table points at it.
#
# Banks whose headers follow one another directly share one waveform area (the effects and music
# banks do), so they are handled as one group.


def groups(data):
    """[(bank numbers, waveform area start, area end)] in file order."""
    banks = sfx.find_banks(data)
    out, group = [], []
    for n, bank in enumerate(banks):
        group.append((n, bank))
        packed = n + 1 < len(banks) and banks[n + 1]["offset"] == bank["end"]
        if packed:
            continue
        start = group[-1][1]["end"]
        # The last sector of every span belongs to the audio loader.
        following = banks[n + 1]["offset"] if n + 1 < len(banks) else len(data)
        out.append(([number for number, _b in group], start, following - SECTOR))
        group = []
    return out


def _group_of(data, bank):
    for members, start, end in groups(data):
        if bank in members:
            return members, start, end
    raise SndEditError(_tr('There is no sound bank {0} in this file.').format(bank))


def _size_table(data, bank_index):
    """Where a bank's waveform sizes are listed."""
    bank = sfx.find_banks(data)[bank_index]
    return bank["offset"] + sfx.HEADER + sfx.PROGRAM_TABLE + bank["programs"] * sfx.TONE_TABLE
