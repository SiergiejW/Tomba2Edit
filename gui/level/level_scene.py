"""One whole area: the room, its background and everything standing in it.

    the room        the area's MDAT (id 8), in world coordinates
                    (formats/level_geometry/mdat.py)
    the background  its BGMP (id 11), a picture drawn behind everything
                    (formats/level_background/)
    the objects     parts of the area's SMSTs, placed by the table in its overlay
                    (game/objects/placement.py)

An INSTANCE is one object on screen: the room, or one part at one position. The viewer draws
instances and the panel lists them, so selecting, hiding and moving work the same for all.

A record does not contain its model. It is found by running the object's code
(game/simulation/actor_sim.py), with corrections made by eye in data/labels/placements.json on top.
An object without a model is shown as a marker.

A few parts are already in room coordinates, such as AREA_04's four water surfaces, and are added as
they are. world_placed() recognises them.
"""

import collections
import os
import sys
import time

import numpy as np

import resources
import formats.level_geometry.mdat as mdat
from game.builds import game_build
from game.visuals import depth_cue
from formats.sprites import object_sprites
from formats.sprites import pickup_art
from game.playtest import test_state, typical_state
from game.simulation import scene_cache
from game.objects import placement as placement_module
from gui import i18n
from gui.i18n import tr as _tr, N_
from gui.level.scene.constants import (
    AFTER_EVENTS,
    BOTH,
    CACHE_WORTH,
    COMPLETE,
    DONE_WAIT,
    DONE_WORKER_FLAG,
    DRAWN_END,
    DRAWN_ID,
    EVENTS_DONE,
    FRESH,
    MARKER_SIZE,
    MERGE_GRID,
    MERGE_REACH,
    MOVED,
    NOT_FRESH,
    PURIFIED_CHUNKS,
    RESIDENT_CHUNK,
    RUN_NAMES,
    TIME_STOPPED,
    TYPICAL,
)
from gui.level.scene.axes import VIEW_AXES, view_offset, view_point
from gui.level.scene.files import area_files, donor_page, room_entries, scene_name
from gui.level.scene.instance import Instance, SceneLine, _place, file_label, instance_color, instance_key
from gui.level.scene.shapes import _at_origin, _bounds, world_placed
from gui.level.scene.pickups import PickupsMixin
from gui.level.scene.planes import PlanesMixin
from gui.level.scene.field import FieldMixin
from gui.level.scene.areas import AreasMixin
from gui.level.scene.simulate import SimulateMixin
from gui.level.scene.models import ModelsMixin
from gui.level.scene.ways_out import WaysOutMixin
from gui.level.scene.instance import game_state
from gui.level.scene.build_objects import BuildObjectsMixin


def _start_run(dat_path, idx_path, chunk_index, overlay_path, exe_path, progress, fast):
    """Start another progress's run beside this one - see gui/level/loading/done_worker.py.
    It leaves its scene in the cache; None if it could not be started."""
    import subprocess

    # A built exe has no -m: main.py hands it DONE_WORKER_FLAG instead.
    command = (
        [sys.executable, DONE_WORKER_FLAG]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "gui.level.loading.done_worker"]
    )
    try:
        return subprocess.Popen(
            command
            + [
                dat_path,
                idx_path,
                str(chunk_index),
                overlay_path,
                exe_path,
                progress,
                str(int(fast)),
                str(os.getpid()),
            ],
            env=dict(os.environ, TOMBA2EDIT_LANGUAGE=i18n.language),
            cwd=resources.ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return None


class LevelScene(
    BuildObjectsMixin,
    WaysOutMixin,
    ModelsMixin,
    SimulateMixin,
    AreasMixin,
    FieldMixin,
    PlanesMixin,
    PickupsMixin,
):
    """Everything one area draws, and the instances it is made of."""

    def __init__(self):
        self.chunk_index = None
        self._donor = None  # a new level's template page
        self.dat_path = None
        self.overlay_path = None
        self.overlay_data = b""
        # Which build the disc is - see game/builds/game_build.py.
        self.build_name = game_build.REFERENCE
        # The area's actors, run - see game/simulation/actor_sim.py.
        self.world = None
        self._symbols = None
        self._own_symbols = None
        self.dat_start = 0
        self.dat_end = 0
        self.files = []  # (index, id, offset, size)
        self.by_id = {}  # id -> (offset, size)
        # {file id: the parsed SMST}, filled as models are asked for.
        self.models = {}
        # {file id: content hash}. Names are stored by hash, because a file id is a different file
        # in every area.
        self.content = {}
        # Every MDAT this area's level is made of - see room_entries().
        self.rooms = []
        self.placements = []
        self.pickups = []  # the crystals and apples
        # {reward: RewardArt} from MAIN.EXE: the type of each pickup and its art. See
        # formats/sprites/pickup_art.py.
        self.reward_art = {}
        # {chest kind: ((file, group), ...)}: a chest's body and lid, which are models.
        self.chest_models = {}
        # Positions of a chest's body and lid, in view axes.
        self.chest_offsets = ()
        # The area's collision planes, for the chests' headings.
        self.planes = []
        # {handler: [Sequence, ...]} for the classes drawn as sprites - see
        # formats/sprites/object_sprites.py.
        self.sprite_classes = {}
        # MAIN.EXE, needed for the characters' skeletons.
        self.exe_path = None
        # {file id: ([(file, group), ...], offsets)}: a whole assembled character, or None if the
        # file is not one.
        self._characters = {}
        # {"12:7": name}: names given by the user.
        self.model_names = {}
        # {handler: Build} for the classes the code builds whole - see
        # game/simulation/actor_models.py.
        self.actor_builds = {}
        # {file id: (dat_start, (offset, size))} for the resident chunk,
        # which every area keeps loaded - see model().
        self.resident = {}
        # {file id: (chunk, index in it)}. Used for finding a name if this build's bytes differ from
        # the labelled one's (file_label).
        self.slots = {}
        self.bindings = {}
        # Where each binding came from - "code" or "corrected".
        self.binding_source = {}
        self.code = None
        self.instances = []
        self.background = None  # a BGMPFile, or None
        self.notes = []  # what didn't load, for the panel
        self.progress = FRESH
        # scene -> records in its table, None for no table - see
        # actor_sim.World.run_rooms; rooms with nothing drawn still listed.
        self.room_tables = {}
        self.room_entry = {}  # scene -> where the room's own code puts Tomba
        self.room_entry_flags = {}
        # {room (src_Interior): the name the game prints at its door}, from the System hint table
        self.room_names = {}
        # {drawn model id: its captured polygons}. Used by a sprite rip to cut the sprite from VRAM
        # (formats/sprites/sprite_rip.py).
        self.drawn_polys = {}
        # {instance index: polygon frames}. Projected sprites are converted
        # into true camera-facing billboards once the area's VRAM is present.
        self.captured_billboards = {}
        self.captured_billboard_blends = {}
        # {interior scene: room instances drawn under it} - see _room_floors.
        self.room_floors = {}
        # Names of the Area view's parts, None for "Part N" - see _area_parts.
        self.area_parts = []
        # A03's track nodes, for its Seeds of Strength - see game/simulation/trolley_seeds.py.
        self.trolley_track = None
        # For gui/level/loading/scene_growth.py: what it was made of, its name in the cache, and whether it is a part of a load.
        self.made, self.kept_as, self.grows = None, None, False

    # --- loading ------------------------------------------------------

    def load(
        self,
        dat_path,
        idx_path,
        chunk_index,
        overlay_path=None,
        exe_path=None,
        progress=FRESH,
        publish=None,
        fast=False,
    ):
        """Read one area. A missing part does not raise an error: an area without a background,
        overlay or asset pack still opens, and the notes list what is missing.

        `fast` sets up actors and interiors without recording effects or animation loops. BOTH then
        holds every run and each row its `states`, so in Edit mode Progress is only a filter.
        """
        self.__init__()
        self.dat_path = dat_path
        self.chunk_index = chunk_index
        self.overlay_path = overlay_path
        self.exe_path = exe_path
        self._donor = donor_page(chunk_index, exe_path, overlay_path)
        self.progress = progress
        self.fast = fast
        # The loaders use US retail addresses, which are converted once the build of the disc is set
        # here.
        self.build_name = game_build.use(exe_path).name

        # The same area, built from the same disc and the same code, is the
        # same scene - game/simulation/scene_cache.py keeps it.
        made_of = dat_path, idx_path, chunk_index, overlay_path, exe_path
        name = scene_name(*made_of, progress, fast)
        kept = scene_cache.read(name)
        if kept is not None:
            self.__dict__.update(kept)
            return self
        started = time.perf_counter()
        others, runs = (), []
        if progress == BOTH and overlay_path and exe_path:
            others = [
                p
                for p in ((TYPICAL, COMPLETE, EVENTS_DONE) if fast else (EVENTS_DONE,))
                if p != TYPICAL or self._save_state(p).changes() != test_state.State().changes()
            ]
            if scene_cache.enabled and (fast or publish is None):
                runs = [
                    run
                    for p in others
                    if not scene_cache.kept(scene_name(*made_of, p, fast))
                    and (run := _start_run(*made_of, p, fast)) is not None
                ]

        dat_start, files = area_files(idx_path, chunk_index)
        self.dat_start = dat_start
        self.dat_end = dat_start + max((o + s for _i, _f, o, s in files), default=0)
        self.files = files
        self.by_id = {}
        for index, file_id, offset, size in files:
            self.by_id.setdefault(file_id, (offset, size))
            self.slots.setdefault(file_id, (self.native_chunk, index))

        resident_start, resident = area_files(idx_path, RESIDENT_CHUNK)
        for index, file_id, offset, size in resident:
            self.resident.setdefault(file_id, (resident_start, (offset, size)))
            self.slots.setdefault(file_id, (RESIDENT_CHUNK, index))

        for address, _size, where in room_entries(idx_path, dat_path, chunk_index):
            try:
                self.rooms.append((where, mdat.exportMDAT(address, dat_path)))
            except Exception as e:
                self.notes.append(_tr("the MDAT at {0} could not be read: {1}").format(where, e))
        if not self.rooms:
            self.notes.append(_tr("this area has no room MDAT"))

        if overlay_path:
            try:
                with open(overlay_path, "rb") as f:
                    self.overlay_data = f.read()
            except OSError:
                pass
            self.placements = placement_module.load_placements(overlay_path, exe_path, self.area_index)
            if publish is not None and not fast:
                self.instances = [
                    Instance(index=n, role="room", label=_tr('Area ({0})').format(where), room=n)
                    for n, (where, _room) in enumerate(self.rooms)
                ]
                for record in self.placements:
                    x, y, z = view_point(record.position)
                    self.instances.append(
                        Instance(
                            index=len(self.instances),
                            role="object",
                            label=f"{record.kind}.{record.slot}",
                            placement=record,
                            marker=True,
                            x=x,
                            y=y,
                            z=z,
                            angle=record.angle,
                        )
                    )
                publish(self, _tr("Room and placement markers"))
            if not self.placements:
                self.notes.append(
                    _tr("the overlay has no object table (a few small areas have no objects)")
                )
            self._bind(overlay_path, exe_path)
            try:
                with open(overlay_path, "rb") as f:
                    self.sprite_classes = object_sprites.by_handler(
                        f.read(), [r.handler for r in self.placements]
                    )
            except OSError:
                pass
            # The crystals and the apples are in a separate table, whose address is in MAIN.EXE.
            if exe_path:
                self.pickups = placement_module.load_pickups(overlay_path, exe_path)
                try:
                    with open(overlay_path, "rb") as f:
                        raw = f.read()
                    self.reward_art = pickup_art.reward_art(exe_path, overlay=raw, area=self.area_index)
                    self.chest_models = pickup_art.chest_models(exe_path)
                    self.chest_offsets = tuple(view_offset(o) for o in pickup_art.chest_offsets(exe_path))
                except pickup_art.PickupArtError as e:
                    self.notes.append(_tr("couldn't read the reward table: {0}").format(e))
        else:
            self.notes.append(_tr("no overlay for this area, so the positions of its objects are "
                                  "not known"))

        # Wanted before the instances are built: a chest takes its
        # heading off the plane it stands on.
        self.planes = self._load_planes(idx_path, dat_path, chunk_index)
        self.model_names = placement_module.load_model_names()
        if overlay_path and exe_path:
            self.world = self._simulate(idx_path, publish)

        self._built_model = None
        self._build_instances()
        self._mark_states(FRESH if progress == BOTH else progress)
        if progress == BOTH:
            # The scene in hand is the complete Fresh result before the Done
            # differences are merged. Keep it under its own key too; the Done
            # worker already keeps its result. One default Both load therefore
            # makes all three Progress choices instant afterwards.
            fresh_name = scene_name(*made_of, FRESH, fast)
            fresh_state = {k: v for k, v in self.__dict__.items() if k != "world"}
            fresh_state["progress"] = FRESH
            fresh_state["held_states"] = (FRESH,)
            scene_cache.write(fresh_name, fresh_state)
        if progress == BOTH and self.world is not None:
            # Edit mode's other runs are about done by now: showing this first only delays them.
            if publish is not None and not fast:
                publish(self, _tr("Fresh scene ready; loading completed-event variants"))
            for run in runs:
                try:
                    run.wait(timeout=DONE_WAIT)
                except Exception:
                    run.kill()
            if fast and TYPICAL not in others:
                # It arrives with a fresh save: the run in hand is that one too.
                for i in self.instances:
                    if i.states:
                        i.states |= {TYPICAL}
            # Built by the other process or here. The scene is the same, and the cache has it if the
            # process finished.
            for other in others:
                self._merge(LevelScene().load(*made_of, other, fast=fast), other)
            self.held_states = (FRESH, TYPICAL, COMPLETE) if fast else (FRESH,)
            if fast:
                from gui.level.loading import scene_growth

                self.made, self.kept_as = (
                    scene_growth.made_of(dat_path, idx_path, chunk_index, exe_path),
                    name,
                )
        if time.perf_counter() - started > CACHE_WORTH:
            scene_cache.write(name, {k: v for k, v in self.__dict__.items() if k != "world"})
        return self

    def _save_state(self, progress):
        """The test_state.State a TYPICAL or COMPLETE run starts from, else None."""
        if progress == TYPICAL:
            return typical_state.typical(self.area_index, int(self.native_chunk in PURIFIED_CHUNKS))
        if progress == COMPLETE:
            state = test_state.State()
            state.complete(test_state.catalogue(self.exe_path, unused=False))
            return state
        return None

    def _mark_states(self, progress):
        """Every row exists in `progress`'s run, except those that its code or scene record excludes
        there. Geometry, pickups and exits exist in all of them.
        """
        self.held_states = (progress,)
        for i in self.instances:
            if i.role in ("room", "scenery", "pickup") or (i.marker and i.warp_labels):
                continue
            i.states = frozenset() if i.timed or i.gone else frozenset((progress,))

    def _merge(self, done, run=EVENTS_DONE):
        """Add what `done` - this area run from another save - stands and
        this does not: whatever appeared, moved or changed, marked ⧖. With no
        `run`, rows new to the level: all of them, unmarked."""
        self._built_model = None

        def centre(instance):
            pieces = getattr(instance.assembly, "pieces", None) or ()
            points = [p.position if hasattr(p, "position") else p[1] for p in pieces]
            if not points:
                return ()
            mean = np.mean(np.asarray(points, dtype=np.float64), axis=0)
            return tuple(int(v) for v in np.round(mean / MOVED))

        def key(instance):
            if instance.flip_frames or instance.flip is not None:
                # A recorded effect's particles are random: it is its name.
                return ("flip", instance.label.replace("⧖ ", ""), instance.scene)
            if _tr("Tomba (the player)") in instance.label:
                return ("player", instance.scene)  # one Tomba, wherever the ride has him
            frames = tuple(f.frame for f in getattr(instance.art, "frames", None) or ())
            return (
                instance.role,
                instance.label.replace("⧖ ", ""),
                tuple(tuple(s) for s in instance.sources if not DRAWN_ID <= s[0] < DRAWN_END),
                instance.scene,
                frames,
                centre(instance),
                *(round(v / MERGE_GRID) for v in (instance.x, instance.y, instance.z)),
            )

        # Where this run's rows stand, per room: a row of the other far
        # outside that took its place from a table it ran off.
        boxes = {}
        for i in self.instances:
            point = (i.x, i.y, i.z)
            if i.role == "room" or _at_origin(point):
                continue
            low, high = boxes.get(i.scene, (point, point))
            boxes[i.scene] = (tuple(map(min, low, point)), tuple(map(max, high, point)))

        def plausible(instance):
            # A record's place is authored - 16.6's temple stands at the
            # origin once the giant fish is woken.
            if instance.role in ("object", "pickup"):
                return True
            point = (instance.x, instance.y, instance.z)
            box = boxes.get(instance.scene)
            return not _at_origin(point) and (
                box is None
                or all(low - MERGE_REACH <= v <= high + MERGE_REACH for v, low, high in zip(point, *box))
            )

        def guessed(instance):
            """No code built it: its model is only one its handler names."""
            return (
                instance.role == "object"
                and instance.placement is not None
                and instance.assembly is None
                and not instance.art
                and (instance.gone or bool(instance.sources))
            )

        mine, same = {}, {}
        guesses, stood = {}, {}  # by record: a guess' row, and one that was built
        for i in self.instances:
            k = key(i)
            mine[k] = i.index
            same.setdefault(k, []).append(i)
            if guessed(i):
                guesses[i.placement.offset] = i.index
            elif i.role == "object" and i.placement is not None and (i.sources or i.art):
                stood[i.placement.offset] = i.index
        after = _tr(NOT_FRESH).format(_tr(RUN_NAMES[run])) if run in RUN_NAMES else _tr(AFTER_EVENTS)
        records = {p.offset: p for p in self.placements}
        pickups = {(p.table, p.index): p for p in self.pickups}
        index, added = {}, []
        taken = set()  # done's own indices of the rows added
        for instance in done.instances:
            k = key(instance)
            if instance.flip is not None and instance.flip[0] not in taken:
                # A frame of a loop whose head this run already has: added,
                # it hung off a head that does not list it - never hidden,
                # drawn in every view with every row unticked.
                index[instance.index] = None
                continue
            for i in same.get(k, ()):
                if i.states is not None and instance.states and guessed(i) == guessed(instance):
                    i.states |= instance.states
            if (
                instance.role in ("room", "scenery")
                or run is not None
                and (k in mine or not plausible(instance))
            ):
                index[instance.index] = mine.get(k)
                continue
            record = instance.placement.offset if instance.placement is not None else None
            if run is not None and guessed(instance) and (record in stood or record in guesses):
                index[instance.index] = stood.get(record, guesses.get(record))
                continue
            taken.add(instance.index)
            old_index = instance.index
            # What one run builds takes the place of the other's guess at it.
            built = instance.role == "object" and record is not None and (instance.sources or instance.art)
            guess = guesses.pop(record, None) if built else None
            index[old_index] = instance.index = mine[k] = len(self.instances) if guess is None else guess
            if guess is None:
                self.instances.append(instance)
            else:
                self.instances[guess] = instance
            if built:
                stood[record] = instance.index
            added.append(instance)
            # The Events inspector needs the actor's native handler and scene-record slot from the
            # run that created it, so they are copied to the new number.
            handler = getattr(done, "event_handlers", {}).get(old_index)
            if handler is not None:
                self.event_handlers[instance.index] = handler
            variant = getattr(done, "event_variants", {}).get(old_index)
            if variant is not None:
                self.__dict__.setdefault("event_variants", {})[instance.index] = variant
        for instance in added:
            if instance.flip is not None:
                head = index.get(instance.flip[0])
                instance.flip = None if head is None else (head, instance.flip[1])
            if instance.flip_frames:
                there = [index.get(i) is not None for i in instance.flip_frames]
                if not all(there):
                    instance.walk = None
                instance.flip_frames = tuple(index[i] for i, kept in zip(instance.flip_frames, there) if kept)
            if instance.follow is not None:
                parent = index.get(instance.follow[0])
                instance.follow = None if parent is None else (parent, instance.follow[1])
            if instance.rides is not None:
                parent = index.get(instance.rides[0])
                instance.rides = None if parent is None else (parent, *instance.rides[1:])
            if instance.pickup_parent is not None:
                instance.pickup_parent = index.get(instance.pickup_parent)
            if instance.placement is not None:
                instance.placement = records.get(instance.placement.offset, instance.placement)
            if instance.pickup is not None:
                instance.pickup = pickups.get((instance.pickup.table, instance.pickup.index), instance.pickup)
            if run is None:
                continue
            if "⧖" not in instance.label:
                instance.label = f"⧖ {instance.label}"
            instance.note = f"{instance.note}<br>{after}" if instance.note else after
        new = {i.index for i in added}
        seen = {(line.scene, line.a, line.b, getattr(line, "frame", None)) for line in self.lines}
        for line in done.lines:
            owner = index.get(line.owner) if line.owner is not None else None
            frame = getattr(line, "frame", None)
            if owner in new or (line.scene, line.a, line.b, frame) not in seen:
                self.lines.append(
                    SceneLine(
                        owner,
                        line.scene,
                        line.a,
                        line.b,
                        line.color_a,
                        line.color_b,
                        line.blended,
                        frame,
                        getattr(line, "period", None),
                    )
                )
        # Captured polygons are numbered per run: the other's move past ours.
        base = max((k + 1 for k in self.models if DRAWN_ID <= k < DRAWN_END), default=DRAWN_ID)
        for instance in added:
            if instance.sources and DRAWN_ID <= instance.sources[0][0] < DRAWN_END:
                moved = base + instance.sources[0][0] - DRAWN_ID
                self.models[moved] = done.models.get(instance.sources[0][0])
                self.drawn_polys[moved] = getattr(done, "drawn_polys", {}).get(instance.sources[0][0], ())
                instance.sources = ((moved, 0),)
        for file_id, model in done.models.items():
            if not DRAWN_ID <= file_id < DRAWN_END:
                self.models.setdefault(file_id, model)
        for file_id, content in done.content.items():
            self.content.setdefault(file_id, content)
        for old, frames in getattr(done, "captured_billboards", {}).items():
            new_index = index.get(old)
            if new_index is not None:
                self.captured_billboards[new_index] = frames
                blend = getattr(done, "captured_billboard_blends", {}).get(old)
                if blend is not None:
                    self.captured_billboard_blends[new_index] = blend
        if run is None:
            return
        self.notes.append(
            _tr('{0}: {1} more row(s), marked ⧖').format(
                _tr(RUN_NAMES.get(run, N_("every event done"))), len(added)
            )
        )

    def _loads(self, sources):
        """Whether every file a set of sources names reads as a model."""
        return bool(sources) and all(self.model(f) for f in {f for f, _g in sources})

    def apply_bindings(self):
        """Give each object the model in `bindings`, and return how many changed. An object without
        a binding keeps its model.
        """
        room_box = self.room_bounds()
        changed = 0
        for instance in self.instances:
            key = instance_key(instance)
            if key is None or instance.assembly is not None:
                continue
            sources = self.bindings.get(key)
            if not sources or tuple(sources) == instance.sources:
                continue
            instance.sources = tuple(sources)
            _model, group = self.group(instance.sources[0])
            instance.authored = bool(group is not None and world_placed(group, room_box))
            changed += 1
        if changed:
            self.__dict__.pop("_built_model", None)
        return changed

    # --- geometry -----------------------------------------------------

    def build(self):
        """One model dict for the whole scene, in the format of formats/models/smst_viewer.py, so
        that the level viewer can use its shaders, palette grouping and blending. `groups`
        contains instances and not parts.
        """
        kept = getattr(self, "_built_model", None)
        if kept is not None:
            return kept
        scene = {
            "vertices": [],
            "vertex_colors": [],
            "faces": [],
            "texture_coords": [],
            "texture_info": [],
            "face_flags": [],
            "face_levels": [],
            "tri_count": 0,
            "quad_count": 0,
            "groups": self.instances,
        }
        for instance in self.instances:
            instance.tris = instance.quads = 0
            instance.first_vertex = len(scene["vertices"])
            instance.first_face = len(scene["faces"])
            if instance.role == "room":
                where, room = self.rooms[instance.room]
                self._append(scene, room, owner=f"{where}")
                instance.tris = room.get("tri_count", 0)
                instance.quads = room.get("quad_count", 0)
            else:
                instance.parts = []
                instance.spans = []
                for number, source in enumerate(instance.sources):
                    model, group = self.group(source)
                    if group is None:
                        instance.spans.append(None)
                        continue
                    at, faces_at = len(scene["vertices"]), len(scene["faces"])
                    self._append(
                        scene, model, group, owner=_tr('file {0} group {1}').format(source[0], source[1])
                    )
                    instance.spans.append((at, len(scene["vertices"]) - at))
                    blends = getattr(instance.assembly, "blends", None) or ()
                    blend = blends[number] if number < len(blends) else None
                    if blend is not None:
                        # The actor's render mode, as f_DrawActorModelByRenderMode
                        # applies it over the model's own packets.
                        info = scene["texture_info"]
                        for f in range(faces_at, len(info)):
                            page, clut, _blended, mode = info[f]
                            info[f] = (page, clut, blend, mode)
                    shift = instance.offsets[number] if number < len(instance.offsets) else None
                    if shift and any(shift):
                        instance.parts.append((at, len(scene["vertices"]) - at, shift))
                    instance.tris += group.tris
                    instance.quads += group.quads
                    instance.size, instance.offset = group.size, group.offset
            instance.vertex_count = len(scene["vertices"]) - instance.first_vertex
            instance.face_count = len(scene["faces"]) - instance.first_face
            if isinstance(instance.scene, int):
                for face in range(instance.first_face, len(scene['face_flags'])):
                    scene['face_flags'][face] |= depth_cue.INTERIOR
            elif self.area_index in depth_cue.MOVES:
                for face in range(instance.first_face, len(scene['face_flags'])):
                    if depth_cue.uses_palette(self.area_index, scene['texture_info'][face][1]):
                        scene['face_flags'][face] |= depth_cue.PALETTE
            instance.bounds = _bounds(scene["vertices"][instance.first_vertex :])
        if self.progress == TIME_STOPPED and scene["vertex_colors"]:
            # Stopped-time frames (DuckStation, A01) draw every terrain vertex r = g = b.
            colours = np.asarray(scene["vertex_colors"], dtype=np.float64)
            luma = colours[:, :3] @ np.array([77, 150, 29]) / 256
            colours[:, :3] = luma[:, None]
            scene["vertex_colors"] = colours.tolist()
        scene["tri_count"] = sum(i.tris for i in self.instances)
        scene["quad_count"] = sum(i.quads for i in self.instances)
        self._built_model = scene
        return scene

    @staticmethod
    def _append(scene, model, group=None, owner=""):
        """Copy one model, or one group of it, to the end of the scene arrays, with renumbered
        faces.
        """
        if not model:
            return
        first = group.first_vertex if group is not None else 0
        count = group.vertex_count if group is not None else len(model["vertices"])
        face_first = group.first_face if group is not None else 0
        face_count = group.face_count if group is not None else len(model["faces"])
        shift = len(scene["vertices"]) - first
        face_shift = len(scene["faces"]) - face_first
        # Each triangle and quad keeps its place in the DAT, for selecting it.
        for polygon in model.get("polygons") or ():
            if face_first <= polygon["first_face"] < face_first + face_count:
                entry = polygon.get("entry")
                scene.setdefault("polygons", []).append(
                    dict(
                        polygon,
                        index=polygon["index"],
                        first_face=polygon["first_face"] + face_shift,
                        first_vertex=polygon["first_vertex"] + shift,
                        owner=owner + (_tr(' entry {0}').format(entry) if entry is not None else ""),
                    )
                )
        scene["vertices"].extend(model["vertices"][first : first + count])
        scene["vertex_colors"].extend(model["vertex_colors"][first : first + count])
        scene["texture_coords"].extend(model["texture_coords"][first : first + count])
        flags = model.get("face_flags") or ()
        levels = model.get("face_levels") or ()
        for f in range(face_first, face_first + face_count):
            scene["faces"].append([v + shift for v in model["faces"][f]])
            scene["texture_info"].append(model["texture_info"][f])
            scene["face_flags"].append(flags[f] if f < len(flags) else 0)
            scene["face_levels"].append(levels[f] if f < len(levels) else 0.0)
        if model.get("uv_frames"):
            scene.setdefault("uv_frames", {}).update(model["uv_frames"])

    def positions(self, scene):
        """Every vertex with its instance's transform applied.

        The room is not changed, because an MDAT is already in world coordinates. Each object is
        turned about its Y axis and moved to the position in its record.
        """
        self._place_followers()
        verts = np.array(scene["vertices"], dtype=np.float32)
        for instance in self.instances:
            self.place_instance(instance, verts, verts)
        return verts

    def place_instance(self, instance, source, out, scale=1.0):
        """Write one instance's transformed vertices from `source` (the scene's rest vertices) to
        `out`, divided by `scale`. Like positions(), but for one instance, so that an animation
        does not recalculate the whole level.
        """
        if instance.vertex_count and instance.authored and instance.rides is not None:
            at = slice(instance.first_vertex, instance.first_vertex + instance.vertex_count)
            out[at] = (
                np.asarray(source[at], dtype=np.float64) + np.subtract(_place(instance), instance.rides[1])
            ) / scale
            return
        if not instance.vertex_count or instance.role == "room" or instance.authored:
            return
        if instance.assembly is not None and instance.spans:
            pieces = instance.assembly.pose(game_state(instance))
            for span, (m, t) in zip(instance.spans, pieces):
                if span is None:
                    continue
                first, count = span
                block = np.asarray(source[first : first + count], dtype=np.float64)
                moved = block @ (VIEW_AXES @ m @ VIEW_AXES).T + VIEW_AXES @ t
                out[first : first + count] = (moved / scale).astype(np.float32)
            return
        at = instance.first_vertex
        block = np.array(source[at : at + instance.vertex_count], dtype=np.float64)
        # A part away from the origin is moved to its place first, so that it turns together with
        # the instance.
        for first, count, shift in instance.parts or ():
            start = first - at
            block[start : start + count] += shift
        moved = block @ instance.matrix().T
        moved += (instance.x, instance.y, instance.z)
        out[at : at + instance.vertex_count] = (moved / scale).astype(np.float32)

    def _place_followers(self):
        """Put every riding pickup back where its parent now holds it."""
        for instance in self.instances:
            if instance.rides is not None and instance.rides[0] < len(self.instances):
                parent, own, start = instance.rides
                instance.x, instance.y, instance.z = (
                    a + b - c for a, b, c in zip(own, _place(self.instances[parent]), start)
                )
            if instance.follow is None:
                continue
            parent_index, number = instance.follow
            if not 0 <= parent_index < len(self.instances):
                continue
            parent = self.instances[parent_index]
            if parent.assembly is None:
                continue
            sprites = parent.assembly.sprites(game_state(parent))
            if number < len(sprites):
                instance.x, instance.y, instance.z = view_point(sprites[number].position)
                quad = getattr(sprites[number], "quad", None)
                if quad is not None:
                    instance.quad = tuple(view_point(c) for c in quad)

    def markers(self, hidden=()):
        """Lines for the objects with no model, as (positions, colours): a diamond and an upright at
        each. It shows where things stand even if it is not known what they look like.
        """
        positions, colors = [], []
        for instance in self.instances:
            if not instance.marked or instance.face_count or instance.index in hidden:
                continue
            if instance.drawn_as_sprite:
                continue
            if instance.marker and getattr(instance, 'warp_labels', ()):
                continue  # a warp has its door symbol; the diamond placeholder is not needed
            x, y, z = instance.x, instance.y, instance.z
            r = MARKER_SIZE
            color = instance_color(instance)
            ring = [(x - r, y, z), (x, y, z - r), (x + r, y, z), (x, y, z + r)]
            for i, point in enumerate(ring):
                positions.extend(point)
                positions.extend(ring[(i + 1) % len(ring)])
                colors.extend(color)
                colors.extend(color)
            for a, b in (((x, y - r, z), (x, y + r * 2, z)),):
                positions.extend(a)
                positions.extend(b)
                colors.extend(color)
                colors.extend(color)
        return (np.array(positions, dtype=np.float32), np.array(colors, dtype=np.float32))

    # --- what the panel offers ----------------------------------------

    def named(self, sources):
        """What the model behind a set of sources is called, if anything.

        A whole character is many groups of one file, so its file's own
        name is what fits; a single part takes its part name first."""
        if not sources:
            return ""
        file_id, group = sources[0]
        if len({f for f, _g in sources}) == 1 and len(sources) > 1:
            group = None
        self.model(file_id)  # so its hash is known
        name = placement_module.model_name(self.model_names, self.content.get(file_id), group)
        if not name and group is None:
            name = file_label(self.content.get(file_id), self.slots.get(file_id))
        return name

    def file_named(self, sources):
        """The tree's name for the file of most `sources` (data/labels/*.json), such as 'Flying
        Spiker Enemy', or "".
        """
        if not sources:
            return ""
        file_id = collections.Counter(f for f, _g in sources).most_common(1)[0][0]
        self.model(file_id)
        return file_label(self.content.get(file_id), self.slots.get(file_id))
