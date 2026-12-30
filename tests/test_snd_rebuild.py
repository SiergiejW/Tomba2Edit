import struct
import unittest
from pathlib import Path

from formats.audio.music import seq
from formats.audio.sounds import sfx, snd_edit

SND = Path(__file__).resolve().parents[1] / "tomba2" / "CD" / "TOMBA2.SND"


@unittest.skipUnless(SND.is_file(), "needs the retail sound bank")
class SoundBankRebuild(unittest.TestCase):
    def setUp(self):
        self.original = SND.read_bytes()
        self.editor = snd_edit.SndEdits()
        self.editor.set_source(self.original)

    def test_longer_resident_effect_moves_music_body_and_preserves_sequences(self):
        bank, index = 0, 25
        replacement = bytes(32) + self.editor.sound(bank, index)
        self.editor.stage_sound(bank, index, replacement)
        rebuilt = self.editor.rebuild()
        footer = snd_edit.table_offset(self.original)
        music_pointer = footer + 13 * 4
        old_body = struct.unpack_from("<I", self.original, music_pointer)[0]
        self.assertEqual(struct.unpack_from("<I", rebuilt, music_pointer)[0], old_body + 32)
        self.assertEqual(rebuilt[old_body + 32 : old_body + 96], self.original[old_body : old_body + 64])
        self.assertEqual(rebuilt[footer:music_pointer], self.original[footer:music_pointer])
        self.assertEqual(rebuilt[music_pointer + 4 :], self.original[music_pointer + 4 :])
        self.assertEqual(seq.resident(rebuilt), seq.resident(self.original))
        reopened = snd_edit.SndEdits()
        reopened.set_source(rebuilt, from_project=True)
        self.assertEqual(reopened.sound(bank, index), replacement)
        self.assertTrue(reopened.needs_export())
        self.assertEqual(reopened.count(), 0)

    def test_area_budget_stops_before_loader_footer(self):
        _, _, end = snd_edit.groups(self.original)[1]
        free = self.editor.compute_sounds(2)["free"]
        extra = (free // sfx.BLOCK) * sfx.BLOCK
        largest = self.editor.sound(2, 1) + bytes(extra)
        self.editor.stage_sound(2, 1, largest)
        with self.assertRaises(snd_edit.SndEditError):
            self.editor.stage_sound(2, 1, largest + bytes(sfx.BLOCK))
        rebuilt = self.editor.rebuild()
        self.assertEqual(rebuilt[end:], self.original[end:])
        self.assertEqual(self.editor.sound(2, 1), largest)
