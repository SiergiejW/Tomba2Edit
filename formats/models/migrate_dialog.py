"""Moves a model's textures to where every area that uses it can reach them.

A face points at an address in VRAM, and VRAM holds whatever the current area loaded. A model whose
art belongs to one level draws wrong in the others. The user chooses:

    which areas   the ones the model will be used in. Space counts as free only if none
                  of them writes there
    where         which page and where on it. Auto-place takes the first fit

The preview shows the highlighted area's VRAM: chunks 0 and 1, which are always loaded, plus its
own. Red rectangles are where the textures will go, over whatever is there. Apply is blocked if they
touch what any chunk writes, the display buffers, or memory the game writes while running
(vram_map.RUNTIME).
"""

import os

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from formats.textures import img_writer
from psx import vram as psx_vram
from psx import vram_map
from game.levels import texture_migrate
from formats.textures.img_viewer import chunk_bounds
from psx.vram_viewer import VRAMCanvas, decode_vram_bytes, vram_index_image
from gui.i18n import tr as _tr

PLACED = QColor(255, 60, 60)
PALETTE_MARK = QColor(120, 200, 255)
# A page or palette that the model already uses at its current position, so it does not move. It has
# a separate colour, because PALETTE_MARK (blue) is a new palette destination and both can appear in
# one preview.
ALREADY_HERE = QColor(90, 210, 110)

OWN_CHUNKS = -1  # the destination that means each ticked area's own chunk


class MigrateDialog(QDialog):
    """Choose where a model's textures are stored, and change its UVs to match."""

    def __init__(self, blob, vram, cd_folder, name="model", parent=None):
        super().__init__(parent)
        self.setWindowTitle(_tr('Textures - {0}').format(name))
        self.resize(1180, 760)
        self.blob = blob
        self.vram = vram  # what the model was drawn against
        self.cd_folder = cd_folder
        self.name = name
        self.plan = None
        self.new_blob = None
        self.shards = None
        self.to_write = []
        self.reused = []
        self._vram_cache = {}

        self.idx = os.path.join(cd_folder, "TOMBA2.IDX")
        self.img = os.path.join(cd_folder, "TOMBA2.IMG")
        self.shard_table = vram_map.chunk_shards(self.idx, self.img)

        # --- the areas this model has to work in ---
        self.areas = QListWidget(self)
        self.areas.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for area in sorted(self.shard_table):
            item = QListWidgetItem(f"AREA_{area:02X}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, area)
            if area in vram_map.ALWAYS_RESIDENT:
                item.setText(_tr('AREA_{0:02X}  (always loaded)').format(area))
                item.setCheckState(Qt.CheckState.Checked)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.areas.addItem(item)
        self.areas.itemChanged.connect(lambda _i: self.replan())
        self.areas.currentItemChanged.connect(lambda *_: self.refresh_preview())

        all_button = QPushButton(_tr("Tick every area"))
        all_button.clicked.connect(lambda: self._set_all(True))
        none_button = QPushButton(_tr("Untick all"))
        none_button.clicked.connect(lambda: self._set_all(False))

        # Used when there is no free space. The label warns that it overwrites other art. See
        # vram_map.owners_of: it only works when the overwritten art belongs to the target chunk.
        self.overwrite = QCheckBox(_tr("Overwrite art that is already there"), self)
        self.overwrite.setToolTip(
            _tr(
                "Allow overwriting artwork of the ticked areas.\n\nThis only works if the space "
                "belongs to the chunk you are writing to, because your shard is added last. "
                "Space used by another area's chunk is not available: that chunk loads after the "
                "resident one and would overwrite your art."
            )
        )
        self.overwrite.toggled.connect(self.replan)

        # --- where the textures go ---
        self.page_box = QSpinBox(self)
        self.page_box.setRange(0, 31)
        self.x_box = QSpinBox(self)
        self.x_box.setRange(0, 1023)
        self.x_box.setSingleStep(4)
        self.y_box = QSpinBox(self)
        self.y_box.setRange(0, 511)
        for box in (self.page_box, self.x_box, self.y_box):
            box.valueChanged.connect(self._manual_move)
        self.moving = QComboBox(self)
        self.moving.setToolTip(
            _tr(
                "All patches of texture and all palettes that have to be placed. Pick one here "
                "to change its position with Page/X/Y below. The red and blue boxes in the "
                "preview show the new positions."
            )
        )
        self.moving.currentIndexChanged.connect(self._show_current_move)

        auto = QPushButton(_tr("Auto-place"))
        auto.setToolTip(_tr("Find the first free space where it fits."))
        auto.clicked.connect(self.replan)

        place_box = QGroupBox(_tr("Placement (halfwords)"), self)
        place_form = QFormLayout(place_box)
        place_form.addRow(_tr("Moving"), self.moving)
        place_form.addRow(_tr("Page"), self.page_box)
        place_form.addRow("X", self.x_box)
        place_form.addRow("Y", self.y_box)
        place_form.addRow("", auto)
        hint = QLabel(
            _tr(
                "Palettes are in the Moving list too - pick one to move it. X steps by 4 for a "
                "texture and by 16 for a palette, because a CLUT address requires this alignment."
            ),
            self,
        )
        hint.setWordWrap(True)
        place_form.addRow("", hint)

        self.destination = QComboBox(self)
        self.destination.addItem(_tr("The ticked areas' own chunks"), OWN_CHUNKS)
        self.destination.addItem(_tr("AREA_01 - loaded in every area"), 1)
        for area in sorted(self.shard_table):
            if area != 1:
                self.destination.addItem('AREA_{0:02X}'.format(area), area)
        self.destination.setToolTip(
            _tr(
                "The chunk that the pixels are written to.\n\nAREA_01 is loaded once, when the "
                "game starts, so art there needs space that is not used by any area, and there "
                "is little of it. The ticked areas' own chunks load each time you enter the "
                "area, and have more space."
            )
        )
        self._chosen = False  # the user picked a destination
        self.destination.activated.connect(self._pick_destination)

        # --- preview ---
        self.canvas = VRAMCanvas(self)
        self.preview_label = QLabel(_tr("Pick an area to preview it."), self)
        self.preview_label.setWordWrap(True)

        self.report = QPlainTextEdit(self)
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(150)

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel(_tr("This model must work in:"), self))
        left_layout.addWidget(self.areas, 1)
        row = QHBoxLayout()
        row.addWidget(all_button)
        row.addWidget(none_button)
        left_layout.addLayout(row)
        left_layout.addWidget(self.overwrite)
        left_layout.addWidget(place_box)
        left_layout.addWidget(QLabel(_tr("Write the pixels into:"), self))
        left_layout.addWidget(self.destination)

        right = QWidget(self)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.preview_label)
        right_layout.addWidget(self.canvas, 1)
        right_layout.addWidget(self.report)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([330, 850])

        self.buttons = QDialogButtonBox(self)
        self.apply_button = QPushButton(_tr("Apply: copy the pixels and update the UVs"))
        self.apply_button.clicked.connect(self.apply_plan)
        self.buttons.addButton(self.apply_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.buttons)

        self.areas.setCurrentRow(0)
        self.replan()

    # --- areas and VRAM -----------------------------------------------

    def _set_all(self, on):
        self.areas.blockSignals(True)
        for row in range(self.areas.count()):
            item = self.areas.item(row)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.areas.blockSignals(False)
        self.replan()

    def wanted_areas(self):
        out = []
        for row in range(self.areas.count()):
            item = self.areas.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        return out

    def _pick_destination(self, _index):
        self._chosen = True
        self.replan()

    def targets(self):
        """The chunks the pixels are written into."""
        chosen = self.destination.currentData()
        if chosen != OWN_CHUNKS:
            return (chosen,)
        return tuple(a for a in self.wanted_areas() if a not in vram_map.ALWAYS_RESIDENT) or (1,)

    def scope(self):
        """Every chunk whose art is in VRAM at the same time."""
        out = list(self.wanted_areas())
        for chunk in self.targets():
            out += [c for c in vram_map.loads_after(self.shard_table, chunk) if c not in out]
        return out

    def chunk_vram(self, area):
        if area not in self._vram_cache:
            start, end = chunk_bounds(self.idx, area)
            if end <= start:
                self._vram_cache[area] = None
            else:
                with open(self.img, "rb") as f:
                    f.seek(start)
                    self._vram_cache[area] = decode_vram_bytes(f.read(end - start))
        return self._vram_cache[area]

    def loaded_vram(self, area):
        """What VRAM holds while you stand in `area`."""
        return vram_map.loaded_vram(self.shard_table, self.chunk_vram, area)

    def tick_area(self, area):
        """Tick one area from outside."""
        self.tick_areas([area])

    def tick_areas(self, areas):
        """Tick several at once and update the plan once.

        Each update decompresses one chunk per area, so ticking thirty areas one by one would do it
        thirty times.
        """
        wanted = set(areas)
        first = None
        self.areas.blockSignals(True)
        for row in range(self.areas.count()):
            item = self.areas.item(row)
            if item.data(Qt.ItemDataRole.UserRole) in wanted:
                item.setCheckState(Qt.CheckState.Checked)
                if first is None:
                    first = row
        self.areas.blockSignals(False)
        if first is not None:
            self.areas.setCurrentRow(first)
        self.replan()

    # --- planning -----------------------------------------------------

    def free_map(self):
        return vram_map.free_for(self.shard_table, self.scope())

    def placement_map(self):
        """What auto-place may use. Normally the free map; with
        overwrite on, also the art of the chunks being written into."""
        if not self.overwrite.isChecked():
            return self.free_map()
        others = [c for c in self.scope() if c not in self.targets()]
        return vram_map.free_for(self.shard_table, others) & ~vram_map.runtime_map(self.scope())

    def replan(self):
        """Auto-place, then show what it came to."""
        areas = self.wanted_areas()
        try:
            vrams = [self.loaded_vram(a) for a in areas]
            keep_pages, keep_cluts = texture_migrate.needed_for(self.blob, self.vram, vrams)
            boxes, cluts = texture_migrate.survey(self.blob)
            self._keep = (keep_pages, keep_cluts)
            if len(keep_pages) == len(boxes) and len(keep_cluts) == len(cluts):
                self.plan = None
                self.report.setPlainText(
                    _tr(
                        "Nothing to move: every page and palette used by this model already "
                        "exists with the same contents in all {0} ticked area(s)."
                    ).format(len(areas))
                )
                self.moving.clear()
                self.canvas.emphasis = None
                self.apply_button.setEnabled(False)
                self.refresh_preview()
                return
            self.plan = self._placed(keep_pages, keep_cluts)
        except Exception as e:
            self.plan = None
            self.report.setPlainText(
                _tr(
                    "Cannot place this: {0}\n\nNothing has been changed. To get more free space, "
                    "tick fewer areas or write to a chunk that only some areas load."
                ).format(e)
            )
            self.moving.clear()
            self.canvas.emphasis = None
            self.apply_button.setEnabled(False)
            self.refresh_preview()
            return
        self._fill_moving()
        self._finish_plan()

    def _placed(self, keep_pages, keep_cluts):
        """The automatic plan. If no destination was chosen, AREA_01 if the art fits there
        permanently, otherwise the ticked areas' own chunks.
        """
        choices = (None,) if self._chosen else (1, OWN_CHUNKS)
        for n, choice in enumerate(choices):
            if choice is not None:
                self.destination.setCurrentIndex(self.destination.findData(choice))
            try:
                return texture_migrate.plan(
                    self.blob,
                    self.placement_map(),
                    pages=vram_map.USABLE_PAGES,
                    keep_pages=keep_pages,
                    keep_cluts=keep_cluts,
                )
            except texture_migrate.MigrationError:
                if n == len(choices) - 1:
                    raise

    def _fill_moving(self):
        self.moving.blockSignals(True)
        self.moving.clear()
        for n, move in enumerate(self.plan.moves):
            w, h = move.src_rect[2], move.src_rect[3]
            self.moving.addItem(
                _tr('texture  [{0}] page {1}, {2}x{3} halfwords').format(n, move.page, w, h), ("move", n)
            )
        for old in sorted(self.plan.cluts):
            self.moving.addItem(
                _tr('palette  0x{0:X}  (16 halfwords, X steps by 16)').format(old), ("clut", old)
            )
        self.moving.blockSignals(False)
        self._show_current_move()

    def _move_rect(self, kind, key):
        """The position of one entry of the Moving list on the canvas, with the same scaling as the
        rings in refresh_preview().
        """
        span = 4
        if kind == "move":
            x, y, w, h = self.plan.moves[key].dest_rect
            return QRectF(x * span, y, w * span, h)
        x, y = psx_vram.clut_address_xy(self.plan.cluts[key])
        return QRectF(x * span, y, 16 * span, 1)

    def _show_current_move(self):
        data = self.moving.currentData()
        if not data or not self.plan:
            self.canvas.emphasis = None
            self.canvas.update()
            return
        kind, key = data
        # Scroll to the picked item and mark it with a separate ring, so that it can be told apart
        # from the other boxes.
        rect = self._move_rect(kind, key)
        self.canvas.center_on(rect)
        self.canvas.emphasis = rect
        for box in (self.page_box, self.x_box, self.y_box):
            box.blockSignals(True)
        if kind == "move":
            move = self.plan.moves[key]
            x, y = move.dest_x, move.dest_y
            # A texture moves in whole halfwords, and 4 texels to each,
            # so stepping by 4 moves it one halfword at a time.
            self.x_box.setSingleStep(4)
        else:
            x, y = psx_vram.clut_address_xy(self.plan.cluts[key])
            # A palette's address packs x/16, so 16 is the only step
            # that lands on an address at all.
            self.x_box.setSingleStep(16)
        self.x_box.setValue(x)
        self.y_box.setValue(y)
        self.page_box.setValue(
            (x // psx_vram.PAGE_HALFWORDS) + (y // psx_vram.PAGE_ROWS) * psx_vram.ATLAS_COLUMNS
        )
        for box in (self.page_box, self.x_box, self.y_box):
            box.blockSignals(False)

    def _manual_move(self):
        """Rebuild the plan with whatever the boxes now say."""
        data = self.moving.currentData()
        if not data or not self.plan:
            return
        kind, key = data
        x, y = self.x_box.value(), self.y_box.value()
        moves = [(m.page, m.box, m.packets, m.dest_page, m.dest_x, m.dest_y) for m in self.plan.moves]
        clut_dest = dict(self.plan.cluts)
        if kind == "move":
            page = x // psx_vram.PAGE_HALFWORDS + (y // psx_vram.PAGE_ROWS) * psx_vram.ATLAS_COLUMNS
            src = moves[key]
            moves[key] = (src[0], src[1], src[2], page, x, y)
        else:
            # Rounded down to a valid palette address instead of rejected.
            x -= x % 16
            clut_dest[key] = x * 2 + y * psx_vram.VRAM_STRIDE
        keep_pages, keep_cluts = self._keep
        try:
            self.plan = texture_migrate.place(self.blob, moves, clut_dest, keep_cluts)
        except Exception as e:
            self.report.setPlainText(_tr("This placement is not possible: {0}").format(e))
            self.apply_button.setEnabled(False)
            return
        # Scroll to the new position after X/Y is typed. refresh_preview() below keeps this
        # position.
        rect = self._move_rect(kind, key)
        self.canvas.center_on(rect)
        self.canvas.emphasis = rect
        self._finish_plan()

    def _finish_plan(self):
        """Work out the consequences of the current plan and show them."""
        try:
            self.new_blob = texture_migrate.retarget(self.blob, self.plan)
            self.shards = texture_migrate.shards_for(self.plan, self.vram)
        except Exception as e:
            self.report.setPlainText(_tr('Cannot apply this: {0}').format(e))
            self.apply_button.setEnabled(False)
            return

        free = self.free_map()
        # Existing data with the same bytes is the same texture and not a collision - see
        # texture_migrate.split_shards.
        targets = self.targets()
        self.writes = {
            c: texture_migrate.split_shards(self.shards, self.chunk_vram(c) or bytearray(psx_vram.VRAM_SIZE))[
                0
            ]
            for c in targets
        }
        self.to_write = [s for s in self.shards if any(s in w for w in self.writes.values())]
        self.reused = [s for s in self.shards if s not in self.to_write]
        wanted = self.scope()
        runtime = vram_map.runtime_map(wanted)
        clashes, doomed = [], []
        for x, y, w, h, _pixels in self.to_write:
            if free[y : y + h, x : x + w].all():
                continue
            owners = vram_map.owners_of(self.shard_table, (x, y, w, h), areas=wanted)
            clashes.append(((x, y, w, h), owners))
            # Somebody else's chunk loading after ours does not lose its
            # art - it takes ours. That is not an overwrite, it is a
            # texture that vanishes the moment you walk in there.
            if any(area not in targets for area in owners):
                doomed.append(((x, y, w, h), owners))
            # What the game writes itself cannot be taken; a chunk's own
            # art is fair game if you are writing into that chunk.
            if runtime[y : y + h, x : x + w].any():
                doomed.append(((x, y, w, h), {"runtime": 0}))

        # The proof: sample both models against their own VRAM.
        preview = texture_migrate.patch(
            self.loaded_vram(self.wanted_areas()[-1] if self.wanted_areas() else 1), self.shards
        )
        checked, bad = texture_migrate.verify(self.blob, self.new_blob, self.vram, bytes(preview))

        lines = [self.plan.describe(), ""]
        lines.append(
            _tr('{0} shard(s), {1} bytes of VRAM.').format(
                len(self.shards), sum(w * h * 2 for _x, _y, w, h, _p in self.shards)
            )
        )
        if self.reused:
            lines.append(
                _tr(
                    "{0} of them already exist with the same contents and are reused, so only "
                    "{1} shard(s) are written."
                ).format(len(self.reused), len(self.to_write))
            )
        for rect, owners in clashes:
            who = ", ".join(f"AREA_{a:02X}" for a in sorted(owners) if isinstance(a, int)) or _tr(
                "something unclaimed"
            )
            lines.append(
                _tr("CLASH at ({0}, {1}) {2}x{3}: this space is used by {4}.").format(
                    rect[0], rect[1], rect[2], rect[3], who
                )
            )
        if doomed:
            lines.append(
                _tr(
                    "This space cannot be used. It belongs to another area's chunk or is written "
                    "by the game every frame. That chunk loads after the resident one and would "
                    "overwrite your texture. Write to that area's chunk instead, or move the "
                    "placement."
                )
            )
        elif clashes and self.overwrite.isChecked():
            lines.append(
                _tr(
                    "Overwriting is on: your shard is added last to AREA_{0:02X}'s own chunk and "
                    "replaces the existing art."
                ).format(targets[0])
            )
        elif clashes:
            lines.append(_tr("Tick 'Overwrite art that is already there' to replace the existing "
                             "art."))
        lines.append(
            _tr('checked {0} texel reads: ').format(checked)
            + (
                _tr("every one uses the same texels as before.")
                if not bad
                else _tr('{0} would change - not safe.').format(len(bad))
            )
        )
        # What stops Apply is a real clash or a verify that would change
        # a texel.
        self._clashes, self._doomed = clashes, doomed
        allowed = (not clashes) or (self.overwrite.isChecked() and not doomed)
        self.report.setPlainText("\n".join(lines))
        self.apply_button.setEnabled(bool(allowed) and not bad)
        self.refresh_preview()

    # --- preview ------------------------------------------------------

    def refresh_preview(self):
        item = self.areas.currentItem()
        if item is None:
            return
        area = item.data(Qt.ItemDataRole.UserRole)
        vram = self.loaded_vram(area)
        # Show what will be inside the box after Apply, not what is there now. Only when the chosen
        # chunk is loaded in this area (see vram_map.loaded_vram).
        lands = any(c in tuple(vram_map.ALWAYS_RESIDENT) + (area,) for c in self.targets())
        if self.plan and self.shards and lands:
            vram = texture_migrate.patch(vram, self.shards)
        self.canvas.texels_per_halfword = 4
        self.canvas.set_image(vram_index_image(vram))
        span = 4
        rings = []
        focus = None  # first rect to scroll the view to
        if self.plan:
            for n, move in enumerate(self.plan.moves):
                x, y, w, h = move.dest_rect
                rect = QRectF(x * span, y, w * span, h)
                rings.append((rect, PLACED, _tr('[{0}] page {1}').format(n, move.page)))
                focus = focus or rect
            for old, new in sorted(self.plan.cluts.items()):
                x, y = psx_vram.clut_address_xy(new)
                rect = QRectF(x * span, y, 16 * span, 1)
                rings.append((rect, PALETTE_MARK, ""))
                focus = focus or rect
        # Pages and palettes that the model already uses at their current position. They do not
        # move, but they are marked too, so that the user can see they were checked.
        keep_pages, keep_cluts = getattr(self, "_keep", (set(), set()))
        if keep_pages or keep_cluts:
            boxes, _cluts = texture_migrate.survey(self.blob)
            for page in sorted(keep_pages):
                x, y, w, h = texture_migrate.source_rect(page, boxes[page])
                rect = QRectF(x * span, y, w * span, h)
                rings.append((rect, ALREADY_HERE, _tr('page {0} already here').format(page)))
                focus = focus or rect
            for address in sorted(keep_cluts):
                x, y = psx_vram.clut_address_xy(address)
                rect = QRectF(x * span, y, 16 * span, 1)
                rings.append((rect, ALREADY_HERE, _tr("already here")))
                focus = focus or rect
        self.canvas.highlights = rings
        # Whatever is picked in the Moving list wins over the default -
        # _show_current_move() has already centred on it, and rebuilding
        # the rings here must not undo that.
        if not (self.plan and self.moving.currentData()):
            self.canvas.center_on(focus)
        self.canvas.update()
        loaded = ", ".join(f"{a:02X}" for a in tuple(vram_map.ALWAYS_RESIDENT) + (area,))
        note = _tr("Red is a texture, blue a new palette, green already there.")
        if self.plan and self.shards:
            if lands:
                note += _tr(
                    " Each box shows its new contents after writing, not what is replaced."
                )
            else:
                note += _tr(
                    " These still show the current contents: they are written to AREA_{0:02X}'s "
                    "own chunk, which this area does not load."
                ).format(next(iter(self.targets()), 1))
        self.preview_label.setText(
            _tr("Original contents of AREA_{0:02X}, chunks {1} combined. {2}").format(area, loaded, note)
        )

    # --- applying -----------------------------------------------------

    def apply_plan(self):
        if not self.plan:
            return
        if not self.to_write:
            # Everything it needs is already in VRAM - this is a pure
            # retarget, so the IMG is left alone entirely.
            print(
                f"migrated {self.name}: nothing to copy, every texture "
                f"and palette it needs is already there."
            )
            QMessageBox.information(
                self,
                _tr("Nothing to copy"),
                _tr(
                    "Every texture and palette this model needs is already in "
                    "VRAM, so TOMBA2.IMG is untouched.\n\nOnly the model's UVs "
                    "changed, and they are staged - save to keep them."
                ),
            )
            self.accept()
            return
        answer = QMessageBox.question(
            self,
            _tr("Rewrite TOMBA2.IMG?"),
            _tr(
                "{0} shard(s) are added to the chunks of {1} in\n{2}\n\nThat makes TOMBA2.IMG longer, so every chunk after it moves and TOMBA2.IDX is rewritten to match. The model's new UVs are staged as an ordinary file edit and are not written until you save.\n\nGo ahead?"
            ).format(
                len(self.to_write),
                ', '.join(f'AREA_{c:02X}' for c, w in self.writes.items() if w),
                self.cd_folder,
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            grown = {}
            for index, shards in self.writes.items():
                if not shards:
                    continue
                start, end = chunk_bounds(self.idx, index)
                with open(self.img, "rb") as f:
                    f.seek(start)
                    chunk = f.read(end - start)
                try:
                    grown[index] = img_writer.add_shards(chunk, img_writer.merged(shards))
                except img_writer.IMGWriteError:  # near the limit: the tighter compressor makes the room
                    grown[index] = img_writer.add_shards(
                        img_writer.recompressed(chunk), img_writer.merged(shards)
                    )
            info = img_writer.rebuild(self.idx, self.img, grown, self.idx, self.img)
        except Exception as e:
            QMessageBox.critical(
                self, _tr("Couldn't write it"), _tr('TOMBA2.IMG was not changed:\n\n{0}').format(e)
            )
            return
        print(f"migrated {self.name}:\n{self.plan.describe()}")
        print(f"TOMBA2.IMG rewritten: {info}")
        QMessageBox.information(
            self,
            _tr("Done"),
            _tr(
                "TOMBA2.IMG grew by {0} bytes and TOMBA2.IDX was rewritten.\n\nThe model's UVs are staged - save the ISO or the files to keep them."
            ).format(info['grew_by']),
        )
        self.accept()
