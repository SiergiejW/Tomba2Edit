"""Disc descriptors, Special Edition images and lossless raw-sector export."""

import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

from disc import cdsector, source_disc
from disc.iso_handler import ISOHandler
from disc.iso9660 import ISO9660Reader
from formats.archive import bin_writer


def directory_record(name, lba, size, directory=False):
    name = bytes((name,)) if isinstance(name, int) else name.encode("ascii")
    record = bytearray(33 + len(name) + (not len(name) % 2))
    record[0] = len(record)
    struct.pack_into("<I", record, 2, lba)
    struct.pack_into(">I", record, 6, lba)
    struct.pack_into("<I", record, 10, size)
    struct.pack_into(">I", record, 14, size)
    record[25] = 2 if directory else 0
    struct.pack_into("<H", record, 28, 1)
    struct.pack_into(">H", record, 30, 1)
    record[32] = len(name)
    record[33 : 33 + len(name)] = name
    return record


def image(path):
    """A small Mode 2 disc with data files and untouched Form 2 sectors."""
    sectors = [bytes(2048) for _ in range(40)]
    files = {
        "TOMBA2.DAT": b"original data",
        "TOMBA2.IDX": b"original index",
        "TOMBA2.IMG": b"original image",
        "MAIN.EXE": b"original program",
        "A00.BIN": b"original overlay",
    }
    records = directory_record(0, 20, 2048, True) + directory_record(1, 20, 2048, True)
    for lba, (name, payload) in enumerate(files.items(), 24):
        sectors[lba] = payload.ljust(2048, b"\0")
        records += directory_record(name + ";1", lba, len(payload))
    sectors[20] = bytes(records).ljust(2048, b"\0")
    pvd = bytearray(2048)
    pvd[:7] = b"\x01CD001\x01"
    pvd[40:72] = b"TOMBA2_TEST".ljust(32, b" ")
    struct.pack_into("<I", pvd, 80, len(sectors))
    struct.pack_into(">I", pvd, 84, len(sectors))
    pvd[156:190] = directory_record(0, 20, 2048, True)
    sectors[16] = bytes(pvd)
    raw = bytearray().join(cdsector.make(n, data) for n, data in enumerate(sectors))
    for lba in (35, 36):
        audio = bytearray(raw[lba * 2352 : (lba + 1) * 2352])
        audio[16:24] = bytes((1, 3, 0x64, 1)) * 2
        audio[24:2348] = bytes((lba,)) * 2324
        raw[lba * 2352 : (lba + 1) * 2352] = cdsector.rebuild_form2(audio)
    path.write_bytes(raw)
    return files


class DiscImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.track = self.folder / "data with spaces.bin"
        self.files = image(self.track)

    def test_open_cue_extracts_data_track_and_records_descriptor(self):
        cue = self.folder / "game.cue"
        cue.write_text(
            '\ufeffFILE "data with spaces.bin" BINARY\n'
            '  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
            'FILE "audio.bin" BINARY\n  TRACK 02 AUDIO\n'
            '    INDEX 01 00:00:00\n',
            encoding="utf-8",
        )
        handler = ISOHandler()
        self.addCleanup(handler.cleanup)
        extracted = handler.extract_iso(cue)
        for name in ("TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG", "MAIN.EXE"):
            self.assertEqual(Path(extracted[name]).read_bytes(), self.files[name])
        record = source_disc.record(cue)
        self.assertEqual(record["path"], str(self.track))
        self.assertEqual(record["cue"], str(cue))
        self.assertTrue(source_disc.matches(cue, source_disc.record(self.track)))

    def test_quick_test_matches_normal_export(self):
        slow, fast = self.folder / 'normal.bin', self.folder / 'test.bin'
        edits = {'A00.BIN': bytes(range(251)) * 600, 'MAIN.EXE': b'program'}
        bin_writer.patch_track(self.track, slow, edits)
        bin_writer.patch_track(self.track, fast, edits, quick_test=True)
        self.assertEqual(fast.read_bytes(), slow.read_bytes())
        # Replacing a large file in place must preserve its sector headers too.
        original = self.folder / 'large.bin'
        original.write_bytes(slow.read_bytes())
        edits['A00.BIN'] = b'changed' * 18000
        bin_writer.patch_track(original, slow, edits)
        bin_writer.patch_track(original, fast, edits, quick_test=True)
        self.assertEqual(fast.read_bytes(), slow.read_bytes())

    def test_missing_cue_data_file_and_stored_pregap_are_explained(self):
        cue = self.folder / "game.cue"
        cue.write_text('FILE "missing.bin" BINARY\n TRACK 01 MODE2/2352\n')
        with self.assertRaisesRegex(source_disc.SourceDiscError, "points at missing.bin"):
            source_disc.data_track(cue)
        cue.write_text('FILE "data with spaces.bin" BINARY\n TRACK 01 MODE2/2352\n' ' INDEX 01 00:02:00\n')
        with self.assertRaisesRegex(source_disc.SourceDiscError, "partway"):
            source_disc.data_track(cue)

    def test_car_patch_changes_only_file_and_directory_sectors(self):
        source = self.folder / "game.car"
        self.track.rename(source)
        target = self.folder / "edited.car"
        original = source.read_bytes()
        bin_writer.patch_track(source, target, {"A00.BIN": b"changed overlay"})
        patched = target.read_bytes()
        self.assertEqual(len(patched), len(original))
        for lba in range(40):
            if lba not in (20, 28):
                self.assertEqual(
                    patched[lba * 2352 : (lba + 1) * 2352], original[lba * 2352 : (lba + 1) * 2352]
                )
        reader = ISO9660Reader(patched)
        entry = reader.find_files(reader.root_lba, reader.root_size, {"A00.BIN"})["A00.BIN"]
        self.assertEqual(reader.read_file(*entry), b"changed overlay")
        self.assertEqual(bin_writer.copy_audio_track(source, target), "Saved as a Special Edition CAR image.")
        self.assertFalse(target.with_suffix(".cue").exists())
        self.assertEqual(source.read_bytes(), original)

    def test_growing_car_overlay_updates_extent_and_volume_length(self):
        target = self.folder / "edited.car"
        payload = b"new overlay data" * 300
        bin_writer.patch_track(self.track, target, {"A00.BIN": payload})
        raw = target.read_bytes()
        reader = ISO9660Reader(raw)
        entry = reader.find_files(reader.root_lba, reader.root_size, {"A00.BIN"})["A00.BIN"]
        self.assertEqual(entry[0], 40)
        self.assertEqual(reader.read_file(*entry), payload)
        self.assertEqual(struct.unpack_from("<I", reader.pvd, 80)[0], len(raw) // 2352)
        self.assertEqual(struct.unpack_from(">I", reader.pvd, 84)[0], len(raw) // 2352)

    def test_export_copies_arbitrarily_named_audio_and_preserves_cue_indices(self):
        audio = self.folder / "music soundtrack.bin"
        audio.write_bytes(b"CDDA bytes")
        cue = self.folder / "game.cue"
        cue.write_text(
            'REM kept metadata\nFILE "data with spaces.bin" BINARY\n'
            ' TRACK 01 MODE2/2352\n  INDEX 01 00:00:00\n'
            'FILE "music soundtrack.bin" BINARY\n TRACK 02 AUDIO\n'
            '  INDEX 00 00:00:00\n  INDEX 01 00:03:17\n'
        )
        target = self.folder / "edited.bin"
        target.write_bytes(self.track.read_bytes())
        bin_writer.copy_audio_track(cue, target)
        text = target.with_suffix(".cue").read_text()
        self.assertIn('FILE "edited.bin" BINARY', text)
        self.assertIn('FILE "edited (Track 2).bin" BINARY', text)
        self.assertIn('INDEX 01 00:03:17', text)
        self.assertIn('REM kept metadata', text)
        self.assertEqual((self.folder / "edited (Track 2).bin").read_bytes(), audio.read_bytes())

    def test_combined_bin_retains_multiple_tracks_in_one_file(self):
        cue = self.folder / "game.cue"
        cue.write_text(
            'FILE "data with spaces.bin" BINARY\n'
            ' TRACK 01 MODE2/2352\n  INDEX 01 00:00:00\n'
            ' TRACK 02 AUDIO\n  INDEX 01 12:34:56\n'
        )
        target = self.folder / "edited.bin"
        bin_writer.patch_track(cue, target, {})
        bin_writer.copy_audio_track(cue, target)
        text = target.with_suffix(".cue").read_text()
        self.assertEqual(text.count("FILE "), 1)
        self.assertIn("TRACK 02 AUDIO", text)
        self.assertIn("INDEX 01 12:34:56", text)
        self.assertEqual(len(source_disc.cue_tracks(target.with_suffix(".cue"))), 2)

    def test_music_in_the_same_file_gets_its_own_so_the_data_can_grow(self):
        data, music = self.track.read_bytes(), b"".join(bytes((n,)) * 2352 for n in range(1, 8))
        self.track.write_bytes(data + music)
        cue = self.folder / "game.cue"  # names it in capitals, as the Spanish and German rips do
        cue.write_text(
            'FILE "DATA WITH SPACES.BIN" BINARY\n'
            ' TRACK 01 MODE2/2352\n  INDEX 01 00:00:00\n'
            ' TRACK 02 AUDIO\n  INDEX 00 00:00:40\n  INDEX 01 00:00:43\n'
        )
        if not (self.folder / "DATA WITH SPACES.BIN").exists():
            self.skipTest("file names are case sensitive here")
        grown = bytes(range(256)) * 20
        for name, source in (("a", self.track), ("b", cue)):
            target = self.folder / f"{name}.bin"
            bin_writer.patch_track(source, target, {"A00.BIN": grown})
            bin_writer.copy_audio_track(source, target)
            self.assertEqual(target.stat().st_size, len(data) + 3 * 2352)
            reader = ISO9660Reader(target.read_bytes())
            entry = reader.find_files(reader.root_lba, reader.root_size, {"A00.BIN"})["A00.BIN"]
            self.assertEqual(reader.read_file(*entry), grown)
            self.assertEqual((self.folder / f"{name} (Track 2).bin").read_bytes(), music)
            text = target.with_suffix(".cue").read_text()
            self.assertIn(
                f'FILE "{name} (Track 2).bin" BINARY\n TRACK 02 AUDIO\n  INDEX 00 00:00:00\n  INDEX 01 00:00:03',
                text,
            )

    def test_names_in_another_case_on_a_mac(self):
        # normcase changes nothing there, but the disk still ignores case
        with mock.patch("os.path.normcase", os.fspath):
            self.test_music_in_the_same_file_gets_its_own_so_the_data_can_grow()
            with self.assertRaises(bin_writer.BinWriteError):  # it would replace the source cue
                bin_writer.copy_audio_track(self.folder / "game.cue", self.folder / "GAME.bin")

    def test_source_cannot_be_overwritten(self):
        with self.assertRaises(bin_writer.BinWriteError):
            bin_writer.patch_track(self.track, self.track, {"MAIN.EXE": b"oops"})
        self.assertEqual(source_disc.fingerprint(self.track)["sector_size"], 2352)


if __name__ == "__main__":
    unittest.main()
