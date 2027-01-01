"""A planned cut cannot excuse a white frame inserted across different scenes."""
import json
import tempfile
import unittest
from pathlib import Path

from core.editing_defect_qa import EditingDefectQAError, flash_events
from core.ffmpeg_utils import tools_available
from tests.test_editing_defect_qa import _ffmpeg


@unittest.skipUnless(all(tools_available().values()), "FFmpeg required")
class TimedEditTests(unittest.TestCase):
    def test_cut_and_cut_with_white_frame(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            timing = Path(directory) / "scene_timing.json"
            timing.write_text(json.dumps([{"scene": 1, "start": 0, "duration": 1},
                                          {"scene": 2, "start": 1, "duration": 1}]))
            for flash in (False, True):
                video = Path(directory) / f"{flash}.mp4"
                edit = "drawbox=color=gray:t=fill:enable='gte(n,24)'"
                if flash:
                    edit += ",drawbox=color=white:t=fill:enable='eq(n,24)'"
                _ffmpeg(["-f", "lavfi", "-i", "color=black:s=160x90:d=2:r=24",
                         "-vf", edit, "-c:v", "libx264", "-preset", "ultrafast", str(video)])
                events, proof = flash_events(video, scene_timing=timing)
                self.assertEqual(proof["planned_cuts"], 1)
                self.assertEqual(len(events), int(flash))
                if flash:
                    self.assertEqual(events[0]["cut_seconds"], 1)
                    self.assertEqual(events[0]["timestamp"], 1)
            timing.write_text('[{"scene": 1, "start": 0, "duration": -1}]')
            with self.assertRaises(EditingDefectQAError):
                flash_events(video, scene_timing=timing)
