"""Opens what a routine names, such as a sound, a model or a quest, each in the tab that shows it."""

from pathlib import Path
import struct

from PyQt6.QtCore import QBuffer, QIODevice, Qt, QTimer
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import QApplication, QMessageBox

from formats.audio import xa
from formats.sprites import pickup_art
from formats.text import system_messages
from game.builds import game_build
from game.characters import character_swap, portrait, routine_run
from game.native_code import code_index
from gui.i18n import tr as _tr
from gui.level.events.decoders import ResidentVoiceDecode
from gui.level.scene.files import area_files

TOMBA_ANIMATIONS = character_swap.SYSTEM_CHUNK, 4  # the chunk and file of his ANMP


class AssetLinksMixin:
    """Mixed into MainWindow and uses its attributes through self."""

    def open_asset(self, image, routine, kind, number, part):
        """Open what a routine names. `part`: the part of a model, or -1."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._open_asset(image, routine, kind, number, part)
            error = None
        except (OSError, ValueError, KeyError, struct.error) as exc:
            error = str(exc) or _tr('This could not be found in the level.')
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            QMessageBox.information(self, _tr('Open'), error)

    def _open_asset(self, image, routine, kind, number, part):
        if not self.dat_file or not self.level_panel.main_path:
            raise ValueError(_tr('Open a game or project first.'))
        chunk = self._chunk_of_image(image)
        area = 0 if chunk is None else self.level_panel._area_of(chunk)
        if kind == 'Sound effect':
            self.show_sound(area, number)
            return
        if kind == 'Tomba animation':
            opened = self._open_tomba_animation(number)
        elif kind == 'Effect':
            opened = self._open_effect(area, number)
        elif kind in ('Music', 'Song'):
            self.main_tabs.setCurrentWidget(self.music_panel)
            panel = self.music_panel
            opened = panel.play_song(number) if kind == 'Song' else panel.play_sequence(number & 0x7F, image)
        elif kind == 'Voice line':
            self._play_voice_line(number)
            opened = True
        elif kind == 'Event':
            opened = self._open_quest(number)
        elif kind in ('Item', 'Message'):
            opened = self._open_text(kind, number)
        elif kind == 'Level':
            there = next((chunk for chunk in self.level_panel._level_names if self.level_panel._area_of(chunk) == number), None)
            opened = there is not None
            if opened:
                self.main_tabs.setCurrentWidget(self.level_panel)
                self.level_panel.go_to(there)
        elif kind == 'Pickup table':
            self.main_tabs.setCurrentWidget(self.level_panel)
            opened = chunk is not None
            if opened:
                self.level_panel.go_to(chunk)
        else:
            opened = self._open_level_file(area, image, routine, kind, number, part)
        if not opened:
            raise ValueError(_tr('This could not be found in the level.'))

    def _play_voice_line(self, number):
        """Plays one of the story's clips. A second click stops it."""
        player = getattr(self, '_voice_line_player', None)
        if player and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            player.stop()
            self.statusBar().clearMessage()
            if self._voice_line == number:
                return
        self._voice_line = number
        image = self.voice_image_path()
        if not image:
            raise ValueError(_tr('Attach the source disc to preview this voice line.'))
        job = self._voice_line_job = ResidentVoiceDecode(Path(self.level_panel.main_path).read_bytes(), str(image), number, self)
        job.decoded.connect(lambda result: self._voice_line_ready(number, result))
        self.statusBar().showMessage(_tr('Reading the voice line…'))
        job.start()

    def _voice_line_ready(self, number, result):
        if number != self._voice_line:
            return  # another one was clicked since
        samples, rate, note = result
        if samples is None:
            self.statusBar().clearMessage()
            QMessageBox.information(self, _tr('Open'), note)
            return
        if getattr(self, '_voice_line_player', None) is None:
            self._voice_line_player = QMediaPlayer(self)
            self._voice_line_player.setAudioOutput(QAudioOutput(self))
        self._voice_line_player.stop()
        self._voice_line_buffer = QBuffer(self)
        self._voice_line_buffer.setData(xa.wav_bytes(samples, rate))
        self._voice_line_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._voice_line_player.setSourceDevice(self._voice_line_buffer)
        self._voice_line_player.play()
        seconds = len(samples) / rate
        self.statusBar().showMessage(
            _tr('Voice line {0}, {1:.0f} s. Click it again to stop it.').format(number, seconds), int(seconds * 1000))

    def _open_quest(self, number):
        dialog = self.open_quests()
        if dialog is None or not 1 <= number <= dialog.table.rowCount():
            return dialog is None
        dialog.table.selectRow(number - 1)
        dialog.table.scrollToItem(dialog.table.item(number - 1, 0))
        return True

    def _open_text(self, kind, number):
        """Show the text of an item's name or of a message where it is edited."""
        if kind == 'Item':
            at = pickup_art.item_name_offset(self.level_panel.main_path, number)
            self.mainexe_viewer.tabs.setCurrentIndex(0)
            return at is not None and self.show_text_entry(f'mainexe:{at:X}') is not False
        start, files = area_files(str(Path(self.dat_file).with_name('TOMBA2.IDX')), system_messages.RESIDENT_CHUNK)
        at = next((start + offset for _index, number_, offset, _size in files if number_ == system_messages.FILE_ID), None)
        return at is not None and self.show_text_entry(f'txt2:{at:X}:{number}') is not False

    def _open_tomba_animation(self, number):
        paths = self._swap_paths()
        _anmp, bank = character_swap.tomba_animations(
            paths['exe'].read_bytes(), paths['dat'].read_bytes(), paths['idx'].read_bytes()
        )
        clip = next((clip for clip in bank.clips if clip.id == number), None)
        chunk, file_id = TOMBA_ANIMATIONS
        base, files = area_files(str(paths['idx']), chunk)
        address = next((base + offset for index, _id, offset, _size in files if index == file_id), None)
        return bool(clip) and address is not None and self.show_animation(chunk, address, clip.steps[0].address)

    def _program_path(self, image):
        """The file of MAIN.EXE or of an overlay, or None."""
        return self.level_panel.main_path if image == 'MAIN' else self.bin_file_path(image + '.BIN')

    def _open_effect(self, area, number):
        """Show the routine that runs an effect."""
        found = code_index.effect_entry(number)
        if not found:
            return False
        build, (image, entry) = game_build.current(), found
        image = image or game_build.area_image(area)
        path = self._program_path(image)
        data, base = Path(path).read_bytes(), build.overlay_base
        at = build.address(entry, image)
        if image == 'MAIN':
            data, base = data[0x800:], struct.unpack_from('<I', data, 0x18)[0]
        if not at or not 0 <= at - base <= len(data) - 4:
            return False
        routine = struct.unpack_from('<I', data, at - base)[0]
        where = image if routine >= build.overlay_base else 'MAIN'
        name = code_index.routine_at(build.us(routine, where), where)
        if name:
            self.show_code(where, name)
        return bool(name)

    def _asset_stage(self, area):
        """The level with its files loaded, kept for the next asset of the same level."""
        overlay = self.bin_file_path(game_build.area_image(area) + '.BIN')
        if not overlay:
            raise ValueError(_tr('No level uses this file.'))
        dat = Path(self.dat_file)
        paths = Path(self.level_panel.main_path), Path(overlay), dat, dat.with_name('TOMBA2.IDX')
        stamp = area, tuple((path, path.stat().st_mtime_ns) for path in paths)
        if getattr(self, '_asset_stage_of', None) != stamp:
            self._asset_stage_kept, self._asset_stage_of = portrait.Stage(*paths, area), stamp
        return self._asset_stage_kept

    def _open_level_file(self, area, image, routine, kind, number, part):
        stage = self._asset_stage(area)
        if kind == 'Animation':
            found = routine_run.animation(stage, image, routine, number)
            return bool(found) and self.show_animation(stage.chunk, found[0], found[2])
        if number not in stage.world.files:
            return False
        address = stage.dat_address(stage.world.files[number][0])
        prefer = next((tuple(l) for l in self.address_locations.get(address, ()) if tuple(l)[0] == stage.chunk), None)
        if address is None or not self.reveal_address(address, prefer):
            return False
        if part >= 0:
            QTimer.singleShot(0, lambda: self.smst_panel.select_part(part))
        return True
