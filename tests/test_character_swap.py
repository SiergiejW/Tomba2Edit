"""Playing as another character: aliased SMST groups, rigs, composites,
and bodies round-tripped through a Blender file."""

from dataclasses import replace
from pathlib import Path
import struct
import tempfile
import unittest

from formats.archive.format_detect import smst_groups
from formats.models import smst_edit
from game.characters import character_swap as cs
from game.levels import texture_migrate
from game.characters import band_cuts, body_import, body_parts, costume_originals, costumes, dress_colours, npc_swap
from game.builds import game_build

ROOT = Path(__file__).resolve().parent.parent / "tomba2"
RETAIL = all(
    (ROOT / p).is_file()
    for p in ("MAIN.EXE", "CD/TOMBA2.DAT", "CD/TOMBA2.IDX", "CD/TOMBA2.IMG", "BIN/A0F.BIN")
)


def tri_body(x):
    body = bytearray(16 + 36)
    struct.pack_into("<HH", body, 0, 1, 0)
    body[16 + 3] = 0x34
    struct.pack_into("<h", body, 16 + 3 + 17, x)
    return bytes(body)


def aliased():
    """Three groups, the third reusing the first's bytes."""
    a, b = tri_body(1), tri_body(2)
    table = 4 + 3 * 4
    out = struct.pack("<HH", 0, 3) + struct.pack("<3I", table, table + len(a), table)
    return out + a + b


class AliasTests(unittest.TestCase):
    def test_reader_accepts_exact_alias(self):
        groups = smst_groups(aliased())
        self.assertEqual([g[1] for g in groups], [16, 68, 16])
        self.assertEqual(groups[2][2:], groups[0][2:])

    def test_bodies_repeat_the_original(self):
        bodies = smst_edit.bodies_of(aliased())
        self.assertEqual(bodies[0], bodies[2])
        self.assertNotEqual(bodies[0], bodies[1])

    def test_texture_walk_visits_shared_packets_once(self):
        self.assertEqual(len(texture_migrate._packets(aliased())), 2)

    def test_still_refuses_offsets_that_go_backwards(self):
        blob = bytearray(aliased())
        struct.pack_into("<I", blob, 12, 40)  # neither climbing nor an alias
        with self.assertRaises(Exception):
            smst_groups(bytes(blob))


class GltfColourTests(unittest.TestCase):
    def test_white_color0_gives_way_to_real_colours(self):
        import numpy as np
        from formats.blender import gltf_import

        class Doc:
            arrays = {0: np.ones((3, 4)), 1: np.array([[0.2, 0.2, 0.2, 1]] * 3)}

            def accessor(self, index):
                return self.arrays[index]

        picked = gltf_import._colour(Doc(), {"COLOR_0": 0, "COLOR_1": 1})
        self.assertAlmostEqual(float(picked[0, 0]), 0.2)
        Doc.arrays[1] = np.ones((3, 4))
        self.assertEqual(float(gltf_import._colour(Doc(), {"COLOR_0": 0, "COLOR_1": 1})[0, 0]), 1.0)


@unittest.skipUnless(RETAIL, "needs the US retail files in tomba2/")
class RetailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game.builds import game_build

        game_build.use(str(ROOT / "MAIN.EXE"))
        cls.exe = (ROOT / "MAIN.EXE").read_bytes()
        cls.dat = (ROOT / "CD/TOMBA2.DAT").read_bytes()
        cls.idx = (ROOT / "CD/TOMBA2.IDX").read_bytes()
        cls.tabby = costume_originals.tabby(cls.dat, cls.idx, (ROOT / "BIN/A0F.BIN").read_bytes())
        cls.tomba = costumes.tomba_skeleton(cls.exe, cls.dat, cls.idx)

    def costume(self, slot):
        from formats.archive import repacker

        c = costumes.COSTUMES[slot]
        s, e = repacker.parse_idx_bytes(self.idx)[costumes.SYSTEM_CHUNK]["trail_ranges"][slot]
        rows = [tuple(r) for r in cs.skeleton_tree.read_table(self.exe, costumes.exe_at(c.table), c.bones)]
        return c, self.dat[s:e], rows

    def test_roles_read_tomba_as_himself(self):
        self.assertEqual(body_parts.roles(self.tomba.bones), {i: i for i in range(17)})

    def test_tabby_maps_onto_tombas_first_fifteen(self):
        plan = cs.default_plan(self.tabby, costumes.COSTUMES[0])
        self.assertEqual(plan.choices[:15], [(costumes.SOURCE, i) for i in range(15)])
        self.assertEqual(plan.choices[15:], [(costumes.EMPTY,), (costumes.EMPTY,)])

    def test_composite_aliases_spares_and_fits(self):
        for slot in (0, 2):
            c, model, rows = self.costume(slot)
            blob, new_rows = cs.draft(self.tabby, c, model, rows, cs.default_plan(self.tabby, c))
            groups = smst_groups(blob)
            self.assertEqual(len(groups), len(smst_groups(model)))
            self.assertEqual(groups[17][1], groups[1][1])  # mouth-open head = head
            self.assertEqual(groups[19][1], groups[4][1])
            self.assertLessEqual(len(blob), 0x5800)
            self.assertEqual(len(new_rows), c.bones)
        # the Wing Suit keeps its wings (groups 21/22) and their bone records
        c, model, rows = self.costume(2)
        blob, new_rows = cs.draft(self.tabby, c, model, rows, cs.default_plan(self.tabby, c))
        self.assertEqual(smst_edit.bodies_of(blob)[21], smst_edit.bodies_of(model)[21])
        self.assertEqual(new_rows[17:], rows[17:])

    def test_merge_offset_uses_mesh_axes(self):
        body = body_parts._faces_only(smst_edit.bodies_of(self.tabby.model)[4])
        from formats.models.smst_parser import parse_smst

        before = parse_smst(smst_edit.rebuild(None, [body]))["groups"][0].bounds
        after = parse_smst(smst_edit.rebuild(None, [body_parts._shifted(body, (10, 20, 30))]))["groups"][0].bounds
        # bone (x, y, z) is the viewer's (z, -y, x)
        self.assertEqual([a - b for a, b in zip(after, before)], [30, 30, -20, -20, 10, 10])

    def test_variant_turns_tombas_pig_suit_into_his_water_pig_suit(self):
        from formats.archive import repacker

        trail = repacker.parse_idx_bytes(self.idx)[costumes.SYSTEM_CHUNK]["trail_ranges"]
        pig, water = (self.dat[s:e] for s, e in (trail[3], trail[10]))
        made, moved = body_import.variant(costumes.Source("pig", pig, costumes.RETAIL_ROWS[0x800A4160], 1), pig, water)
        self.assertEqual(moved, len(texture_migrate._packets(pig)))
        self.assertEqual(
            [body_parts._faces_only(b) for b in smst_edit.bodies_of(made.model)],
            [body_parts._faces_only(b) for b in smst_edit.bodies_of(water)],
        )

    def test_recompressed_chunk_decodes_to_the_same_pixels(self):
        from formats.textures import img_codec, img_writer

        idx, img = self.idx, (ROOT / "CD/TOMBA2.IMG").read_bytes()
        start, end = struct.unpack_from("<II", idx, 3 * 0x800)
        old = img[start:end]
        new = img_writer.recompressed(old)
        self.assertEqual(
            [(r[:4], d) for r, d in img_codec.decompress_chunk(old)],
            [(r[:4], d) for r, d in img_codec.decompress_chunk(new)],
        )

    def test_head_swap_wears_the_open_mouth_head(self):
        tomba = body_parts.installed(self.exe, self.dat, self.idx, 0)
        swapped = npc_swap.head_swap(tomba, 17)
        self.assertEqual(
            body_parts._faces_only(smst_edit.bodies_of(swapped.model)[1]),
            body_parts._faces_only(smst_edit.bodies_of(tomba.model)[17]),
        )

    def test_stone_palette_keeps_transparency(self):
        vram = bytearray(1 << 20)
        struct.pack_into("<HH", vram, 0, 0x0000, 0x7FFF)
        out = npc_swap._stone_palette(bytes(vram), 0, lambda rgb: (100, 100, 100))
        self.assertEqual(struct.unpack_from("<H", out, 0)[0], 0)
        self.assertEqual(struct.unpack_from("<H", out, 2)[0] & 0x7FFF, 12 | 12 << 5 | 12 << 10)

    def test_dress_follows_pants_colours(self):
        import colorsys
        from psx import vram_map

        img = (ROOT / "CD/TOMBA2.IMG").read_bytes()
        shards = vram_map.chunk_shards(str(ROOT / "CD/TOMBA2.IDX"), str(ROOT / "CD/TOMBA2.IMG"))
        vram = bytes(vram_map.loaded_vram(shards, body_parts._vram_reader(self.idx, img), self.tabby.chunk))
        clut = dress_colours.dress_palette(self.tabby)
        self.assertEqual(clut, 0x74D60)
        words = struct.unpack_from("<16H", vram, clut)
        versions, own = dress_colours.dress_versions(self.exe, words)
        self.assertEqual(own, 1)  # her blue keeps itself
        self.assertEqual(versions[1], list(words))

        def hue(w):
            return colorsys.rgb_to_hsv((w & 31) / 31, (w >> 5 & 31) / 31, (w >> 10 & 31) / 31)

        for k, (lo, hi) in ((0, (0.2, 0.45)), (2, (-0.05, 0.06))):  # green, red
            changed = [w for w, o in zip(versions[k], words) if w != o]
            self.assertTrue(changed)
            for w in changed:
                h = hue(w)[0]
                self.assertTrue(lo <= h <= hi or (k == 2 and h >= 0.94), (k, hex(w), h))
        greys = [i for i, w in enumerate(words) if w and hue(w)[1] < 0.2]
        for i in greys:
            self.assertEqual(versions[0][i], words[i])

    def test_installed_body_reuses_resident_art(self):
        """Exported from what is installed, brought back unedited: every
        face keeps reading the art already in VRAM, nothing is copied."""
        body = body_parts.installed(self.exe, self.dat, self.idx, 0)
        art = body_parts.resident(ROOT / "CD/TOMBA2.IDX", ROOT / "CD/TOMBA2.IMG")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tomba.obj"
            body_import.export_body(path, body, art[0])
            back = body_import.body_from_file(path, costumes.skeleton_of(body), resident_art=art)
        packets = sum(len(smst_edit.packet_slots(b)) for b in smst_edit.bodies_of(back.model))
        self.assertEqual(len(back.keep), packets)
        self.assertIsNone(back.vram)
        kept, rest = body_parts._split(smst_edit.bodies_of(back.model)[1], back.keep)
        self.assertEqual(struct.unpack_from("<HH", rest, 0), (0, 0))

    def test_blender_round_trip_named_and_nameless(self):
        from formats.blender.obj_exchange import records

        rig = costumes.skeleton_of(self.tabby)

        def parts(model):
            return [
                sorted((r.face.vertices, r.face.colors) for r in records(model, "SMST", g)) for g in range(15)
            ]

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tabby.obj"
            body_import.export_body(path, self.tabby, bytes(1 << 20))
            faces = body_import.read_body_faces(path)
            self.assertLess(body_import.fit(faces, rig), body_import.fit(faces, self.tomba))
            named = body_import.body_from_file(path, rig, body_import.obj_textures_flat(), faces=faces)
            nameless = body_import.body_from_file(
                path, rig, body_import.obj_textures_flat(), faces=[replace(f, object="Mesh") for f in faces]
            )
        self.assertEqual(parts(named.model), parts(self.tabby.model))
        self.assertEqual(parts(nameless.model), parts(self.tabby.model))


def card(page, clut, uvs, vertices):
    """One textured quad packet (T2 material) as raw bytes."""
    from formats.blender.obj_exchange import Face, _encode

    x, y = (clut % 2048) // 2, clut // 2048
    return _encode(
        Face(
            tuple(vertices), tuple(uvs), ((9, 9, 9),) * 4, f"T2_3C_00_{(x // 16) | (y << 6):04X}_{page:04X}"
        ),
        {},
    )


def staging(page, clut, picture, palette):
    """A VRAM with a 4-bit `picture` (rows of indices) at the top of `page`."""
    import numpy as np

    vram = np.zeros((512, 1024), "<u2")
    px, py = page % 16 * 64, page // 16 * 256
    for v, row in enumerate(picture):
        for u, index in enumerate(row):
            vram[py + v, px + u // 4] |= index << (u % 4 * 4)
    vram[clut // 2048, (clut % 2048) // 2 : (clut % 2048) // 2 + 16] = palette
    return vram.tobytes()


def colour_at(face, vram, point, around=0):
    """The palette word a flat card face draws at `point` (x, y), or None;
    with `around`, the set of words within that many texels of it."""
    import numpy as np
    from formats.animation import uv_anim

    page = int(face.material.split("_")[4], 16) & 31
    attr = int(face.material.split("_")[3], 16)
    clut = (attr & 63) * 32 + ((attr >> 6) & 511) * 2048
    ring = list(zip(face.vertices, face.uvs))
    tris = [ring] if len(ring) == 3 else [[ring[0], ring[1], ring[2]], [ring[0], ring[2], ring[3]]]
    for tri in tris:
        (a, ua), (b, ub), (c, uc) = tri
        m = np.array([[b[0] - a[0], c[0] - a[0]], [b[1] - a[1], c[1] - a[1]]], float)
        if abs(np.linalg.det(m)) < 1e-9:
            continue
        s, t = np.linalg.solve(m, np.array(point, float) - a[:2])
        if s < -1e-6 or t < -1e-6 or s + t > 1 + 1e-6:
            continue
        u = ua[0] + s * (ub[0] - ua[0]) + t * (uc[0] - ua[0])
        v = ua[1] + s * (ub[1] - ua[1]) + t * (uc[1] - ua[1])
        texels = uv_anim.page_texels(vram, page)
        words = {
            struct.unpack_from(
                "<H",
                vram,
                clut + 2 * int(texels[min(255, max(0, int(v) + dv)), min(255, max(0, int(u) + du))]),
            )[0]
            for du in range(-around, around + 1)
            for dv in range(-around, around + 1)
        }
        return words if around else words.pop()
    return None


class CardTests(unittest.TestCase):
    """Cutting cards and faces so their art fits short holes, losslessly."""

    def setUp(self):
        import numpy as np

        rng = np.random.default_rng(1)
        self.picture = rng.integers(1, 16, size=(40, 64)).tolist()  # opaque, 40 rows
        self.palette = [0] + [0x8000 | (k * 2048 + k) for k in range(1, 16)]
        self.vram = staging(2, 500 * 2048, self.picture, self.palette)
        corners = [(0, 0), (63, 0), (63, 40), (0, 40)]
        self.raw = card(2, 500 * 2048, corners, [(0, 0, 0), (60, 0, 0), (60, -160, 0), (0, -160, 0)])

    def source(self, raw, vram):
        from formats.blender.obj_exchange import _body

        return costumes.Source(
            "card", smst_edit.rebuild(None, [_body([raw], bytes(16))]), [(-1, 0, 0, 0)], None, vram=vram
        )

    def faces(self, model):
        from formats.blender.obj_exchange import _face

        body = smst_edit.bodies_of(model)[0]
        return [_face(body[at : at + size], kind, 0, "t") for kind, at, size in smst_edit.packet_slots(body)]

    def test_banded_is_short_and_within_a_texel(self):
        import numpy as np

        out, cut = band_cuts.banded(self.source(self.raw, self.vram))
        self.assertEqual(cut, 1)
        blob = smst_edit.rebuild(None, [body_parts._faces_only(b) for b in smst_edit.bodies_of(out.model)])
        for page in texture_migrate.survey(blob)[0]:
            for box, _p in texture_migrate.clusters(blob, page):
                self.assertLessEqual(box[3] - box[1] + 1, band_cuts.BAND_ROWS + 1)
        # the same texel, or (where a cut crosses a face and its new corner is
        # rounded to whole units) a direct neighbour
        before, after = self.faces(self.source(self.raw, self.vram).model), self.faces(out.model)
        exact = total = 0
        for x in np.linspace(1.3, 58.7, 9):
            for y in np.linspace(-1.7, -158.3, 23):
                near = colour_at(before[0], self.vram, (x, y), around=1)
                got = [g for g in (colour_at(f, out.vram, (x, y)) for f in after) if g is not None]
                self.assertTrue(got and got[0] in near, (x, y))
                exact += got[0] == colour_at(before[0], self.vram, (x, y))
                total += 1
        self.assertGreater(exact / total, 0.75)  # pieces next to a rounded corner shift a little

    def test_slimmed_keeps_only_opaque_strips(self):
        picture = [[0] * 64 for _ in range(40)]
        for v in range(0, 25):
            picture[v][5] = picture[v][6] = 3
        vram = staging(2, 500 * 2048, picture, self.palette)
        out, slim = band_cuts.slimmed(self.source(self.raw, vram))
        self.assertEqual(slim, 1)
        uvs = [f.uvs for f in self.faces(out.model)]
        self.assertEqual(len(uvs), 3)  # rows 0-10, 10-20, 20-30; 30-40 is empty
        for corners in uvs:
            self.assertEqual({u for u, _v in corners}, {5, 6})

    def test_clusters_part_faces_that_only_touch(self):
        from formats.blender.obj_exchange import _body

        a = card(
            2, 500 * 2048, [(0, 0), (15, 0), (15, 9), (0, 9)], [(0, 0, 0), (9, 0, 0), (9, -9, 0), (0, -9, 0)]
        )
        b = card(
            2,
            500 * 2048,
            [(0, 10), (15, 10), (15, 19), (0, 19)],
            [(0, 0, 0), (9, 0, 0), (9, -9, 0), (0, -9, 0)],
        )
        blob = smst_edit.rebuild(None, [_body([a, b], bytes(16))])
        self.assertEqual(len(texture_migrate.clusters(blob, 2)), 2)

    def test_packing_prefers_the_replaced_art(self):
        from psx import vram_map

        free = vram_map.empty_map()
        free[0:64, 5 * 64 : 5 * 64 + 64] = True  # page 5: free space
        prefer = vram_map.empty_map()
        prefer[100:160, 7 * 64 : 7 * 64 + 64] = True  # page 7: art being replaced
        free |= prefer
        (plan,) = texture_migrate.plan_many(
            [self.source(self.raw, self.vram).model], free, pages=vram_map.USABLE_PAGES, prefer=prefer
        )
        for move in plan.moves:
            x, y, w, h = move.dest_rect
            self.assertTrue(prefer[y : y + h, x : x + w].all())

    def test_reduction_keeps_a_rare_distinct_colour(self):
        import numpy as np
        from formats.blender import obj_textures

        rgba = np.zeros((40, 40, 4), np.uint8)
        rgba[..., 3] = 255
        greys = np.linspace(150, 250, 40).astype(np.uint8)
        rgba[..., :3] = greys[None, :, None]
        rgba[5:8, 5:7, :3] = (232, 184, 64)  # a few gold texels
        _i, palette, _exact = obj_textures._reduced(rgba)
        golds = [w for w in palette if (w & 31) > (w >> 10 & 31) + 6]
        self.assertTrue(golds, [hex(w) for w in palette])

    def test_fine_uvs_reach_a_narrow_pictures_edge(self):
        from formats.blender import obj_textures
        from formats.blender.obj_exchange import Face

        face = Face(((0, 0, 0),) * 3, ((3, 0), (3, 0), (3, 0)), (None,) * 3, "m", "", ((1 / 74, 0.0),) * 3)
        self.assertEqual(obj_textures._texels(face, 74, 36)[0], (1, 0))
        face = Face(((0, 0, 0),) * 3, ((255, 0),) * 3, (None,) * 3, "m", "", ((1.0, 0.0),) * 3)
        self.assertEqual(obj_textures._texels(face, 74, 36)[0], (73, 0))


class DressImportTests(unittest.TestCase):
    """What the black outro dress (2026-12-22) needed of the importer."""

    def test_pictures_are_found_in_zips_and_folders_first_wins(self):
        import zipfile
        from formats.blender import blend_export

        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "beside").mkdir()
            (folder / "beside" / "Skirt.PNG").write_bytes(b"beside")
            (folder / "beside" / "leg.png").write_bytes(b"leg")
            with zipfile.ZipFile(folder / "t.zip", "w") as z:
                z.writestr("textures/skirt.png", b"zip")
                z.writestr("../../evil.png", b"x")
                z.writestr("notes.txt", b"no")
            (folder / "other.blend").write_bytes(b"")
            (folder / "job").mkdir()
            files, blends = blend_export._picture_files(
                folder / "beside" / "a.blend", [folder / "t.zip", folder / "other.blend"], folder / "job"
            )
            self.assertEqual(Path(files["skirt.png"]).read_bytes(), b"zip")
            self.assertEqual(Path(files["leg.png"]).read_bytes(), b"leg")
            self.assertEqual(Path(files["evil.png"]).parent.parent, (folder / "job").resolve())
            self.assertNotIn("notes.txt", files)
            self.assertEqual([Path(b).name for b in blends], ["other.blend"])

    def test_fine_pictures_are_scaled_without_their_border(self):
        import numpy as np
        from formats.blender import obj_textures
        from formats.blender.obj_exchange import Face

        picture = np.full((40, 40, 4), 255, np.uint8)
        picture[:, 1:, :3] = (200, 30, 30)  # a white border column no face reads
        f = Face(
            ((0, 0, 0), (10, 0, 0), (10, -10, 0), (0, -10, 0)),
            ((0, 0),) * 4,
            (None,) * 4,
            "m",
            "",
            ((1 / 40, 0.0), (1.0, 0.0), (1.0, 1.0), (1 / 40, 1.0)),
        )
        source = obj_textures.Source(
            "images",
            images={
                "m": {"color": (1, 1, 1), "image": __import__("PIL.Image", fromlist=["x"]).fromarray(picture)}
            },
        )
        out, n = obj_textures.at_detail([f], source, 0.8)
        self.assertEqual(n, 1)
        small = np.array(out.images["m"]["image"])
        self.assertLess(small.shape[1], 12)
        self.assertLess(int(np.abs(small[..., :3].astype(int) - (200, 30, 30)).max()), 4)
        self.assertEqual(obj_textures.at_detail([f], source, 0)[1], 0)

    def test_a_picture_kept_sharp_is_scaled_less(self):
        import numpy as np
        from PIL import Image
        from formats.blender import obj_textures
        from formats.blender.obj_exchange import Face

        picture = Image.fromarray(np.full((80, 80, 4), 255, np.uint8))
        corners = ((0, 0, 0), (20, 0, 0), (20, -20, 0), (0, -20, 0))
        faces = [
            Face(corners, ((0, 0),) * 4, (None,) * 4, m, "", ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)))
            for m in "ab"
        ]
        source = obj_textures.Source(
            "images", images={m: {"color": (1, 1, 1), "image": picture.copy()} for m in "ab"}
        )
        out, n = obj_textures.at_detail(faces, source, 0.5, {"b"})
        self.assertEqual(
            (n, out.images["a"]["image"].size, out.images["b"]["image"].size), (2, (10, 10), (18, 18))
        )

    def test_art_goes_where_it_fits_tightest(self):
        import numpy as np

        free = np.zeros((512, 1024), bool)
        free[0:40, 0:40] = True
        free[100:111, 70:78] = True  # a hole of just this size on page 1
        self.assertEqual(texture_migrate._snug_spot(free, 8, 11, pages=(0, 1)), [(70, 100, 1)])
        self.assertEqual(texture_migrate._snug_spot(free, 16, 1, pages=(1,), align=16), [])
        self.assertEqual(texture_migrate._snug_spot(free, 41, 1, pages=(0, 1)), [])

    def test_near_uploads_are_joined_off_other_chunks_cells(self):
        import numpy as np

        rng = np.random.default_rng(1)
        hw = rng.integers(0, 65536, (512, 1024)).astype("<u2")
        rects = [
            (x, y, w, h, hw[y : y + h, x : x + w].tobytes())
            for x, y, w, h in ((0, 0, 10, 11), (12, 0, 7, 11), (500, 300, 4, 4))
        ]
        barred = np.zeros((512, 1024), bool)
        out = npc_swap._gathered(rects, hw.tobytes(), barred)
        self.assertEqual(sorted(r[:4] for r in out), [(0, 0, 20, 11), (500, 300, 4, 4)])
        for x, y, w, h, pixels in out:
            self.assertEqual(pixels, hw[y : y + h, x : x + w].tobytes())
            self.assertEqual(w * h % 2, 0)
        barred[5, 11] = True
        self.assertEqual(len(npc_swap._gathered(rects, hw.tobytes(), barred)), 3)

    def test_a_chosen_colour_needs_no_picture(self):
        from formats.blender import obj_textures

        source = obj_textures.Source(
            "images", images={"hips": {"color": (0.05, 0.04, 0.06)}, "lost": {"color": (0.8, 0.8, 0.8)}}
        )
        self.assertEqual(obj_textures.plain(source, {"hips", "lost"}), {"hips"})

    def test_identical_art_is_stored_once(self):
        import numpy as np
        from formats.blender.obj_exchange import _body
        from psx import vram_map

        palette = [0] + [0x8000 | k for k in range(1, 16)]
        picture = np.random.default_rng(3).integers(1, 16, size=(20, 32)).tolist()
        corners, square = [(0, 0), (31, 0), (31, 19), (0, 19)], [(0, 0, 0), (9, 0, 0), (9, -9, 0), (0, -9, 0)]
        blobs, vrams = [], []
        for page in (2, 4):  # the same picture staged in two places
            vrams.append(staging(page, 500 * 2048, picture, palette))
            blobs.append(
                smst_edit.rebuild(None, [_body([card(page, 500 * 2048, corners, square)], bytes(16))])
            )
        free = vram_map.empty_map()
        free[300:400, 9 * 64 : 10 * 64] = True
        plans = texture_migrate.plan_many(
            blobs, free, vrams=vrams, area=bytes(1 << 20), stays=vram_map.empty_map()
        )
        self.assertEqual([m.reuse for p in plans for m in p.moves], [False, True])
        self.assertEqual(len(plans[1].reused), 1)
        shards = [s for p, v in zip(plans, vrams) for s in texture_migrate.shards_for(p, v)]
        after = bytes(texture_migrate.patch(bytes(1 << 20), shards))
        for blob, plan, vram in zip(blobs, plans, vrams):
            self.assertEqual(
                texture_migrate.same_picture(blob, texture_migrate.retarget(blob, plan), vram, after), []
            )

    def test_finest_detail_that_fits(self):
        tried = []

        def attempt(detail):
            tried.append(detail)
            if detail > 0.5:
                raise costumes.NoRoom("no")
            return "made"

        self.assertEqual(body_import.finest_fit(attempt, progress=lambda m: None), ("made", 0.5))
        self.assertLessEqual(len(tried), 4)
        with self.assertRaises(costumes.NoRoom):
            body_import.finest_fit(lambda d: attempt(1), progress=lambda m: None)


@unittest.skipUnless(RETAIL, "needs the US retail files in tomba2/")
class ShadingAndTuxedoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from formats.blender.obj_exchange import records

        cls.dat, cls.idx = ((ROOT / "CD" / n).read_bytes() for n in ("TOMBA2.DAT", "TOMBA2.IDX"))
        cls.a0l = (ROOT / "BIN/A0L.BIN").read_bytes()
        from formats.archive import repacker

        chunks = repacker.parse_idx_bytes(cls.idx)
        t = npc_swap.TABBY_TARGETS[3]
        rows = [tuple(r) for r in cs.skeleton_tree.read_table(cls.a0l, t.table_at, t.bones)]
        cls.rig = costumes.Skeleton("Tabby", rows, "", body_parts._trim(body_parts._chunk_file(cls.dat, chunks, 0x19, 22)))
        joints = body_import._joints(rows)
        cls.faces, cls.bones = [], []
        for bone in range(15):
            for r in records(cls.rig.reference, "SMST", bone):
                cls.faces.append(
                    replace(
                        r.face,
                        object=f"b{bone}",
                        vertices=tuple(
                            tuple(a + b for a, b in zip(v, joints[bone])) for v in r.face.vertices
                        ),
                    )
                )
                cls.bones.append(bone)

    def test_only_unshaded_parts_are_shaded_and_like_the_original(self):
        import numpy as np

        flat = [
            replace(f, colors=(None,) * len(f.colors)) if b == 0 else f
            for f, b in zip(self.faces, self.bones)
        ]
        parts, mixed = body_import.flat_parts(flat)
        self.assertEqual({o for o, _m in parts}, {"b0"})
        self.assertTrue(mixed)
        out, n = body_import.shaded(flat, self.bones, self.rig)
        self.assertEqual(n, self.bones.count(0))
        for a, b, bone in zip(flat, out, self.bones):
            if bone != 0:
                self.assertIs(a, b)
        want = np.concatenate([[c[0] for c in f.colors] for f, b in zip(self.faces, self.bones) if b == 0])
        got = np.concatenate([[c[0] for c in f.colors] for f, b in zip(out, self.bones) if b == 0])
        self.assertLess(abs(want.mean() - got.mean()), 1.0)
        self.assertGreater(np.corrcoef(want, got)[0, 1], 0.6)

    def test_boots_in_one_piece_ride_the_feet(self):
        """Two boxes from mid-shin to the ground, touching in the middle."""
        import numpy as np
        from formats.blender.obj_exchange import Face

        faces = []
        for side in (1, -1):
            xs, ys, zs = [0, side * 34], [-160, -152, -146, -140, -134, -112], [-22, 34]
            for y0, y1 in zip(ys, ys[1:]):
                for ring in (
                    [(xs[0], zs[0]), (xs[1], zs[0])],
                    [(xs[1], zs[0]), (xs[1], zs[1])],
                    [(xs[1], zs[1]), (xs[0], zs[1])],
                    [(xs[0], zs[1]), (xs[0], zs[0])],
                ):
                    (xa, za), (xb, zb) = ring
                    faces.append(
                        Face(
                            ((xa, y0, za), (xb, y0, zb), (xb, y1, zb), (xa, y1, za)),
                            ((0, 0),) * 4,
                            (None,) * 4,
                            "m",
                            "Boots",
                        )
                    )
        got = body_import.assign(faces, self.rig)
        for f, b in zip(faces, got):
            x = np.mean([v[0] for v in f.vertices])
            if abs(x) > 1:
                self.assertEqual(b, 11 if x > 0 else 14)

    def test_each_tuxedo_gets_its_own_table(self):
        self.assertEqual(npc_swap._tuxedo_state(self.a0l), "retail")
        a0l = bytearray(self.a0l)
        npc_swap.split_tuxedo_tables(a0l)
        self.assertEqual(npc_swap._tuxedo_state(a0l), "split")
        black, red = npc_swap.TUXEDO_TARGETS
        self.assertNotEqual(npc_swap.table_at(black, a0l), npc_swap.table_at(red, a0l))
        for t in npc_swap.TUXEDO_TARGETS:
            at = npc_swap.table_at(t, a0l)
            self.assertEqual(a0l[at : at + 136], self.a0l[t.table_at : t.table_at + 136])
        # the game's own builder, run for the red one, reads the red table
        import struct as st
        from psx.cpu import CPU, Memory

        at = npc_swap.table_at(red, a0l)
        a0l[at : at + 136] = cs.pack_table([(-1, k, 2 * k, 3 * k) for k in range(17)])
        cpu, actor, parts = CPU(Memory()), 0x80158000, 0x80159000
        here = game_build.here
        cpu.mem.load(game_build.current().overlay_base, bytes(a0l))
        cpu.mem.write(here(0x800BFA58), 1, 1)
        cpu.mem.write(actor + 9, 1, 17)
        for i in range(17):
            cpu.mem.write(actor + 192 + i * 4, 4, parts + i * 64)
        files = set()
        cpu.hooks[here(0x80051B04)] = lambda c, *a: files.add(c.r[5]) or 0
        cpu.call(here(0x801094B8, "A0L"), (actor,), sp=0x801FFF00)
        self.assertEqual(files, {39})
        self.assertEqual(
            [st.unpack("<3h", cpu.mem.bytes(parts + i * 64, 6)) for i in range(17)],
            [(k, 2 * k, 3 * k) for k in range(17)],
        )
        npc_swap.join_tuxedo_tables(a0l, self.a0l)
        self.assertEqual(bytes(a0l), self.a0l)


class TrimTests(unittest.TestCase):
    def test_trim_reaches_past_an_aliased_last_group(self):
        blob = aliased()  # group 2 points back at group 0
        self.assertEqual(body_parts._trim(blob + b"\xaa" * 8), blob)


@unittest.skipUnless(RETAIL, "needs the US retail files in tomba2/")
class OriginalsTests(unittest.TestCase):
    """Tabby installed on every costume, then the retail game read back as
    originals: costumes put back exactly, variants and dress colours."""

    @classmethod
    def setUpClass(cls):
        import shutil
        from game.builds import game_build

        game_build.use(str(ROOT / "MAIN.EXE"))
        names = {
            "MAIN.EXE": "MAIN.EXE",
            "TOMBA2.DAT": "CD/TOMBA2.DAT",
            "TOMBA2.IDX": "CD/TOMBA2.IDX",
            "TOMBA2.IMG": "CD/TOMBA2.IMG",
            "SOP.BIN": "BIN/SOP.BIN",
            "A0F.BIN": "BIN/A0F.BIN",
            "A0L.BIN": "BIN/A0L.BIN",
        }
        cls.o = costume_originals.Originals.from_paths({n: ROOT / p for n, p in names.items()})
        cls.folder = tempfile.TemporaryDirectory()
        cls.d = Path(cls.folder.name)
        for n in ("MAIN.EXE", "TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG"):
            shutil.copy2(cls.o.paths[n], cls.d / n)
        tabby = cls.o.tabby()
        slots = list(range(len(costumes.COSTUMES)))
        plans = {s: cs.default_plan(tabby, costumes.COSTUMES[s]) for s in slots}
        cs.commit(cs.prepare(*cls.files(), tabby, slots, plans, progress=lambda m: None, dress=[tabby]))
        cls.art = [cls.o.costume_model(s) for s in slots]

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    @classmethod
    def files(cls):
        return [cls.d / n for n in ("MAIN.EXE", "TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG")]

    def trail(self, files, slot):
        from formats.archive import repacker

        s, e = repacker.parse_idx_bytes(files[2])[costumes.SYSTEM_CHUNK]["trail_ranges"][slot]
        return files[1][s:e]

    def test_every_costume_back_exactly(self):
        slots = list(range(len(costumes.COSTUMES)))
        srcs = {s: self.o.costume(s) for s in slots}
        p = cs.prepare(
            *self.files(),
            srcs,
            slots,
            {s: cs.default_plan(srcs[s], costumes.COSTUMES[s]) for s in slots},
            progress=lambda m: None,
            retail_exe=self.o.exe,
            costume_art=self.art,
        )
        exe, dat, idx, img = (p.files[f] for f in self.files())
        self.assertEqual(exe, self.o.exe)  # tables and the dress's pants slot
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "TOMBA2.IDX", Path(folder) / "TOMBA2.IMG"
            a.write_bytes(idx)
            b.write_bytes(img)
            resident = body_parts.resident(a, b)[0]
        for s in slots:
            model = self.trail((exe, dat, idx), s)
            self.assertEqual(model, self.o.costume_model(s))
            _n, bad = texture_migrate.verify(model, model, self.o.resident_vram, resident)
            self.assertEqual(bad, [], costumes.COSTUMES[s].name)

    def test_tomba_alone_back_exactly(self):
        src = self.o.costume(0)
        p = cs.prepare(
            *self.files(),
            {0: src},
            [0],
            {0: cs.default_plan(src, costumes.COSTUMES[0])},
            progress=lambda m: None,
            costume_art=self.art,
        )
        exe, dat, idx, img = (p.files[f] for f in self.files())
        mine = self.trail((exe, dat, idx), 0)
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "TOMBA2.IDX", Path(folder) / "TOMBA2.IMG"
            a.write_bytes(idx)
            b.write_bytes(img)
            after = body_parts.resident(a, b)[0]
        model = self.o.costume_model(0)
        # packets that had to move read the same texels from their new place
        self.assertEqual(texture_migrate.verify(model, mine, self.o.resident_vram, after)[1], [])

    def test_variant_brings_its_art_from_the_disc(self):
        from formats.models import smst_edit

        here = body_parts.resident(self.d / "TOMBA2.IDX", self.d / "TOMBA2.IMG")[0]
        pig = costumes.Source(
            "pig", self.o.costume_model(3), costumes.RETAIL_ROWS[0x800A4160], None, vram=self.o.resident_vram
        )
        water, moved = body_import.variant(
            pig, self.o.costume_model(3), self.o.costume_model(10), art=self.o.resident_vram, resident=here
        )
        self.assertGreater(moved, 0)
        made = {3: pig, 10: water}
        p = cs.prepare(
            *self.files(),
            made,
            [3, 10],
            {s: cs.default_plan(made[s], costumes.COSTUMES[s]) for s in made},
            progress=lambda m: None,
            costume_art=self.art,
        )
        exe, dat, idx, img = (p.files[f] for f in self.files())
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "TOMBA2.IDX", Path(folder) / "TOMBA2.IMG"
            a.write_bytes(idx)
            b.write_bytes(img)
            after = body_parts.resident(a, b)[0]
        mine = smst_edit.bodies_of(self.trail((exe, dat, idx), 10))
        retail = smst_edit.bodies_of(self.o.costume_model(10))
        for g in range(17):
            one = [smst_edit.rebuild(None, [body_parts._faces_only(x[g])]) for x in (retail, mine)]
            _n, bad = texture_migrate.verify(one[0], one[1], self.o.resident_vram, after)
            self.assertEqual(bad, [], g)

    def test_picked_dress_colour(self):
        import colorsys

        words = struct.unpack_from("<16H", self.o.area_vram(0x13), dress_colours.dress_palette(self.o.tabby()))
        auto, own = dress_colours.dress_versions(self.o.exe, words)
        picked, own2 = dress_colours.dress_versions(self.o.exe, words, {0: (255, 140, 0), own: (200, 0, 200)})
        self.assertIsNone(own2)
        self.assertEqual(picked[2], auto[2])  # not picked: as before
        changed = [w for w, o_ in zip(picked[0], words) if w != o_]
        self.assertTrue(changed)
        for w in changed:
            h = colorsys.rgb_to_hsv((w & 31) / 31, (w >> 5 & 31) / 31, (w >> 10 & 31) / 31)[0]
            self.assertAlmostEqual(h, colorsys.rgb_to_hsv(1, 140 / 255, 0)[0], delta=0.04)


if __name__ == "__main__":
    unittest.main()
