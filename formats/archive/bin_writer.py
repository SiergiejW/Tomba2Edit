"""Writes edited files back into a raw BIN data track.

A plain ISO cannot hold the XA sectors used by music and voices, so edits go into a copy of the
original track and everything else stays as it was.

    in place    when the new bytes fit the sectors the file already has
    appended    when it grew: the new copy goes after the end of the track, and its
                directory record is changed to point there

Appending is safe because that space belongs to ZZZ.DAT, a padding file that the game does not read.
The checksums of every written sector are rebuilt by disc/cdsector.py.
"""

import mmap
import os
import shutil
import struct
import re

from disc import cdsector
from disc.iso9660 import ISO9660Reader, LOGICAL_SECTOR_SIZE
from gui.i18n import tr as _tr

SECTOR = cdsector.SECTOR
DATA_AT = cdsector.DATA_AT


class BinWriteError(Exception):
    """Raised when a track can't be written, before anything is changed."""


def _read_sector(f, lba):
    f.seek(lba * SECTOR)
    return bytearray(f.read(SECTOR))


def _write_data(f, lba, payload):
    """Put 2048 bytes of user data into one sector and fix its parity.

    Past the end of the track a new sector is built, so that a larger file can be appended.
    """
    sector = _read_sector(f, lba)
    if len(sector) < SECTOR:
        f.seek(lba * SECTOR)
        f.write(cdsector.make(lba, payload))
        return
    payload = payload.ljust(LOGICAL_SECTOR_SIZE, b"\0")
    sector[DATA_AT : DATA_AT + LOGICAL_SECTOR_SIZE] = payload
    f.seek(lba * SECTOR)
    f.write(cdsector.rebuild(sector))


def _test_file(out, target, payload, need, append):
    """Batch parity work and I/O for large project snapshots, including relocated DATs."""
    for start in range(0, need, 4096):
        count = min(4096, need - start)
        pos = (target + start) * SECTOR
        out.seek(pos)
        block = bytearray() if append else bytearray(out.read(count * SECTOR))
        for j in range(count):
            begin = (start + j) * LOGICAL_SECTOR_SIZE
            part = payload[begin : begin + LOGICAL_SECTOR_SIZE]
            if append:
                block.extend(cdsector.make(target + start + j, part, defer_parity=True))
            else:
                at = j * SECTOR + DATA_AT
                block[at : at + LOGICAL_SECTOR_SIZE] = part.ljust(LOGICAL_SECTOR_SIZE, b'\0')
        out.seek(pos)
        out.write(cdsector.rebuild_many(block))


def _records(reader, data):
    """Every file's directory record: name -> (lba, size, record offset).

    The offset is the record's position in the image, used to rewrite its size and extent.
    """
    out = {}

    def walk(lba, size, depth=0):
        count = -(-size // LOGICAL_SECTOR_SIZE)
        at = 0
        blob = reader.read_sectors(lba, count)[:size]
        while at < len(blob):
            length = blob[at]
            if length == 0:
                nxt = ((at // LOGICAL_SECTOR_SIZE) + 1) * LOGICAL_SECTOR_SIZE
                if nxt <= at:
                    break
                at = nxt
                continue
            record = blob[at : at + length]
            if len(record) < 33:
                break
            name_len = record[32]
            raw = record[33 : 33 + name_len]
            entry_lba = struct.unpack("<I", record[2:6])[0]
            entry_size = struct.unpack("<I", record[10:14])[0]
            is_dir = bool(record[25] & 0x02)
            if not (name_len == 1 and raw in (b"\x00", b"\x01")):
                name = reader.clean_name(raw.decode("ascii", "ignore").strip()).upper()
                if is_dir:
                    if depth < 2:
                        walk(entry_lba, entry_size, depth + 1)
                else:
                    # offset of this record in the image, in bytes
                    sector = lba + at // LOGICAL_SECTOR_SIZE
                    inside = at % LOGICAL_SECTOR_SIZE
                    out[name] = (entry_lba, entry_size, sector, inside)
            at += length

    from disc.iso_handler import _game_folder

    walk(reader.root_lba, reader.root_size)
    folder = _game_folder(reader)
    if folder:  # a demo disc has other programs' files of the same names
        walk(*folder)
    return out


def _copy_data(source, destination):
    """Copy only the data track. If the audio shares its file, it is copied to a separate one
    (copy_audio_track), because appended data would otherwise come after the audio, where the
    game cannot read it. Returns its sectors.
    """
    from disc.source_disc import audio_start

    sectors = audio_start(source)
    shutil.copyfile(source, destination)
    if sectors is None:
        return os.path.getsize(destination) // SECTOR
    os.truncate(destination, sectors * SECTOR)
    return sectors


def patch_track(source, destination, replacements, progress=None, *, quick_test=False):
    """Copy a data track and write new file contents into the copy.

    `replacements` is {FILENAME: bytes}. Returns a note per file with whether it was written in
    place or appended.
    """
    from disc.source_disc import data_track

    source = data_track(source)
    if (
        os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination))
        or os.path.exists(destination)
        and os.path.samefile(source, destination)
    ):
        raise BinWriteError(_tr("Write the patched track to a new file. It cannot replace the "
                                "file that is being read."))
    with open(source, "rb") as f:
        try:
            whole = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            whole = f.read()
        reader = ISO9660Reader(whole)
        if reader.sector_size == SECTOR and reader.data_offset == DATA_AT:
            records = _records(reader, whole)
        else:
            records = None
        if isinstance(whole, mmap.mmap):
            whole.close()
    if records is None:
        raise BinWriteError(
            _tr(
                "{0} has {1}-byte sectors. Only a raw 2352-byte Mode 2 data track can be "
                "patched; an ISO cannot store the audio sectors."
            ).format(os.path.basename(source), reader.sector_size)
        )

    missing = [n for n in replacements if n.upper() not in records]
    if missing:
        raise BinWriteError(_tr('Not on this disc: {0}').format(', '.join(missing)))

    if progress:
        progress(_tr("copying the track"), 0, 1)
    # Where a file may grow into: after the last sector of the track.
    append_at = total_sectors = _copy_data(source, destination)

    notes = []
    with open(destination, "r+b") as out:
        for name, payload in replacements.items():
            key = name.upper()
            lba, size, rec_sector, rec_at = records[key]
            need = -(-len(payload) // LOGICAL_SECTOR_SIZE)
            have = -(-size // LOGICAL_SECTOR_SIZE)
            if need <= have:
                target = lba
                where = _tr('in place at sector {0:,}').format(lba)
            else:
                target = append_at
                append_at += need
                where = _tr('appended at sector {0:,}').format(target)
            if quick_test and need >= 48:
                _test_file(out, target, payload, need, need > have)
            else:
                for i in range(need):
                    if progress:
                        progress(f"writing {key}", i, need)
                    chunk = payload[i * LOGICAL_SECTOR_SIZE : (i + 1) * LOGICAL_SECTOR_SIZE]
                    _write_data(out, target + i, chunk)
            # the record's extent and size have to follow the data
            sector = _read_sector(out, rec_sector)
            base = DATA_AT + rec_at
            struct.pack_into("<I", sector, base + 2, target)
            struct.pack_into(">I", sector, base + 6, target)
            struct.pack_into("<I", sector, base + 10, len(payload))
            struct.pack_into(">I", sector, base + 14, len(payload))
            out.seek(rec_sector * SECTOR)
            out.write(cdsector.rebuild(sector))
            notes.append(f"{key}: {len(payload):,} bytes, {where}")
        if append_at > total_sectors:
            # CAR images declare their exact length. A grown overlay must
            # remain inside the ISO volume advertised to the emulator.
            pvd = _read_sector(out, 16)
            volume_sectors = struct.unpack_from("<I", pvd, DATA_AT + 80)[0]
            if append_at > volume_sectors:
                struct.pack_into("<I", pvd, DATA_AT + 80, append_at)
                struct.pack_into(">I", pvd, DATA_AT + 84, append_at)
                out.seek(16 * SECTOR)
                out.write(cdsector.rebuild(pvd))
    return notes


def write_sectors(destination, sectors, progress=None):
    """Write already built sectors into an existing track, at their own positions, without copying
    it. A text edit and a voice edit can then go into the same output file.

    `sectors` is {absolute lba: raw 2352-byte sector}. A VOICE.XA clip has no directory entry of its
    own, only the sectors its table names. Each sector must already have its correct EDC (see
    xa.encode_full_sector).
    """
    with open(destination, "r+b") as out:
        for i, (lba, raw) in enumerate(sectors.items()):
            if progress:
                progress(_tr("writing voice sectors"), i, len(sectors))
            if len(raw) != SECTOR:
                raise BinWriteError(_tr('Sector {0} is not {1} bytes.').format(lba, SECTOR))
            out.seek(lba * SECTOR)
            out.write(raw)
    return len(sectors)


def patch_sectors(source, destination, sectors, progress=None):
    """Copy a data track and write already built sectors into the copy, using write_sectors. For
    when `destination` has no other changes.
    """
    if os.path.abspath(source) == os.path.abspath(destination):
        raise BinWriteError(_tr("Write the patched track to a new file. It cannot replace the "
                                "file that is being read."))
    if progress:
        progress(_tr("copying the track"), 0, 1)
    _copy_data(source, destination)
    return write_sectors(destination, sectors, progress)


def write_cue(cue_path, tracks):
    """A cue sheet for a patched track plus any audio tracks beside it.

    `tracks` is [(filename, "MODE2/2352" or "AUDIO")], in order."""
    lines = []
    for index, (name, kind) in enumerate(tracks, start=1):
        lines.append(f'FILE "{name}" BINARY')
        lines.append(f"  TRACK {index:02d} {kind}")
        if kind == "AUDIO" and index > 1:
            lines.append("    INDEX 00 00:00:00")
            lines.append("    INDEX 01 00:02:00")
        else:
            lines.append("    INDEX 01 00:00:00")
    with open(cue_path, "w", encoding="ascii") as f:
        f.write("\n".join(lines) + "\n")
    return cue_path


def copy_audio_track(source, target):
    """Copy a bin/cue's second (audio) track next to a patched data track and write a cue sheet for
    both. Without it the patched .bin would have no cue and no music track.

    `source` is the original data track, used only to find its Track 2; `target` is the patched
    copy. Returns a note for the status line.
    """
    from disc.source_disc import cue_beside, data_track

    source_cue = os.fspath(source) if os.path.splitext(source)[1].lower() == ".cue" else cue_beside(source)
    source = data_track(source)
    # CAR is the full raw image consumed by the Special Edition. Its audio
    # sectors are already in the image; an invented CUE is not part of it.
    if os.path.splitext(target)[1].lower() == ".car":
        return _tr("Saved as a Special Edition CAR image.")
    if source_cue:
        return _copy_cue_tracks(source_cue, source, target)

    folder = os.path.dirname(source)
    stem = os.path.basename(source)
    audio = None
    if "Track 1" in stem:
        candidate = os.path.join(folder, stem.replace("Track 1", "Track 2"))
        if os.path.exists(candidate):
            audio = candidate
    out_dir = os.path.dirname(target)
    out_stem = os.path.splitext(os.path.basename(target))[0]
    tracks = [(os.path.basename(target), "MODE2/2352")]
    note = ""
    if audio:
        copied = os.path.join(out_dir, out_stem + " (Track 2).bin")
        if os.path.abspath(copied) != os.path.abspath(audio):
            shutil.copyfile(audio, copied)
        tracks.append((os.path.basename(copied), "AUDIO"))
        note = _tr("The audio track was copied next to it.")
    cue = write_cue(os.path.join(out_dir, out_stem + ".cue"), tracks)
    return (note + _tr(' Cue sheet: {0}').format(os.path.basename(cue))).strip()


def _copy_music(source, destination, start):
    """Everything from sector `start` of `source`, as a separate file."""
    if os.path.exists(destination) and os.path.samefile(source, destination):
        raise BinWriteError(_tr("An output audio file is the same as its source."))
    with open(source, "rb") as f, open(destination, "wb") as out:
        f.seek(start * SECTOR)
        shutil.copyfileobj(f, out, 1 << 22)


def _copy_cue_tracks(source_cue, source, target):
    """Copy every referenced file and keep track indices and pregaps.

    The audio of a combined BIN is written to a separate file, with its times counted from the start
    of that file. Split dumps can use any names for their audio files, so the names are taken from
    the CUE.
    """
    from disc.source_disc import _ANY_INDEX_RE, _TRACK_RE, audio_start

    split = audio_start(source)
    inside = moved = False
    file_line = re.compile(r'^(\s*FILE\s+)(?:"([^"]+)"|(\S+))(.*)$', re.I)
    folder = os.path.dirname(os.path.abspath(source_cue))
    out_dir = os.path.dirname(os.path.abspath(target))
    out_stem = os.path.splitext(os.path.basename(target))[0]
    cue_target = os.path.join(out_dir, out_stem + ".cue")
    if os.path.normcase(os.path.abspath(source_cue)) == os.path.normcase(cue_target):
        raise BinWriteError(
            _tr("The output cue would overwrite the source cue. " "Choose another output name or folder.")
        )
    mapped = {os.path.normcase(os.path.abspath(source)): os.path.basename(target)}
    copies, lines = [], []
    with open(source_cue, "r", encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            match = file_line.match(line.rstrip("\r\n"))
            if match:
                listed = os.path.abspath(os.path.join(folder, match.group(2) or match.group(3)))
                key = os.path.normcase(listed)
                if key not in mapped:
                    if not os.path.isfile(listed):
                        raise BinWriteError(_tr("The cue's audio file is missing: {0}").format(listed))
                    suffix = os.path.splitext(listed)[1] or ".bin"
                    name = f"{out_stem} (Track {len(mapped) + 1 + (split is not None)}){suffix}"
                    copied = os.path.join(out_dir, name)
                    if (
                        os.path.normcase(copied) != key
                        and os.path.exists(copied)
                        and os.path.samefile(copied, listed)
                    ):
                        raise BinWriteError(_tr("An output audio file is the same as its source."))
                    copies.append((listed, copied))
                    mapped[key] = name
                line = f'{match.group(1)}"{mapped[key]}"{match.group(4)}\n'
                inside, moved = split is not None and mapped[key] == os.path.basename(target), False
            match = _TRACK_RE.match(line)
            if match and inside and not moved and match.group(1).upper().startswith("AUDIO"):
                name = f"{out_stem} (Track 2){os.path.splitext(target)[1]}"
                _copy_music(source, os.path.join(out_dir, name), split)
                lines.append(f'FILE "{name}" BINARY\n')
                moved = True
            match = _ANY_INDEX_RE.match(line)
            if match and moved:
                minute, second, frame = map(int, match.groups()[1:])
                at = (minute * 60 + second) * 75 + frame - split
                line = f"{match.group(1)}{at // 4500:02d}:{at // 75 % 60:02d}:{at % 75:02d}\n"
            lines.append(line)
    for listed, copied in copies:
        if os.path.normcase(listed) != os.path.normcase(copied):
            shutil.copyfile(listed, copied)
    with open(cue_target, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return _tr('Copied {0} audio file(s). Cue sheet: {1} (original track indices preserved).').format(
        len(copies), os.path.basename(cue_target)
    )
