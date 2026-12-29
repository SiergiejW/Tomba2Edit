"""Play as another character: puts its body in one of Tomba's costumes.

The low four bits of Tomba's appearance pick a costume: a model from chunk 1 and a bone table in
MAIN.EXE. Part i draws group i of the model. Groups after the bones are spares, such as open-mouth
heads and open hands, that FUN_80054790 swaps in. Tomba's animations only rotate limbs, so a body
with a matching skeleton can play all of them.

A swap writes three things, all checked first:

    DAT/IDX    the costume's model, replaced with the new one
    MAIN.EXE   the costume's bone table, with the new body's lengths
    IMG        the new body's textures, in chunk 1, which is always loaded
"""

from dataclasses import dataclass, field
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

import numpy as np

from formats.animation import skeleton_tree
from formats.models import smst_edit
from game.levels import texture_migrate
from psx import vram as psx_vram
from gui.i18n import tr as _tr
from game.characters.costumes import (
    COSTUMES,
    DRESS_SLOT,
    EMPTY,
    KEEP,
    NoRoom,
    PANTS_CLUTS,
    PANTS_ROWS,
    PANTS_TABLES,
    SOURCE,
    SPARES,
    SYSTEM_CHUNK,
    SwapError,
    exe_at,
    max_model,
    pants_slot,
    table_groups,
)
from game.characters.body_parts import (
    QUAD_VERTS,
    TRI_VERTS,
    _art_key,
    _chunk_file,
    _faces_only,
    _is_smst,
    _joined,
    _pieces,
    _runs,
    _shifted,
    _split,
    _trim,
    _vram_reader,
    absolute,
    auto_map,
    sampled,
)
from game.characters.band_cuts import banded
from game.characters.dress_colours import dress_palette, dress_versions
from game.characters.body_parts import _restone


@dataclass
class Plan:
    """What every bone of a costume becomes."""

    choices: list  # per target bone: (SOURCE, i) / (KEEP,) / (EMPTY,)
    merge_extras: bool = True  # unmapped source bones ride on their parent


def default_plan(source, costume):
    mapping = auto_map(source.bones, [(p, 0, 0, 0) for p in TOMBA_PARENTS[: costume.bones]])
    choices = []
    for bone in range(costume.bones):
        if bone >= 17:
            choices.append((KEEP,))  # wings stay
        elif mapping[bone] is not None and mapping[bone] < len(source.bones):
            choices.append((SOURCE, mapping[bone]))
        else:
            choices.append((EMPTY,))
    return Plan(choices)


TOMBA_PARENTS = (-1, 0, 0, 2, 3, 0, 5, 6, -1, 8, 9, 10, 8, 12, 13, 1, 15, 0, 0)


def source_bodies(source, plan):
    """{source bone: body} for every source bone the plan uses, with the
    unused ones merged into their nearest used ancestor."""
    bodies = [_faces_only(b) for b in smst_edit.bodies_of(source.model)]
    used = {c[1] for c in plan.choices if c[0] == SOURCE}
    # a rig with more bones than the body has parts: those bones draw nothing
    out = {b: bodies[b] if b < len(bodies) else smst_edit.empty_body() for b in used}
    merged = []
    if plan.merge_extras:
        at = absolute(source.bones)
        for bone in range(len(source.bones)):
            if bone in used or bone >= len(bodies):
                continue
            up = source.bones[bone][0]
            while up >= 0 and up not in used:
                up = source.bones[up][0]
            if up < 0 or not any(struct.unpack_from("<HH", bodies[bone], 0)):
                continue
            delta = tuple(a - b for a, b in zip(at[bone], at[up]))
            out[up] = _joined(out[up], _shifted(bodies[bone], delta))
            merged.append((bone, up))
    return out, merged


def _aliased(bodies):
    """An SMST of these group bodies, identical ones stored once."""
    unique = list(dict.fromkeys(bodies))
    starts, at = {}, 4 + len(bodies) * 4
    for body in unique:
        starts[body] = at
        at += len(body)
    out = bytearray(struct.pack("<HH", 0, len(bodies)))
    for body in bodies:
        out += struct.pack("<I", starts[body])
    return bytes(out) + b"".join(unique)


def _in_order(part, back, moved):
    """`part` with its packets outside `back` replaced, in order, by `moved`'s."""
    from formats.blender.obj_exchange import _body

    pool = {"tri": [], "quad": []}
    for kind, at, size in smst_edit.packet_slots(moved):
        pool[kind].append(moved[at : at + size])
    out = []
    for kind, at, size in smst_edit.packet_slots(part):
        pkt = part[at : at + size]
        out.append(pkt if pkt in back else pool[kind].pop(0))
    return _body(out, part[: smst_edit.GROUP_HEADER])


def _reads_pants(blob):
    try:
        return any(
            texture_migrate._clut_address(struct.unpack_from("<H", blob, i + 7)[0]) == pants_slot()
            for i, _u in texture_migrate._packets(blob)
        )
    except Exception:
        return False


def compose(costume, costume_model, plan, bodies):
    """The costume's new SMST. Spares point at the body of the bone they
    stand in for - the game only ever reads through the pointer table, and
    a spare is drawn instead of its bone, never beside it."""
    old = smst_edit.bodies_of(costume_model)
    groups = len(old)
    if groups < costume.bones:
        raise SwapError(_tr('{0} has {1} groups for {2} bones').format(costume.name, groups, costume.bones))
    unique, refs = [], []

    def ref(body):
        for n, b in enumerate(unique):
            if b == body:
                return n
        unique.append(body)
        return len(unique) - 1

    def body_for(bone):
        kind = plan.choices[bone]
        if kind[0] == SOURCE:
            return bodies[kind[1]]
        if kind[0] == KEEP:
            return old[costume.group_of(bone)]
        return smst_edit.empty_body()

    by_bone = {}
    for g in range(groups):
        role = costume.role(g)
        if role is None or plan.choices[role[1]][0] == KEEP:
            refs.append(ref(old[g]))
            continue
        bone = role[1]
        if bone not in by_bone:
            by_bone[bone] = ref(body_for(bone))
        refs.append(by_bone[bone])
    table_end = 4 + groups * 4
    starts, at = [], table_end
    for body in unique:
        starts.append(at)
        at += len(body)
    out = bytearray(struct.pack("<HH", 0, groups))
    for r in refs:
        out += struct.pack("<I", starts[r])
    for body in unique:
        out += body
    return bytes(out)


def bone_table(costume, costume_bones, costume_model, source, plan, bodies):
    """The costume's bone records for the new body, feet where his were."""
    src = absolute(source.bones)
    table = [list(b) for b in costume_bones]
    for bone, choice in enumerate(plan.choices):
        if choice[0] != SOURCE:
            continue
        parent = costume_bones[bone][0]
        here = src[choice[1]]
        if parent >= 0 and plan.choices[parent][0] == SOURCE:
            base = src[plan.choices[parent][1]]
            table[bone][1:] = [h - b for h, b in zip(here, base)]
        elif parent < 0:
            table[bone][1:] = list(here)
    old = smst_edit.bodies_of(costume_model)
    old_feet = _lowest(
        costume_bones, {b: old[costume.group_of(b)] for b in range(costume.bones)}, range(costume.bones)
    )
    new_bodies = {
        b: (bodies[c[1]] if c[0] == SOURCE else old[costume.group_of(b)] if c[0] == KEEP else None)
        for b, c in enumerate(plan.choices)
    }
    new_feet = _lowest(table, new_bodies, range(costume.bones))
    lift = int(round(old_feet - new_feet)) if old_feet is not None and new_feet is not None else 0
    for bone, row in enumerate(table):
        if row[0] < 0 and plan.choices[bone][0] == SOURCE:
            row[2] += lift
    return [tuple(r) for r in table], lift


def _lowest(bones, bodies, which):
    """Largest y (down) any drawn vertex reaches at rest."""
    at = absolute(bones)
    best = None
    for bone in which:
        body = bodies[bone] if isinstance(bodies, dict) else (bodies[bone] if bone < len(bodies) else None)
        if not body:
            continue
        for kind, off, _s in smst_edit.packet_slots(body):
            for _ox, oy, _oz in (TRI_VERTS if kind == "tri" else QUAD_VERTS):
                y = struct.unpack_from("<h", body, off + 3 + oy)[0] + at[bone][1]
                best = y if best is None else max(best, y)
    return best


def pack_table(rows):
    return b"".join(struct.pack("<4h", *r) for r in rows)


# --- complete swap ----------------------------------------------------


@dataclass
class Prepared:
    files: dict  # Path -> new bytes
    originals: dict  # Path -> bytes it was prepared against
    report: str
    models: dict = field(default_factory=dict)  # slot -> composite SMST
    tables: dict = field(default_factory=dict)  # table address -> rows


# (band height, patches taller than this are cut), least cutting first
TALL_CUTS = ((68, 32), (32, 32), (24, 32), (24, 24))


def _tall_cut(source, area_vram, height, over):
    """(`source`, faces cut) with only the faces of art patches taller than
    `over` rows cut into `height`-row bands; the rest keeps its packets."""
    from dataclasses import replace
    from psx import vram_map

    if source.whole or source.vram is not None or source.chunk in vram_map.ALWAYS_RESIDENT:
        return source, 0
    model, packets, at = source.model, {}, 0
    for body in smst_edit.bodies_of(model):
        start = model.find(body, at)
        if start < 0:  # an aliased group, already listed
            continue
        for _kind, offset, size in smst_edit.packet_slots(body):
            packets[start + offset + 3] = body[offset : offset + size]
        at = start + len(body)
    tall = {
        packets[i]
        for page in range(32)
        for box, inds in texture_migrate.clusters(model, page)
        if texture_migrate.source_rect(page, box)[3] > over
        for i in inds
        if i in packets
    }
    if not tall:
        return source, 0
    art = np.frombuffer(bytes(area_vram(source.chunk)), "<u2").reshape(512, 1024).copy()
    art[~sampled(model)] = 0  # leaves pages to stage the bands in
    return banded(replace(source, vram=art.tobytes()), tall, height=height)


def prepare(exe_path, dat_path, idx_path, img_path, source, slots, plans, *args, dress=(), **options):
    """prepare_uncut(), and when a disc character's art has no room only for
    its shape, again with its tall patches cut into bands (TALL_CUTS)."""
    from psx import vram_map

    try:
        return prepare_uncut(
            exe_path, dat_path, idx_path, img_path, source, slots, plans, *args, dress=dress, **options
        )
    except NoRoom as error:
        failed = error
    chunk_vram = _vram_reader(Path(idx_path).read_bytes(), Path(img_path).read_bytes())
    shards = vram_map.chunk_shards(idx_path, img_path)
    areas = {}

    def area_vram(chunk):
        if chunk not in areas:
            areas[chunk] = bytes(vram_map.loaded_vram(shards, chunk_vram, chunk))
        return areas[chunk]

    sources = source if isinstance(source, dict) else {s: source for s in slots}
    for height, over in TALL_CUTS:
        try:
            made = {id(src): _tall_cut(src, area_vram, height, over) for src in sources.values()}
            if not any(n for _src, n in made.values()):
                continue
            done = prepare_uncut(
                exe_path,
                dat_path,
                idx_path,
                img_path,
                {slot: made[id(src)][0] for slot, src in sources.items()},
                slots,
                plans,
                *args,
                dress=[made[id(d)][0] if id(d) in made else d for d in dress],
                **options,
            )
        except SwapError:
            continue
        for src, n in made.values():
            if n:
                done.report += (
                    "\n" + src.name + _tr('; {0} face(s) cut into {1}-row bands').format(n, height) + "."
                )
        return done
    raise failed


def prepare_uncut(
    exe_path,
    dat_path,
    idx_path,
    img_path,
    source,
    slots,
    plans,
    progress=print,
    dress=(),
    dress_colours=None,
    retail_exe=None,
    costume_art=(),
):
    """Everything a swap writes, checked, without writing it.

    source         one Source for every slot, or {slot: Source}, a body per costume. A
                   `whole` one (Originals.costume) puts a costume back as it was
    slots          costume slot numbers. Every slot that shares a bone table with one of
                   them must be in it too
    plans          {slot: Plan}
    dress          bodies whose dress palette (dress_palette) goes into the pants slot,
                   so that pants recolour the dress as they do Tomba's
    dress_colours  {pants item: rgb}, colours chosen by hand
    retail_exe     needed to give back the pants slot a dress took, once nothing uses it
    costume_art    the retail costume models. Cells that nothing reads any more are free
                   for costume art again
    """
    from formats.archive import repacker
    from formats.textures import img_writer
    from psx import vram_map

    paths = [Path(p) for p in (exe_path, dat_path, idx_path, img_path)]
    originals = {p: p.read_bytes() for p in paths}
    exe, dat, idx, img = (originals[p] for p in paths)
    chosen = [c for c in COSTUMES if c.slot in set(slots)]
    sources = source if isinstance(source, dict) else {c.slot: source for c in chosen}
    if not chosen:
        raise SwapError(_tr("Select at least one costume."))
    for group in table_groups():
        picked = [c for c in group if c in chosen]
        if picked and len(picked) != len(group):
            raise SwapError(
                " / ".join(c.name for c in group)
                + _tr(" share one skeleton in MAIN.EXE and can only be swapped together.")
            )
    chunks = repacker.parse_idx_bytes(idx)
    trail = chunks[SYSTEM_CHUNK]['trail_ranges']
    lines = []

    def costume_model(c):
        start, end = trail[c.slot]
        return bytes(dat[start:end])

    def costume_bones(c):
        return [tuple(r) for r in skeleton_tree.read_table(exe, exe_at(c.table), c.bones)]

    # 1. bodies, split into pieces by where their art is: resident (kept as
    # it is), another area's chunk, or a file's own staged pictures. One
    # texture move per art source, shared by every body that reads it.
    progress(_tr("Composing the new bodies…"))
    shards = vram_map.chunk_shards(idx_path, img_path)
    chunk_vram = _vram_reader(idx, img)
    resident_before = vram_map.loaded_vram(shards, chunk_vram, SYSTEM_CHUNK)
    per_slot = {}
    groups = {}
    kept_parts = {}
    pieces_of = {}
    for c in chosen:
        src = sources[c.slot]
        if src.whole:
            if len(src.bones) != c.bones:
                raise SwapError(
                    _tr('{0} has {1} bones; {2} needs {3}.').format(src.name, len(src.bones), c.name, c.bones)
                )
            bodies = {g: _faces_only(b) for g, b in enumerate(smst_edit.bodies_of(src.model))}
            merged = []
        else:
            bodies, merged = source_bodies(src, plans[c.slot])
        per_slot[c.slot] = (src, bodies, merged)
        for body in bodies.values():
            k = (id(src), body)
            if k in pieces_of:
                continue
            pieces_of[k] = _pieces(src, body)
            for key, part in pieces_of[k]:
                if struct.unpack_from("<HH", part, 0) == (0, 0):
                    continue
                if key is None:
                    kept_parts.setdefault(part, src.name)
                    continue
                if key not in groups:
                    vram = (
                        bytes(src.vram)
                        if key[0] == "vram"
                        else bytes(vram_map.loaded_vram(shards, chunk_vram, key[1]))
                    )
                    groups[key] = dict(vram=vram, order=[], names=[], whole=True)
                g = groups[key]
                g["whole"] &= src.whole
                if src.name not in g["names"]:
                    g["names"].append(src.name)
                if part not in g["order"]:
                    g["order"].append(part)
    if not groups and not kept_parts:
        raise SwapError(_tr("Nothing of the new body is used."))
    # 2. where its art can go
    progress(_tr("Finding room in VRAM…"))
    replaced = vram_map.empty_map()
    kept = vram_map.empty_map()
    keepers = []  # (name, blob) that must still draw the same
    for c in COSTUMES:
        if c not in chosen:
            keepers.append((c.name, costume_model(c)))
            continue
        whole = sources[c.slot].whole
        for g, body in enumerate(smst_edit.bodies_of(costume_model(c))):
            if not any(struct.unpack_from("<HH", body, 0)):
                continue
            one = smst_edit.rebuild(None, [_faces_only(body)])
            if whole or c.dropped(plans[c.slot], g):
                sampled(one, replaced)
            else:
                keepers.append((_tr('{0} group {1}').format(c.name, g), one))
        if whole:  # where its art was is its to take back
            sampled(sources[c.slot].model, replaced)
    # retail costume art nothing reads any more is costume art still
    for model in costume_art:
        try:
            sampled(model, replaced)
        except Exception:
            pass
    # Any model on the disc can use resident art (the outro's Tuxedo Tomba uses Tomba's page 23), so
    # all other models are checked too.
    costume_files = {trail[c.slot][0] for c in COSTUMES}
    seen_files = set(costume_files)
    for n, c in enumerate(chunks):
        ptrs = c['sdat_pointers']
        spans = [
            (
                c['dat_start'] + off,
                c['dat_start'] + (ptrs[k + 1][1] if k + 1 < len(ptrs) else c['dat_end'] - c['dat_start']),
                _tr('AREA_{0:02X} file {1}').format(n, fid),
            )
            for k, (fid, off) in enumerate(ptrs)
        ]
        spans += [(s, e, _tr('trail 0x{0:X}').format(s)) for s, e in c['trail_ranges']]
        for start, end, name in spans:
            if start in seen_files:
                continue
            seen_files.add(start)
            data = bytes(dat[start:end])
            if _is_smst(data):
                try:
                    keepers.append((name, _trim(data)))
                except Exception:
                    pass
    for part, name in kept_parts.items():
        keepers.append((_tr('{0} (art it reuses)').format(name), smst_edit.rebuild(None, [part])))
    for _name, blob in keepers:
        try:
            sampled(blob, kept)
        except Exception:
            pass
    reclaim = replaced & ~kept
    reclaim &= ~vram_map.claims_of(shards, [a for a in shards if a not in vram_map.ALWAYS_RESIDENT])
    reclaim &= ~vram_map.display_map()
    for address in PANTS_CLUTS:
        x, y = psx_vram.clut_address_xy(address)
        reclaim[y, x : x + 16] = False
    free = vram_map.free_for(shards, list(shards))

    # art that can stay at its own coordinates (a costume put back, crops of
    # retail art): painted there, packet by packet, where those cells may be
    # taken; the rest moves
    from formats.blender.obj_exchange import _body

    in_place = vram_map.empty_map()
    resident_hw = np.frombuffer(bytes(resident_before), "<u2").reshape(512, 1024)
    painted_hw = resident_hw.copy()
    pants = vram_map.empty_map()  # uploaded by the game itself (and set below)
    for address in PANTS_CLUTS:
        x, y = psx_vram.clut_address_xy(address)
        pants[y, x : x + 16] = True
    for key, g in groups.items():
        back = set()
        if key[0] == "vram":
            src_hw = np.frombuffer(g["vram"], "<u2").reshape(512, 1024)
            for part in g["order"]:
                for _k, at, size in smst_edit.packet_slots(part):
                    pkt = part[at : at + size]
                    if pkt in back:
                        continue
                    cells = sampled(smst_edit.rebuild(None, [_body([pkt], bytes(16))]))
                    differ = cells & (src_hw != painted_hw) & ~pants
                    if (differ & ~reclaim).any() or (differ & in_place).any():
                        continue
                    back.add(pkt)
                    in_place |= cells & ~pants
                    painted_hw[differ] = src_hw[differ]
        g["back_set"] = back
        g["subs"] = [_split(part, back) for part in g["order"]]
        g["staged"] = smst_edit.rebuild(None, [m for _b, m in g["subs"]])
        g["back"] = smst_edit.rebuild(None, [b for b, _m in g["subs"]]) if back else None
        g["painted"] = sum(
            1
            for part in g["order"]
            for _k, at, size in smst_edit.packet_slots(part)
            if part[at : at + size] in back
        )
        g["moving"] = any(struct.unpack_from("<HH", m, 0) != (0, 0) for _b, m in g["subs"])
    changed = in_place & (painted_hw != resident_hw)
    painted_back = _runs(changed, painted_hw.astype("<u2").tobytes())
    reclaim &= ~in_place

    def place_all(space):
        keys = [k for k, g in groups.items() if g["moving"]]
        plans_ = texture_migrate.plan_many(
            [groups[k]["staged"] for k in keys], space, pages=vram_map.USABLE_PAGES
        )
        return dict(zip(keys, plans_))

    try:
        placed = place_all(reclaim)
        where = _tr("to the space of the replaced costumes' art")
    except texture_migrate.MigrationError:
        try:
            placed = place_all((reclaim | free) & ~kept & ~in_place)
        except texture_migrate.MigrationError as error:
            if any(sources[c.slot].whole for c in chosen):
                raise SwapError(
                    _tr(
                        "The original art does not fit ({0}), because other costumes that were "
                        "not changed use its space. Install or restore those costumes in the "
                        "same step, so that everything is placed together."
                    ).format(error)
                ) from error
            raise NoRoom(
                _tr(
                    "The new art does not fit in the VRAM that is free in every area: {0}. Reuse "
                    "more of the existing textures, or make the new ones smaller."
                ).format(error)
            ) from error
        where = _tr("to the space of the replaced costumes' art and to free VRAM")
    additions = list(painted_back)
    for key, g in groups.items():
        found = placed.get(key)
        g["moved"] = texture_migrate.retarget(g["staged"], found) if found else g["staged"]
        if found:
            additions += texture_migrate.shards_for(found, g["vram"])
        origin = _tr("its own pictures") if key[0] == "vram" else _tr('chunk 0x{0:X}').format(key[1])
        names = ', '.join(g['names'])
        if g["painted"]:
            lines.append(
                _tr("Art of {0}: {1} face(s) use the existing copy ").format(names, g['painted'])
                + (_tr("the retail disc has it") if g["whole"] else _tr("it was staged"))
                + _tr(' ({0} halfwords repainted).').format(int((changed & sampled(g['back'])).sum()))
            )
        if g["moving"] or not g["painted"]:
            lines.append(
                _tr('Art from {0} ({1}): ').format(origin, names)
                + (
                    _tr('{0} texture patch(es) and {1} palette(s) copied {2}.').format(
                        len(found.moves), len(found.cluts), where
                    )
                    if found
                    else _tr("nothing to copy.")
                )
            )
    reused = sum(len(smst_edit.packet_slots(part)) for part in kept_parts)
    if reused:
        lines.append(_tr('{0} face(s) reuse art already loaded.').format(reused))

    # the dress: one palette, wherever its art landed, onto pants slot 4
    dress_clut, dress_words = None, None
    dressed = [src for src in dress if any(src is x for x in sources.values())]
    if dressed:
        found = {}
        for src in dressed:
            original = dress_palette(src)
            if original is None:
                continue
            key = _art_key(src) if src.vram is not None or src.chunk not in vram_map.ALWAYS_RESIDENT else None
            plan_ = placed.get(key) if key is not None else None
            moved_to = plan_.cluts.get(original, original) if plan_ else original
            art = groups[key]["vram"] if key in groups else bytes(resident_before)
            found.setdefault(moved_to, (struct.unpack_from("<16H", art, original), src.name))
        if found:
            # only one palette can follow the pants: the first body's
            dress_clut = next(iter(found))
            dress_words = found[dress_clut][0]
            if len(found) > 1:
                lines.append(
                    _tr("Only the dress of {0} follows the pants; these keep their own colours: {1}.").format(
                        found[dress_clut][1],
                        ", ".join(name for clut, (_w, name) in found.items() if clut != dress_clut),
                    )
                )
            readers = keepers + [
                (c.name + " (original)", sources[c.slot].model) for c in chosen if sources[c.slot].whole
            ]
            for name, blob in readers:
                if _reads_pants(blob):
                    raise SwapError(_tr("{0} uses the pants palette that the dress would replace.").format(name))
            versions, own = dress_versions(exe, dress_words, dress_colours)
            additions.append((496, PANTS_ROWS[DRESS_SLOT], 16, 1, struct.pack("<16H", *versions[0])))
            picked = sorted(dress_colours or {})
            lines.append(
                _tr('Dress follows the pants (palette 0x{0:X} -> pants slot 0x{1:X})').format(
                    dress_clut, pants_slot()
                )
                + (_tr("; pants {0}: original colours").format(own) if own is not None else "")
                + (
                    _tr('; colours picked for pants {0}').format(', '.join(map(str, picked)))
                    if picked
                    else ""
                )
                + "."
            )
    undress = None
    if dress_clut is None and retail_exe is not None:
        # a dress no longer drawn: the pants slot it took goes back
        at = [exe_at(t[DRESS_SLOT]) for t in PANTS_TABLES]
        if any(exe[a : a + 32] != retail_exe[a : a + 32] for a in at):
            dressed = [name for name, blob in keepers if _reads_pants(blob)]
            back = [c.name for c in chosen if sources[c.slot].whole and _reads_pants(sources[c.slot].model)]
            if dressed and back:
                raise SwapError(
                    _tr(
                        "The original {0} uses the pants palette that is still used by a dress "
                        "({1}). Restore that costume too, or do not restore {2}."
                    ).format(back[0], dressed[0], back[0])
                )
            if not dressed:
                undress = at
                additions.append((496, PANTS_ROWS[DRESS_SLOT], 16, 1, retail_exe[at[0] : at[0] + 32]))
                lines.append(_tr("The pants palette a dress took is back as the retail game has it."))

    resident_after = texture_migrate.patch(resident_before, additions)
    for g in groups.values():
        checks = ([(g["staged"], g["moved"])] if g["moving"] else []) + (
            [(g["back"], g["back"])] if g["back"] is not None else []
        )
        for staged, moved in checks:
            _n, bad = texture_migrate.verify(staged, moved, g["vram"], bytes(resident_after))
            if bad:
                raise SwapError(
                    _tr('{0} texel reads of {1} would change - not safe.').format(
                        len(bad), ', '.join(g['names'])
                    )
                )
    for name, blob in keepers:
        try:
            _n, bad = texture_migrate.verify(blob, blob, resident_before, bytes(resident_after))
        except Exception:
            continue
        if bad:
            raise SwapError(_tr("{0} would lose {1} texels that it still uses.").format(name, len(bad)))
    moved_of = {}
    for key, g in groups.items():
        for part, moved in zip(g["order"], smst_edit.bodies_of(g["moved"])):
            moved_of[(key, part)] = _in_order(part, g["back_set"], moved)
    # every body back together in its own face order, moved packets swapped in
    from formats.blender.obj_exchange import _body

    renamed = {}
    for k, pieces in pieces_of.items():
        body, swap = k[1], {}
        for key, part in pieces:
            if key is None or struct.unpack_from("<HH", part, 0) == (0, 0):
                continue
            piece = moved_of[(key, part)]
            for (_ka, aa, sa), (_kb, ab, sb) in zip(
                smst_edit.packet_slots(part), smst_edit.packet_slots(piece)
            ):
                swap[part[aa : aa + sa]] = piece[ab : ab + sb]
        renamed[k] = _body(
            [
                swap.get(body[at : at + size], body[at : at + size])
                for _kind, at, size in smst_edit.packet_slots(body)
            ],
            body[: smst_edit.GROUP_HEADER],
        )

    # 3. models and skeletons
    progress(_tr("Building the costumes…"))
    new_dat = bytearray(dat)
    edit_chunks = repacker.parse_idx_bytes(idx)
    models, tables = {}, {}
    for c in sorted(chosen, key=lambda c: -trail[c.slot][0]):
        src, bodies, merged = per_slot[c.slot]
        same = all(renamed[(id(src), body)] == body for body in bodies.values())
        bodies = {b: renamed[(id(src), body)] for b, body in bodies.items()}
        if dress_clut is not None and any(src is d for d in dress):
            bodies = {b: _restone(body, {dress_clut: pants_slot()}) for b, body in bodies.items()}
        if src.whole:
            model = src.model if same else _aliased([bodies[g] for g in sorted(bodies)])
        else:
            model = compose(c, costume_model(c), plans[c.slot], bodies)
        if len(model) > max_model(idx):
            raise SwapError(
                _tr("{0}: {1} bytes, more than the {2} that the game loads.").format(
                    c.name, len(model), max_model(idx)
                )
            )
        if src.whole:
            rows, lift = [tuple(r) for r in src.bones], 0
        else:
            rows, lift = bone_table(c, costume_bones(c), costume_model(c), src, plans[c.slot], bodies)
        if c.table in tables and tables[c.table] != rows:
            raise SwapError(
                _tr(
                    "{0} has a different skeleton from the costume it shares one with. Use the "
                    "same bone map for both."
                ).format(c.name)
            )
        tables[c.table] = rows
        models[c.slot] = model
        new_dat = repacker._apply_trail_replacement(new_dat, edit_chunks, trail[c.slot][0], model)
        extra = _tr(', {0} extra part(s) merged').format(len(merged)) if merged else ""
        lines.append(
            _tr('{0} <- {1}: {2} bytes, feet lifted {3:+d}{4}.').format(
                c.name, src.name, len(model), lift, extra
            )
        )
    new_idx = repacker._idx_bytes_from_chunks(edit_chunks, idx)
    new_exe = bytearray(exe)
    for address, rows in tables.items():
        at = exe_at(address)
        new_exe[at : at + len(rows) * 8] = pack_table(rows)
    if dress_clut is not None:
        for k, table in enumerate(PANTS_TABLES):
            at = exe_at(table[DRESS_SLOT])
            new_exe[at : at + 32] = struct.pack("<16H", *versions[k])
    for at in undress or ():
        new_exe[at : at + 32] = retail_exe[at : at + 32]

    # 4. chunk 1's art
    new_img = img
    if additions:
        start, end = struct.unpack_from("<II", new_idx, SYSTEM_CHUNK * 0x800)
        painted = img_writer.paint(img[start:end], img_writer.merged(additions))
        with TemporaryDirectory(prefix="tomba-swap-img-") as folder:
            folder = Path(folder)
            a, b, c, e = (folder / n for n in ("in.IDX", "in.IMG", "out.IDX", "out.IMG"))
            a.write_bytes(new_idx)
            b.write_bytes(img)
            img_writer.rebuild(a, b, {SYSTEM_CHUNK: painted}, c, e)
            new_idx, new_img = c.read_bytes(), e.read_bytes()
        errors = img_writer.check(new_idx, new_img)
        if errors:
            raise SwapError("\n".join(errors))
    files = dict(zip(paths, (bytes(new_exe), bytes(new_dat), new_idx, new_img)))
    return Prepared(files, originals, "\n".join(lines), models, tables)


def commit(prepared):
    """Install a prepared swap. Rejects stale files and rolls back on failure."""
    if any(p.read_bytes() != data for p, data in prepared.originals.items()):
        raise SwapError(_tr("The project changed while the swap was prepared. Prepare it again."))
    staged, written = [], []
    try:
        for path, data in prepared.files.items():
            if data == prepared.originals[path]:
                continue
            temporary = path.with_name(path.name + ".swap-writing")
            temporary.write_bytes(data)
            staged.append((path, temporary))
        for path, temporary in staged:
            os.replace(temporary, path)
            written.append(path)
    except Exception:
        for path in reversed(written):
            path.write_bytes(prepared.originals[path])
        raise
    finally:
        for _path, temporary in staged:
            if temporary.exists():
                temporary.unlink()


# --- preview ----------------------------------------------------------


def draft(source, costume, costume_model, costume_bones, plan):
    """(SMST, bone rows) of the result with the art not yet moved, for a preview."""
    if source.whole:
        return source.model, [tuple(r) for r in source.bones]
    bodies, _merged = source_bodies(source, plan)
    model = compose(costume, costume_model, plan, bodies)
    rows, _lift = bone_table(costume, costume_bones, costume_model, source, plan, bodies)
    return model, rows


def preview_vram(source, resident_vram):
    """What a body that mixes reused and new art draws against: the
    resident VRAM, with the new art's staged cells laid over it."""
    if source.vram is None or not source.keep:
        return source.vram
    staged = smst_edit.rebuild(
        None, [_split(_faces_only(b), source.keep)[1] for b in smst_edit.bodies_of(source.model)]
    )
    cells = sampled(staged)
    out = np.frombuffer(bytes(resident_vram), "<u2").reshape(512, 1024).copy()
    new = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024)
    out[cells] = new[cells]
    return out.astype("<u2").tobytes()


def tomba_animations(exe, dat, idx):
    """(anmp, bank): Tomba's TANP (chunk 1 file 4) and the verified US clips."""
    from formats.animation import anmp_parser, sequences
    from formats.archive import repacker

    chunks = repacker.parse_idx_bytes(idx)
    blob = _chunk_file(dat, chunks, SYSTEM_CHUNK, 4)
    anmp = anmp_parser.parse_anmp(blob)
    bank = sequences.tomba_bank([("MAIN.EXE", exe)], anmp, 4)
    if bank is None:
        raise SwapError(_tr("Tomba's animations need the verified US MAIN.EXE and TANP."))
    return anmp, bank


def posed(model, costume, rows, anmp, clip, max_ticks=240):
    """A clip played on a costume model, in the format of event_preview.tomba_frames, with the
    groups in bone order.
    """
    from formats.animation import anmp_parser, game_rest, sequences
    from formats.animation.anmp_skeleton import pose_transforms
    from formats.models.smst_parser import parse_smst

    bodies = smst_edit.bodies_of(model)
    order = [costume.group_of(b) for b in range(costume.bones)] + sorted(SPARES)
    index = {g: n for n, g in enumerate(order)}
    view = smst_edit.rebuild(None, [bodies[g] for g in order])
    spares = {index[g]: b for g, b in SPARES.items()}
    parsed = parse_smst(view)
    vertices, pivots = game_rest.rest_pose(parsed, rows, spares)
    parsed = dict(parsed, vertices=vertices.tolist())
    hierarchy = game_rest.hierarchy(rows)
    poses = {f.index: f for f in anmp.frames}
    scales = sequences.scale_states(clip, poses)
    frames = []
    for tick in range(max(1, min(clip.duration, max_ticks))):
        row, nxt, amount = clip.sample(tick)
        rotations, translation, _ = anmp_parser.blend(
            poses[clip.steps[row].pose], poses[clip.steps[nxt].pose] if nxt is not None else None, amount
        )
        frames.append(pose_transforms(rotations, translation, hierarchy, pivots, scales=scales[row]))
    drawn = {index[clip.parts.get(b, costume.group_of(b))] for b in range(costume.bones)}
    hidden = set(range(len(order))) - drawn
    loop = (
        clip.starts[clip.loop_start] if clip.loop_start is not None and clip.duration <= max_ticks else None
    )
    return dict(
        model=parsed,
        pivots=pivots,
        frames=frames,
        hidden=hidden,
        spares={g: b for g, b in spares.items() if g in drawn},
        loop=loop,
    )
