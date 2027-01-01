"""Local uploads need the same human review as the GitHub release workflows."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config, dedupe, local_review, publish, release_gate
from core import review_contract as contract
from tests.review_package_fixture import (approve, fake_media, have_ffmpeg, make_package,
                                          render_real_video, seal_short_render, snapshot_from_upload_call)

NASA = {"provider": "NASA", "page_url": "https://images.nasa.gov/details/PIA00001", "title": "Mars",
        "creator": "NASA/JPL", "licence": "Public Domain", "licence_url": "https://www.nasa.gov/media-guidelines",
        "attribution_text": "NASA/JPL"}


class _Sandbox(unittest.TestCase):
    def setUp(self):
        from core import db
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.build, self.output = self.root / "build", self.root / "output"
        self.build.mkdir(); self.output.mkdir()
        for item in (patch.object(config, "BUILD_DIR", self.build), patch.object(config, "OUTPUT_DIR", self.output),
                     patch.object(config, "STATE_DIR", self.root / "state"),
                     patch.object(config, "LOG_DIR", self.root / "logs"),
                     patch.object(db, "DB_PATH", self.root / "db.sqlite"),
                     patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "", "DISCORD_WEBHOOK_URL": "",
                                             "SLACK_WEBHOOK_URL": "", "NOTIFY_WEBHOOK_URL": "",
                                             "GITHUB_STEP_SUMMARY": "", "GITHUB_RUN_ID": "",
                                             "ALLOW_DUPLICATE_UPLOAD": "", "ALLOW_PUBLIC_PUBLISH": ""})):
            item.start()
            self.addCleanup(item.stop)
        db.init_db()
        self.db = db

    def make_job(self, fmt="shorts", title="Why Mars is red", real_video=False):
        """A finished job with the build outputs the Shorts pipeline writes."""
        scenes = [{"say": f"Scene {word} explains how iron oxide dust colours the whole surface of the planet",
                   "caption": "c", "label": "Mars", "image": "Mars from orbit", "keywords": ["mars"]}
                  for word in ("one", "two", "three", "four")]
        script = {"title": title, "category": "science", "language": "english", "scenes": scenes}
        job_id = self.db.save_video(title, fmt, "english", "science", script, topic_key=dedupe.topic_key(title))
        job_dir = self.build / f"job_{job_id}"
        job_dir.mkdir()
        video = self.output / f"shorts_{job_id}.mp4"
        if real_video or have_ffmpeg():
            # A decodable file, not 60 KB of NULs: the release gate now re-measures the artifact
            # independently (Mission 05), so a placeholder video is correctly rejected as corrupt.
            render_real_video(video, "shortform", seconds=2 if not real_video else 3)
        else:
            video.write_bytes(b"\0" * 60_000)
        assets = []
        for index in range(len(scenes)):
            name = f"img{index}.jpg"
            (job_dir / name).write_bytes(b"jpeg-%d" % index)
            source = job_dir / f"{name}.source.json"
            source.write_text(json.dumps(NASA))
            assets.append({"scene": index + 1, "file": name, "sha256": contract.sha256_file(job_dir / name),
                           "source_sha256": contract.sha256_file(source)})
        (job_dir / "asset_manifest.json").write_text(json.dumps({"assets": assets, "without_provenance": []}))
        (job_dir / "script.json").write_text(json.dumps(script))
        (job_dir / "subs.ass").write_text("[Script Info]\n[Events]\n")
        (job_dir / "quality_report.json").write_text(json.dumps(
            {"video_path": str(video), "video_sha256": contract.sha256_file(video),
             "status": "PASS", "score": 95, "issues": []}))
        (job_dir / "audio_quality_report.json").write_text(json.dumps({"status": "PASS"}))  # fixture only
        # Production builds always run the §23 output-package audit before the
        # release gate; the fixture mirrors that (write_package_audit).
        (job_dir / "package_audit.json").write_text(json.dumps({
            "total_items": 15, "present_count": 15, "missing_count": 0,
            "missing": [], "complete": True}))
        (job_dir / "narration_synthesis_report.json").write_text(json.dumps(
            {"requested_engine": "edge", "actual_engine": "edge", "voice": "en-GB-RyanNeural", "language": "english"}))
        (job_dir / "scene_timing.json").write_text(json.dumps(
            [{"scene": index + 1, "start": index * 2.0, "duration": 2.0} for index in range(len(scenes))]))
        seal_short_render(job_dir, script, video, job_dir / "subs.ass")
        if fmt == "news_short":
            (job_dir / "verification.json").write_text(json.dumps({"status": "PASS", "sources": [
                {"source_id": "N1", "title": "T", "publisher": "Reuters", "url": "https://reuters.com/a"}]}))
        self.db.update_video(job_id, video_path=str(video), status="done", quality_status="PASS",
                             quality_report_path=str(job_dir / "quality_report.json"))
        return job_id

    def row(self, job_id):
        return self.db.get_video(job_id)

    def build_package(self, job_id):
        with fake_media("shortform"), contextlib.redirect_stdout(io.StringIO()):
            return local_review.build_package(self.row(job_id))

    def save_decisions(self, job_id, **changes):
        package = local_review.package_dir(job_id)
        decisions = approve(package, **changes)
        (package / contract.DECISIONS_NAME).write_text(json.dumps(decisions))
        return decisions

    def status(self, job_id):
        with fake_media("shortform"):
            return local_review.review_status(self.row(job_id))

    def gate(self, job_id):
        with fake_media("shortform"):
            return release_gate.evaluate(self.row(job_id))


class ReviewStatusTests(_Sandbox):
    def test_fresh_build_has_no_review_and_the_message_says_what_to_do(self):
        job_id = self.make_job()
        state = self.status(job_id)
        self.assertFalse(state["ok"])
        self.assertIn("no review package exists", state["detail"])
        self.assertIn(f"python run.py review --id {job_id}", state["detail"])

    def test_package_without_decisions_or_with_the_untouched_template_is_not_approved(self):
        job_id = self.make_job()
        summary = self.build_package(job_id)
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary.get("errors"))
        self.assertTrue(Path(summary["dashboard"]).is_file())
        self.assertIn("no human decisions yet", self.status(job_id)["detail"])
        package = Path(summary["package_dir"])
        shutil.copy(package / contract.TEMPLATE_NAME, package / contract.DECISIONS_NAME)
        state = self.status(job_id)
        self.assertFalse(state["ok"])
        self.assertIn("human review is not complete", state["detail"])

    def test_complete_decisions_for_the_exact_file_are_accepted(self):
        job_id = self.make_job()
        self.build_package(job_id)
        self.save_decisions(job_id)
        state = self.status(job_id)
        self.assertTrue(state["ok"], state["detail"])
        self.assertEqual(state["video_sha256"], contract.sha256_file(self.row(job_id)["video_path"]))
        gate = self.gate(job_id)
        self.assertEqual(gate["status"], "PASS", gate["blocking"])
        self.assertTrue(gate["human_review"]["approved"])

    def test_one_pending_item_blocks(self):
        job_id = self.make_job()
        self.build_package(job_id)
        decisions = self.save_decisions(job_id)
        decisions["asset_reviews"][0]["rights_decision"] = "pending"
        (local_review.package_dir(job_id) / contract.DECISIONS_NAME).write_text(json.dumps(decisions))
        state = self.status(job_id)
        self.assertFalse(state["ok"])
        self.assertEqual(self.gate(job_id)["status"], "BLOCKED")

    def test_re_rendered_video_invalidates_the_review(self):
        job_id = self.make_job()
        self.build_package(job_id)
        self.save_decisions(job_id)
        rendered = Path(self.row(job_id)["video_path"])
        if have_ffmpeg():
            render_real_video(rendered, "shortform", seconds=4)   # a new render of the same job
        else:
            rendered.write_bytes(b"\1" * 60_000)
        state = self.status(job_id)
        self.assertFalse(state["ok"])
        self.assertIn("artifact identity", " ".join(state["blocking"]))

    def test_rebuilt_package_does_not_inherit_old_decisions(self):
        job_id = self.make_job()
        self.build_package(job_id)
        old = self.save_decisions(job_id)
        with patch.object(contract, "make_job_id", return_value="shortform-local20990101T000000Z-j1"):
            self.build_package(job_id)                                         # rebuild: decisions file is gone
        package = local_review.package_dir(job_id)
        self.assertFalse((package / contract.DECISIONS_NAME).exists())
        (package / contract.DECISIONS_NAME).write_text(json.dumps(old))        # replaying the old approval
        self.assertFalse(self.status(job_id)["ok"])

    def test_decisions_of_another_job_are_refused(self):
        first, second = self.make_job(), self.make_job(title="Why Venus is hot")
        self.build_package(first)
        self.build_package(second)
        decisions = self.save_decisions(first)
        (local_review.package_dir(second) / contract.DECISIONS_NAME).write_text(json.dumps(decisions))
        self.assertFalse(self.status(second)["ok"])

    def test_copying_a_whole_package_to_another_job_with_identical_bytes_is_refused(self):
        first, second = self.make_job(), self.make_job(title="Another job with identical file bytes")
        self.build_package(first)
        self.save_decisions(first)
        shutil.copytree(local_review.package_dir(first), local_review.package_dir(second))
        self.assertEqual(contract.sha256_file(self.row(first)["video_path"]),
                         contract.sha256_file(self.row(second)["video_path"]))
        state = self.status(second)
        self.assertFalse(state["ok"])
        self.assertIn("Wrong local job", " ".join(state["blocking"]))

    def test_record_decisions_writes_nothing_when_refused(self):
        from scripts.apply_review_decisions import DecisionsRejected
        job_id = self.make_job()
        with self.assertRaises(local_review.ReviewUnavailable):
            local_review.record_decisions(self.row(job_id), self.root / "none.json")
        self.build_package(job_id)
        package = local_review.package_dir(job_id)
        with fake_media("shortform"), self.assertRaises(DecisionsRejected):
            local_review.record_decisions(self.row(job_id), package / contract.TEMPLATE_NAME)
        self.assertFalse((package / contract.DECISIONS_NAME).exists())
        exported = self.root / "exported.json"
        exported.write_text(json.dumps(approve(package)))
        with fake_media("shortform"):
            applied = local_review.record_decisions(self.row(job_id), exported)
        self.assertEqual(applied["reviewer"], "Reviewer A")
        self.assertTrue(self.status(job_id)["ok"])

    def test_modes_follow_the_job_format(self):
        self.assertEqual(local_review.mode_for({"format": "shorts"}), "shortform")
        self.assertEqual(local_review.mode_for({"format": "news_short"}), "daily_news")
        self.assertEqual(local_review.mode_for({"format": "long"}), "longform")
        news = self.make_job(fmt="news_short", title="Rocket landing test succeeds")
        with fake_media("daily_news"), contextlib.redirect_stdout(io.StringIO()):
            summary = local_review.build_package(self.row(news))
        manifest = json.loads((Path(summary["package_dir"]) / contract.MANIFEST_NAME).read_text())
        self.assertEqual(manifest["mode"], "daily_news")

    def test_unbuildable_jobs_are_reported_not_raised_as_tracebacks(self):
        job_id = self.make_job()
        Path(self.row(job_id)["video_path"]).unlink()
        with self.assertRaisesRegex(local_review.ReviewUnavailable, "no rendered video"):
            local_review.build_package(self.row(job_id))
        other = self.make_job(title="Another video")
        (self.build / f"job_{other}" / "subs.ass").unlink()
        with fake_media("shortform"), self.assertRaisesRegex(local_review.ReviewUnavailable, "captions"):
            local_review.build_package(self.row(other))


class LocalUploadTests(_Sandbox):
    def _uploader(self):
        mocks = {"upload": patch("core.uploader.upload", return_value="yt_new"),
                 "status": patch("core.uploader.get_video_release_snapshot",
                                 side_effect=lambda _: snapshot_from_upload_call(started["upload"])),
                 "channel": patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}),
                 "privacy": patch("core.uploader.set_video_privacy"),
                 "playlist": patch("core.uploader.add_to_playlist"),
                 "thumb": patch("core.uploader.set_video_thumbnail")}
        started = {name: item.start() for name, item in mocks.items()}
        for item in mocks.values():
            self.addCleanup(item.stop)
        return started

    def test_upload_is_refused_until_the_review_is_complete_then_uploads_private(self):
        mocks = self._uploader()
        job_id = self.make_job()
        with fake_media("shortform"), self.assertRaises(release_gate.ReleaseBlocked) as caught:
            publish.publish_job(job_id, notify=False)
        self.assertIn("human_review", str(caught.exception))
        self.build_package(job_id)
        with fake_media("shortform"), self.assertRaises(release_gate.ReleaseBlocked):
            publish.publish_job(job_id, notify=False)
        mocks["upload"].assert_not_called()

        self.save_decisions(job_id)
        with fake_media("shortform"), contextlib.redirect_stdout(io.StringIO()):
            result = publish.publish_job(job_id, notify=False)
        self.assertEqual(result["privacy"], "private")
        args, kwargs = mocks["upload"].call_args
        self.assertEqual(kwargs["privacy_status"], "private")
        self.assertTrue(kwargs["disable_scheduling"])
        sha = contract.sha256_file(self.row(job_id)["video_path"])
        self.assertIn(f"AI-STUDIO-REVIEWED-SHA256:{sha}", args[2])
        self.assertEqual(Path(args[0]), Path(self.row(job_id)["video_path"]))

    def test_private_upload_uses_reviewed_not_later_job_metadata(self):
        mocks = self._uploader()
        job_id = self.make_job()
        self.build_package(job_id)
        self.save_decisions(job_id)
        manifest = contract.read_manifest(local_review.package_dir(job_id))
        self.db.update_video(job_id, title="Changed after the review")
        with fake_media("shortform"), contextlib.redirect_stdout(io.StringIO()):
            publish.publish_job(job_id, notify=False)
        args = mocks["upload"].call_args.args
        self.assertEqual(args[1], manifest["publish"]["title"])
        self.assertIn(manifest["publish"]["description"], args[2])
        self.assertEqual(args[3], manifest["publish"]["tags"])

    def test_run_py_review_and_upload_commands(self):
        import run
        mocks = self._uploader()
        job_id = self.make_job()

        def cli(*argv):
            buffer = io.StringIO()
            with patch.object(sys, "argv", ["run.py", *argv]), fake_media("shortform"), \
                    contextlib.redirect_stdout(buffer), patch.object(run, "send"):
                try:
                    run.main()
                    return 0, buffer.getvalue()
                except SystemExit as exc:
                    return exc.code, buffer.getvalue()

        code, _ = cli("upload", "--id", str(job_id))
        self.assertIn("human_review", str(code))                       # refused, with the reason
        code, output = cli("review", "--id", str(job_id))
        self.assertEqual(code, 0)
        self.assertIn("review_dashboard.html", output)
        self.assertIn(f"python run.py upload --id {job_id} --decisions", output)
        package = local_review.package_dir(job_id)
        code, _ = cli("upload", "--id", str(job_id), "--decisions", str(package / contract.TEMPLATE_NAME))
        self.assertIn("Review decisions refused; nothing was uploaded", str(code))
        mocks["upload"].assert_not_called()
        exported = self.root / "exported.json"
        exported.write_text(json.dumps(approve(package)))
        code, output = cli("upload", "--id", str(job_id), "--decisions", str(exported))
        self.assertEqual(code, 0, output)
        mocks["upload"].assert_called_once()
        self.assertEqual(self.row(job_id)["youtube_id"], "yt_new")

    def test_build_with_upload_flag_prepares_the_review_instead_of_uploading(self):
        import run
        mocks = self._uploader()
        job_id = self.make_job()
        with fake_media("shortform"), contextlib.redirect_stdout(io.StringIO()) as buffer:
            run._upload(job_id)
        mocks["upload"].assert_not_called()
        self.assertIn("cannot be uploaded before a person has reviewed it", buffer.getvalue())
        self.assertTrue((local_review.package_dir(job_id) / "review_dashboard.html").is_file())


class NewsHumanReleaseTests(_Sandbox):
    def _news(self):
        return self.make_job(fmt="news_short", title="Why the Mars surface appears red")

    def test_news_requires_real_bound_human_decisions_even_when_automatic_checks_pass(self):
        from core.news_private_release import NewsAutoReleaseBlocked, publish_news_job
        job_id = self._news()
        self.build_package(job_id)
        with fake_media("daily_news"), patch("core.uploader.upload") as upload:
            with self.assertRaisesRegex(NewsAutoReleaseBlocked, "human_review"):
                publish_news_job(job_id, wait=False)
            decisions = self.save_decisions(job_id, video_sha256="f" * 64)
            with self.assertRaisesRegex(NewsAutoReleaseBlocked, "human_review"):
                publish_news_job(job_id, wait=False)
        upload.assert_not_called()
        self.assertIsNone(self.row(job_id)["youtube_id"])
        self.assertEqual(decisions["video_sha256"], "f" * 64)

    def test_reviewed_news_uploads_private_with_reviewed_metadata_and_hash_receipt(self):
        from core.news_private_release import publish_news_job
        job_id = self._news()
        self.build_package(job_id)
        self.save_decisions(job_id)
        manifest = contract.read_manifest(local_review.package_dir(job_id))
        with fake_media("daily_news"), \
             patch("core.news_private_release._probe", return_value={"width": 1080, "height": 1920, "duration_seconds": 30}), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.find_private_video_by_marker", return_value=None), \
             patch("core.uploader.upload", return_value="yt_news") as upload, \
             patch("core.uploader.get_video_release_snapshot", side_effect=lambda _: snapshot_from_upload_call(upload)):
            result = publish_news_job(job_id, wait=False)
        self.assertTrue(result["privacy_verified"])
        self.assertEqual(result["video_sha256"], manifest["video"]["sha256"])
        self.assertEqual(upload.call_args.args[1], manifest["publish"]["title"])
        self.assertIn("AI-STUDIO-REVIEWED-SHA256:" + result["video_sha256"], upload.call_args.args[2])
        self.assertEqual(upload.call_args.kwargs["expected_sha256"], result["video_sha256"])
        receipt = json.loads((self.build / f"job_{job_id}" / "upload_result.json").read_text())
        self.assertTrue(receipt["privacy_verified"])
        self.assertEqual(receipt["channel_id"], "UC_test")
        self.assertEqual(receipt["video_sha256"], result["video_sha256"])

    def test_news_final_readback_rejects_changed_metadata(self):
        from core.news_private_release import NewsAutoReleaseBlocked, publish_news_job
        job_id = self._news()
        self.build_package(job_id)
        self.save_decisions(job_id)
        def drift(upload):
            snapshot = snapshot_from_upload_call(upload)
            snapshot["metadata"]["title"] = "Changed remotely"
            return snapshot
        with fake_media("daily_news"), \
             patch("core.news_private_release._probe", return_value={"width": 1080, "height": 1920, "duration_seconds": 30}), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.find_private_video_by_marker", return_value=None), \
             patch("core.uploader.upload", return_value="yt_news") as upload, \
             patch("core.uploader.get_video_release_snapshot", side_effect=lambda _: drift(upload)):
            with self.assertRaisesRegex(NewsAutoReleaseBlocked, "title differs"):
                publish_news_job(job_id, wait=False)
        receipt = json.loads((self.build / f"job_{job_id}" / "upload_result.json").read_text())
        self.assertEqual(receipt["youtube_id"], "yt_news")
        self.assertFalse(receipt["privacy_verified"])
        self.assertIsNone(self.row(job_id)["youtube_id"])

    def test_news_readback_exception_keeps_the_youtube_id(self):
        from core.news_private_release import NewsAutoReleaseBlocked, publish_news_job
        from core.uploader import UploadVerificationError
        job_id = self._news()
        self.build_package(job_id)
        self.save_decisions(job_id)
        with fake_media("daily_news"), \
             patch("core.news_private_release._probe", return_value={"width": 1080, "height": 1920, "duration_seconds": 30}), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.find_private_video_by_marker", return_value=None), \
             patch("core.uploader.upload", side_effect=UploadVerificationError("uncertain-news", "read-back failed")):
            with self.assertRaises(NewsAutoReleaseBlocked):
                publish_news_job(job_id, wait=False)
        receipt = json.loads((self.build / f"job_{job_id}" / "automatic_private_release.json").read_text())
        self.assertEqual(receipt["youtube_id"], "uncertain-news")
        self.assertFalse(receipt["privacy_verified"])
        self.assertIsNone(self.row(job_id)["youtube_id"])


class ScheduledBuildTests(_Sandbox):
    def test_run_daily_upload_flag_prepares_the_review_and_never_raises(self):
        import run_daily
        job_id = self.make_job()
        with fake_media("shortform"), contextlib.redirect_stdout(io.StringIO()), \
                patch.object(run_daily, "send") as send, patch("core.uploader.upload") as upload:
            summary = run_daily.prepare_review(job_id)
            self.assertIsNone(run_daily.prepare_review(9999))          # unknown job: reported, not raised
        upload.assert_not_called()
        self.assertEqual(summary["status"], "REVIEW_REQUIRED")
        self.assertIn(f"python run.py upload --id {job_id} --decisions", send.call_args_list[0].args[0])
        self.assertIn("could not be prepared", send.call_args_list[1].args[0])

    def test_run_daily_no_longer_uploads_inside_the_topic_error_handler(self):
        """A review block after a successful build used to be counted as a failed topic."""
        text = (Path(run_daily_path())).read_text(encoding="utf-8")
        build_section = text[text.index("def main():"):]
        self.assertEqual(build_section.count("upload_latest(args.format)"), 1)     # only --upload-latest
        self.assertEqual(build_section.count("prepare_review(vid_id)"), 2)


def run_daily_path():
    import run_daily
    return run_daily.__file__


@unittest.skipUnless(have_ffmpeg(), "FFmpeg/FFprobe are required")
class RealMediaLocalReviewTests(_Sandbox):
    def test_real_video_is_probed_decoded_and_matched_by_hash(self):
        job_id = self.make_job(real_video=True)
        with contextlib.redirect_stdout(io.StringIO()):
            summary = local_review.build_package(self.row(job_id))
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary.get("errors"))
        package = Path(summary["package_dir"])
        (package / contract.DECISIONS_NAME).write_text(json.dumps(approve(package)))
        self.assertTrue(local_review.review_status(self.row(job_id))["ok"])
        render_real_video(Path(self.row(job_id)["video_path"]), "shortform", seconds=4)
        self.assertFalse(local_review.review_status(self.row(job_id))["ok"])


if __name__ == "__main__":
    unittest.main()


class VoiceAuthorizationGateTests(_Sandbox):
    """Mission 03 items 25/26: the release gate must be able to refuse a voice.

    A build that records no licensing evidence passes today only because the
    strict flag is off; the moment a channel declares that published voices must
    be attributable, that same build must block. An unauthorized engine blocks
    either way, and an unreviewed licence surfaces as a visible WARN rather than a
    silent PASS or a false hardening.
    """

    def _report(self, job_id, **fields):
        path = self.build / f"job_{job_id}" / "narration_synthesis_report.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload.update(fields)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _check(self, report, name):
        return next((row for row in report["checks"] if row["check"] == name), None)

    def test_missing_record_passes_only_because_the_flag_is_off(self):
        job_id = self.make_job()
        report = self.gate(job_id)
        row = self._check(report, "voice_authorization")
        self.assertIsNotNone(row, "the gate no longer evaluates voice authorization")
        self.assertEqual(row["status"], "PASS")
        self.assertIn("no voice licensing record", row["detail"])

    def test_missing_record_blocks_when_attribution_is_required(self):
        job_id = self.make_job()
        with patch.dict(os.environ, {"STUDIO_REQUIRE_LICENSED_VOICE": "1"}):
            report = self.gate(job_id)
        row = self._check(report, "voice_authorization")
        self.assertEqual(row["status"], "FAIL")
        self.assertTrue(any("voice_authorization" in item for item in report["blocking"]),
                        report["blocking"])
        self.assertEqual(report["status"], "BLOCKED")

    def test_unauthorized_engine_blocks_regardless_of_the_flag(self):
        job_id = self.make_job()
        self._report(job_id, voice_licensing={
            "engine": "clone-a-service", "status": "UNAUTHORIZED", "blocking": True,
            "reasons": ["engine is not present in the voice licensing register",
                        "mission 03 item 26 forbids paid providers"]})
        report = self.gate(job_id)
        row = self._check(report, "voice_authorization")
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("not present in the voice licensing register", row["detail"])
        self.assertIsNone(self._check(report, "voice_license_reviewed"))

    def test_unreviewed_licence_passes_the_gate_but_stays_visible(self):
        job_id = self.make_job()
        self._report(job_id, voice_licensing={
            "engine": "chatterbox", "status": "UNVERIFIED", "blocking": False,
            "reasons": ["licence for engine 'chatterbox' has not been reviewed"]})
        report = self.gate(job_id)
        self.assertEqual(self._check(report, "voice_authorization")["status"], "PASS")
        finding = self._check(report, "voice_license_reviewed")
        self.assertIsNotNone(finding, "the unreviewed licence was hidden")
        self.assertEqual(finding["status"], "WARN")
        self.assertIn("not been reviewed", finding["detail"])

    def test_authorized_voice_clears_both_checks(self):
        job_id = self.make_job()
        self._report(job_id, voice_licensing={
            "engine": "edge", "catalogue_voice": "en-GB-RyanNeural", "status": "AUTHORIZED",
            "blocking": False, "reasons": []})
        report = self.gate(job_id)
        self.assertEqual(self._check(report, "voice_authorization")["status"], "PASS")
        self.assertIn("authorized", self._check(report, "voice_authorization")["detail"])
        self.assertIsNone(self._check(report, "voice_license_reviewed"))
