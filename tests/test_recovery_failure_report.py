import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config
from core.recovery import write_failure_report


class RecoveryFailureReportTests(unittest.TestCase):
    def test_writes_structured_failure_report_with_checkpoint_context(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build = root / "build" / "job_42"
            build.mkdir(parents=True)
            (build / "checkpoint.json").write_text(json.dumps({
                "stages": {
                    "script": {"status": "done", "attempt": 1},
                    "voice": {"status": "done", "attempt": 1},
                    "render": {"status": "running", "attempt": 2},
                }
            }), encoding="utf-8")
            with patch.object(config, "BUILD_DIR", root / "build"):
                report = write_failure_report(42, RuntimeError("ffmpeg exited with code 1"), pipeline="shorts")
            self.assertIsInstance(report, dict)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["job_id"], 42)
            self.assertEqual(report["pipeline"], "shorts")
            self.assertEqual(report["failed_stage"], "render")
            self.assertEqual(report["last_valid_checkpoint"], "voice")
            self.assertEqual(report["retry_count"], 1)
            self.assertTrue(report["recoverable"])
            self.assertEqual(report["error_type"], "RuntimeError")
            self.assertIn("ffmpeg", (report["probable_cause"] or "").lower())
            on_disk = json.loads((build / "failure_report.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["failed_stage"], "render")
            self.assertEqual(on_disk["suggested_action"], report["suggested_action"])

    def test_writes_failure_report_without_checkpoint(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch.object(config, "BUILD_DIR", root / "build"):
                report = write_failure_report(7, ValueError("bad input"), pipeline="longform")
            self.assertIsInstance(report, dict)
            self.assertEqual(report["job_id"], 7)
            self.assertIsNone(report["failed_stage"])
            self.assertIsNone(report["last_valid_checkpoint"])
            self.assertEqual(report["retry_count"], 0)
            self.assertFalse(report["recoverable"])  # ValueError is non-retryable in recovery policy
            self.assertTrue((root / "build" / "job_7" / "failure_report.json").is_file())

    def test_probable_cause_is_redacted_and_truncated(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            secret = "AIzaSyD-ThisIsNotARealKey_0123456789abcd"
            with patch.object(config, "BUILD_DIR", root / "build"):
                report = write_failure_report(9, RuntimeError(f"boom key={secret} " + ("x" * 2000)), pipeline="shorts")
            dumped = json.dumps(report)
            self.assertNotIn(secret, dumped)
            self.assertLessEqual(len(report["probable_cause"]), 1000)



class PipelineFailureReportCoverageTests(unittest.TestCase):
    def test_record_failures_wrapper_writes_failure_report(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build = root / "build" / "job_99"
            build.mkdir(parents=True)
            (build / "checkpoint.json").write_text(json.dumps({
                "stages": {"script": {"status": "done", "attempt": 1}, "render": {"status": "running", "attempt": 1}}
            }), encoding="utf-8")

            from core.pipeline import _record_failures

            @_record_failures
            def build_longform(script, job_id, build_dir=None, **kwargs):
                raise RuntimeError("synthetic render failure")

            with patch.object(config, "BUILD_DIR", root / "build"):
                with patch("core.pipeline.update_video") as update_video:
                    with self.assertRaises(RuntimeError):
                        build_longform({}, 99, build_dir=build)
            update_video.assert_called_once()
            report_path = build / "failure_report.json"
            self.assertTrue(report_path.is_file())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["job_id"], 99)
            self.assertEqual(report["pipeline"], "longform")
            self.assertEqual(report["failed_stage"], "render")
            self.assertEqual(report["last_valid_checkpoint"], "script")
            self.assertEqual(report["error_type"], "RuntimeError")


if __name__ == "__main__":
    unittest.main()
