"""The application window with its tabs and menus.

This file builds the window, loads a disc or a project and closes it. The other functions are in the
mixins next to this file, listed in the bases below.
"""

import os
import re
import shutil
import struct

from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QTabWidget,
    QToolBar,
    QTreeView,
    QVBoxLayout,
    QWidget,
)
from formats.animation.anmp_viewer import ANMPViewer
from formats.archive.idx_parser import LabelNameDelegate, area_index_of
from formats.audio.sounds import snd_edit
from formats.audio.music import seq
from formats.audio.music.music_panel import MusicPanel
from formats.audio.sounds.sfx_panel import SfxPanel
from formats.audio.voices.voice_edit import VoiceEditStore
from formats.level_background.bgmp_viewer import BGMPViewer
from formats.level_collision.scld_viewer import SCLDDebugPanel, SCLDViewer
from formats.level_drawmaps.drwa_viewer import DRWAViewer
from formats.level_drawmaps.drwb_viewer import DRWBViewer
from formats.executable.bins_viewer import BinsViewer
from formats.executable.mainbin_editor import MainBinEditError
from formats.executable.mainbin_viewer import MainExeViewer
from formats.level_geometry.mdat_panel import MDATPanel
from formats.level_geometry.mdat_viewer import MDATViewer
from formats.text import system_messages
from formats.textures.img_browser import IMGBrowser
from formats.textures.img_viewer import IMGViewer
from formats.models import smst_parser
from formats.models.smst_viewer import SMSTViewer
from formats.models.smst_panel import SMSTPanel
from formats.movies.movie_panel import MoviePanel
from formats.sprites.sprt_viewer import SPRTViewer
from formats.text.font.font_page_view import FontPageView
from formats.text.txt2_viewer import TXT2Viewer
from formats.text.txtd_viewer import TXTDViewer
from formats.audio.voices.voice_panel import VoicePanel
from game.builds import game_build
from gui import console, crash_report, theme, updater
from gui.level.level_panel import LevelEditorPanel
from gui.widgets import panel_title
from icons.icons import (
    icon_ALFD,
    icon_BETP,
    icon_BGMP,
    icon_CVRAM,
    icon_DRWB,
    icon_MDAT,
    icon_SCLD,
    icon_SMST,
    icon_SPRT,
    icon_TANP,
    icon_TXT2,
    icon_TXTD,
    icon_VRAM,
    icon_window,
)
from main import version
from psx.vram_viewer import VRAMViewer
from gui.main_window.asset_links import AssetLinksMixin
from gui.main_window.find_actor import FindActorMixin
from gui.main_window.common import _panel_player
from gui.main_window.routine_player import RoutinePlayer
from gui.main_window.tree import TreeMixin
from gui.main_window.viewers import ViewerDispatchMixin
from gui.main_window import edit_menu, recent
from gui.main_window.labels import LabelsMixin
from gui.main_window.models import ModelsMixin
from gui.main_window.npcs import NpcMixin
from gui.main_window.character_swap import CharacterSwapMixin
from gui.main_window import characters, gameplay
from gui.main_window.skip_intro import SkipIntroMixin
from gui.main_window.files import FileEditsMixin
from gui.main_window.textures import TextureMigrationMixin
from gui.main_window.text import TextMixin
from gui.main_window.vram import VramMixin
from gui.main_window.disc import DiscMixin
from gui.main_window.project import ProjectMixin
from gui.main_window.changes import ChangesMixin
from gui.main_window.project_check import ProjectCheckMixin
from gui.main_window.patches import PatchMixin
from gui.main_window.autosave import Autosave, AutosaveMixin
from gui.main_window.last_view import LastViewMixin
from gui import i18n
from gui.dialogs import background_colours
from gui.i18n import tr as _tr, N_


class MainWindow(
    TreeMixin,
    FindActorMixin,
    AssetLinksMixin,
    ViewerDispatchMixin,
    LabelsMixin,
    ModelsMixin,
    NpcMixin,
    CharacterSwapMixin,
    SkipIntroMixin,
    FileEditsMixin,
    TextureMigrationMixin,
    TextMixin,
    VramMixin,
    DiscMixin,
    ProjectMixin,
    ChangesMixin,
    ProjectCheckMixin,
    PatchMixin,
    AutosaveMixin,
    LastViewMixin,
    QMainWindow,
):
    # Overlay ids are six ahead of the IDX chunk they belong to: chunk 4 is id 10, A00.BIN. START,
    # GAME, SOP and CRD fall on the four chunks without a DAT range. AREA_03, the intro, runs on
    # SOP.BIN.
    OVERLAY_NAMES = {
        6: "START.BIN",
        7: "DEMO.BIN",
        8: "GAME.BIN",
        9: "SOP.BIN",
        32: "SOP.BIN",
        34: "OPN.BIN",
        35: "CRD.BIN",
    }

    for _i in range(22):
        OVERLAY_NAMES[10 + _i] = f"A0{'0123456789ABCDEFGHIJKL'[_i]}.BIN"

    # ------------------------------------------------------------------ The disc behind the project
    # ------------------------------------------------------------------
    #
    # Three things need the real disc image and not just the game's files: building a playable disc
    # (see formats/archive/bin_writer.py), the voices, and an area's overlay. They ask here, and the
    # disc is looked for or asked for.

    DISC_SETTING = "source_disc/recent"

    PROJECT_SETTING = "project/recent"

    # An area's purified form is a separate chunk with an index 22 higher. It has its own dialogue
    # and uses the same overlay: AREA_1F's 18 masters are A05's, AREA_20's 16 are A06's, and the
    # same applies to 1B, 1E, 21 and 22.
    PURIFIED_OFFSET = 22

    # ------------------------------------------------------------------ Text out to be translated,
    # and back in again ------------------------------------------------------------------
    #
    # The whole script is exported and imported as one file, in the format of
    # formats/text/translation_io.py. Here all the text files are found, and characters new to the
    # build are handled.

    TEXT_FILTER = N_(
        "JSON (*.json);;Table for spreadsheets (*.csv);;Poedit, Weblate (*.po);;Plain text (*.txt);;All files (*)"
    )

    WORK_PREFIX = "tomba2project-"
    # Other leftovers that can be made again. Not the unpacked discs: those can hold edits of a session that crashed.
    TEMP_PREFIXES = ("tomba2bin_", "Tomba2Test-", "tomba-blend-", "tomba-level-load-", "tomba2edit_movies_")

    def _choose_language(self, code):
        i18n.set_language(code)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(_tr('Tomba2Edit v{0}').format(version))
        self.resize(1400, 900)
        self.setWindowIcon(QIcon(icon_window))

        # Proceed with icon loading
        self.txtd_icon = QIcon(icon_TXTD)
        self.txt2_icon = QIcon(icon_TXT2)
        self.sprt_icon = QIcon(icon_SPRT)
        self.tanp_icon = QIcon(icon_TANP)
        self.smst_icon = QIcon(icon_SMST)
        self.scld_icon = QIcon(icon_SCLD)
        self.mdat_icon = QIcon(icon_MDAT)
        self.drwb_icon = QIcon(icon_DRWB)
        self.bgmp_icon = QIcon(icon_BGMP)
        self.betp_icon = QIcon(icon_BETP)
        self.alfd_icon = QIcon(icon_ALFD)
        self.vram_icon = QIcon(icon_VRAM)
        self.cvram_icon = QIcon(icon_CVRAM)

        self.folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self.file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)

        self.tree_view = QTreeView()
        self.tree_search = QLineEdit()
        self.tree_search.setPlaceholderText(_tr("Search by name or offset (e.g. 55F54, 19-11Da4)..."))
        self.tree_search.setClearButtonEnabled(True)
        self.tree_search.textChanged.connect(self._filter_tree)
        tree_panel = QWidget()
        tree_panel_layout = QVBoxLayout()
        tree_panel_layout.setContentsMargins(0, 0, 0, 0)
        tree_panel_layout.setSpacing(0)
        tree_panel_layout.addWidget(panel_title.make_panel_title(_tr("Main tree view")))
        tree_panel_layout.addWidget(self.tree_search)
        tree_panel_layout.addWidget(self.tree_view)
        tree_panel.setLayout(tree_panel_layout)
        self.splitter.addWidget(tree_panel)
        self.widgets_area = QStackedWidget()
        self.splitter.addWidget(self.widgets_area)

        # Data View: one row per DAT address, where the Indexed View has one row per area that uses
        # it - see idx_parser.build_dat_view(). It has no preview; opening a row goes to the same
        # address in the Indexed View - see _open_from_dat_view.
        self.dat_view = QTreeView()
        self.dat_view.setHeaderHidden(True)
        self.dat_view.doubleClicked.connect(self._open_from_dat_view)
        self.dat_view.setItemDelegate(LabelNameDelegate(self.rename_row, self.dat_view))
        # The same right-click menu the Indexed View has - see
        # install_file_menu.
        self.install_file_menu(self.dat_view)
        self.dat_search = QLineEdit()
        self.dat_search.setPlaceholderText(_tr("Search by name or offset (e.g. 55F54, 19-11Da4)..."))
        self.dat_search.setClearButtonEnabled(True)
        self.dat_search.textChanged.connect(self._filter_dat_view)
        dat_panel = self.dat_panel = QWidget()
        dat_panel_layout = QVBoxLayout()
        dat_panel_layout.setContentsMargins(0, 0, 0, 0)
        dat_panel_layout.setSpacing(0)
        dat_panel_layout.addWidget(
            panel_title.make_panel_title(
                _tr("Every file in TOMBA2.DAT. Double-click to open it in the Indexed View")
            )
        )
        dat_panel_layout.addWidget(self.dat_search)
        dat_panel_layout.addWidget(self.dat_view)
        dat_panel.setLayout(dat_panel_layout)

        # The tabs. First the Level Editor (gui/level/), then the file tree with its viewers, then
        # MAIN.EXE's texts, which stay empty if there is no MAIN.EXE.
        self.mainexe_viewer = MainExeViewer()
        self.bins_viewer = BinsViewer()
        for viewer in (self.mainexe_viewer, self.bins_viewer):
            viewer.code_view.find_actor.connect(self.find_actor)
            viewer.code_view.play_routine.connect(self.play_routine)
            viewer.code_view.open_asset.connect(self.open_asset)
            viewer.code_view.file_of = self._program_path
            player = viewer.code_view.player = RoutinePlayer(self)
            viewer.code_view.set_player(player)
            viewer.code_view.routine_shown.connect(player.select)
            viewer.code_view.play_case.connect(player.play_case)
        self.main_tabs = QTabWidget()
        self.level_panel = LevelEditorPanel()
        self.main_tabs.addTab(self.level_panel, _tr("Level Editor"))
        self.main_tabs.addTab(self.splitter, _tr("Indexed View (IDX)"))
        self.main_tabs.addTab(dat_panel, _tr("Data View (DAT)"))
        self.img_browser = IMGBrowser()
        self.img_browser.show_in_idx.connect(self.reveal_texture_clut)
        self.img_browser.show_users.connect(self.show_texture_users)
        self.main_tabs.addTab(self.img_browser, _tr("Image View (IMG)"))
        self.main_tabs.addTab(self.mainexe_viewer, _tr("MAIN.EXE"))
        self.main_tabs.addTab(self.bins_viewer, _tr("BINs"))
        # A separate tab, because the voice track is opened from a raw BIN, which can be a different
        # file from the open disc.
        self.voice_panel = VoicePanel()
        # Opening a disc there arms the TXTD viewer's Play button too,
        # whichever order the user does the two things in.
        self.voice_panel.image_opened.connect(lambda path: self.txtd_viewer.set_voice_source(path, None))
        self.voice_panel.txtd_requested.connect(self._show_txtd_entry)
        self.main_tabs.addTab(self.voice_panel, _tr("Dialogues"))
        self.music_panel = MusicPanel()
        self.main_tabs.addTab(self.music_panel, _tr("Music"))
        self.sfx_panel = SfxPanel()
        self.main_tabs.addTab(self.sfx_panel, _tr("SFX"))
        # The three STR movies. A separate tab, because they are in the disc's MOVIE folder and not
        # in TOMBA2.DAT, so they are not in the file tree.
        self.movie_panel = MoviePanel()
        self.main_tabs.addTab(self.movie_panel, _tr("Movies"))

        # Translation: the whole font page. Glyphs are selected directly on the page, so there is no
        # separate list.
        self.font_page_view = FontPageView()
        # self.build is the open disc's build; see apply_build_table.
        #
        # img_dirty is set when TOMBA2.IMG was changed since the disc was opened, by the font page
        # or a texture migration. Exports copy all other files from the original image, so without
        # it the change would be lost. A migration MUST set it: it changes TOMBA2.IDX too, and a new
        # IDX with the old IMG would break all artwork.
        self.build = ""
        self.img_dirty = False
        self.font_page_view.saved.connect(self._font_page_saved)

        # address -> the addresses of byte-identical copies of it, built
        # by idx_parser.parse_idx_file. Empty until a disc is open.
        self.txtd_twins = {}
        # Whether an edit is applied to those copies as well. The
        # viewer that owns the checkbox is built further down, so the
        # connection is made where it is created.
        self.twin_edits = True
        # Addresses an export has actually written, twins included. Kept
        # because turning twin-following off has to put a twin's row back
        # to what is true of it, and "was written by an earlier export"
        # is not the same as "never touched" - see _set_twin_edits.
        self.exported_addresses = set()
        self.translation_tab = self.font_page_view
        self.main_tabs.addTab(self.translation_tab, _tr("Translation"))
        self.main_character = characters.Characters(self)
        # Second, right after the level editor.
        self.main_tabs.insertTab(1, self.main_character, _tr("Characters"))
        # Loaded when the tab is first opened. Finding the codes used by the disc's text means
        # reading every text file, which takes about a minute.
        self._translation_loaded = False
        self.main_tabs.currentChanged.connect(self._tab_changed)
        self.setCentralWidget(self.main_tabs)

        # A tab that is playing sound gets a note symbol in its name.
        self._playback_tabs = (
            ("Dialogues", self.voice_panel),
            ("Music", self.music_panel),
            ("SFX", self.sfx_panel),
            ("Movies", self.movie_panel),
        )
        for _label, panel in self._playback_tabs:
            _panel_player(panel).playbackStateChanged.connect(self._refresh_playback_status)
        self._refresh_playback_status()

        # {"kind", "id", "dat_start", "offset", "data"} for every TXTD/TXT2 file with unsaved edits.
        # The "kind" ("txtd" or "txt2") tells _pack_pending_txtd_edits() which packer to use.
        self.pending_txtd_edits = {}

        # {"data", "label", "size"} for every file whose bytes are replaced whole, by an import or a
        # swap. These are written as they are, and formats/archive/repacker.py adjusts the DAT and
        # its pointers.
        self.pending_file_edits = {}
        # So that every view that loads an SMST uses the staged version - see the method.
        smst_parser.set_pending_source(self._pending_smst_blob)

        # (chunk_index, file_index) -> the QStandardItem for that TXTD/TXT2
        # file in self.tree_view, so pending edits can be highlighted there
        # too. Populated by idx_parser.parse_idx_file() each time an ISO is
        # opened.
        self.txtd_item_lookup = {}

        # (chunk_index, file_index) -> "edited" | "exported", mirroring the
        # color currently applied to that TXTD/TXT2 file's row. Kept
        # separately from txtd_item_lookup so the enclosing NN_DATA/AREA_NN
        # folder colors can be recomputed by aggregating over every file
        # inside them (see _refresh_folder_state_color) without having to
        # inspect Qt foreground brushes.
        self.txtd_file_states = {}

        # Set once an ISO has been opened and its TOMBA2.DAT/IDX/IMG have
        # been extracted to a temp folder (see open_iso_dialog / ISOHandler).
        self.dat_file = None
        # The disc's MAIN.EXE, once one has been found beside it. The
        # Level Editor reads the object handlers out of it - see
        # game/simulation/handler_models.py.
        self.mainexe_path = None
        self.iso_handler = None
        # Path to the open disc image. Export ISO needs the original disc to rebuild from, because
        # all files except DAT/IDX/IMG are copied from it.
        self.current_iso_path = None
        # Identifies the disc of this session - see disc/source_disc. A project stores this, so that
        # the track can be found after it was moved. Everything that needs the image (building a
        # disc, the spoken dialogue, an area's overlay) uses require_source_disc() and not
        # current_iso_path.
        self.source_disc = None
        # Set once a silent search for the disc has come up empty, so
        # playback stops re-scanning folders it has already looked in.
        self._disc_search_failed = False
        self._project_snapshot_path = None
        # The .t2p this session was opened from or last saved to, and
        # the directory it is unpacked into while it is open.
        self._project_file_path = None
        self._project_work = None
        self._saved_signature = None  # see gui/main_window/autosave.py
        self._restored_work = False
        self._quiet_errors = None
        # TOMBA2.SND - the music and the sound effects - held the way
        # MAIN.EXE and SOP.BIN are, so a sequence or a swapped sound can
        # be edited and saved with no disc attached.
        self.snd_edits = snd_edit.SndEdits()
        # The Music tab edits sequences straight into that store, so an
        # imported MIDI is kept by a project save like any other edit.
        self.music_panel.snd_edits = self.snd_edits
        self.music_panel.read_overlay = self.bin_file_bytes
        self.sfx_panel.snd_edits = self.snd_edits
        # An edited sequence or a swapped sound is a pending edit like
        # any other, so the status line and the tab markers have to
        # hear about it.
        self.music_panel.edits_changed.connect(self._refresh_edit_status)
        self.sfx_panel.edits_changed.connect(self._refresh_edit_status)
        self._sweep_stale_work_dirs()
        self._work_dirs_timer = QTimer(self)
        self._work_dirs_timer.timeout.connect(self._keep_work_dirs)
        self._work_dirs_timer.start(30 * 60 * 1000)

        # The names on the tree's file rows, and where they came from.
        # Notes saved in the project file: "glossary", "review" and "about" (gui/main_window/text.py,
        # gui/dialogs/mod_details.py).
        self.project_info = {}
        # `labels` is whichever labels file is in force; `labels_override`
        # is set only when the user loaded one by hand, and then it stays
        # in force across opening another disc instead of being replaced
        # by whatever auto-detection would have picked (see
        # load_labels_for_disc).
        self.labels = None
        self.labels_override = None
        # Set when a row has been renamed and not exported since.
        self.labels_dirty = False

        self.setup_tree_view()
        self.setup_widgets()
        # One store for both a per-channel import (Dialogues) and a
        # per-line one (TXTD), so either can trigger the same Export
        # patched BIN and neither loses the other's staged sectors.
        self.voice_edits = VoiceEditStore()
        self.voice_panel.set_edit_store(self.voice_edits)
        self.txtd_viewer.set_edit_store(self.voice_edits)
        # Replaced BGM is staged disc sectors too, so it shares the store
        # and with it Build ROM and the project file.
        self.music_panel.set_edit_store(self.voice_edits)
        self.txtd_viewer.content_changed.connect(self.on_txtd_content_changed)
        self.txtd_viewer.twin_edits_toggled.connect(self._set_twin_edits)
        self.txt2_viewer.content_changed.connect(self.on_txt2_content_changed)
        self.mainexe_viewer.content_changed.connect(self.on_mainexe_content_changed)
        self.bins_viewer.content_changed.connect(self.on_bins_content_changed)
        self.tree_view.selectionModel().selectionChanged.connect(self.on_tree_selection_changed)
        self.setStatusBar(QStatusBar(self))

        toolbar = QToolBar(_tr("Main Toolbar"))
        # Only the BIN data track has everything: an ISO cannot contain the Form 2 voice sectors,
        # and a CD folder's copy of them is incomplete. It is therefore the only way to open a disc
        # on the toolbar. The other two are in the File menu.

        open_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveDVDIcon), _tr("Open ROM"), self
        )
        open_action.setToolTip(
            _tr(
                "Open the disc's data track (Track 1 of a bin/cue). Only this contains the "
                "complete voice track"
            )
        )

        open_folder_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton),
            _tr("Open Project Folder / Game Folder..."),
            self,
        )
        open_folder_action.setToolTip(
            _tr(
                "Resume a project saved as a folder, or open an already-extracted "
                "game-files folder directly. 'Save ISO' is unavailable for folders."
            )
        )
        open_folder_action.triggered.connect(lambda: self.open_folder_dialog())

        export_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton),
            _tr("Export raw binary"),
            self,
        )
        export_action.setToolTip(
            _tr(
                "Export the selected row's bytes from the DAT as one file, unpacked and unchanged"
            )
        )
        export_action.triggered.connect(lambda: self.export_selected_bytes())
        export_files_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveFDIcon), _tr("Save IDX/DAT"), self
        )
        export_files_action.setToolTip(
            _tr("Rebuild TOMBA2.DAT and TOMBA2.IDX with all pending TXTD/TXT2 edits applied")
        )
        export_files_action.triggered.connect(self.export_all_files)
        self.export_files_action = export_files_action

        open_project_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon), _tr("Open Project..."), self
        )
        open_project_action.setShortcut("Ctrl+O")
        open_project_action.setToolTip(
            _tr(
                "Open a .t2p project: one file with all changes made here (text, font page, "
                "models, textures, MAIN.EXE)"
            )
        )
        open_project_action.triggered.connect(lambda: self.open_project_file())

        save_project_file_action = QAction(_tr("Save Project"), self)
        save_project_file_action.setShortcut("Ctrl+S")
        save_project_file_action.setToolTip(_tr("Save all changes to the project file"))
        save_project_file_action.triggered.connect(self.save_project)

        save_project_as_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton),
            _tr("Save Project As..."),
            self,
        )
        save_project_as_action.setShortcut("Ctrl+Shift+S")
        save_project_as_action.setToolTip(
            _tr(
                "Save all changes (text, font page, models, textures, MAIN.EXE) as one small "
                ".t2p file"
            )
        )
        save_project_as_action.triggered.connect(lambda: self.save_project_file())

        save_project_action = QAction(_tr("Save as Project Folder..."), self)
        save_project_action.setToolTip(
            _tr(
                "Create a persistent working folder containing the current "
                "text, font page, MAIN.EXE and character assignments"
            )
        )
        save_project_action.triggered.connect(lambda: self.save_translation_project())

        attach_disc_action = QAction(_tr("Attach Disc Image..."), self)
        attach_disc_action.setToolTip(
            _tr(
                "Select the original disc of this project. Needed for the spoken dialogue, the "
                "CD music and Build ROM, because extracted files do not contain them. Open the "
                ".cue if there is one, because it lists both tracks."
            )
        )
        attach_disc_action.triggered.connect(self.attach_disc_dialog)
        self.attach_disc_action = attach_disc_action

        export_bin_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveHDIcon),
            _tr("Build ROM (BIN/CUE/CAR)..."),
            self,
        )
        export_bin_action.setToolTip(
            _tr(
                "Write the edits into a copy of the disc's data track and save a cue sheet and "
                "the audio track next to it. Only the sectors of edited files change, so the XA "
                "music and voice are kept and the disc is playable. Special Edition CAR images "
                "save as CAR"
            )
        )
        export_bin_action.triggered.connect(self.export_bin)
        self.export_bin_action = export_bin_action

        export_iso_action = QAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveDVDIcon), _tr("Save ISO"), self
        )
        export_iso_action.setToolTip(
            _tr(
                "Rebuild the opened disc as a new .iso, with any pending TXTD/TXT2 edits "
                "applied. It has 2048-byte sectors, so the XA music and voice are lost. For a "
                "playable disc use the bin/cue"
            )
        )
        export_iso_action.triggered.connect(self.export_iso)
        self.export_iso_action = export_iso_action
        open_action.triggered.connect(lambda: self.open_iso_dialog())

        open_iso_action = QAction(_tr("Open ISO/IMG..."), self)
        open_iso_action.setToolTip(
            _tr(
                "Open a 2048-byte ISO. The XA music and voice are missing in an ISO; everything "
                "else works"
            )
        )
        open_iso_action.triggered.connect(lambda: self.open_iso_dialog(iso_only=True))

        # The same actions are in the toolbar and the File menu. Opening comes first, projects
        # before discs, and on the right are the things to produce. Save IDX/DAT is only in the menu.
        # The patch and merge buttons are added below, with their menu actions.
        toolbar.addAction(open_action)
        toolbar.addAction(open_project_action)

        opened = toolbar.addSeparator()
        toolbar.addAction(export_bin_action)
        toolbar.addAction(save_project_as_action)
        # Toolbar buttons have shorter captions than the menu, for example for "Save Project As...".
        for action, caption in (
            (open_project_action, N_("Open Project")),
            (open_action, N_("Open ROM")),
            (export_bin_action, N_("Build ROM")),
            (save_project_as_action, N_("Save Project")),
        ):
            action.setIconText(_tr(caption))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        self.addToolBar(toolbar)

        import_labels_action = QAction(_tr("Import Labels..."), self)
        import_labels_action.setToolTip(
            _tr(
                "Import a labels file: a JSON with the names of this build's files in the tree. "
                "The tool includes one for each supported build; use this for your own."
            )
        )
        import_labels_action.triggered.connect(self.load_labels_dialog)

        export_labels_action = QAction(_tr("Export Labels..."), self)
        export_labels_action.setToolTip(
            _tr(
                "Save the names in the tree as a labels file. Rename a row with F2 or the "
                "right-click menu; its address and type do not change."
            )
        )
        export_labels_action.triggered.connect(self.export_labels_dialog)

        builtin_labels_action = QAction(_tr("Use Built-in Labels"), self)
        builtin_labels_action.setToolTip(_tr("Use the labels file that matches the open disc "
                                             "again"))
        builtin_labels_action.triggered.connect(self.use_builtin_labels)
        self.builtin_labels_action = builtin_labels_action
        builtin_labels_action.setEnabled(False)

        # Opening first, then the disc, then the two main outputs. Exports of single parts are under
        # Advanced. "Save ISO" is there too, because it does not include the soundtrack.
        file_menu = self.menuBar().addMenu(_tr("&File"))
        file_menu.addAction(open_project_action)
        file_menu.addSeparator()
        file_menu.addAction(open_action)
        file_menu.addAction(open_iso_action)
        file_menu.addAction(open_folder_action)
        file_menu.addSeparator()
        file_menu.addAction(attach_disc_action)
        file_menu.addSeparator()
        file_menu.addAction(save_project_file_action)
        file_menu.addAction(save_project_as_action)
        file_menu.addAction(export_bin_action)
        file_menu.addSeparator()
        changes_action = QAction(_tr("Changes in This Project..."), self)
        changes_action.setToolTip(_tr("List what differs from the original disc and restore parts of it"))
        changes_action.triggered.connect(lambda: self.show_changes())
        file_menu.addAction(changes_action)
        merge_action = QAction(_tr("Merge Project..."), self)
        merge_action.setToolTip(_tr("Take the changes of another project into this one"))
        merge_action.triggered.connect(lambda: self.merge_project())
        check_action = file_menu.addAction(_tr("Check Project..."))
        check_action.setStatusTip(
            _tr("Look for doors that lead nowhere, floors without collision, missing letters and full memory")
        )
        check_action.triggered.connect(lambda: self.show_project_check())
        map_action = file_menu.addAction(_tr("Level Map..."))
        map_action.setStatusTip(_tr("Which level leads to which, and the levels without a way in or out"))
        map_action.triggered.connect(lambda: self.show_level_map())
        moves_action = file_menu.addAction(_tr("Tomba's Moves..."))
        moves_action.setStatusTip(_tr("Watch Tomba jump, run and attack with each weapon, with the code that runs"))
        moves_action.triggered.connect(lambda: self.show_tomba_moves())
        file_menu.addAction(merge_action)
        file_menu.addSeparator()
        export_patch_action = QAction(_tr("Export Patch..."), self)
        export_patch_action.setToolTip(
            _tr("Save only the changes as a small xdelta or PPF file, for sharing a mod without the game")
        )
        export_patch_action.triggered.connect(lambda: self.export_patch())
        file_menu.addAction(export_patch_action)
        apply_patch_action = QAction(_tr("Apply Patch..."), self)
        apply_patch_action.setToolTip(_tr("Make a patched disc from an original disc and a patch"))
        apply_patch_action.triggered.connect(lambda: self.apply_patch_dialog())
        file_menu.addAction(apply_patch_action)
        icons = QStyle.StandardPixmap
        for action, icon, before in (
            (apply_patch_action, icons.SP_DialogApplyButton, opened),
            (merge_action, icons.SP_FileDialogNewFolder, opened),
            (export_patch_action, icons.SP_ArrowDown, save_project_as_action),
        ):
            action.setIcon(self.style().standardIcon(icon))
            toolbar.insertAction(before, action)
        file_menu.addSeparator()
        edit_menu._add(file_menu, self.level_panel.viewer.export_action, self.level_panel.viewer.gif_action)
        file_menu.addSeparator()
        file_menu.addAction(import_labels_action)
        file_menu.addAction(export_labels_action)
        file_menu.addAction(builtin_labels_action)
        file_menu.addSeparator()
        advanced_menu = file_menu.addMenu(_tr("Advanced"))
        advanced_menu.addAction(save_project_action)
        advanced_menu.addSeparator()
        advanced_menu.addAction(export_files_action)
        advanced_menu.addAction(export_action)
        advanced_menu.addAction(export_iso_action)
        recent.add_to_menu(self, file_menu)
        exit_action = QAction(_tr("E&xit"), self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        edit_menu.add_edit_menu(self)
        edit_menu.add_view_menu(self)

        font_menu = self.menuBar().addMenu(_tr("F&ont Page"))
        export_font_action = QAction(_tr("Export Font Page..."), self)
        export_font_action.setToolTip(_tr("Write chunk 0 - the font and menu page - out as an indexed PNG"))
        export_font_action.triggered.connect(self.export_font_page)
        font_menu.addAction(export_font_action)
        import_font_action = QAction(_tr("Import Font Page..."), self)
        import_font_action.setToolTip(_tr("Import an edited page and compress it again"))
        import_font_action.triggered.connect(self.import_font_page)
        font_menu.addAction(import_font_action)
        font_menu.addSeparator()
        translate_action = QAction(_tr("Font && Translation..."), self)
        translate_action.setToolTip(_tr("Draw glyphs and assign characters to codes, for a "
                                        "translation"))
        translate_action.triggered.connect(self.open_font_editor)
        font_menu.addAction(translate_action)

        # The script is exported as one file for translation and imported as one file - see
        # import_text() and formats/text/translation_io.
        text_menu = self.menuBar().addMenu(_tr("T&ranslation"))
        self._script_search = None
        search_action = QAction(_tr("Find and Replace..."), self)
        search_action.setShortcut("Ctrl+Shift+F")
        search_action.setToolTip(
            _tr("Search all dialogue at once, and list texts that are not translated or too long")
        )
        search_action.triggered.connect(lambda: self.open_script_search())
        text_menu.addAction(search_action)
        glossary_action = QAction(_tr("Glossary..."), self)
        glossary_action.setToolTip(_tr("Fixed translations of names and items, to find texts that do not use them"))
        glossary_action.triggered.connect(lambda: self.open_glossary())
        text_menu.addAction(glossary_action)
        text_menu.addSeparator()
        export_text_menu = text_menu.addMenu(_tr("Export Text"))
        for label, tip, slot in (
            (
                _tr("Selected Entry..."),
                _tr("The selected entry of the open text file"),
                self.export_text_entry,
            ),
            (_tr("Current File..."), _tr("Every entry of the open text file"), self.export_text_file),
            (
                _tr("Whole Script..."),
                _tr("Every TXTD, TXT1 and TXT2 on the disc, plus MAIN.EXE " "and SOP.BIN"),
                self.export_text_all,
            ),
        ):
            action = QAction(label, self)
            action.setToolTip(tip)
            action.triggered.connect(slot)
            export_text_menu.addAction(action)
        import_text_action = QAction(_tr("Import Translated Text..."), self)
        import_text_action.setToolTip(_tr("Import a translated export as pending edits"))
        import_text_action.triggered.connect(self.import_text)
        text_menu.addAction(import_text_action)
        text_menu.addSeparator()
        export_letters_action = QAction(_tr("Export Letter Assignments..."), self)
        export_letters_action.setToolTip(
            _tr("Save the assigned cell of each new letter as a file, for use with another disc")
        )
        export_letters_action.triggered.connect(self.export_letters)
        text_menu.addAction(export_letters_action)
        import_letters_action = QAction(_tr("Import Letter Assignments..."), self)
        import_letters_action.setToolTip(_tr("Import saved letter-to-cell assignments"))
        import_letters_action.triggered.connect(self.import_letters)
        text_menu.addAction(import_letters_action)

        mods_menu = self.menuBar().addMenu(_tr("&Mods"))
        mods_menu.setToolTipsVisible(True)
        swap_action = QAction(_tr("Play as Another Character..."), self)
        swap_action.setToolTip(
            _tr(
                "Use another character's body (Tabby, or any character found in an area) for "
                "Tomba's costumes, with all of his animations"
            )
        )
        swap_action.triggered.connect(self.open_character_swap)
        mods_menu.addAction(swap_action)
        tomba_anim_action = QAction(_tr("Replace Tomba's Animation..."), self)
        tomba_anim_action.setToolTip(
            _tr(
                "Open Tomba's animations (AREA_01 TANP) in the animation viewer "
                "with his model and skeleton, and the Replace animation dialog"
            )
        )
        tomba_anim_action.triggered.connect(self.open_tomba_animations)
        mods_menu.addAction(tomba_anim_action)
        for spec in gameplay.GAMES:
            action = mods_menu.addAction(
                _tr(spec[0]) + "…", lambda checked=False, item=spec: gameplay.edit(self, item)
            )
            action.setToolTip(_tr(spec[2]))
        quests_action = mods_menu.addAction(_tr("Quests..."), self.open_quests)
        quests_action.setToolTip(
            _tr("Names, AP rewards and order of the quests, and where each one is started and completed")
        )
        details_action = mods_menu.addAction(_tr("Mod Details..."), self.edit_mod_details)
        details_action.setToolTip(_tr("Title, author, version and description, for the file next to an exported patch"))
        self.skip_logos_action = QAction(_tr("Boot Straight to the Title"), self, checkable=True)
        self.skip_logos_action.setToolTip(
            _tr(
                "No Whoopee Camp logo (LOGO.STR) and no opening movie (OP.STR): "
                "the game boots to the New Game / Load Game menu"
            )
        )
        self.skip_logos_action.triggered.connect(self.toggle_skip_logos)
        mods_menu.addAction(self.skip_logos_action)
        self.skip_intro_action = QAction(_tr("Skip the Story Intro"), self, checkable=True)
        self.skip_intro_action.setToolTip(
            _tr(
                "New Game goes straight from the title screen to the first area, "
                "without the letter / vortex story intro"
            )
        )
        self.skip_intro_action.triggered.connect(self.toggle_skip_intro)
        mods_menu.addAction(self.skip_intro_action)
        mods_menu.aboutToShow.connect(self.refresh_boot_mod_actions)

        settings_menu = self.menuBar().addMenu(_tr("&Settings"))
        theme_menu = settings_menu.addMenu(_tr("Theme"))
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        self._theme_settings = QSettings("Tomba2Edit", "Tomba2Edit")
        current_theme = self._theme_settings.value("theme", theme.DEFAULT_THEME)
        if current_theme not in theme.THEMES:
            current_theme = theme.DEFAULT_THEME  # stale value from an older theme key set
        for theme_name in theme.THEMES:
            action = QAction(_tr(theme.LABELS[theme_name]), self, checkable=True)
            action.setChecked(theme_name == current_theme)
            action.triggered.connect(lambda checked, t=theme_name: self._apply_and_save_theme(t))
            theme_group.addAction(action)
            theme_menu.addAction(action)
        theme.apply_theme(QApplication.instance(), current_theme)

        background_menu = settings_menu.addMenu(_tr("3D view background"))
        background_group = QActionGroup(self)
        background = self._theme_settings.value("background", "")
        if background not in theme.BACKGROUNDS:
            background = ""
        for name, label in {"": N_("Same as the theme"), **theme.BACKGROUNDS}.items():
            action = QAction(_tr(label), self, checkable=True)
            action.setChecked(name == background)
            action.setData(name)
            action.triggered.connect(lambda checked, b=name: self._choose_background(b))
            background_group.addAction(action)
            background_menu.addAction(action)
            if not name:
                background_menu.addSeparator()
        background_menu.addSeparator()
        background_menu.addAction(_tr("Change the colours..."), self._change_background_colours)
        grid_action = background_menu.addAction(_tr("Show the grid"))
        grid_action.setCheckable(True)
        background_colours.restore(self._theme_settings)
        grid_action.setChecked(theme.show_grid)
        grid_action.toggled.connect(lambda shown: background_colours.show_grid(self._theme_settings, shown))
        self.background_actions = background_group.actions()
        theme.set_background(QApplication.instance(), background)

        language_menu = settings_menu.addMenu(_tr("Language"))
        language_group = QActionGroup(self)
        for code, native_name in i18n.LANGUAGES.items():
            action = QAction(native_name, self, checkable=True)
            action.setChecked(code == i18n.language)
            action.triggered.connect(lambda checked, c=code: self._choose_language(c))
            language_group.addAction(action)
            language_menu.addAction(action)

        settings_menu.addSeparator()
        check_updates = QAction(_tr("Check for Updates..."), self)
        check_updates.triggered.connect(lambda: updater.check(self, version, manual=True))
        settings_menu.addAction(check_updates)
        updates_at_start = QAction(_tr("Check for updates at startup"), self, checkable=True)
        updates_at_start.setChecked(updater.check_on_startup_enabled())
        updates_at_start.toggled.connect(updater.set_check_on_startup)
        self.autosave = Autosave(self)
        autosave_action = QAction(_tr("Autosave every 5 minutes"), self, checkable=True)
        autosave_action.setToolTip(
            _tr("Keeps a copy of unsaved work, which is offered at the next start if the program crashed")
        )
        autosave_action.setChecked(self.autosave.enabled())
        autosave_action.toggled.connect(self.autosave.set_enabled)
        settings_menu.aboutToShow.connect(
            lambda: updates_at_start.setChecked(updater.check_on_startup_enabled())
        )
        settings_menu.addAction(updates_at_start)
        if crash_report.SERVICE:
            send_crashes = settings_menu.addAction(_tr("Send crash reports automatically"))
            send_crashes.setCheckable(True)
            send_crashes.setChecked(crash_report.automatic())
            send_crashes.toggled.connect(crash_report.set_automatic)
        settings_menu.addSeparator()
        settings_menu.addAction(autosave_action)
        settings_menu.addSeparator()
        console_action = settings_menu.addAction(_tr("Console"), lambda: console.show(self))
        console_action.setToolTip(_tr("Shows the messages that the program prints while it works"))

        self.folder_info_label = QLabel(_tr("Select a Tomba! 2 ISO file to begin"))
        self.statusBar().addPermanentWidget(self.folder_info_label)

        # Fixed to match the left-pane width used by MainExeViewer/BinsViewer
        # (formats/executable/mainbin_viewer.py, formats/executable/bins_viewer.py) so the tree/entries
        # pane doesn't visibly jump width when switching tabs.
        initial_treeview_width = 350
        self.splitter.setSizes([initial_treeview_width, self.width() - initial_treeview_width])

    def _load_mainexe(self, exe_path):
        """Load exe_path into the MAIN.EXE tab. If there is no file or its layout is not supported,
        clear the tab and show the reason.
        """
        # The Level Editor needs it too: its code decides which model an object has.
        self.mainexe_path = exe_path
        self._code_titles = self._code_messages = None
        self._tomba_clips = None
        # The build decides where every routine and variable is.
        build = game_build.use(exe_path)
        print(f"Code build: {build.label}")
        for viewer in (self.bins_viewer, self.mainexe_viewer):
            viewer.code_view.mark_previews()
        if not exe_path:
            self.mainexe_viewer.clear_cache()
            return
        try:
            self.mainexe_viewer.preview.set_source(
                os.path.dirname(self.dat_file) if self.dat_file else None, self.preview_glyph_top()
            )
            self.mainexe_viewer.load_exe(exe_path)
            self.mainexe_viewer.code_view.labeler = self._code_asset_label
        except MainBinEditError as e:
            self.mainexe_viewer.clear_cache()
            QMessageBox.warning(
                self,
                _tr("MAIN.EXE not editable"),
                _tr("Found a MAIN.EXE, but couldn't load it for editing:\n\n{0}").format(e),
            )

    def _load_bins(self, overlays, sop_path):
        """Fill the BINs tab. overlays: [{"name", "size"}, ...] for the files in the disc's BIN/
        folder; sop_path: the extracted SOP.BIN or None. An unknown SOP.BIN is shown read-only
        (see BinsViewer). What each overlay is comes from the labels file's "bins" section.
        """
        self.bins_viewer.set_font_source(
            os.path.dirname(self.dat_file) if self.dat_file else None, self.preview_glyph_top()
        )
        self.bins_viewer.load_overlays(overlays, sop_path, self.labels.bins if self.labels else None)
        self.bins_viewer.set_asset_labeler(self._code_asset_label)

    def _code_asset_label(self, kind, number):
        """A name for an asset a routine of an overlay uses, when one is known."""
        if kind in ("Item", "Event") and self.mainexe_path:
            if self._code_titles is None:
                from pathlib import Path
                from formats.sprites.pickup_art import item_names
                from game.events.event_script import event_titles

                try:
                    self._code_titles = {
                        "Item": item_names(self.mainexe_path),
                        "Event": event_titles(Path(self.mainexe_path).read_bytes()),
                    }
                except (OSError, ValueError, struct.error):
                    self._code_titles = {"Item": {}, "Event": {}}
            return self._code_titles[kind].get(number)
        if kind == "Level":
            panel = self.level_panel
            return next((name for chunk, name in panel._level_names.items() if panel._area_of(chunk) == number), None)
        if kind == "Music":
            return _tr({**seq.RESIDENT_USES, **seq.AREA_USES}.get(number & 0x7F, "")) or None
        if kind == "Message" and self.dat_file:
            if getattr(self, "_code_messages", None) is None:
                try:
                    idx = os.path.join(os.path.dirname(self.dat_file), "TOMBA2.IDX")
                    self._code_messages = system_messages.load(self.dat_file, idx)
                except (OSError, ValueError, struct.error):
                    self._code_messages = []
            return self._code_messages[number].strip() if 0 <= number < len(self._code_messages) else None
        if kind != "Tomba animation":
            return None
        try:
            if getattr(self, "_tomba_clips", None) is None:
                paths = self._swap_paths()
                from game.characters import character_swap

                _anmp, bank = character_swap.tomba_animations(
                    paths["exe"].read_bytes(), paths["dat"].read_bytes(), paths["idx"].read_bytes()
                )
                self._tomba_clips = {c.id: c.name for c in bank.clips if c.name}
            return self._tomba_clips.get(number)
        except Exception:
            self._tomba_clips = {}
            return None

    def _area_names(self):
        """{chunk index: the name of its folder in the tree}. The AREA folders are named after their
        level (see idx_parser.apply_labels), and the Level Editor's area list uses the same names
        without the file count.
        """
        model = self.tree_view.model()
        names = {}
        if model is None:
            return names
        root = model.invisibleRootItem()
        for row in range(root.rowCount()):
            text = root.child(row).text()
            index = area_index_of(root.child(row))
            if index is None:
                continue
            names[index] = re.sub(r"\s*\(\d+\)$", "", text)
        return names

    def _load_level_editor(self):
        """Set the Level Editor to the newly opened disc."""
        if not self.dat_file:
            return
        cd_folder = os.path.dirname(self.dat_file)
        if getattr(self, "_level_files", None) is not None:
            self._level_files.close()
        self._level_files = None
        self.level_panel.set_disc(
            self.dat_file,
            os.path.join(cd_folder, "TOMBA2.IDX"),
            self.overlay_for_area,
            # The character models' texture pages are only ever in
            # AREA_01's chunk, so a level's VRAM needs it merged in for
            # the people standing in the level to be textured at all.
            lambda chunk: self._load_area_vram_bytes(chunk, merge_common=True),
            self._area_names(),
            self.mainexe_path,
        )

    def closeEvent(self, event):
        if not self._confirm_project_before_close(event):
            event.ignore()
            return
        self.autosave.stop()
        self.img_browser.stop()
        self.voice_panel.reset_disc()
        if self.iso_handler:
            self.iso_handler.cleanup()
        # An open .t2p is unpacked in a temp folder, which is no longer needed. The game's files in
        # it may still be open, and Windows cannot delete those; the next start does it (see
        # _sweep_stale_work_dirs).
        if self._project_work:
            shutil.rmtree(self._project_work, ignore_errors=True)
            self._project_work = None
        # The Movies tab has its own decoder thread, which must be stopped before the window closes,
        # or Qt aborts the program.
        self.movie_panel.close()
        # The Level Editor's threads have to end first too, or closing the window during a load
        # would abort the program.
        self.level_panel.shutdown_loaders()
        super().closeEvent(event)

    def _apply_and_save_theme(self, theme_name):
        theme.apply_theme(QApplication.instance(), theme_name)
        self._theme_settings.setValue("theme", theme_name)

    def _choose_background(self, name):
        theme.set_background(QApplication.instance(), name)
        self._theme_settings.setValue("background", name)

    def _change_background_colours(self):
        chosen = self._theme_settings.value("background", "")
        before = theme.background()
        dialog = background_colours.BackgroundColours(self._theme_settings, self)
        if dialog.exec() and dialog.name() != before:
            chosen = dialog.name()
            self._theme_settings.setValue("background", chosen)
        theme.set_background(QApplication.instance(), chosen)
        for action in self.background_actions:
            action.setChecked(action.data() == chosen)

    def setup_widgets(self):
        self.txtd_viewer = TXTDViewer()
        self.txt2_viewer = TXT2Viewer()
        self.mdat_viewer = MDATViewer()
        # A DRWA is not a separate file. It is the start of an MDAT entry, and its pointers lead to
        # that entry's geometry (see formats/level_drawmaps/drwa_parser.py). It is shown as a second
        # tab of the MDAT.
        self.drwa_viewer = DRWAViewer()
        # The 3D view is inside a panel with the drawmap's entries and their polygons, so that a
        # face can be traced to its record - see formats/level_geometry/mdat_panel.py.
        self.mdat_panel = MDATPanel(self.mdat_viewer)
        self.mdat_tabs = QTabWidget()
        self.mdat_tabs.addTab(self.mdat_panel, _tr("3D View"))
        self.mdat_tabs.addTab(self.drwa_viewer, _tr("Drawmap (DRWA)"))
        # A DRWB is a separate file, unlike a DRWA. There are four of them, with their own tree
        # rows.
        self.drwb_viewer = DRWBViewer()
        # An SMST has the same polygons as an MDAT but no drawmap, because it contains a model's
        # parts. It has its own 3D view with a part list.
        self.smst_viewer = SMSTViewer(orbit=("smst_tab", False))
        self.smst_panel = SMSTPanel(self.smst_viewer)
        # TANP/BETP/ALFD/MDAP are all the same animation container, so
        # one viewer serves every name a labels file may give them.
        self.anmp_viewer = ANMPViewer()
        self.scld_viewer = SCLDViewer()
        self.scld_panel = SCLDDebugPanel(self.scld_viewer)
        self.sprt_viewer = SPRTViewer()
        self.bgmp_viewer = BGMPViewer()
        self.vram_viewer = VRAMViewer()  # Add this line
        self.img_viewer = IMGViewer()

        self.widgets = {
            "Folder": QLabel(_tr("This is a folder")),
            "SPRT": self.sprt_viewer,
            "BGMP": self.bgmp_viewer,
            "TXTD": self.txtd_viewer,
            "TXT1": self.txt2_viewer,  # same layout as TXT2, shares the viewer
            "TXT2": self.txt2_viewer,
            "MDAT": self.mdat_tabs,
            "SMST": self.smst_panel,
            "ANMP": self.anmp_viewer,
            "TANP": self.anmp_viewer,
            "BETP": self.anmp_viewer,
            "ALFD": self.anmp_viewer,
            "ALFP": self.anmp_viewer,
            "MDAP": self.anmp_viewer,
            "DRWB": self.drwb_viewer,
            "SCLD": self.scld_panel,
            "VRAM": self.vram_viewer,  # Add this line
            "IMG": self.img_viewer,
            "DEFAULT": QLabel(_tr("File Viewer")),
        }
        for widget in self.widgets.values():
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter) if isinstance(widget, QLabel) else None
            self.widgets_area.addWidget(widget)
