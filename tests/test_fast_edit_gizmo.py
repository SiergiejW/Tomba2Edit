import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
import numpy as np
from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QWidget
from game.simulation import actor_sim
from gui.level.drawing.translation_gizmo import TranslationGizmo


class Viewer(QWidget):
    instance_moved = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.resize(600, 500)
        self.selected = 0
        self.edit_mode = True
        self.loading = False
        self.instances = [
            SimpleNamespace(
                index=0,
                x=0.0,
                y=0.0,
                z=0.0,
                angle=0.0,
                movable=True,
                role='npc',
                authored=False,
                pickup=None,
                placement=object(),
                native_scene_offset=None,
                to_record=MagicMock(),
            )
        ]
        self.refresh_instance = MagicMock()

    def _model_view_projection(self):
        return None


def event(kind, point, button=Qt.MouseButton.LeftButton):
    return QMouseEvent(kind, QPointF(*point), QPointF(*point), button, button, Qt.KeyboardModifier.NoModifier)


class FastEditTests(unittest.TestCase):
    def test_fast_initialises_every_room_without_recording(self):
        world = MagicMock()
        world.actors = []
        world.tag_chests.return_value = []
        with (
            patch.object(actor_sim, 'World', return_value=world),
            patch.object(actor_sim, 'installed_handlers', return_value={7: [8]}),
        ):
            result = actor_sim.simulate(
                'exe', __file__, 'dat', 'idx', 4, 0, [], lambda v: v, spawner=123, fast=True
            )
        self.assertIs(result, world)
        world.enter_scene.assert_called_once_with(123, 0, 0)
        world.run_rooms.assert_called_once_with(123, 0, 16, record=False)
        world.spawn_events.assert_called_once_with(
            {7: [8]}, 16, placed=True
        )  # only those the game places itself
        for name in ('record_pose_clips', 'record_clips', 'record_line_clips', 'record_firefly_flight'):
            getattr(world, name).assert_not_called()


class GizmoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.viewer = Viewer()
        self.gizmo = TranslationGizmo(self.viewer)
        self.gizmo.project = lambda point, matrix: np.array(
            (200 + point[0] * 0.1 + point[2] * 0.05, 200 - point[1] * 0.1 + point[2] * 0.05)
        )
        self.gizmo.sync()

    def tearDown(self):
        self.gizmo.cancel()
        self.viewer.close()

    def test_axes_use_native_coordinates_and_lock_in_simulation(self):
        self.assertEqual([line[0] for line in self.gizmo.lines], ['X', 'Y', 'Z'])
        self.assertEqual(tuple(self.gizmo.lines[0][1]), (0, 0, 1))
        self.viewer.edit_mode = False
        self.gizmo.sync()
        self.assertTrue(self.gizmo.locked)
        self.assertTrue(self.gizmo.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

    def test_drag_y_and_cancel_restore_position(self):
        line = self.gizmo.lines[1]
        p = line[4]
        self.gizmo.mousePressEvent(event(QMouseEvent.Type.MouseButtonPress, p))
        self.gizmo.mouseMoveEvent(event(QMouseEvent.Type.MouseMove, p + np.array((0, 20))))
        self.assertNotEqual(self.viewer.instances[0].y, 0)
        self.assertEqual(self.viewer.instances[0].x, 0)
        self.assertEqual(self.viewer.instances[0].z, 0)
        self.gizmo.cancel()
        self.assertEqual(self.viewer.instances[0].y, 0)

    def test_release_commits_one_move(self):
        commits = []
        self.viewer.instance_moved.connect(commits.append)
        p = self.gizmo.lines[0][4]
        self.gizmo.mousePressEvent(event(QMouseEvent.Type.MouseButtonPress, p))
        self.gizmo.mouseReleaseEvent(event(QMouseEvent.Type.MouseButtonRelease, p))
        self.assertEqual(commits, [0])

    def test_nearly_camera_aligned_axis_does_not_inflate_its_cone(self):
        # Z in view coordinates (native X) points almost into the camera.
        self.gizmo.project = lambda point, matrix: np.array(
            (200 + point[0] * 0.1 + point[2] * 0.011, 200 - point[1] * 0.1 + point[2] * 0.0001)
        )
        self.gizmo._sync_key = None
        self.gizmo.sync()
        self.assertEqual(len(self.gizmo.lines), 3)
        positions, _ = self.gizmo.mesh
        self.assertEqual(positions.dtype, np.float32)
        self.assertLess(float(np.max(np.ptp(positions, axis=0))), 1.0)
        # Rotating slightly through the head-on angle remains bounded.
        for slope in (0.0101, 0.015, 0.03):
            self.gizmo.project = lambda p, m, s=slope: np.array(
                (200 + p[0] * 0.1 + p[2] * s, 200 - p[1] * 0.1)
            )
            self.gizmo._sync_key = None
            self.gizmo.sync()
            self.assertLess(float(np.max(np.ptp(self.gizmo.mesh[0], axis=0))), 1.0)

    def test_hover_highlights_only_the_axis_under_cursor(self):
        original = {line[0]: line[2] for line in self.gizmo.lines}
        point = self.gizmo.lines[1][4]
        self.gizmo.mouseMoveEvent(event(QMouseEvent.Type.MouseMove, point))
        self.gizmo.sync()
        self.assertEqual(self.gizmo.hover_axis, 'Y')
        colors = {line[0]: line[2] for line in self.gizmo.lines}
        self.assertNotEqual(colors['Y'], original['Y'])
        self.assertEqual(colors['X'], original['X'])
        self.assertEqual(colors['Z'], original['Z'])
        from PyQt6.QtCore import QEvent

        self.gizmo.leaveEvent(QEvent(QEvent.Type.Leave))
        self.gizmo.sync()
        self.assertIsNone(self.gizmo.hover_axis)
        self.assertEqual({line[0]: line[2] for line in self.gizmo.lines}, original)

    def test_axes_follow_the_collision_and_squares_move_two_ways(self):
        self.viewer.scene = SimpleNamespace(collision_direction=lambda i: (0.6, 0.8))
        self.viewer._plane_point = lambda x, y, anchor, normal: np.array(
            ((x - 200) * 10.0, (200 - y) * 10.0, 0.0)
        )
        self.gizmo._sync_key = self.gizmo._axes_key = None
        self.gizmo.sync()
        axes = {line[0]: line[1] for line in self.gizmo.lines}
        np.testing.assert_allclose(axes['X'], (0.8, 0, 0.6))
        np.testing.assert_allclose(axes['Z'], (0.6, 0, -0.8))
        name, pair, screen = next(s for s in self.gizmo.squares if s[0] == 'XY')
        p = screen.mean(axis=0)
        self.assertEqual(self.gizmo._hit_axis(p), 'XY')
        self.gizmo.mousePressEvent(event(QMouseEvent.Type.MouseButtonPress, p))
        self.gizmo.mouseMoveEvent(event(QMouseEvent.Type.MouseMove, p + np.array((5, -7))))
        i = self.viewer.instances[0]
        # 50 view-x and 70 up, kept to the X arrow and Y: nothing across the path.
        self.assertAlmostEqual(i.y, 70)
        self.assertAlmostEqual(np.dot((i.x, 0, i.z), axes['Z']), 0)
        self.assertAlmostEqual(np.dot((i.x, 0, i.z), axes['X']), 40)
        self.gizmo.cancel()
        self.assertEqual((i.x, i.y, i.z), (0, 0, 0))


if __name__ == '__main__':
    unittest.main()
