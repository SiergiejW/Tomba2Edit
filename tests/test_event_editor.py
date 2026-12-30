import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from PyQt6.QtWidgets import QApplication, QWidget, QSplitter
from PyQt6.QtCore import Qt
from game.builds import game_build
from game.events import event_script
from gui.level.events.event_editor import EventEditor
from gui.level.scene.files import area_files
from gui.level.level_panel import LevelEditorPanel

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local retail required')
class EventEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        (root / 'A00.BIN').write_bytes((ROOT / 'tomba2/BIN/A00.BIN').read_bytes())
        panel = QWidget()
        self.panel = panel
        panel.exe_path = str(ROOT / 'tomba2/MAIN.EXE')
        game_build.use(panel.exe_path)
        start, files = area_files(str(ROOT / 'tomba2/CD/TOMBA2.IDX'), 4)
        by_id = {f: (o, s) for _, f, o, s in files}
        panel.scene = SimpleNamespace(
            overlay_path=str(root / 'A00.BIN'),
            by_id=by_id,
            dat_start=start,
            dat_path=str(ROOT / 'tomba2/CD/TOMBA2.DAT'),
            area_index=0,
        )
        panel.pending_txtd_edits = {}
        panel.address_locations = {start + by_id[13][0]: [(4, 8)]}
        panel._placement_files = {}
        panel._scene_memory_cache = {}
        panel._write_placement_files = LevelEditorPanel._write_placement_files
        panel._set_txtd_tree_item_state = MagicMock()
        panel._refresh_edit_status = MagicMock()
        instance = SimpleNamespace(
            label='Windmill actor', placement=SimpleNamespace(handler=0x8011A928), pickup=None
        )
        self.editor = EventEditor(panel, instance)

    def tearDown(self):
        self.editor.close()
        self.panel.close()

    def find_dialogue(self):
        for page, binding in enumerate(self.editor.bindings):
            nodes = event_script.read_graph(
                event_script.reader(self.editor.exe, self.editor.overlay), binding.script
            )
            for row, c in enumerate(nodes):
                if c.opcode in (0, 1):
                    self.editor.pages.setCurrentIndex(page)
                    self.editor.actions.setCurrentRow(row)
                    if self.editor.bank is not None and self.editor.text_choices.count():
                        if self.editor.text_choices.currentData() is None:
                            self.editor.text_choices.setCurrentIndex(1)
                        if self.editor.linked_entry is not None:
                            return
        self.fail('No native dialogue resolved')

    def test_previews_live_in_the_command_popup_and_code_is_available(self):
        # The main window keeps Contents; parameters and previews are edited in a popup.
        dialog = self.editor.command_dialog
        self.assertTrue(dialog.isAncestorOf(self.editor.preview_tabs))
        self.assertTrue(dialog.isAncestorOf(self.editor.form_widget))
        self.assertFalse(dialog.isVisible())
        self.assertIn('Callback 0x', self.editor.code_preview.toPlainText())

    def test_handler_code_window_has_matching_c_beside_ghidras(self):
        from PyQt6.QtWidgets import QDialog, QPlainTextEdit, QTabWidget
        from unittest.mock import patch

        def tabs_of(handler):
            shown = {}

            def look(dialog):
                tabs = dialog.findChild(QTabWidget)
                shown.update((tabs.tabText(n), tabs.widget(n).toPlainText()) for n in range(tabs.count()))

            self.editor.native_handler = handler
            with patch.object(QDialog, 'exec', look):
                self.editor.show_handler_code()
            return shown

        shown = tabs_of(0x8011D578)
        self.assertEqual(list(shown)[:2], ['Decompiled C', 'Matching C'])
        self.assertNotIn('2Tombi2Decomp', shown['Decompiled C'])
        self.assertIn('src/a00/a00.c', shown['Matching C'])

    def test_command_popup_cancel_puts_the_command_back(self):
        from PyQt6.QtCore import QTimer

        self.editor.actions.setCurrentRow(0)
        before = list(self.editor.drafts[self.editor.active][0].operands)

        def edit_then_cancel():
            box = (
                next(b for b in self.editor.fields if b.isEnabled())
                if any(b.isEnabled() for b in self.editor.fields)
                else None
            )
            if box is not None:
                box.setValue(box.value() + 1)
                self.editor.store_operands()
            self.editor.command_dialog.reject()

        QTimer.singleShot(0, edit_then_cancel)
        self.editor.open_command()
        self.assertEqual(self.editor.drafts[self.editor.active][0].operands, before)

    def test_native_dialogue_resolves_and_text_only_edits_stage_without_touching_overlay(self):
        self.find_dialogue()
        self.assertTrue(self.editor.text_preview.toPlainText())
        original = Path(self.panel.scene.overlay_path).read_bytes()
        # The inline preview is display only; Show Text's OK goes through apply_text.
        self.assertTrue(self.editor.text_preview.isReadOnly())
        c = self.editor.drafts[self.editor.active][self.editor.selected]
        entry = c.operands[1] if c.operands[1] >= 0 else self.editor.text_choices.currentData()
        before = list(c.operands)
        self.editor.apply_text(
            c, c.operands[0] & 0xFFF, entry, 'Edited through the event preview.{$END}{$FF}'
        )
        self.assertEqual(c.operands, before)  # same line, only its text
        self.editor.shared.setChecked(True)
        self.editor.apply()
        self.assertEqual(Path(self.panel.scene.overlay_path).read_bytes(), original)
        self.assertEqual(len(self.panel.pending_txtd_edits), 1)
        bank = next(iter(self.panel.pending_txtd_edits.values()))['data']
        self.assertTrue(
            any(e['text'].startswith('Edited through') for m in bank['entries'] for e in m['entries'])
        )

    def test_inserting_and_editing_pages_keeps_drafts_separate(self):
        self.editor.actions.setCurrentRow(0)
        self.editor.insert(data=5)
        self.editor.fields[0].setValue(25)
        self.editor.pages.setCurrentIndex(1)
        self.editor.pages.setCurrentIndex(0)
        self.assertEqual(self.editor.drafts[0][0].operands[0], 25)
        self.assertEqual(self.editor.drafts[0][0].opcode, 5)

    def test_dialogue_picker_returns_the_chosen_line(self):
        from gui.level.events.event_dialogs import DialoguePicker

        self.editor.load_bank()
        picker = DialoguePicker(self.editor, self.editor.bank, 5, 25)
        self.assertEqual(picker.chosen(), (5, 25))
        self.assertTrue(picker.text.toPlainText())
        picker.close()

    def test_viewport_preview_moves_then_restores(self):
        from gui.level.events.viewport_preview import ViewportPreview
        from gui.level.scene.axes import view_point
        import numpy as np

        moved = []

        class Inst:
            index = 0
            x = 1.0
            y = 2.0
            z = 3.0

            @property
            def game_position(self):
                return (self.z, -self.y, self.x)

            @game_position.setter
            def game_position(self, p):
                self.x, self.y, self.z = view_point(p)

        inst = Inst()
        viewer = SimpleNamespace(
            instances=[inst], refresh_instance=lambda i: moved.append((inst.x, inst.y, inst.z))
        )
        self.panel.viewer = viewer
        self.editor.instance = inst
        nodes = [
            event_script.Command(
                1, struct.pack('<Hhhhhhhh', 0x2024, 100, 0, 0, 0x0A00, 0, 0, 0), [(17, None)]
            ),
            event_script.Command(17, struct.pack('<Hhhh', 0x8005, 0, 0, 0)),
        ]
        preview = ViewportPreview(self.editor)
        self.assertTrue(preview.play(nodes, 0))
        preview.clock.restart()
        preview.step()
        self.assertTrue(moved)
        preview.stop()
        self.assertEqual((inst.x, inst.y, inst.z), (1.0, 2.0, 3.0))

    def test_undo_and_redo_restore_the_stack(self):
        before = [c.raw for c in self.editor.drafts[0]]
        self.editor.actions.setCurrentRow(0)
        self.editor.insert(data=5)
        self.assertEqual(len(self.editor.drafts[0]), len(before) + 1)
        self.editor.undo()
        self.assertEqual([c.raw for c in self.editor.drafts[0]], before)
        self.editor.redo()
        self.assertEqual(len(self.editor.drafts[0]), len(before) + 1)

    def test_conversation_page_from_request_conversation_writes_through_its_table(self):
        # A00 NPC 0x80121978 requests conversation 3 (handler 0): its script is a page.
        instance = SimpleNamespace(
            label='Conversation NPC', placement=SimpleNamespace(handler=0x80121978), pickup=None
        )
        editor = EventEditor(self.panel, instance)
        self.addCleanup(editor.close)
        conversation = [b for b in editor.bindings if b.table]
        self.assertEqual([b.request for b in conversation], [3])
        page = editor.bindings.index(conversation[0])
        editor.pages.setCurrentIndex(page)
        editor.actions.setCurrentRow(0)
        editor.insert(data=5)
        self.panel._write_placement_files = MagicMock()
        editor.shared.setChecked(True)
        editor.apply()
        written = next(iter(self.panel._write_placement_files.call_args[0][0].values()))
        word = struct.unpack_from('<I', written, conversation[0].lo_at - event_script.BASE)[0]
        nodes = event_script.read_graph(event_script.reader(editor.exe, written), word)
        self.assertEqual(nodes[0].opcode, 5)
        self.assertEqual(len(nodes), len(editor.originals[page]) + 1)

    def test_area_scripts_list_the_areas_conversations(self):
        # A00's area script actor: every conversation in its table that is in
        # the area file (request 1 is filled in at run time).
        area = SimpleNamespace(
            label='Area scripts', placement=None, pickup=None, index=-1, scene=None, angle=0.0
        )
        editor = EventEditor(self.panel, area, handler=event_script.AREA_SCRIPT_ACTOR)
        self.addCleanup(editor.close)
        self.assertEqual([b.request for b in editor.bindings if b.table], [0, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(editor.pages.tabText(0), 'C0')
        editor.pages.setCurrentIndex(editor.conversation_page(2))
        self.assertTrue(any(c.opcode in (0, 1) for c in editor.drafts[editor.active]))

    def test_code_edit_changes_only_numbers(self):
        from psx.mips import Instruction

        self.editor.actions.setCurrentRow(0)
        self.editor.code_edit.setChecked(True)
        table = self.editor.code_table
        rows = self.editor._code_rows
        n = next(i for i, r in enumerate(rows) if r[3] is not None and r[2].startswith('addiu'))
        address, word, text, template, value = rows[n]
        # Only the Value column is editable; the instruction text is not.
        self.assertFalse(table.item(n, 1).flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertTrue(table.item(n, 2).flags() & Qt.ItemFlag.ItemIsEditable)
        table.item(n, 2).setText(str(int(value, 0) + 4))
        changes = self.editor.code_changes()
        self.assertEqual(list(changes), [address])
        self.assertEqual(Instruction(address, changes[address]).text().split()[0], 'addiu')
        self.assertEqual(Instruction(address, changes[address]).imm, int(value, 0) + 4)
        self.editor.code_undo_step()
        self.assertEqual(self.editor.code_changes(), {})
        self.editor.code_redo_step()
        self.assertEqual(list(self.editor.code_changes()), [address])
        table.item(n, 2).setText('99999')  # out of range for 16 bits
        with self.assertRaises(ValueError):
            self.editor.code_changes()
        self.editor.code_edit.setChecked(False)
        self.assertFalse(table.isVisible())


if __name__ == '__main__':
    unittest.main()
