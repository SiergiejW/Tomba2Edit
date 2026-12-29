"""New geometry in the level on screen, out of a model file. What is there stays, packet for packet."""

from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
from PyQt6.QtCore import Qt

from formats.level_geometry import mdat
from formats.blender import foreign
from formats.blender.obj_exchange import ExchangeError, _cell_size, records
from formats.level_drawmaps.drwa_parser import parse_drwa
from gui.i18n import tr as _tr
from gui.dialogs.geometry_exchange import prepare_import, probe_import
from gui.dialogs.geometry_import_dialog import GeometryImportDialog

NEAR = 4500  # how much of the level round the spot the preview draws


def meshes(idx_path, dat_path, chunk):
    """The area's level meshes as entries the main window can stage: its own, then the trailer's."""
    from formats.archive import format_detect, repacker

    out = [
        {
            'kind': 'sdat',
            'area': chunk,
            'file_idx': index,
            'address': start + offset,
            'size': size,
            'key': (chunk, index),
        }
        for index, start, offset, size in mdat.area_mdat_entries(idx_path, dat_path, chunk)
    ]
    for start, end in repacker.parse_idx(idx_path)[chunk]['trail_ranges']:
        found = start and format_detect.identify_at(dat_path, start, end - start)
        if found and found[0].kind == 'MDAT':
            out.append(
                {
                    'kind': 'trail',
                    'trail': start,
                    'address': start,
                    'size': end - start,
                    'key': ('trail', start),
                }
            )
    return out


def _distance(faces, point):
    return min((max(abs(a - b) for a, b in zip(v, point)) for f in faces for v in f.vertices), default=1e9)


def _near(faces, point):
    close = [f for f in faces if all(abs(f.vertices[0][a] - point[a]) < NEAR for a in (0, 2))]
    return close or faces


def spot(viewer, point=None):
    """Where the new model stands to begin with: the surface in the middle of the view."""
    if point is None:
        point = viewer.placement_point(viewer.width() / 2, viewer.height() / 2)
    return tuple(float(round(v)) for v in point) if point is not None else None


def within(blob, cell, faces, point):
    """`point`, or the nearest corner of the mesh to it when the game's grid of the mesh does not reach that far."""
    grid = parse_drwa(blob)
    cell = cell or _cell_size(grid)
    if 0 <= point[0] < grid.width * cell and 0 <= point[2] < grid.height * cell:
        return point
    corners = (
        v
        for f in faces
        for v in f.vertices
        if 0 <= v[0] < grid.width * cell and 0 <= v[2] < grid.height * cell
    )
    return tuple(
        map(float, min(corners, key=lambda v: sum((a - b) ** 2 for a, b in zip(v, point)), default=point))
    )


def add(panel, point=None):
    """Ask for a model and put it in the level."""
    window, scene = panel.window(), panel.scene
    title = _tr('Add geometry')
    if scene is None or panel._loading:
        return
    if not panel.can_add_geometry():
        QMessageBox.information(panel, title, _tr("This level has no mesh for adding geometry."))
        return
    point = spot(panel.viewer, point)
    path, _ = QFileDialog.getOpenFileName(panel, title, '', foreign.file_filter())
    if not path or not panel.apply_changes():
        return
    try:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            path = foreign.as_native(path)
            found = [
                (entry, window._entry_bytes(entry))
                for entry in meshes(panel.idx_path, panel.dat_path, scene.chunk_index)
            ]
            found = [(entry, blob, [r.face for r in records(blob, 'MDAT')]) for entry, blob in found]
        finally:
            QApplication.restoreOverrideCursor()
        if not found:
            raise ExchangeError(_tr("This level has no mesh for adding geometry."))
        if point is None:
            entry, blob, there = max(found, key=lambda f: len(f[2]))
        else:
            entry, blob, there = min(found, key=lambda f: _distance(f[2], point))
        growth, cell = window._geometry_growth_budget(entry), window._geometry_cell_size(entry)
        point = point and within(blob, cell, there, point)
        if growth <= 0:
            raise ExchangeError(_tr("This level does not have enough free memory for more "
                                    "geometry."))

        def prepare(faces, _mode, source):
            result, textures = prepare_import(
                there + faces,
                source,
                blob,
                'MDAT',
                None,
                growth=growth,
                cell_size=cell,
                install=lambda packets, vram, part, kept: window._prepare_geometry_textures(
                    entry, packets, vram, part, kept
                ),
            )
            result.frames = window._geometry_frame_forecast(entry, result)
            return result, textures

        def probe(faces):
            return window._geometry_frame_forecast(
                entry, probe_import(there + faces, blob, 'MDAT', None, growth=growth, cell_size=cell)
            )

        dialog = GeometryImportDialog(
            path,
            _near(there, point) if point else there,
            'MDAT',
            None,
            prepare,
            panel,
            cell_size=cell,
            probe=probe if window._forecasts_frames(entry) else None,
            at=point,
            room=growth,
        )
        if not dialog.exec():
            return
        result, textures = dialog.prepared
        if textures:
            window._commit_geometry_textures(textures)
        before = window.stage_added_geometry(entry, result)
    except (ValueError, OSError) as exc:
        QMessageBox.critical(panel, title, str(exc))
        return
    faces = result.triangles + result.quads - len(there)
    if _show(panel, title):
        panel.added_geometry.append((panel.chunk, before))
        panel.refresh_geometry_actions()
        panel.viewer.show_status(
            _tr(
                "{0:,} faces added. They have no collision: use Edit collision… in Level "
                "settings to add floors and walls."
            ).format(faces),
            done=True,
        )


def undo(panel):
    """Put back what the level's files were before the last addition."""
    chunk, before = panel.added_geometry[-1]
    if panel._loading or not panel.apply_changes():
        return
    panel.window().restore_added_geometry(before)
    if _show(panel, _tr('Undo added geometry'), chunk):
        panel.added_geometry.pop()
        panel.refresh_geometry_actions()


def _show(panel, title, chunk=None):
    """Write the staged files into the open copy, which is used by the level view."""
    from gui.level.placing import new_level

    return new_level._rewrite(panel, lambda files: {}, panel.chunk if chunk is None else chunk, title)
