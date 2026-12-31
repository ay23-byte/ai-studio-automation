import os
import unittest
from unittest.mock import patch

from core.voice import _english_spoken_forms
from src.narration_phrase_qa import score


class DocumentaryIdentifiers(unittest.TestCase):
    def check(self, expected, heard, status="PASS"):
        row = score(expected, heard, language="english")
        self.assertEqual(row["status"], status, row["edits"])
        self.assertEqual(row["observed_transcript"], heard)
        self.assertEqual(row["expected_transcript"], expected)

    def test_launch(self):
        line = "Since its nineteen-ninety launch on S T S-thirty-one, the Hubble Space Telescope remained in operation."
        heard = "Since its 1990 launch on STS-31, the Hubble Space Telescope remained in operation."
        self.check(line, heard)
        self.check(line, heard.replace("31", "32"), "REVIEW")
        self.check(line, heard.replace("STS", "ST"), "REVIEW")

    def test_common_noun(self):
        self.check("role of the shepherd", "role of the Shepard")
        self.check("Alan Shepherd", "Alan Shepard", "REVIEW")

    @patch.dict(os.environ, TTS_ENGLISH_SPOKEN_FORMS="1", TTS_ACRONYM_LETTER_SPELLING="1")
    def test_catalogue(self):
        line = "The supernova 2023ONO within the galaxy ESO 480-G11 allows scientists to study stars."
        spoken = _english_spoken_forms(line)
        self.assertIn("O N O", spoken)
        self.assertIn("E S O four hundred and eighty G eleven", spoken)
        self.assertEqual(spoken, _english_spoken_forms(line.replace("2023ONO", "2023ono")))
        self.assertEqual(_english_spoken_forms("supernova 2023 in space"), "supernova twenty twenty-three in space")
        self.check(spoken, spoken)
        self.check(spoken, line.replace("2023ONO", "2023 ONO").replace("ESO", "E S O").replace("G11", "G 11"))
        self.check(spoken, line)
        self.check(spoken, line.replace("ESO 480-G11", "ESO480G11"))
        for before, after in [("G11", "D11"), ("G11", "G12"), ("480", "481"),
                              ("ESO 480-G11", "SO480D11"), ("ONO", " Anno")]:
            self.check(spoken, line.replace(before, after), "REVIEW")
