import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import browser_motion as motion
from core.graphic_scenes import render_graphic_scene


class MotionContracts(unittest.TestCase):
    def setUp(self):
        self.comparison = {
            "visual_type": "comparison",
            "comparison_spec": {
                "title": "Distance",
                "left": {"label": "Out", "value": 170, "suffix": " m"},
                "right": {"label": "Return", "value": 340, "suffix": " m"},
            },
        }
        self.timeline = {"visual_type": "timeline", "title": "Trip",
                         "timeline_events": [{"date": "0 s", "label": "Start"},
                                             {"date": "1 s", "event": "End"}]}

    def test_only_sourced_values_are_displayed(self):
        plan = motion.plan(self.comparison)
        self.assertEqual([row["width"] for row in plan["rows"]], [50, 100])
        self.assertEqual(plan["rows"][0]["text"], "170 m")
        for invalid in (float("inf"), float("nan"), -5, True, "missing"):
            self.comparison["comparison_spec"]["left"]["value"] = invalid
            self.assertIsNone(motion.plan(self.comparison))

    def test_never_infer_science_from_unstructured_text(self):
        shot = {"visual_type": "diagram", "title": "An echo"}
        self.assertIsNone(motion.plan(shot))
        shot["diagram_type"] = "acoustic_echo"
        self.assertEqual(motion.plan(shot)["kind"], "echo")
        self.assertIsNone(motion.plan({"visual_type": "map", "title": "Map"}))

    def test_default_uses_no_browser(self):
        with patch.dict(os.environ, {"STUDIO_MOTION_ENGINE": "native"}), patch.object(
                motion.subprocess, "run") as run:
            self.assertIsNone(motion.render(self.timeline, 3, ".", "scene", False))
            run.assert_not_called()

    def test_timing_driver_and_provenance(self):
        def render(args, **kwargs):
            self.assertEqual(args[3], "hyperframes")
            spec = json.loads((Path(args[2]) / "scene.json").read_text())
            self.assertEqual(spec["frames"], 91)
            self.assertEqual(spec["rows"][1]["text"], "End")
            Path(args[4]).write_bytes(b"fixture")

        probe = {"streams": [{"width": 1920, "height": 1080, "codec_name": "h264",
                              "avg_frame_rate": "30/1", "nb_frames": "91"}]}
        with tempfile.TemporaryDirectory() as work, patch.dict(
                os.environ, {"STUDIO_MOTION_ENGINE": "auto"}), patch.object(
                motion.subprocess, "run", side_effect=render), patch.object(
                motion.subprocess, "check_output", return_value=json.dumps(probe)):
            path = render_graphic_scene(self.timeline, 3.033, work, "demo")
            meta = json.loads(path.with_suffix(".mp4.source.json").read_text())
            self.assertEqual(meta["motion_engine"], "hyperframes")
            self.assertEqual(meta["title"], "Trip")
            probe["streams"][0]["nb_frames"] = "90"
            with patch.object(motion.subprocess, "check_output", return_value=json.dumps(probe)):
                with self.assertRaises(ValueError):
                    motion.render(self.timeline, 3.033, work, "stale", False)
                self.assertFalse((Path(work) / "stale.mp4").exists())
