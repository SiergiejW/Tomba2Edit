import math
import unittest

from formats.level_collision.scld_parser import SCLDEntry, PathPoint

try:
    from game.traversal import CollisionWorld, FollowCamera, Input, Interaction, Player, Tuning
except ModuleNotFoundError:
    CollisionWorld = None


def plane(index=0, length=2047, z=0, height=0, links=(0, 0)):
    count = length // 64 + 1
    e = SCLDEntry(index, 0, 0, length, z, z, 0, *links, 0, 0, 0, 0)
    e.data0 = [v for i in range(count) for v in (0, i)] + [65535, count]
    e.assets = [(8, i, 1, 0) for i in range(count)]
    e.path = [PathPoint(1, -height, 0, 0, 0) for i in range(count)]
    return e


@unittest.skipUnless(CollisionWorld, "game/traversal.py is not part of the project now")
class TraversalTests(unittest.TestCase):
    def setUp(self):
        self.world = CollisionWorld([plane()])
        self.player = Player(self.world, self.world.spawn(1, 128))

    def test_walk_and_dash(self):
        p = self.player
        for _ in range(20):
            p.tick(Input(move=1, dash=True))
        self.assertTrue(p.grounded)
        self.assertAlmostEqual(p.y, 0)
        self.assertAlmostEqual(p.speed, p.tuning.speed * p.tuning.dash_multiplier)
        self.assertGreater(p.s, 600)

    def test_variable_jump_and_landing(self):
        heights = []
        for held in (False, True):
            self.player.reset()
            top = 0
            for frame in range(100):
                self.player.tick(Input(jump=frame == 0, jump_held=held))
                top = max(top, self.player.y)
            heights.append(top)
            self.assertTrue(self.player.grounded)
            self.assertEqual(self.player.y, 0)
        self.assertGreater(heights[1], heights[0] * 2)

    def test_gap_does_not_create_floor(self):
        self.world.lanes[1].entry.path[4].kind = 0
        self.player.s = 265
        self.player.tick(Input())
        self.assertFalse(self.player.grounded)
        self.assertLess(self.player.y, 0)

    def test_stacked_floor_stays_below_bridge(self):
        e = plane()
        for i in range(len(e.assets)):
            e.assets[i] = (8, i * 2, 2, 0)
        e.path = [PathPoint(1, -h, 0, 0, 0) for _ in e.assets for h in (0, 500)]
        world = CollisionWorld([e])
        self.assertEqual(world.spawn(1, 128, 0)[2], 0)
        p = Player(world, world.spawn(1, 128, 0))
        for _ in range(10):
            p.tick(Input(move=1))
        self.assertEqual(p.y, 0)

    def test_ceiling_stops_jump(self):
        e = plane()
        for i in range(len(e.assets)):
            e.assets[i] = (8, i * 2, 2, 0)
        e.path = [PathPoint(k, -h, 0, 0, 0) for _ in e.assets for k, h in ((1, 0), (2, 240))]
        p = Player(CollisionWorld([e]), (1, 128, 0))
        maximum = 0
        for i in range(60):
            p.tick(Input(jump=i == 0, jump_held=True))
            maximum = max(maximum, p.y)
        self.assertLessEqual(maximum, 80)
        self.assertTrue(p.grounded)

    def test_wall_sweep(self):
        e = plane()
        e.path.append(PathPoint(4, 0, -240, 0, 0))
        e.assets[8] = (8, len(e.path) - 1, 1, 0)
        w = CollisionWorld([e])
        self.assertAlmostEqual(w.lanes[1].blocked(450, 600, 0, Tuning()), 512 - 28)
        self.assertEqual(w.lanes[1].blocked(600, 450, 0, Tuning()), 450)

    def test_slope_uses_profile(self):
        self.world.lanes[1].entry.path[2].elevation = -64
        self.assertEqual(self.world.lanes[1].floor(160, 100), 32)

    def test_indirect_cell_and_cycle(self):
        e = plane()
        e.assets[2] = (0xC000, 0, 1, 0)
        e.objects = [(8, 2, 1, 0)]
        w = CollisionWorld([e])
        self.assertEqual(w.lanes[1].floor(160, 0), 0)
        e.objects = [(0xC000, 0, 1, 0)]
        self.assertIsNone(w.lanes[1].floor(160, 0))

    def test_endpoint_link(self):
        first = plane(length=255, links=(0, 2))
        second = plane(index=1, length=255, links=(1, 0))
        second.xxx1, second.xxx2 = 256, 511
        p = Player(CollisionWorld([first, second]), (1, 240, 0))
        for _ in range(3):
            p.tick(Input(move=1))
        self.assertEqual(p.lane, 2)
        self.assertTrue(p.grounded)

    def test_junction_requires_same_height_and_press(self):
        second = plane(index=1, length=1023)
        second.xxx1 = second.xxx2 = 512
        second.yyy1, second.yyy2 = 0, 1023
        second.data0 = [0, 0]
        second.assets = [(12, i, 1, 0) for i in range(16)]
        w = CollisionWorld([plane(), second])
        p = Player(w, (1, 512, 0))
        p.tick(Input())
        self.assertEqual(p.lane, 1)
        p.tick(Input(vertical=1, switch=True))
        for _ in range(9):
            p.tick(Input())
        self.assertEqual(p.lane, 2)
        p.reset()
        p.y = 1000
        self.assertEqual(w.exits(p, 90), [])

    def test_chain_and_jump_release(self):
        self.world.interactions = [Interaction('chain', 'chain', 0, 128, 0, 500)]
        p = self.player
        for _ in range(10):
            p.tick(Input(vertical=1))
        self.assertEqual(p.state, 'climb')
        self.assertGreater(p.y, 100)
        p.tick(Input(jump=True, jump_held=True))
        self.assertIsNone(p.climbing)
        self.assertGreater(p.vy, 0)

    def test_enemy_bounce_and_attack(self):
        enemy = Interaction('enemy', 'enemy', 0, 128, 0, 100)
        self.world.interactions = [enemy]
        p = self.player
        p.y, p.vy, p.grounded = 110, -600, False
        p.tick(Input())
        self.assertGreater(p.vy, 0)
        p.reset()
        p.tick(Input(attack=True))
        self.assertFalse(enemy.active)

    def test_camera_wrap_is_finite(self):
        c = FollowCamera()
        c.heading = 359
        c.aim = (0, 0, 0)
        for _ in range(120):
            aim, h = c.tick(self.player, 1 / 30)
        self.assertTrue(all(math.isfinite(v) for v in (*aim, h)))
        self.assertLess(abs((h - 90 + 180) % 360 - 180), 1)


if __name__ == '__main__':
    unittest.main()
