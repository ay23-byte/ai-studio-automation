import os
import unittest
from unittest.mock import patch

from core.voice import _english_spoken_forms
from src.narration_phrase_qa import score


class DocumentaryIdentifiers(unittest.TestCase):
    def test_spaceflight_terms_require_the_exact_identifier(self):
        with patch.dict(os.environ, {"TTS_ACRONYM_LETTER_SPELLING":"1",
                                     "TTS_ENGLISH_SPOKEN_FORMS":"1"}, clear=True):
            for term, expected, wrong in (("TLI", "T L I", "tie"), ("P52", "P fifty-two", "PIFTY-2"),
                                           ("NIRCam", "N I R C A M", "NERCOM")):
                spoken = _english_spoken_forms(f"Verify {term} again.")
                self.assertEqual(spoken, f"Verify {expected} again.")
                self.assertEqual(score(spoken, f"Verify {term} again.", language="english")["status"], "PASS")
                self.assertEqual(score(spoken, f"Verify {wrong} again.", language="english")["status"], "REVIEW")
            for wrong in ("P53", "B52", "52", "P520", "P five"):
                self.assertNotEqual(score("P fifty-two", wrong, language="english")["status"], "PASS")
            self.assertEqual(_english_spoken_forms("TLIx P52A NASA NIRCamera"), "TLIx P52A NASA NIRCamera")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_english_spoken_forms("NIRCam TLI P52"), "NIRCam TLI P52")
