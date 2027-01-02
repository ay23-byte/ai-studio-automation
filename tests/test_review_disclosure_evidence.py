"""Synthetic-media evidence must survive packaging, including description fitting."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core.publish import build_metadata
from core.review_packaging import publish_metadata
from src.final_video_qa import validate


class ReviewDisclosureEvidence(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "sample.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:d=1",
                        "-c:v", "libx264", str(self.video)], check=True, timeout=30)

    def verdict(self, publish: dict) -> str:
        result = validate(self.video, manifest={"publish": publish}, claims={"contains_synthetic": False,
                          "synthetic_disclosure": "unbound claim"} if not publish["description"] else {})
        return result["gates"]["publishing_compliance"][0]["verdict"]

    def test_all_packages_pass_the_actual_description_to_qa(self) -> None:
        (self.root / "asset_manifest.json").write_text(json.dumps(
            {"contains_synthetic_media": True, "ai_generated_count": 1}))
        for fmt in ("news_short", "shorts", "longform"):
            with self.subTest(fmt=fmt), patch("core.script_engine.generate_seo",
                    return_value={"language": "english", "tags": [], "pinned_comment": ""}):
                meta = build_metadata({"format": fmt}, {"title": "Example", "description": "A" * 4800}, self.root)
                publish = publish_metadata(meta["title"], meta["description"], meta["tags"])
                publish["contains_synthetic"] = meta["contains_synthetic"]
                self.assertIs(publish["contains_synthetic"], True)
                self.assertIn("Some visuals in this video are AI-generated illustrations.", publish["description"])
                self.assertEqual(self.verdict(publish), "PASS")

    def test_existing_description_is_evidence(self) -> None:
        self.assertEqual(self.verdict({"contains_synthetic": True, "description":
            "Title\n\nSome visuals in this video are AI-generated illustrations.\n\n#Shorts"}), "PASS")

    def test_missing_or_negated_disclosure_cannot_pass(self) -> None:
        for text in ("", "Illustrations", "Not true: Some visuals in this video are AI-generated illustrations."):
            with self.subTest(text=text):
                self.assertEqual(self.verdict({"contains_synthetic": True, "description": text}), "FAIL")
