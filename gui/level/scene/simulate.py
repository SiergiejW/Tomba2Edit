"""Runs the area's own code and turns what it did into names, poses and pictures."""

import collections
import copy
import json
import os

import numpy as np

from formats.sprites import pickup_art
from game.builds import game_build
from game.objects import placement as placement_module
from game.simulation import actor_assembly, actor_sim, handler_models, walks
from gui.i18n import tr as _tr
from gui.level.scene import addresses
from gui.level.scene.axes import view_point
from gui.level.scene.constants import (
    AUTO_FLOOR,
    CLIP_HZ,
    DISCARDED_NOTE,
    EVENTS_DONE,
    FIREFLY_DEPTH_MATERIAL,
    FIREFLY_LIFT,
    FIREFLY_MATERIALS,
    FLIGHT_GAP,
    FLIGHT_SPOTS,
    LOG_CLASSES,
    PURIFIED_CHUNKS,
    SIM_FRAMES,
    SPAWNER,
    SYMBOLS,
    TIME_STOPPED,
)
from gui.level.scene.instance import Instance
from gui.level.scene.shapes import _at_origin, captured_blend


class SimulateMixin:
    """The simulated actors of a LevelScene."""

    def _simulate(self, idx_path, publish=None):
        """Run every placed actor's own code - see game/simulation/actor_sim.py.
        None if it cannot be run; the scene falls back on reading models
        out of the handlers."""
        number = handler_models.overlay_number(self.overlay_path)
        if number is None:
            # SOP.BIN, the intro: New Game leaves src_CurrentArea at 0.
            number = 0
        elif number < 0:
            return None
        spawner = self._scene_spawner()

        def stage(world, title):
            if publish is None:
                return
            self.world = world
            self._built_model = None
            self._build_instances()
            publish(self, title)

        try:
            return actor_sim.simulate(
                self.exe_path,
                self.overlay_path,
                self.dat_path,
                idx_path,
                self.chunk_index,
                number,
                self.placements,
                actor_assembly.degrees_to_units,
                frames=SIM_FRAMES,
                spawner=spawner,
                purified=self.native_chunk in PURIFIED_CHUNKS,
                time_stopped=self.progress == TIME_STOPPED,
                save=self._save_state(self.progress),
                chests=[p for p in self.pickups if p.chest and self.progress != TIME_STOPPED],
                # Time stops late in the story: its areas run with their events done.
                finished=(
                    actor_sim.progress_bytes(self.overlay_data)
                    if self.progress in (EVENTS_DONE, TIME_STOPPED) and self.overlay_data
                    else ()
                ),
                log=self._log_actors,
                publish=stage if publish else None,
                ground_fireflies=self._firefly_spots,
                fast=getattr(self, 'fast', False),
            )
        except Exception as e:
            if publish is not None:
                raise
            self.notes.append(_tr("the objects' code could not be run: {0}").format(e))
            return None

    def _firefly_ground(self, area_number):
        """Every spot a ground firefly can rise from, as game (x, y, z), a little above the floor
        (FUN_A04__80115978 spawns 0x28 over it).

        Steps on the area's firefly material raise one: Kujara Ranch's 5, one step in eight, and
        Donglin's 8, one in sixteen while running. It only works where Tomba's feet are under the
        surface f_QueryActorTerrainSurface picks, the cell's last floor record (in Kujara the 0x601
        snow after each 0x501 ground). A floor without such a record raises none (Kujara's planes 29
        and 30), nor does one that moves Tomba (AUTO_FLOOR, the ladder of plane 8).
        """
        material = FIREFLY_MATERIALS.get(area_number)
        if material is None:
            return ()
        depth = FIREFLY_DEPTH_MATERIAL.get(area_number)
        out = []
        for entry in self.planes:
            where = dict(zip(entry.records(), entry.trace()))
            for cell in entry.cells():
                if not cell.leaf:
                    continue
                records = range(cell.first, min(cell.first + cell.count, len(entry.path)))
                floors = [r for r in records if entry.path[r].kind & 1]
                for at, r in enumerate(floors):
                    kind = entry.path[r].kind
                    if (kind >> 8) & 0xF != material or kind & AUTO_FLOOR or r not in where:
                        continue
                    if depth is not None and not any(
                        (entry.path[q].kind >> 8) & 0xF == depth for q in floors[at + 1 :]
                    ):
                        continue
                    vx, vy, vz = where[r]
                    # The viewers' axes back to the game's (see SCLDEntry.trace).
                    out.append((vz, -vy - FIREFLY_LIFT, vx))
        return tuple(out)

    @property
    def _firefly_spots(self):
        spots = getattr(self, "_firefly_cache", None)
        if spots is None:
            number = handler_models.overlay_number(self.overlay_path)
            spots = self._firefly_cache = self._firefly_ground(number) if number is not None else ()
        return spots

    def _add_firefly_flight(self, instances, flight, spots):
        """The one ground firefly the game keeps up at a time: its recorded
        flight replayed at one spot after another, picked at random, gone
        FLIGHT_GAP frames between."""
        import random

        origin, frames = flight
        rng = random.Random(self.native_chunk)
        order, last = [], None
        for _ in range(min(FLIGHT_SPOTS, len(spots))):
            pick = rng.randrange(len(spots))
            if pick == last and len(spots) > 1:
                pick = (pick + 1) % len(spots)
            order.append(pick)
            last = pick
        out = []
        for pick in order:
            shift = [spots[pick][k] - origin[k] for k in range(3)]
            for polys in frames:
                out.append(
                    tuple(
                        (tuple((c[0] + shift[0], c[1] + shift[1], c[2] + shift[2]) for c in poly[0]),)
                        + tuple(poly[1:])
                        for poly in polys
                    )
                )
            out.extend([()] * FLIGHT_GAP)
        points = [view_point(spots[pick]) for pick in order]
        cx, cy, cz = np.asarray(points, dtype=np.float64).mean(axis=0)
        index = len(instances)
        label = _tr("the area: ground firefly")
        instances.append(
            Instance(
                index=index,
                role="spawned",
                label=label,
                x=float(cx),
                y=float(cy),
                z=float(cz),
                name=label,
                note=(
                    _tr(
                        "one firefly at a time, as in the game: its {0}-frame flight "
                        "(actor_sim.record_firefly_flight), played from {1} of the {2} possible "
                        "positions, chosen at random."
                    ).format(len(frames), len(order), len(spots))
                ),
            )
        )
        self.captured_billboards[index] = tuple(out)
        blend = captured_blend(frames)
        if blend is not None:
            self.captured_billboard_blends[index] = blend

    def _log_actors(self, message, actors=None):
        """One line of simulate()'s progress on the console: the stage and its new actors by class,
        most frequent first.
        """
        line = f"AREA_{self.chunk_index:02X} ({self.progress}): {message}"
        if actors is not None:
            live = [a for a in actors if not a.discarded]
            counts = collections.Counter(self.handler_name(a.handler) for a in live)
            top = ", ".join(f"{n}x {name}" for name, n in counts.most_common(LOG_CLASSES))
            more = len(counts) - LOG_CLASSES
            line += (
                _tr(' - {0} actor(s)').format(len(live))
                + (f": {top}" if top else "")
                + (_tr(', +{0} more class(es)').format(more) if more > 0 else "")
            )
        print(line, flush=True)

    def _scene_spawner(self):
        """The overlay's scene spawner, or None: by its decomp name, else by
        what its scene controller does (actor_sim.find_scene_spawner)."""
        tag = os.path.basename(self.overlay_path or "")[:3].upper()
        try:
            with open(SYMBOLS) as f:
                names = json.load(f)
        except (OSError, ValueError):
            names = {}
        for name, (where, address) in names.items():
            if where == tag and SPAWNER.match(name):
                # The decomp's is US retail's address.
                found = game_build.current().overlay(tag, address)
                if found:
                    return found
        return actor_sim.find_scene_spawner(self.overlay_data) if self.overlay_data else None

    def handler_name(self, handler):
        """What the decomp calls a handler, or its address: the build's own
        decomp first, where it has one (decomp/symbols_jp-demo.json), else
        US retail's for the same routine."""
        if self._symbols is None:
            self._symbols, self._own_symbols = {}, {}
            own = os.path.join(os.path.dirname(SYMBOLS), f"symbols_{self.build_name}.json")
            for path, into in ((SYMBOLS, self._symbols), (own, self._own_symbols)):
                try:
                    with open(path) as f:
                        for name, (tag, address) in json.load(f).items():
                            if not name.startswith("FUN_"):
                                into.setdefault((tag, address), name)
                except (OSError, ValueError):
                    pass
        tag = (
            "MAIN"
            if handler < actor_sim.OVERLAY_BASE
            else os.path.basename(self.overlay_path or "")[:3].upper()
        )
        name = self._own_symbols.get((tag, handler))
        if name:
            return name
        # US retail's decomp names US retail's addresses.
        us = game_build.current().us(handler, tag)
        return self._symbols.get((tag, us), f"0x{handler:08X}")

    def _sim_art(self, actor):
        """A simulated sprite as art the billboards can draw."""
        if not actor.frames:
            return None
        frames = tuple(pickup_art.Frame(frame=f, ticks=t) for f, t in actor.frames)
        if actor.bank == addresses.RESIDENT_SPRITES:
            # A pickup's reward art includes its palette. Other sprites from the shared bank use
            # their own palette.
            reward = self.reward_art.get(actor.reward)
            if reward is not None and {f.frame for f in reward.frames} & {f.frame for f in frames}:
                return reward
            # The palette its code put over the pieces' own (+0x5C).
            clut = getattr(actor, "sprite_clut", 0) or pickup_art.OWN_PALETTE
        elif actor.bank == addresses.AREA_SPRITES:
            clut = pickup_art.AREA_BANK
        else:
            return None
        return pickup_art.RewardArt(
            reward=-1,
            width=0,
            height=0,
            item=-1,
            sequence=-1,
            clut=clut,
            frames=frames,
            loops=actor.loops,
            name="",
            semi_transparent=actor.sprite_semi,
        )

    def _sign_text(self, slot):
        """A signpost's text on one line (System chunk sign bank, entry picked by its slot), or ''."""
        from game.objects import signs

        try:
            if getattr(self, '_sign_bank', None) is None:
                self._sign_bank = signs.sign_bank(self.dat_path, self.idx_path)
            from pathlib import Path

            found = signs.sign_text(Path(self.exe_path).read_bytes(), self._sign_bank, slot)
        except (OSError, ValueError, AttributeError, TypeError):
            return ''
        if not found:
            return ''
        import re

        text = ' '.join(re.sub(r'\{\$[^}]*\}', ' ', found[1].replace(chr(10), ' / ')).split())
        return '“' + (text if len(text) <= 70 else text[:67] + '…') + '”'

    def _actor_name(self, actor):
        """A handler's name. For a chest or an item created by code, its type and contents."""
        if actor.player:
            return _tr("Tomba (the player)")
        read = self.world.mem.read if self.world is not None else None
        handler = actor.born[0] if actor.born else actor.handler
        if read is not None and handler == addresses.SIGNPOST:
            sign = self._sign_text(read(actor.address + actor_sim.SLOT, 1))
            if sign:
                return _tr('{0} signpost: {1}').format(
                    self.handler_name(handler), sign
                )  # the handler name stays: Events finds the NPC by it
        if read is not None and handler == actor_sim.CHEST_HANDLER:
            kind = read(actor.address + actor_sim.SLOT, 1) & 0x7F
            contents = read(actor.address + actor_sim.CHEST_CONTENTS, 2) & actor_sim.CONTENTS_MASK
            art = self.reward_art.get(contents)
            what = _tr(placement_module.CHEST_KINDS.get(kind, _tr('chest kind {0}').format(kind)))
            return f"{what}: {art.grants if art is not None else _tr('reward {0}').format(contents)}"
        if read is not None and handler == actor_sim.SECONDARY_ITEM_HANDLER:
            reward = read(actor.address + actor_sim.SLOT, 1) & 0x7F
            art = self.reward_art.get(reward)
            return art.grants if art is not None else _tr('item, reward {0}').format(reward)
        if isinstance(actor.family_key, tuple) and actor.family_key[:1] == ("ground-firefly",):
            return _tr("ground firefly (appears at Tomba's feet on this floor)")
        if read is not None and handler == addresses.FOREST_GHOST_ROCK_CRAB:
            variant = actor.born[1] if actor.born is not None else read(actor.address + actor_sim.SLOT, 1)
            return (
                _tr('Forest ghost {0}').format(variant + 1)
                if variant < 3
                else _tr('Rock Crab balance actor {0}').format(variant - 2)
            )
        return self.handler_name(actor.handler)

    @staticmethod
    def _gate_note(actor):
        """Why an actor would not be there in a fresh game, or ""."""
        if actor.gated is not None:
            return _tr(
                "⧖ gated: its scene record's condition {0} (argument {1}) is not true in a fresh "
                "game"
            ).format(actor.gated[0], actor.gated[1])
        if actor.waiting:
            return _tr("⧖ its init waits for progress that a fresh game does not have")
        return ""

    def _part_named(self, sources):
        """A character's name when its file has none: its first named part
        (the SMST viewer names parts one by one)."""
        for source in sources:
            name = self.named((source,))
            if name:
                return name
        return ""

    def _spawn_label(self, label, posed):
        """A spawned row's name: what its model is called, or which file
        it is and how big, after what made it."""
        if not posed.sources:
            return label
        files = collections.Counter(f for f, _g in posed.sources)
        file_id, _n = files.most_common(1)[0]
        named = self.named(tuple(s for s in posed.sources if s[0] == file_id)) or self._part_named(
            posed.sources
        )
        where = (
            _tr('trail {0:#x}').format(file_id - actor_sim.TRAIL_ID)
            if file_id >= actor_sim.TRAIL_ID
            else f"id {file_id}"
        )
        what = named or _tr('{0}, {1} parts').format(where, len(posed.sources))
        return f"{what} ({label})"

    def _posed(self, actors, anchor, position, yaw, name, roll=None):
        """A Posed from a group of simulated actors, or None if they have nothing to draw in this
        scene.
        """
        pieces, owners = [], []
        discarded = [a for a in actors if a.discarded]
        for number, a in enumerate(actors):
            # A zero draw-count is as definitive for a scene-spawned actor as
            # it is for a placement actor. AREA_20's six Rock Crab balance
            # records initialise the shared ghost/crab model but hide it;
            # exposing those parts created six bogus identical "ghosts".
            if a.dead or a.discarded or a.hidden:
                continue
            for p in a.parts:
                if self.group(p.source)[1] is not None:
                    pieces.append(p)
                    owners.append((number, self.handler_name(a.handler), a.position))
        riders = []
        for a in actors:
            if a.parts or a.discarded:
                continue
            art = self._sim_art(a)
            if art is not None and not _at_origin(a.position):
                label = art.label() if art.name or art.reward >= 0 else ""
                riders.append(
                    actor_sim.Rider(label or self.handler_name(a.handler), a.reward, a.position, art, a.quad)
                )
        if not pieces and not riders and not discarded:
            return None
        spawned = len(actors) - 1
        note = (
            _tr("built by running its code: {0} parts").format(len(pieces))
            + (_tr(', {0} spawned actor(s)').format(spawned) if spawned else "")
            + _tr('<br>handler {0}').format(self.handler_name(anchor.handler))
        )
        if discarded:
            note += f"<br>{_tr(DISCARDED_NOTE)}: " + ", ".join(
                sorted({self.handler_name(a.handler) for a in discarded})
            )
        return actor_sim.Posed(
            name,
            note,
            pieces,
            riders,
            position,
            yaw,
            owners,
            roll,
            anchor.turn,
            anchor.position,
            (
                placement_module.still(self.overlay_path, anchor.record, len(pieces))
                if roll is not None
                else ({}, {})
            ),
        )

    @staticmethod
    def _append_pose_loop(instances, head, actor, assembly):
        """Add an actor's exact captured skeletal loop behind its head row."""
        pose_clip = getattr(actor, "pose_clip", ()) if actor is not None else ()
        steps = getattr(actor, "walk", None)
        if assembly is None or len(pose_clip) < (1 if steps else 2):
            return
        animated_sources = tuple(p.source for p in pose_clip[0])
        if tuple(assembly.sources) == animated_sources:
            animated_at = tuple(range(len(assembly.pieces)))
        else:
            # A character can have a static child model (AREA_04's actor 0x80121978 has 18 animated
            # body parts and one attached prop). Owners use actor 0 for the root passed to _posed,
            # so only that actor's pieces are replaced and every attached child keeps its pose.
            animated_at = tuple(n for n, owner in enumerate(assembly.owners) if owner[0] == 0)
            if (
                len(animated_at) != len(animated_sources)
                or tuple(assembly.sources[n] for n in animated_at) != animated_sources
            ):
                return
        if steps and len(assembly.pieces) >= walks.MAX_PIECES:
            return
        frames = [head.index]
        for frame_number, pieces in enumerate(pose_clip):
            full_pieces = list(assembly.pieces)
            for at, piece in zip(animated_at, pieces):
                full_pieces[at] = piece
            posed = actor_sim.Posed(
                assembly.name,
                assembly.note,
                full_pieces,
                assembly.riders,
                assembly.origin,
                assembly.yaw,
                assembly.owners,
                assembly.roll,
                assembly.turn,
                assembly.pivot,
                assembly.still,
            )
            if frame_number == 0:
                head.assembly = posed
                head.sources = posed.sources
                continue
            frame = copy.copy(head)
            frame.index = len(instances)
            frame.assembly = posed
            frame.sources = posed.sources
            frame.label = _tr('{0} (idle frame {1})').format(head.label, frame_number)
            frame.flip = (head.index, frame_number)
            frame.flip_frames = ()
            instances.append(frame)
            frames.append(frame.index)
        if steps:
            head.flip_frames = tuple(frames[number] for number in steps.which)
            head.walk = walks.Walk(steps, pose_clip, animated_at, head.assembly)
            note = _tr("moves as in the game: {0} s of its code, looped").format(
                round(len(steps) / CLIP_HZ)
            )
        else:
            head.flip_frames = tuple(frames)
            note = _tr('{0}-frame exact idle loop from its update routine').format(len(frames))
        head.note = f"{head.note}<br>{note}" if head.note else note
