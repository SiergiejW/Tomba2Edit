"""Keep the regional discs' 32-channel XA scan out of the GUI interpreter."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import resources


def resolve_channels(image, lba, tables, progress=None, sectors=None):
    # argv and files work with the windowed executable, which can have
    # neither stdin nor stdout. Only clip boundaries and channel IDs cross.
    command = (
        [sys.executable, "--voice-channel-worker"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "formats.audio.voices.voice_worker"]
    )
    with tempfile.TemporaryDirectory(prefix="tomba-voice-") as directory:
        path = Path(directory).resolve() / "channels.json"
        path.write_text(json.dumps([os.path.abspath(image), lba, tables, sectors]), encoding="utf8")
        with subprocess.Popen(
            command + [str(path)],
            cwd=resources.ROOT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child:
            try:
                while child.poll() is None:
                    if progress:
                        progress(0, 32)  # cancellation check in the indexing thread
                    try:
                        child.wait(timeout=0.1)
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if child.poll() is None:
                    child.terminate()
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, command)
        return json.loads(path.read_text(encoding="utf8"))


def main(filename):
    from formats.audio.voices import voice

    path = Path(filename)
    image, lba, tables, sectors = json.loads(path.read_text(encoding="utf8"))
    channels = voice.resolve_channels(image, lba, tables, sectors=sectors)
    path.write_text(json.dumps(channels), encoding="utf8")


if __name__ == "__main__":
    main(sys.argv[1])
