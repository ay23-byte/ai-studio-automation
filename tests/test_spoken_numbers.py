"""Deterministic spoken forms for numbers (Batch B). The module must stay unwired until live verification."""
import pathlib
import re
import unittest

from core import spoken_numbers as sn

ROOT = pathlib.Path(__file__).resolve().parents[1]


class CardinalTests(unittest.TestCase):
    def test_small_and_compound_values(self):
        self.assertEqual(sn.cardinal(0), "zero")
        self.assertEqual(sn.cardinal(7), "seven")
        self.assertEqual(sn.cardinal(19), "nineteen")
        self.assertEqual(sn.cardinal(42), "forty-two")
        self.assertEqual(sn.cardinal(100), "one hundred")
        self.assertEqual(sn.cardinal(115), "one hundred and fifteen")
        self.assertEqual(sn.cardinal(1000), "one thousand")
        self.assertEqual(sn.cardinal(1200), "one thousand two hundred")
        self.assertEqual(sn.cardinal(-7), "minus seven")

    def test_large_values_and_bounds(self):
        self.assertEqual(sn.cardinal(1_000_000), "one million")
        self.assertEqual(sn.cardinal(sn.MAX_VALUE),
                         "nine hundred and ninety-nine trillion nine hundred and ninety-nine billion "
                         "nine hundred and ninety-nine million nine hundred and ninety-nine thousand "
                         "nine hundred and ninety-nine")
        with self.assertRaises(ValueError):
            sn.cardinal(sn.MAX_VALUE + 1)

    def test_rejects_non_integers(self):
        with self.assertRaises(TypeError):
            sn.cardinal(True)
        with self.assertRaises(TypeError):
            sn.cardinal(3.5)


class YearTests(unittest.TestCase):
    def test_years_are_spoken_as_pairs(self):
        self.assertEqual(sn.year(2026), "twenty twenty-six")
        self.assertEqual(sn.year(2010), "twenty ten")
        self.assertEqual(sn.year(1905), "nineteen oh five")
        self.assertEqual(sn.year(1900), "nineteen hundred")
        self.assertEqual(sn.year(1450), "fourteen fifty")
        self.assertEqual(sn.year(1100), "eleven hundred")
        self.assertEqual(sn.year(2000), "two thousand")
        self.assertEqual(sn.year(2001), "two thousand one")

    def test_out_of_range_years_use_cardinal_form(self):
        self.assertEqual(sn.year(999), "nine hundred and ninety-nine")


class NormaliseTests(unittest.TestCase):
    def test_sentence_level_conversion(self):
        self.assertEqual(sn.normalise_numbers("Revenue grew 12% to 1,200 in 2024."),
                         "Revenue grew twelve percent to one thousand two hundred in twenty twenty-four.")

    def test_decimals_and_percentages(self):
        self.assertEqual(sn.normalise_numbers("3.5"), "three point five")
        self.assertEqual(sn.normalise_numbers("10.25%"), "ten point two five percent")
        self.assertEqual(sn.normalise_numbers("(12%)"), "(twelve percent)")

    def test_negative_numbers_in_context(self):
        self.assertEqual(sn.normalise_numbers("from -7 to 3"), "from minus seven to three")

    def test_text_without_numbers_is_unchanged(self):
        text = "No numbers here, only words."
        self.assertEqual(sn.normalise_numbers(text), text)

    def test_alphanumeric_tokens_are_left_alone(self):
        for token in ("5G", "CO2", "v2.1", "x=2026s", "3D"):
            self.assertEqual(sn.normalise_numbers(token), token)

    def test_ranges_and_indian_grouping_are_left_alone(self):
        self.assertEqual(sn.normalise_numbers("2024-2025"), "2024-2025")
        self.assertEqual(sn.normalise_numbers("price 1,00,000"), "price 1,00,000")

    def test_version_like_numbers_are_left_alone(self):
        self.assertEqual(sn.normalise_numbers("1.5.2"), "1.5.2")

    def test_non_string_input_is_rejected(self):
        with self.assertRaises(TypeError):
            sn.normalise_numbers(42)

    def test_idempotent_on_its_own_output(self):
        once = sn.normalise_numbers("Up 12% in 2026 to 1,000.")
        self.assertEqual(sn.normalise_numbers(once), once)


class NotWiredTests(unittest.TestCase):
    """The production path must not use this module until live narration verification is recorded."""

    def test_no_production_module_imports_spoken_numbers(self):
        offenders = []
        for folder in ("core", "src", "scripts", "run.py", "run_daily.py"):
            paths = [ROOT / folder] if (ROOT / folder).is_file() else list((ROOT / folder).rglob("*.py"))
            for path in paths:
                if path.name == "spoken_numbers.py":
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"(from\s+core\s+import\s+[^\n]*\bspoken_numbers\b|core\.spoken_numbers|import\s+spoken_numbers)", text):
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
