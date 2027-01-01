"""Unit tests for opt-in Intel Iris Xe / hardware encoder selection in core.ffmpeg_utils."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from core import ffmpeg_utils


class VideoEncoderTests(unittest.TestCase):
    def test_default_is_libx264_and_preserves_caller_args(self):
        base = ["-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p"]
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VIDEO_ENCODER", None)
            self.assertEqual(ffmpeg_utils.resolve_video_encoder(), "libx264")
            self.assertEqual(ffmpeg_utils.video_encoder_args(base), base)

    def test_qsv_fallback_to_libx264_when_probe_fails(self):
        base = ["-c:v", "libx264", "-crf", "19"]
        with mock.patch.object(ffmpeg_utils, "_probe_hardware_encoder", return_value=False):
            self.assertEqual(ffmpeg_utils.resolve_video_encoder("h264_qsv", probe=True), "libx264")
            self.assertEqual(ffmpeg_utils.resolve_video_encoder("auto", probe=True), "libx264")
            self.assertEqual(ffmpeg_utils.video_encoder_args(base, requested="h264_qsv", probe=True), base)

    def test_qsv_args_when_available(self):
        base = ["-c:v", "libx264", "-crf", "19"]
        with mock.patch.object(ffmpeg_utils, "_probe_hardware_encoder", return_value=True):
            self.assertEqual(ffmpeg_utils.resolve_video_encoder("h264_qsv", probe=True), "h264_qsv")
            self.assertEqual(ffmpeg_utils.resolve_video_encoder("auto", probe=True), "h264_qsv")
            args = ffmpeg_utils.video_encoder_args(base, requested="h264_qsv", quality=21, fps=60, probe=True)
            self.assertIn("h264_qsv", args)
            self.assertIn("-global_quality", args)
            self.assertIn("21", args)
            self.assertIn("60", args)
            self.assertIn("nv12", args)

    def test_vaapi_safe_fallback_for_generic_yuv420p_graphs(self):
        base = ["-c:v", "libx264", "-crf", "19"]
        with mock.patch.object(ffmpeg_utils, "_probe_hardware_encoder", return_value=True):
            self.assertEqual(ffmpeg_utils.resolve_video_encoder("h264_vaapi", probe=True), "h264_vaapi")
            # Generic caller graph lacks -vaapi_device + hwupload so helper returns default_args safely
            self.assertEqual(ffmpeg_utils.video_encoder_args(base, requested="h264_vaapi", probe=True), base)
            self.assertEqual(ffmpeg_utils.vaapi_input_args()[0], "-vaapi_device")

    def test_unknown_encoder_falls_back_to_libx264(self):
        self.assertEqual(ffmpeg_utils.resolve_video_encoder("nonexistent_gpu_enc"), "libx264")


if __name__ == "__main__":
    unittest.main()
