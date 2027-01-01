"""Tests for narration-driven element events (explains-not-decorates contract)."""
import unittest

from src.narration_visual_events import (
    declared_label_events,
    resolve_event_onsets,
    validate_events,
)


class DeclaredLabelEventTests(unittest.TestCase):
    def test_binds_each_spoken_label_to_its_narrated_word(self):
        scene = {"kind": "bars", "labels": ["Energy", "तरंग"], "values": [2, 4]}
        events = declared_label_events(scene, "Energy flows through the system as तरंग travels.")
        self.assertEqual(events, [{"label": "Energy", "word_index": 0},
                                  {"label": "तरंग", "word_index": 6}])

    def test_unspoken_label_declares_no_event(self):
        scene = {"kind": "bars", "labels": ["Energy", "Momentum"], "values": [2, 4]}
        events = declared_label_events(scene, "Energy rises while the wave travels.")
        self.assertEqual(events, [{"label": "Energy", "word_index": 0}])

    def test_case_and_punctuation_insensitive_binding(self):
        scene = {"kind": "timeline", "labels": ["1920", "Reform"], "values": [1, 2]}
        events = declared_label_events(scene, "In 1920, the great reform began.")
        self.assertEqual([row["label"] for row in events], ["1920", "Reform"])
        self.assertEqual(events[0]["word_index"], 1)

    def test_input_validation(self):
        with self.assertRaises(ValueError):
            declared_label_events({"labels": []}, "text")
        with self.assertRaises(ValueError):
            declared_label_events({"labels": ["A", "A"]}, "A")
        with self.assertRaises(ValueError):
            declared_label_events({"labels": ["A"]}, "")
        with self.assertRaises(ValueError):
            declared_label_events({"labels": ["A"]}, " ".join(["word"] * 601))

    def test_validate_events_rejects_nondeclarative_content(self):
        with self.assertRaises(ValueError):
            validate_events([{"label": "A", "word_index": 0, "code": "import os"}])
        with self.assertRaises(ValueError):
            validate_events([{"label": "A", "word_index": "0"}])
        with self.assertRaises(ValueError):
            validate_events([{"label": "A", "word_index": 0},
                             {"label": "A", "word_index": 0}])
        self.assertEqual(validate_events([{"label": "A", "word_index": 3}]),
                         [{"label": "A", "word_index": 3}])

    def test_resolve_event_onsets_attaches_word_times(self):
        words = [{"start": 0.25, "end": 0.75, "text": "Energy"},
                 {"start": 1.0, "end": 1.75, "text": "तरंग"}]
        resolved = resolve_event_onsets(
            [{"label": "तरंग", "word_index": 1}, {"label": "Energy", "word_index": 0}], words)
        self.assertEqual([row["label"] for row in resolved], ["Energy", "तरंग"])
        self.assertEqual(resolved[0]["onset"], 0.25)
        self.assertEqual(resolved[1]["onset"], 1.0)
        with self.assertRaises(ValueError):
            resolve_event_onsets([{"label": "Energy", "word_index": 5}], words)


if __name__ == "__main__":
    unittest.main()
