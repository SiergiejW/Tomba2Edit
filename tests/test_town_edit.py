"""Town collision read, drawn, fenced, written, and walked on by the game's own rules."""

import math
import random
import unittest
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QCoreApplication

from formats.level_collision import town_collision, town_edit
from formats.level_collision.town_edit import FENCED, WALL, WALL_REACH, make, ribbon, sides_of
from game.builds import game_build
from game.levels import new_levels
from game.objects import object_copy, placement
from gui.level.collision.collision_doc import Ground
from gui.level.collision.town_doc import TownDoc

GAME = Path(__file__).resolve().parents[1] / "tomba2"
SPEED = 34
app = QCoreApplication.instance() or QCoreApplication([])


def square(x, y, z, half=450):
    return [(x + u * half, y, z + v * half) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def beyond(shape, x, z):
    """How far past each side of it a point is, in units of 1/256."""
    return [
        (int(x) - c[0]) * e[0] + (int(z) - c[1]) * e[1]
        for c, e in zip(shape.corners, sides_of(shape.corners))
    ]


def lost(shapes, x, z, y, seed, steps):
    """The step at which somebody walking at random leaves the floors, or None. A wall within reach puts him
    out through the nearest of its sides, up to three a frame, as in the game."""
    way = random.Random(seed)
    heading = way.random() * math.tau
    walls, floors = [s for s in shapes if s.flags & WALL], [s for s in shapes if s.stands]
    for step in range(steps):
        if way.random() < 0.04:
            heading = way.random() * math.tau
        x, z, done = x + math.cos(heading) * SPEED, z + math.sin(heading) * SPEED, []
        for _ in range(3):
            hit = [
                (s.height(x, z), n)
                for n, s in enumerate(walls)
                if n not in done and max(beyond(s, x, z)) <= 0
            ]
            hit = [(h, n) for h, n in hit if y <= h <= y + WALL_REACH]
            if not hit:
                break
            n = min(hit)[1]
            done.append(n)
            over, edges = beyond(walls[n], x, z), sides_of(walls[n].corners)
            k = max(walls[n].sides, key=lambda k: over[k])
            x, z = x - over[k] * edges[k][0] / 65536, z - over[k] * edges[k][1] / 65536
        under = [h for s in floors if max(beyond(s, x, z)) <= 0 and (h := s.height(x, z)) >= y - 100]
        if under:
            y = min(under)
        elif all(max(beyond(s, x, z)) > 256 * 30 for s in floors):
            return step
    return None


class Drawing(unittest.TestCase):
    def test_a_path_is_one_strip_of_floors(self):
        pieces = [make(0, quad) for quad in ribbon([(6000, 0, 6000), (7000, 0, 6000), (7600, 0, 6900)], 320)]
        self.assertEqual(len(pieces), 2)
        self.assertEqual(len(set(pieces[0].corners) & set(pieces[1].corners)), 2)
        self.assertTrue(all(p.stands for p in pieces))

    def test_nobody_walks_out_of_a_fenced_town(self):
        for seed in range(24):
            way = random.Random(seed)
            points, heading = [(6000, -2560, 6000)], way.random() * math.tau
            for _ in range(way.randint(1, 4)):
                heading += way.uniform(-1.2, 1.2)
                x, y, z = points[-1]
                length = way.uniform(500, 1200)
                points.append(
                    (
                        x + math.cos(heading) * length,
                        y + way.choice((0, 0, -120)),
                        z + math.sin(heading) * length,
                    )
                )
            floors = [make(FENCED, quad) for quad in ribbon(points, way.choice((320, 500)))]
            floors.append(make(FENCED, square(*points[-1])))
            shapes = town_edit.fenced(floors)
            x, y, z = floors[0].middle()
            self.assertIsNone(lost(shapes, x, z, y, seed, 600), f"town {seed}")

    def test_fences_open_where_floors_meet(self):
        one = make(FENCED, square(6000, 0, 6000))
        alone = len(town_edit.fenced([one]))
        both = town_edit.fenced([one, make(FENCED, square(6900, 0, 6000))])
        self.assertEqual((alone, len(both)), (5, 8))
        self.assertFalse(any(s.flags & WALL and s.holds(6450, 6000) for s in both))


@unittest.skipUnless((GAME / "BIN/A02.BIN").exists(), "needs the extracted game")
class Towns(unittest.TestCase):
    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        self.exe = (GAME / "MAIN.EXE").read_bytes()

    def doc(self, name):
        nothing = Ground(np.zeros((0, 3)), np.zeros((0, 3), dtype=int))
        return TownDoc((GAME / f"BIN/{name}.BIN").read_bytes(), self.exe, lambda _set: nothing)

    def test_both_towns_write_and_read_back_the_same(self):
        for name in ("A02", "A07"):
            overlay = (GAME / f"BIN/{name}.BIN").read_bytes()
            sets = town_edit.read(overlay)
            self.assertTrue(sets)
            new = town_edit.write(overlay, sets, exe=self.exe)
            self.assertEqual(town_edit.read(new), sets)
            for old, now in zip(town_collision.find(overlay), town_collision.find(new)):
                self.assertEqual(
                    [(p.flags, p.corners, p.edges, p.normal, p.d) for p in old.planes],
                    [(p.flags, p.corners, p.edges, p.normal, p.d) for p in now.planes],
                )

    def test_too_much_is_refused_and_told(self):
        doc = self.doc("A07")
        doc.sets[0] = [
            make(0, square(4000 + 60 * (n % 100), 0, 4000 + 60 * (n // 100), 25)) for n in range(3000)
        ]
        taken, there = doc.room()
        self.assertGreater(taken, there)
        self.assertRaises(town_edit.TownError, doc.data)

    def test_objects_and_new_levels_leave_added_collision_alone(self):
        for name, area in (("A02", 2), ("A07", 7)):
            overlay = (GAME / f"BIN/{name}.BIN").read_bytes()
            sets = town_edit.read(overlay)
            sets[0] = sets[0] + [make(0, square(4000 + 60 * n, 0, 4000, 25)) for n in range(150)]
            new = town_edit.write(overlay, sets, exe=self.exe)
            self.assertIsNotNone(town_collision.window(new))
            new, exe = object_copy.copy_placement(
                new, self.exe, placement.records(new)[0].offset, (100, 200, 300)
            )
            self.assertEqual(town_edit.read(new), sets)
            for bare in (False, True):
                level = new_levels.make_overlay(exe, new, area, bare)
                self.assertEqual(town_edit.read(level), sets)
                again = town_edit.write(level, sets, exe=new_levels.view(exe, level))
                self.assertTrue(new_levels.is_level(again))

    def test_a_town_from_nothing(self):
        doc = self.doc("A02")
        doc.fence = False
        doc.clear()
        self.assertEqual(doc.shapes, [])
        doc.add_path([(6000, -1000, 6000), (7000, -1000, 6000)])
        doc.extend(doc.part[1], 300)
        self.assertEqual(len(doc.shapes), 2)
        self.assertLess(doc.shapes[1].middle()[1], doc.shapes[0].middle()[1])
        before = list(doc.shapes)
        doc.add_block(square(6500, -1000, 6000, 60))
        doc.undo()
        self.assertEqual(doc.shapes, before)
        doc.redo()
        self.assertEqual(len(doc.shapes), 3)
        self.assertTrue(doc.dirty)
        self.assertTrue(doc.open_edges())
        self.assertEqual(town_edit.read(doc.data())[1:], doc.sets[1:])

    def test_a_wall_needs_a_side(self):
        doc = self.doc("A02")
        doc.clear()
        doc.add_block(square(6500, -1000, 6000))
        doc.pick(0)
        for side in (0, 1, 2):
            doc.set_side(side, False)
        self.assertEqual(list(doc.shape.sides), [3])
        doc.set_side(3, False)
        self.assertEqual(list(doc.shape.sides), [3])


if __name__ == "__main__":
    unittest.main()
