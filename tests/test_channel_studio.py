import hashlib
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from core import analytics, channel_studio, config, db, projects


class ChannelStudioTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(directory)
        self.enterContext(patch.object(db, "DB_PATH", root / "studio.sqlite"))
        self.enterContext(patch.object(config, "BUILD_DIR", root / "build"))
        db.init_db()
        self.project = projects.create_project("Physics Short", "Fields", "shorts", "english")
        self.job = db.save_video("Physics Short", "shorts", "english", "education", {})
        projects.attach_job(self.project, self.job)

    def test_preflight_and_upload_are_scoped_to_project(self):
        other = projects.create_project("Another Short", "Electricity", "shorts", "english")
        with patch("core.publish.publish_job") as publish:
            with self.assertRaises(projects.ProjectNotFound):
                channel_studio.prepare_release(other, self.job)
            with self.assertRaises(projects.ProjectNotFound):
                channel_studio.upload_private(other, self.job, "digest")
            publish.assert_not_called()
            channel_studio.prepare_release(self.project, self.job)
            publish.assert_called_once_with(self.job, dry_run=True, strict_private=True, notify=False)
            publish.reset_mock()
            channel_studio.upload_private(self.project, self.job, "digest")
            publish.assert_called_once_with(self.job, strict_private=True, expected_review_sha="digest", notify=False)

    def test_live_readback_does_not_treat_another_channel_as_a_match(self):
        db.update_video(self.job, youtube_id="demo_id")
        with (patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_expected"}),
              patch("core.uploader.get_video_status", return_value={
                  "found": True, "channel_id": "UC_other", "privacy_status": "private",
              }),
              patch("core.uploader.upload") as upload):
            status = channel_studio.check_uploaded_video(self.project, self.job)
            self.assertTrue(status["found"])
            self.assertFalse(status["same_channel"])
            upload.assert_not_called()

    def test_thumbnail_upload_is_project_scoped_and_checks_saved_bytes(self):
        other = projects.create_project("Other", "Electricity", "shorts", "english")
        db.update_video(self.job, youtube_id="demo_id")
        image = config.BUILD_DIR.parent / "export.jpg"
        image.write_bytes(b"fixture")
        media = {"sha256": hashlib.sha256(b"fixture").hexdigest()}

        def verify_snapshot(vid, snapshot, *, job_id):
            self.assertEqual(vid, "demo_id")
            self.assertEqual(job_id, self.job)
            self.assertNotEqual(snapshot, image)
            self.assertEqual(snapshot.read_bytes(), b"fixture")

        with (patch("core.asset_studio.get_asset", return_value={"provider": "thumbnail", "media": media}) as asset,
              patch("core.asset_studio.asset_path", return_value=image),
              patch("core.uploader.set_video_thumbnail", side_effect=verify_snapshot) as upload):
            with self.assertRaises(projects.ProjectNotFound):
                channel_studio.apply_project_thumbnail(other, self.job, "asset")
            asset.assert_not_called()
            channel_studio.apply_project_thumbnail(self.project, self.job, "asset")
            asset.assert_called_once_with(self.project, "asset")
            image.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                channel_studio.apply_project_thumbnail(self.project, self.job, "asset")
            upload.assert_called_once()

    def test_channel_page_lists_project_and_leaves_upload_gated(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "9_Channel_Studio.py"
        app = AppTest.from_file(str(page)).run()
        self.assertFalse(app.exception)
        self.assertIn("Check private release", [button.label for button in app.button])
        self.assertNotIn("Upload private video", [button.label for button in app.button])


    def test_channel_page_requires_confirmation_for_the_verified_draft(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "9_Channel_Studio.py"
        app = AppTest.from_file(str(page)).run()
        checked = {
            "status": "dry_run", "metadata": {"title": "Physics Short", "description": "Draft", "tags": []},
            "gate": {"human_review": {"video_sha256": "test-sha"}},
        }
        with patch.object(channel_studio, "prepare_release", return_value=checked):
            next(button for button in app.button if button.label == "Check private release").click().run()
        with patch.object(channel_studio, "upload_private") as upload:
            next(button for button in app.button if button.label == "Upload private video").click().run()
            upload.assert_not_called()

        def uploaded(*args):
            db.update_video(self.job, youtube_id="yt_demo", status="uploaded", privacy_status="private")
            return {"status": "uploaded", "privacy_verified": True}

        with patch.object(channel_studio, "upload_private", side_effect=uploaded) as upload:
            app.checkbox[0].check()
            next(button for button in app.button if button.label == "Upload private video").click().run()
        self.assertFalse(app.exception)
        upload.assert_called_once_with(self.project, self.job, "test-sha")
        self.assertIn("Read live YouTube status", [button.label for button in app.button])


class AnalyticsComparisonTests(unittest.TestCase):
    def test_comparison_uses_verified_channel_and_preserves_missing_vs_zero(self):
        youtube, analytics_api = Mock(), Mock()
        query = analytics_api.reports().query
        query.return_value.execute.side_effect = [
            {"columnHeaders": [{"name": "views"}, {"name": "averageViewDuration"}], "rows": [[0, 2.5]]},
            {"columnHeaders": [{"name": "views"}], "rows": []},
        ]
        with (patch.object(analytics, "_services", return_value=(youtube, analytics_api)),
              patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test", "title": "Channel"}) as verify):
            report = analytics.compare_channel_periods(date(2025, 1, 12), date(2025, 1, 14))
        verify.assert_called_once_with(yt=youtube, force=True)
        calls = [call.kwargs for call in query.call_args_list]
        self.assertEqual([call["ids"] for call in calls], ["channel==UC_test"] * 2)
        self.assertEqual((calls[1]["startDate"], calls[1]["endDate"]), ("2025-01-09", "2025-01-11"))
        self.assertEqual(report["current"]["metrics"]["views"], 0)
        self.assertEqual(report["current"]["metrics"]["averageViewDuration"], 2.5)
        self.assertIsNone(report["current"]["metrics"]["likes"])
        self.assertIsNone(report["previous"]["metrics"]["views"])

    def test_unverified_channel_blocks_report_queries(self):
        youtube, service = Mock(), Mock()
        with (patch.object(analytics, "_services", return_value=(youtube, service)),
              patch("core.uploader.verify_channel", return_value={"verified": False})):
            with self.assertRaisesRegex(RuntimeError, "verify"):
                analytics.compare_channel_periods(date(2025, 1, 12), date(2025, 1, 14))
        service.reports.assert_not_called()
