"""What a routine is about in a recorded screen: the polygons it draws itself, or else those of the actors
or of the terrain that it is called with. Play Routine draws a line around them."""

import numpy as np
from PIL import Image, ImageDraw

from game.builds import game_build
from game.simulation import actor_sim as sim
from psx.cpu import PASS, STOP

# Routines that draw what their first argument points to: models, sprites, and the terrain.
DRAW_ACTOR = (0x8003CCA4, 0x8003C2D4, 0x8003C464, 0x8003C5F8, 0x8003C788, 0x8003C8F4, 0x8003F07C, 0x8003F174)
DRAW_TERRAIN, TERRAIN = 0x8003D0BC, 0x800F2418
RENDER_MODE, OWN_DRAWING = 0x0B, {0x15: 0x7C, 0x16: 0x7C, 0x17: 0x7C, 0x20: 0x18}  # {mode: offset of its routine}
ARGUMENTS = 4, 5  # the registers of the first two
BEGINNING = 48  # instructions looked at for the use of an argument
SCALE = 2  # of the picture in which the line is found
ADDRESS = 0xFFFFFF


class Subject:
    """Notes which packets are written while `target` runs, and while the actors it was called with are drawn."""

    def __init__(self, world, hooks, target):
        self.world, self.hooks, self.target = world, hooks, target
        self.about, self.spans, self.open = set(), [], []
        main = game_build.current().main
        self.terrain = main(TERRAIN)
        read = world.mem.read
        self.used = [register for register in ARGUMENTS if _uses(read, target, register)]
        for routine in (*DRAW_ACTOR, DRAW_TERRAIN):
            at = main(routine)
            if at and at != target:
                self._listen(at)

    def _listen(self, at):
        before = self.hooks.get(at)

        def drawing(cpu):
            if cpu.r[4] in self.about:
                self._begin(cpu, False)
            return before(cpu) if before else PASS

        drawing.subject = True
        self.hooks[at] = drawing

    def _cursor(self):
        return self.world.mem.read(sim.PRIMITIVE_CURSOR, 4) & ADDRESS

    def called(self, cpu):
        """The routine that is shown begins."""
        given = [cpu.r[register] for register in self.used]
        actors = [at for at in given if at in self.world.by_address]
        others = [at for at in actors if at != sim.PLAYER]  # Tomba touches or does something to it
        for at in others or actors or [at for at in given if at == self.terrain]:
            self._add(at)
        self._begin(cpu, True)

    def _add(self, at):
        if at in self.about:
            return
        self.about.add(at)
        if at == self.terrain:
            return
        read = self.world.mem.read
        offset = OWN_DRAWING.get(read(at + RENDER_MODE, 1))
        routine = offset and read(at + offset, 4)
        if routine and routine != self.target and not hasattr(self.hooks.get(routine), 'subject'):
            self._listen(routine)

    def _begin(self, cpu, own):
        back, span = cpu.r[31], [own, self._cursor(), None, len(self.world.actors)]
        self.spans.append(span)
        if back == STOP:
            self.open.append(span)
            return
        before = self.hooks.get(back)

        def ended(cpu):
            self._end(span)
            if before:
                self.hooks[back] = before
                return before(cpu)
            self.hooks.pop(back, None)
            return PASS

        self.hooks[back] = ended

    def _end(self, span):
        span[2] = self._cursor()
        if span[0]:
            for one in self.world.actors[span[3]:]:  # it has made them
                self._add(one.address)

    def returned(self):
        """A call from outside the game's code is over."""
        for span in self.open:
            self._end(span)
        self.open.clear()

    def take(self, places):
        """({indexes of the polygons it draws}, {those of the actors}) of a frame, from the address of each
        polygon's packet. Then the next frame begins."""
        found = set(), set()
        for own, first, last, _actors in self.spans:
            if last is not None and last > first:
                found[not own].update(n for n, at in enumerate(places) if first <= at < last)
        self.spans = [span for span in self.spans if span[2] is None]
        return found


def _uses(read, routine, register):
    """Whether a routine reads an argument before it calls anything or writes to that register."""
    for at in range(routine, routine + 4 * BEGINNING, 4):
        word = read(at, 4)
        code, first, second, third = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
        stores = code in (0x28, 0x29, 0x2A, 0x2B, 0x2E, 0x3A)
        if code not in (2, 3, 0x0F) and (first == register or second == register and (code in (0, 4, 5) or stores)):
            return True
        if code == 3 or code == 0 and word & 63 in (8, 9):
            return False
        if (third if code == 0 else 0 if stores else second) == register:
            return False
    return False


def line(polygons, marked, width, height):
    """The line around the polygons with these indexes, without the edges of what stands in front of them:
    [(left, top, right, bottom)] in pixels."""
    if not marked:
        return []
    image, whole = (Image.new('L', (width * SCALE, height * SCALE)) for _ in range(2))
    draw, draw_whole = ImageDraw.Draw(image), ImageDraw.Draw(whole)
    for n in range(min(marked), len(polygons)):
        corners, blended = polygons[n][0], polygons[n][4]
        xs, ys = zip(*corners)
        # A sprite has holes: what is behind it can still be seen.
        sprite = len(corners) == 4 and len({*xs}) == len({*ys}) == 2
        if n not in marked and (blended or sprite):
            continue
        points = [(x * SCALE, y * SCALE) for x, y in corners]
        if len(points) == 4:
            points[2:] = points[:1:-1]
        draw.polygon(points, fill=255 if n in marked else 0)
        if n in marked:
            draw_whole.polygon(points, fill=255)
    inside = np.pad(np.asarray(image) > 0, SCALE)
    around = np.zeros_like(inside)
    for down in range(-SCALE, SCALE + 1):
        for right in range(-SCALE, SCALE + 1):
            around |= np.roll(inside, (down, right), (0, 1))
    ring = (around & ~inside)[SCALE:-SCALE, SCALE:-SCALE] & (np.asarray(whole) == 0)
    edge = np.ones_like(ring)  # where it goes on outside of the screen, the line is at the edge
    edge[SCALE:-SCALE, SCALE:-SCALE] = False
    ring |= edge & (np.asarray(image) > 0)
    steps = np.diff(np.pad(ring, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    (rows, first), (_rows, last) = np.nonzero(steps > 0), np.nonzero(steps < 0)
    return np.stack((first, rows, last, rows + 1), axis=1) / SCALE
