"""Opt-in real Remotion rendering acceptance, no provider calls or publishing."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from src.code_video_remotion import render_remotion
from core.ffmpeg_utils import probe_streams


@unittest.skipUnless(os.environ.get("STUDIO_REMOTION_ACCEPTANCE") == "1",
                     "Requires installed Remotion and browser dependencies")
class RemotionAcceptance(unittest.TestCase):
    def test_real_render_matrix(self):
        root = Path(os.environ["STUDIO_REMOTION_ARTIFACT_DIR"]).resolve()
        root.mkdir(parents=True, exist_ok=True)
        report = []
        for kind, vertical in (("text", False), ("bars", True)):
            with self.subTest(kind=kind, vertical=vertical):
                scene = dict(kind=kind, title="विज्ञान | Physics",
                             labels=["Energy", "तरंग"], values=[2, 4], seconds=2)
                output = root / (kind + ".mp4")
                render_remotion(scene, output, vertical=vertical)
                info = probe_streams(output)
                self.assertTrue(info["has_video"])
                self.assertFalse(info["has_audio"])
                self.assertEqual(info["video_codec"], "h264")
                self.assertEqual((info["width"], info["height"]),
                                 (1080, 1920) if vertical else (1920, 1080))
                self.assertAlmostEqual(info["duration_seconds"], 2, delta=.12)
                subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                                "-i", str(output), "-f", "null", "-"],
                               check=True, timeout=120)
                frames = []
                for index, timestamp in enumerate((0.25, 1.75)):
                    frame = root / f"{kind}-{index}.png"
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss",
                                    str(timestamp), "-i", str(output),
                                    "-frames:v", "1", str(frame)], check=True, timeout=60)
                    frames.append(frame.read_bytes())
                self.assertNotEqual(*frames, "Animation must change visible frames")
                report.append({"kind": kind, "vertical": vertical, "media": info,
                               "decoded": True, "frames_differ": True})
        (root / "acceptance.json").write_text(
            json.dumps({"status": "PASS", "cases": report}, indent=2), encoding="utf-8")
