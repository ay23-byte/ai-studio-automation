import os
import unittest
from unittest.mock import patch

from core.script_engine import count_longform_narration_words, longform_target_wpm, validate_longform_runtime


class LongformRuntimeGateTests(unittest.TestCase):
    def test_counts_only_section_narration_including_devanagari(self):
        script = {"title": "Ignored title words", "sections": [
            {"title": "Ignored chapter title", "narration": "This is narration."},
            {"narration": "यह एक परीक्षण है।"},
            {"narration": "Research-based evidence matters."},
        ]}
        self.assertEqual(count_longform_narration_words(script), 10)

    def test_accepts_script_at_minimum_runtime_floor_and_records_metrics(self):
        script = {"sections": [{"narration": " ".join(["evidence"] * 1350)}]}
        result = validate_longform_runtime(script, target_minutes=10)
        self.assertEqual(result["narration_word_count"], 1350)
        self.assertEqual(result["runtime_validation"]["minimum_words"], 1350)
        self.assertAlmostEqual(result["estimated_narration_minutes"], 9.0)

    def test_rejects_underlength_script_with_actionable_diagnostic(self):
        script = {"sections": [{"narration": " ".join(["short"] * 1349)}]}
        with self.assertRaisesRegex(ValueError, "1349 spoken words"):
            validate_longform_runtime(script, target_minutes=10)

    def test_default_wpm_matches_measured_chatterbox_delivery(self):
        # Run 47789993998 measured 151.4 WPM at CHATTERBOX_PLAYBACK_SPEED=1.04, i.e. 146 WPM
        # of raw delivery; sizing a 22-minute script for a faster rate made narration 27.4
        # minutes long and the build was refused after it had been spoken.
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(longform_target_wpm(), 152)

    def test_playback_tempo_scales_the_sizing_rate(self):
        with patch.dict(os.environ, {"TTS_ENGINE": "chatterbox", "CHATTERBOX_PLAYBACK_SPEED": "1.00"}, clear=True):
            self.assertEqual(longform_target_wpm(), 146)
        with patch.dict(os.environ, {"TTS_ENGINE": "chatterbox", "CHATTERBOX_PLAYBACK_SPEED": "0.90"}, clear=True):
            self.assertEqual(longform_target_wpm(), 131)
        # A non-Chatterbox engine is not slowed or sped up by the Chatterbox tempo setting.
        with patch.dict(os.environ, {"TTS_ENGINE": "edge", "CHATTERBOX_PLAYBACK_SPEED": "0.90"}, clear=True):
            self.assertEqual(longform_target_wpm(), 150)

    def test_measured_engine_rates_are_used_per_engine(self):
        with patch.dict(os.environ, {"TTS_ENGINE": "nvidia"}, clear=True):
            self.assertEqual(longform_target_wpm(), 185)
        with patch.dict(os.environ, {"TTS_ENGINE": "unmeasured-engine"}, clear=True):
            self.assertEqual(longform_target_wpm(), 146)

    def test_wpm_override_is_supported_and_bounded(self):
        with patch.dict(os.environ, {"LONGFORM_TARGET_WPM": "190"}):
            self.assertEqual(longform_target_wpm(), 190)
        with patch.dict(os.environ, {"LONGFORM_TARGET_WPM": "240"}):
            self.assertEqual(longform_target_wpm(), 200)
        with patch.dict(os.environ, {"LONGFORM_TARGET_WPM": "invalid", "TTS_ENGINE": "edge"}):
            self.assertEqual(longform_target_wpm(), 150)

    def test_rejects_invalid_runtime_configuration(self):
        with self.assertRaises(ValueError):
            validate_longform_runtime({"sections": []}, target_minutes=0)


if __name__ == "__main__":
    unittest.main()
