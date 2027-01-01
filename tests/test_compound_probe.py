from unittest import TestCase

from src.narration_phrase_qa import score


class CompoundProbeTests(TestCase):
    def test_drop_and_wrong_value_are_rejected(self):
        from tools.compound_speech_probe import AUTHORED, cases
        texts = cases()
        self.assertEqual(texts["baseline"], AUTHORED)
        self.assertIn("one thirty three", texts["candidate"])
        self.assertEqual(score(AUTHORED, texts["candidate"], language="english")["status"], "PASS")
        for key in ("dropped", "changed"):
            self.assertNotEqual(score(AUTHORED, texts[key], language="english")["status"], "PASS")

    def test_no_qualification_on_injected_recognizer_or_false_positive(self):
        from tools.compound_speech_probe import qualifies
        good = dict(status="PASS", engine="local_faster_whisper", phrases=[dict(status="PASS")])
        bad = dict(status="REVIEW", engine="local_faster_whisper", phrases=[dict(status="REVIEW")])
        self.assertTrue(qualifies(good, bad, bad))
        self.assertFalse(qualifies(good, good, bad))
        self.assertFalse(qualifies(good, bad, good))
        self.assertFalse(qualifies(good | {"engine": "mock"}, bad, bad))
        self.assertFalse(qualifies(good, bad, bad | {"phrases": []}))
