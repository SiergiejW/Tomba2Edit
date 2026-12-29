"""Play as another character: pick a body (from the disc or from Blender),
the skeleton it moves on, the costumes it replaces and how its bones map
onto Tomba's; watch his animations on it; install."""

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from formats.animation import game_rest, skeleton_tree
from formats.archive import repacker
from formats.blender.blend_export import PicturesMissing
from formats.blender import foreign
from game.characters import character_swap as cs
from gui.dialogs.import_worker import run_import
from gui.i18n import tr as _tr
from gui.i18n import N_
from game.characters import (
    band_cuts,
    body_import,
    body_parts,
    costume_originals,
    costumes,
    dress_colours,
    npc_swap,
)

KEEP_LABEL = N_("Keep the costume's own part")
ORIGINAL = "original"  # a costume row put back as the retail disc has it
PANTS_NAMES = (N_("Green pants"), N_("Blue pants"), N_("Red pants"))
HIDE_LABEL = N_("Hide")


@dataclass
class FileBody:
    """A body from an OBJ/GLB; cut onto a skeleton when one is chosen."""

    path: Path
    faces: list
    best: object  # the best-fitting Skeleton
    fits: dict  # skeleton name -> fit
    texture: object = None  # obj_textures.Source of its pictures
    flat: tuple = ()  # names of its parts that have no vertex colours
    shade: bool = False  # shade those like the skeleton's own body
    sharp: frozenset = frozenset()  # materials whose pictures keep more detail


class _Combo(QComboBox):
    """A choice in a scrolled column: the wheel scrolls the column, never the choice, and a long
    name does not widen it."""

    def __init__(self):
        super().__init__()
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)

    def wheelEvent(self, event):
        event.ignore()


class _WrapCheck(QCheckBox):
    """A tick whose text wraps to the width it is given."""

    def __init__(self, text):
        super().__init__(text)
        self._whole = text
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _wrapped(self, width):
        style = self.style()
        room = (
            width
            - style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, self)
            - style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing, None, self)
            - 8
        )
        metrics, lines = self.fontMetrics(), [""]
        for word in self._whole.split(" "):
            longer = f"{lines[-1]} {word}".strip()
            if lines[-1] and metrics.horizontalAdvance(longer) > room:
                lines.append(word)
            else:
                lines[-1] = longer
        return lines

    def heightForWidth(self, width):
        return max(20, len(self._wrapped(width)) * self.fontMetrics().lineSpacing() + 4)

    def minimumSizeHint(self):
        return QSize(200, 20)

    def sizeHint(self):
        return QSize(400, self.heightForWidth(400))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        text = "\n".join(self._wrapped(event.size().width()))
        if text != self.text():
            self.setText(text)


class _FullTable(QTableWidget):
    """A table with every row on show, as tall as the theme makes them: the column scrolls instead."""

    def __init__(self, rows, headers):
        super().__init__(rows, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.setStyleSheet("QTableView::item { padding: 0 6px; border: none; }")  # lists fill their rows
        for policy in (self.setVerticalScrollBarPolicy, self.setHorizontalScrollBarPolicy):
            policy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        row = max([24] + [self.cellWidget(r, 1).sizeHint().height() for r in range(self.rowCount())])
        self.verticalHeader().setMinimumSectionSize(row)
        self.verticalHeader().setDefaultSectionSize(row)
        around = self.height() - self.viewport().height()  # the header and the theme's frame
        if self.height() != around + row * self.rowCount():
            self.setFixedHeight(around + row * self.rowCount())


class CharacterSwapDialog(QDialog):
    def __init__(self, host, paths, sources, skeletons=(), originals=None):
        super().__init__(host)
        self.host = host
        self.originals = originals  # cs.Originals of the source disc, or None
        self.paths = paths
        self.sources = list(sources)
        self.skeletons = list(skeletons)
        self._cuts = {}
        self._setups = {}  # id(body) -> (skeleton index, bone keys)
        self._dressed = None  # id(body) the dress was ticked on: first to follow the pants
        self._dress_colours = {}  # pants item -> rgb
        self._resident = None
        self.installed = False
        self.setWindowTitle(_tr("Play as another character"))
        self.resize(1250, 780)

        self.exe = paths["exe"].read_bytes()
        self.dat = paths["dat"].read_bytes()
        self.idx = paths["idx"].read_bytes()
        self.trail = repacker.parse_idx_bytes(self.idx)[costumes.SYSTEM_CHUNK]["trail_ranges"]
        self.anmp, self.bank = cs.tomba_animations(self.exe, self.dat, self.idx)
        self._vram = {}
        self._frames = None
        self._tick = 0

        # --- body and skeleton ---
        self.source_box = _Combo()
        self.source_box.currentIndexChanged.connect(self._body_changed)
        self.skeleton_box = _Combo()
        self.skeleton_box.addItem(_tr("Its own (for a file: the best fit)"), None)
        for skeleton in self.skeletons:
            self.skeleton_box.addItem(skeleton.name, skeleton)
        self.skeleton_box.setToolTip(
            _tr(
                "The skeleton used by the body. Its bone lengths are written to MAIN.EXE. Any "
                "body can use any skeleton, for example a Blender edit of Tabby can use Tabby's."
            )
        )
        self.skeleton_box.currentIndexChanged.connect(self._source_changed)
        import_file = QPushButton(_tr("Import from Blender…"))
        import_file.setToolTip(
            _tr(
                "An OBJ or GLB of a whole character in its rest pose. Parts named part_NN are "
                "assigned to that bone, other parts to the bone with the nearest surface on the "
                "skeleton's original body."
            )
        )
        import_file.clicked.connect(self._import_file)
        export_file = QPushButton(_tr("Export for Blender…"))
        export_file.setToolTip(
            _tr("The body in its rest pose, one object per part, with its texture pages as PNGs.")
        )
        export_file.clicked.connect(self._export_file)
        variant = QPushButton(_tr("Make variant…"))
        variant.setToolTip(
            _tr(
                "A copy of this body changed in the same way as one costume into another, such "
                "as Pig Suit into Water Pig Suit: faces with the first costume's art get the "
                "matching art of the second."
            )
        )
        variant.clicked.connect(self._make_variant)
        self.shade_box = _WrapCheck(_tr("Shade the parts that have no vertex colours"))
        self.shade_box.setToolTip(
            _tr(
                "The game bakes light into vertex colours. Colours painted in Blender are kept. "
                "This only adds colours to parts without any, with the same light as on the "
                "skeleton's original body."
            )
        )
        self.shade_box.toggled.connect(self._shade_toggled)
        self.detail_box = _Combo()
        self.detail_box.addItem(_tr("Automatic (the finest that fits)"), None)
        for detail in body_import.DETAILS:
            self.detail_box.addItem(str(detail), detail)
        self.detail_box.setToolTip(
            _tr(
                "Texture resolution for pictures from a file, in texels per game unit. The "
                "game's characters have 0.2 to 0.7. Pictures with a higher resolution are scaled "
                "down; others are not changed."
            )
        )
        self.sharp_button = QPushButton(_tr("Keep sharp…"))
        self.sharp_button.setToolTip(
            _tr(
                "Select the pictures of this file that should have almost twice the resolution "
                "of the others, such as laces, buckles and prints. The others then get a little "
                "less."
            )
        )
        self.sharp_button.clicked.connect(self._pick_sharp)
        detail_row = QHBoxLayout()
        detail_row.addWidget(self.detail_box, 1)
        detail_row.addWidget(self.sharp_button)
        files = QHBoxLayout()
        files.addWidget(import_file)
        files.addWidget(export_file)
        files.addWidget(variant)
        self.area_box = _Combo()
        names = host._area_names() if hasattr(host, "_area_names") else {}
        for chunk in range(4, 26):
            if host.overlay_for_area(chunk):
                self.area_box.addItem(names.get(chunk, f"AREA_{chunk:02X}"), chunk)
        find = QPushButton(_tr("Find characters"))
        find.setToolTip(
            _tr("Run the area's code and list every character with a verified skeleton.")
        )
        find.clicked.connect(self._find_characters)
        find_all = QPushButton(_tr("Find in every area"))
        find_all.setToolTip(
            _tr(
                "Run the code of every area and list every character with a verified skeleton. "
                "This is slow."
            )
        )
        find_all.clicked.connect(self._find_all_characters)
        more = QHBoxLayout()
        more.addWidget(find)
        more.addWidget(find_all)
        self.source_note = QLabel()
        self.source_note.setWordWrap(True)

        # --- costumes ---
        # one row per costume; costumes sharing a bone table must all change,
        # with bodies on the same rig (a variant and its original are)
        sharing = {c.slot: [o.name for o in g if o is not c] for g in costumes.table_groups() for c in g}
        self.costumes = _FullTable(len(costumes.COSTUMES), [_tr("Costume"), _tr("Body")])
        for row, c in enumerate(costumes.COSTUMES):
            others = sharing[c.slot]
            item = _read_only(_tr(c.name) + (" *" if others else ""))
            item.setData(Qt.ItemDataRole.UserRole, [c.slot])
            if others:
                item.setToolTip(
                    _tr(
                        "Shares one skeleton in MAIN.EXE with {0}. Change them together and use "
                        "bodies with the same skeleton, such as a variant and its original."
                    ).format(', '.join(others))
                )
            self.costumes.setItem(row, 0, item)
            combo = _Combo()
            combo.addItem(_tr("Leave as is"), None)
            combo.addItem(_tr("Original (retail)"), ORIGINAL)
            combo.setItemData(
                1,
                _tr(
                    "The original costume from the retail disc: model, skeleton and art, read "
                    "from the original disc image."
                ),
                Qt.ItemDataRole.ToolTipRole,
            )
            self.costumes.setCellWidget(row, 1, combo)
        # other characters a body can replace (the outro's tuxedo Tomba)
        self.others = _FullTable(len(npc_swap.TUXEDO_TARGETS), [_tr("Character"), _tr("Body")])
        for row, t in enumerate(npc_swap.TUXEDO_TARGETS):
            item = _read_only(_tr('Outro: {0}').format(_tr(t.name)))
            item.setToolTip(
                _tr(
                    "The ending shows one of the two. Both use one skeleton, so give them bodies "
                    "with the same skeleton, such as a body and its recolour."
                )
            )
            self.others.setItem(row, 0, item)
            combo = _Combo()
            combo.addItem(_tr("Leave as is"), None)
            combo.addItem(_tr("Original (retail)"), ORIGINAL)
            self.others.setCellWidget(row, 1, combo)
        everyone = QPushButton(_tr("Give every costume this body"))
        everyone.clicked.connect(self._assign_all)
        self.tomba_too = _WrapCheck(
            _tr("Tomba replaces Tabby wherever she appears " "(intro, last pig boss, petrified, outro)")
        )
        self._tomba = self._capture_tomba()
        self.tomba_too.setEnabled(self._tomba is not None)
        self.tomba_too.setToolTip(
            _tr(
                "Tomba's body on every Tabby model, with her bone tables set to his lengths and "
                "his art copied to those areas. The petrified model gets stone palettes based on "
                "her own, and in the intro's vortex scene he has his open-mouth head."
            )
            if self._tomba is not None
            else _tr(
                "This project has replaced Tomba; his original model and art come from the original "
                "disc image, which was not found."
            )
        )
        self.tabby_back = _WrapCheck(_tr("Restore Tabby where Tomba replaced her"))
        self.tabby_back.setToolTip(
            _tr(
                "Her models, bone tables and art in the intro, the last pig boss area and the "
                "outro, from the original disc image."
            )
        )
        retail_tabby = originals is None or host.npc_targets_retail(originals)
        self.tabby_back.setEnabled(originals is not None and not retail_tabby)
        self.tabby_back.toggled.connect(lambda on: on and self.tomba_too.setChecked(False))
        self.tomba_too.toggled.connect(lambda on: on and self.tabby_back.setChecked(False))
        costumes_note = QLabel(
            _tr(
                "Each costume can have its own body, for example plain Tabby on most of them and "
                "a Blender edit on the Pig Suits. A body based on an installed one only needs "
                "VRAM for the changed textures. Abilities stay with each costume."
            )
        )
        costumes_note.setWordWrap(True)

        # --- bones ---
        self.bones = _FullTable(17, [_tr("Tomba's bone"), _tr("Becomes")])
        for bone in range(17):
            label = _read_only(f"{bone}  {_tr(costumes.BONE_NAMES[bone], 'bone')}")
            self.bones.setItem(bone, 0, label)
            combo = _Combo()
            combo.currentIndexChanged.connect(self._bones_edited)
            self.bones.setCellWidget(bone, 1, combo)
        self.merge = _WrapCheck(_tr("Attach unmapped parts (tails, ears…) to their parent bone"))
        self.merge.setChecked(True)
        self.merge.toggled.connect(self._bones_edited)
        self.dress = _WrapCheck(_tr("Dress follows the pants (green / blue / red, like Tomba's shorts)"))
        self.dress.setToolTip(
            _tr(
                "The palette used by most faces of this body's pelvis (a skirt or dress) becomes "
                "the pants palette, which the game changes when pants are equipped. Its colours "
                "are adjusted to each pants item by brightness; greys and whites stay. For the "
                "pants closest to its own colour it is not changed."
            )
        )
        self.dress.toggled.connect(self._dress_toggled)
        self.pants_buttons = []
        pants_row = QHBoxLayout()
        for k, label in enumerate(PANTS_NAMES):
            button = QPushButton(_tr('{0}: auto').format(_tr(label)))
            button.setToolTip(
                _tr(
                    "Click to pick the dress colour for these pants; right-click for automatic "
                    "(Tomba's shorts colour, or the dress's original one)."
                )
            )
            button.clicked.connect(lambda _c=False, k=k: self._pick_pants_colour(k))
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda _p, k=k: self._pick_pants_colour(k, auto=True))
            pants_row.addWidget(button)
            self.pants_buttons.append(button)

        left = QWidget()
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(_tr("Body"), self.source_box)
        form.addRow(_tr("Skeleton"), self.skeleton_box)
        form.addRow(_tr("From a file"), files)
        form.addRow("", self.shade_box)
        form.addRow(_tr("Texture detail"), detail_row)
        form.addRow(_tr("From an area"), self.area_box)
        form.addRow("", more)
        lay.addLayout(form)
        lay.addWidget(self.source_note)
        box = QGroupBox(_tr("Bone map of the body above"))
        bl = QVBoxLayout(box)
        bl.addWidget(self.merge)
        bl.addWidget(self.dress)
        bl.addWidget(QLabel(_tr("Dress colour with")))
        bl.addLayout(pants_row)
        bl.addWidget(self.bones)
        lay.addWidget(box)
        box = QGroupBox(_tr("The body of each costume"))
        bl = QVBoxLayout(box)
        bl.addWidget(self.costumes)
        bl.addWidget(everyone)
        bl.addWidget(self.tomba_too)
        bl.addWidget(self.tabby_back)
        bl.addWidget(costumes_note)
        lay.addWidget(box)
        box = QGroupBox(_tr("Other characters"))
        bl = QVBoxLayout(box)
        bl.addWidget(self.others)
        lay.addWidget(box)
        lay.addStretch(1)

        # --- preview ---
        from formats.models.smst_viewer import SMSTViewer

        self.viewer = SMSTViewer(self)
        self.preview_costume = QComboBox()
        for c in costumes.COSTUMES:
            self.preview_costume.addItem(_tr(c.name), c.slot)
        self.preview_costume.currentIndexChanged.connect(self._refresh_preview)
        self.clip_box = QComboBox()
        for clip in self.bank.clips:
            self.clip_box.addItem(f"0x{clip.id:02X}  {clip.name or ''}".rstrip(), clip.id)
        idle = self.clip_box.findData(2)
        self.clip_box.setCurrentIndex(max(idle, 0))
        self.clip_box.currentIndexChanged.connect(self._clip_changed)
        self.play = QCheckBox(_tr("Play", "animation preview"))
        self.play.setChecked(True)
        self.play.toggled.connect(lambda on: self.timer.start() if on and self._frames else self.timer.stop())
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._step)
        self.preview_note = QLabel()
        self.preview_note.setWordWrap(True)
        controls = QHBoxLayout()
        controls.addWidget(QLabel(_tr("Costume")))
        controls.addWidget(self.preview_costume)
        controls.addWidget(QLabel(_tr("Animation")))
        controls.addWidget(self.clip_box, 1)
        controls.addWidget(self.play)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(controls)
        rl.addWidget(self.viewer, 1)
        rl.addWidget(self.preview_note)

        split = QSplitter(Qt.Orientation.Horizontal)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(left)
        scroll.setMinimumWidth(left.minimumSizeHint().width() + scroll.verticalScrollBar().sizeHint().width())
        split.addWidget(scroll)
        split.addWidget(right)
        split.setSizes([500, 750])

        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(140)
        self.report.setPlaceholderText(_tr("Check finds the positions of all data without "
                                           "writing anything."))
        check = QPushButton(_tr("Check", "dry run button"))
        check.clicked.connect(lambda: self._prepare(install=False))
        self.apply_button = QPushButton(_tr("Install"))
        self.apply_button.setToolTip(_tr("Writes the working project's DAT, IDX, IMG and MAIN.EXE."))
        self.apply_button.clicked.connect(lambda: self._prepare(install=True))
        close = QPushButton(_tr("Close"))
        close.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(check)
        buttons.addWidget(self.apply_button)
        buttons.addWidget(close)

        layout = QVBoxLayout(self)
        layout.addWidget(split, 1)
        layout.addWidget(self.report)
        layout.addLayout(buttons)

        for source in self.sources:
            self._add_body(source, source.name)
        if not self.sources:
            self.source_note.setText(_tr("Import a body from Blender, or find characters in an area."))

    # --- state ------------------------------------------------------------

    def source(self):
        """The chosen body on the chosen skeleton, as one Source."""
        return self._resolve(self.source_box.currentData(), self.skeleton_box.currentData())

    def _resolve(self, body, skeleton, detail=None):
        if isinstance(body, FileBody):
            skeleton = skeleton or body.best
            key = (id(body), id(skeleton), body.shade, body.sharp, detail)
            if key not in self._cuts:
                self._cuts[key] = body_import.body_from_file(
                    body.path,
                    skeleton,
                    faces=body.faces,
                    texture_source=body.texture,
                    resident_art=self.resident_art(),
                    shade=body.shade,
                    detail=detail,
                    sharp=body.sharp,
                )
            return self._cuts[key]
        if body is None or skeleton is None:
            return body
        return costumes.on_skeleton(body, skeleton)

    def resident_art(self):
        if self._resident is None:
            self._resident = body_parts.resident(self.paths["idx"], self.paths["img"], self.paths["dat"])
            if self.originals is not None and self._resident[0] != self.originals.resident_vram:
                self._resident.retail = self.originals.resident()
        return self._resident

    def _need_originals(self, why):
        """The source disc's files, asking for the image if need be."""
        if self.originals is None:
            self.originals = self.host.swap_originals(ask=True)
        if self.originals is None:
            raise costumes.SwapError(_tr('{0} needs the original disc image.').format(why))
        return self.originals

    def _add_body(self, body, label):
        self.source_box.addItem(label, body)
        for table in (self.costumes, self.others):
            for row in range(table.rowCount()):
                table.cellWidget(row, 1).addItem(label, body)

    def npc_choices(self):
        """({NpcTarget: function of texture detail making its body},
        [NpcTarget put back]) from Other characters."""
        bodies, back = {}, []
        for row, t in enumerate(npc_swap.TUXEDO_TARGETS):
            body = self.others.cellWidget(row, 1).currentData()
            if body == ORIGINAL:
                self._need_originals(_tr("Putting a character back"))
                back.append(t)
            elif body is not None:
                bodies[t] = self._maker(body)
        return bodies, back

    def _maker(self, body):
        """The body on the skeleton chosen for it, as a function of texture
        detail - safe to call from the worker, it touches no widget."""
        skeleton = self.skeleton_box.itemData(self._setups.get(id(body), (0,))[0])
        return lambda detail=None: self._resolve(body, skeleton, detail)

    def details(self):
        chosen = self.detail_box.currentData()
        return body_import.DETAILS if chosen is None else (chosen,)

    def _assign_all(self):
        body = self.source_box.currentData()
        if body is None:
            return
        for row in range(self.costumes.rowCount()):
            combo = self.costumes.cellWidget(row, 1)
            combo.setCurrentIndex(max(combo.findData(body), 0))

    def assignments(self):
        """[(slots, body)] for every costume row given a body."""
        out = []
        for row in range(self.costumes.rowCount()):
            body = self.costumes.cellWidget(row, 1).currentData()
            if body is not None:
                out.append((self.costumes.item(row, 0).data(Qt.ItemDataRole.UserRole), body))
        return out

    def _save_setup(self):
        body = self.source_box.currentData()
        if body is None or self.bones.cellWidget(0, 1).count() == 0:
            return
        keys = [self.bones.cellWidget(b, 1).currentData() for b in range(17)]
        self._setups[id(body)] = (self.skeleton_box.currentIndex(), keys)

    def _plan(self, source, keys, merge, costume):
        if keys is None:
            plan = cs.default_plan(source, costume)
            plan.merge_extras = merge
            return plan
        return cs.Plan([_choice(k) for k in keys] + [(costumes.KEEP,)] * (costume.bones - 17), merge)

    def _body_changed(self):
        body = self.source_box.currentData()
        index, keys = self._setups.get(id(body), (0, None))
        self.skeleton_box.blockSignals(True)
        self.skeleton_box.setCurrentIndex(index)
        self.skeleton_box.blockSignals(False)
        flat = isinstance(body, FileBody) and bool(body.flat)
        self.shade_box.blockSignals(True)
        self.shade_box.setEnabled(flat)
        self.shade_box.setChecked(flat and body.shade)
        self.shade_box.blockSignals(False)
        self._show_sharp()
        self._source_changed(keys)

    def _shade_toggled(self, on):
        body = self.source_box.currentData()
        if isinstance(body, FileBody):
            body.shade = bool(on)
            self._source_changed(self._setups.get(id(body), (0, None))[1])

    def _pictures(self, body):
        """{material: (picture as an array, the objects using it)} of a file's body."""
        from formats.blender import obj_textures

        if not isinstance(body, FileBody) or getattr(body.texture, "kind", None) != "images":
            return {}
        index, out = obj_textures._index(body.texture.images or {}), {}
        for f in body.faces:
            if f.material not in out:
                entry = obj_textures._lookup(index, f.material)
                if not entry or entry.get("image") is None:
                    continue
                out[f.material] = (obj_textures._picture(f.material, entry), set())
            out[f.material][1].add(body_import.PART_NAME.sub("", f.object or "").strip())
        return out

    def _show_sharp(self):
        body = self.source_box.currentData()
        self.sharp_button.setEnabled(isinstance(body, FileBody))
        n = len(body.sharp) if isinstance(body, FileBody) else 0
        self.sharp_button.setText(_tr("Keep sharp…") if not n else _tr("Keep sharp ({0})…").format(n))

    def _pick_sharp(self):
        from PyQt6.QtGui import QIcon, QImage, QPainter, QPixmap
        from PyQt6.QtWidgets import QDialogButtonBox

        body = self.source_box.currentData()
        pictures = self._pictures(body)
        if not pictures:
            return
        box = QDialog(self)
        box.setWindowTitle(_tr("Keep sharp"))
        box.resize(460, 560)
        rows = QListWidget()
        rows.setIconSize(QSize(64, 64))
        for material, (picture, objects) in sorted(pictures.items()):
            h, w = picture.shape[:2]
            image = QImage(picture.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888)
            small = QPixmap.fromImage(image.copy()).scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio)
            icon = QPixmap(64, 64)  # one width, so the names line up
            icon.fill(Qt.GlobalColor.transparent)
            painter = QPainter(icon)
            painter.drawPixmap((64 - small.width()) // 2, (64 - small.height()) // 2, small)
            painter.end()
            item = QListWidgetItem(QIcon(icon), f"{material}  {w}x{h}\n{', '.join(sorted(objects))}")
            item.setData(Qt.ItemDataRole.UserRole, material)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if material in body.sharp else Qt.CheckState.Unchecked)
            rows.addItem(item)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        lay = QVBoxLayout(box)
        lay.addWidget(rows)
        lay.addWidget(buttons)
        if box.exec() != QDialog.DialogCode.Accepted:
            return
        items = [rows.item(i) for i in range(rows.count())]
        body.sharp = frozenset(
            i.data(Qt.ItemDataRole.UserRole) for i in items if i.checkState() == Qt.CheckState.Checked
        )
        self._show_sharp()
        self._source_changed(self._setups.get(id(body), (0, None))[1])

    def _dress_toggled(self, on):
        body = self.source_box.currentData()
        if body is None:
            return
        self._dressed = id(body) if on else None
        if on:
            try:
                clut = dress_colours.dress_palette(self.source())
                self.source_note.setText(
                    _tr(
                        "Dress palette: 0x{0:X} (the one its pelvis reads). Only one body's dress can follow the pants."
                    ).format(clut)
                )
            except Exception as error:
                self.source_note.setText(_tr('No dress palette found: {0}').format(error))

    def _pick_pants_colour(self, k, auto=False):
        from PyQt6.QtGui import QColor
        from PyQt6.QtWidgets import QColorDialog

        body = self.source_box.currentData()
        if body is None:
            return
        picked = self._dress_colours
        if auto:
            picked.pop(k, None)
        else:
            start = QColor(*picked[k]) if k in picked else QColor(255, 255, 255)
            colour = QColorDialog.getColor(
                start, self, _tr('Dress colour with {0}').format(_tr(PANTS_NAMES[k]).lower())
            )
            if not colour.isValid():
                return
            picked[k] = (colour.red(), colour.green(), colour.blue())
            if not self.dress.isChecked():
                self.dress.setChecked(True)
        self._show_pants_colours()

    def _show_pants_colours(self):
        picked = self._dress_colours
        for k, button in enumerate(self.pants_buttons):
            if k in picked:
                r, g, b = picked[k]
                button.setText(_tr('{0}: picked').format(_tr(PANTS_NAMES[k])))
                button.setStyleSheet(
                    f"background: rgb({r},{g},{b}); color: "
                    + ("black" if r * 0.299 + g * 0.587 + b * 0.114 > 140 else "white")
                )
            else:
                button.setText(_tr('{0}: auto').format(_tr(PANTS_NAMES[k])))
                button.setStyleSheet("")

    def _bones_edited(self, *_args):
        self._save_setup()
        self._refresh_preview()

    def _add_skeleton(self, skeleton):
        if any(s.bones == skeleton.bones for s in self.skeletons):
            return
        self.skeletons.append(skeleton)
        self.skeleton_box.addItem(skeleton.name, skeleton)

    def slots(self):
        return [slot for slots, _body in self.assignments() for slot in slots]

    def plan_for(self, costume):
        choices = [_choice(self.bones.cellWidget(b, 1).currentData()) for b in range(17)]
        choices += [(costumes.KEEP,)] * (costume.bones - 17)
        return cs.Plan(choices, self.merge.isChecked())

    def costume_parts(self, costume):
        start, end = self.trail[costume.slot]
        rows = skeleton_tree.read_table(self.exe, costumes.exe_at(costume.table), costume.bones)
        return self.dat[start:end], [tuple(r) for r in rows]

    # --- body -------------------------------------------------------------

    def _source_changed(self, keys=None):
        if not isinstance(keys, list):
            keys = None  # a signal's index, not saved keys
        try:
            source = self.source()
        except Exception as error:
            self.source_note.setText(_tr("This body cannot be used with that skeleton: {0}").format(error))
            return
        if source is None:
            return
        names = [n for n, _p in game_rest.hierarchy(source.bones)]
        default = cs.default_plan(source, costumes.COSTUMES[0])
        for bone in range(17):
            combo = self.bones.cellWidget(bone, 1)
            combo.blockSignals(True)
            combo.clear()
            for k, name in enumerate(names):
                combo.addItem(f"{source.name}: {k}  {name.replace('_', ' ')}", _key((costumes.SOURCE, k)))
            combo.addItem(_tr(KEEP_LABEL), _key((costumes.KEEP,)))
            combo.addItem(_tr(HIDE_LABEL), _key((costumes.EMPTY,)))
            wanted = keys[bone] if keys else _key(default.choices[bone])
            combo.setCurrentIndex(max(combo.findData(wanted), 0))
            combo.blockSignals(False)
        mapped = sum(1 for c in default.choices if c[0] == costumes.SOURCE)
        body = self.source_box.currentData()
        rig = ""
        if isinstance(body, FileBody):
            ranked = ", ".join(f"{n} {v:.1f}" for n, v in sorted(body.fits.items(), key=lambda i: i[1]))
            rig = _tr(' Fit (lower is closer): {0}.').format(ranked)
        self.source_note.setText(
            _tr(
                "{0}. {1} bones; {2} map onto Tomba's 17 automatically - check the table; every "
                "row can be changed.{3}"
            ).format(source.note, len(source.bones), mapped, rig)
        )
        self._save_setup()
        self._refresh_preview()

    def _find_characters(self):
        chunk = self.area_box.currentData()
        if chunk is None:
            return
        try:
            recipes, _rejected = self.host.npc_catalogue_recipes(chunk, self)
        except Exception as error:
            QMessageBox.warning(self, _tr("Find characters"), str(error))
            return
        added = self._add_recipes(recipes)
        self.source_note.setText(
            _tr('{0} character(s) added from {1}.').format(added, self.area_box.currentText())
        )
        if added:
            self.source_box.setCurrentIndex(self.source_box.count() - added)

    def _add_recipes(self, recipes):
        added = 0
        for recipe in recipes:
            source = costume_originals.from_recipe(recipe)
            if any(
                getattr(s, "model", None) == source.model and s.bones == source.bones for s in self.sources
            ):
                continue
            self.sources.append(source)
            self._add_body(source, source.name)
            self._add_skeleton(costumes.skeleton_of(source))
            added += 1
        return added

    def _find_all_characters(self):
        chunks = [self.area_box.itemData(i) for i in range(self.area_box.count())]
        try:
            found, failed = self.host.npc_catalogue_all(chunks, self)
        except Exception as error:
            QMessageBox.warning(self, _tr("Find characters"), str(error))
            return
        added = sum(self._add_recipes(recipes) for _chunk, recipes in found)
        note = _tr('{0} character(s) added from {1} area(s).').format(added, len(found))
        if failed:
            note += _tr(" Skipped: ") + "; ".join(f"AREA_{c:02X} ({e})" for c, e in failed) + "."
        self.source_note.setText(note)
        if added:
            self.source_box.setCurrentIndex(self.source_box.count() - added)

    def _import_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("A whole character from Blender"), "", foreign.file_filter()
        )
        if not path:
            return
        pictures = []
        try:

            def task(progress, cancelled):
                progress(
                    _tr("Reading the file")
                    + (_tr(" through Blender…") if Path(path).suffix.lower() not in foreign.NATIVE else "…")
                )
                faces, texture = body_import.read_body(path, pictures=pictures)
                if not self.skeletons:
                    raise costumes.SwapError(_tr("No skeleton to fit it to."))
                progress(_tr("Finding its original skeleton…"))
                fits = {s.name: body_import.fit(faces, s) for s in self.skeletons}
                best = min(self.skeletons, key=lambda s: fits[s.name])
                flat = sorted(
                    {
                        f"{body_import.PART_NAME.sub('', obj or '').strip()} ({material})".strip()
                        for obj, material in body_import.flat_parts(faces)[0]
                    }
                )
                body = FileBody(Path(path), faces, best, fits, texture, tuple(flat))
                progress(_tr("Cutting it onto the rig…"))
                body_import.body_from_file(
                    body.path, best, faces=faces, texture_source=texture, resident_art=self.resident_art()
                )  # errors now, not later
                return body

            while True:
                try:
                    body = run_import(task, self, reporting=True)
                    break
                except PicturesMissing as error:
                    more = self._ask_pictures(error)
                    if not more:
                        return
                    pictures += more
        except Exception as error:
            QMessageBox.warning(self, _tr("Import from Blender"), str(error))
            return
        if body.flat:
            body.shade = self._ask_shading(body)
        self.sources.append(body)
        self._add_body(body, f"{Path(path).name} (file)")
        self.skeleton_box.setCurrentIndex(0)
        self.source_box.setCurrentIndex(self.source_box.count() - 1)

    def _ask_pictures(self, error):
        """Asks for the pictures that a .blend only refers to: [paths], or [] to cancel."""
        box = QMessageBox(QMessageBox.Icon.Question, _tr("Import from Blender"), str(error), parent=self)
        folder = box.addButton(_tr("Choose folder…"), QMessageBox.ButtonRole.AcceptRole)
        files = box.addButton(_tr("Choose .zip, .blend or pictures…"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is folder:
            path = QFileDialog.getExistingDirectory(self, _tr("Folder with the pictures"))
            return [path] if path else []
        if box.clickedButton() is files:
            paths, _ = QFileDialog.getOpenFileNames(
                self,
                _tr("Where the pictures are"),
                "",
                _tr(
                    "Archives, Blender scenes and pictures (*.zip *.blend *.png *.tga *.bmp *.jpg *.jpeg *.tif *.tiff *.webp)"
                ),
            )
            return paths
        return []

    def _ask_shading(self, body):
        """Whether to shade the parts of a file that have no vertex colours."""
        names = "\n".join(f"  {n}" for n in body.flat[:12]) + ("\n  …" if len(body.flat) > 12 else "")
        box = QMessageBox(
            QMessageBox.Icon.Question,
            _tr("No vertex colours"),
            _tr(
                "These parts have no vertex colours, so the game would draw them flat, without "
                "any light or shadow:\n\n{0}\n\nFor the best result paint them in Blender (Vertex "
                "Paint: white does not change the texture, darker colours shade it) and import "
                "again. They can also be shaded automatically, like the skeleton's original "
                "body. Parts with colours are not changed."
            ).format(names),
            parent=self,
        )
        auto = box.addButton(_tr("Shade automatically"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(_tr("Leave them flat"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is auto

    def _capture_tomba(self):
        """The current Tomba (model and resident art), or None if he was replaced."""
        from dataclasses import replace

        body = body_parts.installed(self.exe, self.dat, self.idx, 0)
        if self.originals is not None and body.model != self.originals.costume_model(0):
            return self.originals.tomba()
        if [tuple(r) for r in body.bones] != costumes.TOMBA_ROWS:
            return None
        return replace(body, name="Tomba", chunk=None, vram=self.resident_art()[0])

    def _make_variant(self):
        from PyQt6.QtWidgets import QInputDialog

        try:
            source = self.source()
        except Exception as error:
            QMessageBox.warning(self, _tr("Make variant"), str(error))
            return
        if source is None:
            return
        pairs = []
        for group in costumes.table_groups():
            for a in group:
                for b in group:
                    if a is not b:
                        pairs.append((a, b))
        for a in costumes.COSTUMES:
            if a.slot != 0:
                pairs.append((costumes.COSTUMES[0], a))
        if self.originals is not None:  # only costumes with the same faces read as each other
            faces = {
                c.slot: len(band_cuts._uv_faces(self.originals.costume_model(c.slot)))
                for c in costumes.COSTUMES
            }
            pairs = [(a, b) for a, b in pairs if faces[a.slot] == faces[b.slot]]
        labels = [f"{a.name} -> {b.name}" for a, b in pairs]
        label, ok = QInputDialog.getItem(
            self, _tr("Make variant"), _tr("Change the body in the same way as:"), labels, 0, False
        )
        if not ok:
            return
        a, b = pairs[labels.index(label)]
        sa, ea = self.trail[a.slot]
        sb, eb = self.trail[b.slot]
        model_a, model_b, art = self.dat[sa:ea], self.dat[sb:eb], None
        o = self.originals
        try:
            if (
                o is not None
                or len(cs.smst_edit.bodies_of(model_a)) != len(cs.smst_edit.bodies_of(model_b))
                or model_a == model_b
            ):
                o = self._need_originals(_tr("Reading the original costumes"))
                model_a, model_b = o.costume_model(a.slot), o.costume_model(b.slot)
                if self.dat[sb:eb] != model_b:  # B's art may be gone from VRAM here
                    art = o.resident_vram
            made, moved = body_import.variant(
                source,
                model_a,
                model_b,
                name=f"{source.name} ({b.name})",
                art=art,
                resident=self.resident_art()[0] if art is not None else None,
            )
        except Exception as error:
            QMessageBox.warning(self, _tr("Make variant"), str(error))
            return
        self.sources.append(made)
        self._add_body(made, made.name)
        self.source_box.setCurrentIndex(self.source_box.count() - 1)
        self.source_note.setText(
            _tr("{0}: {1} face(s) changed. Assign it to a costume below.").format(made.name, moved)
        )

    def _export_file(self):
        source = self.source()
        if source is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, _tr("Export the body for Blender"), '{0}.obj'.format(source.name), "Wavefront OBJ (*.obj)"
        )
        if not path:
            return
        try:
            vram, _image = self._source_vram(source)
            body_import.export_body(path, source, vram)
        except Exception as error:
            QMessageBox.warning(self, _tr("Export for Blender"), str(error))
            return
        self.source_note.setText(
            _tr(
                "Exported {0}. Blender: import Wavefront, Forward -Z, Up Y. Edit, then export "
                "GLB (keeps the pictures) and use Import from Blender. Keep the part_NN object "
                "names, because they assign each part to its bone."
            ).format(Path(path).name)
        )

    # --- preview ----------------------------------------------------------

    def _source_vram(self, source):
        if source.vram is not None:
            from psx.vram_viewer import vram_index_image

            key = (id(source.vram), source.keep)
            if key not in self._vram:
                vram = cs.preview_vram(source, self.resident_art()[0]) if source.keep else bytes(source.vram)
                self._vram[key] = (bytes(vram), vram_index_image(bytes(vram)))
            return self._vram[key]
        chunk = source.chunk
        if chunk not in self._vram:
            from psx import vram_map
            from psx.vram_viewer import vram_index_image

            img = self.paths["img"].read_bytes()
            shards = vram_map.chunk_shards(str(self.paths["idx"]), str(self.paths["img"]))
            vram = vram_map.loaded_vram(shards, body_parts._vram_reader(self.idx, img), chunk)
            self._vram[chunk] = (bytes(vram), vram_index_image(bytes(vram)))
        return self._vram[chunk]

    def _clip_changed(self):
        self._refresh_preview(keep_view=True)

    def _refresh_preview(self, *_args, keep_view=False):
        try:
            source = self.source()
        except Exception:
            return
        if source is None or self.bones.cellWidget(0, 1).count() == 0:
            return
        costume = costumes.COSTUMES[self.preview_costume.currentData()]
        clip = next((c for c in self.bank.clips if c.id == self.clip_box.currentData()), None)
        try:
            model, rows = self.costume_parts(costume)
            blob, new_rows = cs.draft(source, costume, model, rows, self.plan_for(costume))
            result = cs.posed(blob, costume, new_rows, self.anmp, clip)
        except Exception as error:
            self.preview_note.setText(_tr('Cannot preview this: {0}').format(error))
            self.timer.stop()
            return
        vram, image = self._source_vram(source)
        self.viewer.set_vram(vram, image)
        first = self.viewer.model_data is None
        self.viewer.model_data = result["model"]
        self.viewer.hidden_groups = set(result["hidden"])
        self.viewer.pose_first_group = 0
        self.viewer.pose_spares = dict(result["spares"])
        self.viewer.prepare_buffers()
        self.viewer.set_pose(result["frames"][0], result["pivots"])
        if first or not keep_view:
            self.viewer.frame_model()
        self._frames, self._pivots, self._loop = result["frames"], result["pivots"], result["loop"]
        self._tick = 0
        self.preview_note.setText(
            _tr("{0}, {1} of {2} bytes. Until it is installed, the textures are shown as in "
                "{3}'s own area.").format(
                costume.name, len(blob), costumes.max_model(self.idx), source.name
            )
        )
        if self.play.isChecked() and len(self._frames) > 1:
            self.timer.start()

    def _step(self):
        if not self._frames:
            return
        self._tick += 1
        if self._tick >= len(self._frames):
            self._tick = self._loop if self._loop is not None else 0
        self.viewer.set_pose(self._frames[self._tick], self._pivots)

    # --- install ----------------------------------------------------------

    def _prepare(self, install):
        self._save_setup()
        assigned = self.assignments()
        try:
            npc_bodies, npc_back = self.npc_choices()
        except Exception as error:
            self.report.setPlainText(_tr("Not possible with these settings: {0}\n\nNothing was "
                                         "written.").format(error))
            return
        npc_only = not assigned and (
            self.tomba_too.isChecked() or self.tabby_back.isChecked() or npc_bodies or npc_back
        )
        if not assigned and not npc_only:
            self.report.setPlainText(
                _tr(
                    "No costume has a body yet - pick one in the Body column, "
                    "or use Give every costume this body."
                )
            )
            return
        merge, dressed = self.merge.isChecked(), self._dressed
        colours = dict(self._dress_colours) or None
        makers = {id(body): self._maker(body) for _group, body in assigned if body != ORIGINAL}

        def made(detail):
            """({slot: Source}, {slot: Plan}, bodies whose dress may follow the pants, first choice first)."""
            sources, plans, dress = {}, {}, []
            for group, body in assigned:
                if body == ORIGINAL:
                    for slot in group:
                        sources[slot] = self.originals.costume(slot)
                        plans[slot] = cs.default_plan(sources[slot], costumes.COSTUMES[slot])
                    continue
                source = makers[id(body)](detail)
                _index, keys = self._setups.get(id(body), (0, None))
                if dressed is not None and not any(source is d for d in dress):
                    dress.insert(0 if id(body) == dressed else len(dress), source)
                for slot in group:
                    sources[slot] = source
                    plans[slot] = self._plan(source, keys, merge, costumes.COSTUMES[slot])
            return sources, plans, dress

        try:
            if any(body == ORIGINAL for _group, body in assigned):
                self._need_originals(_tr("Putting a costume back"))
            sources = made(None)[0]
        except Exception as error:
            self.report.setPlainText(_tr("Not possible with these settings: {0}\n\nNothing was "
                                         "written.").format(error))
            return
        paths = self.paths
        slots = list(sources)
        names = sorted({s.name for s in sources.values()})
        details = self.details()
        from_file = any(isinstance(body, FileBody) for _group, body in assigned)
        retail_exe = self.originals.exe if self.originals is not None else None
        costume_art = (
            [self.originals.costume_model(s) for s in range(len(costumes.COSTUMES))]
            if self.originals is not None
            else ()
        )

        def task(progress, cancelled):
            def attempt(detail):
                sources, plans, dress = made(detail)
                return cs.prepare(
                    paths["exe"],
                    paths["dat"],
                    paths["idx"],
                    paths["img"],
                    sources,
                    slots,
                    plans,
                    progress=progress,
                    dress=dress,
                    dress_colours=colours,
                    retail_exe=retail_exe,
                    costume_art=costume_art,
                )

            if not from_file:
                return attempt(None)
            done, detail = body_import.finest_fit(attempt, details, progress)
            done.report += "\n" + _tr('Texture detail: {0}.').format(detail)
            return done

        prepared = None
        if not npc_only:
            try:
                prepared = run_import(task, self, reporting=True)
            except Exception as error:
                self.report.setPlainText(
                    _tr("Not possible with these settings: {0}\n\nNothing was written.").format(error)
                )
                return
            self.report.setPlainText(prepared.report)
        else:
            self.report.setPlainText(_tr("No costume changes, only the characters selected "
                                         "elsewhere."))
        if not install:
            if npc_bodies and prepared is None:
                try:
                    self.report.setPlainText(self.host.check_npc_bodies(npc_bodies, details))
                except Exception as error:
                    self.report.setPlainText(
                        _tr("Not possible with these settings: {0}\n\nNothing was written.").format(error)
                    )
            return
        npc = (
            _tr(
                "Tomba then replaces Tabby in the intro, the last pig boss area and the outro "
                "(SOP.BIN, A0F.BIN, A0L.BIN are rewritten too).\n\n"
            )
            if self.tomba_too.isChecked()
            else (
                _tr(
                    "Tabby is then put back in the intro, the last pig boss area and the outro, as the "
                    "retail disc has her.\n\n"
                )
                if self.tabby_back.isChecked()
                else ""
            )
        )
        if npc_bodies or npc_back:
            npc += (
                "".join(f"{_tr(t.name)} <- {_tr(make().name)}\n" for t, make in npc_bodies.items())
                + "".join(_tr("{0}: original restored\n").format(_tr(t.name)) for t in npc_back)
                + "\n"
            )
        head = (
            _tr(
                '{0} replace {1} costume(s) in the working project:\n\n{2}\n\nTOMBA2.DAT, .IDX, .IMG and MAIN.EXE are rewritten.\n\n'
            ).format(', '.join(names), len(slots), prepared.report)
            if prepared is not None
            else ""
        )
        answer = QMessageBox.question(
            self, _tr("Install?"), head + npc + _tr("Save the project afterwards to keep the "
                                                    "changes.")
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.host.install_character_swap(
                prepared,
                npc_source=self._tomba if self.tomba_too.isChecked() else None,
                npc_restore=self.tabby_back.isChecked(),
                npc_bodies=npc_bodies,
                npc_back=npc_back,
                details=details,
            )
        except Exception as error:
            QMessageBox.critical(self, _tr("Install failed"), _tr('Nothing was kept:\n\n{0}').format(error))
            return
        self.installed = True
        self.accept()


def _read_only(text):
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


# Qt hands tuples back as lists, so a choice travels as a string.
def _key(choice):
    return ":".join(str(part) for part in choice)


def _choice(key):
    kind, _sep, bone = key.partition(":")
    return (kind, int(bone)) if bone else (kind,)
