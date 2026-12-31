"""Live Reload: what is written into the memory and the disc of a running test."""

import struct
import unittest

from formats.archive import repacker
from gui.level.playtest import live, live_level

BASE = 0x80180000


class RAM:
    def __init__(self, data=b'', base=BASE, size=0x4000):
        self.base, self.data = base, bytearray(data.ljust(size, b'\0'))

    def read(self, address, size):
        at = address - self.base
        return bytes(self.data[at : at + size])

    def write(self, address, data):
        at = address - self.base
        self.data[at : at + len(data)] = data


class Socket:
    """Sends its answer in small pieces, as a network does."""

    def __init__(self, answer):
        self.answer, self.sent = answer, b''

    def recv(self, count):
        piece, self.answer = self.answer[: min(count, 3)], self.answer[min(count, 3) :]
        return piece

    def sendall(self, data):
        self.sent += data


def archive(*pages):
    """An Archive with the files {slot: bytes} of each page."""
    dat, chunks = bytearray(), []
    for files in pages:
        start, pointers = len(dat), []
        for slot, data in files.items():
            pointers.append((slot, len(dat) - start))
            dat += data + bytes(-len(data) % 4)
        dat += bytes(-len(dat) % 2048)
        chunks.append(
            dict(img_start=0, img_end=0, dat_start=start, dat_end=len(dat), sdat_pointers=pointers, trail_ranges=[])
        )
    return live_level.Archive.of(bytes(dat), repacker.build_idx_bytes(chunks))


def models(*parts):
    at, offsets = 4 + 4 * len(parts), []
    for part in parts:
        offsets.append(at)
        at += len(part)
    return struct.pack(f'<HH{len(parts)}I', 0, len(parts), *offsets) + b''.join(parts)


class DebuggerTests(unittest.TestCase):
    def test_an_answer_in_pieces_is_put_together(self):
        self.assertEqual(live.Debugger(Socket(b'+$0a0b0c#' + b'%02x' % (sum(b'0a0b0c') & 255))).read(1, 3), b'\n\v\f')

    def test_a_damaged_or_missing_answer_is_an_error(self):
        with self.assertRaises(ValueError):
            live.Debugger(Socket(b'+$0a#00')).read(1, 1)
        with self.assertRaises(ConnectionError):
            live.Debugger(Socket(b'+$0a')).read(1, 1)


class DeltaTests(unittest.TestCase):
    old, new = bytes(range(64)), bytes(range(32)) + b'\xff' * 4 + bytes(range(36, 64))

    def test_only_the_changed_words_are_written(self):
        changes, left = live_level.delta(RAM(self.old), BASE, [self.old], self.new)
        self.assertEqual((changes, left), ([(BASE + 32, self.old[32:36], b'\xff' * 4)], 0))
        self.assertEqual(live_level.delta(RAM(self.new), BASE, [self.old], self.new), ([], 0))

    def test_what_the_game_changed_is_not_overwritten(self):
        ram = RAM(self.old)
        ram.write(BASE + 33, b'\x77')
        with self.assertRaises(ValueError):
            live_level.delta(ram, BASE, [self.old], self.new)
        self.assertEqual(live_level.delta(ram, BASE, [self.old], self.new, strict=False), ([], 1))

    def test_an_update_before_the_last_one_counts_as_known(self):
        third = self.old[:32] + b'\xee' * 4 + self.old[36:]
        changes, _left = live_level.delta(RAM(self.old), BASE, [self.old, self.new], third)
        self.assertEqual(changes, [(BASE + 32, self.old[32:36], b'\xee' * 4)])


class DiscTests(unittest.TestCase):
    def test_a_grown_file_uses_the_free_space_and_nothing_moves(self):
        boot = archive({7: b'a' * 8 + bytes(16), 8: b'b' * 12}, {7: b'c' * 8})
        new = archive({7: b'A' * 20, 8: b'b' * 12}, {7: b'c' * 8})
        changed = live_level.changed_files(boot, new)
        self.assertEqual(changed, [(0, ('file', 0, 7))])
        dat, idx = live_level.on_disc(boot, new, changed)
        result = live_level.Archive.of(dat, idx)
        self.assertEqual(result.pages, boot.pages)
        self.assertEqual(live_level.changed_files(result, new), [])

    def test_no_space_is_reported(self):
        boot, new = archive({7: b'a' * 8, 8: b'b' * 12}), archive({7: b'A' * 20, 8: b'b' * 12})
        with self.assertRaises(live.NeedsRestart):
            live_level.on_disc(boot, new, live_level.changed_files(boot, new))


class ModelTests(unittest.TestCase):
    one, two, three = b'1' * 8, b'2' * 12, b'3' * 16

    def ram(self, data):
        ram = RAM(data)
        ram.write(BASE + 0x3000, struct.pack('<I', BASE))
        return ram

    def add(self, ram, versions, desired, size=0x400):
        return live_level.add_models(ram, BASE + 0x3000, BASE, size, versions, desired)

    def seen(self, ram):
        """The models as the game finds them."""
        base = struct.unpack('<I', ram.read(BASE + 0x3000, 4))[0]
        count = struct.unpack('<H', ram.read(base + 2, 2))[0]
        return [(base + n) & 0xFFFFFFFF for n in struct.unpack(f'<{count}I', ram.read(base + 4, 4 * count))]

    def test_new_models_go_last_and_the_old_ones_stay(self):
        old, new = models(self.one, self.two), models(self.one, self.two, self.three)
        ram = self.ram(old)
        before = self.seen(ram)
        live.apply_verified(ram, self.add(ram, [old], new))
        after = self.seen(ram)
        self.assertEqual(after[:2], before)
        self.assertEqual(ram.read(after[2], 16), self.three)
        self.assertEqual(ram.read(BASE, len(old)), old)
        self.assertEqual(self.add(ram, [old, new], new), [])
        changed = models(self.one, self.three, self.three)
        live.apply_verified(ram, self.add(ram, [old, new], changed))
        self.assertEqual([ram.read(at, n) for at, n in zip(self.seen(ram), (8, 16, 16))], [self.one] + [self.three] * 2)

    def test_none_without_room(self):
        old = models(self.one)
        self.assertIsNone(self.add(self.ram(old), [old], models(self.one, self.three), len(old) + 8))


class PathTests(unittest.TestCase):
    def test_the_path_tomba_is_on_is_followed(self):
        def collision(pad):
            plane = lambda n: bytes(12) + struct.pack('<4H', n, n + 1, n + 2, n + 3)
            first = 8 + pad
            return struct.pack('<4H', 2, first // 2, (first + 20) // 2, 0) + bytes(pad) + plane(10) + plane(30)

        old, new = collision(0), collision(4)

        def kept(data, number):
            plane = struct.unpack_from('<H', data, 2 * number)[0] * 2
            rows = struct.unpack_from('<4H', data, plane + 12)
            return struct.pack('<6I', BASE, BASE + plane + 0x14, *(BASE + plane + 2 * r for r in rows))

        class Both(RAM):
            path = kept(old, 2)

            def read(self, address, size):
                if address == live_level.PATH:
                    return self.path[:size]
                return super().read(address, size)

        ram = Both(old)
        self.assertEqual(
            live_level._path_pointers(ram, BASE, new), [(live_level.PATH + 4, kept(old, 2)[4:], kept(new, 2)[4:])]
        )
        with self.assertRaises(live.Busy):
            live_level._path_pointers(ram, BASE, struct.pack('<H', 1) + new[2:])


if __name__ == '__main__':
    unittest.main()
