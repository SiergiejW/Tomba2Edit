"""The frame-buffer forecast: its arithmetic, and the stock level against itself."""

import unittest
from unittest.mock import patch

from game.levels import frame_budget
from game.levels.frame_budget import LIMIT, View
from test_obj_exchange import mdat


def view(frame, other, scene='the opening', eye=(0, 0)):
    return View(
        frame, scene, eye, 0, 0, ((4096, 0, 0), (0, 4096, 0), (0, 0, 4096)), (0, 0, 0), 1, other, other
    )


class ForecastTests(unittest.TestCase):
    def forecast(self, recorded, scenery):
        with patch.object(frame_budget, 'scenery_bytes', side_effect=lambda *_: scenery):
            return frame_budget.forecast(mdat(), bytes(52 * 52), recorded=recorded)

    def test_fits_and_says_how_close(self):
        found = self.forecast([view(0, 30000), view(1, 60000)], 10000)
        self.assertTrue(found.fits)
        self.assertEqual((found.peak, found.over, found.frames), (70000, 0, 2))
        self.assertIn('fits', found.text())

    def test_too_heavy_names_the_scene_and_counts_frames(self):
        recorded = [view(0, 70000), view(1, 72000), view(2, 20000, 'the street, walking right')]
        found = self.forecast(recorded, 12000)
        self.assertFalse(found.fits)
        self.assertEqual((found.peak, found.over), (84000, 2))
        self.assertEqual(found.cuts, [])  # 82,000 followed a heavy frame: the patch sees it coming
        self.assertIn('the opening up to 84,000', found.text())
        self.assertNotIn('walking right', found.text())

    def test_a_cut_from_a_light_frame_is_what_the_patch_misses(self):
        recorded = [view(0, 20000), view(1, 75000), view(5, 75000)]
        found = self.forecast(recorded, 10000)
        self.assertEqual([v.frame for v in found.cuts], [1])  # frame 5 has no recorded neighbour
        self.assertIn('scene cut', found.text())

    def test_a_held_camera_is_measured_once(self):
        with patch.object(frame_budget, 'scenery_bytes', return_value=5000) as measured:
            frame_budget.forecast(mdat(), bytes(52 * 52), recorded=[view(n, 1000 * n) for n in range(50)])
        self.assertEqual(measured.call_count, 1)

    @unittest.skipUnless(frame_budget.VIEWS.is_file(), 'no recorded frames')
    def test_the_recording_holds_the_stock_game(self):
        recorded = frame_budget.views()
        self.assertGreater(len(recorded), 1000)
        self.assertLessEqual(max(v.total for v in recorded), LIMIT)
        self.assertTrue(all(0 <= v.other <= v.total for v in recorded))


if __name__ == '__main__':
    unittest.main()
