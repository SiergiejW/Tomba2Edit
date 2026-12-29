"""Putting another body on NPCs, such as Tomba in place of Tabby."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import struct

import numpy as np

from formats.animation import skeleton_tree
from formats.models import smst_edit
from game.builds import game_build
from game.characters.band_cuts import in_bands
from game.characters.body_parts import (
    _chunk_file,
    _faces_only,
    _is_smst,
    _joined,
    _runs,
    _shifted,
    _split,
    _trim,
    _vram_reader,
    absolute,
    sampled,
)
from game.characters.character_swap import (
    Prepared,
    bone_table,
    compose,
    default_plan,
    pack_table,
    preview_vram,
    source_bodies,
)
from game.characters.costumes import (
    COSTUMES,
    Costume,
    NoRoom,
    PANTS_CLUTS,
    SOURCE,
    SPARES,
    SYSTEM_CHUNK,
    SwapError,
)
from game.levels import texture_migrate
from gui.i18n import N_, tr as _tr
from psx import vram as psx_vram
from game.characters.body_parts import _restone

# --- other characters: a body where an NPC was ------------------------


@dataclass(frozen=True)
class NpcTarget:
    """A character model on the disc and the bone table that builds it."""

    name: str
    chunk: int
    file_id: int
    overlay: str  # file holding the bone table
    us_table: int  # its offset in US retail's
    bones: int = 15
    spare_map: tuple = ()
    stone_of: int = None  # file id of the same character unpetrified
    head_group: int = None  # the body's group to wear as head (a spare)

    @property
    def costume(self):
        return Costume(-1, self.name, 0, self.bones, self.spare_map)

    @property
    def table_at(self):
        """The table's offset in the open build's file."""
        return _overlay_at(self.overlay.split('.')[0], self.us_table)


def _overlay_at(image, us_offset):
    at = game_build.overlay_offset(image, game_build.US_OVERLAY_BASE + us_offset)
    if at is None:
        raise SwapError(_tr('This version of the game has no such character in {0}.').format(image))
    return at


# Every place Tabby appears in US retail. SOP.BIN's table is the intro's; A0L's 0x80117338 and A0F's
# 0x8011F230 are named by those areas' f_InitializeMultiPartActorModel calls for her files.
TABBY_TARGETS = (
    # she falls into the vortex mouth wide open: Tomba's group 17 head
    NpcTarget(N_("Intro Tabby"), 0x03, 19, "SOP.BIN", 0x3A14, head_group=17),
    NpcTarget(N_("Tabby (last pig boss)"), 0x13, 20, "A0F.BIN", 0x16294),
    NpcTarget(N_("Petrified Tabby"), 0x13, 21, "A0F.BIN", 0x16294, stone_of=20),
    NpcTarget(N_("Outro Tabby"), 0x19, 22, "A0L.BIN", 0xE39C, spare_map=((15, 1), (16, 0))),
)

# The outro's Tomba in a tuxedo: A0L picks file 38 (black) or 39 (red), both
# built on the table at 0x801178E0 (code at 0x801093D0 / 0x801094FC).
# Groups 17-20 are his spare heads and open hands, as on a costume.
TUXEDO_TARGETS = (
    NpcTarget(
        N_("Tuxedo Tomba (black)"), 0x19, 38, "A0L.BIN", 0xE944, bones=17, spare_map=tuple(SPARES.items())
    ),
    NpcTarget(
        N_("Tuxedo Tomba (red)"), 0x19, 39, "A0L.BIN", 0xE944, bones=17, spare_map=tuple(SPARES.items())
    ),
)


def _on_shared_rig(target, source, plan, bodies, rows, target_model, shared):
    """`bodies` {source bone: body} moved so that the body keeps its modelled pose on the bone
    records `shared`, which another character also uses. Returns (bodies, the largest distance of
    a joint from its modelled position).
    """
    own, _lift = bone_table(target.costume, rows, target_model, source, plan, bodies)
    here, there = absolute(own), absolute(shared)
    out, far = dict(bodies), 0.0
    for bone, choice in enumerate(plan.choices):
        if choice[0] != SOURCE:
            continue
        delta = tuple(int(a - b) for a, b in zip(here[bone], there[bone]))
        far = max(far, float(np.linalg.norm(delta)))
        if any(delta):
            out[choice[1]] = _shifted(bodies[choice[1]], delta)
    return out, far


def flattened(source, resident_vram):
    """`source` with all its texels in its own VRAM. Reused resident art is placed under its staged
    pictures, so that it can be copied to any area.
    """
    from dataclasses import replace

    if source.vram is None:
        return source
    return replace(
        source,
        vram=bytes(preview_vram(source, resident_vram)) if source.keep else source.vram,
        keep=frozenset(),
        native=(),
    )


KNOWN_TARGETS = TABBY_TARGETS + TUXEDO_TARGETS

# Retail A0L builds both tuxedos on one bone table, so two bodies of different
# height (platform boots) cannot both stand on the ground. Its two builders
# hold the file number (38/39) in a register, and three instruction slots can
# be spared: the table becomes TABLES + (file - 38) * 256, in the room of a
# function at 0x80112660 that nothing on the disc calls or points at.
#   lbu v0,9(actor) / nop -> lui s1,hi / beq v0,zero / addu s2,zero,zero
#   lui v0 -> sll v0,file,8 / addiu s1,v0 -> addu s1,s1,v0 / the loads take lo
_TUX_SHARED, _TUX_TABLES, _TUX_STRIDE, _TUX_ROOM = 0x801178E0, 0x80112660, 256, 884
_TUX_BUILDERS = (
    (0x801093C4, 0x801093D0, 20, (0x801093F0, 0x80109400, 0x80109410)),
    (0x801094F0, 0x801094FC, 19, (0x8010951C, 0x8010952C, 0x8010953C)),
)


def _tuxedo_code():
    """{offset in A0L.BIN: (retail word, word with a table per tuxedo)}."""

    def at_(address):
        return _overlay_at("A0L", address - game_build.US_OVERLAY_BASE)

    hi, lo = game_build.halves(game_build.here(_TUX_TABLES, "A0L") - 38 * _TUX_STRIDE)
    shared_hi, shared_lo = game_build.halves(game_build.here(_TUX_SHARED, "A0L"))
    out = {}
    for spare, load, register, reads in _TUX_BUILDERS:
        out[at_(spare)] = (0, 0x3C110000 | hi)
        out[at_(load)] = (0x3C020000 | shared_hi, register << 16 | 2 << 11 | 8 << 6)
        out[at_(load + 4)] = (0x24510000 | shared_lo & 0xFFFF, 17 << 21 | 2 << 16 | 17 << 11 | 0x21)
        for n, at in enumerate(map(at_, reads)):
            out[at] = (0x96220000 | 2 + n * 2, 0x96220000 | (lo + 2 + n * 2) & 0xFFFF)
    return out


def _tuxedo_state(a0l):
    """'retail', 'split' or None (unknown code)."""
    words = {at: struct.unpack_from("<I", a0l, at)[0] for at in _tuxedo_code()}
    for n, state in enumerate(("retail", "split")):
        if all(words[at] == pair[n] for at, pair in _tuxedo_code().items()):
            return state
    return None


def _tuxedo_room():
    return _overlay_at("A0L", _TUX_TABLES - game_build.US_OVERLAY_BASE)


def table_at(target, overlay):
    """Offset of a target's bone records in the current overlay."""
    if target in TUXEDO_TARGETS and _tuxedo_state(overlay) == "split":
        return _tuxedo_room() + (target.file_id - 38) * _TUX_STRIDE
    return target.table_at


def split_tuxedo_tables(a0l):
    """Give each tuxedo its own bone table, both starting as the shared one."""
    state = _tuxedo_state(a0l)
    if state == "split":
        return
    if state is None:
        raise SwapError(
            _tr(
                "The outro's tuxedo code differs from the retail version, so its two outfits "
                "cannot have separate skeletons."
            )
        )
    for at, (_old, new) in _tuxedo_code().items():
        struct.pack_into("<I", a0l, at, new)
    target = TUXEDO_TARGETS[0]
    rows = bytes(a0l[target.table_at : target.table_at + target.bones * 8])
    for t in TUXEDO_TARGETS:
        at = table_at(t, a0l)
        a0l[at : at + len(rows)] = rows


def join_tuxedo_tables(a0l, retail):
    """The outro's code, table and spare function back as the retail disc has them."""
    for at in _tuxedo_code():
        a0l[at : at + 4] = retail[at : at + 4]
    room = _tuxedo_room()
    a0l[room : room + _TUX_ROOM] = retail[room : room + _TUX_ROOM]


def recoloured(source, change, bones=None, name=None):
    """A copy whose palettes go through `change` (rgb 0-255 -> rgb, None for as is), on the parts in
    `bones` (all when None). Each changed palette is written once, to an unused part of the
    body's VRAM. The source must include its art (flattened).
    """
    from dataclasses import replace

    if source.vram is None:
        raise SwapError(_tr("Recolouring needs a body with its own textures."))
    vram = bytearray(source.vram)
    used = sampled(source.model)
    new_of, spots = {}, []
    hw = np.frombuffer(bytes(source.vram), "<u2").reshape(512, 1024)
    for y in range(511, 255, -1):
        for x in range(0, 1024, 16):
            if not used[y, x : x + 16].any() and not hw[y, x : x + 16].any():
                spots.append((x, y))
    out = []
    for g, body in enumerate(smst_edit.bodies_of(source.model)):
        body = bytearray(_faces_only(body))
        if bones is None or g in bones:
            for _kind, at, _size in smst_edit.packet_slots(bytes(body)):
                ind = at + 3
                word = struct.unpack_from("<H", body, ind + texture_migrate.CLUT_WORD)[0]
                clut = texture_migrate._clut_address(word)
                if clut not in new_of:
                    words = struct.unpack_from("<16H", source.vram, clut)
                    changed = []
                    for w in words:
                        rgb = (
                            change(
                                ((w & 31) * 255 // 31, (w >> 5 & 31) * 255 // 31, (w >> 10 & 31) * 255 // 31)
                            )
                            if w
                            else None
                        )
                        if rgb is None:
                            changed.append(w)
                            continue
                        r, g_, b = (min(31, max(0, int(round(c * 31 / 255)))) for c in rgb)
                        changed.append(((r | g_ << 5 | b << 10) or 0x8000) | (w & 0x8000))
                    if changed == list(words):
                        new_of[clut] = clut
                    else:
                        if not spots:
                            raise SwapError(_tr("There is no space for another palette."))
                        x, y = spots.pop(0)
                        address = y * psx_vram.VRAM_STRIDE + x * 2
                        struct.pack_into("<16H", vram, address, *changed)
                        new_of[clut] = address
                if new_of[clut] != clut:
                    struct.pack_into(
                        "<H",
                        body,
                        ind + texture_migrate.CLUT_WORD,
                        texture_migrate._clut_word(new_of[clut], word),
                    )
        out.append(bytes(body))
    return replace(
        source,
        name=name or source.name + " (recoloured)",
        model=smst_edit.rebuild(None, out),
        vram=bytes(vram),
        keep=frozenset(),
        native=(),
    )


def head_swap(source, group):
    """`source` wearing its group `group` (a spare head) as its head."""
    from dataclasses import replace

    bodies = smst_edit.bodies_of(source.model)
    if not 0 <= group < len(bodies):
        raise SwapError(_tr('{0} has no group {1}').format(source.name, group))
    bodies = list(bodies)
    bodies[1] = bodies[group]
    return replace(source, model=smst_edit.rebuild(None, [_faces_only(b) for b in bodies]))


def _chunk_index(chunks, chunk, file_id):
    for n, (fid, _off) in enumerate(chunks[chunk]["sdat_pointers"]):
        if fid == file_id:
            return n
    raise SwapError(_tr('chunk 0x{0:X} has no file {1}').format(chunk, file_id))


def _stone_curve(normal, stone, vram):
    """How a colour turns to stone, learned from a character's own two
    models (same faces, different texture): matching texels of the pair,
    binned by brightness -> the median stone colour per bin."""
    from formats.animation import uv_anim
    from formats.blender.gltf_export import palette

    pairs = []
    pages = {}
    for (a, ua), (b, ub) in zip(texture_migrate._packets(normal), texture_migrate._packets(stone)):
        pa, pb = normal[a + 11] & 31, stone[b + 11] & 31
        ca = texture_migrate._clut_address(struct.unpack_from("<H", normal, a + 7)[0])
        cb = texture_migrate._clut_address(struct.unpack_from("<H", stone, b + 7)[0])
        for page in (pa, pb):
            if page not in pages:
                pages[page] = uv_anim.page_texels(vram, page)
        ra, rb = palette(vram, ca), palette(vram, cb)
        cn = [(normal[a + ou], normal[a + ov]) for ou, ov in ua]
        cs_ = [(stone[b + ou], stone[b + ov]) for ou, ov in ub]
        for w in (
            (1, 0, 0),
            (0, 1, 0),
            (0, 0, 1),
            (1 / 3, 1 / 3, 1 / 3),
            (0.5, 0.25, 0.25),
            (0.25, 0.5, 0.25),
            (0.25, 0.25, 0.5),
        ):
            un = [sum(wi * c[i] for wi, c in zip(w, cn[:3])) for i in (0, 1)]
            us = [sum(wi * c[i] for wi, c in zip(w, cs_[:3])) for i in (0, 1)]
            ia = pages[pa][int(un[1]) % 256, int(un[0]) % 256]
            ib = pages[pb][int(us[1]) % 256, int(us[0]) % 256]
            if ra[ia][3] and rb[ib][3]:
                pairs.append((ra[ia][:3], rb[ib][:3]))
    if not pairs:
        raise SwapError(_tr("There are no texels for calculating the stone colours."))
    src = np.array([p[0] for p in pairs], float)
    dst = np.array([p[1] for p in pairs], float)
    lum = src @ np.array([0.299, 0.587, 0.114])
    bins = np.linspace(0, 255, 17)
    table = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        inside = (lum >= lo) & (lum <= hi)
        table.append(np.median(dst[inside], axis=0) if inside.any() else None)
    known = [i for i, t in enumerate(table) if t is not None]
    centres = (bins[:-1] + bins[1:]) / 2
    stone_of = np.array(
        [np.interp(centres, centres[known], [table[i][c] for i in known]) for c in range(3)]
    ).T

    def curve(rgb):
        l = float(np.dot(rgb, [0.299, 0.587, 0.114]))
        return tuple(float(np.interp(l, centres, stone_of[:, c])) for c in range(3))

    return curve


def _stone_palette(vram, address, curve):
    words = bytearray(vram[address : address + 32])
    out = bytearray(32)
    for i in range(16):
        w = struct.unpack_from("<H", words, i * 2)[0]
        if w == 0:
            continue
        r, g, b = (w & 31) * 8, (w >> 5 & 31) * 8, (w >> 10 & 31) * 8
        sr, sg, sb = (min(31, max(0, int(round(v / 8)))) for v in curve((r, g, b)))
        struct.pack_into("<H", out, i * 2, (sr | sg << 5 | sb << 10 | (w & 0x8000)) or 0x8000)
    return bytes(out)


def prepare_npcs(
    exe_path,
    dat_path,
    idx_path,
    img_path,
    overlays,
    source,
    targets=TABBY_TARGETS,
    progress=print,
    originals=None,
):
    """Put a body (normally Tomba) on every target model.

    Each target gets a composite SMST in its area's SDAT, its bone table in the overlay set to the
    body's lengths, and the body's textures in the area's IMG chunk, first of all over those of the
    replaced characters. A petrified target gets stone palettes learned from the character's own
    normal and petrified pair, the retail one if `originals` is given.

    `source` is one Source for every target in `targets`, or {NpcTarget: Source}. All targets of an
    area are placed together, so the space of every replaced model is free at once. `overlays` is
    {file name: path}. Nothing is written; see commit().
    """
    from formats.archive import repacker
    from formats.textures import img_writer
    from formats.blender.obj_exchange import _body
    from psx import vram_map

    bodies_for = dict(source) if isinstance(source, dict) else {t: source for t in targets}
    cut = {id(src): in_bands(src) for src in bodies_for.values()}
    bodies_for = {t: cut[id(src)] for t, src in bodies_for.items()}
    targets = list(bodies_for)
    paths = [Path(x) for x in (dat_path, idx_path, img_path)] + [Path(overlays[t.overlay]) for t in targets]
    paths = list(dict.fromkeys(paths))
    read = {x: x.read_bytes() for x in paths}
    dat, idx, img = (read[Path(x)] for x in (dat_path, idx_path, img_path))
    chunks = repacker.parse_idx_bytes(idx)
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    reader = _vram_reader(idx, img)
    art_of = {}
    resident_now = None
    for src in bodies_for.values():
        if id(src) in art_of:
            continue
        if src.vram is None:
            art_of[id(src)] = bytes(vram_map.loaded_vram(shards, reader, src.chunk))
        elif src.keep:
            # faces reusing resident art read it here too: lay it under the staging
            if resident_now is None:
                resident_now = bytes(vram_map.loaded_vram(shards, reader, SYSTEM_CHUNK))
            art_of[id(src)] = bytes(preview_vram(src, resident_now))
        else:
            art_of[id(src)] = bytes(src.vram)
    lines = []
    new_dat = bytearray(dat)
    edit_chunks = repacker.parse_idx_bytes(idx)
    files = {}
    chunk_paint = {}
    overlay_bytes = {t.overlay: bytearray(read[Path(overlays[t.overlay])]) for t in targets}
    before_tables = {name: bytes(data) for name, data in overlay_bytes.items()}

    def model_of(chunk, fid):
        return _trim(_chunk_file(dat, chunks, chunk, fid))

    for chunk in sorted({t.chunk for t in targets}):
        group = [t for t in targets if t.chunk == chunk]
        sources = list({id(bodies_for[t]): bodies_for[t] for t in group}.values())
        progress(_tr('Placing {0} in chunk 0x{1:X}…').format(', '.join(s.name for s in sources), chunk))
        area_before = bytes(vram_map.loaded_vram(shards, reader, chunk))
        area_hw = np.frombuffer(area_before, "<u2").reshape(512, 1024)
        # the body per target (a target may wear a spare head); each source's art packed once
        plans = {t: default_plan(bodies_for[t], t.costume) for t in group}
        per_target = {}
        for t in group:
            src = bodies_for[t]
            body = head_swap(src, t.head_group) if t.head_group is not None else src
            per_target[t] = source_bodies(body, plans[t])[0]
        # bone records per character. Characters that share a table have one set of lengths: the
        # first body's, or the existing table if one of them is not changed
        shared_rows, off = {}, {}
        if any(t in TUXEDO_TARGETS for t in group):
            split_tuxedo_tables(overlay_bytes[TUXEDO_TARGETS[0].overlay])
        for t in group:
            now = overlay_bytes[t.overlay]
            key = (t.overlay, table_at(t, now))
            rows = [
                tuple(r)
                for r in skeleton_tree.read_table(
                    before_tables[t.overlay], table_at(t, before_tables[t.overlay]), t.bones
                )
            ]
            family = [x for x in KNOWN_TARGETS if (x.overlay, table_at(x, now)) == key]
            model = model_of(chunk, t.file_id)
            if key not in shared_rows:
                shared_rows[key] = (
                    rows
                    if any(x not in targets for x in family)
                    else bone_table(t.costume, rows, model, bodies_for[t], plans[t], per_target[t])[0]
                )
            per_target[t], off[t] = _on_shared_rig(
                t, bodies_for[t], plans[t], per_target[t], rows, model, shared_rows[key]
            )
        work = []  # per body: dict(src, name, vram, order, live, halves, packed, reused)
        for src in sources:
            order = list(
                dict.fromkeys(b for t in group if bodies_for[t] is src for b in per_target[t].values())
            )
            # a face whose texels and palette are unchanged in this area's VRAM keeps using them, so
            # they are not copied
            src_hw = np.frombuffer(art_of[id(src)], "<u2").reshape(512, 1024)
            live = set()
            for body in order:
                for _k, at, size in smst_edit.packet_slots(body):
                    pkt = body[at : at + size]
                    cells = sampled(smst_edit.rebuild(None, [_body([pkt], bytes(16))]))
                    if (src_hw[cells] == area_hw[cells]).all():
                        live.add(pkt)
            halves = {body: _split(body, live) for body in order}
            work.append(
                dict(
                    src=src,
                    name=src.name,
                    vram=art_of[id(src)],
                    order=order,
                    live=live,
                    halves=halves,
                    packed=smst_edit.rebuild(None, [halves[b][1] for b in order]),
                    reused=smst_edit.rebuild(None, [halves[b][0] for b in order]),
                )
            )
        # where it may go: the replaced models' own art, then what this area leaves free
        replaced = vram_map.empty_map()
        for t in group:
            sampled(model_of(chunk, t.file_id), replaced)
        if originals is not None:
            # art of characters replaced earlier: still loaded, no longer drawn
            for t in KNOWN_TARGETS:
                if t.chunk == chunk:
                    sampled(originals.model(chunk, t.file_id), replaced)
            # and whatever earlier installs painted, margins included
            replaced |= area_hw != np.frombuffer(originals.area_vram(chunk), "<u2").reshape(512, 1024)
        kept = vram_map.empty_map()
        stays = vram_map.empty_map()  # art nothing animates: characters and costumes
        keepers = []
        c = chunks[chunk]
        ptrs = c["sdat_pointers"]
        for k, (fid, start) in enumerate(ptrs):
            if any(t.file_id == fid for t in group):
                continue
            stop = ptrs[k + 1][1] if k + 1 < len(ptrs) else c["dat_end"] - c["dat_start"]
            data = bytes(dat[c["dat_start"] + start : c["dat_start"] + stop])
            if _is_smst(data):
                try:
                    keepers.append((_tr('chunk 0x{0:X} file {1}').format(chunk, fid), _trim(data)))
                    if any((t.chunk, t.file_id) == (chunk, fid) for t in KNOWN_TARGETS):
                        sampled(keepers[-1][1], stays)
                except Exception:
                    pass
        trail = chunks[SYSTEM_CHUNK]["trail_ranges"]
        for s_, e_ in trail[: len(COSTUMES)]:
            keepers.append(("costume", bytes(dat[s_:e_])))
            sampled(keepers[-1][1], stays)
        for address in PANTS_CLUTS:  # the game uploads these itself
            x, y = psx_vram.clut_address_xy(address)
            stays[y, x : x + 16] = False
        for w in work:
            if w["live"]:
                keepers.append((_tr('{0} (art still in place)').format(w['name']), w["reused"]))
        for _n, blob in keepers:
            try:
                sampled(blob, kept)
            except Exception:
                pass
        # only what loads beside this area can clash: the resident chunks
        claims_other = vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT)
        # over the replaced art first: it is inside the chunk's own shards, so
        # painting it costs nothing; free space means new shards, and the IMG
        # chunk is read only up to img_writer.MAX_CHUNK
        own = replaced & vram_map.claims_of(shards, [chunk]) & ~claims_other & ~kept & ~vram_map.display_map()
        space = (own | vram_map.free_for(shards, [chunk], into=chunk)) & ~kept & ~vram_map.display_map()
        # every body's patches in one biggest-first queue, split where a patch
        # is too tall or wide for the holes left; identical art stored once
        blobs = [w["packed"] for w in work]
        same = dict(
            pages=vram_map.USABLE_PAGES,
            vrams=[w["vram"] for w in work],
            area=area_before,
            stays=stays,
            replaced=own,
        )
        try:
            found_all = texture_migrate.plan_many(blobs, own, **same)
        except texture_migrate.MigrationError:
            try:
                # whatever fits in the replaced art still goes there: free space
                # means new shards, and the chunk is read only up to MAX_CHUNK
                found_all = texture_migrate.plan_many(blobs, space, prefer=own, **same)
            except texture_migrate.MigrationError as error:
                raise NoRoom(
                    _tr(
                        '{0}: the art does not fit in chunk 0x{1:X} ({2} halfwords of the replaced art, {3} in all): {4}'
                    ).format(
                        ', '.join(w['name'] for w in work), chunk, int(own.sum()), int(space.sum()), error
                    )
                ) from error
        additions, taken = [], vram_map.empty_map()
        for w, found in zip(work, found_all):
            w["found"] = found
            w["moved"] = texture_migrate.retarget(w["packed"], found)
            additions += texture_migrate.shards_for(found, w["vram"])
            for m in found.moves:
                x, y, wd, h = m.dest_rect
                taken[y : y + h, x : x + wd] = True
            for new in found.cluts.values():
                x, y = psx_vram.clut_address_xy(new)
                taken[y, x : x + 16] = True
            w["renamed"] = {
                body: _joined(w["halves"][body][0], smst_edit.bodies_of(w["moved"])[n])
                for n, body in enumerate(w["order"])
            }
        # stone palettes for a petrified target, beside the rest
        stone_cluts = {}
        for t in group:
            if t.stone_of is None:
                continue
            if originals is not None:
                curve = _stone_curve(
                    originals.model(chunk, t.stone_of),
                    originals.model(chunk, t.file_id),
                    originals.area_vram(chunk),
                )
            else:
                curve = _stone_curve(model_of(chunk, t.stone_of), model_of(chunk, t.file_id), area_before)
            after = texture_migrate.patch(area_before, additions)
            w = next(w for w in work if w["src"] is bodies_for[t])
            used = sorted(
                {
                    texture_migrate._clut_address(struct.unpack_from("<H", blob, i + 7)[0])
                    for blob in (w["moved"], w["reused"])
                    for i, _u in texture_migrate._packets(blob)
                }
                - set(stone_cluts)
            )
            free16 = vram_map.free_rects(
                own & ~taken, 16, 1, pages=vram_map.USABLE_PAGES, limit=len(used), align=16
            )
            if len(free16) < len(used):
                free16 += vram_map.free_rects(
                    space & ~taken & ~own,
                    16,
                    1,
                    pages=vram_map.USABLE_PAGES,
                    limit=len(used) - len(free16),
                    align=16,
                )
            if len(free16) < len(used):
                raise SwapError(
                    _tr("There is no space for {0} stone palettes in chunk 0x{1:X}.").format(len(used), chunk)
                )
            for address, (x, y, _pg) in zip(used, free16):
                taken[y, x : x + 16] = True
                stone_cluts[address] = x * 2 + y * psx_vram.VRAM_STRIDE
                additions.append((x, y, 16, 1, _stone_palette(after, address, curve)))
        blanks = []
        if originals is not None:
            # art an earlier install left that nothing draws now: blank packs
            # to almost nothing, and the chunk is read only up to MAX_CHUNK
            retail_hw = np.frombuffer(originals.area_vram(chunk), "<u2").reshape(512, 1024)
            left = own & ~taken & (area_hw != 0) & (area_hw != retail_hw)
            blanks = _runs(left, bytes(1 << 20))
        area_after = texture_migrate.patch(area_before, blanks + additions)
        for w in work:
            bad = texture_migrate.same_picture(w["packed"], w["moved"], w["vram"], bytes(area_after))
            if bad:
                raise SwapError(
                    _tr('{0} texel reads of {1} would change in chunk 0x{2:X}.').format(
                        len(bad), w['name'], chunk
                    )
                )
        for name, blob in keepers:
            try:
                _n, bad = texture_migrate.verify(blob, blob, area_before, bytes(area_after))
            except Exception:
                continue
            if bad:
                raise SwapError(
                    _tr('{0} would lose {1} texels in chunk 0x{2:X}.').format(name, len(bad), chunk)
                )
        # pixels over art the chunk already uploads cost nothing extra; the rest
        # are new uploads, a sector each at least, so near ones go together
        claimed = vram_map.claims_of(shards, [chunk])
        inside = [a for a in additions if claimed[a[1] : a[1] + a[3], a[0] : a[0] + a[2]].all()]
        fresh = _gathered(
            [a for a in additions if not any(a is b for b in inside)],
            bytes(area_after),
            claims_other | vram_map.display_map() | vram_map.runtime_map([chunk]),
        )
        chunk_paint[chunk] = blanks + inside, fresh
        for t in group:
            src = bodies_for[t]
            w = next(w for w in work if w["src"] is src)
            target_model = model_of(chunk, t.file_id)
            mine = {b: w["renamed"][body] for b, body in per_target[t].items()}
            if t.stone_of is not None:
                mine = {b: _restone(body, stone_cluts) for b, body in mine.items()}
            model = compose(t.costume, target_model, plans[t], mine)
            at = table_at(t, overlay_bytes[t.overlay])
            new_rows = shared_rows[(t.overlay, at)]
            overlay_bytes[t.overlay][at : at + len(new_rows) * 8] = pack_table(new_rows)
            k = _chunk_index(edit_chunks, chunk, t.file_id)
            new_dat = repacker._apply_single_replacement(new_dat, edit_chunks, chunk, k, model)
            files[t.name] = model
            grown = edit_chunks[chunk]["dat_end"] - edit_chunks[chunk]["dat_start"]
            if grown > 0x73000:
                raise SwapError(_tr("Chunk 0x{0:X} would be larger than the area buffer.").format(chunk))
            lines.append(
                _tr('{0} <- {1}: {2} bytes').format(t.name, src.name, len(model))
                + (
                    _tr(
                        ", moved to the skeleton it shares (joints up to {0:.0f} units from "
                        "their own positions)"
                    ).format(off[t])
                    if off[t]
                    else ""
                )
                + (
                    _tr(", stone palettes based on the petrified original")
                    if t.stone_of is not None
                    else ""
                )
                + "."
            )
        for w in work:
            lines.append(
                _tr(
                    "chunk 0x{0:X}, {1}: {2} face(s) use existing art, {3} texture patch(es), "
                    "{4} palette(s)."
                ).format(
                    chunk,
                    w['name'],
                    len(w['live']) + sum(len(m.packets) for m in w['found'].moves if m.reuse),
                    sum(1 for m in w['found'].moves if not m.reuse),
                    len(w['found'].cluts) - len(w['found'].reused),
                )
            )
        if stone_cluts:
            lines.append(_tr('chunk 0x{0:X}: {1} stone palette(s).').format(chunk, len(stone_cluts)))
    new_idx = repacker._idx_bytes_from_chunks(edit_chunks, idx)
    try:
        new_idx, new_img = _paint_chunks(new_idx, img, chunk_paint, lines)
    except img_writer.IMGWriteError as error:
        raise NoRoom(str(error)) from error
    out = {Path(dat_path): bytes(new_dat), Path(idx_path): new_idx, Path(img_path): new_img}
    for t in targets:
        out[Path(overlays[t.overlay])] = bytes(overlay_bytes[t.overlay])
    return Prepared(out, read, "\n".join(lines), files, {})


GATHER_WASTE = 600  # halfwords that are already correct and may be included in an upload to avoid another one


def _gathered(rects, vram, barred):
    """`rects` as fewer uploads. Rectangles that are close together are replaced by one box around
    them, filled from `vram` (the final contents), if the box does not touch the `barred` cells
    of other chunks.
    """
    hw = np.frombuffer(bytes(vram), "<u2").reshape(512, 1024)
    boxes = [(x, y, x + w, y + h) for x, y, w, h, _p in rects]

    def joined(a, b):
        x0, y0, x1, y1 = min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
        if (x1 - x0) * (y1 - y0) % 2:  # an upload is an even number of halfwords
            x0, x1 = (x0, x1 + 1) if x1 < 1024 else (x0 - 1, x1)
        return None if barred[y0:y1, x0:x1].any() else (x0, y0, x1, y1)

    def size(b):
        return (b[2] - b[0]) * (b[3] - b[1])

    while True:
        best = None
        for i, a in enumerate(boxes):
            for j in range(i):
                box = joined(a, boxes[j])
                if box is None:
                    continue
                waste = size(box) - size(a) - size(boxes[j])
                if waste <= GATHER_WASTE and (best is None or waste < best[0]):
                    best = waste, i, j, box
        if best is None:
            break
        _waste, i, j, box = best
        boxes = [b for k, b in enumerate(boxes) if k not in (i, j)] + [box]
    return [(x0, y0, x1 - x0, y1 - y0, hw[y0:y1, x0:x1].tobytes()) for x0, y0, x1, y1 in boxes]


def _paint_chunks(idx, img, chunk_paint, lines):
    """(IDX, IMG) with each chunk's (pixels over art it already has, new
    rectangles) painted in. Only the new ones are joined up: they may need
    shards of their own, which must be an even number of halfwords."""
    from formats.textures import img_writer

    painted = {}
    for chunk, (over, additions) in chunk_paint.items():
        if not over and not additions:
            continue
        pixels = over + img_writer.merged(additions)
        start, end = struct.unpack_from("<II", idx, chunk * 0x800)
        try:
            painted[chunk] = img_writer.paint(img[start:end], pixels)
        except img_writer.IMGWriteError:
            # a chunk near the limit: the tighter compressor makes the room
            painted[chunk] = img_writer.paint(img_writer.recompressed(img[start:end]), pixels)
            lines.append(_tr("chunk 0x{0:X}: recompressed to stay within the size that the game "
                             "reads.").format(chunk))
    if not painted:
        return idx, img
    with TemporaryDirectory(prefix="tomba-npc-img-") as folder:
        folder = Path(folder)
        a, b, c, e = (folder / n for n in ("in.IDX", "in.IMG", "out.IDX", "out.IMG"))
        a.write_bytes(idx)
        b.write_bytes(img)
        img_writer.rebuild(a, b, painted, c, e)
        idx, img = c.read_bytes(), e.read_bytes()
    errors = img_writer.check(idx, img)
    if errors:
        raise SwapError("\n".join(errors))
    return idx, img


def restore_npcs(dat_path, idx_path, img_path, overlays, originals, targets=TABBY_TARGETS, progress=print):
    """Every target back as the retail disc has it: its file, its bone table
    and its texels where they were in its area's IMG chunk. Other models of
    the area must still draw the same. Nothing is written; see commit()."""
    from formats.archive import repacker
    from psx import vram_map

    paths = [Path(x) for x in (dat_path, idx_path, img_path)] + [Path(overlays[t.overlay]) for t in targets]
    paths = list(dict.fromkeys(paths))
    read = {x: x.read_bytes() for x in paths}
    dat, idx, img = (read[Path(x)] for x in (dat_path, idx_path, img_path))
    chunks = repacker.parse_idx_bytes(idx)
    retail_chunks = repacker.parse_idx_bytes(originals.idx)
    shards = vram_map.chunk_shards(str(idx_path), str(img_path))
    reader = _vram_reader(idx, img)
    resident_cells = vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT)
    new_dat = bytearray(dat)
    edit_chunks = repacker.parse_idx_bytes(idx)
    overlay_bytes = {t.overlay: bytearray(read[Path(overlays[t.overlay])]) for t in targets}
    chunk_paint, lines = {}, []
    for chunk in sorted({t.chunk for t in targets}):
        group = [t for t in targets if t.chunk == chunk]
        progress(_tr("Restoring chunk 0x{0:X}…").format(chunk))
        before = bytes(vram_map.loaded_vram(shards, reader, chunk))
        retail = originals.area_vram(chunk)
        cells = vram_map.empty_map()
        for t in group:
            sampled(originals.model(chunk, t.file_id), cells)
        differ = cells & (
            np.frombuffer(retail, "<u2").reshape(512, 1024) != np.frombuffer(before, "<u2").reshape(512, 1024)
        )
        if (differ & resident_cells).any():
            raise SwapError(
                _tr(
                    "{0} uses shared art that differs from the retail disc. Restore the costumes "
                    "first."
                ).format(group[0].name)
            )
        additions = _runs(differ, retail)
        after = texture_migrate.patch(before, additions)
        c = chunks[chunk]
        ptrs = c["sdat_pointers"]
        for k, (fid, off) in enumerate(ptrs):
            if any(t.file_id == fid for t in group):
                continue
            stop = ptrs[k + 1][1] if k + 1 < len(ptrs) else c["dat_end"] - c["dat_start"]
            data = bytes(dat[c["dat_start"] + off : c["dat_start"] + stop])
            if not _is_smst(data):
                continue
            try:
                _n, bad = texture_migrate.verify(_trim(data), _trim(data), before, bytes(after))
            except Exception:
                continue
            if bad:
                raise SwapError(
                    _tr("chunk 0x{0:X} file {1} would lose {2} texels that it uses.").format(chunk, fid, len(bad))
                )
        chunk_paint[chunk] = additions, []
        for t in group:
            entry = _chunk_file(originals.dat, retail_chunks, chunk, t.file_id)
            k = _chunk_index(edit_chunks, chunk, t.file_id)
            new_dat = repacker._apply_single_replacement(new_dat, edit_chunks, chunk, k, entry)
            at, size = table_at(t, overlay_bytes[t.overlay]), t.bones * 8
            overlay_bytes[t.overlay][at : at + size] = originals.overlay(t.overlay)[
                t.table_at : t.table_at + size
            ]
            lines.append(_tr("{0}: original restored.").format(t.name))
        if all(t in group for t in TUXEDO_TARGETS):
            name = TUXEDO_TARGETS[0].overlay
            if _tuxedo_state(overlay_bytes[name]) == "split":
                join_tuxedo_tables(overlay_bytes[name], originals.overlay(name))
                at, size = TUXEDO_TARGETS[0].table_at, TUXEDO_TARGETS[0].bones * 8
                overlay_bytes[name][at : at + size] = originals.overlay(name)[at : at + size]
        lines.append(_tr('chunk 0x{0:X}: {1} halfwords repainted.').format(chunk, int(differ.sum())))
    new_idx = repacker._idx_bytes_from_chunks(edit_chunks, idx)
    new_idx, new_img = _paint_chunks(new_idx, img, chunk_paint, lines)
    out = {Path(dat_path): bytes(new_dat), Path(idx_path): new_idx, Path(img_path): new_img}
    for t in targets:
        out[Path(overlays[t.overlay])] = bytes(overlay_bytes[t.overlay])
    return Prepared(
        out,
        read,
        "\n".join(lines),
        {t.name: _trim(_chunk_file(originals.dat, retail_chunks, t.chunk, t.file_id)) for t in targets},
        {},
    )
