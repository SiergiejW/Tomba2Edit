import struct
import unittest
from pathlib import Path

import numpy as np

from game.objects import warps

ROOT = Path(__file__).resolve().parents[1]


class WarpSpawnTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_pipe_area_spawns_and_their_section_names(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        spawns = warps.spawns(exe, 1)
        self.assertEqual(len(spawns), 33)
        self.assertEqual({s[5] for s in spawns}, {'Pipe Area', 'Trolley Entrance', '...???'})
        # A DuckStation state taken at the "...?" entrance read area 1, spawn 31; Tomba stood by this record.
        self.assertEqual(spawns[31][1:4], (19122, -2028, 7719))
        self.assertEqual(spawns[31][5], '...???')
        self.assertEqual(warps.spawns(exe, 9), [])  # only the nine resident areas have a table


class GreyPaletteTests(unittest.TestCase):
    def test_luminance_in_five_bit_steps(self):
        from formats.models.smst_viewer import grey_palette

        palette = np.array([[248, 248, 192, 255], [72, 64, 64, 255], [0, 0, 0, 0]], dtype=np.uint8)
        grey = grey_palette(palette)
        # (77 R + 150 G + 29 B) >> 8 on the 5-bit values, as the game greys VRAM: 31,31,24 -> 30
        self.assertEqual(grey[0].tolist(), [240, 240, 240, 255])
        self.assertTrue((grey[:, 0] == grey[:, 1]).all() and (grey[:, 1] == grey[:, 2]).all())
        self.assertEqual(grey[:, 3].tolist(), [255, 255, 0])  # alpha (and so STP / never-drawn) is kept


if __name__ == '__main__':
    unittest.main()
