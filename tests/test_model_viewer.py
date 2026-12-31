"""The model viewer when its model changes before it was drawn."""

import unittest

from PyQt6.QtWidgets import QApplication

from formats.models.smst_viewer import SMSTViewer


class ModelViewerTests(unittest.TestCase):
    def test_model_removed_before_it_was_drawn(self):
        app = QApplication.instance() or QApplication([])
        viewer = SMSTViewer()
        viewer._arrays = ((),) * 6
        viewer._geometry_dirty = viewer._positions_dirty = True
        viewer.model_data = None
        viewer.prepare_buffers()
        viewer._vram_dirty = False
        viewer._sync_gl()  # has nothing to upload
        self.assertIsNone(viewer._arrays)
        self.assertTrue(app)


if __name__ == '__main__':
    unittest.main()
