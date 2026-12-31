"""Translated titles should match without changing historical upload keys."""
import unittest
from pathlib import Path
import tempfile

from core import dedupe


class CrossLanguageDedupeTests(unittest.TestCase):
    def test_previous_ledger_matches_translations(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            ledger = dedupe.Ledger(Path(root) / "ledger.json")
            ledger.entries = [{"kind": "shorts", "title": "Why does the moon shine?",
                               "key": "historical-key"}]
            ledger.save()
            for title in ("चाँद क्यों चमकता है?", "चांद क्यों चमकता है।", "Chand kyun chamakta hai?",
                          "Moon क्यों चमकता है?"):
                with self.subTest(title=title):
                    hit = dedupe.find_duplicate("shorts", title, ledger=dedupe.Ledger(ledger.path))
                    self.assertIsNotNone(hit)
                    self.assertEqual(hit["entry"]["key"], "historical-key")

    def test_distinct_concepts_stay_separate(self) -> None:
        for title in ("चाँद पर पानी", "सूर्य क्यों चमकता है", "चाँद क्यों नहीं चमकता है"):
            self.assertFalse(dedupe.is_same_subject("Why does the moon shine", title))
        self.assertFalse(dedupe.is_same_subject("India budget 2026", "भारत का बजट २०२७"))

    def test_multiple_domains(self) -> None:
        for source, translated in [("India budget 2026", "भारत का बजट २०२६"),
                                   ("Why is the sky blue", "आसमान नीला क्यों है"),
                                   ("Solar eclipse", "सूर्य ग्रहण"),
                                   ("Water on Mars", "मंगल पर पानी")]:
            with self.subTest(title=translated):
                self.assertTrue(dedupe.is_same_subject(source, translated))
                self.assertTrue(dedupe.is_same_subject(translated, source))
