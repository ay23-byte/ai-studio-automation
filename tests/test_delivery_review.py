import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from core.delivery_review import review, inspect_video
from core.run_report import to_markdown


class ReviewTests(unittest.TestCase):
    def test_failure_evidence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            gate = root / "narration-qa-test"
            gate.mkdir()
            (gate / "gate.json").write_text(json.dumps({"unresolved_phrase_indices": [8],
                                                        "uninspected_phrase_count": 3}))
            (root / "provider_report.json").write_text(json.dumps({
                "providers": [{"http_status_counts": {"429": 3}}]}))
            script = {"sections": [{"narration": "These six words have already been used."}] * 2}
            report = {"pipeline": "news_short", "research": {"source_count": 1}}
            result = review(root, None, script, report)
            self.assertEqual(result["repeated_script_units"], [[1, 2]])
            self.assertEqual(result["provider_rate_limits"], 3)
            self.assertEqual(result["latest_narration_attempt"]["uninspected"], 3)
            self.assertEqual(len(result["actions"]), 4)
            self.assertIn("indices [8]", to_markdown(dict(report, delivery_review=result)))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_final_video_repeat_and_short_audio(self):
        with TemporaryDirectory() as tmp:
            video = Path(tmp) / "video.mp4"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "smptebars=size=320x180:rate=30:duration=8", "-f", "lavfi",
                            "-i", "sine=frequency=440:duration=7", "-c:v", "libx264",
                            "-c:a", "aac", str(video)], check=True, timeout=30)
            data = inspect_video(video, "longform")
            self.assertEqual(data["samples"], 8)
            self.assertIn("stream_boundary_gap", data["flags"])
            self.assertIn("repeated_visuals", data["flags"])
            self.assertNotIn("frame_rate", data["flags"])
            self.assertEqual(data["status"], "REVIEW")

    def test_short_uses_real_timing_and_blocks_unverified_frames(self):
        from unittest.mock import patch
        from core.delivery_review import screen_short
        with TemporaryDirectory() as tmp, patch("core.news_semantic_qa.run_semantic_qa") as reviewer:
            root = Path(tmp)
            scenes = [{"say": "Test words", "image": "Copper coil"}]
            reviewer.return_value = {"status": "REVIEW"}
            with self.assertRaisesRegex(ValueError, "incomplete"):
                screen_short(root / "out.mp4", root, scenes, [1.2], [2.7])
            shot = json.loads((root / "final_frame_review/manifest.json").read_text())["shots"][0]
            self.assertEqual(shot["start_seconds"], 1.2)
            self.assertEqual(shot["duration_seconds"], 2.7)
            self.assertEqual(shot["visual_prompt"], "Copper coil")
            reviewer.return_value = {"status": "PASS"}
            screen_short(root / "out.mp4", root, scenes, [1.2], [2.7])
