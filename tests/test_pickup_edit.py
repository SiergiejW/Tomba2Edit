import dataclasses
import json
from pathlib import Path
import struct
import tempfile
import unittest

from game.builds import game_build
from game.objects import pickup_edit as edit, pickup_tables, placement as p


def fixture():
    exe = bytearray(edit.US_EXE_SIZE)
    exe[:8] = p.EXE_MAGIC
    struct.pack_into("<I", exe, 0x18, 0x80010000)
    ptr = p.PICKUP_TABLES - 0x80010000 + 0x800
    struct.pack_into("<I", exe, ptr, p.OVERLAY_BASE + 32)
    records = [p.Pickup(i, 0, 32 + i * 16, 10 + i, -20, 30, 0, 5, 0, 4, i, 1, 0, 0) for i in range(2)]
    overlay = b"x" * 32 + b"".join(edit.pack_pickup(r) for r in records) + b"\xff" + b"tail"
    return bytes(exe), overlay, records


class PickupEditTests(unittest.TestCase):
    def setUp(self):
        game_build.use(None)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe, self.overlay, self.records = fixture()
        self.exe_path = self.root / "MAIN.EXE"
        self.exe_path.write_bytes(self.exe)

    def test_growing_preserves_original_bytes_and_retargets_pointer(self):
        new = dataclasses.replace(self.records[-1], index=2, offset=-1, bit=512, x=0, z=0)
        overlay, exe, records = edit.stage_pickups(self.overlay, self.exe, self.records + [new])
        self.assertEqual(overlay[: len(self.overlay)], self.overlay)
        self.exe_path.write_bytes(exe)
        self.assertEqual(p.find_pickups(overlay, self.exe_path)[0][-1].position, (0, -20, 0))
        self.assertEqual(p.find_pickups(overlay, self.exe_path)[0][-1].bit, 512)
        self.assertEqual(records[-1].offset, records[0].offset + 32)
        self.assertEqual(new.offset, -1)

    def test_grown_table_goes_to_the_free_window_not_the_overlay_heap(self):
        # Just past an overlay's file end is its live heap; only
        # WINDOW_START..WINDOW_END is free in every area.
        new = dataclasses.replace(self.records[-1], index=2, offset=-1, bit=512)
        overlay, exe, records = edit.stage_pickups(self.overlay, self.exe, self.records + [new])
        address = p.OVERLAY_BASE + records[0].offset
        self.assertGreaterEqual(address, edit.WINDOW_START)
        self.assertLessEqual(address + edit.TABLE_CAPACITY, edit.WINDOW_END)
        self.assertLessEqual(p.OVERLAY_BASE + len(overlay), edit.WINDOW_END)
        self.assertEqual(
            overlay[len(self.overlay) : records[0].offset], bytes(records[0].offset - len(self.overlay))
        )

    def test_new_records_join_a_table_of_their_own_kind(self):
        chests = [
            dataclasses.replace(r, table=1, alloc=2, type=2, config=0x1004, bit=20 + r.index)
            for r in self.records
        ]
        everything = self.records + chests
        self.assertEqual(edit.new_pickup("crystal", everything, self.exe_path, reward=4).table, 0)
        self.assertEqual(edit.new_pickup("chest", everything, self.exe_path, reward=4).table, 1)
        # A preferred table of the wrong kind is never used.
        self.assertEqual(edit.new_pickup("apple", everything, self.exe_path, reward=0, table=1).table, 0)
        with self.assertRaisesRegex(p.PlacementError, "chest table"):
            edit.new_pickup("chest", self.records, self.exe_path, reward=4)

    def test_second_save_does_not_grow_or_relocate_again(self):
        new = dataclasses.replace(self.records[-1], index=2, offset=-1, bit=512)
        overlay, exe, records = edit.stage_pickups(self.overlay, self.exe, self.records + [new])
        again = edit.stage_pickups(overlay, exe, records)
        self.assertEqual(again[:2], (overlay, exe))

    def test_equal_sized_overlays_never_share_relocated_pointer_addresses(self):
        exe = bytearray(self.exe)
        ptr = p.PICKUP_TABLES - 0x80010000 + 0x800
        struct.pack_into("<I", exe, ptr + 4, p.OVERLAY_BASE + 128)
        overlay_a = self.overlay.ljust(256, b"x")
        records_b = [
            dataclasses.replace(r, table=1, offset=128 + r.index * 16, bit=10 + r.index) for r in self.records
        ]
        overlay_b = b"x" * 128 + b"".join(edit.pack_pickup(r) for r in records_b) + b"\xff"
        overlay_b = overlay_b.ljust(256, b"x")
        added_a = dataclasses.replace(self.records[0], index=2, offset=-1, bit=512)
        a, exe, records_a = edit.stage_pickups(overlay_a, exe, self.records + [added_a])
        added_b = dataclasses.replace(records_b[0], index=2, offset=-1, bit=513)
        b, exe, updated_b = edit.stage_pickups(overlay_b, exe, records_b + [added_b])
        self.assertNotEqual(records_a[0].offset, updated_b[0].offset)
        self.exe_path.write_bytes(exe)
        self.assertEqual([(t[0].table, len(t)) for t in p.find_pickups(a, self.exe_path)], [(0, 3)])
        self.assertEqual([(t[0].table, len(t)) for t in p.find_pickups(b, self.exe_path)], [(1, 3)])
        again_a = dataclasses.replace(added_a, index=3, bit=514)
        a, next_exe, _ = edit.stage_pickups(a, exe, records_a + [again_a])
        self.assertEqual(next_exe[ptr + 4 : ptr + 8], exe[ptr + 4 : ptr + 8])
        self.exe_path.write_bytes(next_exe)
        self.assertEqual([(t[0].table, len(t)) for t in p.find_pickups(a, self.exe_path)], [(0, 4)])
        self.assertEqual([(t[0].table, len(t)) for t in p.find_pickups(b, self.exe_path)], [(1, 3)])

    def test_patches_reward_chest_configuration_and_plane(self):
        changed = dataclasses.replace(
            self.records[0], alloc=2, type=2, reward=3, config=0x1012, plane=27, behaviour=4
        )
        overlay, exe, _ = edit.stage_pickups(self.overlay, self.exe, [changed, self.records[1]])
        read = p._pickup(overlay, changed.offset)
        self.assertEqual((read.reward, read.config, read.plane, read.behaviour), (3, 0x1012, 27, 4))
        self.assertEqual(exe, self.exe)
        self.assertEqual(len(overlay), len(self.overlay))

    def test_new_save_bit_unique_across_other_overlays(self):
        other = self.root / "A01.BIN"
        overlay = p.patch_pickups(self.overlay, [dataclasses.replace(self.records[1], bit=700)])
        other.write_bytes(overlay)
        new = edit.new_pickup("crystal", self.records, self.exe_path, [other], reward=4)
        self.assertEqual(new.bit, 701)

    def test_apple_save_bank_is_separate(self):
        records = self.records + [dataclasses.replace(self.records[0], bit=900)]
        new = edit.new_pickup("apple", records, self.exe_path, reward=0)
        self.assertEqual(new.bit, 512)
        self.assertTrue(new.apple)

    def test_native_manager_capacity_is_enforced(self):
        records = [dataclasses.replace(self.records[0], index=i, bit=i) for i in range(32)]
        with self.assertRaisesRegex(p.PlacementError, "full"):
            edit.new_pickup("crystal", records, self.exe_path, reward=4)

    def test_no_existing_table_cannot_claim_new_spawn(self):
        with self.assertRaisesRegex(p.PlacementError, "spawn code"):
            edit.new_pickup("crystal", [], self.exe_path, reward=4)

    def test_duplicate_bits_and_overflow_rejected(self):
        bad = dataclasses.replace(self.records[1], bit=0)
        with self.assertRaisesRegex(p.PlacementError, "share"):
            edit.stage_pickups(self.overlay, self.exe, [self.records[0], bad])
        with self.assertRaises(p.PlacementError):
            edit.pack_pickup(dataclasses.replace(bad, x=32768))

    def test_existing_only_patch_refuses_unstaged_addition(self):
        with self.assertRaisesRegex(p.PlacementError, "MAIN.EXE"):
            p.patch_pickups(self.overlay, [dataclasses.replace(self.records[0], offset=-1)])

    def test_interior_loose_pickups_rejected(self):
        with self.assertRaisesRegex(p.PlacementError, "chests only"):
            edit.new_pickup("apple", self.records, self.exe_path, reward=0, interior=2)

    def custom_fixture(self):
        exe = bytearray(self.exe)
        for hi_at, hi, lo_at, lo in edit.REWARD_REFS:
            struct.pack_into("<I", exe, edit._word_at(exe, hi_at), hi)
            struct.pack_into("<I", exe, edit._word_at(exe, lo_at), lo)
        native_at = edit.pickup_art.REWARD_TABLE - 0x80010000 + 0x800
        for n in range(edit.NATIVE_REWARDS):
            edit.pickup_art.REWARD.pack_into(exe, native_at + n * 8, 190, 0, 32, 32, 92)
        self.exe_path.write_bytes(exe)
        paths = []
        for c in "0123456789ABCDEFGHIJKL":
            path = self.root / f"A0{c}.BIN"
            path.write_bytes(self.overlay)
            paths.append(path)
        return bytes(exe), paths

    def test_custom_red_key_grants_exact_item_and_stages_all_overlays(self):
        exe, paths = self.custom_fixture()
        bundle = edit.ensure_custom_rewards(self.exe_path, paths, item_ids=(29, 3))
        self.assertEqual(len(bundle.files), 23)
        patched_exe = bundle.files[str(self.exe_path)]
        self.assertEqual(bundle.item_rewards, {29: 51, 3: 52})
        self.assertEqual(game_build.header_digest(patched_exe), game_build.header_digest(exe))
        # MAIN.EXE keeps its retail size: anything it loads past its own
        # image lands on live memory.
        self.assertEqual(len(patched_exe), len(exe))
        self.assertEqual(patched_exe[: 0x1C + 4], exe[: 0x1C + 4])
        # Preparing a multi-file transaction itself never modifies a source.
        self.assertEqual(self.exe_path.read_bytes(), exe)
        for path in paths:
            data = bundle.files[str(path)]
            self.assertEqual(data[: len(self.overlay)], self.overlay)
            self.assertEqual(edit.custom_reward_records(patched_exe, data)[51][-1], 29)
            # Below the resident System chunk at 0x80158000.
            self.assertLessEqual(p.OVERLAY_BASE + len(data), edit.WINDOW_END)
            self.assertEqual(path.read_bytes(), self.overlay)
        native_at = edit.pickup_art.REWARD_TABLE - 0x80010000 + 0x800
        self.assertEqual(
            exe[native_at : native_at + 51 * 8],
            bundle.files[str(paths[0])][edit.CUSTOM_OFFSET : edit.CUSTOM_OFFSET + 51 * 8],
        )

    def test_custom_preparation_is_idempotent_and_preserves_existing_mapping(self):
        _, paths = self.custom_fixture()
        first = edit.ensure_custom_rewards(self.exe_path, paths)
        for path, data in first.files.items():
            Path(path).write_bytes(data)
        second = edit.ensure_custom_rewards(self.exe_path, paths)
        self.assertEqual(first, second)

    def test_custom_preparation_requires_all_overlays_and_exact_instructions(self):
        _, paths = self.custom_fixture()
        with self.assertRaisesRegex(p.PlacementError, "22"):
            edit.ensure_custom_rewards(self.exe_path, paths[:-1])
        data = bytearray(self.exe_path.read_bytes())
        data[edit._word_at(data, edit.REWARD_REFS[0][0])] ^= 1
        self.exe_path.write_bytes(data)
        with self.assertRaisesRegex(p.PlacementError, "not recognised"):
            edit.ensure_custom_rewards(self.exe_path, paths)

    def test_quest_components_cannot_be_misrepresented_as_generic_item_grants(self):
        _, paths = self.custom_fixture()
        with self.assertRaisesRegex(p.PlacementError, "scripted actor"):
            edit.ensure_custom_rewards(self.exe_path, paths, item_ids=(0xA0,))

    def test_foreign_data_in_the_window_is_not_overwritten(self):
        _, paths = self.custom_fixture()
        data = bytearray(paths[3].read_bytes())
        data.extend(bytes(edit.CUSTOM_OFFSET + 8 - len(data)))
        data[edit.CUSTOM_OFFSET : edit.CUSTOM_OFFSET + 8] = b"foreign!"
        paths[3].write_bytes(data)
        with self.assertRaisesRegex(p.PlacementError, "already occupies"):
            edit.ensure_custom_rewards(self.exe_path, paths)

    def legacy_fixture(self):
        """The first, crashing layout: overlays padded to +0x70000 with a
        V1 table, MAIN.EXE grown to carry a copy, and table 0 grown and
        appended in A00 after that."""
        exe, paths = self.custom_fixture()
        exe = bytearray(exe)
        table = self.custom_rows(exe, "A01")
        for hi_at, hi, lo_at, lo in edit.REWARD_REFS:
            new_hi, new_lo = edit._legacy_ref_words(hi, lo)
            struct.pack_into("<I", exe, edit._word_at(exe, hi_at), new_hi)
            struct.pack_into("<I", exe, edit._word_at(exe, lo_at), new_lo)
        resident = p.OVERLAY_BASE + edit.LEGACY_OFFSET - 0x80010000 + 0x800
        end = resident + len(table) + len(edit.LEGACY_TAG)
        exe.extend(bytes(((end + 0x7FF) & ~0x7FF) - len(exe)))
        exe[resident:end] = table + edit.LEGACY_TAG
        struct.pack_into("<I", exe, 0x1C, len(exe) - 0x800)
        added = dataclasses.replace(self.records[0], index=2, offset=-1, bit=512, x=77)
        rows = b"".join(edit.pack_pickup(r) for r in self.records + [added]) + b"\xff"
        moved_at = (edit.LEGACY_TAG_AT + len(edit.LEGACY_TAG) + 3) & ~3
        ptr = p.PICKUP_TABLES - 0x80010000 + 0x800
        struct.pack_into("<I", exe, ptr, p.OVERLAY_BASE + moved_at)
        self.exe_path.write_bytes(exe)
        for path in paths:
            data = bytearray(path.read_bytes())
            data.extend(bytes(edit.LEGACY_TAG_AT + len(edit.LEGACY_TAG) - len(data)))
            data[edit.LEGACY_OFFSET : edit.LEGACY_TAG_AT] = table
            data[edit.LEGACY_TAG_AT : edit.LEGACY_TAG_AT + len(edit.LEGACY_TAG)] = edit.LEGACY_TAG
            if path.name == "A00.BIN":
                data.extend(bytes(moved_at - len(data)))
                data.extend(rows)
            path.write_bytes(data)
        return table, paths

    @staticmethod
    def custom_rows(exe, name):
        """A Red Key custom table as `name` draws it."""
        at = edit.pickup_art.REWARD_TABLE - 0x80010000 + 0x800
        native = bytes(exe[at : at + edit.NATIVE_REWARDS * 8])
        template = edit.pickup_art.REWARD.unpack_from(native, 13 * 8)
        return edit.custom_table(native, {29: 51}, name, template)

    def test_legacy_layout_is_repaired_into_the_window(self):
        _, paths = self.legacy_fixture()
        files = edit.repair_legacy_layout(self.exe_path, paths)
        exe = files[str(self.exe_path)]
        self.assertEqual(len(exe), edit.US_EXE_SIZE)
        self.assertEqual(struct.unpack_from("<I", exe, 0x1C)[0], edit.US_EXE_SIZE - 0x800)
        self.assertTrue(edit.custom_rewards_supported(exe))
        for path in paths:
            data = files[str(path)]
            self.assertLessEqual(p.OVERLAY_BASE + len(data), edit.WINDOW_END)
            self.assertEqual(data[edit.CUSTOM_OFFSET : edit.CUSTOM_TAG_AT], self.custom_rows(exe, path.stem))
            self.assertNotIn(edit.LEGACY_TAG, data)
        for path, data in files.items():
            Path(path).write_bytes(data)
        a00 = [x for x in paths if x.name == "A00.BIN"][0]
        rows = p.find_pickups(a00.read_bytes(), self.exe_path)
        self.assertEqual([(len(t), t[-1].x, t[-1].bit) for t in rows], [(3, 77, 512)])
        self.assertGreaterEqual(p.OVERLAY_BASE + rows[0][0].offset, edit.WINDOW_START)
        # Once repaired there is nothing left to do.
        self.assertEqual(edit.repair_legacy_layout(self.exe_path, paths), {})

    def test_repair_refuses_unrecognised_data(self):
        _, paths = self.legacy_fixture()
        data = bytearray(paths[5].read_bytes())
        data[edit.US_OVERLAY_SIZES[paths[5].stem] + 4] = 0x55
        paths[5].write_bytes(data)
        with self.assertRaisesRegex(p.PlacementError, "unknown data"):
            edit.repair_legacy_layout(self.exe_path, paths)

    def test_untouched_project_needs_no_repair(self):
        _, paths = self.custom_fixture()
        self.assertEqual(edit.repair_legacy_layout(self.exe_path, paths), {})

    def test_red_key_uses_fishermens_own_sprite_only_in_fishermen(self):
        _, paths = self.custom_fixture()
        bundle = edit.ensure_custom_rewards(self.exe_path, paths)
        exe = bundle.files[str(self.exe_path)]
        a00 = edit.custom_reward_records(exe, bundle.files[str(paths[0])])[51]
        a01 = edit.custom_reward_records(exe, bundle.files[str(paths[1])])[51]
        self.assertEqual(a00[:2], (2, edit.pickup_art.AREA_BANK))
        self.assertNotEqual(a01[1] & 0x7FFF, edit.pickup_art.AREA_BANK)
        self.assertEqual(a00[-1], a01[-1])

    def test_old_shared_icon_tables_are_refreshed_with_area_art(self):
        _, paths = self.custom_fixture()
        bundle = edit.ensure_custom_rewards(self.exe_path, paths)
        for path, data in bundle.files.items():
            Path(path).write_bytes(data)
        self.assertEqual(edit.refresh_custom_presentation(self.exe_path, paths), {})
        # What the first window layout wrote: the shared icon everywhere.
        paths[0].write_bytes(paths[1].read_bytes())
        fixed = edit.refresh_custom_presentation(self.exe_path, paths)
        self.assertEqual(list(fixed), [str(paths[0])])
        self.assertEqual(fixed[str(paths[0])], bundle.files[str(paths[0])])


RETAIL = Path(__file__).resolve().parents[1] / "tomba2"


@unittest.skipUnless((RETAIL / "MAIN.EXE").is_file(), "Local US retail files not present")
class RetailNativePickupTests(unittest.TestCase):
    def test_window_is_past_every_overlay_and_below_the_resident_chunk(self):
        for source in (RETAIL / "BIN").glob("A0*.BIN"):
            size = source.stat().st_size
            self.assertEqual(size, edit.US_OVERLAY_SIZES[source.stem])
            self.assertLessEqual(p.OVERLAY_BASE + size, edit.WINDOW_START)
        # The resident System chunk (shared pickup sprites, chest models)
        # loads at 0x80158000 and stays for the whole game.
        self.assertLessEqual(edit.WINDOW_END, 0x80158000)
        self.assertEqual((RETAIL / "MAIN.EXE").stat().st_size, edit.US_EXE_SIZE)

    def test_custom_red_key_runs_native_initializer_and_inventory_grant_from_boot(self):
        """Run the edited MIPS code, not a Python model of the item grant."""
        from psx.cpu import CPU

        game_build.use(None)
        symbols = json.loads((RETAIL.parent / "decomp" / "symbols_us.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe_path = root / "MAIN.EXE"
            exe_path.write_bytes((RETAIL / "MAIN.EXE").read_bytes())
            paths = []
            for source in (RETAIL / "BIN").glob("A*.BIN"):
                path = root / source.name
                path.write_bytes(source.read_bytes())
                paths.append(path)
            bundle = edit.ensure_custom_rewards(exe_path, paths)
            a00 = bundle.files[str(root / "A00.BIN")]
        cpu = CPU()
        # The table rides in the area overlay, the only time a pickup
        # actor (its every reader) exists.
        exe = bundle.files[str(exe_path)]
        self.assertEqual(len(exe), edit.US_EXE_SIZE)
        cpu.mem.load(struct.unpack_from("<I", exe, 0x18)[0], exe[0x800:])
        cpu.mem.load(p.OVERLAY_BASE, a00)
        actor = 0x801E0000
        cpu.mem.write(actor + 3, 1, bundle.item_rewards[29])
        cpu.mem.write(0x800E7FEE, 2, 4)  # Current HP: pickup grants require a living Tomba.
        cpu.call(
            symbols["f_InitializeSpriteGroundPickupFromRewardSelector"][1],
            (actor,),
            budget=10000,
            sp=0x801FFF00,
        )
        self.assertEqual(cpu.mem.read(actor + 0x68, 2), 29)
        self.assertEqual(cpu.mem.read(actor + 0x80, 2), 32)
        messages = []
        cpu.hooks[symbols["f_QueueItemMessage"][1]] = lambda c: messages.append((c.r[4], c.r[5])) or 0
        cpu.hooks[symbols["f_SpawnTransientEffect"][1]] = lambda c: 0
        cpu.hooks[symbols["f_PlaySoundEffect"][1]] = lambda c: 0
        result = cpu.call(symbols["f_GrantNonGemPickupReward"][1], (actor,), budget=100000, sp=0x801FFF00)
        self.assertEqual(result, 1)
        self.assertEqual(cpu.mem.read(0x800BFAB4 + 29, 1), 1)
        self.assertEqual(messages, [(29, 2)])
        self.assertEqual(cpu.mem.unmapped, 0)

    def test_custom_red_key_in_fishermen_draws_its_ground_sprite(self):
        game_build.use(None)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe_path = root / "MAIN.EXE"
            exe_path.write_bytes((RETAIL / "MAIN.EXE").read_bytes())
            paths = []
            for source in (RETAIL / "BIN").glob("A*.BIN"):
                path = root / source.name
                path.write_bytes(source.read_bytes())
                paths.append(path)
            bundle = edit.ensure_custom_rewards(exe_path, paths)
            exe_path.write_bytes(bundle.files[str(exe_path)])
            reward = bundle.item_rewards[29]
            art = edit.pickup_art.reward_art(exe_path, overlay=bundle.files[str(root / "A00.BIN")], area=0)[
                reward
            ]
        self.assertEqual([f.frame for f in art.frames], [9])
        self.assertFalse(art.resident)


GAME = Path(__file__).resolve().parents[1] / "tomba2"


@unittest.skipUnless((GAME / "BIN/A09.BIN").is_file(), "Local US disc required")
class ExtraTableTests(unittest.TestCase):
    """Tables a level gets when it has none of a kind, or no room in its own."""

    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        self.addCleanup(game_build.use, None)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.exe = self.root / "MAIN.EXE"
        self.exe.write_bytes((GAME / "MAIN.EXE").read_bytes())

    def filled(self, letter, each=1):
        """The overlay of an area with `each` more items of every category."""
        area, path = "0123456789ABCDEFGHIJKL".index(letter), self.root / f"A0{letter}.BIN"
        path.write_bytes((GAME / f"BIN/A0{letter}.BIN").read_bytes())
        records = p.load_pickups(path, self.exe)
        for category in ("chest", "crystal", "apple"):
            for n in range(each):
                records.append(
                    edit.new_pickup(
                        category, records, self.exe, [path], position=(n, 0, 5), overlay_path=path, area=area
                    )
                )
        overlay, exe, done = edit.stage_pickups(path.read_bytes(), self.exe.read_bytes(), records, area)
        path.write_bytes(overlay)
        self.exe.write_bytes(exe)
        return area, path, done

    def test_every_kind_of_area_takes_more_than_its_tables_hold(self):
        for letter in "0379GL":  # its tables get full; no objects at all; chests only; none; one chest; six sections
            with self.subTest(letter):
                self.exe.write_bytes((GAME / "MAIN.EXE").read_bytes())
                objects = len(p.load_placements(GAME / f"BIN/A0{letter}.BIN", self.exe, "0123456789ABCDEFGHIJKL".index(letter)))
                area, path, done = self.filled(letter, 34)
                key = lambda r: (r.table, r.index, r.offset, r.x, r.bit)
                found = p.load_pickups(path, self.exe)
                self.assertEqual(sorted(map(key, found)), sorted(map(key, done)))
                self.assertLessEqual(max(r.index for r in found), 31)
                self.assertEqual(len(p.load_placements(path, self.exe, area)), objects)  # their starts are not shown
                self.assertGreater(len({r.table for r in found if r.table >= p.PICKUP_TABLE_COUNT}), 1)
                again = edit.stage_pickups(path.read_bytes(), self.exe.read_bytes(), found, area)
                self.assertEqual(again[:2], (path.read_bytes(), self.exe.read_bytes()))

    def test_the_games_own_code_reads_them(self):
        from game.levels import new_levels
        from psx.cpu import CPU

        _area, path, done = self.filled("9", 3)
        overlay, exe = path.read_bytes(), self.exe.read_bytes()
        cpu, made = CPU(), []
        cpu.mem.load(0x80010000, exe[0x800:])
        cpu.mem.load(p.OVERLAY_BASE, overlay)

        def allocate(state):
            made.append(0x801F1000 + 0x200 * len(made))
            return made[-1]

        cpu.hooks[game_build.here(0x80072DDC)] = allocate  # f_AllocateActor
        cpu.hooks[new_levels.DESTROY] = lambda state: 0
        word = p.PICKUP_TABLES + 4 * new_levels.SELECTOR
        before, actor = cpu.mem.read(word, 4), 0x801F0000
        for start, kind in pickup_tables.blocks(overlay).values():
            cpu.mem.load(actor, bytes(0x200))
            made.clear()
            cpu.call(p.OVERLAY_BASE + start + pickup_tables.CODE_AT, (actor,), sp=0x801FFF00)
            self.assertEqual(cpu.mem.read(word, 4), before)
            if kind == "chest":
                rows = [r for r in done if r.chest]
                self.assertEqual([cpu.mem.read(a + 0x2E, 2) for a in made], [r.x for r in rows])
            else:
                self.assertEqual(cpu.mem.read(actor + 0x6C, 4), p.OVERLAY_BASE + start + pickup_tables.TABLE_AT)

    def test_an_emptied_one_is_used_again(self):
        from game.objects import removal

        area, path, done = self.filled("9")
        chest = next(r for r in done if r.chest)
        path.write_bytes(removal.pickup(path.read_bytes(), self.exe.read_bytes(), chest))
        left = p.load_pickups(path, self.exe)
        self.assertEqual(len(left), 2)
        again = edit.new_pickup("chest", left, self.exe, [path], overlay_path=path, area=area)
        self.assertEqual(again.table, chest.table)
        _overlay, exe, _records = edit.stage_pickups(path.read_bytes(), self.exe.read_bytes(), left + [again], area)
        self.assertEqual(exe, self.exe.read_bytes())


if __name__ == "__main__":
    unittest.main()
