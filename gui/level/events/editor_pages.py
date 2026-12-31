"""The pages of an event: their tabs, conditions and names."""

from copy import deepcopy
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QListWidgetItem, QMenu, QMessageBox

from game.events import event_script as script
from gui.i18n import tr as _tr
from gui.level.events import c_syntax
from gui.level.events.decoders import ConditionsDecode
from gui.level.events.event_dialogs import LogicDialog, PageConditionDialog
from gui.level.events.event_rows import CODE_ROLE


class PagesMixin:
    """The page tabs of the EventEditor."""

    def _conversation_bindings(self, bindings):
        """Pages for the conversation scripts these pages request
        (Request conversation through handler 0 - A00 only)."""
        read = script.reader(self.exe, self.overlay)
        pages = []
        for b in bindings:
            try:
                pages.append(script.read_graph(read, b.script))
            except ValueError:
                pass
        area = getattr(self.panel.scene, 'area_index', None)
        native = []
        if self.native_handler == script.AREA_SCRIPT_ACTOR:
            native = list(range(script.CONVERSATION_COUNT.get(area, 0)))
        elif self.native_handler and area == 0:
            try:
                native = [
                    r
                    for h, r in script.native_requests(self.exe, self.overlay, self.native_handler)
                    if h == 0
                ]
            except (ValueError, IndexError):
                pass
        found = script.conversations(self.exe, self.overlay, area, pages, native)
        if self.native_handler == script.AREA_SCRIPT_ACTOR:
            return found
        return [b for b in found if self._conversation_is_near(b, read)]

    NEAR_CONVERSATION = 4000

    def _conversation_is_near(self, binding, read):
        """Actors sharing one handler (a town fisherman and the one in his
        house) all request the same conversations; one belongs to the actor
        whose spot its camera looks at. Kept when it names no place."""
        import math

        at = getattr(self.instance, 'game_position', None)
        if at is None:
            return True
        try:
            nodes = script.read_graph(read, binding.script)
        except ValueError:
            return True
        spots = [
            (c.operands[3], c.operands[5])
            for c in nodes
            if c.opcode == 22 and c.extended and c.operands[2] == 0
        ]
        if not spots:
            return True
        return any(math.hypot(x - at[0], z - at[2]) <= self.NEAR_CONVERSATION for x, z in spots)

    def _add_page_tab(self, n, binding):
        if binding.table:
            self.pages.addTab(f'C{binding.request}')
            self.pages.setTabToolTip(
                n,
                _tr(
                    'Conversation {0}: script 0x{1:08X}, from the conversation table slot 0x{2:08X}. Request conversation (handler 0) runs it.'
                ).format(binding.request, binding.script, binding.caller),
            )
        elif getattr(binding, 'selector', None) is not None:
            self.pages.addTab(f'{n+1} · {self._selector_name(binding)}')
            self.pages.setTabToolTip(n, self._selector_tip(binding))
        elif getattr(binding, 'tests', None):
            self.pages.addTab(f'{n+1}★')
            self.pages.setTabToolTip(
                n,
                _tr("A copy that runs only if ")
                + ' and '.join(script.test_text(t) for t in binding.tests)
                + _tr(
                    "; otherwise the original page runs. Script 0x{0:08X}, selected by code "
                    "added before the loader call at 0x{1:08X}."
                ).format(binding.script, binding.caller),
            )
        else:
            self.pages.addTab(str(n + 1))
            self.pages.setTabToolTip(
                n, _tr('Script 0x{0:08X}, loaded at 0x{1:08X}').format(binding.script, binding.caller)
            )

    def _overlay_tag(self):
        try:
            return Path(self.panel.scene.overlay_path).stem
        except AttributeError:
            return None

    def _handler_text(self):
        """The handler's address, with its name from the decomp where it has one."""
        from game.native_code import decomp_view, game_names

        text = f'0x{self.native_handler:08X}'
        try:
            tag = self._overlay_tag()
            name = game_names.shown(decomp_view.function_name(tag, self.native_handler), tag)
        except (OSError, ValueError):
            name = None
        return f'{text}  {name}' if name else text

    def _handler_c(self):
        """The handler's decompiled C (the project's Ghidra export), headed, or '' when it has no entry."""
        from game.native_code import decomp_view, game_names

        try:
            tag = Path(self.panel.scene.overlay_path).stem
            c = game_names.shown(decomp_view.function_text(tag, self.native_handler, None), tag)
        except (OSError, AttributeError):
            c = None
        return (
            _tr("--- Decompiled C ---\n{0}\n\n--- Description and disassembly ---\n").format(c) if c else ''
        )

    def _selector_name(self, binding):
        """Short tab text for a page chosen by an actor byte: what hands Tomba's item over, or its value."""
        field, value = binding.selector
        items = [r for r in self._reactions() if r['actor'][field] == value]
        if items:
            names = script._names['items']
            shown = [names.get(r['item'], str(r['item'])) for r in items]
            return shown[0] if len(shown) == 1 else f'{shown[0]} +{len(shown)-1}'
        return _tr('state {0}').format(value)

    def _selector_tip(self, binding):
        field, value = binding.selector
        return _tr(
            'Runs when this NPC’s byte +0x{0:02X} ({1}) is {2}: the handler loads the script from slot {3} of the table at 0x{4:08X}. Script 0x{5:08X}.'
        ).format(
            field,
            script.ACTOR_FIELDS.get(field, "state"),
            value,
            value,
            binding.slot - 4 * value,
            binding.script,
        )

    def _reactions(self):
        """Per item Tomba can hand over: what the NPC's own item test does with it (run in the emulator)."""
        rows = self.__dict__.get('_reaction_rows')
        if rows is None:
            from game.native_code import item_scan

            try:
                rows = (
                    item_scan.item_reactions(
                        self.exe, self.overlay, self.native_handler, self.__dict__.get('_flow')
                    )
                    if self.native_handler
                    else []
                )
            except Exception:
                rows = []
            self._reaction_rows = rows
        return rows

    def _selector_lines(self, binding):
        """Words for what picks a selector page: the byte's value and the items whose test sets it."""
        field, value = binding.selector
        out = [
            _tr(
                'This NPC’s {0} byte (+0x{1:02X}) is {2}  (slot {3} of the script table at 0x{4:08X}).'
            ).format(script.ACTOR_FIELDS.get(field, "state"), field, value, value, binding.slot - 4 * value)
        ]
        gives = 0x60
        for r in self._reactions():
            if r['actor'][field] != value:
                continue
            back = r['actor'][gives] | r['actor'][gives + 1] << 8
            line = _tr('Tomba hands over {0}').format(script.item_label(r["item"]))
            if back and back != r['item']:
                line += _tr("  →  the NPC gives back {0}").format(script.item_label(back))
            elif back:
                line += _tr("  →  the NPC gives it back")
            out.append('◆ ' + line)
        if len(out) == 1:
            out.append(
                _tr(
                    "Set by the NPC’s own code, not by an item. It starts at 0 and changes as "
                    "the conversation continues."
                )
            )
        return out

    def conversation_page(self, request):
        return next((n for n, b in enumerate(self.bindings) if b.table and b.request == request), None)

    def native_music_text(self):
        """The conversation music this NPC's native code starts, if it does."""
        if not self.native_handler:
            return None
        cached = getattr(self, '_music_text', False)
        if cached is not False:
            return cached
        try:
            cues = script.native_music(self.exe, self.overlay, self.native_handler)
        except (ValueError, IndexError):
            cues = []
        parts = []
        for cue in cues:
            sound = script.music_sound(cue)
            slot = script.music_slot(sound) if sound is not None else None
            parts.append(
                _tr('Track {0}').format(cue)
                + (_tr('  ·  slot {0}, sound 0x{1:02X}').format(slot, sound) if slot is not None else '')
            )
        self._music_text = ',  '.join(parts) if parts else None
        return self._music_text

    def page_changed(self, index):
        if self.active is not None:
            self.store_operands()
        self.selected = None
        self.actions.blockSignals(True)
        self.active = index if 0 <= index < len(self.bindings) else None
        self.actions.clear()
        self.actions.blockSignals(False)
        binding = self.bindings[self.active] if self.active is not None else None
        for key, value in (
            ('script', binding and f'0x{binding.script:08X}'),
            (
                'caller',
                binding
                and (
                    _tr('table slot 0x{0:08X}').format(binding.caller)
                    if binding.table
                    else f'0x{binding.caller:08X}'
                ),
            ),
            ('count', None),
            ('handler', self.native_handler and self._handler_text()),
            ('music', self.native_music_text()),
        ):
            self.page_fields[key].setText(value or _tr('None'))
            self.page_fields[key].setCursorPosition(0)
            if key == 'music':
                self.music_player_button.setEnabled(bool(value))  # no cue to hear or change
        self.logic_button.setEnabled(bool(self.bindings))  # no pages, so there is nothing to show
        self.handler_code_button.setEnabled(bool(self.native_handler))
        if self.active is None:
            self.fill_conditions(None)
            if self.native_handler:
                from game.events.event_preview import native_code_at

                try:
                    self.code_preview.setPlainText(
                        (
                            _tr(
                                "Native handler. This entity has no event pages, so its "
                                "behaviour is only in this code.\n\n"
                            )
                            if not self.bindings
                            else ''
                        )
                        + self._handler_c()
                        + native_code_at(
                            self.exe, self.overlay, self.native_handler, 160, tag=self._overlay_tag()
                        )
                    )
                except ValueError as exc:
                    self.code_preview.setPlainText(str(exc))
                self.preview_tabs.setCurrentWidget(self.code_tab)
            else:
                self.code_preview.setPlainText(_tr('No native handler is associated with this entity.'))
            self.path_preview.set([], None, self.start_position(), self.others(), _tr('No event page'))
            self.status.setText(
                _tr(
                    "No statically resolved native scripts were found for this entity. Its "
                    "behaviour is in its handler code, shown in the Native code tab. The Model "
                    "tab shows its model."
                )
                if not self.bindings
                else _tr(
                    "Every page of this handler is hidden, because it belongs to another NPC or "
                    "was hidden by you. Tick “Show hidden pages” to see them."
                )
            )
            sign = (
                self.panel.sign_for_instance(self.instance)
                if hasattr(self.panel, 'sign_for_instance')
                else None
            )
            self.actions.blockSignals(True)
            self.actions.clear()
            lines = []
            body = []
            try:
                from game.native_code import decomp_view
                from game.events.event_preview import native_c

                tag = Path(self.panel.scene.overlay_path).stem
                text = (
                    decomp_view.function_with_callees(tag, self.native_handler)
                    if self.native_handler
                    else None
                ) or (native_c(self.exe, self.overlay, self.native_handler) if self.native_handler else '')
                from game.native_code import fun_names, game_names

                text = game_names.shown(text, tag)
                body = fun_names.rename(text, self.exe, self.overlay).split(chr(10)) if text else []
            except Exception:
                body = []
            if not body and not self.native_handler and getattr(self.instance, 'pickup', None) is not None:
                # A crystal or apple has no code of its own. The resident placement manager spawns
                # and runs all of them from their records.
                from game.native_code import decomp_view, game_names

                parts = [
                    decomp_view.function_text('MAIN', 0, n)
                    for n in (
                        'f_HandlePersistentPickupPlacementManagerActor',
                        'f_SpawnPersistentPickupPlacementTable',
                    )
                ]
                body = game_names.shown(chr(10).join(t for t in parts if t), 'MAIN').split(chr(10)) if any(parts) else []
            if body:
                lines += body
            else:
                lines.append(_tr("The handler could not be converted to C; see Handler code…"))
            if sign is not None:
                lines = [
                    _tr(
                        'Signpost: Tomba walks up and presses the action button; sign text {0} is shown:'
                    ).format(sign[0])
                ] + ['    ' + part for part in sign[1].split(chr(10))]
            note = self._item_summary()
            if note:
                lines += ['', note]
            coded = len(body) if sign is None else 0
            in_comment = False
            for n, line in enumerate(lines):
                item = QListWidgetItem(line)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if n < coded:
                    item.setData(CODE_ROLE, in_comment)
                    in_comment = c_syntax.spans(line, in_comment)[1]
                self.actions.addItem(item)
            self.actions.blockSignals(False)
            if sign is not None:
                shown = sign[1].replace(chr(10), ' / ')
                self.status.setText(
                    _tr(
                        'Signpost: Tomba reads it with the action button and sign text {0} shows: “{1}”. The sign bank is System chunk file 2; the slot picks the entry (resident table 0x800A4CA8).'
                    ).format(sign[0], shown)
                )
                self.code_preview.setPlainText(
                    _tr('Signpost (resident handler 0x80073CD8).')
                    + chr(10) * 2
                    + _tr('Shows sign text {0}:').format(sign[0])
                    + chr(10) * 2
                    + sign[1]
                )
                self.preview_tabs.setCurrentWidget(self.code_tab)
            self.update_enabled()
            return
        self.fill_conditions(binding)
        if index not in self.drafts:
            nodes = script.read_graph(script.reader(self.exe, self.overlay), self.bindings[index].script)
            self._separate_all(nodes)
            self.originals[index] = deepcopy(nodes)
            self.drafts[index] = nodes
        self.populate()

    def _conditions_ready(self, result):
        self._conditions_job = None
        self.__dict__.setdefault('_conditions', {}).update(result)
        self._CONDITIONS_KEPT[(self.native_handler, hash(self.overlay))] = dict(self._conditions)
        self._apply_page_filter()
        if self.status.text() == _tr("Finding the pages of this NPC…"):
            self.status.setText('')

    def _page_conditions(self, binding):
        """The tests that lead to a page, read once per page."""
        cache = self.__dict__.setdefault('_conditions', {})
        if binding.caller not in cache:
            try:
                cache[binding.caller] = script.page_conditions(
                    self.exe,
                    self.overlay,
                    self.native_handler,
                    binding.caller,
                    flow=self.__dict__.get('_flow'),
                )
            except (ValueError, IndexError, KeyError) as exc:
                cache[binding.caller] = [_tr('Not read: {0}').format(exc)]
        found = list(cache[binding.caller])
        for tests in getattr(binding, 'overridden', ()):
            found.insert(0, script.tests_else_text(list(tests)))
        for test in reversed(getattr(binding, 'tests', ()) or ()):
            found.insert(0, script.test_text(test))
        if getattr(binding, 'selector', None) is not None:
            field, value = binding.selector
            found.insert(0, f'NPC {script.ACTOR_FIELDS.get(field,"state")} (+0x{field:02X}) == {value}')
        return found

    def _hide_key(self):
        variant = script.variant_for(self.panel.scene, self.instance)
        return f'eventPages/hidden/{self.native_handler or 0:08X}/{"any" if variant is None else variant}'

    def _user_hidden(self):
        """Pages you hid for this kind of NPC (handler + variant), by script address."""
        import json
        from PyQt6.QtCore import QSettings

        try:
            return set(json.loads(QSettings('Tomba2Edit', 'Tomba2Edit').value(self._hide_key(), '[]')))
        except Exception:
            return set()

    def _save_user_hidden(self, values):
        import json
        from PyQt6.QtCore import QSettings

        QSettings('Tomba2Edit', 'Tomba2Edit').setValue(self._hide_key(), json.dumps(sorted(values)))

    def page_tab_menu(self, pos):
        n = self.pages.tabAt(pos)
        menu = QMenu(self)
        if n >= 0 and n < len(self.bindings) and self.pages.isTabVisible(n):
            hide = menu.addAction(_tr('Hide this page for this NPC'))
            hide.triggered.connect(lambda _=False, i=n: self._hide_page(i))
        if 0 <= n < len(self.bindings):
            binding = self.bindings[n]
            if getattr(binding, 'tests', None):
                menu.addSeparator()
                change = menu.addAction(_tr('Change this page’s conditions…'))
                change.triggered.connect(lambda _=False, i=n: self._edit_conditions(i))
                gone = menu.addAction(_tr("Remove this conditional page and use the original "
                                          "page again"))
                gone.triggered.connect(lambda _=False, i=n: self._remove_specific(i))
            elif not binding.table and getattr(binding, 'selector', None) is None:
                menu.addSeparator()
                make = menu.addAction(_tr('Add a copy of this page that runs only if…'))
                make.triggered.connect(lambda _=False, i=n: self._make_specific(i))
        mine = self._user_hidden()
        restore = menu.addAction(_tr("Show hidden pages again ({0})").format(len(mine)))
        restore.setEnabled(bool(mine))
        restore.triggered.connect(self._restore_pages)
        menu.addAction(_tr('Show hidden pages')).setCheckable(True)
        menu.actions()[-1].setChecked(self.show_others.isChecked())
        menu.actions()[-1].triggered.connect(lambda on: self.show_others.setChecked(bool(on)))
        menu.exec(self.pages.mapToGlobal(pos))

    def show_logic(self):
        if not self.bindings:
            return
        dialog = LogicDialog(self)
        if dialog.exec() and dialog.choice is not None:
            n = dialog.choice
            if not self.pages.isTabVisible(n):
                self.show_others.setChecked(True)
            self.pages.setCurrentIndex(n)

    def _unsaved_page_edits(self):
        return any(nodes != self.originals.get(page, nodes) for page, nodes in self.drafts.items())

    def _write_overlay(self, data):
        """Write a changed area file through the Level Editor's project files."""
        path = self.panel.scene.overlay_path
        if Path(path).read_bytes() != self.overlay:
            raise ValueError(_tr('The area file changed. Close and reopen Events first.'))
        self.panel._placement_files.update(self.panel._write_placement_files({path: data}))
        self.panel.scene.overlay_data = data
        self.panel._scene_memory_cache.clear()

    def _make_specific(self, n):
        """Add a copy of a page that runs only when conditions hold; the page it
        copies stays as the Else."""
        binding = self.bindings[n]
        variant = script.variant_for(self.panel.scene, self.instance)
        if not self.shared.isChecked():
            QMessageBox.information(
                self,
                _tr('Conditional page'),
                _tr(
                    'Tick “Apply shared script binding and dialogue-entry changes” first: '
                    'this changes the NPC’s native code.'
                ),
            )
            return
        if self._unsaved_page_edits():
            QMessageBox.information(
                self, _tr('Conditional page'), _tr("Apply or undo your page edits first.")
            )
            return
        dialog = PageConditionDialog(self, variant)
        if not dialog.exec():
            return
        tests = dialog.tests
        if not tests:
            QMessageBox.information(self, _tr('Conditional page'), _tr('Add at least one condition.'))
            return
        try:
            nodes = self.drafts.get(n) or script.read_graph(
                script.reader(self.exe, self.overlay), binding.script
            )
            data = script.specialise(self.exe, self.overlay, binding, deepcopy(nodes), tests)
            self._write_overlay(data)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('Conditional page'), str(exc))
            return
        self.reload_pages(data)
        mine = next(
            (
                i
                for i, b in enumerate(self.bindings)
                if b.tests and b.caller == binding.caller and script._same_tests(list(b.tests), tests)
            ),
            None,
        )
        if mine is not None:
            if not self.pages.isTabVisible(mine):
                self.show_others.setChecked(True)
            self.pages.setCurrentIndex(mine)
        self.status.setText(
            _tr("Added a copy that runs only if ")
            + ' and '.join(script.test_text(t) for t in tests)
            + _tr(": tab {0} ★. The original page is the Else.").format(
                mine + 1 if mine is not None else "?"
            )
        )

    def _edit_conditions(self, n=None):
        """Change the conditions of a conditional page made here, in place."""
        n = self.active if n is None else n
        if n is None or not 0 <= n < len(self.bindings):
            return
        binding = self.bindings[n]
        if not getattr(binding, 'tests', None):
            QMessageBox.information(
                self,
                _tr('Page conditions'),
                _tr(
                    "These conditions are part of the NPC’s code. Use “Add a copy of this page "
                    "that runs only if…” to make a page with conditions that you can change."
                ),
            )
            return
        if not self.shared.isChecked():
            QMessageBox.information(
                self,
                _tr('Page conditions'),
                _tr(
                    'Tick “Apply shared script binding and dialogue-entry changes” first: '
                    'this changes the NPC’s native code.'
                ),
            )
            return
        if self._unsaved_page_edits():
            QMessageBox.information(
                self, _tr('Page conditions'), _tr("Apply or undo your page edits first.")
            )
            return
        variant = getattr(self.panel.scene, 'event_variants', {}).get(getattr(self.instance, 'index', None))
        dialog = PageConditionDialog(self, variant, tests=[dict(t) for t in binding.tests])
        if not dialog.exec():
            return
        tests = dialog.tests
        if not tests:
            QMessageBox.information(
                self,
                _tr('Page conditions'),
                _tr(
                    "A page needs at least one condition. To remove the page, use the tab menu."
                ),
            )
            return
        if script._same_tests(list(binding.tests), tests):
            return
        try:
            nodes = self.drafts.get(n) or script.read_graph(
                script.reader(self.exe, self.overlay), binding.script
            )
            data = script.respecialise(
                self.exe, self.overlay, self.native_handler, binding, deepcopy(nodes), tests
            )
            self._write_overlay(data)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('Page conditions'), str(exc))
            return
        self.reload_pages(data)
        mine = next(
            (i for i, b in enumerate(self.bindings) if b.tests and script._same_tests(list(b.tests), tests)),
            None,
        )
        if mine is not None:
            if not self.pages.isTabVisible(mine):
                self.show_others.setChecked(True)
            self.pages.setCurrentIndex(mine)
        self.status.setText(
            _tr('The page now runs when ') + ' and '.join(script.test_text(t) for t in tests) + '.'
        )

    def _remove_specific(self, n):
        binding = self.bindings[n]
        if self._unsaved_page_edits():
            QMessageBox.information(
                self, _tr('NPC-specific page'), _tr("Apply or undo your page edits first.")
            )
            return
        if not self.shared.isChecked():
            QMessageBox.information(
                self,
                _tr('NPC-specific page'),
                _tr('Tick “Apply shared script binding and dialogue-entry changes” first.'),
            )
            return
        if (
            QMessageBox.question(
                self,
                _tr('Conditional page'),
                _tr("Remove this page? The NPC uses the original page again, and the copy is "
                    "deleted."),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            data = script.unspecialise(self.exe, self.overlay, binding)
            self._write_overlay(data)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('NPC-specific page'), str(exc))
            return
        self.reload_pages(data)
        self.status.setText(_tr('The conditional page is removed.'))

    def _hide_page(self, n):
        """Take a page off this NPC's tabs. Only what the editor shows changes;
        the game still runs the page for whoever its code gives it to."""
        mine = self._user_hidden()
        mine.add(f'{self.bindings[n].caller:08X}:{self.bindings[n].script:08X}')
        self._save_user_hidden(mine)
        self._apply_page_filter()
        self.status.setText(
            _tr(
                'Page hidden for this NPC (right-click a tab → “Show the pages I hid again” to bring it back). '
                'The game itself is unchanged.'
            )
        )

    def _restore_pages(self):
        self._save_user_hidden(set())
        self._apply_page_filter()
        self.status.setText(_tr("The hidden pages are shown again."))

    def _page_masters(self):
        """{page index: the dialogue masters used by its Show text rows}"""
        if '_masters' not in self.__dict__ or self.__dict__.get('_masters_for') is not self.bindings:
            read = script.reader(self.exe, self.overlay)
            found = {}
            for n, binding in enumerate(self.bindings):
                try:
                    rows = script.read_graph(read, binding.script)
                except ValueError:
                    rows = []
                found[n] = {
                    c.operands[0] & 0xFFF
                    for c in rows
                    if c.opcode in (0, 1) and c.operands[1] >= 0 or c.opcode in (0, 1)
                }
            self._masters = found
            self._masters_for = self.bindings
        return self._masters

    def _fill_talk_filter(self, masters):
        """The "Talks from" choices (once per set of pages); the master chosen, or None."""
        wanted = sorted({m for found in masters.values() for m in found})
        have = [self.talk_filter.itemData(i) for i in range(1, self.talk_filter.count())]
        if have != wanted or self.talk_filter.count() == 0:
            keep = self.talk_filter.currentData()
            self.talk_filter.blockSignals(True)
            self.talk_filter.clear()
            self.talk_filter.addItem(_tr('any dialogue'), None)
            for m in wanted:
                pages = sum(1 for found in masters.values() if m in found)
                self.talk_filter.addItem(
                    _tr('dialogue {0} ({1} page{2})').format(m, pages, "s" if pages != 1 else ""), m
                )
            i = self.talk_filter.findData(keep)
            self.talk_filter.setCurrentIndex(max(i, 0))
            self.talk_filter.blockSignals(False)
        return self.talk_filter.currentData()

    def _apply_page_filter(self, *_args, initial=False):
        """Hide the pages a shared handler keeps for other NPCs (their variant
        test fails for this NPC's scene record), unless asked to show them."""
        variant = getattr(self.panel.scene, 'event_variants', {}).get(getattr(self.instance, 'index', None))
        hidden = set()
        self._by_hand = set()
        if variant is not None and self.native_handler and self.bindings:
            # A shared loader call can select different scripts for different NPCs.
            # Match full bindings after constraining native flow to this identity;
            # mutable quest flags and phase counters remain unknown.
            key = (self.native_handler, variant, hash(self.exe), hash(self.overlay))
            identity = lambda b: (b.caller, b.script, b.hi_at, b.lo_at, b.selector)
            if key not in self._SLOT_KEPT:
                try:
                    own = script.pages_for_variant(self.exe, self.overlay, self.native_handler, variant)
                    self._SLOT_KEPT[key] = None if own is None else {identity(b) for b in own}
                except Exception:
                    self._SLOT_KEPT[key] = None
            own = self._SLOT_KEPT[key]
            if own is not None:
                hidden |= {n for n, b in enumerate(self.bindings) if not b.table and identity(b) not in own}
            cache = self.__dict__.setdefault('_conditions', {})
            kept = self._CONDITIONS_KEPT.get((self.native_handler, hash(self.overlay)))
            if kept:
                cache.update(kept)
            missing = [
                b.caller
                for n, b in enumerate(self.bindings)
                if not b.table and b.caller not in cache and (n not in hidden or self.show_others.isChecked())
            ]
            if missing and not self.__dict__.get('_conditions_job'):
                job = self._conditions_job = ConditionsDecode(
                    self.exe, self.overlay, self.native_handler, sorted(set(missing)), self
                )
                job.decoded.connect(self._conditions_ready)
                job.start()
                self.status.setText(_tr("Finding the pages of this NPC…"))
        mine = self._user_hidden()
        for n, binding in enumerate(self.bindings):
            if f'{binding.caller:08X}:{binding.script:08X}' in mine and n not in hidden:
                hidden.add(n)
                self._by_hand.add(n)
        self._other_pages = hidden
        show = self.show_others.isChecked()
        masters = self._page_masters()
        chosen = self._fill_talk_filter(masters)
        quiet = set()
        if chosen is not None:
            quiet = {n for n, found in masters.items() if found and chosen not in found}
        for n in range(self.pages.count()):
            self.pages.setTabVisible(n, (show or n not in hidden) and n not in quiet)
        self._renumber_tabs()
        hidden = hidden | quiet
        self.show_others.setEnabled(bool(hidden))
        self.show_others.setText(
            _tr('Show hidden pages')
            + (_tr(' ({0} hidden)').format(len(hidden)) if hidden and not show else '')
        )
        if hidden:
            self.show_others.setToolTip(
                (
                    _tr('This NPC’s scene-record variant is {0}; ').format(variant)
                    if variant is not None
                    else ''
                )
                + _tr(
                    "{0} page(s) are hidden: pages for another variant of a shared handler, and "
                    "pages that you hid (right-click a tab). Tick to show all of them."
                ).format(len(hidden))
            )
        if self._shown_page() < 0:
            first = next(
                (n for n in range(self.pages.count()) if self.pages.isTabVisible(n)),
                self.pages.currentIndex(),
            )
            self.pages.blockSignals(initial)
            self.pages.setCurrentIndex(first)
            self.pages.blockSignals(False)
        shown = self._shown_page()  # the tab bar sends no signal when the last tab is removed or the first one is added
        if not initial and shown != (-1 if self.active is None else self.active) and self.bindings:
            self.page_changed(shown)

    def _shown_page(self):
        """The visible page, or -1 if every page is hidden. The handler is shown then, not another
        NPC's page.
        """
        n = self.pages.currentIndex()
        return n if self.pages.isTabVisible(n) else -1

    def _renumber_tabs(self):
        """Number the tabs you can see 1, 2, 3 ... : a page keeps its place in the handler's whole list internally, but
        counting in that list showed a tab strip starting at 29 once the other NPCs' pages were hidden."""
        import re

        count = 0
        for n in range(self.pages.count()):
            if not self.pages.isTabVisible(n):
                continue
            text = self.pages.tabText(n)
            match = re.match(r'^\d+(.*)$', text)
            if match:
                count += 1
                self.pages.setTabText(n, f'{count}{match.group(1)}')

    def _item_summary(self):
        """One line on the items this NPC's handler checks, gives and takes ('' if none)."""
        if self.__dict__.get('_items_note') is not None:
            return self._items_note
        text = ''
        try:
            from game.native_code import item_scan

            tag = Path(self.panel.scene.overlay_path).stem
            found = (
                item_scan.scan_handler(self.exe, self.overlay, self.native_handler, item_scan._symbols(tag))
                if self.native_handler
                else None
            )
            names = script._names.get('items', {})
            label = lambda ids: ', '.join(f'{names.get(n,n)}' for n in sorted(ids))
            parts = [
                f'{word} {label(found[key])}'
                for key, word in (
                    ('used', _tr('Reacts to Tomba using')),
                    ('has', _tr('Checks')),
                    ('script', _tr('Page rows use')),
                    ('gives', _tr('Gives')),
                    ('takes', _tr('Takes')),
                )
                if found and found[key]
            ]
            if found and found['spawns_used']:
                parts.append(_tr("accepts any item used on it"))
            for low, high in sorted(found['used_ranges']) if found else ():
                parts.append(_tr('reacts to items {0}-{1}').format(low, high))
            if (
                found
                and found['reads_used']
                and not found['used']
                and not found['used_ranges']
                and not found['spawns_used']
            ):
                parts.append(_tr('reads which item was used'))
            if found and found['routines']:
                parts.append(_tr('item routines: ') + ', '.join(sorted(found['routines'])))
            text = _tr('Items: ') + ' · '.join(parts) if parts else ''
        except Exception:
            text = ''
        self._items_note = text
        return text
