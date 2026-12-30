"""The project check: doors and warps without another end, new floors without collision, full memory."""

from pathlib import Path
from types import SimpleNamespace
import struct
import unittest
from unittest import mock

import numpy as np
from game.builds import game_build
from game.levels import level_memory, project_check
from game.objects import placement, warp_posts

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / "tomba2"


def floor(x, y, z, size=512):
    """A square floor as (vertices, faces) in the viewers' axes."""
    corners = [(z, -y, x), (z + size, -y, x), (z, -y, x + size), (z + size, -y, x + size)]
    return corners, [(0, 1, 2), (2, 1, 3)]


class Geometry(unittest.TestCase):
    def check(self, models, box):
        """geometry_problems of a level whose second model is new; box: one collision floor."""
        level = project_check.LevelFiles(4, 0, b"", b"", [(8, name) for name in models])
        old = project_check.LevelFiles(4, 0, b"", b"", [(8, b"old")])
        parsed = {n: {"vertices": m[0], "faces": m[1]} for n, m in models.items()}
        parsed[b"old"] = dict(zip(("vertices", "faces"), floor(0, 0, 0)))
        boxes = tuple(np.array([side], dtype=float) for side in box)
        with (
            mock.patch.object(project_check.mdat, "parse_mdat", lambda data: parsed[data]),
            mock.patch.object(project_check.format_detect, "best", lambda _d: SimpleNamespace(kind="MDAT")),
            mock.patch.object(project_check, "_collision_boxes", lambda _level: boxes),
        ):
            return project_check.geometry_problems(level, old)

    def test_new_floor_away_from_collision(self):
        found = self.check({b"new": floor(5000, 0, 5000)}, ((0, 0, 0), (512, 0, 512)))
        self.assertEqual(len(found), 1)
        kind, point = found[0].place
        self.assertEqual(kind, "point")
        self.assertTrue(5000 <= point[0] <= 5512 and point[1] == 0 and 5000 <= point[2] <= 5512)

    def test_new_floor_over_collision(self):
        self.assertEqual(self.check({b"new": floor(5000, 0, 5000)}, ((4900, 10, 5200), (5600, 10, 5200))), [])

    def test_floors_the_game_had_are_left_out(self):
        self.assertEqual(self.check({b"same": floor(0, 0, 0)}, ((9000, 0, 9000), (9500, 0, 9500))), [])


class Memory(unittest.TestCase):
    def test_only_too_much_is_a_problem(self):
        rooms = [level_memory.Room("a", "", 10, 10), level_memory.Room("b", "", 11, 10)]
        found = project_check.memory_problems(4, rooms)
        self.assertEqual([p.text[:1] for p in found], ["b"])


@unittest.skipUnless((GAME / "BIN/A01.BIN").exists(), "Local US retail required")
class Links(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        game_build.use(str(GAME / "MAIN.EXE"))
        cls.exe = (GAME / "MAIN.EXE").read_bytes()
        cls.overlay = (GAME / "BIN/A01.BIN").read_bytes()

    def problems(self, exe, overlay):
        level = project_check.LevelFiles(5, 1, exe, overlay)
        return project_check.link_problems({5: level})

    def test_the_original_level(self):
        self.assertEqual(self.problems(self.exe, self.overlay), [])

    def test_a_pair_and_a_post_without_its_other_end(self):
        source = placement.records(self.overlay)[0].offset
        overlay, exe = warp_posts.add_pair(
            self.overlay, self.exe, source, ((0, 0, 0), 0), ((500, 0, 0), 0)
        )
        self.assertEqual(self.problems(exe, overlay), [])
        post = next(r for r in placement.records(overlay) if warp_posts.is_post(overlay, r.handler))
        broken = bytearray(overlay)
        at = post.handler - placement.OVERLAY_BASE + warp_posts.DATA_AT + 16
        struct.pack_into("<I", broken, at, 0x80150000)
        found = self.problems(exe, bytes(broken))
        self.assertEqual([p.place[1].handler for p in found], [post.handler])

    def test_memory_of_added_posts(self):
        source = placement.records(self.overlay)[0].offset
        before = level_memory.program_rooms(self.exe, self.overlay, 1)
        overlay, exe = warp_posts.add_pair(
            self.overlay, self.exe, source, ((0, 0, 0), 0), ((500, 0, 0), 0)
        )
        after = level_memory.program_rooms(exe, overlay, 1)
        self.assertEqual(sum(r.used for r in before), 0)
        self.assertEqual([r.used for r in after if r.count], [2])


if __name__ == "__main__":
    unittest.main()
