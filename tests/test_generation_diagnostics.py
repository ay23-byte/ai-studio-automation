"""Rejected generation diagnostics are opt-in, isolated, redacted and non-authorizing."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.generation_diagnostics import RejectedLongformRecorder
from tests.test_claim_integrity import documentary_script


class GenerationDiagnosticsTests(unittest.TestCase):
    def test_disabled_recorder_creates_nothing(self):
        recorder = RejectedLongformRecorder(None)
        self.assertIsNone(recorder.root)
        recorder.record(documentary_script(), 1, "editorial", ValueError("reject"))

    def test_records_are_separate_redacted_and_do_not_mutate_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            first = RejectedLongformRecorder(directory)
            second = RejectedLongformRecorder(directory)
            script = documentary_script()
            fake_secret = "gsk_" + "A" * 16
            script["api_key"] = "private value"
            script["fact_check_notes"] = f"A generated note containing {fake_secret}"
            first.record(script, 1, "editorial", ValueError(f"provider said {fake_secret}"))
            second.record(script, 1, "research", ValueError("reject"))
            files = list(Path(directory).glob("run-*/attempt-*.json"))
            self.assertEqual(len(files), 2)
            self.assertNotEqual(first.root, second.root)
            payload = json.loads((first.root / "attempt-01-editorial.json").read_text())
            self.assertEqual(payload["status"], "REJECTED_NOT_FOR_RELEASE")
            self.assertEqual(payload["candidate"]["api_key"], "[REDACTED]")
            self.assertNotIn(fake_secret, json.dumps(payload))
            self.assertEqual(script["api_key"], "private value")
            self.assertIn(fake_secret, script["fact_check_notes"])

    def test_annotations_expose_only_sanitized_issue_codes_not_candidate_text(self):
        from scripts.annotate_generation_diagnostics import summarize
        with tempfile.TemporaryDirectory() as directory:
            recorder = RejectedLongformRecorder(directory)
            script = documentary_script()
            script["sections"][2]["claim_refs"].remove("C6")
            script["sections"][0]["narration"] += " Private phrase must not appear."
            recorder.record(script, 1, "editorial", ValueError("confidential provider response"))
            lines = summarize(Path(directory))
            joined = "\n".join(lines)
            self.assertIn("claim_orphaned | claim C6", joined)
            self.assertIn("no release is authorized", joined)
            self.assertNotIn("Private phrase", joined)
            self.assertNotIn("confidential provider response", joined)
            payload_path = next(Path(directory).glob("run-*/attempt-*.json"))
            payload = json.loads(payload_path.read_text())
            payload["claim_integrity"]["issues"][0]["claim_id"] = "C1\n::error::injected"
            payload["claim_integrity"]["issues"][0]["code"] = "bad\n::error::injected"
            payload_path.write_text(json.dumps(payload))
            joined = "\n".join(summarize(Path(directory)))
            self.assertNotIn("::error::", joined)
            self.assertIn("Issue code: unknown", joined)

    def test_unavailable_claim_report_is_not_described_as_zero_errors(self):
        from scripts.annotate_generation_diagnostics import summarize
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run-123"
            run.mkdir()
            (run / "attempt-01-preflight.json").write_text(json.dumps({
                "status": "REJECTED_NOT_FOR_RELEASE", "attempt": 1, "failed_stage": "preflight",
                "claim_integrity": {"status": "unavailable"}}))
            text = " ".join(summarize(Path(directory)))
            self.assertIn("report unavailable", text)
            self.assertNotIn("0 claim-integrity errors", text)

    def test_unwritable_diagnostics_never_replace_the_original_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            not_a_directory = Path(directory) / "file"
            not_a_directory.write_text("keep")
            recorder = RejectedLongformRecorder(not_a_directory)
            recorder.record(documentary_script(), 1, "editorial", ValueError("original failure"))
            self.assertEqual(not_a_directory.read_text(), "keep")


    def test_language_repair_failures_are_summarized_for_annotations(self):
        from scripts.annotate_generation_diagnostics import language_repair_failures
        with tempfile.TemporaryDirectory() as directory:
            # Missing file: nothing to annotate.
            self.assertEqual(language_repair_failures(Path(directory)), [])
            payload = {
                "language": "hinglish",
                "error": "Hinglish narration has only 140/2167 Hindi words in Devanagari; at least 12% is required.",
                "failures": ["groq: HTTP 401 unauthorized", "cerebras: response missing sections"],
            }
            (Path(directory) / "language-repair-failures.json").write_text(json.dumps(payload))
            lines = language_repair_failures(Path(directory))
            joined = "\n".join(lines)
            self.assertIn("Language repair for hinglish failed everywhere", joined)
            self.assertIn("at least 12% is required", joined)
            self.assertIn("groq: HTTP 401 unauthorized", joined)
            self.assertIn("cerebras: response missing sections", joined)

    def test_language_repair_failures_reach_the_github_annotation_channel(self):
        from scripts.annotate_generation_diagnostics import main
        with tempfile.TemporaryDirectory() as directory:
            payload = {"language": "hinglish", "error": "chapter 3 is English-only",
                       "failures": ["groq: rejected"]}
            (Path(directory) / "language-repair-failures.json").write_text(json.dumps(payload))
            import io
            from contextlib import redirect_stdout
            captured = io.StringIO()
            with patch.dict("os.environ", {"GITHUB_ACTIONS": "true"}), redirect_stdout(captured):
                self.assertEqual(main(["--directory", directory]), 0)
            text = captured.getvalue()
            self.assertIn("::warning title=Unapproved generation diagnostic::Language repair for hinglish", text)
            self.assertIn("groq: rejected", text)

if __name__ == "__main__":
    unittest.main()
