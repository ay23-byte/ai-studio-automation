import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.code_video_crossfade import crossfade_clip, validate_frames
from src.code_video_sequence import assemble


class CrossfadeTests(unittest.TestCase):
    def test_bounds_and_word_panel_guard(self):
        for bad in (-1, 13, True, 1.5, "6"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_frames(bad)
        self.assertEqual(validate_frames(6), 6)
        with self.assertRaisesRegex(ValueError, "timed word panels"):
            assemble([], "missing.wav", Path(tempfile.gettempdir()) / "crossfade-reject.mp4",
                     Path(tempfile.gettempdir()) / "crossfade-reject-cache",
                     scene_words=[], crossfade_frames=6)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_blend_pixels_and_frame_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for color in ("red", "blue"):
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    f"color={color}:s=160x90:r=24:d=2", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(root / (color+".mp4"))],
                    check=True, timeout=60)
            output = root / "blend.mp4"
            crossfade_clip(root / "red.mp4", root / "blue.mp4", output, frames=6)
            info = json.loads(subprocess.check_output(["ffprobe", "-v", "error",
                "-show_streams", "-of", "json", str(output)], timeout=60))["streams"][0]
            self.assertEqual(int(info["nb_frames"]), 48)
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(output),
                "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], timeout=60)
            self.assertEqual(len(raw), 48*3)
            def pixel(n):
                return tuple(raw[n*3:n*3+3])
            r,g,b = pixel(0)
            self.assertGreater(r, b+100)
            r,g,b = pixel(3)
            self.assertGreater(r, 50)
            self.assertGreater(b, 50)
            r,g,b = pixel(12)
            self.assertGreater(b, r+100)
