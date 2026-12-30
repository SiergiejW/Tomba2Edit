"""Adding runtime resources keeps existing DAT bytes and IDX references."""

import struct
import unittest

from formats.archive import repacker as R


def chunk(start, end, pointers=(), trails=()):
    return dict(
        img_start=0,
        img_end=0,
        dat_start=start,
        dat_end=end,
        sdat_pointers=list(pointers),
        trail_ranges=list(trails),
    )


class SdatInsertionTests(unittest.TestCase):
    def fixture(self):
        data = b'A' * 0x800 + b'B' * 0x800 + b'T' * 0x800 + b'U' * 0x800
        chunks = [
            chunk(0, 0x800, [(7, 0), (8, 16)], [(0x1000, 0x1011)]),
            chunk(0x800, 0x1000, [(9, 0)], [(0x1000, 0x1011), (0x1800, 0x1819)]),
            chunk(0, 0),
        ]
        return data, R.build_idx_bytes(chunks)

    def test_append_moves_adjacent_chunk_and_every_shared_trail_pointer(self):
        data, index = self.fixture()
        new_data, new_index = R.append_sdat_files(data, index, 0, [(32, b'new'), (33, b'animation')])
        chunks = R.parse_idx_bytes(new_index)
        self.assertEqual(chunks[0]['sdat_pointers'], [(7, 0), (8, 16), (32, 0x800), (33, 0x804)])
        self.assertEqual((chunks[0]['dat_start'], chunks[0]['dat_end']), (0, 0x1000))
        self.assertEqual((chunks[1]['dat_start'], chunks[1]['dat_end']), (0x1000, 0x1800))
        self.assertEqual(chunks[0]['trail_ranges'], [(0x1800, 0x1811)])
        self.assertEqual(chunks[1]['trail_ranges'], [(0x1800, 0x1811), (0x2000, 0x2019)])
        self.assertEqual((chunks[2]['dat_start'], chunks[2]['dat_end']), (0, 0))
        self.assertEqual(new_data[:0x800], data[:0x800])
        self.assertEqual(new_data[0x1000:], data[0x800:])
        self.assertEqual(new_data[0x800:0x810], b'new\0animation\0\0\0')
        self.assertEqual(len(new_data) % 0x800, 0)

    def test_preceding_chunk_end_does_not_move_when_appending_to_later_chunk(self):
        data, index = self.fixture()
        new_data, new_index = R.append_sdat_files(data, index, 1, [(32, b'model')])
        chunks = R.parse_idx_bytes(new_index)
        self.assertEqual((chunks[0]['dat_start'], chunks[0]['dat_end']), (0, 0x800))
        self.assertEqual((chunks[1]['dat_start'], chunks[1]['dat_end']), (0x800, 0x1800))
        self.assertEqual(chunks[1]['sdat_pointers'], [(9, 0), (32, 0x800)])
        self.assertEqual(new_data[:0x1000], data[:0x1000])
        self.assertEqual(new_data[0x1800:], data[0x1000:])

    def test_repeat_append_preserves_first_insert_and_original_last_file_length(self):
        data, index = self.fixture()
        first_data, first_index = R.append_sdat_files(data, index, 0, [(32, b'first')])
        second_data, second_index = R.append_sdat_files(first_data, first_index, 0, [(33, b'second')])
        pointers = R.parse_idx_bytes(second_index)[0]['sdat_pointers']
        self.assertEqual(pointers, [(7, 0), (8, 16), (32, 0x800), (33, 0x1000)])
        self.assertEqual(second_data[:0x1000], first_data[:0x1000])
        self.assertEqual(second_data[16:0x800], data[16:0x800])
        self.assertEqual(second_data[0x1000:0x1006], b'second')

    def test_empty_batch_is_identical_and_mutable_inputs_are_not_modified(self):
        data, index = (bytearray(value) for value in self.fixture())
        before = bytes(data), bytes(index)
        self.assertEqual(R.append_sdat_files(data, index, 0, []), before)
        R.append_sdat_files(data, index, 0, [(32, memoryview(b'test'))])
        self.assertEqual((bytes(data), bytes(index)), before)

    def test_all_header_slots_are_usable_and_overflow_is_rejected(self):
        data = bytes(0x800)
        index = R.build_idx_bytes([chunk(0, 0x800, [(n, n * 4) for n in range(58)])])
        new_data, new_index = R.append_sdat_files(data, index, 0, [(58, b'last')])
        self.assertEqual(len(R.parse_idx_bytes(new_index)[0]['sdat_pointers']), 59)
        with self.assertRaisesRegex(ValueError, '59'):
            R.append_sdat_files(new_data, new_index, 0, [(59, b'overflow')])

    def test_runtime_ids_and_payloads_are_validated_before_inputs_change(self):
        data, index = self.fixture()
        invalid = [
            [(7, b'occupied')],
            [(32, b'a'), (32, b'b')],
            [(-1, b'a')],
            [(64, b'a')],
            [(True, b'a')],
            [('32', b'a')],
            [(32, 'text')],
            [(32, 4)],
            [(32,)],
            None,
        ]
        for files in invalid:
            with self.subTest(files=files), self.assertRaises(ValueError):
                R.append_sdat_files(data, index, 0, files)
        self.assertEqual((data, index), self.fixture())

    def test_native_duplicate_ids_remain_intact_but_cannot_be_reused(self):
        data = bytes(0x800)
        index = R.build_idx_bytes([chunk(0, 0x800, [(10, 0), (7, 4), (10, 8)])])
        new_data, new_index = R.append_sdat_files(data, index, 0, [(32, b'new')])
        self.assertEqual(
            R.parse_idx_bytes(new_index)[0]['sdat_pointers'], [(10, 0), (7, 4), (10, 8), (32, 0x800)]
        )
        self.assertEqual(new_data[: len(data)], data)
        with self.assertRaisesRegex(ValueError, 'already in use'):
            R.append_sdat_files(data, index, 0, [(10, b'reuse')])

    def test_invalid_area_and_truncated_or_unaligned_files_are_rejected(self):
        data, index = self.fixture()
        for area in (-1, 3, True, '0'):
            with self.subTest(area=area), self.assertRaises(ValueError):
                R.append_sdat_files(data, index, area, [(32, b'a')])
        for broken_data, broken_index in (
            (data[:-1], index),
            (data, index[:-1]),
            (data, b''),
            (1, index),
            (data, 1),
        ):
            with self.subTest(
                data=type(broken_data), size=len(broken_index) if isinstance(broken_index, bytes) else None
            ):
                with self.assertRaises(ValueError):
                    R.append_sdat_files(broken_data, broken_index, 0, [(32, b'a')])

    def test_malformed_addresses_and_capacity_are_rejected(self):
        data, index = self.fixture()
        for offset, value in (
            (8, 1),
            (12, len(data) + 0x800),
            (16, 60),
            (20, 7 << 24 | 3),
            (24, 64 << 24 | 16),
            (R.HEADER_SIZE, len(data) + 1),
            (R.HEADER_SIZE + 4, 0),
        ):
            broken = bytearray(index)
            struct.pack_into('<I', broken, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                R.append_sdat_files(data, broken, 0, [(32, b'a')])

    def test_insertion_cannot_split_an_existing_trail_range(self):
        data, index = self.fixture()
        index = bytearray(index)
        struct.pack_into('<II', index, R.HEADER_SIZE, 0x700, 0x900)
        with self.assertRaisesRegex(ValueError, 'split'):
            R.append_sdat_files(data, index, 0, [(32, b'a')])

    def test_new_offsets_cannot_overflow_24_bits(self):
        data = bytes(0x1000000)
        index = R.build_idx_bytes([chunk(0, len(data), [(7, 0)])])
        with self.assertRaisesRegex(ValueError, '24'):
            R.append_sdat_files(data, index, 0, [(32, b'a')])

    def test_unused_header_bytes_and_img_fields_are_preserved(self):
        data, index = self.fixture()
        index = bytearray(index)
        struct.pack_into('<II', index, 0, 0x800, 0x1000)
        index[0xE0:0xF0] = b'unused metadata!'
        _data, new_index = R.append_sdat_files(data, index, 0, [(32, b'a')])
        self.assertEqual(new_index[:8], index[:8])
        self.assertEqual(new_index[0xE0:0xF0], index[0xE0:0xF0])

    def test_build_and_parse_helpers_reject_invalid_fields(self):
        data, index = self.fixture()
        self.assertEqual(R.build_idx_bytes(R.parse_idx_bytes(index)), index)
        for chunks in (
            [],
            [{}],
            [chunk(0, 0x800, [(64, 0)])],
            [chunk(0, 0x800, [(7, 0x1000000)])],
            [chunk(0, 0x1000), chunk(0x800, 0x1800)],
        ):
            with self.subTest(chunks=chunks), self.assertRaises(ValueError):
                R.build_idx_bytes(chunks)
        with self.assertRaises(ValueError):
            R.parse_idx_bytes('IDX')


if __name__ == '__main__':
    unittest.main()
