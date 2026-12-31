import unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from game.levels import area_settings
from game.visuals import weather_effects, depth_cue
from gui.level.drawing.native_snow import IcePigSnow

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


class IceSnowTests(unittest.TestCase):
    def test_native_sequence_count_and_vertical_motion(self):
        snow = IcePigSnow()
        points = snow.flakes((0, 0, 0), (0, 0, 1))
        self.assertEqual(points.shape, (513, 3))
        self.assertEqual(snow.points[0, 0], 0x0FED)
        snow.tick()
        after = snow.flakes((0, 0, 0), (0, 0, 1))
        np.testing.assert_array_equal(points[:, (0, 2)], after[:, (0, 2)])
        np.testing.assert_array_equal((after[:, 1] - points[:, 1]) & 0x7FF, np.full(513, 8))


@unittest.skipUnless((ROOT / 'BIN/A04.BIN').exists(), 'Local retail required')
class NativeWeatherTests(unittest.TestCase):
    def test_ice_pig_enabled_count_speed_and_roundtrip(self):
        source = (ROOT / 'BIN/A0B.BIN').read_bytes()
        self.assertEqual(weather_effects.settings(source, 11), dict(snow=True, fog=False, count=513, speed=8))
        edited = weather_effects.edit(source, 11, snow=False, count=129, speed=3)
        self.assertEqual(
            weather_effects.settings(edited, 11), dict(snow=False, fog=False, count=129, speed=3)
        )
        self.assertEqual(weather_effects.edit(edited, 11, snow=True, count=513, speed=8), source)
        self.assertFalse(area_settings.weather_enabled(edited, 15))

    def test_snow_and_fog_are_independent_and_reversible(self):
        source = (ROOT / 'BIN/A04.BIN').read_bytes()
        for snow in (False, True):
            for fog in (False, True):
                changed = weather_effects.edit(source, 4, snow=snow, fog=fog)
                self.assertEqual(weather_effects.settings(changed, 4), dict(snow=snow, fog=fog, clouds=True))
                self.assertEqual(weather_effects.edit(changed, 4, snow=True, fog=True), source)
                allowed = set()
                for at in [
                    area_settings.WEATHER[8][2],
                    weather_effects.SNOW_CALL,
                    depth_cue.MOVES[4][0],
                    *(at for at, _ in depth_cue.sites(4)),
                ]:
                    allowed.update(range(at - weather_effects.BASE, at - weather_effects.BASE + 4))
                self.assertTrue(all(i in allowed for i, (a, b) in enumerate(zip(source, changed)) if a != b))

    def test_unknown_controller_and_values_are_rejected(self):
        source = (ROOT / 'BIN/A0B.BIN').read_bytes()
        damaged = bytearray(source)
        damaged[area_settings.WEATHER[15][2] - 0x80108F9C] = 0xFF
        with self.assertRaises(ValueError):
            weather_effects.edit(damaged, 11, snow=True)
        with self.assertRaises(ValueError):
            weather_effects.edit(source, 11, snow=True, count=2000)

    def test_clouds_are_separate_native_textured_geometry_and_uv_animation(self):
        from gui.level.drawing.native_clouds import capture

        scene = SimpleNamespace(
            exe_path=str(ROOT / 'MAIN.EXE'),
            overlay_path=str(ROOT / 'BIN/A04.BIN'),
            dat_path=str(ROOT / 'CD/TOMBA2.DAT'),
            chunk_index=8,
            native_chunk=8,
        )
        frames = capture(scene)
        self.assertEqual(len(frames), 16)
        self.assertGreater(len(frames[0]), 0)
        self.assertTrue(any(p[4] for p in frames[0]))
        self.assertNotEqual(frames[0], frames[4])
        self.assertTrue(all(len(p[0]) in (3, 4) and len(p[0]) == len(p[1]) for p in frames[0]))

    def test_haze_does_not_depend_on_precipitation_or_clouds(self):
        source = (ROOT / 'BIN/A04.BIN').read_bytes()
        changed = weather_effects.edit(source, 4, snow=False, fog=True, clouds=False)
        self.assertEqual(weather_effects.settings(changed, 4), dict(snow=False, fog=True, clouds=False))
        self.assertFalse(area_settings.weather_enabled(changed, 8))
        self.assertEqual(weather_effects.edit(changed, 4, snow=True, fog=True, clouds=True), source)

    def test_native_distance_haze_controls_roundtrip_and_reject_bad_drawer(self):
        for area, stopped in (
            (1, False),
            (3, False),
            (4, False),
            (5, False),
            (20, False),
            (1, True),
            (5, True),
            (6, True),
            (7, True),
            (8, True),
        ):
            with self.subTest(area=area, stopped=stopped):
                name = 'A0K' if area == 20 else f'A{area:02X}'
                source = (ROOT / f'BIN/{name}.BIN').read_bytes()
                disabled = depth_cue.edit(source, area, False, stopped)
                self.assertFalse(depth_cue.enabled(disabled, area, stopped))
                self.assertEqual(depth_cue.edit(disabled, area, True, stopped), source)
                allowed = {
                    at - depth_cue.BASE + n for at, _ in depth_cue.sites(area, stopped) for n in range(4)
                }
                if not stopped and area in depth_cue.MOVES:
                    address, _, table, *_ = depth_cue.MOVES[area]
                    offset = address - depth_cue.BASE
                    allowed.update(range(offset, offset + 4))
                    self.assertEqual(disabled[offset : offset + 4], bytes(4))
                    for at in (offset, table - depth_cue.BASE):
                        damaged = bytearray(source)
                        damaged[at] ^= 1
                        with self.assertRaises(ValueError):
                            depth_cue.edit(damaged, area, False)
                self.assertTrue(all(i in allowed for i, (a, b) in enumerate(zip(source, disabled)) if a != b))
                broken = bytearray(source)
                broken[depth_cue.sites(area, stopped)[0][0] - depth_cue.BASE] = 0xFF
                with self.assertRaises(ValueError):
                    depth_cue.edit(broken, area, False, stopped)

    def test_profile_follows_disc_code_variant_and_stopped_state(self):
        source = (ROOT / 'BIN/A04.BIN').read_bytes()
        scene = SimpleNamespace(
            build_name='us-retail',
            area_index=4,
            chunk_index=8,
            native_chunk=8,
            progress='fresh',
            overlay_data=source,
        )
        self.assertEqual(depth_cue.profile(scene).start, 512.0)
        scene.overlay_data = depth_cue.edit(source, 4, False)
        self.assertIsNone(depth_cue.profile(scene))
        scene.overlay_data = source
        scene.chunk_index = scene.native_chunk = 30
        self.assertIsNone(depth_cue.profile(scene))
        scene.area_index = 6
        scene.chunk_index = scene.native_chunk = 10
        scene.overlay_data = (ROOT / 'BIN/A06.BIN').read_bytes()
        self.assertIsNone(depth_cue.profile(scene))
        scene.progress = 'stopped'
        self.assertEqual(depth_cue.profile(scene).color, (0.0, 0.0, 0.0))
        scene.overlay_data = depth_cue.edit(scene.overlay_data, 6, False, True)
        self.assertIsNone(depth_cue.profile(scene))


class WeatherViewTests(unittest.TestCase):
    def test_textured_perspective_views_show_the_weather(self):
        from types import SimpleNamespace
        from gui.level.view_layout import ViewLayout

        for mode in range(10):
            layout = SimpleNamespace(looks={}, mode=mode, rect=lambda key: key)
            self.assertEqual(ViewLayout.weather.fget(layout) is not None, mode in (0, 4, 5, 6), mode)
        layout = SimpleNamespace(looks={5: 2}, mode=5, rect=lambda key: key)
        self.assertIsNone(ViewLayout.weather.fget(layout))

    def test_shapes_of_flakes_and_drops(self):
        import numpy as np
        from gui.level.drawing.native_snow import drop_shapes, flake_shapes

        corners, _ = flake_shapes(np.array([(10.0, 20.0)]), np.array([2.0]))
        self.assertEqual(corners[0].tolist(), [[10, 20], [12, 20], [10, 22], [12, 22]])
        corners, colours = drop_shapes(np.array([(5.0, 0.0)]), np.array([(5.0, 8.0)]), 2)
        self.assertEqual(np.ptp(corners[0], axis=0).tolist(), [2, 8])
        self.assertGreater(colours[0, 0, 0], colours[0, 3, 0])
        self.assertTrue(np.isfinite(drop_shapes(np.zeros((1, 2)), np.zeros((1, 2)), 1)[0]).all())


if __name__ == '__main__':
    unittest.main()
