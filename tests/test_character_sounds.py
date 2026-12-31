"""Actions and sounds listed for enemies, bosses and animals."""
from pathlib import Path
from types import SimpleNamespace
import unittest

from formats.audio.sounds import sfx_uses
from game.builds import game_build
from game.characters import sounds, stats
from gui.main_window.characters import Roster

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


class SoundTests(unittest.TestCase):
    def test_every_enemy_boss_and_animal_is_listed(self):
        self.assertEqual(set(sounds.ACTIONS), {*stats.ENEMIES, *stats.BOSSES, *stats.ANIMALS})

    def test_no_action_twice(self):
        for name, actions in sounds.ACTIONS.items():
            self.assertEqual(len(actions), len({action.label(str) for action in actions}), name)

    def test_movement(self):
        by_name = {(name, a.name): a.motion for name, actions in sounds.ACTIONS.items() for a in actions if a.motion}
        jump = by_name['Kujara · Summit', 'Jumps'].path()
        self.assertEqual((jump[0], jump[-1][1] >= 0), ((0, 0), True))
        self.assertGreater(max(up for _along, up in jump), 300)
        walk = by_name['Flying Paon', 'Walks'].path()
        self.assertEqual((len(walk), walk[-1]), (60, (59 * 12, 0)))

    def test_sounds_are_heard_from_the_area_whose_code_plays_them(self):
        for name in sounds.ACTIONS:
            page = SimpleNamespace(title=SimpleNamespace(text=lambda: name))
            self.assertEqual(Roster.area(page), stats.VOLUMES[name].area, name)

    @unittest.skipUnless((ROOT/'BIN/A08.BIN').is_file(), 'Local US disc required')
    def test_the_area_code_plays_them(self):
        game_build.use(str(ROOT/'MAIN.EXE'))
        build = game_build.current()
        for name, actions in sounds.ACTIONS.items():
            image = game_build.area_image(stats.VOLUMES[name].area)
            calls = sfx_uses.code_calls((ROOT/f'BIN/{image}.BIN').read_bytes(), build.overlay_base, build)
            for action in (a for a in actions if a.sound is not None):
                self.assertTrue({(action.sound, action.pitch), (action.sound, None)} & calls, (name, action))


if __name__ == '__main__':
    unittest.main()
