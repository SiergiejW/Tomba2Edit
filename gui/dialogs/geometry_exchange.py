"""Blender export/import actions shared by the MDAT and SMST panels."""

from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from formats.blender import foreign as model_files
from formats.blender.obj_exchange import MATERIAL, ExchangeError, export_obj, import_faces, records
from gui.dialogs.geometry_import_dialog import GeometryImportDialog
from gui.i18n import tr as _tr


def prepare_import(
    faces, source, blob, kind, part, *, library=(), growth=0, cell_size=None, install=None, **limits
):
    """(ImportResult, prepared textures or None) for the dialog's faces.

    Faces on the target's own materials go in as they are. The rest are foreign: `source` (an
    obj_textures.Source) is the source of their textures and `install(packets, vram, part, kept)`
    places them in the level without overwriting textures of the kept faces.
    """

    def build(mesh, materials):
        return import_faces(
            mesh,
            blob,
            kind,
            part,
            max_growth=growth,
            material_library=materials,
            cell_size=cell_size,
            growth_alignment=2048,
            **limits,
        )

    kept = [f for f in faces if MATERIAL.fullmatch(f.material)]
    foreign = [f for f in faces if not MATERIAL.fullmatch(f.material)]
    if not foreign:
        return build(faces, library), None
    from formats.blender import obj_textures

    if install is None:
        raise ExchangeError(_tr('Open the model from a disc to install new textures.'))
    staged, vram, made, order = obj_textures.build(foreign, source)

    def named(found):
        # A record does not store its Blender object, and error messages need the object's name.
        return [
            replace(r, face=replace(r.face, object=foreign[order[n]].object)) for n, r in enumerate(found)
        ]

    early = named(records(staged, 'SMST', 0))
    build(kept + [r.face for r in early], list(library) + early)  # geometry errors before the slow part
    textures = install(staged, vram, part, obj_textures.packets(kept))
    textures['library'] = named(textures['library'])
    result = build(kept + [r.face for r in textures['library']], list(library) + textures['library'])
    report = textures['report']
    parts = [
        _tr("{0} materials copied unchanged").format(made['copied']) if made['copied'] else '',
        _tr('{0} reduced to 16 colours').format(made['reduced']) if made['reduced'] else '',
        (
            _tr('{0} of them resampled to {1} texels').format(made['resized'], made['tile'])
            if made['resized']
            else ''
        ),
        _tr('{0} plain colours').format(made['flat']) if made['flat'] else '',
    ]
    result.note += (
        _tr(' Textures: ')
        + ', '.join(p for p in parts if p)
        + _tr("; {0} regions and {1} palettes installed, {2} shrunk to fit the level's VRAM.").format(
            report['rectangles'], report['palettes'], len(report['shrunk'])
        )
    )
    return result, textures


def probe_import(faces, blob, kind, part, *, library=(), growth=0, cell_size=None):
    """The ImportResult of these faces without textures: foreign faces have plain colours. Fast, and
    enough for the frame-buffer forecast, which only needs the positions of the packets.
    """
    from formats.blender import obj_textures

    kept = [f for f in faces if MATERIAL.fullmatch(f.material)]
    foreign = [f for f in faces if not MATERIAL.fullmatch(f.material)]
    staged = []
    if foreign:
        packets, _vram, _made, order = obj_textures.build(foreign, obj_textures.Source('flat', images={}))
        staged = [
            replace(r, face=replace(r.face, object=foreign[order[n]].object))
            for n, r in enumerate(records(packets, 'SMST', 0))
        ]
    return import_faces(
        kept + [r.face for r in staged],
        blob,
        kind,
        part,
        max_growth=growth,
        material_library=list(library) + staged,
        cell_size=cell_size,
        growth_alignment=2048,
    )


def install_exchange(panel, kind):
    viewer = panel.viewer

    def selection():
        if viewer.blob is None:
            raise ExchangeError(_tr('Open a model from the disc first.'))
        part = viewer.highlighted_group if kind == 'SMST' else None
        if kind == 'SMST' and part is None:
            raise ExchangeError(_tr('Select the one SMST part to edit in the parts list.'))
        return part

    def export():
        try:
            part = selection()
            stem = kind if part is None else f'SMST_part_{part:03d}'
            path, _ = QFileDialog.getSaveFileName(
                panel, _tr('Export geometry for Blender'), stem + '.obj', 'Wavefront OBJ (*.obj)'
            )
            if not path:
                return
            if not Path(path).suffix:
                path += '.obj'
            export_obj(path, viewer.blob, kind, part, viewer.vram_raw_bytes)
            panel.details.setText(
                _tr(
                    'Exported OBJ, MTL and textures. Blender: File > Import > Wavefront (.obj), '
                    'scale 1, Forward -Z, Up Y. Export with the same axes and scale, '
                    'UVs, Materials and Vertex Colors enabled, Triangulated Mesh disabled. '
                    'Keep T2 material names. Then use Import from Blender here.'
                )
            )
        except (ValueError, OSError) as exc:
            QMessageBox.critical(panel, _tr('Geometry export failed'), str(exc))

    def import_():
        try:
            part = selection()
            if panel.stage_edit is None:
                raise ExchangeError(_tr('Open this resource from a disc row before importing.'))
            path, _ = QFileDialog.getOpenFileName(
                panel,
                (
                    _tr('Replace MDAT geometry')
                    if part is None
                    else _tr('Replace only SMST part {0}').format(part)
                ),
                '',
                model_files.file_filter(),
            )
            if not path:
                return
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                path = model_files.as_native(path)
            finally:
                QApplication.restoreOverrideCursor()
            # MainWindow bounds growth by the known area's RAM pool, including
            # sector padding and every other staged edit. Other builds/areas
            # and stand-alone panels cannot enlarge the resource.
            growth = panel.geometry_growth_budget() if getattr(panel, 'geometry_growth_budget', None) else 0
            cell_size = panel.geometry_cell_size() if getattr(panel, 'geometry_cell_size', None) else None
            library = ()
            if viewer.source:
                source, address, size = viewer.source
                with open(source, 'rb') as stream:
                    stream.seek(address)
                    library = records(stream.read(size), kind, part)

            def prepare(faces, mode, source):
                result, textures = prepare_import(
                    faces,
                    source,
                    viewer.blob,
                    kind,
                    part,
                    library=library,
                    growth=growth,
                    cell_size=cell_size,
                    install=getattr(panel, 'prepare_geometry_textures', None),
                )
                if forecast and not result.unchanged:
                    result.frames = forecast(result)
                if result.frames:
                    # The game's own rule over recorded frames replaces the density guess.
                    result.note = (
                        result.note.replace(' ' + result.warning, '') if result.warning else result.note
                    )
                    result.note += ' ' + result.frames.text()
                return result, textures

            forecast = getattr(panel, 'geometry_frame_forecast', None) if kind == 'MDAT' else None

            def probe(faces):
                """Frame-buffer forecast for these faces, before anything slow is done."""
                found = probe_import(
                    faces, viewer.blob, kind, part, library=library, growth=growth, cell_size=cell_size
                )
                return None if found.unchanged else forecast(found)

            dialog = GeometryImportDialog(
                path,
                [r.face for r in records(viewer.blob, kind, part)],
                kind,
                part,
                prepare,
                panel,
                cell_size=cell_size,
                probe=probe if forecast else None,
            )
            if not dialog.exec():
                return
            result, textures = dialog.prepared
            if textures:
                panel.commit_geometry_textures(textures)
                from psx.vram_viewer import vram_index_image

                if kind == 'SMST':
                    viewer.set_vram(textures['vram'], vram_index_image(textures['vram']))
                else:
                    viewer.set_vram_image(vram_index_image(textures['vram']), textures['vram'])
            if kind == 'SMST':
                panel._apply_edit(
                    result.data,
                    result.note,
                    _tr('Imported part {0}').format(part),
                    _tr('Blender SMST part {0}').format(part),
                )
                panel.table.selectRow(part)
                panel.details.setText(
                    _tr('Imported part {0}. {1} Staged; export the disc/files to save.').format(
                        part, result.note
                    )
                )
            else:
                panel.apply_geometry(result)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(panel, _tr("Geometry import failed. The original was not "
                                            "changed."), str(exc))

    panel.obj_export_action = QAction(_tr('Export Blender OBJ'), panel)
    panel.obj_import_action = QAction(_tr('Import from Blender'), panel)
    panel.obj_export_action.setToolTip(
        _tr('Export the whole MDAT')
        if kind == 'MDAT'
        else _tr('Export only the selected SMST part in its local coordinates')
    )
    panel.obj_import_action.setToolTip(
        (
            _tr('Replace all MDAT geometry; collision stays original')
            if kind == 'MDAT'
            else _tr("Replace only the selected part. The other parts are not changed")
        )
        + _tr(
            '. Takes glTF (.glb), OBJ, and through Blender also .blend, FBX, DAE, PLY, STL, USD and Alembic.'
        )
    )
    panel.obj_export_action.triggered.connect(export)
    panel.obj_import_action.triggered.connect(import_)
    viewer.toolbar.addAction(panel.obj_export_action)
    viewer.toolbar.addAction(panel.obj_import_action)
