"""Evidence persistence: bounded allowlist, secret fail-closed, never breaks a build."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ci.persist_build_evidence import (collect, newest_job_dir,
                                               MAX_FILE_BYTES, ALLOWLIST)

ROOT = Path(__file__).resolve().parents[1]


def _job(tmp: Path, files: dict, name="job_42") -> Path:
    job = tmp / name
    job.mkdir(parents=True, exist_ok=True)
    for relative, content in files.items():
        target = job / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (job / "checkpoint.json").write_text("{}", encoding="utf-8")
    return job


class EvidenceTests(unittest.TestCase):
    def test_allowlisted_files_are_persisted_with_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = _job(root, {
                "script.json": json.dumps({"title": "Wave", "narration": "84 cycles"}),
                "voice_timings.json": json.dumps([{"start": 0.0, "end": 0.4, "word": "84"}]),
                "gate.json": json.dumps({"status": "PASS"}),
            })
            index = collect(job, "123", "shorts", root / "state")
            self.assertEqual({row["path"] for row in index["persisted"]},
                             {"script.json", "voice_timings.json", "gate.json"})
            persisted = root / "state" / "evidence" / "shorts" / "123" / "script.json"
            self.assertEqual(json.loads(persisted.read_text(encoding="utf-8"))["title"], "Wave")
            for row in index["persisted"]:
                self.assertEqual(row["sha256"],
                                 __import__("hashlib").sha256(
                                     (root / "state" / "evidence" / "shorts" / "123" / row["path"])
                                     .read_bytes()).hexdigest())
            self.assertTrue((root / "state" / "evidence" / "shorts" / "123" / "index.json").is_file())

    def test_secret_shaped_values_are_redacted_and_leakers_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = _job(root, {
                "script.json": json.dumps({"note": "call AIza0123456789abcdefghijklmnopqrst"})
            })
            index = collect(job, "124", "shorts", root / "state")
            persisted = (root / "state" / "evidence" / "shorts" / "124" / "script.json")
            self.assertIn("[REDACTED]", persisted.read_text(encoding="utf-8"))
            self.assertNotIn("AIza0123456789", persisted.read_text(encoding="utf-8"))
            # A shape the redactor does not normalize must fail closed.
            sneaky = json.dumps({"blob": "xoxb-" + "a" * 30})
            (job / "gate.json").write_text(sneaky, encoding="utf-8")
            index2 = collect(job, "125", "shorts", root / "state")
            gates = [row for row in index2["skipped"] if row["path"] == "gate.json"]
            self.assertEqual(gates[0]["reason"], "secret_shape_survived_redaction")

    def test_budgets_and_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            big = json.dumps({"pad": "x" * (MAX_FILE_BYTES + 1)})
            files = {relative: big for relative in ("package_audit.json", "production_scorecard.json")}
            job = _job(root, files)
            index = collect(job, "126", "longform", root / "state")
            reasons = {row["path"]: row["reason"] for row in index["skipped"]}
            self.assertEqual(reasons["package_audit.json"], "too_large")
            self.assertEqual(reasons["gate.json"], "missing")
            self.assertEqual(index["persisted"], [])
            # Non-JSON garbage is skipped, not persisted.
            (job / "script.json").write_text("{truncated", encoding="utf-8")
            index2 = collect(job, "127", "shorts", root / "state")
            self.assertTrue(any(row["path"] == "script.json"
                                and row["reason"].startswith("unreadable:")
                                for row in index2["skipped"]))

    def test_newest_job_dir_prefers_recent_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _job(root, {}, name="job_7")
            latest = _job(root, {}, name="job_9")
            os_utime = __import__("os").utime
            os_utime(latest / "checkpoint.json", (2000000000, 2000000000))
            self.assertEqual(newest_job_dir(root).name, "job_9")
            empty = root / "job_11"
            empty.mkdir()
            self.assertEqual(newest_job_dir(root).name, "job_9")
            self.assertIsNone(newest_job_dir(root / "nonexistent"))

    def test_collect_never_persists_outside_the_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = _job(root, {
                "final.mp4.json": "{}",           # not allowlisted by name
                "checkpoint.json": "{}",           # explicitly not in the allowlist
                "script.json": "{}",
            })
            index = collect(job, "128", "shorts", root / "state")
            self.assertEqual([row["path"] for row in index["persisted"]], ["script.json"])


if __name__ == "__main__":
    unittest.main()


class FlatLayoutTests(unittest.TestCase):
    def test_flat_layout_reads_build_root_directly(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outdir = root / "rendered"
            outdir.mkdir()
            (outdir / "production_scorecard.json").write_text('{"score": 0}', encoding="utf-8")
            (outdir / "audio_production_report.json").write_text('{"ducking": true}', encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(root.parent / "nonexistent")] if False else
                [sys.executable, "-m", "scripts.ci.persist_build_evidence",
                 "--pipeline", "news", "--layout", "flat",
                 "--build-root", str(outdir), "--state-dir", str(root / "state"),
                 "--run-id", "n1"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            persisted = root / "state" / "evidence" / "news" / "n1" / "production_scorecard.json"
            self.assertEqual(json.loads(persisted.read_text(encoding="utf-8"))["score"], 0)
