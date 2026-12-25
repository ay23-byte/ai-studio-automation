import tempfile
import unittest
from pathlib import Path

from src.code_video_sync_repair import run


class SyncRepairTests(unittest.TestCase):
    def exercise(self, reports):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "result.mp4"
            specs = []
            def render(script, audio, candidate, cache, **kwargs):
                specs.append(kwargs["timed_scenes"])
                candidate.write_bytes(("candidate-" + str(len(specs))).encode())
            def inspect(*args):
                return next(reports)
            result = run("Energy", root / "audio.mp3",
                         {"scenes":[{"kind":"diagram"}], "timing_bundle":str(root),
                          "scene_word_counts":[1]}, output, root / "cache",
                         root / "model", "english", render=render, inspect_video=inspect)
            self.assertTrue(output.with_suffix(".sync-qa.json").is_file())
            return result, specs, output.read_bytes() if output.exists() else None

    def report(self, status="PASS", coverage=1, wer=0):
        return {"status":status,"word_error_rate":wer,"matched_word_fraction":1,
                "max_word_boundary_error_seconds":.1,
                "p95_word_boundary_error_seconds":.08,
                "initial_alignment_error_seconds":.02,
                "visual_word_presence_fraction":coverage}

    def test_visual_repair_requires_fresh_inspection(self):
        result, specs, output = self.exercise(iter([self.report("REVIEW",.5), self.report()]))
        self.assertEqual(result["status"],"PASS")
        self.assertEqual(len(specs),2)
        self.assertEqual(specs[0]["scenes"][0]["kind"],"diagram")
        self.assertEqual(specs[1]["scenes"][0]["kind"],"text")
        self.assertEqual(output,b"candidate-2")
        self.assertFalse(result["production_certified"])

    def test_speech_failure_never_rewrites_reference(self):
        result, specs, output = self.exercise(iter([self.report("REVIEW",.5,.4)]))
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(len(specs),1)
        self.assertIsNone(output)

    def test_retry_is_bounded(self):
        result, specs, output = self.exercise(iter([self.report("REVIEW",.5)]*2))
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(len(specs),2)
        self.assertIsNone(output)

    def test_incomplete_report_cannot_pass(self):
        result, specs, output = self.exercise(iter([{"status":"PASS"}]))
        self.assertEqual(result["status"],"REVIEW")
        self.assertIsNone(output)
