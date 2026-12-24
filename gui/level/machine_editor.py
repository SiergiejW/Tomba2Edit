"""Putting swings, barrels, plants, blocks and the like (game/machines.py) into a level."""
import math
from pathlib import Path

from PyQt6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QSpinBox

from game import machines, pickup_edit, warps
from gui.i18n import tr as _tr
from gui.level import clipboard, level_scene

FACES_BACK = {"seesaw": 180.0}              # stand turned round to the path
NEEDS_DEPTH = 0.9                           # how much of a platform's path has to run into the picture


def homes(key):
    """The areas whose program has machine `key`."""
    return [m.area for m in machines.ALL if m.key == key]


def only_in(key):
    """'It works only in ...', for what one level's program alone can run."""
    names = ", ".join(dict.fromkeys(warps.area_name(area) for area in homes(key)))
    return _tr("Works only in {0} and in new levels made from it: the way Tomba uses it is part of that level's program.").format(names)


def free_bit(panel, taken=()):
    """A save bit for a hidden pickup that no block of any level uses."""
    used = set(taken)
    for path in panel._all_overlay_paths():
        used |= machines.gifts(Path(path).read_bytes())
    used |= {i.machine[1].gift[1] for i in panel.scene.instances if i.machine is not None and i.machine[1].gift}
    bit = next((n for n in range(pickup_edit.NEW_BIT_START, pickup_edit.BANK_BITS) if n not in used), None)
    if bit is None:
        raise ValueError(_tr("The save file has no room for another hidden item."))
    return bit


def place(panel, machine, position, angle, chosen):
    """Write a new machine and show it."""
    scene = panel.scene
    plane = scene.path_at(level_scene.view_point(position))[1]
    overlay, exe, handler = machines.add(
        Path(scene.overlay_path).read_bytes(), Path(panel.exe_path).read_bytes(), clipboard.table_near(panel, position),
        position, plane, machine, (angle + 180) % 360 - 180, chosen)
    panel._placement_files.update(panel._write_placement_files({scene.overlay_path: overlay, panel.exe_path: exe}))
    panel._scene_memory_cache.clear()
    panel._select_when_loaded = (handler, machines.slot_of(overlay, handler))
    panel.load_area(panel.chunk, keep_camera=True, keep_view=None)


def add(panel, key, point):
    """Stand the machine `key` over the path nearest to view `point`."""
    if panel._outside_area_view():
        raise ValueError(_tr("New objects go in the Area view, not inside a room."))
    scene = panel.scene
    machine = next((m for m in machines.of_area(scene.area_index) if m.key == key), None)
    if machine is None:
        raise ValueError(only_in(key) if scene.area_index not in homes(key)
                         else _tr("This machine was not found in this version of the game."))
    if not scene.overlay_path or not scene.planes:
        raise ValueError(_tr("This level has no paths to put it on."))
    along = scene.path_at(point)[2]
    if key == "platform" and abs(math.sin(math.radians(along))) < NEEDS_DEPTH:
        raise ValueError(_tr("The platform swings into and out of the picture only. Put it on a path that runs that way."))
    if not panel.apply_changes():
        return
    x, y, z = scene.beside(point, machine.aside)
    place(panel, machine, (x, y - machine.up, z), along + FACES_BACK.get(key, 0.0), machines.Choice())
    panel.viewer.show_status(_tr("{0} added. Its settings are in Selected.").format(_tr(machine.label))
                             if MachineBox.settings(machine) else _tr("{0} added.").format(_tr(machine.label)), done=True)


class MachineBox(QGroupBox):
    """What can be chosen about a machine."""

    def __init__(self, panel):
        super().__init__(_tr("Object settings"), panel)
        self.panel = panel
        self.form = QFormLayout(self)
        self.gift = QComboBox(self)
        self.gift.setToolTip(_tr("What is hidden in the block. It comes out when the block is broken, once per saved game."))
        self.burns = QCheckBox(_tr("Burning"), self)
        self.burns.setToolTip(_tr("A burning bundle hurts Tomba. One that isn't can be grabbed, and he can swing to its other side."))
        self.reach = QSpinBox(self)
        self.reach.setRange(machines.STEP, 255 * machines.STEP)
        self.reach.setSingleStep(machines.STEP)
        self.reach.setToolTip(_tr("How far the swing climbs as Tomba swings one way. Swinging the other way lowers it."))
        self.small = QCheckBox(_tr("Small"), self)
        self.form.addRow(_tr("Hidden inside"), self.gift)
        self.form.addRow(self.burns)
        self.form.addRow(_tr("Climbs by"), self.reach)
        self.form.addRow(self.small)
        self._filling = False
        self.gift.activated.connect(self._changed)
        self.burns.clicked.connect(self._changed)
        self.small.clicked.connect(self._changed)
        self.reach.valueChanged.connect(self._changed)
        self.hide()

    @staticmethod
    def settings(machine):
        """The names of the boxes this machine has."""
        if machine.key in ("stone", "ice"):
            return ("gift",)
        if machine.key == "bundle":
            return ("burns",)
        if machine.key in ("plant", "small_plant") and machine.area == 0:
            return ("small",)
        return ("reach",) if machine.flags & machines.CLIMBS and machine.key == "lift" else ()

    def fill(self, instance):
        made = instance.machine if instance is not None else None
        shown = self.settings(made[0]) if made else ()
        self.setVisible(bool(shown))
        if not shown:
            return
        machine, chosen = made
        self._filling = True
        for box in ("gift", "burns", "reach", "small"):
            self.form.setRowVisible(getattr(self, box), box in shown)
        if "gift" in shown:
            self.gift.clear()
            self.gift.addItem(_tr("Nothing"), None)
            for choice in self.panel._catalog():
                if choice.available or chosen.gift and choice.reward == chosen.gift[0]:
                    self.gift.addItem(choice.label, choice.reward)
            self.gift.setCurrentIndex(max(0, self.gift.findData(chosen.gift[0])) if chosen.gift else 0)
        self.burns.setChecked(chosen.burns)
        self.reach.setValue(chosen.reach or machines.REACH)
        self.small.setChecked(machine.key == "small_plant")
        self.setEnabled(not getattr(self.panel, "_loading", False))
        self._filling = False

    def _changed(self, *_):
        panel = self.panel
        instance = panel._instance(panel.viewer.selected)
        if self._filling or instance is None or instance.machine is None:
            return
        machine, chosen = instance.machine
        try:
            if machine.key in ("stone", "ice"):
                reward, gift = self.gift.currentData(), None
                if reward is not None:
                    gift = panel._resolve_reward(reward), chosen.gift[1] if chosen.gift else free_bit(panel)
                chosen = chosen._replace(gift=gift)
            elif machine.key == "bundle":
                chosen = chosen._replace(burns=self.burns.isChecked())
            elif machine.key == "lift":
                chosen = chosen._replace(reach=self.reach.value())
            else:
                key = "small_plant" if self.small.isChecked() else "plant"
                machine = next(m for m in machines.of_area(machine.area) if m.key == key)
        except (ValueError, OSError) as error:
            panel.viewer.show_status(str(error), done=True)
            self.fill(instance)
            return
        if (machine, chosen) == instance.machine:
            return
        panel.undo.remember("machine" if machine.key == "lift" else None)
        instance.machine = machine, chosen
        panel._placement_dirty = True
        panel._scene_memory_cache.clear()
        if machine.key == "lift" or panel._loading or not panel.apply_changes():
            return
        # what it looks like is up to its code
        record = instance.placement
        panel._select_when_loaded = record.handler, record.slot
        panel.load_area(panel.chunk, keep_camera=True, keep_view=None)
