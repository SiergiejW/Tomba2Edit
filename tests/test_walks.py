"""A walker's round: found in its frames, seamless, and drawn as the game had it."""

import struct
import unittest
from types import SimpleNamespace as NS

import numpy as np

from game.simulation import actor_sim, walks
from game.simulation.actor_assembly import rot_y

ACTOR, FIRST, MODELS = 0x1000, 0x2000, {0x9000: (1, 0), 0x9004: (1, 1), 0x9008: (1, 2)}


class Memory:
    def __init__(self):
        self.ram = bytearray(0x10000)

    def bytes(self, at, size):
        return bytes(self.ram[at : at + size])

    def load(self, at, data):
        self.ram[at : at + len(data)] = data


def stand(mem, place, yaw, swing, head=0x9004, drawn=2):
    """The actor posed: a body at `place`, a head in front of it swung about."""
    parts = [FIRST, FIRST + actor_sim.PART_SIZE]
    mem.ram[ACTOR + actor_sim.PART_COUNT], mem.ram[ACTOR + actor_sim.PART_FRAME] = 2, drawn
    struct.pack_into("<2I", mem.ram, ACTOR + actor_sim.PARTS, *parts)
    struct.pack_into("<h", mem.ram, ACTOR + actor_sim.TURN + 2, (yaw + 2048) % 4096 - 2048)
    poses = [(rot_y(yaw), np.array(place)), (rot_y(yaw + swing), rot_y(yaw) @ (100.0, -50.0, 0.0) + place)]
    for part, model, (m, t) in zip(parts, (0x9000, head), poses):
        struct.pack_into("<9h", mem.ram, part + 0x18, *np.rint(m * 4096).astype(int).reshape(-1))
        struct.pack_into("<3i", mem.ram, part + 0x2C, *np.rint(t).astype(int))
        struct.pack_into("<I", mem.ram, part + 0x40, model)


def beat(k):
    """There and back along x in 200 frames, turning round at each end."""
    k %= 200
    out = k < 100
    return (k * 10.0 if out else 2000.0 - k * 10.0, 0.0, 500.0), 0 if out else 2048, 200 * (k % 20 > 9)


def followed(frames, path=beat, **more):
    mem = Memory()
    track = walks.Track(mem, ACTOR, MODELS)
    for k in range(frames):
        place, yaw, swing = path(k)
        stand(mem, place, yaw, swing, **{n: v(k) for n, v in more.items()})
        track.add(place)
    return track


def pieces(track):
    mem = track.mem
    out = []
    for n, part in enumerate(track.parts[: mem.ram[ACTOR + actor_sim.PART_FRAME]]):
        (model,) = struct.unpack_from("<I", mem.ram, part + 0x40)
        out.append(
            NS(
                source=MODELS[model],
                address=part,
                posed=True,
                matrix=np.array(struct.unpack_from("<9h", mem.ram, part + 0x18)).reshape(3, 3) / 4096,
                position=np.array(struct.unpack_from("<3i", mem.ram, part + 0x2C), dtype=float),
            )
        )
    return out


class RoundTest(unittest.TestCase):
    def test_finds_the_shortest_whole_round(self):
        start, stop = followed(700).round()
        self.assertEqual(stop - start, 200)

    def test_one_way_or_still_is_no_round(self):
        self.assertIsNone(followed(400, lambda k: ((k * 10.0, 0, 0), 0, 0)).round())
        self.assertTrue(followed(200, lambda k: ((0, 0, 0), 0, k % 30 * 9)).resting(200))
        self.assertTrue(followed(900, lambda k: ((0, min(k, 90) * 9.0, 0), 0, 0)).resting(900))

    def test_other_parts_end_the_track(self):
        track = followed(5)
        track.mem.ram[ACTOR + actor_sim.PART_COUNT] = 1
        self.assertFalse(track.add((0, 0, 0)))

    def test_a_round_keeps_to_one_number_of_parts(self):
        track = followed(700, drawn=lambda k: 2 if k < 150 else 1)
        start, _stop = track.round()
        self.assertGreaterEqual(start, 150)


class ClipTest(unittest.TestCase):
    def drawn(self, track, start, stop, turn=0, base=None):
        """Every frame of the round as the viewer draws it: (pieces, 3) places
        of a point (10, 20, 30) of each piece, in the viewer's axes."""
        poses, steps = track.clip(start, stop, lambda: pieces(track))
        out = []
        origin = np.array((0.0, 0.0, 500.0))
        turned, base = rot_y(turn), origin if base is None else np.array(base, dtype=float)
        walk = walks.Walk(steps, poses, (0, 1), NS(pieces=poses[0], origin=origin, yaw=0))
        for k in range(len(steps)):
            rows = walk.carry(k, turned, base, 1000.0)
            for piece, row in zip(poses[steps.which[k]], rows):
                at = turned @ (piece.matrix @ (10, 20, 30) + piece.position - origin) + base
                out.append(walks.carried(walks.AXES @ at / 1000, row))
            self.last = rows[-1]
        return poses, np.array(out).reshape(len(steps), -1, 3) * 1000

    def meant(self, track, k, turn=0, base=(0, 0, 500)):
        track.load(k)
        return [
            walks.AXES @ (rot_y(turn) @ (p.matrix @ (10, 20, 30) + p.position - (0, 0, 500)) + base)
            for p in pieces(track)
        ]

    def test_every_frame_is_the_games(self):
        track = followed(700)
        start, stop = track.round()
        _poses, drawn = self.drawn(track, start, stop)
        for k in range(0, stop - start, 7):
            np.testing.assert_allclose(drawn[k], self.meant(track, start + k), atol=0.6)

    def test_moved_and_turned_with_its_object(self):
        track = followed(700)
        start, stop = track.round()
        _poses, drawn = self.drawn(track, start, stop, 1024, (3000, 10, -70))
        for k in range(0, stop - start, 7):
            np.testing.assert_allclose(
                drawn[k], self.meant(track, start + k, 1024, (3000, 10, -70)), atol=0.6
            )

    def test_a_pose_for_each_set_of_models(self):
        track = followed(700, head=lambda k: 0x9004 if k % 200 < 60 else 0x9008)
        start, stop = track.round()
        poses, drawn = self.drawn(track, start, stop)
        self.assertEqual(sorted(p[1].source for p in poses), [(1, 1), (1, 2)])
        for k in range(0, stop - start, 7):
            np.testing.assert_allclose(drawn[k], self.meant(track, start + k), atol=0.6)

    def test_what_is_left_at_the_end_is_spread(self):
        def path(k):
            place, yaw, swing = beat(k)
            return (place[0], (k // 200) * 15.0, place[2]), yaw, swing

        track = followed(700, path)
        start, stop = track.round()
        _poses, drawn = self.drawn(track, start, stop)
        steps = np.abs(np.diff(np.concatenate((drawn, drawn[:1])), axis=0)[..., 1]).max(axis=1)
        self.assertLess(steps[-1], 3)


if __name__ == "__main__":
    unittest.main()
