"""Editing the decompiled code behind an action."""

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from game.events import event_script as script
from gui.i18n import tr as _tr


class CodeMixin:
    """The code box of the EventEditor."""

    # --- editing native code in place ---

    CODE_LINE = r'^\s*(?:0x)?([0-9A-Fa-f]{8})\s+([0-9A-Fa-f]{8})\s+(.+?)\s*$'

    def _code_lines(self, text):
        import re

        out = {}
        for line in text.splitlines():
            m = re.match(self.CODE_LINE, line)
            if m:
                out[int(m.group(1), 16)] = (int(m.group(2), 16), ' '.join(m.group(3).split()))
        return out

    # The one editable number of an instruction: an immediate, offset, shift or target. Never part
    # of the mnemonic or a register name (a0, s1, t9...).
    CODE_NUMBER = r'(?<![A-Za-z0-9_$.])(-?(?:0x[0-9A-Fa-f]+|\d+))(?![A-Za-z0-9_])'

    def _code_template(self, text):
        """(text with its number as {}, the number) or (None, '')."""
        import re

        mnemonic = text.split(' ', 1)[0]
        if mnemonic.startswith('.'):
            return None, ''  # raw data words are not changed
        m = re.search(self.CODE_NUMBER, text[len(mnemonic) :])
        if not m:
            return None, ''
        at = len(mnemonic) + m.start(1)
        end = len(mnemonic) + m.end(1)
        return text[:at] + '{}' + text[end:], m.group(1)

    def edit_code(self, on):
        from PyQt6.QtWidgets import QTableWidgetItem

        if on:
            lines = self._code_lines(self.code_preview.toPlainText())
            if not lines:
                self.code_edit.setChecked(False)
                self.status.setText(_tr("There are no instructions to edit here."))
                return
            self._code_rows = []
            self._code_done = []
            self._code_undone = []
            self._code_last = {}
            self._code_replaying = True
            table = self.code_table
            table.setRowCount(len(lines))
            for row, (address, (word, text)) in enumerate(sorted(lines.items())):
                template, value = self._code_template(text)
                self._code_rows.append((address, word, text, template, value))
                cells = (
                    QTableWidgetItem(f'{address:08X}'),
                    QTableWidgetItem(text if template is None else template.replace('{}', '#')),
                    QTableWidgetItem(value),
                )
                for column, item in enumerate(cells):
                    flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                    if column == 2 and template is not None:
                        flags |= Qt.ItemFlag.ItemIsEditable
                    item.setFlags(flags)
                    table.setItem(row, column, item)
            table.resizeColumnToContents(0)
            table.resizeColumnToContents(2)
            self._code_replaying = False
            self.code_preview.hide()
            table.show()
            self.code_save.setEnabled(True)
            self.code_discard.setEnabled(True)
            self._code_buttons()
            self.status.setText(
                _tr(
                    "Editing native code: only the numbers can change (immediates, offsets, "
                    "shifts, targets). Instructions cannot be moved; Save assembles and writes "
                    "them."
                )
            )
        else:
            self.code_table.hide()
            self.code_preview.show()
            self._code_rows = []
            self._code_done = []
            self._code_undone = []
            for b in (self.code_save, self.code_undo, self.code_redo, self.code_discard):
                b.setEnabled(False)

    def _code_cell_changed(self, item):
        if self._code_replaying or item.column() != 2:
            return
        row = item.row()
        before = self._code_last.get(row, self._code_rows[row][4])
        self._code_done.append((row, before, item.text()))
        self._code_undone.clear()
        self._code_last[row] = item.text()
        self._code_buttons()

    def _code_set(self, row, text):
        item = self.code_table.item(row, 2)
        self._code_replaying = True
        item.setText(text)
        self._code_last[row] = text
        self._code_replaying = False

    def code_undo_step(self):
        if not self._code_done:
            return
        row, before, after = self._code_done.pop()
        self._code_set(row, before)
        self._code_undone.append((row, before, after))
        self._code_buttons()

    def code_redo_step(self):
        if not self._code_undone:
            return
        row, before, after = self._code_undone.pop()
        self._code_set(row, after)
        self._code_done.append((row, before, after))
        self._code_buttons()

    def _code_buttons(self):
        editing = self.code_edit.isChecked()
        self.code_undo.setEnabled(editing and bool(self._code_done))
        self.code_redo.setEnabled(editing and bool(self._code_undone))

    def code_changes(self):
        """{address: new word} from the changed numbers, or raise ValueError."""
        from psx.mips import assemble, AssemblyError

        changes = {}
        for row, (address, word, text, template, value) in enumerate(self._code_rows):
            item = self.code_table.item(row, 2)
            if template is None or item is None or item.text().strip() == value:
                continue
            try:
                new = assemble(template.format(item.text().strip()), address)
            except (AssemblyError, ValueError, IndexError) as exc:
                raise ValueError(f'0x{address:08X} {template.replace("{}","#")}: {exc}') from None
            if new != word:
                changes[address] = new
        return changes

    def save_code(self):

        try:
            changes = self.code_changes()
        except ValueError as exc:
            QMessageBox.warning(self, _tr('Code not saved'), str(exc))
            return
        if not changes:
            self.status.setText(_tr('No instruction changed.'))
            self.code_edit.setChecked(False)
            return
        resident = [a for a in changes if a < script.BASE]
        from psx.mips import Instruction

        listing = '\n'.join(f'0x{a:08X}: {Instruction(a,w).text()}' for a, w in sorted(changes.items())[:12])
        warn = _tr('\n\nMAIN.EXE is shared by every area.') if resident else ''
        if (
            QMessageBox.question(
                self,
                _tr('Save native code'),
                _tr('Write {0} instruction(s)?\n\n{1}{2}').format(len(changes), listing, warn),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if not self._apply_code(changes):
            return
        self.code_edit.setChecked(False)
        c = (
            self.drafts[self.active][self.selected]
            if self.active is not None and self.selected is not None
            else None
        )
        if c is not None:
            self.show_code(c)
        self.status.setText(_tr('Wrote {0} instruction(s).').format(len(changes)))

    def _apply_code(self, changes):
        """Write changed instruction words ({address: word}) into the area file
        or MAIN.EXE through the Level Editor's project files. True on success."""
        import struct

        panel = self.panel
        files = {}
        main = struct.unpack_from('<I', self.exe, 24)[0]
        overlay = bytearray(self.overlay)
        exe = bytearray(self.exe)
        for address, word in changes.items():
            if address >= script.BASE:
                at = address - script.BASE
                if at + 4 > len(overlay):
                    QMessageBox.warning(
                        self, _tr('Code not saved'), _tr("0x{0:08X} is past the end of the area "
                                                         "file.").format(address)
                    )
                    return False
                struct.pack_into('<I', overlay, at, word)
            else:
                at = address - main + 0x800
                if not 0x800 <= at <= len(exe) - 4:
                    QMessageBox.warning(
                        self, _tr('Code not saved'), _tr('0x{0:08X} is outside MAIN.EXE.').format(address)
                    )
                    return False
                struct.pack_into('<I', exe, at, word)
        try:
            if bytes(overlay) != self.overlay:
                path = panel.scene.overlay_path
                if Path(path).read_bytes() != self.overlay:
                    raise ValueError(_tr('The area file changed. Reopen Events before saving code.'))
                files[path] = bytes(overlay)
            if bytes(exe) != self.exe:
                if Path(panel.exe_path).read_bytes() != self.exe:
                    raise ValueError(_tr('MAIN.EXE changed. Reopen Events before saving code.'))
                files[panel.exe_path] = bytes(exe)
            panel._placement_files.update(panel._write_placement_files(files))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('Code not saved'), str(exc))
            return False
        if bytes(overlay) != self.overlay:
            panel.scene.overlay_data = bytes(overlay)
        self.overlay, self.exe = bytes(overlay), bytes(exe)
        panel._scene_memory_cache.clear()
        return True

    def show_code(self, c):
        if self.code_edit.isChecked():
            if self._code_done:
                if (
                    QMessageBox.question(self, _tr('Unsaved code'), _tr('Discard the code edit?'))
                    != QMessageBox.StandardButton.Yes
                ):
                    return
            self.code_edit.setChecked(False)
        import struct
        from game.events.event_preview import native_code, native_code_at

        try:
            text = native_code(self.exe, self.overlay, c)
            if c.opcode == 62:
                target = script.code_pointer(c)
                try:
                    text = (
                        _tr('Script calls native code at 0x{0:08X}\n\n').format(target)
                        + native_code_at(self.exe, self.overlay, target, 160, tag=self._overlay_tag())
                        + '\n\n- dispatcher -\n'
                        + text
                    )
                except ValueError as exc:
                    text = _tr('Native code target 0x{0:08X}: {1}\n\n').format(target, exc) + text
            elif c.opcode == 21:
                pointer = script.code_pointer(c)
                try:
                    values = struct.unpack('<6h', script.reader(self.exe, self.overlay)(pointer, 12))
                    text = _tr('Camera transform at 0x{0:08X}: {1}\n\n').format(pointer, values) + text
                except (ValueError, struct.error):
                    pass
            self.code_preview.setPlainText(text)
        except (ValueError, IndexError) as exc:
            self.code_preview.setPlainText(str(exc))
        self._sound_buttons()
