"""Milestone 8/9: structured seven-field quality decision and upload gate."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.production_v2.artifacts import ArtifactStore
from src.production_v2.qa import build_report, copyright
from src.production_v2.licenses import AssetLibrary, AssetRecord
from src.production_v2.models import QualityReport


def parts(pass_all: bool = True) -> dict:
    value = "PASS" if pass_all else "FAIL"
    issue = [] if pass_all else ["demo issue"]
    return {name: {"status": value, "issues": issue, "warnings": [], "evidence": {}}
            for name in ("technical", "visual", "audio", "subtitles", "research", "content", "copyright")}


class QATests(unittest.TestCase):
    def test_quality_report_has_exactly_the_required_seven_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(Path(tmp), "qa-run")
            report = build_report(parts(), store, content_type="news_short", run_id="qa-run")
            self.assertEqual(set(report.decision()), set(QualityReport.FIELD_NAMES))
            self.assertTrue(all(v == "PASS" for v in report.decision().values()))
            self.assertTrue((store.path("quality_decision.json")).is_file())

    def test_any_failed_critical_check_blocks_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(Path(tmp), "qa-run")
            data = parts()
            data["research"]["status"] = "FAIL"
            data["research"]["issues"] = ["unsupported claim"]
            report = build_report(data, store, content_type="documentary", run_id="qa-run")
            self.assertEqual(report.research_quality, "FAIL")
            self.assertEqual(report.upload_eligibility, "FAIL")
            self.assertTrue(any("unsupported claim" in issue for issue in report.issues))

    def test_failed_content_check_cannot_leave_upload_eligible(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = parts()
            data["content"]["status"] = "FAIL"
            report = build_report(data, ArtifactStore(Path(tmp), "qa-run"),
                                  content_type="news_short", run_id="qa-run")
            self.assertEqual(report.upload_eligibility, "FAIL")

    def test_copyright_gate_fails_on_incomplete_evidence(self):
        library = AssetLibrary()
        library.add(AssetRecord("a", "https://example.org", "X", "CC BY 4.0", sha256="abc"))
        result = copyright(library)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("incomplete" in issue for issue in result["issues"]))


if __name__ == "__main__":
    unittest.main()


class FrameRateGateTests(unittest.TestCase):
    """§9.1: technical QA verifies the frame rate against content rules."""

    def _render(self, directory, fps):
        import shutil
        import subprocess
        import unittest as _unittest
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            _unittest.SkipTest("ffmpeg not installed")
        video = Path(directory) / f"rate_{fps}.mp4"
        result = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error",
             "-f", "lavfi", "-i", "testsrc=duration=2:size=1080x1920:rate=25",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps),
             "-c:a", "aac", "-shortest", str(video)],
            capture_output=True, text=True, timeout=180)
        if result.returncode != 0 or not video.is_file():
            _unittest.SkipTest(f"could not render fixture: {result.stderr[-200:]}")
        return video

    def test_frame_rate_mismatch_fails_the_technical_gate(self):
        from src.production_v2.config import V2Config
        from src.production_v2.qa import technical
        config = V2Config.from_env({})
        with tempfile.TemporaryDirectory() as tmp:
            video = self._render(tmp, 25)
            subs = Path(tmp) / "subs.srt"
            subs.write_text("1\n00:00:00,000 --> 00:00:01,500\nHello world\n",
                            encoding="utf-8")
            result = technical(video, config, "physics_short",
                               expected_duration=2.0, subtitles=subs)
            self.assertEqual(result["status"], "FAIL")
            self.assertTrue(any("frame rate 25 fps does not match 30 fps" in issue
                                for issue in result["issues"]), result["issues"])
            self.assertEqual(result["evidence"]["frame_rate"], 25.0)

    def test_matching_frame_rate_records_evidence_without_issue(self):
        from src.production_v2.config import V2Config
        from src.production_v2.qa import technical
        config = V2Config.from_env({})
        with tempfile.TemporaryDirectory() as tmp:
            video = self._render(tmp, 30)
            subs = Path(tmp) / "subs.srt"
            subs.write_text("1\n00:00:00,000 --> 00:00:01,500\nHello world\n",
                            encoding="utf-8")
            result = technical(video, config, "physics_short",
                               expected_duration=2.0, subtitles=subs)
            self.assertFalse(any("frame rate" in issue for issue in result["issues"]),
                             result["issues"])
            self.assertAlmostEqual(result["evidence"]["frame_rate"], 30.0, places=1)
