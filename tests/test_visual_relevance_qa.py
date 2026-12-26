"""Deterministic per-scene visual relevance tests (no paid models)."""
import json
import tempfile
import unittest
from pathlib import Path

from core.visual_relevance_qa import (
    METHOD,
    REPORT_SCHEMA,
    build_report_from_manifest,
    report as relevance_report,
    score_scene,
    write_report,
)


def _scene(**over):
    base = {
        "say": "Chandrayaan rover Pragyan rolls onto the lunar south pole",
        "image": "Chandrayaan rover Pragyan on gray lunar soil",
        "keywords": ["Chandrayaan", "lunar rover"],
    }
    base.update(over)
    return base


class VisualRelevanceScoringTests(unittest.TestCase):
    def test_matching_asset_metadata_scores_relevant(self):
        asset = {"scene": 1, "acquired_via": "web",
                 "metadata": {"title": "Chandrayaan-3 rover Pragyan on the lunar surface"}}
        row = score_scene(_scene(), asset)
        self.assertTrue(row["relevant"])
        self.assertEqual(row["method"], METHOD)
        self.assertIn("chandrayaan", row["subject_overlap"])

    def test_unrelated_asset_scores_not_relevant(self):
        asset = {"scene": 1, "acquired_via": "web",
                 "metadata": {"title": "Sunny beach with palm trees and surfboards"}}
        row = score_scene(_scene(), asset)
        self.assertFalse(row["relevant"])
        self.assertTrue(row["reason"])

    def test_generic_footage_words_never_count_as_subject(self):
        # The scene brief says "archival lunar footage"; an asset titled only
        # "Archival footage of the era" shares generic words only -> not relevant.
        scene = _scene(say="Archival lunar footage of the landing", image="archival lunar footage",
                       keywords=["archival lunar"])
        asset = {"scene": 1, "acquired_via": "web",
                 "metadata": {"title": "Archival footage of the era"}}
        self.assertFalse(score_scene(scene, asset)["relevant"])

    def test_fallback_card_relevant_by_construction_and_labelled(self):
        asset = {"scene": 1, "acquired_via": "fallback", "metadata": {}}
        row = score_scene(_scene(), asset)
        self.assertTrue(row["relevant"])
        self.assertEqual(row["method"], "fallback_card_from_scene_text")

    def test_scene_without_subject_tokens_recorded_not_relevant(self):
        scene = _scene(say="???", image="...", keywords=[])
        row = score_scene(scene, {"scene": 1, "acquired_via": "web", "metadata": {"title": "moon"}})
        self.assertFalse(row["relevant"])

    def test_report_shape_and_ratio(self):
        rows_assets = [
            (_scene(), {"scene": 1, "acquired_via": "web",
                        "metadata": {"title": "Chandrayaan rover on the moon"}}),
            (_scene(say="A red sports car races a desert highway", image="red sports car desert",
                    keywords=["sports car"]),
             {"scene": 2, "acquired_via": "web",
              "metadata": {"title": "Red sports car speeding in the desert"}}),
            (_scene(say="The ocean covers most of Earth", image="ocean waves aerial",
                    keywords=["ocean"]),
             {"scene": 3, "acquired_via": "web", "metadata": {"title": "City traffic timelapse"}}),
        ]
        result = relevance_report([s for s, _ in rows_assets], [a for _, a in rows_assets])
        self.assertEqual(result["schema"], REPORT_SCHEMA)
        self.assertEqual(result["shot_count"], 3)
        self.assertEqual(result["relevant"], 2)
        self.assertAlmostEqual(result["pass_ratio"], round(2 / 3, 4))
        self.assertIn("Human review", result["notice"])

    def test_report_requires_one_asset_per_scene(self):
        with self.assertRaises(ValueError):
            relevance_report([_scene()], [])
        with self.assertRaises(ValueError):
            relevance_report([], [])


class VisualRelevanceManifestTests(unittest.TestCase):
    def test_manifest_plus_sidecar_scoring(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "img0.png").write_bytes(b"\x89PNG\r\n")
            (root / "img0.png.source.json").write_text(json.dumps(
                {"title": "Chandrayaan-3 rover on lunar surface", "provider": "test",
                 "asset_type": "image"}), encoding="utf-8")
            (root / "asset_manifest.json").write_text(json.dumps({
                "asset_count": 1,
                "assets": [{"scene": 1, "file": "img0.png", "acquired_via": "web",
                            "provider": "test", "asset_type": "image",
                            "fallback_card": False, "creator": "NASA"}],
            }), encoding="utf-8")
            result = build_report_from_manifest(td, [_scene()])
            self.assertTrue(result["rows"][0]["relevant"])
            self.assertIn("chandrayaan", result["rows"][0]["subject_overlap"])

    def test_fallback_manifest_flag_relevant_by_construction(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "card0.png").write_bytes(b"\x89PNG\r\n")
            (root / "asset_manifest.json").write_text(json.dumps({
                "asset_count": 1,
                "assets": [{"scene": 1, "file": "card0.png", "acquired_via": "web",
                            "provider": "Local explainer card", "asset_type": "image",
                            "fallback_card": True, "creator": ""}],
            }), encoding="utf-8")
            result = build_report_from_manifest(td, [_scene()])
            self.assertTrue(result["rows"][0]["relevant"])
            self.assertEqual(result["rows"][0]["method"], "fallback_card_from_scene_text")

    def test_manifest_mismatch_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "asset_manifest.json").write_text(json.dumps(
                {"asset_count": 0, "assets": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                build_report_from_manifest(td, [_scene()])

    def test_write_report_persists_scorecard_filename(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "img0.png").write_bytes(b"\x89PNG\r\n")
            (root / "img0.png.source.json").write_text(json.dumps(
                {"title": "Chandrayaan rover"}), encoding="utf-8")
            (root / "asset_manifest.json").write_text(json.dumps({
                "asset_count": 1,
                "assets": [{"scene": 1, "file": "img0.png", "acquired_via": "web",
                            "provider": "test", "asset_type": "image",
                            "fallback_card": False, "creator": ""}],
            }), encoding="utf-8")
            result = write_report(td, [_scene()])
            self.assertEqual((root / "semantic_qa.json").is_file(), True)
            data = json.loads((root / "semantic_qa.json").read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], REPORT_SCHEMA)
            self.assertEqual(result["method"], METHOD)


if __name__ == "__main__":
    unittest.main()
