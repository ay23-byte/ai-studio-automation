"""Milestone 8: private-only upload, read-back and duplicate prevention."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.review_package_fixture import approve, fake_media, make_package
from src.production_v2.config import V2Config
from src.production_v2.models import QualityReport, UploadResult
from src.production_v2.publishing import PrivatePublisher, UploaderAdapter


class FakeUploader:
    def __init__(self, *, privacy="private", publish_at=None, fail=False, channel_id="UC-channel"):
        self.privacy = privacy
        self.publish_at = publish_at
        self.fail = fail
        self.channel_id = channel_id
        self.calls = 0
        self.reconciliations = []
        digest = hashlib.sha256(b"\0" * 4096).hexdigest()
        self.remote_metadata = {"title": "Test title",
                                "description": f"Test description\n\nAI-STUDIO-REVIEWED-SHA256:{digest}\n\nPV2-CONTENT:{digest}:v1",
                                "tags": ["physics"], "categoryId": "27"}
        self.synthetic = None

    def verify_channel(self) -> dict:
        return {"verified": True, "id": self.channel_id, "handle": "@engineeringphysics-n5g"}

    def upload(self, video: Path, title: str, description: str, tags: list,
               *, privacy_status: str, disable_scheduling: bool, marker: str,
               category_id: str, contains_synthetic: bool | None, expected_sha256: str) -> str:
        self.calls += 1
        assert privacy_status == "private"
        assert disable_scheduling is True
        assert marker.startswith("PV2-CONTENT:")
        assert hashlib.sha256(video.read_bytes()).hexdigest() == expected_sha256
        if self.fail:
            raise RuntimeError("quota exceeded")
        self.remote_metadata = {"title": title, "description": description + "\n\n" + marker,
                                "tags": tags, "categoryId": category_id}
        self.synthetic = contains_synthetic
        return "VIDEO123"

    def reconcile_existing(self, video, title, description, tags, *, marker, category_id,
                           contains_synthetic, expected_sha256, expected_existing_id):
        assert hashlib.sha256(video.read_bytes()).hexdigest() == expected_sha256
        self.reconciliations.append(expected_existing_id)
        return expected_existing_id

    def find_private_video_by_marker(self, marker: str) -> str | None:
        return None

    def get_video_release_snapshot(self, video_id: str) -> dict:
        return {"found": True, "privacy_status": self.privacy, "publish_at": self.publish_at,
                "upload_status": "uploaded", "channel_id": self.channel_id,
                "metadata": self.remote_metadata, "contains_synthetic": self.synthetic}


def quality(passed: bool = True) -> QualityReport:
    report = QualityReport()
    if passed:
        for field in QualityReport.FIELD_NAMES:
            setattr(report, field, "PASS")
    return report.finalize()


class PublishingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = fake_media("shortform")
        self.media.__enter__()
        package = self.root / "shared_review_package"
        package.mkdir()
        self.manifest = make_package(package)
        (package / "review_decisions.json").write_text(json.dumps(approve(package)))
        self.video = self.root / "video.mp4"
        self.video.write_bytes((package / "video.mp4").read_bytes())
        self.digest = hashlib.sha256(self.video.read_bytes()).hexdigest()
        self.config = V2Config.from_env({"PV2_UPLOAD": "1"})

    def tearDown(self):
        self.media.__exit__(None, None, None)
        self.tmp.cleanup()

    def publisher(self) -> PrivatePublisher:
        return PrivatePublisher(self.root / "ledger.json", self.config)

    def test_quality_rejection_never_calls_uploader(self):
        uploader = FakeUploader()
        result = self.publisher().publish(video=self.video, metadata={"title": "Test title"},
                                          quality=quality(False), uploader=uploader)
        self.assertEqual(result.state, "QUALITY_REJECTED")
        self.assertEqual(uploader.calls, 0)

    def test_disabled_upload_is_skipped(self):
        self.config.upload_enabled = False
        uploader = FakeUploader()
        result = self.publisher().publish(video=self.video, metadata={"title": "Test title"},
                                          quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "SKIPPED")
        self.assertEqual(uploader.calls, 0)

    def test_package_build_lock_blocks_v2_release_before_any_upload(self):
        from core.upload_guard import review_package_lock
        uploader = FakeUploader()
        with review_package_lock(self.root / "shared_review_package"):
            result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertIn("already in progress", result.error)
        self.assertEqual(uploader.calls, 0)

    def test_machine_qa_cannot_replace_a_missing_or_stale_human_review(self):
        path = self.root / "shared_review_package" / "review_decisions.json"
        original = path.read_text()
        uploader = FakeUploader()
        path.unlink()
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "REVIEW_REQUIRED")
        decisions = json.loads(original)
        decisions["video_sha256"] = "f" * 64
        path.write_text(json.dumps(decisions))
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "REVIEW_REQUIRED")
        self.assertEqual(uploader.calls, 0)

    def test_changed_metadata_or_spoofed_content_hash_cannot_upload(self):
        uploader = FakeUploader()
        result = self.publisher().publish(video=self.video, metadata={"title": "Unreviewed"},
                                          quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "REVIEW_REQUIRED")
        self.assertIn("differs", result.error)
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader,
                                          content_hash="not-the-file-hash")
        self.assertEqual(result.state, "REVIEW_REQUIRED")
        self.assertEqual(uploader.calls, 0)

    def test_id_from_failed_readback_is_kept_in_the_ledger(self):
        from core.uploader import UploadVerificationError
        uploader = FakeUploader()
        def uncertain(*args, **kwargs):
            raise UploadVerificationError("uncertain-123", "API read-back failed")
        uploader.upload = uncertain
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "uncertain-123")
        self.assertEqual(json.loads((self.root / "last_upload_result.json").read_text())["video_id"], "uncertain-123")

    def test_private_upload_is_verified_and_recorded(self):
        uploader = FakeUploader()
        result = self.publisher().publish(video=self.video, metadata={"title": "Test title"},
                                          quality=quality(), uploader=uploader,
                                          content_hash=self.digest)
        self.assertEqual(result.state, "UPLOADED_PRIVATE")
        self.assertEqual(result.video_id, "VIDEO123")
        self.assertEqual(result.privacy, "private")
        self.assertTrue(result.uploaded_at)

    def test_wrong_privacy_readback_blocks_success(self):
        uploader = FakeUploader(privacy="public")
        result = self.publisher().publish(video=self.video, metadata={"title": "Test title"},
                                          quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertIn("privacy", result.error)

    def test_scheduled_publish_time_blocks_success(self):
        uploader = FakeUploader(publish_at="2026-11-20T00:00:00Z")
        result = self.publisher().publish(video=self.video, metadata={"title": "Test title"},
                                          quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")

    def test_retry_reuses_marker_and_never_uploads_twice(self):
        uploader = FakeUploader()
        publisher = self.publisher()
        kwargs = dict(video=self.video, metadata={"title": "Test title"}, quality=quality(),
                      uploader=uploader, content_hash=self.digest)
        first = publisher.publish(**kwargs)
        second = publisher.publish(**kwargs)
        self.assertEqual(first.state, "UPLOADED_PRIVATE")
        self.assertEqual(second.state, "UPLOADED_PRIVATE")
        self.assertTrue(second.reused_existing_upload)
        self.assertEqual(uploader.calls, 1)
        self.assertEqual(uploader.reconciliations, ["VIDEO123"])

    def test_known_id_reuse_must_honour_an_unresolved_content_intent(self):
        from core.upload_guard import UploadIntent
        from src.production_v2.publishing import ExistingUploaderAdapter
        content_dir = self.root / "build" / ".content-upload" / self.digest
        content_dir.mkdir(parents=True)
        identity = "AI-STUDIO-REVIEWED-SHA256:" + self.digest
        UploadIntent(content_dir, identity, self.digest).begin(lambda _: None)
        marker = f"PV2-CONTENT:{self.digest}:v1"
        (self.root / "ledger.json").write_text(json.dumps([
            {"marker": marker, "state": "UPLOAD_UNVERIFIED", "video_id": "known-id"}]))
        with patch("core.uploader._cfg.BUILD_DIR", self.root / "build"), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC-channel"}), \
             patch("core.uploader.find_private_video_by_marker", return_value=None), \
             patch("core.uploader._upload_private") as insert, \
             patch("core.uploader.get_video_release_snapshot") as readback:
            result = self.publisher().publish(video=self.video, metadata={}, quality=quality(),
                                              uploader=ExistingUploaderAdapter())
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "known-id")
        self.assertIn("unresolved", result.error)
        insert.assert_not_called()
        readback.assert_not_called()
        self.assertEqual(json.loads((content_dir / "upload_intent.json").read_text())["status"], "pending")

    def test_known_id_reuse_respects_a_busy_content_lock(self):
        from filelock import FileLock
        from src.production_v2.publishing import ExistingUploaderAdapter
        content_dir = self.root / "build" / ".content-upload" / self.digest
        content_dir.mkdir(parents=True)
        marker = f"PV2-CONTENT:{self.digest}:v1"
        (self.root / "ledger.json").write_text(json.dumps([
            {"marker": marker, "state": "UPLOAD_UNVERIFIED", "video_id": "known-id"}]))
        with patch("core.uploader._cfg.BUILD_DIR", self.root / "build"), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC-channel"}), \
             patch("core.uploader._upload_private") as insert, \
             FileLock(str(content_dir / "upload.lock"), timeout=0):
            result = self.publisher().publish(video=self.video, metadata={}, quality=quality(),
                                              uploader=ExistingUploaderAdapter())
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "known-id")
        self.assertIn("already in progress", result.error)
        insert.assert_not_called()

    def test_known_id_reuse_refuses_a_conflicting_content_marker(self):
        from src.production_v2.publishing import ExistingUploaderAdapter
        marker = f"PV2-CONTENT:{self.digest}:v1"
        (self.root / "ledger.json").write_text(json.dumps([
            {"marker": marker, "state": "UPLOAD_UNVERIFIED", "video_id": "known-id"}]))
        with patch("core.uploader._cfg.BUILD_DIR", self.root / "build"), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC-channel"}), \
             patch("core.uploader.find_private_video_by_marker", return_value="different-id"), \
             patch("core.uploader._upload_private") as insert:
            result = self.publisher().publish(video=self.video, metadata={}, quality=quality(),
                                              uploader=ExistingUploaderAdapter())
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "known-id")
        self.assertIn("different video", result.error)
        insert.assert_not_called()

    def test_known_id_reuse_runs_the_shared_content_guard_and_never_inserts(self):
        from src.production_v2.publishing import ExistingUploaderAdapter
        marker = f"PV2-CONTENT:{self.digest}:v1"
        (self.root / "ledger.json").write_text(json.dumps([
            {"marker": marker, "state": "UPLOAD_UNVERIFIED", "video_id": "VIDEO123"}]))
        snapshot = FakeUploader().get_video_release_snapshot("VIDEO123")
        channel = {"verified": True, "id": "UC-channel", "handle": "@engineeringphysics-n5g"}
        youtube = MagicMock()
        with patch("core.uploader._cfg.BUILD_DIR", self.root / "build"), \
             patch("core.uploader.verify_channel", return_value=channel), \
             patch("core.uploader.find_private_video_by_marker", return_value="VIDEO123"), \
             patch("core.uploader._creds"), patch("core.uploader.build", return_value=youtube), \
             patch("core.uploader.get_video_release_snapshot", return_value=snapshot):
            result = self.publisher().publish(video=self.video, metadata={}, quality=quality(),
                                              uploader=ExistingUploaderAdapter())
        self.assertEqual(result.state, "UPLOADED_PRIVATE", result.error)
        self.assertTrue(result.reused_existing_upload)
        youtube.videos.return_value.insert.assert_not_called()
        record = json.loads((self.root / "build" / ".content-upload" / self.digest / "upload_intent.json").read_text())
        self.assertEqual((record["status"], record["youtube_id"]), ("verified", "VIDEO123"))

    def test_older_adapter_without_safe_reconciliation_cannot_reuse_id(self):
        uploader = FakeUploader()
        uploader.find_private_video_by_marker = lambda _: "REMOTE123"
        uploader.reconcile_existing = None
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "REMOTE123")
        self.assertIn("cannot reconcile", result.error)
        self.assertEqual(uploader.calls, 0)

    def test_unverified_channel_never_uploads(self):
        uploader = FakeUploader()
        uploader.verify_channel = lambda: {"verified": False, "id": "wrong"}
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(uploader.calls, 0)

    def test_retry_checks_privacy_again_and_keeps_video_id(self):
        uploader = FakeUploader()
        publisher = self.publisher()
        args = dict(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(publisher.publish(**args).state, "UPLOADED_PRIVATE")
        uploader.privacy = "public"
        result = publisher.publish(**args)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "VIDEO123")
        self.assertEqual(uploader.calls, 1)

    def test_failed_readback_retries_without_second_upload(self):
        uploader = FakeUploader(privacy="public")
        publisher = self.publisher()
        args = dict(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(publisher.publish(**args).state, "UPLOAD_FAILED")
        uploader.privacy = "private"
        self.assertEqual(publisher.publish(**args).state, "UPLOADED_PRIVATE")
        self.assertEqual(uploader.calls, 1)

    def test_ambiguous_upload_failure_does_not_retry_blindly(self):
        uploader = FakeUploader(fail=True)
        publisher = self.publisher()
        args = dict(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        publisher.publish(**args)
        uploader.fail = False
        result = publisher.publish(**args)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertIn("unknown", result.error)
        self.assertEqual(uploader.calls, 1)

    def test_missing_video_channel_blocks_success(self):
        uploader = FakeUploader()
        uploader.get_video_release_snapshot = lambda _: {"found": True, "privacy_status": "private"}
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(result.video_id, "VIDEO123")

    def test_remote_marker_is_reused_and_verified(self):
        uploader = FakeUploader()
        uploader.find_private_video_by_marker = lambda _: "REMOTE123"
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOADED_PRIVATE")
        self.assertEqual(result.video_id, "REMOTE123")
        self.assertTrue(result.reused_existing_upload)
        self.assertEqual(uploader.calls, 0)

    def test_marker_lookup_failure_never_uploads(self):
        uploader = FakeUploader()
        def fail_lookup(_):
            raise RuntimeError("lookup unavailable")
        uploader.find_private_video_by_marker = fail_lookup
        result = self.publisher().publish(video=self.video, metadata={}, quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertEqual(uploader.calls, 0)

    def test_upload_exception_is_recorded_without_hiding_video(self):
        uploader = FakeUploader(fail=True)
        result = self.publisher().publish(video=self.video, metadata={"title": "Test title"},
                                          quality=quality(), uploader=uploader)
        self.assertEqual(result.state, "UPLOAD_FAILED")
        self.assertTrue(self.video.is_file())
        self.assertTrue((self.root / "last_upload_result.json").is_file())


if __name__ == "__main__":
    unittest.main()
