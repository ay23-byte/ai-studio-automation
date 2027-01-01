import json
import tempfile
import unittest
from pathlib import Path

from core import review_contract as contract
from scripts import release_review_package as release
from tests.review_package_fixture import FakeUploader, fake_media, make_package


class AutomaticPrivateReleaseTests(unittest.TestCase):
    def test_missing_package_writes_a_blocked_receipt_for_the_source_run(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            report_dir = root / "report"
            status = release.main(["--artifact-root", str(root), "--automated-review", "--check-only",
                                   "--mode", "daily_news", "--source-run-id", "4242",
                                   "--build-commit", "a" * 40, "--report-dir", str(report_dir)])
            self.assertEqual(status, 2)
            report = json.loads((report_dir / contract.RELEASE_REPORT_NAME).read_text())
            self.assertEqual(report["outcome"], "blocked")
            self.assertEqual(report["source_run_id"], "4242")
            self.assertIsNone(report["video_sha256"])
            self.assertIn("found 0", report["blocking"][0])

    def run_release(self, root, manifest, uploader, **overrides):
        request = dict(expected_mode=manifest["mode"], source_run_id="4242",
                       expected_commit="a" * 40, automated=True, uploader=uploader)
        request.update(overrides)
        with fake_media(manifest["mode"]):
            return release.release_package(root, None, manifest["video"]["sha256"], True, **request)

    def test_all_modes_can_write_verified_receipts_without_human_decisions(self):
        for mode in sorted(contract.MODES):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                manifest = make_package(root, mode=mode, qa=dict.fromkeys(contract.QA_FILES, "PASS"))
                uploader = FakeUploader()
                result = self.run_release(root, manifest, uploader)
                self.assertEqual(result["outcome"], "uploaded_private_verified")
                self.assertEqual(result["review_method"], "automated")
                self.assertIsNone(result["reviewer"])
                self.assertFalse((root / contract.DECISIONS_NAME).exists())
                self.assertEqual(uploader.uploads[0]["privacy_status"], "private")
                self.assertTrue(uploader.uploads[0]["disable_scheduling"])

    def test_unresolved_evidence_and_wrong_provenance_block_before_youtube(self):
        cases = [
            ({"qa": {"semantic": "REVIEW"}}, {}, "definitive PASS"),
            ({"research": {"sources": [{"source_id": "S1"}]}}, {}, "claim and source review"),
            ({}, {"expected_commit": "b" * 40}, "trusted build commit"),
        ]
        for options, overrides, error in cases:
            with self.subTest(error=error), tempfile.TemporaryDirectory() as work:
                qa = dict.fromkeys(contract.QA_FILES, "PASS")
                qa.update(options.get("qa", {}))
                root = Path(work)
                manifest = make_package(root, qa=qa, research=options.get("research"))
                class NeverCallYouTube:
                    def verify_channel(self, **_kwargs):
                        raise AssertionError("Must block before YouTube")
                with self.assertRaisesRegex(release.ReleaseBlocked, error):
                    self.run_release(root, manifest, NeverCallYouTube(), **overrides)

    def test_failed_read_back_is_not_a_success(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = make_package(root, qa=dict.fromkeys(contract.QA_FILES, "PASS"))
            with self.assertRaises(release.ReleaseUnverified):
                self.run_release(root, manifest, FakeUploader(privacy="unlisted"))


def test_rendered_evidence_binds_actual_video_and_entire_manifest(tmp_path):
    manifest = make_package(tmp_path, mode="shortform", qa={"semantic": "REVIEW"})
    receipt = {"schema": "rendered-media-review-v1", "video_sha256": manifest["video"]["sha256"],
               "manifest_sha256": contract.sha256_file(tmp_path / contract.MANIFEST_NAME),
               "passed": ["semantic", "audio", "assets", "captions", "facts"]}
    with fake_media("shortform"):
        def evaluate(proof):
            return contract.evaluate_release(tmp_path, automated=True, expected_mode="shortform",
                                             expected_run_id="4242", expected_commit="a" * 40,
                                             rendered_review=proof)["allowed"]
        assert evaluate(receipt)
        for key in ("video_sha256", "manifest_sha256", "schema"):
            assert not evaluate({**receipt, key: "wrong"})
