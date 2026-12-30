"""Town's drawmap culling against what a savestate recorded, and the
single-buffer patch's bytes."""

from pathlib import Path
import struct
import unittest
from types import SimpleNamespace

from formats.level_drawmaps import visibility
from game.levels import primitive_buffer

DAT = Path(__file__).resolve().parents[1] / 'tomba2/CD/TOMBA2.DAT'
TOWN, TOWN_SIZE = 0x53724, 0x228B8
# PCSX state at Town's start: scratchpad 0xD0-0x117.
EYE, YAW, PITCH, REACH, HALF = (3516, 2413), -261, 122, 0x3700, 0x1C7
ROTATION = ((3772, 0, -1596), (-298, 4024, -703), (1567, 763, 3705))
TRANSLATION = (-2304, 2124, -3257)


class TriangleTests(unittest.TestCase):
    def test_corners_match_the_game(self):
        self.assertEqual(visibility.triangle(*EYE, YAW, PITCH, REACH, HALF), [(4, 2), (-1, 23), (24, 12)])

    def test_scan_stays_inside_the_grid(self):
        cells = visibility.scan([(4, 2), (-1, 23), (24, 12)], 34, 20)
        self.assertTrue(cells)
        self.assertTrue(all(0 <= x < 34 and 0 <= z < 20 for x, z in cells))
        self.assertEqual(len(cells), len(set(cells)))


@unittest.skipUnless(DAT.exists(), 'needs the US retail TOMBA2.DAT')
class TownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(DAT, 'rb') as stream:
            stream.seek(TOWN)
            cls.scenery = visibility.Scenery(stream.read(TOWN_SIZE))
            cls.drwb = stream.read(52 * 52)
        cls.corners = visibility.triangle(*EYE, YAW, PITCH, REACH, HALF)

    def test_cell_list_is_the_one_the_game_built(self):
        self.assertEqual(visibility.region_at(self.drwb, 3940, 3968), 1)
        pointers, held = self.scenery.listed(self.corners, self.drwb, 1)
        self.assertEqual(len(pointers), 119)
        self.assertEqual(held, 42892)
        self.assertEqual(len(self.scenery.listed(self.corners)[0]), 120)

    def test_viewport_mask_matches_recorded_town_and_leaves_actor_alone(self):
        from gui.level.drawing.drawmap_preview import DrawmapPreview
        from formats.level_geometry.mdat import exportMDAT

        room = exportMDAT(TOWN, str(DAT))
        instance = SimpleNamespace(
            role='room',
            room=0,
            first_vertex=0,
            first_face=0,
            vertex_count=len(room['vertices']),
            face_count=len(room['faces']),
        )
        scene = SimpleNamespace(
            area_index=0,
            chunk_index=4,
            native_chunk=4,
            dat_start=TOWN,
            dat_path=str(DAT),
            by_id={9: (TOWN_SIZE, 2704)},
            exe_path=DAT.parents[1] / 'MAIN.EXE',
            overlay_data=b'',
            instances=[instance, SimpleNamespace(role='object')],
            rooms=[('id 8', room)],
        )
        preview = DrawmapPreview(
            scene, dict(vertices=room['vertices'] + [None] * 3, faces=room['faces'] + [None])
        )
        camera = SimpleNamespace(
            _eye=lambda: (2.413, 1.480, 3.516),
            orbit_pivot=lambda: (3.968, 1.020, 3.940),
            camera_angle_h=(1024 - YAW) * 360 / 4096,
            camera_angle_v=PITCH * 360 / 4096,
        )
        self.assertTrue(preview.update(camera))
        self.assertFalse(preview.update(camera))
        self.assertEqual(preview.key[0], self.corners)
        visible = {
            e['pointer']
            for e in room['entries']
            if not preview.faces[room['polygons'][e['first_polygon']]['first_face']]
        }
        self.assertEqual(visible, set(self.scenery.listed(self.corners, self.drwb, 1)[0]))
        self.assertFalse(preview.vertices[-3:].any())
        self.assertFalse(preview.faces[-1])
        before = preview.faces.copy()
        camera.camera_angle_h += 180
        self.assertTrue(preview.update(camera))
        self.assertTrue((before != preview.faces).any())

        # Flying from the whole-level view preserves its long orbit radius.
        # A stale pivot beyond the map must not pull the cell list past it.
        camera.camera_angle_h = 0
        camera.camera_angle_v = 0
        camera._eye = lambda: (3.968, 1.020, 5.860)
        camera.orbit_pivot = lambda: (3.968, 1.020, 3.940)
        preview.update(camera)
        near = preview.faces.copy()
        self.assertTrue((~near[:-1]).any())
        for radius in (12.0, 30.0, 55.0):
            camera.orbit_pivot = lambda: (3.968, 1.020, 5.860 - radius)
            preview.update(camera)
            self.assertTrue((preview.faces == near).all())
        camera.orbit_pivot = camera._eye
        preview.update(camera)
        self.assertTrue((~preview.faces[:-1]).any())

    def test_polygons_reaching_the_buffer(self):
        pointers, _ = self.scenery.listed(self.corners, self.drwb, 1)
        # The buffer in that state held 104 triangles and 110 quads.
        self.assertEqual(self.scenery.emitted(pointers, ROTATION, TRANSLATION), (105, 109))
        wide = self.scenery.emitted_bytes(pointers, ROTATION, TRANSLATION, x_scale=(3, 4))
        self.assertEqual(wide, 12088)


class PrimitiveBufferTests(unittest.TestCase):
    def exe(self, loop, strings):
        data = bytearray(0x800 + 0x50000)
        data[:8] = b'PS-X EXE'
        struct.pack_into('<I', data, 0x18, 0x80010000)
        hooks = [(address, stock) for address, stock, _new in primitive_buffer.HOOKS]
        for address, content in ((primitive_buffer.LOOP, loop), (primitive_buffer.ROUTINE, strings), *hooks):
            at = 0x800 + address - 0x80010000
            data[at : at + len(content)] = content
        return bytes(data)

    def test_apply_and_remove_round_trip(self):
        stock = self.exe(primitive_buffer.LOOP_STOCK, primitive_buffer.STRINGS)
        patched = primitive_buffer.apply(stock)
        self.assertTrue(primitive_buffer.is_applied(patched))
        self.assertFalse(primitive_buffer.is_applied(stock))
        self.assertEqual(len(patched), len(stock))
        self.assertEqual(primitive_buffer.apply(patched), patched)
        self.assertEqual(primitive_buffer.remove(patched), stock)

    def test_the_first_version_of_the_patch_is_replaced(self):
        stock = self.exe(primitive_buffer.LOOP_STOCK, primitive_buffer.STRINGS)
        text = primitive_buffer.OLD_ROUTINE.ljust(len(primitive_buffer.STRINGS), b'\0')
        older = self.exe(primitive_buffer.LOOP_PATCHED, text)
        self.assertFalse(primitive_buffer.is_applied(older))
        self.assertTrue(primitive_buffer.is_applied(primitive_buffer.apply(older)))
        self.assertEqual(primitive_buffer.remove(older), stock)

    def test_the_routines_fit_and_wait_for_what_they_load(self):
        from tests.test_warp_doors import load_delays

        code = primitive_buffer.ROUTINE_CODE
        self.assertLessEqual(len(code), len(primitive_buffer.STRINGS))
        self.assertEqual(load_delays(code, primitive_buffer.ROUTINE), [])

    def test_each_routine_does_what_it_replaced_and_goes_back(self):
        code = primitive_buffer.ROUTINE_CODE
        words = struct.unpack(f'<{len(code) // 4}I', code)
        for address, stock, new in primitive_buffer.HOOKS:
            first, second = struct.unpack('<2I', stock)
            at = words.index(first)
            self.assertEqual(words[at + 1], 2 << 26 | (address + 8 >> 2) & 0x3FFFFFF)
            self.assertEqual(words[at + 2], second)
            self.assertEqual(struct.unpack('<I', new[:4])[0] >> 26, 2)

    def test_other_builds_are_refused(self):
        with self.assertRaises(primitive_buffer.PatchError):
            primitive_buffer.apply(self.exe(bytes(72), primitive_buffer.STRINGS))
        with self.assertRaises(primitive_buffer.PatchError):
            primitive_buffer.apply(self.exe(primitive_buffer.LOOP_STOCK, bytes(112)))


OVERLAY = Path(__file__).resolve().parents[1] / 'tomba2/BIN/A00.BIN'


@unittest.skipUnless(OVERLAY.exists(), "needs US retail's A00.BIN")
class ViewWedgeTests(unittest.TestCase):
    def test_narrowing_changes_the_two_immediates_only(self):
        from game.levels import view_wedge

        stock = OVERLAY.read_bytes()
        self.assertEqual(view_wedge.half_angle(stock), view_wedge.STOCK)
        narrowed = view_wedge.narrow(stock)
        self.assertEqual(view_wedge.half_angle(narrowed), view_wedge.NARROW)
        changed = [i for i in range(len(stock)) if stock[i] != narrowed[i]]
        self.assertEqual(sorted({i // 4 * 4 for i in changed}), list(view_wedge.SITES))
        with self.assertRaises(view_wedge.WedgeError):
            view_wedge.narrow(bytes(len(stock)))

    def test_wedge_at_32_degrees_keeps_what_town_shows(self):
        # Town at the savestate pose: every polygon that reaches the buffer
        # with the stock wedge still does with the narrow one, 4:3 and 16:9.
        from game.levels import view_wedge

        with open(DAT, 'rb') as stream:
            stream.seek(TOWN)
            scenery = visibility.Scenery(stream.read(TOWN_SIZE))
        wide = scenery.listed(visibility.triangle(*EYE, YAW, PITCH, REACH, view_wedge.STOCK))[0]
        tight = scenery.listed(visibility.triangle(*EYE, YAW, PITCH, REACH, view_wedge.NARROW))[0]
        self.assertLess(len(tight), len(wide))
        for scale in ((1, 1), (3, 4)):
            for pointer in wide:
                if any(scenery.emitted([pointer], ROTATION, TRANSLATION, x_scale=scale)):
                    self.assertIn(pointer, tight)
            # The narrow triangle is as long along its sides, so it reaches
            # further straight ahead and may show a little more, never less.
            self.assertGreaterEqual(
                scenery.emitted_bytes(tight, ROTATION, TRANSLATION, x_scale=scale),
                scenery.emitted_bytes(wide, ROTATION, TRANSLATION, x_scale=scale),
            )


if __name__ == '__main__':
    unittest.main()
