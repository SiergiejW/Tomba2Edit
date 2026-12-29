"""Props of a model the level does not have: one out of a file, or one of another level."""

from dataclasses import replace

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from formats.archive.format_detect import smst_groups
from formats.blender import foreign
from formats.models import smst_edit
from formats.blender.obj_exchange import ExchangeError, records
from gui.i18n import tr as _tr
from gui.level.placing import add_geometry, bring_model

# Bytes the game writes to draw all of one: a fifth of the buffer everything in the frame shares.
DENSITY = 0x4000
QUAD = 52, 44  # those bytes for four corners, and what the model file holds of them


def from_file(panel, path, point):
    """Ask how the model of a file should look and give it to the open level: its (file, group), or None if not wanted.
    The files on disk change, see bring_model.Shelf.bring."""
    window, title = panel.window(), _tr('Add a prop / model')
    shelf = bring_model.Shelf(panel)
    number, room = shelf.room(panel.chunk)
    if room < 0x800:
        raise ExchangeError(_tr("This level does not have enough free memory for another model."))
    from gui.dialogs.geometry_exchange import prepare_import
    from gui.dialogs.geometry_import_dialog import GeometryImportDialog

    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        path = foreign.as_native(path)
        around = _around(panel, point)
    finally:
        QApplication.restoreOverrideCursor()
    entry, blob, _parsed = shelf.pack(shelf.pages(panel.chunk)[0])
    base = bring_model.extended(blob, number, [smst_edit.empty_body()])

    def prepare(faces, _mode, source):
        return prepare_import(
            faces,
            source,
            base,
            'SMST',
            number,
            growth=room + 0x800,
            density=DENSITY,
            install=lambda packets, vram, part, kept: window._prepare_geometry_textures(
                entry, packets, vram, None, _with(blob, kept)
            ),
        )

    dialog = GeometryImportDialog(
        path,
        around,
        'SMST',
        number,
        prepare,
        panel,
        at=(0.0, 0.0, 0.0),
        room=min(room, DENSITY * QUAD[1] // QUAD[0]),
        title=title,
    )
    if not dialog.exec():
        return None
    result, textures = dialog.prepared
    _index, start, _tris, _quads, extent = smst_groups(result.data)[number]
    one = smst_edit.rebuild(b"", [bytes(result.data[start : start + extent])])
    with shelf.whole():
        if textures:
            window._commit_geometry_textures(textures)
        shelf.give(one, number, panel.chunk)
    return bring_model.PACK, number


def _with(blob, kept):
    """The level's own models and `kept`: what the new textures have to leave alone."""
    return smst_edit.rebuild(b"", smst_edit.bodies_of(blob) + smst_edit.bodies_of(kept)) if kept else blob


def _around(panel, point):
    """The level round the spot, moved so that the spot is the middle of everything."""
    window, faces = panel.window(), []
    for entry in add_geometry.meshes(panel.idx_path, panel.dat_path, panel.scene.chunk_index):
        faces += [r.face for r in records(window._entry_bytes(entry), 'MDAT')]
    near = add_geometry._near(faces, point) if faces else []
    return [
        replace(f, vertices=tuple(tuple(v - p for v, p in zip(corner, point)) for corner in f.vertices))
        for f in near
    ]


def of_level(panel, chunk, group):
    """Give the open level the model `group` of level `chunk`: its (file, group) here."""
    from game.objects.door_models import Model

    shelf, model = bring_model.Shelf(panel), Model((chunk, group), "", chunk, group)
    with shelf.whole():
        shelf.bring(model, [panel.chunk])
        source = shelf.source(model, panel.chunk)
    if source is None:
        raise ValueError(_tr("This model has no visible geometry."))
    return source
