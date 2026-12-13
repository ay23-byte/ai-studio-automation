"""§8.7/8.8 production packaging: timeline, chapters, config, metadata, thumbnail."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.production_v2.artifacts import ArtifactStore
from src.production_v2.config import V2Config
from src.production_v2.models import NarrationSegment, Scene, Script, VisualSpec
from src.production_v2.packaging import (build_chapters, build_timeline,
                                         build_publishing_metadata,
                                         derive_tags, write_production_packaging)
from src.production_v2.visuals import VisualAsset
from src.production_v2.licenses import AssetRecord


def sample_script(total: float = 120.0) -> Script:
    scenes = [
        Scene("scene_hook", "Opening question about the topic",
              VisualSpec("opening", duration=8.0), start=0.0, end=8.0),
        Scene("scene_01", "First evidence panel with dated records",
              VisualSpec("panel", duration=56.0), start=8.0, end=64.0),
        Scene("scene_takeaway", "Closing takeaway for the viewer",
              VisualSpec("closing", duration=8.0), start=64.0, end=72.0),
    ]
    return Script("documentary", "A tested documentary title",
                  "What does the record actually show?", "Opening question",
                  scenes, "The evidence is the story.")


class PackagingTests(unittest.TestCase):
    def test_timeline_reports_actual_scene_and_narration_timing(self):
        script = sample_script()
        segments = [
            NarrationSegment(id="scene_hook", text="q", start=0.0, end=7.5,
                             audio_path="a.wav", voice="edge-tts-free"),
            NarrationSegment(id="scene_01", text="e", start=8.0, end=63.0,
                             audio_path="b.wav", voice="edge-tts-free"),
            NarrationSegment(id="scene_takeaway", text="t", start=64.0, end=71.0,
                             audio_path="c.wav", voice="edge-tts-free"),
        ]
        timeline = build_timeline(script, segments)
        self.assertEqual(len(timeline["scenes"]), 3)
        self.assertEqual(timeline["scenes"][1]["start"], 8.0)
        self.assertEqual(timeline["narration"][1]["end"], 63.0)
        self.assertEqual(timeline["total_duration"], 72.0)

    def test_chapters_follow_platform_rules_and_eligibility(self):
        chapters = build_chapters(sample_script())
        # Only the 56 s evidence panel qualifies (>= 10 s per chapter).
        self.assertEqual(len(chapters["chapters"]), 1)
        self.assertFalse(chapters["eligible"])
        short = Script("news_short", "T", "Q", "H", [
            Scene("scene_hook", "hook", VisualSpec("o", duration=30.0))], "end")
        short_chapters = build_chapters(short)
        # A 30 s scene qualifies as a chapter but a sub-minute video is not
        # chapter-eligible.
        self.assertEqual(len(short_chapters["chapters"]), 1)
        self.assertFalse(short_chapters["eligible"])

    def test_tags_derive_from_the_topic_not_a_hardcoded_subject(self):
        tags = derive_tags("Ocean currents and climate science", "documentary")
        self.assertIn("documentary", tags)
        self.assertIn("ocean", tags)
        self.assertNotIn("physics", tags)
        self.assertTrue(all(len(tag) <= 30 for tag in tags))

    def test_metadata_truncates_title_and_records_the_correction(self):
        script = sample_script()
        script.title = "T" * 150
        metadata = build_publishing_metadata(script, topic="Ocean currents",
                                             content_type="documentary")
        self.assertLessEqual(len(metadata["title"]), 100)
        self.assertTrue(metadata["within_platform_limits"])
        self.assertTrue(any("truncated" in note
                            for note in metadata["corrections"]))

    def test_empty_title_fails_closed(self):
        script = sample_script()
        script.title = "   "
        metadata = build_publishing_metadata(script, topic="Ocean currents",
                                             content_type="documentary")
        self.assertFalse(metadata["within_platform_limits"])
        self.assertIn("title is empty", metadata["limit_issues"])

    def test_editing_director_flags_monotony_and_short_shots(self):
        from src.production_v2.editing_director import review_script_editing
        monotony = Script("documentary", "T", "Q", "H", [
            Scene(f"s{i}", "narration", VisualSpec("v", duration=6.0,
                                                   transition="cut",
                                                   camera_movement="locked-off"))
            for i in range(5)], "end")
        review = review_script_editing(monotony)
        self.assertEqual(review["status"], "REVIEW")
        self.assertTrue(any("same duration" in w for w in review["warnings"]))
        self.assertTrue(any("covers 5/5" in w for w in review["warnings"]))
        too_short = Script("news_short", "T", "Q", "H", [
            Scene("s0", "narration", VisualSpec("v", duration=6.0)),
            Scene("s1", "narration", VisualSpec("v", duration=0.8)),
        ], "end")
        short_review = review_script_editing(too_short)
        self.assertEqual(short_review["status"], "REVIEW")
        self.assertTrue(any("readability floor" in i
                            for i in short_review["issues"]))
        varied = Script("documentary", "T", "Q", "H", [
            Scene("scene_hook", "opening", VisualSpec("v", duration=8.0,
                                                      transition="fade in",
                                                      camera_movement="slow push-in")),
            Scene("s1", "evidence", VisualSpec("v", duration=24.0,
                                               transition="cut",
                                               camera_movement="tracking")),
            Scene("s2", "detail", VisualSpec("v", duration=14.0,
                                             transition="dissolve",
                                             camera_movement="slow pull-back")),
            Scene("scene_takeaway", "close", VisualSpec("v", duration=8.0,
                                                        transition="fade out",
                                                        camera_movement="slow pull-back")),
        ], "end")
        self.assertEqual(review_script_editing(varied)["status"], "PASS")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_packaging_writes_all_artifacts_including_thumbnail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "hook.png"
            from PIL import Image
            Image.new("RGB", (640, 360), (16, 32, 64)).save(source)
            config = V2Config.from_env({})
            store = ArtifactStore(root, "run-test")
            script = sample_script()
            segments = [NarrationSegment(
                id="scene_hook", text="q", start=0.0, end=7.5,
                audio_path="a.wav", voice="edge-tts-free")]
            record = AssetRecord(id="hook",
                                 source_url="https://example.org/hook",
                                 creator="synthetic",
                                 license="synthetic demonstration graphic",
                                 sha256="0" * 64)
            visuals = [VisualAsset(scene_id="scene_hook", image_path=source,
                                   kind="generated", description="opening",
                                   record=record)]
            summary = write_production_packaging(
                store, script=script, segments=segments, visuals=visuals,
                config=config, content_type="documentary", run_id="run-test",
                narrator="edge-tts-free", topic="Ocean currents and climate")
            out = store.root
            for name in ("timeline.json", "chapters.json",
                         "production_config.json", "publishing_metadata.json",
                         "thumbnail_concept.json"):
                self.assertTrue((out / name).is_file(), name)
            self.assertTrue((out / "thumbnail.jpg").is_file())
            self.assertGreater((out / "thumbnail.jpg").stat().st_size, 0)
            concept = json.loads(
                (out / "thumbnail_concept.json").read_text(encoding="utf-8"))
            self.assertIn("headline", concept)
            self.assertEqual(concept["asset"], "thumbnail.jpg")
            config_doc = json.loads(
                (out / "production_config.json").read_text(encoding="utf-8"))
            self.assertEqual(config_doc["narrator"], "edge-tts-free")
            self.assertNotIn("password", json.dumps(config_doc).lower())
            self.assertTrue(summary["metadata_within_limits"])


if __name__ == "__main__":
    unittest.main()
