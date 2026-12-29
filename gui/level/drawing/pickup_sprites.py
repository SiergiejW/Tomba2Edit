"""Crystals, apples and other sprites, prepared for drawing in the level.

formats/sprites/pickup_art.py has the sprite, palette and frames of each pickup. Here every frame a
level needs is cut out of VRAM and packed into one texture, with the rectangle of each one. Placed
objects that are sprites too, such as the jumpable fish or a torch, come through the same
billboards(), with their art from formats/sprites/object_sprites.py.

The seven crystals are one picture with different palettes, so the texture is keyed by (frame,
clut).

Size: f_BuildActorSpriteQuadVertices makes one texel five world units. The pickup routine then
scales a pickup by 0x1300 / 4096, which gives just under six; a sprite object stays at five. A
reward's own width and height are its collision box, not its size on screen.
"""

from dataclasses import dataclass, replace

import numpy as np

from game.builds import game_build
from formats.sprites import sprt_render
from formats.sprites.sprt_parser import load_sprt

# The bank shared by all areas (the first file of the resident chunk, at the start of the DAT) and
# the area's own bank, SDAT id 10 (see formats/sprites/pickup_art.py).
RESIDENT_SPRT_ID = 0
AREA_SPRT_ID = 10
# The demos number their slots their own way (game/builds/game_build.py).
_BUILD = game_build.Addresses(globals(), slots=("RESIDENT_SPRT_ID", "AREA_SPRT_ID"))

# The scale the pickup routine gives the actor, in the PSX's 4096ths.
ACTOR_SCALE = 0x1300
ONE = 0x1000

# What f_BuildActorSpriteQuadVertices multiplies every vertex it writes
# by, before the actor's scale is applied.
TEXEL_UNITS = 5

# An additional scale used only for pickups; sprite objects do not have it.
PICKUP_UNITS = TEXEL_UNITS * ACTOR_SCALE / ONE
OBJECT_UNITS = float(TEXEL_UNITS)

# A gap between packed frames, so filtering can't bleed one into the next.
PAD = 1


@dataclass
class Placed:
    """Position and size of one frame in the atlas.

    Sizes are in texels, because a texel has a different size in world units for a pickup and for a
    sprite object.
    """

    u0: float
    v0: float
    u1: float
    v1: float
    width: float  # in texels
    height: float
    # Where the sprite's origin is inside the frame, in texels from the top left. A sprite hangs by
    # its origin and not by its corner.
    origin_x: float
    origin_y: float
    blend: object = None


class SpriteBank:
    """The resident sprite bank, cut against one area's VRAM."""

    def __init__(self, dat_path, dat_start, offset, size, vram):
        self.sprt = load_sprt(dat_path, dat_start, offset, size)
        self.textures = sprt_render.VRAMTextures(vram, stp=True) if vram else None
        self._images = {}

    def count(self):
        return len(self.sprt.sprites)

    def image(self, frame, clut=None):
        """(RGBA image, origin x, origin y) for one frame, or None.

        `clut` replaces the palette of every piece. The seven crystals are made this way.
        """
        key = (frame, clut)
        if key in self._images:
            return self._images[key]
        self._images[key] = None
        if 0 <= frame < len(self.sprt.sprites):
            sprite = self.sprt.sprites[frame]
            if clut is not None:
                sprite = replace(sprite, pieces=[replace(p, clut=clut) for p in sprite.pieces])
            try:
                self._images[key] = sprt_render.render_sprite(sprite, self.textures)
            except Exception:
                self._images[key] = None
        return self._images[key]

    def blend(self, frame):
        """The texture-page blend mode authored by a sprite frame."""
        if not 0 <= frame < len(self.sprt.sprites):
            return 0
        pieces = self.sprt.sprites[frame].pieces
        if not pieces:
            return 0
        from collections import Counter

        return Counter(piece.semi_transparency for piece in pieces).most_common(1)[0][0]


def build_atlas(banks, wanted, extra=()):
    """(atlas as an RGBA array, {(bank, frame, clut): Placed}) for every frame a level needs.

    `banks` is {name: SpriteBank}, usually the resident one and the level's own. Frames are packed
    in simple rows, because there are only a few dozen small ones.
    """
    cut = []
    for key in sorted(set(wanted)):
        which, frame, clut = key
        bank = banks.get(which)
        made = bank.image(frame, clut) if bank is not None else None
        if made is None:
            continue
        image, origin_x, origin_y = made
        if image.width and image.height:
            cut.append((key, np.asarray(image, dtype=np.uint8), origin_x, origin_y))
    # Captured projected sprites (Snow Fireflies, particles) have already
    # been cut from VRAM.  Packing them beside ordinary SPRT frames lets the
    # same camera-facing shader draw both kinds.
    cut.extend(
        (key, np.asarray(image, dtype=np.uint8), origin_x, origin_y)
        for key, image, origin_x, origin_y in extra
        if image is not None and image.shape[0] and image.shape[1]
    )
    if not cut:
        return None, {}

    width = max(64, max(a.shape[1] for _k, a, _x, _y in cut) + PAD * 2)
    # Near square: a captured effect's 64 frames stacked in a narrow atlas
    # ran past what a GPU takes as one texture.
    width = min(
        4096,
        max(width, int(np.sqrt(sum((a.shape[1] + PAD) * (a.shape[0] + PAD) for _k, a, _x, _y in cut)) * 1.4)),
    )
    rows, row, row_width, row_height = [], [], 0, 0
    for entry in cut:
        w = entry[1].shape[1] + PAD
        if row and row_width + w > width:
            rows.append((row, row_height))
            row, row_width, row_height = [], 0, 0
        row.append(entry)
        row_width += w
        row_height = max(row_height, entry[1].shape[0] + PAD)
    if row:
        rows.append((row, row_height))

    height = max(1, sum(h for _r, h in rows) + PAD)
    width = max(width, max((sum(e[1].shape[1] + PAD for e in r) for r, _h in rows), default=1) + PAD)
    atlas = np.zeros((height, width, 4), dtype=np.uint8)
    placed, y = {}, PAD
    for row, row_height in rows:
        x = PAD
        for key, pixels, origin_x, origin_y in row:
            h, w = pixels.shape[:2]
            atlas[y : y + h, x : x + w] = pixels
            bank = banks.get(key[0]) if isinstance(key, tuple) and key else None
            frame = key[1] if isinstance(key, tuple) and len(key) > 1 else None
            placed[key] = Placed(
                u0=x / width,
                v0=y / height,
                u1=(x + w) / width,
                v1=(y + h) / height,
                width=float(w),
                height=float(h),
                origin_x=float(origin_x),
                origin_y=float(origin_y),
                blend=(bank.blend(frame) if bank is not None else None),
            )
            x += w + PAD
        y += row_height
    return atlas, placed


@dataclass
class Billboard:
    """One pickup hanging in the level, with its animation."""

    index: int  # which instance of the scene it is
    x: float
    y: float
    z: float
    # (Placed, ticks) per step of the animation, in order.
    steps: tuple = ()
    loops: bool = False
    units: float = PICKUP_UNITS  # world units per texel
    # Four corners (view space, world units) the picture is stretched across,
    # or None for a picture facing the camera.
    corners: tuple = None
    # None is an opaque or cutout sprite; 0..3 are the PSX semi-transparent modes from the
    # texture-page word of a captured primitive.
    blend: object = None
    # The toolbar's Pickups switch must not hide fire, glare or other sprite
    # actors merely because they share this renderer.
    pickup: bool = False
    # Per step, the polygons a captured effect drew that are no rectangle -
    # ((Placed, its centre less the row's, 4 or 3 corner offsets about that
    # centre (world units, x right, y up), each corner's place in its
    # picture), ...) - or None for one picture a step.
    cards: tuple = None

    def step_now(self, tick):
        """Which step is showing at `tick`, or None if it has none."""
        if not self.steps:
            return None
        total = sum(max(t, 1) for _p, t in self.steps)
        if self.loops:
            tick %= max(total, 1)
        elif tick >= total:
            return len(self.steps) - 1
        for number, (_placed, ticks) in enumerate(self.steps):
            tick -= max(ticks, 1)
            if tick < 0:
                return number
        return len(self.steps) - 1

    def frame_now(self, tick):
        """Which frame is showing at `tick`, or None if it has none."""
        step = self.step_now(tick)
        return None if step is None else self.steps[step][0]


def billboards(instances, placed):
    """[Billboard, ...] for every pickup with frames in the atlas.

    Chests (which are models) and pickups whose sprite could not be read are not included.
    """
    out = []
    for instance in instances:
        art = getattr(instance, "art", None)
        if art is None or not art.frames:
            continue
        pickup = getattr(instance, "pickup", None)
        if pickup is not None and pickup.chest:
            # A chest is its model; what it holds hangs over it on its own row.
            continue
        key_clut = art.clut if art.recolored else None
        steps = tuple(
            (placed[(art.bank, f.frame, key_clut)], f.ticks)
            for f in art.frames
            if (art.bank, f.frame, key_clut) in placed
        )
        if not steps:
            continue
        out.append(
            Billboard(
                index=instance.index,
                x=instance.x,
                y=instance.y,
                z=instance.z,
                steps=steps,
                loops=art.loops,
                blend=(steps[0][0].blend if getattr(art, "semi_transparent", False) else None),
                corners=getattr(instance, "quad", None),
                pickup=pickup is not None,
                units=(
                    OBJECT_UNITS
                    if instance.role == "object" or getattr(instance, "object_sprite", False)
                    else PICKUP_UNITS
                ),
            )
        )
    return out


def wanted_frames(instances):
    """{(bank, frame, clut or None)} - every picture a level needs cut."""
    out = set()
    for instance in instances:
        art = getattr(instance, "art", None)
        if art is None:
            continue
        clut = art.clut if art.recolored else None
        out.update((art.bank, f.frame, clut) for f in art.frames)
    return out


def frame_at(art, tick):
    """The step of a reward's animation at `tick`.

    Each step has its own duration: ten steps of two ticks repeat every twenty. A sequence that
    doesn't loop stays on its last step.
    """
    frames = art.frames if art is not None else ()
    if not frames:
        return None
    total = sum(max(f.ticks, 1) for f in frames)
    if art.loops:
        tick %= max(total, 1)
    elif tick >= total:
        return frames[-1]
    for step in frames:
        tick -= max(step.ticks, 1)
        if tick < 0:
            return step
    return frames[-1]
