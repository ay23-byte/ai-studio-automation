"""Tests for the standardized pinned upstream-repository provisioning."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.upstream_repository import (
    UpstreamProvisionError,
    provision,
)


def _init_fixture_repo(path: Path) -> str:
    """Create a tiny local git repo; returns its full HEAD SHA."""
    path.mkdir(parents=True, exist_ok=True)
    for argument in (
        ["git", "init", "-q", str(path)],
        ["git", "-C", str(path), "config", "user.email", "fixture@example.org"],
        ["git", "-C", str(path), "config", "user.name", "Fixture"],
    ):
        subprocess.run(argument, check=True, timeout=60)
    (path / "marker.txt").write_text("upstream fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "marker.txt"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "fixture"], check=True, timeout=60)
    result = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                            check=True, timeout=60, capture_output=True, text=True)
    return result.stdout.strip()


class UpstreamRepositoryProvisionTests(unittest.TestCase):
    def test_provisions_pinned_commit_and_writes_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "upstream"
            commit = _init_fixture_repo(source)
            dest = Path(tmp) / "checkouts" / "fixture"
            record = provision(str(source), commit, dest, allow_local_paths=True)
            self.assertEqual(record["schema"], "studio.upstream_provenance.v1")
            self.assertEqual(record["pinned_commit"], commit)
            self.assertEqual(record["resolved_head"], commit)
            self.assertTrue(record["clean_checkout"])
            self.assertFalse(record["reused_existing_checkout"])
            sidecar = Path(tmp) / "checkouts" / "fixture.upstream.json"
            self.assertTrue(sidecar.is_file())
            self.assertEqual(json.loads(sidecar.read_text())["pinned_commit"], commit)
            self.assertEqual((dest / "marker.txt").read_text().strip(), "upstream fixture")

    def test_reuses_existing_checkout_at_the_pinned_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "upstream"
            commit = _init_fixture_repo(source)
            dest = Path(tmp) / "fixture"
            first = provision(str(source), commit, dest, allow_local_paths=True)
            second = provision(str(source), commit, dest, allow_local_paths=True)
            self.assertFalse(first["reused_existing_checkout"])
            self.assertTrue(second["reused_existing_checkout"])

    def test_refuses_to_silently_switch_an_existing_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "upstream"
            commit = _init_fixture_repo(source)
            (source / "marker.txt").write_text("second commit\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(source), "add", "marker.txt"], check=True, timeout=60)
            subprocess.run(["git", "-C", str(source), "commit", "-q", "-m", "second"], check=True, timeout=60)
            second = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"],
                                    check=True, timeout=60, capture_output=True, text=True).stdout.strip()
            dest = Path(tmp) / "fixture"
            provision(str(source), commit, dest, allow_local_paths=True)
            with self.assertRaises(UpstreamProvisionError) as raised:
                provision(str(source), second, dest, allow_local_paths=True)
            self.assertIn("refusing to switch", str(raised.exception))
            self.assertEqual(
                subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], timeout=60,
                               capture_output=True, text=True).stdout.strip(),
                commit)

    def test_shallow_clone_with_older_pin_fetches_the_pinned_commit(self):
        """A pin older than the default-branch tip must not fail on a shallow clone."""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "upstream"
            first = _init_fixture_repo(source)
            (source / "marker.txt").write_text("second commit\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(source), "add", "marker.txt"], check=True, timeout=60)
            subprocess.run(["git", "-C", str(source), "commit", "-q", "-m", "second"], check=True, timeout=60)
            dest = Path(tmp) / "fixture"
            record = provision(f"file://{source}", first, dest, allow_local_paths=True, shallow=True)
            self.assertEqual(record["resolved_head"], first)
            self.assertEqual((dest / "marker.txt").read_text().strip(), "upstream fixture")

    def test_wrong_commit_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "upstream"
            commit = _init_fixture_repo(source)
            dest = Path(tmp) / "fixture"
            wrong = "0" * 40
            with self.assertRaises(UpstreamProvisionError):
                provision(str(source), wrong, dest, allow_local_paths=True)
            self.assertFalse((Path(tmp) / "fixture.upstream.json").is_file())

    def test_invalid_inputs_are_refused_before_any_git_call(self):
        with tempfile.TemporaryDirectory() as tmp, patch("core.upstream_repository._run") as runner:
            with self.assertRaises(UpstreamProvisionError):
                provision("http://github.com/owner/repo.git", "0" * 40, Path(tmp) / "a")
            with self.assertRaises(UpstreamProvisionError):
                provision("https://github.com/owner/repo.git", "abc123", Path(tmp) / "b")
            runner.assert_not_called()

    def test_clone_failure_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp, patch("core.upstream_repository._run",
                                                         side_effect=subprocess.TimeoutExpired(cmd="git", timeout=60)):
            with self.assertRaises(UpstreamProvisionError):
                provision("https://github.com/owner/repo.git", "1" * 40, Path(tmp) / "fixture")
            self.assertFalse((Path(tmp) / "fixture").exists())


if __name__ == "__main__":
    unittest.main()
