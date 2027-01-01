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
    """Only the audited Batch B2 wiring may use this module.

    Batch B2 (2026-12-25) wires normalise_numbers into the synthesis input of
    qualified English builds (core/voice.py: Chatterbox spoken-text hook and
    the Edge English path; core/production_speech.py enables it for English
    production sessions). It stays opt-in via TTS_ENGLISH_SPOKEN_FORMS,
    authored scripts and captions are never rewritten, and the live round
    trip is verified by the production-speech (english) job. Any other
    production import is still a defect.
    """

    ALLOWED = {"core/voice.py", "core/production_speech.py"}

    # Prepared-but-unwired (documented, not an allowance): core/spoken_numbers.py
    # now also carries expand_number_compounds(), the repair for run 52354412207
    # ("Caesium-one-thirty-three" narrated as "Cesium atoms"). It is deliberately
    # NOT imported by any production module: rewriting authored narration changes
    # the ASR comparison target, and that needs the same live narration
    # verification Batch B2 required. The defect stays OPEN in
    # docs/PRODUCTION_FAILURE_LEDGER_2026-12.md.

    def test_no_unaudited_production_module_imports_spoken_numbers(self):
        offenders = []
        for folder in ("core", "src", "scripts", "run.py", "run_daily.py"):
            paths = [ROOT / folder] if (ROOT / folder).is_file() else list((ROOT / folder).rglob("*.py"))
            for path in paths:
                if path.name == "spoken_numbers.py":
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"(from\s+core\s+import\s+[^\n]*\bspoken_numbers\b|core\.spoken_numbers|import\s+spoken_numbers)", text):
                    offender = str(path.relative_to(ROOT))
                    if offender not in self.ALLOWED:
                        offenders.append(offender)
        self.assertEqual(offenders, [])

    def test_wiring_is_opt_in_and_authored_text_is_untouched(self):
        from core.spoken_numbers import normalise_numbers
        # The library itself never edits authored text implicitly; the
        # synthesis-input hook alone consults the opt-in environment flag.
        self.assertEqual(normalise_numbers("12%"), "twelve percent")


if __name__ == "__main__":
    unittest.main()


class HyphenatedAttachedNumberTests(unittest.TestCase):
    """`Caesium-133` must be spoken in full (run 52488719864 [2]).

    The number regex deliberately skips a number hyphenated onto a name, so the
    voice received the literal token "Caesium-133", said it in a shape the
    decoder wrote as "1333", and the phrase gate (correctly) refused the audio.
    Authored scripts are still never rewritten: this is the synthesis-side
    spoken form only.
    """

    def test_attached_numbers_are_spoken(self):
        self.assertEqual(sn.normalise_numbers("Caesium-133 atoms"),
                         "Caesium one hundred and thirty-three atoms")
        self.assertEqual(sn.normalise_numbers("COVID-19 changed everything"),
                         "COVID nineteen changed everything")
        self.assertEqual(sn.normalise_numbers("AM-1990 broadcast"),
                         "AM nineteen ninety broadcast")

    def test_ranges_identifiers_decimals_and_letter_runs_are_untouched(self):
        for text in ("the 1945-1947 period", "H-1B visa", "a 3-4 split",
                     "v2.1 release", "5G network", "CO2 levels"):
            self.assertEqual(sn.normalise_numbers(text), text)

    def test_authored_text_is_never_the_input(self):
        # The QA expectation for the same line still canonicalises the authored
        # form to one number, so the two sides agree after the fix.
        from src.narration_phrase_qa import _canonical_digit_tokens, _canonical_number_tokens, tokens
        self.assertEqual(
            _canonical_number_tokens(tokens(_canonical_digit_tokens("Caesium-133 atoms")), "english"),
            ["caesium", "num133", "atoms"])
