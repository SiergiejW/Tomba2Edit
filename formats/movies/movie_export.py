"""Exports a movie: a still, a PNG sequence, the soundtrack, a video file or the raw sectors. Only
the video file needs ffmpeg.
"""

import os
import subprocess

from formats.audio import audio_export
from gui.i18n import tr as _tr

# What a video can be saved as: MP4 for sharing, lossless AVI for editing.
#
# The disc's audio is 37800 Hz, which AAC does not support. It is resampled up to 44100, because
# ffmpeg would choose 32000 and lose the high notes. MKV and AVI keep 37800.
FORMATS = {
    ".mp4": [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "16",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "44100",
    ],
    ".mkv": ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", "-c:a", "flac"],
    ".avi": ["-c:v", "ffv1", "-c:a", "pcm_s16le"],
}


class ExportError(Exception):
    """Raised when an export cannot be written."""


def have_ffmpeg():
    return audio_export.ffmpeg_path() is not None


def save_png(path, rgb):
    """One frame as a PNG."""
    from PIL import Image

    Image.fromarray(rgb).save(path)
    return path


def safe_name(text):
    return audio_export.safe_name(text, fallback="movie")


def write_video(path, movie, frames, wav=None, progress=None):
    """Write `frames`, an iterable of (h, w, 3) uint8 arrays, as a video file, with `wav` as its
    sound if given.

    The frames go to ffmpeg through a pipe as raw RGB. The audio is written to a temporary WAV
    beside the output.
    """
    ffmpeg = audio_export.ffmpeg_path()
    if not ffmpeg:
        raise ExportError(
            _tr(
                "Saving a video needs ffmpeg, which was not found. You can save the frames as "
                "PNGs and the sound as a WAV without it, with no loss of quality."
            )
        )
    suffix = os.path.splitext(path)[1].lower()
    if suffix not in FORMATS:
        raise ExportError(
            _tr("{0} is not a supported output format. Use one of {1}.").format(
                suffix or 'that', ', '.join(sorted(FORMATS))
            )
        )

    import tempfile

    audio_path = None
    try:
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{movie.width}x{movie.height}",
            "-r",
            f"{movie.fps:.6f}",
            "-i",
            "pipe:0",
        ]
        if wav:
            handle, audio_path = tempfile.mkstemp(suffix=".wav")
            with os.fdopen(handle, "wb") as f:
                f.write(wav)
            command += ["-i", audio_path]
        command += FORMATS[suffix]
        if wav:
            command += ["-shortest"]
        command += [path]

        done = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            for number, rgb in enumerate(frames):
                done.stdin.write(rgb.tobytes())
                if progress is not None and not progress(number):
                    done.stdin.close()
                    done.terminate()
                    raise ExportError(_tr("Cancelled."))
            done.stdin.close()
        except BrokenPipeError:
            pass  # ffmpeg failed; the reason is in its stderr
        errors = done.stderr.read().decode("utf-8", "replace").strip()
        if done.wait() != 0:
            raise ExportError(errors or _tr("ffmpeg failed"))
        return path
    finally:
        if audio_path and os.path.exists(audio_path):
            try:
                os.remove(audio_path)
            except OSError:
                pass


def write_sequence(folder, stem, frames, progress=None):
    """Every frame as its own PNG, numbered. Returns how many landed."""
    from PIL import Image

    os.makedirs(folder, exist_ok=True)
    written = 0
    for number, rgb in enumerate(frames):
        Image.fromarray(rgb).save(os.path.join(folder, f"{stem}_{number:05d}.png"))
        written += 1
        if progress is not None and not progress(number):
            break
    return written


def write_str(path, movie):
    """The movie's own sectors, unchanged."""
    with open(path, "wb") as f:
        f.write(movie.sectors_bytes())
    return path
