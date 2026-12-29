"""Which VRAM an area has loaded.

Every textured view needs the 1 MB of video memory its area would have had. It is assembled from the
area's own IMG chunk and, for the character models, the chunk shared by all areas.
"""

import numpy as np
import os

from formats.audio.voices import voice
from psx.vram_viewer import vram_index_image
from gui.main_window.common import COMMON_VRAM_AREA


class VramMixin:
    """Finds the VRAM contents of an area.

    Mixed into MainWindow and uses its attributes through self.
    """

    def overlay_name_for_area(self, chunk_index):
        """The BIN the game runs for an IDX area, including purified areas."""
        chunk = chunk_index or 0
        name = self.OVERLAY_NAMES.get(chunk + 6)
        if (not name or not name.startswith("A0")) and chunk >= self.PURIFIED_OFFSET:
            # A purified area has no overlay of its own and uses the original area's. For AREA_1A,
            # 1C and 1D chunk + 6 would give SOP/OPN/CRD.BIN, which are the menus and cutscenes.
            name = self.OVERLAY_NAMES.get(chunk - self.PURIFIED_OFFSET + 6)
        return name

    def overlay_for_area(self, chunk_index):
        """The Axx.BIN belonging to an area, or None if there isn't one
        or the disc was opened somewhere without a BIN folder."""
        from game.levels import level_files, new_levels

        if chunk_index >= new_levels.FIRST and self.dat_file:
            if getattr(self, "_level_files", None) is None:
                self._level_files = level_files.LevelFiles(self.dat_file)
            return self._level_files.overlay(chunk_index)
        name = self.overlay_name_for_area(chunk_index)
        return self.bin_file_path(name) if name else None

    def bin_file_path(self, name):
        """Where BIN/`name` is for the open game or project, taken out of
        the disc image if need be, or None."""
        if not self.dat_file:
            return None
        root = os.path.dirname(os.path.dirname(os.path.dirname(self.dat_file)))
        for folder in (
            os.path.join(root, "BIN"),
            os.path.join(os.path.dirname(os.path.dirname(self.dat_file)), "BIN"),
            # For an ISO that was opened directly, TOMBA2.DAT is in the root of a temporary folder
            # with BIN/ next to it - see ISOHandler.extract_iso.
            os.path.join(os.path.dirname(self.dat_file), "BIN"),
        ):
            path = os.path.join(folder, name)
            if os.path.exists(path):
                return path
        recovered = getattr(self, '_recovered_overlays', {})
        if name.upper() in recovered:
            return recovered[name.upper()]
        # A disc opened as an image has no BIN folder on disk, so this overlay is extracted and
        # cached.
        image = getattr(self, "current_iso_path", None)
        if image and self.iso_handler and self.iso_handler.get_temp_dir():
            cached = os.path.join(self.iso_handler.get_temp_dir(), name)
            if os.path.exists(cached):
                return cached
            data = voice.extract_file(image, name)
            if data:
                with open(cached, "wb") as f:
                    f.write(data)
                return cached
        return None

    @staticmethod
    def _area_chunk_index(item):
        """The AREA_NN number of a file row (from its folder's parent, or the folder itself), or
        None. The label includes a count, "AREA_04 (41)", so only the first word is parsed.
        """
        parent = item.parent()
        if parent is None:
            return None
        for candidate in (parent.parent(), parent):
            if candidate is not None and candidate.text().startswith("AREA_"):
                try:
                    return int(candidate.text().split("_")[1].split()[0], 16)
                except ValueError:
                    return None
        return None

    def _load_area_vram_bytes(self, chunk_index, merge_common=False):
        """This area's TOMBA2.IMG chunk, unpacked to raw VRAM. None, with a printed reason, if there
        is none or it cannot be read; callers go on without it.

        `merge_common` fills empty places from AREA_01, which is always loaded and has textures the
        characters use. The two never overlap on the retail disc.
        """
        if chunk_index is None or not self.dat_file:
            return None
        cache = getattr(self, "_area_vram_cache", None)
        if cache is None:
            cache = self._area_vram_cache = {}
        key = (chunk_index, bool(merge_common))
        if key in cache:
            return cache[key]
        # _chunk_vram caches the unpacked chunk and clears it when TOMBA2.IMG changes.
        vram = self._chunk_vram(chunk_index)

        if not merge_common or chunk_index == COMMON_VRAM_AREA:
            cache[key] = vram
            return vram
        common = self._load_area_vram_bytes(COMMON_VRAM_AREA)
        if common is None:
            cache[key] = vram
            return vram
        if vram is None:
            cache[key] = common
            return common
        own = np.frombuffer(bytes(vram), dtype=np.uint8).copy()
        shared = np.frombuffer(bytes(common), dtype=np.uint8)
        empty = own == 0
        own[empty] = shared[: own.size][empty]
        cache[key] = bytearray(own.tobytes())
        return cache[key]

    def _anmp_model_vram(self, address, current_area):
        """VRAM from an SMST's own area, even in another area's ANMP view. A TRAIL model can belong
        to several areas: the current one is preferred, then the first that loads it. Without
        that information the ANMP's area is used.
        """
        areas = sorted((getattr(self, "area_membership", None) or {}).get(address, ()))
        area = current_area if current_area in areas else areas[0] if areas else current_area
        if area is None:
            return None
        vram = self._load_area_vram_bytes(area, merge_common=True)
        return (vram, vram_index_image(vram) if vram else None, area)
