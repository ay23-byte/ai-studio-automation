"""Visual screening must look at the clip, not at its first frame.

Documentary run 47511275321 recorded repeated "candidate vision mismatch (0.00)" for clips
whose own catalogue records named the right subject. Screening was handed a single frame
taken at offset zero, where stock and archival material commonly shows a fade, a slate or a
title card, so the model was judging a black rectangle against a shot brief.

These tests pin the sampling: three frames spread through the clip, all of them handed to
the model, and a clear answer when no frame can be read at all.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import footage_engine


def _fake_ffmpeg(record):
    """Stand in for FFmpeg: record the command and write the requested JPEG."""
    def run(command, **_kwargs):
        record.append(command)
        target = Path(command[-1])
        target.write_bytes(b"\xff\xd8" + b"0" * 2000)
        return None
    return run


class CandidateFrameTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_three_frames_are_taken_across_the_clip_not_from_its_first_instant(self):
        commands = []
        with (patch("subprocess.check_output", return_value="20.0"),
              patch("subprocess.run", side_effect=_fake_ffmpeg(commands))):
            frames = footage_engine._candidate_frames(self.root / "clip.mp4", self.root)

        self.assertEqual(len(frames), 3)
        offsets = [float(cmd[cmd.index("-ss") + 1]) for cmd in commands]
        self.assertEqual(offsets, [3.0, 10.0, 17.0])
        self.assertNotIn(0.0, offsets)

    def test_an_unreadable_duration_still_yields_one_frame(self):
        commands = []
        with (patch("subprocess.check_output", side_effect=OSError("no ffprobe")),
              patch("subprocess.run", side_effect=_fake_ffmpeg(commands))):
            frames = footage_engine._candidate_frames(self.root / "clip.mp4", self.root)
        self.assertEqual(len(frames), 1)

    def test_every_sampled_frame_is_handed_to_the_visual_model(self):
        commands = []
        seen = {}

        def verify(shot, **_kwargs):
            seen["frames"] = list(shot["sample_frames"])
            return {"status": "match", "match_score": 0.9}

        with (patch("subprocess.check_output", return_value="12.0"),
              patch("subprocess.run", side_effect=_fake_ffmpeg(commands)),
              patch("core.config.GEMINI_API_KEY", "test-key"),
              patch("core.visual_semantics.verify_shot_semantics", side_effect=verify)):
            problem = footage_engine._vision_candidate_problem(self.root / "clip.mp4", "Pacific blockade 1944")

        self.assertIsNone(problem)
        self.assertEqual(len(seen["frames"]), 3)
        self.assertEqual(len(set(seen["frames"])), 3)

    def test_a_clip_with_no_readable_frame_is_reported_not_screened(self):
        with (patch("subprocess.check_output", return_value="12.0"),
              patch("subprocess.run", side_effect=OSError("ffmpeg missing")),
              patch("core.config.GEMINI_API_KEY", "test-key"),
              patch("core.visual_semantics.verify_shot_semantics") as verify):
            problem = footage_engine._vision_candidate_problem(self.root / "clip.mp4", "brief")

        self.assertIn("could not extract a representative frame", problem)
        verify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
