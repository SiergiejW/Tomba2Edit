"""The routine lists of the BINs and MAIN.EXE code tabs."""

from pathlib import Path
import re
import unittest

from game.native_code import code_index, decomp_view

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
        self.assertFalse(lists['MAIN'] & lists['A00'])
        for name in lists['A00'] & lists['A01']:  # a copy in each
            self.assertNotEqual(dict(code_index.routines('A00'))[name], dict(code_index.routines('A01'))[name], name)

    def test_known_addresses_are_in_order(self):
        for tag in ('MAIN', 'A01', 'A0K', 'SOP'):
            at = [a for _, a in code_index.routines(tag) if a]
            self.assertEqual(at, sorted(at), tag)

    @unittest.skipUnless(GHIDRA.is_file(), 'decompiler export required')
    def test_every_body_in_the_export_is_listed_and_opens_as_itself(self):
        decomp_view._load()
        shown = set()
        for tag in {image for image, _name in decomp_view.bodies()}:
            for name, _ in code_index.routines(tag):
                if (tag, name) not in decomp_view.bodies():
                    continue  # from 2Tombi2Decomp
                line = decomp_view.body_line(name, tag)
                shown.add(line)
                self.assertEqual(code_index._rows(name, tag)[0], decomp_view._lines[line], (tag, name))
        self.assertEqual(shown, {line for _name, line in decomp_view._defs})

    @unittest.skipUnless(GHIDRA.is_file(), 'decompiler export required')
    def test_a_shared_name_opens_the_version_of_its_own_image(self):
        name = 'f_UpdateEvilPigBattleTextureAnimation'
        for tag in ('A0A', 'A0D'):
            text = code_index.text(name, tag)
            self.assertIn(f'_{tag}__', text)
            self.assertEqual(set(re.findall(r'_(A0[A-F])__', text)), {tag})
            self.assertTrue(dict(code_index.routines(tag))[name])

    def test_the_trolley_routines_are_in_their_own_image(self):
        lists = {tag: {n for n, _ in code_index.routines(tag)} for tag in ('A02', 'A03')}
        self.assertIn('f_DrawTrolleyRaceHud', lists['A03'])
        self.assertIn('f_SampleGroundedTrolleyTrack', lists['A03'])  # only in 2Tombi2Decomp
        self.assertNotIn('f_DrawTrolleyRaceHud', lists['A02'])

    @unittest.skipUnless(GHIDRA.is_file(), 'decompiler export required')
    def test_code_from_the_second_source_links_to_main(self):
        self.assertIn('void f_UpdateStoryIntro(void)', code_index.text('f_UpdateStoryIntro', 'SOP'))
        calls = code_index.callees('f_UpdateStoryIntro', 'SOP')
        self.assertIn('f_InitializeStoryIntroRoom', calls)  # its own
        self.assertIn('f_StopVoicePlayback', calls)  # MAIN.EXE's, by its name here


if __name__ == '__main__':
    unittest.main()
