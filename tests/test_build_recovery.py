"""Bounded in-run recovery of a failed build (core/recovery.py, scripts/build_with_recovery.py)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core import config, db, dedupe, recovery

SCRIPT = {"title": "Why ice floats", "scenes": [{"say": "Ice is less dense than water."}]}
QUIET = {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "", "DISCORD_WEBHOOK_URL": "", "SLACK_WEBHOOK_URL": "",
         "NOTIFY_WEBHOOK_URL": "", "GITHUB_STEP_SUMMARY": "", "GITHUB_ACTIONS": "",
         "BUILD_RECOVERY_DELAY_SECONDS": "0", "BUILD_RECOVERY_ATTEMPTS": "1"}


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for item in (patch.object(config, "BUILD_DIR", self.root / "build"),
                     patch.object(config, "OUTPUT_DIR", self.root / "output"),
                     patch.object(config, "LOG_DIR", self.root / "logs"),
                     patch.object(config, "STATE_DIR", self.root / "state"),
                     patch.object(db, "DB_PATH", self.root / "studio.sqlite"),
                     patch("core.dedupe.known_titles_from_db", return_value=[]),
                     patch.dict(os.environ, QUIET)):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.tmp.cleanup)
        db.init_db()

    def failed_job(self, error, fmt="shorts", **extra):
        job_id = db.save_video(SCRIPT["title"], fmt, "english", "science", SCRIPT,
                               topic_key=dedupe.topic_key("Why ice floats"), **extra)
        db.update_video(job_id, status="failed", error=error)
        return job_id


class ClassificationTests(unittest.TestCase):
    def test_transient_failures_are_retryable(self):
        for error in ("FFmpegError: Command returned non-zero exit status 1",
                      "RuntimeError: No scene-matched visual was available for Shorts scene 2. Retry later "
                      "or configure a working image provider/Pixabay key.",
                      "ConnectionError: HTTPSConnectionPool(host='image.pollinations.ai') timed out",
                      "LLMError: every provider was unavailable",
                      ""):
            with self.subTest(error=error):
                self.assertTrue(recovery.classify_error(error)[0])

    def test_failures_that_would_repeat_are_never_retried(self):
        cases = {
            "GeminiCredentialError: API key not valid": "credentials",
            "GeminiConfigError: 'models/x y' is not a valid model id": "configuration",
            "ValueError: Shorts script failed content QA: too few scenes": "invalid script or configuration",
            "RuntimeError: Video quality inspection failed; refusing to mark this render complete.": "quality gate",
            "FFmpegUnavailable: FFmpeg is not installed": "missing tool",
            "VoiceProviderUnavailable: no narration provider": "no narration provider installed",
            "ReleaseBlocked: Upload blocked: technical_qa": "release gate",
            "DuplicateUpload: already uploaded": "duplicate",
            "RuntimeError: 401 Unauthorized from provider": "credentials",
            "KeyboardInterrupt: ": "cancelled",
            "ValueError: Independent narration phrase QA failed: unresolved=[0, 37], uninspected=0": "narration quality gate",
            "ValueError: Narration repair exhausted": "narration quality gate",
        }
        for error, reason in cases.items():
            with self.subTest(error=error):
                self.assertEqual(recovery.classify_error(error), (False, reason))

    def test_generic_value_errors_still_mean_invalid_script(self):
        self.assertEqual(recovery.classify_error("ValueError: something unexpected"),
                         (False, "invalid script or configuration"))

    def test_attempts_are_bounded(self):
        for raw, expected in (("0", 0), ("1", 1), ("9", 3), ("-4", 0), ("abc", 1), ("", 1)):
            with patch.dict(os.environ, {"BUILD_RECOVERY_ATTEMPTS": raw}):
                self.assertEqual(recovery.max_attempts(), expected)


class ResumeTests(_Sandbox):
    def test_manual_resume_preserves_finished_and_linked_outputs(self):
        import run

        for status, remote in (("done", None), ("approved", None), ("failed", "video-id")):
            with self.subTest(status=status, remote=remote):
                job_id = self.failed_job("RuntimeError: interrupted")
                db.update_video(job_id, status=status, youtube_id=remote)
                with patch.object(run, "build_shorts") as build:
                    with self.assertRaisesRegex(SystemExit, f"Job #{job_id} cannot be resumed"):
                        run.cmd_resume(SimpleNamespace(id=job_id, voice_gender=None))
                    build.assert_not_called()
                row = db.get_video(job_id)
                self.assertEqual((row["status"], row["youtube_id"], row["attempts"]), (status, remote, 0))

    def test_only_jobs_created_by_this_run_are_considered(self):
        old = self.failed_job("RuntimeError: old failure")
        before = recovery.job_ids()
        self.assertIsNone(recovery.find_failed_job(before))
        new = self.failed_job("RuntimeError: new failure")
        self.assertEqual(recovery.find_failed_job(before)["id"], new)
        self.assertNotEqual(old, new)

    def test_unclassified_longform_failures_and_scriptless_jobs_are_not_resumed(self):
        long_id = self.failed_job("RuntimeError: Documentary research preflight failed", fmt="longform")
        self.assertFalse(recovery.can_resume(db.get_video(long_id))[0])
        short_id = self.failed_job("RuntimeError: x")
        db.update_video(short_id, script_json="")
        self.assertFalse(recovery.can_resume(db.get_video(short_id))[0])

    def test_longform_transient_failure_resumes_the_same_job(self):
        script = {"title": "Why ice floats", "sections": [{"narration": "Ice is less dense than water."}],
                  "voice_gender": "female", "subtitle_language": "english"}
        job = db.save_video(script["title"], "longform", "hinglish", "science", script)
        db.update_video(job, status="failed", error="FFmpegTimeout: render timed out")
        self.assertTrue(recovery.can_resume(db.get_video(job))[0])
        with patch("core.pipeline.build_longform", return_value="longform.mp4") as render, \
                patch("core.pipeline.build_shorts") as shorts, patch("core.recovery.finalise") as finalise:
            self.assertEqual(recovery.resume(db.get_video(job)), "longform.mp4")
        render.assert_called_once_with(script, job, language="hinglish", voice_gender="female",
                                       subtitle_language="english")
        shorts.assert_not_called()
        finalise.assert_called_once()

    def test_resume_rebuilds_and_records_the_job_like_the_normal_path(self):
        topics_file = self.root / "topics.json"
        topics_file.write_text(json.dumps([{"title": "Why ice floats"}, {"title": "Other topic"}]))
        job_id = self.failed_job("FFmpegError: render crashed")
        out = self.root / "output" / f"shorts_{job_id}.mp4"

        def fake_build(script, vid, language="english", **_):
            self.assertEqual(script["title"], SCRIPT["title"])
            db.update_video(vid, status="done", video_path=str(out))
            return out

        with patch("core.pipeline.build_shorts", side_effect=fake_build) as build, \
                patch("core.topics.TOPICS_PATH", topics_file):
            result = recovery.resume(db.get_video(job_id))
        self.assertEqual(result, str(out))
        build.assert_called_once()
        row = db.get_video(job_id)
        self.assertEqual(row["attempts"], 1)
        entries = dedupe.Ledger().entries
        self.assertEqual([(e["kind"], e["status"], e["job_id"]) for e in entries], [("shorts", "built", job_id)])
        self.assertEqual(entries[0]["key"], dedupe.topic_key("Why ice floats"))
        stored = json.loads(topics_file.read_text())
        self.assertTrue(stored[0].get("done"))
        self.assertFalse(stored[1].get("done"))

    def test_recovered_news_job_marks_its_sources_seen(self):
        job_id = self.failed_job("FFmpegError: render crashed", fmt="news_short", source_ref="src-a,src-b")
        with patch("core.pipeline.build_shorts", return_value=self.root / "x.mp4"):
            recovery.resume(db.get_video(job_id))
        seen = json.loads((self.root / "state" / "daily_news" / "seen.json").read_text())
        self.assertEqual(seen["ids"], ["src-a", "src-b"])
        entry = dedupe.Ledger().entries[0]
        self.assertEqual((entry["kind"], entry["source_refs"]), ("news_short", ["src-a", "src-b"]))


class SafeResumeTests(_Sandbox):
    """Both resume entry points fail closed and use the same local release locks."""

    def args(self, job_id):
        return SimpleNamespace(id=job_id, voice_gender=None)

    def assert_blocked(self, job_id, reason):
        import run
        from core import pipeline
        before = db.get_video(job_id)
        with patch.object(pipeline, "build_shorts") as automatic, \
                patch.object(run, "build_shorts") as shorts, patch.object(run, "build_longform") as longform, \
                patch.object(run, "send") as notify:
            with self.assertRaisesRegex(RuntimeError, reason):
                recovery.resume(before)
            with self.assertRaisesRegex(SystemExit, reason):
                run.cmd_resume(self.args(job_id))
        automatic.assert_not_called()
        shorts.assert_not_called()
        longform.assert_not_called()
        notify.assert_not_called()
        self.assertEqual(db.get_video(job_id), before)

    def test_completed_and_youtube_linked_jobs_are_not_rebuilt(self):
        for update, reason in (({"status": "done"}, "unfinished"),
                               ({"status": "published"}, "unfinished"),
                               ({"status": "failed", "youtube_id": "remote-id"}, "linked")):
            with self.subTest(update=update):
                job_id = self.failed_job("RuntimeError: interrupted")
                db.update_video(job_id, **update)
                self.assert_blocked(job_id, reason)

    def test_evidence_at_job_or_package_root_is_preserved(self):
        from core.upload_guard import RELEASE_EVIDENCE_NAMES
        for subdir in ("", "shared_review_package"):
            for name in RELEASE_EVIDENCE_NAMES:
                with self.subTest(subdir=subdir, name=name):
                    job_id = self.failed_job("RuntimeError: interrupted")
                    folder = config.BUILD_DIR / f"job_{job_id}" / subdir
                    folder.mkdir(parents=True)
                    evidence = folder / name
                    evidence.write_bytes(b"preserve-this-evidence")
                    self.assert_blocked(job_id, "release recovery evidence")
                    self.assertEqual(evidence.read_bytes(), b"preserve-this-evidence")

    def test_broken_evidence_symlink_also_blocks_recovery(self):
        job_id = self.failed_job("RuntimeError: interrupted")
        folder = config.BUILD_DIR / f"job_{job_id}" / "shared_review_package"
        folder.mkdir(parents=True)
        evidence = folder / "upload_intent.json"
        evidence.symlink_to(folder / "missing-evidence")
        self.assert_blocked(job_id, "release recovery evidence")
        self.assertTrue(evidence.is_symlink())

    def test_existing_default_or_recorded_render_is_never_overwritten(self):
        for fmt, location in (("shorts", "default"), ("longform", "default"), ("shorts", "recorded")):
            with self.subTest(fmt=fmt, location=location):
                job_id = self.failed_job("RuntimeError: interrupted", fmt=fmt)
                name = f"{'longform' if fmt == 'longform' else 'shorts'}_{job_id}.mp4"
                video = (config.OUTPUT_DIR / name) if location == "default" else (self.root / f"other-{job_id}.mp4")
                video.parent.mkdir(parents=True, exist_ok=True)
                video.write_bytes(b"existing-render")
                if location == "recorded":
                    db.update_video(job_id, video_path=str(video))
                self.assert_blocked(job_id, "render already exists")
                self.assertEqual(video.read_bytes(), b"existing-render")

    def test_automatic_resume_rechecks_the_current_row_under_the_lock(self):
        job_id = self.failed_job("RuntimeError: interrupted")
        stale = db.get_video(job_id)
        db.update_video(job_id, status="done", youtube_id="newly-linked")
        with patch("core.pipeline.build_shorts") as build, self.assertRaisesRegex(RuntimeError, "linked"):
            recovery.resume(stale)
        build.assert_not_called()
        self.assertEqual(db.get_video(job_id)["attempts"], 0)

    def test_job_and_package_locks_both_exclude_each_resume_entry_point(self):
        import run
        from filelock import Timeout
        from core.upload_guard import ReviewPackageBusy, job_lock, review_package_lock
        job_id = self.failed_job("RuntimeError: interrupted")
        row = db.get_video(job_id)
        package = config.BUILD_DIR / f"job_{job_id}" / "shared_review_package"
        with patch("core.pipeline.build_shorts") as automatic, patch.object(run, "build_shorts") as manual:
            with job_lock(config.BUILD_DIR, job_id):
                with self.assertRaises(Timeout):
                    recovery.resume(row)
                with self.assertRaisesRegex(SystemExit, "busy"):
                    run.cmd_resume(self.args(job_id))
            with review_package_lock(package):
                with self.assertRaises(ReviewPackageBusy):
                    recovery.resume(row)
                with self.assertRaisesRegex(SystemExit, "busy"):
                    run.cmd_resume(self.args(job_id))
        automatic.assert_not_called()
        manual.assert_not_called()
        self.assertEqual(db.get_video(job_id)["attempts"], 0)

    def test_manual_resume_finalises_eligible_short_news_and_longform_jobs(self):
        import run
        from filelock import Timeout
        from core.upload_guard import ReviewPackageBusy, job_lock, review_package_lock
        for fmt, status in (("shorts", "script_ready"), ("news_short", "building"), ("longform", "failed")):
            with self.subTest(fmt=fmt, status=status):
                job_id = self.failed_job("RuntimeError: interrupted", fmt=fmt)
                db.update_video(job_id, status=status)
                package = config.BUILD_DIR / f"job_{job_id}" / "shared_review_package"
                out = config.OUTPUT_DIR / f"render-{job_id}.mp4"

                def fake_build(script, vid, **_):
                    # The guards remain held through the actual build.
                    with self.assertRaises(Timeout), job_lock(config.BUILD_DIR, job_id):
                        pass
                    with self.assertRaises(ReviewPackageBusy), review_package_lock(package):
                        pass
                    db.update_video(vid, status="done", video_path=str(out))
                    return out

                with patch.object(run, "build_shorts", side_effect=fake_build) as shorts, \
                        patch.object(run, "build_longform", side_effect=fake_build) as longform, \
                        patch.object(run, "send") as notify, patch("core.recovery.finalise", wraps=recovery.finalise) as finalise:
                    run.cmd_resume(self.args(job_id))
                self.assertEqual((shorts.call_count, longform.call_count), ((0, 1) if fmt == "longform" else (1, 0)))
                self.assertEqual(db.get_video(job_id)["attempts"], 1)
                self.assertEqual(db.get_video(job_id)["status"], "done")
                finalise.assert_called_once()
                self.assertEqual(finalise.call_args.args[0]["id"], job_id)
                notify.assert_called_once()


class CommandTests(_Sandbox):
    """The wrapper, driven with tiny real subprocesses so exit codes are genuine."""

    def run_wrapper(self, body, *flags):
        from scripts import build_with_recovery
        script = self.root / "cmd.py"
        script.write_text(body)
        return build_with_recovery.main([*flags, "--", sys.executable, str(script)])

    def test_success_and_upload_blocked_pass_straight_through(self):
        with patch("core.recovery.resume") as resume:
            self.assertEqual(self.run_wrapper("print('ok')"), 0)
            self.assertEqual(self.run_wrapper("import sys; sys.exit(3)"), 3)
        resume.assert_not_called()

    def test_failed_job_is_resumed_once_and_the_step_succeeds(self):
        marker = self.root / "created"
        # The child cannot share the patched module state, so the test creates the
        # failed job at the moment the child exits non-zero.
        body = f"import sys, pathlib; pathlib.Path({str(marker)!r}).write_text('1'); sys.exit(1)"
        from scripts import build_with_recovery
        real_run = build_with_recovery._run

        def run_and_fail(command):
            code, tail = real_run(command)
            self.job_id = self.failed_job("FFmpegError: render crashed")
            return code, tail

        with patch.object(build_with_recovery, "_run", side_effect=run_and_fail), \
                patch("core.recovery.resume", return_value=str(self.root / "shorts_1.mp4")) as resume:
            self.assertEqual(self.run_wrapper(body), 0)
        self.assertTrue(marker.exists())
        self.assertEqual(resume.call_args[0][0]["id"], self.job_id)

    def test_non_retryable_job_failure_keeps_the_original_exit_code(self):
        from scripts import build_with_recovery
        real_run = build_with_recovery._run

        def run_and_fail(command):
            code, tail = real_run(command)
            self.failed_job("GeminiCredentialError: API key not valid")
            return code, tail

        with patch.object(build_with_recovery, "_run", side_effect=run_and_fail), \
                patch("core.recovery.resume") as resume:
            self.assertEqual(self.run_wrapper("import sys; sys.exit(7)"), 7)
        resume.assert_not_called()

    def test_failure_before_a_job_exists_reruns_the_command_once(self):
        counter = self.root / "count"
        body = (f"import sys, pathlib; p = pathlib.Path({str(counter)!r}); "
                "n = int(p.read_text()) + 1 if p.exists() else 1; p.write_text(str(n)); "
                "sys.exit(0 if n >= 2 else 1)")
        self.assertEqual(self.run_wrapper(body), 0)
        self.assertEqual(counter.read_text(), "2")

    def test_rerun_is_bounded_and_a_credential_error_is_not_rerun(self):
        counter = self.root / "count"
        count = (f"import sys, pathlib; p = pathlib.Path({str(counter)!r}); "
                 "n = int(p.read_text()) + 1 if p.exists() else 1; p.write_text(str(n)); ")
        self.assertEqual(self.run_wrapper(count + "sys.exit(5)"), 5)
        self.assertEqual(counter.read_text(), "2")           # original + one retry, never more
        counter.unlink()
        body = count + "raise ValueError('GEMINI_MODEL is not a valid model id')"
        self.assertEqual(self.run_wrapper(body), 1)
        self.assertEqual(counter.read_text(), "1")           # deterministic: not rerun

    def test_recovery_can_be_switched_off(self):
        counter = self.root / "count"
        body = (f"import sys, pathlib; p = pathlib.Path({str(counter)!r}); "
                "n = int(p.read_text()) + 1 if p.exists() else 1; p.write_text(str(n)); sys.exit(1)")
        with patch.dict(os.environ, {"BUILD_RECOVERY_ATTEMPTS": "0"}):
            self.assertEqual(self.run_wrapper(body), 1)
        self.assertEqual(counter.read_text(), "1")

    def test_a_finished_job_is_never_rebuilt_when_a_later_step_fails(self):
        from scripts import build_with_recovery
        real_run = build_with_recovery._run
        calls = []

        def run_then_done(command):
            calls.append(1)
            code, tail = real_run(command)
            job_id = db.save_video("Done video", "shorts", "english", "science", SCRIPT)
            db.update_video(job_id, status="done")
            return code, tail

        with patch.object(build_with_recovery, "_run", side_effect=run_then_done), \
                patch("core.recovery.resume") as resume:
            self.assertEqual(self.run_wrapper("import sys; sys.exit(1)"), 1)
        resume.assert_not_called()
        self.assertEqual(len(calls), 1)

    def test_upload_after_recovery_goes_through_the_release_gate(self):
        from core.release_gate import ReleaseBlocked
        from scripts import build_with_recovery
        real_run = build_with_recovery._run

        def run_and_fail(command):
            code, tail = real_run(command)
            self.job_id = self.failed_job("FFmpegError: render crashed", fmt="news_short")
            return code, tail

        with patch.object(build_with_recovery, "_run", side_effect=run_and_fail), \
                patch("core.recovery.resume", return_value="x.mp4"), \
                patch("core.publish.publish_job", side_effect=ReleaseBlocked("blocked: fallback visuals")) as publish:
            code = self.run_wrapper("import sys; sys.exit(1)", "--upload-after-recovery")
        self.assertEqual(code, 3)                          # built, upload blocked
        publish.assert_called_once_with(self.job_id, wait=True)


if __name__ == "__main__":
    unittest.main()
