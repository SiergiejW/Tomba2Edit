"""Where a model added to a level goes."""

import types
import unittest
from unittest import mock

from gui.level.placing import add_geometry


class Within(unittest.TestCase):
    def at(self, point):
        faces = [types.SimpleNamespace(vertices=((100, 5, 100), (900, 5, 100), (5000, 0, 0), (900, 5, 900)))]
        with mock.patch.object(
            add_geometry, "parse_drwa", return_value=types.SimpleNamespace(width=2, height=2)
        ):
            return add_geometry.within(b"", 500, faces, point)

    def test_a_point_on_the_grid_stays(self):
        self.assertEqual(self.at((400.0, 9.0, 300.0)), (400.0, 9.0, 300.0))

    def test_one_past_it_goes_to_the_nearest_corner_on_it(self):
        self.assertEqual(self.at((1500.0, 0.0, 950.0)), (900.0, 5.0, 900.0))


if __name__ == "__main__":
    unittest.main()
