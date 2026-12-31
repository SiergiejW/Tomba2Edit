"""The model viewer when its model changes before it was drawn."""

from pathlib import Path
import unittest

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from formats.models.smst_viewer import SMSTViewer
from gui.widgets.model_looks import LOOKS

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'

APP = QApplication.instance() or QApplication([])  # kept: the camera settings go with it


class ModelViewerTests(unittest.TestCase):
    def test_model_removed_before_it_was_drawn(self):
        viewer = SMSTViewer()
        viewer._arrays = ((),) * 6
        viewer._geometry_dirty = viewer._positions_dirty = True
        viewer.model_data = None
        viewer.prepare_buffers()
        viewer._vram_dirty = False
        viewer._sync_gl()  # has nothing to upload
        self.assertIsNone(viewer._arrays)


@unittest.skipUnless((ROOT / 'CD/TOMBA2.DAT').is_file(), 'Local US disc required')
class PartListTests(unittest.TestCase):
    def setUp(self):
        from formats.models.smst_panel import SMSTPanel
        from game.simulation import actor_sim

        self.viewer = SMSTViewer(orbit=('test_part_list', False))
        self.panel = SMSTPanel(self.viewer)
        self.addCleanup(self.panel.close)
        start, end = actor_sim.World._trail(str(ROOT / 'CD/TOMBA2.IDX'), 1)[:2]
        self.viewer.load_smst_data(str(ROOT / 'CD/TOMBA2.DAT'), start, end - start)
        self.panel.populate_table()

    def test_only_names_can_be_edited(self):
        table = self.panel.table
        for column in range(table.columnCount()):
            editable = bool(table.item(0, column).flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertEqual(editable, column == 0, column)

    def test_picked_polygon_is_drawn_last_and_framed(self):
        viewer = self.viewer
        self.assertFalse(viewer.camera_controls.orbit_view)
        number = viewer.groups[1].first_polygon
        viewer.select(number)
        count = viewer.polygons[number]['vertex_count']
        fill, ring = viewer.outline_runs
        self.assertEqual((fill[2], ring[2]), ((count - 2) * 3, count * 2))
        self.assertEqual(ring[1] + ring[2], len(viewer._outline_arrays[0]) // 3)
        self.assertEqual(len(viewer._selection_points()), count)
        # Another part from the list: the polygon is not what F goes to any more.
        self.panel.table.selectRow(2)
        self.assertIsNone(viewer.picked_polygon())
        self.assertEqual(len(viewer._selection_points()), viewer.groups[2].vertex_count)

    def test_buttons_change_only_what_is_visible(self):
        viewer, panel = self.viewer, self.panel
        self.assertFalse(panel.show_all.isEnabled() or panel.isolate.isEnabled())
        viewer.select(viewer.groups[1].first_polygon)
        self.assertEqual(viewer.outlined_part(), 1)
        panel.isolate.click()
        self.assertNotIn(1, viewer.hidden_groups)
        self.assertEqual(len(viewer.hidden_groups), len(viewer.groups) - 1)
        self.assertFalse(panel.isolate.isEnabled())
        # Clicking next to the model only deselects.
        viewer.select(None)
        self.assertIsNone(viewer.outlined_part())
        self.assertEqual(len(viewer.hidden_groups), len(viewer.groups) - 1)
        panel.table.selectRow(1)
        panel.show_all.click()
        self.assertEqual((viewer.hidden_groups, viewer.highlighted_group), (set(), 1))
        self.assertFalse(panel.show_all.isEnabled())
        self.assertTrue(panel.isolate.isEnabled())
        viewer.set_group_hidden(1, True)
        self.assertIsNone(viewer.outlined_part())

class LooksTests(unittest.TestCase):
    def press(self, viewer, number, modifier=Qt.KeyboardModifier.KeypadModifier):
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_0 + number, modifier)
        viewer.keyPressEvent(event)

    def test_num_keys_choose_what_is_drawn(self):
        viewer = SMSTViewer()
        ticks = lambda: tuple(a.isChecked() for a in (viewer.texture_mode_action, viewer.colours_action, viewer.wireframe_action))
        for number, look in LOOKS.items():
            self.press(viewer, number)
            self.assertEqual(ticks(), look, number)
            self.assertEqual(viewer.looks.texts.isChecked(), number != 6)
        self.press(viewer, 3, Qt.KeyboardModifier.NoModifier)
        self.press(viewer, 4)
        self.assertEqual(ticks(), LOOKS[6])
        self.press(viewer, 3)
        self.assertTrue(viewer.looks.lines_only)


if __name__ == '__main__':
    unittest.main()
