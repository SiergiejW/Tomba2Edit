from pathlib import Path
import unittest
from unittest.mock import patch

from game.builds import game_build
from game.native_code import decomp_view, matching_sources

GHIDRA = Path(__file__).resolve().parents[1] / 'decomp/MAIN.EXE_US_DECOMP.c'


class MatchingSourceTests(unittest.TestCase):
    def test_boss_missing_from_ghidra_has_complete_c(self):
        text = decomp_view.function_text('A0F', 0x801123F0)
        self.assertIn('void f_UpdateEvilPigBattleActor(u8 *a)', text)
        self.assertIn('switch (a[4])', text)
        self.assertIn('src/a0f/a0f.c', text)
        self.assertIn('2876f6f08c386446a775b12dfe465f9e48dce558', text)
        self.assertTrue(text.endswith('}'))
        self.assertEqual(decomp_view.function_name('A0F', 0x801123F0), 'f_UpdateEvilPigBattleActor')

    def test_same_address_in_another_overlay_is_not_the_boss(self):
        self.assertNotEqual(matching_sources.function_name('A02', 0x801123F0), 'f_UpdateEvilPigBattleActor')
        self.assertIsNone(decomp_view.function_text('A0F', 0x12345678))

    def test_address_named_main_function_and_asm_only_function(self):
        self.assertIn('f_UpdateCurrentAreaTilemapLayer(', matching_sources.function_text('MAIN', 0x8001CAC0))
        self.assertIn('f_DrawAreaEffect04(', matching_sources.function_text('A07', 0x80114ADC))
        self.assertIsNone(matching_sources.function_text('A04', 0x8013F418))

    @unittest.skipUnless(GHIDRA.is_file(), 'decompiler export required')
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

    def test_parser_reads_old_style_parameters_and_skips_labels(self):
        text = '''s32 prototype();
s32 near(a, b) u8 *a; u8 *b; { return 0; }
void below(a)
    u8 *a;
{
again:
    if (a) { goto again; }
done:
    if (a) { return; }
}
void after(void) { return; }
'''
        self.assertEqual([name for name, _ in matching_sources.definitions(text)], ['near', 'below', 'after'])
        self.assertIn('f_UpdateDoorEnterHint(actor)', matching_sources.function_text('A02', 0x801169D8))

    def test_handler_text_ignores_ghidra_precedence_and_finds_main(self):
        text = matching_sources.handler_text('A02', 0x80122030)
        self.assertIn('// 2Tombi2Decomp', text)
        self.assertIn('src/a02/a02.c', text)
        self.assertIn('f_UpdateCurrentAreaTilemapLayer(', matching_sources.handler_text('A02', 0x8001CAC0))
        self.assertIsNone(matching_sources.handler_text('A04', 0x8013F418))

    def test_handler_text_translates_another_build(self):
        build = game_build.Build.__new__(game_build.Build)
        build.overlay_base = 0x80109D84
        with (
            patch.object(game_build.Build, 'us', lambda self, at, image: at - 0x100),
            patch.object(game_build, 'current', return_value=build),
        ):
            self.assertEqual(
                matching_sources.handler_text('A02', 0x80122130),
                matching_sources.function_text('A02', 0x80122030),
            )

    @unittest.skipUnless(GHIDRA.is_file(), 'decompiler export required')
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
