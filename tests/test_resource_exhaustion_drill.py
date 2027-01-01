"""Resource-exhaustion drill contract (A01-A12 / §4.7 real-render evidence).

The CI workflow runs the drill against a real loop-mounted filesystem; these
tests pin the drill's fail-closed contract without needing root: refusal on
a healthy volume, ENOSPC-mid-render handling, preflight rejection, and
healthy-volume recovery.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import drill_resource_exhaustion as drill


class _LowFree:
    """disk_usage stub: the volume looks like the constrained drill mount."""

    free = 64 * 1024 * 1024


class ResourceExhaustionDrillTests(unittest.TestCase):
    def test_refuses_to_run_against_a_healthy_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            # A normal temp dir has far more than 512 MiB free.
            free = __import__("shutil").disk_usage(directory).free
            if free <= 512 * 1024 * 1024:
                self.skipTest("sandbox volume is already small")
            code = drill.main(["--work-dir", directory, "--seconds", "5"])
            self.assertEqual(code, 2)

    def test_full_chain_passes_when_enospc_guard_and_recovery_behave(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            artifact = work / "drill_render.mp4"

            def fake_render(ffmpeg, out, seconds):
                if out == artifact:
                    # Mid-render exhaustion: partial file, ENOSPC, failure.
                    out.write_bytes(b"\x00\x00\x00\x18ftypmp42partial")
                    return subprocess.CompletedProcess(
                        [ffmpeg], returncode=1, stdout="",
                        stderr="av_interleaved_write_frame: No space left on device")
                out.write_bytes(b"complete render")
                return subprocess.CompletedProcess([ffmpeg], returncode=0,
                                                   stdout="", stderr="")

            with (patch.object(drill.shutil, "disk_usage", return_value=_LowFree),
                  patch.object(drill, "_render", side_effect=fake_render),
                  patch.object(drill, "_probe_ok",
                               side_effect=lambda ffprobe, path: path.read_bytes() == b"complete render"),
                  patch.object(drill, "_tools", return_value=("ffmpeg", "ffprobe")),
                  patch("src.code_video_sequence._preflight_disk_space",
                       side_effect=RuntimeError("Insufficient disk space: 0.0 GB free"))):
                code = drill.main(["--work-dir", directory, "--seconds", "900"])
            self.assertEqual(code, 0)

    def test_partial_artifact_that_still_probes_ok_fails_the_drill(self):
        """If exhaustion left a probe-able artifact, phase 1 must fail: a
        partially written render must never be treated as produced."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            artifact = work / "drill_render.mp4"

            def fake_render(ffmpeg, out, seconds):
                out.write_bytes(b"looks complete")
                return subprocess.CompletedProcess(
                    [ffmpeg], returncode=1, stdout="",
                    stderr="av_interleaved_write_frame: No space left on device")

            with (patch.object(drill.shutil, "disk_usage", return_value=_LowFree),
                  patch.object(drill, "_render", side_effect=fake_render),
                  patch.object(drill, "_probe_ok", return_value=True),
                  patch.object(drill, "_tools", return_value=("ffmpeg", "ffprobe")),
                  patch("src.code_video_sequence._preflight_disk_space",
                       side_effect=RuntimeError("Insufficient disk space"))):
                code = drill.main(["--work-dir", directory, "--seconds", "900"])
            self.assertEqual(code, 1)

    def test_guard_that_passes_on_exhausted_volume_fails_the_drill(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "drill_render.mp4"

            def fake_render(ffmpeg, out, seconds):
                if out == artifact:
                    out.write_bytes(b"partial")
                    return subprocess.CompletedProcess(
                        [ffmpeg], returncode=1, stdout="",
                        stderr="No space left on device")
                out.write_bytes(b"ok")
                return subprocess.CompletedProcess([ffmpeg], returncode=0,
                                                   stdout="", stderr="")

            with (patch.object(drill.shutil, "disk_usage", return_value=_LowFree),
                  patch.object(drill, "_render", side_effect=fake_render),
                  patch.object(drill, "_probe_ok", return_value=False),
                  patch.object(drill, "_tools", return_value=("ffmpeg", "ffprobe")),
                  patch("src.code_video_sequence._preflight_disk_space",
                       return_value=1.0)):  # guard did NOT reject
                code = drill.main(["--work-dir", directory, "--seconds", "900"])
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
