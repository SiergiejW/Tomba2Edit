"""A standalone copy of one area's native resources for level authoring."""

import json
import os
from pathlib import Path
import struct
import tempfile
import zipfile

from formats.archive import repacker
from game.levels import area_settings
from gui.i18n import tr as _tr


def resources(dat, idx, img, chunk):
    """Rebase one IDX record onto private DAT and IMG files, retaining aliases."""
    sector = repacker.CHUNK_SIZE
    header = bytearray(idx[chunk * sector : (chunk + 1) * sector])
    if len(header) != sector:
        raise ValueError(_tr("The selected level has no complete index record."))
    (info,) = repacker._idx_chunks_from_bytes(header, len(dat))
    start, end = info["img_start"], info["img_end"]
    if end > len(img):
        raise ValueError(_tr("The level's texture data is incomplete."))
    ranges = [(info["dat_start"], info["dat_end"]), *info["trail_ranges"]]
    blocks = []
    for low, high in sorted((a, b) for a, b in ranges if b > a):
        low -= low % sector
        high = ((high + sector - 1) // sector) * sector
        if blocks and low <= blocks[-1][1]:
            blocks[-1][1] = max(high, blocks[-1][1])
        else:
            blocks.append([low, high])
    # Offset zero marks an empty TRAIL entry.
    output = bytearray(sector)
    relocations = []
    for low, high in blocks:
        relocations.append((low, high, len(output) - low))
        output.extend(repacker.pad_to_sector(dat[low:high]))

    def relocate(pair):
        low, high = pair
        if low == high:
            return (0, 0)
        delta = next(d for a, b, d in relocations if a <= low and high <= b)
        return low + delta, high + delta

    struct.pack_into("<4I", header, 0, 0, end - start, *relocate(ranges[0]))
    for i, pair in enumerate(ranges[1:]):
        struct.pack_into("<II", header, repacker.HEADER_SIZE + i * 8, *relocate(pair))
    return bytes(output), bytes(header), img[start:end]


def export(path, dat, idx, img, overlay, exe, chunk, area, purified):
    music = area_settings.music_offset(exe, area, purified)
    data, index, textures = resources(dat, idx, img, chunk)
    overlay_name = f"A0{'0123456789ABCDEFGHIJKL'[area]}.BIN"
    manifest = dict(
        version=1,
        name=Path(path).stem,
        template_area=area,
        template_chunk=chunk,
        purified=purified,
        overlay=overlay_name,
        bgm=exe[music],
        arrivals=area_settings.arrivals(exe, area),
    )
    with tempfile.NamedTemporaryFile(dir=Path(path).parent, delete=False) as temp:
        temporary = temp.name
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, blob in (
                ("TOMBA2.IDX", index),
                ("TOMBA2.DAT", data),
                ("TOMBA2.IMG", textures),
                (overlay_name, overlay),
                ("level.json", json.dumps(manifest, indent=2).encode()),
            ):
                archive.writestr(name, blob)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
