"""The game's doors and its shrinking tunnel, as models that any level can be given.

Each is a group of the asset pack (file 12) of one level. Another level that has the same model already
is recognised by its corners and its picture: the group's number differs from level to level, and the
laughing and the crying door are one shape in two paints.
"""

from collections import namedtuple
import math

import numpy as np

from formats.models import retail_icon_render, smst_edit
from formats.models.smst_parser import parse_smst
from game.objects import warp_doors
from game.objects.warp_doors import CRYING, LAUGHING, TINY
from gui.i18n import N_

Model = namedtuple("Model", "key label chunk group")

LAUGH = Model("laugh", N_("Laughing door"), 10, 2)
CRY = Model("cry", N_("Crying door"), 10, 3)
TINY_DOORS = (
    Model("mouse", N_("Mouse door"), 10, 81),
    Model("paws", N_("Mouse door, back"), 10, 85),
    Model("little", N_("Little blue door"), 10, 82),
)
TUNNEL = Model("tunnel", N_("Minitta tunnel"), 12, 58)
PLAIN = (
    Model("blue", N_("Blue wooden door"), 4, 15),
    Model("pink", N_("Pink wooden door"), 4, 16),
    Model("pointed", N_("Pointed blue door"), 4, 17),
    Model("hut", N_("Hut door"), 4, 18),
    Model("barred", N_("Barred green door"), 4, 65),
    Model("window", N_("Door with a round window"), 5, 6),
    Model("tower", N_("Tower door"), 5, 57),
    Model("steel", N_("Steel door"), 6, 3),
    Model("steel_blue", N_("Blue steel door"), 6, 4),
    Model("steel_yellow", N_("Yellow steel door"), 6, 5),
    Model("steel_green", N_("Green steel door"), 6, 6),
    Model("red", N_("Red metal door"), 6, 9),
    Model("yellow", N_("Yellow plank door"), 6, 10),
    Model("leather", N_("Leather door"), 6, 18),
    Model("ornate", N_("Ornate red door"), 8, 18),
    Model("gothic", N_("Dark blue door"), 10, 80),
    Model("quilted", N_("Quilted door"), 11, 12),
    Model("temple", N_("Temple door"), 12, 22),
    Model("temple_gold", N_("Golden temple door"), 12, 25),
    Model("temple_blue", N_("Blue temple door"), 12, 26),
)
# palette item: (condition, its models)
KINDS = {
    "laugh_door": (LAUGHING, (LAUGH,)),
    "cry_door": (CRYING, (CRY,)),
    "tiny_door": (TINY, TINY_DOORS),
    "warp_door": (0, PLAIN),
}
# ... and the areas whose own pack has one of them
HOMES = {
    "laugh_door": (1, 6, 7, 16),
    "cry_door": (5, 6, 8, 16),
    "tiny_door": (1, 4, 6, 7, 8),
    "warp_door": (0, 1, 2, 4, 5, 6, 7, 8),
    "tunnel": (8,),
}
ALL = (LAUGH, CRY, *TINY_DOORS, *PLAIN, TUNNEL)
SIZE, ALIKE = 48, 9.0  # the picture two models are told apart by; mean difference per channel


def corners(model, group):
    """The group's corners in the viewer's axes, (n, 3)."""
    vertices = model["vertices"]
    return np.array(
        [
            vertices[n]
            for p in model["polygons"]
            if p["group"] == group
            for n in range(p["first_vertex"], p["first_vertex"] + p["vertex_count"])
        ],
        float,
    ).reshape(-1, 3)


def picture(model, group, vram, size=SIZE):
    return retail_icon_render.render_model(
        model, vram, groups=[group], size=size, yaw=-35.0, elevation=12.0, margin=3
    )


def apart(a, b):
    return np.abs(np.asarray(a, float) - np.asarray(b, float)).mean()


def same(a, b, others=()):
    """Whether two pictures show one thing, and none of `others` rather."""
    return apart(a, b) < min((ALIKE, *(apart(a, other) for other in others)))


def find(model, vram, shape, look, others=()):
    """Numbers of the groups of `model` that are the model with the corners `shape` and the picture `look`; `others` are
    pictures of that shape in other paints."""
    out, order = [], np.unique(shape, axis=0)
    for group in {p["group"] for p in model["polygons"]}:
        points = corners(model, group)
        if (
            len(points) == len(shape)
            and np.array_equal(np.unique(points, axis=0), order)
            and same(picture(model, group, vram), look, others)
        ):
            out.append(group)
    return sorted(out)


def one_group(blob, group):
    """A model file holding only that group of `blob`."""
    return smst_edit.rebuild(blob, [smst_edit.copy_group(blob, group)["bytes"]])


def parsed(blob):
    return parse_smst(blob, 0)


def is_across(points):
    """Whether the door is parallel to the game's z axis instead of its x axis."""
    low, high = points.min(axis=0), points.max(axis=0)
    return bool(high[0] - low[0] > high[2] - low[2])


def lift(points):
    """How far a model has to go up to stand on its lowest corner; some have their origin in the middle."""
    return min(max(0, round(-points[:, 1].min() / 8) * 8), warp_doors.LIFT)


def door(points, source, condition=0, along=0.0, away=True):
    """A Door showing the model whose corners are `points`, standing along a path that runs at `along`
    degrees, opening away from the camera or towards it."""
    low, high = points.min(axis=0), points.max(axis=0)
    # The viewer's axes are (z, -y, x) of the game's.
    hinge = -(low[2] + high[2]) / 2, -(low[0] + high[0]) / 2
    across = is_across(points)
    turn = along + (90.0 if across else 0.0)
    reach = -hinge[1] if across else -hinge[0]  # which way along the path it runs from its hinge
    backwards = (reach > 0) == bool(away)
    return warp_doors.Door(
        *source,
        condition,
        (round(hinge[0]), round(hinge[1])),
        (turn + 180) % 360 - 180,
        backwards,
        lift(points),
    )


def angle(direction):
    """The turn, in degrees, that lays the game's x axis along `direction` (x, z)."""
    return math.degrees(math.atan2(-direction[1], direction[0]))
