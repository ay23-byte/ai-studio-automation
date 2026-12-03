"""One release path for all three modes: what uploads, what is refused, what is verified."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from scripts.apply_review_decisions import DecisionsRejected, apply_decisions
from scripts.release_review_package import ReleaseBlocked, ReleaseUnverified, release_package
from tests.review_package_fixture import FakeUploader, approve, fake_media, make_package, source_asset


class _Release(unittest.TestCase):
    mode = "shortform"

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "package"
        self.root.mkdir()
        self.reports = Path(self._temp.name) / "reports"
        self.manifest = make_package(self.root, self.mode)
        self.sha = self.manifest["video"]["sha256"]
        self.decisions = approve(self.root)

    def release(self, uploader=None, **overrides):
        uploader = uploader if uploader is not None else FakeUploader()
        self.uploader = uploader
        kwargs = dict(expected_mode=self.mode, source_run_id="4242", report_dir=self.reports,
                      uploader=uploader, processing_wait_seconds=0)
        confirm = overrides.pop("confirm", True)
        decisions = overrides.pop("decisions", self.decisions)
        sha = overrides.pop("sha", self.sha)
        kwargs.update(overrides)
        with fake_media(self.mode):
            return release_package(self.root, decisions, sha, confirm, **kwargs)

    def report(self):
        return json.loads((self.reports / "release_report.json").read_text())

    def assertRefused(self, fragment, **overrides):
        uploader = overrides.pop("uploader", None) or FakeUploader()
        with self.assertRaises(ReleaseBlocked) as caught:
            self.release(uploader=uploader, **overrides)
        self.assertIn(fragment, str(caught.exception))
        self.assertEqual(uploader.uploads, [], "nothing may be uploaded when a release is refused")
        report = self.report()
        self.assertEqual(report["outcome"], "blocked")
        self.assertIn(fragment, report["refusal"])
        return report


class ApprovedReleaseTests(_Release):
    def test_uploads_the_exact_approved_file_private_and_reads_privacy_back(self):
        report = self.release()
        self.assertEqual(report["outcome"], "uploaded_private_verified")
        self.assertEqual(len(self.uploader.uploads), 1)
        call = self.uploader.uploads[0]
        self.assertEqual(contract.sha256_file(call["video_path"]), self.sha)
        self.assertEqual(call["privacy_status"], "private")
        self.assertIs(call["disable_scheduling"], True)
        self.assertIn("AI-STUDIO-REVIEWED-SHA256:" + self.sha, call["description"])
        self.assertEqual(call["title"], "Test title")
        upload = report["upload"]
        self.assertEqual(upload["privacy_status_read_back"], "private")
        self.assertEqual(upload["channel_id_read_back"], "UC_TEST")
        self.assertEqual(upload["video_id"], "vid_new")
        self.assertIs(upload["reused_existing_upload"], False)
        stored = self.report()
        self.assertEqual(stored["job_id"], self.manifest["job_id"])
        self.assertEqual(stored["reviewer"], "Reviewer A")
        self.assertEqual(stored["request"]["source_run_id"], "4242")
        # Every result file is valid JSON (the earlier releaser appended a literal "\\n").
        for name in ("release_report.json", "youtube-upload-result.json"):
            json.loads((self.reports / name).read_text())
        self.assertTrue((self.reports / "release_report.md").read_text().startswith("## Release evaluation: ALLOWED"))

    def test_all_three_modes_use_this_one_path(self):
        for mode in contract.MODES:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "package"
                root.mkdir()
                manifest = make_package(root, mode)
                uploader = FakeUploader()
                with fake_media(mode):
                    report = release_package(root, approve(root), manifest["video"]["sha256"], True,
                                             expected_mode=mode, source_run_id="4242", uploader=uploader,
                                             processing_wait_seconds=0)
                self.assertEqual(report["outcome"], "uploaded_private_verified")
                self.assertEqual(len(uploader.uploads), 1)

    def test_report_path_changes_cannot_erase_an_uncertain_upload(self):
        uploader = FakeUploader()
        with patch.object(uploader, "upload", side_effect=RuntimeError("connection dropped")) as upload:
            with self.assertRaisesRegex(RuntimeError, "connection dropped"):
                self.release(uploader=uploader)
            self.reports = Path(self._temp.name) / "other-reports"
            with self.assertRaisesRegex(ReleaseBlocked, "unresolved"):
                self.release(uploader=uploader)
            self.assertEqual(upload.call_count, 1)
            record = json.loads((self.reports / "upload_intent.json").read_text())
            self.assertEqual(record["status"], "unknown")

    def test_same_package_releases_are_serialized(self):
        from core.upload_guard import review_package_lock
        uploader = FakeUploader()
        with review_package_lock(self.root):
            with self.assertRaisesRegex(ReleaseBlocked, "already in progress"):
                self.release(uploader=uploader)
        self.assertEqual(uploader.uploads, [])

    def test_running_the_release_twice_never_uploads_twice(self):
        uploader = FakeUploader()
        self.release(uploader=uploader)
        second = self.release(uploader=uploader)
        self.assertEqual(len(uploader.uploads), 1)
        self.assertIs(second["upload"]["reused_existing_upload"], True)
        self.assertEqual(second["upload"]["video_id"], "vid_new")

    def test_existing_upload_of_this_video_is_reused(self):
        uploader = FakeUploader(existing="vid_old")
        report = self.release(uploader=uploader)
        self.assertEqual(uploader.uploads, [])
        self.assertEqual(report["upload"]["video_id"], "vid_old")

    def test_decisions_may_be_given_as_a_file(self):
        path = Path(self._temp.name) / "decisions.json"
        path.write_text(json.dumps(self.decisions))
        self.assertEqual(self.release(decisions=path)["outcome"], "uploaded_private_verified")


class RefusalTests(_Release):
    def test_requires_explicit_confirmation(self):
        self.assertRefused("confirm_private_upload", confirm=False)
        self.assertRefused("confirm_private_upload", confirm="true")   # only the boolean counts

    def test_public_unlisted_or_scheduled_requests_are_refused(self):
        for privacy in ("public", "unlisted", "PUBLIC"):
            with self.subTest(privacy=privacy):
                self.assertRefused("uploads PRIVATE only", requested_privacy=privacy)
        self.assertRefused("never schedules", publish_at="2026-12-01 18:00")

    def test_missing_or_incomplete_decisions_are_refused(self):
        self.assertRefused("No review decisions were supplied", decisions={})
        self.assertRefused("Cannot read the review decisions", decisions=Path(self._temp.name) / "missing.json")
        partial = approve(self.root)
        partial["scene_reviews"][0]["decision"] = "pending"
        self.assertRefused("the shot decision is 'pending'", decisions=partial)

    def test_stale_changed_or_mismatched_artifacts_are_refused(self):
        self.assertRefused("does not match the hash given for this release", sha="a" * 64)
        self.assertRefused("64-character SHA-256", sha="abc")
        self.assertRefused("Wrong production mode", expected_mode="longform")
        self.assertRefused("Wrong artifact", source_run_id="77")
        self.assertRefused("numeric id", source_run_id="latest")
        self.assertRefused("Wrong job", expected_job_id="some-older-job")
        self.assertRefused("Stale approval", decisions=approve(self.root, video_sha256="b" * 64))
        with open(self.root / "video.mp4", "ab") as handle:
            handle.write(b"changed after review")
        self.assertRefused("Changed video")

    def test_unknown_licence_and_failed_qa_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = make_package(root, assets=[source_asset(rights={"license": "Unknown"}), source_asset()],
                                    qa={"audio": "FAIL"})
            uploader = FakeUploader()
            with fake_media(), self.assertRaises(ReleaseBlocked) as caught:
                release_package(root, approve(root), manifest["video"]["sha256"], True, uploader=uploader)
            self.assertIn("is unclear or not accepted", str(caught.exception))
            self.assertIn("qa/audio.json is FAIL", str(caught.exception))
            self.assertEqual(uploader.uploads, [])

    def test_wrong_or_unverified_channel_is_refused(self):
        self.assertRefused("channel identity could not be verified", uploader=FakeUploader(verified="raise"))
        self.assertRefused("needs a verified channel", uploader=FakeUploader(verified=False))

    def test_uncertain_duplicate_check_is_refused(self):
        self.assertRefused("refusing to risk a duplicate", uploader=FakeUploader(search_error="quotaExceeded"))

    def test_report_is_written_even_when_the_request_is_malformed(self):
        report = self.assertRefused("confirm_private_upload", confirm=False)
        self.assertIsNone(report["upload"])
        self.assertEqual(report["request"]["video_sha256"], self.sha)


class VerificationTests(_Release):
    def expect_unverified(self, uploader, fragment):
        with self.assertRaises(ReleaseUnverified) as caught:
            self.release(uploader=uploader)
        self.assertIn(fragment, str(caught.exception))
        report = self.report()
        self.assertEqual(report["outcome"], "uploaded_unverified")
        self.assertEqual(report["upload"]["video_id"], "vid_new")   # the id is kept for manual follow-up
        return report

    def test_final_readback_blocks_metadata_or_disclosure_drift(self):
        for field in ("title", "description", "tags", "categoryId", "contains_synthetic"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temp:
                self.root = Path(temp) / "package"
                self.root.mkdir()
                self.manifest = make_package(self.root, self.mode)
                self.sha = self.manifest["video"]["sha256"]
                self.decisions = approve(self.root)
                self.reports = Path(temp) / "reports"
                uploader = FakeUploader()
                original = uploader.get_video_release_snapshot
                def changed(video_id, field=field):
                    snapshot = original(video_id)
                    if field == "contains_synthetic":
                        snapshot[field] = True
                    else:
                        snapshot["metadata"][field] = "changed"
                    return snapshot
                uploader.get_video_release_snapshot = changed
                if field == "contains_synthetic":
                    # Bind an explicit disclosure so it is verifiable.
                    manifest_path = self.root / contract.MANIFEST_NAME
                    original_manifest = manifest_path.read_text()
                    manifest = json.loads(original_manifest)
                    manifest["publish"][field] = False
                    manifest["fingerprint"] = contract.manifest_fingerprint(manifest)
                    manifest_path.write_text(json.dumps(manifest))
                    self.decisions = approve(self.root)
                try:
                    self.expect_unverified(uploader, "differs")
                finally:
                    if field == "contains_synthetic":
                        manifest_path.write_text(original_manifest)
                        self.decisions = approve(self.root)

    def test_privacy_is_read_back_not_assumed(self):
        report = self.expect_unverified(FakeUploader(privacy="public"), "stored privacy 'public'")
        self.assertEqual(report["upload"]["privacy_status_read_back"], "public")
        result = json.loads((self.reports / "youtube-upload-result.json").read_text())
        self.assertEqual(result["privacy_status"], "public")
        self.assertIs(result["privacy_verified"], False)

    def test_scheduled_or_wrong_channel_or_missing_video_fails_verification(self):
        cases = ((FakeUploader(publish_at="2026-12-01T00:00:00Z"), "scheduled publish time"),
                 (FakeUploader(video_channel_id="UC_OTHER"), "not the verified channel"),
                 (FakeUploader(found=False), "did not return the uploaded video"),
                 (FakeUploader(processing="failed"), "processing status: failed"))
        for uploader, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temp:
                # Independent remotes need independent packages and intent ledgers.
                self.root = Path(temp) / "package"
                self.root.mkdir()
                self.manifest = make_package(self.root, self.mode)
                self.sha = self.manifest["video"]["sha256"]
                self.decisions = approve(self.root)
                self.reports = Path(temp) / "reports"
                self.expect_unverified(uploader, message)

    def test_id_from_failed_uploader_readback_is_preserved_for_reconciliation(self):
        from core.uploader import UploadVerificationError
        uploader = FakeUploader()
        with patch.object(uploader, "upload", side_effect=UploadVerificationError("uncertain-id", "read-back failed")):
            with self.assertRaises(ReleaseUnverified):
                self.release(uploader=uploader)
        report = self.report()
        self.assertEqual(report["outcome"], "uploaded_unverified")
        self.assertEqual(report["upload"]["video_id"], "uncertain-id")
        self.assertEqual(report["upload"]["sha256"], self.sha)

    def test_upload_failure_is_reported_not_hidden(self):
        uploader = FakeUploader()
        with patch.object(uploader, "upload", side_effect=RuntimeError("quotaExceeded")):
            with self.assertRaisesRegex(RuntimeError, "quotaExceeded"):
                self.release(uploader=uploader)
        self.assertEqual(self.report()["outcome"], "upload_failed")


class RecordDecisionTests(_Release):
    def write(self, decisions):
        path = Path(self._temp.name) / "decisions.json"
        path.write_text(json.dumps(decisions))
        return path

    def snapshot(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in sorted(self.root.rglob("*")) if path.is_file()}

    def test_approved_decisions_are_recorded_without_touching_evidence(self):
        before = self.snapshot()
        with fake_media():
            result = apply_decisions(self.root, self.write(self.decisions))
        self.assertEqual(result["status"], "APPROVED_FOR_UPLOAD")
        self.assertEqual(result["scene_count"], 2)
        after = self.snapshot()
        for name in before:
            if name.startswith(("qa/", "assets/")) or name in {"video.mp4", "captions.ass"}:
                self.assertEqual(before[name], after[name], name)
        manifest = contract.read_manifest(self.root)
        self.assertEqual(manifest["fingerprint"], self.manifest["fingerprint"])
        self.assertEqual(manifest["scenes"], self.manifest["scenes"])     # rights evidence is not rewritten
        self.assertEqual(manifest["review"]["reviewer"], "Reviewer A")
        with fake_media():
            self.assertTrue(contract.evaluate_release(self.root)["allowed"])   # stored decisions still valid

    def test_rejected_decisions_change_nothing_on_disk(self):
        decisions = approve(self.root)
        decisions["asset_reviews"][0]["rights_decision"] = "rejected"
        before = self.snapshot()
        with fake_media(), self.assertRaises(DecisionsRejected) as caught:
            apply_decisions(self.root, self.write(decisions))
        self.assertIn("rights were rejected", str(caught.exception))
        self.assertEqual(before, self.snapshot())

    def test_approval_recorded_for_one_video_does_not_survive_a_new_render(self):
        with fake_media():
            apply_decisions(self.root, self.write(self.decisions))
            (self.root / "video.mp4").write_bytes(b"\1" * 4096)
            report = contract.evaluate_release(self.root)
            summary = contract.package_status(self.root)
        self.assertFalse(report["allowed"])
        self.assertEqual(summary["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
