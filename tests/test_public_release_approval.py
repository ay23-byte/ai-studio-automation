"""Public scheduling is bound to reviewed bytes, metadata, channel and time."""
import copy
import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import config, public_release, uploader


class PublicReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        build = root / "build"
        build_dir = build / "job_4"
        build_dir.mkdir(parents=True)
        self.video = root / "render.mp4"
        self.video.write_bytes(b"reviewed video bytes")
        self.digest = hashlib.sha256(self.video.read_bytes()).hexdigest()
        (build_dir / "upload_result.json").write_text(json.dumps({
            "status": "uploaded", "youtube_id": "yt123", "privacy_verified": True,
            "video_sha256": self.digest, "channel_id": "UC_channel",
        }), encoding="utf-8")
        self.row = {"id": 4, "youtube_id": "yt123", "video_path": str(self.video), "scheduled_at": None}
        self.when = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)
        self.youtube = MagicMock()
        self.remote = {"found": True, "privacy_status": "private", "publish_at": None,
                       "upload_status": "processed", "channel_id": "UC_channel",
                       "metadata": {"title": "Reviewed title", "tags": ["history"],
                                    "description": f"Sources\nAI-STUDIO-REVIEWED-SHA256:{self.digest}",
                                    "categoryId": "27", "thumbnails": {"default": {"url": "https://example.org/a"}}}}
        patches = [patch.object(config, "BUILD_DIR", build),
                   patch("core.db.get_video", side_effect=lambda job: self.row if job == 4 else None),
                   patch("core.local_review.review_status", return_value={"ok": True, "video_sha256": self.digest}),
                   patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_channel"}),
                   patch("core.uploader.get_video_release_snapshot", side_effect=lambda *a, **k: copy.deepcopy(self.remote)),
                   patch("core.uploader._creds"), patch("core.uploader.build", return_value=self.youtube)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def _approve(self):
        prepared = public_release.prepare(4, self.when)
        record = public_release.approve(4, self.when, prepared["snapshot_sha256"],
                                        reviewer="Reviewer", notes="I checked the exact video and metadata.")
        return prepared, record

    def test_approval_records_exact_snapshot_and_is_private_on_disk(self):
        prepared, record = self._approve()
        self.assertEqual(record["snapshot"]["video_sha256"], self.digest)
        self.assertEqual(record["snapshot"]["metadata"]["title"], "Reviewed title")
        path = Path(config.BUILD_DIR) / "job_4" / public_release.APPROVAL_FILE
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(public_release.assert_schedule_approved(4, "yt123", self.when)["snapshot_sha256"],
                         prepared["snapshot_sha256"])

    def test_environment_and_boolean_never_authorize_a_public_write(self):
        with patch.dict(os.environ, {"ALLOW_PUBLIC_PUBLISH": "1"}):
            with self.assertRaises(uploader.PublicPublishNotAuthorized):
                uploader.schedule_video("yt123", self.when, authorized=True)
            with self.assertRaises(uploader.PublicPublishNotAuthorized):
                uploader.schedule_video("yt123", self.when, authorized=True, job_id=4)
            with self.assertRaises(uploader.PublicPublishNotAuthorized):
                uploader.set_video_privacy("yt123", "public", authorized=True)
        self.youtube.videos.return_value.update.assert_not_called()

    def test_changing_remote_metadata_invalidates_approval_before_write(self):
        for key, value in (("title", "Changed title"), ("tags", ["changed"]),
                           ("categoryId", "25"), ("thumbnails", {"different": {}})):
            with self.subTest(field=key):
                self._approve()
                old = copy.deepcopy(self.remote["metadata"][key])
                self.remote["metadata"][key] = value
                with self.assertRaises(uploader.PublicPublishNotAuthorized):
                    uploader.schedule_video("yt123", self.when, job_id=4)
                self.youtube.videos.return_value.update.assert_not_called()
                self.remote["metadata"][key] = old

    def test_changing_the_render_or_time_invalidates_approval(self):
        self._approve()
        with self.assertRaises(uploader.PublicPublishNotAuthorized):
            uploader.schedule_video("yt123", self.when + timedelta(hours=1), job_id=4)
        self.video.write_bytes(b"a different render")
        with self.assertRaises(uploader.PublicPublishNotAuthorized):
            uploader.schedule_video("yt123", self.when, job_id=4)
        self.youtube.videos.return_value.update.assert_not_called()

    def test_approval_cannot_be_recorded_if_snapshot_changed_during_review(self):
        prepared = public_release.prepare(4, self.when)
        self.remote["metadata"]["title"] = "Changed after inspection"
        with self.assertRaisesRegex(public_release.PublicApprovalRequired, "changed"):
            public_release.approve(4, self.when, prepared["snapshot_sha256"],
                                   reviewer="Reviewer", notes="I reviewed the earlier version closely.")
        self.assertFalse((Path(config.BUILD_DIR) / "job_4" / public_release.APPROVAL_FILE).exists())

    def test_unverified_upload_or_wrong_channel_never_reaches_public_write(self):
        self._approve()
        self.remote["channel_id"] = "UC_somebody_else"
        with self.assertRaises(uploader.PublicPublishNotAuthorized):
            uploader.schedule_video("yt123", self.when, job_id=4)
        self.youtube.videos.return_value.update.assert_not_called()

    def test_schedule_succeeds_only_when_remote_readback_confirms_time(self):
        self._approve()
        def snapshot(*args, **kwargs):
            result = copy.deepcopy(self.remote)
            if self.youtube.videos.return_value.update.called:
                result["publish_at"] = self.when.isoformat()
            return result
        with patch("core.uploader.get_video_release_snapshot", side_effect=snapshot):
            uploader.schedule_video("yt123", self.when, job_id=4)
        self.youtube.videos.return_value.update.assert_called_once()

    def test_unconfirmed_schedule_is_an_error_not_success(self):
        self._approve()
        # The write request returns but the subsequent read-back is unchanged.
        with self.assertRaisesRegex(RuntimeError, "did not confirm"):
            uploader.schedule_video("yt123", self.when, job_id=4)
        self.youtube.videos.return_value.update.assert_called_once()

    def test_missing_changed_or_wrong_channel_receipt_cannot_be_approved(self):
        path = Path(config.BUILD_DIR) / "job_4" / "upload_result.json"
        original = json.loads(path.read_text())
        for key, value in (("video_sha256", None), ("video_sha256", "f" * 64),
                           ("channel_id", "UC_another"), ("privacy_verified", False)):
            with self.subTest(field=key, value=value):
                receipt = dict(original)
                receipt[key] = value
                path.write_text(json.dumps(receipt))
                with self.assertRaises(public_release.PublicApprovalRequired):
                    public_release.prepare(4, self.when)
        self.youtube.videos.return_value.update.assert_not_called()

    def test_synthetic_disclosure_change_invalidates_public_approval(self):
        self.remote["contains_synthetic"] = False
        self._approve()
        self.remote["contains_synthetic"] = True
        with self.assertRaises(uploader.PublicPublishNotAuthorized):
            uploader.schedule_video("yt123", self.when, job_id=4)
        self.youtube.videos.return_value.update.assert_not_called()

    def test_thumbnail_edit_invalidates_approval_and_requires_private_unscheduled_video(self):
        from core.public_release import APPROVAL_FILE
        self._approve()
        image = Path(config.BUILD_DIR) / "chosen.jpg"
        image.write_bytes(b"test thumbnail")
        approval = Path(config.BUILD_DIR) / "job_4" / APPROVAL_FILE
        self.assertTrue(approval.is_file())
        uploader.set_video_thumbnail("yt123", image, job_id=4)
        self.youtube.thumbnails.return_value.set.assert_called_once()
        self.assertFalse(approval.exists())
        with self.assertRaises(uploader.PublicPublishNotAuthorized):
            uploader.schedule_video("yt123", self.when, job_id=4)
        self.youtube.videos.return_value.update.assert_not_called()

        self.remote["publish_at"] = self.when.isoformat()
        with self.assertRaisesRegex(uploader.PublicPublishNotAuthorized, "unscheduled PRIVATE"):
            uploader.set_video_thumbnail("yt123", image, job_id=4)
        self.assertEqual(self.youtube.thumbnails.return_value.set.call_count, 1)

    def test_thumbnail_or_schedule_cannot_race_a_local_release_operation(self):
        from core.upload_guard import job_lock
        self._approve()
        image = Path(config.BUILD_DIR) / "chosen.jpg"
        image.write_bytes(b"test thumbnail")
        with job_lock(config.BUILD_DIR, 4):
            with self.assertRaisesRegex(uploader.PublicPublishNotAuthorized, "already in progress"):
                uploader.schedule_video("yt123", self.when, job_id=4)
            with self.assertRaisesRegex(uploader.PublicPublishNotAuthorized, "already in progress"):
                uploader.set_video_thumbnail("yt123", image, job_id=4)
            with self.assertRaisesRegex(public_release.PublicApprovalRequired, "already in progress"):
                public_release.approve(4, self.when, "a" * 64,
                                       reviewer="Reviewer", notes="I checked the exact video and metadata.")
        self.youtube.thumbnails.return_value.set.assert_not_called()
        self.youtube.videos.return_value.update.assert_not_called()

    def test_missing_or_modified_sha_marker_cannot_be_approved(self):
        self.remote["metadata"]["description"] = "No marker"
        with self.assertRaisesRegex(public_release.PublicApprovalRequired, "hash marker"):
            public_release.prepare(4, self.when)
        self.remote["metadata"]["description"] = f"prefix AI-STUDIO-REVIEWED-SHA256:{self.digest} suffix"
        with self.assertRaisesRegex(public_release.PublicApprovalRequired, "hash marker"):
            public_release.prepare(4, self.when)


if __name__ == "__main__":
    unittest.main()
