"""Giving a level a model that only another level of the game has: its faces go behind the level's own in the
asset pack, its textures wherever the level's texture memory has room."""

from contextlib import contextmanager
from pathlib import Path

import numpy as np

from formats.archive import repacker
from formats.archive.format_detect import smst_groups
from formats.models import smst_edit
from game.builds import game_build
from game.objects import door_models
from gui.i18n import tr as _tr
from gui.level.scene.constants import FIRST_AREA_CHUNK

PACK = 12


def _entry(panel, page, file=PACK):
    """That file of the page, its asset pack if not told, as the main window stages files; or None."""
    chunk = repacker.parse_idx(panel.idx_path)[page]
    pointers = chunk['sdat_pointers']
    slot = next((n for n, (id_, _offset) in enumerate(pointers) if id_ == game_build.slot(file)), None)
    if slot is None:
        return None
    offset = pointers[slot][1]
    end = pointers[slot + 1][1] if slot + 1 < len(pointers) else chunk['dat_end'] - chunk['dat_start']
    return {
        'kind': 'sdat',
        'area': page,
        'file_idx': slot,
        'address': chunk['dat_start'] + offset,
        'size': end - offset,
        'key': (page, slot),
    }


def _pages(panel, chunk):
    """The pages that run the program level `chunk` runs: a purified area shares the cursed one's objects."""
    own = panel.overlay_for_area(chunk)
    if chunk in panel.new_levels:
        return [chunk]
    known = [chunk, *range(FIRST_AREA_CHUNK, FIRST_AREA_CHUNK + 31)]
    return [
        page
        for page in dict.fromkeys(known)
        if page not in panel.new_levels
        and panel.overlay_for_area(page) == own
        and _entry(panel, page) is not None
    ]


def extended(blob, number, more):
    """The pack `blob` with the groups `more` from `number` on. What an earlier addition was padded with goes."""
    bodies = smst_edit.bodies_of(blob)
    _index, _start, _tris, _quads, extent = smst_groups(blob)[-1]
    if len(bodies[-1]) > extent and not any(bodies[-1][extent:]):
        bodies[-1] = bodies[-1][:extent]
    return smst_edit.rebuild(blob, bodies + [smst_edit.empty_body()] * (number - len(bodies)) + list(more))


class Shelf:
    """The models of game/objects/door_models.py, and which of them the levels of `panel` have."""

    def __init__(self, panel):
        self.panel, self.window = panel, panel.window()
        self._packs, self._vram, self._wares = {}, {}, {}

    def pack(self, page):
        if page not in self._packs:
            entry = _entry(self.panel, page)
            blob = self.window._entry_bytes(entry) if entry else None
            self._packs[page] = (entry, blob, door_models.parsed(blob) if blob else None)
        return self._packs[page]

    def content(self, page):
        """What the names of the models in the page's pack go by."""
        from game import labels

        entry = self.pack(page)[0]
        if not entry:
            return None
        with open(self.panel.dat_path, 'rb') as stream:  # named by what is on the disc, not by what is staged
            stream.seek(entry['address'])
            return labels.content_key(stream.read(entry['size']))

    def pages(self, chunk):
        """The pages of level `chunk` a new model has to go into."""
        pages = [page for page in _pages(self.panel, chunk) if self.pack(page)[1]]
        if not pages:
            raise ValueError(_tr("This level has no list of models that could be extended."))
        return pages

    def room(self, chunk):
        """(the number a new model of level `chunk` gets, the bytes there are for it)."""
        pages = self.pages(chunk)
        number = max(len(smst_edit.bodies_of(self.pack(page)[1])) for page in pages)
        if number > 0xFF:
            raise ValueError(_tr("There is no space for another model in this level."))
        return (
            number,
            min(self._limit(page) - len(extended(self.pack(page)[1], number, ())) for page in pages) - 0x20,
        )

    def _limit(self, page):
        entry, blob, _parsed = self.pack(page)
        return len(blob) + max(self.window._geometry_growth_budget(entry), -len(blob) % 0x800)

    def give(self, one, number, chunk):
        """Put the only group of `one`, drawn as the first page of level `chunk` has its textures, into all its pages."""
        first, *others = self.pages(chunk)
        self._stage(first, number, one)
        for page in others:
            self._add(page, one, number, self.vram(first))

    @contextmanager
    def whole(self):
        """All of what is done to the archives inside, or none of it."""
        window, cd = self.window, Path(self.panel.idx_path).parent
        before = {cd / name: (cd / name).read_bytes() for name in ('TOMBA2.IMG', 'TOMBA2.IDX')}
        edits = dict(window.pending_file_edits)
        try:
            yield
        except BaseException:
            for path, data in before.items():
                if path.read_bytes() != data:
                    path.write_bytes(data)
            window._chunk_vram_cache = {}
            window.pending_file_edits.clear()
            window.pending_file_edits.update(edits)
            raise

    def file(self, page, number):
        """The bytes of that file of the page as the project has it."""
        entry = _entry(self.panel, page, number)
        if entry is None:
            raise ValueError(_tr("Objects cannot be copied to other levels in this version of "
                                 "the game."))
        return self.window._entry_bytes(entry)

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
            self._wares[model.key] = (
                (points, door_models.picture(parsed, model.group, self.vram(model.chunk)))
                if len(points)
                else None
            )
        return self._wares[model.key]

    def source(self, model, chunk, paints=()):
        """The (file, group) that shows `model` in level `chunk`, whichever state it is in; None if it has none. `paints`: the models that share its
        shape."""
        if self.ware(model) is None:
            return None
        others = [ware[1] for ware in (self.ware(other) for other in paints if other is not model) if ware]
        found = None
        for page in _pages(self.panel, chunk):
            groups = set(door_models.find(self.pack(page)[2], self.vram(page), *self.ware(model), others))
            found = groups if found is None else found & groups
        return (PACK, min(found)) if found else None

    def bring(self, model, chunks, paints=()):
        """Put `model` into the levels `chunks` that lack it. The files on disk change and the project has to be
        reloaded: see gui/level/placing/new_level._rewrite. Whether anything was."""
        changed = False
        for chunk in chunks:
            if self.source(model, chunk, paints) is not None:
                continue
            pages = _pages(self.panel, chunk)
            if not pages or self.ware(model) is None:
                raise ValueError(_tr("This level has no list of models that could be extended."))
            number = max(len(smst_edit.bodies_of(self.pack(page)[1])) for page in pages)
            if number > 0xFF:
                raise ValueError(_tr("There is no space for another model in this level."))
            one = door_models.one_group(self.pack(model.chunk)[1], model.group)
            for page in pages:
                self._add(page, one, number, self.vram(model.chunk))
            changed = True
        return changed

    def worn(self, ware, home, chunk):
        """The number the first group of a guest_look.Ware from page `home` has in level `chunk`; None if it isn't there."""
        one = door_models.parsed(smst_edit.rebuild(b"", list(ware.groups)))
        shapes = [door_models.corners(one, n) for n in range(len(ware.groups))]
        models = len(ware.groups) - bool(ware.sheet or ware.skin)  # the last one is never drawn
        found = None
        for page in _pages(self.panel, chunk):
            _entry_, blob, parsed = self.pack(page)
            count, groups = len(smst_edit.bodies_of(blob)), {}
            shape = lambda n: (
                groups[n] if n in groups else groups.setdefault(n, door_models.corners(parsed, n))
            )
            fits = {
                first
                for first in range(count - len(shapes) + 1)
                if all(np.array_equal(shape(first + n), points) for n, points in enumerate(shapes))
                and all(
                    not len(shapes[n])
                    or door_models.same(
                        door_models.picture(parsed, first + n, self.vram(page)),
                        door_models.picture(one, n, self.vram(home)),
                    )
                    for n in range(models)
                )
            }
            found = fits if found is None else found & fits
        return min(found) if found else None

    def wear(self, ware, home, chunk):
        """Put a Ware from page `home` into level `chunk`: the number its first group gets. The files on disk change,
        see `bring`."""
        pages = _pages(self.panel, chunk)
        if not pages:
            raise ValueError(_tr("This level has no list of models that could be extended."))
        number = max(len(smst_edit.bodies_of(self.pack(page)[1])) for page in pages)
        if number + len(ware.groups) > 0xFF:
            raise ValueError(_tr("There is no space for another model in this level."))
        for page in pages:
            self._add(page, smst_edit.rebuild(b"", list(ware.groups)), number, self.vram(home))
        return number

    def _add(self, page, one, number, vram):
        window = self.window
        entry, blob, _parsed = self.pack(page)
        self._fits(page, extended(blob, number, smst_edit.bodies_of(one)))
        textures = window._prepare_geometry_textures(
            entry, one, vram, None, blob
        )  # what is there keeps its own
        window._commit_geometry_textures(textures)
        self._stage(page, number, textures['target'])

    def _fits(self, page, data):
        if len(data) > self._limit(page):
            raise ValueError(_tr("This level does not have enough free memory for another model."))
        return data

    def _stage(self, page, number, one):
        entry, blob, _parsed = self.pack(page)
        data = self._fits(page, extended(blob, number, smst_edit.bodies_of(one)))
        self.window._stage_entry_edit(entry, data, _tr('Added model'))
        self._packs.pop(page), self._vram.pop(page, None)
