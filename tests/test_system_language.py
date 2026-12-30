import unittest
from unittest import mock

from gui import i18n


class SystemLanguage(unittest.TestCase):
    def test_first_translated_language_is_used(self):
        self.assertEqual(i18n.system_language(["pl-PL", "pl", "en-US"]), "pl")
        self.assertEqual(i18n.system_language(["nb-NO", "de_DE"]), "de")
        self.assertEqual(i18n.system_language(["zh-Hans-CN"]), "zh")

    def test_english_without_a_translation(self):
        self.assertEqual(i18n.system_language(["nb-NO"]), "en")
        self.assertEqual(i18n.system_language([]), "en")

    def test_the_chosen_language_comes_first(self):
        settings = mock.Mock()
        with (
            mock.patch.object(i18n, "_settings", return_value=settings),
            mock.patch.object(i18n, "system_language", return_value="pl"),
        ):
            settings.value.return_value = "en"
            self.assertEqual(i18n.saved_language(), "en")
            settings.value.return_value = None
            self.assertEqual(i18n.saved_language(), "pl")


if __name__ == "__main__":
    unittest.main()
