import struct
import unittest
from pathlib import Path
from game.builds import game_build
from game.events import event_script as e
from psx.cpu import CPU

ROOT = Path(__file__).resolve().parents[1]


class ScriptTests(unittest.TestCase):
    def test_roundtrip_and_branch_relocation(self):
        base = 0x80120000
        data = struct.pack('<HhhhI I', 0x4005, 2, 0, 0, 0, base + 24)
        data += struct.pack('<Hhhh', 0x8005, 0, 0, 0) * 2

        def read(at, n):
            if at < base or at + n > base + len(data):
                raise ValueError('outside')
            return data[at - base : at - base + n]

        nodes = e.read_graph(read, base)
        self.assertEqual(e.compile_graph(nodes, base), data)
        moved = e.compile_graph(nodes, base + 0x100)
        self.assertEqual(struct.unpack_from('<I', moved, 12)[0], base + 0x100 + 24)

    def test_insert_redirects_conditional_edges(self):
        c = e.Command(100, struct.pack('<Hhhh', 5, 1, 0, 0), [(108, None)])
        end = e.Command(108, struct.pack('<Hhhh', 0x8005, 0, 0, 0))
        nodes = [c, end]
        e.insert_before(nodes, 1, 5, (10, 0, 0))
        out = e.compile_graph(nodes, 0x80120000)
        self.assertEqual(len(out), 24)
        self.assertEqual(struct.unpack_from('<h', out, 10)[0], 10)

    def test_invalid_callback_and_missing_edges_rejected(self):
        with self.assertRaises(ValueError):
            e.read_graph(lambda at, n: bytes([255]) * n, 0)
        with self.assertRaises(ValueError):
            e.compile_graph([e.Command(1, bytes(8), [(9, None)])], 100)

    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_retail_discovery_rebind_and_native_wait_execution(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        bindings = e.discover(exe, overlay, 0x8011A928)
        self.assertGreater(len(bindings), 0)
        binding = next(b for b in bindings if b.script == 0x80148680)
        nodes = e.read_graph(e.reader(exe, overlay), binding.script)
        start = nodes[0].address
        self.assertEqual(
            e.compile_graph(nodes, start), e.reader(exe, overlay)(start, sum(len(n.raw) for n in nodes))
        )
        # Execute a compiled, inserted wait through the actual retail VM.
        commands = [e.Command(1, struct.pack('<Hhhh', 0x8005, 0, 0, 0))]
        e.insert_before(commands, 0, 5, (2, 0, 0))
        patched = e.stage(exe, overlay, binding, commands)
        hi = struct.unpack_from('<I', patched, binding.hi_at - e.BASE)[0] & 0xFFFF
        lo = struct.unpack_from('<h', patched, binding.lo_at - e.BASE)[0]
        pointer = (hi << 16) + lo
        cpu = CPU()
        cpu.mem.load(struct.unpack_from('<I', exe, 24)[0], exe[2048:])
        cpu.mem.load(e.BASE, patched)
        actor = 0x801E0000
        cpu.call(e.LOAD_SCRIPT, (actor, pointer), sp=0x801FF000)
        cpu.mem.write(actor + 0x70, 1, 2)
        ticks = 0
        while cpu.mem.read(actor + 0x70, 1) != 255 and ticks < 10:
            cpu.call(0x80041098, (actor,), sp=0x801FF000)
            ticks += 1
        self.assertEqual(ticks, 3)
        self.assertEqual(cpu.mem.read(actor + 0x70, 1), 255)
        self.assertEqual(cpu.mem.unmapped, 0)
        # Edited scripts go to the event region, never the reward table.
        self.assertGreaterEqual(pointer, e.EVENT_START)
        self.assertEqual(
            patched[e.pickup_edit.CUSTOM_OFFSET : e.pickup_edit.TABLES_OFFSET],
            bytes(e.pickup_edit.TABLES_OFFSET - e.pickup_edit.CUSTOM_OFFSET),
        )
        # Re-editing the same page reuses its slot instead of leaking.
        again = [b for b in e.discover(exe, patched, 0x8011A928) if b.lo_at == binding.lo_at][0]
        self.assertEqual(again.script, pointer)
        twice = e.stage(exe, patched, again, commands)
        self.assertEqual(len(twice), len(patched))

    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_discovery_follows_jump_tables_and_merged_paths(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        windmill = {b.script for b in e.discover(exe, overlay, 0x8011A928)}
        # Behind the handler's state jump table.
        self.assertIn(0x80148680, windmill)
        self.assertIn(0x80148884, windmill)
        kainen = {b.script for b in e.discover(exe, overlay, 0x8011D578)}
        self.assertGreaterEqual(len(kainen), 9)
        for b in e.discover(exe, overlay, 0x8011D578):
            for c in e.read_graph(e.reader(exe, overlay), b.script):
                self.assertTrue(e.summary(c))


class NpcSpecificPageTests(unittest.TestCase):
    """A page given to one scene-record variant: a stub in front of the loader call."""

    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_stub_hands_one_variant_its_own_copy_and_leaves_the_rest(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        handler = 0x8011A928
        binding = next(
            b for b in e.discover(exe, overlay, handler) if b.script == 0x80148680 and b.register == 5
        )
        nodes = e.read_graph(e.reader(exe, overlay), binding.script)
        commands = [e.Command(1, struct.pack('<Hhhh', 0x8005, 0, 0, 0))]
        e.insert_before(commands, 0, 5, (2, 0, 0))  # a page of its own: wait, then end
        patched = e.specialise(exe, overlay, binding, commands, 5)
        found = e.discover(exe, patched, handler)
        mine = next(b for b in found if b.variant == 5)
        original = next(b for b in found if b.variant is None and b.lo_at == binding.lo_at)
        self.assertEqual(original.script, binding.script)  # the handler's own page is untouched
        self.assertEqual([tests[0]['value'] for tests in original.overridden], [5])
        self.assertGreaterEqual(mine.script, e.EVENT_START)
        # Run the call: the retail loader loads the copy for variant 5 and the original for the rest.
        cpu = CPU()
        cpu.mem.load(struct.unpack_from('<I', exe, 24)[0], exe[2048:])
        cpu.mem.load(e.BASE, patched)
        jal = struct.unpack_from('<I', patched, binding.caller - e.BASE)[0]
        stub = ((jal & 0x3FFFFFF) << 2) | 0x80000000
        for variant, expected in ((5, mine.script), (6, binding.script), (0, binding.script)):
            actor = 0x801E0000 + variant * 0x200
            cpu.mem.write(actor + 3, 1, variant)
            cpu.call(stub, (actor, binding.script), sp=0x801FF000)
            self.assertEqual(cpu.mem.read(actor + 0x6C, 4), expected, variant)
        self.assertEqual(cpu.mem.unmapped, 0)
        # The copy edits like any page; a second variant chains in front; each can be taken back out.
        again = e.stage(exe, patched, mine, commands)
        self.assertEqual(len(again), len(patched))
        both = e.specialise(exe, patched, original, commands, 7)
        self.assertEqual({b.variant for b in e.discover(exe, both, handler) if b.variant is not None}, {5, 7})
        with self.assertRaises(ValueError):
            e.specialise(exe, patched, original, commands, 5)
        unchained = e.unspecialise(
            exe, both, next(b for b in e.discover(exe, both, handler) if b.variant == 7)
        )
        self.assertEqual(
            {b.variant for b in e.discover(exe, unchained, handler) if b.variant is not None}, {5}
        )
        restored = e.unspecialise(
            exe, unchained, next(b for b in e.discover(exe, unchained, handler) if b.variant == 5)
        )
        self.assertEqual([b.variant for b in e.discover(exe, restored, handler) if b.variant is not None], [])
        self.assertEqual(
            struct.unpack_from('<I', restored, binding.caller - e.BASE)[0],
            struct.unpack_from('<I', overlay, binding.caller - e.BASE)[0],
        )
        self.assertEqual(restored[e.EVENT_START - e.BASE :].strip(b'\0'), b'')


class ConditionalPageTests(unittest.TestCase):
    """A page that runs only when Tomba has an item, an event is in a state, ... - else the old page."""

    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_item_event_and_variant_tests_choose_the_copy_or_the_original(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        handler = 0x8011A928
        binding = next(
            b for b in e.discover(exe, overlay, handler) if b.script == 0x80148680 and b.register == 5
        )
        commands = [e.Command(1, struct.pack('<Hhhh', 0x8005, 0, 0, 0))]
        e.insert_before(commands, 0, 5, (2, 0, 0))
        item = dict(kind='item', index=49, op='ge', value=2)
        event = dict(kind='event', index=5, op='eq', value=255)
        patched = e.specialise(
            exe, overlay, binding, commands, [item, event, dict(kind='variant', index=0, op='eq', value=3)]
        )
        mine = next(b for b in e.discover(exe, patched, handler) if b.tests)
        self.assertEqual([t['kind'] for t in mine.tests], ['item', 'event', 'variant'])
        self.assertEqual(mine.variant, 3)
        self.assertEqual(
            e.test_text(item),
            (
                'Tomba has at least 2 × “Rock Crab”'
                if e._names['items'].get(49)
                else 'Tomba has at least 2 × item 49'
            ),
        )
        cpu = CPU()
        cpu.mem.load(struct.unpack_from('<I', exe, 24)[0], exe[2048:])
        cpu.mem.load(e.BASE, patched)
        jal = struct.unpack_from('<I', patched, binding.caller - e.BASE)[0]
        stub = ((jal & 0x3FFFFFF) << 2) | 0x80000000
        n = 0
        for count, state, variant, want_copy in (
            (2, 255, 3, True),
            (9, 255, 3, True),
            (1, 255, 3, False),
            (2, 254, 3, False),
            (2, 255, 4, False),
            (0, 0, 0, False),
        ):
            n += 1
            actor = 0x801E0000 + n * 0x200
            cpu.mem.write(e.INVENTORY + 49, 1, count)
            cpu.mem.write(e.EVENT_STATES + 5, 1, state)
            cpu.mem.write(actor + 3, 1, variant)
            cpu.call(stub, (actor, binding.script), sp=0x801FF000)
            self.assertEqual(
                cpu.mem.read(actor + 0x6C, 4),
                mine.script if want_copy else binding.script,
                (count, state, variant),
            )
        self.assertEqual(cpu.mem.unmapped, 0)
        for op, value, count, expected in (
            ('le', 0, 0, True),
            ('le', 0, 1, False),
            ('ne', 2, 2, False),
            ('ne', 2, 3, True),
            ('eq', 4, 4, True),
        ):
            lone = e.specialise(
                exe, overlay, binding, commands, [dict(kind='item', index=49, op=op, value=value)]
            )
            cpu = CPU()
            cpu.mem.load(struct.unpack_from('<I', exe, 24)[0], exe[2048:])
            cpu.mem.load(e.BASE, lone)
            at = ((struct.unpack_from('<I', lone, binding.caller - e.BASE)[0] & 0x3FFFFFF) << 2) | 0x80000000
            cpu.mem.write(e.INVENTORY + 49, 1, count)
            actor = 0x801E0000
            cpu.call(at, (actor, binding.script), sp=0x801FF000)
            copy = next(b for b in e.discover(exe, lone, handler) if b.tests).script
            self.assertEqual(
                cpu.mem.read(actor + 0x6C, 4), copy if expected else binding.script, (op, value, count)
            )
        self.assertEqual(
            e.tests_else_text([item]),
            (
                'Tomba has at most 1 × “Rock Crab”'
                if e._names['items'].get(49)
                else 'Tomba has at most 1 × item 49'
            ),
        )
        self.assertTrue(e.tests_else_text([item, event]).startswith('unless '))
        # Taking it out again restores the area file exactly.
        restored = e.unspecialise(exe, patched, mine)
        self.assertEqual(restored[: len(overlay)], overlay)  # the area file as it was ...
        self.assertEqual(restored[len(overlay) :].strip(bytes(1)), b'')  # ... and nothing left in the padding
        self.assertEqual(restored[e.EVENT_START - e.BASE :].strip(b'\0'), b'')


class ChangeConditionsTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_changing_a_pages_conditions_puts_it_back_as_the_new_ones_and_unwinds_cleanly(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        handler = 0x8011A928
        binding = next(
            b for b in e.discover(exe, overlay, handler) if b.script == 0x80148680 and b.register == 5
        )
        commands = [e.Command(1, struct.pack('<Hhhh', 0x8005, 0, 0, 0))]
        first = [dict(kind='item', index=49, op='ge', value=2)]
        second = [
            dict(kind='event', index=5, op='eq', value=255),
            dict(kind='variant', index=0, op='eq', value=3),
        ]
        patched = e.specialise(exe, overlay, binding, commands, first)
        mine = next(b for b in e.discover(exe, patched, handler) if b.tests)
        changed = e.respecialise(exe, patched, handler, mine, commands, second)
        now = [b for b in e.discover(exe, changed, handler) if b.tests]
        self.assertEqual(len(now), 1)
        self.assertTrue(e._same_tests(list(now[0].tests), second))
        restored = e.unspecialise(exe, changed, now[0])
        self.assertEqual(restored[: len(overlay)], overlay)
        self.assertEqual(restored[e.EVENT_START - e.BASE :].strip(b'\0'), b'')


_APP = None


class ConditionDialogTests(unittest.TestCase):
    def test_each_kind_of_condition_survives_the_dialog_unchanged(self):
        import os

        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PyQt6.QtWidgets import QApplication

        global _APP
        _APP = QApplication.instance() or QApplication([])
        from gui.level.events.event_dialogs import ConditionEditDialog

        for test in (
            dict(kind='item', index=49, op='ge', value=2),
            dict(kind='item', index=49, op='eq', value=0),
            dict(kind='item', index=7, op='le', value=3),
            dict(kind='event', index=5, op='eq', value=255),
            dict(kind='event', index=5, op='ne', value=0),
            dict(kind='event', index=9, op='ge', value=4),
            dict(kind='progress', index=142, op='ne', value=129),
            dict(kind='variant', index=0, op='eq', value=3),
            dict(kind='used', index=0, op='eq', value=99),
            dict(kind='used', index=0, op='ne', value=99),
            dict(kind='contact', index=0, op='eq', value=2),
        ):
            self.assertEqual(ConditionEditDialog(None, test).test, test, test)


class ItemScanTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_the_scan_finds_the_items_a_known_handler_touches(self):
        from game.native_code import item_scan

        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        found = item_scan.scan_handler(exe, overlay, 0x8011D578, item_scan._symbols('A00'))
        self.assertEqual(found['has'], {99})  # Kainen checks for the Water Bucket
        found = item_scan.scan_handler(exe, overlay, 0x80119A9C, item_scan._symbols('A00'))
        self.assertEqual(found['takes'], {42})  # the Golden Crab dialogue takes the crab
        found = item_scan.scan_handler(exe, overlay, 0x80116F64, item_scan._symbols('A00'))
        self.assertEqual(found['used'], {99})  # Kainen's house answers the Water Bucket
        town = (ROOT / 'tomba2/BIN/A02.BIN').read_bytes()
        found = item_scan.scan_handler(exe, town, 0x80122030, item_scan._symbols('A02'))
        self.assertIn((119, 126), found['used_ranges'])  # a jump table over used - 119, eight cases
        found = item_scan.scan_handler(exe, town, 0x8011C52C, item_scan._symbols('A02'))
        self.assertTrue(found['spawns_used'])  # Starving Charles hands the used id to the pickup spawner
        self.assertIn(0x8011C52C, item_scan.scene_handlers(town))  # a scene-table NPC with no name
        circus = (ROOT / 'tomba2/BIN/A07.BIN').read_bytes()
        found = item_scan.scan_handler(exe, circus, 0x8012A018, item_scan._symbols('A07'))
        self.assertEqual(found['used_ranges'], {(64, 68)})  # the Tiny Pig takes the five tiny pig items
        mine = (ROOT / 'tomba2/BIN/A01.BIN').read_bytes()
        found = item_scan.scan_handler(exe, mine, 0x8011FD84, item_scan._symbols('A01'))
        self.assertEqual(found['used'], {98, 99, 101, 160})  # the thirsty miner (A01) answers four used items


class UsedItemConditionTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_a_page_can_wait_for_the_item_tomba_is_using(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        handler = 0x8011A928
        binding = next(
            b for b in e.discover(exe, overlay, handler) if b.script == 0x80148680 and b.register == 5
        )
        commands = [e.Command(1, struct.pack('<Hhhh', 0x8005, 0, 0, 0))]
        tests = [
            dict(kind='using', index=0, op='ne', value=0),
            dict(kind='used', index=0, op='eq', value=99),
            dict(kind='contact', index=0, op='eq', value=2),
        ]
        patched = e.specialise(exe, overlay, binding, commands, tests)
        mine = next(b for b in e.discover(exe, patched, handler) if b.tests)
        self.assertEqual(
            [(t['kind'], t['op'], t['value']) for t in mine.tests],
            [('using', 'ne', 0), ('used', 'eq', 99), ('contact', 'eq', 2)],
        )
        cpu = CPU()
        cpu.mem.load(struct.unpack_from('<I', exe, 24)[0], exe[2048:])
        cpu.mem.load(e.BASE, patched)
        stub = ((struct.unpack_from('<I', patched, binding.caller - e.BASE)[0] & 0x3FFFFFF) << 2) | 0x80000000
        for using, used, contact, want_copy in (
            (1, 99, 2, True),
            (0, 99, 2, False),
            (1, 98, 2, False),
            (1, 99, 0, False),
        ):
            actor = 0x801E0000
            cpu.mem.write(e.USING_ITEM, 1, using)
            cpu.mem.write(e.LAST_USED_ITEM, 1, used)
            cpu.mem.write(actor + 0x2B, 1, contact)
            cpu.call(stub, (actor, binding.script), sp=0x801FF000)
            self.assertEqual(
                cpu.mem.read(actor + 0x6C, 4),
                mine.script if want_copy else binding.script,
                (using, used, contact),
            )
        self.assertEqual(
            e.test_text(tests[1]),
            (
                'the item Tomba used is “Water Bucket”'
                if e._names['items'].get(99)
                else 'the item Tomba used is item 99'
            ),
        )
        self.assertEqual(e.plain_condition('NPC step counter == 0'), 'NPC step counter is 0')
        self.assertEqual(e.plain_condition('actor step != 1'), 'actor step is not 1')


class DispatcherHandlerTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/BIN/A02.BIN').exists(), 'Local US retail required')
    def test_a_town_miner_dispatcher_resolves_to_the_routine_its_slot_runs(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A02.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        for slot, real in ((40, 0x801202DC), (41, 0x801203F0), (36, 0x8011F504), (33, 0x8011DC88)):
            self.assertEqual(e.redirect_handler(exe, overlay, 0x8011D4E8, slot), real, slot)
        self.assertIsNone(e.redirect_handler(exe, overlay, 0x801202DC, 40))  # a real routine keeps itself
        pages = e.discover(exe, overlay, 0x801202DC)
        self.assertTrue(any(b.script == 0x8012B4E0 for b in pages))  # the miner's own page, dialogue 14


class HandlerCodeViewTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'decomp/MAIN.EXE_US_DECOMP.c').exists(), 'decompiler export required')
    def test_the_chefs_c_is_found_by_its_address(self):
        from game.native_code import decomp_view

        text = decomp_view.function_text('A02', 0x80122030)
        self.assertIn('FUN_A02__80122030', text)
        self.assertIn('f_RunActorScriptInterpreter', text)
        self.assertIsNone(decomp_view.function_text('A02', 0x12345678))

    @unittest.skipUnless((ROOT / 'tomba2/CD/TOMBA2.DAT').exists(), 'Local US retail required')
    def test_a_signs_text_comes_from_its_slot(self):
        from types import SimpleNamespace as N
        from gui.level.level_scene import LevelScene

        o = N(
            dat_path=str(ROOT / 'tomba2/CD/TOMBA2.DAT'),
            idx_path=str(ROOT / 'tomba2/CD/TOMBA2.IDX'),
            exe_path=str(ROOT / 'tomba2/MAIN.EXE'),
        )
        self.assertIn('Dried Fish Sandwich', LevelScene._sign_text(o, 12))
        self.assertIn('Laughing/Crying Forest', LevelScene._sign_text(o, 22))


class NpcOwnPagesTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_each_house_fisherman_gets_the_one_page_his_slot_runs(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        handler = 0x80121978
        script_at = {b.caller: b.script for b in e.discover(exe, overlay, handler)}
        # The handler dispatches on actor +3 (the scene record's slot): 96 and 97 are the two house Fishermen.
        for slot, script in ((96, 0x801494B0), (97, 0x801494D0)):
            callers = e.pages_for_slot(exe, overlay, handler, slot)
            self.assertEqual({script_at[c] for c in callers}, {script}, slot)


class LoaderTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'tomba2/BIN/A01.BIN').exists(), 'Local US retail required')
    def test_initialise_actor_script_pages_carry_their_animation_table(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A01.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        # Mining Town miners start their conversation with f_InitializeActorScript.
        bindings = e.discover(exe, overlay, 0x8011E324)
        self.assertGreaterEqual(len(bindings), 2)
        init = [b for b in bindings if b.register == 6]
        self.assertTrue(init and all(b.animations for b in init))
        self.assertIn(0x8013618C, {b.script for b in bindings})


class StackEditTests(unittest.TestCase):
    def chain(self):
        nodes = [
            e.Command(100, struct.pack('<Hhhh', 5, 1, 0, 0), [(108, None)]),
            e.Command(108, struct.pack('<Hhhh', 30, 0, 2, 0), [(116, None)]),
            e.Command(116, struct.pack('<Hhhh', 0x8005, 0, 0, 0)),
        ]
        return nodes

    def presentation(self, flags, header=1):
        nodes = self.chain()
        nodes[1] = e.Command(108, struct.pack('<HHhh', header, flags | 5, 3, 6), [(116, None)])
        return nodes

    def test_presentation_splits_into_gesture_text_and_rest(self):
        nodes = self.presentation(0x1000, header=0x1801)
        incoming = nodes[0]
        e.split_presentation(nodes, 1)
        self.assertEqual([c.opcode for c in nodes], [5, 30, 0, 30, 5])
        gesture, text, rest = nodes[1:4]
        self.assertEqual(incoming.fallthrough, gesture.address)
        self.assertEqual(gesture.operands, [0, 6, 4])
        self.assertEqual(text.operands, [5, 3, 3])  # 0x1000 -> phased behaviour 3
        self.assertEqual(rest.operands, [0, -1, 4])  # back to rest
        self.assertEqual(rest.header & 0x1800, 0x1800)  # original flags end the run
        self.assertEqual(len(e.compile_graph(nodes, 0x80120000)), 40)

    def test_no_rest_flag_keeps_two_blocks(self):
        nodes = self.presentation(0x4000)
        e.split_presentation(nodes, 1)
        self.assertEqual([c.opcode for c in nodes], [5, 30, 0, 5])

    def test_inexact_splits_are_refused(self):
        for flags in (0x2000, 0x8000):
            with self.assertRaises(ValueError):
                e.split_presentation(self.presentation(flags), 1)

    def test_waits_are_named_as_waits(self):
        for opcode, values, start in (
            (5, (30, 0, 0), 'Wait: 31 ticks'),
            (6, (0, 36, 5), 'Wait: area progress[36]'),
            (9, (2, 0, 0), 'Wait: conversation progress'),
            (18, (-1, 0, 0), 'Wait: quest display'),
            (40, (10, 0, 0), 'Wait: the open message'),
        ):
            self.assertTrue(
                e.summary(e.Command(0, struct.pack('<Hhhh', opcode, *values))).startswith(start), opcode
            )

    def test_move_and_turn_variants_say_who(self):
        said = {
            label: e.summary(e.Command(0, struct.pack('<Hhhh', op, *values[:3])))
            for label, op, values in e.INSERT_VARIANTS
        }
        self.assertEqual(said['Tomba: face the actor'], 'Turn Tomba to face the actor')
        self.assertEqual(said['Tomba: face away from the actor'], 'Turn Tomba away from the actor')
        self.assertTrue(said['Zippo: turn to an angle'].startswith('Turn Zippo'))
        self.assertTrue(said['Zippo: face Tomba (turn only)'].startswith('Zippo'))

    def test_turn_commands_follow_the_games_routines(self):
        where = {'self': (0, 0, 0), 'zippo': (1000, 0, 0), 'tomba': (0, 0, -1000)}
        turn = lambda op, *v: e.Command(0, struct.pack('<Hhhh', op, *v))
        self.assertEqual(e.turn_plan(turn(31, 0, 100, 512), where), [('self', 512, 100)])
        self.assertEqual(
            e.turn_plan(turn(31, -32768, 256, 2048), where), [('zippo', 2048, 256)]
        )  # 0x8000 = Zippo, to 180 degrees
        face = e.turn_plan(turn(31, 1, 256, 0), where)  # mode 1: face Tomba
        self.assertEqual(face, [('self', e.facing(where['self'], where['tomba']), 256)])
        away = e.turn_plan(turn(31, 2, 256, 0), where)[0][1]
        self.assertEqual(away, (face[0][1] - 0x800) & 0xFFF)
        point = e.turn_plan(turn(31, 10, 500, 300), where)  # mode 10: the point (X 500, depth 300)
        self.assertEqual(point, [('self', e.facing(where['self'], (500, 0, 300)), 0x100)])
        both = e.turn_plan(turn(59, -32512, 14924, 9210), where)  # Zippo and Tomba, step 0x100
        self.assertEqual([w for w, _t, _s in both], ['zippo', 'tomba'])
        self.assertEqual(
            e.turn_plan(turn(31, 1, 256, 0), {'self': (0, 0, 0)}), []
        )  # no Tomba position: left out
        self.assertEqual(e.summary(turn(31, 10, 500, 300)), 'Turn actor toward the point X 500, depth 300')

    def test_variant_tests_tell_one_npc_from_another(self):
        tests = ['actor variant (scene record) == 3', 'actor step == 0']
        self.assertTrue(e.variant_allows(tests, 3))
        self.assertFalse(e.variant_allows(tests, 4))
        self.assertTrue(e.variant_allows(['actor variant (scene record) in [1, 2]'], 2))
        self.assertFalse(e.variant_allows(['actor variant (scene record) != 5'], 5))
        self.assertTrue(e.variant_allows(['actor step == 1'], 9))  # no variant test: any NPC

    def test_music_cue_table(self):
        self.assertEqual(
            [e.music_sound(c) for c in range(10)],
            [0x72, 0x72, 0x73, 0x74, 0x75, 0x76, 0x76, 0x77, 0x78, None],
        )
        self.assertEqual([e.music_slot(s) for s in (0x72, 0x75, 0x76, 0x78)], [4, 7, 10, 12])
        start = e.Command(1, struct.pack('<Hhhh', 11, 1, 3, 0))
        self.assertIn('cue 3', e.summary(start))
        self.assertIn('End conversation music', e.summary(e.Command(1, struct.pack('<Hhhh', 11, 0, 0, 0))))

    def test_insert_after_delete_and_move_keep_a_valid_chain(self):
        nodes = self.chain()
        e.insert_after(nodes, 0, 47, (0, 3, 0))
        self.assertEqual([c.opcode for c in nodes], [5, 47, 30, 5])
        e.move_down(nodes, 1)
        self.assertEqual([c.opcode for c in nodes], [5, 30, 47, 5])
        e.delete(nodes, 2)
        self.assertEqual([c.opcode for c in nodes], [5, 30, 5])
        out = e.compile_graph(nodes, 0x80120000)
        self.assertEqual(len(out), 24)
        with self.assertRaises(ValueError):
            e.delete(nodes, 2)  # end action

    def test_extended_insert_is_sixteen_bytes(self):
        nodes = self.chain()
        e.insert_before(nodes, 0, 36, (10, 20, 30, 0x0A00, 0, 0, 0))
        self.assertTrue(nodes[0].extended)
        self.assertEqual(len(nodes[0].raw), 16)
        self.assertEqual(e.move_speed(nodes[0]), 10)
        self.assertEqual(len(e.compile_graph(nodes, 0x80120000)), 40)

    def test_move_refuses_when_a_jump_lands_on_the_lower_row(self):
        nodes = self.chain()
        nodes.insert(
            0, e.Command(90, struct.pack('<HhhhI', 0x402B, 0, 1, 1, 108) + bytes(4), [(100, None), (108, 12)])
        )
        with self.assertRaises(ValueError):
            e.move_down(nodes, 1)

    def test_plain_action_branch_form_has_a_dead_tail(self):
        base = 0x80120000
        data = struct.pack('<HhhhII', 0x401F, 0, 256, 0, 0, 0x800A3E58) + bytes([255]) * 8
        read = lambda at, n: (
            data[at - base : at - base + n]
            if base <= at < base + len(data)
            else (_ for _ in ()).throw(ValueError('outside'))
        )
        nodes = e.read_graph(read, base)
        self.assertEqual(len(nodes), 1)
        self.assertTrue(nodes[0].dead_tail)
        self.assertEqual(e.compile_graph(nodes, base + 0x40)[12:16], struct.pack('<I', 0x800A3E58))


class ConditionTests(unittest.TestCase):
    def setUp(self):
        e._names.update(events={}, items={})  # names are tested on their own

    def tearDown(self):
        e._names.update(events={}, items={})

    def test_condition_wording(self):
        self.assertEqual(e.condition_text(44, 0, 33, 255), 'event 33 == 255 (cleared)')
        self.assertEqual(e.condition_text(44, 0, 33, 255, negate=True), 'event 33 != 255 (cleared)')
        self.assertEqual(e.condition_text(43, 2, 7, 3), 'progress 7 >= 3')
        self.assertEqual(e.condition_text(43, 3, 7, 4, negate=True), 'progress 7 & none of 0x04')

    def test_insert_branch_jumps_and_falls_through(self):
        nodes = [
            e.Command(100, struct.pack('<Hhhh', 5, 1, 0, 0), [(108, None)]),
            e.Command(108, struct.pack('<Hhhh', 30, 0, 2, 0), [(116, None)]),
            e.Command(116, struct.pack('<Hhhh', 0x8005, 0, 0, 0)),
        ]
        c = e.insert_branch(nodes, 1, 44, (0, 33, 255), 2)
        self.assertEqual([n.opcode for n in nodes], [5, 44, 30, 5])
        self.assertEqual(nodes[0].fallthrough, c.address)
        self.assertEqual((c.fallthrough, c.branch), (108, 116))
        data = e.compile_graph(nodes, 0x80120000)
        self.assertEqual(struct.unpack_from('<H', data, 8)[0], 0x4000 | 44)
        self.assertEqual(struct.unpack_from('<I', data, 20)[0], 0x80120000 + 8 + 16 + 8)
        e.set_branch_target(c, 108)
        self.assertEqual(c.branch, 108)

    def test_zippo_beside_tomba(self):
        from game.events.event_preview import zippo_position

        self.assertEqual([round(v) for v in zippo_position((0, 0, 0), 0)], [190, -150, 0])
        self.assertEqual([round(v) for v in zippo_position((0, 0, 0), 0, flags=1)], [-190, -150, 0])

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A06.BIN').exists(), 'Local US retail required')
    def test_page_conditions_read_from_native_code(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A06.BIN').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        found = {
            b.caller: e.page_conditions(exe, overlay, 0x8013AA14, b.caller)
            for b in e.discover(exe, overlay, 0x8013AA14)
        }
        self.assertIn('event 33 is cleared', found[0x8013942C])
        self.assertIn('event 33 is not cleared', found[0x8013945C])
        self.assertIn('event 28 is not started', found[0x8013832C])

    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_event_and_item_names(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        game_build.use(str(ROOT / 'tomba2/MAIN.EXE'))
        e.load_names(exe, str(ROOT / 'tomba2/MAIN.EXE'))
        # Event N's title is at 0x800A33E4 + (N-2)*12 (checked against the quests the NPCs run: 24 is the Leaf
        # Traveller's hidden diary, 67 the Fisherman's "Lost and Found", 110 the dark Water Temple room).
        self.assertIn('Find Tabby', e.event_label(1))
        self.assertIn('Go to the Burning House', e.event_label(2))
        self.assertIn('The Hidden Diary', e.event_label(24))
        self.assertIn('Lost and Found', e.event_label(67))
        self.assertIn('Too Dark to See', e.event_label(110))
        self.assertIn('Capture Evil Ghost Pig', e.condition_text(44, 0, 34, 255))
        self.assertTrue(e._global(e.INVENTORY + 1).startswith('count of item 1 “'))
        self.assertIn('“', e.summary(e.Command(1, struct.pack('<Hhhh', 19, 34, 0, 0))))

    @unittest.skipUnless((ROOT / 'tomba2/CD/TOMBA2.DAT').exists(), 'Local US retail required')
    def test_system_messages(self):
        from formats.text import system_messages

        messages = system_messages.load(
            str(ROOT / 'tomba2/CD/TOMBA2.DAT'), str(ROOT / 'tomba2/CD/TOMBA2.IDX')
        )
        self.assertEqual(len(messages), 117)
        self.assertEqual(messages[0].strip(), 'equipped!')  # suffixes after an item name


if __name__ == '__main__':
    unittest.main()
