"""Which files of the disc make up an area."""

import os
import struct

from formats.archive import format_detect
from game.simulation import scene_cache
from gui import i18n
from gui.i18n import tr as _tr
from gui.level.scene import addresses
from gui.level.scene.constants import PURIFIED_OFFSET, STOPPED_AREAS, TRAILER_BYTES
import formats.level_geometry.mdat as mdat


def stopped_chunk(chunk):
    """The DAT chunk the game loads for this area while time is stopped:
    a real stopped-time save runs a purifiable area's purified chunk."""
    return chunk + PURIFIED_OFFSET if chunk - 4 in STOPPED_AREAS else chunk


def donor_page(chunk_index, exe_path, overlay_path):
    """The template of a level the project adds, None for the game's own."""
    from game.levels import new_levels

    if chunk_index is None or chunk_index < new_levels.FIRST or not exe_path or not overlay_path:
        return None
    with open(exe_path, "rb") as exe, open(overlay_path, "rb") as overlay:
        return new_levels.donor(chunk_index, exe.read(), overlay.read())


def area_files(idx_path, chunk_index):
    """(dat_start, [(file index, id, offset, size), ...]) for one area.

    Reads the SDAT like formats/archive/idx_parser.py, but without building a tree.
    """
    with open(idx_path, "rb") as idx:
        idx.seek(chunk_index * 0x800)
        _img0, _img1, start, end, count = struct.unpack("<5I", idx.read(20))
        if not count or end <= start:
            return start, []
        pointers = struct.unpack(f"<{count}I", idx.read(count * 4))
    entries = [(v >> 24, v & 0xFFFFFF) for v in pointers]
    files = []
    for i, (file_id, offset) in enumerate(entries):
        following = entries[i + 1][1] if i + 1 < len(entries) else end - start
        files.append((i, file_id, offset, following - offset))
    return start, files


def trail_files(idx_path, chunk_index):
    """[(address, size), ...] for every file in an area's trailer.

    The trailer is the last 0x700 bytes of the area's IDX chunk, holding
    start/end pairs of absolute DAT addresses - the same walk
    formats/archive/idx_parser.py does to build the NN_TRAIL folder."""
    with open(idx_path, "rb") as idx:
        idx.seek(chunk_index * 0x800 + (0x800 - TRAILER_BYTES))
        raw = idx.read(TRAILER_BYTES)
    if len(raw) < TRAILER_BYTES:
        return []
    values = struct.unpack(f"<{TRAILER_BYTES // 4}I", raw)
    return [
        (values[i], values[i + 1] - values[i])
        for i in range(0, len(values) - 1, 2)
        if values[i + 1] > values[i]
    ]


def room_entries(idx_path, dat_path, chunk_index):
    """Every MDAT that makes up this area's level, as [(address, size, where it came from), ...].

    A level can be several MDATs in one world. The Water Temple keeps its rooms in the TRAIL, the
    Ranch Area has the room and the flight over it, and the Ranch Summit the main level and the
    minigame.

    The SDAT ones come from formats.level_geometry.mdat.area_mdat_entries. The trailer's have no id,
    so they are recognised by their bytes.
    """
    out = []
    try:
        start, files = area_files(idx_path, chunk_index)
        ids = {index: file_id for index, file_id, _o, _s in files}
        found = mdat.area_mdat_entries(idx_path, dat_path, chunk_index)
    except (OSError, ValueError, struct.error):
        return []
    for index, dat_start, offset, size in sorted(
        found, key=lambda e: (ids.get(e[0]) != addresses.ROOM_ID, e[0])
    ):
        out.append((dat_start + offset, size, f"id {ids.get(index, '?')}"))
    for address, size in trail_files(idx_path, chunk_index):
        try:
            best = format_detect.identify_at(dat_path, address, size)
        except (OSError, ValueError, struct.error):
            continue
        if best and best[0].kind == "MDAT":
            out.append((address, size, _tr('trail 0x{0:X}').format(address)))
    return out


def scene_name(dat_path, idx_path, chunk_index, overlay_path, exe_path, progress, fast=False):
    """The key a scene is kept under in game/simulation/scene_cache.py."""
    return scene_cache.key(
        dat_path,
        idx_path,
        chunk_index,
        overlay_path or "",
        exe_path or "",
        progress,
        i18n.language,
        "run-states-v2",
        os.path.join(os.path.dirname(dat_path), "tombadict.json"),
        *(("fast-static-v5",) if fast else ()),
    )
