"""Giving a level a model that only another level of the game has: its faces go behind the level's own in the
asset pack, its textures wherever the level's texture memory has room."""
from pathlib import Path

from formats.archive import repacker
from formats.models import smst_edit
from game import door_models, game_build
from gui.i18n import tr as _tr
from gui.level import level_scene

PACK = 12


def _entry(panel, page):
    """The page's asset pack as the main window stages files, or None."""
    chunk = repacker.parse_idx(panel.idx_path)[page]
    pointers = chunk['sdat_pointers']
    slot = next((n for n, (id_, _offset) in enumerate(pointers) if id_ == game_build.slot(PACK)), None)
    if slot is None:
        return None
    offset = pointers[slot][1]
    end = pointers[slot + 1][1] if slot + 1 < len(pointers) else chunk['dat_end'] - chunk['dat_start']
    return {'kind': 'sdat', 'area': page, 'file_idx': slot, 'address': chunk['dat_start'] + offset,
            'size': end - offset, 'key': (page, slot)}


def _pages(panel, chunk):
    """The pages that run the program level `chunk` runs: a purified area shares the cursed one's objects."""
    own = panel.overlay_for_area(chunk)
    if chunk in panel.new_levels:
        return [chunk]
    known = [chunk, *range(level_scene.FIRST_AREA_CHUNK, level_scene.FIRST_AREA_CHUNK + 31)]
    return [page for page in dict.fromkeys(known) if page not in panel.new_levels
            and panel.overlay_for_area(page) == own and _entry(panel, page) is not None]


class Shelf:
    """The models of game/door_models.py, and which of them the levels of `panel` have."""

    def __init__(self, panel):
        self.panel, self.window = panel, panel.window()
        self._packs, self._vram, self._wares = {}, {}, {}

    def pack(self, page):
        if page not in self._packs:
            entry = _entry(self.panel, page)
            blob = self.window._entry_bytes(entry) if entry else None
            self._packs[page] = (entry, blob, door_models.parsed(blob) if blob else None)
        return self._packs[page]

    def vram(self, page):
        if page not in self._vram:
            from psx import vram_map
            cd = Path(self.panel.idx_path).parent
            shards = vram_map.chunk_shards(cd / 'TOMBA2.IDX', cd / 'TOMBA2.IMG')
            self._vram[page] = vram_map.loaded_vram(shards, self.window._chunk_vram, page)
        return self._vram[page]

    def ware(self, model):
        """(corners, picture) of a catalogue model, or None where this game has none."""
        if model.key not in self._wares:
            _entry_, blob, parsed = self.pack(model.chunk)
            points = door_models.corners(parsed, model.group) if parsed else ()
            self._wares[model.key] = ((points, door_models.picture(parsed, model.group, self.vram(model.chunk)))
                                      if len(points) else None)
        return self._wares[model.key]

    def source(self, model, chunk):
        """The (file, group) that shows `model` in level `chunk`, whichever state it is in; None if it has none."""
        if self.ware(model) is None:
            return None
        found = None
        for page in _pages(self.panel, chunk):
            groups = set(door_models.find(self.pack(page)[2], self.vram(page), *self.ware(model)))
            found = groups if found is None else found & groups
        return (PACK, min(found)) if found else None

    def bring(self, model, chunks):
        """Put `model` into the levels `chunks` that lack it. The files on disk change and the project has to be
        reloaded: see gui/level/new_level._rewrite. Whether anything was."""
        changed = False
        for chunk in chunks:
            if self.source(model, chunk) is not None:
                continue
            pages = _pages(self.panel, chunk)
            if not pages or self.ware(model) is None:
                raise ValueError(_tr("This level has no models of its own to add one to."))
            number = max(len(smst_edit.bodies_of(self.pack(page)[1])) for page in pages)
            if number > 0xFF:
                raise ValueError(_tr("This level has no room for another model."))
            one = door_models.one_group(self.pack(model.chunk)[1], model.group)
            for page in pages:
                self._add(page, one, number, self.vram(model.chunk))
            changed = True
        return changed

    def _add(self, page, one, number, vram):
        window = self.window
        entry, blob, _parsed = self.pack(page)
        bodies = smst_edit.bodies_of(blob)
        data = smst_edit.rebuild(blob, bodies + [smst_edit.empty_body()] * (number - len(bodies)) + smst_edit.bodies_of(one))
        if len(data) - len(blob) > max(window._geometry_growth_budget(entry), -len(blob) % 0x800):
            raise ValueError(_tr("The game has no memory left for another model in this level."))
        textures = window._prepare_geometry_textures(entry, one, vram, None, blob)       # what is there keeps its own
        window._commit_geometry_textures(textures)
        data = smst_edit.rebuild(blob, bodies + [smst_edit.empty_body()] * (number - len(bodies))
                                 + smst_edit.bodies_of(textures['target']))
        window._stage_entry_edit(entry, data, _tr('Added model'))
        self._packs.pop(page), self._vram.pop(page, None)
