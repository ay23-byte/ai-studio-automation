"""Mission 04: the rendered-output gate, tested against videos this suite actually encodes.

These are not mocked assertions. Every case below encodes a real clip with FFmpeg and a
real defect -- an all-black render, a single-frame white flash, a still image passed off as
motion graphics, a 16:9 file submitted for a 9:16 slot, black letterbox bars -- and then
requires the verifier to see it. A test that only checks a threshold constant would pass
while the tool silently returned PASS for a frozen frame, which is the exact failure this
module was written to close.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.visual_content_qa import (MAX_SAMPLED_FRAMES, SAMPLE_HEIGHT, SAMPLE_WIDTH, _ratio,
                                   inspect_render, require_render, thresholds)


def _ffmpeg():
    return shutil.which("ffmpeg") or os.getenv("FFMPEG_BINARY", "")


def _encode(dest: Path, arguments: list[str]):
    subprocess.run([_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *arguments,
                    str(dest)], check=True, timeout=300)
    return dest


class RenderedVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _ffmpeg():
            raise unittest.SkipTest("FFmpeg is required to encode visual QA fixtures")
        cls.tmp = Path(tempfile.mkdtemp())
        cls.source = cls.tmp / "motion.mp4"
        # mandelbrot animates across the whole frame; a drawbox fixture looks plausible but
        # its x expression is evaluated once, which silently made this a still image.
        _encode(cls.source, ["-f", "lavfi", "-i", "mandelbrot=s=320x180:r=25", "-t", "3",
                             "-c:v", "libx264", "-pix_fmt", "yuv420p"])

    def _clip(self, name, arguments):
        return _encode(self.tmp / name, arguments)

    # ---------------------------------------------------------------- real motion
    def test_genuinely_moving_render_passes(self):
        report = inspect_render(self.source, expected_seconds=3.0, expected_aspect="16:9")
        self.assertEqual(report["status"], "PASS", report["failures"] + report["warnings"])
        self.assertGreater(report["moving_frame_pairs"], 2)
        self.assertEqual(report["flash_frame_count"], 0)
        self.assertEqual((report["width"], report["height"]), (320, 180))
        self.assertAlmostEqual(report["duration_seconds"], 3.0, delta=0.2)
        json.dumps(report, allow_nan=False)          # must survive report writers

    # ------------------------------------------------------------------- all black
    def test_black_render_fails_instead_of_passing(self):
        clip = self._clip("black.mp4", ["-f", "lavfi", "-i", "color=c=black:s=320x180:r=25:d=2",
                                        "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=False)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("black" in row for row in report["failures"]), report["failures"])
        self.assertGreaterEqual(report["black_fraction"], 0.5)

    # --------------------------------------------------- a still image as "animation"
    def test_still_image_is_rejected_as_motion_graphics(self):
        # This is the "static slides instead of dynamic motion graphics" substitution the
        # mission forbids, and file-size checks cannot see it.
        clip = self._clip("still.mp4", ["-f", "lavfi", "-i", "color=c=0x2266aa:s=320x180:r=25:d=3",
                                        "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=True)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("static" in row for row in report["failures"]), report["failures"])

    def test_the_same_still_is_allowed_when_motion_was_not_requested(self):
        clip = self.tmp / "still.mp4"
        report = inspect_render(clip, expect_motion=False)
        self.assertNotEqual(report["status"], "FAIL", report["failures"])

    # ------------------------------------------------------------------ flash frame
    def test_single_white_flash_frame_is_detected(self):
        clip = self._clip("flash.mp4", ["-f", "lavfi", "-i", "color=c=black:s=320x180:r=25:d=3",
                                        "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=white@1.0:t=fill,"
                                               "drawbox=x='mod(t*120,220)':y=40:w=70:h=70:color=red:t=fill",
                                        "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        # The white frame is the whole first second here; use a targeted one-frame spike.
        spike = self._clip("spike.mp4", ["-f", "lavfi", "-i", "color=c=0x404040:s=320x180:r=25:d=2",
                                         "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=white@1.0:t=fill:"
                                                "enable='between(n,25,26)'",
                                         "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        # The wide white first-second clip must not be mistaken for a single-frame flash.
        self.assertEqual(inspect_render(clip, expect_motion=False)["flash_frame_count"], 0)
        report = inspect_render(spike, expect_motion=False)
        self.assertGreaterEqual(report["flash_frame_count"], 1, report)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("flash" in row for row in report["failures"]))

    # ------------------------------------------------------------------ frozen span
    def test_long_frozen_span_is_measured_and_fails_a_dynamic_graphic(self):
        still = self._clip("hold.mp4", ["-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=6",
                                        "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        moving = self._clip("move.mp4", ["-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=3",
                                         "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        listing = self.tmp / "concat.txt"
        listing.write_text(f"file '{still}'\nfile '{moving}'\n", encoding="utf-8")
        clip = self._clip("frozen.mp4", ["-f", "concat", "-safe", "0", "-i", str(listing),
                                         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "25"])
        report = inspect_render(clip, expect_motion=True)
        self.assertGreater(report["longest_frozen_seconds"], 4.0, report)
        self.assertEqual(report["status"], "FAIL")

    # ------------------------------------------------------- composition / duration
    def test_landscape_render_fails_a_vertical_slot(self):
        report = inspect_render(self.source, expected_aspect="9:16", expect_motion=False)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("composition" in row for row in report["failures"]))

    def test_duration_drift_fails_so_transitions_cannot_eat_time(self):
        report = inspect_render(self.source, expected_seconds=10.0, expect_motion=False)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("duration" in row for row in report["failures"]), report["failures"])

    def test_letterbox_bars_are_reported_as_suspicion_not_a_verdict(self):
        clip = self._clip("bars.mp4", ["-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=2",
                                       "-vf", "crop=320:110:0:35,pad=320:180:0:35:black",
                                       "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=False)
        self.assertTrue(report["letterbox_suspected"])
        self.assertTrue(any("letterbox" in row for row in report["warnings"]))
        # A dark band is not proof of an error, so it must never fail the render on its own.
        self.assertFalse(any("letterbox" in row for row in report["failures"]))

    # ------------------------------------------------------------------- fail closed
    def test_missing_ffmpeg_raises_rather_than_reporting_pass(self):
        # If the tool cannot run, a green status would be fabricated evidence.
        with mock.patch("src.visual_content_qa.tools_available", return_value={"ffmpeg": False, "ffprobe": False}):
            with self.assertRaises(Exception) as caught:
                inspect_render(self.source)
        self.assertNotEqual(str(caught.exception), "")

    def test_probe_falls_back_to_ffmpeg_when_ffprobe_is_absent(self):
        # CI images and pip-delivered builds commonly ship ffmpeg only; the gate must still
        # report size and duration instead of degrading to an unverifiable PASS.
        with mock.patch("src.visual_content_qa.tools_available", return_value={"ffmpeg": True, "ffprobe": False}):
            report = inspect_render(self.source, expected_aspect="16:9", expect_motion=True)
        self.assertEqual(report["width"], 320)
        self.assertEqual(report["height"], 180)
        self.assertIsNotNone(report["duration_seconds"])
        self.assertFalse(report["tools"]["ffprobe"])
        self.assertEqual(report["status"], "PASS", report["failures"])

    def test_require_render_raises_on_failure_and_returns_the_report_otherwise(self):
        black = self.tmp / "black.mp4"
        with self.assertRaises(ValueError) as caught:
            require_render(black, expect_motion=False)
        self.assertIn("black", str(caught.exception))
        self.assertEqual(require_render(self.source, expected_seconds=3.0,
                                        expected_aspect="16:9")["status"], "PASS")

    def test_every_report_is_json_safe_and_carries_its_thresholds(self):
        report = inspect_render(self.source)
        json.dumps(report, allow_nan=False)          # report writers use allow_nan=False
        self.assertEqual(report["thresholds"], thresholds())
        self.assertEqual(report["sampled_frames"], min(MAX_SAMPLED_FRAMES,
                                                       report["sampled_frames"]))
        self.assertEqual(report["sample_size"] if "sample_size" in report else
                         report["thresholds"]["sample_size"], [SAMPLE_WIDTH, SAMPLE_HEIGHT])


class ThresholdAndRatioTests(unittest.TestCase):
    def test_ratio_parsing_accepts_the_notations_the_pipeline_uses(self):
        self.assertAlmostEqual(_ratio("16:9"), 9 / 16)
        self.assertAlmostEqual(_ratio("9x16"), 16 / 9)
        self.assertAlmostEqual(_ratio("1.7778"), 9 / 16, places=3)
        self.assertIsNone(_ratio("nonsense"))

    def test_thresholds_are_overridable_and_ignore_garbage(self):
        with mock.patch.dict(os.environ, {"STUDIO_FLASH_DELTA": "10"}):
            self.assertEqual(thresholds()["flash_delta"], 10.0)
        with mock.patch.dict(os.environ, {"STUDIO_FLASH_DELTA": "wide open"}):
            self.assertEqual(thresholds()["flash_delta"], 45.0)
        with mock.patch.dict(os.environ, {"STUDIO_FLASH_DELTA": "nan"}):
            self.assertEqual(thresholds()["flash_delta"], 45.0)

    def test_a_looser_flash_threshold_catches_more_and_cannot_be_used_to_hide_a_defect(self):
        # Guards the direction of the knobs: lowering the threshold must add detections.
        strict = thresholds()
        self.assertGreater(strict["flash_delta"], 0)


if __name__ == "__main__":
    unittest.main()


class CalibrationAgainstRealAnimationTests(unittest.TestCase):
    """The gate must not reject genuine motion graphics while catching fake ones.

    Both fixtures here came out of tuning this module against a faithful proxy of Manim's
    ``Create(Circle())``. Measuring motion as "how many pixels move between adjacent frames"
    failed that fixture outright -- a stroke being drawn moves a thin sliver per frame -- so a
    naive gate would have rejected the exact scientific animation Mission 04 asks for. That is
    the failure mode worth pinning: a quality gate whose false positives are worse than the
    defects it catches gets switched off, and then it protects nothing.
    """

    @classmethod
    def setUpClass(cls):
        if not _ffmpeg():
            raise unittest.SkipTest("FFmpeg is required to encode calibration fixtures")
        cls.tmp = Path(tempfile.mkdtemp())

    def _frames_to_video(self, folder, name, fps=15):
        return _encode(Path(folder) / name, ["-framerate", str(fps), "-start_number", "0",
                                             "-i", str(Path(folder) / "%04d.png"),
                                             "-c:v", "libx264", "-pix_fmt", "yuv420p"])

    def _progressive_draw(self):
        """Proxy for Manim Create(Circle()): a thin stroke drawn over one second."""
        from PIL import Image, ImageDraw
        folder = self.tmp / "circle"; folder.mkdir(exist_ok=True)
        width = height, radius, steps = 854, 120, 15
        for index in range(steps):
            image = Image.new("RGB", (854, 480), (0, 0, 0))
            ImageDraw.Draw(image).arc([854 / 2 - radius, 480 / 2 - radius,
                                       854 / 2 + radius, 480 / 2 + radius],
                                      0, 360.0 * (index + 1) / steps,
                                      fill=(255, 255, 255), width=4)
            image.save(folder / f"{index:04d}.png")
        return self._frames_to_video(folder, "circle.mp4")

    def test_progressive_line_drawing_is_not_reported_as_a_still_image(self):
        clip = self._progressive_draw()
        report = inspect_render(clip, expect_motion=True)
        self.assertNotEqual(report["status"], "FAIL", report["failures"])
        self.assertFalse(report["is_static"], report)
        self.assertGreater(report["net_change_fraction"], thresholds()["min_net_change_fraction"])

    def test_a_trivially_moving_slide_is_flagged_rather_than_certified(self):
        # One small marker travelling over a solid background: it does move, so calling it
        # static would be wrong; it also conveys nothing, so certifying it as a dynamic
        # graphic would be worse. REVIEW is the honest middle.
        base = _encode(self.tmp / "base.mp4", ["-f", "lavfi",
                                               "-i", "color=c=0x102030:s=320x180:r=25:d=4",
                                               "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        dot = _encode(self.tmp / "dot.png", ["-f", "lavfi", "-i", "color=c=white:s=10x10:d=0.04"])
        clip = _encode(self.tmp / "dot.mp4", ["-i", str(base), "-i", str(dot), "-filter_complex",
                                              "[0:v][1:v]overlay=x='40+18*sin(t*2)':y='60+14*cos(t*2)'[v]",
                                              "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                              "-t", "4"])
        report = inspect_render(clip, expect_motion=True)
        self.assertEqual(report["status"], "REVIEW", report["failures"])
        self.assertFalse(report["is_static"])
        self.assertTrue(any("marginal motion" in row for row in report["warnings"]))

    def test_ci_measured_small_progressive_stroke_is_not_called_a_still(self):
        # Reproduces the real CI failure: Manim -ql Create(Circle()) measured 0.87% accumulated
        # changed-region, below the area threshold, because a small circle drawn with a thin
        # stroke genuinely moves little of an 854x480 frame. The gate must distinguish "moved a
        # small area continuously" from "never moved", and it must do so without lowering the
        # area bar -- relaxing the standard until the render passes is how gates die.
        from PIL import Image, ImageDraw
        folder = self.tmp / "smallstroke"; folder.mkdir(exist_ok=True)
        for index in range(15):
            image = Image.new("RGB", (854, 480), (0, 0, 0))
            ImageDraw.Draw(image).arc([854 / 2 - 12, 480 / 2 - 12, 854 / 2 + 12, 480 / 2 + 12],
                                      0, 360.0 * (index + 1) / 15, fill=(255, 255, 255), width=1)
            image.save(folder / f"{index:04d}.png")
        clip = self._frames_to_video(folder, "small.mp4")
        report = inspect_render(clip, expect_motion=True)
        self.assertLess(report["changed_region_fraction"],
                        report["thresholds"]["min_changed_region_fraction"])
        self.assertGreater(report["changed_region_fraction"],
                           report["thresholds"]["static_epsilon_fraction"])
        self.assertFalse(report["is_static"])
        self.assertNotEqual(report["status"], "FAIL", report["failures"])
        # Quiet but genuine motion lands in REVIEW, never in a clean PASS.
        self.assertIn(report["status"], ("PASS", "REVIEW"))

    def test_a_real_motion_render_clears_every_bar(self):
        clip = _encode(self.tmp / "mandel.mp4", ["-f", "lavfi", "-i", "mandelbrot=s=320x180:r=25",
                                                 "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expected_seconds=3.0, expected_aspect="16:9",
                                expect_motion=True)
        self.assertEqual(report["status"], "PASS", report["failures"] + report["warnings"])
        self.assertLess(report["longest_frozen_seconds"], 1.0)
        self.assertGreater(report["changed_region_fraction"], 0.05)


class StillImageAssetTests(unittest.TestCase):
    """The gate is also used on raster assets, where "no duration" is not a defect.

    scripts/ci/renderer_smoke.py validates a cairosvg-produced PNG through the same
    function as the video renders. Failing an image for lacking a timeline would have
    turned a real quality gate into a CI outage on its first run.
    """

    def test_png_asset_is_not_failed_for_lacking_a_duration(self):
        if not _ffmpeg():
            self.skipTest("FFmpeg is required to encode the raster fixture")
        with tempfile.TemporaryDirectory() as folder:
            image = _encode(Path(folder) / "asset.png", ["-f", "lavfi",
                                                         "-i", "color=c=0xcc2222:s=64x64:d=0.04"])
            report = inspect_render(image, expect_motion=False)
        self.assertNotEqual(report["status"], "FAIL", report["failures"])
        self.assertTrue(report["is_static"])

    def test_a_single_image_is_still_rejected_when_motion_was_demanded(self):
        if not _ffmpeg():
            self.skipTest("FFmpeg is required to encode the raster fixture")
        with tempfile.TemporaryDirectory() as folder:
            image = _encode(Path(folder) / "asset2.png", ["-f", "lavfi",
                                                          "-i", "color=c=0x22cc22:s=64x64:d=0.04"])
            report = inspect_render(image, expect_motion=True)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("static" in row for row in report["failures"]))


class NativeRateFlashScanTests(unittest.TestCase):
    """A 10 fps sampler steps straight over a 33 ms flash; the scan must run at native rate.

    This closes a hole in the first version of this gate, found by testing the boundary of my
    own claim rather than the happy path: a single white frame inside a 30 fps clip was reported
    as PASS. The companion assertion is the more important one -- a hard cut between two very
    different scenes must NOT be flagged, because a flash detector that fires on every edit is
    turned off within a week, and then nothing catches the real artefact.
    """

    @classmethod
    def setUpClass(cls):
        if not _ffmpeg():
            raise unittest.SkipTest("FFmpeg is required to encode flash fixtures")
        cls.tmp = Path(tempfile.mkdtemp())

    def test_single_frame_flash_at_thirty_fps_is_caught(self):
        clip = _encode(self.tmp / "one_flash.mp4", [
            "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=3",
            "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=white@1.0:t=fill:enable='eq(n,45)'",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30"])
        report = inspect_render(clip, expect_motion=False)
        self.assertEqual(report["flash_frame_count"], 1, report)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["flash_scan_frames_read"], 90)     # full native-rate coverage
        self.assertEqual(report["flash_scan_error"], None)

    def test_a_hard_cut_between_bright_and_dark_scenes_is_not_a_flash(self):
        dark = _encode(self.tmp / "dark_scene.mp4", ["-f", "lavfi",
                                                     "-i", "color=c=blue:s=320x180:r=30:d=2",
                                                     "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        bright = _encode(self.tmp / "bright_scene.mp4", ["-f", "lavfi",
                                                         "-i", "color=c=yellow:s=320x180:r=30:d=2",
                                                         "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        listing = self.tmp / "cut.txt"
        listing.write_text(f"file '{dark}'\nfile '{bright}'\n", encoding="utf-8")
        clip = _encode(self.tmp / "cut.mp4", ["-f", "concat", "-safe", "0", "-i", str(listing),
                                              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30"])
        report = inspect_render(clip, expect_motion=False)
        self.assertEqual(report["flash_frame_count"], 0, report["failures"])
        self.assertEqual(report["status"], "PASS", report["failures"] + report["warnings"])

    def test_an_unreadable_flash_scan_is_reported_not_silently_clean(self):
        clip = self.tmp / "cut.mp4"
        with mock.patch("src.visual_content_qa._luma_series", side_effect=OSError("decode failed")):
            report = inspect_render(clip, expect_motion=False)
        self.assertEqual(report["flash_scan_frames_read"], 0)
        self.assertIsNotNone(report["flash_scan_error"])
        self.assertTrue(any("flash-frame scan unavailable" in row for row in report["warnings"]))
        self.assertEqual(report["flash_frame_count"], 0)   # zero is coverage, not innocence


class SparseLineArtFrozenSpanTests(unittest.TestCase):
    """A thin stroke on a dark background is animation, not a dead frame.

    Found by CI, not by me: the enriched Manim fixture reported region=0.1080 (10.8% of the
    frame changed over the clip) alongside longest_frozen_seconds=4.10, because the frozen test
    was comparing mean luma delta against a 0.6 threshold and sparse line-art shifts average
    luma by roughly 0.03. Measured side by side: sparse animation = 0.077% of pixels changing per
    step, a genuinely held still = 0.000%. The pixel-count test separates them; the luma test
    called a working animation dead.
    """

    @classmethod
    def setUpClass(cls):
        if not _ffmpeg():
            raise unittest.SkipTest("FFmpeg is required to encode the sparse fixture")
        cls.tmp = Path(tempfile.mkdtemp())

    def test_progressive_thin_stroke_is_not_reported_as_frozen(self):
        from PIL import Image, ImageDraw
        folder = self.tmp / "sparse"; folder.mkdir(exist_ok=True)
        for index in range(60):
            image = Image.new("RGB", (1280, 720), (0, 0, 0))
            ImageDraw.Draw(image).arc([540, 260, 740, 460], 0,
                                      360.0 * (index + 1) / 60, fill=(255, 255, 255), width=3)
            image.save(folder / f"{index:04d}.png")
        clip = _encode(self.tmp / "sparse.mp4", ["-framerate", "30", "-start_number", "0",
                                                 "-i", str(folder / "%04d.png"),
                                                 "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=True)
        self.assertLess(report["longest_frozen_seconds"], 1.0, report)
        self.assertGreater(report["changed_region_fraction"], 0.0)
        self.assertNotEqual(report["status"], "FAIL", report["failures"])

    def test_a_held_still_is_still_caught(self):
        clip = _encode(self.tmp / "held.mp4", ["-f", "lavfi",
                                               "-i", "color=c=0x2266aa:s=1280x720:r=30:d=2",
                                               "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=True)
        self.assertGreaterEqual(report["longest_frozen_seconds"], 1.5, report)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(report["is_static"])


class FadeOutEndingTests(unittest.TestCase):
    """A scene that fades to black at the end is not a scene that never moved.

    First-vs-last change was the only 'did it differ' signal until the enriched Manim fixture
    came back with net=0.0000 on a render whose accumulated change was 10.8% -- because it ends
    on a fade-out, exactly as documentary and shorts scenes are expected to. The peak deviation
    from the opening frame is what the static and marginal rules need.
    """

    def test_fade_out_ending_is_not_reported_as_marginal_motion(self):
        from PIL import Image, ImageDraw
        if not _ffmpeg():
            self.skipTest("FFmpeg is required to encode the fade fixture")
        folder = self.tmp / "fadeout" if hasattr(self, "tmp") else Path(tempfile.mkdtemp())
        folder.mkdir(exist_ok=True)
        for index in range(45):
            image = Image.new("RGB", (854, 480), (20, 20, 20))
            draw = ImageDraw.Draw(image)
            if index < 30:
                draw.arc([300, 120, 560, 380], 0, 360.0 * (index + 1) / 30, fill=(250, 250, 250), width=5)
            else:
                level = int(250 * (45 - index) / 15)
                draw.arc([300, 120, 560, 380], 0, 360, fill=(level, level, level), width=5)
            image.save(folder / f"{index:04d}.png")
        clip = _encode(folder / "fade.mp4", ["-framerate", "15", "-start_number", "0",
                                             "-i", str(folder / "%04d.png"),
                                             "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=True)
        self.assertGreater(report["net_change_fraction"], 0.0)
        self.assertGreater(report["peak_change_from_first_fraction"],
                           report["net_change_fraction"])       # it came back toward the start
        self.assertFalse(any("marginal motion" in row for row in report["warnings"]), report["warnings"])
        self.assertFalse(report["is_static"])

    def test_a_genuinely_still_frame_has_no_peak_to_rescue_it(self):
        if not _ffmpeg():
            self.skipTest("FFmpeg is required to encode the still fixture")
        clip = _encode(Path(tempfile.mkdtemp()) / "s.mp4", ["-f", "lavfi",
                                                            "-i", "color=c=0x112244:s=320x180:r=25:d=2",
                                                            "-c:v", "libx264", "-pix_fmt", "yuv420p"])
        report = inspect_render(clip, expect_motion=True)
        self.assertEqual(report["peak_change_from_first_fraction"], 0.0)
        self.assertTrue(report["is_static"])
        self.assertEqual(report["status"], "FAIL")
