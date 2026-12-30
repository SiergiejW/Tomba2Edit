"""The routine lists of the BINs and MAIN.EXE code tabs."""

from pathlib import Path
import unittest

from game.native_code import code_index

GHIDRA = Path(__file__).resolve().parents[1] / 'decomp/MAIN.EXE_US_DECOMP.c'


class RoutineLists(unittest.TestCase):
    def test_every_image_but_start_has_code(self):
        for tag in (
            ['MAIN'] + ['A0' + c for c in '0123456789ABCDEFGHIJKL'] + ['CRD', 'DEMO', 'GAME', 'SOP', 'OPN']
        ):
            self.assertTrue(code_index.routines(tag), tag)
        self.assertEqual(code_index.routines('START'), [])

    def test_a_named_routine_is_listed_with_its_own_image(self):
        lists = {tag: {n for n, _ in code_index.routines(tag)} for tag in ('MAIN', 'A00', 'A01', 'SOP')}
        self.assertIn('f_ReadDiscBytesFromSector', lists['MAIN'])
        self.assertFalse(lists['MAIN'] & lists['A00'] or lists['A00'] & lists['A01'])

    def test_known_addresses_are_in_order(self):
        for tag in ('MAIN', 'A01', 'A0K', 'SOP'):
            at = [a for _, a in code_index.routines(tag) if a]
            self.assertEqual(at, sorted(at), tag)

    @unittest.skipUnless(GHIDRA.is_file(), 'decompiler export required')
    def test_code_from_the_second_source_links_to_main(self):
        self.assertIn('void func_80109450(void)', code_index.text('func_80109450', 'SOP'))
        calls = code_index.callees('func_80109450', 'SOP')
        self.assertIn('func_8010A8D4', calls)  # its own
        self.assertIn('f_StopVoicePlayback', calls)  # MAIN.EXE's, by its name here


if __name__ == '__main__':
    unittest.main()
