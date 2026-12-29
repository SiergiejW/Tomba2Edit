"""Export one self-contained Blender script. No add-on or glTF bone conversion required."""

import json
from pathlib import Path
from formats.animation.clip_edit import motion
from gui.i18n import tr as _tr


def write_script(path, owner, clip, frames):
    view = owner.viewer
    model = view.model_data
    pieces = []
    first = view.pose_first_group
    for i, (name, parent) in enumerate(owner._hierarchy):
        pivot = owner._pivots[i]
        offset = pivot if parent is None else pivot - owner._pivots[parent]
        vertices, faces = [], []
        for g in view.groups:
            index = g.index - first
            if not 0 <= index < len(owner._hierarchy):
                index = view.pose_spares.get(g.index)
            if index != i or g.index in view.hidden_groups:
                continue
            start = g.first_vertex
            end = start + g.vertex_count
            base = len(vertices)
            vertices.extend([(v - pivot).tolist() for v in model['vertices'][start:end]])
            faces.extend(
                [[j - start + base for j in face] for face in model['faces'] if start <= face[0] < end]
            )
        pieces.append([name, parent, offset.tolist(), vertices, faces])
    doc = dict(
        clip=motion(clip, frames),
        parts=pieces,
        fps=owner._tick_rate,
        title=_tr("Export edited clip"),
        error=_tr("Root motion is outside the signed 12-bit range."),
    )
    path = Path(path)
    path.write_text(
        "import json\nDATA = json.loads("
        + repr(json.dumps(doc))
        + ")\n"
        + "OUTPUT = "
        + repr(str(path.with_suffix('.json')))
        + "\n"
        + SCRIPT,
        encoding='utf8',
    )


SCRIPT = r"""
import bpy
import math
from mathutils import Vector
from pathlib import Path

clip = DATA['clip']
keys = clip['keys']
parts = DATA['parts']


def make(name, mesh=None):
    ob = bpy.data.objects.new(name, mesh)
    collection.objects.link(ob)
    ob.rotation_mode = 'XYZ'
    return ob


ticks = []
end = 1
for key in keys:
    ticks.append(end)
    end += key['ticks']

# Re-running this text after reopening a .blend restores the export panel.
# Start a separate scene so the default cube and any existing work stay intact.
scene = bpy.context.scene
if scene.get('anmp_output') == OUTPUT:
    root = next(ob for ob in scene.objects if ob.get('anmp_index') == -1)
    bones = sorted((ob for ob in scene.objects if ob.get('anmp_index', -1) >= 0),
                   key=lambda ob: ob['anmp_index'])
else:
    scene = bpy.data.scenes.new('ANMP')
    bpy.context.window.scene = scene
    scene['anmp_output'] = OUTPUT
    collection = bpy.data.collections.new('ANMP')
    scene.collection.children.link(collection)
    basis = make('ANMP')
    basis.rotation_euler.x = math.pi/2
    basis.scale = (.01,)*3
    root = make('Root motion')
    root.parent = basis
    root.empty_display_size = 12
    bones = []
    for i, (name, parent, offset, vertices, faces) in enumerate(parts):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        bones.append(make(f'{i:02} {name}', mesh))
    for ob, (_, parent, offset, *_) in zip(bones, parts):
        ob.parent = root if parent is None else bones[parent]
        ob.location = offset

    for tick, key in zip(ticks, keys):
        x, y, z = key['root'] or [0, 0, 0]
        root.location = z, -y, x
        root.keyframe_insert('location', frame=tick)
        for i, ob in enumerate(bones[:len(key['limbs'])]):
            x, y, z = key['limbs'][i]
            angles = Vector((z, -y, x)) * (math.tau / 4096)
            for j, a in enumerate(angles):
                ob.rotation_euler[j] += math.remainder(a-ob.rotation_euler[j], math.tau)
            ob.keyframe_insert('rotation_euler', frame=tick)
            if key['scales']:
                x, y, z = key['scales'][i]
                ob.scale = Vector((z, y, x))/4096
                ob.keyframe_insert('scale', frame=tick)
    scene.frame_start, scene.frame_end = 1, end-1
    scene.render.fps = DATA['fps']
    scene.render.fps_base = 1
    for obj in [root]+bones:
        if not obj.animation_data:
            continue
        action = obj.animation_data.action
        if hasattr(action, 'fcurves'):
            curves = action.fcurves
        else:
            curves = action.layers[0].strips[0].channelbag(obj.animation_data.action_slot).fcurves
        for curve in curves:
            for point, key in zip(curve.keyframe_points, keys):
                point.interpolation = 'LINEAR' if key['blend'] and curve.data_path != 'scale' else 'CONSTANT'
    scene.frame_set(1)

    root['anmp_index'] = -1
    for i, ob in enumerate(bones):
        ob['anmp_index'] = i
    bpy.context.view_layer.objects.active = bones[0]
    bones[0].select_set(True)


def save_clip(path):
    before = scene.frame_current
    try:
        for frame, key in zip(ticks, keys):
            scene.frame_set(frame)
            if key['root']:
                z, y, x = root.location
                key['root'] = [round(x), round(-y), round(z)]
                if any(v < -2048 or v > 2047 for v in key['root']):
                    raise ValueError(DATA['error'])
            for i, ob in enumerate(bones[:len(key['limbs'])]):
                z, y, x = ob.rotation_euler
                key['limbs'][i] = [round(v*4096/math.tau) % 4096 for v in (x, -y, z)]
                if key['scales']:
                    z, y, x = ob.scale
                    key['scales'][i] = [round(v*512)*8 for v in (x, y, z)]
        Path(path).write_text(json.dumps(clip, indent=2), encoding='utf8')
    finally:
        scene.frame_set(before)


class ANMP_OT_save(bpy.types.Operator):
    bl_idname = 'anmp.save_clip'
    bl_label = DATA['title']
    filepath: bpy.props.StringProperty(subtype='FILE_PATH', default=OUTPUT)
    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}
    def execute(self, context):
        try:
            save_clip(bpy.path.ensure_ext(self.filepath, '.json'))
        except (ValueError, OSError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANMP_PT_clip(bpy.types.Panel):
    bl_label = 'ANMP'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'ANMP'
    def draw(self, context):
        self.layout.operator('anmp.save_clip', icon='EXPORT')


for cls in (ANMP_OT_save, ANMP_PT_clip):
    old = getattr(bpy.types, cls.__name__, None)
    if old:
        bpy.utils.unregister_class(old)
    bpy.utils.register_class(cls)
"""
