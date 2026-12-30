import unittest

from formats.level_collision.scld_parser import SCLDEntry
from formats.level_collision.scld_render import heading_color


def plane(x1, z1, x2, z2):
    return SCLDEntry(0, 0, x1, x2, z1, z2, 0, 0, 0, 0, 0, 0, 0)


class HeadingTest(unittest.TestCase):
    def test_seen_from_above(self):
        self.assertEqual(plane(0, 5, 100, 5).heading, 0)
        self.assertEqual(plane(7, 0, 7, -50).heading, 90)
        self.assertAlmostEqual(plane(0, 0, 100, 100).heading, 45)
        self.assertIsNone(plane(3, 3, 3, 3).heading)

    def test_parallel_planes_share_a_colour(self):
        self.assertEqual(heading_color(plane(0, 0, 100, 50)), heading_color(plane(900, 20, 700, -80)))
        self.assertEqual(heading_color(plane(0, 0, 1000, -3)), heading_color(plane(0, 0, 10, 0)))
        self.assertNotEqual(heading_color(plane(0, 0, 100, 0)), heading_color(plane(0, 0, 0, 100)))


if __name__ == "__main__":
    unittest.main()
