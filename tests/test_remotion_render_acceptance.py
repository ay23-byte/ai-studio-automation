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
        # Keep the existing two-case top-level report contract; each case now
        # renders the original template and one additional cinematic template.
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
                extra_kind = "timeline" if kind == "text" else "diagram"
                extra_output = root / (extra_kind + ".mp4")
                render_remotion(dict(scene, kind=extra_kind), extra_output, vertical=vertical,
                                words=[{"start": .25, "end": .75, "text": "Energy"},
                                       {"start": 1.0, "end": 1.75, "text": "तरंग"}])
                extra = probe_streams(extra_output)
                self.assertTrue(extra["has_video"])
                self.assertFalse(extra["has_audio"])
                self.assertEqual(extra["video_codec"], "h264")
                self.assertEqual((extra["width"], extra["height"]),
                                 (1080, 1920) if vertical else (1920, 1080))
                self.assertAlmostEqual(extra["duration_seconds"], 2, delta=.12)
                subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                                "-i", str(extra_output), "-f", "null", "-"],
                               check=True, timeout=120)
                extra_frames = []
                for index, timestamp in enumerate((0.25, 1.75)):
                    frame = root / f"{extra_kind}-{index}.png"
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss",
                                    str(timestamp), "-i", str(extra_output),
                                    "-frames:v", "1", str(frame)], check=True, timeout=60)
                    extra_frames.append(frame.read_bytes())
                self.assertNotEqual(*extra_frames)
                report.append({"kind": kind, "vertical": vertical, "media": info,
                               "decoded": True, "frames_differ": True,
                               "additional_template": {"kind": extra_kind, "media": extra,
                                                       "decoded": True, "frames_differ": True}})
        (root / "acceptance.json").write_text(
            json.dumps({"status": "PASS", "cases": report}, indent=2), encoding="utf-8")
