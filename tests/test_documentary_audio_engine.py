import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.documentary_audio_engine import (
    chapter_music_cue_plan,
    validate_narration_contract,
)


def synthesis_report(engine="chatterbox", **overrides):
    report = {
        "requested_engine": engine,
        "actual_engine": engine,
        "fallback_reason": None,
        "voice_changed": False,
        "chunk_count": 2,
        "assembled_duration_seconds": 8.0,
        "speech_seconds": 7.0,
        "words": 16,
        "voice": "Chatterbox multilingual",
        "language": "hinglish",
        "chatterbox_phrase_languages": ["hi", "en"] if engine == "chatterbox" else [],
    }
    report.update(overrides)
    return report


class DocumentaryAudioEngineTests(unittest.TestCase):
    def test_chatterbox_narration_contract_passes_with_complete_timing(self):
        timings = [(0.0, 3.0, "भारत की कहानी शुरू होती है।"),
                   (3.2, 7.0, "The science changes everything.")]
        result = validate_narration_contract(synthesis_report(), timings, language="hinglish")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["provider"], "chatterbox")
        self.assertEqual(result["naturalness_assessment"], "not_automated")
        self.assertTrue(result["human_listening_review_required"])

    def test_edge_and_robotic_fallback_are_rejected(self):
        timings = [(0.0, 3.0, "First phrase."), (3.2, 7.0, "Second phrase.")]
        for engine in ("edge", "espeak-ng"):
            with self.subTest(engine=engine):
                result = validate_narration_contract(synthesis_report(engine), timings)
                self.assertEqual(result["status"], "FAIL")
                self.assertTrue(any("Disallowed" in item for item in result["issues"]))

    def test_provider_fallback_is_rejected_even_if_chatterbox_was_requested(self):
        report = synthesis_report(fallback_reason="Chatterbox failed; trying Edge")
        report["actual_engine"] = "edge"
        result = validate_narration_contract(report, [(0, 3, "one"), (3, 7, "two")])
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("fallback" in item.lower() for item in result["issues"]))

    def test_duplicate_adjacent_phrases_and_overlapping_timings_fail(self):
        timings = [(0, 3, "Repeat this phrase."), (2.5, 6, "Repeat this phrase.")]
        result = validate_narration_contract(synthesis_report(), timings)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("Duplicate" in item for item in result["issues"]))
        self.assertTrue(any("overlaps" in item for item in result["issues"]))

    def test_shot_level_timeline_is_grouped_into_one_cue_per_chapter(self):
        shots = [
            {"title": "Chapter one", "narration": "Opening evidence", "_chapter_index": 0, "_dur": 12.0},
            {"title": "Chapter one", "narration": "Further explanation", "_chapter_index": 0, "_dur": 18.0},
            {"title": "Chapter two", "narration": "Historical context", "_chapter_index": 1, "_dur": 30.0},
        ]
        cues = chapter_music_cue_plan(shots, 60.0)
        self.assertEqual(len(cues), 2)
        self.assertEqual([cue["duration_seconds"] for cue in cues], [30.0, 30.0])
        self.assertIn("Further explanation", cues[0]["topic_text"])

    def test_chapter_music_plan_is_topic_aware_and_includes_credits_tail(self):
        sections = [
            {"title": "Space science", "narration": "A new discovery in quantum physics.", "_dur": 60.0},
            {"title": "Historical consequences", "narration": "War and conflict changed the region.", "_dur": 90.0},
        ]
        cues = chapter_music_cue_plan(sections, 151.5)
        self.assertEqual([cue["mood"] for cue in cues], ["discovery", "investigative"])
        self.assertEqual(cues[-1]["credits_tail_seconds"], 1.5)
        self.assertEqual(cues[-1]["end_seconds"], 151.5)
        self.assertEqual(cues[0]["music_source"], "original_synthesised_instrumental")


if __name__ == "__main__":
    unittest.main()
