"""Regression tests for storyboard animation capability hints and §23 package audit."""
import tempfile
import unittest
from pathlib import Path

from core.animation_registry import CAPABILITIES_BY_ID
from core.documentary_storyboard import enrich_visual_beat
from core.production_package import audit_output_package


class StoryboardAndPackageAuditTests(unittest.TestCase):
    def test_storyboard_attaches_valid_animation_capability_id(self):
        map_beat = enrich_visual_beat({"visual_type": "map", "subject": "Strait of Malacca"})
        chart_beat = enrich_visual_beat({"visual_type": "chart", "subject": "GDP growth"})
        custom_beat = enrich_visual_beat({
            "visual_type": "diagram",
            "animation_capability_id": "ANIM-20",
            "subject": "Wave interference",
        })
        self.assertEqual(map_beat["animation_capability_id"], "ANIM-01")
        self.assertEqual(chart_beat["animation_capability_id"], "ANIM-07")
        self.assertEqual(custom_beat["animation_capability_id"], "ANIM-20")
        for cap in (map_beat["animation_capability_id"], chart_beat["animation_capability_id"], custom_beat["animation_capability_id"]):
            self.assertIn(cap, CAPABILITIES_BY_ID)

    def test_audit_output_package_flags_missing_items_honestly(self):
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            empty = audit_output_package(bd)
            self.assertEqual(empty["total_items"], 15)
            self.assertEqual(empty["present_count"], 0)
            self.assertFalse(empty["complete"])

            (bd / "final.mp4").write_bytes(b"mp4")
            (bd / "captions.en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            (bd / "captions.en.vtt").write_text("WEBVTT\n", encoding="utf-8")
            (bd / "thumbnail.jpg").write_bytes(b"jpg")
            (bd / "release_metadata.json").write_text(
                '{"title":"T","description":"D","hashtags":["#sci"],"sources":["S1"],"chapters":["0:00 Intro"]}',
                encoding="utf-8",
            )
            (bd / "licenses.csv").write_text("shot_id\ns1\n", encoding="utf-8")
            (bd / "research_verification.json").write_text("{}", encoding="utf-8")
            (bd / "audio_quality_report.json").write_text("{}", encoding="utf-8")
            (bd / "quality_report.json").write_text("{}", encoding="utf-8")
            (bd / "production_scorecard.json").write_text("{}", encoding="utf-8")
            (bd / "reproducibility_manifest.json").write_text("{}", encoding="utf-8")

            full = audit_output_package(bd)
            self.assertEqual(full["present_count"], 15)
            self.assertEqual(full["missing"], [])
            self.assertTrue(full["complete"])


if __name__ == "__main__":
    unittest.main()
