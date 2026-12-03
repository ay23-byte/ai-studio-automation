"""The standalone news CLI must use the shared human-review release contract."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from scripts import upload_approved_news_short as news
from scripts.release_review_package import ReleaseBlocked, release_package
from tests.review_package_fixture import FakeUploader, approve, fake_media, make_package


class StandaloneNewsReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.package = self.root / "package"
        self.package.mkdir()
        self.manifest = make_package(self.package, "daily_news")
        self.decisions = approve(self.package)
        self.approval = self.root / "decisions.json"
        self.approval.write_text(json.dumps(self.decisions))
        self.video = self.package / "video.mp4"
        self.metadata = self.root / "metadata.json"
        self.metadata.write_text(json.dumps(self.manifest["publish"]))
        self.qa = self.root / "qa.json"
        self.qa.write_text('{"status": "PASS"}')
        self.uploader = FakeUploader()
        # Keep the real shared evaluation/upload path, with an offline YouTube adapter.
        def shared(*args, **kwargs):
            return release_package(*args, **kwargs, uploader=self.uploader, processing_wait_seconds=0)
        self.shared = patch.object(news, "release_package", side_effect=shared)
        self.shared.start()
        self.addCleanup(self.shared.stop)

    def run_cli(self, *, run_id="4242", confirmed=True):
        args = [str(self.metadata), str(self.approval), "--video", str(self.video),
                "--qa", str(self.qa), "--package-dir", str(self.package), "--source-run-id", run_id]
        if confirmed:
            args.append("--confirm-private-upload")
        with fake_media("daily_news"), contextlib.redirect_stdout(io.StringIO()) as output:
            result = news.main(args)
        return result, output.getvalue()

    def test_missing_decisions_and_unconfirmed_upload_never_upload(self):
        self.approval.unlink()
        with self.assertRaises(ReleaseBlocked):
            self.run_cli()
        self.approval.write_text(json.dumps(self.decisions))
        with self.assertRaisesRegex(ValueError, "confirm-private-upload"):
            self.run_cli(confirmed=False)
        self.assertEqual(self.uploader.uploads, [])

    def test_stale_decisions_wrong_run_or_changed_file_never_upload(self):
        stale = dict(self.decisions, video_sha256="f" * 64)
        self.approval.write_text(json.dumps(stale))
        with self.assertRaises(ReleaseBlocked):
            self.run_cli()
        self.approval.write_text(json.dumps(self.decisions))
        with self.assertRaisesRegex(ReleaseBlocked, "Wrong artifact"):
            self.run_cli(run_id="9999")
        self.video.write_bytes(b"changed" * 800)
        with self.assertRaises(ReleaseBlocked):
            self.run_cli()
        self.assertEqual(self.uploader.uploads, [])

    def test_wrong_metadata_or_failed_technical_qa_never_upload(self):
        self.metadata.write_text(json.dumps({**self.manifest["publish"], "title": "Different title"}))
        with self.assertRaisesRegex(ValueError, "differs"):
            self.run_cli()
        self.metadata.write_text(json.dumps(self.manifest["publish"]))
        self.qa.write_text('{"status": "FAIL"}')
        with self.assertRaisesRegex(ValueError, "Technical QA"):
            self.run_cli()
        self.assertEqual(self.uploader.uploads, [])

    def test_valid_review_uploads_exact_video_privately_and_reports_readback(self):
        result, output = self.run_cli()
        self.assertEqual(result, 0)
        response = json.loads(output)
        self.assertEqual(response["video_id"], "vid_new")
        self.assertTrue(response["privacy_verified"])
        self.assertFalse(response["public_publish_performed"])
        self.assertEqual(len(self.uploader.uploads), 1)
        call = self.uploader.uploads[0]
        self.assertEqual(contract.sha256_file(call["video_path"]), self.manifest["video"]["sha256"])
        self.assertEqual(call["privacy_status"], "private")
        self.assertTrue(call["disable_scheduling"])
        self.assertEqual(call["title"], self.manifest["publish"]["title"])


if __name__ == "__main__":
    unittest.main()
