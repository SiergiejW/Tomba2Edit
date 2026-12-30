"""Native collision placement and scene-only pickup edits."""

import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from formats.level_collision.scld_parser import PathPoint, SCLDEntry
from formats.sprites.pickup_art import Frame, RewardArt
from game.objects.placement import Pickup, PlacementError
from gui.level.level_scene import LevelScene
from gui.level.scene.instance import Instance
from gui.level.scene.axes import view_point


def lane(index=0, z=1000, height=-500, profile=0):
    entry = SCLDEntry(index, 0, 1000, 1639, z, z, 0, 0, 0, 0, 0, 0, 0)
    entry.data0 = [v for i in range(10) for v in (0, i)] + [65535, 10]
    entry.assets = [(8, i, 1, profile) for i in range(10)]
    entry.path = [PathPoint(1, height, 0, 0, 0) for _ in range(10)]
    return entry


def pickup(**fields):
    defaults = dict(
        index=0,
        table=2,
        offset=-1,
        x=1120,
        y=-520,
        z=1000,
        type=2,
        alloc=2,
        persist=0,
        reward=0,
        bit=1,
        plane=1,
        behaviour=0,
        config=4,
    )
    defaults.update(fields)
    return Pickup(**defaults)


def scene():
    result = LevelScene()
    result.overlay_path, result.exe_path = "A00.BIN", "MAIN.EXE"
    result.planes = [lane()]
    result.pickups = [pickup(offset=32, bit=0)]
    result.reward_art[4] = RewardArt(4, 10, 10, -1, 0, 0, (Frame(0, 1),))
    result.group = lambda source: (None, None)
    return result


class ScenePickupTests(unittest.TestCase):
    def test_add_chest_snaps_to_native_lane_and_keeps_existing_captures(self):
        target = scene()
        captured = Instance(0, "spawned", "captured effect")
        target.instances = [captured]
        target.drawn_polys = {123: ["original capture"]}
        item = pickup()
        added = target.add_pickup(item, view_point((1120, -520, 1020)))
        self.assertEqual(added.index, 1)
        self.assertIs(target.instances[0], captured)
        self.assertEqual(target.drawn_polys, {123: ["original capture"]})
        self.assertEqual(item.position, (1120, -500, 1000))
        self.assertEqual(item.plane, 1)
        self.assertEqual(added.angle, 0)
        self.assertIs(target.pickups[-1], item)
        self.assertEqual(target.instances[-1].pickup_parent, added.index)

    def test_crystal_keeps_authored_height_and_vertical_move_keeps_xz(self):
        target = scene()
        item = pickup(type=0, alloc=5, reward=4, y=-800)
        added = target.add_pickup(item)
        self.assertEqual(item.y, -800)
        original = item.x, item.z
        target.move_pickup(added, (9999, 950, 9999), axis="vertical")
        self.assertEqual((item.x, item.z), original)
        self.assertEqual(item.y, -950)

    def test_an_added_pickup_is_in_the_part_of_the_level_it_stands_in(self):
        target = scene()
        self.assertIsNone(target.add_pickup(pickup()).area_part)
        target.area_parts = [None, None]
        here = view_point((1120, -520, 1000))
        target.rooms = [("a", {"vertices": [here]}), ("b", {"vertices": [(9e4, 0.0, 0.0)]})]
        target.instances = [Instance(n, "room", "", room=n, area_part=n) for n in (0, 1)]
        self.assertEqual(target.add_pickup(pickup(type=0, alloc=5, reward=4), here).area_part, 0)
        target.rooms.reverse()
        self.assertEqual(target.add_pickup(pickup(type=0, alloc=5, reward=4), here).area_part, 1)

    def test_move_reselects_lane_and_updates_chest_heading(self):
        target = scene()
        second = lane(index=1, z=2000)
        target.planes.append(second)
        item = pickup()
        added = target.add_pickup(item)
        target.move_pickup(added, view_point((1280, -500, 2010)))
        self.assertEqual((item.plane, item.x, item.z), (2, 1280, 2000))
        preview = target.instances[-1]
        self.assertEqual(preview.x, added.x)
        self.assertEqual(preview.z, added.z)
        self.assertEqual(preview.y, added.y + 170)

    def test_horizontal_move_stays_on_current_lane(self):
        target = scene()
        target.planes.append(lane(index=1, z=2000))
        added = target.add_pickup(pickup())
        target.move_pickup(added, view_point((1300, -999, 2010)), axis="horizontal")
        self.assertEqual(added.pickup.plane, 1)
        self.assertEqual(added.pickup.position, (1300, -500, 1000))

    def test_encoded_cell_profile_and_floor_rise_use_integer_math(self):
        entry = lane(profile=(32 << 8))
        entry.path[2].elevation = -64
        pos, floor = LevelScene._scld_project(entry, (1160, -800, 1050))
        self.assertEqual(pos, (1160, -800, 1016))
        self.assertEqual(floor, -532)

    def test_empty_collision_cell_is_rejected_without_partial_add(self):
        target = scene()
        target.planes[0].assets = []
        original = len(target.pickups), len(target.instances)
        item = pickup()
        before = copy.copy(item)
        with self.assertRaises(PlacementError):
            target.add_pickup(item)
        self.assertEqual((len(target.pickups), len(target.instances)), original)
        self.assertEqual(item, before)

    def test_native_town_chest_keeps_free_xz_and_quantized_yaw(self):
        target = scene()
        target.planes = []
        floor = SimpleNamespace(
            kind="floor", corners=[(0, 0), (2000, 0), (2000, 2000), (0, 2000)], height=lambda x, z: -500
        )
        with patch(
            "gui.level.scene.planes.town_collision.find", return_value=[SimpleNamespace(planes=[floor])]
        ):
            target.overlay_data = b"town collision"
            with patch.object(target, "_given_tables", return_value=set()):
                added = target.add_pickup(pickup(), view_point((1234, -600, 1432)))
            self.assertEqual(added.pickup.position, (1234, -500, 1432))
            self.assertEqual(added.pickup.behaviour, 4)
            self.assertTrue(target.can_rotate_pickup(added.pickup))
            self.assertEqual(target.rotate_pickup(added, 90), 90)
            self.assertEqual(added.pickup.plane, 64)

    def test_unproven_interior_loose_pickup_is_rejected(self):
        target = scene()
        with self.assertRaisesRegex(PlacementError, "interior only to chests"):
            target.add_pickup(pickup(type=0, alloc=5, reward=4), view=3)

    def test_refresh_type_preserves_other_instances_and_updates_preview(self):
        target = scene()
        target.reward_art[5] = RewardArt(5, 10, 10, -1, 0, 0, (Frame(1, 1),))
        added = target.add_pickup(pickup())
        old_child = target.instances[-1]
        added.pickup.config = 5
        target.refresh_pickup(added)
        self.assertIs(target.instances[-1], old_child)
        self.assertIs(old_child.art, target.reward_art[5])
        self.assertIn("200 AP", old_child.label)

    def test_unsupported_table_or_rotation_is_rejected(self):
        target = scene()
        with self.assertRaisesRegex(PlacementError, "does not call"):
            target.add_pickup(pickup(table=41))
        added = target.add_pickup(pickup())
        with self.assertRaisesRegex(PlacementError, "orientation from collision"):
            target.rotate_pickup(added, 90)


if __name__ == "__main__":
    unittest.main()
