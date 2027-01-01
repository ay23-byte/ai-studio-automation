"""Offline regression tests for the PN-015 evidence gate, not live inference."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.repeated_narration_smoke import LANGUAGES, run_repeats


class RepeatedNarrationSmokeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.calls = []

    def fixture_runner(self, command, *, cwd, env, timeout, check):
        index = int(env["STUDIO_SMOKE_REPEAT_INDEX"])
        self.calls.append(index)
        self.assertEqual(command[-2:], ["-m", "tools.live_narration_smoke"])
        self.assertFalse(check)
        self.assertGreater(timeout, 0)
        folder = cwd / "live-smoke-results"
        folder.mkdir()
        summary = {"scope": "live_short_smoke_not_full_acceptance",
                   "repeat_index": index, "passed": 3, "cases": {},
                   "production_certified": False, "video_sync_verified": False}
        for language in LANGUAGES:
            case_folder = folder / language
            programme = case_folder / "programme-0"
            master = programme / "master"
            master.mkdir(parents=True)
            seed = 0 if language == "hindi" else index
            audio = (f"{language}-{seed}" * 50).encode()
            mastered = audio + b"master"
            voice_hash = hashlib.sha256(audio).hexdigest()
            master_hash = hashlib.sha256(mastered).hexdigest()
            (programme / "voice.wav").write_bytes(audio)
            (master / "master.wav").write_bytes(mastered)
            mastering = {"status": "TECHNICAL_PASS", "input_sha256": [voice_hash],
                         "output_sha256": master_hash}
            case = {"status": "SMOKE_PASS", "final_lexical": {"status": "PASS"},
                    "speaker": {"status": "MATCH"}, "mastering": mastering,
                    "audio_sha256": voice_hash,
                    "programme_attempts": [{"attempt": 0, "audio_sha256": voice_hash}]}
            (master / "mastering_report.json").write_text(json.dumps(mastering))
            (case_folder / "report.json").write_text(json.dumps(case))
            summary["cases"][language] = case
        (folder / "summary.json").write_text(json.dumps(summary))
        return subprocess.CompletedProcess(command, 0)

    def test_three_ordered_fresh_runs_and_evidence(self):
        aggregate = run_repeats(self.root, runner=self.fixture_runner)
        self.assertEqual(self.calls, [1, 2, 3])
        self.assertEqual(aggregate["status"], "PASS")
        self.assertEqual(aggregate["passed_cases"], 9)
        self.assertFalse(aggregate["production_certified"])
        for index in self.calls:
            evidence = self.root / "repeated-smoke-results" / f"repeat-{index}"
            self.assertTrue((evidence / "summary.json").is_file())
            self.assertTrue((evidence / "execution.json").is_file())
        self.assertFalse((self.root / "live-smoke-results").exists())

    def test_failure_does_not_skip_later_repetitions(self):
        def runner(command, **kwargs):
            result = self.fixture_runner(command, **kwargs)
            if self.calls[-1] == 2:
                result.returncode = 2
            return result
        aggregate = run_repeats(self.root, runner=runner)
        self.assertEqual(self.calls, [1, 2, 3])
        self.assertEqual(aggregate["status"], "FAIL")
        self.assertEqual(aggregate["passed_cases"], 6)

    def test_zero_exit_does_not_accept_missing_evidence(self):
        def runner(command, **kwargs):
            result = self.fixture_runner(command, **kwargs)
            if self.calls[-1] == 1:
                (self.root / "live-smoke-results" / "summary.json").unlink()
            return result
        self.assertEqual(run_repeats(self.root, runner=runner)["status"], "FAIL")
        self.assertEqual(self.calls, [1, 2, 3])

    def test_audio_hash_mismatch_fails(self):
        def runner(command, **kwargs):
            result = self.fixture_runner(command, **kwargs)
            if self.calls[-1] == 3:
                (self.root / "live-smoke-results/hindi/programme-0/master/master.wav").write_bytes(b"x" * 100)
            return result
        self.assertEqual(run_repeats(self.root, runner=runner)["passed_cases"], 6)

    def test_gate_failure_cannot_be_masked_by_smoke_status(self):
        def runner(command, **kwargs):
            result = self.fixture_runner(command, **kwargs)
            folder = self.root / "live-smoke-results"
            path = folder / "summary.json"
            summary = json.loads(path.read_text())
            summary["cases"]["hindi"]["speaker"]["status"] = "REVIEW"
            path.write_text(json.dumps(summary))
            (folder / "hindi/report.json").write_text(json.dumps(summary["cases"]["hindi"]))
            return result
        aggregate = run_repeats(self.root, runner=runner)
        self.assertEqual(aggregate["passed_cases"], 0)

    def test_duplicate_seeded_audio_is_rejected(self):
        def runner(command, **kwargs):
            index = int(kwargs["env"]["STUDIO_SMOKE_REPEAT_INDEX"])
            if index == 2:
                kwargs["env"]["STUDIO_SMOKE_REPEAT_INDEX"] = "1"
            result = self.fixture_runner(command, **kwargs)
            path = self.root / "live-smoke-results/summary.json"
            summary = json.loads(path.read_text())
            summary["repeat_index"] = index
            path.write_text(json.dumps(summary))
            return result
        aggregate = run_repeats(self.root, runner=runner)
        self.assertEqual(aggregate["status"], "FAIL")
        self.assertIn("duplicate seeded", aggregate["runs"][1]["error"])

    def test_timeout_does_not_skip_following_runs(self):
        def runner(command, **kwargs):
            if kwargs["env"]["STUDIO_SMOKE_REPEAT_INDEX"] == "1":
                self.calls.append(1)
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return self.fixture_runner(command, **kwargs)
        aggregate = run_repeats(self.root, runner=runner)
        self.assertEqual(self.calls, [1, 2, 3])
        self.assertEqual(aggregate["status"], "FAIL")
        self.assertIn("TimeoutExpired", aggregate["runs"][0]["error"])
        self.assertEqual(aggregate["passed_cases"], 6)

    def test_stale_evidence_is_rejected(self):
        (self.root / "live-smoke-results").mkdir()
        with self.assertRaises(FileExistsError):
            run_repeats(self.root, runner=self.fixture_runner)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()


class FailureAnnotationTests(unittest.TestCase):
    """A failed live smoke must be diagnosable through the API, not only the Actions UI.

    Both result artifacts and step stdout are served from blob storage, which a consumer
    limited to api.github.com cannot read; a failing run then yields nothing but exit code 2.
    These emit workflow commands instead, so the check-run annotations endpoint names the
    gate that failed.
    """

    def _capture(self, call):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            emitted = call()
        return emitted, out.getvalue()

    def test_passing_language_is_silent(self):
        from tools.live_narration_smoke import annotate_gate_failure
        emitted, text = self._capture(lambda: annotate_gate_failure(
            "english", lexical_status="PASS", speaker_status="MATCH", mastering_status="TECHNICAL_PASS"))
        self.assertFalse(emitted)
        self.assertEqual(text, "")

    def test_failing_gate_is_named_in_the_annotation(self):
        from tools.live_narration_smoke import annotate_gate_failure
        emitted, text = self._capture(lambda: annotate_gate_failure(
            "hindi", lexical_status="REVIEW", speaker_status="MATCH",
            mastering_status="TECHNICAL_PASS", detail="missing word"))
        self.assertTrue(emitted)
        self.assertIn("::error", text)
        self.assertIn("hindi: lexical=REVIEW", text)
        self.assertIn("missing word", text)
        # Only the failing gate is reported, so the line stays readable.
        self.assertNotIn("speaker=", text)

    def test_passing_repeat_is_silent_and_failures_report_error_or_returncode(self):
        from tools.repeated_narration_smoke import annotate_repeat_failure
        self.assertFalse(self._capture(lambda: annotate_repeat_failure(1, {"status": "PASS"}))[0])
        emitted, text = self._capture(lambda: annotate_repeat_failure(
            2, {"status": "FAIL", "error": "ValueError: duplicate seeded programme across repeats"}))
        self.assertTrue(emitted)
        self.assertIn("duplicate seeded programme", text)
        _emitted, fallback = self._capture(lambda: annotate_repeat_failure(3, {"status": "FAIL", "returncode": 1}))
        self.assertIn("returncode=1", fallback)

    def test_workflow_command_metacharacters_are_escaped(self):
        from tools.live_narration_smoke import _escape
        escaped = _escape("50% done\nnext\rmore")
        self.assertEqual(escaped, "50%25 done%0Anext%0Dmore")
        self.assertNotIn("\n", escaped)
