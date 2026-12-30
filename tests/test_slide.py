"""The sitting slide moved into MAIN.EXE does what area 5's own does, but for the throw at its end."""

import random
import struct
import unittest
from pathlib import Path

from game.builds import game_build
from game.objects import slide
from psx.cpu import CPU

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / 'work/version_support'
FOLDERS = [ROOT / 'tomba2'] + [
    RELEASES / n
    for n in (
        'jp-retail',
        'eu-retail',
        'fr-retail',
        'de-retail',
        'it-retail',
        'es-retail',
        'proto-0928',
        'proto-1111',
        'se-us',
        'zh',
    )
]
TOMBA = 0x80180000
START = 0x800532A0  # f_TryStartTombaContactAction, US


class Slide(unittest.TestCase):
    def setUp(self):
        if (ROOT / 'tomba2/MAIN.EXE').exists():
            self.addCleanup(game_build.use, str(ROOT / 'tomba2/MAIN.EXE'))

    def files(self, folder):
        paths = folder / 'MAIN.EXE', folder / 'BIN/A05.BIN'
        if not all(p.exists() for p in paths):
            self.skipTest(f'{folder.name} is not on this computer')
        game_build.use(str(paths[0]))
        return [p.read_bytes() for p in paths]

    def play(self, exe, overlay, entry, calls_to, seed):
        """What the routine writes and calls with this state of Tomba's, the routines `calls_to` answered at random."""
        rng, cpu, calls = random.Random(seed), CPU(), []
        base = struct.unpack_from('<I', exe, 24)[0]
        cpu.mem.load(base, exe[0x800:])
        cpu.mem.load(game_build.current().overlay_base, overlay)
        cpu.mem.load(
            TOMBA, bytes(rng.choice((0, 1, 2, 0x10, 0xF0, rng.randrange(256))) for _ in range(0x200))
        )
        cpu.mem.write(TOMBA + 6, 1, seed % 6)

        def called(at):
            def hook(c, *_):
                calls.append((at, c.r[4], c.r[5], c.r[6]))
                return rng.choice((0, 0, 1, 2))

            return hook

        cpu.hooks.update((at, called(at)) for at in calls_to)
        cpu.call(entry, (TOMBA,), sp=0x801FF000)
        return calls, cpu.mem.bytes(TOMBA, 0x200)

    def test_the_copy_does_what_the_original_does(self):
        for folder in FOLDERS:
            with self.subTest(folder.name):
                exe, overlay = self.files(folder)
                words = slide._words(exe, 0x800)
                start = slide._target(words[slide._sites(words)[0] + 5])
                body = slide._routine(overlay, start)[0]
                calls_to = {slide._target(w) for w in body if w >> 26 == 3}
                calm = overlay.replace(struct.pack('<I', slide.THROWN), struct.pack('<I', slide.NEVER))
                new, seen, entry = slide.install(exe, overlay), set(), slide.pieces()[0][0]
                for seed in range(120):
                    first = self.play(exe, calm, start, calls_to, seed)
                    second = self.play(new, bytes(len(overlay)), entry, calls_to, seed)
                    self.assertEqual(first, second, seed)
                    seen.add(len(first[0]))
                self.assertGreater(len(seen), 4)
                # Sliding (phase 1) and thrown up (2) by the original: the copy slows him down (4).
                seed = next(
                    s for s in range(1, 3000, 6) if self.play(exe, overlay, start, calls_to, s)[1][6] == 2
                )
                self.assertEqual(self.play(new, bytes(len(overlay)), entry, calls_to, seed)[1][6], 4)

    def test_only_its_places_change_and_only_once(self):
        exe, overlay = self.files(FOLDERS[0])
        new = slide.install(exe, overlay)
        self.assertTrue(slide.installed(new) and not slide.installed(exe))
        self.assertEqual(slide.install(new, overlay), new)
        places = [(a - 0x8000F800, n) for a, n in slide.pieces()] + [
            (0x800 + 4 * n, 24) for n in slide._sites(slide._words(exe, 0x800))
        ]
        changed = [n for n in range(len(exe)) if exe[n] != new[n]]
        self.assertEqual(len(exe), len(new))
        self.assertTrue(all(any(a <= n < a + size for a, size in places) for n in changed))
        with self.assertRaises(ValueError):
            broken = bytearray(exe)
            broken[places[0][0]] ^= 1
            slide.install(bytes(broken), overlay)

    def test_slides_are_the_kinds_the_game_starts_action_33_for(self):
        exe, _overlay = self.files(FOLDERS[0])
        for kind in range(0x0001, 0x10000, 0x100):
            started = set()
            for facing in (0, 1):
                cpu = CPU()
                cpu.mem.load(0x80010000, exe[0x800:])
                cpu.mem.write(0x800BF870, 1, 9)
                for offset, size, value in (
                    (0x6A, 2, kind),
                    (0x142, 2, 0x180),
                    (0x147, 1, facing),
                    (0x17E, 2, 0),
                ):
                    cpu.mem.write(TOMBA + offset, size, value)
                cpu.call(START, (TOMBA,), sp=0x801FF000)
                started.add(cpu.mem.read(TOMBA + 5, 1))
            self.assertEqual(0x33 in started, slide.slides(kind), hex(kind))


if __name__ == '__main__':
    unittest.main()
