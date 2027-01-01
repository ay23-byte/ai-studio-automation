"""Upload safety: private-only uploads, channel lock, release gate, duplicate protection."""
import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import config, dedupe, publish, release_gate, uploader
from tests.review_package_fixture import snapshot_from_upload_call


def _youtube(handle="@engineeringphysics-n5g", video_id="vid123"):
    request = MagicMock()
    request.next_chunk.side_effect = [(None, {"id": video_id})]
    youtube = MagicMock()
    youtube.videos.return_value.insert.return_value = request
    youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{
        "status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
        "snippet": {"channelId": "UC_test", "title": "Title", "description": "Description",
                    "tags": ["tag"], "categoryId": "27"}}]}
    youtube.channels.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "UC_test", "snippet": {"title": "Engineering Physics", "customUrl": handle}}]}
    youtube.search.return_value.list.return_value.execute.return_value = {"items": []}
    return youtube


class UploaderPrivacyTests(unittest.TestCase):
    def setUp(self):
        uploader._VERIFIED_CHANNEL.clear()

    def _upload(self, youtube, **kwargs):
        with patch("core.uploader.MediaFileUpload"), patch("core.uploader._creds"), \
                patch("core.uploader.build", return_value=youtube):
            return uploader.upload(Path("x.mp4"), "Title", "Description", ["tag"], **kwargs)

    def test_public_request_is_downgraded_to_private_without_authorization(self):
        youtube = _youtube()
        with patch.dict(os.environ, {"ALLOW_PUBLIC_PUBLISH": ""}), \
                patch("core.uploader.PUBLISH_AT_IST", "2031-01-01 19:00"), \
                patch("core.uploader._publish_time", return_value="2031-01-01T13:30:00.000Z"):
            self._upload(youtube, privacy_status="public")
        status = youtube.videos.return_value.insert.call_args.kwargs["body"]["status"]
        self.assertEqual(status["privacyStatus"], "private")
        self.assertNotIn("publishAt", status)

    def test_boolean_and_environment_cannot_make_a_new_upload_non_private(self):
        youtube = _youtube()
        with patch.dict(os.environ, {"ALLOW_PUBLIC_PUBLISH": "1"}):
            self._upload(youtube, privacy_status="unlisted", authorized=True)
        status = youtube.videos.return_value.insert.call_args.kwargs["body"]["status"]
        self.assertEqual(status["privacyStatus"], "private")
        self.assertNotIn("publishAt", status)
        self.assertEqual(uploader.resolve_privacy("public"), "private")
        self.assertEqual(uploader.resolve_privacy("garbage", authorized=True), "private")

    def test_wrong_channel_is_refused_before_any_upload(self):
        youtube = _youtube(handle="@someone-else")
        with self.assertRaises(uploader.ChannelMismatchError):
            self._upload(youtube)
        youtube.videos.return_value.insert.assert_not_called()

    def test_marker_makes_upload_idempotent(self):
        youtube = _youtube()
        youtube.videos.return_value.list.return_value.execute.return_value["items"][0]["snippet"]["description"] = (
            "Description\n\nAI_STUDIO_DEDUPE:shorts:abc")
        with patch("core.uploader.find_private_video_by_marker", return_value="existing9"):
            self.assertEqual(self._upload(youtube, marker="AI_STUDIO_DEDUPE:shorts:abc"), "existing9")
        youtube.videos.return_value.insert.assert_not_called()
        with patch("core.uploader.find_private_video_by_marker", return_value=None):
            self._upload(youtube, marker="AI_STUDIO_DEDUPE:shorts:abc")
        body = youtube.videos.return_value.insert.call_args.kwargs["body"]
        self.assertIn("AI_STUDIO_DEDUPE:shorts:abc", body["snippet"]["description"])

    def test_scheduling_and_visibility_changes_need_a_version_bound_approval(self):
        future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)
        with patch.dict(os.environ, {"ALLOW_PUBLIC_PUBLISH": "1"}):
            with self.assertRaises(uploader.PublicPublishNotAuthorized):
                uploader.schedule_video("vid", future, authorized=True)
            with self.assertRaises(uploader.PublicPublishNotAuthorized):
                uploader.set_video_privacy("vid", "public", authorized=True)
        youtube = MagicMock()
        with patch("core.uploader._creds"), patch("core.uploader.build", return_value=youtube):
            uploader.set_video_privacy("vid", "private")
        self.assertEqual(youtube.videos.return_value.update.call_count, 1)


class _Sandbox(unittest.TestCase):
    """Temp build/state dirs plus a throwaway job database."""

    def setUp(self):
        from core import db
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.build, self.state = root / "build", root / "state"
        self.build.mkdir(); self.state.mkdir()
        patches = [patch.object(config, "BUILD_DIR", self.build), patch.object(config, "STATE_DIR", self.state),
                   patch.object(config, "LOG_DIR", root / "logs"), patch.object(db, "DB_PATH", root / "db.sqlite"),
                   patch.dict(os.environ, {"ALLOW_FALLBACK_VISUAL_UPLOAD": "", "ALLOW_DUPLICATE_UPLOAD": "",
                                           "ALLOW_PUBLIC_PUBLISH": "", "TELEGRAM_BOT_TOKEN": "",
                                           "DISCORD_WEBHOOK_URL": "", "SLACK_WEBHOOK_URL": "",
                                           "NOTIFY_WEBHOOK_URL": "", "GITHUB_STEP_SUMMARY": ""})]
        # These tests cover the automated gates and the upload bookkeeping.  The human
        # review (real packages and decisions) is covered in tests/test_local_review.py;
        # here it is a switch: ``self.review["ok"] = False`` withholds the approval.
        self.review = {"ok": True, "detail": "every item approved by Test Reviewer for this exact file",
                       "reviewer": "Test Reviewer", "video_sha256": "ab" * 32, "package_dir": "pkg", "blocking": [],
                       "publish": {"title": "Reviewed #Shorts", "description": "Reviewed description",
                                   "tags": ["science"], "category_id": "27", "contains_synthetic": None}}
        patches.append(patch("core.local_review.review_status", side_effect=lambda *a, **k: dict(self.review)))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.tmp.cleanup)
        db.init_db()
        self.db = db

    def make_job(self, title="How a transformer changes voltage", fmt="shorts", quality="PASS",
                 upload_blocked=False, status="done"):
        scenes = [{"say": f"Scene {word} explains how the two coils share one changing magnetic field clearly",
                   "caption": "c", "label": "Coil", "image": "coil", "keywords": ["coil"]}
                  for word in ("one", "two", "three", "four")]
        script = {"title": title, "category": "physics", "scenes": scenes}
        job_id = self.db.save_video(title, fmt, "english", "physics", script,
                                    topic_key=dedupe.topic_key(title))
        video = Path(self.tmp.name) / f"shorts_{job_id}.mp4"
        from tests.review_package_fixture import have_ffmpeg, render_real_video
        if have_ffmpeg():
            render_real_video(video, "shortform", seconds=2)   # the gate decodes what it reviews
        else:
            video.write_bytes(b"0" * 60_000)
        job_dir = self.build / f"job_{job_id}"
        job_dir.mkdir()
        from core import review_contract as _contract
        report = {"video_path": str(video), "video_sha256": _contract.sha256_file(video),
                  "status": quality, "score": 90, "issues": [],
                  "upload_blocked": upload_blocked, "upload_block_reason": "3 of 4 visuals are fallback cards"}
        (job_dir / "quality_report.json").write_text(json.dumps(report), encoding="utf-8")
        (job_dir / "asset_manifest.json").write_text(json.dumps({"without_provenance": []}), encoding="utf-8")
        # Production builds always run the §23 output-package audit before the
        # release gate (write_package_audit); the fixture mirrors that.
        (job_dir / "package_audit.json").write_text(json.dumps({
            "total_items": 15, "present_count": 15, "missing_count": 0,
            "missing": [], "complete": True}), encoding="utf-8")
        self.db.update_video(job_id, video_path=str(video), status=status, quality_status=quality,
                             quality_report_path=str(job_dir / "quality_report.json"))
        return job_id


class ReleaseGateTests(_Sandbox):
    def test_passing_job_is_uploadable(self):
        row = self.db.get_video(self.make_job())
        report = release_gate.assert_uploadable(row)
        self.assertEqual(report["status"], "PASS")
        self.assertTrue((self.build / f"job_{row['id']}" / "release_gate.json").is_file())

    def test_machine_only_short_release_uses_strict_evidence_without_faking_human_review(self):
        job_id = self.make_job()
        row = self.db.get_video(job_id)
        job_dir = self.build / f"job_{job_id}"
        (job_dir / "visual_fallback_report.json").write_text(json.dumps({
            "status": "PASS", "visual_count": 4, "fallback_card_count": 0,
            "fallback_card_share": 0.0}), encoding="utf-8")
        (job_dir / "audio_quality_report.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
        (job_dir / "subs.ass").write_text("[Script Info]\n", encoding="utf-8")
        self.review.update(ok=False, detail="No human review exists.", reviewer=None)
        report = release_gate.evaluate(row, require_human_review=False)
        self.assertEqual(report["status"], "PASS", report["blocking"])
        self.assertEqual(report["review_mode"], "automated")
        self.assertFalse(report["human_review"]["approved"])

    def test_machine_only_short_release_blocks_missing_or_failed_automated_evidence(self):
        job_id = self.make_job()
        row = self.db.get_video(job_id)
        report = release_gate.evaluate(row, require_human_review=False)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertTrue(any("audio_quality" in item for item in report["blocking"]))
        self.assertTrue(any("no_fallback_cards" in item for item in report["blocking"]))

    def test_no_human_review_blocks_upload_even_when_every_automated_gate_passes(self):
        row = self.db.get_video(self.make_job())
        self.review.update(ok=False, detail="no review package exists for this video.", reviewer=None)
        report = release_gate.evaluate(row)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual([item.split(":")[0] for item in report["blocking"]], ["human_review"])
        self.assertFalse(report["human_review"]["approved"])
        with self.assertRaises(release_gate.ReleaseBlocked):
            release_gate.assert_uploadable(row)

    def test_failed_quality_blocks_upload(self):
        row = self.db.get_video(self.make_job(quality="FAIL"))
        with self.assertRaises(release_gate.ReleaseBlocked) as caught:
            release_gate.assert_uploadable(row)
        self.assertIn("technical_qa", str(caught.exception))

    def test_missing_video_and_unfinished_job_block_upload(self):
        job_id = self.make_job(status="building")
        Path(self.db.get_video(job_id)["video_path"]).unlink()
        report = release_gate.evaluate(self.db.get_video(job_id))
        failed = {c["check"] for c in report["checks"] if c["status"] == "FAIL"}
        self.assertTrue({"video_file", "job_status"} <= failed)

    def test_fallback_visual_block_cannot_be_overridden_by_environment(self):
        row = self.db.get_video(self.make_job(quality="REVIEW", upload_blocked=True))
        self.assertEqual(release_gate.evaluate(row)["status"], "BLOCKED")
        with patch.dict(os.environ, {"ALLOW_FALLBACK_VISUAL_UPLOAD": "1"}):
            self.assertEqual(release_gate.evaluate(row)["status"], "BLOCKED")

    def test_unsafe_script_blocks_upload(self):
        job_id = self.make_job()
        script = json.loads(self.db.get_video(job_id)["script_json"])
        script["scenes"][0]["say"] = "This scheme gives guaranteed returns and will double your money in a year"
        self.db.update_video(job_id, script_json=json.dumps(script))
        self.assertEqual(release_gate.evaluate(self.db.get_video(job_id))["status"], "BLOCKED")

    def test_documentary_requires_certification_and_news_requires_verification(self):
        long_row = self.db.get_video(self.make_job(title="The long story of steel", fmt="long"))
        self.assertEqual(long_row["format"], "longform")
        self.assertIn("documentary_certification",
                      " ".join(release_gate.evaluate(long_row)["blocking"]))
        news_row = self.db.get_video(self.make_job(title="Rocket landing test succeeds", fmt="news_short"))
        self.assertIn("news_source_verification", " ".join(release_gate.evaluate(news_row)["blocking"]))


class PublishJobTests(_Sandbox):
    def _uploader(self, stored_privacy="private"):
        mocks = {
            "upload": patch("core.uploader.upload", return_value="yt_new"),
            "status": patch("core.uploader.get_video_release_snapshot",
                            side_effect=lambda _: snapshot_from_upload_call(started["upload"], privacy=stored_privacy)),
            "channel": patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}),
            "privacy": patch("core.uploader.set_video_privacy"),
            "playlist": patch("core.uploader.add_to_playlist"),
            "thumb": patch("core.uploader.set_video_thumbnail"),
        }
        started = {name: item.start() for name, item in mocks.items()}
        for item in mocks.values():
            self.addCleanup(item.stop)
        return started


    def _prepare_machine_only_short(self):
        job_id = self.make_job()
        job_dir = config.BUILD_DIR / f"job_{job_id}"
        (job_dir / "visual_fallback_report.json").write_text(json.dumps({
            "status": "PASS", "visual_count": 4, "fallback_card_count": 0,
            "fallback_card_share": 0.0}), encoding="utf-8")
        (job_dir / "audio_quality_report.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
        (job_dir / "subs.ass").write_text("[Script Info]\\n", encoding="utf-8")
        self.review.update(ok=False, detail="No human review exists.", reviewer=None)
        return job_id

    def test_automated_flag_never_bypasses_exact_file_human_review(self):
        job_id = self._prepare_machine_only_short()
        with patch("core.uploader.upload") as upload:
            with self.assertRaisesRegex(release_gate.ReleaseBlocked, "human_review"):
                publish.publish_job(job_id, notify=False, automated=True)
        upload.assert_not_called()

    def test_automated_upload_is_not_recorded_until_private_readback_passes(self):
        job_id = self._prepare_machine_only_short()
        self.review.update(ok=True, reviewer="Test Reviewer", video_sha256="ab" * 32)
        with patch("core.uploader.upload", return_value="yt_new"), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.get_video_release_snapshot", return_value={
                 "found": True, "privacy_status": "public", "publish_at": None, "channel_id": "UC_test"}), \
             patch("core.uploader.set_video_privacy"), \
             patch("core.uploader.add_to_playlist"):
            with self.assertRaisesRegex(RuntimeError, "not verified"):
                publish.publish_job(job_id, notify=False, automated=True, wait=False)
        row = self.db.get_video(job_id)
        self.assertIsNone(row["youtube_id"])
        self.assertEqual(row["status"], "done")
        result = json.loads((config.BUILD_DIR / f"job_{job_id}" / "upload_result.json").read_text())
        self.assertEqual(result["status"], "verification_failed")
        self.assertFalse(result["privacy_verified"])

    def test_automated_upload_records_success_only_after_private_channel_readback(self):
        job_id = self._prepare_machine_only_short()
        self.review.update(ok=True, reviewer="Test Reviewer", video_sha256="ab" * 32)
        with patch("core.uploader.upload", return_value="yt_new") as upload, \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.get_video_release_snapshot", side_effect=lambda _: snapshot_from_upload_call(upload)), \
             patch("core.uploader.add_to_playlist"):
            result = publish.publish_job(job_id, notify=False, automated=True, wait=False)
        row = self.db.get_video(job_id)
        self.assertEqual(row["youtube_id"], "yt_new")
        self.assertEqual(row["status"], "uploaded")
        self.assertTrue(result["privacy_verified"])
        self.assertEqual(result["privacy"], "private")

    def test_studio_private_upload_is_unscheduled_and_verified(self):
        job_id = self.make_job()
        self.review["video_sha256"] = "matching-sha"
        with (patch("core.uploader.upload", return_value="yt_new") as upload,
              patch("core.uploader.public_publish_allowed", return_value=True),
              patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}),
              patch("core.uploader.get_video_release_snapshot", side_effect=lambda _: snapshot_from_upload_call(upload)),
              patch("core.uploader.add_to_playlist") as playlist):
            result = publish.publish_job(job_id, notify=False, strict_private=True, expected_review_sha="matching-sha")
        self.assertTrue(upload.call_args.kwargs["disable_scheduling"])
        self.assertTrue(result["privacy_verified"])
        self.assertEqual(result["channel_id"], "UC_test")
        playlist.assert_not_called()

    def test_studio_stale_hash_fails_before_network(self):
        job_id = self.make_job()
        self.review["video_sha256"] = "new-sha"
        with patch("core.uploader.verify_channel") as verify:
            with self.assertRaisesRegex(ValueError, "changed"):
                publish.publish_job(job_id, notify=False, strict_private=True, expected_review_sha="old-sha")
        verify.assert_not_called()

    def test_studio_unaccepted_video_is_not_recorded_as_uploaded(self):
        job_id = self.make_job()
        self.review["video_sha256"] = "matching-sha"
        with (patch("core.uploader.upload", return_value="yt_new"),
              patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}),
              patch("core.uploader.get_video_release_snapshot", return_value={
                  "found": True, "privacy_status": "private", "channel_id": "UC_test",
                  "upload_status": "rejected",
              })):
            with self.assertRaisesRegex(RuntimeError, "not verified"):
                publish.publish_job(job_id, notify=False, strict_private=True, expected_review_sha="matching-sha")
        self.assertIsNone(self.db.get_video(job_id)["youtube_id"])

    def test_upload_is_private_recorded_and_idempotent(self):
        mocks = self._uploader()
        job_id = self.make_job()
        result = publish.publish_job(job_id, notify=False)
        kwargs = mocks["upload"].call_args.kwargs
        self.assertEqual(kwargs["privacy_status"], "private")
        self.assertTrue(kwargs["disable_scheduling"])
        self.assertTrue(kwargs["marker"].startswith("AI_STUDIO_DEDUPE:shorts:"))
        self.assertEqual(result["privacy"], "private")
        row = self.db.get_video(job_id)
        self.assertEqual((row["youtube_id"], row["status"], row["privacy_status"]), ("yt_new", "uploaded", "private"))
        entry = dedupe.Ledger().find("shorts", row["title"])
        self.assertEqual(entry["youtube_id"], "yt_new")
        again = publish.publish_job(job_id, notify=False)
        self.assertEqual(again["status"], "already_uploaded")
        self.assertEqual(mocks["upload"].call_count, 1)

    def test_final_readback_rejects_metadata_and_disclosure_drift(self):
        for changed in ("title", "contains_synthetic"):
            with self.subTest(changed=changed):
                mocks = self._uploader()
                self.review["publish"]["contains_synthetic"] = True
                job_id = self.make_job(title=f"Drift test {changed}")
                def snapshot(_):
                    value = snapshot_from_upload_call(mocks["upload"])
                    if changed == "title":
                        value["metadata"]["title"] = "Unreviewed remote title"
                    else:
                        value["contains_synthetic"] = False
                    return value
                mocks["status"].side_effect = snapshot
                with self.assertRaisesRegex(RuntimeError, "not verified"):
                    publish.publish_job(job_id, notify=False)
                self.assertIsNone(self.db.get_video(job_id)["youtube_id"])
                receipt = json.loads((config.BUILD_DIR / f"job_{job_id}" / "upload_result.json").read_text())
                self.assertFalse(receipt["privacy_verified"])
                self.assertTrue(receipt["verification_problems"])

    def test_existing_upload_rechecks_review_metadata_and_expected_hash(self):
        mocks = self._uploader()
        job_id = self.make_job()
        publish.publish_job(job_id, notify=False)
        self.review["ok"] = False
        with self.assertRaisesRegex(RuntimeError, "no valid exact-file human review"):
            publish.publish_job(job_id, notify=False)
        self.review["ok"] = True
        with self.assertRaisesRegex(ValueError, "changed"):
            publish.publish_job(job_id, notify=False, strict_private=True, expected_review_sha="stale")
        def drift(_):
            snapshot = snapshot_from_upload_call(mocks["upload"])
            snapshot["metadata"]["title"] = "Changed remotely"
            return snapshot
        mocks["status"].side_effect = drift
        with self.assertRaisesRegex(RuntimeError, "reviewed metadata"):
            publish.publish_job(job_id, notify=False)
        self.assertEqual(mocks["upload"].call_count, 1)

    def test_result_records_whether_the_privacy_was_read_back(self):
        self._uploader()
        job_id = self.make_job()
        result = publish.publish_job(job_id, notify=False)
        self.assertIs(result["privacy_verified"], True)
        stored = json.loads((config.BUILD_DIR / f"job_{job_id}" / "upload_result.json").read_text())
        self.assertIs(stored["privacy_verified"], True)
        self.assertFalse([w for w in result["warnings"] if w.startswith("privacy:")])

    def test_failed_read_back_is_recorded_as_unverified_not_assumed_private(self):
        self._uploader()
        job_id = self.make_job()
        with patch("core.uploader.get_video_release_snapshot", side_effect=RuntimeError("quota exceeded")):
            with self.assertRaisesRegex(RuntimeError, "quota exceeded"):
                publish.publish_job(job_id, notify=False)
        self.assertIsNone(self.db.get_video(job_id)["youtube_id"])
        receipt = json.loads((config.BUILD_DIR / f"job_{job_id}" / "upload_result.json").read_text())
        self.assertEqual(receipt["status"], "verification_failed")
        self.assertFalse(receipt["privacy_verified"])
        self.assertEqual(receipt["youtube_id"], "yt_new")
        from core import run_report
        section = run_report._upload_section(self.db.get_video(job_id), config.BUILD_DIR / f"job_{job_id}", {}, {})
        self.assertIs(section["privacy_verified"], False)

    def test_same_subject_is_never_uploaded_twice(self):
        mocks = self._uploader()
        publish.publish_job(self.make_job("Compound Interest Kya Hai Aur Yeh Kaise Kaam Karta Hai"), notify=False)
        second = self.make_job("Compound Interest Kya Hai? Samjho Asan Bhasha Mein")
        with self.assertRaises(publish.DuplicateUpload):
            publish.publish_job(second, notify=False)
        self.assertEqual(mocks["upload"].call_count, 1)
        self.assertIsNone(self.db.get_video(second)["youtube_id"])

    def test_upload_recorded_only_in_the_database_still_blocks_a_remake(self):
        mocks = self._uploader()
        first = self.make_job("SIP kya hai? Har mahine thoda thoda nivesh")
        self.db.update_video(first, youtube_id="legacy1", status="uploaded")   # pre-ledger upload
        second = self.make_job("SIP kya hai aur har mahine nivesh kaise karein")
        with self.assertRaises(publish.DuplicateUpload):
            publish.publish_job(second, notify=False)
        mocks["upload"].assert_not_called()
        with patch.dict(os.environ, {"ALLOW_DUPLICATE_UPLOAD": "1"}):
            with self.assertRaises(publish.DuplicateUpload):
                publish.publish_job(second, notify=False)
        mocks["upload"].assert_not_called()

    def test_unreviewed_job_never_reaches_youtube_and_dry_run_says_so(self):
        self.review.update(ok=False, detail="the review package has no human decisions yet.", reviewer=None)
        mocks = self._uploader()
        for kwargs in ({}, {"dry_run": True}):
            with self.assertRaises(release_gate.ReleaseBlocked) as caught:
                publish.publish_job(self.make_job(title=f"Unreviewed video {len(kwargs)}"), notify=False, **kwargs)
            self.assertIn("human_review", str(caught.exception))
        mocks["upload"].assert_not_called()

    def test_upload_request_failure_without_video_id_is_reported_as_failed(self):
        from core import run_report
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "automatic_private_release.json").write_text(json.dumps({
                "job_id": 9, "status": "upload_failed", "privacy_verified": False,
                "error": "YouTube OAuth refresh failed."
            }), encoding="utf-8")
            section = run_report._upload_section({}, root, {}, {})
        self.assertEqual(section["status"], "failed")
        self.assertIsNone(section["youtube_id"])
        self.assertIn("OAuth refresh failed", section["reason"])

    def test_daily_news_private_release_failure_is_not_reported_as_uploaded(self):
        from core import run_report
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "automatic_private_release.json").write_text(json.dumps({
                "job_id": 9, "youtube_id": "yt_news", "status": "verification_failed",
                "privacy": "public", "privacy_verified": False,
                "verification_problems": ["YouTube privacy read-back was 'public', not 'private'."]
            }), encoding="utf-8")
            section = run_report._upload_section({}, root, {}, {})
        self.assertEqual(section["status"], "unverified")
        self.assertEqual(section["youtube_id"], "yt_news")
        self.assertFalse(section["privacy_verified"])

    def test_daily_news_private_release_success_is_reported_as_verified(self):
        from core import run_report
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "automatic_private_release.json").write_text(json.dumps({
                "job_id": 9, "youtube_id": "yt_news", "status": "uploaded",
                "privacy": "private", "privacy_verified": True,
            }), encoding="utf-8")
            section = run_report._upload_section({}, root, {}, {})
        self.assertEqual(section["status"], "uploaded")
        self.assertEqual(section["youtube_id"], "yt_news")
        self.assertTrue(section["privacy_verified"])

    def test_automated_verification_failure_is_not_reported_as_uploaded(self):
        from core import run_report
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "upload_result.json").write_text(json.dumps({
                "job_id": 9, "youtube_id": "yt_new", "status": "verification_failed",
                "privacy": "public", "privacy_verified": False,
                "verification_problems": ["YouTube privacy read-back was 'public', not 'private'."]
            }), encoding="utf-8")
            section = run_report._upload_section({}, root, {}, {})
        self.assertEqual(section["status"], "unverified")
        self.assertEqual(section["youtube_id"], "yt_new")
        self.assertIs(section["privacy_verified"], False)
        self.assertIn("privacy read-back", section["reason"])

    def test_upload_description_names_the_reviewed_file(self):
        mocks = self._uploader()
        publish.publish_job(self.make_job(), notify=False)
        description = mocks["upload"].call_args.args[2]
        self.assertIn("AI-STUDIO-REVIEWED-SHA256:" + "ab" * 32, description)

    def test_blocked_job_never_reaches_youtube(self):
        mocks = self._uploader()
        with self.assertRaises(release_gate.ReleaseBlocked):
            publish.publish_job(self.make_job(quality="FAIL"), notify=False)
        mocks["upload"].assert_not_called()

    def test_non_private_result_is_reverted_and_read_back(self):
        mocks = self._uploader(stored_privacy="public")
        def snapshot(_):
            privacy = "public" if mocks["status"].call_count == 1 else "private"
            return snapshot_from_upload_call(mocks["upload"], privacy=privacy)
        mocks["status"].side_effect = snapshot
        result = publish.publish_job(self.make_job(), notify=False)
        mocks["privacy"].assert_called_once_with("yt_new", "private")
        self.assertEqual(mocks["status"].call_count, 2)
        self.assertEqual(result["privacy"], "private")
        self.assertTrue(result["privacy_verified"])

    def test_dry_run_uploads_nothing(self):
        mocks = self._uploader()
        result = publish.publish_job(self.make_job(), dry_run=True)
        self.assertEqual(result["status"], "dry_run")
        self.assertIn("#Shorts", result["metadata"]["title"])
        mocks["upload"].assert_not_called()

    def test_uncertain_upload_id_is_reconciled_without_a_second_insert(self):
        from core.uploader import UploadVerificationError
        mocks = self._uploader()
        mocks["upload"].side_effect = [UploadVerificationError("uncertain-id", "read-back failed"), "uncertain-id"]
        job_id = self.make_job()
        with patch("core.uploader.find_private_video_by_marker", return_value="uncertain-id"):
            with self.assertRaises(UploadVerificationError):
                publish.publish_job(job_id, notify=False)
            result = publish.publish_job(job_id, notify=False)
        self.assertEqual(result["youtube_id"], "uncertain-id")
        self.assertEqual(mocks["upload"].call_args.kwargs["expected_existing_id"], "uncertain-id")
        intent = json.loads((self.build / f"job_{job_id}" / "upload_intent.json").read_text())
        self.assertEqual(intent["status"], "verified")
        self.assertEqual(intent["youtube_id"], "uncertain-id")

    def test_unknown_upload_outcome_without_remote_marker_blocks_retry(self):
        from core.upload_guard import UploadReconciliationRequired
        mocks = self._uploader()
        mocks["upload"].side_effect = RuntimeError("connection dropped")
        job_id = self.make_job()
        with patch("core.uploader.find_private_video_by_marker", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "connection dropped"):
                publish.publish_job(job_id, notify=False)
            with self.assertRaises(UploadReconciliationRequired):
                publish.publish_job(job_id, notify=False)
        self.assertEqual(mocks["upload"].call_count, 1)
        self.assertIsNone(self.db.get_video(job_id)["youtube_id"])

    def test_upload_failure_is_recorded_and_job_stays_retryable(self):
        self._uploader()
        job_id = self.make_job()
        with patch("core.uploader.upload", side_effect=RuntimeError("quotaExceeded")):
            with self.assertRaises(RuntimeError):
                publish.publish_job(job_id, notify=False)
        row = self.db.get_video(job_id)
        self.assertIsNone(row["youtube_id"])
        self.assertEqual(row["status"], "done")

    def test_latest_unuploaded_respects_format(self):
        short_id = self.make_job("Short topic alpha")
        self.make_job("Documentary topic beta", fmt="longform")
        self.assertEqual(publish.latest_unuploaded("shorts")["id"], short_id)
        self.assertEqual(publish.latest_unuploaded("long")["format"], "longform")




class SourceLinkMetadataTests(unittest.TestCase):
    def test_long_description_retains_whole_unique_source_links(self):
        from core.publish import _description_with_sources

        source = "https://example.com/research/satellite"
        description = _description_with_sources(
            ["https://example.com/channel", "Opening sentence. " * 400],
            [{"title": "Satellite study", "url": source}, {"url": source}],
        )
        self.assertLessEqual(len(description), 4650)
        self.assertIn("https://example.com/channel", description)
        self.assertEqual(description.count(source), 1)
        self.assertTrue(description.endswith(source))


if __name__ == "__main__":
    unittest.main()


class ReleaseGatePackageCompletenessTests(_Sandbox):
    """Phase 7 conformance: 'Missing assets — Zero' blocks at the release gate."""

    def test_missing_package_audit_blocks_release(self):
        job_id = self.make_job()
        row = self.db.get_video(job_id)
        job_dir = self.build / f"job_{job_id}"
        audit = job_dir / "package_audit.json"
        if audit.exists():
            audit.unlink()
        report = release_gate.evaluate(row, require_human_review=False)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertTrue(any("package_completeness" in item for item in report["blocking"]))

    def test_incomplete_package_audit_blocks_release(self):
        job_id = self.make_job()
        row = self.db.get_video(job_id)
        (self.build / f"job_{job_id}" / "package_audit.json").write_text(json.dumps({
            "total_items": 15, "present_count": 13, "missing_count": 2,
            "missing": ["thumbnail", "chapter_timestamps"], "complete": False,
        }), encoding="utf-8")
        report = release_gate.evaluate(row, require_human_review=False)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertTrue(any("package_completeness" in item for item in report["blocking"]))
        self.assertTrue(any("2 of 15" in item for item in report["blocking"]))

    def test_complete_package_audit_records_the_pass(self):
        job_id = self.make_job()
        row = self.db.get_video(job_id)
        (self.build / f"job_{job_id}" / "package_audit.json").write_text(json.dumps({
            "total_items": 15, "present_count": 15, "missing_count": 0,
            "missing": [], "complete": True,
        }), encoding="utf-8")
        report = release_gate.evaluate(row, require_human_review=False)
        names = [check["check"] for check in report["checks"]]
        self.assertIn("package_completeness", names)
        check = next(c for c in report["checks"] if c["check"] == "package_completeness")
        self.assertEqual(check["status"], "PASS")
