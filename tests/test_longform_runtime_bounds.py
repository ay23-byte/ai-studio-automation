import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from core.pipeline import measured_runtime_report


class MeasuredDocumentaryRuntimeBoundsTests(unittest.TestCase):
    def test_workflow_budget_matches_measured_pace_for_every_language(self):
        """TTS_ENGINE is fixed to chatterbox for every language, so one
        measured rate must size all of them. The old non-english branch of
        185 WPM (nvidia's rate) over-sized run 49902871065 to 126% of a
        15-minute request — the failure surfaced only AFTER synthesis."""
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/make_longform.yml").read_text()
        match = re.search(r"LONGFORM_TARGET_WPM: ['\"]?(\d+)", workflow)
        self.assertIsNotNone(match)
        # The regex only matches a bare constant: a language ternary would
        # leave the group unfilled and fail above.
        target_wpm = int(match.group(1))
        script = {"runtime_validation": {"target_minutes": 18}}
        english_pace = 3373 / 23.3   # japan trials
        hinglish_pace = 148.3         # run 49902871065
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(measured_runtime_report(script, "word " * 3373, 23.3 * 60)["status"], "FAIL")
        for observed_wpm in (english_pace, hinglish_pace):
            words = 18 * target_wpm
            with patch.dict(os.environ, {}, clear=True):
                projected = measured_runtime_report(script, "word " * words,
                                                    words / observed_wpm * 60)
            self.assertEqual(projected["status"], "PASS",
                             f"sizing {target_wpm} WPM vs observed {observed_wpm:.1f}")
            self.assertGreaterEqual(projected["fraction_of_target"], 0.90)
            self.assertLessEqual(projected["fraction_of_target"], 1.05)
        # A maximum-length draft (pre-synthesis ceiling = target * 1.10)
        # must still fit the measured ceiling for both paces.
        for observed_wpm in (english_pace, hinglish_pace):
            words = 18 * target_wpm * 1.10
            with patch.dict(os.environ, {}, clear=True):
                projected = measured_runtime_report(script, "word " * int(words),
                                                    words / observed_wpm * 60)
            self.assertEqual(projected["status"], "PASS",
                             f"ceiling {target_wpm}x1.10 vs observed {observed_wpm:.1f}")

    def test_narration_within_bounds_passes(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LONGFORM_MIN_MEASURED_RUNTIME_FRACTION", None)
            os.environ.pop("LONGFORM_MAX_MEASURED_RUNTIME_FRACTION", None)
            report = measured_runtime_report(
                {"runtime_validation": {"target_minutes": 18}},
                "word " * 2400,
                18 * 60,
            )
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["maximum_fraction"], 1.10)

    def test_overlong_narration_fails_before_visual_production(self):
        report = measured_runtime_report(
            {"runtime_validation": {"target_minutes": 18}},
            "word " * 2916,
            20.24 * 60,
        )
        self.assertEqual(report["status"], "FAIL")
        self.assertGreater(report["fraction_of_target"], 1.10)
        self.assertIn("over-length documentary", report["issue"])

    def test_underlength_narration_still_fails(self):
        report = measured_runtime_report(
            {"runtime_validation": {"target_minutes": 18}},
            "word " * 1800,
            12 * 60,
        )
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("under-length documentary", report["issue"])

    def test_configured_ceiling_cannot_be_below_floor(self):
        with patch.dict(os.environ, {
            "LONGFORM_MIN_MEASURED_RUNTIME_FRACTION": "0.9",
            "LONGFORM_MAX_MEASURED_RUNTIME_FRACTION": "0.85",
        }):
            with self.assertRaisesRegex(ValueError, "must be >="):
                measured_runtime_report(
                    {"runtime_validation": {"target_minutes": 18}},
                    "word " * 2500,
                    18 * 60,
                )


if __name__ == "__main__":
    unittest.main()
