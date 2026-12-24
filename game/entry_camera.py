"""The game's own camera where Tomba arrives: its area-entry and camera code, run for a few frames."""
import math
import struct
from pathlib import Path

from game import actor_sim, event_preview, game_build, level_run, warps

COLLISION = 0x8002288C      # f_PrepareTombaCollisionFrame
_BUILD = game_build.Addresses(globals(), main=("COLLISION",))
SETTLE = 60                 # frames until the camera has caught up with him
WALK = 1500                 # further from the entrance than this he did not walk: he fell or was moved


def shot(scene, arrival=0, stand=None):
    """(aim, heading, pitch, distance) in the views' axes and units, or None.

    `arrival` is a row of the area's entrance table; `stand` = (x, height, depth, flags) puts him
    somewhere else, `flags` being what such a row would hold."""
    try:
        return _shot(scene, arrival, stand)
    except (OSError, ValueError, struct.error, IndexError, actor_sim.EmuError):
        return None


def _shot(scene, arrival, stand):
    from gui.level.level_scene import view_point
    exe = Path(scene.exe_path).read_bytes()
    rows = level_run.arrivals_for(exe, scene.area_index)
    if not 0 <= arrival < len(rows):
        return None
    idx = getattr(scene, 'idx_path', None) or str(Path(scene.dat_path).with_name('TOMBA2.IDX'))
    world = actor_sim.World(scene.exe_path, scene.overlay_path, scene.dat_path, idx,
                            scene.chunk_index, scene.area_index)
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

    eye, focus, tomba = map(point, (event_preview.CAMERA_EYE, event_preview.CAMERA_FOCUS, actor_sim.PLAYER + 0x2C))
    if math.dist(tomba, start) > WALK:
        tomba = start
    eye, focus = view_point(eye), view_point(focus)
    ahead = [b - a for a, b in zip(eye, focus)]
    distance = math.hypot(*ahead)
    if distance < 1:
        return None
    return (tuple(v / 1000.0 for v in view_point(tomba)), math.degrees(math.atan2(ahead[0], -ahead[2])),
            math.degrees(math.asin(-ahead[1] / distance)), distance / 1000.0)
