"""The rest pose of a character, from the game's own bone table.

The table is an array of 8-byte records (see formats/animation/skeleton_tree.py):

    s16 parent      the bone this one hangs from, -1 for a root
    s16 x, y, z its position relative to that parent, at rest

Bone i moves group i of the SMST. A group's vertices are relative to its own joint, so placing a
part is only a translation.

Tomba's table is in MAIN.EXE. Every other character's is in the overlay of its area, so an NPC can
only be posed when the area is known.

The game's y points down and its x is the viewer's depth, so (x, y, z) becomes (z, -y, x).
"""

import numpy as np

from formats.animation import skeleton_tree as skeleton
from gui.i18n import tr as _tr

# The layout Tomba and the pipe-area miner share: an upper body at 0
# with the head and arms on it, a pelvis at 8 with the legs. Anything
# past the legs is named by number - it differs per character, and is
# the hair on Tomba but a pickaxe on the miner.
COMMON = (
    "chest",
    "head",
    "left_arm_upper",
    "left_arm_lower",
    "left_hand",
    "right_arm_upper",
    "right_arm_lower",
    "right_hand",
    "pelvis",
    "left_leg_upper",
    "left_leg_lower",
    "left_foot",
    "right_leg_upper",
    "right_leg_lower",
    "right_foot",
)

# The parent list those names describe. Only a skeleton with exactly this shape gets them. In
# another one bone 2 can be an ear instead of an arm, so its bones are numbered instead.
HUMANOID = (-1, 0, 0, 2, 3, 0, 5, 6, -1, 8, 9, 10, 8, 12, 13)

# What Tomba's two spare bones are, so his hierarchy keeps the names the
# rest of the viewer already uses for them.
TOMBA_EXTRA = ("ponytail_start", "ponytail_end")

# How much better one skeleton has to fit than another to be preferred - see best_for. MARGIN is for
# a character's costume variants. TIE is for scores that are practically equal, such as Mizuno's
# 0.09 and the next table's 0.08.
MARGIN = 0.10
TIE = 0.03

# How many candidates the skeleton chooser offers - see ranked().
MOST_CHOICES = 60


def load_sources(exe_path, overlay_path, others=(), cache=None):
    """[(label, bytes)] to look for skeletons in, in order of priority.

    This area's own overlay is first, then the player's table in MAIN.EXE. `others` allows a wider
    search; MainWindow does not use it - see its _skeleton_sources.
    """
    out = []
    cache = {} if cache is None else cache

    def read(label, path):
        if not path:
            return
        if path not in cache:
            try:
                with open(path, "rb") as f:
                    cache[path] = f.read()
            except OSError:
                cache[path] = None
        if cache[path] is not None:
            out.append((label, cache[path]))

    read("overlay", overlay_path)
    read("MAIN.EXE", exe_path)
    for path in others:
        if path != overlay_path:
            read("other", path)
    return out


def candidates(sources, limbs):
    """Every skeleton with this many bones: [(label, offset, bones)]."""
    out = []
    for label, data in sources or ():
        for offset in skeleton.tables_of_size(data, limbs):
            out.append((label, offset, skeleton.read_table(data, offset, limbs)))
    return out


def pick(sources, limbs):
    """The skeleton to use for a model with this many limbs, or None."""
    found = candidates(sources, limbs)
    return found[0][2] if found else None


def mesh_blocks(model):
    """One vertex array per group, or None for a group with no mesh. Built once and passed to fit()
    for every candidate, because an area can have thousands.
    """
    import numpy as np

    vertices = np.asarray(model.get("vertices") or (), dtype=float)
    groups = model.get("groups") or ()
    if not len(vertices) or not groups:
        return None
    blocks = []
    for group in groups:
        if group.vertex_count < 3:
            blocks.append(None)
        else:
            blocks.append(vertices[group.first_vertex : group.first_vertex + group.vertex_count])
    return blocks


def fit(bones, model, blocks=None):
    """How badly a skeleton fits a model: lower is better, None if there is nothing to measure.

    An overlay has several skeletons with the same number of bones, so the count alone does not say
    whose it is. The model does: a part's mesh reaches about as far as the next joint, an upper
    arm's to the elbow, a thigh's to the knee. This compares each bone's offset with how far its
    parent's mesh reaches in that direction. The right skeleton scores clearly lower, for example
    0.14 against 0.67 for the miner.

    A bone offset (x, y, z) in the game's axes is (z, -y, x) in the model's.
    """
    import numpy as np

    if blocks is None:
        blocks = mesh_blocks(model)
    if not blocks:
        return None
    total = 0.0
    counted = 0
    for parent, x, y, z in bones:
        if not 0 <= parent < len(blocks):
            continue
        block = blocks[parent]
        if block is None:
            continue
        distance = (x * x + y * y + z * z) ** 0.5
        if distance < 1e-6:
            continue
        offset = np.array([z / distance, -y / distance, x / distance])
        reach = float(np.max(block @ offset))
        total += abs(distance - reach) / max(distance, 1.0)
        counted += 1
    return total / counted if counted else None


def ranked(sources, model, limb_counts):
    """Every skeleton that could be this model's, best fit first: [(label, offset, bones, limbs,
    grade)].

    The best fit is not always right (it cannot tell costume variants apart), so the whole list is
    offered to choose from by eye.
    """
    blocks = mesh_blocks(model)
    out = []
    seen = set()
    for label, data in sources or ():
        for limbs in limb_counts:
            for offset in skeleton.tables_of_size(data, limbs):
                if (label, offset, limbs) in seen:
                    continue
                seen.add((label, offset, limbs))
                bones = skeleton.read_table(data, offset, limbs)
                grade = fit(bones, model, blocks)
                out.append((label, offset, bones, limbs, grade if grade is not None else float("inf")))
    out.sort(key=lambda row: row[4])
    # A noisy overlay can still offer more tables than anyone will read.
    # The list is for walking past a wrong pick by eye, and the right
    # one is never hundreds down a list sorted by fit, so it is cut to
    # something a dropdown can hold.
    return out[:MOST_CHOICES]


def best_for(sources, model, limb_counts):
    """The skeleton that fits `model` best, as (label, offset, bones, limbs, score), or None.

    Every limb count the animation uses is tried, because a bone that rarely moves is still part of
    the skeleton.
    """
    blocks = mesh_blocks(model)
    scored = []
    for rank, (label, data) in enumerate(sources or ()):
        for limbs in limb_counts:
            for offset in skeleton.tables_of_size(data, limbs):
                bones = skeleton.read_table(data, offset, limbs)
                grade = fit(bones, model, blocks)
                scored.append([grade if grade is not None else 9e9, rank, offset, label, bones, limbs])
    if not scored:
        return None

    # When several fit equally well, it depends on where they come from. In MAIN.EXE they are one
    # character in several outfits: Tomba has five 17-bone tables, all scoring about the same. The
    # earliest is his normal one.
    best = min(row[0] for row in scored)
    winner = min(scored, key=lambda row: (row[0], row[1], row[2]))
    if winner[3] == "MAIN.EXE":
        close = [row for row in scored if row[0] <= best + MARGIN and row[3] == "MAIN.EXE"]
        grade, _rank, offset, label, bones, limbs = min(close, key=lambda row: (row[1], row[2]))
        return label, offset, bones, limbs, grade, len(scored)

    # In an overlay they are different characters and the order has no meaning. The one with as many
    # bones as the animation mostly moves is taken. This is only used for ties.
    tied = [row for row in scored if row[0] <= best + TIE]
    usual = limb_counts[0] if limb_counts else None
    preferred = [row for row in tied if row[5] == usual]
    grade, _rank, offset, label, bones, limbs = min(preferred or tied, key=lambda row: row[0])
    return label, offset, bones, limbs, grade, len(scored)


def signature(bones):
    """The shape of a skeleton: its parent list.

    Two tables with the same signature are the same rig in different proportions, such as a
    character and its costume variant.
    """
    return tuple(int(b[0]) for b in bones)


def describe(bones):
    """A short description of a skeleton's structure, for the chooser.

    Uses only the tree. It does not identify the bones - see COMMON.
    """
    if not bones:
        return "empty"
    parents = signature(bones)
    if humanoid(bones):
        return "humanoid"
    roots = sum(1 for p in parents if p < 0)
    kids = {}
    for i, p in enumerate(parents):
        if p >= 0:
            kids.setdefault(p, 0)
            kids[p] += 1
    ends = sum(1 for i in range(len(parents)) if i not in kids)
    forks = sum(1 for n in kids.values() if n > 1)
    depth = 0
    for i in range(len(parents)):
        run, at, seen = 0, i, set()
        while 0 <= parents[at] and at not in seen:
            seen.add(at)
            at = parents[at]
            run += 1
        depth = max(depth, run)
    return _tr('{0} root{1}, {2} tips, {3} fork{4}, {5} deep').format(
        roots, 's' if roots != 1 else '', ends, forks, 's' if forks != 1 else '', depth
    )


def _letters(n):
    """0 -> A, 25 -> Z, 26 -> AA, in the spreadsheet way."""
    name = ""
    n += 1
    while n:
        n, rest = divmod(n - 1, 26)
        name = chr(ord("A") + rest) + name
    return name


def catalogue(sources, sizes=range(3, 25)):
    """{signature: "Type A"} for every skeleton shape on the disc.

    Names are given for the whole disc at once, so a letter always means the same shape. The most
    common shapes get the first letters (Type A is an eight-bone upper body 69 characters share).
    Bone count and the signature break ties, so the names are the same every time.
    """
    seen = {}
    for _label, data in sources or ():
        words = skeleton._shorts(data)
        for count in sizes:
            for offset in skeleton.tables_of_size(data, count, words):
                sign = signature(skeleton.read_table(data, offset, count))
                seen[sign] = seen.get(sign, 0) + 1
    order = sorted(seen, key=lambda s: (-seen[s], len(s), s))
    return {sign: _tr('Type {0}').format(_letters(i)) for i, sign in enumerate(order)}


def humanoid(bones):
    """Whether COMMON's names match this skeleton - see COMMON."""
    return tuple(b[0] for b in bones[: len(HUMANOID)]) == HUMANOID


def hierarchy(bones):
    """((name, parent), ...) in the shape the viewer already expects."""
    known = humanoid(bones)
    out = []
    for i, (parent, *_place) in enumerate(bones):
        if known and i < len(COMMON):
            name = COMMON[i]
        elif known and len(bones) == 17 and i - len(COMMON) < len(TOMBA_EXTRA):
            name = TOMBA_EXTRA[i - len(COMMON)]
        else:
            name = _tr('bone {0}').format(i)
        out.append((name, None if parent < 0 else parent))
    return tuple(out)


def joints(bones):
    """The position of every bone at rest, in the viewer's axes, as (n, 3).

    The game's (x, y, z) becomes (z, -y, x). That differs from the [x, -y, z]
    formats/models/smst_parser.py uses for vertices, because on the disc the meshes and the bone
    table are a quarter turn apart. This was confirmed on the ghost guard's tongue, where only this
    order places each segment along the chain.

    It is a rotation, not a reflection, so skeleton._euler_matrix can use it too.
    """
    placed = skeleton.assemble(bones)
    return np.array([(z, -y, x) for _matrix, (x, y, z) in placed], dtype=np.float64)


# The largest cross-section difference between a spare and the part it replaces. The nearest
# candidate is chosen below, so this limit only excludes groups that are clearly different parts.
CROSS_TOLERANCE = 0.10


def spanning_groups(model, bones):
    """{bone: group} wherever the default group cannot reach its joint.

    A model can have the same part in two lengths, and the game's code picks one. The ghost guard's
    tongue is in entries 7-15 and again in 16-24, and f_SetActorPartModel in A06.BIN swaps the
    meshes together with the bone offsets (the second set is at 0x39274). With the wrong pair the
    tongue comes apart.

    A part has to reach the next bone. When the default group is too short, a spare that does reach
    is used, and of those the one with the most similar cross-section.
    """
    blocks = mesh_blocks(model)
    if not blocks:
        return {}
    children = {}
    for i, (parent, x, y, z) in enumerate(bones):
        if parent >= 0:
            children.setdefault(parent, []).append((x, y, z))

    picked = {}
    for bone in range(min(len(bones), len(blocks))):
        kids = children.get(bone)
        if not kids or blocks[bone] is None:
            continue
        x, y, z = max(kids, key=lambda k: k[0] ** 2 + k[1] ** 2 + k[2] ** 2)
        # the child's offset in the mesh's own axes - see joints()
        want = np.array([z, -y, x], dtype=np.float64)
        step = float(np.linalg.norm(want))
        if step < 1:
            continue
        along = want / step
        if float((blocks[bone] @ along).max()) >= step:
            continue  # the default already reaches

        def across(block):
            flat = block - np.outer(block @ along, along)
            return flat.max(axis=0) - flat.min(axis=0)

        mine = across(blocks[bone])
        scale = max(float(np.linalg.norm(mine)), 1.0)
        best = None
        for other in range(len(bones), len(blocks)):
            if blocks[other] is None:
                continue
            # A longer version of the same part has the same vertex count, as in all eight pairs of
            # the ghost guard (36 and 36). Without this check the koma pig's body, which ends a
            # little before its hip, is matched with one of its spare heads.
            if len(blocks[other]) != len(blocks[bone]):
                continue
            reach = float((blocks[other] @ along).max())
            if reach < step:
                continue  # would leave a gap too
            apart = float(np.linalg.norm(across(blocks[other]) - mine)) / scale
            if apart > CROSS_TOLERANCE:
                continue
            if best is None or (apart, reach) < best[:2]:
                best = (apart, reach, other)
        if best:
            picked[bone] = best[2]
    return picked


def rest_pose(model, bones, spares=None, first=0):
    """Stand an SMST up on its own skeleton: (vertices, pivots).

    Each group moves to its bone's joint without rotating, as in the game. A spare group goes where
    the bone it can replace is. `first` is the group of bone 0, for an animation that drives only
    part of an asset pack.
    """
    pivots = joints(bones)
    vertices = np.array(model["vertices"], dtype=np.float64)
    groups = model["groups"]

    def place(group_index, at):
        if group_index >= len(groups):
            return
        group = groups[group_index]
        if not group.vertex_count:
            return
        first = group.first_vertex
        block = vertices[first : first + group.vertex_count]
        vertices[first : first + group.vertex_count] = block + at

    for i in range(len(bones)):
        place(first + i, pivots[i])
    for extra, stands_in_for in (spares or {}).items():
        if stands_in_for < len(bones):
            place(extra, pivots[stands_in_for])
    return vertices, pivots
