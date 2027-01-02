"""Imports a .blend by running Blender in the background.

Every visible mesh is evaluated with its modifiers, split by its bone_N vertex groups and written to
a GLB as objects named part_NN. Meshes without those groups keep their names, and the importer
places them by the nearest surface of the skeleton's body.

If the .blend has no packed images, they are looked for by file name beside it and in whatever the
user points to: a folder, a .zip or another .blend.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
from gui.i18n import tr as _tr

SCRIPT = r'''
import bpy, bmesh, json, os, re, sys
out, job = sys.argv[sys.argv.index("--") + 1:][:2]
job = json.load(open(job, encoding="utf8"))
scene = bpy.context.scene

def file_name(img):
    name = re.split(r"[\\/]", img.filepath)[-1] if img.filepath else re.sub(r"\.\d{3}$", "", img.name)
    return name.lower()

def drawn():
    used = set()
    for o in scene.objects:
        if o.type != "MESH" or not o.visible_get():
            continue
        slots = {p.material_index for p in o.data.polygons}
        for i, slot in enumerate(o.material_slots):
            m = slot.material
            if i in slots and m and m.node_tree:
                used |= {n.image for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}
    return used

def absent(img):
    return (img.source == "FILE" and img.packed_file is None
            and not os.path.isfile(bpy.path.abspath(img.filepath)))

want = {img for img in drawn() if absent(img)}
found = {}
for img in sorted(want, key=lambda i: i.name):
    path = job["files"].get(file_name(img))
    if path:
        img.filepath = path
        img.reload()
        found[img] = path
for blend in job["blends"]:
    left = [i for i in want if i not in found]
    if not left:
        break
    with bpy.data.libraries.load(blend, link=False) as (src, dst):
        dst.images = list(src.images)
    packed = {}
    for img in dst.images:
        if img is not None and img.packed_file is not None:
            packed.setdefault(file_name(img), img)
    for img in left:
        other = packed.get(file_name(img))
        if other is not None:
            img.user_remap(other)
            found[img] = blend
report = {"missing": sorted({file_name(i) for i in want if i not in found}),
          "found": {file_name(i): p for i, p in found.items()}}
json.dump(report, open(job["report"], "w", encoding="utf8"))
if report["missing"] and not job["allow_missing"]:
    print("BLEND_PICTURES_MISSING")
    sys.stdout.flush()
    os._exit(0)

dg = bpy.context.evaluated_depsgraph_get()
made = []
for obj in [o for o in scene.objects if o.type == "MESH" and o.visible_get()]:
    names = {g.index: g.name for g in obj.vertex_groups}
    called = obj.name
    obj.name = "source of " + called        # so its pieces can keep the name the user knows
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    mesh.transform(obj.matrix_world)
    bone_of = {}
    for p in mesh.polygons:
        votes = {}
        for vi in p.vertices:
            for g in mesh.vertices[vi].groups:
                m = re.fullmatch(r"bone_(\d+)", names.get(g.group, ""))
                if m and g.weight > 0:
                    votes[int(m[1])] = votes.get(int(m[1]), 0) + g.weight
        bone_of[p.index] = max(votes, key=votes.get) if votes else None
    for bone in sorted(set(bone_of.values()), key=lambda b: -1 if b is None else b):
        piece = mesh.copy()
        bm = bmesh.new()
        bm.from_mesh(piece)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if bone_of[f.index] != bone], context="FACES")
        bm.to_mesh(piece)
        bm.free()
        if not piece.polygons:
            continue
        label = called if bone is None else f"part_{bone:02d} {called}"
        new = bpy.data.objects.new(label, piece)
        scene.collection.objects.link(new)
        made.append(new)
for o in scene.objects:
    o.select_set(o in made)
bpy.context.view_layer.objects.active = made[0] if made else None
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", use_selection=True,
                          export_vertex_color="ACTIVE", export_apply=False)
print("BLEND_EXPORT_OK", len(made))
'''


class BlenderMissing(RuntimeError):
    pass


class PicturesMissing(RuntimeError):
    """The .blend names pictures that are neither packed nor found; `names`
    are their file names."""

    def __init__(self, blend, names):
        self.names = list(names)
        super().__init__(
            _tr(
                '{0} does not contain these pictures, and they are not beside it: {1}. '
                'In Blender use File, External Data, Pack Resources and save, or choose the '
                'folder, .zip or .blend that has them.'
            ).format(Path(blend).name, ", ".join(names))
        )


PICTURES = (".png", ".tga", ".bmp", ".jpg", ".jpeg", ".tif", ".tiff", ".webp")


def _picture_files(blend, pictures, folder):
    """({file name: path}, [.blend paths]) out of `pictures` - folders, zips,
    single pictures, .blends - then the .blend's own folder. The first of a
    name wins. Zips are unpacked flat into `folder`."""
    files, blends = {}, []

    def add(path):
        if path.suffix.lower() in PICTURES:
            files.setdefault(path.name.lower(), str(path.resolve()))

    for n, source in enumerate(Path(p) for p in pictures):
        if source.is_dir():
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    add(path)
        elif source.suffix.lower() == ".blend":
            blends.append(str(source.resolve()))
        elif source.suffix.lower() == ".zip":
            into = Path(folder) / f"zip{n}"
            into.mkdir()
            with zipfile.ZipFile(source) as z:
                for info in z.infolist():
                    name = Path(info.filename.replace("\\", "/")).name
                    if (
                        info.is_dir()
                        or Path(name).suffix.lower() not in PICTURES
                        or info.file_size > 64 << 20
                    ):
                        continue
                    (into / name).write_bytes(z.read(info))
                    add(into / name)
        elif source.is_file():
            add(source)
    for path in sorted(Path(blend).resolve().parent.iterdir()):
        if path.is_file():
            add(path)
    return files, blends


def find_blender():
    """Newest blender.exe in the usual places, or BLENDER in the environment."""
    return blenders()[0]


def blenders():
    """Every Blender to be found, the one to use first."""
    given = [p for p in (os.environ.get("BLENDER"), shutil.which("blender")) if p and Path(p).is_file()]
    candidates = []
    for root in (
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ):
        base = Path(root) / "Blender Foundation"
        if base.is_dir():
            candidates += [p for p in base.glob("*/blender.exe")]
    if not given and not candidates:
        raise BlenderMissing(
            _tr(
                "Blender was not found. Install it, or set BLENDER to blender.exe, "
                "or export a .glb from Blender yourself."
            )
        )

    def version(path):
        digits = [int(x) for x in path.parent.name.replace("Blender", "").strip().split(".") if x.isdigit()]
        return digits or [0]

    return given + [str(p) for p in sorted(candidates, key=version, reverse=True)]


def blend_to_glb(blend, out=None, blender=None, timeout=300, pictures=(), allow_missing=False):
    """Path of a GLB made from `blend` (a temporary file unless `out`).
    `pictures`: folders, .zips, .blends or files to look in for pictures the
    .blend does not have packed; PicturesMissing if some are still not found
    (unless `allow_missing`)."""
    blender = blender or find_blender()
    if out is None:
        out = Path(tempfile.mkdtemp(prefix="tomba-blend-")) / (Path(blend).stem + ".glb")
    with tempfile.TemporaryDirectory(prefix="tomba-blend-job-") as folder:
        script, job, report = (Path(folder) / n for n in ("export.py", "job.json", "report.json"))
        files, blends = _picture_files(blend, pictures, folder)
        script.write_text(SCRIPT, encoding="utf8")
        job.write_text(
            json.dumps(dict(files=files, blends=blends, report=str(report), allow_missing=allow_missing)),
            encoding="utf8",
        )
        done = subprocess.run(
            [
                blender,
                "--disable-autoexec",
                "-b",
                str(blend),
                "--python",
                str(script),
                "--",
                str(out),
                str(job),
            ],
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if "BLEND_PICTURES_MISSING" in done.stdout:
            raise PicturesMissing(blend, json.loads(report.read_text(encoding="utf8"))["missing"])
    if "BLEND_EXPORT_OK" not in done.stdout or not Path(out).is_file():
        tail = (done.stdout + done.stderr)[-1500:]
        raise RuntimeError(_tr('Blender could not export {0}:\n{1}').format(Path(blend).name, tail))
    return Path(out)
