"""Regression tests for opt-in automatic motion renderer selection."""
import os
import unittest
from unittest.mock import patch

from src import code_video_router as router


def scene(kind="text", labels=None, values=None):
    return dict(kind=kind, title="Motion", labels=labels or ["Physics"],
                values=values or [1], seconds=2)


class MotionSelectionTests(unittest.TestCase):
    def test_supported_templates(self):
        for kind in ("text", "bars", "timeline", "diagram"):
            with self.subTest(kind=kind):
                spec = scene(kind)
                self.assertEqual(router.select_motion(spec, policy=("auto", True)),
                                 ("remotion", spec))
                self.assertEqual(router.select_motion(spec, policy=("auto", False)),
                                 ("svg", spec))
                self.assertEqual(router.select_motion(spec, policy=("svg", False)),
                                 ("svg", spec))

    def test_non_remotion_semantics(self):
        for kind, expected in (("line", "svg"), ("chart", "svg"),
                               ("wave", "native"), ("orbit", "native")):
            self.assertEqual(router.select_motion(scene(kind), policy=("auto", True))[0],
                             expected)

    def test_policy_modes(self):
        with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "auto"}):
            for available in (False, True):
                with patch.object(router, "remotion_available", return_value=available):
                    self.assertEqual(router.motion_policy(), ("auto", available))
        with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "remotion"}):
            self.assertEqual(router.motion_policy(), ("remotion", True))
        with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "svg"}):
            self.assertEqual(router.motion_policy(), ("svg", False))

    def test_frozen_policy_dispatch(self):
        spec = scene()
        with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "auto"}):
            with patch.object(router, "remotion_available", return_value=True):
                with patch("src.code_video_svg_render.render_svg") as svg:
                    router.render_routed(spec, "out.mp4", vertical=True,
                                         policy=("auto", False))
                    svg.assert_called_once_with(spec, "out.mp4", vertical=True)
                with patch("src.code_video_remotion.render_remotion") as motion:
                    router.render_routed(spec, "out.mp4", vertical=True,
                                         policy=("auto", True))
                    motion.assert_called_once_with(spec, "out.mp4", vertical=True)

    def test_invalid_scene_rejected(self):
        with self.assertRaises(ValueError):
            router.select_motion(dict(scene(), seconds=float("nan")),
                                 policy=("auto", True))
