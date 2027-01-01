"""Batch B2 wiring: deterministic English spoken forms reach the synthesis input only."""
import os
import unittest
from unittest.mock import patch

from core import voice


class EnglishSpokenFormsTests(unittest.TestCase):
    def test_off_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(voice._english_spoken_forms("In 1905 it hit 1,000 units (12%)."),
                             "In 1905 it hit 1,000 units (12%).")

    def test_opt_in_spoken_forms(self):
        env = {"TTS_ENGLISH_SPOKEN_FORMS": "1"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                voice._english_spoken_forms("In 1905 it hit 1,000 units (12%)."),
                "In nineteen oh five it hit one thousand units (twelve percent).")

    def test_chatterbox_spoken_text_english_branch(self):
        with patch.dict(os.environ, {"TTS_ENGLISH_SPOKEN_FORMS": "1"}, clear=True):
            self.assertEqual(voice._chatterbox_spoken_text("3.5 percent of 84", "en"),
                             "three point five percent of eighty-four")

    def test_chatterbox_spoken_text_hindi_branch_untouched(self):
        with patch.dict(os.environ, {"TTS_ENGLISH_SPOKEN_FORMS": "1"}, clear=True):
            # Devanagari phrases take the Hindi loanword path, never the
            # English number words (Hindi digits are the qualified path).
            self.assertEqual(voice._chatterbox_spoken_text("यह 84 है।", "hi"),
                             voice._chatterbox_spoken_text("यह 84 है।", "hi"))
            self.assertIn("84", voice._chatterbox_spoken_text("यह 84 है।", "hi"))

    def test_cache_signature_tracks_spoken_forms(self):
        with patch.dict(os.environ, {}, clear=True):
            off = voice._chatterbox_phrase_signature("84 cycles", "english")
        with patch.dict(os.environ, {"TTS_ENGLISH_SPOKEN_FORMS": "1"}, clear=True):
            on = voice._chatterbox_phrase_signature("84 cycles", "english")
            # A phrase with no digits is unaffected by the policy.
            plain_on = voice._chatterbox_phrase_signature("Light moves.", "english")
        with patch.dict(os.environ, {}, clear=True):
            plain_off = voice._chatterbox_phrase_signature("Light moves.", "english")
        self.assertNotEqual(on, off)
        self.assertEqual(plain_on, plain_off)

    def test_ambiguity_is_left_as_written(self):
        with patch.dict(os.environ, {"TTS_ENGLISH_SPOKEN_FORMS": "1"}, clear=True):
            # Tokens attached to letters and non-thousands grouping are gaps,
            # not guesses: they pass through unchanged.
            self.assertEqual(voice._english_spoken_forms("5G rollout on 1,00,000 lines"),
                             "5G rollout on 1,00,000 lines")


class AcronymLetterSpellingTests(unittest.TestCase):
    """Curated acronyms are delivered letter-by-letter (run 51581237334: STS realized 'stets')."""

    def test_off_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(voice._expand_script_acronyms("The STS-31 mission."), "The STS-31 mission.")

    def test_opt_in_expands_only_curated_acronyms(self):
        env = {"TTS_ACRONYM_LETTER_SPELLING": "1"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(voice._expand_script_acronyms("The STS-31 mission."), "The S T S-31 mission.")
            # Word-pronounced acronyms are never spelled out.
            self.assertEqual(voice._expand_script_acronyms("NASA launched."), "NASA launched.")

    def test_expansion_flows_through_spoken_forms_hook(self):
        with patch.dict(os.environ, {"TTS_ENGLISH_SPOKEN_FORMS": "1",
                                     "TTS_ACRONYM_LETTER_SPELLING": "1"}, clear=True):
            self.assertEqual(voice._chatterbox_spoken_text("In 1905, STS launched.", "en"),
                             "In nineteen oh five, S T S launched.")

    def test_cache_signature_tracks_acronym_policy(self):
        with patch.dict(os.environ, {}, clear=True):
            off = voice._chatterbox_phrase_signature("STS flew.", "english")
        with patch.dict(os.environ, {"TTS_ENGLISH_SPOKEN_FORMS": "1",
                                     "TTS_ACRONYM_LETTER_SPELLING": "1"}, clear=True):
            on = voice._chatterbox_phrase_signature("STS flew.", "english")
        self.assertNotEqual(on, off)
