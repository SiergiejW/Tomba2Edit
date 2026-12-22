"""Responsive level picker. Decode the disc's stills before rendering missing shots."""
import math
from pathlib import Path
import struct

import numpy as np
from PyQt6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (QDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QStyledItemDelegate, QStyle, QVBoxLayout)

from formats.geometry.mdat import exportMDAT
from formats.images.img_viewer import chunk_bounds
from game import town_clone
from game.level_run import EXPERIMENTAL_STOPPED, NATIVE_STOPPED, versions_for
from gui.i18n import label, tr as _tr
from gui.level.level_scene import PURIFIED_CHUNKS, PURIFIED_OFFSET, room_entries
from psx.vram_viewer import decode_vram_bytes, vram_texels


STILLS = {5: 0x24, 8: 0x25, 10: 0x26, 11: 0x27, 12: 0x28}
# Two indexed stills from the ending. The snowy ranch (A04) and its
# summit (A05) are separate levels. Only the summit has this state.
STOPPED = {9: 0, 10: 1}
AREA_TITLES = {0: "Town of the Fishermen", 1: "Large Mine Underground", 2: "Coal Mining Town",
               4: "Kujara Ranch", 5: "Kujara Ranch Summit",
               6: "Donglin Forest", 7: "Circus Village", 8: "Water Temple"}


def rgb(words):
    return np.stack([((words >> bit) & 31)*255//31 for bit in (0, 5, 10)], -1).astype('uint8')


def still(vram, column, row, palette):
    words = np.frombuffer(vram, '<u2').reshape(512, 1024)
    indices = words[row:row+240, 576+column*160:736+column*160].view('uint8')
    colors = words[palette, 640:896]
    if np.unique(colors).size < 16 or not indices.any():
        return None
    return rgb(colors[indices[:, 40:280]])


def render_room(model, vram, size=192, yaw=.52):
    """Small CPU z-buffer for MDAT levels with no matching cinematic still."""
    verts = np.asarray(model['vertices'], float)
    faces = np.asarray(model['faces'], int)
    if not len(faces):
        return None
    # Orthographic three-quarter view. Crop around the populated part of the map.
    pitch = .48
    c, s, a, b = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    points = verts @ np.array([[c, 0, s], [-b*s, -a, b*c], [-a*s, b, a*c]]).T
    xy = points[:, :2]
    low, high = np.percentile(xy, [8, 92], axis=0)
    xy = (xy-(low+high)/2) * (size/max(1, max(high-low))) + size/2
    uv = np.array(model['texture_coords']) * [4096, 512]
    tint = np.array(model['vertex_colors'], float)
    cluts = np.array([info[1]//2 for info in model['texture_info']])
    indices = vram_texels(vram)
    words = np.frombuffer(vram, '<u2')
    image = np.empty((size*size, 3), 'uint8')
    image[:] = np.repeat(np.linspace([69, 108, 151], [207, 209, 195], size), size, axis=0)
    depth = np.full(size*size, -np.inf)
    corners = xy[faces]
    lo = corners.min(1).clip(0, size).astype(int)
    hi = np.ceil(corners.max(1)).clip(0, size).astype(int)
    counts = (hi-lo).prod(1)
    # Bound temporary arrays even for a wall that fills the entire view.
    offsets = counts.cumsum()
    for block in np.unique(offsets//100000):
        rows = np.flatnonzero(offsets//100000 == block)
        f = np.repeat(rows, counts[rows])
        if not len(f):
            continue
        rel = np.arange(len(f)) - np.repeat((offsets-counts)[rows], counts[rows]) + offsets[rows[0]]-counts[rows[0]]
        y, x = np.divmod(rel, hi[f, 0]-lo[f, 0])
        x += lo[f, 0]
        y += lo[f, 1]
        p, q, r = corners[f].transpose(1, 0, 2)
        def cross(u, v):
            return u[:, 0]*v[:, 1] - u[:, 1]*v[:, 0]
        d = np.stack([x+.5, y+.5], 1)-p
        det = cross(q-p, r-p)
        det[abs(det)<1e-8] = np.nan
        u, v = cross(d, r-p)/det, cross(q-p, d)/det
        ok = (u >= 0) & (v >= 0) & (u+v <= 1)
        weights = np.stack((1-u-v, u, v), 1)[ok]
        ids = faces[f[ok]]
        pixels = (y*size+x)[ok]
        z = (weights*points[ids, 2]).sum(1)
        tx, ty = np.einsum('ij,ijk->ik', weights, uv[ids]).astype(int).T
        colors = words[cluts[f[ok]] + indices[ty, tx]]
        visible = colors != 0
        np.maximum.at(depth, pixels[visible], z[visible])
        keep = visible & (z == depth[pixels])
        light = np.einsum('ij,ijk->ik', weights[keep], tint[ids[keep]])
        image[pixels[keep]] = np.clip(rgb(colors[keep])*light*1.14, 0, 255)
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
            return decode_vram_bytes(stream.read(end-start))

    def shot(self, chunk, stopped):
        if chunk == 0x0D:
            # A09 is the transition itself. Use both stills for that scene.
            memory = self.vram(0x19)
            if memory:
                shots = [still(memory, c, 0, 252+2*c) for c in (0, 1)]
                if all(frame is not None for frame in shots):
                    data = np.vstack([frame[60:180] for frame in shots])
                    return QImage(data.tobytes(), 240, 240, 720, QImage.Format.Format_RGB888).copy()
        if chunk-4 in EXPERIMENTAL_STOPPED:
            stopped = False  # The overlay does not grey its world palettes.
        source = chunk-PURIFIED_OFFSET if chunk in PURIFIED_CHUNKS else chunk
        data = None
        movie = 0x19 if stopped and source in STOPPED else STILLS.get(source)
        if movie:
            if movie not in self.stills:
                self.stills[movie] = self.vram(movie)
            memory = self.stills[movie]
            if memory:
                if movie == 0x19:
                    col = STOPPED[source]
                    data = still(memory, col, 0, 252+2*col)
                else:
                    col = int(chunk != source)
                    data = still(memory, col, 256, 510+col)
        if data is None:
            if chunk not in self.images:
                rooms = room_entries(self.idx, self.dat, chunk)
                memory = self.vram(chunk)
                if memory and rooms:
                    self.images[chunk] = render_room(
                        exportMDAT(rooms[0][0], self.dat), memory, yaw=-2.62 if chunk == 4 else .52)
            data = self.images.get(chunk)
        if data is None:
            return QImage()
        h, w, _ = data.shape
        shot = QImage(data.tobytes(), w, h, w*3, QImage.Format.Format_RGB888).copy()
        return shot.convertToFormat(QImage.Format.Format_Grayscale8) if stopped else shot


class Results(QObject):
    ready = pyqtSignal(int, QImage)


class Loader(QRunnable):
    def __init__(self, idx, dat, jobs):
        super().__init__()
        self.source = Thumbnails(idx, dat)
        self.jobs = jobs
        self.results = Results()
        self.cancelled = False

    def run(self):
        for row, chunk, stopped in self.jobs:
            if self.cancelled:
                return
            try:
                shot = self.source.shot(chunk, stopped)
            except (OSError, ValueError, IndexError, struct.error, OverflowError) as error:
                print(f'AREA_{chunk:02X} thumbnail: {error}')
                continue
            if not shot.isNull():
                self.results.ready.emit(row, shot)


class TileDelegate(QStyledItemDelegate):
    """Reserve the caption height even when the first row has a short name."""

    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect.adjusted(4, 3, -4, -3)
        selected = option.state & QStyle.StateFlag.State_Selected
        palette = option.palette
        if selected:
            painter.fillRect(rect, palette.highlight())
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, palette.alternateBase())
        painter.setPen((palette.highlightedText() if selected else palette.text()).color())
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon.paint(painter, rect.center().x()-80, rect.top()+5, 160, 160)
        text = rect.adjusted(4, 170, -4, 0)
        painter.setClipRect(text)
        flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        painter.drawText(text, flags, index.data())
        painter.restore()


def level_choices(areas, build, clone_area=None):
    """The gallery, level loader and test run use the same (DAT chunk, game version)."""
    def original(chunk):
        return chunk-PURIFIED_OFFSET if chunk in PURIFIED_CHUNKS else chunk

    levels = {}
    for chunk in sorted(areas, key=original):
        name = areas[chunk]
        if chunk in PURIFIED_CHUNKS:
            levels[chunk, 1] = name
            continue
        clone = chunk == town_clone.CHUNK and clone_area is not None
        area = clone_area if clone else chunk-4
        allowed = versions_for(area, build or 'us-retail')
        levels[chunk, 0] = name
        if clone and 1 in allowed:
            levels[chunk, 1] = name + "\n" + _tr("Uncursed")
        forced = build == 'us-retail' and not clone and area in EXPERIMENTAL_STOPPED
        if 2 in allowed and (area in NATIVE_STOPPED or forced):
            title = name if clone else label(AREA_TITLES[area])
            levels[chunk, 2] = title + "\n" + _tr("Time stopped")
            if forced:
                levels[chunk, 2] += " (" + _tr("Experimental") + ")"
    return levels


class LevelBrowser(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.setWindowTitle(_tr("Browse levels…"))
        self.resize(1040, 740)
        layout = QVBoxLayout(self)
        search = QLineEdit()
        search.setPlaceholderText(_tr("Filter levels…"))
        layout.addWidget(search)
        grid = self.grid = QListWidget()
        grid.setViewMode(grid.ViewMode.IconMode)
        grid.setResizeMode(grid.ResizeMode.Adjust)
        grid.setMovement(grid.Movement.Static)
        grid.setIconSize(QSize(160, 160))
        grid.setGridSize(QSize(196, 176+grid.fontMetrics().height()*4))
        grid.setItemDelegate(TileDelegate(grid))
        grid.setMouseTracking(True)
        grid.setWordWrap(True)
        grid.setUniformItemSizes(True)
        grid.setVerticalScrollMode(grid.ScrollMode.ScrollPerPixel)
        layout.addWidget(grid)
        layout.addWidget(QLabel(_tr("Double-click a level to open it.")))
        grid.itemActivated.connect(lambda _: self.accept())
        search.textChanged.connect(self.filter)
        jobs = []
        cache = panel._level_thumbnails
        self.cache = cache
        placeholder = QPixmap(160, 160)
        placeholder.fill(grid.palette().alternateBase().color())
        for key, name in panel.levels.items():
            chunk, version = key
            item = QListWidgetItem(QIcon(placeholder), name, grid)
            tip = f"AREA_{chunk:02X} · {name}"
            if version == 2 and chunk-4 in EXPERIMENTAL_STOPPED:
                tip += "\n" + _tr("Forced time stop. Some effects and characters may remain active.")
            item.setToolTip(tip)
            item.setData(Qt.ItemDataRole.UserRole, key)
            if key in cache:
                self.display(grid.count()-1, cache[key])
            else:
                jobs.append((grid.count()-1, chunk, version == 2))
            if key == (panel.chunk, panel.level_version):
                grid.setCurrentItem(item)
        self.loader = Loader(panel.idx_path, panel.dat_path, jobs)
        self.loader.results.ready.connect(self.display)
        QThreadPool.globalInstance().start(self.loader)

    def done(self, result):
        self.loader.cancelled = True
        super().done(result)

    def filter(self, text):
        for i in range(self.grid.count()):
            item = self.grid.item(i)
            item.setHidden(text.casefold() not in item.toolTip().casefold())

    def display(self, row, image):
        item = self.grid.item(row)
        self.cache[tuple(item.data(Qt.ItemDataRole.UserRole))] = image
        item.setIcon(QIcon(QPixmap.fromImage(image)))


def browse(panel):
    dialog = LevelBrowser(panel)
    accepted = dialog.exec()
    item = dialog.grid.currentItem()
    dialog.deleteLater()
    if not accepted or item is None or item.isHidden():
        return
    chunk, version = item.data(Qt.ItemDataRole.UserRole)
    same = chunk == panel.chunk
    panel.load_area(chunk, version=version, keep_camera=same,
                    keep_view=panel.view_box.currentData() if same else None)
