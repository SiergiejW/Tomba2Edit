"""Finds the STR movies and takes them apart.

An STR is a run of CD sectors: seven of video, one of audio, over and over. A video sector has a
32-byte header with its frame number, then 2016 bytes of that frame, decoded by
formats/movies/mdec.py. An audio sector is CD-XA, decoded by formats/audio/xa.py.

    a bin/cue data track         picture and sound
    a 2048-byte .iso             picture only
    an extracted MOVIE\\*.STR     picture only

Sound sectors hold 2324 bytes, so copies at 2048 bytes a sector have lost part of them.
"""

import mmap
import os
import struct

from formats.movies import mdec
from formats.audio import xa
from disc.iso9660 import ISO9660Reader

# The magic on a video sector's header: 0x0160, then 0x8001 for video.
VIDEO_MAGIC = 0x80010160
SECTOR_HEADER = 32
FLAT_SECTOR = 2048  # the user data of a sector, for every sector size

# The movies, in the order they are shown.
NAMES = ("LOGO.STR", "OP.STR", "END.STR")

# The drive plays a movie at double speed: 150 sectors a second. Used to
# work out the frame rate when a movie has no audio to measure against.
SECTORS_PER_SECOND = 150.0


class StrError(Exception):
    """Raised when a file cannot be read as an STR."""


READ_AT_ONCE = 512


class Movie:
    """One STR, indexed but not yet decoded.

    Indexing walks every sector once, which is a second or so for the
    24 MB END.STR, and after it a frame can be decoded on its own -
    every frame in an STR stands alone, so seeking is free."""

    def __init__(self, name, path, lba, count, stride=FLAT_SECTOR, offset=0):
        self.name = name
        self.path = path
        self.lba = lba  # 0 for an extracted file
        self.count = count  # sectors
        self.stride = stride  # bytes a sector in the file it is in
        self.offset = offset  # where user data starts in one
        self.width = 0
        self.height = 0
        self.version = 0
        self.frames = []  # [[sector index, ...], ...]
        self.audio_sectors = []
        self.rate = 37800
        self.channels = 2
        self._index()

    # --- reading sectors ------------------------------------------------

    @property
    def raw(self):
        """Whether this copy has whole CD sectors, which are needed for audio."""
        return self.stride == xa.SECTOR

    def _sectors(self, handle):
        """(index, sector) for every whole one, read a few hundred at a time."""
        for first in range(0, self.count, READ_AT_ONCE):
            handle.seek((self.lba + first) * self.stride)
            run = handle.read(min(READ_AT_ONCE, self.count - first) * self.stride)
            for n in range(len(run) // self.stride):
                yield first + n, run[n * self.stride : (n + 1) * self.stride]
            if len(run) < min(READ_AT_ONCE, self.count - first) * self.stride:
                return

    def _sector(self, handle, index):
        handle.seek((self.lba + index) * self.stride)
        return handle.read(self.stride)

    def _payload(self, sector):
        """The 2048 bytes of user data in a sector, for every sector size."""
        return sector[self.offset : self.offset + FLAT_SECTOR]

    def _index(self):
        """Read the movie once and store the position of every frame's sectors.

        Frames are identified by the number in their sector headers, so a movie that ends in the
        middle of a frame still lists its complete frames.
        """
        frames = {}
        order = []
        with open(self.path, "rb") as f:
            for index, sector in self._sectors(f):
                if self.raw:
                    submode = sector[xa.SUBHEADER + 2]
                    if submode & 0x24 == 0x24:  # Form 2 audio
                        self.audio_sectors.append(index)
                        self.rate, self.channels = _coding(sector[xa.SUBHEADER + 3])
                        continue
                payload = self._payload(sector)
                if len(payload) < SECTOR_HEADER:
                    continue
                magic, chunk, chunks, number, size, width, height = struct.unpack_from("<IHHIIHH", payload, 0)
                if magic != VIDEO_MAGIC:
                    continue
                if not self.width:
                    self.width, self.height = width, height
                    header = mdec.frame_header(payload[SECTOR_HEADER:])
                    self.version = header[2] if header else 0
                if number not in frames:
                    frames[number] = [None] * chunks
                    order.append(number)
                pieces = frames[number]
                if chunk < len(pieces):
                    pieces[chunk] = index
        self.frames = [frames[n] for n in order if all(piece is not None for piece in frames[n])]

    # --- what the movie is ----------------------------------------------

    @property
    def has_audio(self):
        return bool(self.audio_sectors)

    @property
    def audio_samples(self):
        """Samples per channel in the movie's audio."""
        return len(self.audio_sectors) * xa.SAMPLES_PER_SECTOR // max(self.channels, 1)

    @property
    def fps(self):
        """Frames a second.

        The movie is as long as its soundtrack, so this is the number of frames divided by that.
        Without audio it is the rate the drive reads at.
        """
        if not self.frames:
            return 0.0
        if self.has_audio and self.audio_samples:
            return len(self.frames) / (self.audio_samples / self.rate)
        return len(self.frames) * SECTORS_PER_SECOND / max(self.count, 1)

    @property
    def duration(self):
        """Seconds."""
        return len(self.frames) / self.fps if self.fps else 0.0

    # --- getting the pictures and the sound out -------------------------

    def frame_bytes(self, number):
        """The demuxed bitstream of frame `number`, with its header.

        Opens the file on every call, because the panel decodes in a worker thread while an export
        decodes in the GUI thread, and they cannot share a file position.
        """
        pieces = self.frames[number]
        out = bytearray()
        size = 0
        with open(self.path, "rb") as f:
            for place, index in enumerate(pieces):
                payload = self._payload(self._sector(f, index))
                if not place:
                    # The header has the size of the frame's data. The bytes after it are unused.
                    size = struct.unpack_from("<I", payload, 0x0C)[0]
                out += payload[SECTOR_HEADER:]
        return bytes(out[:size]) if 0 < size <= len(out) else bytes(out)

    def frame(self, number):
        """Frame `number` as an (h, w, 3) uint8 RGB array."""
        return mdec.decode(self.frame_bytes(number), self.width, self.height)

    def wav(self):
        """The movie's soundtrack as WAV bytes, or None if it has none."""
        if not self.has_audio:
            return None
        with open(self.path, "rb") as f:
            samples, rate, speakers = xa.decode_channel(f, self.lba, self.audio_sectors)
        return xa.wav_bytes(samples, rate, speakers)

    def sectors_bytes(self):
        """The movie's sectors, as stored on the disc.

        A raw copy, so the result from a BIN is a 2352-byte STR, supported by ffmpeg and emulators.
        """
        with open(self.path, "rb") as f:
            f.seek(self.lba * self.stride)
            return f.read(self.count * self.stride)


def _coding(byte):
    """(rate, channels) from an XA sector's coding byte."""
    channels, rate, _bits = xa.coding(byte)
    return rate, channels


def find(source):
    """Every movie in `source`, as [Movie, ...].

    `source` is a bin/cue data track, or a folder - either the disc's
    root with a MOVIE in it, or the MOVIE folder itself."""
    if source and os.path.isdir(source):
        return _from_folder(source)
    return _from_image(source)


def _from_folder(folder):
    """Movies out of an extracted CD folder. Video only - see the module
    docstring on what a 2048-byte extraction costs."""
    places = [folder, os.path.join(folder, "MOVIE")]
    out = []
    for place in places:
        if not os.path.isdir(place):
            continue
        listing = {name.upper(): name for name in os.listdir(place)}
        for wanted in NAMES:
            name = listing.get(wanted)
            if not name:
                continue
            path = os.path.join(place, name)
            size = os.path.getsize(path)
            if size % FLAT_SECTOR:
                continue
            try:
                out.append(Movie(wanted, path, 0, size // FLAT_SECTOR))
            except (OSError, struct.error) as e:
                raise StrError(f"{wanted}: {e}") from e
        if out:
            break
    return [movie for movie in out if movie.frames]


def _from_image(image):
    """Movies from a disc image with any sector size.

    A raw track with 2352-byte sectors includes the audio. A 2048-byte .iso does not have the audio,
    but its video is complete.
    """
    if not image or not os.path.isfile(image):
        return []
    with open(image, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            data = f.read()
        try:
            try:
                reader = ISO9660Reader(data)
            except Exception:
                return []  # no filesystem: a CD audio track
            found = _walk(reader)
            stride, offset = reader.sector_size, reader.data_offset
        finally:
            if isinstance(data, mmap.mmap):
                data.close()

    out = []
    for wanted, lba, size in found:
        try:
            out.append(Movie(wanted, image, lba, size // FLAT_SECTOR, stride, offset))
        except (OSError, struct.error) as e:
            raise StrError(f"{wanted}: {e}") from e
    return [movie for movie in out if movie.frames]


def _walk(reader, depth=2):
    """[(name, lba, byte size), ...] for the movies in an open image.

    The directory gives the size in 2048-byte units for every sector, including the audio ones, so
    Movie can calculate the sector count from it.
    """
    found = []

    def visit(lba, size, level=0):
        for entry in reader.list_directory(lba, size):
            name = reader.clean_name(entry.name)
            if not name:
                continue
            if entry.is_dir:
                if level < depth:
                    visit(entry.lba, entry.size, level + 1)
            elif name.upper() in NAMES:
                found.append((name.upper(), entry.lba, entry.size))

    visit(reader.root_lba, reader.root_size)
    return [item for name in NAMES for item in found if item[0] == name]
