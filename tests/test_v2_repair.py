"""§9.7 bounded autonomous repair loop: strategies, limits, history, escalation."""
from __future__ import annotations

import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from src.production_v2 import repair
from src.production_v2.config import V2Config
from src.production_v2.models import NarrationSegment
from src.production_v2.repair import (NEVER_AUTO_REPAIRED, RepairOutcome,
                                      find_strategy, make_revalidator,
                                      run_repair_loop)


def passing(name: str = "part") -> dict:
    return {"status": "PASS", "issues": [], "warnings": [], "evidence": {name: True}}


def failing(issue: str, name: str = "part") -> dict:
    return {"status": "FAIL", "issues": [issue], "warnings": [], "evidence": {name: True}}


ALL_PARTS = ("technical", "visual", "audio", "subtitles", "research", "content", "copyright")


def all_parts(status="PASS") -> dict:
    return {name: passing(name) if status == "PASS" else failing(f"{name} defect", name)
            for name in ALL_PARTS}


def write_clipped_wav(path: Path, seconds: float = 1.0, rate: int = 16000) -> None:
    """A full-scale sine that trips the clip/full-scale QA checks."""
    frames = bytearray()
    for index in range(int(seconds * rate)):
        value = 32767 if (index // 8) % 2 == 0 else -32767
        frames += struct.pack("<h", value)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))


class LoopMechanicsTests(unittest.TestCase):
    def test_all_passing_parts_are_a_no_op(self):
        parts = all_parts()
        outcome = run_repair_loop(parts, revalidate=lambda n: passing(n),
                                  context={}, max_attempts=2)
        self.assertFalse(outcome.attempted)
        self.assertFalse(outcome.escalated)
        self.assertEqual(outcome.attempts, [])

    def test_research_defects_are_escalated_and_never_repaired(self):
        parts = all_parts()
        parts["research"] = failing("unsupported claim")
        revalidated = []
        outcome = run_repair_loop(parts, revalidate=lambda n: revalidated.append(n) or passing(n),
                                  context={}, max_attempts=3)
        self.assertFalse(outcome.attempted)
        self.assertTrue(outcome.escalated)
        self.assertEqual(revalidated, [])
        self.assertEqual(outcome.attempts[0].strategy, "escalate")
        self.assertEqual(outcome.attempts[0].root_cause, NEVER_AUTO_REPAIRED["research"])

    def test_retry_limit_is_bounded_and_records_exhaustion(self):
        parts = all_parts()
        parts["subtitles"] = failing("stale cues")
        fake_a = repair.RepairStrategy(
            name="fake_a", parts=("subtitles",),
            root_cause="synthetic defect a", matches=lambda issue: True,
            repair=lambda context: "claimed fix")
        fake_b = repair.RepairStrategy(
            name="fake_b", parts=("subtitles",),
            root_cause="synthetic defect b", matches=lambda issue: True,
            repair=lambda context: "claimed fix")
        with patch.object(repair, "STRATEGIES", (fake_a, fake_b)):
            outcome = run_repair_loop(parts, revalidate=lambda n: failing("still stale"),
                                      context={}, max_attempts=2)
        self.assertTrue(outcome.attempted)
        self.assertTrue(outcome.exhausted)
        self.assertTrue(outcome.escalated)
        # Both distinct strategies were tried once; the budget is never spent
        # retrying the same deterministic strategy (§9.7 bounded loop).
        self.assertEqual({a.strategy for a in outcome.attempts
                          if a.strategy.startswith("fake_")}, {"fake_a", "fake_b"})
        self.assertTrue(any(a.outcome == "failed" for a in outcome.attempts))
        self.assertEqual(outcome.as_dict()["final_state"], "ESCALATED_TO_REVIEW")

    def test_budget_is_exhausted_before_a_third_strategy_runs(self):
        parts = all_parts()
        parts["subtitles"] = failing("stale cues")
        strategies = tuple(
            repair.RepairStrategy(name=f"fake_{i}", parts=("subtitles",),
                                  root_cause=f"cause {i}",
                                  matches=lambda issue: True,
                                  repair=lambda context: "fix")
            for i in range(3))
        with patch.object(repair, "STRATEGIES", strategies):
            outcome = run_repair_loop(parts, revalidate=lambda n: failing("still stale"),
                                      context={}, max_attempts=2)
        self.assertEqual([a.strategy for a in outcome.attempts
                          if a.strategy.startswith("fake_")],
                         ["fake_0", "fake_1"])
        self.assertTrue(any(a.outcome == "budget_exhausted" for a in outcome.attempts))
        self.assertTrue(outcome.exhausted)
        self.assertTrue(outcome.escalated)

    def test_zero_attempts_disables_repair_but_keeps_escalation(self):
        parts = all_parts()
        parts["subtitles"] = failing("stale cues")
        outcome = run_repair_loop(parts, revalidate=lambda n: passing(n),
                                  context={}, max_attempts=0)
        self.assertFalse(outcome.attempted)
        self.assertTrue(outcome.escalated)
        self.assertTrue(any(a.outcome in {"not_repairable", "budget_exhausted"}
                            for a in outcome.attempts))

    def test_history_records_root_cause_for_every_attempt(self):
        parts = all_parts()
        parts["visual"] = failing("repeated imagery")
        outcome = run_repair_loop(parts, revalidate=lambda n: passing(n),
                                  context={}, max_attempts=2)
        payload = outcome.as_dict()
        self.assertIn("attempts", payload)
        self.assertTrue(all(entry["root_cause"] for entry in payload["attempts"]))
        self.assertTrue(all(entry["defect"] for entry in payload["attempts"]))


class RealStrategyTests(unittest.TestCase):
    def test_renormalize_strategy_fixes_a_clipped_master(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mixed = root / "mix.wav"
            master = root / "master.wav"
            write_clipped_wav(mixed)
            config = V2Config.from_env({})
            from src.production_v2.audio import analyze_wav
            before = analyze_wav(mixed)
            self.assertEqual(before["status"], "FAIL")
            self.assertTrue(any("clip" in issue.lower() or "full scale" in issue.lower()
                                for issue in before["issues"]))
            parts = all_parts()
            parts["audio"] = failing("audio may be clipped", "audio")
            context = {"config": config, "mixed": mixed, "master": master,
                       "segments": [], "srt_path": root / "subs.srt"}
            revalidate = make_revalidator(video=root / "v.mp4", config=config,
                                          content_type="physics_short",
                                          expected_duration=1.0,
                                          subtitles=root / "subs.srt",
                                          master=master, segments=[],
                                          srt_path=root / "subs.srt")
            outcome = run_repair_loop(parts, revalidate=revalidate,
                                      context=context, max_attempts=2)
            self.assertTrue(outcome.attempted)
            self.assertIn("audio", outcome.repaired_parts)
            self.assertTrue(master.is_file())
            after = analyze_wav(master)
            self.assertEqual(after["status"], "PASS",
                             f"renormalized master still fails: {after}")
            self.assertFalse(outcome.escalated)

    def test_subtitle_strategy_regenerates_a_corrupt_file(self):
        from src.production_v2.subtitles import build_subtitles, validate_subtitles
        segments = [NarrationSegment("s1", "Hello world this is narration", 0, 2.0,
                                     "a.wav", "mock")]
        config = V2Config.from_env({})
        with tempfile.TemporaryDirectory() as tmp:
            srt_path = Path(tmp) / "subs.srt"
            srt_path.write_text("NOT AN SRT AT ALL", encoding="utf-8")
            parts = all_parts()
            parts["subtitles"] = failing("Malformed or missing SRT cues", "subtitles")
            context = {"config": config, "mixed": Path(tmp) / "m.wav",
                       "master": Path(tmp) / "M.wav", "segments": segments,
                       "srt_path": srt_path}
            revalidate = make_revalidator(video=Path(tmp) / "v.mp4", config=config,
                                          content_type="physics_short",
                                          expected_duration=2.0,
                                          subtitles=srt_path,
                                          master=Path(tmp) / "M.wav",
                                          segments=segments, srt_path=srt_path)
            outcome = run_repair_loop(parts, revalidate=revalidate,
                                      context=context, max_attempts=2)
            self.assertIn("subtitles", outcome.repaired_parts)
            self.assertFalse(outcome.escalated)
            regenerated = srt_path.read_text(encoding="utf-8")
            self.assertNotEqual(regenerated, "NOT AN SRT AT ALL")
            assessment = validate_subtitles(regenerated, segments, config, 2.0)
            self.assertTrue(assessment.accepted)
            self.assertEqual(parts["subtitles"]["status"], "PASS")

    def test_strategy_that_still_fails_revalidation_is_not_marked_repaired(self):
        segments = [NarrationSegment("s1", "Short line", 0, 8.0, "a.wav", "mock")]
        config = V2Config.from_env({})
        with tempfile.TemporaryDirectory() as tmp:
            srt_path = Path(tmp) / "subs.srt"
            srt_path.write_text("garbage", encoding="utf-8")
            parts = all_parts()
            parts["subtitles"] = failing("Malformed cues", "subtitles")
            context = {"config": config, "segments": segments, "srt_path": srt_path,
                       "mixed": Path(tmp) / "m.wav", "master": Path(tmp) / "M.wav"}
            # video_duration=0.5 makes every cue run past the end of the video,
            # so regeneration cannot pass validation → failed attempt + escalate.
            from src.production_v2.qa import subtitles as qa_subtitles

            def revalidate(name):
                return qa_subtitles(srt_path.read_text(encoding="utf-8"),
                                    segments, config, 0.5)
            outcome = run_repair_loop(parts, revalidate=revalidate,
                                      context=context, max_attempts=2)
            self.assertTrue(outcome.attempted)
            self.assertNotIn("subtitles", outcome.repaired_parts)
            self.assertTrue(outcome.escalated)
            self.assertTrue(any(a.outcome == "failed" for a in outcome.attempts))


class ConfigBoundsTests(unittest.TestCase):
    def test_repair_attempts_env_is_clamped(self):
        self.assertEqual(V2Config.from_env({}).repair_attempts, 2)
        self.assertEqual(V2Config.from_env({"PV2_REPAIR_ATTEMPTS": "99"}).repair_attempts, 5)
        self.assertEqual(V2Config.from_env({"PV2_REPAIR_ATTEMPTS": "-3"}).repair_attempts, 0)

    def test_assert_safe_rejects_unbounded_attempts(self):
        config = V2Config.from_env({})
        config.repair_attempts = 6
        with self.assertRaisesRegex(ValueError, "repair_attempts"):
            config.assert_safe()


if __name__ == "__main__":
    unittest.main()
