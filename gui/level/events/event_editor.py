"""Native event pages and an editable, relocatable action stack."""

from copy import deepcopy
from pathlib import Path
from PyQt6.QtCore import Qt, QTimer, QSize
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QFormLayout,
    QSpinBox,
    QPushButton,
    QMessageBox,
    QCheckBox,
    QWidget,
    QPlainTextEdit,
    QSplitter,
    QTabWidget,
    QTabBar,
    QGroupBox,
    QLineEdit,
    QFrame,
    QGridLayout,
    QStyle,
    QMenu,
    QInputDialog,
)
import resources
from game.native_code import native_blocks
from gui.level.events import c_syntax, script_blocks
from game.events import event_script as script
from gui import theme
from gui.i18n import tr as _tr


from gui.level.events.action_groups import (
    ANIMATION_OPS,
    CAMERA_OPS,
    MODEL_TAB_OPS,
    PATH_TAB_OPS,
    TEXT_TAB_OPS,
    TOMBA_OPS,
)
from gui.level.events.decoders import BlockDecode, CatalogueDecode, ProgressDecode
from gui.level.events.event_rows import GROUP_ROLE, ROW_ROLE, RowDelegate, row_colour
from gui.level.events.event_dialogs import (
    CommandDialog,
    DialoguePicker,
    DragSpinBox,
    EventCommandDialog,
    MessagePicker,
    MoveTurnDialog,
    ShowTextDialog,
    plain_line,
)
from gui.level.events.viewport_preview import PathPreview, ViewportPreview
from gui.level.events.editor_pages import PagesMixin
from gui.level.events.editor_code import CodeMixin
from gui.level.events.editor_sound import SoundMixin
from gui.level.events.editor_playback import PlaybackMixin


class EventEditor(PlaybackMixin, SoundMixin, CodeMixin, PagesMixin, QDialog):
    _SLOT_KEPT = {}  # (handler, slot, main, overlay) -> reachable binding identities
    _CONDITIONS_KEPT = {}  # (handler, area file) -> the tests on the way to each page, kept between openings

    def __init__(self, panel, instance, handler=None):
        super().__init__(panel)
        self.panel, self.instance = panel, instance
        self.setWindowTitle(_tr('Event Editor - ') + instance.label)
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(1320, 840)
        self.exe = Path(panel.exe_path).read_bytes()
        self.overlay = Path(panel.scene.overlay_path).read_bytes()
        script.load_names(self.exe, panel.exe_path)
        handler = handler or script.handler_for(panel.scene, instance)
        self.native_handler = handler
        self.bindings = script.discover(self.exe, self.overlay, handler) if handler else []
        self.bindings += self._conversation_bindings(self.bindings)
        self.originals = {}
        self.drafts = {}
        self.active = None
        self.selected = None
        self.bank = None
        self.bank_address = None
        self.linked_entry = None
        self.voice_job = None
        self.items = None
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        # RPG Maker 2003 event editor layout: Name + page buttons, page
        # tabs, settings on the left, "@>" Contents on the right.
        style = self.style()
        icon = QStyle.StandardPixmap
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        name_box = QGroupBox(_tr('Name'))
        name_layout = QVBoxLayout(name_box)
        name_layout.setContentsMargins(6, 2, 6, 6)
        self.name_field = QLineEdit(instance.label)
        self.name_field.setReadOnly(True)
        self.name_field.setFixedWidth(240)
        name_layout.addWidget(self.name_field)
        top.addWidget(name_box)

        def big(text, pixmap, tip):
            b = QPushButton(text)
            b.setIcon(style.standardIcon(pixmap))
            b.setMinimumSize(140, 30)
            b.setToolTip(tip)
            top.addWidget(b, 0, Qt.AlignmentFlag.AlignBottom)
            return b

        self.add = big(
            _tr('Insert Command…'),
            icon.SP_FileDialogNewFolder,
            _tr('Insert a command before the selected one (Ins).'),
        )
        self.add.clicked.connect(lambda: self.insert())
        self.revert = big(
            _tr('Revert Page'),
            icon.SP_BrowserReload,
            _tr("Restore this page to its state when the editor was opened."),
        )
        self.revert.clicked.connect(self.revert_page)
        self.undo_button = big(_tr('Undo'), icon.SP_ArrowBack, _tr('Undo the last event edit (Ctrl+Z).'))
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = big(_tr('Redo'), icon.SP_ArrowForward, _tr('Redo (Ctrl+Y or Ctrl+Shift+Z).'))
        self.redo_button.clicked.connect(self.redo)
        top.addStretch()
        outer.addLayout(top)
        # Pages: the native scripts this entity's code loads.
        self.pages = QTabBar()
        self.pages.setExpanding(False)
        self.pages.setDrawBase(False)
        self.pages.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pages.customContextMenuRequested.connect(self.page_tab_menu)
        for n, binding in enumerate(self.bindings):
            self._add_page_tab(n, binding)
        if not self.bindings:
            self.pages.addTab(_tr('Handler'))
            self.pages.setTabToolTip(0, _tr("No event script; the behaviour is in the native "
                                            "handler code."))
        # Tabs flush on a raised pane, as a tab widget draws them.
        paged = QVBoxLayout()
        paged.setSpacing(0)
        paged.addWidget(self.pages)
        page_frame = QFrame()
        page_frame.setFrameShape(QFrame.Shape.Panel)
        page_frame.setFrameShadow(QFrame.Shadow.Raised)
        page_frame.setLineWidth(2)
        paged.addWidget(page_frame, 1)
        outer.addLayout(paged, 1)
        body = QHBoxLayout(page_frame)
        body.setContentsMargins(6, 6, 6, 6)
        body.setSpacing(6)
        left_widget = QWidget()
        left_widget.setFixedWidth(360)
        left = QVBoxLayout(left_widget)
        left.setContentsMargins(0, 0, 0, 0)
        body.addWidget(left_widget)
        # Page: address of the script.
        page_box = QGroupBox(_tr('Page'))
        page_form = QFormLayout(page_box)
        self.page_fields = {}
        for key, label in (
            ('script', _tr('Script')),
            ('caller', _tr('Loaded at')),
            ('count', _tr('Commands')),
            ('handler', _tr('Handler')),
            ('music', _tr('Music')),
        ):
            field = QLineEdit()
            field.setReadOnly(True)
            self.page_fields[key] = field
            if key == 'music':
                from gui.level.drawing import pixel_icons

                row = QHBoxLayout()
                row.setSpacing(4)
                row.addWidget(field, 1)
                self.music_player_button = QPushButton()
                self.music_player_button.setFixedSize(26, 22)
                self.music_player_button.setIcon(QIcon(pixel_icons.pixmap('speaker', 16)))
                self.music_player_button.setIconSize(QSize(16, 16))  # 1:1 with the grid: no smoothing
                self.music_player_button.setToolTip(
                    _tr(
                        "Conversation music: listen to the cues and choose the one started by "
                        "this NPC, or by every NPC here."
                    )
                )
                self.music_player_button.clicked.connect(self.open_music_player)
                row.addWidget(self.music_player_button)
                page_form.addRow(label, row)
            else:
                page_form.addRow(label, field)
        self.talk_filter = QComboBox()
        self.talk_filter.setToolTip(
            _tr(
                "Show only the pages that use one dialogue. A shared handler is used by several "
                "NPCs with different dialogues. Pages without text are always shown."
            )
        )
        self.talk_filter.currentIndexChanged.connect(lambda _=0: self._apply_page_filter())
        page_form.addRow(_tr('Talks from'), self.talk_filter)
        self.show_others = QCheckBox(_tr('Show hidden pages'))
        self.show_others.toggled.connect(self._apply_page_filter)
        self.show_others.setToolTip(
            _tr(
                "A handler shared by several NPCs can start pages of the other ones. They are "
                "distinguished by the scene record’s variant. Tick to show those pages too."
            )
        )
        page_form.addRow('', self.show_others)
        self.logic_button = QPushButton(_tr('Event conditions…'))
        self.logic_button.clicked.connect(self.show_logic)
        self.logic_button.setToolTip(
            _tr("The tests in this NPC’s code before each page starts, as a tree.")
        )
        page_form.addRow('', self.logic_button)
        self.handler_code_button = QPushButton(_tr('Handler code…'))
        self.handler_code_button.setToolTip(
            _tr(
                "The code of this NPC: the decompiled C (if the project has it) and the "
                "disassembly. Dialogue, item and recipe logic without a page is here."
            )
        )
        self.handler_code_button.clicked.connect(self.show_handler_code)
        page_form.addRow('', self.handler_code_button)
        left.addWidget(page_box)
        # RPG Maker's Graphic and Conditions, side by side as there.
        looks = QHBoxLayout()
        looks.setSpacing(6)
        graphic_box = QGroupBox(_tr('Graphic'))
        graphic = QVBoxLayout(graphic_box)
        graphic.setContentsMargins(4, 4, 4, 4)
        from formats.models.smst_viewer import SMSTViewer

        self.avatar = SMSTViewer(graphic_box)
        self.avatar.spread = False
        self.avatar.misty = False
        self.avatar.spread_action.setVisible(False)
        for extra in (self.avatar.toolbar, self.avatar.stats_label, self.avatar.controls_label):
            extra.hide()
        self.avatar.setFixedSize(112, 112)
        graphic.addWidget(self.avatar)
        looks.addWidget(graphic_box)
        conditions_box = QGroupBox(_tr('Conditions'))
        conditions = QVBoxLayout(conditions_box)
        conditions.setContentsMargins(4, 4, 4, 4)
        self.conditions = QListWidget()
        self.conditions.setWordWrap(True)
        self.conditions.setToolTip(
            _tr(
                "The tests in the native handler before this page starts. “?” is a value set in "
                "another part of the code."
            )
        )
        conditions.addWidget(self.conditions)
        self.items_label = QLabel()
        self.items_label.setWordWrap(True)
        self.items_label.setToolTip(
            _tr(
                "How this NPC’s code uses items, from a static scan (docs/npc-item-scan.md lists "
                "every area). “Checks” means that it reads the inventory, for a test or for "
                "display."
            )
        )
        conditions.addWidget(self.items_label)
        self.edit_conditions_button = QPushButton(_tr('Change conditions…'))
        self.edit_conditions_button.setEnabled(False)
        self.edit_conditions_button.setToolTip(
            _tr(
                "Change when this page runs, from lists of items, events and story bytes. Works "
                "on pages made with “Add a copy of this page that runs only if…”; conditions "
                "from the NPC’s own code are shown but cannot be changed here."
            )
        )
        self.edit_conditions_button.clicked.connect(lambda: self._edit_conditions())
        conditions.addWidget(self.edit_conditions_button)
        looks.addWidget(conditions_box, 1)
        left.addLayout(looks)
        # Command: the selected row's parameters and preview.
        command_box = QGroupBox(_tr('Command'))
        command = QVBoxLayout(command_box)
        self.flow = QLabel()
        self.flow.setWordWrap(True)
        command.addWidget(self.flow)
        self.form_widget = QWidget()
        self.form = QFormLayout(self.form_widget)
        self.form.setContentsMargins(0, 0, 0, 0)
        command.addWidget(self.form_widget)
        self.raw = QCheckBox(_tr('Edit raw parameters of undecoded actions'))
        self.raw.toggled.connect(lambda _: self.select_action(self.actions.currentRow()))
        command.addWidget(self.raw)
        self.fields = []
        play_row = QHBoxLayout()
        self.play_button = QPushButton(_tr('Play'))
        self.play_button.setIcon(style.standardIcon(icon.SP_MediaPlay))
        self.play_button.setToolTip(
            _tr(
                'Preview the selected action again: moves and camera in the level viewport, text, voice, sound and animation here.'
            )
        )
        self.play_button.clicked.connect(lambda: self.play_selected(manual=True))
        self.autoplay = QCheckBox(_tr('Autoplay'))
        self.autoplay.setChecked(True)
        self.autoplay.setToolTip(_tr('Preview each action as soon as it is selected.'))
        self.timeline_box = QCheckBox(_tr('Simulation preview'))
        self.timeline_box.setToolTip(
            _tr(
                "Timeline: selecting a row shows the entity and camera after all events up to "
                "that row. Closing the editor restores everything."
            )
        )
        self.timeline_box.toggled.connect(self.timeline_toggled)
        self.expand_blocks = QCheckBox(_tr('Expand blocks'))
        self.expand_blocks.setChecked(True)
        self.expand_blocks.setToolTip(
            _tr('Show the actions inside each script block (◆). Untick for one line each.')
        )
        self.expand_blocks.toggled.connect(self.toggle_blocks)
        self.block_player = script_blocks.BlockPlayer(self)
        self.block_job = None
        self._simulated = {}
        play_row.addWidget(self.play_button)
        play_row.addWidget(self.autoplay)
        play_row.addWidget(self.timeline_box)
        play_row.addStretch()
        command.addLayout(play_row)
        edit_grid = QGridLayout()
        edit_grid.setSpacing(4)
        self.add_after = QPushButton(_tr('Insert After…'))
        self.add_after.clicked.connect(self.insert_after)
        self.remove = QPushButton(_tr('Delete'))
        self.remove.clicked.connect(self.delete)
        self.up = QPushButton(_tr('Move Up'))
        self.up.clicked.connect(lambda: self.move(-1))
        self.down = QPushButton(_tr('Move Down'))
        self.down.clicked.connect(lambda: self.move(1))
        self.edit_button = QPushButton(_tr('Edit…'))
        self.edit_button.clicked.connect(self.edit_row)
        self.edit_button.setToolTip(
            _tr('Edit the command: its parameters and previews (double-click or Space).')
        )
        for n, b in enumerate((self.edit_button, self.add_after, self.remove, self.up, self.down)):
            edit_grid.addWidget(b, n // 2, n % 2)
        command.addLayout(edit_grid)
        left.addWidget(command_box)
        left.addStretch()
        # Contents and the previews that follow the selection.
        right = QSplitter(Qt.Orientation.Vertical)
        body.addWidget(right, 1)
        contents_box = QGroupBox(_tr('Contents'))
        contents = QVBoxLayout(contents_box)
        contents.setContentsMargins(4, 4, 4, 4)
        self.actions = QListWidget()
        self.actions.setFont(QFont('Verdana', 9) if theme.is_grey() else QFont('Consolas', 9))
        self.actions.setItemDelegate(RowDelegate(self.actions))
        self.actions.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.actions.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.actions.customContextMenuRequested.connect(self.row_menu)
        self.actions.itemDoubleClicked.connect(lambda *_: self.edit_row())
        contents.addWidget(self.actions)
        contents.addWidget(self.expand_blocks)
        right.addWidget(contents_box)
        preview_box = QGroupBox(_tr('Preview'))
        preview_layout = QVBoxLayout(preview_box)
        preview_layout.setContentsMargins(4, 4, 4, 4)
        self.preview_tabs = QTabWidget()
        preview_layout.addWidget(self.preview_tabs)
        # Editing uses a popup (CommandDialog) with the parameters and previews. It is created now,
        # so that the GL views are never moved to another window.
        self.command_dialog = CommandDialog(self)
        self.command_dialog.body.addWidget(preview_box, 1)
        self.command_dialog.body.insertWidget(0, self.form_widget)
        self.command_dialog.body.insertWidget(1, self.raw)
        text_tab = QWidget()
        text_layout = QVBoxLayout(text_tab)
        self.preview_tabs.addTab(text_tab, _tr('Dialogue / voice'))
        self.model_tab = QWidget()
        self.model_layout = QVBoxLayout(self.model_tab)
        self.preview_model_button = QPushButton(_tr('Preview selected entity / action'))
        self.preview_model_button.clicked.connect(self.preview_model_action)
        self.tomba_button = QPushButton(_tr('Play on Tomba'))
        self.tomba_button.clicked.connect(self.preview_tomba_animation)
        self.tomba_button.setToolTip(_tr('Tomba’s animation from this command, on Tomba’s model.'))
        model_buttons = QHBoxLayout()
        model_buttons.addWidget(self.preview_model_button, 1)
        model_buttons.addWidget(self.tomba_button, 1)
        self.model_layout.addLayout(model_buttons)
        self.model_note = QLabel(_tr('Model previews run only when requested.'))
        self.model_note.setWordWrap(True)
        self.model_layout.addWidget(self.model_note)
        self.sprite_preview = QLabel()
        self.sprite_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.model_layout.addWidget(self.sprite_preview)
        # Made now, not on the first preview: a GL widget added to a window
        # already on screen makes Qt recreate the native window, which drops
        # it back where a new window opens.
        from formats.models.smst_viewer import SMSTViewer

        self.model_viewer = SMSTViewer(self.model_tab)
        self.model_viewer.spread = False
        self.model_viewer.spread_action.setVisible(False)
        self._vram_set = False
        self.model_layout.addWidget(self.model_viewer, 1)
        self.preview_tabs.addTab(self.model_tab, _tr('Model / animation'))
        # Animation on the left, the line and its voice on the right.
        self.preview_tabs.removeTab(self.preview_tabs.indexOf(self.model_tab))
        self.preview_tabs.removeTab(self.preview_tabs.indexOf(text_tab))
        self.both_tab = QSplitter(Qt.Orientation.Horizontal)
        self.both_tab.addWidget(self.model_tab)
        self.both_tab.addWidget(text_tab)
        self.both_tab.setSizes([520, 460])
        # A page taken out of a tab widget stays hidden; show both in the splitter.
        self.model_tab.show()
        text_tab.show()
        self.preview_tabs.addTab(self.both_tab, _tr('Model and dialogue'))
        self.path_preview = PathPreview()
        self.preview_tabs.addTab(self.path_preview, _tr('Scene path'))
        code_tab = QWidget()
        code_layout = QVBoxLayout(code_tab)
        code_layout.setContentsMargins(0, 0, 0, 0)
        code_bar = QHBoxLayout()
        self.code_edit = QPushButton(_tr('Edit code'))
        self.code_edit.setCheckable(True)
        self.code_edit.setToolTip(
            _tr("Edit the instructions shown here. A changed line is assembled at its own "
                "address.")
        )
        self.code_edit.toggled.connect(self.edit_code)
        self.code_save = QPushButton(_tr('Save code'))
        self.code_save.clicked.connect(self.save_code)
        self.code_undo = QPushButton(_tr('Undo'))
        self.code_redo = QPushButton(_tr('Redo'))
        self.code_discard = QPushButton(_tr('Discard'))
        self.code_discard.clicked.connect(lambda: self.code_edit.setChecked(False))
        for b in (self.code_edit, self.code_save, self.code_undo, self.code_redo, self.code_discard):
            code_bar.addWidget(b)
        # One Play button per sound the shown routine makes - see _sound_buttons.
        self.code_sounds = QHBoxLayout()
        code_bar.addLayout(self.code_sounds)
        code_bar.addStretch()
        code_layout.addLayout(code_bar)
        self.code_preview = QPlainTextEdit()
        self.code_preview.setReadOnly(True)
        self.code_preview.setFont(QFont('Consolas', 9))
        self.code_preview.setUndoRedoEnabled(True)
        c_syntax.CHighlighter(self.code_preview)
        self.code_undo.clicked.connect(self.code_undo_step)
        self.code_redo.clicked.connect(self.code_redo_step)
        code_layout.addWidget(self.code_preview, 1)
        # Editing: a table where only each instruction's number can change.
        from PyQt6.QtWidgets import QTableWidget, QHeaderView, QAbstractItemView

        self.code_table = QTableWidget(0, 3)
        self.code_table.setHorizontalHeaderLabels([_tr('Address'), _tr('Instruction'), _tr('Value')])
        self.code_table.setFont(QFont('Consolas', 9))
        self.code_table.verticalHeader().setVisible(False)
        self.code_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.code_table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.code_table.itemChanged.connect(self._code_cell_changed)
        self.code_table.hide()
        code_layout.addWidget(self.code_table, 1)
        self._code_rows = []
        self._code_done = []
        self._code_undone = []
        self._code_replaying = False
        self._code_last = {}
        self._code_calls = []
        self.code_tab = code_tab
        self.preview_tabs.addTab(code_tab, _tr('Native code'))
        for b in (self.code_save, self.code_undo, self.code_redo, self.code_discard):
            b.setEnabled(False)
        self.animation_job = None
        self.animation_frames = []
        self.animation_tick = 0
        self.animation_loop = None
        self.animation_kind = 'actor'
        self.tomba_job = None
        self.camera_job = None
        self._tomba_cache = {}
        self._field_timer = QTimer(self)
        self._field_timer.setSingleShot(True)
        self._field_timer.setInterval(300)
        self._field_timer.timeout.connect(self.refresh_preview)
        self.preview_generation = 0
        self.animation_timer = QTimer(self)
        self.animation_timer.setInterval(33)
        self.animation_timer.timeout.connect(self.advance_animation)
        self.text_choices = QComboBox()
        self.text_choices.currentIndexChanged.connect(self.choose_text)
        text_layout.addWidget(self.text_choices)
        text_buttons = QHBoxLayout()
        self.pick_text = QPushButton(_tr(_tr('Choose dialogue…')))
        self.pick_text.clicked.connect(self.choose_for_row)
        self.pick_text.setToolTip(
            _tr('Pick the dialogue master and entry this action shows, from the area’s TXTD.')
        )
        self.goto_txtd = QPushButton(_tr('Go to TXTD in IDX'))
        self.goto_txtd.clicked.connect(self.go_to_txtd)
        self.goto_txtd.setToolTip(_tr('Open this area’s dialogue file in the Indexed View, on this entry.'))
        self.split_text = QPushButton(_tr('Separate text and animation'))
        self.split_text.setToolTip(
            _tr(
                'Turn this action into Play animation, Show text and Play animation -1 (back to rest) - the same behaviour as separate blocks.'
            )
        )
        self.split_text.clicked.connect(self.split_presentation)
        self.music_button = QPushButton(_tr('Play music cue'))
        self.music_button.setIcon(style.standardIcon(icon.SP_MediaPlay))
        self.music_button.clicked.connect(self.play_music)
        for b in (self.pick_text, self.goto_txtd, self.split_text, self.music_button):
            text_buttons.addWidget(b)
        text_buttons.addStretch()
        text_layout.addLayout(text_buttons)
        self.pick_text.setEnabled(False)
        self.goto_txtd.setEnabled(False)
        self.split_text.setEnabled(False)
        self.music_button.setEnabled(False)
        self.text_preview = QPlainTextEdit()
        self.text_preview.setPlaceholderText(_tr('Select a conversation or message action to see its text.'))
        self.text_preview.setReadOnly(True)
        self.text_preview.setToolTip(_tr("The text of this command. Edit it here; OK saves it."))
        text_layout.addWidget(self.text_preview, 1)
        voice_row = QHBoxLayout()
        self.play_voice = QPushButton(_tr('Play linked voice'))
        self.play_voice.clicked.connect(self.decode_voice)
        self.sound_button = QPushButton(_tr('Play action sound'))
        self.sound_button.clicked.connect(self.play_sound)
        voice_row.addWidget(self.play_voice)
        voice_row.addWidget(self.sound_button)
        voice_row.addStretch()
        text_layout.addLayout(voice_row)
        self.play_voice.setEnabled(False)
        self.sound_button.setEnabled(False)
        # Event Command choices: what Insert offers, labelled as before.
        names = {
            0: _tr('Show text…'),
            1: _tr('Show text + gesture…'),
            11: _tr('Start conversation music'),
            36: _tr('This actor: move to a position'),
            35: _tr('This actor: move along an axis'),
            17: _tr('This actor: set position'),
            31: _tr('This actor: turn to an angle'),
        }
        self.command_choices = [
            (_tr(names.get(op, script.LABELS[op])), op)
            for op in script.INSERTABLE
            if op not in script.MOVE_TURN_OPS
        ]
        self.command_choices += [
            (_tr(label), (op, tuple(values)))
            for label, op, values in script.INSERT_VARIANTS
            if op not in script.MOVE_TURN_OPS
        ]
        self.command_choices += [(_tr('Move / Turn…'), 'Move / Turn…')]
        self.command_choices += [
            (_tr('If event state…'), 'If event state…'),
            (_tr('If area progress…'), 'If area progress…'),
        ]
        from PyQt6.QtGui import QKeySequence, QShortcut

        self._undo, self._redo, self._text_session = [], [], None
        for keys, slot in (('Ctrl+Z', self.undo), ('Ctrl+Y', self.redo), ('Ctrl+Shift+Z', self.redo)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(slot)
        for keys, slot in (
            ('Ins', lambda: self.insert()),
            ('Del', self.delete_if_allowed),
            ('Space', self.edit_row),
            ('Ctrl+Up', lambda: self.move_if_allowed(-1)),
            ('Ctrl+Down', lambda: self.move_if_allowed(1)),
        ):
            shortcut = QShortcut(QKeySequence(keys), self.actions)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(slot)
        # Bottom: shared-write switch, status, OK / Cancel / Apply / Help.
        bottom = QHBoxLayout()
        self.shared = QCheckBox(_tr('Apply shared script binding and dialogue-entry changes'))
        self.shared.setToolTip(
            _tr(
                'This edits the selected native call site. Other actors that use it receive the same changes.'
            )
        )
        left_bottom = QVBoxLayout()
        left_bottom.addWidget(self.shared)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        left_bottom.addWidget(self.status)
        bottom.addLayout(left_bottom, 1)
        self.ok_button = QPushButton(_tr('OK'))
        self.ok_button.clicked.connect(self.ok)
        close = QPushButton(_tr('Cancel'))
        close.clicked.connect(self.reject)
        self.save = QPushButton(_tr('Apply'))
        self.save.clicked.connect(lambda: self.apply(close=False))
        help_button = QPushButton(_tr('Help'))
        help_button.clicked.connect(self.show_help)
        for b in (self.ok_button, close, self.save, help_button):
            b.setFixedWidth(88)
            bottom.addWidget(b, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(bottom)
        self.pages.currentChanged.connect(self.page_changed)
        self.actions.currentRowChanged.connect(self.row_chosen)
        self.viewport = ViewportPreview(self)
        self._entity_frames = {}
        self._zippo_frames = {}
        self._camera_key = None
        self.frames_jobs = []
        self.timeline_box.setChecked(True)
        self.shared.toggled.connect(self.update_enabled)
        self._undo_state()
        self._apply_page_filter(initial=True)
        self.page_changed(self._shown_page())
        QTimer.singleShot(0, self.show_avatar)

    def fill_conditions(self, binding):
        self.items_label.setText(self._item_summary())
        self.items_label.setVisible(bool(self.items_label.text()))
        self.conditions.clear()
        self.edit_conditions_button.setEnabled(bool(binding is not None and getattr(binding, 'tests', None)))
        if binding is None:
            return
        if binding.table:
            for line in (
                _tr('Conversation {0}: started on Zippo by').format(binding.request),
                _tr('Request conversation (handler 0) on a page of an NPC in this area.'),
            ):
                self.conditions.addItem(line)
            return
        found = self._page_conditions(binding)
        if not found:
            self.conditions.addItem(
                _tr("This page has no test: it runs whenever its code is reached.")
            )
        if getattr(binding, 'selector', None) is not None:
            for line in self._selector_lines(binding):
                self.conditions.addItem(line)
            found = [f for f in found if not f.startswith('NPC ') or '(+0x' not in f]
        for line in found:
            self.conditions.addItem('◆ ' + script.plain_condition(line))

    AVATAR_HEADING = 0.0  # with the facing undone, 0 shows every actor's front

    def show_avatar(self):
        """The entity's model in the Graphic box, turned to face the viewer
        whatever way the game turned it (its baked facing undone)."""
        model = self._entity_model(None, face_front=True)
        if model is None:
            return
        if not getattr(self, '_avatar_vram', False):
            self.avatar.set_vram(self.panel.viewer.vram_raw_bytes, self.panel.viewer.vram_qimage)
            self._avatar_vram = True
        self.avatar.model_data = model
        self.avatar.hidden_groups = set()
        self.avatar.prepare_buffers()
        self.avatar.frame_model(heading=self.AVATAR_HEADING)
        self.avatar.update()

    def start_position(self):
        """Where the entity stands before any preview moved it."""
        base = getattr(getattr(self, 'viewport', None), 'base_game', None)
        if base is not None:
            return base
        try:
            return tuple(float(v) for v in self.instance.game_position)
        except (AttributeError, TypeError):
            return None

    def others(self):
        scene = getattr(self.panel.scene, 'instances', None) or ()
        room = getattr(self.instance, 'scene', None)
        out = []
        for i in scene:
            if i is self.instance or getattr(i, 'scene', None) != room:
                continue
            try:
                out.append(tuple(float(v) for v in i.game_position))
            except (AttributeError, TypeError):
                pass
        return out

    def describe(self, c):
        """The row's summary, with the dialogue line or item name when known."""
        text = script.summary(c)
        if c.opcode in (0, 1) and c.operands[1] < 0:
            # The row has no fixed entry: the NPC's code stores one in the actor (+0x7A) first. Show
            # which ones it can store.
            cache = self.__dict__.setdefault('_selectors', {})
            if self.native_handler not in cache:
                try:
                    cache[self.native_handler] = (
                        script.native_selectors(self.exe, self.overlay, self.native_handler)
                        if self.native_handler
                        else []
                    )
                except Exception:
                    cache[self.native_handler] = []
            values = sorted({v for v, _a, _c in cache[self.native_handler]})
            if values:
                text = text.replace(
                    ',?  (entry chosen at run time)',
                    ','
                    + ('/'.join(str(v) for v in values[:8]) + ('/…' if len(values) > 8 else ''))
                    + '  (one of these, picked by the NPC’s code)',
                )
        try:
            if c.opcode in (0, 1) and c.operands[1] >= 0:
                self.load_bank()
                entries = self.bank['entries'][c.operands[0] & 0xFFF]['entries']
                line = plain_line(entries[c.operands[1]]['text'])
                if line:
                    text += f': “{line}”'
            elif c.opcode == 13 and c.operands[0] & 0xFF == 0:
                page = self.conversation_page(c.operands[1])
                if page is not None:
                    text += _tr(' - conversation script, tab C{0}').format(c.operands[1])
                    first = self._first_line(self.bindings[page].script)
                    if first:
                        text += f': “{first}”'
                else:
                    text += _tr(' - conversation script not in this area file (set at run time)')
            elif c.opcode == 40 and c.operands[0] in (2, 3):
                name = self.item_name(c.operands[1])
                if name:
                    text += f' - {name}'
            elif c.opcode == 62:
                text = '◆ ' + self.script_block(c).title
            elif c.opcode == 40 and c.operands[0] in (0, 1):
                line = self.system_message(c.operands[1])
                if line:
                    text += f' - “{line}”'
        except (ValueError, OSError, KeyError, IndexError, TypeError):
            pass
        return text

    def script_block(self, c):
        """The routine a command runs, as grouped actions (game/native_code/native_blocks.py)."""
        cache = self.__dict__.setdefault('_blocks', {})
        key = (script.code_pointer(c), hash(self.overlay))
        if key not in cache:
            cache[key] = native_blocks.build(self.exe, self.overlay, key[0])
        return cache[key]

    def _first_line(self, address):
        """The first dialogue line a script shows, if it shows one."""
        try:
            for c in script.read_graph(script.reader(self.exe, self.overlay), address):
                if c.opcode in (0, 1) and c.operands[1] >= 0:
                    self.load_bank()
                    return self.bank['entries'][c.operands[0] & 0xFFF]['entries'][c.operands[1]][
                        'text'
                    ] and plain_line(
                        self.bank['entries'][c.operands[0] & 0xFFF]['entries'][c.operands[1]]['text']
                    )
        except (ValueError, OSError, KeyError, IndexError, TypeError):
            pass
        return ''

    def system_message(self, number):
        """Resident System message `number` (command 40), plain, or ''."""
        if getattr(self, '_messages', None) is None:
            try:
                from formats.text import system_messages

                scene = self.panel.scene
                idx = getattr(scene, 'idx_path', str(Path(scene.dat_path).with_name('TOMBA2.IDX')))
                self._messages = system_messages.load(scene.dat_path, idx)
            except Exception:
                self._messages = []
        if not 0 <= number < len(self._messages):
            return ''
        return plain_line(self._messages[number])

    def item_name(self, item):
        if self.items is None:
            try:
                from formats.sprites.pickup_art import item_names

                self.items = item_names(self.panel.exe_path)
            except Exception:
                self.items = {}
        return self.items.get(item)

    def row_parts(self, nodes):
        """(number, indent, command, jump notes, colour) per row."""
        index = {c.address: n for n, c in enumerate(nodes)}
        depth = [0] * len(nodes)
        incoming = {}
        for n, c in enumerate(nodes):
            t = c.branch
            if t in index:
                incoming.setdefault(index[t], []).append(n)
                for k in range(n + 1, index[t]):
                    depth[k] += 1
        out = []
        # Marks the rows that can run. A plain command's jump form always jumps (its callback only
        # returns 0 or 1, never 2, "continue"), so the row below it is only reached by a jump or by
        # a test that is true. The page starts at row 1. Other pages of this entity can start inside
        # these rows, because pages share their ends, so a row that is not reachable from here can
        # be the start of another page.
        starts = {b.script for b in getattr(self, 'bindings', ())}
        roots = [0] if nodes else []
        roots += [k for k, c in enumerate(nodes) if c.address in starts and k not in roots]
        reached = set(roots)
        todo = list(roots)
        while todo:
            c = nodes[todo.pop()]
            for target, pointer in c.edges:
                if pointer is None and c.branch is not None and not script.two_way(c.opcode):
                    continue
                k = index.get(target)
                if k is not None and k not in reached:
                    reached.add(k)
                    todo.append(k)
        for n, c in enumerate(nodes):
            notes = []
            t = c.branch
            text = self.describe(c)
            if t is not None:
                if c.opcode in script.CONDITION_OPS and t in index and index[t] > n:
                    # The rows below run while the test fails: RPG Maker's
                    # "If <condition>:" with the block indented under it.
                    o = c.operands
                    text = 'If ' + script.condition_text(c.opcode, o[0], o[1], o[2], negate=True) + ':'
                    notes.append(_tr('(else skip to {0:02d})').format(index[t] + 1))
                elif t in index:
                    notes.append(
                        f'⟶ {index[t]+1:02d}' + (_tr(' if true') if c.opcode in script.CONDITION_OPS else '')
                    )
                elif t < script.BASE:
                    # The end shared by all conversations (stored in MAIN.EXE): show its full
                    # description.
                    try:
                        steps = script.read_graph(script.reader(self.exe, self.overlay), t)
                        tail = ' → '.join(script.summary(x).split(' (')[0] for x in steps[:8]) + (
                            ' → …' if len(steps) > 8 else ''
                        )
                    except (ValueError, IndexError):
                        tail = ''
                    notes.append(
                        _tr('⟶ GOTO shared resident script 0x{0:08X}').format(t)
                        + (f' [{tail}]' if tail else '')
                    )
            if n not in reached:
                notes.insert(0, _tr("▫ unused: no page of this entity starts here or jumps to "
                                    "this row"))
            if c.header & script.END:
                notes.append('■ end')
            if n in incoming:
                ifs = [k for k in incoming[n] if nodes[k].opcode in script.CONDITION_OPS and k < n]
                if ifs:
                    notes.append(_tr('◁ End of If ') + ', '.join(f'{k+1:02d}' for k in ifs))
                other = [k for k in incoming[n] if k not in ifs]
                if other:
                    notes.append('◁ ' + ', '.join(f'{k+1:02d}' for k in other))
            out.append(
                (
                    n + 1,
                    ' :  ' * depth[n],
                    text,
                    '   '.join(notes),
                    '#7a7a7a' if n not in reached else row_colour(c.opcode),
                )
            )
        return out

    def row_texts(self, nodes):
        return [
            f'{n:02d} {indent}@>{text}' + (f'   {notes}' if notes else '')
            for n, indent, text, notes, _ in self.row_parts(nodes)
        ]

    def _fill_row(self, item, parts):
        n, indent, text, notes, _ = parts
        item.setText(f'{n:02d} {indent}@>{text}' + (f'   {notes}' if notes else ''))
        item.setData(ROW_ROLE, parts)
        nodes = self.drafts.get(self.active, ())
        c = nodes[n - 1] if 0 < n <= len(nodes) else None
        block = (
            self.script_block(c).rows
            if c is not None and c.opcode == 62 and self.expand_blocks.isChecked()
            else None
        )
        item.setData(script_blocks.BLOCK_ROLE, block)
        item.setData(GROUP_ROLE, script.presentation_runs(nodes).get(n - 1))

    def populate(self, selected=0):
        self.actions.blockSignals(True)
        self.actions.clear()
        nodes = self.drafts.get(self.active, ())
        for c, parts in zip(nodes, self.row_parts(nodes)):
            item = QListWidgetItem()
            self._fill_row(item, parts)
            if c.opcode not in script.LABELS:
                item.setToolTip(_tr('Undecoded native action - its code is in the Native code tab.'))
            self.actions.addItem(item)
        self.actions.blockSignals(False)
        self.page_fields['count'].setText(str(len(nodes)))
        selected = max(0, min(selected, len(nodes) - 1))
        self.actions.setCurrentRow(selected)
        self.select_action(selected)
        self.update_enabled()

    def store_operands(self):
        if getattr(self, 'selected', None) is not None and self.active in self.drafts:
            nodes = self.drafts[self.active]
            if self.selected < len(nodes) and self.fields:
                values = [box.value() for box in self.fields]
                if values != nodes[self.selected].operands:
                    self.remember()
                    nodes[self.selected].set_operands(values)
                    for n, parts in enumerate(self.row_parts(nodes)):
                        item = self.actions.item(n)
                        if item is not None:
                            self._fill_row(item, parts)

    # --- plain-language controls over the raw operands ---

    FRIENDLY_WHO = {
        30: (1, 1),
        1: (0x8000, 2),
        57: (0x8000, 1),
        58: (0x8000, 1),
    }  # op: (Zippo bit, animation operand)

    def _friendly_fields(self, c):
        """Who plays it and which animation, as a choice and a list, over the
        flag and animation operands (which stay in step and stay editable
        under "Edit raw parameters")."""
        self._anim_combo = None
        if c.opcode in script.MOVE_TURN_OPS and (c.opcode != 58 or script.move_turn_key(c)):
            key = script.move_turn_key(c)
            button = QPushButton(
                (f'{key[0]}: {key[1]}' if key else _tr('Move / Turn')) + _tr('   - change who / what…')
            )
            button.clicked.connect(self.change_move_turn)
            self.form.insertRow(0, _tr('Move / Turn'), button)
        if not self.raw.isChecked():
            if c.opcode in (18, 19) and len(self.fields) >= 2:
                self._event_picker(c)
            elif c.opcode in (60, 61, 38) and len(self.fields) >= 3:
                self._item_picker(c)
        if (
            c.opcode in TOMBA_OPS
            and not self.raw.isChecked()
            and len(self.fields) > (1 if c.opcode == 55 else 2)
        ):
            tomba_box = self.fields[1 if c.opcode == 55 else 2]
            tomba_button = QPushButton(_tr('Browse Tomba’s animations, playing…'))
            tomba_button.clicked.connect(
                lambda: self.browse_animations('tomba', tomba_box, _tr('Pick a Tomba animation'))
            )
            self.form.insertRow(0, _tr('Tomba animation'), tomba_button)
        if c.opcode not in self.FRIENDLY_WHO or len(self.fields) < 3 or self.raw.isChecked():
            return
        zbit, which = self.FRIENDLY_WHO[c.opcode]
        flags = self.fields[0]
        anim = self.fields[which]

        def signed(v):
            return v - 65536 if v >= 32768 else v

        who = QComboBox()
        who.addItems([_tr('This actor'), _tr('Zippo')])
        who.setCurrentIndex(1 if flags.value() & zbit else 0)

        def set_who(i):
            v = (flags.value() & 0xFFFF & ~zbit) | (zbit if i else 0)
            flags.setValue(signed(v))
            self._fill_animations(i == 1)

        who.currentIndexChanged.connect(set_who)
        self.form.insertRow(0, _tr('Plays on'), who)
        row = 1
        if c.opcode == 30:
            wait = QCheckBox(_tr('Wait until it has finished'))
            wait.setChecked(bool(flags.value() & 2))
            wait.toggled.connect(
                lambda on: flags.setValue(signed((flags.value() & 0xFFFF & ~2) | (2 if on else 0)))
            )
            self.form.insertRow(row, '', wait)
            row += 1
        combo = QComboBox()
        combo.setMaxVisibleItems(24)
        combo.setMinimumWidth(260)
        self._anim_combo = (combo, anim, who)
        self.form.insertRow(row, _tr('Animation'), combo)
        browse = QPushButton(_tr('Browse animations, playing…'))
        browse.clicked.connect(
            lambda: self.browse_animations(
                'zippo' if who.currentIndex() == 1 else 'self', anim, _tr('Pick an animation')
            )
        )
        self.form.insertRow(row + 1, '', browse)

        def chosen(i):
            value = combo.itemData(i)
            if value is not None and anim.value() != value:
                anim.setValue(value)

        combo.activated.connect(chosen)
        anim.valueChanged.connect(lambda _: self._sync_animation_combo())
        for box in (flags,):  # the raw flag operand is now shown by the choices above
            self.form.setRowVisible(box, False)
        self._fill_animations(who.currentIndex() == 1)

    def show_handler_code(self):
        """A window with this NPC's handler as Ghidra's C, as matching C and as disassembly."""
        handler = self.native_handler
        if not handler:
            QMessageBox.information(
                self, _tr('Handler code'), _tr('No native handler is associated with this entity.')
            )
            return
        from game.builds import game_build
        from game.native_code import decomp_view, matching_sources
        from game.events.event_preview import native_code_at

        tag = Path(self.panel.scene.overlay_path).stem
        try:
            import json

            names = json.loads(
                Path(resources.bundled('decomp', 'symbols_us.json')).read_text(encoding='utf-8')
            )
            name = next(
                (k for k, v in names.items() if isinstance(v, list) and v[0] == tag and v[1] == handler), None
            )
        except (OSError, ValueError):
            name = None
        c = decomp_view.function_text(tag, handler, name)
        from game.native_code import fun_names, game_names, local_names

        name = game_names.shown(name or decomp_view.function_name(tag, handler), tag)
        c = game_names.shown(c, tag)
        c = fun_names.rename(c, self.exe, self.overlay) if c else c
        matching = matching_sources.handler_text(tag, handler)
        if matching:
            image = 'MAIN' if handler < game_build.current().overlay_base else tag.upper()
            matching = game_names.shown(local_names.readable(matching, image), image)
        try:
            asm = native_code_at(self.exe, self.overlay, handler, 400, with_c=False)
        except ValueError as exc:
            asm = str(exc)
        dialog = QDialog(self)
        dialog.setWindowTitle(
            _tr('Handler code - {0} (0x{1:08X}, {2})').format(name or hex(handler), handler, tag)
        )
        dialog.resize(1000, 720)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        mono = QFont('Consolas', 9)
        for title, text in (
            (
                'Decompiled C',
                c
                or _tr(
                    "The project’s decompiler export has no entry for this routine. See the "
                    "disassembly tab for its code."
                ),
            ),
            ('Matching C', matching or _tr("2Tombi2Decomp has no matching C for this routine.")),
            (_tr('Disassembly'), asm),
        ):
            box = QPlainTextEdit()
            box.setReadOnly(True)
            box.setFont(mono)
            box.setPlainText(text)
            box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            tabs.addTab(box, title)
            if (title == 'Decompiled C' and c) or (title == 'Matching C' and matching):
                c_syntax.CHighlighter(box)
        note = QLabel(self._item_summary() or '')
        note.setWordWrap(True)
        layout.addWidget(note)
        close = QPushButton(_tr('Close'))
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def browse_animations(self, who, box, title):
        """The animation picker over operand `box`: `who` is 'self' (the entity),
        'zippo' or 'tomba'."""
        from gui.level.events.animation_picker import AnimationPicker

        dialog = AnimationPicker(self, who, box.value(), title)
        if dialog.exec() and dialog.choice is not None and box.value() != dialog.choice:
            box.setValue(dialog.choice)

    def change_move_turn(self):
        """Change who a move / turn row acts on, or what it does, in place."""
        if self.selected is None:
            return
        row = self.selected
        c = self.drafts[self.active][row]
        dialog = MoveTurnDialog(self, c)
        if not dialog.exec() or dialog.choice is None:
            return
        opcode, values = dialog.choice
        self.store_operands()
        self.remember()
        old = c.operands
        # The same kind of turn keeps its numbers; only who / how changes.
        if opcode == c.opcode and opcode in (31, 52, 58, 59):
            same_angle = (old[0] & 0x7FFF) == 0 and (values[0] & 0x7FFF) == 0  # an angle stays an angle
            if opcode == 31:
                values = (values[0], old[1], old[2] if same_angle else 0)
            elif opcode == 52:
                values = (
                    values[0],
                    old[1] if (old[0] & 0xF) == 0 and (values[0] & 0xF) == 0 else 0,
                    values[2] if len(values) > 2 else 0,
                )
            else:
                values = (values[0],) + tuple(old[1:3])
        try:
            script.retype(self.drafts[self.active], row, opcode, values)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.selected = None
        self.populate(row)
        self.command_dialog.title.setText(f'{row+1:02d}  {self.describe(self.drafts[self.active][row])}')

    def _event_picker(self, c):
        """Start / Complete quest event: the game's event list to choose from."""
        names = script._names.get('events', {})
        box = self.fields[0]
        combo = QComboBox()
        combo.setEditable(True)
        combo.setMaxVisibleItems(24)
        combo.setMinimumWidth(320)
        combo.addItem(_tr('(none - only wait for the quest display)'), -1)
        for n in sorted(names):
            combo.addItem(f'{n} - {names[n]}', n)

        def show():
            i = combo.findData(box.value())
            combo.blockSignals(True)
            if i >= 0:
                combo.setCurrentIndex(i)
            else:
                combo.setEditText(str(box.value()))
            combo.blockSignals(False)

        def chosen(i):
            if combo.itemData(i) is not None and box.value() != combo.itemData(i):
                box.setValue(combo.itemData(i))

        combo.activated.connect(chosen)
        box.valueChanged.connect(lambda _: show())
        show()
        self.form.insertRow(0, _tr('Quest event'), combo)
        wait = QCheckBox(_tr("Continue while its banner is shown"))
        wait.setChecked(bool(self.fields[1].value()))
        wait.toggled.connect(lambda on: self.fields[1].setValue(1 if on else 0))
        self.form.insertRow(1, '', wait)
        for field in (box, self.fields[1]):
            self.form.setRowVisible(field, False)

    def _item_picker(self, c):
        """Item / pickup rows: the game's item list, and what the flag bits mean, as choices."""
        box = self.fields[0]
        mask = 0xFFF if c.opcode == 38 else 0x3FF
        names = script._names.get('items', {})

        def signed(v):
            return v - 65536 if v >= 32768 else v

        def word():
            return box.value() & 0xFFFF

        combo = QComboBox()
        combo.setEditable(True)
        combo.setMaxVisibleItems(24)
        combo.setMinimumWidth(320)
        for n in sorted(names):
            combo.addItem(f'{n} - {names[n]}', n)
        kinds = [
            (0x1000, _tr('It is a weapon (the weapon table, not the item list)')),
            (0x2000, _tr('It is a linked reward (the id below is a reward number, not an item)')),
        ]
        if c.opcode == 38:
            kinds = kinds[:1]
        checks = []

        def refresh():
            value = word()
            reward = bool(value & 0x2000)
            combo.setEnabled(not reward and not value & 0x1000)
            i = combo.findData(value & mask)
            combo.blockSignals(True)
            if i >= 0:
                combo.setCurrentIndex(i)
            else:
                combo.setEditText(str(value & mask))
            combo.blockSignals(False)

        def set_low(i):
            data = combo.itemData(i)
            if data is not None:
                box.setValue(signed((word() & ~mask) | data))

        combo.activated.connect(set_low)
        self.form.insertRow(0, _tr('Item') if c.opcode != 38 else _tr('Pickup item'), combo)
        row = 1

        def flag_box(bit, text):
            check = QCheckBox(text)
            check.setChecked(bool(word() & bit))
            check.toggled.connect(
                lambda on, b=bit: (box.setValue(signed((word() & ~b) | (b if on else 0))), refresh())
            )
            return check

        for bit, text in kinds:
            self.form.insertRow(row, '', flag_box(bit, text))
            row += 1
        if c.opcode == 60:
            self.form.insertRow(
                row, '', flag_box(0x800, _tr("Keep it: it is not removed from his bag and no "
                                             "message is shown"))
            )
            row += 1
            self.form.insertRow(
                row, '', flag_box(0x4000, _tr('Hand-off form (the item moves on to another effect)'))
            )
            row += 1
        if c.opcode == 61:
            self.form.insertRow(
                row, '', flag_box(0x800, _tr('The sequence ends as soon as it is handed over'))
            )
            row += 1
        box.valueChanged.connect(lambda _: refresh())
        refresh()

    def _sync_animation_combo(self):
        pack = getattr(self, '_anim_combo', None)
        if not pack:
            return
        combo, anim, _who = pack
        try:
            i = combo.findData(anim.value())
            combo.blockSignals(True)
            if i >= 0:
                combo.setCurrentIndex(i)
            else:
                combo.setEditText(str(anim.value())) if combo.isEditable() else None
            combo.blockSignals(False)
        except RuntimeError:
            self._anim_combo = None

    def _fill_animations(self, zippo):
        pack = getattr(self, '_anim_combo', None)
        if not pack:
            return
        combo, anim, _who = pack
        key = 'zippo' if zippo else 'self'
        cache = getattr(self, '_catalogues', None)
        if cache is None:
            cache = self._catalogues = {}
        if key in cache:
            try:
                combo.blockSignals(True)
                combo.clear()
                if not cache[key]:
                    combo.addItem(_tr('(animations unavailable here)'), None)
                for n, ticks, loops in cache[key]:
                    combo.addItem(
                        _tr('{0} - {1} ticks').format(n, ticks) + (_tr(', loops') if loops else ''), n
                    )
                if anim.value() < 0:
                    combo.insertItem(0, _tr('−1 - back to rest'), -1)
                combo.blockSignals(False)
                self._sync_animation_combo()
            except RuntimeError:
                self._anim_combo = None
            return
        combo.clear()
        combo.addItem(_tr('Loading animations…'), None)
        job = CatalogueDecode(
            self.panel.scene,
            self.instance,
            self.bindings[self.active].animations if self.active is not None else None,
            key,
            self,
        )
        self.frames_jobs.append(job)
        job.decoded.connect(self._catalogue_ready)
        job.start()

    def _catalogue_ready(self, result):
        job = self.sender()
        if job in self.frames_jobs:
            self.frames_jobs.remove(job)
        who, items, error = result
        if not hasattr(self, '_catalogues'):
            self._catalogues = {}
        self._catalogues[who] = items
        pack = getattr(self, '_anim_combo', None)
        if pack:
            self._fill_animations(pack[2].currentIndex() == 1)

    def select_action(self, row):
        self.animation_timer.stop()
        self.preview_generation += 1
        self.preview_model_button.setEnabled(True)
        self.store_operands()
        self.selected = None
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields = []
        nodes = self.drafts.get(self.active, ())
        if not 0 <= row < len(nodes):
            return
        self.selected = row
        c = nodes[row]
        self.sound_button.setEnabled(c.opcode == 46)
        self.show_code(c)
        self.preview_model_button.setText(
            _tr('Play on entity model') if c.opcode in ANIMATION_OPS else _tr('Show selected entity model')
        )
        self.tomba_button.setEnabled(c.opcode in TOMBA_OPS)
        tab = (
            0
            if c.opcode in TEXT_TAB_OPS or c.opcode in MODEL_TAB_OPS or c.opcode == 62
            else 1 if c.opcode in PATH_TAB_OPS else 2
        )
        self.preview_tabs.setCurrentIndex(tab)
        labels = script.FIELDS.get(c.opcode, ())
        editable = (c.opcode in script.FIELDS and c.opcode != 62) or self.raw.isChecked()
        for n, value in enumerate(c.operands):
            box = DragSpinBox()
            box.setRange(-32768, 32767)
            box.setValue(value)
            box.setEnabled(editable)
            self.fields.append(box)
            box.valueChanged.connect(lambda _: self._field_timer.start())
            name = (
                _tr(labels[n])
                if n < len(labels)
                else (
                    _tr('Parameter {0}').format(n + 1)
                    if n < 3
                    else _tr('Extended parameter {0}').format(n - 2)
                )
            )
            self.form.addRow(name, box)
        self._friendly_fields(c)
        index = {x.address: n for n, x in enumerate(nodes)}
        if c.branch in index and script.writable():
            jump = QSpinBox()
            jump.setRange(1, len(nodes))
            jump.setValue(index[c.branch] + 1)
            jump.setToolTip(_tr("The target row of this command’s jump (for an If, the end of "
                                "its block)."))

            def retarget(box=jump, command=c):
                n = box.value() - 1
                rows = self.drafts[self.active]
                if rows[n].address == command.branch:
                    return
                self.store_operands()
                self.remember()
                script.set_branch_target(command, rows[n].address)
                keep = self.selected
                self.selected = None
                self.populate(keep)

            jump.editingFinished.connect(retarget)
            self.form.addRow(_tr('Jump to row'), jump)
        targets = ', '.join((_tr('Next') if p is None else _tr('Jump')) + f': 0x{a:X}' for a, p in c.edges)
        extra = _tr(" Branch form: this action always jumps.") if c.dead_tail else ''
        self.flow.setText(
            _tr('{0} - native command 0x{1:02X}, flags 0x{2:04X}. ').format(
                c.label, c.opcode, c.header & 0xF800
            )
            + (targets or _tr('Ends this script.'))
            + extra
        )
        self.show_text(c)
        self.update_path(row)
        if c.opcode == 47:
            self.play_voice.setEnabled(True)
        if c.opcode in (0, 1):
            self.status.setText(
                _tr(
                    "Dialogue resolved from the native presentation. A negative entry is chosen "
                    "by NPC code at runtime, and selecting a candidate here does not change it."
                )
            )
        elif c.opcode in (13, 14, 47):
            self.status.setText(
                _tr(
                    'Voice and conversation parameters are native selectors; resident voice IDs play from their XA descriptors.'
                )
            )
        elif c.opcode in self.PROGRESS_OPS:
            self.status.setText(self.progress_note(c))
        elif c.opcode == 62:
            self.status.setText(
                _tr(
                    "Script block: the actions performed by the game’s routine. Play simulates "
                    "it; hover over a row for the exact test or routine. It is read-only here, "
                    "but its numbers can be edited in the Native code tab."
                )
            )
        elif c.opcode in PATH_TAB_OPS:
            self.status.setText(
                _tr(
                    "The scene path uses the rows in the order shown (branches are ignored). "
                    "Positions are game units; 30 ticks ≈ 1 s."
                )
            )
        elif c.opcode not in script.FIELDS:
            self.status.setText(
                _tr('Undecoded parameters are read-only unless “Edit raw parameters” is ticked.')
            )
        else:
            self.status.setText(
                _tr(
                    'Wait timers use game ticks. Animation IDs and movement parameters belong to this actor’s native resources.'
                )
            )
        self.update_enabled()

    def update_path(self, row):
        from game.events.event_preview import trace

        nodes = self.drafts.get(self.active, ())
        start = self.start_position()
        if start is None:
            self.path_preview.set([], row, None, [], '')
            return
        steps = trace(nodes, row, start)
        self.path_preview.set(
            steps,
            row,
            start,
            self.others(),
            _tr('Page {0}, through #{1:02d}').format(self.active + 1, row + 1),
        )

    def refresh_preview(self):
        self._refresh_fields()
        c = (
            self.drafts[self.active][self.selected]
            if self.active is not None and self.selected is not None
            else None
        )
        if c is None:
            return
        # The popup's model follows a changed animation number as you drag.
        if c.opcode in ANIMATION_OPS and self.command_dialog.isVisible():
            self.preview_model_action()

    def _refresh_fields(self):
        self.store_operands()
        if self.selected is not None:
            c = self.drafts[self.active][self.selected]
            self.show_text(c)
            self.update_path(self.selected)
            self.show_code(c)
            if self.timeline_box.isChecked():
                self.apply_timeline(self.selected)
            elif self.autoplay.isChecked() and c.opcode in ANIMATION_OPS | TOMBA_OPS | CAMERA_OPS:
                self.play_selected()

    def show_text(self, c):
        self.player.stop()
        self.linked_entry = None
        self.pick_text.setEnabled(c.opcode in (0, 1) and script.writable())
        self.goto_txtd.setEnabled(c.opcode in (0, 1))
        self.split_text.setEnabled(c.opcode == 1 and script.writable())
        self.music_button.setEnabled(c.opcode == 11 and c.operands[0] != 0)
        self.text_choices.blockSignals(True)
        self.text_choices.clear()
        self.text_choices.blockSignals(False)
        self.text_preview.blockSignals(True)
        self.text_preview.clear()
        self.text_preview.blockSignals(False)
        self.text_preview.setReadOnly(True)
        self.play_voice.setEnabled(False)
        if c.opcode == 62:
            block = self.script_block(c)
            self.text_preview.blockSignals(True)
            self.text_preview.setPlainText(
                '◆ '
                + block.title
                + '\n\n'
                + '\n'.join('    ' * r.depth + '@>' + r.text for r in block.rows)
                + _tr("\n\nPlay runs the routine and lists its actions.")
            )
            self.text_preview.blockSignals(False)
            return
        if c.opcode == 11:
            self.text_preview.blockSignals(True)
            self.text_preview.setPlainText(
                script.summary(c)
                + _tr(
                    '\n\nStart stops the area track, letterboxes the view and plays this '
                    'sequenced cue. End plays sound 0x7F, lifts the letterbox and restarts the area track.'
                )
            )
            self.text_preview.blockSignals(False)
            return
        if c.opcode == 40:
            o = c.operands
            self.text_preview.blockSignals(True)
            if o[0] == 10:
                self.text_preview.setPlainText(self.open_message_note())
            elif o[0] in (2, 3):
                name = self.item_name(o[1])
                self.text_preview.setPlainText(
                    _tr('Item message for item {0}').format(o[1])
                    + (f': {name}' if name else '')
                    + (_tr('\nWaits until the message closes.') if o[0] & 1 else '')
                )
            elif o[0] in (0, 1):
                line = self.system_message(o[1])
                self.text_preview.setPlainText(
                    (
                        _tr('System message {0}: {1}').format(o[1], line)
                        if line
                        else _tr('System message {0} (not in the table)').format(o[1])
                    )
                    + (_tr('\nWaits until the message closes.') if o[0] & 1 else '')
                    + _tr('\n\nDouble-click the row to choose another message.')
                )
            else:
                self.text_preview.setPlainText(
                    _tr('Message mode {0}: payload {1}, {2}.').format(o[0], o[1], o[2])
                )
            self.text_preview.blockSignals(False)
            return
        if c.opcode not in (0, 1):
            return
        try:
            self.load_bank()
            master = c.operands[0] & 0xFFF
            entry = c.operands[1]
            if master >= len(self.bank['entries']):
                raise ValueError(_tr('Presentation resource does not resolve to a dialogue master.'))
            self.linked_master = master
            entries = self.bank['entries'][master]['entries']
            self.text_choices.blockSignals(True)
            if entry < 0:
                self.text_choices.addItem(_tr('Runtime-selected dialogue - browse candidates'), None)
                for index, value in enumerate(entries):
                    self.text_choices.addItem(
                        _tr('Candidate {0}: ').format(index) + plain_line(value['text']), index
                    )
            elif entry < len(entries):
                self.text_choices.addItem(_tr('Dialogue entry {0}').format(entry), entry)
            else:
                raise ValueError(_tr('The dialogue entry is outside this master.'))
            self.text_choices.blockSignals(False)
            self.choose_text(self.text_choices.currentIndex())
            if entry < 0:
                self.text_preview.blockSignals(True)
                self.text_preview.setPlainText(self.selector_note(entries))
                self.text_preview.blockSignals(False)
        except (ValueError, OSError, KeyError, IndexError) as exc:
            self.text_choices.blockSignals(False)
            self.text_preview.setPlainText(str(exc))

    def open_message_note(self):
        """What 'wait for the open message to close' waits for: a message opened before this page's
        rows run, by the NPC's own code or the page before.
        """
        head = _tr(
            "This row does not show text. It waits until an open message box is closed. That box "
            "was opened before these rows, by this NPC’s native code or by an earlier page.\n\n"
        )
        cache = getattr(self, '_messages', None)
        if cache is None:
            cache = self._messages = {}
        if self.native_handler not in cache:
            try:
                cache[self.native_handler] = (
                    script.native_messages(self.exe, self.overlay, self.native_handler)
                    if self.native_handler
                    else []
                )
            except Exception:
                cache[self.native_handler] = []
        found = cache[self.native_handler]
        if not found:
            return head + _tr(
                "No message with a fixed number was found in the NPC’s code, so it is not known "
                "which one it opens."
            )
        lines = []
        for kind, number in found:
            if kind == 'system':
                line = self.system_message(number)
                lines.append(_tr('• system message {0}').format(number) + (f': “{line}”' if line else ''))
            elif kind == 'item':
                name = self.item_name(number)
                lines.append(
                    _tr('• item message for item {0}').format(number) + (f' ({name})' if name else '')
                )
            else:
                lines.append(_tr('• popup message {0}').format(number))
        return head + _tr('Messages this NPC’s code can open:\n') + '\n'.join(lines)

    def selector_note(self, entries):
        """What picks a runtime-selected entry: the NPC's own code stores it
        into the actor's dialogue selector (+0x7A); the constants it stores,
        the tests that hold there and the line each is."""
        head = _tr(
            'This line is chosen while the game runs: the NPC’s native code stores the entry number into the actor '
            '(dialogue selector, +0x7A) before the page reads it.\n\n'
        )
        cache = getattr(self, '_selectors', None)
        if cache is None:
            cache = self._selectors = {}
        if self.native_handler not in cache:
            try:
                cache[self.native_handler] = (
                    script.native_selectors(self.exe, self.overlay, self.native_handler)
                    if self.native_handler
                    else []
                )
            except Exception:
                cache[self.native_handler] = []
        found = cache[self.native_handler]
        if not found:
            return head + _tr(
                "No constant was found for this value (the number is calculated), so the entry "
                "is not known."
            )
        lines = []
        for value, _at, conditions in found:
            text = (
                plain_line(entries[value]['text'])
                if 0 <= value < len(entries)
                else _tr('(outside this dialogue)')
            )
            when = ('  when ' + '; '.join(conditions[:3])) if conditions else ''
            lines.append(_tr('• entry {0}: “{1}”{2}').format(value, text, when))
        return head + _tr('Entries it can pick:\n') + '\n'.join(lines)

    PROGRESS_OPS = {4: 0, 6: 1, 12: 1, 43: 1}  # op: the operand holding the progress index

    def progress_note(self, c):
        """Who else sets the area-progress byte this row uses."""
        index = c.operands[self.PROGRESS_OPS[c.opcode]]
        writers = getattr(self, '_writers', None)
        if writers is None:
            if not getattr(self, '_writers_job', None):
                self._writers_job = job = ProgressDecode(self.panel.scene, self.exe, self.overlay, self)
                job.decoded.connect(self._writers_ready)
                job.start()
            return _tr(
                "Area progress[{0}] is one of the game’s story bytes for this area. Searching "
                "for the rows that set it…"
            ).format(index)
        rows = writers.get(index, [])
        head = _tr(
            "Area progress[{0}] is one of the game’s story bytes for this area. Its name is not "
            "known."
        ).format(index)
        if not rows:
            return head + _tr(' No script row in this area sets it; native code sets it.')
        return (
            head
            + _tr(' Set by: ')
            + '; '.join(
                _tr('{0} page {1} row {2} ({3})').format(label, page, row, text)
                for label, page, row, text in rows[:8]
            )
            + (' …' if len(rows) > 8 else '')
        )

    def _writers_ready(self, result):
        self._writers, _error = result
        self._writers_job = None
        if self.selected is not None and self.active in self.drafts:
            nodes = self.drafts[self.active]
            if self.selected < len(nodes) and nodes[self.selected].opcode in self.PROGRESS_OPS:
                self.status.setText(self.progress_note(nodes[self.selected]))

    def update_enabled(self):
        enabled = self.active is not None and script.writable()
        nodes = self.drafts.get(self.active, ())
        c = (
            nodes[self.selected]
            if enabled and self.selected is not None and self.selected < len(nodes)
            else None
        )
        self.add.setEnabled(c is not None)
        self.add_after.setEnabled(c is not None and c.fallthrough is not None)
        self.remove.setEnabled(c is not None and c.branch is None and c.fallthrough is not None)
        self.up.setEnabled(c is not None and self.selected > 0)
        self.down.setEnabled(c is not None and self.selected < len(nodes) - 1)
        self.revert.setEnabled(
            enabled and self.active in self.originals and nodes != self.originals[self.active]
        )
        self.save.setEnabled(enabled and (self.shared.isChecked() or self._unsaved_page_edits()))

    def _edit(self, action, row):
        if self.selected is None:
            return
        self.store_operands()
        self.remember()
        try:
            action()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.selected = None
        self.populate(row)

    # --- undo / redo: whole-editor snapshots (pages and dialogue text) ---

    def _snapshot(self):
        return (
            deepcopy(self.drafts),
            deepcopy(self.bank) if self.bank is not None else None,
            self.active,
            self.selected,
        )

    def remember(self):
        self._undo.append(self._snapshot())
        del self._undo[:-200]
        if not getattr(self, '_stepping', False):
            self._redo.clear()
        self._undo_state()

    def _undo_state(self):
        if hasattr(self, 'undo_button'):
            self.undo_button.setEnabled(bool(self._undo))
            self.redo_button.setEnabled(bool(self._redo))

    def undo(self):
        self._step(self._undo, self._redo)

    def redo(self):
        self._step(self._redo, self._undo)

    def _step(self, source, target):
        self._stepping = True
        try:
            self.store_operands()
        finally:
            self._stepping = False
        if not source:
            return
        target.append(self._snapshot())
        drafts, bank, active, selected = source.pop()
        self.drafts = drafts
        if bank is not None:
            # Keep the same dict: the text editor's pending edits share it.
            if self.bank is None:
                self.bank = bank
            else:
                self.bank.clear()
                self.bank.update(bank)
        self.linked_entry = None
        self._text_session = None
        self.selected = None
        if active is not None and active != self.active:
            self.pages.blockSignals(True)
            self.pages.setCurrentIndex(active)
            self.pages.blockSignals(False)
            self.active = active
        self.populate(selected or 0)
        self._undo_state()

    def _new_operands(self, data):
        if isinstance(data, tuple):
            return data
        return data, script.INSERTABLE.get(data, (0, 0, 0))

    def _text_operands(self, opcode, values):
        """A new Show text: the picked line, with the flags and behaviour of
        one this NPC already uses, so it presents the way its others do."""
        template = next(
            (c.operands for nodes in self.drafts.values() for c in nodes if c.opcode == opcode), None
        )
        picked = self.pick_dialogue()
        if picked is None:
            return None
        master, entry = picked
        values = list(template or values)
        values[0] = (values[0] & ~0xFFF) | master
        values[1] = entry
        return tuple(values)

    def insert(self, after=False, data=None):
        """Insert a command before (or after) the selected row: `data`, or
        what is picked in the Event Command window."""
        button = self.add_after if after else self.add
        if self.selected is None or not button.isEnabled():
            return
        if data is None:
            dialog = EventCommandDialog(
                self,
                self.command_choices,
                _tr('Event Command - insert after') if after else _tr('Event Command'),
            )
            if not dialog.exec() or dialog.choice is None:
                return
            data = dialog.choice
        if data in ('If event state…', 'If area progress…'):
            self.insert_if(44 if data == 'If event state…' else 43, self.selected)
            return
        if data == 'Move / Turn…':
            dialog = MoveTurnDialog(self)
            if not dialog.exec() or dialog.choice is None:
                return
            data = dialog.choice
        row = self.selected
        opcode, values = self._new_operands(data)
        if opcode in (0, 1):
            values = self._text_operands(opcode, values)
            if values is None:
                return
        if after:
            self._edit(lambda: script.insert_after(self.drafts[self.active], row, opcode, values), row + 1)
        else:
            self._edit(lambda: script.insert_before(self.drafts[self.active], row, opcode, values), row)

    def insert_after(self):
        self.insert(after=True)

    def delete_if_allowed(self):
        if self.remove.isEnabled():
            self.delete()

    def move_if_allowed(self, delta):
        if (self.up if delta < 0 else self.down).isEnabled():
            self.move(delta)

    def edit_row(self):
        """Double-click / Space: edit the command - its dialogue for text,
        else its first parameter."""
        if self.selected is None:
            return
        c = self.drafts[self.active][self.selected]
        if c.opcode == 13 and c.operands[0] & 0xFF == 0:
            page = self.conversation_page(c.operands[1])
            if page is not None:
                self.pages.setCurrentIndex(page)
                return
        self.open_command()

    def choose_for_row(self):
        c = self.drafts[self.active][self.selected] if self.selected is not None else None
        if c is not None and c.opcode == 40:
            self.choose_message()
        else:
            self.choose_dialogue()

    def open_command(self):
        """The command popup: parameters plus the panes this command uses."""
        if self.selected is None:
            return
        nodes = self.drafts[self.active]
        row = self.selected
        c = nodes[row]
        before = (self._snapshot(), len(self._undo), list(self._redo))
        self.select_action(row)
        if c.opcode == 46:
            self.open_sound(row)
            return
        tabs = self.preview_tabs
        wanted = {
            0: c.opcode in TEXT_TAB_OPS or c.opcode in MODEL_TAB_OPS or c.opcode in ANIMATION_OPS,
            1: c.opcode in PATH_TAB_OPS,
            2: True,
        }
        for index, shown in wanted.items():
            tabs.setTabVisible(index, shown)
        tabs.setCurrentIndex(next(i for i in (0, 1, 2) if wanted[i]))
        if c.opcode == 40 and c.operands[0] in (0, 1):
            self.pick_text.setText(_tr('Choose message…'))
            self.pick_text.setEnabled(True)
        else:
            self.pick_text.setText(_tr('Choose dialogue…'))
        # The line is edited right here; OK writes it.
        editable = c.opcode in (0, 1) and self.linked_entry is not None
        original = self.text_preview.toPlainText() if editable else None
        self.text_preview.setReadOnly(not editable)
        self.command_dialog.title.setText(f'{row+1:02d}  {self.describe(c)}')
        self.command_dialog.setWindowTitle(_tr('Edit Command - {0}').format(c.label))
        if c.opcode in ANIMATION_OPS and self.autoplay.isChecked():
            self.preview_model_action()
        kept = self.command_dialog.exec()
        self.text_preview.setReadOnly(True)
        if not kept:
            snapshot, undo_length, redo = before
            drafts, bank, active, selected = snapshot
            self.fields = []
            self.drafts = drafts
            if bank is not None and self.bank is not None:
                self.bank.clear()
                self.bank.update(bank)
            del self._undo[undo_length:]
            self._redo[:] = redo
            self._undo_state()
            self.selected = None
            self.populate(row)
            return
        self.store_operands()
        c = self.drafts[self.active][self.selected if self.selected is not None else row]
        if editable and self.text_preview.toPlainText() != original and self.linked_entry is not None:
            entry = self.text_choices.currentData()
            if entry is not None:
                self.apply_text(c, self.linked_master, entry, self.text_preview.toPlainText())
                return
        keep = self.selected if self.selected is not None else row
        self.selected = None
        self.populate(keep)

    def row_menu(self, pos):
        item = self.actions.itemAt(pos)
        if item is not None:
            self.actions.setCurrentItem(item)
        menu = QMenu(self)
        for text, keys, slot, enabled in (
            (_tr('Insert…'), 'Ins', lambda: self.insert(), self.add.isEnabled()),
            (_tr('Insert After…'), '', self.insert_after, self.add_after.isEnabled()),
            (_tr('Edit'), 'Space', self.edit_row, self.selected is not None),
            (None, None, None, None),
            (_tr('Delete'), 'Del', self.delete, self.remove.isEnabled()),
            (_tr('Move Up'), 'Ctrl+Up', lambda: self.move(-1), self.up.isEnabled()),
            (_tr('Move Down'), 'Ctrl+Down', lambda: self.move(1), self.down.isEnabled()),
            (None, None, None, None),
            (_tr('Play'), '', lambda: self.play_selected(manual=True), self.selected is not None),
            (None, None, None, None),
            (_tr('Undo'), 'Ctrl+Z', self.undo, bool(self._undo)),
            (_tr('Redo'), 'Ctrl+Y', self.redo, bool(self._redo)),
        ):
            if text is None:
                menu.addSeparator()
                continue
            action = menu.addAction(text + (f'\t{keys}' if keys else ''))
            action.setEnabled(enabled)
            action.triggered.connect(lambda _=False, f=slot: f())
        menu.exec(self.actions.viewport().mapToGlobal(pos))

    def show_help(self):
        QMessageBox.information(
            self,
            _tr('Event Editor'),
            _tr(
                "Event pages are the native scripts loaded by this entity’s code. Each runs from "
                "top to bottom; rows with ⟶ jump, ◁ marks the target of a jump, ■ ends the "
                "script. Quest selection and actions of the handler are in native code.\n\nIns: "
                "insert a command (Event Command window)\nSpace / double-click: edit the command\n"
                "Del: delete    Ctrl+Up / Ctrl+Down: move\nCtrl+Z / Ctrl+Y: undo / redo\n"
                "Right-click a row for the same commands.\n\nOK applies and closes; Apply writes "
                "and keeps the editor open. Writing needs “Apply shared script binding…” ticked."
            ),
        )

    def edit_text_popup(self, command=None):
        """Show Text: the line opens in its own window and is edited there. Picking another line
        changes the command to it.
        """
        c = command or self.drafts[self.active][self.selected]
        try:
            self.load_bank()
        except (ValueError, OSError, KeyError) as exc:
            self.status.setText(str(exc))
            return False
        master = c.operands[0] & 0xFFF
        entry = c.operands[1]
        if entry < 0:
            entry = self.text_choices.currentData() if self.text_choices.currentData() is not None else 0
        dialog = ShowTextDialog(self, self.bank, master, entry)
        if not dialog.exec():
            return False
        self.apply_text(c, dialog.master, dialog.entry, dialog.text.toPlainText())
        return True

    def apply_text(self, c, master, entry, text):
        """Show Text's OK: the line's text, and the command pointed at it.
        A runtime-selected entry (-1) keeps choosing at run time."""
        self.store_operands()
        self.remember()
        line = self.bank['entries'][master]['entries'][entry]
        if text != line['text']:
            line['text'] = text
        values = c.operands
        if (values[0] & 0xFFF) != master or (values[1] >= 0 and values[1] != entry):
            values[0] = (values[0] & ~0xFFF) | master
            if values[1] >= 0:
                values[1] = entry
            c.set_operands(values)
        row = self.selected
        self.selected = None
        self.populate(row)

    def choose_message(self):
        c = self.drafts[self.active][self.selected]
        self.system_message(0)
        if not self._messages:
            self.status.setText(_tr('The System message table was not found.'))
            return
        dialog = MessagePicker(self, self._messages, c.operands[1])
        if not dialog.exec() or dialog.list.currentRow() < 0:
            return
        self.store_operands()
        self.remember()
        values = c.operands
        values[1] = dialog.list.currentRow()
        c.set_operands(values)
        row = self.selected
        self.selected = None
        self.populate(row)

    def insert_if(self, opcode, row):
        """Insert If <test>: the rows from here run while it fails; when it
        holds the script jumps to the row asked for."""
        nodes = self.drafts[self.active]
        target, ok = QInputDialog.getInt(
            self,
            _tr('If'),
            _tr("If the test is true, jump to row (the end of the If block):"),
            min(row + 2, len(nodes)),
            1,
            len(nodes),
        )
        if not ok:
            return
        values = (0, 0, 255) if opcode == 44 else (0, 0, 0)
        self._edit(lambda: script.insert_branch(nodes, row, opcode, values, target - 1), row)
        self.status.setText(
            _tr("If inserted, set its test in the parameters. The block contains the rows up to "
                "the jump target.")
        )

    def pick_dialogue(self, master=None, entry=None):
        """(master, entry) chosen from the area's TXTD, or None."""
        try:
            self.load_bank()
        except (ValueError, OSError, KeyError) as exc:
            QMessageBox.warning(self, _tr('No dialogue'), str(exc))
            return None
        dialog = DialoguePicker(self, self.bank, master, entry)
        return dialog.chosen() if dialog.exec() else None

    def choose_dialogue(self):
        if self.selected is None:
            return
        self.store_operands()
        c = self.drafts[self.active][self.selected]
        picked = self.pick_dialogue(c.operands[0] & 0xFFF, max(c.operands[1], 0))
        if picked is None:
            return
        values = c.operands
        values[0] = (values[0] & ~0xFFF) | picked[0]
        values[1] = picked[1]
        self.remember()
        c.set_operands(values)
        row = self.selected
        self.selected = None
        self.populate(row)

    def go_to_txtd(self):
        """Show the area's dialogue file in the Indexed View, on this line."""
        window = self.panel.window()
        try:
            self.load_bank()
        except (ValueError, OSError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        if not hasattr(window, 'reveal_address'):
            self.status.setText(_tr('The main window cannot show IDX files here.'))
            return
        scene = self.panel.scene
        locations = getattr(window, 'address_locations', {}).get(self.bank_address) or []
        prefer = next((tuple(l) for l in locations if tuple(l)[0] == scene.chunk_index), None)
        if not window.reveal_address(self.bank_address, prefer):
            self.status.setText(_tr('This dialogue file has no row in the Indexed View.'))
            return
        c = self.drafts[self.active][self.selected] if self.selected is not None else None
        if c is not None and c.opcode in (0, 1):
            master, entry = c.operands[0] & 0xFFF, max(c.operands[1], 0)
            if self.linked_entry is not None and self.text_choices.currentData() is not None:
                entry = self.text_choices.currentData()
            viewer = getattr(window, 'txtd_viewer', None)
            if viewer is not None:
                QTimer.singleShot(0, lambda: viewer.select_entry(master, entry))
        window.raise_()
        window.activateWindow()

    # --- previews on selection ---

    def row_chosen(self, row):
        self.select_action(row)
        if self.timeline_box.isChecked():
            self.apply_timeline(row)
        elif self.autoplay.isChecked():
            self.play_selected()

    # --- script blocks ---

    def toggle_blocks(self, _on):
        self.block_player.stop()
        nodes = self.drafts.get(self.active, ())
        for n, parts in enumerate(self.row_parts(nodes)):
            item = self.actions.item(n)
            if item is not None:
                self._fill_row(item, parts)
        self.actions.doItemsLayout()

    def run_block(self, row):
        """Simulate the selected block's routine and play it back."""
        nodes = self.drafts.get(self.active, ())
        c = nodes[row]
        key = (c.raw, hash(self.overlay), self.is_conversation())
        if key in self._simulated:
            self._show_block(row, self._simulated[key])
            return
        if self.block_job is not None and self.block_job.isRunning():
            return
        animations = self.bindings[self.active].animations if self.active is not None else None
        job = BlockDecode(self.panel.scene, self.instance, c, animations, self.is_conversation(), self)
        job.key, job.row = key, (self.active, row)
        self.block_job = job
        job.decoded.connect(self._block_decoded)
        job.start()
        self.status.setText(_tr('Previewing: setting up the area to run this block…'))

    def _block_decoded(self, result):
        job = self.sender()
        result, error = result
        if job is not self.block_job:
            return
        self.block_job = None
        if not self.isVisible() and result is None:
            return
        if result is None:
            self.status.setText(_tr('Block not simulated: {0}').format(error))
            return
        self._simulated[job.key] = result
        if job.row == (self.active, self.selected):
            self._show_block(self.selected, result)
        elif self.selected is not None and self.drafts[self.active][self.selected].opcode == 62:
            self.run_block(self.selected)

    def _show_block(self, row, result):
        self.text_preview.setPlainText(script_blocks.log_text(result))
        self.status.setText(
            _tr('Previewing {0:.1f} s of this block: {1}.').format(result["ticks"] / 30, result["ended"])
        )
        self.block_player.play(row, result)

    def split_presentation(self):
        if self.selected is None:
            return
        row = self.selected
        self._edit(lambda: script.split_presentation(self.drafts[self.active], row), row)
        if self.drafts[self.active][row].opcode == 30:
            self.status.setText(
                _tr(
                    "Separated into Play animation, Show text and back-to-rest. In the game the "
                    "text can now appear one tick earlier."
                )
            )

    def _separate_all(self, nodes):
        """Every text + gesture row that splits exactly becomes Play animation / Show text / back to rest,
        as the page opens. The original page is taken after this, so nothing is rewritten until you edit."""
        if not script.writable():
            return
        row = 0
        while row < len(nodes):
            if nodes[row].opcode == 1:
                try:
                    row += len(script.split_presentation(nodes, row))
                    continue
                except ValueError:
                    pass
            row += 1

    def split_page(self):
        nodes = self.drafts.get(self.active)
        if not nodes:
            return
        self.store_operands()
        self.remember()
        done = skipped = 0
        row = 0
        while row < len(nodes):
            if nodes[row].opcode == 1:
                try:
                    row += len(script.split_presentation(nodes, row))
                    done += 1
                    continue
                except ValueError:
                    skipped += 1
            row += 1
        if not done:
            self._undo.pop()
            self._undo_state()
        keep = self.selected or 0
        self.selected = None
        self.populate(keep)
        self.status.setText(
            _tr('Separated {0} text + gesture action(s)').format(done)
            + (
                _tr('; {0} kept together (branch form, mid-line rest or another actor).').format(skipped)
                if skipped
                else '.'
            )
        )

    def stop_preview(self):
        self.block_player.stop()
        self.viewport.reset()

    def delete(self):
        row = self.selected
        self._edit(lambda: script.delete(self.drafts[self.active], row), row)

    def move(self, delta):
        row = self.selected
        if row is None:
            return
        top = row if delta > 0 else row - 1
        self._edit(lambda: script.move_down(self.drafts[self.active], top), row + delta)

    def revert_page(self):
        if self.active in self.originals:
            self.remember()
            self.drafts[self.active] = deepcopy(self.originals[self.active])
            self.selected = None
            self.populate(0)

    def load_bank(self):
        if self.bank is not None:
            return
        from formats.text import txtd

        scene = self.panel.scene
        where = scene.by_id.get(13)
        if where is None:
            raise ValueError(_tr('This area has no native dialogue bank in slot 13.'))
        self.bank_address = scene.dat_start + where[0]
        window = self.panel.window()
        pending = getattr(window, 'pending_txtd_edits', {}).get(self.bank_address)
        self.bank = (
            deepcopy(pending['data'])
            if pending
            else txtd.preview(scene.dat_path, self.bank_address, verbose=False)
        )
        self.bank_original = deepcopy(self.bank)

    def choose_text(self, index):
        self.linked_entry = None
        choice = self.text_choices.itemData(index)
        self.text_preview.blockSignals(True)
        if choice is None:
            self.text_preview.clear()
            self.text_preview.setReadOnly(True)
            self.play_voice.setEnabled(False)
        else:
            self.linked_entry = self.bank['entries'][self.linked_master]['entries'][choice]
            # Display only: the Show Text window (double-click) edits it.
            self.text_preview.setPlainText(self.linked_entry['text'])
            self.text_preview.setReadOnly(True)
            from formats.audio.voices import voice_link

            self.play_voice.setEnabled(voice_link.has_voice(self.linked_entry))
        self.text_preview.blockSignals(False)

    def edit_text(self):
        if self.linked_entry is not None:
            # One undo step per line edited, not per keystroke.
            if self._text_session is not id(self.linked_entry):
                self.remember()
                self._text_session = id(self.linked_entry)
            self.linked_entry['text'] = self.text_preview.toPlainText()

    def done(self, result):
        self.block_player.stop()
        self.viewport.reset()
        self.preview_generation += 1
        self.animation_timer.stop()
        self.player.stop()
        super().done(result)

    def has_changes(self):
        self.store_operands()
        return any(nodes != self.originals.get(page) for page, nodes in self.drafts.items()) or (
            self.bank is not None and self.bank != getattr(self, 'bank_original', self.bank)
        )

    def ok(self):
        if not self.has_changes():
            self.accept()
        else:
            self.apply(close=True)

    def apply(self, close=True):
        if not script.writable():
            self.status.setText(
                _tr(
                    "Writing events is not supported in this version of the game, because its "
                    "free RAM is not known."
                )
            )
            return
        if not self.shared.isChecked():
            # A page belongs to every NPC that loads it, so a change affects all of them. Ask for
            # confirmation.
            if (
                QMessageBox.question(
                    self,
                    _tr('Write the changes'),
                    _tr(
                        'These pages are shared with every NPC that runs the same script, '
                        'so the changes apply to all of them. Write them?'
                    ),
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
            self.shared.setChecked(True)
        self.store_operands()
        data = self.overlay
        try:
            for page, nodes in self.drafts.items():
                if nodes == self.originals[page]:
                    continue
                data = script.stage(self.exe, data, self.bindings[page], nodes)
            text_changed = self.bank is not None and self.bank != self.bank_original
            if data == self.overlay and not text_changed:
                self.status.setText(_tr('No event changes to apply.'))
                return
            if text_changed:
                window = self.panel.window()
                scene = self.panel.scene
                if not hasattr(window, 'pending_txtd_edits'):
                    raise ValueError(_tr('The main text editor is unavailable.'))
                where = scene.by_id[13]
                locations = getattr(window, 'address_locations', {}).get(self.bank_address)
                if not locations:
                    raise ValueError(_tr('The native dialogue file has no verified archive location.'))
                current = window.pending_txtd_edits.get(self.bank_address)
                if current and current['data'] != self.bank_original:
                    raise ValueError(
                        _tr('The dialogue changed in another editor. Reopen Events before applying.')
                    )
            path = self.panel.scene.overlay_path
            if Path(path).read_bytes() != self.overlay:
                raise ValueError(_tr('The area file changed. Close and reopen Events before applying.'))
            if data != self.overlay:
                self.panel._placement_files.update(self.panel._write_placement_files({path: data}))
            self.panel.scene.overlay_data = data
            self.panel._scene_memory_cache.clear()
            if text_changed:
                viewer = getattr(window, 'txtd_viewer', None)
                if viewer is not None:
                    viewer.stage_external_data(
                        scene.dat_path, scene.dat_start, where[0], self.bank, locations
                    )
                window.pending_txtd_edits[self.bank_address] = {
                    'kind': 'txtd',
                    'id': 13,
                    'dat_start': scene.dat_start,
                    'offset': where[0],
                    'data': self.bank,
                    'locations': locations,
                }
                window._set_txtd_tree_item_state(self.bank_address, 'edited')
                window._refresh_edit_status()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _tr('Event changes were not applied'), str(exc))
            return
        if close:
            self.accept()
            return
        self.reload_pages(data)

    def reload_pages(self, data):
        """After Apply: read the pages back from what was written, so the
        editor shows (and later writes against) the new area file."""
        self.viewport.stop()
        self.overlay = data
        self.__dict__.pop('_flow', None)
        self.__dict__.pop('_conditions', None)
        self.__dict__.pop('_reaction_rows', None)
        self.__dict__.pop('_selectors', None)
        self.__dict__.pop('_messages', None)
        if self.bank is not None:
            self.bank_original = deepcopy(self.bank)
        page = self.active or 0
        try:
            bindings = (
                script.discover(self.exe, self.overlay, self.native_handler) if self.native_handler else []
            )
            bindings += self._conversation_bindings(bindings)
        except (ValueError, IndexError) as exc:
            self.status.setText(
                _tr("Applied, but the pages could not be loaded again ({0}). Reopen Events.").format(exc)
            )
            return
        self.bindings = bindings
        self.drafts.clear()
        self.originals.clear()
        self._undo.clear()
        self._redo.clear()
        self._undo_state()
        self.active = None
        self.selected = None
        self.pages.blockSignals(True)
        while self.pages.count():
            self.pages.removeTab(0)
        for n, binding in enumerate(bindings):
            self._add_page_tab(n, binding)
        if not bindings:
            self.pages.addTab(_tr('Handler'))
        page = min(page, self.pages.count() - 1)
        self.pages.setCurrentIndex(page)
        self.pages.blockSignals(False)
        self._apply_page_filter(initial=True)
        self.page_changed(self._shown_page())
        self.status.setText(_tr("Applied. The pages show the saved data."))
