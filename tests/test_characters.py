"""Character tables, speaker routing and playtest updates."""
from pathlib import Path
import struct
import unittest

from game.builds import game_build
from game.characters import behaviour, dialogues, stats
from game.events import event_script
from game.playtest import gameplay_settings as gs
from gui.level.playtest import live, live_actors


ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


class SpeakerTests(unittest.TestCase):
    def test_animation_and_gesture(self):
        def command(number, flags, value):
            return event_script.Command(number*8, struct.pack('<HHhh', number, flags, value, 0))

        rows = [command(30, 1, 3), command(0, 4, 1), command(30, 1, -1),
                command(1, 4, 2), command(1, 0x8004, 3)]
        found = dict(dialogues.presentations(rows, 'Ark'))
        self.assertEqual(found[4, 1][:2], ('Zippo', dialogues.ANIMATION))
        self.assertEqual(found[4, 2][:2], ('Ark', dialogues.GESTURE))
        self.assertEqual(found[4, 3][:2], ('Zippo', dialogues.GESTURE))

    def test_reaction_does_not_steal_a_boss_line(self):
        events = {(1, 5): {('Zippo', dialogues.ANIMATION, 0x80100000)}}
        self.assertEqual(dialogues.speaker(12, 1, 5, 0x505, events)[0], 'Ghost Pig')

    def test_repeated_text_is_listed_once(self):
        line = lambda entry, text, kind: dialogues.Line('Ark', 4, 0, 1, entry, text, kind)
        found = dialogues.merged([line(0, 'a', dialogues.ESTIMATE), line(1, 'b', dialogues.EVENT),
                                  line(2, 'a', dialogues.GESTURE)])
        self.assertEqual([[each.entry for each in copies] for copies in found], [[2, 0], [1]])

    def test_selector_is_not_a_literal(self):
        events = {(3, -1): {('Kainen', dialogues.GESTURE, 0x80110000)}}
        self.assertEqual(dialogues.speaker(0, 3, 5, 0x401, events)[:2], ('Kainen', dialogues.DYNAMIC))


class FakeRAM:
    def __init__(self):
        self.data = {}

    def read(self, address, size):
        return self.data[address][:size]

    def write(self, address, value):
        self.data[address] = value


class ReloadTests(unittest.TestCase):
    def test_failed_comparison_rolls_back_earlier_writes(self):
        ram = FakeRAM()
        ram.data = {1: b'a', 2: b'b'}
        with self.assertRaises(ValueError):
            live.apply_verified(ram, [(1, b'a', b'd'), (2, b'x', b'y')])
        self.assertEqual(ram.data, {1: b'a', 2: b'b'})


@unittest.skipUnless((ROOT/'BIN/A08.BIN').is_file(), 'Local US disc required')
class CharacterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        game_build.use(str(ROOT/gs.MAIN))
        cls.files = {p.name: p.read_bytes() for p in (ROOT/'BIN').glob('A0*.BIN')}
        cls.files[gs.MAIN] = (ROOT/gs.MAIN).read_bytes()

    def test_native_round_trip(self):
        for name, volume in stats.VOLUMES.items():
            with self.subTest(actor=name):
                values = stats.read_volume(volume, self.files)
                self.assertEqual(values, [field.default for field in stats.fields_for(volume)])
                changed = [n+1 for n in values]
                files = self.files | stats.patch_volume(volume, self.files, changed)
                self.assertEqual(stats.read_volume(volume, files), changed)
                self.assertEqual(files | stats.patch_volume(volume, files, values), self.files)
                with self.assertRaises(ValueError):
                    stats.patch_volume(volume, files, [-1]*len(values))

    def test_enemy_setting_leaves_the_others(self):
        for name, fields in behaviour.FIELDS.items():
            volume = stats.VOLUMES[name]
            before = stats.read_volume(volume, self.files)
            first = len(before) - len(fields)
            for n, field in enumerate(fields, first):
                with self.subTest(enemy=name, field=field.name):
                    self.assertTrue(field.low < field.high and field.low <= field.default <= field.high)
                    for value in (field.low, field.high):
                        values = before[:n] + [value] + before[n+1:]
                        files = self.files | stats.patch_volume(volume, self.files, values)
                        self.assertEqual(stats.read_volume(volume, files), values)

    def test_wrong_code_refused(self):
        volume = stats.VOLUMES['Flying Spiker']
        data = bytearray(self.files[volume.file])
        data[volume.sites[0][0]+3] = 0
        with self.assertRaises(ValueError):
            stats.read_volume(volume, self.files | {volume.file: data})

    def test_dialogue_index(self):
        overlays = {i: self.files[game_build.area_image(i)+'.BIN'] for i in dialogues.ACTORS}
        lines, errors = dialogues.collect(self.files[gs.MAIN], overlays, str(ROOT/'CD/TOMBA2.DAT'),
                                          str(ROOT/'CD/TOMBA2.IDX'), {})
        self.assertFalse(errors)
        actors = {l.actor for l in lines}
        self.assertTrue(set(stats.BOSSES).issubset(actors))
        self.assertTrue({'Charles', 'Tabby', 'Kainen', 'Zippo'}.issubset(actors))
        self.assertGreater(len({l.chunk for l in lines if l.actor == 'Zippo'}), 10)
        self.assertEqual(len(lines), len({(l.chunk, l.master, l.entry) for l in lines}))
        self.assertFalse(any(l.entry < 0 or l.text == 'END!' for l in lines))
        self.assertEqual(next(l.actor for l in lines if (l.chunk, l.master, l.entry) == (19, 2, 4)), 'Tabby')
        lookup = {(l.chunk, l.master, l.entry): l for l in lines}
        self.assertEqual([lookup[9, 8, i].actor for i in (34, 33, 35)], list(dialogues.SISTERS))
        self.assertEqual([lookup[8, 5, i].actor for i in (11, 10, 9)], list(dialogues.SISTERS))
        self.assertEqual(lookup[9, 8, 52].evidence, dialogues.SHARED)
        self.assertEqual(lookup[9, 8, 2].actor, 'Zippo')

    def test_actor_checks_both_identity_and_current_values(self):
        v = stats.VOLUMES['Flying Spiker']
        values = stats.read_volume(v, self.files)
        values[0] += 4
        old = self.files[v.file]
        new = stats.patch_volume(v, self.files, values)[v.file]
        args = 8, v.file, self.files[gs.MAIN], old, new
        row = bytearray(264)
        row[4] = 1
        row[128:136] = live_actors.cylinder(v, old)
        rows = [(1000, 0x801383F0, row)]
        self.assertEqual(
            live_actors.plan(rows, *args), [(1128, bytes(row[128:136]), live_actors.cylinder(v, new))]
        )
        self.assertEqual(live_actors.plan([(1000, 0x80111111, row)], *args), [])  # another actor
        row[128] += 1  # the game has changed it since
        self.assertEqual(live_actors.plan(rows, *args), [])
