import unittest
from unittest.mock import patch
from src.code_video_word_cues import edge_word_events, word_cues
from src.code_video_runner import build


def scene():
    return dict(kind="text", title="Physics", labels=["Energy"], values=[1], seconds=2)


class WordCueTests(unittest.TestCase):
    def test_edge_ticks(self):
        events = [{"type": "audio", "data": b"x"},
                  {"type": "WordBoundary", "offset": 2500000,
                   "duration": 5000000, "text": "ऊर्जा"}]
        self.assertEqual(edge_word_events(events),
                         [{"start": .25, "end": .75, "text": "ऊर्जा"}])
        with self.assertRaises(ValueError):
            edge_word_events(events[:1])

    def test_observed_scene_boundaries(self):
        words = [{"start": .2, "end": .8, "text": "Energy"},
                 {"start": 1.1, "end": 1.4, "text": "moves"},
                 {"start": 2.2, "end": 2.8, "text": "तरंग"}]
        expected = [{"start": 0, "end": 2.2}, {"start": 2.2, "end": 4}]
        self.assertEqual(word_cues([scene(), scene()], 4, words, [2, 1]), expected)
        with patch("src.code_video_runner.probe_streams", return_value={"has_audio": True, "duration_seconds": 4}), patch("src.code_video_runner.assemble") as assemble:
            scenes = [scene(), scene()]
            build("Energy moves तरंग", "audio.wav", "out.mp4", "cache",
                  timed_scenes={"scenes": scenes, "words": words, "scene_word_counts": [2, 1]})
            assemble.assert_called_once_with(scenes, "audio.wav", "out.mp4", "cache", vertical=False, cues=expected)

    def test_invalid_groups_and_overlaps(self):
        words = [{"start": 0, "end": 1, "text": "one"},
                 {"start": 2, "end": 3, "text": "two"}]
        for counts in ([1, 2], [0, 2], [True, 1]):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                word_cues([scene(), scene()], 4, words, counts)
        words[1]["start"] = .5
        with self.assertRaises(ValueError):
            word_cues([scene(), scene()], 4, words, [1, 1])
