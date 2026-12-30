import unittest

from gui.dialogs.script_search import has_words, longest_line, matches, pattern, replaced


class ScriptSearch(unittest.TestCase):
    def test_a_space_also_matches_a_line_break(self):
        self.assertEqual(len(matches(pattern("the light"), "Block the\nlight")), 1)

    def test_tags_are_not_changed(self):
        self.assertEqual(replaced(pattern("pink"), "{$PINK}Pink pig{$WHITE}", "red"), ("{$PINK}red pig{$WHITE}", 1))

    def test_case_and_whole_words(self):
        text = "Pig pigs PIG"
        self.assertEqual(replaced(pattern("pig", True), text, "x")[1], 1)
        self.assertEqual(replaced(pattern("pig", whole_words=True), text, "x")[1], 2)

    def test_the_new_text_is_not_a_pattern(self):
        self.assertEqual(replaced(pattern("a.b"), "a.b axb", r"\1"), (r"\1 axb", 1))

    def test_filters(self):
        self.assertFalse(has_words("{$PINK}12 !{$FF}"))
        self.assertTrue(has_words("{$PINK}Żaba"))
        self.assertEqual(longest_line("{$PINK}abc\nabcde"), 5)


if __name__ == "__main__":
    unittest.main()
