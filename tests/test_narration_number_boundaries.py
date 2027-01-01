"""D-01: punctuation separates values, even when their words could form a year."""
import unittest

from src.narration_phrase_qa import score, spoken_number_span


class NumberBoundaryTests(unittest.TestCase):
    def test_separate_values_never_pass_as_one(self) -> None:
        for language, words, digits, wrong in [
            ("english", "twenty, one", "20, 1", "21"),
            ("english", "one, thirty", "1, 30", "130"),
            ("english", "one hundred; two", "100; 2", "102"),
            ("english", "thirteen, three", "13, 3", "133"),
            ("hindi", "एक सौ। दो", "100। 2", "102"),
            ("hinglish", "one hundred, two", "100, 2", "102"),
        ]:
            for left, right, status in [
                (words, digits, "PASS"), (digits, words, "PASS"),
                (words, wrong, "REVIEW"), (wrong, words, "REVIEW"),
                (wrong, digits, "REVIEW"),
            ]:
                with self.subTest(left=left, right=right):
                    self.assertEqual(score(left, right, language=language)["status"], status)

    def test_compounds_and_grouping_survive(self) -> None:
        for words, digits in [
            ("twenty-one", "21"), ("seventeen thousand", "17,000"),
            ("fifteen, nineteen forty-five", "15, 1945"),
            ("one hundred and two", "102"), ("minus two point five", "-2.5"),
            ("cesium-133", "cesium-13-3"),
        ]:
            with self.subTest(words=words):
                self.assertEqual(score(words, digits, language="english")["status"], "PASS")

    def test_span_excludes_next_value(self) -> None:
        self.assertEqual(spoken_number_span("one hundred, twenty one", "english")[0], 2)
