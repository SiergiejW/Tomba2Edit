"""Native placement files survive project packaging and MAIN text exports."""

import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import zipfile

from formats.archive import project_file
from formats.executable import mainbin_editor
from formats.sprites import pickup_art
from game.builds import game_build
from game.objects import pickup_edit


class PlacementProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "working"
        self.project.mkdir()
        self.game = self.project / "Tomba 2 Game Files"
        self.game.mkdir()
        for name in ("TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG"):
            (self.game / name).write_bytes(("edited " + name).encode())
        self.manifest = {
            "format": project_file.FORMAT,
            "version": 3,
            "cd_folder": self.game.name,
            "main_exe": "MAIN.EXE",
        }
        (self.project / "MAIN.EXE").write_bytes(b"modified native pickup pointer array")

    def save_manifest(self):
        (self.project / project_file.MANIFEST).write_text(json.dumps(self.manifest))

    def test_all_custom_reward_overlays_and_main_survive_t2p_roundtrip(self):
        folder = self.project / "BIN"
        folder.mkdir()
        expected = {}
        table = b"same native and custom reward definitions"
        for letter in "0123456789ABCDEFGHIJKL":
            relative = f"BIN/A0{letter}.BIN"
            # Include the reserved high address, not merely a tiny stand-in
            # at the beginning of the file that an old packaging rule kept.
            payload = (
                f"original A0{letter} code".encode().ljust(pickup_edit.CUSTOM_OFFSET, b"\0")
                + table
                + b"new pickup table and terminator"
            )
            (self.project / relative).write_bytes(payload)
            expected[relative] = payload
        self.manifest["overlays"] = list(expected)
        self.manifest["sop_bin"] = "BIN/SOP.BIN"
        (folder / "SOP.BIN").write_bytes(b"edited SOP")
        # Images and unrelated BINs beside a folder project must not be
        # swept into a portable project.
        (self.project / "disc.car").write_bytes(b"not a project member")
        (folder / "unrelated.bin").write_bytes(b"not a project member")
        self.save_manifest()
        archive = self.root / "edited.t2p"
        project_file.pack(str(self.project), str(archive))
        with zipfile.ZipFile(archive) as packed:
            self.assertEqual(packed.namelist().count("BIN/SOP.BIN"), 1)
            self.assertNotIn("disc.car", packed.namelist())
            self.assertNotIn("BIN/unrelated.bin", packed.namelist())
        restored = self.root / "restored"
        manifest = project_file.unpack(str(archive), str(restored))
        self.assertEqual(manifest["overlays"], list(expected))
        for relative, payload in expected.items():
            self.assertEqual((restored / relative).read_bytes(), payload)
        self.assertEqual((restored / "MAIN.EXE").read_bytes(), (self.project / "MAIN.EXE").read_bytes())
        self.assertEqual(project_file.game_folder(str(restored), manifest), str(restored / self.game.name))
        from gui.level.level_panel import LevelEditorPanel

        panel = SimpleNamespace(
            _placement_files={},
            dat_path=str(restored / self.game.name / "TOMBA2.DAT"),
            exe_path=str(restored / "MAIN.EXE"),
        )
        replacements = LevelEditorPanel.disc_replacements(panel)
        for relative, payload in expected.items():
            self.assertEqual(replacements[Path(relative).name], payload)
        self.assertEqual(replacements["MAIN.EXE"], (restored / "MAIN.EXE").read_bytes())

    def test_legacy_project_without_overlays_still_roundtrips(self):
        self.save_manifest()
        archive = self.root / "legacy.t2p"
        project_file.pack(str(self.project), str(archive))
        restored = self.root / "restored"
        result = project_file.unpack(str(archive), str(restored))
        self.assertNotIn("overlays", result)
        self.assertEqual((restored / "MAIN.EXE").read_bytes(), (self.project / "MAIN.EXE").read_bytes())

    def test_overlay_members_cannot_read_outside_project(self):
        for invalid in ("../outside.BIN", "BIN/../../outside.BIN", "C:/outside.BIN"):
            self.manifest["overlays"] = [invalid]
            with self.assertRaises(project_file.ProjectFileError):
                project_file.members(str(self.project), self.manifest)


class ExtendedMainTextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "MAIN.EXE"
        self.build = dict(mainbin_editor.BUILDS["en"])
        native = bytearray(self.build["file_size"])
        native[:8] = b"PS-X EXE"
        struct.pack_into("<II", native, 0x18, mainbin_editor.RAM_BASE, len(native) - 0x800)
        self.build["prefix_sha256"] = mainbin_editor._prefix_digest(native)
        native_at = 0x800 + 0x800A29CC - mainbin_editor.RAM_BASE
        template = pickup_art.REWARD.pack(190, 0x7D20, 12, 16, 92)
        for reward in range(pickup_edit.NATIVE_REWARDS):
            native[native_at + reward * 8 : native_at + (reward + 1) * 8] = template
        # The first (crashing) layout, still recognised so such a project
        # opens and pickup_edit.repair_legacy_layout can fix it.
        self.native = bytes(native)
        target = game_build.US_OVERLAY_BASE + pickup_edit.LEGACY_OFFSET
        self.table_at = 0x800 + target - mainbin_editor.RAM_BASE
        self.tag_at = self.table_at + pickup_edit.CUSTOM_COUNT * 8
        end = self.tag_at + len(pickup_edit.LEGACY_TAG)
        size = 0x800 + ((end - 0x800 + 0x7FF) & ~0x7FF)
        self.exe = native + bytearray(size - len(native))
        self.exe[self.table_at : self.table_at + pickup_edit.NATIVE_REWARDS * 8] = native[
            native_at : native_at + pickup_edit.NATIVE_REWARDS * 8
        ]
        for reward in range(pickup_edit.NATIVE_REWARDS, pickup_edit.CUSTOM_COUNT):
            self.exe[self.table_at + reward * 8 : self.table_at + (reward + 1) * 8] = pickup_art.REWARD.pack(
                0, 0, 0, 0, -1
            )
        struct.pack_into("<h", self.exe, self.table_at + 51 * 8 + 6, 29)
        self.exe[self.table_at + 51 * 8 : self.table_at + 51 * 8 + 6] = template[:6]
        self.exe[self.tag_at : end] = pickup_edit.LEGACY_TAG
        for hi_at, hi, lo_at, lo in pickup_edit.REWARD_REFS:
            struct.pack_into(
                "<I",
                self.exe,
                0x800 + hi_at - mainbin_editor.RAM_BASE,
                (hi & 0xFFFF0000) | ((target + 0x8000) >> 16 & 0xFFFF),
            )
            struct.pack_into(
                "<I", self.exe, 0x800 + lo_at - mainbin_editor.RAM_BASE, (lo & 0xFFFF0000) | (target & 0xFFFF)
            )
        struct.pack_into("<I", self.exe, 0x1C, len(self.exe) - 0x800)
        self.patch_build = patch.dict(mainbin_editor.BUILDS, en=self.build)
        self.patch_build.start()
        self.addCleanup(self.patch_build.stop)

    def write(self):
        self.path.write_bytes(self.exe)

    def test_verified_extended_main_can_repack_text_without_dropping_reward_data(self):
        self.write()
        self.assertIs(mainbin_editor.detect_build(self.path), self.build)
        output = self.root / "text-edited.EXE"
        mainbin_editor.repack_pool(self.path, [], {}, output)
        self.assertEqual(output.read_bytes(), bytes(self.exe))

    def test_current_layout_main_keeps_native_size_and_is_accepted(self):
        exe = bytearray(self.native)
        for hi_at, hi, lo_at, lo in pickup_edit.REWARD_REFS:
            new_hi, new_lo = pickup_edit._custom_ref_words(hi, lo)
            struct.pack_into("<I", exe, 0x800 + hi_at - mainbin_editor.RAM_BASE, new_hi)
            struct.pack_into("<I", exe, 0x800 + lo_at - mainbin_editor.RAM_BASE, new_lo)
        self.path.write_bytes(exe)
        self.assertEqual(len(exe), self.build["file_size"])
        self.assertIs(mainbin_editor.detect_build(self.path), self.build)

    def test_unrecognized_resize_is_still_refused(self):
        self.exe.extend(bytes(0x800))
        struct.pack_into("<I", self.exe, 0x1C, len(self.exe) - 0x800)
        self.write()
        with self.assertRaises(mainbin_editor.UnsupportedExeError):
            mainbin_editor.detect_build(self.path)

    def test_mismatched_reward_pointer_or_table_is_refused(self):
        pristine = bytes(self.exe)
        for at in (
            0x800 + pickup_edit.REWARD_REFS[0][0] - mainbin_editor.RAM_BASE,
            self.tag_at,
            self.table_at,
        ):
            self.exe = bytearray(pristine)
            self.exe[at] ^= 1
            self.write()
            with self.assertRaises(mainbin_editor.UnsupportedExeError):
                mainbin_editor.detect_build(self.path)


if __name__ == "__main__":
    unittest.main()
