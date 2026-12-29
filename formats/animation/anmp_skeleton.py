"""Matches an animation's limbs to a model's polygon groups when no bone table is known.

An animation frame only holds rotations. Three more things are needed for a pose:

    which group each limb rotates   limb i turns group i. Tomba's groups 17-20 are spare
                                    heads and hands, drawn instead of the normal ones
    what hangs off what             taken from Patryk's "Tomba animation baked.blend"
    where the joints are            approximated from bounding boxes, see _joint_towards

The joints are only roughly right. Where the game's own bone table is known,
formats/animation/game_rest.py gives the exact ones.
"""

from gui.i18n import tr as _tr
import numpy as np

# (name, index of the limb it hangs off, or None for a root). The order
# IS the order the frame's limbs come in, and the index into the SMST's
# groups. Read off the rig; see the module docstring.
TOMBA_HIERARCHY = (
    ("chest", None),
    ("head", 0),
    ("left_arm_upper", 0),
    ("left_arm_lower", 2),
    ("left_hand", 3),
    ("right_arm_upper", 0),
    ("right_arm_lower", 5),
    ("right_hand", 6),
    ("pelvis", None),
    ("left_leg_upper", 8),
    ("left_leg_lower", 9),
    ("left_foot", 10),
    ("right_leg_upper", 8),
    ("right_leg_lower", 12),
    ("right_foot", 13),
    ("ponytail_start", 1),
    ("ponytail_end", 15),
)

# A model with a limb count that has no known hierarchy is posed as a flat list of limbs under a
# single root. Every part then rotates about its own centre, which is not correct.
HIERARCHIES = {len(TOMBA_HIERARCHY): TOMBA_HIERARCHY}


def hierarchy_for(limb_count):
    """The named hierarchy for a model with this many limbs, or a flat one. Returns (hierarchy,
    named) where `named` is False for a flat one.
    """
    known = HIERARCHIES.get(limb_count)
    if known:
        return known, True
    return tuple((_tr('limb {0}').format(i), None) for i in range(limb_count)), False


def _joint_towards(bounds, centre, parent_centre):
    """Where a limb hinges: the end of it that faces its parent.

    On the axis where the two centres are furthest apart, the joint goes on that face of the limb's
    bounding box. On the other two axes it is at the limb's centre. An upper arm hinges at the
    shoulder end, a head at the neck and a thigh at the hip.
    """
    offset = np.asarray(centre) - np.asarray(parent_centre)
    axis = int(np.argmax(np.abs(offset)))
    pivot = np.array(centre, dtype=np.float64)
    low, high = bounds[axis * 2], bounds[axis * 2 + 1]
    pivot[axis] = low if offset[axis] > 0 else high
    return pivot


def rest_pose(model, hierarchy):
    """Stand an SMST up in its rest pose: (vertices, pivots), or None if this model has no measured
    one.

    An SMST stores its parts packed together, so posing starts by putting them where they belong.
    Tomba's places and joints are measured (formats/animation/tomba_rest.py); rest_pivots() below
    estimates them for everything else.
    """
    from formats.animation.tomba_rest import REST_POSE

    names = [name for name, _ in hierarchy]
    if any(name not in REST_POSE for name in names):
        return None
    groups = model["groups"]
    if len(groups) < len(names):
        return None

    verts = np.array(model["vertices"], dtype=np.float64)
    pivots = np.zeros((len(names), 3))
    for i, name in enumerate(names):
        rotation, offset, pivot = REST_POSE[name]
        pivots[i] = pivot
        g = groups[i]
        if not g.vertex_count:
            continue
        at = g.first_vertex
        block = verts[at : at + g.vertex_count]
        verts[at : at + g.vertex_count] = block @ np.array(rotation).T + offset

    # Anything past the animated limbs - Tomba's spare heads and hands -
    # is placed with the part it stands in for, so switching to one puts
    # it in the right place instead of back at the origin.
    for extra, stands_in_for in SPARES.get(len(names), {}).items():
        if extra >= len(groups) or stands_in_for >= len(names):
            continue
        rotation, offset, _pivot = REST_POSE[names[stands_in_for]]
        g = groups[extra]
        if not g.vertex_count:
            continue
        at = g.first_vertex
        block = verts[at : at + g.vertex_count]
        verts[at : at + g.vertex_count] = block @ np.array(rotation).T + offset

    return verts, pivots


# Groups past the animated limbs, and the limb that each one can replace: Tomba's mouth-open head
# and half head, and his two open hands.
SPARES = {17: {17: 1, 18: 1, 19: 4, 20: 7}}


def rest_pivots(groups, hierarchy):
    """Where each limb turns, in model space, as an (n, 3) array.

    A root limb turns about its own centre; anything else about the end
    of itself that faces its parent (see _joint_towards)."""
    centres = []
    for i, _ in enumerate(hierarchy):
        g = groups[i] if i < len(groups) else None
        centres.append(np.array(g.centre if g and g.bounds else (0.0, 0.0, 0.0), dtype=np.float64))
    pivots = []
    for i, (_name, parent) in enumerate(hierarchy):
        g = groups[i] if i < len(groups) else None
        if parent is None or not g or not g.bounds:
            pivots.append(centres[i])
        else:
            pivots.append(_joint_towards(g.bounds, centres[i], centres[parent]))
    return np.array(pivots)


def _euler_matrix(rx, ry, rz):
    """A limb's local rotation, in the viewer's axes.

    The game applies RotMatrixX, RotMatrixY and RotMatrixZ to an identity, which is Rx(x) * Ry(y) *
    Rz(z) (f_UpdateActorSequentialAxisPartTransforms). The viewer's axes are the game's turned by T:
    (x, y, z) -> (z, -y, x), see game_rest.joints. So

        T Rx(a) T' = Rz(a)   T Ry(a) T' = Ry(-a)   T Rz(a) T' = Rx(a)

    and the whole product becomes Rz(x) * Ry(-y) * Rx(z). The order matters for any limb that turns
    about more than one axis.
    """
    cx, sx = np.cos(rz), np.sin(rz)
    cy, sy = np.cos(-ry), np.sin(-ry)
    cz, sz = np.cos(rx), np.sin(rx)
    mx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    my = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    mz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return mz @ my @ mx


def pose_transforms(
    rotations, translation, hierarchy, pivots, translation_scale=1.0, scales=None, inherit_scales=True
):
    """(rotation, offset) per limb: a vertex v of limb i goes to `rotation @ (v - pivot) + offset`.

    `rotations` is one (x, y, z) in radians per limb and `translation` the root's. A limb inherits
    its parent's rotation, so bending an elbow takes the hand along.

    `scales` is the per-limb scale of a bit-6 frame, or None. It goes inside the limb's own matrix
    (R * S, then the parent), as in f_UpdateActorScaledPartTransforms, so a stretched limb also
    carries its children further out. The sea anemone's stalk extends this way.

    With `inherit_scales=False` the parent's scale still lengthens the chain but does not widen the
    meshes further down it. The sea anemones' own renderer works like that.
    """
    # The frame's root move is in the game's axes like everything else,
    # so it takes the same turn game_rest.joints gives the joints.
    x, y, z = translation
    root = np.array((z, -y, x), dtype=np.float64) * translation_scale

    out = [None] * len(hierarchy)
    carriers = [None] * len(hierarchy)
    unscaled = [None] * len(hierarchy)
    order = sorted(range(len(hierarchy)), key=lambda i: _depth(hierarchy, i))
    for i in order:
        if i >= len(rotations):
            out[i] = (np.eye(3), pivots[i] + root)
            carriers[i] = np.eye(3)
            unscaled[i] = np.eye(3)
            continue
        rotation = _euler_matrix(*rotations[i])
        local_scale = np.eye(3)
        if scales is not None and i < len(scales):
            sx, sy, sz = scales[i]
            if (sx, sy, sz) != (1.0, 1.0, 1.0):
                local_scale = np.diag((sz, sy, sx))
        local = rotation @ local_scale
        parent = hierarchy[i][1]
        if parent is None:
            out[i] = (local, pivots[i] + root)
            carriers[i] = local
            unscaled[i] = rotation
        else:
            _shown, poff = out[parent]
            combined = carriers[parent] @ local
            # position of this limb's pivot after its parent's transform
            moved = carriers[parent] @ (pivots[i] - pivots[parent]) + poff
            carriers[i] = combined
            unscaled[i] = unscaled[parent] @ rotation
            shown = combined if inherit_scales else unscaled[i] @ local_scale
            out[i] = (shown, moved)
    return out


def _depth(hierarchy, i, _seen=None):
    depth = 0
    seen = set()
    while hierarchy[i][1] is not None and i not in seen:
        seen.add(i)
        i = hierarchy[i][1]
        depth += 1
    return depth
