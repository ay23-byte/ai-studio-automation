import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core import visual_consistency as visual
from core.ffmpeg_utils import ffmpeg_bin
from core.footage_validation import inspect_visual_exposure
from tests.footage_fixture import make_clip


class BatchSampling(TestCase):
    def test_all_six_sample_positions_in_two_decoder_invocations(self):
        with TemporaryDirectory() as folder:
            path = make_clip(Path(folder) / "test clip.mp4", seconds=4)
            with patch.object(subprocess, "run", wraps=subprocess.run) as run, \
                 patch.object(visual, "_frame_metrics", wraps=visual._frame_metrics) as metric:
                exposure = inspect_visual_exposure(path, 4)
                self.assertIsNone(visual.media_picture_problem(path))
            self.assertEqual(len(exposure["sample_brightness"]), 3)
            self.assertEqual(metric.call_count, 3)
            commands = [c.args[0] for c in run.call_args_list if c.args[0][0] == ffmpeg_bin()]
            self.assertEqual(len(commands), 2)
            for command, times in zip(commands, [[1, 2, 3], visual.sample_times(4)]):
                seeks = [float(command[i+1]) for i, flag in enumerate(command) if flag == "-ss"]
                self.assertEqual(seeks, times)
