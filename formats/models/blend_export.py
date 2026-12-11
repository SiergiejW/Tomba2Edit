"""A .blend straight into the importer, through Blender itself.

Blender is run in the background on the file: every visible mesh is
evaluated (modifiers such as Mirror applied), split by the bone_N vertex
groups a skinned export from this tool leaves behind - a face going to
the group most of its corners carry - and written as a GLB whose objects
are named part_NN. Ungrouped meshes keep their own names, and the
importer places them by the nearest surface of the skeleton's body.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from gui.i18n import tr as _tr

SCRIPT = r'''
import bpy, bmesh, re, sys
out = sys.argv[sys.argv.index("--") + 1]
scene = bpy.context.scene
dg = bpy.context.evaluated_depsgraph_get()
made = []
for obj in [o for o in scene.objects if o.type == "MESH" and o.visible_get()]:
    names = {g.index: g.name for g in obj.vertex_groups}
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
        label = obj.name if bone is None else f"part_{bone:02d} {obj.name}"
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


def find_blender():
    """Newest blender.exe in the usual places, or BLENDER in the environment."""
    found = os.environ.get("BLENDER")
    if found and Path(found).is_file():
        return found
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    candidates = []
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        base = Path(root) / "Blender Foundation"
        if base.is_dir():
            candidates += [p for p in base.glob("*/blender.exe")]
    if not candidates:
        raise BlenderMissing(_tr("Blender was not found. Install it, or set BLENDER to blender.exe, "
                             "or export a .glb from Blender yourself."))

    def version(path):
        digits = [int(x) for x in path.parent.name.replace("Blender", "").strip().split(".") if x.isdigit()]
        return digits or [0]
    return str(max(candidates, key=version))


def blend_to_glb(blend, out=None, blender=None, timeout=300):
    """Path of a GLB made from `blend` (a temporary file unless `out`)."""
    blender = blender or find_blender()
    if out is None:
        out = Path(tempfile.mkdtemp(prefix="tomba-blend-")) / (Path(blend).stem + ".glb")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf8") as f:
        f.write(SCRIPT)
        script = f.name
    try:
        done = subprocess.run([blender, "-b", str(blend), "--python", script, "--", str(out)],
                              capture_output=True, text=True, timeout=timeout)
    finally:
        os.unlink(script)
    if "BLEND_EXPORT_OK" not in done.stdout or not Path(out).is_file():
        tail = (done.stdout + done.stderr)[-1500:]
        raise RuntimeError(_tr('Blender could not export {0}:\n{1}').format(Path(blend).name, tail))
    return Path(out)
