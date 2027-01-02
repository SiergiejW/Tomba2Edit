"""From the results of running the area's code to the instances the view draws."""

import collections
import math
import os

import numpy as np

from formats.sprites import object_sprites
from game.characters import new_npc
from game.objects import machines, placement as placement_module, props, stopped_time, warp_doors
from game.simulation import actor_assembly, actor_sim, environment_meshes
from gui.i18n import tr as _tr
from gui.level.scene import addresses
from gui.level.scene.axes import door_offset, view_point, view_position
from gui.level.scene.constants import (
    CHARACTER_APART,
    CHARACTER_PARTS,
    CHEST_CONTENTS_LIFT,
    CHILD_REACH,
    CLIP_HZ,
    DISCARDED_NOTE,
    DRAWN_ID,
    ENVIRONMENT_ID,
    EVENT_NOTE,
    EVENT_REACH,
    INTERIOR_FLAG,
    PICKUP_MATCH,
    PURIFIED_CHUNKS,
    TIME_STOPPED,
)
from gui.level.scene.instance import (
    Instance,
    SceneLine,
    _place,
    game_state,
    interior_name,
    machine_name,
    pickup_key,
)
from gui.level.scene.shapes import (
    _at_origin,
    camera_facing_frames,
    captured_blend,
    drawn_model,
    family_groups,
    spatial_parts,
    world_placed,
)


class BuildObjectsMixin:
    """Builds the instances of a LevelScene."""

    def _build_instances(self):
        self._built_model = None
        self.drawn_polys = {}
        self.captured_billboards = {}
        self.captured_billboard_blends = {}
        instances = []
        self.lines, drew = [], set()
        drawn = {}  # (owner, scene) -> textured polygons
        stepped = {}  # (owner, scene) -> {CLUT word: UV steps}
        clipped = {}  # (owner, scene) -> {family with a clip}
        clips = self.world.clips if self.world is not None else {}
        # An effect with its own clip, such as a Seed of Strength, gets its own row: (owner, scene,
        # address) -> (frames, handler name).
        actor_clips = getattr(self.world, "actor_clips", {}) if self.world is not None else {}
        solo = {}
        moving_lines = []  # (owner, scene, frames of lines, name)

        def take(actors, owner, scene):
            """The lines and polygons these actors drew, under `owner`'s row."""
            for actor in actors:
                suppressed = actor.dead or actor.discarded
                # Allocation ancestry is not ownership. A captured Capper
                # retires after creating its independent pipe-steam actor.
                # The child's own lifecycle determines whether it is drawn.
                if suppressed:
                    continue
                if id(actor) in drew or not (actor.lines or actor.polys or getattr(actor, "line_clip", None)):
                    continue
                drew.add(id(actor))
                family = self.world.family(actor) if actor.polys and clips else None
                own = actor_clips.get(actor.address) if scene is None and actor.polys else None
                if own is not None:
                    key = (owner, scene, actor.address)
                    solo[key] = (own, self._actor_name(actor))
                    drawn[key] = []
                elif family in clips and scene is None:
                    # Drawn frame by frame from its clip instead.
                    clipped.setdefault((owner, scene, None), set()).add(family)
                    drawn.setdefault((owner, scene, None), [])
                elif actor.polys:
                    drawn.setdefault((owner, scene, None), []).extend(actor.polys)
                    stepped.setdefault((owner, scene, None), {}).update(actor.uv_frames or {})
                line_clip = getattr(actor, "line_clip", None)
                if line_clip:
                    # Drawn frame by frame from its clip, in a separate row.
                    moving_lines.append((owner, scene, line_clip, self._actor_name(actor)))
                if line_clip is not None:
                    continue  # its lines are in a clip (its spawner's)
                for a, b, color_a, color_b, blended in actor.lines:
                    self.lines.append(
                        SceneLine(owner, scene, view_point(a), view_point(b), color_a, color_b, blended)
                    )

        for number, (where, _room) in enumerate(self.rooms):
            instances.append(
                Instance(
                    index=len(instances), role="room", label=_tr('Area ({0})').format(where), room=number
                )
            )

        # Before Tomba's tree takes them: the trolley spawned the seeds.
        clips = self._add_trolley_seeds(instances, drew, clips)
        room_box = self.room_bounds()
        used = set()
        numbers, made_by = {}, {}  # machines made in the editor: how many of a kind; {spawned actor: its row}
        by_record, loose = self._loose_actors()
        assembled = self._add_placements(instances, take, used, by_record, loose, numbers, made_by, room_box)
        self._add_pickups(instances, used, room_box)
        self._add_spawned(instances, used, assembled)
        self._add_loose(instances, take, used, loose, made_by)
        self._add_interiors(instances, take, used)
        self._add_events(instances, take, used)
        self._add_drawn(instances, drawn, stepped, clipped, clips, solo, take)
        self._add_moving_lines(instances, moving_lines)
        self._add_fireflies(instances, used, room_box)
        self.instances = instances
        self._find_spawners(instances)
        self._add_ways_out(instances, numbers)
        self._area_parts(instances)
        self._room_floors(instances)

    def _loose_actors(self):
        """The actors by the record that placed them, and those no record placed."""
        world = self.world
        by_record = {}
        loose = []  # [(label, [actors])] standing on their own
        if world is not None:
            for actor in world.actors:
                if actor.record is not None:
                    by_record[id(actor.record)] = actor
            for actor in world.actors:
                # The shared workers' spawns are Tomba and the persistent
                # pickups, which the scene already draws from their tables.
                # A chest carrying its table record is drawn by its pickup row.
                # What a discarded actor let go stands on its own: a purified
                # ranch's ice cube is gone, the item it held is not.
                parent = world.by_address.get(actor.spawner) if actor.spawner is not None else None
                if (
                    not (actor.dead or actor.discarded)
                    and actor.record is None
                    and (actor.spawner is None or (parent is not None and parent.discarded))
                    and actor.pickup is None
                    and actor.worker not in actor_sim.SHARED_WORKERS
                ):
                    # A child made from other files and separate from its parent is its own
                    # character (SOP: the intro Tomba's script starts 0x8010B2D4), and not a
                    # creature inside a block.
                    tree = actor_sim.subtree(world, actor)
                    own = {p.source[0] for p in actor.parts}

                    def near_head(a):
                        if a is actor or a.position is None or actor.position is None:
                            return True
                        return not (
                            len(a.parts) >= CHARACTER_PARTS
                            and not own & {p.source[0] for p in a.parts}
                            and np.linalg.norm(a.position - actor.position) > CHARACTER_APART
                        )

                    near = [a for a in tree if near_head(a)]
                    loose.append((_tr('scene: {0}').format(self._actor_name(actor)), near))
                    loose.extend(
                        (
                            _tr('scene: {0}').format(self._actor_name(a)),
                            [x for x in actor_sim.subtree(world, a) if x not in near],
                        )
                        for a in tree
                        if a not in near and self.world.by_address.get(a.spawner) in near
                    )
        return by_record, loose

    def _add_placements(self, instances, take, used, by_record, loose, numbers, made_by, room_box):
        """Objects from the overlay's placement table. Returns those whose parts were put together."""
        world = self.world
        assembled = []
        for record in self.placements:
            states = self.sprite_classes.get(record.handler) or ()
            actor = by_record.get(id(record))
            # A class drawn as a sprite has no model, so any model found by handler_models is wrong
            # and is dropped. The sprite started by its own code has priority over the class's first
            # state, because the code uses the slot and the tables only use the handler.
            class_art = object_sprites.first_state(states)
            # The class's states belong to all its slots: once this one's
            # code has run, only what it started is its sprite.
            # So does one whose code chose a sprite bank but has not started
            # a sequence yet - 15.6's fish, waiting to jump.
            guess_class = (
                actor is None
                or not actor.ran
                or actor.waiting
                or (not actor.parts and actor.sprite_bank is not None)
            )
            art = (self._sim_art(actor) if actor is not None else None) or (
                object_sprites.as_art(class_art) if class_art and guess_class else None
            )
            sources, offsets = (), ()
            assembly = None
            kept_sprite = None
            nonvisual = (record.handler, record.slot) in actor_sim.NONVISUAL_PLACEMENTS
            hidden = actor is not None and (actor.hidden or actor.discarded or nonvisual)
            # Its code did not get as far as its model here, but would not draw it either.
            if actor is not None and actor.waiting and not actor.parts and self.code is not None:
                hidden = hidden or self.code.draws_nothing(record.handler)
            # FUN_80072a78 never placed it: purified (condition 1) or time stopped (2).
            skipped = world is not None and not world.spawns(record)
            hidden = hidden or skipped
            if skipped:
                art = None
            prop = props.read(self.overlay_data, record.handler, record.slot)
            door = warp_doors.read(self.overlay_data, record.handler, record.slot)
            tunnel = warp_doors.tunnel(self.overlay_data, record.handler, record.slot)
            shown = prop or door or tunnel
            machine = machines.read(self.overlay_data, record.handler)
            if machine is not None:
                machine = machine, machines.choice(self.overlay_data, record.handler)
                numbers[machine[0].key] = numbers.get(machine[0].key, 0) + 1
                if actor is not None:
                    made_by.update(
                        (a.address, len(instances)) for a in actor_sim.subtree(world, actor) if a is not actor
                    )
            if shown is not None:  # with the angles from its row, so that they can be edited
                actor, art = None, None
            # The sprite tables go by handler, and one handler can give a
            # slot a model instead (f_UpdateDonglinInteriorQuestObjectActor,
            # slot 10) - what the code attached decides.
            if actor is not None and (not art or actor.parts) and not hidden:
                tree = actor_sim.subtree(world, actor)
                near = [
                    a
                    for a in tree
                    if a is actor or np.linalg.norm(a.position - actor.position) <= CHILD_REACH
                ]
                loose.extend(
                    (_tr('{0}.{1} spawned: {2}').format(record.kind, record.slot, self._actor_name(a)), [a])
                    for a in tree
                    if a not in near
                )
                assembly = self._posed(
                    near,
                    actor,
                    np.array(record.position, dtype=np.float64),
                    actor_assembly.degrees_to_units(record.angle),
                    self.handler_name(record.handler),
                    actor_assembly.degrees_to_units(record.angle2),
                )
                if assembly is not None and not assembly.sources:
                    assembly = None
                if assembly is not None and art:
                    kept_sprite, art = art, None
            elif actor is not None and not hidden:
                # A sprite's own spawns - 52.0's two clouds - stand apart.
                loose.extend(
                    (_tr('{0}.{1} spawned: {2}').format(record.kind, record.slot, self._actor_name(a)), [a])
                    for a in actor_sim.subtree(world, actor)
                    if a is not actor
                )
            if assembly is None and not art and not hidden and prop is None:
                assembly = actor_assembly.assemble(self.overlay_data, record)
                if assembly is not None and not self._loads(assembly.sources):
                    assembly = None
            # Its own code ran, allocated a part and left it without a
            # model: it draws nothing, and whatever the handler's
            # immediates name is the model it loads and then clears.
            # So is a guess of anything else, once its code has run to a
            # standstill: a blank part draws nothing whatever was named
            # (A05 68.3's door and boulder were two such immediates).
            guessed = self.bindings.get(record.key()) or ()
            invisible = (
                actor is not None
                and not actor.parts
                and actor.blank
                and not actor.frames
                and guessed
                and self.binding_source.get(record.key()) == "code"
                and (
                    {tuple(g) for g in guessed} <= set(actor.loaded)
                    or (actor.ran and not actor.dead and not actor.waiting)
                )
            )
            # It ran, attached no model and set its own draw routine (+0x18), so it draws itself
            # (steam, sparks). A model found from constants in its handler is not used.
            if (
                actor is not None
                and not actor.parts
                and not actor.frames
                and not actor.dead
                and guessed
                and self.binding_source.get(record.key()) == "code"
                and world._code(world.mem.read(actor.address + actor_sim.DRAW, 4))
            ):
                invisible = True
            # Its code sets its draw count (+0x08) to 0, for example for a door frame only drawn
            # from inside, or a warp, so no part is drawn.
            if hidden:
                invisible = True
            # Destroyed by its own code: it is not there, whatever its handler names.
            gone = actor is not None and actor.dead and assembly is None and not art and not hidden
            invisible = invisible or gone
            gate = self._gate_note(actor) if actor is not None and not actor.parts else ""
            if assembly is not None:
                sources = assembly.sources
            elif invisible:
                sources = ()
            elif shown is not None:
                sources = ((shown.file, shown.group),)
                if door is not None:
                    offsets = (door_offset(door),)
            elif not art:
                built = self.built_actor(record.handler)
                if built is not None:
                    sources, offsets = built
                else:
                    sources = self.bindings.get(record.key()) or ()
                    if len(set(f for f, _g in sources)) == 1:
                        whole = self.character(sources[0][0])
                        if whole is not None:
                            sources, offsets = whole
            used.update(sources)
            x, y, z = view_position(record)
            _model, group = self.group(sources[0] if sources else None)
            note = assembly.note if assembly is not None else ""
            if hidden:
                if skipped:
                    note = (
                        _tr("not placed: this part of the level is closed while time is stopped")
                        if world.time_stopped
                        and not stopped_time.record_used(world.area_number, record.table)
                        else _tr("not placed while time is stopped (scene record condition 2)")
                        if record.condition == actor_sim.ARG_TIME_RUNNING
                        else _tr("not placed once the area is purified (scene record condition 1)")
                    )
                elif nonvisual:
                    note = _tr(
                        "interior-transition/warp trigger: its temporary "
                        "initializer model is not level geometry"
                    )
                else:
                    note = (
                        _tr(DISCARDED_NOTE)
                        if actor.discarded
                        else _tr("its code sets its draw count (+0x08) to 0, so it is not drawn")
                    )
            elif gone:
                note = _tr(DISCARDED_NOTE)
            if gate:
                note = f"{note}<br>{gate}" if note else gate
            called = self.file_named(sources)
            instances.append(
                Instance(
                    index=len(instances),
                    role="object",
                    label=(
                        machine_name(machine[0], numbers[machine[0].key])
                        if machine is not None
                        else f"{'⧖ ' if gate else ''}{record.kind}.{record.slot}"
                        + (f" {called}" if called else "")
                    ),
                    sources=tuple(sources),
                    offsets=offsets,
                    x=x,
                    y=y,
                    z=z,
                    name=(assembly.name if assembly is not None else self.named(sources)),
                    angle=(
                        prop.turns[1]
                        if prop is not None
                        else shown.turn if shown is not None else float(record.angle)
                    ),
                    placement=record,
                    prop=prop,
                    door=door,
                    tunnel=tunnel,
                    machine=machine,
                    art=art,
                    assembly=assembly,
                    note=note,
                    gone=gone,
                    authored=bool(
                        assembly is None
                        and group is not None
                        and shown is None
                        and world_placed(group, room_box)
                    ),
                )
            )
            head = instances[-1]
            self._append_pose_loop(instances, head, actor, assembly)
            if assembly is not None:
                assembled.append(head)
            if actor is not None:
                take(actor_sim.subtree(world, actor), head.index, None)
            if kept_sprite:
                # Its class's sprite state still shows, beside the model.
                instances.append(
                    Instance(
                        index=len(instances),
                        role="spawned",
                        label=_tr('{0}.{1} sprite').format(record.kind, record.slot),
                        art=kept_sprite,
                        x=x,
                        y=y,
                        z=z,
                        object_sprite=True,
                        note=_tr("the sprite state of {0}.{1}'s class").format(record.kind, record.slot),
                    )
                )
        return assembled

    def _add_pickups(self, instances, used, room_box):
        """Pickups and chests, with what a chest holds shown above it."""
        world = self.world
        chests = {
            id(a.pickup): a for a in (world.actors if world is not None else ()) if a.pickup is not None
        }
        # f_SpawnPersistentPickupPlacementTable places nothing while time is stopped.
        for record in (() if self.progress == TIME_STOPPED else self.pickups):
            sources = self.bindings.get(pickup_key(record)) or ()
            x, y, z = view_position(record)
            art = self.reward_art.get(record.contents if record.chest else record.art_reward)
            offsets = ()
            heading = 0.0
            scene = None
            assembly = None
            actor = None
            if record.chest:
                # Every chest gets its yaw from the collision plane, also when the simulation posed
                # its body.
                heading = self.chest_heading(record)
                if record.type & INTERIOR_FLAG:
                    scene = record.persist + 1
                # f_HandlePersistentChestActor, run: body and lid where its
                # behaviour byte stood them - on the ground, turned to the
                # plane, or turned by the record.
                actor = chests.get(id(record))
                if actor is not None and actor.parts and not sources:
                    # Its parts already stand where its code put them and turned
                    # the way it turned them (+0x56): the pose is anchored
                    # there, so the row's own angle adds nothing until edited.
                    # Anchored at the record with yaw 0 it was turned twice -
                    # about a point it may have slid 3000 units away from.
                    yaw = actor_sim.s16(self.world.mem.read(actor.address + actor_sim.TURN + 2, 2))
                    turned = round((yaw * 360.0 / 4096.0) % 360.0)
                    anchor = (
                        actor.position
                        if actor.position is not None
                        else np.array(record.position, dtype=np.float64)
                    )
                    # The turn its parts were read with. It is not always the actor's turn (AREA_0A
                    # #46's parts have none while +0x56 is 38). The pose adds the difference.
                    m = actor.parts[0].matrix
                    baked = round(math.degrees(math.atan2(m[0][2], m[0][0])) % 360.0)
                    assembly = self._posed(
                        [actor], actor, anchor, actor_assembly.degrees_to_units(baked), record.name(art)
                    )
                    if assembly is not None and not assembly.sources:
                        assembly = None
                    if assembly is not None:
                        heading = float(turned)
                        x, y, z = view_point(np.asarray(anchor, dtype=np.float64))
                if assembly is not None:
                    sources = assembly.sources
                else:
                    if not sources:
                        sources = self.chest_models.get(
                            record.reward & placement_module.PICKUP_REWARD_MASK, ()
                        )
                        offsets = self.chest_offsets
            used.update(sources)
            _model, group = self.group(sources[0] if sources else None)
            instances.append(
                Instance(
                    index=len(instances),
                    role="pickup",
                    label=record.name(art),
                    art=art,
                    sources=tuple(sources),
                    offsets=offsets,
                    name=self.named(sources),
                    x=x,
                    y=y,
                    z=z,
                    pickup=record,
                    assembly=assembly,
                    angle=float(heading),
                    scene=scene,
                    note=assembly.note if assembly is not None else "",
                    authored=bool(assembly is None and group is not None and world_placed(group, room_box)),
                )
            )
            chest = instances[-1].index
            if record.chest and art is not None:
                # What it holds, over its lid - seen once it is opened.
                # f_UpdatePersistentChestOpeningAndSpawnDrop hands the drop the
                # chest's item id as its object flags; with any set,
                # f_HandleOverworldItemPickup builds a model (the Grapple) out
                # of the reward's palette word (file) and sequence (group),
                # else a sprite (Potato X3).
                flags = (
                    self.world.mem.read(actor.address + actor_sim.ITEM_ID, 1) & 0x7F
                    if actor is not None and self.world is not None
                    else 0
                )
                drop = (art.clut & 0x7FFF, art.sequence)
                model = bool(flags) and self.group(drop)[1] is not None
                ground = (
                    actor.position
                    if actor is not None and actor.position is not None
                    else np.array(record.position, dtype=np.float64)
                )
                cx, cy, cz = view_point(np.array([ground[0], ground[1] - CHEST_CONTENTS_LIFT, ground[2]]))
                if model:
                    instances.append(
                        Instance(
                            index=len(instances),
                            role="spawned",
                            label=_tr('{0}: contents').format(record.name(art)),
                            sources=(drop,),
                            pickup_parent=chest,
                            name=self.named((drop,)),
                            x=cx,
                            y=cy,
                            z=cz,
                            scene=scene,
                            note=_tr(
                                "reward {0}, the contents of the chest: a model with the file "
                                "and group from its reward entry"
                            ).format(record.contents),
                        )
                    )
                elif art.frames:
                    instances.append(
                        Instance(
                            index=len(instances),
                            role="spawned",
                            label=_tr('{0}: contents').format(record.name(art)),
                            art=art,
                            pickup_parent=chest,
                            x=cx,
                            y=cy,
                            z=cz,
                            scene=scene,
                            note=_tr("reward {0}, the contents of the chest").format(record.contents),
                        )
                    )

    def _add_spawned(self, instances, used, assembled):
        """What the assembled objects spawn: pickups that ride them and props around them."""
        for parent in assembled:
            spawner = _tr('spawned by {0} ({1})').format(parent.label, parent.assembly.name)
            state = game_state(parent)
            for number, sprite in enumerate(parent.assembly.sprites(state)):
                x, y, z = view_point(sprite.position)
                quad = getattr(sprite, "quad", None)
                instances.append(
                    Instance(
                        index=len(instances),
                        role="spawned",
                        label=sprite.label,
                        art=(getattr(sprite, "art", None) or self.reward_art.get(sprite.reward)),
                        x=x,
                        y=y,
                        z=z,
                        quad=tuple(view_point(c) for c in quad) if quad is not None else None,
                        follow=(parent.index, number),
                        note=spawner,
                    )
                )
            for prop in parent.assembly.props():
                if not self._loads(prop.sources):
                    continue
                used.update(prop.sources)
                x, y, z = view_point(prop.pieces[0][1])
                instances.append(
                    Instance(
                        index=len(instances),
                        role="spawned",
                        label=prop.label,
                        sources=prop.sources,
                        x=x,
                        y=y,
                        z=z,
                        assembly=prop,
                        name=prop.name,
                        note=spawner,
                    )
                )

    def _add_loose(self, instances, take, used, loose, made_by):
        """Actors that stand on their own."""
        # Actors made by the scene's workers, and children that moved away from their spawner: each
        # gets a row at its position. An actor at the position of a pickup record is that pickup (a
        # chest already drawn from its table), and one at the origin was never placed (Tomba before
        # he is positioned). An NPC made in the editor is always kept.
        taken = [view_position(p) for p in self.pickups]
        custom = {
            handler
            for handler in {actors[0].handler for _label, actors in loose}
            if new_npc.is_generated(self.overlay_data, handler)
        }
        for label, actors in loose:
            head = actors[0]
            if _at_origin(head.position):
                continue
            hx, hy, hz = view_point(head.position)
            if head.handler not in custom and any(
                abs(hx - px) < PICKUP_MATCH
                and abs(hz - pz) < PICKUP_MATCH
                and abs(hy - py) < PICKUP_MATCH * 4
                for px, py, pz in taken
            ):
                continue
            posed = self._posed(actors, head, head.position, 0, label)
            if posed is None:
                continue
            label = self._spawn_label(label, posed)
            if self._gate_note(head):
                label = f"⧖ {label}"
            x, y, z = view_point(head.position)
            index = len(instances)
            instances.append(
                Instance(
                    index=index,
                    role="spawned",
                    label=label,
                    sources=posed.sources,
                    x=x,
                    y=y,
                    z=z,
                    assembly=posed if posed.sources else None,
                    name=label,
                    note=posed.note,
                )
            )
            maker = made_by.get(head.address)
            if maker is not None:
                instances[index].rides = maker, (x, y, z), _place(instances[maker])
            self._append_pose_loop(instances, instances[index], head, posed)
            used.update(posed.sources)
            take(actors, index, None)
            if not posed.sources:
                for rider in posed.riders:
                    rx, ry, rz = view_point(rider.position)
                    instances[-1].art = rider.art
                    instances[-1].x, instances[-1].y, instances[-1].z = rx, ry, rz
                    if rider.quad is not None:
                        instances[-1].quad = tuple(view_point(c) for c in rider.quad)
                    break
                continue
            for number, rider in enumerate(posed.riders):
                rx, ry, rz = view_point(rider.position)
                instances.append(
                    Instance(
                        index=len(instances),
                        role="spawned",
                        label=rider.label,
                        art=rider.art,
                        x=rx,
                        y=ry,
                        z=rz,
                        follow=(index, number),
                        quad=(tuple(view_point(c) for c in rider.quad) if rider.quad is not None else None),
                        note=_tr('carried by {0}').format(label),
                    )
                )

    def _add_interiors(self, instances, take, used):
        """Objects inside the rooms."""
        world = self.world
        # The rooms: every scene the area's spawner has a table for, run
        # as the game runs it when Tomba walks in (game/simulation/actor_sim.py).
        self.room_tables = dict(getattr(world, "room_tables", {}) or {})
        self.room_entry = dict(getattr(world, "room_entry", {}) or {})
        self.room_entry_flags = dict(getattr(world, "room_entry_flags", {}) or {})
        for scene, actors in sorted((world.rooms if world is not None else {}).items()):
            within = {a.address for a in actors}
            for root in actors:
                if root.spawner in within or _at_origin(root.position):
                    continue
                tree = actor_sim.subtree(world, root, actors)
                gate = self._gate_note(root)
                label = f"{'⧖ ' if gate else ''}{interior_name(scene)}: " f"{self._actor_name(root)}"
                posed = self._posed(tree, root, root.position, 0, label)
                x, y, z = view_point(root.position)
                if posed is None:
                    # Draws nothing, for example a door trigger or a talk spot, so it gets a marker.
                    if not any(a.lines or a.polys for a in tree):
                        instances.append(
                            Instance(
                                index=len(instances),
                                role="spawned",
                                label=_tr('{0} (draws nothing)').format(label),
                                x=x,
                                y=y,
                                z=z,
                                marker=True,
                                scene=scene,
                                note=_tr("{0}, from its scene table: its code was run but draws "
                                         "nothing").format(
                                    interior_name(scene)
                                )
                                + (f"<br>{gate}" if gate else ""),
                            )
                        )
                    continue
                note = _tr('{0}, from its scene table<br>{1}').format(interior_name(scene), posed.note) + (
                    f"<br>{gate}" if gate else ""
                )
                follow = None
                if posed.sources:
                    follow = len(instances)
                    instances.append(
                        Instance(
                            index=follow,
                            role="spawned",
                            label=self._spawn_label(label, posed),
                            sources=posed.sources,
                            x=x,
                            y=y,
                            z=z,
                            assembly=posed,
                            name=label,
                            note=note,
                            scene=scene,
                        )
                    )
                    self._append_pose_loop(instances, instances[follow], root, posed)
                    used.update(posed.sources)
                take(tree, follow, scene)
                for number, rider in enumerate(posed.riders):
                    rx, ry, rz = view_point(rider.position)
                    instances.append(
                        Instance(
                            index=len(instances),
                            role="spawned",
                            label=f"{interior_name(scene)}: {rider.label}",
                            art=rider.art,
                            x=rx,
                            y=ry,
                            z=rz,
                            note=note,
                            scene=scene,
                            follow=(follow, number) if follow is not None else None,
                        )
                    )

    def _add_events(self, instances, take, used):
        """Objects that only appear in events."""
        world = self.world
        reach = EVENT_REACH if self.placements else 1
        for handler, tree in (world.events if world is not None else ()):
            anchor = next(
                (
                    a
                    for a in tree
                    if (a.parts or a.frames)
                    and a.position is not None
                    and max(abs(a.position[0]), abs(a.position[2])) >= reach
                ),
                None,
            )
            if anchor is None:
                continue
            label = _tr('⧖ event: {0}').format(self.handler_name(handler))
            posed = self._posed(tree, anchor, anchor.position, 0, label)
            if posed is None:
                continue
            x, y, z = view_point(anchor.position)
            index = len(instances)
            instances.append(
                Instance(
                    index=index,
                    role="spawned",
                    label=self._spawn_label(label, posed),
                    sources=posed.sources,
                    x=x,
                    y=y,
                    z=z,
                    assembly=posed if posed.sources else None,
                    name=label,
                    note=f"{_tr(EVENT_NOTE)}<br>{posed.note}",
                )
            )
            self._append_pose_loop(instances, instances[index], anchor, posed)
            used.update(posed.sources)
            take(tree, index, None)
            if not posed.sources and posed.riders:
                rider = posed.riders[0]
                instances[-1].art = rider.art
                instances[-1].x, instances[-1].y, instances[-1].z = view_point(rider.position)

        for number, (name, drawer, model) in enumerate(
            environment_meshes.models(
                os.path.basename(self.overlay_path or ""),
                self.overlay_data,
                self.native_chunk in PURIFIED_CHUNKS,
                view_point,
            )
        ):
            self.models[ENVIRONMENT_ID + number] = model
            instances.append(
                Instance(
                    index=len(instances),
                    role="scenery",
                    label=_tr('{0} (built by {1})').format(name, drawer),
                    sources=((ENVIRONMENT_ID + number, 0),),
                    authored=True,
                    name=name,
                    note=_tr(
                        "not stored in a file: {0} builds it every frame - see "
                        "game/simulation/environment_meshes.py"
                    ).format(drawer),
                )
            )

    def _add_drawn(self, instances, drawn, stepped, clipped, clips, solo, take):
        """Polygons the actors' own code drew, as models or as pictures facing the camera."""
        world = self.world
        # Lines whose actor has no row are still shown, by room.
        if world is not None:
            take(world.actors, None, None)
            for scene, actors in world.rooms.items():
                take(actors, None, scene)

        # Textured polygons from draw routines, such as A01's chains: one model each, already in
        # world coordinates.
        if drawn:
            number = 0
            seen_heads = {}
            for key, polys in drawn.items():
                owner, scene, alone = key
                families = sorted(clipped.get(key, ()), key=repr)
                actor = world.by_address.get(alone) if world is not None and alone is not None else None
                snow_firefly = (
                    actor is not None
                    and isinstance(actor.family_key, tuple)
                    and actor.family_key[:1] in (("snow-firefly",), ("ground-firefly",))
                )
                # Projected packets without a known actor, such as A01's pipe bubbles and a vent
                # 8000 units away, are stored in one bucket. Each spatial group gets its own row,
                # with the loop period of its own clips.
                split = alone is None and owner is None
                if alone is not None:
                    parts = [(solo[key][0], [alone])]
                else:
                    parts = []
                    for static, group in (
                        family_groups(polys, families, clips) if split else [(polys, families)]
                    ):
                        frames = [list(static)]
                        if group:
                            period = max(len(clips[family]) for family in group)
                            frames = [
                                list(static)
                                + [
                                    polygon
                                    for family in group
                                    for polygon in clips[family][frame % len(clips[family])]
                                ]
                                for frame in range(period)
                            ]
                        parts += [(part, group) for part in (spatial_parts(frames) if split else [frames])]
                for frames, families in parts:
                    as_billboard = snow_firefly or camera_facing_frames(frames)
                    if as_billboard:
                        points = [
                            view_point(np.asarray(point, dtype=np.float64))
                            for frame_polys in frames
                            for poly in frame_polys
                            for point in poly[0]
                        ]
                        if not points:
                            continue
                        cx, cy, cz = np.asarray(points, dtype=np.float64).mean(axis=0)
                        index = len(instances)
                        where = interior_name(scene) if scene is not None else _tr("the area")
                        label = (
                            f"{where}: {self._actor_name(actor)}"
                            if actor is not None
                            else _tr('{0}: projected effect').format(where)
                        )
                        instances.append(
                            Instance(
                                index=index,
                                role="spawned",
                                label=label,
                                scene=scene,
                                x=float(cx),
                                y=float(cy),
                                z=float(cz),
                                name=label,
                                note=(
                                    _tr(
                                        "{0} frames from the game's code, shown as a billboard "
                                        "facing the camera."
                                    ).format(len(frames))
                                    + (
                                        _tr(
                                            " The preview starts at the game's stored "
                                            "free-flight/reward position. The terrain trigger "
                                            "point is not known yet."
                                        )
                                        if snow_firefly
                                        else ""
                                    )
                                ),
                            )
                        )
                        self.captured_billboards[index] = tuple(frames)
                        blend = captured_blend(frames)
                        if blend is not None:
                            self.captured_billboard_blends[index] = blend
                        continue
                    models = [drawn_model(f, view_point, stepped.get(key)) for f in frames]
                    if not any(models):
                        continue
                    head = (
                        instances[owner].label
                        if owner is not None
                        else interior_name(scene) if scene is not None else _tr("the area")
                    )
                    if alone is not None:
                        head = f"{head}: {solo[key][1]}"
                        seen_heads[head] = seen_heads.get(head, 0) + 1
                        head = f"{head} {seen_heads[head]}"
                    every = np.concatenate([np.asarray(m["vertices"], dtype=np.float64) for m in models if m])
                    cx, cy, cz = every.mean(axis=0)
                    first = len(instances)
                    for frame, model in enumerate(models):
                        sources = ()
                        if model is not None:
                            self.models[DRAWN_ID + number] = model
                            self.drawn_polys[DRAWN_ID + number] = tuple(frames[frame])
                            sources = ((DRAWN_ID + number, 0),)
                            number += 1
                        note = _tr(
                            "{0} polygon(s) from its draw routine (actor_sim.capture_lines), "
                            "with the texture page from their packets"
                        ).format(len(polys)) + (
                            _tr(", UVs stepped by the frame counter") if model and model["uv_frames"] else ""
                        )
                        if families:
                            note = _tr(
                                "a moving effect: {0} frames drawn by its code, recorded with "
                                "actor_sim.record_clips and played at {1} per second"
                            ).format(len(frames), CLIP_HZ)
                        instances.append(
                            Instance(
                                index=len(instances),
                                role="spawned",
                                label=_tr('{0}: drawn by its code').format(head)
                                + (_tr(' (frame {0})').format(frame) if frame else ""),
                                sources=sources,
                                authored=True,
                                scene=scene,
                                x=float(cx),
                                y=float(cy),
                                z=float(cz),
                                name=_tr('{0}: drawn by its code').format(head),
                                note=note,
                                flip=(first, frame) if frame else None,
                                rides=(
                                    (owner, (float(cx), float(cy), float(cz)), _place(instances[owner]))
                                    if owner is not None and instances[owner].machine is not None
                                    else None
                                ),
                            )
                        )
                    if families:
                        instances[first].flip_frames = tuple(range(first, len(instances)))

    def _add_moving_lines(self, instances, moving_lines):
        """Lines that change from frame to frame, such as ropes in motion."""
        # All line drawers under one row are one clip in a separate row, with each line in its
        # frame. A08's ripple has one actor per ring.
        grouped = collections.defaultdict(list)
        for owner, scene, frames, name in moving_lines:
            grouped[(owner, scene)].append((frames, name))
        for (owner, scene), clips in grouped.items():
            period = max(len(frames) for frames, _name in clips)
            points = np.array(
                [
                    view_point(p)
                    for frames, _name in clips
                    for lines in frames
                    for line in lines
                    for p in line[:2]
                ],
                dtype=np.float64,
            )
            if not len(points):
                continue
            cx, cy, cz = points.mean(axis=0)
            head = instances[owner].label if owner is not None else _tr("the area")
            label = _tr('{0}: moving lines drawn by its code').format(head)
            index = len(instances)
            instances.append(
                Instance(
                    index=index,
                    role="spawned",
                    scene=scene,
                    label=label,
                    name=label,
                    x=float(cx),
                    y=float(cy),
                    z=float(cz),
                    note=(
                        _tr(
                            "{0} frames of the lines drawn by {1} actor(s) ({2}), recorded while "
                            "they run (actor_sim.record_line_clips) and played at {3} per second"
                        ).format(period, len(clips), clips[0][1], CLIP_HZ)
                    ),
                )
            )
            for frame in range(period):
                for frames, _name in clips:
                    for a, b, color_a, color_b, blended in frames[frame % len(frames)]:
                        self.lines.append(
                            SceneLine(
                                index,
                                scene,
                                view_point(a),
                                view_point(b),
                                color_a,
                                color_b,
                                blended,
                                frame,
                                period,
                            )
                        )

    def _add_fireflies(self, instances, used, room_box):
        """The fireflies Tomba's footsteps raise."""
        world = self.world
        flight = getattr(world, "firefly_flight", None) if world is not None else None
        if flight and self._firefly_spots:
            self._add_firefly_flight(instances, flight, self._firefly_spots)

        pack = self.model(addresses.ASSET_PACK_ID)
        for group in (pack or {}).get("groups") or ():
            if group.empty or (addresses.ASSET_PACK_ID, group.index) in used:
                continue
            if not world_placed(group, room_box):
                continue
            instances.append(
                Instance(
                    index=len(instances),
                    role="scenery",
                    label=_tr('scenery {0}').format(group.index),
                    sources=((addresses.ASSET_PACK_ID, group.index),),
                    authored=True,
                )
            )
