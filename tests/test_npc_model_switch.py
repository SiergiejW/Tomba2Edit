"""Custom NPC model changes retain event pages and fit native actor pools."""

import struct
import unittest
from dataclasses import replace
from unittest.mock import patch

from game.builds import game_build
from game.characters import new_npc as N
from game.events import event_script as E
from psx import mips


class NpcModelSwitchTests(unittest.TestCase):
    def setUp(self):
        self.exe = bytearray(0xA0800)
        struct.pack_into('<I', self.exe, 24, 0x80010000)
        for opcode, target in {5: 0x80042090, 30: 0x8004179C, 40: 0x80043720, 47: 0x80043A40}.items():
            struct.pack_into('<I', self.exe, 0x800 + E.CALLBACKS + opcode * 4 - 0x80010000, target)
        self.overlay = bytearray(0xA00)
        self.table, self.native_record = 0x40, 0x100
        struct.pack_into('<I', self.overlay, self.table, N.BASE + self.native_record)
        self.overlay[self.native_record : self.native_record + N.RECORD] = N.TALKER_RECORD
        struct.pack_into('<3hI', self.overlay, self.native_record + 4, 90, -20, 120, 0)
        struct.pack_into('<I', self.overlay, self.native_record + 12, 0x80121978)
        self.overlay[self.native_record + N.RECORD] = 0xFF
        self.original = N.ModelChoice('Original', 0x80121978, 10, 2, N.BASE + 0x300, 11, N.BASE + 0x400)
        self.replacement = N.ModelChoice(
            'Replacement',
            0x80121978,
            12,
            3,
            N.BASE + 0x500,
            13,
            N.BASE + 0x700,
            (90, 180, 140, 240),
            (3072, 2048, 1024),
            N.TRANSFORMS[0],
        )
        self.build = patch.object(
            game_build, 'current', return_value=type('Build', (), {'name': 'us-retail'})()
        )
        self.build.start()
        self.addCleanup(self.build.stop)

    def add(self, model=None):
        return N.add_npc(self.overlay, self.table, 0, model or self.original, (100, -200, 300), yaw=1234)

    def test_add_without_native_template_uses_talker_allocation(self):
        data, handler, variant = self.add()
        records = N.read_list(data, N.BASE + N.LIST_AT)
        self.assertEqual(records[-1][:4], bytes((3, 9, 12, variant)))
        self.assertEqual(struct.unpack_from('<I', records[-1], 12)[0], handler)

    def test_model_change_preserves_dialogue_and_conditional_pages(self):
        data, handler, variant = self.add()
        binding = E.discover(self.exe, data, handler)[0]
        graph = E.read_graph(E.reader(self.exe, data), binding.script)
        graph[1].set_operands([1, 37, 0])
        with patch.object(E, '_verify_layout'):
            data = E.stage(self.exe, data, binding, graph)
            binding = E.discover(self.exe, data, handler)[0]
            graph = E.read_graph(E.reader(self.exe, data), binding.script)
            data = E.specialise(self.exe, data, binding, graph, variant)
        before = E.discover(self.exe, data, handler)
        self.assertEqual(len(before), 2)
        old_call = struct.unpack_from('<I', data, before[0].caller - N.BASE)[0]
        new = N.change_model(self.exe, data, handler, self.replacement)
        after = E.discover(self.exe, new, handler)
        self.assertEqual([(b.script, b.tests) for b in after], [(b.script, b.tests) for b in before])
        self.assertEqual(new[N.REGION_END :], data[N.REGION_END :])
        self.assertEqual(new[N.LIST_AT : N.BLOCKS_AT], data[N.LIST_AT : N.BLOCKS_AT])
        self.assertEqual(struct.unpack_from('<I', new, after[0].caller - N.BASE)[0], old_call)
        for binding in after:
            page = E.read_graph(E.reader(self.exe, new), binding.script)
            self.assertEqual(page[1].operands[1], 37)
        choice = N.model_choices(self.exe, new, (handler,))[0]
        self.assertEqual(
            (
                choice.file_id,
                choice.parts,
                choice.layout,
                choice.anim_file,
                choice.anim_table,
                choice.box,
                choice.scale,
                choice.transform,
            ),
            (
                12,
                3,
                self.replacement.layout,
                13,
                self.replacement.anim_table,
                self.replacement.box,
                self.replacement.scale,
                self.replacement.transform,
            ),
        )
        code_at = handler - N.BASE
        code = new[code_at : code_at + N.CODE_SIZE]
        self.assertIn(struct.pack('<I', mips.assemble('addiu v0, zero, 1234', handler)), code)

    def test_legacy_handler_migrates_without_moving_script(self):
        data, handler, variant = self.add()
        at = handler - N.BASE
        old = bytearray(data)
        old[at : at + N.CODE_SIZE] = N._handler_code(
            handler, self.original, handler + N.CODE_SIZE, 321, legacy=True
        )
        # Include the unsafe pre-fix prologue saved by older projects.
        struct.pack_into(
            '<II',
            old,
            at + 0x10,
            mips.assemble('addu s0, a0, zero', handler + 0x10),
            mips.assemble('lbu v0, 4(s0)', handler + 0x14),
        )
        script = bytes(old[at + N.CODE_SIZE : at + N.BLOCK])
        new = N.change_model(self.exe, old, handler, self.replacement)
        self.assertEqual(new[at + N.CODE_SIZE : at + N.BLOCK], script)
        self.assertEqual(E.discover(self.exe, new, handler)[0].script, handler + N.CODE_SIZE)
        self.assertEqual(len(N.handler_code(handler, self.replacement, handler + N.CODE_SIZE)), N.CODE_SIZE)

    def test_native_conversion_changes_only_bound_record_and_extension(self):
        original = bytes(self.overlay)
        new, handler, variant = N.replace_npc(original, self.native_record, self.replacement)
        record = struct.unpack_from('<4B3h2BI', new, self.native_record)
        self.assertEqual(record, (3, 9, 12, variant, 90, -20, 120, 0, 0, handler))
        self.assertEqual(new[: self.native_record], original[: self.native_record])
        self.assertEqual(
            new[self.native_record + N.RECORD : len(original)], original[self.native_record + N.RECORD :]
        )
        self.assertTrue(N.is_generated(new, handler))
        with self.assertRaisesRegex(ValueError, 'native NPC'):
            N.change_model(self.exe, original, 0x80121978, self.replacement)

    def test_larger_model_uses_pool_four_on_add_and_switch(self):
        large = replace(self.replacement, parts=32)
        data, handler, _variant = self.add(large)
        self.assertEqual(N.read_list(data, N.BASE + N.LIST_AT)[-1][0], 4)
        small = N.change_model(self.exe, data, handler, self.original)
        self.assertEqual(N.read_list(small, N.BASE + N.LIST_AT)[-1][0], 3)
        again = N.change_model(self.exe, small, handler, large)
        self.assertEqual(N.read_list(again, N.BASE + N.LIST_AT)[-1][0], 4)
        with self.assertRaisesRegex(ValueError, 'at most 32'):
            self.add(replace(large, parts=33))

    def test_catalogue_and_event_region_survive_add_and_conversion(self):
        extended = self.overlay + bytes(N.REGION_END - len(self.overlay)) + b'NPC catalogue metadata'
        data, _handler, _variant = N.add_npc(extended, self.table, 0, self.original, (0, 0, 0))
        self.assertEqual(data[N.REGION_END :], b'NPC catalogue metadata')
        converted, _handler, _variant = N.replace_npc(data, self.native_record, self.replacement)
        self.assertEqual(converted[N.REGION_END :], b'NPC catalogue metadata')

    def test_modified_custom_code_is_refused(self):
        data, handler, _variant = self.add()
        changed = bytearray(data)
        struct.pack_into('<I', changed, handler - N.BASE, mips.assemble('addiu sp, sp, -64', handler))
        with self.assertRaisesRegex(ValueError, 'unsupported native-code edits'):
            N.change_model(self.exe, changed, handler, self.replacement)


if __name__ == '__main__':
    unittest.main()
