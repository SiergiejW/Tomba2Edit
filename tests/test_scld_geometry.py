import os
import unittest

from formats.level_collision import scld_geometry as sg
from formats.level_collision.scld_parser import SCLDEntry, PathPoint, load_scld, find_area_scld_location
from gui.widgets import collision_overlay as overlay


def entry(index=1, x=(0, 639), z=(9024, 9024), ls=0, le=0):
    """A plane along x, ten cells long, every cell a flat leaf; callers replace what they test."""
    e = SCLDEntry(index, 0, x[0], x[1], z[0], z[1], 0, ls, le, 0, 0, 0, 0)
    count = 10
    e.data0 = [v for i in range(count) for v in (0, i)] + [65535, count]
    e.assets = [(0, i, 1, 0) for i in range(count)]
    e.path = [PathPoint(0x0401, -6000, 0, 0, 0) for _ in range(count)]
    return e


class KindTests(unittest.TestCase):
    def test_roles_and_bits(self):
        self.assertEqual(sg.describe_kind(0x0401).role, "floor")
        self.assertEqual(sg.describe_kind(0x0012).role, "ceiling")
        self.assertEqual(sg.describe_kind(0x0004).role, "wall")
        self.assertEqual(sg.describe_kind(0x0084).role, "slope")  # 0x80 with a wall side
        self.assertEqual(sg.describe_kind(0x0401).material, 4)
        self.assertEqual(sg.describe_kind(0x8701).hi, 8)

    def test_grapple_only_where_the_game_tests_it(self):
        # FUN_800696c4: a wall with 0x100, a ceiling with 0x10 / 0x20.
        self.assertEqual(sg.describe_kind(0x0104).grapple, "wall")
        self.assertEqual(sg.describe_kind(0x0004).grapple, "")
        self.assertEqual(sg.describe_kind(0x0012).grapple, "ceiling")
        self.assertEqual(sg.describe_kind(0x0022).grapple, "ceiling (hangs lower)")
        self.assertEqual(sg.describe_kind(0x0002).grapple, "")
        self.assertEqual(sg.describe_kind(0x0101).grapple, "")  # a floor is never one

    def test_footstep_classes(self):
        self.assertIn("sound 2", sg.describe_kind(0x0101).sound)
        self.assertIn("0x8A", sg.describe_kind(0x0501).sound)
        self.assertEqual(sg.describe_kind(0x1501).sound, "")  # class 5 with a high nibble: default steps
        self.assertIn("0x90", sg.describe_kind(0x0A01).sound)


class PlaneTests(unittest.TestCase):
    def test_flat_plane_is_one_floor_per_cell(self):
        g = sg.PlaneGeometry(entry())
        self.assertEqual(len(g.segments), 10)
        self.assertTrue(all(s.role == "floor" for s in g.segments))
        self.assertEqual(set(g.owner), set(range(10)))
        self.assertEqual(len(g.runs), 1)  # one run end to end
        first = g.segments[0]
        self.assertEqual((first.a[1], first.b[1]), (-6000, -6000))

    def test_ramp_heights_come_from_pos_and_rise(self):
        e = entry()
        e.path[3] = PathPoint(0x0481, -6000, -128, 0, 0)  # rises 128 across its cell
        g = sg.PlaneGeometry(e)
        seg = next(s for s in g.segments if s.record == 3)
        self.assertEqual((seg.a[1], seg.b[1]), (-6000, -6128))
        self.assertEqual(seg.a[0] + 63, seg.b[0])  # across the 64-unit cell

    def test_wall_stands_at_the_cell_edge_with_its_height_range(self):
        e = entry()
        e.path[2] = PathPoint(0x0004, -6000, -270, 0, 0)
        e.assets[2] = (0, 2, 1, 0x0000)
        g = sg.PlaneGeometry(e)
        self.assertEqual(len(g.walls), 1)
        wall = g.walls[0]
        self.assertEqual((wall.y_bottom, wall.y_top), (-6000, -6270))
        self.assertEqual(wall.x, 128)  # entry edge of cell 2
        self.assertNotIn(2, [s.record for s in g.segments])

    def test_junction_cell_yields_layer_and_destinations(self):
        e = entry()
        # Cell 4 becomes a junction: table2 = [own leaf (record 4), Up -> plane 7].
        e.assets[4] = (0xC004 | 0x80, 0, 2, 0x0001)  # Up switch, index 1
        e.objects = [(0, 4, 1, 0), (0x4007, 0, 0xE000, 0x7530)]
        g = sg.PlaneGeometry(e)
        self.assertEqual(len(g.junctions), 1)
        j = g.junctions[0]
        self.assertEqual((j.direction, j.dest, j.how), ("up", 7, "manual"))
        self.assertIn(4, g.owner)  # the layer's record is placed
        self.assertTrue(g.owner[4].layer)

    def test_stacked_floor_junction_uses_its_native_height_gate(self):
        e = entry()
        e.assets[4] = (0xC005, 0, 2, 1)
        e.objects = [(0, 4, 2, 0), (0x4007, 0, (-7040) & 0xFFFF, 30000)]
        e.path[4] = PathPoint(0x0401, -2300, 0, 0, 0)
        e.path[5] = PathPoint(0x0401, -7040, 0, 0, 0)
        g = sg.PlaneGeometry(e)
        self.assertEqual(g.junctions[0].y, -7040)

    def test_gate_heights(self):
        j = sg.Junction(0, 0, 0, 0, 0, "up", "manual", 2, True, 0xE5C8, 0x7530, 8, False, 0)
        low, high = j.gate_heights()
        self.assertEqual((low, high), (6584, 36584))
        ungated = sg.Junction(0, 0, 0, 0, 0, "up", "manual", 2, False, 0, 0, 8, False, 0)
        self.assertIsNone(ungated.gate_heights())

    def test_links_name_the_planes_at_each_end(self):
        g = sg.PlaneGeometry(entry(ls=3, le=5))
        self.assertIn("plane 3", "\n".join(g.describe()))


class OverlayTests(unittest.TestCase):
    def test_default_style_draws_floors_with_curtains_and_walls(self):
        e = entry()
        e.path[2] = PathPoint(0x0004, -6000, -270, 0, 0)
        lines = overlay.add_scld(overlay.Lines(), [e])
        self.assertEqual(len(lines.surface) // 2, 9)  # nine floor cells
        self.assertEqual(len(lines.vertical) // 2, 1)  # one wall
        self.assertEqual(len(lines.fills), 9 * 6)  # two triangles under each cell
        self.assertEqual(
            overlay.add_scld(overlay.Lines(), [e], style=overlay.CollisionStyle(fill=False)).fills, []
        )

    def test_toggles_remove_their_layer(self):
        e = entry()
        style = overlay.CollisionStyle(floors=False)
        self.assertEqual(len(overlay.add_scld(overlay.Lines(), [e], style=style).surface), 0)
        style = overlay.CollisionStyle(cells=True, samples=True, fill=True, baselines=True)
        lines = overlay.add_scld(overlay.Lines(), [e], style=style)
        self.assertGreater(len(lines.surface), 20)
        self.assertGreater(len(lines.fills), 0)

    def test_only_plane_and_picking_text(self):
        a, b = entry(1), entry(2)
        lines = overlay.add_scld(overlay.Lines(), [a, b], style=overlay.CollisionStyle(only_plane=2))
        self.assertTrue(all(s[3] is b for s in lines.samples))
        text = overlay.sample_text(b, 0)
        self.assertIn("plane 3", text)
        self.assertIn("floor", text)

    def test_every_colour_mode_builds(self):
        for mode, _label, _tip in overlay.COLOR_MODES:
            lines = overlay.add_scld(overlay.Lines(), [entry()], style=overlay.CollisionStyle(color=mode))
            self.assertTrue(lines.surface_colors)
            self.assertTrue(overlay.legend_html(overlay.CollisionStyle(color=mode)))


DISC = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tomba2", "CD")


@unittest.skipUnless(os.path.exists(os.path.join(DISC, "TOMBA2.DAT")), "no disc")
class DiscTests(unittest.TestCase):
    def test_every_area_is_fully_owned_and_every_destination_exists(self):
        idx, dat = os.path.join(DISC, "TOMBA2.IDX"), os.path.join(DISC, "TOMBA2.DAT")
        seen = 0
        for chunk in range(64):
            try:
                where = find_area_scld_location(idx, chunk)
            except Exception:
                continue
            if not where:
                continue
            seen += 1
            scld = load_scld(dat, *where)
            for e in scld.entries:
                g = sg.geometry(e)
                self.assertEqual(
                    [r for r in range(len(e.path)) if r not in g.owner],
                    [],
                    f"chunk {chunk:02X} plane {g.number}: records no cell claims",
                )
                for j in g.junctions:
                    self.assertTrue(1 <= j.dest <= scld.entry_count)
        self.assertGreater(seen, 0)


if __name__ == "__main__":
    unittest.main()
