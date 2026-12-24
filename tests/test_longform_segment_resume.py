"""Real (non-mocked FFmpeg) verification of long-form segment checkpointing & recovery.

Proves LF-001 / RP-001 segment-level recovery:
1. Validated H.264 segments are reused on resume without re-encoding.
2. A corrupted/truncated segment (simulating an interrupted crash) is detected
   via SHA-256 verification and re-encoded in isolation while untouched
   segments keep their exact file inode/mtime.
3. Changing segment duration invalidates the cache key deterministically.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from core import editor_longform
from core.ffmpeg_utils import ffmpeg_bin


def _ffmpeg_available() -> bool:
    exe = ffmpeg_bin()
    return bool(exe and (Path(exe).is_file() or shutil.which(exe)))


@unittest.skipUnless(_ffmpeg_available(), "FFmpeg binary unavailable")
class LongformSegmentResumeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.work = self.root / "work"
        self.work.mkdir()
        self.img0 = self.root / "ch0.png"
        self.img1 = self.root / "ch1.png"
        Image.new("RGB", (640, 360), (24, 34, 48)).save(self.img0)
        Image.new("RGB", (640, 360), (62, 34, 28)).save(self.img1)

    def tearDown(self):
        self._tmp.cleanup()

    def test_resume_reuses_valid_segment_and_repairs_only_corrupted_segment(self):
        # Initial render of 2 real H.264 segments
        seg0 = editor_longform._cached_seg(self.img0, 0, 1.0, True, self.work, reuse=True)
        seg1 = editor_longform._cached_seg(self.img1, 1, 1.0, True, self.work, reuse=True)
        self.assertTrue(seg0.is_file() and seg0.stat().st_size > 1000)
        self.assertTrue(seg1.is_file() and seg1.stat().st_size > 1000)
        seg0_stat = (seg0.stat().st_ino, seg0.stat().st_mtime_ns, seg0.stat().st_size)

        # Simulate mid-render crash: truncate/corrupt segment 1 only
        seg1.write_bytes(b"corrupted-partial-write")

        real_seg = editor_longform._seg
        encoded_indices = []

        def spy_seg(src, idx, dur, is_image, bd, shot=None):
            encoded_indices.append(idx)
            return real_seg(src, idx, dur, is_image, bd, shot)

        with mock.patch.object(editor_longform, "_seg", side_effect=spy_seg):
            seg0_r = editor_longform._cached_seg(self.img0, 0, 1.0, True, self.work, reuse=True)
            seg1_r = editor_longform._cached_seg(self.img1, 1, 1.0, True, self.work, reuse=True)

        # Only corrupted segment 1 was re-encoded; segment 0 stayed untouched
        self.assertEqual(encoded_indices, [1])
        self.assertEqual(seg0_r, seg0)
        self.assertEqual(
            (seg0_r.stat().st_ino, seg0_r.stat().st_mtime_ns, seg0_r.stat().st_size),
            seg0_stat,
        )
        self.assertGreater(seg1_r.stat().st_size, 1000)

        # Changing duration invalidates segment 0's cache key deterministically
        encoded_indices.clear()
        with mock.patch.object(editor_longform, "_seg", side_effect=spy_seg):
            editor_longform._cached_seg(self.img0, 0, 1.5, True, self.work, reuse=True)
        self.assertEqual(encoded_indices, [0])


if __name__ == "__main__":
    unittest.main()
