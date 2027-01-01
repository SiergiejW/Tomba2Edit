"""Collision paths written, drawn and joined, and the places in the files they go to."""

import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
from PyQt6.QtCore import QCoreApplication

from formats.archive import repacker
from formats.level_collision import scld_parser, surfaces
from formats.level_collision.scld_edit import Collision, Plane, check
from formats.level_collision.scld_geometry import FLOOR
from game.builds import game_build
from game.levels import new_levels
from game.objects import placement, warps
from game.simulation import entry_camera
from gui.widgets.camera_controls import CameraControls
from gui.level.collision.collision_doc import Doc, Ground, Spot
from gui.level.collision.collision_editor import entry_of

GAME = Path(__file__).resolve().parents[1] / 'tomba2'
IDX, DAT = GAME / 'CD/TOMBA2.IDX', GAME / 'CD/TOMBA2.DAT'
LEVELS = (4, 5, 8, 9, 0xA, 0xC, 0xF, 0x12)
app = QCoreApplication.instance() or QCoreApplication([])


def ridge():
    """A Ground 700 high that rises to 900 at x = 5000."""
    corners = np.array(
        [(z, -y, x) for x, y in ((4000, -700), (5000, -900), (6000, -700)) for z in (0, 9000)], dtype=float
    )
    return Ground(corners, np.array([(0, 1, 2), (1, 3, 2), (2, 3, 4), (3, 5, 4)]))


def empty(area=0):
    doc = Doc(b'', area, Ground(np.zeros((0, 3)), np.zeros((0, 3), dtype=int)), True)
    doc.snap, doc.parts = False, 1
    return doc


def one_path(area=0):
    doc = empty(area)
    doc.add_path(Spot(4000, -1000, 4000), Spot(5600, -1000, 4000), (4000, 0))
    return doc


class Drawing(unittest.TestCase):
    def test_an_empty_level_gets_its_first_path(self):
        doc = one_path()
        data = doc.collision.data()
        self.assertEqual(len(data) % 4, 0)
        self.assertEqual(check(data), [])
        again = Collision(data)
        self.assertEqual([len(again.shown()), again.data()], [1, data])
        self.assertAlmostEqual(again.planes[0].length, 1600, delta=2)

    def test_every_path_keeps_its_direction_the_last_one_too(self):
        doc = one_path()
        doc.add_path(Spot(4000, -1000, 6000), Spot(5000, -1000, 7000))
        faces = lambda c: [[r.normal for cell in p.cells for r in cell.records] for p in c.planes]
        self.assertEqual(faces(Collision(doc.collision.data())), faces(doc.collision))

    def test_segments_go_on_into_each_other_and_undo_takes_them_back(self):
        doc = one_path()
        before = doc.collision.data()
        end = doc.end_spot(1, 'end')
        doc.add_path(end, Spot(6800, -1100, 4600))
        first, second = doc.collision.planes
        self.assertEqual((first.end, second.start), (2, 1))
        after = doc.collision.data()
        doc.undo()
        self.assertEqual(doc.collision.data(), before)
        doc.redo()
        self.assertEqual(doc.collision.data(), after)

    def test_floor_points_lie_on_the_ground(self):
        doc = empty()
        doc.ground, doc.snap, doc.parts = ridge(), True, 0
        doc.add_path(Spot(4100, -720, 4000), Spot(5900, -720, 4000))
        floor = next(t for t in doc.things(1)[0] if t.role == 'floor')
        for s, y in floor.knots:
            self.assertAlmostEqual(
                y, -900 + abs(doc.plane.at(s)[0] - 5000) / 5, delta=14
            )  # an end goes on to its cell's edge

    def test_a_branch_is_reached_by_the_side_it_leaves_on(self):
        for side, way in ((1200, 'up'), (-1200, 'down')):
            doc = one_path()
            x, z = doc.collision.planes[0].at(800)
            doc.add_path(Spot(x, -1000, z, 1, 'middle'), Spot(x, -1000, z + side))
            # Up leads to paths on the left of the way it runs, Down to those on its right.
            self.assertEqual([(s.dest, s.way) for s in doc.things(1)[2]], [(2, way)])
            self.assertTrue(doc.collision.planes[1].turns())
            self.assertEqual(check(doc.collision.data()), [])

    def test_deep_water_takes_the_floor_away_and_has_a_bed(self):
        doc = one_path(area=6)
        layer = next(s for s in surfaces.known(6) if s.key == 'water')
        doc.draw_layer((400, -1000), (1100, -1000), layer)
        floors = [t for t in doc.things(1)[0] if t.role == 'floor']
        water = next(t for t in floors if surfaces.is_water(t.kind))
        under = [y for t in floors if t is not water for s, y in t.knots if 500 < s < 1000]
        self.assertTrue(all(y > -1000 + 100 for y in under))
        self.assertTrue(any(t.kind & surfaces.TOP == layer.bed for t in floors))
        doc.undo()
        self.assertFalse(any(surfaces.is_water(t.kind) for t in doc.things(1)[0]))

    def test_walls_stop_from_the_asked_side(self):
        doc = one_path()
        doc.wall_side = 1
        doc.draw_wall(800, -1000, -1400)
        walls = Collision(doc.collision.data()).planes[0].walls()
        self.assertEqual([w.against for w in walls], [1])

    def test_an_end_is_pulled_and_its_neighbour_comes_along(self):
        doc = one_path()
        number, end = doc.extend(1, 'end')
        self.assertEqual((number, end), (2, 'end'))
        doc.place(1, 'end', (5400, -1200, 4300))
        first, second = doc.end_spot(1, 'end'), doc.end_spot(2, 'start')
        for spot in (first, second):
            self.assertAlmostEqual(spot.x, 5400, delta=2)
            self.assertAlmostEqual(spot.y, -1200, delta=2)
            self.assertAlmostEqual(spot.z, 4300, delta=2)
        self.assertEqual(check(doc.collision.data()), [])

    def test_the_middle_takes_all_of_it_and_a_fork_leaves_it_whole(self):
        doc = one_path()
        doc.place(1, 'middle', (5000, -1500, 5000))
        self.assertAlmostEqual(doc.collision.planes[0].length, 1600, delta=2)
        self.assertAlmostEqual(doc.end_spot(1, 'start').x, 4200, delta=2)
        self.assertEqual(doc.extend(1, 'middle', 1)[0], 2)
        self.assertAlmostEqual(doc.collision.planes[0].length, 1600, delta=2)
        self.assertEqual(check(doc.collision.data()), [])

    def test_a_crossroad_has_both_directions_and_turns_him_the_right_way(self):
        for z2 in (4000, 5200):  # straight and diagonal
            doc = empty()
            doc.add_path(Spot(4000, -1000, 4000), Spot(5600, -1000, z2), (4000, 0))
            doc.pick(1)
            self.assertTrue(doc.crossroad())
            main, up, down = doc.collision.planes
            self.assertEqual({s.way: s.dest for s in doc.things(1)[2]}, {'up': 2, 'down': 3})
            x, z = main.at(main.length / 2)
            self.assertLess(np.hypot(up.x1 - x, up.z1 - z), 2)
            self.assertLess(np.hypot(down.x2 - x, down.z2 - z), 2)
            self.assertEqual((main.side_of(up.x2, up.z2), main.side_of(down.x1, down.z1)), ('up', 'down'))
            self.assertEqual((up.turns(), down.turns()), ({'start': 1}, {'end': 1}))
            # the bit is "forwards" for Up and "backwards" for Down, and both are meant here
            self.assertTrue(all(c.link[0] & 0x10 for c in main.cells if c.link))
            data = doc.collision.data()
            self.assertEqual(check(data), [])
            self.assertFalse(doc.crossroad())  # taken
            self.assertEqual(doc.collision.data(), data)
            doc.undo()
            self.assertEqual(len(doc.collision.planes), 1)

    def test_a_crossroad_is_at_the_active_point(self):
        doc = one_path()
        doc.add_knot(doc.things(1)[0][0], 400)
        s = doc.thing.knots[doc.knot][0]
        self.assertTrue(doc.crossroad())
        self.assertAlmostEqual(doc.collision.planes[1].x1, doc.collision.planes[0].at(s)[0], delta=1)

    def test_only_the_active_thing_goes_to_the_ground(self):
        doc = empty()
        doc.ground = ridge()
        doc.add_path(Spot(4100, -800, 4000), Spot(5900, -800, 4000))
        doc.pick(1)
        doc.add_knot(doc.things(1)[0][0], 900)
        s = doc.thing.knots[doc.knot][0]
        self.assertTrue(doc.active_to_ground())
        knots = doc.things(1)[0][0].knots
        self.assertEqual([knots[0][1], knots[-1][1]], [-800, -800])
        self.assertAlmostEqual(
            min(k[1] for k in knots), -900 + abs(doc.plane.at(s)[0] - 5000) / 5, delta=2
        )
        doc.pick(1, end='start')
        self.assertTrue(doc.active_to_ground())
        self.assertAlmostEqual(doc.end_spot(1, 'start').y, -720, delta=2)
        doc.draw_wall(900, -1000, -1200)
        doc.pick(1, doc.things()[1][0])
        self.assertTrue(doc.active_to_ground())
        self.assertEqual(doc.thing.low - doc.thing.high, 200)
        self.assertAlmostEqual(doc.thing.low, doc.ground.at(*doc.plane.at(doc.thing.s), -900), delta=1)

    def test_a_segment_is_added_at_a_free_end(self):
        for end, other in (('start', 'end'), ('end', 'start')):
            doc = one_path()
            doc.pick(1)
            self.assertTrue(doc.add_segment(end))
            first, made = doc.collision.planes
            self.assertEqual((getattr(first, end), getattr(made, other), doc.number), (2, 1, 2))
            self.assertEqual(check(doc.collision.data()), [])

    def test_a_segment_between_two_leaves_the_collision_as_it_was(self):
        for active, end in ((1, 'end'), (2, 'start')):
            doc = one_path()
            doc.parts = 1
            doc.add_path(doc.end_spot(1, 'end'), Spot(7200, -1400, 4600))
            doc.pick(2)
            x, z = doc.plane.at(300)
            doc.add_path(Spot(x, -1080, z, 2, 'middle'), Spot(x, -1080, z + 1200))
            doc.pick(1)
            x, z = doc.plane.at(1400)
            doc.add_path(Spot(x, -1000, z, 1, 'middle'), Spot(x, -1000, z - 1200))
            before = [doc.y_at(2, s) for s in (200, 1200)], [doc.y_at(1, s) for s in (200, 1200)]
            places = [doc.collision.planes[n - 1].at(s) for n in (2, 1) for s in (200, 1200)]
            forks = sorted((s.way, s.dest) for n in (1, 2) for s in doc.things(n)[2])
            doc.pick(active)
            self.assertTrue(doc.add_segment(end))
            planes = doc.collision.planes
            self.assertEqual(
                (planes[0].end, planes[4].start, planes[4].end, planes[1].start), (5, 1, 2, 5)
            )
            self.assertEqual(doc.number, 5)
            self.assertEqual(
                sorted((s.way, s.dest) for n in (1, 2, 5) for s in doc.things(n)[2]), forks
            )
            self.assertEqual(len(doc.things(5)[2]), 1)  # the switch on the part that was cut off
            fork = next(iter(doc.things(5)[2])).dest
            self.assertIn(5, planes[fork - 1].turns().values())  # and the way back
            for (x, z), y in zip(places, [*before[0], *before[1]]):
                near = min(
                    (1, 2, 5), key=lambda n: abs(planes[n - 1].s_of(x, z) - planes[n - 1].length / 2)
                    + 9 * np.hypot(*np.subtract(planes[n - 1].at(np.clip(planes[n - 1].s_of(x, z), 0, planes[n - 1].length)), (x, z)))
                )
                self.assertAlmostEqual(doc.y_at(near, planes[near - 1].s_of(x, z)), y, delta=3)
            self.assertEqual(check(doc.collision.data()), [])


class Axes(unittest.TestCase):
    """What is picked, carried along one axis."""

    def test_a_point_a_surface_and_a_wall_go_where_they_are_pulled(self):
        doc = one_path()
        doc.draw_strip([(400, -1300), (800, -1300), (1000, -1300)], FLOOR)
        strip = next(t for t in doc.things()[0] if t.knots[0][1] == -1300)
        doc.pick(1, strip, len(strip.knots) - 1)
        what, _thing, knots = doc.carried(100, -50, 0)
        self.assertEqual(what, 'strip')
        self.assertAlmostEqual(knots[-1][0], strip.knots[-1][0] + 100, delta=64)  # it stops at cell edges
        self.assertEqual([k[1] for k in knots], [-1300] * (len(knots) - 1) + [-1350])
        doc.pick(1, strip)
        _what, _thing, knots = doc.carried(0, 80, 0)
        self.assertEqual({k[1] for k in knots}, {-1220})
        doc.draw_wall(300, -1000, -1200)
        doc.pick(1, doc.things()[1][0])
        self.assertEqual(
            doc.carried(0, -64, 0)[2],
            {'s': doc.thing.s, 'low': doc.thing.low - 64, 'high': doc.thing.high - 64},
        )

    def test_the_only_floor_takes_its_path_with_it(self):
        doc = one_path()
        doc.pick(1, doc.things()[0][0])
        what, key, to = doc.carried(0, 0, 300)
        middle = doc.middle(1)
        self.assertEqual((what, key, to), ('handle', (1, 'middle'), (middle.x, middle.y, middle.z + 300)))

    def test_a_pulled_end_stays_picked(self):
        doc = one_path()
        doc.pick(1, end='end')
        doc.place(1, 'end', (5800, -1000, 4000))
        self.assertEqual(doc.end, 'end')


class Kinds(unittest.TestCase):
    def test_slides_are_offered_everywhere_the_snow_one_in_its_level(self):
        for top, areas in ((0x2000, set(range(22))), (0x3000, set(range(22))), (0x3500, {4})):
            self.assertEqual({a for a in range(22) if top in [s.top for s in surfaces.known(a)]}, areas)

    def test_names_of_surfaces(self):
        names = [
            surfaces.title(8, k, w)
            for k, w in (
                (0x2001, 'floor'),
                (0x0301, 'floor'),
                (0x8701, 'floor'),
                (0x12, 'ceiling'),
                (4, 'wall'),
            )
        ]
        self.assertEqual(names, ['Slippery slope', 'Floor', 'Pit', 'Ceiling (Grapple)', 'Wall'])

    def test_every_water_is_called_water(self):
        for area, kind in ((0, 0xC101), (0xD, 0xD101)):
            self.assertEqual(surfaces.title(area, kind, 'floor'), 'Water')
        self.assertEqual(surfaces.title(0, 0x1201, 'floor'), 'Floor')
        self.assertEqual(surfaces.title(0, 2, 'ceiling'), 'Ceiling')
        self.assertEqual(surfaces.title(0, 0x104, 'wall'), 'Wall (Grapple)')

    def test_water_and_pits(self):
        self.assertTrue(surfaces.is_water(0xD101) and surfaces.is_water(0x1101))
        self.assertTrue(surfaces.is_pit(0x8701))
        self.assertFalse(surfaces.is_water(0x1201) or surfaces.is_pit(0x0701 & ~FLOOR))


@unittest.skipUnless(IDX.exists() and (GAME / 'BIN/A00.BIN').exists(), 'Local US retail required')
class DiscFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        game_build.use(str(GAME / 'MAIN.EXE'))
        cls.exe = (GAME / 'MAIN.EXE').read_bytes()

    def blob(self, chunk):
        start, offset, size = scld_parser.find_area_scld_location(str(IDX), chunk)
        with open(DAT, 'rb') as dat:
            dat.seek(start + offset)
            return dat.read(size)

    def test_untouched_paths_keep_their_bytes_and_padding_goes(self):
        for chunk in LEVELS:
            blob = self.blob(chunk)
            data = Collision(blob).data()
            self.assertEqual(len(data) % 4, 0)
            self.assertEqual(Collision(data + bytes(300)).data(), data, hex(chunk))
            for a, b in zip(scld_parser.parse_scld(data).entries, scld_parser.parse_scld(blob).entries):
                self.assertEqual(
                    [(r.kind, r.pos, r.elevation) for r in a.path],
                    [(r.kind, r.pos, r.elevation) for r in b.path],
                )

    def test_the_entry_is_the_files_place_in_its_page(self):
        entry = entry_of(SimpleNamespace(idx_path=str(IDX)), 4)
        blob = self.blob(4)
        with open(DAT, 'rb') as dat:
            dat.seek(entry['address'])
            self.assertEqual(dat.read(entry['size']), blob)
        pointers = repacker.parse_idx(str(IDX))[4]['sdat_pointers']
        self.assertEqual(pointers[entry['file_idx']][0], game_build.slot(7))

    def test_a_new_level_starts_where_it_is_told(self):
        archives = [(GAME / f'CD/TOMBA2.{x}').read_bytes() for x in ('DAT', 'IDX', 'IMG')]
        overlays = {
            n: (GAME / 'BIN' / n).read_bytes()
            for n in map(new_levels.overlay_name, range(placement.AREA_COUNT))
        }
        files = new_levels.add(*archives, self.exe, overlays, 4, 'Mine', (), True)
        before = new_levels.stored_overlay(files['TOMBA2.DAT'], files['TOMBA2.IDX'], new_levels.FIRST)
        after = new_levels.with_start(before, files['MAIN.EXE'], (0,), (5000, -1140, 6000), 3)
        self.assertEqual(len(after), len(before))
        base = new_levels._at(0)
        a, b = (new_levels.view(files['MAIN.EXE'], overlay) for overlay in (before, after))
        (first,) = struct.unpack_from('<I', a, warps.POINTERS + 4 * new_levels.template_area(before) + base)
        changed = [i - base - first for i, (x, y) in enumerate(zip(a, b)) if x != y]
        self.assertTrue(changed and set(changed) <= set(range(warps.RECORD)), changed)
        self.assertEqual(struct.unpack_from('<3h', b, first + base), (5000, -1140, 6000))
        self.assertEqual(struct.unpack_from('<H', b, first + base + 6)[0] & 0x7F, 3)
        with self.assertRaises(ValueError):
            new_levels.with_start(before, files['MAIN.EXE'], (500,), (0, 0, 0), 1)

    def test_the_second_angle_is_written_and_read_back(self):
        overlay = GAME / 'BIN/A00.BIN'
        record = next(
            r
            for r in placement.load_placements(str(overlay), str(GAME / 'MAIN.EXE'), 0)
            if placement.turns('A00.BIN', r)[1]
        )
        record.angle2 = 40
        out = placement.patch(overlay.read_bytes(), [record])
        self.assertEqual(struct.unpack_from('<h', out, record.offset + placement.ANGLE2_AT)[0], 40)

    def test_every_area_has_an_opening_view(self):
        self.assertEqual(set(entry_camera.OPENINGS), set(range(22)))

    def test_the_intro_opens_at_its_view(self):
        controls = CameraControls(MagicMock(width=lambda: 640, height=lambda: 480))
        controls.glide_shot(*entry_camera._intro_view(), frames=0)
        at = (controls.camera_x, controls.camera_y, controls.camera_z)
        for got, want in zip((*at, controls.camera_angle_h, controls.camera_angle_v), entry_camera.INTRO_VIEW):
            self.assertAlmostEqual(got, want)


if __name__ == '__main__':
    unittest.main()
