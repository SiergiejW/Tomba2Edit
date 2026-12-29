"""Shows all of TOMBA2.IMG, chunk by chunk, with the parts the game never loads.

The IDX has a 0x800-byte record per area that starts with the (start, end) of its IMG chunk. Two
kinds of leftovers are listed:

    unreferenced    bytes no record covers, such as chunks of a cut area
    chunk slack     bytes in a chunk after its last shard

The US retail disc has no unreferenced bytes; demos and prototypes may.
"""

from collections import OrderedDict
import os
import struct
from threading import Event
from time import monotonic

from PyQt6.QtCore import QObject, QRectF, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from formats.textures import img_codec, texture_users
from gui.widgets import panel_title
from psx import vram_preview
from psx.vram_viewer import VRAMViewer, decode_vram_bytes
from gui.i18n import tr as _tr, N_

# The first row of the list: all chunks' shards in one VRAM, later ones over earlier ones.
ALL_CHUNKS = N_("(all chunks)")

IDX_STRIDE = 0x800

COLUMNS = [
    N_("Area"),
    N_("IMG start"),
    N_("IMG end"),
    N_("Size"),
    N_("Shards"),
    N_("VRAM bytes"),
    N_("Slack"),
    N_("Notes"),
]


def scan(cd_folder):
    """The IDX's information about TOMBA2.IMG, and the parts of the file it does not cover.

    Returns (chunks, gaps, img_size). A chunk is a dict; `gaps` is [(start, end), ...] of the file
    without a pointer in the IDX.
    """
    idx_path = os.path.join(cd_folder, "TOMBA2.IDX")
    img_path = os.path.join(cd_folder, "TOMBA2.IMG")
    img_size = os.path.getsize(img_path)
    count = os.path.getsize(idx_path) // IDX_STRIDE

    with open(idx_path, "rb") as idx:
        records = []
        for chunk in range(count):
            idx.seek(chunk * IDX_STRIDE)
            start, end = struct.unpack("<2I", idx.read(8))
            records.append((chunk, start, end))

    with open(img_path, "rb") as img:
        data = img.read()

    chunks = []
    for chunk, start, end in records:
        row = {
            "chunk": chunk,
            "start": start,
            "end": end,
            "size": max(0, end - start),
            "shards": 0,
            "vram": 0,
            "slack": 0,
            "note": "",
        }
        if end <= start:
            row["note"] = _tr("no IMG data")
            chunks.append(row)
            continue
        try:
            shards, first = img_codec.read_chunk_header(data[start:end])
        except Exception as e:
            row["note"] = _tr('unreadable header: {0}').format(e)
            chunks.append(row)
            continue
        row["shards"] = len(shards)
        row["vram"] = sum(w * h * 2 for _x, _y, w, h, _p in shards)
        body = first + sum(s[4] for s in shards)
        row["slack"] = row["size"] - body
        if row["slack"] > 0:
            row["note"] = _tr('{0} bytes past the last shard').format(row['slack'])
        elif row["slack"] < 0:
            row["note"] = _tr("shard table runs past the end of the chunk")
        chunks.append(row)

    spans = sorted((s, e) for _c, s, e in records if e > s)
    gaps = []
    at = 0
    for start, end in spans:
        if start > at:
            gaps.append((at, start))
        at = max(at, end)
    if at < img_size:
        gaps.append((at, img_size))
    return chunks, gaps, img_size


class _Preview(QObject):
    """One selection. Decode and colour on the pool, create Qt images on the GUI thread."""

    finished = pyqtSignal(object, object, str)

    def __init__(self, cd, chunk, chunks):
        super().__init__()
        self.cancelled = Event()
        self.idle_after = 0.0
        self.path = os.path.join(cd, "TOMBA2.IMG")
        self.chunk = chunk
        self.chunks = chunks
        self.source = None
        self.level = []
        if chunk is not None:
            self.source = (os.path.join(cd, "TOMBA2.IDX"), os.path.join(cd, "TOMBA2.DAT"), chunk["chunk"])
            self.level = vram_preview.level_regions(self.source[2], self.source[1])

    def run(self):
        if self.cancelled.is_set():
            return
        try:
            from formats.textures.img_colours import overview, reconstruct

            if self.source is None:
                result = overview(self.path, self.chunks, cancelled=self.cancelled.is_set)
            else:
                with open(self.path, "rb") as img:
                    img.seek(self.chunk["start"])
                    data = img.read(self.chunk["size"])
                shards = [s[:4] for s in img_codec.read_chunk_header(data)[0]]
                raw = decode_vram_bytes(data)
                try:
                    regions = vram_preview.area_regions(*self.source)
                except (OSError, struct.error):
                    regions = []
                if self.cancelled.is_set():
                    return
                layer = reconstruct(raw, regions + self.level, self.source, shards, with_owners=True)
                result = raw, shards, (regions, layer)
        except Exception as exc:
            self.finished.emit(self, None, str(exc))
            return
        if self.cancelled.is_set():
            return
        self.defer_search()
        self.finished.emit(self, result, "")
        self.warm()

    def defer_search(self):
        self.idle_after = monotonic() + 0.4

    def _stop_search(self):
        # Called between files, outside the texture_users lock. Pause until
        # the last wheel/drag event settles, or exit on a new selection.
        while (delay := self.idle_after - monotonic()) > 0:
            if self.cancelled.wait(delay):
                return True
        return self.cancelled.is_set()

    def warm(self):
        """Read what the menu's list of users needs, so it opens at once."""
        try:
            if self._stop_search():
                return
            texture_users.warm(
                os.path.dirname(self.path), self.source and self.source[2], self._stop_search
            )
        except (OSError, ValueError, RuntimeError, struct.error):
            pass  # read again when it is asked for


class IMGBrowser(QWidget):
    """Every chunk in TOMBA2.IMG, and one of them opened."""

    show_in_idx = pyqtSignal(int, int, int, int, int)
    show_users = pyqtSignal(list)  # [texture_users.User] of the texel right-clicked

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cd_folder = None
        self._chunks = []
        self._pending = None
        self._warming = None
        self._previews = OrderedDict()
        self._area_names = {}

        self.table = QTableWidget(0, len(COLUMNS), self)
        self.table.setHorizontalHeaderLabels([_tr(c) for c in COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_chunk_selected)

        self.summary = QLabel(_tr("No disc open"), self)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.dump = QPushButton(_tr("Dump unreferenced bytes..."), self)
        self.dump.setToolTip(
            _tr(
                "Save every region of TOMBA2.IMG that the IDX does not refer to, one file per "
                "region. Disabled if there are none."
            )
        )
        self.dump.setEnabled(False)
        self.dump.clicked.connect(self._dump_unreferenced)

        self.shards_box = QCheckBox(_tr("Outline shards"), self)
        self.shards_box.setToolTip(
            _tr(
                "Outline each shard of the chosen chunk at its position in VRAM. Shards are the "
                "rectangles that the IMG stores and compresses separately."
            )
        )
        self.shards_box.toggled.connect(self._outline_shards)

        self.viewer = VRAMViewer(textured=True)
        canvas = self.viewer.canvas
        canvas.navigated.connect(self._defer_search)
        canvas.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        canvas.customContextMenuRequested.connect(self._texture_menu)
        self._shards = []

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(panel_title.make_panel_title("TOMBA2.IMG"))
        left_layout.addWidget(self.table, 1)
        left_layout.addWidget(self.shards_box)
        left_layout.addWidget(self.summary)
        left_layout.addWidget(self.dump)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(self.viewer)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 1100])

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    def _texture_menu(self, position):
        if self.viewer.vram_bytes is None:
            return
        target, users = self.viewer.texture_at(position), []
        menu = QMenu(self)
        action = menu.addAction(_tr("Show texture and CLUT in IDX"))
        action.setEnabled(target is not None)
        go = menu.addAction(_tr("Go to asset..."))
        if target is not None:
            chunk, x, y, address, colours = target
            action.setText(f"{action.text()}\t{chunk:02X}.VRAM · 0x{address:X} · {colours}")
            QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                users = texture_users.find(self.cd_folder, chunk, x, y, address)
            except (OSError, ValueError, struct.error):
                pass
            finally:
                QGuiApplication.restoreOverrideCursor()
        # Greyed out where no file draws it: the font, the menus and what the game's code draws.
        go.setEnabled(bool(users))
        if users:
            go.setText(f"{go.text()}\t{len(users)}")
        picked = menu.exec(self.viewer.canvas.mapToGlobal(position))
        menu.deleteLater()
        if picked is None:
            return
        if picked is action:
            self.show_in_idx.emit(*target)
        elif picked is go:
            self.show_users.emit(users)

    def set_area_names(self, names):
        """{chunk: "AREA_04 Town of the Fishermen"}, as the tree has them."""
        self._area_names = dict(names)
        for row, c in enumerate(self._chunks):
            item = self.table.item(row, 0)
            if c is not None and item is not None:
                item.setText(self._area_name(c["chunk"]))

    def _area_name(self, chunk):
        return self._area_names.get(chunk) or f"AREA_{chunk:02X}"

    def load(self, cd_folder):
        """Point the browser at an open disc's CD folder."""
        self._cancel_preview()
        self._previews.clear()
        self._chunks = []
        self.cd_folder = cd_folder
        self._shards = []
        self.table.clearSelection()
        self.viewer.clear_image(new_disc=True)
        if not cd_folder:
            self.table.setRowCount(0)
            self.summary.setText(_tr("No disc open"))
            self.dump.setEnabled(False)
            return
        try:
            chunks, gaps, img_size = scan(cd_folder)
        except Exception as e:
            self.table.setRowCount(0)
            self.summary.setText(_tr("Couldn't read TOMBA2.IMG: {0}").format(e))
            self.dump.setEnabled(False)
            return
        self._chunks = [None] + chunks  # row 0: every chunk at once
        self._gaps = gaps

        self.table.setRowCount(len(chunks) + 1)
        self.table.setItem(0, 0, QTableWidgetItem(_tr(ALL_CHUNKS)))
        for row, c in enumerate(chunks, start=1):
            cells = (
                self._area_name(c["chunk"]),
                f"0x{c['start']:X}",
                f"0x{c['end']:X}",
                f"0x{c['size']:X}",
                str(c["shards"]) if c["shards"] else "-",
                f"0x{c['vram']:X}" if c["vram"] else "-",
                str(c["slack"]) if c["slack"] else "-",
                c["note"],
            )
            for column, text in enumerate(cells):
                self.table.setItem(row, column, QTableWidgetItem(text))

        live = [c for c in chunks if c["size"]]
        unreferenced = sum(b - a for a, b in gaps)
        slack = sum(c["slack"] for c in chunks if c["slack"] > 0)
        lines = [
            _tr("TOMBA2.IMG is {0} bytes (0x{1:X}). {2} of {3} areas have a chunk.").format(
                img_size, img_size, len(live), len(chunks)
            ),
            _tr('Unreferenced by the IDX: <b>{0}</b> bytes').format(unreferenced)
            + (
                _tr(' in {0} region(s).').format(len(gaps))
                if gaps
                else _tr(" - the whole file is referenced.")
            ),
            _tr('Slack inside chunks: <b>{0}</b> bytes.').format(slack),
        ]
        for a, b in gaps[:12]:
            lines.append(_tr('&nbsp;&nbsp;unreferenced 0x{0:X} .. 0x{1:X} ({2} bytes)').format(a, b, b - a))
        if len(gaps) > 12:
            lines.append(_tr('&nbsp;&nbsp;... and {0} more').format(len(gaps) - 12))
        self.summary.setText("<br>".join(lines))
        self.dump.setEnabled(bool(gaps))

        print(
            f"selected: TOMBA2.IMG  {img_size} bytes  {len(live)} chunk(s)  "
            f"{unreferenced} unreferenced  {slack} slack"
        )

    def _defer_search(self):
        if self._warming is not None:
            self._warming.defer_search()

    def _cancel_preview(self):
        if self._pending is not None:
            self._pending.cancelled.set()
            self._pending = None
        if self._warming is not None:
            self._warming.cancelled.set()
            self._warming = None

    def stop(self):
        """The window is closing."""
        self._cancel_preview()

    def _on_chunk_selected(self):
        self._cancel_preview()
        rows = self.table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self._chunks):
            return
        c = self._chunks[rows[0].row()]
        self._shards = []
        self.viewer.clear_image()
        if c is not None and not c["size"]:
            self.viewer.info_label.setText(_tr('AREA_{0:02X} has no IMG chunk.').format(c['chunk']))
            return
        job = self._pending = _Preview(self.cd_folder, c, self._chunks[1:])
        cached = self._previews.pop(job.source, None)
        if cached is not None and cached[0] == job.level:
            job.defer_search()
            self._preview_ready(job, cached[1], "")
            QThreadPool.globalInstance().start(job.warm)
            return
        name = _tr("TOMBA2.IMG (all chunks)") if c is None else f"AREA_{c['chunk']:02X}.IMG"
        self.viewer.info_label.setText(f"{name} …")
        job.finished.connect(self._preview_ready, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(job.run)

    def _preview_ready(self, job, result, error):
        if job is not self._pending:
            return  # switched areas or opened another disc
        self._pending, self._warming = None, job
        if result is None:
            self.viewer.info_label.setText(_tr("Couldn't read TOMBA2.IMG: {0}").format(error))
            return
        if job.source and job.level != vram_preview.level_regions(job.source[2], job.source[1]):
            self._on_chunk_selected()  # level capture changed during decoding
            return
        # Each entry includes a full RGBA image and per-texel CLUT map.
        self._previews[job.source] = job.level, result
        if len(self._previews) > 3:
            self._previews.popitem(last=False)
        raw, self._shards, layer = result
        if job.source is None:
            self.viewer.set_vram_bytes(raw, _tr("TOMBA2.IMG (all chunks)"), overview=layer)
        else:
            self.viewer.set_area_source(*job.source, self._shards)
            self.viewer.set_vram_bytes(raw, f"AREA_{job.source[2]:02X}.IMG", prepared=layer)
        self._outline_shards(self.shards_box.isChecked())

    def _outline_shards(self, on):
        canvas = self.viewer.canvas
        span = canvas.texels_per_halfword
        canvas.highlights = (
            [(QRectF(x * span, y, w * span, h), QColor(255, 220, 40), "") for x, y, w, h in self._shards]
            if on
            else []
        )
        canvas.update()

    def _dump_unreferenced(self):
        from PyQt6.QtWidgets import QFileDialog, QMessageBox

        if not self._gaps or not self.cd_folder:
            return
        out = QFileDialog.getExistingDirectory(self, _tr("Folder for the unreferenced regions"))
        if not out:
            return
        path = os.path.join(self.cd_folder, "TOMBA2.IMG")
        written = []
        with open(path, "rb") as img:
            for a, b in self._gaps:
                img.seek(a)
                name = f"IMG_unreferenced_{a:08X}_{b:08X}.bin"
                with open(os.path.join(out, name), "wb") as f:
                    f.write(img.read(b - a))
                written.append(name)
                print(f"wrote {name} ({b - a} bytes)")
        QMessageBox.information(
            self, _tr("Written"), _tr('Wrote {0} region(s) to {1}.').format(len(written), out)
        )
