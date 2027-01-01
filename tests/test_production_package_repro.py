"""Tests for secret-free reproducibility manifest integrated into production_package."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core import edit_rhythm, production_package


class ProductionPackageReproTests(unittest.TestCase):
    def test_write_package_emits_reproducibility_manifest_without_secrets(self):
        script = {
            "title": "Solid-State Battery Physics",
            "category": "science",
            "scenes": [
                {"say": "Why do liquid electrolytes limit fast charging?", "image": "battery cell diagram"},
                {"say": "Solid ceramics carry lithium ions without flammable solvents.", "image": "crystal lattice"},
                {"say": "That unlocks safer energy density at scale.", "image": "battery pack"},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            (bd / "visual_style_bible.json").write_text('{"theme_id":"science_blueprint"}\n', encoding="utf-8")
            (bd / "asset_manifest.json").write_text('{"assets":[]}\n', encoding="utf-8")

            production_package.write_package(bd, script, edit_rhythm.SHORT)

            # Honest scorecard emitted automatically (unmeasured = 0, never certified!)
            sc_path = bd / "production_scorecard.json"
            self.assertTrue(sc_path.is_file())
            self.assertTrue((bd / "production_scorecard.md").is_file())
            scorecard = json.loads(sc_path.read_text(encoding="utf-8"))
            self.assertEqual(scorecard["total_earned"], 0.0)
            self.assertFalse(scorecard["certified"])
            self.assertEqual(scorecard["status"], "PENDING_MEASUREMENTS")

            repro_path = bd / "reproducibility_manifest.json"
            self.assertTrue(repro_path.is_file())
            manifest = json.loads(repro_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["format"], edit_rhythm.SHORT)
            self.assertIn("visual_style_bible.json", manifest["artifact_sha256"])
            self.assertIn("asset_manifest.json", manifest["artifact_sha256"])
            self.assertIn("production_package.json", manifest["artifact_sha256"])
            self.assertIn("production_scorecard.json", manifest["artifact_sha256"])
            self.assertEqual(len(manifest["script_sha256"]), 64)
            # Never store env vars or secrets
            self.assertNotIn("env", manifest)
            self.assertNotIn("secrets", manifest)

    def test_write_package_scorecard_reads_real_pipeline_report_paths_and_blocks_bad_licences(self):
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            (bd / "qa" / "advanced_qa").mkdir(parents=True)
            (bd / "qa" / "technical.json").write_text(json.dumps({
                "status": "PASS",
                "issues": [],
                "metrics": {"has_video": True, "has_audio": True, "frame_rate": 30.0,
                            "mean_volume_db": -16.0, "duration_seconds": 30.0, "silence_seconds": 0.5},
            }), encoding="utf-8")
            (bd / "audio_quality_report.json").write_text(json.dumps({
                "mix_policy": {"sidechain_ducking": True},
                "mastering_status": "PASS",
            }), encoding="utf-8")
            (bd / "qa" / "advanced_qa" / "semantic_qa_report.json").write_text(json.dumps({
                "shot_count": 4, "pass_count": 4,
            }), encoding="utf-8")
            (bd / "edit_decision_list.json").write_text(json.dumps({
                "timeline": [{"scene_id": 1}, {"scene_id": 2}],
                "qa_report": {"static_shots_over_pacing_limit": []},
            }), encoding="utf-8")
            # licenses.csv uses core/asset_licensing.py's exact CSV_FIELDS
            (bd / "licenses.csv").write_text(
                "shot_id,source,url,author,licence,use_status,licence_state,fallback_required,local_file\n"
                "s1,local,https://example.org,a,CC BY 4.0,ok,verified,false,clip1.mp4\n"
                "s2,web,https://example.org,b,unknown,blocked,unknown,true,clip2.mp4\n",
                encoding="utf-8",
            )
            (bd / "final.mp4").write_bytes(b"fake-mp4-bytes-for-hash-only")

            scorecard = production_package.write_package_scorecard(bd)
            # Picks up real pipeline report paths honestly
            self.assertIsNotNone(scorecard["categories"]["cinematic_editing"]["earned_points"])
            self.assertIsNotNone(scorecard["categories"]["visual_relevance_storytelling"]["earned_points"])
            self.assertIsNotNone(scorecard["categories"]["sound_design"]["earned_points"])
            # Blocked row in licenses.csv MUST fail the licensing gate
            self.assertFalse(scorecard["mandatory_gates"]["licensing"]["passed"])
            self.assertEqual(scorecard["mandatory_gates"]["licensing"]["status"], "FAIL")
            self.assertFalse(scorecard["certified"])

            repro = production_package.write_reproducibility_manifest(bd, {"title": "T"}, edit_rhythm.DOCUMENTARY)
            self.assertIn("edit_decision_list.json", repro["artifact_sha256"])
            self.assertIn("qa/technical.json", repro["artifact_sha256"])
            self.assertIn("audio_quality_report.json", repro["artifact_sha256"])
            self.assertIn("final.mp4", repro["artifact_sha256"])


if __name__ == "__main__":
    unittest.main()
