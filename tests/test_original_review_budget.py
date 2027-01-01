"""End-to-end time allocation for the isolated, review-only Shorts child."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.studio_original_shorts import build_review


class ReviewBudgetTests(unittest.TestCase):
    def budget(self, count: int, override: str = "") -> float:
        with tempfile.TemporaryDirectory() as work, patch.dict(
            os.environ, {"ISOLATED_RENDERER_TIMEOUT_SECONDS": override}
        ), patch("src.code_video_isolation.run_bounded_command",
                 side_effect=RuntimeError("child stopped")) as child:
            script = Path(work) / "input.json"
            scene = {"say": " ".join(["word"] * 15)}
            script.write_text(json.dumps({"scenes": [{"say": scene["say"] + " one"}] + [scene] * (count - 1)}), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "child stopped"):
                build_review(script, work, content_type="general_short",
                             language="english", voice_gender="male")
            return child.call_args.kwargs["timeout"]

    def test_three_scenes_allow_search_and_one_transfer_before_render(self) -> None:
        # 60s provider search + 45s grace + one 20s connect / 120s read.
        self.assertGreaterEqual(self.budget(3), 300 + 3 * (105 + 140 + 120) + 180)
        self.assertLessEqual(self.budget(1), 900)
        self.assertGreater(self.budget(4), self.budget(3))

    def test_explicit_limit_and_job_headroom(self) -> None:
        self.assertEqual(self.budget(3, "600"), 600)
        self.assertLessEqual(self.budget(40), 3000)
