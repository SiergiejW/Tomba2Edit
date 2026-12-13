import unittest
from unittest.mock import patch

from game import decomp_view, matching_sources


class MatchingSourceTests(unittest.TestCase):
    def test_boss_missing_from_ghidra_has_complete_c(self):
        text = decomp_view.function_text('A0F', 0x801123F0)
        self.assertIn('void f_UpdateEvilPigBattleActor(u8 *a)', text)
        self.assertIn('switch (a[4])', text)
        self.assertIn('src/a0f/a0f.c', text)
        self.assertIn('aaf637b37f0e655aa67bc652c9388f86cbf8c8b4', text)
        self.assertTrue(text.endswith('}'))
        self.assertEqual(decomp_view.function_name('A0F', 0x801123F0),
                         'f_UpdateEvilPigBattleActor')

    def test_same_address_in_another_overlay_is_not_the_boss(self):
        self.assertNotEqual(matching_sources.function_name('A02', 0x801123F0),
                            'f_UpdateEvilPigBattleActor')
        self.assertIsNone(decomp_view.function_text('A0F', 0x12345678))

    def test_address_named_main_function_and_asm_only_function(self):
        self.assertIn('func_8001CAC0(', matching_sources.function_text('MAIN', 0x8001CAC0))
        self.assertIsNone(matching_sources.function_text('A0F', 0x80109ED8))

    def test_existing_ghidra_definition_keeps_precedence(self):
        text = decomp_view.function_text('A02', 0x80122030)
        self.assertIn('FUN_A02__80122030', text)
        self.assertIn('f_RunActorScriptInterpreter', text)
        self.assertNotIn('// 2Tombi2Decomp', text)

    def test_source_callees_are_resolved(self):
        text = decomp_view.function_with_callees('A0F', 0x801123F0, depth=1)
        self.assertIn('void f_UpdateEvilPigBattleActor(u8 *a)', text)
        self.assertIn('src/a0f/a0f.c', text)
        self.assertIn('void f_UpdateEvilPigTauntState(', text)
        self.assertNotIn('LAB_A0A__', text)

    def test_shared_symbol_name_does_not_select_another_overlay(self):
        text = decomp_view.function_text('A0F', 0x801123F0, 'f_UpdateEvilPigBattleActor')
        self.assertIn('src/a0f/a0f.c', text)
        self.assertNotIn('LAB_A0A__', text)

    def test_parser_ignores_prototypes_asm_and_literal_braces(self):
        text = '''void prototype(int a);
INCLUDE_ASM("asm/a0f", missing);
void real(int a)
{
    /* } */
    const char *s = "}";
    if (a) { a++; } // }
}
void next(void) { return; }
'''
        found = dict(matching_sources.definitions(text))
        self.assertEqual(set(found), {'real', 'next'})
        self.assertTrue(found['real'].endswith('// }\n}'))

    def test_absent_snapshot_preserves_ghidra_fallback(self):
        matching_sources._image.cache_clear()
        try:
            with patch.object(matching_sources, '_PATH', matching_sources._PATH.with_suffix('.absent')):
                self.assertIsNone(matching_sources.function_text('A0F', 0x801123F0))
                self.assertIn('FUN_A02__80122030', decomp_view.function_text('A02', 0x80122030))
        finally:
            matching_sources._image.cache_clear()


if __name__ == '__main__':
    unittest.main()
