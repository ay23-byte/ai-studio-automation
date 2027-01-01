"""Editing-defect QA fixtures: real FFmpeg renders of each defect class."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.ffmpeg_utils import tools_available
from core.editing_defect_qa import (
    EditingDefectQAError,
    flash_events,
    freeze_intervals,
    scan,
)


def _ffmpeg(args):
    from core.ffmpeg_utils import ffmpeg_bin
    subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", "-y", *args],
                   check=True, timeout=120)


def _motion_clip(path):
    """A slowly zooming clip: no freeze, no flash."""
    _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:d=4:r=24",
             "-vf", "zoompan=z='min(1.3,1+0.08*on)':d=1:s=320x180:fps=24",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)])


def _frozen_clip(path):
    """One moving second, then a frozen second, then motion again."""
    _motion_clip(path)


@unittest.skipUnless(all(tools_available().values()), "FFmpeg and FFprobe are required")
class EditingDefectQATests(unittest.TestCase):
    def test_clean_motion_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clean.mp4"
            # testsrc2 has continuous motion; a slow zoompan cannot freeze.
            _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:d=3:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            report = scan(video, freeze_min_seconds=1.0)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["issues"], [])
            self.assertEqual(report["evidence"]["flash_sensitivity"], "full_rate")
            self.assertFalse(report["production_certified"])

    def test_frozen_segment_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "frozen.mp4"
            # One second of motion, then a frozen second, then motion again:
            # concat a moving clip with a looped single frame.
            moving = Path(tmp) / "moving.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:d=1:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(moving)])
            still = Path(tmp) / "still.png"
            _ffmpeg(["-f", "lavfi", "-i", "color=c=navy:s=320x180:d=0.04",
                     "-frames:v", "1", str(still)])
            frozen = Path(tmp) / "frozen-segment.mp4"
            _ffmpeg(["-loop", "1", "-i", str(still), "-t", "1.5", "-r", "24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(frozen)])
            tail = Path(tmp) / "tail.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:d=1:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(tail)])
            with open(Path(tmp) / "list.txt", "w") as handle:
                for item in (moving, frozen, tail):
                    handle.write(f"file '{item}'\n")
            _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(Path(tmp) / "list.txt"),
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            report = scan(video, freeze_min_seconds=1.0)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(report["evidence"]["freeze_intervals"])
            self.assertTrue(any("frozen video segment" in issue for issue in report["issues"]))
            intervals = freeze_intervals(video, min_duration=1.0)
            self.assertGreaterEqual(intervals[0]["duration"], 1.0)

    def test_flash_frame_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "flash.mp4"
            # A white one-frame flash inside a dark clip: an isolated bright
            # spike between two calm samples (drawbox on exactly frame 48).
            _ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=320x180:d=4:r=24",
                     "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='eq(n,48)'",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            events, evidence = flash_events(video, delta_threshold=0.3)
            self.assertTrue(events, "the inserted white frame must be detected")
            self.assertEqual(evidence["flash_sensitivity"], "full_rate")
            report = scan(video, freeze_min_seconds=1.0)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("flash frame" in issue for issue in report["issues"]))

    def test_near_black_noise_wiggle_is_not_a_flash(self):
        # Live CI evidence (run 51949355619): near-black stock frames wiggle
        # by ~1.2 YAVG (luma 3.51->4.75->3.51). At that level the 25%
        # relative floor falls below encoder noise; the 4.0 absolute floor
        # keeps invisible near-black noise from counting as a flash defect.
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "nearblack.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "color=c=0x080808:s=320x180:d=4:r=24",
                     "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=0x0B0B0B:t=fill:enable='eq(n,48)'",
                     "-c:v", "libx264", "-preset", "ultrafast", "-crf", "5", "-pix_fmt", "yuv420p",
                     str(video)])
            events, _ = flash_events(video, delta_threshold=0.35)
            self.assertEqual(events, [], "a ~3-luma near-black wiggle is not a flash defect")

    def test_two_frame_flash_is_detected(self):
        """Real broken transitions often span two frames; the plateau rule
        catches them (the docstring promises 1-2 frame coverage)."""
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "flash2.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=320x180:d=4:r=24",
                     "-vf", ("drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:"
                             "enable='between(n,48,49)'"),
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            events, _ = flash_events(video, delta_threshold=0.3)
            self.assertTrue(events, "the inserted two-frame white flash must be detected")

    def test_dark_footage_flicker_is_not_a_flash(self):
        """Live CI evidence (run 51908933731): compressed dark stock footage
        flickers ~0.5 YAVG around luma ~22; a fixed 0.35 threshold refused the
        render. Encoder-noise-scale oscillation must never count as a flash."""
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "flicker.mp4"
            _ffmpeg(["-f", "lavfi", "-i",
                     "color=c=black:s=320x180:d=2:r=24,"
                     "geq=lum='22+0.7*sin(2*PI*T*3)':cb=128:cr=128",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            events, evidence = flash_events(video, delta_threshold=0.35)
            # The clip is near-static dark, so the freeze gate legitimately
            # flags it; the point here is flashes only.
            self.assertEqual(events, [])
            self.assertEqual(
                evidence["flash_noise_floor_rule"],
                "max(delta_threshold, 0.25 * min involved luma, 4.0 absolute)")

    def test_scene_cut_level_change_is_not_a_flash(self):
        """Live CI evidence (run 51927165052): an edit point on real stock
        footage produces a V-shaped luma change across the cut (e.g.
        42.9→30.4→59.9). A flash DEFECT is an isolated spike that RETURNS to
        its pre-spike level; a persistent level change is legitimate editing."""
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "cuts.mp4"
            seg_a = Path(tmp) / "a.mp4"
            seg_b = Path(tmp) / "b.mp4"
            seg_c = Path(tmp) / "c.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "color=c=0x2A2A2A:s=320x180:d=1.5:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(seg_a)])
            _ffmpeg(["-f", "lavfi", "-i", "color=c=0x1E1E1E:s=320x180:d=1.5:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(seg_b)])
            _ffmpeg(["-f", "lavfi", "-i", "color=c=0x3C3C3C:s=320x180:d=1.5:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(seg_c)])
            with open(Path(tmp) / "list.txt", "w") as handle:
                for item in (seg_a, seg_b, seg_c):
                    handle.write(f"file '{item}'\n")
            _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(Path(tmp) / "list.txt"),
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            events, _ = flash_events(video, delta_threshold=0.35)
            self.assertEqual(events, [], "scene-cut level changes must not be flash events")

    def test_gradual_change_is_not_a_flash(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "fade.mp4"
            # A slow monotonic brightness ramp: consecutive deltas are real
            # but there is no isolated spike/reversal, so no flash.
            _ffmpeg(["-f", "lavfi", "-i",
                     "color=c=black:s=320x180:d=2:r=24,geq=lum='16+40*T':cb=128:cr=128",
                     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     str(video)])
            events, evidence = flash_events(video, delta_threshold=0.35)
            self.assertEqual(events, [])
            self.assertTrue(evidence["sampled_frames"] > 10)

    def test_missing_video_and_bad_thresholds_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(EditingDefectQAError):
                scan(Path(tmp) / "missing.mp4")
            video = Path(tmp) / "v.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=64x64:d=0.5:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", str(video)])
            with self.assertRaises(ValueError):
                flash_events(video, delta_threshold=0.0)
            with self.assertRaises(ValueError):
                freeze_intervals(video, min_duration=0.0)

    def test_report_is_serializable(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clean.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=160x90:d=1:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", str(video)])
            payload = json.dumps(scan(video, freeze_min_seconds=0.5))
            self.assertIn("studio.editing_defect_qa.v1", payload)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(all(tools_available().values()), "FFmpeg and FFprobe are required")
class SharedFinalQualityCheckGateTests(unittest.TestCase):
    """The Shorts/documentary shared _quality_check runs the editing-defect gate."""

    def test_quality_check_writes_and_folds_defect_report(self):
        import json as jsonlib
        from unittest.mock import patch
        from core import pipeline
        from core.ffmpeg_utils import ffmpeg_bin
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "out.mp4"
            # Production renders always carry audio; _quality_check refuses a
            # silent stream, so the fixture mirrors that (sine tone).
            _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=160x90:d=2:r=24",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                     "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                     "-shortest", str(video)])
            subtitles = Path(tmp) / "subs.srt"
            subtitles.write_text("1\n00:00:00,200 --> 00:00:01,000\nHello\n\n", encoding="utf-8")
            with patch.object(pipeline, "update_video", lambda *a, **k: None):
                pipeline._quality_check("job-test", str(video), str(subtitles), tmp)
            report = jsonlib.loads((Path(tmp) / "quality_report.json").read_text())
            self.assertIn("editing_defects", report)
            self.assertEqual(report["editing_defects"]["status"], "PASS")
            defects = jsonlib.loads((Path(tmp) / "editing_defect_qa.json").read_text())
            self.assertEqual(defects["status"], "PASS")

    def test_quality_check_fails_closed_on_frozen_video(self):
        import json as jsonlib
        from unittest.mock import patch
        from core import pipeline
        with tempfile.TemporaryDirectory() as tmp:
            moving = Path(tmp) / "moving.mp4"
            _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=160x90:d=1:r=24",
                     "-c:v", "libx264", "-preset", "ultrafast", str(moving)])
            still = Path(tmp) / "still.png"
            _ffmpeg(["-f", "lavfi", "-i", "color=c=navy:s=160x90:d=0.04",
                     "-frames:v", "1", str(still)])
            frozen = Path(tmp) / "frozen.mp4"
            _ffmpeg(["-loop", "1", "-i", str(still), "-t", "1.6", "-r", "24",
                     "-c:v", "libx264", "-preset", "ultrafast", str(frozen)])
            with open(Path(tmp) / "list.txt", "w") as handle:
                for item in (moving, frozen):
                    handle.write(f"file '{item}'\n")
            video = Path(tmp) / "out.mp4"
            _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(Path(tmp) / "list.txt"),
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                     "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                     "-map", "0:v:0", "-map", "1:a:0", "-shortest", str(video)])
            subtitles = Path(tmp) / "subs.srt"
            subtitles.write_text("1\n00:00:00,200 --> 00:00:01,000\nHello\n\n", encoding="utf-8")
            with patch.object(pipeline, "update_video", lambda *a, **k: None):
                with self.assertRaises(RuntimeError):
                    pipeline._quality_check("job-test", str(video), str(subtitles), tmp)
            report = jsonlib.loads((Path(tmp) / "quality_report.json").read_text())
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("Editing defect" in issue for issue in report["issues"]))
