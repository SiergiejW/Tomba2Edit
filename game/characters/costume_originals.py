"""The original costumes of the disc, kept so they can be put back."""

from pathlib import Path
import os
import struct

from formats.animation import skeleton_tree
from formats.models import smst_edit
from game.builds import game_build
from game.characters.body_parts import _chunk_file, _trim, _vram_reader, resident
from game.characters.costumes import (
    COSTUMES,
    RETAIL_ROWS,
    SYSTEM_CHUNK,
    Source,
    SwapError,
    TOMBA_ROWS,
    costume_skeletons,
    exe_at,
)
from gui.i18n import tr as _tr

RETAIL_FILES = ("MAIN.EXE", "TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG", "SOP.BIN", "A0F.BIN", "A0L.BIN")


class Originals:
    """The game's own files out of the disc image a project was made from:
    Tomba, the costumes, Tabby and their art as they were before any install.
    Extracted once into a cache folder keyed by the image."""

    def __init__(self, image_path, folder=None):
        import tempfile
        import zlib
        from formats.audio.voices.voice import extract_file

        image = Path(image_path)
        st = image.stat()
        if folder is None:
            key = f"{zlib.crc32(str(image.resolve()).encode()):08x}-{st.st_size}-{int(st.st_mtime)}"
            folder = Path(tempfile.gettempdir()) / "tomba2edit-retail" / key
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        paths = {}
        for name in RETAIL_FILES:
            path = folder / name
            if not path.is_file():
                data = extract_file(str(image), name)
                if data is None:
                    raise SwapError(_tr('{0} has no {1}: not a full game disc.').format(image.name, name))
                part = path.with_name(name + ".part")
                part.write_bytes(data)
                os.replace(part, path)
            paths[name] = path
        self._load(paths, image.name)
        self.image = image

    @classmethod
    def from_paths(cls, paths):
        """From retail files already on disk: {name in RETAIL_FILES: path}."""
        out = cls.__new__(cls)
        out._load({n: Path(p) for n, p in paths.items()}, _tr("these files"))
        out.image = None
        return out

    def _load(self, paths, what):
        self.paths = paths
        self.exe = paths["MAIN.EXE"].read_bytes()
        if game_build.identify_bytes(self.exe) is not game_build.current():
            raise SwapError(_tr("{0} is a different version of the game than the open disc.").format(what))
        for table, rows in RETAIL_ROWS.items():
            got = skeleton_tree.read_table(self.exe, exe_at(table), len(rows))
            if [tuple(r) for r in got] != rows:
                raise SwapError(_tr("{0}: its costumes were already changed.").format(what))
        self.dat = paths["TOMBA2.DAT"].read_bytes()
        self.idx = paths["TOMBA2.IDX"].read_bytes()
        self._vram = {}

    def area_vram(self, chunk):
        """VRAM as the retail game has it with `chunk` loaded."""
        if chunk not in self._vram:
            from psx import vram_map

            idx, img = self.paths["TOMBA2.IDX"], self.paths["TOMBA2.IMG"]
            shards = vram_map.chunk_shards(str(idx), str(img))
            reader = _vram_reader(self.idx, img.read_bytes())
            self._vram[chunk] = bytes(vram_map.loaded_vram(shards, reader, chunk))
        return self._vram[chunk]

    @property
    def resident_vram(self):
        return self.area_vram(SYSTEM_CHUNK)

    def costume_model(self, slot):
        from formats.archive import repacker

        s, e = repacker.parse_idx_bytes(self.idx)[SYSTEM_CHUNK]['trail_ranges'][slot]
        return bytes(self.dat[s:e])

    def costume(self, slot):
        """The original costume: every group and its bone table."""
        c = COSTUMES[slot]
        rows = skeleton_tree.read_table(self.exe, exe_at(c.table), c.bones)
        return Source(
            f"{c.name} (original)",
            self.costume_model(slot),
            [tuple(r) for r in rows],
            None,
            _tr("the original costume, from the source disc"),
            self.resident_vram,
            whole=True,
        )

    def tomba(self):
        return Source(
            _tr("Tomba"),
            self.costume_model(0),
            list(TOMBA_ROWS),
            None,
            _tr("the original Tomba, from the source disc"),
            self.resident_vram,
        )

    def tabby(self):
        from dataclasses import replace

        body = tabby(self.dat, self.idx, self.paths["A0F.BIN"].read_bytes())
        return replace(
            body, chunk=None, vram=self.area_vram(body.chunk), note=body.note + ", from the source disc"
        )

    def skeletons(self):
        return costume_skeletons(self.exe, self.dat, self.idx)

    def resident(self):
        """Resident art and costume models as the retail disc has them."""
        if not hasattr(self, "_resident"):
            p = self.paths
            self._resident = resident(p["TOMBA2.IDX"], p["TOMBA2.IMG"])
            self._resident.models = [self.costume_model(s) for s in range(len(COSTUMES))]
        return self._resident

    def model(self, chunk, file_id):
        from formats.archive import repacker

        return _trim(_chunk_file(self.dat, repacker.parse_idx_bytes(self.idx), chunk, file_id))

    def overlay(self, name):
        return self.paths[name].read_bytes()


def tabby(dat, idx, a0f):
    """Tabby as the last pig boss arena loads her: FUN_A0F__80117fa4 builds
    15 parts from file 21 on the table at 0x8011F230; file 20 is her
    unpetrified model, same rig."""
    from formats.archive import repacker

    chunks = repacker.parse_idx_bytes(idx)
    chunk = 0x13  # A0F's chunk
    model = _trim(_chunk_file(dat, chunks, chunk, 20))
    bones = skeleton_tree.read_table(a0f, game_build.overlay_offset('A0F', 0x8011F230), 15)
    if not skeleton_tree.valid_table(bones) or smst_edit.smst_groups(model)[-1][0] != 14:
        raise SwapError(_tr("Tabby's model or skeleton is not at the original disc's address."))
    return Source(
        _tr("Tabby"),
        model,
        [tuple(b) for b in bones],
        chunk,
        _tr("chunk 0x13 file 20, skeleton A0F 0x8011F230"),
    )


def from_recipe(recipe):
    """A body out of the NPC catalogue."""
    n = len(recipe.bones_data) // 8
    bones = [struct.unpack_from("<4h", recipe.bones_data, i * 8) for i in range(n)]
    return Source(
        recipe.name,
        bytes(recipe.model_data),
        bones,
        recipe.chunk_index,
        _tr('AREA_{0:02X} handler 0x{1:08X}').format(recipe.chunk_index, recipe.handler),
    )
