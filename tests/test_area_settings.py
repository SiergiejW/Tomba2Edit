import unittest
from pathlib import Path

from game.levels import area_settings as settings
from game.objects import warps

RETAIL = Path(__file__).resolve().parents[1] / "tomba2"


@unittest.skipUnless((RETAIL / "BIN/A02.BIN").is_file(), "Local US retail required")
class AreaSettingsTests(unittest.TestCase):
    def setUp(self):
        self.exe = (RETAIL / "MAIN.EXE").read_bytes()

    def test_normal_and_purified_music(self):
        normal = settings.music_offset(self.exe, 2, False)
        purified = settings.music_offset(self.exe, 2, True)
        self.assertEqual((self.exe[normal], self.exe[purified]), (0x21, 0x29))
        damaged = bytearray(self.exe)
        damaged[0x657D4] ^= 1
        with self.assertRaises(ValueError):
            settings.music_offset(damaged, 2, False)

    def test_all_town_exit_paths_and_restore(self):
        original = (RETAIL / "BIN/A02.BIN").read_bytes()
        edited = settings.redirect_town_exit(original, self.exe, 8, 24)
        self.assertEqual(settings.town_exit(edited), (8, 24))
        for handler in (0x801122A4, 0x80112650, 0x801126DC):
            self.assertIn(("area", 8, 24, warps.area_name(8)), warps.destinations(self.exe, edited, handler))
        self.assertEqual(settings.redirect_town_exit(edited, self.exe, 1, 2), original)
        with self.assertRaises(ValueError):
            settings.redirect_town_exit(original, self.exe, 8, 25)

    def test_weather_changes_only_the_controller_call(self):
        for chunk, area in ((8, 4), (12, 8)):
            original = (RETAIL / f"BIN/A0{area}.BIN").read_bytes()
            edited = settings.set_weather(original, chunk, False)
            self.assertFalse(settings.weather_enabled(edited, chunk))
            self.assertEqual(settings.set_weather(edited, chunk, True), original)
            self.assertLessEqual(sum(a != b for a, b in zip(original, edited)), 4)

    def test_clone_environment_is_local_and_resettable(self):
        from game.levels import clone_environment, town_clone

        for area in town_clone.TEMPLATES:
            original = (RETAIL / f'BIN/A0{area}.BIN').read_bytes()
            main = town_clone._main(self.exe, area)
            clone = town_clone._overlay(original, 1, 0, area, area == 2)
            self.assertEqual(clone_environment.read(clone), (-1, 0))
            for track, weather in ((0, 1), (56, 2), (-1, 2), (1, 0), (-1, 0)):
                donor = None
                if weather:
                    donor = (RETAIL / 'BIN' / clone_environment.SOURCES[weather][0]).read_bytes()
                main, clone = clone_environment.edit(main, clone, track, weather, donor, 2, -15)
                self.assertEqual(clone_environment.controls(clone), (2, -15))
                if weather:
                    self.assertEqual(
                        clone_environment.edit(main, clone, track, weather, intensity=2, wind=-15),
                        (main, clone),
                    )
                    with self.assertRaises(ValueError):
                        clone_environment.edit(main, clone, track, weather, bytes(len(donor)))
                self.assertEqual(clone_environment.read(clone), (track, weather))
                self.assertEqual(main[0x95750:0x95780], self.exe[0x95750:0x95780])
                self.assertEqual(
                    clone[: len(original)],
                    town_clone._overlay(original, 1, 0, area, area == 2)[: len(original)],
                )
            with self.assertRaises(ValueError):
                clone_environment.edit(main, original, 1, 1)
            damaged = bytearray(main)
            damaged[clone_environment.FRAME_CALL - clone_environment.EXE_BASE + 4] ^= 1
            with self.assertRaises(ValueError):
                clone_environment.edit(damaged, clone, 1, 1)
