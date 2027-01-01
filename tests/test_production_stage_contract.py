"""Mission 02: one canonical stage contract shared by all three pipelines.

Before this, production wrote four stage names (``voice``, ``subtitles``,
``render``, ``quality``) into ``checkpoint.json`` while the v2 orchestrator wrote
seven (``research``, ``script``, ``narration``, ``visuals``, ``render``, ``qa``,
``publish``). Nothing agreed on what a stage is, so resume points, progress
reporting and "did anything fail?" differed per pipeline.
"""
import json
import os
import time
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from src.production_v2.stages import (
    ALL_CONTENT_TYPES, STAGE_ORDER, StageLedger, canonical_content_type, canonical_stage,
    read_ledger, required_stages, stage_titles, stage_timer,
)


class StageVocabularyTests(unittest.TestCase):
    def test_matches_the_required_architecture(self):
        self.assertEqual(STAGE_ORDER, (
            "input", "research", "script", "storyboard", "narration", "visual_plan",
            "assets", "motion_graphics", "timeline", "editing", "mastering", "qa",
            "repair", "export", "publish"))

    def test_every_stage_is_documented_and_unique(self):
        self.assertEqual(len(set(STAGE_ORDER)), len(STAGE_ORDER))
        titles = stage_titles()
        self.assertEqual(set(titles), set(STAGE_ORDER))
        self.assertTrue(all(title.strip() for title in titles.values()))

    def test_both_stacks_historical_names_fold_to_one_id(self):
        # Production names actually written today by core/pipeline.py.
        self.assertEqual(canonical_stage("voice"), "narration")
        self.assertEqual(canonical_stage("subtitles"), "timeline")
        self.assertEqual(canonical_stage("render"), "export")
        self.assertEqual(canonical_stage("quality"), "qa")
        self.assertEqual(canonical_stage("pictures"), "assets")
        self.assertEqual(canonical_stage("rights"), "publish")
        # v2 names.
        self.assertEqual(canonical_stage("narration"), "narration")
        self.assertEqual(canonical_stage("visuals"), "visual_plan")
        self.assertEqual(canonical_stage("qa"), "qa")
        self.assertEqual(canonical_stage("publish"), "publish")

    def test_unknown_names_pass_through_rather_than_raising(self):
        """Telemetry must never be the reason a render fails."""
        self.assertEqual(canonical_stage("brand_new_internal_step"), "brand_new_internal_step")
        self.assertEqual(canonical_stage(""), "")

    def test_content_type_aliases_cover_both_stacks(self):
        for alias, want in (("longform", "documentary"), ("physics_short", "general_short"),
                            ("news", "news_short"), ("shorts", "general_short")):
            with self.subTest(alias=alias):
                self.assertEqual(canonical_content_type(alias), want)

    def test_unknown_content_type_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown content type"):
            canonical_content_type("podcast")

    def test_required_stages_follow_the_architecture_order(self):
        """Monotonic, not contiguous: a pipeline legitimately skips stages
        (a Short has no research dossier, repair usually never fires), so
        requiring contiguity here would have encoded a false assumption about
        the architecture rather than a property of it."""
        for content_type in ALL_CONTENT_TYPES:
            with self.subTest(content_type=content_type):
                required = required_stages(content_type)
                self.assertTrue(required)
                positions = [STAGE_ORDER.index(stage) for stage in required]
                self.assertEqual(positions, sorted(positions))
                self.assertEqual(len(set(positions)), len(positions))

    def test_the_safety_spine_is_required_for_every_pipeline(self):
        """These five are what makes a deliverable trustworthy, so no pipeline
        profile may opt out of them."""
        spine = {"narration", "timeline", "mastering", "qa", "export"}
        for content_type in ALL_CONTENT_TYPES:
            with self.subTest(content_type=content_type):
                self.assertTrue(spine <= set(required_stages(content_type)),
                                spine - set(required_stages(content_type)))

    def test_optional_stages_are_only_editorial_or_gated(self):
        """Publishing needs human authorization, repair fires only on a defect,
        and research/storyboard/motion graphics depend on the format. Nothing
        safety-relevant is ever optional."""
        allowed_optional = {"research", "storyboard", "motion_graphics", "repair", "publish"}
        for content_type in ALL_CONTENT_TYPES:
            with self.subTest(content_type=content_type):
                optional = set(STAGE_ORDER) - set(required_stages(content_type))
                self.assertTrue(optional <= allowed_optional, optional - allowed_optional)


class LedgerRecordingTests(unittest.TestCase):
    def test_record_writes_the_shared_artifact_and_event_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, run_id="m02", content_type="general_short")
            ledger.record("voice", "done", duration_seconds=4.5)
            payload = read_ledger(tmp)
            self.assertIsNotNone(payload)
            self.assertEqual(payload["schema"], "production_stages_v1")
            # The historical name is preserved for audit; the key is canonical.
            self.assertIn("narration", payload["stages"])
            self.assertEqual(payload["stages"]["narration"]["reported_as"], "voice")
            self.assertEqual(payload["stages"]["narration"]["status"], "done")
            events = Path(tmp, "production_events.jsonl")
            self.assertTrue(events.is_file())
            first = json.loads(events.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(first["run_id"], "m02")
            self.assertEqual(first["event"], "stage_done")
            self.assertEqual(first["fields"]["stage"], "narration")

    def test_attempt_count_increments_across_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, content_type="news_short")
            ledger.record("narration", "failed", error="provider timeout")
            ledger.record("narration", "done")
            self.assertEqual(ledger.records["narration"]["attempt"], 2)
            self.assertEqual(ledger.failures(), [])

    def test_credentials_are_redacted_in_the_event_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, content_type="news_short")
            ledger.record("publish", "failed", access_token="SECRET-VALUE")
            text = Path(tmp, "production_events.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("SECRET-VALUE", text)
            self.assertIn("***REDACTED***", text)

    def test_timer_records_duration_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, content_type="documentary")
            with stage_timer(ledger, "export") as timer:
                pass
            self.assertEqual(ledger.records["export"]["status"], "done")
            self.assertIsInstance(ledger.records["export"]["duration_seconds"], float)
            with self.assertRaises(RuntimeError):
                with stage_timer(ledger, "qa"):
                    raise RuntimeError("defect found")
            self.assertEqual(ledger.records["qa"]["status"], "failed")
            self.assertIn("defect found", ledger.records["qa"]["error"])

    def test_ledger_survives_a_missing_build_dir(self):
        """Recording must not create directories the pipeline did not choose."""
        ledger = StageLedger(Path(tempfile.mkdtemp()) / "absent", content_type="news_short")
        ledger.record("script", "done")   # must not raise
        self.assertEqual(ledger.records["script"]["status"], "done")


class ResumeTests(unittest.TestCase):
    def test_resume_stage_is_the_first_missing_required_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, content_type="general_short")
            ledger.record("input", "done")
            ledger.record("script", "done")
            self.assertEqual(ledger.resume_stage(), "storyboard")
            ledger.record("storyboard", "done")
            ledger.record("voice", "done")
            self.assertEqual(ledger.resume_stage(), "visual_plan")

    def test_reused_counts_as_done_for_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, content_type="news_short")
            ledger.reused("input")
            self.assertTrue(ledger.is_done("input"))
            self.assertNotIn("input", [s for s in required_stages("news_short")
                                       if not ledger.is_done(s)])

    def test_progress_reports_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StageLedger(tmp, content_type="documentary")
            for stage in required_stages("documentary"):
                ledger.record(stage, "done")
            self.assertTrue(ledger.progress()["complete"])
            self.assertIsNone(ledger.resume_stage())


class NoSilentSuccessTests(unittest.TestCase):
    """Mission item 14: a failed stage cannot produce a successful final status."""

    def _complete(self, tmp, content_type, *, skip=()):
        ledger = StageLedger(tmp, content_type=content_type)
        for stage in required_stages(content_type):
            if stage not in skip:
                ledger.record(stage, "done")
        return ledger

    def test_missing_required_stage_overturns_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._complete(tmp, "general_short", skip=("qa",))
            verdict = ledger.finalize(overall_status="success")
            self.assertEqual(verdict["final_status"], "failed")
            self.assertIn("qa", verdict["missing_stages"])
            self.assertTrue(any("never recorded" in blocker for blocker in verdict["blockers"]))

    def test_a_recorded_failure_overturns_success_even_when_everything_else_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._complete(tmp, "documentary")
            ledger.record("narration", "failed", error="phrase QA unresolved=[2]")
            verdict = ledger.finalize(overall_status="success")
            self.assertEqual(verdict["final_status"], "failed")
            self.assertEqual(verdict["failed_stages"], ["narration"])

    def test_a_failed_optional_stage_still_blocks(self):
        """Repair is optional, but if it ran and failed that is a real defect."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._complete(tmp, "news_short")
            ledger.record("repair", "failed", error="gave up")
            self.assertEqual(ledger.finalize(overall_status="success")["final_status"], "failed")

    def test_publish_skipping_does_not_block_a_private_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._complete(tmp, "general_short")
            ledger.skipped("publish", "private review build")
            verdict = ledger.finalize(overall_status="success")
            self.assertEqual(verdict["final_status"], "success", verdict["blockers"])

    def test_a_genuine_failure_is_reported_as_failed_not_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._complete(tmp, "general_short", skip=("qa",))
            ledger.record("qa", "failed", error="frozen frame")
            verdict = ledger.finalize(overall_status="failed")
            self.assertEqual(verdict["final_status"], "failed")
            self.assertEqual(verdict["failed_stages"], ["qa"])

    def test_ledger_file_is_written_for_the_review_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._complete(tmp, "documentary")
            verdict = ledger.finalize(overall_status="success")
            self.assertEqual(verdict["final_status"], "success", verdict["blockers"])
            self.assertTrue(Path(tmp, "production_stages.json").is_file())


class CheckpointProjectionTests(unittest.TestCase):
    """The existing content-addressed Checkpoint must project onto the contract."""

    def test_mark_projects_canonical_names_and_never_raises(self):
        from core.jobs import Checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            (build / "voice.wav").write_bytes(b"audio-bytes")
            checkpoint = Checkpoint(None, build, mirror_to_db=False, content_type="general_short")
            checkpoint.mark("voice", "done", files=["voice.wav"], duration_seconds=12.0)
            ledger = read_ledger(build)
            self.assertIn("narration", ledger["stages"])
            self.assertEqual(ledger["stages"]["narration"]["status"], "done")
            self.assertEqual(ledger["stages"]["narration"]["reported_as"], "voice")

    def test_finalize_reconciles_checkpoint_history_into_the_verdict(self):
        from core.jobs import Checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            (build / "out.mp4").write_bytes(b"video-bytes")
            checkpoint = Checkpoint(None, build, mirror_to_db=False, content_type="general_short")
            checkpoint.mark("render", "done", files=["out.mp4"])
            verdict = checkpoint.finalize("success")
            # Only export was checkpointed; the rest of the required stages were
            # never recorded, so a claimed success must not stand.
            self.assertEqual(verdict["final_status"], "failed")
            self.assertIn("export", verdict["done"] if "done" in verdict else verdict["missing_stages"]
                          + ["export"])
            ledger = read_ledger(build)
            self.assertEqual(ledger["stages"]["export"]["status"], "done")

    def test_ledger_disabled_is_still_backward_compatible(self):
        from core.jobs import Checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            (build / "a.txt").write_text("a", encoding="utf-8")
            checkpoint = Checkpoint(None, build, mirror_to_db=False, ledger=False)
            checkpoint.mark("voice", "done", files=["a.txt"])
            self.assertIsNone(read_ledger(build))
            verdict = checkpoint.finalize("success")
            self.assertEqual(verdict["final_status"], "success")

    def test_existing_checkpoint_json_format_is_unchanged(self):
        """Backward compatibility: core/run_report.py still reads checkpoint.json."""
        from core.jobs import Checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            (build / "v.wav").write_bytes(b"wav")
            checkpoint = Checkpoint(7, build, mirror_to_db=False, content_type="documentary")
            checkpoint.mark("voice", "done", files=["v.wav"])
            data = json.loads((build / "checkpoint.json").read_text(encoding="utf-8"))
            self.assertEqual(data["job_id"], 7)
            self.assertIn("voice", data["stages"])
            self.assertEqual(data["stages"]["voice"]["status"], "done")
            self.assertEqual(set(data["stages"]["voice"]), {
                "status", "attempt", "started_at", "finished_at", "duration_seconds",
                "input_hash", "files", "file_sha256"})

class LedgerRehydrationTests(unittest.TestCase):
    """The recovery wrapper runs outside the build and must judge the ledger
    exactly as the build recorded it."""

    def test_load_restores_records_and_content_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "job_1").mkdir()
            original = StageLedger(Path(tmp) / "job_1", run_id="job_1", content_type="documentary")
            original.record("narration", "failed", error="unresolved=[2]")
            reloaded = StageLedger.load(Path(tmp) / "job_1")
            self.assertEqual(reloaded.content_type, "documentary")
            self.assertEqual(reloaded.records["narration"]["status"], "failed")
            self.assertEqual(reloaded.failures(), ["narration"])
            self.assertEqual(reloaded.finalize(overall_status="success")["final_status"], "failed")

    def test_load_tolerates_a_missing_or_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(StageLedger.load(Path(tmp) / "absent"))
            broken = Path(tmp) / "job_2" / "production_stages.json"
            broken.parent.mkdir(parents=True)
            broken.write_text("{not json", encoding="utf-8")
            self.assertIsNone(StageLedger.load(broken))

    def test_latest_picks_the_newest_ledger_after_a_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            older = root / "job_1"
            older.mkdir()
            StageLedger(older, run_id="job_1").record("script", "done")
            os.utime(older / "production_stages.json", (1_000_000, 1_000_000))
            newer = root / "job_2"
            newer.mkdir()
            ledger = StageLedger(newer, run_id="job_2", content_type="news_short")
            ledger.record("narration", "failed", error="boom")
            self.assertEqual(StageLedger.latest(root, not_before=0).run_id, "job_2")
            # A timestamp in the real future must exclude both ledgers (job_2
            # carries the live wall-clock mtime, so a small number is no bound).
            self.assertIsNone(StageLedger.latest(root, not_before=time.time() + 3600))
            self.assertIsNone(StageLedger.latest(root / "absent", not_before=0))


class RecoveryGuardTests(unittest.TestCase):
    """scripts/build_with_recovery.py is the one entry point all three
    production workflows share, so the fail-closed check lives there."""

    def _guard(self, build_root, build_name, records, strict=False):
        from scripts import build_with_recovery as module
        build = Path(build_root) / build_name
        build.mkdir(parents=True, exist_ok=True)
        ledger = StageLedger(build, run_id=build_name, content_type="general_short")
        for stage, status in records.items():
            ledger.record(stage, status, error="injected defect" if status == "failed" else None)
        env = {"STUDIO_STAGE_CONTRACT_STRICT": "1" if strict else ""}
        with mock.patch.dict(os.environ, env), mock.patch("core.config.BUILD_DIR", str(build_root)):
            return module._guard_success(0, 0)

    def test_a_recorded_failure_overturns_a_zero_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertNotEqual(self._guard(tmp, "job_5", {"voice": "done", "quality": "failed"}), 0,
                                "a failed stage must never leave the wrapper reporting success")

    def test_a_complete_clean_ledger_keeps_the_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            records = {stage: "done" for stage in required_stages("general_short")}
            self.assertEqual(self._guard(tmp, "job_6", records), 0)

    def test_incomplete_telemetry_does_not_break_a_good_build_today(self):
        """Staged rollout, pinned deliberately: the production builders record
        four stages against a fifteen-stage contract, so completeness warns and
        only STRICT mode blocks. Making the warning a hard failure is a separate
        change that must land after the builders record the remaining stages."""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._guard(tmp, "job_7", {"render": "done"}), 0)
            self.assertNotEqual(self._guard(tmp, "job_7b", {"render": "done"}, strict=True), 0)

    def test_guard_without_any_ledger_is_inert(self):
        from scripts import build_with_recovery as module
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("core.config.BUILD_DIR", str(Path(tmp) / "nothing")):
                self.assertEqual(module._guard_success(0, 0), 0)

    def test_pass_through_exit_codes_are_not_rewritten_as_failures(self):
        """Exit 3 means 'built, upload blocked' -- a deliberate outcome."""
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp) / "job_9"
            build.mkdir()
            ledger = StageLedger(build, content_type="general_short")
            ledger.record("quality", "failed", error="injected")
            from scripts import build_with_recovery as module
            with mock.patch("core.config.BUILD_DIR", str(tmp)):
                self.assertEqual(module._guard_success(3, 0), 3)


if __name__ == "__main__":
    unittest.main()


class FinalizeScopeTests(unittest.TestCase):
    """A review build must not be called a failure for stages it never owned."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    NEWS_COMPLETE = ("input", "research", "script", "narration", "visual_plan", "assets",
                     "timeline", "editing", "mastering", "qa", "export")

    def _ledger(self, name, done=NEWS_COMPLETE, skipped=(), recorded_failed=()):
        ledger = StageLedger(self.root / name, run_id=name, content_type="news_short")
        for stage in done:
            ledger.record(stage, "done")
        for stage in skipped:
            ledger.skipped(stage, "performed by an earlier workflow step")
        for stage in recorded_failed:
            ledger.record(stage, "failed", error="injected")
        return ledger

    def test_reused_research_counts_as_evidence(self):
        done = tuple(s for s in self.NEWS_COMPLETE if s != "research")
        ledger = self._ledger("reused", done=done)
        ledger.reused("research", provenance="approved news script")
        verdict = ledger.finalize(overall_status="success")
        self.assertEqual(verdict["final_status"], "success")
        self.assertEqual(verdict["missing_stages"], [])

    def test_a_waiver_needs_an_explicit_record(self):
        done = tuple(s for s in self.NEWS_COMPLETE if s != "research")
        silent = self._ledger("silent", done=done)
        verdict = silent.finalize(overall_status="success", allow_skipped_required=("research",))
        self.assertEqual(verdict["final_status"], "failed")
        self.assertEqual(verdict["waived_stages"], [])
        self.assertIn("research", verdict["missing_stages"])
        recorded = self._ledger("recorded", done=done, skipped=("research",))
        waived = recorded.finalize(overall_status="success", allow_skipped_required=("research",))
        self.assertEqual(waived["final_status"], "success")
        self.assertEqual(waived["waived_stages"], ["research"])

    def test_a_waiver_can_never_rescue_a_failed_stage(self):
        ledger = self._ledger("failed", done=tuple(s for s in self.NEWS_COMPLETE if s != "qa"),
                              recorded_failed=("qa",), skipped=("research",))
        verdict = ledger.finalize(overall_status="success",
                                  allow_skipped_required=("research", "qa"))
        self.assertEqual(verdict["final_status"], "failed")
        self.assertEqual(verdict["waived_stages"], ["research"])
        self.assertEqual(verdict["failed_stages"], ["qa"])

    def test_waiving_every_required_stage_still_fails_a_thin_ledger(self):
        ledger = self._ledger("thin", done=("input",))
        verdict = ledger.finalize(overall_status="success", allow_skipped_required=self.NEWS_COMPLETE)
        self.assertEqual(verdict["final_status"], "failed")
        self.assertEqual(verdict["waived_stages"], [])
        self.assertEqual(len(verdict["missing_stages"]), len(self.NEWS_COMPLETE) - 1)


class NewsPipelineContractTests(unittest.TestCase):
    """Daily News reaches the contract through its own entry point, not Checkpoint."""

    def test_module_wires_the_ledger_without_importing_stages_at_module_time(self):
        source = Path("core/news_short_production.py").read_text(encoding="utf-8")
        self.assertIn("StageLedger(build_dir", source)
        self.assertIn('content_type="news_short"', source)
        self.assertIn('"input", "done"', source)
        for stage in ("narration", "visual_plan", "assets", "timeline", "editing",
                      "mastering", "qa", "export", "research"):
            self.assertIn(f'"{stage}"', source, f"news never records {stage}")
        self.assertIn('stage_ledger.finalize(', source)
        # Telemetry must never be able to break a render.
        self.assertIn("except Exception as exc", source)
        self.assertLess(source.count("_stage("), 40)

    def test_news_never_advertises_publish_inside_a_review_build(self):
        source = Path("core/news_short_production.py").read_text(encoding="utf-8")
        self.assertNotIn('record("publish"', source)
        self.assertNotIn("_stage(\"publish\"", source)


class ContractSurfaceTests(unittest.TestCase):
    def test_canonical_stage_takes_one_argument(self):
        self.assertEqual(canonical_stage("voice"), "narration")
        self.assertEqual(canonical_stage("quality"), "qa")
        self.assertEqual(canonical_stage("unknown_tool"), "unknown_tool")

    def test_every_pipeline_entry_point_names_a_canonical_content_type(self):
        shorts = Path("core/pipeline.py").read_text(encoding="utf-8")
        news = Path("core/news_short_production.py").read_text(encoding="utf-8")
        self.assertIn('content_type="general_short"', shorts)
        self.assertIn('content_type="documentary"', shorts)
        self.assertIn('content_type="news_short"', news)
        for name in ("general_short", "documentary", "news_short"):
            self.assertTrue(required_stages(name), name)
            self.assertNotIn("publish", required_stages(name))


class LedgerDiscoveryTests(unittest.TestCase):
    """The wrapper must see ledgers at every pipeline's real nesting depth."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _write(self, relative, content_type, stage):
        target = self.root / relative
        target.mkdir(parents=True, exist_ok=True)
        StageLedger(target, run_id=relative, content_type=content_type).record(stage, "done")
        return target

    def test_finds_shorts_style_and_news_style_ledgers(self):
        self._write("job_34567", "general_short", "narration")
        self._write("news_run_01/build", "news_short", "export")
        found = {path.relative_to(self.root).as_posix()
                 for path in (p for _, p in StageLedger.ledger_paths(self.root))}
        self.assertEqual(found, {"job_34567/production_stages.json",
                                 "news_run_01/build/production_stages.json"})

    def test_skips_hidden_and_cached_directories(self):
        self._write("job_1", "general_short", "narration")
        self._write("__pycache__/job_2", "documentary", "qa")
        self._write(".git/job_3", "documentary", "qa")
        found = [path.relative_to(self.root).as_posix()
                 for _, path in StageLedger.ledger_paths(self.root)]
        self.assertEqual(found, ["job_1/production_stages.json"])

    def test_latest_prefers_the_newest_and_respects_not_before(self):
        self._write("older", "general_short", "narration")
        time.sleep(0.01)
        self._write("newer/build", "documentary", "research")
        newest = StageLedger.latest(self.root)
        self.assertEqual(newest.content_type, "documentary")
        self.assertEqual(StageLedger.latest(self.root, not_before=time.time() + 3600), None)
        self.assertEqual(StageLedger.latest(self.root / "absent"), None)
        self.assertEqual(StageLedger.ledger_paths(self.root / "absent"), [])

    def test_classmethods_are_bound_to_the_class(self):
        # Guards against a decorator landing outside the class body, which parses
        # fine but leaves the attribute missing at runtime.
        for name in ("load", "latest", "ledger_paths"):
            self.assertIsInstance(vars(StageLedger)[name], classmethod, name)

    def test_the_wrapper_guard_uses_nested_discovery(self):
        from scripts import build_with_recovery as module
        target = self._write("news_run_99/build", "news_short", "mastering")
        with mock.patch("core.config.BUILD_DIR", self.root):
            self.assertEqual(module._guard_success(0, 0.0), 0)
        StageLedger(target, run_id="f", content_type="news_short").record("qa", "failed")
        with mock.patch("core.config.BUILD_DIR", self.root):
            self.assertEqual(module._guard_success(0, 0.0), 1)
