"""The game's own camera where Tomba arrives: its area-entry and camera code, run for a few frames."""

import math
import struct
from pathlib import Path

from game.builds import game_build
from game.events import event_preview
from game.objects import warps
from game.playtest import level_run
from game.simulation import actor_sim

COLLISION = 0x8002288C  # f_PrepareTombaCollisionFrame
_BUILD = game_build.Addresses(globals(), main=("COLLISION",))
SETTLE = 60  # frames until the camera has caught up with him
WALK = 1500  # further from the entrance than this he did not walk: he fell or was moved
LENS = 120 / 350  # half the picture's height over the game's projection distance
# (eye, focus) at each area's first entrance, read from the running game once Tomba stood there:
# its cutscene and boss cameras are not the ones the code below comes to.
OPENINGS = {
    0: ((3270, -1352, 2352), (4180, -1032, 3968)),
    1: ((2600, -7500, 7408), (1320, -6668, 9024)),
    2: ((10573, -4198, 4668), (10573, -2060, 3240)),
    3: ((-3749, -21363, 5191), (-2853, -20737, 3072)),
    4: ((7184, -8852, 4413), (5568, -8532, 4267)),
    5: ((17359, -7500, 4860), (15744, -7180, 4368)),
    6: ((28650, -2297, 19145), (26952, -1804, 20254)),
    7: ((5456, -4102, 16670), (4632, -2700, 14680)),
    8: ((5759, -4452, 8729), (7183, -3852, 9697)),
    9: ((1811, -1100, 688), (2721, -780, 2304)),
    10: ((1307, -940, 5327), (2851, -1062, 3814)),
    11: ((12330, -8171, 7030), (10440, -8409, 10320)),
    12: ((2113, -4620, 4986), (6180, -4822, 4142)),
    13: ((7855, -1895, 10301), (8137, -1674, 6719)),
    14: ((7196, -3833, 11965), (12108, -3831, 10400)),
    15: ((7152, -10586, 6567), (6353, -7693, 6344)),
    16: ((3433, -1704, 3502), (1930, -1484, 4196)),
    17: ((3081, -5644, 4801), (3806, -5324, 2137)),
    18: ((3315, -1804, 4300), (3257, -1684, 2034)),
    19: ((3829, -1804, 4753), (2654, -1484, 2254)),
    20: ((15800, -2485, 8122), (17464, -1612, 7637)),
    21: ((12346, -4117, 8818), (12433, -2846, 10829)),
}
# The intro has no entrance: its camera (x, y, z, heading, pitch), as the 3D view shows it.
INTRO_VIEW = (-17.66, -1.66, -1.72, 137.7, -5.0)
INTRO_DISTANCE = 4.0  # to the point that a middle-drag circles


def opening(scene, arrival, view_angle):
    """The game's picture at an entrance, as shot() gives it but round what the camera looks at, for a
    view `view_angle` degrees tall: as large there as on the console."""
    from game.levels import new_levels
    from gui.level.scene.axes import view_point

    if scene.area_index == level_run.INTRO:
        return _intro_view()
    known = None
    if not arrival and not game_build.current().demo and not new_levels.is_level(scene.overlay_data or b''):
        known = OPENINGS.get(scene.area_index)
    try:
        eye, focus = known or _run(scene, arrival, None)[:2]
    except (OSError, ValueError, struct.error, IndexError, actor_sim.EmuError):
        return None
    aim = _aim(view_point(eye), view_point(focus))
    if aim is None:
        return None
    heading, pitch, distance = aim
    return (
        tuple(v / 1000.0 for v in view_point(focus)),
        heading,
        pitch,
        distance * LENS / math.tan(math.radians(view_angle / 2)),
    )


def _intro_view():
    x, y, z, heading, pitch = INTRO_VIEW
    h, v = math.radians(heading), math.radians(pitch)
    aim = (
        INTRO_DISTANCE * math.cos(v) * math.sin(h) - x,
        -INTRO_DISTANCE * math.sin(v) - y,
        -INTRO_DISTANCE * math.cos(v) * math.cos(h) - z,
    )
    return aim, heading, pitch, INTRO_DISTANCE


def shot(scene, arrival=0, stand=None):
    """(aim, heading, pitch, distance) in the views' axes and units, or None.

    `arrival` is a row of the area's entrance table; `stand` = (x, height, depth, flags) puts him
    somewhere else, `flags` being what such a row would hold."""
    try:
        return _shot(scene, arrival, stand)
    except (OSError, ValueError, struct.error, IndexError, actor_sim.EmuError):
        return None


def _aim(eye, focus):
    """(heading, pitch, distance) of a look from `eye` at `focus`, or None."""
    ahead = [b - a for a, b in zip(eye, focus)]
    distance = math.hypot(*ahead)
    if distance < 1:
        return None
    return (
        math.degrees(math.atan2(ahead[0], -ahead[2])),
        math.degrees(math.asin(-ahead[1] / distance)),
        distance / 1000.0,
    )


def _shot(scene, arrival, stand):
    from gui.level.scene.axes import view_point

    found = _run(scene, arrival, stand)
    aim = found and _aim(view_point(found[0]), view_point(found[1]))
    return aim and (tuple(v / 1000.0 for v in view_point(found[2])), *aim)


def _run(scene, arrival, stand):
    """(eye, focus, Tomba), in game units, after the camera has stopped moving."""
    exe = Path(scene.exe_path).read_bytes()
    rows = level_run.arrivals_for(exe, scene.area_index)
    if not 0 <= arrival < len(rows):
        raise ValueError(arrival)
    idx = getattr(scene, 'idx_path', None) or str(Path(scene.dat_path).with_name('TOMBA2.IDX'))
    world = actor_sim.World(
        scene.exe_path, scene.overlay_path, scene.dat_path, idx, scene.chunk_index, scene.area_index
    )
    world.static_edit = True
    world.start_workers()
    mem, cpu = world.mem, world.cpu
    mem.write(actor_sim.AREA_NUMBER + 1, 1, arrival)
    start = rows[arrival][1:4]
    if stand is not None:
        start = stand[:3]
        table = mem.read(warps.POINTERS + 4 * scene.area_index, 4)
        for k, value in enumerate(stand):
            mem.write(table + warps.RECORD * arrival + 2 * k, 2, round(value) & 0xFFFF)
    world.add_player()
    for at in range(0, 0x98, 4):
        mem.write(event_preview.CAMERA_BLOCK + at, 4, 0)
    cpu.call(event_preview.CAMERA_INIT, (), sp=actor_sim.STACK)
    for _ in range(SETTLE):
        world._run_player()
        if COLLISION:
            cpu.call(COLLISION, (actor_sim.PLAYER,), sp=actor_sim.STACK)
        cpu.call(event_preview.CAMERA_UPDATE, (), sp=actor_sim.STACK)

    def point(at):
        return tuple(struct.unpack('<h', struct.pack('<H', mem.read(at + 4 * k + 2, 2)))[0] for k in range(3))

    eye, focus, tomba = map(
        point, (event_preview.CAMERA_EYE, event_preview.CAMERA_FOCUS, actor_sim.PLAYER + 0x2C)
    )
    if math.dist(tomba, start) > WALK:
        tomba = start
    return eye, focus, tomba
