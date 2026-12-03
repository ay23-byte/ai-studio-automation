"""Crash and duplicate-safety checks for local upload intents (offline)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.upload_guard import (ReviewPackageBusy, UploadIntent, UploadReconciliationRequired,
                               review_package_lock)


class UploadIntentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.marker = "AI-STUDIO-REVIEWED-SHA256:" + "a" * 64
        self.digest = "a" * 64

    def intent(self):
        return UploadIntent(self.root, self.marker, self.digest)

    def test_process_death_leaves_intent_and_never_blindly_retries(self):
        program = (
            "import os,sys; from pathlib import Path; from core.upload_guard import UploadIntent; "
            "UploadIntent(Path(sys.argv[1]), sys.argv[2], sys.argv[3]).begin(lambda _: None); os._exit(17)"
        )
        completed = subprocess.run([sys.executable, "-c", program, str(self.root), self.marker, self.digest],
                                   cwd=Path(__file__).resolve().parents[1], timeout=30, check=False)
        self.assertEqual(completed.returncode, 17)
        self.assertEqual(json.loads((self.root / "upload_intent.json").read_text())["status"], "pending")
        lookup = Mock(return_value=None)
        with self.assertRaisesRegex(UploadReconciliationRequired, "unresolved"):
            self.intent().begin(lookup)
        lookup.assert_called_once_with(self.marker)

    def test_known_remote_id_is_reused_after_a_crash_or_readback_failure(self):
        self.assertIsNone(self.intent().begin(lambda _: None))
        self.intent().unverified("video-123")
        self.assertEqual(self.intent().begin(lambda _: "video-123"), "video-123")
        self.intent().verified("video-123")
        record = json.loads((self.root / "upload_intent.json").read_text())
        self.assertEqual(record["status"], "verified")
        self.assertEqual(record["youtube_id"], "video-123")

    def test_mismatch_missing_marker_corrupt_record_and_lookup_failure_block(self):
        self.intent().begin(lambda _: None)
        self.intent().unverified("video-123")
        with self.assertRaises(UploadReconciliationRequired):
            self.intent().begin(lambda _: "different-id")
        with self.assertRaises(UploadReconciliationRequired):
            UploadIntent(self.root, self.marker, "b" * 64).begin(lambda _: "video-123")
        with self.assertRaisesRegex(RuntimeError, "API unavailable"):
            self.intent().begin(Mock(side_effect=RuntimeError("API unavailable")))
        (self.root / "upload_intent.json").write_text("{broken")
        with self.assertRaisesRegex(UploadReconciliationRequired, "unreadable"):
            self.intent().begin(lambda _: "video-123")

    def test_broken_intent_symlink_is_not_treated_as_a_first_attempt(self):
        try:
            (self.root / "upload_intent.json").symlink_to(self.root / "missing.json")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are unavailable")
        with self.assertRaisesRegex(UploadReconciliationRequired, "unreadable"):
            self.intent().begin(lambda _: None)
        self.assertTrue((self.root / "upload_intent.json").is_symlink())

    def test_package_lock_is_outside_rebuilt_directory_and_excludes_other_processes(self):
        package = self.root / "package"
        package.mkdir()
        program = (
            "import sys; from pathlib import Path; "
            "from core.upload_guard import ReviewPackageBusy, review_package_lock; "
            "p=Path(sys.argv[1]); "
            "\ntry:\n with review_package_lock(p): pass\n"
            "except ReviewPackageBusy: sys.exit(19)\n"
        )
        with review_package_lock(package):
            completed = subprocess.run([sys.executable, "-c", program, str(package)],
                                       cwd=Path(__file__).resolve().parents[1], timeout=30, check=False)
            self.assertEqual(completed.returncode, 19)
            with self.assertRaises(ReviewPackageBusy):
                with review_package_lock(package):
                    pass
        # The same inode is retained for future lockers; deleting the package
        # itself cannot replace it or break exclusion.
        lock = self.root / ".package.review-package.lock"
        self.assertTrue(lock.is_file())
        package.rmdir()
        with review_package_lock(package):
            self.assertTrue(lock.is_file())
        self.assertEqual(subprocess.run([sys.executable, "-c", program, str(package)],
                                        cwd=Path(__file__).resolve().parents[1], timeout=30).returncode, 0)

    def test_local_release_entry_points_and_decision_writer_share_the_package_lock(self):
        from core import config, news_private_release, publish
        from scripts import apply_review_decisions

        package = self.root / "job_7" / "shared_review_package"
        with patch.object(config, "BUILD_DIR", self.root), \
             patch.object(publish, "_publish_job_locked") as normal, \
             patch.object(news_private_release, "_publish_news_job_locked") as news, \
             patch.object(apply_review_decisions, "_apply_decisions_locked") as decisions, \
             review_package_lock(package):
            with self.assertRaisesRegex(RuntimeError, "already in progress"):
                publish.publish_job(7)
            with self.assertRaisesRegex(news_private_release.NewsAutoReleaseBlocked, "already in progress"):
                news_private_release.publish_news_job(7)
            with self.assertRaisesRegex(ValueError, "already in progress"):
                apply_review_decisions.apply_decisions(package, "decisions.json")
        normal.assert_not_called()
        news.assert_not_called()
        decisions.assert_not_called()

    def test_documentary_release_shares_the_package_lock(self):
        from scripts import upload_documentary_artifact as documentary

        artifact = self.root / "artifact"
        build = artifact / "build" / "job_7"
        build.mkdir(parents=True)
        metadata = build / "release_metadata.json"
        package = build / "shared_review_package"
        with patch.object(documentary, "_find_release_metadata", return_value=(metadata, {})), \
             patch.object(documentary, "_upload_artifact_locked") as upload, review_package_lock(package):
            with self.assertRaisesRegex(RuntimeError, "already in progress"):
                documentary.upload_automated_artifact(artifact, "42")
        upload.assert_not_called()

    def test_process_exit_releases_package_lock_without_unlinking_it(self):
        package = self.root / "package"
        program = ("import os,sys; from pathlib import Path; from core.upload_guard import review_package_lock; "
                   "\nwith review_package_lock(Path(sys.argv[1])): os._exit(17)")
        completed = subprocess.run([sys.executable, "-c", program, str(package)],
                                   cwd=Path(__file__).resolve().parents[1], timeout=30, check=False)
        self.assertEqual(completed.returncode, 17)
        with review_package_lock(package):
            self.assertTrue((self.root / ".package.review-package.lock").is_file())


if __name__ == "__main__":
    unittest.main()
