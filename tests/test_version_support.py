"""Localized text, voice sentinels, and legacy-project native assets."""

import json
from pathlib import Path
import struct
import tempfile
import unittest

from formats.audio.voices import voice_link
from formats.text import translation
from formats.executable import mainbin_editor as main
from game.builds import game_build

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'work/version_support'


class LocalizedVoiceTests(unittest.TestCase):
    def test_speaker_does_not_turn_disabled_voice_into_clip_255(self):
        for extra in (None, 0xFF, 0x2FF, 0x4FF, 0xFFFF):
            entry = {'extra': extra, 'text': 'Silent{$END}Silent{$END}'}
            self.assertFalse(voice_link.has_voice(entry))
            self.assertEqual(voice_link.clips_needed({'entries': [entry]}), 0)
            link = voice_link.VoiceLink()
            self.assertEqual(link.clip_for(entry, 0)[:2], (None, 0))
            self.assertEqual(link.sectors_for(entry, 0)[0], [])
        self.assertTrue(voice_link.has_voice({'extra': 0x400}))

    @unittest.skipUnless((CORPUS / 'eu-retail/BIN/A04.BIN').exists(), 'local PAL corpus required')
    def test_short_tables_do_not_shift_pal_overlay_load_address(self):
        from formats.audio.voices import voice

        for name in ('eu-retail', 'fr-retail', 'it-retail', 'jp-retail'):
            with self.subTest(build=name):
                folder = CORPUS / name
                build = game_build.identify(folder / 'MAIN.EXE')
                for overlay in ('A04', 'A09', 'A0F'):
                    path = folder / 'BIN' / (overlay + '.BIN')
                    self.assertEqual(voice.find_overlay_base(path), build.overlay_base)
                    self.assertIn(0, voice.read_dispatch(path))


class LocalizedPoolTests(unittest.TestCase):
    def tearDown(self):
        translation.use_build('us-retail')
        game_build.use(None)

    @unittest.skipUnless((CORPUS / 'eu-retail/MAIN.EXE').exists(), 'local release corpus required')
    def test_every_local_release_can_edit_reopen_and_save_text_again(self):
        from scripts.audit_version_support import text_roundtrip
        from formats.executable import sop_editor

        for folder in sorted(CORPUS.iterdir()):
            if not (folder / 'MAIN.EXE').is_file():
                continue
            with self.subTest(build=folder.name), tempfile.TemporaryDirectory() as work:
                build = game_build.use(folder / 'MAIN.EXE')
                translation.use_build('jp-retail' if build.japanese else 'us-retail')
                text_roundtrip(main, folder / 'MAIN.EXE', Path(work))
                text_roundtrip(sop_editor, folder / 'BIN/SOP.BIN', Path(work))

    @unittest.skipUnless((CORPUS / 'eu-retail/MAIN.EXE').exists(), 'local PAL corpus required')
    def test_shared_empty_item_names_remain_empty_after_pool_moves(self):
        for name in ('eu-retail', 'fr-retail'):
            path = CORPUS / name / 'MAIN.EXE'
            entries = main._mainbin_entries(path)
            refs = main.build_reference_index(path, entries)
            self.assertEqual(len(refs[None]), 7)
            with tempfile.TemporaryDirectory() as work:
                out = Path(work) / 'MAIN.EXE'
                main.repack_pool(path, entries, {entries[0]['offset']: 'Changed'}, out)
                data = out.read_bytes()
                build = main.detect_build(out)
                for slot in refs[None]:
                    address = struct.unpack_from('<I', data, slot)[0]
                    offset = address - build.get('ram_base', main.RAM_BASE) + 0x800
                    self.assertEqual(data[offset], 0)

    @unittest.skipUnless((CORPUS / 'eu-retail/MAIN.EXE').exists(), 'local release corpus required')
    def test_reserved_header_changes_preserve_layout_after_reopening(self):
        for folder in sorted(CORPUS.iterdir()):
            if not (folder / 'MAIN.EXE').is_file():
                continue
            data = bytearray((folder / 'MAIN.EXE').read_bytes())
            expected = game_build.identify_bytes(data).name
            data[0x100:0x120] = b'fan translation header metadata!'
            self.assertEqual(game_build.identify_bytes(data).name, expected)
            with tempfile.TemporaryDirectory() as work:
                path = Path(work) / 'MAIN.EXE'
                path.write_bytes(data)
                self.assertEqual(game_build.use(path).name, expected)
                self.assertIsNotNone(main.detect_build(path))

    @unittest.skipUnless((CORPUS / 'ru-rgr/MAIN.EXE').exists(), 'local Russian corpus required')
    def test_editing_shared_prefix_keeps_other_rows_old_suffix(self):
        path = CORPUS / 'ru-rgr/MAIN.EXE'
        entries = main._mainbin_entries(path)
        source = path.read_bytes()
        refs = main._interior_references(source, entries, main.detect_build(path))
        slot, (offset, delta, expected) = next(iter(refs.items()))
        edits = {offset: 'Test'}
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / 'MAIN.EXE'
            report = main.repack_pool(path, entries, edits, target)
            budget = main.compute_pool_state(entries, main.detect_build(path), edits)
            self.assertEqual(report['used'], budget['used'])
            for _ in range(2):
                data = target.read_bytes()
                pointer = struct.unpack_from('<I', data, slot)[0] - main.RAM_BASE + 0x800
                self.assertEqual(data[pointer : data.index(0, pointer)], expected)
                main.repack_pool(target, main._mainbin_entries(target), {}, target)


class LegacyProjectTests(unittest.TestCase):
    @unittest.skipUnless((CORPUS / 'us-retail/image.json').exists(), 'local source disc required')
    def test_recovery_keeps_edited_overlays_and_checks_executable_layout(self):
        from disc.project_assets import recover_overlays

        folder = CORPUS / 'us-retail'
        image = json.loads((folder / 'image.json').read_text())
        with tempfile.TemporaryDirectory() as work:
            scratch = Path(work)
            edited = scratch / 'A00.BIN'
            edited.write_bytes(b'edited native file')
            recovered = recover_overlays(image, folder / 'MAIN.EXE', scratch)
            self.assertGreaterEqual(len(recovered), 28)
            self.assertEqual(edited.read_bytes(), b'edited native file')
            self.assertEqual(recover_overlays(image, CORPUS / 'eu-retail/MAIN.EXE', scratch), [])


class LocalizedSettingsTests(unittest.TestCase):
    @unittest.skipUnless((CORPUS / 'eu-retail/TOMBA2.SND').exists(), 'local release corpus required')
    def test_retail_music_tables_and_sound_definitions_use_their_own_addresses(self):
        from game.events import event_preview
        from game.levels import area_settings
        from formats.audio.sounds import sfx

        for name in (
            'us-retail',
            'eu-retail',
            'fr-retail',
            'it-retail',
            'de-retail',
            'es-retail',
            'jp-retail',
        ):
            with self.subTest(build=name):
                folder = CORPUS / name
                exe = (folder / 'MAIN.EXE').read_bytes()
                snd = (folder / 'TOMBA2.SND').read_bytes()
                overlay = (folder / 'BIN/A00.BIN').read_bytes()
                for purified in (False, True):
                    offset = area_settings.music_offset(exe, 4, purified)
                    changed = bytearray(exe)
                    changed[offset] = 9
                    self.assertEqual(area_settings.music_offset(changed, 4, purified), offset)
                self.assertEqual(len(sfx.default_rates(exe, snd, {0: overlay})), 77)
                valid = 0
                for number in range(sfx.RESIDENT_SOUNDS):
                    try:
                        event_preview.sound_definition(exe, overlay, snd, 0, number)
                        valid += 1
                    except ValueError:
                        pass
                self.assertEqual(valid, 70)


if __name__ == '__main__':
    unittest.main()
