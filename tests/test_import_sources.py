"""Where a foreign model's textures and vertex colours come from."""

import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from formats.blender.gltf_import import read_gltf
from formats.blender.obj_exchange import ExchangeError, Face, MATERIAL, _linear, records, shades
from formats.blender.obj_textures import Source, build, discover, open_source
from gui.dialogs.geometry_exchange import prepare_import
from gui.dialogs.geometry_import_dialog import GeometryImportDialog
from test_obj_exchange import bank, mdat

PAGE = 'Page_0011_CLUT_79D2'
SQUARE = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]


def write_glb(path, positions, uvs, colours, indices, material='Page 0011 CLUT 79D2', image=None):
    """The smallest GLB: one mesh, one material, perhaps one embedded PNG."""
    chunks, views, accessors = [], [], []

    def view(raw):
        views.append({'buffer': 0, 'byteOffset': sum(len(c) for c in chunks), 'byteLength': len(raw)})
        chunks.append(raw + b'\0' * (-len(raw) % 4))
        return len(views) - 1

    def accessor(array, kind, component):
        accessors.append(
            {
                'bufferView': view(array.tobytes()),
                'componentType': component,
                'count': len(array),
                'type': kind,
            }
        )
        return len(accessors) - 1

    attributes = {
        'POSITION': accessor(np.array(positions, '<f4'), 'VEC3', 5126),
        'TEXCOORD_0': accessor(np.array(uvs, '<f4'), 'VEC2', 5126),
    }
    if colours is not None:
        attributes['COLOR_0'] = accessor(np.array(colours, '<f4'), 'VEC3', 5126)
    shading = {}
    doc = {
        'asset': {'version': '2.0'},
        'scene': 0,
        'scenes': [{'nodes': [0]}],
        'nodes': [{'mesh': 0, 'name': 'Model 000'}],
        'meshes': [
            {
                'primitives': [
                    {
                        'attributes': attributes,
                        'material': 0,
                        'indices': accessor(np.array(indices, '<u2'), 'SCALAR', 5123),
                    }
                ]
            }
        ],
        'materials': [{'name': material, 'pbrMetallicRoughness': shading}],
    }
    if image is not None:
        stream = io.BytesIO()
        image.save(stream, 'PNG')
        doc['images'] = [{'bufferView': view(stream.getvalue()), 'mimeType': 'image/png'}]
        doc['textures'] = [{'source': 0}]
        shading['baseColorTexture'] = {'index': 0}
    doc.update(accessors=accessors, bufferViews=views)
    binary = b''.join(chunks)
    doc['buffers'] = [{'byteLength': len(binary)}]
    text = json.dumps(doc).encode()
    text += b' ' * (-len(text) % 4)
    Path(path).write_bytes(
        struct.pack('<4sII', b'glTF', 2, 28 + len(text) + len(binary))
        + struct.pack('<II', len(text), 0x4E4F534A)
        + text
        + struct.pack('<II', len(binary), 0x004E4942)
        + binary
    )


def picture(words):
    """PS1 colours as the RGBA picture a PS1 tool exports."""
    rgba = np.zeros(words.shape + (4,), np.uint8)
    for c in range(3):
        five = (words >> 5 * c & 31).astype(np.uint8)
        rgba[..., c] = five << 3 | five >> 2
    rgba[..., 3] = np.where(words == 0, 0, 255)
    return Image.fromarray(rgba, 'RGBA')


def seen(vram, material):
    """The 256 x 256 colours a staged T2 material shows."""
    words = np.frombuffer(vram, '<u2').reshape(512, 1024)
    _code, _flags, clut, page = (int(v, 16) for v in MATERIAL.fullmatch(material).groups())
    block = words[page // 16 * 256 : page // 16 * 256 + 256, page % 16 * 64 : page % 16 * 64 + 64]
    indices = np.stack([block >> shift & 15 for shift in (0, 4, 8, 12)], axis=-1).reshape(256, 256)
    return words[clut >> 6, (clut & 63) * 16 : (clut & 63) * 16 + 16][indices]


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.obj = self.folder / 'model.obj'
        self.obj.write_text(
            'mtllib model.mtl\no Wall\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\n'
            f'usemtl {PAGE}\nf 1/1 2/2 3/3\n'
        )
        (self.folder / 'model.mtl').write_text(f'newmtl {PAGE}\nKd 0.8 0.8 0.8\n')
        self.target = [r.face for r in records(bank(), 'SMST', 1)]

    def test_four_colour_scales(self):
        self.assertEqual(shades(True, False)((0.6, 0.6, 0.6)), (9, 9, 9))  # this program's OBJ
        self.assertEqual(shades(False, True)((1, 0.695, 0)), (9, 6, 0))  # a PS1 tool's GLB
        self.assertEqual(shades(False, False)((1, 0.851, 0)), (9, 6, 0))  # ...through Blender's OBJ
        self.assertEqual(shades(True, True)((_linear(0.6),) * 3), (9, 9, 9))  # ours through Blender's GLB

    def test_glb_triangles_rejoin_along_the_edge_they_share(self):
        path = self.folder / 'quad.glb'
        uvs = [((u + 0.5) / 256, (v + 0.5) / 256) for u, v in ((0, 0), (15, 0), (15, 15), (0, 15))]
        colours = [(1, 1, 1), (0.5, 0.5, 0.5), (0, 0, 0), (0.25, 0.25, 0.25)]
        write_glb(path, SQUARE, uvs, colours, [0, 1, 2, 0, 2, 3])
        (face,) = read_gltf(path)
        self.assertEqual(face.material, PAGE)
        self.assertEqual(len(face.vertices), 4)
        # The game cuts a quad from ring corner 0 to 2: the edge that was shared.
        self.assertEqual({face.vertices[0], face.vertices[2]}, {(0.0, 0.0, 0.0), (1.0, 1.0, 0.0)})
        self.assertEqual(sorted(face.uvs), [(0, 0), (0, 15), (15, 0), (15, 15)])
        self.assertEqual(max(face.colors), (9, 9, 9))
        # Corners that disagree on the shared edge are two faces, and stay two.
        write_glb(path, SQUARE + [(0, 0, 0)], uvs + [(0.9, 0.9)], colours + [(1, 1, 1)], [0, 1, 2, 4, 2, 3])
        self.assertEqual([len(f.vertices) for f in read_gltf(path)], [3, 3])

    def test_pictures_of_one_page_come_back_as_one_page(self):
        rng = np.random.default_rng(3)
        indices = rng.integers(0, 16, (256, 256))
        palettes = rng.integers(1, 0x8000, (2, 16)).astype(np.uint16)
        palettes[0, 0] = 0  # transparent through one CLUT only
        names = ['Page_0011_CLUT_7A12', 'Page_0011_CLUT_7A13']
        images = {
            n: {'color': (1.0, 1.0, 1.0), 'image': picture(p[indices])} for n, p in zip(names, palettes)
        }
        corners = ((0, 0, 0), (1, 0, 0), (0, 1, 0))
        faces = [Face(corners, ((0, 0), (255, 0), (0, 255)), (None,) * 3, n, 'Wall') for n in names]
        blob, vram, summary, _order = build(faces, Source('images', images=images))
        self.assertEqual(summary['copied'], 2)
        staged = [r.face.material for r in records(blob, 'SMST', 0)]
        self.assertEqual(staged[0][-4:], staged[1][-4:])  # one page, not a copy a palette
        for material, palette in zip(staged, palettes):
            self.assertTrue(np.array_equal(seen(vram, material), palette[indices]))

    def test_an_edited_picture_is_reduced_and_said_to_be(self):
        noise = np.random.default_rng(1).integers(0, 256, (256, 256, 4), dtype=np.uint8)
        noise[..., 3] = 255
        face = Face(((0, 0, 0), (1, 0, 0), (0, 1, 0)), ((0, 0), (9, 0), (0, 9)), (None,) * 3, PAGE, 'Wall')
        images = {PAGE: {'color': (1.0, 1.0, 1.0), 'image': Image.fromarray(noise, 'RGBA')}}
        summary = build([face], Source('images', images=images))[2]
        self.assertEqual((summary['copied'], summary['reduced']), (0, 1))

    def test_discover_finds_the_glb_beside_an_obj(self):
        self.assertEqual(discover(self.obj, {PAGE}).textured({PAGE}), set())
        write_glb(
            self.folder / 'export.glb',
            SQUARE,
            [(0, 0)] * 4,
            None,
            [0, 1, 2],
            image=picture(np.full((256, 256), 0x1234, np.uint16)),
        )
        found = discover(self.obj, {PAGE})
        self.assertEqual((found.kind, found.origin, found.label), ('images', 'beside', 'export.glb'))
        self.assertEqual(found.textured({PAGE}), {PAGE})

    def test_a_vram_dump_is_a_megabyte(self):
        small = self.folder / 'dump.vram'
        small.write_bytes(b'\0' * 1024)
        with self.assertRaisesRegex(ExchangeError, '1,048,576'):
            open_source(small, 'vram')
        small.write_bytes(b'\0' * 1048576)
        self.assertEqual(open_source(small, 'vram').textured({PAGE, 'Page_-001_CLUT_0000', 'Stone'}), {PAGE})

    def dialog(self, prepare):
        return GeometryImportDialog(self.obj, self.target, 'SMST', 1, prepare)

    def test_no_textures_is_asked_about_not_assumed(self):
        calls = []
        dialog = self.dialog(lambda *args: calls.append(args) or 'done')
        self.assertIn('No textures found', dialog.texture_hint.text())
        self.assertIn('Colors', dialog.shading_hint.text())
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            dialog.accept()
        self.assertFalse(calls)
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            dialog.accept()
        self.assertEqual(calls[0][2].kind, 'images')
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_plain_colours_chosen_are_not_asked_about(self):
        calls = []
        dialog = self.dialog(lambda *args: calls.append(args) or 'done')
        dialog.texture_mode = 'flat'
        with patch.object(QMessageBox, 'question', side_effect=AssertionError('asked')):
            dialog.accept()
        self.assertEqual(calls[0][2].kind, 'flat')
        self.assertEqual(calls[0][2].images[PAGE]['color'], (0.8, 0.8, 0.8))

    def test_the_glb_beside_it_is_used_and_named(self):
        write_glb(
            self.folder / 'export.glb',
            SQUARE,
            [(0, 0)] * 4,
            None,
            [0, 1, 2],
            image=picture(np.full((256, 256), 0x1234, np.uint16)),
        )
        calls = []
        dialog = self.dialog(lambda *args: calls.append(args) or 'done')
        self.assertIn('export.glb', dialog.texture_hint.text())
        with patch.object(QMessageBox, 'question', side_effect=AssertionError('asked')):
            dialog.accept()
        self.assertEqual(calls[0][2].textured({PAGE}), {PAGE})

    def test_a_glb_model_brings_its_colours_and_textures(self):
        path = self.folder / 'whole.glb'
        uvs = [((u + 0.5) / 256, (v + 0.5) / 256) for u, v in ((0, 0), (15, 0), (15, 15), (0, 15))]
        write_glb(
            path,
            SQUARE,
            uvs,
            [(1, 1, 1)] * 4,
            [0, 1, 2, 0, 2, 3],
            image=picture(np.full((256, 256), 0x1234, np.uint16)),
        )
        calls = []
        dialog = GeometryImportDialog(
            path, self.target, 'SMST', 1, lambda *args: calls.append(args) or 'done'
        )
        self.assertIn('inside whole.glb', dialog.texture_hint.text())
        self.assertIn('White is read as unshaded', dialog.shading_hint.text())
        dialog.accept()
        faces = calls[0][0]
        self.assertEqual([len(f.vertices) for f in faces], [4])
        self.assertEqual(faces[0].colors, ((9, 9, 9),) * 4)

    def test_shrunk_textures_are_the_users_call(self):
        report = {'rectangles': 5, 'shrunk': [{'scale': '8/16', 'texels': '32x64', 'became': '16x32'}]}
        dialog = self.dialog(lambda *args: (object(), {'report': report}))
        dialog.texture_mode = 'flat'
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No) as asked:
            dialog.accept()
        self.assertIn('32x64 to 16x32', asked.call_args[0][2])
        self.assertIsNone(dialog.prepared)
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_own_faces_keep_their_textures_beside_foreign_ones(self):
        level = mdat()
        own = [r.face for r in records(level, 'MDAT')]
        new = Face(
            ((2000, 0, 2000), (2090, 0, 2000), (2000, 80, 2060)),
            ((0, 0), (9, 0), (0, 9)),
            (None,) * 3,
            'Stone',
            'Crate',
        )
        asked = {}

        def install(staged, vram, part, kept):
            asked.update(kept=kept)
            return {
                'library': records(staged, 'SMST', 0),
                'report': {'rectangles': 1, 'palettes': 1, 'shrunk': []},
            }

        result, textures = prepare_import(
            own + [new],
            Source('flat', images={}),
            level,
            'MDAT',
            None,
            library=records(level, 'MDAT'),
            growth=4096,
            cell_size=640,
            install=install,
        )
        self.assertEqual(len(records(asked['kept'], 'SMST', 0)), len(own))
        self.assertEqual((result.triangles, result.reused), (len(own) + 1, len(own)))
        self.assertEqual(textures['library'][0].face.object, 'Crate')
        self.assertIn('1 plain colours', result.note)


if __name__ == '__main__':
    unittest.main()
