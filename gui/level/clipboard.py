"""Ctrl+C and Ctrl+V for objects in a level."""

import math
import struct
from pathlib import Path
from types import SimpleNamespace

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from game.characters import new_npc
from game.levels import new_levels
from game.objects import object_copy, pickup_edit, placement, props, save_points, signs, warp_doors
from gui.i18n import tr as _tr
from gui.level.scene.axes import view_point

REACH = 400  # floor further to the side than this is some other floor
CODE = 64  # bytes of a handler compared between two programs


def _code(overlay, handler):
    at = handler - placement.OVERLAY_BASE
    return bytes(overlay[at : at + CODE]) if at >= 0 else b""


def _table_of(exe, area, offset, overlay):
    """Which of the area's object tables the record at `offset` is in."""
    size = placement.RECORD_SIZE
    for number, (address, _sites) in enumerate(new_levels.object_tables(exe, area)):
        start = address - placement.OVERLAY_BASE
        if (
            0 <= start <= offset
            and not (offset - start) % size
            and all(overlay[at] != placement.END for at in range(start, offset, size))
        ):
            return number
    raise ValueError(_tr("The game's pointer to this object's table was not found."))


def why_not(instance):
    """Why `instance` can't be copied, or None."""
    if instance is None:
        return _tr("Select an object first.")
    if instance.pickup is not None:
        return None
    if instance.role == "room":
        return _tr("This is the level's terrain, not an object.")
    if instance.door is not None:
        return _tr("Doors come in pairs: drag a door from the palette to make another pair.")
    if instance.warp_destinations and instance.warp_destinations[0][0] in ('post', 'level'):
        return _tr("Warp posts come in pairs: drag Warp pair from the palette to make another.")
    if instance.scene is not None:
        return _tr(
            "This object is inside a room. A room's objects are created by its code, so there is "
            "no record to copy."
        )
    if instance.flip is not None or instance.placement is None and instance.native_scene_offset is None:
        return _tr(
            "This object is created by the game's code while the level runs, so there is no "
            "record to copy."
        )


def take(panel, instance):
    """A copy of `instance` to paste. Raises ValueError with the reason if it cannot be copied."""
    reason = why_not(instance)
    if reason:
        raise ValueError(reason)
    scene = panel.scene
    clip = SimpleNamespace(
        label=instance.label,
        area=scene.area_index,
        chunk=panel.chunk,
        lift=lift(scene, instance),
        foot=foot(scene, instance),
    )
    if instance.pickup is not None:
        clip.kind, clip.record = 'pickup', SimpleNamespace(
            **vars(instance.pickup), chest=instance.pickup.chest, apple=instance.pickup.apple
        )
        return clip
    if not scene.overlay_path:
        raise ValueError(_tr("This area has no overlay."))
    overlay = Path(scene.overlay_path).read_bytes()
    record = instance.placement
    if record is not None and (text := signs.custom_text(overlay, record.handler)) is not None:
        clip.kind, clip.text = 'sign', text
        return clip
    if instance.prop is not None:
        clip.kind, clip.prop = 'prop', instance.prop
        return clip
    if instance.tunnel is not None:
        clip.kind, clip.prop = 'tunnel', instance.tunnel
        return clip
    if instance.machine is not None:
        clip.kind, clip.machine, clip.angle = 'machine', instance.machine, instance.angle
        lane = scene.path_at(view_point(instance.game_position))
        clip.aside = _offset(instance.game_position, lane)
        return clip
    if record is not None:
        clip.kind, clip.handler = 'object', record.handler
        clip.data = bytes(overlay[record.offset : record.offset + placement.RECORD_SIZE])
        clip.table = _table_of(Path(panel.exe_path).read_bytes(), clip.area, record.offset, overlay)
    else:
        at = instance.native_scene_offset
        clip.kind, clip.data = 'scene', bytes(overlay[at : at + new_npc.RECORD])
        clip.handler = struct.unpack_from("<I", clip.data, 12)[0]
    clip.code = _code(overlay, clip.handler)
    clip.own = (
        new_npc.is_generated(overlay, clip.handler) or save_points.look(overlay, clip.handler) is not None
    )
    if clip.own:
        at = clip.handler - new_npc.BASE
        clip.block = bytes(overlay[at : at + new_npc.BLOCK])
    return clip


def take_all(panel, instances):
    """(clips to paste together, how many of `instances` cannot be copied). Raises ValueError if none can."""
    clips, reasons, seen = [], [], set()
    for instance in instances:
        if instance is None or instance.pickup_parent is not None and len(instances) > 1:
            continue
        try:
            clip = take(panel, instance)
        except ValueError as exc:
            reasons.append(str(exc))
            continue
        if (key := id(instance.placement or instance.pickup or instance)) not in seen:
            seen.add(key)
            clips.append(clip)
    if not clips:
        raise ValueError(next(iter(reasons), None) or why_not(None))
    return clips, len(reasons)


def put_all(panel, clips, point, level=False):
    """Paste several clips, the first at view `point` and the others around it as they stood. One undo step;
    an error takes back what was already pasted. With `level`, a chest keeps its height where the next floor is
    far away: it stood on something that is not a floor."""
    panel._select_places = None
    for clip in clips:
        clip.level = level
    spots = [tuple(p + a - b for p, a, b in zip(point, clip.foot, clips[0].foot)) for clip in clips]
    pickups = [(c, s) for c, s in zip(clips, spots) if c.kind == 'pickup']
    others = [(c, s) for c, s in zip(clips, spots) if c.kind != 'pickup']
    if len(clips) > 1:
        far = next((c for c, _s in others if c.kind == 'machine' and c.chunk != panel.chunk), None)
        if far is not None:
            raise ValueError(_tr("Paste {0} on its own: it brings files from another level.").format(far.label))
    if not others:
        with panel.undo.as_one():
            for clip, spot in pickups:
                put(panel, clip, spot)
        select_places(panel, [clip.placed for clip in clips])
        return True
    with panel.undo.files():
        if not panel.apply_changes():
            return False
        if len(clips) == 1:
            done = put(panel, clips[0], spots[0])
        else:
            done = _put_together(panel, pickups, others)
    # The machine's own code already names the object to select.
    panel._select_places = [clip.placed for clip in clips] if done else None
    return done


def _put_together(panel, pickups, others):
    before = panel.working_files()
    try:
        for clip, spot in pickups:
            put(panel, clip, spot)
        if not panel.apply_changes():
            return False
        panel._load_held = True
        for clip, spot in others:
            if not put(panel, clip, spot):
                raise ValueError(_tr("It cannot be placed there."))
    except (ValueError, OSError):
        panel._placement_dirty = False
        panel.write_files(before)
        raise
    finally:
        panel._load_held = False
        panel.reload_files()
    return True


def select_places(panel, places):
    """Select the objects at these game positions, the newest where several stand on one spot."""
    rows = []
    for place in places:
        found = [
            i.index
            for i in panel.scene.instances
            if (i.pickup or i.placement or i.native_scene_offset is not None)
            and i.pickup_parent is None
            and i.flip is None
            and max(abs(a - b) for a, b in zip(i.game_position, place)) <= 2
        ]
        if found:
            rows.append(found[-1])
    if rows:
        panel.viewer.select(rows[0], rows[1:])


def _offset(at, lane):
    """How far (behind the path, above its floor) the game position `at` is; `lane` is scene.path_at of it."""
    (x, y, z), _plane, along = lane
    turn = math.radians(along)
    return (at[0] - x) * math.sin(turn) + (at[2] - z) * math.cos(turn), y - at[1]


def lift(scene, instance):
    """How far above the floor `instance` stands."""
    try:
        ground = view_point(
            scene.pickup_position(view_point(instance.game_position), 0, snap_ground=True, view=None)[0]
        )
    except ValueError:
        return 0
    if _aside(ground, instance.game_position):
        return 0
    height = ground[1] - instance.game_position[1]
    return height if 0 < height < 2500 else 0


def foot(scene, instance):
    """The view point of the floor `instance` stands on or hangs over."""
    x, y, z = instance.game_position
    return view_point((x, y + lift(scene, instance), z))


def ground(scene, point, up=0):
    """The game position `up` above the floor under view `point`."""
    x, y, z = view_point(scene.pickup_position(point, 0, snap_ground=True, view=None)[0])
    if _aside((x, y, z), view_point(point)):
        return tuple(view_point(point))
    return x, y - up, z


def _aside(a, b):
    return (a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2 > REACH**2


def table_near(panel, position):
    """Overlay offset of (a record in) the object table in force at `position`: each section of an area has its own."""
    scene = panel.scene
    if panel._load_held:  # the files are ahead of the scene
        overlay = Path(scene.overlay_path).read_bytes()
        starts = [
            address - placement.OVERLAY_BASE
            for address, _sites in new_levels.object_tables(Path(panel.exe_path).read_bytes(), scene.area_index)
        ]
        rows = [row for start in starts for row in object_copy._rows(overlay, start)]
        if rows:
            return min(rows, key=lambda r: sum((a - b) ** 2 for a, b in zip(r.position, position))).offset
    elif scene.placements:
        return min(
            scene.placements, key=lambda r: sum((a - b) ** 2 for a, b in zip(r.position, position))
        ).offset
    tables = new_levels.object_tables(Path(panel.exe_path).read_bytes(), scene.area_index)
    if not tables:
        raise ValueError(_tr("The game's pointer to this object's table was not found."))
    return tables[0][0] - placement.OVERLAY_BASE


def put(panel, clip, point):
    """Paste `clip` at view `point`. Raises ValueError with the reason if that is not possible."""
    if panel._outside_area_view() and not (clip.kind == 'pickup' and clip.record.chest):
        raise ValueError(_tr("New objects go in the Area view, not inside a room."))
    if clip.kind == 'pickup':
        return _put_pickup(panel, clip, point)
    if clip.kind not in ('sign', 'machine') and panel.scene.area_index != clip.area:
        from game.objects import warps

        raise ValueError(
            _tr(
                "{0} uses the code of {1}, which this level does not load. It can be pasted "
                "there and in new levels made from it."
            ).format(clip.label, warps.area_name(clip.area))
        )
    if not panel.scene.overlay_path or not panel.apply_changes():
        return False
    scene = panel.scene
    if clip.kind == 'machine':
        from gui.level.placing import machine_editor

        machine, chosen = clip.machine
        machine = machine_editor.machine_for(scene.area_index, machine.key) or machine
        if chosen.gift:
            chosen = chosen._replace(gift=(chosen.gift[0], machine_editor.free_bit(panel)))
        x, y, z = scene.beside(point, clip.aside[0])
        clip.placed = tuple(round(v) for v in (x, y - clip.aside[1], z))
        machine_editor.place(panel, machine, clip.placed, clip.angle, chosen)
        return True
    path = scene.overlay_path
    overlay, exe = Path(path).read_bytes(), Path(panel.exe_path).read_bytes()
    position = clip.placed = ground(scene, point, clip.lift)
    if getattr(clip, 'own', False) and clip.chunk == panel.chunk:  # deleted since it was copied
        at = clip.handler - new_npc.BASE
        if not any(overlay[at : at + new_npc.BLOCK]):
            overlay = overlay[:at] + clip.block + overlay[at + new_npc.BLOCK :]
    if clip.kind == 'sign':
        source, data = panel._sign_source(scene)
        overlay, exe = signs.add_sign(overlay, exe, source, position, clip.text, data)
    elif clip.kind in ('prop', 'tunnel'):
        if scene.group((clip.prop.file, clip.prop.group))[1] is None or (
            clip.chunk != panel.chunk and scene.area_index != clip.area
        ):
            raise ValueError(_tr("This prop uses a model from another level, which is not loaded "
                                 "here."))
        add = props.add if clip.kind == 'prop' else warp_doors.add_tunnel
        overlay, exe, _handler, _slot = add(overlay, exe, table_near(panel, position), position, clip.prop)
    elif clip.code != _code(overlay, clip.handler) or (clip.own and clip.chunk != panel.chunk):
        raise ValueError(
            _tr("{0} was made in the editor, and its code is only in the other level.").format(clip.label)
        )
    elif clip.kind == 'object':
        address = new_levels.object_tables(exe, clip.area)[clip.table][0]
        overlay, exe = object_copy.copy_placement(
            overlay, exe, address - placement.OVERLAY_BASE, position, record=clip.data
        )
    else:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            _handlers, table, _pointer = new_npc.probe(scene, scene._scene_spawner())
        finally:
            QApplication.restoreOverrideCursor()
        if table is None:
            raise ValueError(_tr("This area's scene record lists were not found."))
        overlay = object_copy.add_scene_record(overlay, table - new_npc.BASE, clip.data, position)
    panel._placement_files.update(panel._write_placement_files({path: overlay, panel.exe_path: exe}))
    panel._scene_memory_cache.clear()
    panel.load_area(panel.chunk, keep_camera=True, keep_view=None)
    return True


def _put_pickup(panel, clip, point):
    scene, old = panel.scene, clip.record
    view = panel.view_box.currentData()
    category = 'chest' if old.chest else 'apple' if old.apple else 'crystal'
    record = pickup_edit.new_pickup(
        category,
        scene.pickups,
        panel.exe_path,
        overlay_paths=panel._all_overlay_paths(),
        table=scene.pickup_table_for_view(view),
        overlay_path=scene.overlay_path,
        area=scene.area_index,
        reward=4,
    )
    for field in ('reward', 'config', 'alloc'):
        setattr(record, field, getattr(old, field))
    record.type = old.type & placement.TYPE_MASK
    if old.chest and clip.area == scene.area_index:
        record.behaviour = old.behaviour
    if not old.chest and not old.apple:
        x, y, z = ground(scene, point, clip.lift)
        point = view_point((x, y, z))
    panel.undo.remember()
    count = len(scene.instances)
    try:
        instance = scene.add_pickup(record, point=point, view=view)
        if clip.level and old.chest and abs(instance.y - point[1] - clip.lift) > REACH:
            scene.move_pickup(instance, (instance.x, point[1] + clip.lift, instance.z), axis="vertical")
        panel.pickups_fit()
    except (ValueError, OSError):
        scene.pickups[:] = [r for r in scene.pickups if r is not record]
        del scene.instances[count:]
        panel.undo.forget_last()
        raise
    clip.placed = instance.game_position
    panel._placement_dirty = True
    panel._refresh_edited_scene(instance.index)
    return True
