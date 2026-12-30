"""Objects of one level put into another, and the Things only guests' code can hold."""

import unittest
from pathlib import Path

from game.builds import build_layouts, game_build
from game.characters import new_npc
from game.levels import new_levels
from game.objects import guest_look, guests, machines, placement
from psx import mips
from tests.test_warp_doors import load_delays

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / "tomba2"
RELEASES = ROOT / "work/version_support"
FULL = "us-retail eu-retail de-retail fr-retail it-retail es-retail jp-retail proto-0928 proto-1111".split()
VISITED = (0, 1, 4, 5, 6, 8)


def read(area, game=GAME):
    return (game / "BIN" / (guests.name_of(area) + ".BIN")).read_bytes()


@unittest.skipUnless((GAME / "BIN/A00.BIN").exists(), "needs the extracted game")
class Guests(unittest.TestCase):
    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        self.addCleanup(game_build.use, str(GAME / "MAIN.EXE"))
        self.exe = (GAME / "MAIN.EXE").read_bytes()

    def table(self, area):
        return new_levels.object_tables(self.exe, area)[0][0] - placement.OVERLAY_BASE

    def put(self, area, machine, overlay=None, exe=None, chosen=machines.Choice(), x=4000):
        overlay, exe = overlay or read(area), exe or self.exe
        table = new_levels.object_tables(exe, area)[0][0] - placement.OVERLAY_BASE
        return machines.add(
            overlay,
            exe,
            table,
            (x, -1000, 4000),
            1,
            machine,
            0,
            chosen,
            (area, read(machine.area), (machines.ware(machine, None), 0)),
        )

    def test_the_levels_that_take_guests(self):
        self.assertEqual([a for a in range(9) if guests.welcome(read(a), self.exe, a)], list(VISITED))

    def test_what_stays_at_home_keeps_its_kind_gift_and_bit(self):
        """The things whose code goes beside their own level's: each kind and what it hides reads back."""
        for machine in machines.ALL:
            if not machines.apart(machine):
                continue
            kinds = range(len(machines.KINDS.get(machine.key, (0,))))
            for kind in kinds:
                for bit in (
                    512,
                    519,
                    520,
                    1015,
                ):  # the first of a byte, its last, the next one's first, the last of all
                    with self.subTest(machine=machine.key, kind=kind, bit=bit):
                        chosen = machines.Choice(
                            top=False, kind=kind, gift=(5, bit) if machine.key in machines.HOLDERS else None
                        )
                        overlay, _exe, handler = self.put(machine.area, machine, chosen=chosen)
                        self.assertIs(machines.read(overlay, handler), machine)
                        got = machines.choice(overlay, handler)
                        self.assertEqual((got.kind, got.gift), (chosen.kind, chosen.gift))

    def test_climbing_asks_the_block_first(self):
        """Told by the level's number alone, Tomba on another level's block was moved to a place that is none."""
        for name in FULL:
            path = next((RELEASES / name).rglob("MAIN.EXE"), None) if (RELEASES / name).exists() else None
            if path is None:
                continue
            with self.subTest(release=name):
                game_build.use(str(path))
                exe = path.read_bytes()
                once = guests.ready(exe)
                self.assertNotEqual(guests._climbs(exe), exe)
                self.assertEqual(guests.ready(once), once)
                at = guests.CLIMBS - int.from_bytes(exe[0x18:0x1C], "little") + placement.EXE_TEXT
                self.assertEqual(load_delays(once[at : at + 128], guests.CLIMBS), [])

    def test_weapons_break_the_blocks_of_the_summit(self):
        for key, kind in (("ice", 0x2F), ("stone", 0x30)):
            with self.subTest(key=key):
                machine = next(m for m in machines.ALL if m.key == key)
                overlay, _exe, _handler = self.put(0, machine)
                package = guests.packages(overlay)[0]
                self.assertFalse(guests.deaf(overlay, package))
                self.assertTrue(guests.contacts(guests.program(read(5), 5), 5, (kind,))[2].active)

    def test_a_full_memory_names_what_to_delete(self):
        machine = next(m for m in machines.ALL if m.key == "stone")
        overlay, _exe, _handler = self.put(0, machine)
        self.assertTrue(guests.spans(overlay))
        self.assertIn("- ", guests.no_room(overlay, lambda left: not left))
        self.assertNotIn("\n- ", guests.no_room(read(0), lambda left: False))

    def test_a_change_keeps_whose_code_it_runs(self):
        machine = next(m for m in machines.ALL if m.key == "egg")
        overlay, _exe, handler = self.put(4, machine, chosen=machines.Choice(gift=(5, 512)))
        block = machines.block_of(overlay, handler) - new_npc.BASE
        home = machines._home(overlay, block)
        self.assertTrue(home)
        changed = machines.change(overlay, handler, 1, -900, machine, machines.Choice(gift=(7, 513)))
        self.assertEqual(machines._home(changed, block), home)
        self.assertEqual(machines.choice(changed, handler).gift, (7, 513))
        self.assertEqual(len(guests.packages(changed)), 1)

    def test_what_an_enemy_shoots_can_hit(self):
        """The bullet's kind of contact has to come along, or it flies through Tomba."""
        for key, kinds in machines.TOUCHED.items():
            machine = next(m for m in machines.ALL if m.key == key)
            source = guests.program(read(machine.area), machine.area)
            asked = lambda extra: guests.contacts(
                source, machine.area, (machine.head[2], *extra), (machine.head[1],)
            )[:2]
            with self.subTest(key=key):
                self.assertNotEqual(asked(kinds), asked(()))

    def test_code_of_an_earlier_version_is_not_shared(self):
        machine = next(m for m in machines.ALL if m.key == "toradako")
        overlay, _exe, first = self.put(1, machine)
        self.assertEqual([p.made for p in guests.packages(overlay)], [guests.MADE])
        self.assertTrue(machines.there(overlay, machine))
        host = guests.find_host(overlay) + len(guests.MAGIC)
        old = bytearray(overlay)
        what = host + guests.ENTRY.size - 4
        old[what] &= 0x1F
        package = guests.packages(bytes(old))[0]
        self.assertEqual((package.made, package.area), (0, 5))
        self.assertTrue(guests.deaf(bytes(old), package))
        self.assertFalse(machines.there(bytes(old), machine))
        self.assertIs(machines.read(bytes(old), first), machine)

    def test_old_code_is_replaced_and_the_objects_stay_as_they_were(self):
        machine = next(m for m in machines.ALL if m.key == "toradako")
        overlay, exe, first = self.put(1, machine)
        overlay, exe, _second = self.put(1, machine, overlay, exe, x=5000)
        old = bytearray(overlay)
        old[guests.find_host(old) + len(guests.MAGIC) + guests.ENTRY.size - 4] &= 0x1F
        self.assertEqual(machines.outdated(bytes(old)), [machine])
        looks = machines.ware(machine, None), 0
        new, _exe = machines.renew(bytes(old), exe, lambda m: (1, read(m.area), looks))
        self.assertEqual(machines.outdated(new), [])
        self.assertEqual([p.made for p in guests.packages(new)], [guests.MADE])

        def placed(data):
            return [
                (r.offset, r.position, r.angle, r.slot, machines.choice(data, r.handler))
                for table in placement.find_tables(data)
                for r in table
                if machines.read(data, r.handler) is machine
            ]

        self.assertEqual(len(placed(new)), 2)
        self.assertEqual(placed(new), placed(bytes(old)))

    def test_the_last_one_deleted_frees_the_memory(self):
        machine = next(m for m in machines.ALL if m.key == "toradako")
        overlay, _exe, handler = self.put(1, machine)
        out = bytearray(overlay)
        machines.clear(out, handler)
        self.assertEqual(guests.packages(out), [])
        self.assertIsNone(guests.find_host(out))

    def test_the_crab_does_not_hide_from_a_path_number(self):
        """In its own level it hides while Tomba is on path 10."""
        machine = next(m for m in machines.ALL if m.key == "crab")
        overlay, _exe, _handler = self.put(5, machine)
        package = guests.packages(overlay)[0]
        near = 0
        for at in range(package.start, package.end, 4):
            word = int.from_bytes(overlay[at : at + 4], "little")
            if word >> 26 == 36 and word & 0xFFFF == machines.ROOM & 0xFFFF:
                words = [int.from_bytes(overlay[n : n + 4], "little") for n in range(at - 12, at + 16, 4)]
                self.assertFalse([w for w in words if w & 0xFFE0FFFF == 0x2400000A])
                near += any(w & 0xFFE0FFFF == 0x24007FFF for w in words)
        self.assertEqual(near, 2)

    def test_a_sprite_shot_waits_for_what_it_loads(self):
        goods = guest_look.NONE._replace(frames=8, groups=(1,))
        for each in (8, 16):
            code = guest_look.framed(0x80120000, 0x80121000, 0x80122000, goods, 3, each)
            self.assertEqual(load_delays(code, 0x80120000), [])

    def test_two_kinds_live_side_by_side(self):
        eggs = next(m for m in machines.ALL if m.key == "egg")
        snow = next(m for m in machines.ALL if m.key == "snowball")
        overlay, exe, first = self.put(4, eggs)
        overlay, exe, second = self.put(4, snow, overlay, exe, x=5000)
        overlay, exe, third = self.put(4, eggs, overlay, exe, x=6000)
        packs = guests.packages(overlay)
        self.assertEqual(len(packs), 2)  # the second egg uses the first one's code
        self.assertLessEqual(packs[0].end, packs[1].start)
        self.assertEqual(
            [machines.read(overlay, h).key for h in (first, second, third)], ["egg", "snowball", "egg"]
        )

    def test_a_shift_by_a_register_says_the_count_first(self):
        """sllv rd, count, value here: a save bit is made this way, and turned round every eighth one was lost."""
        word = mips.assemble("sllv t4, t0, t4", 0)
        self.assertEqual((word >> 21 & 31, word >> 16 & 31, word >> 11 & 31, word & 63), (8, 12, 12, 4))

    def test_the_code_of_a_block_waits_for_what_it_loads(self):
        base = new_npc.BASE + new_npc.BLOCKS_AT
        code = machines._code(base, machines.THINGS)
        self.assertLessEqual(len(code), machines.THINGS.rows)
        self.assertEqual(load_delays(code, base), [])

    def test_sounds_and_effects_of_another_area_are_kept_out_of_it(self):
        away = guests._helpers(0x80140000, {}, {})[1]
        home = guests._helpers(0x80140000, {}, {}, True)[1]
        self.assertTrue({guests.PLAY_SOUND, guests.SPAWN_EFFECT} <= set(away))
        self.assertFalse({guests.PLAY_SOUND, guests.SPAWN_EFFECT} & set(home))

    def words(self, overlay):
        package = guests.packages(overlay)[-1]
        return [int.from_bytes(overlay[at : at + 4], "little") for at in range(package.start, package.end, 4)]

    def test_the_anemone_takes_tomba_with_an_action_every_level_lets_go(self):
        """0x18 is another thing in each area: outside the ranch he stayed in it for good."""
        machine = next(m for m in machines.ALL if m.key == "anemone")
        gives = lambda words, action: sum(w >> 21 == 0x120 and w & 0xFFFF == action for w in words)
        away, home = (self.words(self.put(area, machine)[0]) for area in (5, 4))
        self.assertGreater(gives(away, machines.CAPTURED), 1)
        self.assertGreater(gives(away, machines.CAPTURED), gives(home, machines.CAPTURED))

    def test_the_burning_anemone_leaves_its_item_when_it_is_thrown_away(self):
        machine = next(m for m in machines.ALL if m.key == "fire_anemone")
        moved, goods = (lambda address: address), machines.ware(machine, None)
        code, _inner = machines._anemone(0x80140000, machine, moved, goods, 0)
        high, low = machines._halves(0x80140000 + len(code))  # _hands comes right behind
        self.assertIn(
            machines._assemble([f"lui t9, {high:#x}", f"addiu t9, t9, {low}", "jalr ra, t9"], 0x80140000),
            code,
        )

    def test_no_memory_left_is_said(self):
        with self.assertRaises(ValueError):
            overlay, exe = read(6), self.exe
            for n, machine in enumerate(
                m for m in machines.ALL if m.key in ("egg", "snowball", "ap_chest", "anemone", "ice_pig")
            ):
                overlay, exe, _handler = self.put(6, machine, overlay, exe, x=4000 + 700 * n)
            raise AssertionError("everything went in")

    def test_a_machine_too_big_for_its_own_level_leaves_there_what_it_does_not_change(self):
        machine = next(m for m in machines.ALL if m.key == "koma_pig")
        away, home = (guests.packages(self.put(area, machine)[0])[-1] for area in (4, machine.area))
        self.assertLess(home.end - home.start, away.end - away.start - 4000)

    def test_the_later_machines_go_into_another_level_and_their_own(self):
        for key in ("geyser", "flame", "hammer", "ball", "crab", "sea_pig", "bridge", "drum"):
            machine = next(m for m in machines.ALL if m.key == key)
            for area in (1, machine.area):
                with self.subTest(machine=key, area=area):
                    overlay, _exe, handler = self.put(area, machine)
                    self.assertIs(machines.read(overlay, handler), machine)
                    pack = guests.packages(overlay)[-1]
                    self.assertEqual(
                        load_delays(
                            overlay[pack.start + pack.tail : pack.end - 0x100],
                            0x80108F9C + pack.start + pack.tail,
                        ),
                        [],
                    )

    def test_every_koma_pig_goes_into_its_own_level_and_another(self):
        for key in machines.KOMA_PIGS + ("lava_blob",):
            machine = next(m for m in machines.ALL if m.key == key)
            for area in (machine.area, 5):
                with self.subTest(machine=key, area=area):
                    overlay, _exe, handler = self.put(area, machine)
                    self.assertIs(machines.read(overlay, handler), machine)
                    pack = guests.packages(overlay)[-1]
                    self.assertEqual(
                        load_delays(
                            overlay[pack.start + pack.tail : pack.end - 0x100],
                            0x80108F9C + pack.start + pack.tail,
                        ),
                        [],
                    )

    def test_the_tipping_barrel_is_of_the_straight_kind(self):
        machine, overlay = next(m for m in machines.ALL if m.key == "barrel_swing"), read(0)
        kinds = machines.BARREL_KINDS - placement.OVERLAY_BASE
        self.assertEqual(overlay[kinds + machines._slot(overlay, machine)], machine.config)
        word = int.from_bytes(overlay[kinds + 12 + 10 * machine.config :][:2], "little")
        self.assertFalse(word & 8)  # its beam nailed on askew
        self.assertEqual(machines._pack(overlay, machine, 0, 1, machines.Choice())[11], machines.LEVEL)

    def test_what_a_level_has_no_routine_for_is_asked_by_code_of_ours(self):
        """The bridge's level meets what Tomba stands on within a bigger routine."""
        for key in machines.MEETS:
            machine = next(m for m in machines.ALL if m.key == key)
            overlay, _exe, _handler = self.put(1, machine)
            pack, host = guests.packages(overlay)[-1], guests.find_host(overlay)
            entry = guests.ENTRY.unpack_from(
                overlay, host + len(guests.MAGIC) + pack.number * guests.ENTRY.size
            )
            at = entry[2 + guests.Contacts._fields.index("actors")] - placement.OVERLAY_BASE
            self.assertTrue(pack.start + pack.tail < at < pack.end, key)
            self.assertEqual(overlay[at : at + 4], bytes.fromhex("c0ffbd27"), key)  # addiu sp, sp, -0x40
            self.assertFalse(any(entry[n] for n in (2, 4, 5, 6)), key)

    def test_a_level_that_grabs_nothing_by_an_empty_routine_takes_guests(self):
        self.assertTrue(guests.welcome(read(14), self.exe, 14))
        overlay, _exe, _handler = self.put(14, next(m for m in machines.ALL if m.key == "drum"))
        out = bytearray(overlay)
        guests.dismiss(out, 0)
        self.assertEqual(bytes(out[: len(read(14))]).count(b"T2HOSTED"), 0)
        self.assertEqual(guests.own(bytes(out), self.exe, 14), guests.own(read(14), self.exe, 14))

    def test_every_effect_of_another_area_is_kept_out(self):
        away = guests._helpers(0x80140000, {}, {})[1]
        self.assertTrue(
            {
                guests.SPAWN_LOOSE,
                guests.SPAWN_NEAR,
                guests.SPAWN_FLAGGED,
                guests.SPAWN_FLYING,
                guests.SPAWN_HIT,
            }
            <= set(away)
        )

    def test_what_only_its_own_level_has_is_held_as_anything(self):
        """The pull rope and the vine: Tomba stayed in an action no other level lets him out of."""
        for key in ("pull_rope", "vine"):
            machine = next(m for m in machines.ALL if m.key == key)
            code, _inner = machines._around(0x80140000, machine, lambda address: address, None, 0, self.exe)
            words = [int.from_bytes(code[n : n + 4], "little") for n in range(0, len(code), 4)]
            self.assertTrue(
                any(w >> 26 == 40 and w & 0xFFFF == 5 for w in words), key
            )  # his action is written
            self.assertEqual(load_delays(code, 0x80140000), [], key)


@unittest.skipUnless((GAME / "BIN/A06.BIN").exists(), "needs the extracted game")
class GhostGuard(unittest.TestCase):
    def test_the_edit_view_shows_him_where_the_game_would(self):
        """He comes once the three ghosts are caught; no record of the level has him."""
        from gui.level import level_scene

        game_build.use(str(GAME / "MAIN.EXE"))
        scene = level_scene.LevelScene()
        scene.load(
            str(GAME / "CD/TOMBA2.DAT"),
            str(GAME / "CD/TOMBA2.IDX"),
            10,
            overlay_path=str(GAME / "BIN/A06.BIN"),
            exe_path=str(GAME / "MAIN.EXE"),
            fast=True,
        )
        found = [i for i in scene.instances if "TreasureHouseGuard" in i.label]
        self.assertEqual(len(found), 2)
        for guard in found:
            self.assertGreater(len(guard.sources), 1)
            self.assertLess(abs(guard.game_position[0] - 17900), 600)


@unittest.skipUnless(all((RELEASES / n / "MAIN.EXE").exists() for n in FULL), "needs the releases")
class Releases(unittest.TestCase):
    def test_every_full_release_has_every_address_and_takes_guests(self):
        self.addCleanup(game_build.use, str(GAME / "MAIN.EXE"))
        for name in FULL:
            with self.subTest(release=name):
                exe = RELEASES / name / "MAIN.EXE"
                game_build.use(str(exe))
                for module in (machines, guests, guest_look):
                    missing = [k for k in module._BUILD.us if not getattr(module, k)]
                    self.assertEqual(missing, [], module.__name__)
                self.assertIn(game_build.current().name, build_layouts.OVERLAY_SIZES)
                ready = guests.ready(exe.read_bytes())
                self.assertEqual(guests.ready(ready), ready)
                at = (
                    guests.FINDS_TARGET
                    - int.from_bytes(ready[placement.EXE_BASE_AT : placement.EXE_BASE_AT + 4], "little")
                    + placement.EXE_TEXT
                )
                self.assertEqual(
                    ready[at : at + 4], bytes.fromhex("e0ffbd27")
                )  # water finds a flower in every level
                folder = RELEASES / name / "BIN"
                if not (folder / "A05.BIN").exists():
                    folder = RELEASES / name
                if (folder / "A05.BIN").exists():
                    self.assertTrue(guests.welcome((folder / "A05.BIN").read_bytes(), exe.read_bytes(), 5))

    def test_a_guest_takes_the_same_routines_in_every_release(self):
        """The plank took half the ranch along: a table of bytes ran on into one of routines."""
        self.addCleanup(game_build.use, str(GAME / "MAIN.EXE"))
        taken = {}
        for name in FULL:
            exe, folder = RELEASES / name / "MAIN.EXE", RELEASES / name / "BIN"
            folder = folder if (folder / "A04.BIN").exists() else folder.parent
            if not (folder / "A04.BIN").exists():
                continue
            game_build.use(str(exe))
            source, plank = guests.program((folder / "A04.BIN").read_bytes(), 4), next(
                m for m in machines.ALL if m.key == "plank"
            )
            roots, keep, _calls = guests.contacts(source, 4, (plank.head[2],), (plank.head[1],))
            taken[name] = len(source.closure([getattr(machines, plank.routine), *roots], keep).functions)
        self.assertEqual(set(taken.values()), {7}, taken)

    def test_where_tomba_keeps_what_he_hangs_on(self):
        self.addCleanup(game_build.use, str(GAME / "MAIN.EXE"))
        for name in FULL:
            exe = RELEASES / name / "MAIN.EXE"
            game_build.use(str(exe))
            self.assertEqual(
                machines._holds_at(exe.read_bytes()), 0x138 if name == "jp-retail" else 0x158, name
            )


if __name__ == "__main__":
    unittest.main()
