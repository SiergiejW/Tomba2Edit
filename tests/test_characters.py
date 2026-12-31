"""Character tables, speaker routing and playtest updates."""
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from game.builds import game_build
from game.characters import behaviour, dialogues, stats
from game.events import event_script
from game.playtest import gameplay_settings as gs
from game.simulation import actor_sim
from gui.level.playtest import live, live_actors, live_level, playtest


ROOT = Path(__file__).resolve().parents[1] / 'tomba2'


class SpeakerTests(unittest.TestCase):
    def test_channel_zero_is_read_from_code_without_probing_the_disc(self):
        from formats.audio.voices import voice

        # A05, master 8 (Koma). The channel is cleared with addu, not addiu.
        words = [0x3C028014, 0x244209BC, 0x00003821, 0x0804EAFB, 0x00003021]
        anchor = voice._case_anchor(lambda at: words[at // 4], 8)
        self.assertEqual(anchor, (0, 0x8014, 0x09BC))
        overlay = ROOT / 'BIN' / 'A05.BIN'
        if overlay.exists() and voice.find_overlay_base(overlay) == 0x80108F9C:
            self.assertEqual(voice.read_dispatch(overlay)[8], (0x37A20, 0, 0))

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


class PositionTests(unittest.TestCase):
    def setUp(self):
        self.ram = FakeRAM()
        self.xyz = game_build.TOMBA + actor_sim.POSITION
        self.ram.write(self.xyz, struct.pack('<3i', 470753281, -252444675, 635564032))
        self.ram.write(live_level.AREA, bytes([8, 2]).ljust(actor_sim.SAVE_BLOCK_SIZE, bytes(1)))
        for addr in (0x80180000, 0x80180080, 0x80108F9C):
            self.ram.write(addr, bytes(4))
        self.saved = live.player_state(self.ram, game_build.US)

    def test_mixed_reload_preserves_subpixel_position_and_progress(self):
        edits = [(addr, bytes(4), b'next') for addr in (0x80180000, 0x80180080, 0x80108F9C)]
        live.apply_verified(self.ram, edits, protected=self.saved)
        self.assertEqual(self.saved, live.player_state(self.ram, game_build.US))
        self.assertEqual([self.ram.read(a, 4) for a, _, _ in edits], [b'next'] * 3)

    def test_reject_an_overlap_before_writing_any_part(self):
        for at in (self.xyz - 1, self.xyz + 11, live_level.AREA + 100):
            with self.subTest(address=at), patch.object(self.ram, 'write') as write:
                edits = [(0x80180000, bytes(4), b'next'), (at, bytes(2), b'xx')]
                with self.assertRaises(live.Busy):
                    live.apply_verified(self.ram, edits, protected=self.saved)
                write.assert_not_called()

    def test_failed_state_check_reverts_updated_resources(self):
        with self.assertRaises(live.Busy):
            live.apply_verified(self.ram, [(0x80180000, bytes(4), b'next')], protected=[(self.xyz, bytes(12))])
        self.assertEqual(self.ram.read(0x80180000, 4), bytes(4))

    def test_running_unlinked_test_never_starts_another_emulator(self):
        panel = Mock(_loading=False, _live_session=None)
        panel._test_process.poll.return_value = None
        with patch.object(playtest, 'launch') as launch, patch.object(playtest.QMessageBox, 'information'):
            playtest.live_reload(panel)
            launch.assert_not_called()
            panel._test_process.terminate.assert_not_called()

    def test_short_memory_read_is_not_a_valid_snapshot(self):
        debug = live.Debugger(Mock())
        with patch.object(debug, 'command', return_value=b'1234'), self.assertRaises(ValueError):
            debug.read(self.xyz, 12)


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

    def test_water_temple_combined_reload(self):
        from formats.level_collision.scld_parser import parse_scld
        from formats.level_drawmaps.drwa_parser import parse_drwa, QUAD_VERTS, TRI_VERTS
        from formats.text import txtd

        dat = ROOT / 'CD/TOMBA2.DAT'
        original = live_level.Archive.of(dat.read_bytes(), dat.with_suffix('.IDX').read_bytes())
        page = 12
        files = original.ranges(page)
        keys = {k[2]: k for k in files if k[0] == 'file'}
        keys[8] = ('trail', 17)  # Water Temple uses the same slot for four rooms.
        table = {slot: game_build.US.area_base + offset for slot, offset in original.pages[page]['sdat_pointers']}
        ram = bytearray(0x200000 + 0x400)  # PSX RAM and scratchpad
        debug = Mock()

        def region(addr, n):
            start = addr - 0x80000000 if addr >= 0x80000000 else 0x200000 + addr - 0x1F800000
            return slice(start, start + n)

        debug.read.side_effect = lambda addr, n: bytes(ram[region(addr, n)])
        debug.write.side_effect = lambda addr, data: ram.__setitem__(region(addr, len(data)), data)
        geom = next(g for g in parse_drwa(original.get(page, keys[8])).groups if g.vertices)
        plane = next(e for e in parse_scld(original.get(page, keys[7])).entries if e.path)
        text = files[keys[13]][0]
        line = txtd.preview(str(dat), text, verbose=False)['entries'][1]['entries'][0]
        edits = {8: geom.offset + 4 + (TRI_VERTS if geom.tris else QUAD_VERTS)[0][0],
                 7: plane.ptr3 + 2, 13: line['real'] - text}
        data = bytearray(original.dat)
        for slot, offset in edits.items():
            raw = original.get(page, keys[slot])
            debug.write(table[slot], raw)
            data[files[keys[slot]][0] + offset] ^= 1
        desired = live_level.Archive.of(bytes(data), original.idx)
        args = (debug, game_build.US, original, desired, [(page, keys[s]) for s in edits],
                lambda p, k: [original.get(p, k)], page, table)
        debug.write(live_level.CONVERSATION, b'\x01')
        with self.assertRaises(live.Busy):
            live_level.in_memory(*args)
        debug.write(live_level.CONVERSATION, b'\0')
        changes, now, later, wait = live_level.in_memory(*args)
        self.assertEqual(len(now), 3)
        self.assertFalse(later or wait)
        live.apply_verified(debug, changes, protected=live.player_state(debug, game_build.US))
        for slot in edits:
            expected = desired.get(page, keys[slot])
            self.assertEqual(debug.read(table[slot], len(expected)), expected)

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

    def test_gestures_of_the_lines(self):
        def command(at, op, *values, edges=None):
            return event_script.Command(at, struct.pack('<Hhhh', op, *values), [(at + 8, None)] if edges is None else edges)

        rows = [command(0, 30, 0, 5, 4), command(8, 0, 1, 0, 0), command(16, 1, 1, 1, 7),
                command(24, 0, 1, 2, 0), command(32, 1, -0x8000 | 1, 3, 9), command(40, 1, 0x4001, 4, 6),
                command(48, 0, 1, 5, 0, edges=[])]
        acts = dialogues.gestures(rows)
        own = lambda at: (acts[at][0].clip, acts[at][0].before)
        self.assertEqual([own(at) for at in (8, 16, 24)], [(5, None), (7, 5), (None, None)])
        self.assertEqual(acts[32][1].clip, 9)  # Zippo's
        self.assertIsNone(acts[32][0].clip)
        self.assertFalse(acts[40][0].rests)
        self.assertEqual(own(48), (6, None))

    def test_a_line_after_two_ways_has_no_guessed_gesture(self):
        rows = [event_script.Command(0, struct.pack('<Hhhh', 43, 0, 0, 0), [(8, None), (16, 4)]),
                event_script.Command(8, struct.pack('<Hhhh', 30, 0, 5, 4), [(16, None)]),
                event_script.Command(16, struct.pack('<Hhhh', 0, 1, 0, 0), [])]
        self.assertIsNone(dialogues.gestures(rows)[16][0].clip)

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
        self.assertEqual({lookup[10, 3, i].actor for i in (0, 1)}, {dialogues.STICKER})
        self.assertEqual(lookup[5, 10, 0].actor, 'Hidden villager')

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
