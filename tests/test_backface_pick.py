import unittest
import numpy as np
from PyQt6.QtGui import QMatrix4x4
from gui.widgets import polygon_pick as pp


def camera():
    """Looking down -Z from the origin, as the views' matrices do."""
    m = QMatrix4x4()
    m.perspective(45.0, 1.0, 0.1, 100.0)
    return m


class BackfacePickTests(unittest.TestCase):
    def setUp(self):
        self.mvp = camera()
        # A wall 5 units ahead: counter-clockwise as the camera sees it
        # (GL's front), and the same wall wound the other way.
        self.v = np.array(
            [(-1, -1, -5), (1, -1, -5), (0, 1, -5), (-1, -1, -8), (1, -1, -8), (0, 1, -8)], dtype=np.float64
        )
        self.front = np.array([[0, 1, 2]])
        self.back = np.array([[0, 2, 1]])

    def test_front_facing_follows_gl_winding(self):
        self.assertTrue(pp.front_facing(self.mvp, self.v, self.front)[0])
        self.assertFalse(pp.front_facing(self.mvp, self.v, self.back)[0])

    def test_large_mesh_filter_preserves_order_edges_and_hidden_faces(self):
        vertices = np.vstack([self.v, self.v[:3] + (20, 0, 0)])
        faces = np.tile([6, 7, 8], (800, 1))
        faces[[17, 103, 512, 650]] = [[3, 4, 5], [0, 1, 2], [0, 2, 1], [0, 1, 2]]
        visible = np.ones(len(faces), dtype=bool)
        visible[103] = False
        for origin in (np.zeros(3), np.array([0, 1, 0])):
            rows, distances = pp.ray_hits(origin, np.array([0, 0, -1]), vertices, faces, visible, self.mvp)
            np.testing.assert_array_equal(rows, [17, 650])
            np.testing.assert_allclose(distances, [8, 5])

    def test_a_click_passes_through_a_back_face(self):
        # Near wall seen from behind (culled), far wall facing the camera.
        faces = np.array([[0, 2, 1], [3, 4, 5]])
        owner = np.array([7, 9])
        origin, direction = np.zeros(3), np.array([0.0, 0.0, -1.0])
        self.assertEqual(pp.nearest_polygon(origin, direction, self.v, faces, owner, mvp=self.mvp), 9)
        # Without the view, the old behaviour: nearest face of either side.
        self.assertEqual(pp.nearest_polygon(origin, direction, self.v, faces, owner), 7)


if __name__ == '__main__':
    unittest.main()
