"""Models shown in the Characters tab."""
from pathlib import Path
import unittest

import numpy as np

from game.builds import game_build
from game.characters import dialogues, portrait, showcase, sounds, stats

ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


class PlaceTests(unittest.TestCase):
    def test_every_enemy_and_boss_has_a_place(self):
        for name in (*stats.ENEMIES, *stats.ANIMALS, *stats.BOSSES):
            self.assertTrue(portrait.places(name), name)

    def test_room_files_belong_to_listed_characters(self):
        names = set(portrait.OTHERS).union(*dialogues.ACTORS.values())
        listed = {(area, routine) for name in names for area, routine, _slot in portrait.places(name)}
        self.assertLessEqual(set(portrait.ROOM_FILES), listed)


@unittest.skipUnless((ROOT/'BIN/A08.BIN').is_file(), 'Local US disc required')
class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        game_build.use(str(ROOT/'MAIN.EXE'))
        cls.stages = portrait.Stages(lambda area: (
            ROOT/'MAIN.EXE', ROOT/f'BIN/{game_build.area_image(area)}.BIN',
            ROOT/'CD/TOMBA2.DAT', ROOT/'CD/TOMBA2.IDX'))

    def check(self, name, parts, member=0):
        stage, actor = self.stages.find(name, member=member)
        clips = stage.clips(actor)
        self.assertTrue(clips)
        frames, _loop = stage.frames(actor, clips[0][0])
        model, poses, _pivots, hidden, _fades = stage.model(actor, frames)
        self.assertEqual(len(model['groups']), parts)
        self.assertEqual(len(poses), len(frames))
        self.assertEqual(len(hidden), len(frames))

    def test_enemy(self):
        self.check('Toradako', 8)

    def test_model_from_a_room_file(self):
        self.check('100-Year-Old Man', 15)
        self.check('Rare lifeform collector', 15)
        self.check('Sculptor', 15)

    def test_each_room_has_its_own_file(self):
        used = [(area, file) for (area, _routine), file in portrait.ROOM_FILES.items()]
        self.assertEqual(len(used), len(set(used)))

    def test_mermaids_and_hidden_villager(self):
        self.check('Mermaid · Shy', 11)
        self.check('Hidden villager', 15)

    def test_ghost_stickers_are_pictures_of_their_levels(self):
        for member, (_name, area, _routine, _slot) in enumerate(portrait.STICKERS):
            with self.subTest(member=member):
                model, chunk = portrait.sticker(self.stages.files(area), area, member)
                self.assertEqual(chunk, area + 4)
                self.assertIn(len(model['faces']), (2, 4))  # triangles of one or two quads
                points = np.array(model['vertices'], dtype=float)
                self.assertLess(np.ptp(points[:, 2]), np.ptp(points[:, 1]))  # flat towards the camera

    def test_line_of_a_still_character_is_heard_once(self):
        from gui.main_window.character_preview import Reader, Speech

        class Areas(dict):
            __missing__ = lambda _, area: self.stages.files(area)

        said = Speech((10, 0, 3, 0), dialogues.Acting(6), np.ones(16000, dtype=np.int16), 16000)
        files = Areas({area: self.stages.files(area) for area in (4, 6, 7)})
        result = Reader().read(files, dialogues.STICKER, None, 0, said)
        self.assertEqual(result['loop'], 30)
        self.assertGreater(len(result['poses']), 45)  # what repeats is longer than a moment
        for part in ('poses', 'hidden', 'fades'):
            self.assertEqual(len(result[part]), len(result['poses']))
        self.assertFalse(result['pcm'][result['loop'] * 1470 * 4:])

    def test_bath_that_heals_tomba_shows_no_signpost(self):
        from game.simulation import handler_models

        code = handler_models.CodeModels(str(ROOT/'MAIN.EXE'), str(ROOT/'BIN/A05.BIN'))
        self.assertTrue(code.draws_nothing(0x8012C1F8))
        self.assertFalse(code.draws_nothing(0x8012D67C))

    def test_groups(self):
        for name, group in portrait.GROUPS.items():
            for number in range(len(group)):
                stage, actor = self.stages.find(name, member=number)
                model = stage.model(actor, stage.frames(actor)[0])[0]
                self.assertTrue(model['faces'], (name, number))

    def test_kujara_of_the_level_comes_first_and_stands_upright(self):
        stage, actor = self.stages.find('Kujara · Summit')
        self.assertEqual((stage.area, actor.handler), (4, portrait.RANCH_KUJARA))
        body = stage.model(actor, stage.frames(actor, 0)[0])[1][0][0][0]
        self.assertGreater(abs(body[1, 1]), .8)
        numbers = [number for number, _ticks in stage.clips(actor)]
        for action in sounds.ACTIONS['Kujara · Summit']:
            if not action.start and action.clip is not None:
                self.assertIn(action.clip, numbers)

    def test_a_line_is_played_with_its_gesture(self):
        acting = dialogues.Acting(7, 0x801258E4, clip=25, before=23)
        stage, actor, found = self.stages.speaker('Clown', acting, False, {7})
        self.assertEqual(found.clip, 25)
        moved = lambda frames, a, b: max(np.abs(p.matrix - q.matrix).max() for p, q in zip(frames[a], frames[b]))
        frames, loop = stage.speak(actor, found, 150)
        self.assertGreater(len(frames), 150)
        self.assertGreaterEqual(loop, 150)
        self.assertGreater(max(moved(frames, 0, n) for n in range(10, 150, 10)), .1)
        still, _loop = stage.speak(actor, dialogues.Acting(7), 150)
        # After the line it stands as it does without a gesture.
        self.assertLess(max(np.abs(p.matrix - q.matrix).max() for p, q in zip(frames[-1], still[-1])), .01)
        other = self.stages.speaker('Clown', dialogues.Acting(2, 0x80100000, clip=9), False, {7})[2]
        self.assertIsNone(other.clip)  # the number belongs to another level

    def test_boss_fades_while_it_jumps_to_another_place(self):
        found = self.stages.find('Flame Pig')
        _take, frames = self.take('Flame Pig', 'Jumps to another place', found)
        _model, _poses, _pivots, hidden, fades = found[0].model(found[1], frames)
        levels = [next(iter(f.values()))[0] if f else None for f in fades]
        self.assertIsNone(levels[0])
        shown = [v for v in levels if v is not None]
        self.assertEqual((shown[0], min(shown)), (1., 0.))
        for tick, fade in enumerate(fades):
            self.assertFalse(fade.keys() & hidden[tick])

    def test_koma_pig_has_the_shadow_of_the_game_under_its_feet(self):
        for name in ('Koma Pig · Ranch', 'Koma Pig · Town'):
            take, frames = self.take(name, 'Walks')
            corners = [np.array(shadow[0]) for shadow in take.shadows if shadow]
            self.assertGreater(len(corners), len(frames) // 2, name)
            lowest = max(part.position[1] for part in frames[0])
            self.assertGreater(corners[0][:, 1].mean(), lowest, name)
        self.assertFalse(any(self.take('Ghost', 'Hovers')[0].shadows))

    def take(self, name, action, found=None):
        """(the recording, its frames) of an action, as the preview makes them."""
        stage, actor = found or self.stages.find(name, member=portrait.ACTING.get(name, 0))
        action = next(a for a in sounds.ACTIONS[name] if a.name == action)
        take = showcase.Take(action, name in stats.BOSSES)
        return take, stage.act(actor, action.start, portrait.PREPARE.get(name, ((), 0)), take,
                               portrait.battle(name, stage.area))

    def test_every_action_can_be_shown(self):
        for name, actions in sounds.ACTIONS.items():
            stage, actor = self.stages.find(name, member=portrait.ACTING.get(name, 0))
            numbers = [number for number, _ticks in stage.clips(actor)]
            before = bytes(stage.world.mem.ram)
            for action in actions:
                with self.subTest(name=name, action=action.name):
                    if action.start:
                        self.assertGreater(len(self.take(name, action.name, (stage, actor))[1]), 6)
                    elif action.clip is not None:
                        self.assertIn(action.clip, numbers)
            self.assertEqual(before, bytes(stage.world.mem.ram))

    def test_armadillo_rolls_at_tomba(self):
        stage, actor = self.stages.find('Armadillo')
        rolls = next(a for a in sounds.ACTIONS['Armadillo'] if a.name == 'Rolls')
        frames = stage.act(actor, rolls.start)
        way = frames[-1][0].position - frames[0][0].position
        self.assertGreater((way[0] ** 2 + way[2] ** 2) ** 0.5, 600)

    def test_held_character_is_steady(self):
        for name in ('Armadillo', 'Crab', 'Kokka Bird · Red / Blue', 'Koma Pig · Town'):
            take, frames = self.take(name, sounds.GRABBED)
            self.assertEqual(len(take.hold.parts), 17, name)
            for before, after in zip(frames, frames[1:]):
                self.assertLess(abs(after[0].matrix - before[0].matrix).max(), .3, name)
                self.assertTrue(any(p.address in take.hold.parts for p in after), name)

    def test_donglin_pig_makes_tomba_invisible(self):
        take, frames = self.take('Koma Pig · Forest', sounds.VANISHES)
        tomba = [any(p.address in take.hold.parts for p in parts) for parts in frames]
        pig = [any(p.address == frames[0][0].address for p in parts) for parts in frames]
        self.assertTrue(take.hold.gone)
        self.assertTrue(tomba[0] and pig[0])
        self.assertFalse(tomba[-1] or pig[-1])
        self.assertGreater(tomba.index(False), pig.index(False))
        self.assertIn(0x94, [number for _tick, number, *_ in take.events])

    def test_ghost_guard_gives_up_at_the_third_ghost(self):
        hit, _frames = self.take('Ghost Guard', 'Hit by a ghost 1')
        last, frames = self.take('Ghost Guard', 'Defeated')
        self.assertGreater(len(frames), len(hit.shadows))
        self.assertIn(0x73, [number for _tick, number, *_ in last.events])

    def test_last_evil_pig_has_every_weapon(self):
        found = self.stages.find('Last Evil Pig')
        shown = set()
        for action in sounds.ACTIONS['Last Evil Pig']:
            if action.weapon is None:
                continue
            take = showcase.Take(action, True)
            frames = found[0].act(found[1], action.start, ((), 0), take, portrait.battle('Last Evil Pig', found[0].area))
            sources = {p.source for parts in frames for p in parts}
            self.assertTrue(take.polys or len(sources) > 19, action.weapon)
            shown.add(frozenset(sources))
            self.assertEqual(take.world.mem.read(sounds.STORED_WEAPON, 1), 0)  # restored
        self.assertEqual(len(shown), 8)  # the Ice and the Glacier Boomerang share a model

    def test_shots_end_with_the_effect_of_their_own_code(self):
        for name, action, ends in (('Koma Pig · Ranch', 'Attack 1', True), ('Toradako', 'Shoots', True),
                                   ('Flying Spiker', 'Shoots', False)):  # this one only disappears
            take, _frames = self.take(name, action)
            self.assertTrue(take.impacts, name)
            tick = take.impacts[0][0]
            self.assertEqual(any(at > tick and mesh for at, mesh in take.polys.items()), ends, name)

    def test_flame_pig_fireball_is_shown_until_it_lands(self):
        take, _frames = self.take('Flame Pig', 'Attacks from the middle')
        self.assertTrue(all(len(take.polys[tick]['vertices']) > 200 for tick in range(40, 66)))
        self.assertTrue(any(take.polys.get(tick) for tick in range(72, 100)))  # it bursts on the ground

    def test_flying_spiker_leaves_something_behind(self):
        found = self.stages.find('Flying Spiker')
        self.assertTrue(found[0].clips(found[1]))  # reading its animations must not move the place
        take, frames = self.take('Flying Spiker', sounds.GONE, found)
        self.assertEqual([p.source for p in frames[-1]], [(12, 104)])
        self.assertLess(abs(frames[-1][0].position - take.origin).max(), 200)

    def test_jump_out_of_the_water_is_whole(self):
        _take, frames = self.take('Koma Pig · Water Temple', 'Jumps out of the water')
        self.assertGreater(len(frames), 60)

    def test_boss_has_a_shadow_and_its_attack_sounds(self):
        for name in stats.BOSSES:
            take, frames = self.take(name, 'Jumps to another place')
            self.assertEqual([number for _tick, number, *_ in take.events], [0x80, 0x81], name)
            self.assertEqual(len(take.shadows), len(frames), name)
            darkness = [shadow[2][0][0] for shadow in take.shadows if shadow]
            self.assertLess(min(darkness), max(darkness), name)
            self.assertEqual(take.shadows[0][3:], (0x7C16, True, 0x55), name)  # the game's own square
        take, _frames = self.take('Crab', 'Attack 1')
        self.assertFalse(any(take.shadows))

    def test_animation_file_of_an_action(self):
        take, _frames = self.take('Armadillo', sounds.GRABBED)
        self.assertEqual(take.playing[0], 0x1F2C54)
        self.assertTrue(take.playing[2])

    def test_character_without_a_model(self):
        with self.assertRaises(portrait.NoModel):
            self.stages.find('Nobody')


if __name__ == '__main__':
    unittest.main()
