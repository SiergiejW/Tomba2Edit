"""Putting swings, barrels, plants, blocks and the like (game/objects/machines.py) into a level, its own ones or another's."""

import math
from pathlib import Path

from PyQt6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QSpinBox

from game.objects import door_models, doors, guests, machines, pickup_edit, warps
from gui.i18n import tr as _tr
from gui.level import clipboard
from gui.level.placing.bring_model import Shelf
from gui.level.scene.axes import view_point
from gui.level.scene.constants import FIRST_AREA_CHUNK

NEEDS_DEPTH = 0.9  # how much of a platform's path has to run into the picture


def homes(key):
    """The areas whose program has machine `key`."""
    return [m.area for m in machines.ALL if m.key == key]


def machine_for(area, key):
    """The Machine for `key` in a level with program `area`: its own one, or one from another level."""
    own = next((m for m in machines.of_area(area) if m.key == key), None)
    return own or next((m for home in homes(key) for m in machines.of_area(home) if m.key == key), None)


def comes_from(area, key):
    """'Comes from ...', for a machine level program `area` does not have; None for its own."""
    if area in homes(key):
        return None
    return _tr(
        "From {0}. Its code, models and textures are copied too, if this level has enough memory."
    ).format(warps.area_name(homes(key)[0]))


def free_bit(panel, taken=()):
    """A save bit for a hidden pickup that no block of any level uses."""
    used = set(taken)
    for path in panel._all_overlay_paths():
        used |= machines.gifts(Path(path).read_bytes())
    used |= {
        i.machine[1].gift[1] for i in panel.scene.instances if i.machine is not None and i.machine[1].gift
    }
    bit = next((n for n in range(pickup_edit.NEW_BIT_START, pickup_edit.BANK_BITS) if n not in used), None)
    if bit is None:
        raise ValueError(_tr("The save file has no space for another hidden item."))
    return bit


def not_here(key):
    """Why this level can't have the machine `key`."""
    names = ", ".join(dict.fromkeys(warps.area_name(area) for area in homes(key)))
    return _tr("From {0}. Tomba cannot grab or hit objects in this level, so it would not work "
               "here.").format(names)


def outside(panel):
    """The palette's kinds the open level has to be given first: another level's machines, doors it has no model of."""
    area = panel.scene.area_index
    overlay = Path(panel.scene.overlay_path).read_bytes()
    kinds = {
        key
        for key in machines.KEYS
        if area not in homes(key) and not machines.there(overlay, machine_for(area, key))
    }
    stand = {i.door.condition for i in panel.scene.instances if i.door is not None}
    has = {kind for kind, (condition, _models) in door_models.KINDS.items() if condition in stand}
    if any(i.tunnel is not None for i in panel.scene.instances):
        has.add("tunnel")
    return kinds | {
        kind for kind, areas in door_models.HOMES.items() if area not in areas and kind not in has
    }


def welcome(panel):
    """Whether the open level takes objects of other levels, room aside."""
    path = panel.scene.overlay_path
    if not path or not Path(panel.exe_path).is_file():
        return False
    return guests.welcome(Path(path).read_bytes(), Path(panel.exe_path).read_bytes(), panel.scene.area_index)


def place(panel, machine, position, angle, chosen):
    """Write a new machine and show it."""
    scene = panel.scene
    plane = scene.path_at(view_point(position))[1]
    table, angle = clipboard.table_near(panel, position), (angle + 180) % 360 - 180
    before = {
        scene.overlay_path: Path(scene.overlay_path).read_bytes(),
        panel.exe_path: Path(panel.exe_path).read_bytes(),
    }
    build = lambda guest=None: machines.add(
        *before.values(), table, position, plane, machine, angle, chosen, guest
    )
    brought = False
    if machine.area == scene.area_index and not machines.apart(machine):
        overlay, exe, handler = build()
    else:
        shelf, home = Shelf(panel), FIRST_AREA_CHUNK + machine.area
        program = Path(panel.overlay_for_area(home)).read_bytes()
        ware = machines.ware(
            machine, None if machine.area == scene.area_index else lambda number: shelf.file(home, number)
        )
        first = shelf.worn(ware, home, panel.chunk) if ware.groups else 0
        built = build((scene.area_index, program, (ware, first or 0)))  # is there room?
        if first is None and machines.settles(before[scene.overlay_path], machine):
            built, brought = (
                build((scene.area_index, program, (ware, shelf.wear(ware, home, panel.chunk)))),
                True,
            )
        overlay, exe, handler = built
    try:
        panel._placement_files.update(
            panel._write_placement_files({scene.overlay_path: overlay, panel.exe_path: exe})
        )
    except (ValueError, OSError):
        panel._placement_files.update(panel._write_placement_files(before))
        raise
    panel._scene_memory_cache.clear()
    panel._select_when_loaded = (handler, machines.slot_of(overlay, handler))
    if brought:
        from gui.level.placing import new_level

        new_level._rewrite(panel, lambda _files: {}, panel.chunk, _tr("Couldn't add the object"))
    else:
        panel.load_area(panel.chunk, keep_camera=True, keep_view=None)


def first_choice(panel, machine):
    """What a new machine is like."""
    full = machine.key in machines.HOLDERS and machine.key not in machines.EMPTY
    return machines.Choice(top=False, gift=(0, free_bit(panel)) if full else None)


def add(panel, key, point):
    """Stand the machine `key` over the path nearest to view `point`."""
    if panel._outside_area_view():
        raise ValueError(_tr("New objects go in the Area view, not inside a room."))
    scene = panel.scene
    machine = machine_for(scene.area_index, key)
    if machine is None:
        raise ValueError(_tr("This machine was not found in this version of the game."))
    if not scene.overlay_path or not scene.planes:
        raise ValueError(_tr("This level has no paths, so it cannot be placed here."))
    along = scene.path_at(point)[2]
    if (
        key == "platform"
        and machine.area == scene.area_index
        and abs(math.sin(math.radians(along))) < NEEDS_DEPTH
    ):
        raise ValueError(
            _tr(
                "In this level the platform swings only along the Z axis. Place it on a path in "
                "that direction."
            )
        )
    if key == "plank" and abs(math.sin(math.radians(along))) < NEEDS_DEPTH:
        raise ValueError(
            _tr("The plank only tilts correctly on a path along the Z axis. Place it on such a "
                "path.")
        )
    if not panel.apply_changes():
        return
    x, y, z = scene.beside(point, machine.aside)
    place(panel, machine, (x, y - machine.up, z), along, first_choice(panel, machine))
    panel.viewer.show_status(
        (
            _tr("{0} added. Its settings are in Selected.").format(_tr(machine.label))
            if MachineBox.settings(machine)
            else _tr("{0} added.").format(_tr(machine.label))
        ),
        done=True,
    )


class MachineBox(QGroupBox):
    """What can be chosen about a machine."""

    def __init__(self, panel):
        super().__init__(_tr("Object settings"), panel)
        self.panel = panel
        self.form = QFormLayout(self)
        self.gift = QComboBox(self)
        self.gift.setToolTip(
            _tr("The item hidden inside. It appears when the object is broken, opened or "
                "defeated.")
        )
        self.kind = QComboBox(self)
        self.burns = QCheckBox(_tr("Burning"), self)
        self.burns.setToolTip(
            _tr("While it burns it hurts Tomba. When it does not burn he can grab it and swing "
                "to its other side.")
        )
        self.reach = QSpinBox(self)
        self.reach.setRange(machines.STEP, 255 * machines.STEP)
        self.reach.setSingleStep(machines.STEP)
        self.reach.setToolTip(
            _tr("How far the swing climbs as Tomba swings one way. Swinging the other way lowers it.")
        )
        self.small = QCheckBox(_tr("Small"), self)
        self.low = QCheckBox(_tr("Near end starts low"), self)
        self.low.setToolTip(
            _tr(
                "Low: Tomba can jump on it from the ground. High: he has to come from above, and "
                "it sinks under him."
            )
        )
        self.top = QCheckBox(_tr("Weathercock on top"), self)
        self.form.addRow(_tr("Kind"), self.kind)
        self.form.addRow(_tr("Hidden inside"), self.gift)
        self.form.addRow(self.burns)
        self.form.addRow(_tr("Climbs by"), self.reach)
        self.form.addRow(self.small)
        self.form.addRow(self.low)
        self.form.addRow(self.top)
        self._filling = False
        self.gift.activated.connect(self._changed)
        self.kind.activated.connect(self._changed)
        self.burns.clicked.connect(self._changed)
        self.small.clicked.connect(self._changed)
        self.low.clicked.connect(self._changed)
        self.top.clicked.connect(self._changed)
        self.reach.valueChanged.connect(self._changed)
        self.hide()

    @staticmethod
    def settings(machine):
        """The names of the boxes this machine has."""
        if machine.key in machines.HOLDERS or machine.key in machines.KINDS:
            return ("kind",) * (machine.key in machines.KINDS) + ("gift",) * (machine.key in machines.HOLDERS)
        if machine.key == "bundle":
            return ("burns",)
        if machine.key == "seesaw":
            return ("low",)
        if machine.key == "rope":
            return ("top",)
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
        for box in ("kind", "gift", "burns", "reach", "small", "low", "top"):
            self.form.setRowVisible(getattr(self, box), box in shown)
        if "kind" in shown:
            self.form.labelForField(self.kind).setText(
                _tr("Opens with") if machine.key == "ap_chest" else _tr("Kind")
            )
            self.kind.clear()
            self.kind.addItems([_tr(label) for label, *_rest in machines.KINDS[machine.key]])
            self.kind.setCurrentIndex(chosen.kind)
        if "gift" in shown:
            self.gift.clear()
            if machine.key in machines.EMPTY:
                self.gift.addItem(_tr("Nothing"), None)
            for choice in self.panel._catalog():
                if choice.available or chosen.gift and choice.reward == chosen.gift[0]:
                    self.gift.addItem(choice.label, choice.reward)
            self.gift.setCurrentIndex(max(0, self.gift.findData(chosen.gift[0])) if chosen.gift else 0)
        self.burns.setChecked(chosen.burns)
        self.reach.setValue(chosen.reach or machines.REACH)
        self.small.setChecked(machine.key == "small_plant")
        self.low.setChecked(chosen.low)
        self.top.setChecked(chosen.top)
        self.setEnabled(not getattr(self.panel, "_loading", False))
        self._filling = False

    def _changed(self, *_):
        panel = self.panel
        instance = panel._instance(panel.viewer.selected)
        if self._filling or instance is None or instance.machine is None:
            return
        (machine, chosen), lift = instance.machine, 0
        try:
            shown = self.settings(machine)
            if "kind" in shown or "gift" in shown:
                if "kind" in shown:
                    kind = self.kind.currentIndex()
                    lift = (
                        (kind % 2 - chosen.kind % 2) * doors.LIFT if machine.key == "fruit" else 0
                    )  # onto a rope, off it
                    chosen = chosen._replace(kind=kind)
                reward, gift = self.gift.currentData() if "gift" in shown else None, None
                if reward is not None:
                    gift = panel._resolve_reward(reward), chosen.gift[1] if chosen.gift else free_bit(panel)
                chosen = chosen._replace(gift=gift)
            elif machine.key == "bundle":
                chosen = chosen._replace(burns=self.burns.isChecked())
            elif machine.key == "seesaw":
                chosen = chosen._replace(low=self.low.isChecked())
            elif machine.key == "rope":
                chosen = chosen._replace(top=self.top.isChecked())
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
        if lift:
            x, y, z = instance.game_position
            instance.game_position = x, y - lift, z
            instance.to_record()
        instance.machine = machine, chosen
        panel._placement_dirty = True
        panel._scene_memory_cache.clear()
        if machine.key == "lift" or panel._loading or not panel.apply_changes():
            return
        # what it looks like is up to its code
        record = instance.placement
        panel._select_when_loaded = record.handler, record.slot
        panel.load_area(panel.chunk, keep_camera=True, keep_view=None)
