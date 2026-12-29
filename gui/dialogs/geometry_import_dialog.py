"""Asks which objects to import, where they go and where their textures come from.

A model exported from this program keeps its textures. One from elsewhere needs its own, and an OBJ
from Blender does not contain packed images. The dialog shows what it found for every material and
lets the user choose another (formats/blender/obj_textures.py).
"""

from dataclasses import replace
import math
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QLineF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from formats.blender.obj_exchange import MATERIAL, ExchangeError, read_obj, shades, _key
from formats.blender.obj_placement import bounds, fit, place, subdivide
from formats.blender.obj_textures import Source, discover, merged, open_source, own_images, untextured
from gui.i18n import tr as _tr
from gui.i18n import N_
from gui.widgets.camera_controls import (
    FIELD_OF_VIEW,
    CameraControls,
    CameraEventMixin,
    scene_of,
    view_rotation,
)

GLTF = ('.glb', '.gltf')
# (key, label, file filter for the ones that need a file)
TEXTURE_MODES = (
    ('auto', N_('Automatic (recommended)'), None),
    (
        'images',
        N_("Images from a selected file…"),
        N_('Images inside a model, or named by an MTL (*.glb *.gltf *.mtl)'),
    ),
    (
        'vram',
        N_('Exact copy from the source game’s VRAM dump…'),
        N_('Raw VRAM dump (*.vram *.bin *.raw);;All files (*)'),
    ),
    ('flat', N_('No textures: plain material colours'), None),
)


def load(path):
    """(faces with the file's own positions and 0..1 colours, is a glTF)."""
    if Path(path).suffix.lower() in GLTF:
        from formats.blender.gltf_import import read_gltf

        return read_gltf(path, colors=tuple), True
    return read_obj(path, scale=1, raw_positions=True, colors=tuple), False


def edges(faces):
    """Every edge of `faces` once, as (n, 2, 3)."""
    ends = {
        (a, b) if a <= b else (b, a)
        for f in faces
        for a, b in zip(map(tuple, f.vertices), (*map(tuple, f.vertices[1:]), tuple(f.vertices[0])))
    }
    return np.array(sorted(ends), dtype=np.float64).reshape(-1, 2, 3)


class PlacementPreview(CameraEventMixin, QWidget):
    """The import and what it replaces as lines, driven by the camera every 3D view has."""

    adding = False
    VIEWS = ((-40.0, 25.0), (0.0, 89.0), (0.0, 0.0))  # overview, top, front: heading and pitch

    def __init__(self, target, parent=None):
        super().__init__(parent)
        self.selected, self._faces, self._lines = '', [], None
        self._target = edges(target)
        self.setMinimumSize(440, 320)
        self.camera_controls = CameraControls(self)
        self.camera_controls.orbit_view = True
        self.camera_controls.orbit_centre = lambda: self.centre
        self.centre = None

    @property
    def faces(self):
        return self._faces

    @faces.setter
    def faces(self, faces):
        self._faces, self._lines = faces, None

    def show_view(self, index=None):
        """Show everything, from one of VIEWS or from the current camera direction. Without a view
        the camera only moves if the content is outside the visible area.
        """
        camera = self.camera_controls
        scene = scene_of(
            np.concatenate(
                [
                    self._target.reshape(-1, 3),
                    *(np.asarray(f.vertices, dtype=np.float64) for f in self._faces),
                ]
            )
        )
        if scene is not None and (
            index is not None
            or self.centre is None
            or not 0.6 < scene[1] / camera.scene_extent < 1.6
            or math.dist(scene[0], self.centre) > camera.scene_extent * 0.5
        ):
            self.centre = scene[0]
            camera.frame(
                *scene,
                *(self.VIEWS[index] if index is not None else (camera.camera_angle_h, camera.camera_angle_v)),
                margin=2.2,
            )
        self.update()

    def project(self, lines):
        """Edges as the camera sees them, [(x1, y1, x2, y2)], cut at the lens."""
        camera = self.camera_controls
        seen = (lines + (camera.camera_x, camera.camera_y, camera.camera_z)) @ view_rotation(
            camera.camera_angle_h, camera.camera_angle_v
        ).T
        near = camera.scene_extent * 0.001
        depth = -seen[:, :, 2]
        seen, depth = seen[(depth > near).any(axis=1)], depth[(depth > near).any(axis=1)]
        a, b = seen[:, 0], seen[:, 1]
        for this, other, own, far in ((a, b, depth[:, 0], depth[:, 1]), (b, a, depth[:, 1], depth[:, 0])):
            cut = own < near
            this[cut] += (other[cut] - this[cut]) * ((near - own[cut]) / (far[cut] - own[cut]))[:, None]
        zoom = self.height() / 2 / math.tan(math.radians(FIELD_OF_VIEW) / 2)
        flat = [
            (self.width() / 2 - p[:, 0] / p[:, 2] * zoom, self.height() / 2 + p[:, 1] / p[:, 2] * zoom)
            for p in (a, b)
        ]
        return np.stack([*flat[0], *flat[1]], axis=1).tolist()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#18212b'))
        if self._lines is None or self._lines[0] != self.selected:
            self._lines = (
                self.selected,
                edges([f for f in self._faces if f.object != self.selected]),
                edges([f for f in self._faces if f.object == self.selected]),
            )
        for lines, color, width in (
            (self._target, '#455361', 0.5),
            (self._lines[1], '#43bcd0', 0.8),
            (self._lines[2], '#ffbe55', 1.7),
        ):
            painter.setPen(QPen(QColor(color), width))
            painter.drawLines([QLineF(*line) for line in self.project(lines)])
        painter.setPen(QColor('#e6edf3'))
        painter.drawText(
            12,
            22,
            (
                _tr('Gray: the level   Cyan: new geometry   Orange: selected object')
                if self.adding
                else _tr('Gray: original target   Cyan: import   Orange: selected Blender object')
            ),
        )
        painter.drawText(
            self.rect().adjusted(12, 0, -12, -8),
            Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight,
            _tr('Middle-drag: orbit | Shift + middle: pan | Scroll: zoom'),
        )


class GeometryImportDialog(QDialog):
    def __init__(
        self,
        path,
        target,
        kind,
        part,
        prepare,
        parent=None,
        cell_size=640,
        probe=None,
        at=None,
        room=None,
        title=None,
    ):
        """`room`: the faces join the target instead of replacing it, with this many bytes to spare,
        and stand at `at` to begin with."""
        super().__init__(parent)
        self.at, self.room = at, room
        self.setWindowTitle(
            _tr('Import model - choose objects, placement and textures')
            if room is None
            else title or _tr('Add geometry - choose objects, placement and textures')
        )
        self.resize(1100, 820)
        self.path = Path(path)
        self.target = target
        self.prepare = prepare
        self.prepared = None
        # probe(faces) -> game.levels.frame_budget.Forecast: what these faces would
        # cost the game's frame buffer, known before anything slow is done.
        self.probe = probe
        self.frames = None
        self.kind = kind
        self.cell_size = cell_size or 640
        self.faces, self.linear = load(path)
        self.foreign = any(not MATERIAL.fullmatch(f.material) for f in self.faces)
        bounds(self.faces)
        self.objects = QListWidget()
        counts = {}
        for f in self.faces:
            counts[f.object] = counts.get(f.object, 0) + 1
        for name, count in counts.items():
            row = QListWidgetItem(_tr('{0} - {1:,} faces').format(name or "(unnamed)", count))
            row.setData(Qt.ItemDataRole.UserRole, name)
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(Qt.CheckState.Checked)
            self.objects.addItem(row)
        self.preview = PlacementPreview(target)
        self.preview.adding = room is not None
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.scale = self.number(0.000001, 1000000, 100, 6)
        self.yaw = self.number(-360, 360, 0, 2)
        self.offset = [self.number(-65536, 65536, 0, 3) for _ in range(3)]
        form = QFormLayout()
        form.addRow(_tr('Scale (game units per file unit)'), self.scale)
        form.addRow(_tr('Turn around vertical axis'), self.yaw)
        for a, spin in zip('XYZ', self.offset):
            form.addRow(_tr('Move {0}').format(a), spin)
        fit_button = QPushButton(
            _tr('Fit selected objects to target')
            if room is None
            else _tr("Place it at the centre of the view")
        )
        fit_button.clicked.connect(self.fit_target if room is None else self.stand)
        fit_button.setVisible(room is None or at is not None)
        reset = QPushButton(_tr('Keep exported placement'))
        reset.clicked.connect(self.reset_placement)
        only = QPushButton(_tr('Only highlighted object'))
        only.clicked.connect(self.only_highlighted)
        all_button = QPushButton(_tr('All objects'))
        all_button.clicked.connect(lambda: self.set_checked(None))
        select = QHBoxLayout()
        select.addWidget(only)
        select.addWidget(all_button)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel(_tr('Blender object names - click to highlight, tick to import')))
        left_layout.addWidget(self.objects, 1)
        left_layout.addLayout(select)
        left_layout.addLayout(form)
        left_layout.addWidget(fit_button)
        left_layout.addWidget(reset)
        left_layout.addWidget(self.material_box())
        views = QComboBox()
        views.addItems([_tr('3D overview'), _tr('Top (X/Z)'), _tr('Front (X/Y)')])
        views.currentIndexChanged.connect(self.change_view)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(views)
        right_layout.addWidget(self.preview, 1)
        right_layout.addWidget(self.summary)
        self.frames_hint = QLabel()
        self.frames_hint.setWordWrap(True)
        self.frames_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if probe:
            check = QPushButton(_tr('Check this selection against the game’s frame buffer'))
            check.clicked.connect(self.check_frames)
            self.frames_hint.setText(
                _tr(
                    "A level that is too large for the game’s frame buffer freezes the game. The "
                    "limit depends on how much is visible from one camera position, not on the "
                    "total number of faces. Check before importing."
                )
            )
            right_layout.addWidget(check)
            right_layout.addWidget(self.frames_hint)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([460, 640])
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            _tr('Import selected objects') if room is None else _tr('Add to the level')
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                _tr(
                    "The existing level is not changed. New geometry has no collision: Tomba "
                    "passes through it. Room for about {0:,} more faces."
                ).format(room // 44)
                if room is not None
                else (
                    _tr('Replaces the entire MDAT. Collision stays original.')
                    if kind == 'MDAT'
                    else _tr('Replaces SMST part {0} only. Other parts stay unchanged.').format(part)
                )
            )
        )
        layout.addWidget(splitter, 1)
        layout.addWidget(self.buttons)
        self.objects.itemChanged.connect(self.refresh)
        self.objects.currentRowChanged.connect(self.refresh)
        for spin in [self.scale, self.yaw, *self.offset]:
            spin.valueChanged.connect(self.refresh)
        self.objects.setCurrentRow(0)
        if at is not None:
            self.stand()
        self.refresh()
        self.preview.show_view(0)

    @staticmethod
    def number(low, high, value, decimals):
        spin = QDoubleSpinBox()
        spin.setDecimals(decimals)
        spin.setRange(low, high)
        spin.setValue(value)
        return spin

    # --- textures and colours ------------------------------------------

    def material_box(self):
        """The two choices a foreign model needs made, and what was found."""
        box = QGroupBox(_tr('Textures and vertex colours'))
        layout = QVBoxLayout(box)
        self.own = Source('images', self.path.name, images={}, origin='model')
        self.auto = self.own
        self.picked = {}
        self.texture_mode = 'auto'
        self.textures = QComboBox()
        self.choose = QPushButton(_tr('Choose file…'))
        if self.foreign:
            names = {f.material for f in self.faces if not MATERIAL.fullmatch(f.material)}
            self.own = Source('images', self.path.name, images=own_images(self.path), origin='model')
            self.auto = discover(self.path, names)
            for key, label, _filter in TEXTURE_MODES:
                self.textures.addItem(_tr(label), key)
        else:
            self.textures.addItem(_tr('Keep the target’s textures'), 'keep')
            self.textures.setEnabled(False)
        self.textures.activated.connect(self.texture_mode_picked)
        self.choose.clicked.connect(lambda: self.choose_file(self.texture_mode))
        self.choose.setVisible(False)
        row = QHBoxLayout()
        row.addWidget(QLabel(_tr('Textures')))
        row.addWidget(self.textures, 1)
        row.addWidget(self.choose)
        self.texture_hint = QLabel()
        self.texture_hint.setWordWrap(True)
        self.texture_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.room_hint = QLabel()
        self.room_hint.setWordWrap(True)
        self.shading = QComboBox()
        self.shading.addItem(_tr('Automatic (recommended)'), 'auto')
        self.shading.addItem(_tr("Ignore: same light on every face"), 'none')
        self.shading.currentIndexChanged.connect(self.refresh)
        shade_row = QHBoxLayout()
        shade_row.addWidget(QLabel(_tr('Vertex colours')))
        shade_row.addWidget(self.shading, 1)
        self.shading_hint = QLabel()
        self.shading_hint.setWordWrap(True)
        layout.addLayout(row)
        layout.addWidget(self.texture_hint)
        layout.addWidget(self.room_hint)
        layout.addLayout(shade_row)
        layout.addWidget(self.shading_hint)
        return box

    def room_report(self):
        if not self.foreign:
            return ''
        if self.room is not None:
            return _tr(
                "New textures use the level’s free video memory. If they do not all fit at full "
                "size, you are asked before any are made smaller."
            )
        return _tr(
            "New textures use the space of the replaced model’s textures. If they do not all fit "
            "at full size, you are asked before any are made smaller."
        )

    def texture_mode_picked(self, index):
        mode = self.textures.itemData(index)
        if mode in ('images', 'vram') and mode not in self.picked and not self.choose_file(mode):
            mode = self.texture_mode  # no file chosen: stay where we were
        self.texture_mode = mode
        self.textures.setCurrentIndex(self.textures.findData(mode))
        self.refresh()

    def choose_file(self, mode):
        """Ask for the file behind `mode`. False if the user backed out."""
        pattern = next(f for key, _label, f in TEXTURE_MODES if key == mode)
        path, _ = QFileDialog.getOpenFileName(
            self, _tr('Take textures from'), str(self.path.parent), _tr(pattern)
        )
        if not path:
            return False
        try:
            source = open_source(path, mode)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('That file cannot be used'), str(exc))
            return False
        self.picked[mode] = merged(self.own, source) if mode == 'images' else source
        self.refresh()
        return True

    def texture_source(self):
        """The Source of the current choice; None if a file is still needed."""
        if self.texture_mode == 'auto':
            return self.auto
        if self.texture_mode == 'flat':
            return Source('flat', images=self.own.images)
        return self.picked.get(self.texture_mode)

    def foreign_names(self, faces):
        return sorted({f.material for f in faces if not MATERIAL.fullmatch(f.material)})

    def texture_report(self, faces):
        names = self.foreign_names(faces)
        kept = len({f.material for f in faces}) - len(names)
        if not names:
            return _tr(
                "These are the target’s own materials. Its installed textures are kept, and "
                "unchanged geometry stays identical."
            )
        wanted = [n for n in names if not untextured(n)]
        source = self.texture_source()
        lead = _tr("{0} of the target’s own materials keep their textures. ").format(kept) if kept else ''
        if source is None:
            return lead + _tr('Choose the file to take the textures from.')
        if source.kind == 'flat':
            return lead + _tr(
                "{0} materials become plain colours. Their textures are not imported."
            ).format(len(names))
        found = source.textured(wanted)
        where = {
            'model': (
                _tr('inside {0}').format(source.label)
                if self.linear
                else _tr('named by the MTL of {0}').format(source.label)
            ),
            'beside': _tr("in {0}, found next to this file").format(source.label),
        }.get(source.origin, f'in {source.label}')
        if wanted and len(found) == len(wanted):
            text = _tr('Textures for all {0} textured materials are {1}.').format(len(wanted), where)
            if source.kind == 'vram':
                text = _tr(
                    'All {0} textured materials name a page and palette, read exactly from {1}.'
                ).format(len(wanted), source.label)
            if source.origin == 'beside':
                text += _tr(" Wrong file? Choose another one above.")
        elif found:
            missing = [n for n in wanted if n not in found]
            text = (
                _tr('Textures for {0} of {1} materials are {2}. Without one, and plain-coloured: ').format(
                    len(found), len(wanted), where
                )
                + ', '.join(missing[:4])
                + (_tr(' and {0} more.').format(len(missing) - 4) if len(missing) > 4 else '.')
            )
        elif not wanted:
            text = _tr('None of these {0} materials has a texture; they import as plain colours.').format(
                len(names)
            )
        elif self.texture_mode == 'auto':
            text = (
                _tr('No textures found. ')
                + (
                    _tr("This file has no images")
                    if self.linear
                    else _tr(
                        "This OBJ’s MTL has no image files (Blender does not export packed "
                        "images with an OBJ)"
                    )
                )
                + _tr(
                    " and no .glb or .vram next to it has these material names. Export glTF "
                    "(.glb) from Blender, which includes the images, or choose a source above."
                )
            )
        else:
            text = _tr('{0} has no texture for any of these {1} materials. Choose another file.').format(
                source.label, len(wanted)
            )
        return lead + text

    def shading_report(self, faces):
        corners = [c for f in faces for c in f.colors]
        coloured = sum(c is not None for c in corners)
        if self.shading.currentData() == 'none':
            return _tr("Every face has the same light; the file’s colours are not used.")
        if not coloured:
            return _tr("This file has no vertex colours, so every face has the same light. ") + (
                _tr('Give the mesh a colour attribute before exporting.')
                if self.linear
                else _tr(
                    "Blender only writes them to an OBJ if Colors is ticked under Geometry in "
                    "the export window. A glTF (.glb) export always includes them."
                )
            )
        some = (
            ''
            if coloured == len(corners)
            else _tr(" {0:,} corners have no colour and get the same light.").format(len(corners) - coloured)
        )
        if self.foreign:
            return (
                _tr("Vertex colours found. White is read as unshaded, as in exports from other "
                    "PS1 tools.") + some
            )
        return _tr("Vertex colours are imported as they were exported.") + some

    def shaded(self, faces):
        """Faces with the game's 0-15 colours instead of the file's."""
        if self.shading.currentData() == 'none':
            return [replace(f, colors=(None,) * len(f.colors)) for f in faces]
        scales = {own: shades(own, self.linear) for own in (True, False)}
        return [
            replace(
                f,
                colors=tuple(
                    c if c is None else scales[bool(MATERIAL.fullmatch(f.material))](c) for c in f.colors
                ),
            )
            for f in faces
        ]

    # --- objects and placement -----------------------------------------

    def chosen(self):
        names = {
            self.objects.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.objects.count())
            if self.objects.item(i).checkState() == Qt.CheckState.Checked
        }
        return [f for f in self.faces if f.object in names]

    def placed(self):
        return place(
            self.shaded(self.chosen()),
            self.scale.value(),
            self.yaw.value(),
            tuple(s.value() for s in self.offset),
        )

    def refresh(self, *_):
        faces = self.chosen()
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(faces))
        row = self.objects.currentItem()
        self.preview.selected = row.data(Qt.ItemDataRole.UserRole) if row else ''
        self.preview.faces = place(
            faces, self.scale.value(), self.yaw.value(), tuple(s.value() for s in self.offset), quantize=False
        )
        self.preview.show_view()
        self.choose.setVisible(self.texture_mode in ('images', 'vram'))
        self.texture_hint.setText(self.texture_report(faces))
        self.shading_hint.setText(self.shading_report(faces))
        self.room_hint.setText(self.room_report())
        self.room_hint.setVisible(self.foreign)
        if faces:
            lo, hi = bounds(self.preview.faces)
            quads = sum(len(f.vertices) == 4 for f in faces)
            self.summary.setText(
                _tr('{0} objects, {1:,} triangles and {2:,} quads. Highlighted: {3}.\n').format(
                    len({f.object for f in faces}),
                    len(faces) - quads,
                    quads,
                    self.preview.selected or "(unnamed)",
                )
                + _tr('Placed size X/Y/Z: ')
                + ', '.join(f'{hi[a]-lo[a]:,.1f}' for a in range(3))
                + _tr(' game units.\nFind the same object by name in Blender’s Outliner.')
                + (
                    _tr(
                        '\nGLB stores triangles: the quads above are reconstructed. Use OBJ to retain authored quad boundaries.'
                    )
                    if self.path.suffix.lower() in GLTF
                    else ''
                )
            )
        else:
            self.summary.setText(_tr('Tick at least one object to import.'))

    def change_view(self, index):
        self.preview.show_view(index)

    def fit_target(self):
        try:
            scale, offset = fit(self.chosen(), self.target, self.yaw.value())
        except ExchangeError:
            return
        for spin, value in zip([self.scale, *self.offset], [scale, *offset]):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.refresh()

    def stand(self):
        """The ticked objects with the middle of their underside at `at`."""
        try:
            lo, hi = bounds(place(self.chosen(), self.scale.value(), self.yaw.value(), quantize=False))
        except ExchangeError:
            return
        for spin, value in zip(
            self.offset,
            [self.at[0] - (lo[0] + hi[0]) / 2, self.at[1] - lo[1], self.at[2] - (lo[2] + hi[2]) / 2],
        ):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.refresh()

    def reset_placement(self):
        for spin, value in zip([self.scale, self.yaw, *self.offset], [100, 0, 0, 0, 0]):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.refresh()

    def set_checked(self, name):
        self.objects.blockSignals(True)
        for i in range(self.objects.count()):
            row = self.objects.item(i)
            row.setCheckState(
                Qt.CheckState.Checked
                if name is None or row.data(Qt.ItemDataRole.UserRole) == name
                else Qt.CheckState.Unchecked
            )
        self.objects.blockSignals(False)
        self.refresh()

    def only_highlighted(self):
        row = self.objects.currentItem()
        if row:
            self.set_checked(row.data(Qt.ItemDataRole.UserRole))

    def confirm_untextured(self, faces, source):
        """Importing without a single texture is asked about, not assumed."""
        wanted = [n for n in self.foreign_names(faces) if not untextured(n)]
        if not wanted or source.kind == 'flat' or source.textured(wanted):
            return True
        answer = QMessageBox.question(
            self,
            _tr('No textures for this model'),
            self.texture_report(faces) + _tr("\n\nImport it with plain colours?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def final_faces(self):
        """The chosen faces as they go to the game: placed, and for an MDAT cut to its cells."""
        faces = self.placed()
        if self.kind == 'MDAT':
            original = {_key(f, False) for f in self.target}
            faces = [
                part
                for face in faces
                for part in (
                    [face] if _key(face, False) in original else subdivide([face], 2 * self.cell_size)
                )
            ]
        return faces

    def check_frames(self, *_):
        """Forecast the frame buffer for the current selection; False if it could not be made."""
        self.frames = None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.frames = self.probe(self.final_faces())
        except (ValueError, OSError) as exc:
            self.frames_hint.setText(_tr('Not checked: {0}').format(exc))
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.frames_hint.setText(
            self.frames.text() if self.frames else _tr('Unchanged geometry: nothing to check.')
        )
        return True

    def accept(self):
        try:
            mode = 1 if self.foreign else 0
            source = self.texture_source() if self.foreign else None
            if self.foreign and source is None:
                QMessageBox.warning(
                    self,
                    _tr('Textures'),
                    _tr('Choose the file to take the textures from, or another way to texture the model.'),
                )
                return
            faces = self.final_faces()
            if self.foreign and not self.confirm_untextured(faces, source):
                return
            # Before the slow part, while the selection can still be changed.
            if self.probe and self.check_frames() and not self.confirm_frames(self.frames):
                return
            self.buttons.setEnabled(False)
            self.summary.setText(
                _tr('Checking geometry and packing textures. Large models can take a minute…')
            )
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
            try:
                self.prepared = self.prepare(faces, mode, source)
            finally:
                QApplication.restoreOverrideCursor()
                self.buttons.setEnabled(True)
        except (ValueError, OSError) as exc:
            self.refresh()
            QMessageBox.warning(self, _tr('Import needs adjustment'), str(exc))
            return
        if not self.confirm_shrunk():
            self.prepared = None
            self.refresh()
            return
        super().accept()

    def confirm_frames(self, frames):
        """A level too large for the frame buffer freezes the game, so a warning is shown before the
        import.
        """
        if frames is None or frames.safe:
            return True
        answer = QMessageBox.question(
            self,
            _tr("Too large for the game’s frame buffer"),
            frames.text()
            + _tr(
                "\n\nThe limit is not the model's total number of faces but the number visible "
                "from one camera position, together with everything else in that frame. To stay "
                "below it, go back and untick objects, or scale and move the model so that less "
                "of it is visible at once.\n\nYou can also import it unchanged: Build ROM will "
                "then offer the frame-buffer patch for MAIN.EXE.\n\nImport it unchanged?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_shrunk(self):
        """Nothing is written yet: textures that had to shrink are the user's call."""
        textures = self.prepared[1] if isinstance(self.prepared, tuple) and len(self.prepared) == 2 else None
        shrunk = textures['report']['shrunk'] if isinstance(textures, dict) else []
        if not shrunk:
            return True
        worst = min(shrunk, key=lambda s: int(s['scale'].split('/')[0]))
        answer = QMessageBox.question(
            self,
            _tr('Not all textures fit at full size'),
            _tr(
                "{0} of {1} texture regions do not fit this level’s VRAM at full size and would "
                "be made smaller, the largest change being from {2} to {3} texels.\n\nTo keep the "
                "full size, go back and "
            ).format(len(shrunk), textures['report']['rectangles'], worst['texels'], worst['became'])
            + _tr("untick objects you do not need.\n\nImport with the smaller textures?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
