import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.documentary_release_qa import certify_release_candidate


class DocumentaryReleaseQATests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.video = self.root / "longform_42.mp4"
        self.video.write_bytes(b"x" * 150_000)
        self.finishing = {
            "status": "PASS", "video_file": self.video.name,
            "video_size_bytes": self.video.stat().st_size,
            "human_visual_review_required": True,
            "human_audio_visual_sync_review_required": True,
        }
        (self.root / "documentary_finishing_report.json").write_text(
            json.dumps(self.finishing), encoding="utf-8"
        )
        self.probe = {
            "duration_seconds": 1200, "width": 1920, "height": 1080,
            "video_codec": "h264", "audio_codec": "aac", "frame_rate": 30.0,
        }

    @patch("core.documentary_release_qa.subprocess.run")
    @patch("core.documentary_release_qa.probe_release_video")
    def test_valid_18_to_30_minute_candidate_is_certified(self, probe, scan):
        probe.return_value = self.probe
        scan.return_value = type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()
        result = certify_release_candidate(self.video, self.root)
        self.assertEqual(result["status"], "CERTIFIED")
        self.assertEqual(result["video_sha256"] is not None, True)
        self.assertTrue((self.root / "documentary_release_qa.json").is_file())

    @patch("core.documentary_release_qa.subprocess.run")
    @patch("core.documentary_release_qa.probe_release_video")
    def test_short_video_is_blocked(self, probe, scan):
        probe.return_value = {**self.probe, "duration_seconds": 600}
        scan.return_value = type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()
        result = certify_release_candidate(self.video, self.root)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any("outside 18–30 minutes" in item for item in result["blockers"]))

    @patch("core.documentary_release_qa.subprocess.run")
    @patch("core.documentary_release_qa.probe_release_video")
    def test_stage5_filename_or_size_mismatch_is_blocked(self, probe, scan):
        probe.return_value = self.probe
        scan.return_value = type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()
        self.finishing["video_file"] = "different.mp4"
        (self.root / "documentary_finishing_report.json").write_text(json.dumps(self.finishing), encoding="utf-8")
        result = certify_release_candidate(self.video, self.root)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any("different MP4 filename" in item for item in result["blockers"]))

    @patch("core.documentary_release_qa.subprocess.run")
    @patch("core.documentary_release_qa.probe_release_video")
    def test_long_black_interval_blocks_release(self, probe, scan):
        probe.return_value = self.probe
        scan.return_value = type("Result", (), {
            "returncode": 0, "stdout": "",
            "stderr": "black_start:12.000 black_end:18.000",
        })()
        result = certify_release_candidate(self.video, self.root)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any("black interval" in item for item in result["blockers"]))

    @patch("core.documentary_release_qa.subprocess.run")
    @patch("core.documentary_release_qa.probe_release_video")
    def test_long_silence_blocks_release(self, probe, scan):
        probe.return_value = self.probe
        scan.return_value = type("Result", (), {
            "returncode": 0, "stdout": "",
            "stderr": "silence_start:12.000 silence_duration:31.000",
        })()
        result = certify_release_candidate(self.video, self.root)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any("silence interval" in item for item in result["blockers"]))


if __name__ == "__main__":
    unittest.main()
