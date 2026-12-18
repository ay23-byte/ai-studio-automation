"""Regression coverage for externally aligned motion scenes."""
import unittest
from unittest.mock import patch, Mock

from src.code_video_runner import build


def timed():
    return {"scenes": [
        dict(kind="text", title="Introduction", labels=["Physics"], values=[1], seconds=2),
        dict(kind="text", title="Conclusion", labels=["Energy"], values=[1], seconds=2),
    ], "cues": [{"start": 0, "end": 1.5}, {"start": 1.5, "end": 4}]}


class TimedRunnerTests(unittest.TestCase):
    @patch("src.code_video_runner.assemble")
    @patch("src.code_video_runner.probe_streams", return_value={"has_audio": True, "duration_seconds": 4})
    def test_trusted_cues_bypass_planner(self, probe, assemble):
        complete = Mock(side_effect=AssertionError("No model call expected"))
        data = timed()
        build("Physics", "audio.wav", "output.mp4", "cache", complete=complete,
              routed=True, timed_scenes=data)
        complete.assert_not_called()
        assemble.assert_called_once_with(data["scenes"], "audio.wav", "output.mp4",
                                         "cache", vertical=False, routed=True, cues=data["cues"])

    @patch("src.code_video_runner.assemble")
    @patch("src.code_video_runner.probe_streams", return_value={"has_audio": True, "duration_seconds": 4})
    def test_bad_cues_fail_before_render(self, probe, assemble):
        data = timed()
        data["cues"][1]["start"] = 2
        with self.assertRaises(ValueError):
            build("Physics", "audio.wav", "output.mp4", "cache", timed_scenes=data)
        assemble.assert_not_called()
