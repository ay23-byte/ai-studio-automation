"""The capacity plan must reach the real renderers, not just the CI script.

``src/code_video_manim.py`` and ``src/code_video_blender.py`` are the production renderers used
through ``src/studio_controller.py``; before this wiring each hardcoded 1920x1080, 1080x1920 and
``resolution_percentage=100`` regardless of host. Manim is not installed here and cannot be, so the
engine is replaced with a fake module that records the configuration the scene asked for. That
proves the decision travels all the way to ``tempconfig`` -- a plan nobody reads would pass every
policy test in ``test_render_capacity.py`` and still change nothing on disk.
"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.render_capacity import detect, quality_plan, scaled_resolution

HORIZONTAL = (1920, 1080)
VERTICAL = (1080, 1920)


def _allowed_plan(scale: float) -> dict:
    """A plan shaped like the real schema with scaling switched on."""
    return {"tier": "low", "render_scale": scale, "quality_scaling_allowed": True,
            "x264_preset": "veryfast", "blender_cycles_samples": 8, "manim_quality_flag": "-ql"}


class ScaledResolutionTests(unittest.TestCase):
    def test_no_scaling_by_default(self):
        plan = quality_plan()
        if plan["quality_scaling_allowed"]:
            self.skipTest("STUDIO_ALLOW_QUALITY_SCALING is on in this environment")
        self.assertEqual(scaled_resolution(*HORIZONTAL, plan), HORIZONTAL)
        self.assertEqual(scaled_resolution(*VERTICAL, plan), VERTICAL)

    def test_scaling_preserves_aspect_and_keeps_dimensions_even(self):
        for source in (HORIZONTAL, VERTICAL):
            for scale in (0.75, 0.7, 0.6, 0.5):
                width, height = scaled_resolution(*source, _allowed_plan(scale))
                self.assertEqual(width % 2, 0, (source, scale, width))
                self.assertEqual(height % 2, 0, (source, scale, height))
                self.assertLess(width, source[0])
                self.assertLess(height, source[1])
                # 16:9 must stay 16:9: composition is authored for the frame, so a plan that
                # changed the ratio would silently letterbox or crop the scene.
                self.assertLess(abs((width / height) - (source[0] / source[1])), 0.01,
                                (source, scale, (width, height)))

    def test_a_plan_can_never_upscale(self):
        self.assertEqual(scaled_resolution(*HORIZONTAL, _allowed_plan(2.0)), HORIZONTAL)

    def test_nonsense_scales_are_clamped_not_trusted(self):
        self.assertEqual(scaled_resolution(*HORIZONTAL, {"quality_scaling_allowed": True,
                                                         "render_scale": "banana"}), HORIZONTAL)
        width, height = scaled_resolution(*HORIZONTAL, _allowed_plan(0.01))
        self.assertGreaterEqual(width, 960, "a 1% frame is a bug, not a quality setting")

    def test_missing_or_partial_plan_leaves_geometry_alone(self):
        self.assertEqual(scaled_resolution(*HORIZONTAL, None), HORIZONTAL)
        self.assertEqual(scaled_resolution(*HORIZONTAL, {"render_scale": 0.5}), HORIZONTAL)

    def test_zero_and_negative_geometry_is_rejected(self):
        with self.assertRaises(ValueError):
            scaled_resolution(0, 0, _allowed_plan(0.75))


class _FakeScene:
    def __init__(self):
        self.renderer = SimpleNamespace(file_writer=SimpleNamespace(
            movie_file_path=str(getattr(type(self), "_clip", "missing.mp4"))))

    def add(self, *args, **kwargs):
        pass

    def play(self, *args, **kwargs):
        pass

    def wait(self, *args, **kwargs):
        pass

    def render(self):
        pass


def _fake_manim_module(record: list, clip: Path) -> types.ModuleType:
    """Stand in for ``import manim`` and capture exactly what the scene configured."""
    module = types.ModuleType("manim")

    class Scene(_FakeScene):
        _clip = clip

    class _M:
        def __init__(self, *args, **kwargs):
            pass

        def plot(self, *args, **kwargs):
            return _M()

        def next_to(self, *args, **kwargs):
            return _M()

    module.Scene = Scene
    module.Axes = _M
    module.Text = _M
    module.Create = lambda *args, **kwargs: _M()
    module.BLUE = _M()
    module.UP = _M()

    @contextlib.contextmanager
    def tempconfig(config):
        record.append(dict(config))
        yield

    module.tempconfig = tempconfig
    return module


class ManimReceivesThePlanTests(unittest.TestCase):
    """The plan's scale must be the pixel size Manim is told to write."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.spec = {"function": "sine", "amplitude": 2, "frequency": 1, "phase": 0, "seconds": 4}

    def _render(self, capacity, *, reported_size, vertical=False):
        from src import code_video_manim

        clip = self.tmp / f"source-{len(list(self.tmp.glob('src*')))}"
        clip.write_bytes(b"placeholder")
        record: list = []
        fake = _fake_manim_module(record, clip)
        saved_manim = sys.modules.get("manim")
        saved_probe = code_video_manim.probe_streams
        sys.modules["manim"] = fake
        code_video_manim.probe_streams = lambda path: {
            "has_video": True, "has_audio": False,
            "width": reported_size[0], "height": reported_size[1], "duration_seconds": 4.0}
        try:
            os.environ.pop("STUDIO_ALLOW_QUALITY_SCALING", None)
            out = code_video_manim.render_parameters(self.spec, self.tmp / "out.mp4",
                                                         vertical=vertical, capacity=capacity)
        finally:
            code_video_manim.probe_streams = saved_probe
            if saved_manim is None:
                sys.modules.pop("manim", None)
            else:
                sys.modules["manim"] = saved_manim
        return record, out

    def test_default_host_plan_does_not_shrink_the_frame(self):
        record, out = self._render(None, reported_size=HORIZONTAL)
        self.assertEqual((record[0]["pixel_width"], record[0]["pixel_height"]), HORIZONTAL)
        self.assertTrue(out.exists())

    def test_scaling_plan_changes_the_requested_engine_geometry_not_the_aspect(self):
        record, _ = self._render(_allowed_plan(0.75), reported_size=(1440, 810))
        config = record[0]
        self.assertEqual((config["pixel_width"], config["pixel_height"]), (1440, 810))
        self.assertAlmostEqual(config["pixel_width"] / config["pixel_height"], 16 / 9, places=2)

    def test_vertical_composition_is_still_vertical_under_the_plan(self):
        record, _ = self._render(_allowed_plan(0.75), reported_size=(810, 1440), vertical=True)
        config = record[0]
        self.assertGreater(config["pixel_height"], config["pixel_width"])
        self.assertEqual((config["pixel_width"], config["pixel_height"]), (810, 1440))
        # A full-canvas background is part of the visual composition; the
        # independent border detector must remain unchanged.
        self.assertEqual(config["background_color"], "#101827")

    def test_media_qa_still_rejects_a_frame_that_is_not_what_was_ordered(self):
        """The render asks for a scaled size; a clip reporting something else must not pass."""
        with self.assertRaises(RuntimeError):
            self._render(_allowed_plan(0.75), reported_size=(1920, 1080))


class BlenderReceivesThePlanTests(unittest.TestCase):
    def test_geometry_helper_tracks_the_plan(self):
        from src.code_video_blender import output_geometry
        self.assertEqual(output_geometry(False, capacity=_allowed_plan(0.75)), (1440, 810))
        self.assertEqual(output_geometry(True, capacity=_allowed_plan(0.75)), (810, 1440))
        self.assertEqual(output_geometry(False, capacity=_allowed_plan(1.0)), HORIZONTAL)

    def test_manim_and_blender_agree_on_the_same_plan(self):
        """Two engines, one policy: divergence here is how aspect mismatches start."""
        from src.code_video_blender import output_geometry as blender_geometry
        from src.code_video_manim import output_geometry as manim_geometry
        plan = _allowed_plan(0.7)
        for vertical in (False, True):
            self.assertEqual(manim_geometry(vertical, capacity=plan), blender_geometry(vertical, capacity=plan))

    def test_facts_probe_is_cheap_and_does_not_run_engines(self):
        report = detect()                       # must not launch Blender or Manim to answer
        self.assertIsInstance(report["engines"]["blender"], bool)
        self.assertIsInstance(report["cores"], int)


if __name__ == "__main__":
    unittest.main()
