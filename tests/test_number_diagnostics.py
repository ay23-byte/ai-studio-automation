"""Keep the GS validation and repair diagnostics consistent at the cutoff."""
import unittest

from core.content_qa import (
    over_precise_number_phrases, shorts_language_diagnostics, validate_shorts_script,
)


class NumberDiagnosticTests(unittest.TestCase):
    def test_report_only_the_number_and_a_passing_limit(self) -> None:
        number = "nine point one two three four five"
        line = f"Measure the output at {number} units per second."
        script = {"scenes": [{"say": line}]}
        self.assertEqual(over_precise_number_phrases(line), [number])
        diagnostics = shorts_language_diagnostics(script, "english")
        self.assertIn("7-word spoken number", diagnostics["reasons"][0])
        self.assertIn("at most 6 number words", diagnostics["reasons"][0])
        issues = validate_shorts_script(script, "english")["issues"]
        self.assertTrue(any("7-word number" in item and "at most 6 number words" in item
                            for item in issues), issues)
        self.assertEqual(over_precise_number_phrases(line.replace(" five", "")), [])

    def test_do_not_count_neighbouring_lists_as_one_number(self) -> None:
        self.assertEqual(over_precise_number_phrases(
            "one hundred twenty one, three hundred forty five"), [])
