"""Regression tests for storyboard animation capability hints and §23 package audit."""
import json
import tempfile
import unittest
from pathlib import Path

from core import edit_rhythm
from core.animation_registry import CAPABILITIES_BY_ID
from core.documentary_storyboard import _CAPABILITY_BY_VISUAL_TYPE, enrich_visual_beat
from core.production_package import audit_output_package, write_package


class StoryboardAndPackageAuditTests(unittest.TestCase):
    def test_storyboard_attaches_valid_animation_capability_id(self):
        for vtype, cap_id in _CAPABILITY_BY_VISUAL_TYPE.items():
            self.assertIn(cap_id, CAPABILITIES_BY_ID, msg=f"{vtype} -> {cap_id}")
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

    def test_storyboard_rejects_unknown_animation_capability_id(self):
        with self.assertRaisesRegex(ValueError, "Unknown animation_capability_id"):
            enrich_visual_beat({"visual_type": "diagram", "animation_capability_id": "ANIM-999"})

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

    def test_audit_accepts_the_research_report_filename_the_writer_produces(self):
        # write_research_verification_report writes research_verification_report.json;
        # the audit previously accepted only research_verification.json, so a
        # fully researched build still audited as missing its dossier.
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            (bd / "final.mp4").write_bytes(b"mp4")
            (bd / "captions.en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            (bd / "captions.en.vtt").write_text("WEBVTT\n", encoding="utf-8")
            (bd / "thumbnail.jpg").write_bytes(b"jpg")
            (bd / "release_metadata.json").write_text(
                '{"title":"T","description":"D"}', encoding="utf-8")
            (bd / "licenses.csv").write_text("shot_id\ns1\n", encoding="utf-8")
            (bd / "research_verification_report.json").write_text("{}", encoding="utf-8")
            (bd / "audio_quality_report.json").write_text("{}", encoding="utf-8")
            (bd / "quality_report.json").write_text("{}", encoding="utf-8")
            (bd / "production_scorecard.json").write_text("{}", encoding="utf-8")
            (bd / "reproducibility_manifest.json").write_text("{}", encoding="utf-8")
            report = audit_output_package(bd)
            self.assertTrue(report["checks"]["research_dossier"],
                            msg="the writer's actual filename must satisfy the dossier check")
            self.assertTrue(report["checks"]["source_citations"])

    def test_audit_merges_metadata_supports_nested_captions_and_ignores_mix_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            (bd / "subtitles").mkdir()
            (bd / "subtitles" / "captions.hi.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nNamaste\n", encoding="utf-8")
            (bd / "captions").mkdir()
            (bd / "captions" / "captions.hi.vtt").write_text("WEBVTT\n", encoding="utf-8")
            # Partial release_metadata must not shadow production_package fields.
            (bd / "release_metadata.json").write_text(json.dumps({"title": "Merged Title"}), encoding="utf-8")
            (bd / "production_package.json").write_text(
                json.dumps({"packaging": {"description": "Desc", "hashtags": ["#news"]}}),
                encoding="utf-8",
            )
            # Mix report alone must not satisfy narration_qa_report.
            (bd / "audio_production_report.json").write_text('{"status":"rendered_pending"}', encoding="utf-8")

            report = audit_output_package(bd)
            self.assertTrue(report["checks"]["srt_subtitles"])
            self.assertTrue(report["checks"]["vtt_subtitles"])
            self.assertTrue(report["checks"]["title"])
            self.assertTrue(report["checks"]["description"])
            self.assertTrue(report["checks"]["hashtags"])
            self.assertFalse(report["checks"]["narration_qa_report"])
            self.assertFalse(report["complete"])

    def test_write_package_persists_package_audit_with_repro_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            script = {"title": "Test Short", "scenes": [{"say": "Hello world.", "visual_prompt": "globe"}]}
            write_package(bd, script, edit_rhythm.SHORT)
            audit_path = bd / "package_audit.json"
            self.assertTrue(audit_path.is_file())
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["total_items"], 15)
            self.assertTrue(audit["checks"]["reproducibility_manifest"])
            self.assertTrue(audit["checks"]["production_scorecard"])
            self.assertFalse(audit["checks"]["final_mp4"])
            self.assertFalse(audit["complete"])


if __name__ == "__main__":
    unittest.main()
