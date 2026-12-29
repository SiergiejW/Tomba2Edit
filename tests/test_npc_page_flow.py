import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from game.events import event_script as e
from game.events.event_page_flow import specialise
from game.levels.town_clone import _code

ROOT = Path(__file__).resolve().parents[1]


class AbstractFlowTests(unittest.TestCase):
    def flow(self, rows, variant=0):
        exe = bytearray(0x800)
        struct.pack_into('<I', exe, 24, 0x80010000)
        overlay = _code(e.BASE, rows)
        return specialise(e.Flow(bytes(exe), overlay, e.BASE), e.BASE, variant)

    def test_identity_filters_but_mutable_phase_keeps_both_paths(self):
        for field, counts in ((3, (0, 1)), (5, (1, 1))):
            flow = self.flow(
                [
                    f'lbu v0,{field}(a0)',
                    'nop',
                    f'bne v0,zero,{e.BASE+24}',
                    'nop',
                    f'jal {e.LOAD_SCRIPT}',
                    'nop',
                    'jr ra',
                    'nop',
                ]
            )
            self.assertEqual(len(flow.calls), counts[1])
            flow = self.flow(
                [
                    f'lbu v0,{field}(a0)',
                    'nop',
                    f'bne v0,zero,{e.BASE+24}',
                    'nop',
                    f'jal {e.LOAD_SCRIPT}',
                    'nop',
                    'jr ra',
                    'nop',
                ],
                1,
            )
            self.assertEqual(len(flow.calls), counts[0])

    def test_unknown_object_pointer_is_not_the_selected_actor(self):
        flow = self.flow(
            [
                'lbu v0,3(a1)',
                'nop',
                f'bne v0,zero,{e.BASE+24}',
                'nop',
                f'jal {e.LOAD_SCRIPT}',
                'nop',
                'jr ra',
                'nop',
            ],
            1,
        )
        self.assertEqual(len(flow.calls), 1)

    def test_branch_uses_value_before_load_delay(self):
        # v0 is still zero when the branch executes; variant 1 arrives later.
        flow = self.flow(
            [
                'addiu v0,zero,0',
                'lbu v0,3(a0)',
                f'bne v0,zero,{e.BASE+24}',
                'nop',
                f'jal {e.LOAD_SCRIPT}',
                'nop',
                'jr ra',
                'nop',
            ],
            1,
        )
        self.assertEqual(len(flow.calls), 1)

    def test_branch_uses_value_before_branch_delay_slot(self):
        flow = self.flow(
            [
                'lbu v0,3(a0)',
                'nop',
                f'bne v0,zero,{e.BASE+24}',
                'addiu v0,zero,1',
                f'jal {e.LOAD_SCRIPT}',
                'nop',
                'jr ra',
                'nop',
            ]
        )
        self.assertEqual(len(flow.calls), 1)

    def test_modified_identity_declines_to_filter(self):
        self.assertIsNone(self.flow(['sb zero,3(a0)', 'jr ra', 'nop']))

    def test_authored_identity_falls_back_to_placement_record(self):
        self.assertEqual(
            e.variant_for(SimpleNamespace(), SimpleNamespace(placement=SimpleNamespace(slot=5))), 5
        )
        self.assertIsNone(e.variant_for(SimpleNamespace(), SimpleNamespace(placement=None)))


@unittest.skipUnless((ROOT / 'tomba2/BIN/A06.BIN').exists(), 'Local US retail required')
class RetailNpcPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        cls.overlay = (ROOT / 'tomba2/BIN/A06.BIN').read_bytes()
        cls.handler = 0x8013AA14

    def test_six_donglin_roles_keep_all_their_quest_pages(self):
        self.assertEqual(len(e.discover(self.exe, self.overlay, self.handler)), 47)
        for variant, count in enumerate((7, 8, 2, 2, 10, 18)):
            with self.subTest(variant=variant):
                pages = e.pages_for_variant(self.exe, self.overlay, self.handler, variant)
                self.assertEqual(len(pages), count)
        role = {b.script for b in e.discover(self.exe, self.overlay, 0x801381A8)}
        selected = {b.script for b in e.pages_for_variant(self.exe, self.overlay, self.handler, 0)}
        self.assertEqual(selected, role)

    def test_two_npcs_sharing_loader_have_different_scripts(self):
        first = e.pages_for_variant(self.exe, self.overlay, self.handler, 2)
        second = e.pages_for_variant(self.exe, self.overlay, self.handler, 3)
        self.assertEqual({b.caller for b in first}, {b.caller for b in second})
        self.assertEqual({b.script for b in first}, {0x801496E8, 0x80149788})
        self.assertEqual({b.script for b in second}, {0x801497B8, 0x80149838})

    def test_selected_inline_pages_agree_with_native_execution(self):
        from psx.cpu import CPU

        for variant in (2, 3):
            observed = set()
            for flag in (0, 255):
                cpu = CPU()
                cpu.mem.load(struct.unpack_from('<I', self.exe, 24)[0], self.exe[0x800:])
                cpu.mem.load(e.BASE, self.overlay)
                # Execute the actual dispatch and script selection. Skip only
                # services (render/audio/VM) after recording loader arguments.
                for target in e._own_calls(self.overlay, self.handler):
                    cpu.hooks[target] = lambda c: 0
                for target, reg in e.LOADERS.items():
                    cpu.hooks[target] = lambda c, r=reg: (observed.add(c.r[r]), 0)[1]
                cpu.mem.load(0x800BF816, bytes([flag]) * 0x5F4)
                actor = 0x801E0000
                for offset, value in ((3, variant), (4, 1), (6, 1)):
                    cpu.mem.write(actor + offset, 1, value)
                cpu.call(self.handler, (actor,), sp=0x801FF000, budget=200000)
            self.assertEqual(
                observed,
                {b.script for b in e.pages_for_variant(self.exe, self.overlay, self.handler, variant)},
            )

    def test_fishermen_and_washing_expert(self):
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        for variant, target in ((96, 0x801494B0), (97, 0x801494D0)):
            self.assertEqual(
                [b.script for b in e.pages_for_variant(self.exe, overlay, 0x80121978, variant)], [target]
            )
        overlay = (ROOT / 'tomba2/BIN/A05.BIN').read_bytes()
        self.assertEqual(len(e.pages_for_variant(self.exe, overlay, 0x80121FF4, 0)), 1)
        self.assertEqual(len(e.pages_for_variant(self.exe, overlay, 0x80121FF4, 1)), 20)

    def test_conditional_page_copy_stays_with_its_npc(self):
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        handler = 0x8011A928
        binding = next(
            b for b in e.pages_for_variant(self.exe, overlay, handler, 5) if b.script == 0x80148680
        )
        commands = [e.Command(1, struct.pack('<Hhhh', 0x8005, 0, 0, 0))]
        patched = e.specialise(self.exe, overlay, binding, commands, 5)
        own = e.pages_for_variant(self.exe, patched, handler, 5)
        other = e.pages_for_variant(self.exe, patched, handler, 6)
        self.assertTrue(any(b.variant == 5 for b in own))
        self.assertFalse(any(b.variant == 5 for b in other))
        self.assertEqual(e.pages_for_variant(self.exe, self.overlay, self.handler, 99), [])

    def test_real_tabs_in_english_and_polish_and_reveal_all(self):
        from PyQt6.QtWidgets import QApplication, QWidget
        from gui import i18n
        from gui.level.events.event_editor import EventEditor
        from gui.level.scene.files import area_files

        app = QApplication.instance() or QApplication([])
        for language in ('en', 'pl'):
            for variant, count in ((2, 2), (3, 2), (0, 7), (5, 18)):
                with (
                    self.subTest(language=language, variant=variant),
                    patch.object(i18n, '_catalog', i18n.load_catalog(language)),
                ):
                    panel = QWidget()
                    panel.exe_path = str(ROOT / 'tomba2/MAIN.EXE')
                    start, files = area_files(str(ROOT / 'tomba2/CD/TOMBA2.IDX'), 0x20)
                    panel.scene = SimpleNamespace(
                        overlay_path=str(ROOT / 'tomba2/BIN/A06.BIN'),
                        by_id={f: (o, s) for _, f, o, s in files},
                        dat_start=start,
                        dat_path=str(ROOT / 'tomba2/CD/TOMBA2.DAT'),
                        area_index=6,
                        event_variants={1: variant},
                    )
                    npc = SimpleNamespace(
                        index=1,
                        label='Donglin NPC',
                        placement=None,
                        pickup=None,
                        game_position=(0, 0, 0),
                        scene=None,
                        angle=0,
                    )
                    editor = EventEditor(panel, npc, handler=self.handler)
                    try:
                        self.assertEqual(sum(editor.pages.isTabVisible(n) for n in range(47)), count)
                        self.assertTrue(editor.pages.isTabVisible(editor.pages.currentIndex()))
                        self.assertEqual(
                            [editor.pages.tabText(n) for n in range(47) if editor.pages.isTabVisible(n)],
                            [str(n) for n in range(1, count + 1)],
                        )
                        editor.show_others.setChecked(True)
                        self.assertEqual(sum(editor.pages.isTabVisible(n) for n in range(47)), 47)
                        editor.show_others.setChecked(False)
                        self.assertEqual(sum(editor.pages.isTabVisible(n) for n in range(47)), count)
                        with patch.object(
                            editor,
                            '_user_hidden',
                            lambda: {f'{b.caller:08X}:{b.script:08X}' for b in editor.bindings},
                        ):
                            editor._apply_page_filter()  # nothing left: no other NPC's page instead
                            self.assertIsNone(editor.active)
                            self.assertEqual(
                                (editor.conditions.count(), editor.drafts.get(editor.active)), (0, None)
                            )
                        editor._apply_page_filter()
                        self.assertEqual(editor.active, editor.pages.currentIndex())
                        self.assertTrue(editor.pages.isTabVisible(editor.active))
                    finally:
                        job = editor.__dict__.get('_conditions_job')
                        if job:
                            job.worker.join()
                        editor.close()
                        panel.close()


if __name__ == '__main__':
    unittest.main()
