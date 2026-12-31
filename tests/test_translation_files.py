"""The text export in every format, the review marks and the glossary."""

import os
import tempfile
import unittest

from formats.text import translation_io as tio
from game import glossary

RECORDS = [
    {"id": "txtd:00078A08:1:0", "source": "{$PINK}Hello,\n\n\"Tomba\"!\n", "text": "{$PINK}Cześć;\n\n\"Tomba\"!\n",
     "file": "04/13 A.TXTD", "name": "Zippo", "status": "review"},
    {"id": "txt2:000081D4:5", "source": "a\\n\tb", "text": "ż\\n\tb", "status": ""},
    {"id": "sop:000058", "source": "Same", "text": "Same", "status": ""},
]


class Formats(unittest.TestCase):
    def through(self, name, change=lambda raw: raw):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, name)
            tio.dump(RECORDS, path, "us-retail")
            with open(path, encoding="utf-8", newline="") as f:
                raw = change(f.read())
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(raw)
            return tio.load(path)

    def test_every_format_gives_the_texts_back(self):
        for name in ("a.json", "a.csv", "a.txt"):
            with self.subTest(name):
                _meta, records = self.through(name)
                self.assertEqual([(r["id"], r["text"]) for r in records], [(r["id"], r["text"]) for r in RECORDS])
        meta, records = self.through("a.po")
        self.assertEqual(meta["build"], "us-retail")
        self.assertEqual([(r["id"], r["text"]) for r in records], [(r["id"], r["text"]) for r in RECORDS[:2]])

    def test_the_review_mark_is_kept(self):
        for name in ("a.json", "a.csv", "a.po"):
            _meta, records = self.through(name)
            self.assertEqual([r["status"] for r in records][:2], ["review", ""], name)

    def test_a_table_from_a_spreadsheet_with_other_separators(self):
        import csv
        import io

        def european(raw):
            rows = list(csv.reader(io.StringIO(raw.lstrip("\ufeff"), newline="")))
            out = io.StringIO(newline="")
            csv.writer(out, delimiter=";").writerows(rows)
            return out.getvalue()

        _meta, records = self.through("a.csv", european)
        self.assertEqual([r["text"] for r in records], [r["text"] for r in RECORDS])

    def test_an_empty_translation_is_skipped(self):
        _meta, records = self.through("a.csv", lambda raw: raw.replace(",Same,Same,", ",Same,,"))
        self.assertEqual(len(records), 2)

    def test_the_original_line_comes_from_the_disc(self):
        records = tio.set_sources([{"id": "sop:1", "text": "b"}, {"id": "sop:2", "text": "c"}], [{"id": "sop:1", "text": "a"}])
        self.assertEqual([r["source"] for r in records], ["a", ""])


class JapaneseLetters(unittest.TestCase):
    def test_only_txt2_files_are_limited_to_the_small_font(self):
        from formats.text import translation
        from gui.main_window.text import TextMixin

        class Window(TextMixin):
            def _text_files(self):
                return [{"address": 16, "kind": "TXT1"}, {"address": 32, "kind": "TXT2"}]

        before = translation.build()
        self.addCleanup(translation.use_build, before)
        translation.use_build("jp-retail")
        found = Window()._import_alphabet_check({"txt2": {(16, 0): "\u79fb\u52d5", (32, 0): "\u79fb"}})
        self.assertEqual(found, (["\u79fb"], []))


class Glossary(unittest.TestCase):
    TERMS = [["Fire Pig", "Ognist; Świnia Ognia", ""], ["Bell", "", ""]]

    def test_a_missing_word_is_found(self):
        self.assertEqual(glossary.missing(self.TERMS, "The fire\npig!", "Świnia!"), [("Fire Pig", "Ognist; Świnia Ognia")])

    def test_any_form_is_enough(self):
        self.assertEqual(glossary.missing(self.TERMS, "The Fire Pig", "Ognistej Świni"), [])
        self.assertEqual(glossary.missing(self.TERMS, "The Fire Pig", "świnia\nognia"), [])

    def test_untranslated_and_other_words_are_left_alone(self):
        self.assertEqual(glossary.missing(self.TERMS, "Fire Pig", "Fire Pig"), [])
        self.assertEqual(glossary.missing(self.TERMS, "Fire Pigs Bell", "x"), [])


if __name__ == "__main__":
    unittest.main()
