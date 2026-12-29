"""Finds the model an object is drawn with."""

import os

from formats.archive import format_detect
from formats.models.smst_parser import parse_smst
from game import labels
from game.objects import placement as placement_module
from game.simulation import actor_models, actor_sim
from gui.i18n import tr as _tr
from gui.level.scene import addresses
from gui.level.scene.axes import view_offset
from gui.level.scene.code_models import _code_models
from gui.level.scene.constants import MIN_CHARACTER_PARTS, SKELETON_SLACK


class ModelsMixin:
    """The models of a LevelScene."""

    def built_actor(self, handler):
        """([(file, group), ...], offsets) for a class the code builds
        whole, or None.

        Every part, every offset and the file come from the call that creates it - see
        game/simulation/actor_models.py - so this has priority over a skeleton chosen by fit.
        """
        build = self.actor_builds.get(handler)
        if build is None:
            return None
        model = self.model(build.file_id)
        groups = (model or {}).get("groups") or ()
        rest = actor_models.rest_offsets(build.bones)
        parts, offsets = [], []
        for index in range(min(build.parts, len(groups))):
            if groups[index].empty:
                continue
            parts.append((build.file_id, index))
            offsets.append(view_offset(rest[index]))
        if not parts:
            return None
        return tuple(parts), tuple(offsets)

    def character(self, file_id):
        """([(file, group), ...], offsets) for one whole character standing on its skeleton, or None
        if that file is not one.

        A handler attaches only ONE part of an enemy; the rest come with its animation. So every
        group of the file is moved to its bone's joint, in the same rest pose as the ANMP viewer.
        The offsets are in the model's own space.

        The area's asset pack is never a character: its groups are separate props.
        """
        if file_id in self._characters:
            return self._characters[file_id]
        self._characters[file_id] = None
        if file_id == addresses.ASSET_PACK_ID or not self.exe_path:
            return None
        model = self.model(file_id)
        groups = (model or {}).get("groups") or ()
        drawn = [g for g in groups if not g.empty]
        if len(drawn) < MIN_CHARACTER_PARTS:
            return None
        try:
            from formats.animation import game_rest

            sources = game_rest.load_sources(self.exe_path, self.overlay_path)
            counts = list(range(max(3, len(groups) - SKELETON_SLACK), len(groups) + 1))
            best = game_rest.best_for(sources, model, counts)
            if best is None:
                return None
            _label, _offset, bones, _limbs, _grade, _tried = best
            pivots = game_rest.joints(bones)
        except Exception as e:
            self.notes.append(_tr("id {0} could not be assembled: {1}").format(file_id, e))
            return None
        parts, offsets = [], []
        for index in range(min(len(pivots), len(groups))):
            if groups[index].empty:
                continue
            parts.append((file_id, index))
            offsets.append(tuple(float(v) for v in pivots[index]))
        if len(parts) < MIN_CHARACTER_PARTS:
            return None
        self._characters[file_id] = (tuple(parts), tuple(offsets))
        return self._characters[file_id]

    def _bind(self, overlay_path, exe_path):
        """Work out what each object is drawn with: the handler's own code,
        and over it a correction made by eye. Nothing comes from a
        savestate - what a level holds is read off the disc."""
        name = os.path.basename(overlay_path)
        self.binding_source = {}
        corrected = {
            key: (model,)
            for key, model in placement_module.load_bindings(name, section=placement_module.CORRECTED).items()
        }
        self.code_bindings = self._code_bindings(overlay_path, exe_path)
        for label, found in (("code", self.code_bindings), ("corrected", corrected)):
            for key, models in found.items():
                self.bindings[key] = models
                self.binding_source[key] = label

    def _code_bindings(self, overlay_path, exe_path):
        """Models found in the handlers' code - see game/simulation/handler_models.py. If MAIN.EXE
        is missing, only the other sources are used.
        """
        if not exe_path or not os.path.exists(exe_path):
            self.notes.append(
                _tr(
                    "there is no MAIN.EXE for this disc, so only models from manual corrections "
                    "are known"
                )
            )
            return {}
        try:
            self.code = _code_models(exe_path, overlay_path)
        except Exception as e:
            self.notes.append(_tr("the handlers' code could not be read: {0}").format(e))
            return {}
        images = (self.code.exe, self.code.overlay)
        for handler in {r.handler for r in self.placements}:
            built = actor_models.builds_for(images, handler, self.code.file_table)
            if built:
                self.actor_builds[handler] = built[0]
        out, cache = {}, {}
        for record in self.placements:
            found = self.code.choices(record, cache)
            if found:
                out[record.key()] = tuple(found)
        return out

    def choices_for(self, instance):
        """Every model that this object's class can attach according to the code, or []. Offered
        first when a class has more than one.
        """
        if self.code is None or instance.placement is None:
            return []
        try:
            return self.code.choices(instance.placement)
        except Exception:
            return []

    def model(self, file_id):
        """The parsed SMST with that SDAT id, or None. Cached: an area
        holds a dozen and a scene usually needs three."""
        if file_id in self.models:
            return self.models[file_id]
        if file_id >= actor_sim.TRAIL_ID:
            return self._trail_model(file_id)
        start, entry = self.dat_start, self.by_id.get(file_id)
        if entry is None:
            # Not one of this area's own. The resident chunk is loaded
            # whatever area you are in and holds what every area shares -
            # the chests among it - so look there before giving up.
            start, entry = self.resident.get(file_id, (start, None))
        self.models[file_id] = None
        if entry and entry[1] > 0:
            offset, size = entry
            try:
                with open(self.dat_path, "rb") as f:
                    f.seek(start + offset)
                    raw = f.read(size)
                self.content[file_id] = labels.content_key(raw)
                self.models[file_id] = parse_smst(raw, address=start + offset)
            except Exception as e:
                self.notes.append(_tr("id {0} could not be read as an SMST: {1}").format(file_id, e))
        return self.models[file_id]

    def _trail_model(self, file_id):
        """An SMST that an area loads from its IDX trail at runtime (a room's NPCs), with the id
        actor_sim.TRAIL_ID + its resource index.
        """
        self.models[file_id] = None
        trail = self.world.trail if self.world is not None else ()
        index = file_id - actor_sim.TRAIL_ID
        if index + 1 < len(trail) and trail[index + 1] > trail[index]:
            try:
                with open(self.dat_path, "rb") as f:
                    f.seek(trail[index])
                    raw = f.read(trail[index + 1] - trail[index])
                self.content[file_id] = labels.content_key(raw)
                self.models[file_id] = parse_smst(raw, address=trail[index])
            except Exception as e:
                self.notes.append(_tr("trail resource {0:#x} could not be read as an SMST: {1}").format(index, e))
        return self.models[file_id]

    def group(self, source):
        """(model, group) for a (file id, group index), or (None, None)."""
        if not source:
            return None, None
        model = self.model(source[0])
        groups = (model or {}).get("groups") or ()
        if not 0 <= source[1] < len(groups):
            return None, None
        return model, groups[source[1]]

    def smst_files(self):
        """Every file of this area's chunk that is a valid SMST.

        Includes models that no code uses, such as the magic flower's in the JP demo, so that they
        can be picked by hand.
        """
        kept = getattr(self, "_smst_files", None)
        if kept is not None:
            return kept
        kept = []
        for file_id, (offset, size) in sorted(self.by_id.items()):
            if size <= 0:
                continue
            if self.models.get(file_id) is not None:
                kept.append(file_id)
                continue
            try:
                best = format_detect.identify_at(self.dat_path, self.dat_start + offset, size)
            except Exception:
                continue
            if best and best[0].kind == "SMST":
                kept.append(file_id)
        self._smst_files = kept
        return kept

    def model_choices(self):
        """[(label, (file id, group)), ...] every part this area could draw an object with - the
        asset pack with the level's props first, then its other models.
        """
        out = [(_tr("(no model - marker only)"), None)]
        ids = [addresses.ASSET_PACK_ID] + [i for i in self.smst_files() if i != addresses.ASSET_PACK_ID]
        for file_id in ids:
            model = self.model(file_id)
            for group in (model or {}).get("groups") or ():
                if group.empty:
                    continue
                named = placement_module.model_name(self.model_names, self.content.get(file_id), group.index)
                out.append(
                    (
                        _tr('id {0} group {1}  ({2}t {3}q)').format(
                            file_id, group.index, group.tris, group.quads
                        )
                        + (f"  - {named}" if named else ""),
                        (file_id, group.index),
                    )
                )
        return out
