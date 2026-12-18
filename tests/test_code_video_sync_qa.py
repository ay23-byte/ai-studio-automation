import unittest
from src.code_video_sync_qa import compare, tokens


class SyncQATests(unittest.TestCase):
    def setUp(self):
        self.words = [{"start": .1, "end": .5, "text": "Energy"},
                      {"start": .6, "end": 1.0, "text": "ऊर्जा"}]
        self.ocr = [{"timestamp": .3, "text": "Energy"},
                    {"timestamp": .8, "text": "ऊर्जा"}]

    def test_multilingual_normalization(self):
        self.assertEqual(tokens("ENERGY, ऊर्जा।"), ["energy", "ऊर्जा"])
        result = compare(self.words, self.words, self.ocr, language="hinglish")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["word_error_rate"], 0)
        self.assertFalse(result["visual_highlight_onset_verified"])

    def test_wrong_word_and_missing_visual(self):
        wrong = [dict(self.words[0]), dict(self.words[1], text="तरंग")]
        report = compare(self.words, wrong, [], language="hinglish")
        self.assertEqual(report["status"], "REVIEW")
        self.assertEqual(report["word_error_rate"], .5)
        self.assertEqual(report["visual_word_presence_fraction"], 0)

    def test_temporal_shift(self):
        shifted = [dict(w, start=w["start"]+.4, end=w["end"]+.4) for w in self.words]
        report = compare(self.words, shifted, self.ocr, language="hinglish")
        self.assertEqual(report["status"], "REVIEW")
        self.assertAlmostEqual(report["max_word_boundary_error_seconds"], .4)

    def test_insertion_and_deletion(self):
        inserted = self.words + [{"start": 1.1, "end": 1.4, "text": "extra"}]
        self.assertEqual(compare(self.words, inserted, self.ocr, language="hinglish")["word_error_rate"], .5)
        self.assertEqual(compare(self.words, self.words[:1], self.ocr, language="hinglish")["word_error_rate"], .5)

    def test_empty_and_invalid_timing(self):
        with self.assertRaises(ValueError):
            compare(self.words, [], self.ocr, language="hindi")
        with self.assertRaises(ValueError):
            compare(self.words, [dict(self.words[0], start=float("nan"))], self.ocr, language="english")
