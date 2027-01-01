"""Regression from news run 53199090515. Keep real verb changes under review."""
import unittest

from src.narration_phrase_qa import score
from src.narration_phrase_repair import _repeated_position
from src.narration_production_gate import _focus_parts


class NewsNarrationFocusTests(unittest.TestCase):
    source = "Hospital expansion and specialised care lead growth."

    def test_spelling_alone_does_not_trigger_repair(self) -> None:
        us = self.source.replace("specialised", "specialized")
        for reference, heard in ((self.source, us), (us, self.source)):
            with self.subTest(reference=reference):
                self.assertEqual(score(reference, heard, language="hinglish")["status"], "PASS")

    def test_recurrent_verb_change_is_the_repair_target(self) -> None:
        heard = "Hospital expansion and specialized care-led growth."
        row = score(self.source, heard, language="hinglish")
        self.assertEqual(row["status"], "REVIEW")
        attempts = [{"qa": {"phrases": [row]}} for _ in range(2)]
        position = _repeated_position(attempts)
        self.assertEqual(position, 5)
        parts = _focus_parts(self.source, position)
        self.assertEqual(parts[1], "lead")
        self.assertEqual(" ".join(parts), self.source)
        self.assertEqual(row["expected_transcript"], self.source)
        self.assertEqual(row["observed_transcript"], heard)

    def test_distinct_words_still_require_review(self) -> None:
        for word in ("specialist", "specialize", "unspecialized"):
            with self.subTest(word=word):
                self.assertNotEqual(score(self.source, self.source.replace("specialised", word),
                                          language="hinglish")["status"], "PASS")
