"""Replaces the code of objects that an earlier version of the editor added with something missing."""

from pathlib import Path

from PyQt6.QtWidgets import QMessageBox

from game.objects import machines, placement, warps
from gui.i18n import tr as _tr
from gui.level.placing.bring_model import Shelf
from gui.level.scene.constants import FIRST_AREA_CHUNK


def _levels(panel):
    """{a level program with outdated objects: the first page that runs it}"""
    pages = [*range(FIRST_AREA_CHUNK, FIRST_AREA_CHUNK + placement.AREA_COUNT), *panel.new_levels]
    found = {}
    for page in pages:
        path = panel.overlay_for_area(page)
        if path and path not in found and Path(path).is_file() and machines.outdated(Path(path).read_bytes()):
            found[path] = page
    return found


def _renew(panel, path, page):
    """Do it for one level. Whether the archives changed too."""
    shelf, area, worn = Shelf(panel), panel._area_of(page), {}
    exe_path = panel.exe_path
    overlay, exe = Path(path).read_bytes(), Path(exe_path).read_bytes()

    def guest(machine):
        home = FIRST_AREA_CHUNK + machine.area
        ware = machines.ware(machine, None if machine.area == area else lambda n: shelf.file(home, n))
        if machine.key not in worn:
            worn[machine.key] = shelf.worn(ware, home, page) if ware.groups else 0
        return area, Path(panel.overlay_for_area(home)).read_bytes(), (ware, worn[machine.key] or 0)

    built = machines.renew(overlay, exe, guest)  # is there room?
    lacking = [key for key, number in worn.items() if number is None]
    with shelf.whole():
        for machine in machines.ALL:
            if machine.key in lacking:
                home = FIRST_AREA_CHUNK + machine.area
                worn[machine.key] = shelf.wear(
                    machines.ware(machine, lambda n: shelf.file(home, n)), home, page
                )
                lacking.remove(machine.key)
                built = None
        if built is None:
            built = machines.renew(overlay, exe, guest)
            changed = True
        else:
            changed = False
        panel._placement_files.update(panel._write_placement_files({path: built[0], exe_path: built[1]}))
    return changed


def renew(panel):
    """Go through the levels of the open project, and say what was replaced and what could not be."""
    if not panel._playtest_build or not Path(panel.exe_path or "").is_file():
        return
    done, failed, archives = [], [], False
    for path, page in _levels(panel).items():
        name = (
            panel.new_levels[page].name if page in panel.new_levels else warps.area_name(panel._area_of(page))
        )
        kinds = ", ".join(_tr(m.label) for m in machines.outdated(Path(path).read_bytes()))
        try:
            archives |= _renew(panel, path, page)
            done.append(f"{name}: {kinds}")
        except (ValueError, OSError) as error:
            failed.append(f"{name}: {kinds}\n{error}")
    if done:
        panel._scene_memory_cache.clear()
        if archives:
            from gui.level.placing import new_level

            new_level._rewrite(panel, lambda _files: {}, panel.chunk, _tr("Added objects updated"))
        elif panel.chunk is not None:
            panel.load_area(panel.chunk, panel.level_version, keep_camera=True)
    if done or failed:
        text = []
        if done:
            text.append(
                _tr("These objects had code from an earlier version of the editor. It was replaced. "
                    "Save the project to keep the change.") + "\n" + "\n".join(done)
            )
        if failed:
            text.append(
                _tr("These could not be updated. Delete them and add them again:") + "\n" + "\n".join(failed)
            )
        QMessageBox.information(panel.window(), _tr("Added objects updated"), "\n\n".join(text))
