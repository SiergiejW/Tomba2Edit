"""Level names and the thumbnail renderer. The editor only shows pictures from
icons/level_thumbnails; scripts/export_level_thumbnails.py writes them with this."""

import math
from pathlib import Path

import numpy as np
from PyQt6.QtGui import QImage

from formats.level_geometry.mdat import exportMDAT
from formats.textures.img_viewer import chunk_bounds
from game.levels import new_levels
from game.playtest.level_run import EXPERIMENTAL_STOPPED, NATIVE_STOPPED, versions_for
from gui.i18n import label, tr as _tr
from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.level.scene.files import room_entries, stopped_chunk
from psx.vram_viewer import decode_vram_bytes, vram_texels

STILLS = {5: 0x24, 8: 0x25, 10: 0x26, 11: 0x27, 12: 0x28}
# Two indexed stills from the ending, each with a gray palette (time stopped) and a coloured
# one after it (purified). The snowy ranch (A04) and its summit (A05) are separate levels.
STOPPED = {9: 0, 10: 1}
AREA_TITLES = {
    0: "Town of the Fishermen",
    1: "Large Mine Underground",
    2: "Coal Mining Town",
    4: "Kujara Ranch",
    5: "Kujara Ranch Summit",
    6: "Donglin Forest",
    7: "Circus Village",
    8: "Water Temple",
}


def rgb(words):
    return np.stack([((words >> bit) & 31) * 255 // 31 for bit in (0, 5, 10)], -1).astype('uint8')


def still(vram, column, row, palette):
    words = np.frombuffer(vram, '<u2').reshape(512, 1024)
    indices = words[row : row + 240, 576 + column * 160 : 736 + column * 160].view('uint8')
    colors = words[palette, 640:896]
    if np.unique(colors).size < 16 or not indices.any():
        return None
    return rgb(colors[indices[:, 40:280]])


def render_room(model, vram, size=192, yaw=0.52):
    """Small CPU z-buffer for MDAT levels with no matching cinematic still."""
    verts = np.asarray(model['vertices'], float)
    faces = np.asarray(model['faces'], int)
    if not len(faces):
        return None
    # Orthographic three-quarter view. Crop around the populated part of the map.
    pitch = 0.48
    c, s, a, b = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    points = verts @ np.array([[c, 0, s], [-b * s, -a, b * c], [-a * s, b, a * c]]).T
    xy = points[:, :2]
    low, high = np.percentile(xy, [8, 92], axis=0)
    xy = (xy - (low + high) / 2) * (size / max(1, max(high - low))) + size / 2
    uv = np.array(model['texture_coords']) * [4096, 512]
    tint = np.array(model['vertex_colors'], float)
    cluts = np.array([info[1] // 2 for info in model['texture_info']])
    indices = vram_texels(vram)
    words = np.frombuffer(vram, '<u2')
    image = np.empty((size * size, 3), 'uint8')
    image[:] = np.repeat(np.linspace([69, 108, 151], [207, 209, 195], size), size, axis=0)
    depth = np.full(size * size, -np.inf)
    corners = xy[faces]
    lo = corners.min(1).clip(0, size).astype(int)
    hi = np.ceil(corners.max(1)).clip(0, size).astype(int)
    counts = (hi - lo).prod(1)
    # Bound temporary arrays even for a wall that fills the entire view.
    offsets = counts.cumsum()
    for block in np.unique(offsets // 100000):
        rows = np.flatnonzero(offsets // 100000 == block)
        f = np.repeat(rows, counts[rows])
        if not len(f):
            continue
        rel = (
            np.arange(len(f))
            - np.repeat((offsets - counts)[rows], counts[rows])
            + offsets[rows[0]]
            - counts[rows[0]]
        )
        y, x = np.divmod(rel, hi[f, 0] - lo[f, 0])
        x += lo[f, 0]
        y += lo[f, 1]
        p, q, r = corners[f].transpose(1, 0, 2)

        def cross(u, v):
            return u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]

        d = np.stack([x + 0.5, y + 0.5], 1) - p
        det = cross(q - p, r - p)
        det[abs(det) < 1e-8] = np.nan
        u, v = cross(d, r - p) / det, cross(q - p, d) / det
        ok = (u >= 0) & (v >= 0) & (u + v <= 1)
        weights = np.stack((1 - u - v, u, v), 1)[ok]
        ids = faces[f[ok]]
        pixels = (y * size + x)[ok]
        z = (weights * points[ids, 2]).sum(1)
        tx, ty = np.einsum('ij,ijk->ik', weights, uv[ids]).astype(int).T
        colors = words[cluts[f[ok]] + indices[ty, tx]]
        visible = colors != 0
        np.maximum.at(depth, pixels[visible], z[visible])
        keep = visible & (z == depth[pixels])
        light = np.einsum('ij,ijk->ik', weights[keep], tint[ids[keep]])
        image[pixels[keep]] = np.clip(rgb(colors[keep]) * light * 1.14, 0, 255)
    return image.reshape(size, size, 3)


class Thumbnails:
    def __init__(self, idx, dat):
        self.idx, self.dat = idx, dat
        self.img = Path(dat).with_suffix('.IMG')
        self.images = {}
        self.stills = {}

    def vram(self, chunk):
        start, end = chunk_bounds(self.idx, chunk)
        if end <= start:
            return None
        with self.img.open('rb') as stream:
            stream.seek(start)
            return decode_vram_bytes(stream.read(end - start))

    def shot(self, chunk, stopped):
        if chunk == 0x0D:
            # A09 is the transition itself. Use both stills for that scene.
            memory = self.vram(0x19)
            if memory:
                shots = [still(memory, c, 0, 252 + 2 * c) for c in (0, 1)]
                if all(frame is not None for frame in shots):
                    data = np.vstack([frame[60:180] for frame in shots])
                    return QImage(data.tobytes(), 240, 240, 720, QImage.Format.Format_RGB888).copy()
        source = chunk - PURIFIED_OFFSET if chunk in PURIFIED_CHUNKS else chunk
        if stopped:
            chunk = stopped_chunk(chunk)  # time stops in the purified level
        data = None
        movie = 0x19 if source in STOPPED and chunk != source else STILLS.get(source)
        if movie:
            if movie not in self.stills:
                self.stills[movie] = self.vram(movie)
            memory = self.stills[movie]
            if memory:
                if movie == 0x19:
                    col = STOPPED[source]
                    data = still(memory, col, 0, 252 + 2 * col + (not stopped))
                else:
                    col = int(chunk != source)
                    data = still(memory, col, 256, 510 + col)
        if data is None:
            if chunk not in self.images:
                rooms = room_entries(self.idx, self.dat, chunk)
                memory = self.vram(chunk)
                if memory and rooms:
                    self.images[chunk] = render_room(
                        exportMDAT(rooms[0][0], self.dat), memory, yaw=-2.62 if chunk == 4 else 0.52
                    )
            data = self.images.get(chunk)
        if data is None:
            return QImage()
        h, w, _ = data.shape
        shot = QImage(data.tobytes(), w, h, w * 3, QImage.Format.Format_RGB888).copy()
        return shot.convertToFormat(QImage.Format.Format_Grayscale8) if stopped else shot


def made_version(level):
    """The game version used by a level that the project adds."""
    return 2 if level.stopped else int(level.purified)


def level_choices(areas, build, made=None, linked=None):
    """The gallery, level loader and test run use the same (DAT chunk, game version).

    `made` are the project's own levels, {chunk: new_levels.Level}, listed first; `linked` is the
    chunk of the older town clone, which has every version its template has."""
    made = made or {}

    def order(chunk):
        return (chunk < new_levels.FIRST, chunk - PURIFIED_OFFSET if chunk in PURIFIED_CHUNKS else chunk)

    levels = {}
    for chunk in sorted(areas, key=order):
        name = areas[chunk]
        if chunk in made and chunk != linked:
            levels[chunk, made_version(made[chunk])] = name
            continue
        if chunk in PURIFIED_CHUNKS:
            levels[chunk, 1] = name
            continue
        clone = chunk == linked
        area = made[chunk].area if clone else chunk - 4
        allowed = versions_for(area, build or 'us-retail')
        levels[chunk, 0] = name
        if clone and 1 in allowed:
            levels[chunk, 1] = name + "\n" + _tr("Uncursed")
        forced = not (build or '').endswith('-demo') and not clone and area in EXPERIMENTAL_STOPPED
        if 2 in allowed and (area in NATIVE_STOPPED or forced):
            title = name if clone else label(AREA_TITLES[area])
            levels[chunk, 2] = title + "\n" + _tr("Time stopped")
            if forced:
                levels[chunk, 2] += " (" + _tr("Experimental") + ")"
    return levels
