"""Camera-driven preview of the US area overlays' MDAT cell lists."""

import math
from pathlib import Path

import numpy as np

from formats.level_drawmaps import visibility
from formats.models.smst_parser import read_smst_bytes
from game.builds import game_build
from game.levels import view_wedge
from game.objects import warps

# DAT_800A3F90 / DAT_800A3F94 in the area's grid collector. The town
# and Ranch collectors additionally select a profile by location.
REACH = (
    0x3700,
    0x5780,
    16000,
    16000,
    0x3700,
    0x5780,
    0x5780,
    0x4B00,
    16000,
    0,
    0x5000,
    0x5000,
    0x5000,
    0x5A00,
    0x6400,
    32000,
    0x2F80,
    0x2F80,
    0x2F80,
    0x2F80,
    0x2800,
    0x5780,
)
ANGLES = {1: 300, 2: 0x16C, 10: 0x25E, 11: 0x25E, 15: 0x25E}


def _mask(scene):
    offset, size = scene.by_id.get(9, (0, 0))
    if size != visibility.MASK_SIDE**2:
        return None
    try:
        raw = read_smst_bytes(scene.dat_path, scene.dat_start + offset, size)
    except OSError:
        return None
    return raw if len(raw) == size else None


class DrawmapPreview:
    def __init__(self, scene, model):
        self.area = scene.area_index
        self.chunk = scene.native_chunk
        self.mask = _mask(scene)
        self.angle = ANGLES.get(self.area, view_wedge.STOCK)
        if self.area == 0:
            try:
                self.angle = view_wedge.half_angle(scene.overlay_data)
            except view_wedge.WedgeError:
                pass
        self.anchors = []
        self.mine_regions = ()
        if self.area in (0, 1, 4, 5) and scene.exe_path:
            try:
                main = Path(scene.exe_path).read_bytes()
                if len(main) >= 2048:
                    self.anchors = [
                        (x, -y, z, flags & 127, arrival)
                        for arrival, x, y, z, flags, _ in warps.spawns(main, self.area)
                        if not flags & 0x800
                    ]
            except OSError:
                pass
        if self.chunk == 27:
            start = game_build.overlay_offset('A01', 0x801388BC)
            self.mine_regions = scene.overlay_data[start : start + 48] if start else ()

        self.grids = []
        self._pose = None
        boxes = []
        self.vertices = np.zeros(len(model['vertices']), np.uint8)
        self.faces = np.zeros(len(model['faces']), bool)
        self.key = None
        for instance in scene.instances:
            if instance.role != 'room':
                continue
            name, room = scene.rooms[instance.room]
            if not room.get('entries') or not room.get('drawmap'):
                continue
            nx, nz = room['drawmap']
            cells = {}
            v, f = instance.first_vertex, instance.first_face
            for entry in room['entries']:
                t, q = entry['tris'], entry['quads']
                end_v, end_f = v + 3 * t + 4 * q, f + t + 2 * q
                cells[entry['row'], entry['col']] = (slice(v, end_v), slice(f, end_f))
                v, f = end_v, end_f
            if (
                v != instance.first_vertex + instance.vertex_count
                or f != instance.first_face + instance.face_count
            ):
                continue  # never mask unrelated geometry on a modified layout
            masked = self.mask is not None and name == ('id 32' if self.chunk == 27 else 'id 8')
            self.grids.append((nx, nz, cells, masked, name))
            points = np.asarray(room['vertices'], dtype=float) / 1000
            for vertices, _ in cells.values():
                local = points[vertices.start - instance.first_vertex : vertices.stop - instance.first_vertex]
                if len(local):
                    boxes.append((local.min(0), local.max(0)))
        # Include a half-cell margin for thin ledges and gaps between faces.
        self._boxes = np.asarray(boxes).reshape(-1, 2, 3)
        self._boxes[:, 0] -= visibility.CELL / 2000
        self._boxes[:, 1] += visibility.CELL / 2000

    def _focus(self, eye, pivot):
        """Limit how far the virtual player is, without moving the editor's camera. Flying moves the
        point the camera orbits, sometimes far beyond the level. Up close the real point is used,
        and from outside the distance to the level is allowed for.
        """
        distance = math.dist(eye, pivot)
        lookahead = 3 * visibility.CELL / 1000
        if distance <= lookahead or not len(self._boxes):
            return pivot
        # Intersect the viewing ray with the occupied cells, not the
        # entire area's box (which may contain large empty spaces).
        direction = (np.asarray(pivot) - eye) / distance
        delta = self._boxes - eye
        times = delta / np.where(abs(direction) < 1e-10, 1e-10, direction)
        enter = np.minimum(times[:, 0], times[:, 1]).max(axis=1)
        leave = np.maximum(times[:, 0], times[:, 1]).min(axis=1)
        hits = enter[leave >= np.maximum(enter, 0.0)]
        if len(hits):
            limit = max(lookahead, hits.min() + visibility.CELL / 1000)
        else:
            gap = np.maximum(0.0, np.maximum(delta[:, 0], -delta[:, 1]))
            limit = np.linalg.norm(gap, axis=1).min() + lookahead
        if distance <= limit:
            return pivot
        return eye + direction * limit

    def _region(self, x, z, zone):
        if self.mask is None:
            return 0
        if self.chunk == 27:
            # A01 8012EE64 indexes the byte table with lbu -27(base+zone).
            return self.mine_regions[zone - 27] if 27 <= zone < 27 + len(self.mine_regions) else 0
        side = visibility.MASK_SIDE
        if 0 <= x < side * visibility.CELL and 0 <= z < side * visibility.CELL:
            return visibility.region_at(self.mask, x, z) << 4
        return 0  # free camera outside the map: use DRWA alone

    def update(self, camera):
        # Viewer X,Z are game Z,X. Heading zero looks down negative game X.
        eye = camera._eye()
        pivot = camera.orbit_pivot()
        pose = tuple(eye), tuple(pivot), camera.camera_angle_h, camera.camera_angle_v
        if pose == self._pose:
            return False
        self._pose = pose
        focus = self._focus(eye, pivot)
        x, z = round(focus[2] * 1000), round(focus[0] * 1000)
        ex, ez = round(eye[2] * 1000), round(eye[0] * 1000)
        yaw = round(1024 - camera.camera_angle_h * 4096 / 360) & 4095
        pitch = round(camera.camera_angle_v * 4096 / 360)
        zone, arrival = 0, 0
        if self.anchors:
            y = round(focus[1] * 1000)
            zone, arrival = min(
                self.anchors, key=lambda a: (a[0] - x) ** 2 + (a[1] - y) ** 2 + (a[2] - z) ** 2
            )[3:]
        region = self._region(x, z, zone)
        reach, angle = REACH[self.area], self.angle
        if self.area == 0:
            if zone == 1:
                if x > 0x2453 and yaw > 0xE00:
                    reach = 16000
            elif 4 <= zone <= 10:
                reach, angle = (0x2580 if region in (16, 32) else 0x2D00), 0x155
                if yaw > 0x800:
                    reach, angle = 0x3980, 0x13E
                    ex -= visibility._rsin(-yaw) * 640 >> 12
                    ez -= visibility._rcos(-yaw) * 640 >> 12
            else:
                reach = 0x3C00 if 17 <= zone <= 21 else 0x3200
        elif self.area == 4:
            if zone >= 44:
                reach, angle = 0x5000, 0x155
            elif self.chunk == 30:
                angle = 0x155
            elif ez < 0x1A90 or yaw > 0x3FF or focus[1] * 1000 > 0x257F:
                reach, angle = 0x1B80, 0x155
            else:
                reach = 0x3C00
        size = visibility.CELL
        # A whole-level frame can put the editor eye well outside the
        # game's reach. Preview the same heading from near the pivot then.
        distance = ((ex - x) ** 2 + (ez - z) ** 2) ** 0.5
        if distance > reach * 0.55:
            ratio = reach * 0.55 / distance
            ex, ez = round(x + (ex - x) * ratio), round(z + (ez - z) * ratio)
        elif distance < 2 * size:
            # At macro zoom the focus can coincide with the apex. Give
            # nearby cells the same room as in a third-person view.
            setback = 2 * size - distance
            ex -= round(visibility._rsin(-yaw) * setback / 4096)
            ez -= round(visibility._rcos(-yaw) * setback / 4096)
        if self.area == 3:
            ex, ez, size = ex + 32768, ez + 32768, 1024
        corners = visibility.triangle(ex, ez, yaw, pitch, reach, angle, size)
        key = corners, region, zone, arrival
        if key == self.key:
            return False
        self.key = key
        for nx, nz, cells, masked, name in self.grids:
            active = True
            if self.chunk == 27:
                active = (name == 'id 32') == (arrival >= 15)
            elif self.area in (4, 5):
                active = (name == 'id 19') == (zone >= 44 if self.area == 4 else 1 <= arrival <= 3)
            visible = set()
            if active:
                for cx, cz in visibility.scan(corners, nx, nz):
                    if (cx, cz) not in cells:
                        continue
                    if (
                        masked
                        and region
                        and max(cx, cz) < visibility.MASK_SIDE
                        and not self.mask[cz * visibility.MASK_SIDE + cx] & region
                    ):
                        continue
                    visible.add((cx, cz))
                    if len(visible) >= visibility.MAX_CELLS:
                        break
            for cell, (vertices, faces) in cells.items():
                hidden = cell not in visible
                self.vertices[vertices] = hidden
                self.faces[faces] = hidden
        return True
