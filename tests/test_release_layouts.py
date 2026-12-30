"""What other releases, and three US areas, lay out differently."""

import struct
import unittest
from pathlib import Path
from types import SimpleNamespace

from formats.audio.music import bgm
from formats.audio.voices import voice
from formats.text import translation
from game.builds import game_build
from game.characters import new_npc
from game.levels import area_settings
from game.objects import signs
from game.simulation import actor_sim

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / 'work/version_support'
US, JP, SPECIAL = (RELEASES / name for name in ('us-disc', 'jp-retail', 'se-us'))


def clip_table(*rows):
    return b''.join(struct.pack('<HH', *row) for row in rows)


class MutedClips(unittest.TestCase):
    def test_a_muted_clip_does_not_end_the_table(self):
        rows = [(0, 14), (14, 17), (31, 0), (52, 9)]
        self.assertEqual(voice.read_clip_table(clip_table(*rows, (0, 44)), 0), rows)

    def test_zeros_after_a_table_are_not_clips(self):
        self.assertEqual(voice.read_clip_table(clip_table((0, 14), (14, 0), (0, 0)), 0), [(0, 14)])


class FixedMusicTable(unittest.TestCase):
    def test_rows_of_five(self):
        counts = [30, 30, 20, 20, 20, 20, 20, 20]
        rows = [[(0, 10), (10, 20)]] * 2 + [[(0, 5), (5, 15)]] * 6
        table = b''.join(clip_table(*row).ljust(20, b'\0') for row in rows)
        exe = bytes(bgm.FIXED) + table + bytes(64)
        self.assertEqual(bgm.find_table(exe, counts), (bgm.FIXED, rows))
        shorter = bytearray(exe)
        struct.pack_into('<H', shorter, bgm.FIXED + 2, 8)  # a replaced piece may be shorter
        self.assertEqual(bgm.find_table(bytes(shorter), counts)[0], bgm.FIXED)


class ReleaseCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(translation.use_build, translation.build())
        if (US / 'MAIN.EXE').exists():
            self.addCleanup(game_build.use, str(US / 'MAIN.EXE'))

    def open(self, folder):
        if not (folder / 'MAIN.EXE').exists():
            self.skipTest(f'{folder.name} is not on this computer')
        game_build.use(str(folder / 'MAIN.EXE'))
        translation.open_disc(str(folder))


class SectionLists(ReleaseCase):
    def added(self, folder, area, count=2):
        self.open(folder)
        path = folder / f'BIN/A0{area}.BIN'
        overlay, exe = path.read_bytes(), str(folder / 'MAIN.EXE')
        scene = SimpleNamespace(
            exe_path=exe,
            overlay_path=str(path),
            dat_path=str(folder / 'TOMBA2.DAT'),
            idx_path=str(folder / 'TOMBA2.IDX'),
            chunk_index=area + 4,
            area_index=area,
        )
        handlers, table, _pointer = new_npc.probe(scene, actor_sim.find_scene_spawner(overlay))
        models = new_npc.model_choices((folder / 'MAIN.EXE').read_bytes(), overlay, handlers)
        made = []
        out = overlay
        for n in range(count):
            out, handler, _variant = new_npc.add_npc(
                out, table - new_npc.BASE, 0, models[-1], (100 * n, -500, 300)
            )
            made.append(handler)
        return overlay, out, table, made

    def test_every_section_gets_the_npc(self):
        for folder in (US, JP):
            for area, sections in ((4, 2), (6, 3), (8, 4)):
                with self.subTest(release=folder.name, area=area):
                    before, after, _table, made = self.added(folder, area)
                    lists = new_npc.direct_lists(after)
                    self.assertEqual((len(new_npc.direct_lists(before)), len(lists)), (sections, sections))
                    for address in lists:
                        handlers = [
                            struct.unpack_from('<I', r, 12)[0] for r in new_npc.read_list(after, address)
                        ]
                        self.assertEqual(handlers[-2:], made)

    def test_a_move_reaches_every_section(self):
        _before, after, table, _made = self.added(US, 8)
        at = struct.unpack_from('<I', after, table - new_npc.BASE)[0] - new_npc.BASE
        last = at + (len(new_npc.read_list(after, new_npc.BASE + at)) - 1) * new_npc.RECORD
        moved = bytearray(after)
        struct.pack_into('<h', moved, last + 4, 777)
        moved = new_npc.follow_sections(after, bytes(moved))
        self.assertEqual(
            {
                struct.unpack_from('<h', new_npc.read_list(moved, a)[-1], 4)[0]
                for a in new_npc.direct_lists(moved)
            },
            {777},
        )

    def test_a_project_of_an_older_editor_is_repaired(self):
        before, after, table, made = self.added(US, 4, 1)
        old = bytearray(after)
        for address, sites in new_npc.direct_lists(before).items():
            new_npc._point_code(old, sites, address)  # only the table was changed then
        model = new_npc.model_choices((US / 'MAIN.EXE').read_bytes(), before, (0x8012A180,))[0]
        new, handler, _variant = new_npc.add_npc(bytes(old), table - new_npc.BASE, 0, model, (0, 0, 0))
        for address in new_npc.direct_lists(new):
            self.assertEqual(
                [struct.unpack_from('<I', r, 12)[0] for r in new_npc.read_list(new, address)][-2:],
                made + [handler],
            )


class JapaneseTexts(ReleaseCase):
    def test_signposts(self):
        self.open(JP)
        bank = signs.sign_bank(str(JP / 'TOMBA2.DAT'), str(JP / 'TOMBA2.IDX'))
        self.assertIn('ドングリンの森\n笑い泣きの森へ', bank)
        self.assertEqual(signs.encode('Hi!')[-2:], b'\xff\xff')
        with self.assertRaises(ValueError):
            signs.encode('あ' * (signs.JP_LINE + 1))

    def test_music_numbers(self):
        self.open(JP)
        counts = [sum(t // 8 == channel for t in area_settings.TRACKS) for channel in range(8)]
        self.assertEqual(counts, [4, 4, 4, 4, 4, 4, 5, 3])
        self.assertEqual(area_settings.SAME_IN_US[area_settings.STOPPED], area_settings.US_STOPPED)
        self.assertEqual(sorted(area_settings.SAME_IN_US.values()), sorted(area_settings.US_TRACKS))


if __name__ == '__main__':
    unittest.main()
