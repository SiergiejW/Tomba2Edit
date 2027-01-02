"""3D files other than OBJ and glTF, turned into a GLB by Blender itself."""

import json
from pathlib import Path
import re
import subprocess
import tempfile

from formats.blender import blend_export
from formats.blender.obj_exchange import ExchangeError
from gui.i18n import tr as _tr

NATIVE = ('.obj', '.glb', '.gltf')
# Each one's Blender importers, the newest first; a version has some of them.
IMPORTERS = {
    '.fbx': ('wm.fbx_import', 'import_scene.fbx'),
    '.dae': ('wm.collada_import',),  # gone from Blender 5
    '.ply': ('wm.ply_import', 'import_mesh.ply'),
    '.stl': ('wm.stl_import', 'import_mesh.stl'),
    '.abc': ('wm.alembic_import',),
    '.usd': ('wm.usd_import',),
    '.usda': ('wm.usd_import',),
    '.usdc': ('wm.usd_import',),
    '.usdz': ('wm.usd_import',),
}
READ = r'''
import bpy, json, os, sys
job = json.load(open(sys.argv[sys.argv.index("--") + 2], encoding="utf8"))
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)
for name in job["importers"]:
    group, name = name.split(".")
    call = getattr(getattr(bpy.ops, group), name)
    try:
        call.get_rna_type()
    except KeyError:
        continue
    extra = {"as_background_job": False} if name == "alembic_import" else {}
    call(filepath=job["model"], **extra)
    break
else:
    print("NO_IMPORTER")
    sys.stdout.flush()
    os._exit(0)
'''


def file_filter():
    """For a file dialog: everything a model can come from."""
    blender = ' '.join('*' + ext for ext in ('.blend', *IMPORTERS))
    return ';;'.join(
        (
            _tr('3D models') + f' (*.glb *.gltf *.obj {blender})',
            'glTF 2.0 (*.glb *.gltf)',
            'Wavefront OBJ (*.obj)',
            'FBX (*.fbx)',
            _tr('Blender scene (*.blend)'),
            _tr("Other formats, imported with Blender") + f' ({blender})',
        )
    )


def as_native(path):
    """`path` itself if the importer reads it, else a GLB made from it."""
    path = Path(path)
    kind = path.suffix.lower()
    if kind in NATIVE:
        return path
    try:
        if kind == '.blend':
            return blend_export.blend_to_glb(path, allow_missing=True)
        if kind in IMPORTERS:
            return _through_blender(path, IMPORTERS[kind])
    except (blend_export.BlenderMissing, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise ExchangeError(str(exc)) from exc
    raise ExchangeError(
        _tr('{0} files are not supported. Export the model as glTF (.glb), FBX or OBJ.').format(
            kind or path.name
        )
    )


def _through_blender(path, importers):
    out = Path(tempfile.mkdtemp(prefix='tomba-model-')) / (path.stem + '.glb')
    with tempfile.TemporaryDirectory(prefix='tomba-model-job-') as folder:
        script, job = Path(folder) / 'convert.py', Path(folder) / 'job.json'
        script.write_text(READ + blend_export.SCRIPT, encoding='utf8')
        job.write_text(
            json.dumps(
                dict(
                    model=str(path.resolve()),
                    importers=importers,
                    files={},
                    blends=[],
                    allow_missing=True,
                    report=str(Path(folder) / 'report.json'),
                )
            ),
            encoding='utf8',
        )
        for blender in blend_export.blenders():
            done = subprocess.run(
                [
                    blender,
                    '--factory-startup',
                    '--disable-autoexec',
                    '-b',
                    '--python',
                    str(script),
                    '--',
                    str(out),
                    str(job),
                ],
                capture_output=True,
                encoding='utf8',
                errors='replace',
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if 'NO_IMPORTER' not in done.stdout:
                break
        else:
            raise ExchangeError(
                _tr(
                    'The installed Blender can no longer read {0} files. Export the model as glTF (.glb), '
                    'FBX or OBJ.'
                ).format(path.suffix.lower())
            )
    if 'BLEND_EXPORT_OK' not in done.stdout or not out.is_file():
        text = re.sub(r'\s+$', '', done.stdout + done.stderr)[-1200:]
        raise ExchangeError(_tr('Blender could not read {0}:\n{1}').format(path.name, text))
    return out
