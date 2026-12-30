"""Regression checks against locally available retail native transition code."""

import unittest
from pathlib import Path
from game.objects import warps

ROOT = Path(__file__).resolve().parents[1]


class DestinationLabels(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(warps.destination_label(('interior', 3, 0, '')), 'warp: room 3')
        self.assertEqual(
            warps.destination_label(('area', 4, 0, 'Kujara Ranch Area')), 'warp: area 4, Kujara Ranch Area'
        )

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A02.BIN').exists(), 'local retail data required')
    def test_coal_mining_departures(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A02.BIN').read_bytes()
        self.assertEqual(
            warps.destinations(exe, overlay, 0x801122A4), [('area', 1, 2, 'Large Mine Underground')]
        )
        self.assertEqual(warps.destinations(exe, overlay, 0x8011AEF0), [('area', 4, 0, 'Kujara Ranch Area')])

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A06.BIN').exists(), 'local retail data required')
    def test_donglin_door_selector_does_not_mix_other_doors(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A06.BIN').read_bytes()
        mine = warps.destinations(exe, overlay, 0x8011FE54, 12, area=6)
        self.assertEqual(mine, [('area', 1, 28, 'Large Mine Underground')])
        room = warps.destinations(exe, overlay, 0x8011FE54, 4, area=6)
        self.assertEqual(room, [('interior', 4, 0, '')])

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A06.BIN').exists(), 'local retail data required')
    def test_a_door_between_two_sections(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A06.BIN').read_bytes()
        self.assertEqual(
            warps.destinations(exe, overlay, 0x8011FE54, 7, area=6), [('through', 6, 19, 'The Deep Forest')]
        )
        from formats.text import system_messages

        hints = system_messages.load_hints(
            str(ROOT / 'tomba2/CD/TOMBA2.DAT'), str(ROOT / 'tomba2/CD/TOMBA2.IDX')
        )
        found = warps.destinations(exe, overlay, 0x8011FE54, 7, area=6, hints=hints)
        self.assertEqual(found, [('through', 6, 19, 'Treasure House')])
        self.assertEqual(warps.destination_label(found[0]), 'warp: Treasure House')

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A00.BIN').exists(), 'local retail data required')
    def test_the_windmill_pipe_is_inside_its_room(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A00.BIN').read_bytes()
        mine = [e for e in warps.boundary_exits(exe, overlay, 0) if (e.area, e.arrival) == (1, 0)]
        self.assertEqual([(e.indoors, e.room) for e in mine], [(True, 2)])

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A02.BIN').exists(), 'local retail data required')
    def test_coal_door_selector_is_not_interior_number(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A02.BIN').read_bytes()
        self.assertEqual(warps.destinations(exe, overlay, 0x8011718C, 11, area=2), [('interior', 3, 0, '')])

    def test_destination_versions(self):
        self.assertEqual(warps.destination_chunk(1, 0x20, {5, 0x1B}), 0x1B)
        self.assertEqual(warps.destination_chunk(1, 0x0A, {5, 0x1B}), 5)
        self.assertEqual(warps.destination_chunk(18, 0x20, {0x16}), 0x16)

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A06.BIN').exists(), 'local retail data required')
    def test_wisdom_tower(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A06.BIN').read_bytes()
        self.assertEqual(
            warps.destinations(exe, overlay, 0x8011FE54, 11, area=6), [('area', 18, 0, 'Tower of Wisdom')]
        )

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A08.BIN').exists(), 'local retail data required')
    def test_water_temple_selectors_and_room_returns(self):
        exe = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        overlay = (ROOT / 'tomba2/BIN/A08.BIN').read_bytes()
        for selector in range(10):
            self.assertEqual(
                warps.destinations(exe, overlay, 0x8011F16C, selector, area=8),
                [('interior', selector, 0, '')],
            )
            self.assertEqual(
                warps.destinations(exe, overlay, 0x8011F16C, selector, area=8, scene=selector + 1),
                [('area', 8, -1, 'Water Temple')],
            )
        self.assertEqual(warps.destinations(exe, overlay, 0x8011F16C, 11, area=8), [])
        self.assertEqual(
            warps.destinations(exe, overlay, 0x8011F16C, 12, area=8), [('area', 19, 0, 'Golden Tower')]
        )
        self.assertEqual(warps.destinations(exe, overlay, 0x80040558, 0, area=8), [])

    def files(self, area):
        paths = ROOT / 'tomba2/MAIN.EXE', ROOT / f'tomba2/BIN/A0{area}.BIN'
        if not all(p.exists() for p in paths):
            self.skipTest('local retail data required')
        return tuple(p.read_bytes() for p in paths)

    def test_passages_between_the_sections_of_an_area(self):
        for area, count, some in (
            (8, 10, {(9, 5, (0, 8)), (17, 35, (0, 8)), (2, None, (9, 15)), (13, 20, (16, 255))}),
            (6, 6, {(8, 7, (9, 16)), (6, 3, (0, 5)), (9, 6, (0, 5))}),
            (1, 8, {(15, 15, (0, 14)), (17, 2, (0, 14)), (26, 7, (0, 14))}),
        ):
            exe, overlay = self.files(area)
            found = {
                (w.arrival, w.plane, w.came)
                for w in warps.boundary_exits(exe, overlay, area)
                if w.area == area
            }
            self.assertEqual((area, len(found)), (area, count))
            self.assertLessEqual(some, found)

    def test_a_passage_is_put_in_its_own_section(self):
        exe, overlay = self.files(8)
        for way in warps.boundary_exits(exe, overlay, 8):
            if way.arrival == 9:
                # Its plane is walked at the height of the arrival records there.
                self.assertEqual(warps.exit_point(exe, 8, way), ((13440, -3852, 4160), None))

    def test_a_pipe_reads_its_way_out_of_its_own_field(self):
        exe, overlay = self.files(1)
        for number in range(7, 14):
            fields = {0x74: number + 8}
            self.assertEqual(
                [
                    d[:3]
                    for d in warps.destinations(
                        exe, overlay, 0x8012A454, area=1, slot=number + 4, read=lambda at: fields.get(at, 0)
                    )
                ],
                [('area', 1, number)],
            )
        self.assertEqual(warps.destinations(exe, overlay, 0x8012A454, area=1, slot=5), [])

    def test_the_door_only_the_flight_section_has(self):
        exe, overlay = self.files(4)
        self.assertEqual(
            [(d[:3], at) for d, at in warps.listed_exits(exe, overlay, 4)],
            [(('area', 8, 23), (19968, -6600, 23885))],
        )
