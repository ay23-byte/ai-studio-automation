import unittest
from src.narration_word_alignment import validate_words


class WordAlignmentTests(unittest.TestCase):
    def test_valid_mixed_script(self):
        records=[{"start":0.1,"end":0.4,"text":"Light"},{"start":0.4,"end":0.9,"text":"प्रकाश"}]
        self.assertEqual(validate_words("Light प्रकाश",records,1),records)

    def test_wrong_words_rejected(self):
        with self.assertRaises(ValueError):
            validate_words("Light moves",[{"start":0,"end":0.5,"text":"Light"}],1)

    def test_invalid_timing_rejected(self):
        for end in (float("nan"),0,2):
            with self.assertRaises(ValueError):
                validate_words("Light",[{"start":0,"end":end,"text":"Light"}],1)

    def test_overlapping_words_rejected(self):
        with self.assertRaises(ValueError):
            validate_words("Light moves",[
                {"start":0,"end":0.6,"text":"Light"},
                {"start":0.5,"end":0.9,"text":"moves"}],1)
