import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, production_evidence, projects, review_contract
from tests.review_package_fixture import approve, fake_media, make_package


class ProductionEvidenceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(db, "DB_PATH", root / "studio.sqlite"))
        db.init_db()
        self.pack = root / "review"
        manifest = make_package(self.pack)
        self.digest = manifest["video"]["sha256"]
        review_contract.write_json(self.pack / review_contract.DECISIONS_NAME, approve(self.pack))
        self.project = projects.create_project("Optics", "Optical instruments", "shorts", "english")
        self.job = 7
        with db.transaction() as conn:
            conn.execute("INSERT INTO videos(id,format,project_id,video_path,youtube_id) VALUES (7,'shorts',?,?,?)",
                         (self.project, str(self.pack / "video.mp4"), "video_test"))

    def evaluate(self, **options):
        return production_evidence.certify(
            self.project, self.job, self.pack, **{"commit": "a" * 40, "run_id": "4242", **options},
        )

    def test_source_mismatch_blocks_live_calls(self):
        with patch("core.uploader.verify_channel") as verify:
            report = self.evaluate(commit="b" * 40, run_id="99", live_readback=True)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(len(report["blocking"]), 2)
        verify.assert_not_called()

    def test_project_scope_and_missing_decisions(self):
        other = projects.create_project("Other", "Materials", "shorts", "english")
        with self.assertRaises(projects.ProjectNotFound):
            production_evidence.certify(other, self.job, self.pack, commit="a" * 40)
        (self.pack / review_contract.DECISIONS_NAME).unlink()
        with fake_media(), patch("core.uploader.verify_channel") as verify:
            report = self.evaluate(live_readback=True)
        self.assertEqual(report["status"], "blocked")
        verify.assert_not_called()

    def test_readback_requires_processed_private_unscheduled_and_unique_marker(self):
        clean = {"found": True, "channel_id": "UC_test", "privacy_status": "private", "upload_status": "processed",
                 "description": "Private draft\nAI-STUDIO-REVIEWED-SHA256:" + self.digest}
        with (fake_media(), patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}),
              patch("core.uploader.get_video_status", return_value=clean) as read,
              patch("core.uploader.upload") as upload):
            report = self.evaluate(live_readback=True)
            self.assertEqual(report["status"], "live_readback_passed")
            self.assertNotIn("description", report["youtube"])
            read.assert_called_once_with("video_test", include_description=True)
            for change in ({"publish_at": "later"}, {"channel_id": "different"}, {"upload_status": "uploaded"},
                           {"privacy_status": "unlisted"}, {"description": clean["description"] * 2}):
                read.return_value = {**clean, **change}
                self.assertEqual(self.evaluate(live_readback=True)["status"], "blocked")
            upload.assert_not_called()
