"""§9.2/§9.7: black leaders/tails are trimmed before clips enter the timeline."""
from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin
from core.source_sanitizer import content_segments, content_window, sanitize_clip


def _render(path: Path, spec: str, seconds: float) -> Path:
    result = subprocess.run(
        [ffmpeg_bin(), "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", spec, "-t", str(seconds),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, text=True, timeout=120)
    if result.returncode != 0 or not path.is_file():
        unittest.SkipTest(f"could not render fixture: {result.stderr[-200:]}")
    return path


def _black_events(path: Path) -> list[tuple[float, float, float]]:
    result = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(path),
         "-vf", "blackdetect=d=0.5:pix_th=0.05", "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120)
    log = (result.stderr or "") + (result.stdout or "")
    return [(float(a), float(b), float(c))
            for a, b, c in re.findall(
                r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", log)]


def _duration(path: Path) -> float:
    out = subprocess.check_output(
        [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)], stderr=subprocess.DEVNULL,
        timeout=60).decode().strip()
    return float(out)


class ContentWindowTests(unittest.TestCase):
    def test_black_leader_and_tail_are_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "leader.mp4"
            # 2s black + 6s content, rendered as one file
            subprocess.run(
                [ffmpeg_bin(), "-y", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=black:duration=2:size=640x360:rate=30",
                 "-f", "lavfi", "-i", "testsrc=duration=6:size=640x360:rate=30",
                 "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                check=True, capture_output=True, timeout=120)
            window = content_window(clip)
            self.assertIsNotNone(window)
            start, end = window
            self.assertGreaterEqual(start, 1.9)
            self.assertLessEqual(start, 2.1)
            self.assertAlmostEqual(end, 8.0, delta=0.2)

    def test_clean_clip_window_covers_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = _render(Path(tmp) / "clean.mp4",
                           "testsrc=duration=4:size=640x360:rate=30", 4)
            window = content_window(clip)
            self.assertIsNotNone(window)
            self.assertLessEqual(window[0], 0.05)
            self.assertGreaterEqual(window[1], 3.9)

    def test_fully_black_clip_has_no_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = _render(Path(tmp) / "black.mp4",
                           "color=black:duration=3:size=640x360:rate=30", 3)
            self.assertIsNone(content_window(clip))


class SanitizeClipTests(unittest.TestCase):
    def test_clean_clip_is_returned_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = _render(root / "clean.mp4",
                           "testsrc=duration=3:size=640x360:rate=30", 3)
            result = sanitize_clip(clip, root / "work")
            self.assertEqual(result, clip)
            self.assertFalse((root / "work").exists())

    def test_leader_clip_is_trimmed_to_content_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "leader.mp4"
            subprocess.run(
                [ffmpeg_bin(), "-y", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=black:duration=2:size=640x360:rate=30",
                 "-f", "lavfi", "-i", "testsrc=duration=6:size=640x360:rate=30",
                 "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                check=True, capture_output=True, timeout=120)
            clean = sanitize_clip(clip, root / "work")
            self.assertNotEqual(clean, clip)
            self.assertTrue(clean.is_file())
            self.assertEqual(_black_events(clean), [],
                             "sanitized clip must contain no black run")
            self.assertAlmostEqual(_duration(clean), 6.0, delta=0.3)

    def test_fully_black_clip_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = _render(root / "black.mp4",
                           "color=black:duration=3:size=640x360:rate=30", 3)
            with self.assertRaisesRegex(RuntimeError, "black"):
                sanitize_clip(clip, root / "work")

    def test_shorts_segment_builder_uses_the_sanitizer(self):
        """The original production defect: a black leader must not reach a segment."""
        from core.editor_shorts import _clip_seg
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "leader.mp4"
            subprocess.run(
                [ffmpeg_bin(), "-y", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=black:duration=2:size=640x360:rate=30",
                 "-f", "lavfi", "-i", "testsrc=duration=6:size=640x360:rate=30",
                 "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                check=True, capture_output=True, timeout=120)
            segment = _clip_seg(clip, 1, 6.0, root, settings=None)
            events = _black_events(segment)
            self.assertEqual(events, [],
                             f"segment still contains black frames: {events}")

    def test_middle_black_section_is_removed_from_the_loop(self):
        """The production defect: a dead section inside a clip must not reach
        the timeline even though the leader and tail are clean."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "middle.mp4"
            subprocess.run(
                [ffmpeg_bin(), "-y", "-loglevel", "error",
                 "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
                 "-f", "lavfi", "-i", "color=black:duration=2:size=640x360:rate=30",
                 "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
                 "-filter_complex",
                 "[0:v][1:v][2:v]concat=n=3:v=1:a=0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                check=True, capture_output=True, timeout=120)
            # The window covers everything (leader/tail clean) …
            window = content_window(clip)
            self.assertIsNotNone(window)
            self.assertLessEqual(window[0], 0.05)
            self.assertGreaterEqual(window[1], 7.9)
            # … but sanitize must still drop the dead middle section.
            clean = sanitize_clip(clip, root / "work")
            self.assertNotEqual(clean, clip)
            self.assertEqual(_black_events(clean), [],
                             "middle black must not survive sanitization")
            self.assertAlmostEqual(_duration(clean), 6.0, delta=0.3)
            from core.editor_shorts import _clip_seg
            segment = _clip_seg(clip, 1, 6.0, root, settings=None)
            self.assertEqual(_black_events(segment), [])

    def test_near_black_source_that_would_render_black_is_removed(self):
        """Limited-range near-black (30/255) passes a plain scan but lands
        below the black threshold after the segment's brightness grade —
        the scan must model the grade (§9.2)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "nearblack.mp4"
            subprocess.run(
                [ffmpeg_bin(), "-y", "-loglevel", "error",
                 "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=30",
                 "-f", "lavfi", "-i", "color=c=0x1E1E1E:duration=3:size=640x360:rate=30",
                 "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                check=True, capture_output=True, timeout=120)
            # A plain scan sees no black …
            _, plain = content_segments(clip)
            self.assertEqual(len(plain), 1)
            # … but the grade-aware scan must drop the near-black half.
            _, graded = content_segments(clip, grade=0.10)
            self.assertEqual(len(graded), 1)
            self.assertLess(graded[0][1], 3.5)
            clean = sanitize_clip(clip, root / "work", grade=0.10)
            self.assertNotEqual(clean, clip)
            self.assertAlmostEqual(_duration(clean), 3.0, delta=0.3)
            graded_events = subprocess.run(
                [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(clean),
                 "-vf", "eq=brightness=-0.100,blackdetect=d=0.5:pix_th=0.05",
                 "-an", "-f", "null", "-"],
                capture_output=True, text=True).stderr
            self.assertEqual(
                re.findall(r"black_start:", graded_events), [],
                "graded sanitized clip must contain no black run")

    def test_source_that_would_render_entirely_black_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "dark.mp4"
            subprocess.run(
                [ffmpeg_bin(), "-y", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=0x141414:duration=3:size=640x360:rate=30",
                 "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                check=True, capture_output=True, timeout=120)
            with self.assertRaisesRegex(RuntimeError, "no usable non-black content"):
                sanitize_clip(clip, root / "work", grade=0.10)


if __name__ == "__main__":
    unittest.main()
