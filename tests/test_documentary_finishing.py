import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.documentary_finishing import audit_finished_documentary


class DocumentaryFinishingTests(unittest.TestCase):
    def _fixture(self, root):
        video = root / "final.mp4"
        video.write_bytes(b"fake mp4")
        (root / "edit_decision_list.json").write_text(json.dumps({
            "timeline": [
                {"start_sec": 0.0, "end_sec": 10.0},
                {"start_sec": 10.0, "end_sec": 20.0},
            ],
            "missing_asset_requests": [],
            "qa_report": {"runtime_within_two_percent": True, "runtime_seconds": 20.0},
        }), encoding="utf-8")
        (root / "captions.en.srt").write_text(
            "1\n00:00:00,000 --> 00:00:05,000\nAn English opening caption.\n\n"
            "2\n00:00:05,000 --> 00:00:20,000\nThe second English caption.\n",
            encoding="utf-8",
        )
        (root / "captions.en.vtt").write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nAn English opening caption.\n",
            encoding="utf-8",
        )
        probe = {
            "format": {"duration": "20.0"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 1920,
                 "height": 1080, "avg_frame_rate": "30/1", "duration": "20.0"},
                {"codec_type": "audio", "codec_name": "aac", "duration": "20.0"},
            ],
        }
        return video, probe

    def test_valid_export_passes_and_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, probe = self._fixture(root)
            with patch("core.documentary_finishing._probe", return_value=probe):
                report = audit_finished_documentary(video, root, 20.0)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["metrics"]["english_subtitle_cue_count"], 2)
            self.assertTrue((root / "documentary_finishing_report.json").is_file())

    def test_wrong_delivery_profile_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, probe = self._fixture(root)
            probe["streams"][0]["width"] = 1280
            probe["streams"][1]["codec_name"] = "mp3"
            with patch("core.documentary_finishing._probe", return_value=probe):
                report = audit_finished_documentary(video, root, 20.0)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("resolution" in issue for issue in report["issues"]))
            self.assertTrue(any("AAC" in issue for issue in report["issues"]))

    def test_missing_english_sidecars_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, probe = self._fixture(root)
            (root / "captions.en.srt").unlink()
            with patch("core.documentary_finishing._probe", return_value=probe):
                report = audit_finished_documentary(video, root, 20.0)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("English subtitle sidecars" in issue for issue in report["issues"]))

    def test_credits_tail_audio_within_picture_allowance_passes(self):
        # The appended credits card extends picture AND audio by the same tail;
        # both stay inside the 3-minute credits allowance, so the export passes.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, probe = self._fixture(root)
            probe["format"]["duration"] = "40.0"
            probe["streams"][0]["duration"] = "40.0"
            probe["streams"][1]["duration"] = "40.0"
            with patch("core.documentary_finishing._probe", return_value=probe):
                report = audit_finished_documentary(video, root, 20.0)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["metrics"]["narration_duration_delta_seconds"], 20.0)

    def test_audio_short_of_narration_still_fails(self):
        # A credits tail may extend audio, but audio SHORT of the narration is
        # missing speech and must stay a hard failure at 1 second.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, probe = self._fixture(root)
            probe["streams"][1]["duration"] = "15.0"
            with patch("core.documentary_finishing._probe", return_value=probe):
                report = audit_finished_documentary(video, root, 20.0)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any(
                "Audio duration differs from narration timeline" in issue
                for issue in report["issues"]))

    def test_caption_cues_are_clamped_to_narration_end(self):
        from core.subtitles_export import clamp_to_narration
        timings = [(0.0, 5.0, "First."), (5.0, 19.5, "Middle."), (19.5, 22.4, "Last.")]
        clamped = clamp_to_narration(timings, 20.0)
        self.assertEqual(clamped[0], (0.0, 5.0, "First."))
        self.assertEqual(clamped[1], (5.0, 19.5, "Middle."))
        self.assertEqual(clamped[2], (19.5, 20.0, "Last."))

    def test_edl_gap_and_audio_video_drift_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, probe = self._fixture(root)
            edl = json.loads((root / "edit_decision_list.json").read_text(encoding="utf-8"))
            edl["timeline"][1]["start_sec"] = 12.0
            (root / "edit_decision_list.json").write_text(json.dumps(edl), encoding="utf-8")
            probe["streams"][1]["duration"] = "18.0"
            with patch("core.documentary_finishing._probe", return_value=probe):
                report = audit_finished_documentary(video, root, 20.0)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("timeline gap" in issue for issue in report["issues"]))
            self.assertTrue(any("Audio/video stream duration" in issue for issue in report["issues"]))


if __name__ == "__main__":
    unittest.main()
