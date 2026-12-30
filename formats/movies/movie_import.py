"""Replaces a movie's picture and sound with those of a video file.

The new movie uses the same sectors as the old one, so it has the same length, frame rate and size.
A longer video is cut, and a shorter one ends in black and silence.
"""

import json
import os
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from disc import cdsector
from formats.audio import audio_export, xa
from formats.movies import mdec, mdec_encode, psxstr
from gui.i18n import tr as _tr

CHUNK = psxstr.FLAT_SECTOR - psxstr.SECTOR_HEADER
USER_DATA = 24  # where a raw sector's user data starts
_HIDDEN = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


class ImportFailed(Exception):
    """Raised when a file cannot replace a movie."""


def _ffmpeg():
    path = audio_export.ffmpeg_path()
    if not path:
        raise ImportFailed(_tr("Importing a video needs ffmpeg, which was not found."))
    return path


def probe(path):
    """{"video": bool, "audio": bool, "seconds": float} of a media file."""
    ffmpeg = _ffmpeg()
    folder, name = os.path.split(ffmpeg)
    ffprobe = os.path.join(folder, name.lower().replace("ffmpeg", "ffprobe"))
    command = [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type:stream_disposition=attached_pic", "-of", "json", path]
    try:
        out = subprocess.run(command, capture_output=True, **_HIDDEN)
        info = json.loads(out.stdout or b"{}")
        streams = info.get("streams", ())
    except OSError:  # ffmpeg without ffprobe: read what it prints about the file
        text = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True, **_HIDDEN).stderr.decode("utf-8", "replace")
        streams = [{"codec_type": kind} for kind in ("video", "audio") if f"{kind.title()}: " in text]
        info = {}
        if "Duration: " in text:
            hours, minutes, seconds = text.split("Duration: ")[1].split(",")[0].split(":")
            if seconds[:1].isdigit():
                info = {"format": {"duration": int(hours) * 3600 + int(minutes) * 60 + float(seconds)}}
    kinds = {s.get("codec_type") for s in streams if not s.get("disposition", {}).get("attached_pic")}
    if not kinds & {"video", "audio"}:
        raise ImportFailed(_tr("{0} has no picture or sound that ffmpeg can read.").format(os.path.basename(path)))
    seconds = float(info.get("format", {}).get("duration") or 0)
    return {"video": "video" in kinds, "audio": "audio" in kinds, "seconds": seconds}


def frames(path, movie):
    """The video's pictures at the movie's size and frame rate, as (h, w, 3) arrays. Bars are added
    when its shape is different."""
    size = f"{movie.width}:{movie.height}"
    shape = (
        f"fps={movie.fps:.6f},scale=trunc(iw*sar/2)*2:ih,setsar=1,"
        f"scale={size}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={size}:(ow-iw)/2:(oh-ih)/2"
    )
    command = [_ffmpeg(), "-v", "error", "-i", path, "-map", "0:V:0", "-vf", shape]
    command += ["-frames:v", str(len(movie.frames)), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    length = movie.width * movie.height * 3
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_HIDDEN)
    try:
        while len(data := process.stdout.read(length)) == length:
            yield np.frombuffer(data, np.uint8).reshape(movie.height, movie.width, 3)
    finally:
        process.stdout.close()
        process.terminate()
        process.wait()


def sound(path, movie):
    """The file's sound at the movie's rate as an int16 array, (n,) or (n, 2)."""
    command = [_ffmpeg(), "-v", "error", "-i", path, "-map", "0:a:0", "-ac", str(movie.channels)]
    command += ["-ar", str(movie.rate), "-t", f"{movie.duration + 1:.3f}", "-f", "s16le", "pipe:1"]
    done = subprocess.run(command, capture_output=True, **_HIDDEN)
    if done.returncode:
        raise ImportFailed(done.stderr.decode("utf-8", "replace").strip() or _tr("ffmpeg failed"))
    samples = np.frombuffer(done.stdout, "<i2")
    return samples.reshape(-1, 2) if movie.channels == 2 else samples


def replace(movie, target, pictures=None, samples=None, progress=None):
    """Write `movie` to the file `target` as raw sectors with other pictures, sound or both. What is
    None stays as it is."""
    if not movie.raw:
        raise ImportFailed(_tr("Movies can only be replaced on a disc opened from its .cue or .bin file."))
    data = np.frombuffer(movie.sectors_bytes(), np.uint8).reshape(-1, xa.SECTOR).copy()
    work = len(movie.frames) * (pictures is not None) + len(movie.audio_sectors) * (samples is not None)
    done = 0
    if pictures is not None:
        done = _put_pictures(movie, data, pictures, progress, work)
    if samples is not None and movie.has_audio:
        first = done
        bodies = xa.encode_stream(
            samples,
            len(movie.audio_sectors),
            progress and (lambda n, total: progress(first + (work - first) * n // total, work)),
        )
        for index, body in zip(movie.audio_sectors, bodies):
            data[index] = np.frombuffer(xa.with_audio(data[index].tobytes(), body), np.uint8)
    with open(target, "wb") as f:
        f.write(data.tobytes())


def _put_pictures(movie, data, pictures, progress, work):
    most_words = max(mdec.frame_header(movie.frame_bytes(n))[0] for n in range(len(movie.frames)))
    pictures = iter(pictures)
    black = np.zeros((movie.height, movie.width, 3), np.uint8)
    changed = []

    def encoded(job):
        sectors, picture = job
        return mdec_encode.encode(picture, len(sectors) * CHUNK, most_words)

    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for first in range(0, len(movie.frames), 32):
            batch = [(sectors, next(pictures, black)) for sectors in movie.frames[first : first + 32]]
            for (sectors, _picture), frame in zip(batch, pool.map(encoded, batch)):
                for place, index in enumerate(sectors):
                    piece = frame[place * CHUNK : (place + 1) * CHUNK].ljust(CHUNK, b"\0")
                    user = data[index, USER_DATA : USER_DATA + psxstr.FLAT_SECTOR]
                    user[psxstr.SECTOR_HEADER :] = np.frombuffer(piece, np.uint8)
                    user[12:16] = np.frombuffer(struct.pack("<I", len(frame)), np.uint8)
                    user[20:28] = np.frombuffer(frame[:8], np.uint8)
                    changed.append(index)
            if progress:
                progress(first + len(batch), work)
    if hasattr(pictures, "close"):
        pictures.close()
    for first in range(0, len(changed), 512):
        rows = changed[first : first + 512]
        fixed = cdsector.rebuild_many(data[rows].tobytes())
        data[rows] = np.frombuffer(bytes(fixed), np.uint8).reshape(-1, xa.SECTOR)
    return len(movie.frames)


def open_replaced(name, path):
    """A file replace() wrote, as a Movie."""
    return psxstr.Movie(name, path, 0, os.path.getsize(path) // xa.SECTOR, xa.SECTOR, USER_DATA)


def fits(movie, path):
    """Whether a raw .STR file has the same layout as `movie`, so that it can take its place."""
    if os.path.getsize(path) != movie.count * xa.SECTOR:
        return False
    other = open_replaced(movie.name, path)
    return (other.audio_sectors, len(other.frames), other.width, other.height) == (
        movie.audio_sectors,
        len(movie.frames),
        movie.width,
        movie.height,
    )


def write_to_disc(track, replaced):
    """Put replaced movies ({name: path}) into a disc track. Returns the names written."""
    written = []
    for movie in psxstr.find(track):
        path = replaced.get(movie.name)
        if not path:
            continue
        if os.path.getsize(path) != movie.count * xa.SECTOR:
            raise ImportFailed(_tr("The replaced {0} was made for another version of the disc.").format(movie.name))
        with open(path, "rb") as f:
            data = np.frombuffer(f.read(), np.uint8).reshape(-1, xa.SECTOR).copy()
        data[:, 12:15] = [cdsector.msf(movie.lba + n) for n in range(len(data))]
        with open(track, "r+b") as f:
            f.seek(movie.lba * xa.SECTOR)
            f.write(data.tobytes())
        written.append(movie.name)
    return written
