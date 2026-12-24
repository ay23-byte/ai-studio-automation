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


if __name__ == "__main__":
    unittest.main()
