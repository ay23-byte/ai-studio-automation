import unittest
from src.code_video_remotion import composition_props


class WordPropsTests(unittest.TestCase):
    def setUp(self):
        self.scene = dict(kind="text", title="Physics", labels=["Energy"], values=[1], seconds=2)

    def test_frames_and_unicode(self):
        words = [{"start": .25, "end": .75, "text": "ऊर्जा"},
                 {"start": .75, "end": 1.5, "text": "Energy"}]
        self.assertEqual(composition_props(self.scene, words=words)["words"], [
            {"startFrame": 6, "endFrame": 18, "text": "ऊर्जा"},
            {"startFrame": 18, "endFrame": 36, "text": "Energy"}])
        self.assertNotIn("words", composition_props(self.scene))

    def test_reject_invalid_timing(self):
        for words in ([{"start": 0, "end": 3, "text": "Energy"}],
                      [{"start": 0, "end": 1, "text": "A"}, {"start": .5, "end": 1.5, "text": "B"}],
                      [{"start": float("nan"), "end": 1, "text": "A"}],
                      [{"start": 0, "end": 1, "text": ""}]):
            with self.subTest(words=words), self.assertRaises(ValueError):
                composition_props(self.scene, words=words)
