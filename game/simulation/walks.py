"""The movement of an actor that walks: its frames as recorded from its code (Track), the loop in
them that ends where it began, and that loop as the moving parts of one model (Walk), instead of
one model per frame.
"""

import struct

import numpy as np

from game.simulation.actor_assembly import rot_y
from game.simulation.actor_sim import ACTOR_SIZE, MAX_PARTS, PART_COUNT, PART_FRAME, PART_SIZE, PARTS, TURN

LOOKS = (200, 900, 1800)  # frames after which a round is looked for
LEAST, GAP = 60, 20  # a round's frames; units its two ends differ by
JOIN = 16  # frames that gap is spread over
MIN = 40  # going less far than this is no walk
REST = 400  # still for this long: it fell, or left, once
MAX_PIECES = 48  # as many as the viewer's shader moves
# Game axes to the viewer's, as level_scene.view_point().
AXES = np.array([[0.0, 0.0, 1.0], [0.0, -1.0, 0.0], [1.0, 0.0, 0.0]])


class Track:
    """One actor's frames as it goes about: where it stood, and its parts."""

    def __init__(self, mem, address, models):
        self.mem, self.address, self.models = mem, address, models
        self.places, self.raw = [], []  # (x, y, z, yaw); (actor bytes, part bytes)
        self.parts = ()
        self._arrays = None

    def add(self, position):
        """The actor's current state. False if it has different parts now."""
        mem, a = self.mem, self.address
        head = mem.bytes(a, ACTOR_SIZE + MAX_PARTS * 4)
        parts = tuple(
            p
            for p in struct.unpack_from(f"<{MAX_PARTS}I", head, PARTS)[: min(head[PART_COUNT], MAX_PARTS)]
            if p
        )
        if not self.raw:
            self.parts = parts
        if not parts or parts != self.parts:
            return False
        self.places.append((*map(float, position), float(struct.unpack_from("<h", head, TURN + 2)[0])))
        self.raw.append((head, b"".join(mem.bytes(p, PART_SIZE) for p in parts)))
        return True

    def load(self, frame):
        head, parts = self.raw[frame]
        self.mem.load(self.address, head)
        for n, part in enumerate(self.parts):
            self.mem.load(part, parts[n * PART_SIZE : (n + 1) * PART_SIZE])

    def arrays(self):
        """(places, part matrices, part positions, part models) by frame, a
        part that is not drawn, or has no model, being model 0."""
        if self._arrays is None or len(self._arrays[0]) != len(self.raw):
            raw = np.frombuffer(b"".join(p for _h, p in self.raw), dtype=np.uint8).reshape(
                len(self.raw), len(self.parts), PART_SIZE
            )

            def field(at, size, kind):
                return np.ascontiguousarray(raw[:, :, at : at + size]).view(kind)

            models = field(0x40, 4, "<u4")[..., 0]
            drawn = np.array([head[PART_FRAME] for head, _p in self.raw])[:, None]
            models = np.where(
                np.isin(models, list(self.models)) & (np.arange(models.shape[1]) < drawn), models, 0
            )
            self._arrays = (
                np.array(self.places),
                field(0x18, 18, "<i2") / 4096.0,
                field(0x2C, 12, "<i4").astype(np.float64),
                models,
            )
        return self._arrays

    def resting(self, frames):
        """Whether it does not move, or stopped long ago."""
        places = np.array(self.places)[:, :3]
        return np.ptp(places, axis=0).max() < MIN or (
            frames > REST and np.ptp(places[-REST:], axis=0).max() < 1
        )

    def round(self, last=True):
        """(first frame, frame it is back) of its round: the shortest that
        covers nearly all the longest does - or None. Before the `last` look,
        only one that takes in most of where it has been."""
        places, turns, at, models = self.arrays()
        n = len(places)
        # The number of drawn parts can change (when a load is put down), but not within a loop.
        drawn = (models != 0).sum(axis=1)
        spell = np.concatenate(([0], np.cumsum(drawn[1:] != drawn[:-1])))
        whole = np.concatenate((at.reshape(n, -1), turns.reshape(n, -1) * 150), axis=1)
        found = []
        for i in range(0, n - LEAST, 3):
            near = (
                i + LEAST + np.nonzero(np.abs(places[i + LEAST :, :3] - places[i, :3]).max(axis=1) <= GAP)[0]
            )
            near = near[spell[near] == spell[i]]
            if not len(near):
                continue
            gap = np.abs(whole[near] - whole[i]).max(axis=1)
            near, gap = near[gap <= GAP], gap[gap <= GAP]
            if not len(near):
                continue
            # The first and the last time it is back, at the closest of the
            # frames it passes by in.
            first, late = near <= near[0] + JOIN, near >= near[-1] - JOIN
            for j in {int(near[first][gap[first].argmin()]), int(near[late][gap[late].argmin()])}:
                found.append((float(np.ptp(places[i:j, :3], axis=0).max()), j - i, i, j))
        most = max((f[0] for f in found), default=0)
        if most < MIN or (not last and most < 0.6 * np.ptp(places[:, :3], axis=0).max()):
            return None
        _far, _length, i, j = min((f for f in found if f[0] >= 0.9 * most), key=lambda f: f[1])
        return i, j

    def clip(self, start, stop, pieces_now):
        """(poses, Steps) of its frames `start` to `stop`: a pose - its pieces,
        as `pieces_now()` reads them - for each set of models it is drawn
        with, and how those move. None when a part was never posed."""
        places, turns, at, models = self.arrays()
        looks, which = {}, []
        for k in range(start, stop + 1):
            which.append(looks.setdefault(tuple(models[k]), (len(looks), []))[0])
            looks[tuple(models[k])][1].append(k)
        poses, turned, moved = [], None, None
        for _number, frames in looks.values():
            parts = np.nonzero(models[frames[0]])[0]
            size = np.abs(np.linalg.det(turns[frames][:, parts].reshape(len(frames), len(parts), 3, 3)))
            good = np.nonzero((size > 0.2).all(axis=1))[0]
            if not len(good):
                return None
            self.load(frames[good[0]])
            pieces = pieces_now()
            order = [self.parts.index(p.address) for p in pieces if p.address in self.parts]
            if (
                not pieces
                or len(order) != len(pieces)
                or len(pieces) > MAX_PIECES
                or not all(p.posed for p in pieces)
                or (poses and len(pieces) != len(poses[0]))
            ):
                return None
            if turned is None:
                turned = np.zeros((len(which), len(pieces), 3, 3))
                moved = np.zeros((len(which), len(pieces), 3))
            here = np.array(frames) - start
            turned[here] = turns[frames][:, order].reshape(len(frames), len(pieces), 3, 3)
            moved[here] = at[frames][:, order]
            poses.append(pieces)
        # What is left between its last frame and its first, over the last few.
        root = places[start : stop + 1].copy()
        root[:, 3] = np.unwrap(root[:, 3], period=4096)
        whole = 4096 * np.round((root[-1, 3] - root[0, 3]) / 4096)
        count = len(which) - 1
        join = min(JOIN, count)
        for rows in (root, turned, moved):
            left = rows[-1] - rows[0]
            if rows is root:
                left[3] -= whole
            share = (np.arange(1, join + 1) / (join + 1)).reshape(-1, *(1,) * (rows.ndim - 1))
            rows[count - join : count] -= left * share
        which = which[:-1]
        unposed = [np.linalg.inv(np.array([p.matrix for p in pieces])) for pieces in poses]
        turned = turned[:-1] @ np.array(unposed)[which]
        return tuple(poses), Steps(which, turned, moved[:-1], root[:-1])


class Steps:
    """A round in game axes, a row a frame: which pose, each piece turned off
    that pose and where it is, and the actor's own (x, y, z, yaw)."""

    def __init__(self, which, turned, moved, root):
        self.which = tuple(which)
        self.turned = np.asarray(turned, dtype=np.float32)
        self.moved = np.asarray(moved, dtype=np.float32)
        self.root = np.asarray(root, dtype=np.float32)

    def __len__(self):
        return len(self.which)


class Walk:
    """Steps for a drawn assembly: its pieces `at` are the actor's own. The others, and everything
    attached to it, move with the actor.
    """

    def __init__(self, steps, poses, at, assembly):
        self.steps, self.at, self.count = steps, np.array(at), len(assembly.pieces)
        self.assembly = assembly  # its first pose: drawn as anything else, it is not walking
        self.rest = np.array([[p.position for p in pieces] for pieces in poses])
        self.origin, self.yaw = np.array(assembly.origin, dtype=np.float64), float(assembly.yaw)

    def __len__(self):
        return len(self.steps)

    def carry(self, frame, turn, base, scale):
        """(pieces + 1, 3, 4): what takes each piece, as the viewer has it
        posed, to where it is that frame - and last the actor itself. `turn`
        and `base` are the assembly's own, see actor_sim.Posed."""
        steps = self.steps
        frame %= len(steps)
        turned = np.empty((self.count + 1, 3, 3))
        turned[:] = rot_y(steps.root[frame, 3] - self.yaw)
        now = np.empty((self.count + 1, 3))
        rest = np.empty_like(now)
        now[:], rest[:] = steps.root[frame, :3], self.origin
        turned[self.at], now[self.at] = steps.turned[frame], steps.moved[frame]
        rest[self.at] = self.rest[steps.which[frame]]
        axes = AXES @ turn
        out = np.empty((self.count + 1, 3, 4))
        out[..., :3] = axes @ turned @ axes.T
        base = AXES @ base
        now, rest = (now - self.origin) @ axes.T + base, (rest - self.origin) @ axes.T + base
        out[..., 3] = (now - np.einsum("nij,nj->ni", out[..., :3], rest)) / scale
        return out


def in_place(rows):
    """Walk.carry()'s rows without the actor's own movement and turning."""
    back = np.linalg.inv(np.vstack((rows[-1], (0.0, 0.0, 0.0, 1.0))))[:3]
    out = back[:, :3] @ rows
    out[..., 3] += back[:, 3]
    return out


def carried(points, row):
    """Points transformed by one (3, 4) row of Walk.carry()."""
    return np.asarray(points, dtype=np.float64) @ row[:, :3].T + row[:, 3]
