import os
import struct
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate

from formats.archive import format_detect
from game.labels import content_key
from gui.i18n import tr as _tr, label as label_text

# A slot the IDX names but gives no bytes to: its offset is the same as
# the next entry's, so its size works out at zero. Nine of them on the
# retail disc - AREA_0C and AREA_22 one each, AREA_1B two, AREA_20 five
# - and they are why an area can seem to list the same file two or three
# times over. Without this they would each be typed, and named, from the
# blob that starts where they do, which belongs to the entry after them.
EMPTY_TYPE = "EMPTY"

# Text colour of an empty slot's row. Fixed, so that it is less visible than ordinary rows in every
# theme.
EMPTY_ROW_COLOR = "#8a8a8a"


def _entry_type(dat_file, address, size, cache):
    """What the file at `address` is and a hash of its content: (filetype, detail, content_hash).
    See content_key() in game/labels.py.

    The type comes from the bytes on every build, because the IDX's ids differ between them. Type
    and hash come from the same read.

    Cached on (address, size), because nearly every area lists the same few trail files.
    """
    if size <= 0:
        return (
            EMPTY_TYPE,
            (_tr("0x{0:X}, empty entry\nthe next entry starts at the same offset").format(address)),
            "",
        )
    key = (address, size)
    if key not in cache:
        dat_file.seek(address)
        data = dat_file.read(size)
        filetype, detail = format_detect.entry_type(dat_file, address, size)
        cache[key] = (filetype, detail, content_key(data))
    return cache[key]


def _type_icon(main_window, filetype, default):
    """The tree icon for a file type, whether the type came from the
    IDX's id or was read out of the bytes."""
    icons = {
        "SPRT": main_window.sprt_icon,
        "TXTD": main_window.txtd_icon,
        "TXT1": main_window.txt2_icon,
        "TXT2": main_window.txt2_icon,
        "TANP": main_window.tanp_icon,
        "ANMP": main_window.tanp_icon,
        "SMST": main_window.smst_icon,
        "SCLD": main_window.scld_icon,
        "MDAT": main_window.mdat_icon,
        "DRWB": main_window.drwb_icon,
        "BGMP": main_window.bgmp_icon,
        "BETP": main_window.betp_icon,
        "ALFD": main_window.alfd_icon,
        # Names a labels file may use for the same animation container.
        "ALFP": main_window.alfd_icon,
        "MDAP": main_window.tanp_icon,
        "SPRP": main_window.sprt_icon,
    }
    return icons.get(filetype, default)


# What is needed to re-label a file row without rebuilding the tree: (stem, type, absolute DAT
# address, the row's tooltip). Stored in UserRole + 3. apply_labels() builds the text from the stem
# each time.
_ROW_LABEL_DATA = Qt.ItemDataRole.UserRole + 3


# TANP, BETP, ALFD and the map's ALFP/MDAP are the same container as ANMP (see format_detect). They
# are all shown as ANMP, and an older labels file with one of those names is read that way too.
_ANIM_FAMILY = frozenset(("ANMP", "TANP", "BETP", "ALFD", "ALFP", "MDAP", "TAND", "MDAD"))


def _slots_are_comparable(main_window):
    """Does slot N of area X mean the same thing as on the labelled disc?

    On the Latin discs, yes: all of them have the same 1,310 files in the same order, so a file can
    be named by its position even if its text was translated. The Japanese disc's areas are
    different, so names by position would be wrong there.
    """
    from formats.text import dicts

    build = getattr(main_window, "build", dicts.DEFAULT_BUILD)
    return build not in dicts.JAPANESE_BUILDS


def _relabel_file_item(main_window, child, label_set):
    """Rewrite one row's text, icon and tooltip from the labels file. Returns whether the row has a
    name. Used by both the Indexed View and the Data View.
    """
    data = child.data(_ROW_LABEL_DATA)
    if not data:
        return False
    stem, filetype, _address, detail, content = data
    label = label_set.get(content) if label_set else None
    by_position = False
    if label is None and label_set and _slots_are_comparable(main_window):
        # No file has these bytes, but the slot can still be known: a translated or PAL-timed file
        # is the same asset (see LabelSet.by_slot()).
        #
        # Only for SDAT rows. A trail row's index counts in the TRAIL list, which is numbered
        # separately, so it would get the name of a different file.
        raw = child.data(Qt.ItemDataRole.UserRole)
        where = child.data(Qt.ItemDataRole.UserRole + 2)
        if where and not (raw and raw[0] == "trail"):
            label = label_set.by_slot(where[0], where[1])
            by_position = label is not None
    name = label.name if label else ""
    shown = filetype
    tooltip = detail
    if label:
        if label.kind and label.kind != filetype:
            if filetype in _ANIM_FAMILY and label.kind in _ANIM_FAMILY:
                shown = "ANMP"
            else:
                # Elsewhere the hand-written type is only a note. It is wrong in two places on the
                # retail disc. The row shows the type detected from the data.
                tooltip += _tr("\nname in the labels file: {0}").format(label.kind)
    elif label_set:
        tooltip += _tr("\nnot in the labels file")
    if by_position:
        tooltip += _tr(
            "\nnamed by its slot: this build's copy differs from the one in the labels file"
        )
    child.setText(f"{stem} {label_text(name)}.{shown}" if name else f"{stem}.{shown}")
    child.setIcon(_type_icon(main_window, shown, child.icon()))
    child.setToolTip(tooltip)
    return bool(name)


def apply_labels(main_window):
    """Rename every row of the Indexed View from main_window.labels (see game/labels.py), and return
    how many files got a name.

    The tree itself is not rebuilt, so open folders and edit colours stay. apply_labels_flat() does
    the same for the Data View.
    """
    model = main_window.tree_view.model()
    if model is None:
        return 0
    label_set = getattr(main_window, "labels", None)
    named = 0

    def relabel_file(child):
        nonlocal named
        named += _relabel_file_item(main_window, child, label_set)

    def relabel_area(area_item):
        """An AREA folder is named after the MDAT inside it, which is the level's name."""
        index = _chunk_index_of(area_item)
        if index is None:
            return
        name = label_set.area_name(index) if label_set else ""
        if not name and label_set:
            name = _area_name_from_mdat(area_item, label_set)
        count = main_window.count_items(area_item)
        area_item.setText(
            'AREA_{0:02X}'.format(index)
            + (f" {label_text(name)}" if name else "")
            + (f" ({count})" if count else "")
        )

    def walk(item, depth=0):
        for row in range(item.rowCount()):
            child = item.child(row)
            if child.hasChildren() or depth == 0:
                if depth == 0:
                    relabel_area(child)
                walk(child, depth + 1)
            else:
                relabel_file(child)

    walk(model.invisibleRootItem())
    return named


def apply_labels_flat(main_window):
    """apply_labels()'s counterpart for the Data View: the same rename
    pass, over a model that is one flat list of file rows with no AREA
    folders to also rename."""
    model = getattr(main_window, "dat_view_model", None)
    if model is None:
        return 0
    label_set = getattr(main_window, "labels", None)
    named = 0
    root = model.invisibleRootItem()
    for row in range(root.rowCount()):
        named += _relabel_file_item(main_window, root.child(row), label_set)
    return named


def build_dat_view(main_window):
    """Build the Data View: one row per distinct FILE in TOMBA2.DAT, ordered by its first address.
    The Indexed View has a row for every area that uses a file instead.

    Files count as the same when their content is, because an area can have its own copy of a shared
    character. It is built from the Indexed View's tree, which has already typed, hashed and named
    everything.

    Returns the model and sets main_window.dat_view_model, which apply_labels_flat() and the edit
    colouring use.
    """
    model = QStandardItemModel()
    model.setHorizontalHeaderLabels([_tr("Name")])
    root = model.invisibleRootItem()

    # Sort by each file's first-seen address, not by its content hash -
    # a hash has no meaningful order, and address order is what the
    # Indexed View itself reads in.
    by_first_address = sorted(
        main_window.content_item.items(), key=lambda pair: pair[1].data(_ROW_LABEL_DATA)[2]
    )

    # content hash -> this model's item for it, so an address can be
    # resolved to its row via address_content below.
    item_for_content = {}
    for content, source in by_first_address:
        data = source.data(_ROW_LABEL_DATA)
        if not data:
            continue  # an EMPTY slot - nothing to list
        stem, filetype, _address, detail, _content = data
        item = QStandardItem(source.icon(), f"{stem}.{filetype}")
        item.setData(data, _ROW_LABEL_DATA)
        item.setData(source.data(Qt.ItemDataRole.UserRole), Qt.ItemDataRole.UserRole)
        # The AREA slot of the file, copied from the row this one stands for. The Data View has no
        # folders, and the slot is needed to replace the file's bytes - see MainWindow._entry_of.
        item.setData(source.data(Qt.ItemDataRole.UserRole + 2), Qt.ItemDataRole.UserRole + 2)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        item.setToolTip(detail)
        root.appendRow(item)
        item_for_content[content] = item

    # Every address that shares a file's content maps to that file's one
    # row, not just the address that happened to be first - an edit made
    # through any one of them still has to be able to find where to show
    # it (see MainWindow._set_txtd_tree_item_state).
    main_window.dat_view_lookup = {
        address: item_for_content[content]
        for address, content in main_window.address_content.items()
        if content in item_for_content
    }

    main_window.dat_view_model = model
    return model


def content_hashes(main_window):
    """Every distinct file's content hash on this disc, used by LabelSet.score() in game/labels.py.
    Built from the hashes already stored in the tree's rows.
    """
    return set(main_window.content_item)


def row_label_data(item):
    """(stem, type, address, tooltip, content hash) for a file row, or
    None if this item isn't one (a folder, a VRAM row). The content hash
    is what a rename actually keys on - see game/labels.py."""
    return item.data(_ROW_LABEL_DATA)


def area_index_of(item):
    """The AREA number this item is, or None if it isn't an AREA
    folder. Public counterpart of _chunk_index_of."""
    return _chunk_index_of(item) if item.parent() is None else None


class LabelNameDelegate(QStyledItemDelegate):
    """Renaming in the tree edits only the name.

    A row reads "8-1B724 Town of the Fishermen.MDAT", where the id, offset and type are facts about
    the file. The editor opens on the name alone, and `renamed(item, text)` is called with what was
    typed.
    """

    def __init__(self, renamed, parent=None):
        super().__init__(parent)
        self._renamed = renamed

    @staticmethod
    def _current_name(item):
        data = row_label_data(item)
        if data:
            stem = data[0]
            # Split the type off from the right. The row may show a name from the labels file
            # instead of data[1].
            text = item.text().rsplit(".", 1)[0]
            if text.startswith(stem):
                text = text[len(stem) :]
            return text.strip()
        index = area_index_of(item)
        if index is not None:
            text = item.text()[len("AREA_XX") :]
            return text.rsplit(" (", 1)[0].strip() if " (" in text else text.strip()
        return item.text()

    def setEditorData(self, editor, index):
        item = index.model().itemFromIndex(index)
        editor.setText(self._current_name(item) if item else "")
        editor.setProperty("shown", editor.text())

    def setModelData(self, editor, model, index):
        item = model.itemFromIndex(index)
        if item is not None and editor.text() != editor.property("shown"):
            self._renamed(item, editor.text())


def _chunk_index_of(area_item):
    """The number out of an "AREA_04 Something (41)" folder label."""
    text = area_item.text()
    if not text.startswith("AREA_"):
        return None
    try:
        return int(text.split("_", 1)[1][:2], 16)
    except ValueError:
        return None


def _area_name_from_mdat(area_item, label_set):
    """The name of the first named MDAT in this area, which is the level's name. Empty for areas
    with only trail files or with an unnamed level.
    """
    for row in range(area_item.rowCount()):
        folder = area_item.child(row)
        for k in range(folder.rowCount()):
            data = folder.child(k).data(_ROW_LABEL_DATA)
            if not data or data[1] != "MDAT":
                continue
            label = label_set.get(data[4])
            if label and label.name:
                return label.name
    return ""


def parse_idx_file(main_window, cd_folder):
    idx_path = os.path.join(cd_folder, "TOMBA2.IDX")
    dat_path = os.path.join(cd_folder, "TOMBA2.DAT")
    img_path = os.path.join(cd_folder, "TOMBA2.IMG")

    IDX = open(idx_path, "rb")
    DAT = open(dat_path, "rb")
    IMG = open(img_path, "rb")

    main_window.dat_file = dat_path

    chunk_size = 0x800
    trailer = 0x700

    model = QStandardItemModel()
    model.setHorizontalHeaderLabels([_tr("Name")])
    root_item = model.invisibleRootItem()

    # (chunk_index, file_index) -> the QStandardItem for that TXTD/TXT2 file, so
    # TXTDViewer/TXT2Viewer edits can be reflected here too (see
    # MainWindow._set_txtd_tree_item_state). Both types share this dict, because (chunk_index,
    # file_index) is unique per SDAT slot. Reset on every parse.
    main_window.txtd_item_lookup = {}

    # DAT address -> [(chunk_index, file_index), ...] for every TXTD/TXT2. Several areas can point
    # at one file, so an edit made under one of them has to show under all (see
    # MainWindow.on_txtd_content_changed and _set_txtd_tree_item_state).
    main_window.address_locations = {}

    # DAT address -> {chunk_index, ...} for every kind of file. When several models or skeletons
    # could fit, one that the current area uses is the better guess (see MainWindow._smst_candidates
    # and formats/animation/game_rest.py).
    main_window.area_membership = {}

    # DAT address -> the first QStandardItem for it, of any type. The Data View tab is built from
    # this (one row per address), and uses it to go to the file in the Indexed View.
    main_window.address_item = {}

    # address_content: DAT address -> hash of the file's content, for every address. content_item:
    # hash -> the first item with it, one per distinct file, which is what the Data View lists.
    # Areas have their own copies of shared files, so only the hash shows that two rows are the same
    # file (see game/labels.py).
    main_window.address_content = {}
    main_window.content_item = {}

    # DAT address -> every Indexed View row for it, of any type. address_locations above covers only
    # the text files. A trail file is listed under several areas, and replacing it has to change the
    # colour of all those rows.
    main_window.address_rows = {}

    # (address, size) -> (type, tooltip) for every file, so the trail's
    # repeated copies are only read once.
    entry_types = {}

    folder_icon = main_window.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
    file_icon = main_window.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

    for chunk_index in range(int(os.path.getsize(idx_path) / chunk_size)):
        IDX.seek(chunk_index * chunk_size)
        img_start, img_end, dat_start, dat_end, pointer_amount = struct.unpack("<5I", IDX.read(20))

        IMG.seek(img_start)
        imgdata = IMG.read(img_end - img_start)

        DAT.seek(dat_start)
        datdata = DAT.read(dat_end - dat_start)

        sdat_pointers = [
            main_window.tuplify(item)
            for item in struct.unpack("<{:d}I".format(pointer_amount), IDX.read(pointer_amount * 4))
        ]

        IDX.seek(chunk_index * chunk_size + (chunk_size - trailer))
        traildata = struct.unpack("<{:d}I".format(trailer >> 2), IDX.read(trailer))
        trail_list = []
        for t in range(0, len(traildata), 2):
            dat_trail_start, dat_trail_end = traildata[t], traildata[t + 1]
            dat_trail_size = dat_trail_end - dat_trail_start
            if dat_trail_size != 0:
                trail_list.append((dat_trail_start, dat_trail_end, dat_trail_size))

        area_item = QStandardItem(folder_icon, f"AREA_{chunk_index:02X}")
        # The only folder that can be renamed. The NN_DATA / NN_VRAM / NN_TRAIL folders below are
        # fixed.
        area_item.setFlags(area_item.flags() | Qt.ItemFlag.ItemIsEditable)
        root_item.appendRow(area_item)

        if datdata:
            sdat_item = QStandardItem(folder_icon, f"{chunk_index:02X}_DATA")
            sdat_item.setFlags(sdat_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            area_item.appendRow(sdat_item)
            for i in range(len(sdat_pointers)):
                id, offset = sdat_pointers[i]
                if i < len(sdat_pointers) - 1:
                    next_offset = sdat_pointers[i + 1][1]
                else:
                    next_offset = dat_end - dat_start

                size = next_offset - offset
                filetype, detail, content = _entry_type(DAT, dat_start + offset, size, entry_types)
                stem = f"{id}-{offset:04X}"
                file_item = QStandardItem(file_icon, f"{stem}.{filetype}")

                # ✅ Store basic data
                file_item.setData((id, dat_start, offset, size), Qt.ItemDataRole.UserRole)
                # ✅ Store AREA and file index
                file_item.setData((chunk_index, i), Qt.ItemDataRole.UserRole + 2)

                if filetype == EMPTY_TYPE:
                    # An empty slot shares its address with the entry
                    # after it, so leaving the label data off is what
                    # keeps apply_labels away from it - otherwise it
                    # takes that file's name and the area looks like it
                    # holds the same thing twice. Nothing to rename
                    # either, so the row isn't editable.
                    file_item.setFlags(file_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    file_item.setForeground(QBrush(QColor(EMPTY_ROW_COLOR)))
                    file_item.setToolTip(_tr('id {0}, {1}').format(id, detail))
                else:
                    file_item.setData(
                        (stem, filetype, dat_start + offset, f"id {id}, {detail}", content), _ROW_LABEL_DATA
                    )
                    file_item.setFlags(file_item.flags() | Qt.ItemFlag.ItemIsEditable)
                    file_item.setIcon(_type_icon(main_window, filetype, file_icon))
                    main_window.area_membership.setdefault(dat_start + offset, set()).add(chunk_index)
                    main_window.address_rows.setdefault(dat_start + offset, []).append(file_item)
                    main_window.address_item.setdefault(dat_start + offset, file_item)
                    main_window.address_content[dat_start + offset] = content
                    main_window.content_item.setdefault(content, file_item)
                    if filetype in ("TXTD", "TXT1", "TXT2"):
                        # TXT1 and TXT2 are the same layout under different
                        # SDAT ids - separate labels, one viewer.
                        file_path = f"{dat_start + offset:08X}.{filetype.lower()}"
                        file_item.setData(file_path, Qt.ItemDataRole.UserRole + 1)
                        main_window.txtd_item_lookup[(chunk_index, i)] = file_item
                        main_window.address_locations.setdefault(dat_start + offset, []).append(
                            (chunk_index, i)
                        )

                sdat_item.appendRow(file_item)

        if traildata:
            trail_item = QStandardItem(folder_icon, f"{chunk_index:02X}_TRAIL")
            trail_item.setFlags(trail_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            area_item.appendRow(trail_item)
            for i in range(len(trail_list)):
                adr, end, sz = trail_list[i]
                # The trailer has no type id, so the type is detected from the data (see _trail_type
                # above).
                filetype, tooltip, content = _entry_type(DAT, adr, sz, entry_types)
                stem = f"{adr:04X}-{end:04X}"
                trail_file_item = QStandardItem(
                    _type_icon(main_window, filetype, file_icon), f"{stem}.{filetype}"
                )
                trail_file_item.setFlags(trail_file_item.flags() | Qt.ItemFlag.ItemIsEditable)
                trail_file_item.setData(("trail", adr, end - adr, dat_start), Qt.ItemDataRole.UserRole)
                trail_file_item.setData(
                    (chunk_index, i), Qt.ItemDataRole.UserRole + 2
                )  # ✅ NEW for trail files
                trail_file_item.setData((stem, filetype, adr, tooltip, content), _ROW_LABEL_DATA)
                trail_file_item.setToolTip(tooltip)
                main_window.area_membership.setdefault(adr, set()).add(chunk_index)
                main_window.address_rows.setdefault(adr, []).append(trail_file_item)
                main_window.address_item.setdefault(adr, trail_file_item)
                main_window.address_content[adr] = content
                main_window.content_item.setdefault(content, trail_file_item)
                trail_item.appendRow(trail_file_item)

        if imgdata:
            # One row, last, for both views of it - Textured VRAM and the
            # plain readings - see psx/vram_viewer.py.
            vram_item = QStandardItem(main_window.vram_icon, f"{chunk_index:02X}.VRAM")
            vram_item.setFlags(vram_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            vram_item.setData(
                ("vram_uncompressed", chunk_index, img_start, img_end - img_start, img_path),
                Qt.ItemDataRole.UserRole,
            )
            vram_item.setToolTip(
                _tr(
                    "TOMBA2.IMG chunk {0:02X}: 0x{1:X} to 0x{2:X}, {3} bytes compressed. The "
                    "viewer can show it with textures or as raw data."
                ).format(chunk_index, img_start, img_end, img_end - img_start)
            )
            area_item.appendRow(vram_item)

        main_window.update_folder_name(area_item)
        if datdata:
            main_window.update_folder_name(sdat_item)
        if traildata:
            main_window.update_folder_name(trail_item)

    main_window.tree_view.setModel(model)
    main_window.tree_view.selectionModel().selectionChanged.connect(main_window.on_tree_selection_changed)

    # Text files that are identical copies of each other at different addresses.
    #
    # Every cursed area has a purified one with the same text: 05/1B, 06/1C, 08/1E, 09/1F, 0A/20,
    # 0B/21, 0C/22. They are separate files, so translating one leaves the other as it was. Keyed by
    # content hash, so a pair that is no longer identical is not listed. The copy a level added in
    # the editor has is its own.
    from game.levels import new_levels

    main_window.txtd_twins = {}
    same = {}
    for address in main_window.address_locations:
        key = main_window.address_content.get(address)
        own = all(chunk >= new_levels.FIRST for chunk, _file in main_window.address_locations[address])
        if key and not own:
            same.setdefault(key, []).append(address)
    for addresses in same.values():
        if len(addresses) > 1:
            for one in addresses:
                main_window.txtd_twins[one] = sorted(other for other in addresses if other != one)

    # One row per address, built from the finished tree above - see its docstring.
    build_dat_view(main_window)
    main_window.dat_view.setModel(main_window.dat_view_model)

    # Names last, over the finished tree - see apply_labels above.
    main_window.load_labels_for_disc(idx_path)

    # The Dialogues tab needs the reverse of TXTD's Play lookup. Give it
    # every text row in the IDX now, before a particular TXTD is opened.
    catalog = []
    for (area, _slot), item in main_window.txtd_item_lookup.items():
        row = row_label_data(item)
        source = item.data(Qt.ItemDataRole.UserRole)
        if row and source and row[1] == "TXTD":
            _id, dat_start, offset, _size = source
            catalog.append((area, dat_start + offset, main_window.overlay_name_for_area(area), item.text()))
    main_window.voice_panel.set_text_catalog(dat_path, catalog)
