"""Recover native overlays omitted by older translation projects."""

import mmap
from pathlib import Path

from disc.iso9660 import ISO9660Reader
from disc.iso_handler import _game_folder
from disc.source_disc import data_track
from game.builds.game_build import OVERLAYS, header_digest, layout_name


def recover_overlays(image, exe_path, destination):
    """Copy source overlays to scratch, only for the project's executable layout.

    The caller always prefers project files. Never overwrite an edited overlay
    with an original from the disc, and never write into the source project.
    """
    wanted = {name + '.BIN' for name in OVERLAYS}
    with open(data_track(image), 'rb') as stream:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            reader = ISO9660Reader(raw)
            home = _game_folder(reader) or (reader.root_lba, reader.root_size)
            files = reader.find_files(*home, wanted | {'MAIN.EXE'})
            if 'MAIN.EXE' not in files:
                return []
            original = reader.read_file(*files['MAIN.EXE'])
            project = Path(exe_path).read_bytes()
            if header_digest(original) != header_digest(project):
                original_layout = layout_name(original)
                if original_layout is None or original_layout != layout_name(project):
                    return []
            folder = Path(destination)
            folder.mkdir(parents=True, exist_ok=True)
            recovered = []
            for name in sorted(wanted & files.keys()):
                target = folder / name
                if not target.exists():
                    target.write_bytes(reader.read_file(*files[name]))
                recovered.append(str(target))
            return recovered
