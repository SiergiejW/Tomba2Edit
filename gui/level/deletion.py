"""Deletes objects from a level."""

import copy
from pathlib import Path

from game.characters import new_npc
from game.levels import level_files
from game.objects import placement, removal, warp_posts
from gui.i18n import tr as _tr
from gui.level.level_undo import FileStep
from gui.level.scene.constants import FIRST_AREA_CHUNK


def why_not(instance):
    """Why `instance` can't be deleted, or None."""
    if instance is None:
        return _tr("Select an object first.")
    if instance.pickup is not None or instance.placement is not None and instance.flip is None:
        return None
    if instance.role == "room":
        return _tr("This is the level's terrain, not an object.")
    if instance.scene is not None:
        return _tr(
            "This object is inside a room. A room's objects are created by its code, so it can't "
            "be deleted."
        )
    if instance.flip is not None or instance.native_scene_offset is None:
        return _tr(
            "This object is created by the game's code while the level runs, so there is no "
            "record to delete."
        )


def _without(panel, instance, done=None):
    """({overlay path: bytes} without `instance`, whether a second warp post went with it). `done`: such files
    that other objects have already left."""
    scene, path = panel.scene, panel.scene.overlay_path
    done = done or {}
    read = lambda name: done.get(name) or Path(name).read_bytes()
    overlay, exe = read(path), Path(panel.exe_path).read_bytes()
    if instance.pickup is not None:
        return {**done, path: removal.pickup(overlay, exe, instance.pickup)}, False
    if instance.placement is None:
        return {**done, path: removal.scene_record(overlay, instance.native_scene_offset)}, False
    record = instance.placement
    other, far = warp_posts.partner(overlay, record.handler), warp_posts.link(overlay, record.handler)
    files = {**done, path: removal.placed(overlay, exe, record.offset, scene.area_index)}
    if instance.door is not None:
        from gui.level.placing import door_editor

        return files, door_editor.without(panel, instance, files)
    if other is not None:
        rest = removal.with_handler(files[path], exe, other)
        if rest is not None:
            files[path] = rest
            return files, True
    elif far is not None:
        there = panel.overlay_for_area(far.page or far.area + FIRST_AREA_CHUNK)
        if there is not None and there != path:
            theirs = read(there)
            back = warp_posts.link(theirs, far.handler)
            if back is not None and (back.area, back.handler) == (scene.area_index, record.handler):
                rest = removal.with_handler(
                    theirs, Path(level_files.exe_for(panel.main_path, there)).read_bytes(), far.handler
                )
                if rest is not None:
                    files[there] = rest
                    return files, True
    return files, False


def _record(instance):
    """(overlay offset, size) of the record of `instance`."""
    if instance.pickup is not None:
        return instance.pickup.offset, placement.PICKUP_SIZE
    if instance.placement is not None:
        return instance.placement.offset, placement.RECORD_SIZE
    return instance.native_scene_offset, new_npc.RECORD


def _moved_to(instance, offset):
    """`instance` with its record at `offset`."""
    out = copy.copy(instance)
    if out.pickup is not None:
        out.pickup = copy.copy(out.pickup)
        out.pickup.offset = offset
    elif out.placement is not None:
        out.placement = copy.copy(out.placement)
        out.placement.offset = offset
    else:
        out.native_scene_offset = offset
    return out


def delete_all(panel, instances):
    """Delete several objects as one step. Returns a status message, or None if nothing was deleted. Raises
    ValueError if none of them can be deleted."""
    whole = [
        i if i.pickup_parent is None else panel.scene.instances[i.pickup_parent] for i in instances if i is not None
    ]
    reasons = [why_not(i) for i in whole]
    left = {_record(i): i for i, reason in zip(whole, reasons) if reason is None}
    if not left:
        raise ValueError(next(iter(reasons), None) or why_not(None))
    skipped = sum(reason is not None for reason in reasons)
    path = panel.scene.overlay_path
    with panel.undo.files():
        if not path or not panel.apply_changes():
            return None
        files, before = {}, Path(path).read_bytes()
        # apply_changes() may have written new pickups, so the offsets are read only now.
        rows = [(_record(i), i) for i in left.values()]
        wanted = [(at, bytes(before[at : at + size]), i) for (at, size), i in rows]
        for number, (at, data, instance) in enumerate(wanted):
            # The records behind a deleted one moved up.
            now = files.get(path, before)
            size = len(data)
            found = next(
                (a for a in range(at, at - size * (2 * number + 1), -size) if a >= 0 and now[a : a + size] == data), None
            )
            if found is not None:  # else it was the other end of a pair
                files, _pair = _without(panel, _moved_to(instance, found), files)
        panel.write_files(files)
        panel.reload_files()
    said = _tr("Deleted {0} objects. Ctrl+Z restores them.").format(len(left))
    return said + (" " + _tr("{0} cannot be deleted.").format(skipped) if skipped else "")


def delete(panel, instance):
    """Delete `instance`. Returns a status message, or None if nothing was deleted. Raises
    ValueError with the reason if it cannot be deleted.
    """
    if instance is not None and instance.pickup_parent is not None:  # what a chest holds: the chest
        instance = panel.scene.instances[instance.pickup_parent]
    reason = why_not(instance)
    if reason:
        raise ValueError(reason)
    label = instance.label
    if instance.pickup is not None and panel.scene.overlay_path and panel.is_new(instance.pickup):
        panel.undo.remember()
        panel.take_off(instance.pickup)
        panel._refresh_edited_scene(None)
        return _tr("Deleted {0}. Ctrl+Z restores it.").format(label)
    if not panel.scene.overlay_path or not panel.apply_changes():
        return None
    files, pair = _without(panel, instance)
    before = {path: Path(path).read_bytes() for path in files}
    steps = panel.undo.settled()
    panel.write_files(files)
    panel.reload_files()
    panel.undo.keep(steps + [FileStep(before, files)])
    if pair and instance.door is not None:
        return _tr('Deleted {0} and the door it leads to. Ctrl+Z brings both back.').format(label)
    if pair:
        return _tr('Deleted {0} and the post it leads to. Ctrl+Z brings both back.').format(label)
    return _tr("Deleted {0}. Ctrl+Z restores it.").format(label)
