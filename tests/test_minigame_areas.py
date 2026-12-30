"""The trolley's seeds and the Tiny Mouses' two collisions, as the level editor loads them."""

import unittest
from pathlib import Path

import numpy as np

from formats.sprites import pickup_art
from formats.text import jptext
from game.builds import game_build
from game.objects import pickup_edit
from game.playtest import test_state
from game.simulation import scene_cache, trolley_seeds
from gui.level import level_scene
from gui.level.scene.axes import view_point
from gui.level.scene.constants import FIELD_EDGE, FIELD_FLOOR

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / 'tomba2'
CHINESE = ROOT / 'work/version_support/zh/MAIN.EXE'


def load(chunk, overlay):
    exe = str(GAME / 'MAIN.EXE')
    game_build.use(exe)
    scene = level_scene.LevelScene()
    scene.load(
        str(GAME / 'CD/TOMBA2.DAT'),
        str(GAME / 'CD/TOMBA2.IDX'),
        chunk,
        str(GAME / 'BIN' / overlay),
        exe,
        'both',
        fast=True,
    )
    return scene


@unittest.skipUnless((GAME / 'MAIN.EXE').is_file(), 'Local US retail required')
class MinigameAreas(unittest.TestCase):
    def setUp(self):
        kept, scene_cache.enabled = scene_cache.enabled, False
        self.addCleanup(setattr, scene_cache, 'enabled', kept)
        self.addCleanup(game_build.use, str(GAME / 'MAIN.EXE'))

    def test_seeds_are_animated_sprites_when_editing(self):
        scene = load(7, 'A03.BIN')
        seeds = [i for i in scene.instances if 'Seed of Strength' in i.label]
        self.assertEqual(len(seeds), 5)
        for seed in seeds:
            self.assertGreater(len(scene.captured_billboards.get(seed.index, ())), 1, seed.label)

    def test_a_moved_seed_is_looked_for_all_the_way(self):
        """The game compares only at the seed's node: one 532 units past it was run through."""
        builds = [GAME, *sorted((ROOT / 'work/version_support').glob('*-retail'))]
        for folder in builds:
            overlay = folder / 'BIN/A03.BIN'
            if not overlay.exists():
                continue
            with self.subTest(build=folder.name):
                game_build.use(str(folder / 'MAIN.EXE'))
                data = overlay.read_bytes()
                seeds = trolley_seeds.read(data)
                self.assertEqual(trolley_seeds.write(data, seeds), data)
                track = trolley_seeds.nodes(data)
                moved = [(23, (-35, -227, 532)), *seeds[1:]]
                out = trolley_seeds.write(data, moved)
                self.assertEqual(trolley_seeds.read(out), moved)
                self.assertNotEqual(
                    out[trolley_seeds._where(trolley_seeds.START) :][:4],
                    data[trolley_seeds._where(trolley_seeds.START) :][:4],
                )
                self.assertEqual(trolley_seeds.refresh(out), out)
                self.assertEqual(trolley_seeds.write(out, seeds), data)
                # Saved on a node far from where the seed is: put on one near it, in the same place.
                at = trolley_seeds.position(track, *moved[0])
                far = trolley_seeds.write(data, [trolley_seeds.solve(track, at, 90), *seeds[1:]])
                node, offset = trolley_seeds.read(far)[0]
                self.assertLessEqual(abs(node - trolley_seeds.nearest_node(track, at)), trolley_seeds.NEAR)
                self.assertLess(
                    max(abs(a - b) for a, b in zip(trolley_seeds.position(track, node, offset), at)), 4
                )

    def test_the_trolleys_track_is_drawn(self):
        lines = load(7, 'A03.BIN').collision(None, {})
        self.assertIn('T80', [text for _at, text, _colour in lines.labels])

    def test_field_and_house_have_their_own_collision(self):
        scene = load(0x18, 'A0K.BIN')
        self.assertEqual(len(scene.area_parts), 2)

        def corners(part):
            lines = scene.collision(None, {}, part=part)
            return {tuple(np.round(p, 4)) for p in (*lines.surface, *lines.vertical)}

        field, house = corners(0), corners(1)
        low, high = FIELD_EDGE
        for x in (low, high):
            for z in (low, high):
                self.assertIn(
                    tuple(np.round(view_point((x, FIELD_FLOOR, z)), 4)), field
                )
        self.assertTrue(house)
        self.assertFalse(field & house)
        self.assertEqual(corners(None), field | house)

    @unittest.skipUnless(CHINESE.is_file(), 'needs the Chinese translation')
    def test_unreadable_item_names_are_numbered(self):
        game_build.use(str(CHINESE))
        jptext.use_chinese(True)
        self.addCleanup(jptext.use_chinese, False)
        names = pickup_art.item_choices(str(CHINESE))
        self.assertEqual(names[0], 'item 0')
        self.assertEqual(len(names), pickup_art.ITEM_COUNT)

    def test_unused_items_can_be_picked_but_not_worn(self):
        exe = str(GAME / 'MAIN.EXE')
        game_build.use(exe)
        unused = set(pickup_art.UNUSED_ITEMS)
        self.assertEqual(pickup_art.unused_items(exe), unused)
        self.assertLessEqual(unused, {row[0] for row in test_state.catalogue(exe)})
        self.assertFalse(unused & {row[0] for row in test_state.catalogue(exe, unused=False)})
        self.assertFalse(unused & set(test_state.equipment_slots(exe)))
        offered = {
            c.item for c in pickup_edit.reward_catalog(exe, str(GAME / 'BIN/A00.BIN'), 0) if c.available
        }
        self.assertLessEqual(unused, offered)


if __name__ == '__main__':
    unittest.main()
