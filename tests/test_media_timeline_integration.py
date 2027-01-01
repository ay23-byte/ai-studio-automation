import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.news_short_production import _render_media_timeline


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class MediaTimelineIntegrationTests(unittest.TestCase):
    def test_still_visual_covers_its_narration_and_final_tail(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.jpg"
            Image.new("RGB", (160, 90), (80, 140, 200)).save(source)
            source.with_suffix(".jpg.source.json").write_text('{"provider":"local fixture"}')
            work = root / "work"
            work.mkdir()
            report = _render_media_timeline(
                [{"asset_path": str(source), "asset_type": "image"}], [0.2], root / "visuals.mp4", work)
            self.assertEqual(report["segments"][0]["frame_count"], 24)
            self.assertEqual(report["total_frames"], 24)

    def test_downloaded_video_asset_is_used_as_ffmpeg_timeline_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.mp4"
            output = root / "rendered_visuals.mp4"
            work = root / "work"
            work.mkdir()
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                "-t", "1.5", "-pix_fmt", "yuv420p", str(source)
            ], check=True)
            source.with_suffix(".mp4.source.json").write_text('{"provider":"local fixture"}')
            report = _render_media_timeline(
                [{"asset_path": str(source), "asset_type": "video"}],
                [1.5], output, work
            )
            self.assertTrue(output.is_file())
            self.assertEqual(report["renderer"], "ffmpeg_media_asset_timeline")
            self.assertEqual(report["actual_assets_rendered"], 1)
            segment = report["segments"][0]
            self.assertEqual(segment["asset_path"], str(source.resolve()))
            self.assertTrue(segment["source_sha256"])
            self.assertTrue(segment["sidecar_sha256"])
            probe = subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries",
                "stream=codec_type,width,height:format=duration", "-of", "json", str(output)
            ], text=True)
            info = json.loads(probe)
            video = next(s for s in info["streams"] if s["codec_type"] == "video")
            self.assertEqual((video["width"], video["height"]), (1080, 1920))
            self.assertGreater(float(info["format"]["duration"]), 1.0)

    def test_frozen_stock_leader_is_removed_using_the_production_gate(self):
        from core.editing_defect_qa import freeze_intervals
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "held_leader.mp4"
            output = root / "rendered.mp4"
            work = root / "work"
            work.mkdir()
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                "-i", "testsrc2=size=360x640:rate=30",
                "-vf", "tpad=start_mode=clone:start_duration=1.5",
                "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
            ], check=True, timeout=120)
            sidecar = source.with_suffix(".mp4.source.json")
            sidecar.write_text('{"provider":"local fixture"}')
            original = source.read_bytes()
            self.assertTrue(freeze_intervals(source))
            report = _render_media_timeline(
                [{"asset_path": str(source), "asset_type": "video"}],
                [3.0], output, work)
            self.assertEqual(freeze_intervals(output), [])
            self.assertEqual(report["total_frames"], 108)
            segment = report["segments"][0]
            self.assertEqual(segment["asset_path"], str(source.resolve()))
            self.assertGreaterEqual(segment["motion_repair"]["start_seconds"], 1.5)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(sidecar.read_text(), '{"provider":"local fixture"}')

    def test_entirely_frozen_video_requires_reviewed_replacement(self):
        from core.editing_defect_qa import freeze_intervals
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "frozen.mp4"
            work = root / "work"
            work.mkdir()
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                "-i", "color=c=blue:size=360x640:rate=30",
                "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
            ], check=True, timeout=120)
            source.with_suffix(".mp4.source.json").write_text('{"provider":"local fixture"}')
            self.assertTrue(freeze_intervals(source))
            output = root / "rendered.mp4"
            with self.assertRaisesRegex(RuntimeError, "no usable moving window"):
                _render_media_timeline(
                    [{"asset_path": str(source), "asset_type": "video"}],
                    [3.0], output, work)
            self.assertFalse(output.exists())

    def test_short_static_video_cannot_evade_freeze_gate_by_looping(self):
        from core.editing_defect_qa import freeze_intervals
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "short_static.mp4"
            work = root / "work"
            work.mkdir()
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                "-i", "color=c=yellow:size=180x320:rate=30:duration=0.8",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
            ], check=True, timeout=120)
            source.with_suffix(".mp4.source.json").write_text('{"provider":"local fixture"}')
            # The source itself is shorter than the gate's 1.2 s threshold.
            self.assertEqual(freeze_intervals(source), [])
            output = root / "rendered.mp4"
            with self.assertRaisesRegex(RuntimeError, "portrait render still contains a frozen interval"):
                _render_media_timeline(
                    [{"asset_path": str(source), "asset_type": "video"}],
                    [1.6], output, work)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
