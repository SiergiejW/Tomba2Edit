"""Compare the active target with the motion that will actually fit its slots."""

import json
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStyle,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from formats.animation import blender_clip, clip_edit, sequences
from formats.animation.anmp_parser import parse_anmp
from formats.animation.anmp_skeleton import pose_transforms
from formats.models.smst_viewer import SMSTViewer
from gui.i18n import tr as _tr


def combo():
    box = QComboBox()
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(14)
    box.setMaxVisibleItems(24)
    return box


class PoseRange(QWidget):
    def __init__(self, changed):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.first, self.last = QSpinBox(), QSpinBox()
        for name, box in ((_tr("First pose"), self.first), (_tr("Last pose"), self.last)):
            row.addWidget(QLabel(name))
            row.addWidget(box)
            box.valueChanged.connect(changed)

    def set_frames(self, frames, first, last):
        self.frames = frames
        for box, value in ((self.first, first), (self.last, last)):
            box.blockSignals(True)
            box.setRange(0, len(frames) - 1)
            box.setValue(value)
            box.blockSignals(False)

    def clip(self):
        start = self.first.value()
        self.last.blockSignals(True)
        self.last.setMinimum(start)
        self.last.blockSignals(False)
        return clip_edit.raw_clip(self.frames[start : self.last.value() + 1])


class ClipDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle(_tr("Replace animation…"))
        self.resize(1140, 760)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.sources = list(owner.list_sources()) if owner.list_sources else []
        self.original = owner._frames_by_id
        self.target_bank = owner.bank_box.currentData()
        self.mapping = []
        self.source_frames = {}
        self.changes = {}
        outer = QVBoxLayout(self)
        body = QHBoxLayout()
        outer.addLayout(body, 1)
        comparison = QGridLayout()
        body.addLayout(comparison, 1)
        self.views = []
        for title in (_tr("Current animation"), _tr("Replacement preview")):
            column = QVBoxLayout()
            index = len(self.views)
            comparison.addLayout(column, 0, index)
            comparison.setColumnStretch(index, 1)
            column.addWidget(QLabel("<b>" + title + "</b>"))
            form = QFormLayout()
            if not self.views:
                column.addLayout(form)
                form.addRow(_tr("Target animation"), QLabel(owner.clip_box.currentText()))
                self.target_range = PoseRange(self.rebuild)
                start = max(0, owner.frames_table.currentRow())
                self.target_range.set_frames(owner.anmp.frames, start, start)
                self.target_range.setVisible(owner._clip is None)
                column.addWidget(self.target_range)
                export = QPushButton(_tr("Export for Blender…"))
                export.clicked.connect(self.export)
                column.addWidget(export)
            else:
                self.files = combo()
                self.files.setEditable(True)
                self.files.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                self.files.completer().setFilterMode(Qt.MatchFlag.MatchContains)
                self.files.addItem(_tr("Current animation"))
                for label, _, _ in self.sources:
                    self.files.addItem(label)
                self.files.currentIndexChanged.connect(self.load_source)
                row = QHBoxLayout()
                row.addWidget(self.files, 1)
                load = QPushButton(_tr("Import…"))
                load.clicked.connect(self.import_motion)
                row.addWidget(load)
                form.addRow(_tr("Source ANMP"), row)
                self.tables, self.clips = combo(), combo()
                self.tables.currentIndexChanged.connect(self.load_table)
                self.clips.currentIndexChanged.connect(self.rebuild)
                form.addRow(_tr("Source table"), self.tables)
                form.addRow(_tr("Source animation"), self.clips)
                column.addLayout(form)
                self.source_range = PoseRange(self.rebuild)
                column.addWidget(self.source_range)
            column.addStretch()
            v = SMSTViewer(self)
            self.views.append(v)
            v.toolbar.hide()
            v.stats_label.hide()
            v.controls_label.hide()
            v.spread_action.setChecked(False)
            base = owner.viewer
            v.pose_first_group = base.pose_first_group
            v.pose_spares = dict(base.pose_spares)
            v.model_data = base.model_data
            v.hidden_groups = set(base.hidden_groups)
            v.set_vram(base.vram_raw_bytes, base.vram_qimage)
            v.prepare_buffers()
            v.frame_model()
            comparison.addWidget(v, 1, index)
        comparison.setRowStretch(1, 1)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumWidth(255)
        self.scroll.hide()
        body.addWidget(self.scroll)
        self.note = QLabel()
        self.note.setWordWrap(True)
        outer.addWidget(self.note)
        options = QHBoxLayout()
        outer.addLayout(options)
        self.keep_root = QCheckBox(_tr("Keep target root motion"))
        self.keep_root.toggled.connect(self.rebuild)
        options.addWidget(self.keep_root)
        self.protect = QCheckBox(_tr("Keep shared poses"))
        self.protect.toggled.connect(self.rebuild)
        options.addWidget(self.protect)
        options.addStretch()
        toggle = QPushButton(_tr("Bone mapping"))
        toggle.setCheckable(True)
        toggle.toggled.connect(self.scroll.setVisible)
        options.addWidget(toggle)
        transport = QHBoxLayout()
        outer.addLayout(transport)
        self.play = QPushButton(_tr("Play"))
        self.play.setCheckable(True)
        self.playing(False)
        self.play.toggled.connect(self.playing)
        self.loop = QCheckBox(_tr("Loop"))
        self.loop.setChecked(True)
        self.timeline = QSlider(Qt.Orientation.Horizontal)
        self.timeline.valueChanged.connect(self.show_tick)
        self.counter = QLabel()
        for widget in (self.play, self.loop, self.timeline, self.counter):
            transport.addWidget(widget)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        buttons.addStretch()
        self.apply = QPushButton(_tr("Apply animation"))
        self.apply.clicked.connect(self.commit)
        cancel = QPushButton(_tr("Cancel"))
        cancel.clicked.connect(self.reject)
        for button in (self.apply, cancel):
            buttons.addWidget(button)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.load_source(0)

    def load_source(self, index):
        self.play.setChecked(False)
        if index < 0:
            return
        if index == 0:
            self.fill(self.owner.anmp.frames, self.owner._banks, current=True)
            return
        try:
            _, address, read = self.sources[index - 1]
            data, sources, path, resource_id = read()
            anmp = parse_anmp(data, address)
            banks = self.owner.animation_banks(anmp, sources, path, resource_id)
            self.fill(anmp.frames, banks)
        except (OSError, ValueError, IndexError) as error:
            self.files.setCurrentIndex(0)
            QMessageBox.warning(self, _tr("Animation"), str(error))

    def fill(self, frames, banks, current=False, imported=None):
        self.source_frames = {f.index: f for f in frames}
        self.source_range.set_frames(frames, 0, len(frames) - 1)
        self.tables.blockSignals(True)
        self.tables.clear()
        for bank in banks:
            self.tables.addItem(bank.label, bank)
        if not banks:
            self.tables.addItem(_tr("Raw poses"))
        if current:
            self.tables.setCurrentIndex(max(0, self.owner.bank_box.currentIndex()))
        if imported:
            self.tables.setItemText(0, _tr("Edited animation"))
        self.tables.setEnabled(len(banks) > 1)
        self.tables.blockSignals(False)
        self.source_count = max(f.limb_count for f in frames)
        self.target_count = max(f.limb_count for f in self.original.values())
        self.mapping = []
        panel = QWidget()
        form = QFormLayout(panel)
        form.addRow(QLabel(_tr("Target bone")), QLabel(_tr("Source bone")))
        for i in range(self.target_count):
            box = QComboBox()
            box.addItem(_tr("Keep original"), None)
            for j in range(self.source_count):
                box.addItem(str(j), j)
            if i < self.source_count:
                box.setCurrentIndex(i + 1)
            name = self.owner._hierarchy[i][0] if i < len(self.owner._hierarchy) else ""
            form.addRow(f"{i}  {name}", box)
            box.currentIndexChanged.connect(self.rebuild)
            self.mapping.append(box)
        self.scroll.setWidget(panel)
        self.load_table(self.tables.currentIndex(), current, imported)

    def load_table(self, index, current=False, imported=None):
        bank = self.tables.itemData(index)
        box = self.clips
        box.blockSignals(True)
        box.clear()
        box.addItem(_tr("Raw poses"))
        if imported:
            box.addItem(_tr("Edited animation"), imported)
        elif bank:
            for c in bank.clips:
                box.addItem(f"0x{c.id:02X}  {c.name}  ·  {c.duration} t", c)
        box.setCurrentIndex(self.owner.clip_box.currentIndex() if current else int(box.count() > 1))
        if current and not self.owner._clip:
            self.source_range.first.blockSignals(True)
            self.source_range.last.blockSignals(True)
            self.source_range.first.setValue(self.target_range.first.value())
            self.source_range.last.setValue(self.target_range.last.value())
            self.source_range.first.blockSignals(False)
            self.source_range.last.blockSignals(False)
        box.blockSignals(False)
        self.rebuild()

    def rebuild(self):
        self.play.setChecked(False)
        self.target = self.owner._clip or self.target_range.clip()
        source = self.clips.currentData()
        self.source_range.setVisible(source is None)
        source = source or self.source_range.clip()
        occupied = {s.pose for s in self.target.steps}
        shared = clip_edit.shared(self.target_bank, self.target, occupied)
        locked = set().union(*shared.values()) if self.protect.isChecked() else set()
        self.protect.setEnabled(bool(shared))
        self.apply.setEnabled(False)
        self.changes = {}
        notes = []
        if not self.target_bank or not self.target_bank.verified:
            notes.append(_tr("Unverified NPC table. Other animations may share these poses."))
        if self.tables.currentData() and not self.tables.currentData().verified:
            notes.append(_tr("Candidate: NPC association unverified. "))
        n = max(self.source_frames[s.pose].limb_count for s in source.steps)
        m = max(self.original[s.pose].limb_count for s in self.target.steps)
        if len(occupied) < len(self.target.steps) and self.target.starts != source.starts:
            notes.append(
                _tr(
                    "The source is sampled at the target's key times. Repeated poses use their first occurrence."
                )
            )
        if n != m:
            notes.append(
                _tr("The source has {0} limbs. The target has {1}. Check bone mapping.").format(n, m)
            )
        try:
            self.changes = clip_edit.fit(
                self.target,
                self.original,
                source,
                self.source_frames,
                [box.currentData() for box in self.mapping],
                self.keep_root.isChecked(),
                locked,
            )
            self.affected = clip_edit.shared(self.target_bank, self.target, set(self.changes))
            if self.affected:
                names = ", ".join(f"0x{i:02X}" for i in self.affected)
                notes.append(_tr("Shared poses") + " · " + names)
            notes.append(
                _tr("Only the selected poses will be written. Timing and events are preserved.")
                if self.changes
                else _tr("No animation changes.")
            )
            self.apply.setEnabled(bool(self.changes and self.owner.stage_clip))
        except ValueError as error:
            notes.append(str(error))
        if not self.owner.stage_clip:
            notes.append(_tr("Open a project to apply changes."))
        self.note.setText("\n".join(notes))
        self.previews = (self.original, {**self.original, **self.changes})
        self.scales = [sequences.scale_states(self.target, fs) for fs in self.previews]
        self.timeline.setRange(0, self.target.duration - 1)
        self.show_tick(self.timeline.value())

    def show_tick(self, tick):
        row, _, _ = self.target.sample(tick)
        self.counter.setText(f"{tick+1} / {self.target.duration}")
        owner = self.owner
        for view, frames, scales in zip(self.views, self.previews, self.scales):
            turns, move = clip_edit.sample(self.target, frames, tick)
            transforms = pose_transforms(
                turns,
                move,
                owner._hierarchy,
                owner._pivots,
                scales=scales[row],
                inherit_scales=owner._inherit_scales,
            )
            view.set_pose(transforms, owner._pivots)

    def playing(self, enabled):
        self.play.setText(_tr("Pause") if enabled else _tr("Play"))
        self.play.setIcon(
            self.style().standardIcon(
                QStyle.StandardPixmap.SP_MediaPause if enabled else QStyle.StandardPixmap.SP_MediaPlay
            )
        )
        if enabled:
            if self.timeline.value() == self.timeline.maximum():
                self.timeline.setValue(0)
            self.timer.start(round(1000 / self.owner._tick_rate))
        else:
            self.timer.stop()

    def advance(self):
        tick = self.timeline.value() + 1
        if tick >= self.target.duration:
            if not self.loop.isChecked():
                self.play.setChecked(False)
                return
            tick = self.target.starts[self.target.loop_start or 0]
        self.timeline.setValue(tick)

    def import_motion(self):
        self.play.setChecked(False)
        name, _ = QFileDialog.getOpenFileName(
            self, _tr("Import animation"), "", "ANMP / JSON (*.anmp *.bin *.json)"
        )
        if not name:
            return
        try:
            data = Path(name).read_bytes()
            if name.lower().endswith(".json"):
                clip, frames = clip_edit.read_motion(json.loads(data))
                frames = list(frames.values())
            else:
                frames = parse_anmp(data).frames
                clip = None
        except (OSError, ValueError, TypeError, RecursionError) as error:
            QMessageBox.warning(self, _tr("Import animation"), str(error))
            return
        self.files.setCurrentIndex(-1)
        self.files.setEditText(Path(name).name)
        self.fill(frames, [], imported=clip)

    def export(self):
        self.play.setChecked(False)
        name, _ = QFileDialog.getSaveFileName(
            self, _tr("Export animation"), "ANMP.py", "Blender (*.py);;JSON (*.json)"
        )
        if name:
            try:
                if name.lower().endswith(".json"):
                    obj = clip_edit.motion(self.target, self.original)
                    Path(name).write_text(json.dumps(obj, indent=2), encoding='utf8')
                else:
                    blender_clip.write_script(name, self.owner, self.target, self.original)
                    QMessageBox.information(
                        self,
                        _tr("Export for Blender…"),
                        _tr(
                            "In Blender, open the script in Scripting and run it. Edit rotations at the original keys, then use N → ANMP → Export edited clip. Import the JSON here."
                        ),
                    )
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, _tr("Export animation"), str(error))

    def commit(self):
        self.play.setChecked(False)
        if self.affected:
            text = _tr("This will also change the following animations sharing poses")
            text += "\n" + ", ".join(f"0x{i:02X}" for i in self.affected)
            if (
                QMessageBox.question(
                    self, _tr("Shared poses"), text, defaultButton=QMessageBox.StandardButton.No
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        try:
            if self.owner.read_blob() != self.owner._blob:
                raise ValueError(_tr("Pose layout changed. Reopen the animation."))
            blob = clip_edit.encode(self.owner._blob, self.changes)
            self.owner.stage_clip(blob)
            self.owner.update_animation(blob)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, _tr("Apply animation"), str(error))
            return
        self.accept()
