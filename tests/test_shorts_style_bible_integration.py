"""Verify build_shorts wires visual_style_bible + vertical graphic_scenes across Shorts/News."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import pipeline


class ShortsStyleBibleIntegrationTests(unittest.TestCase):
    def test_build_shorts_persists_editorial_newsroom_bible_and_routes_vertical_graphics(self):
        script = {
            "title": "Daily Grid Storage Update",
            "category": "current_affairs",
            "format": "news_short",
            "scenes": [
                {
                    "say": "Battery storage capacity shifted sharply in the latest briefing.",
                    "visual_type": "comparison",
                    "comparison_spec": {
                        "title": "Capacity Benchmark",
                        "left": {"label": "Prior", "value": 100, "suffix": " GWh"},
                        "right": {"label": "Current", "value": 250, "suffix": " GWh"},
                        "source": "Test synthetic fixture",
                    },
                },
            ],
        }
        calls = {}
        with tempfile.TemporaryDirectory() as tmp:
            bd = Path(tmp)
            fake_voice = bd / "voice.wav"
            fake_voice.write_bytes(b"RIFFfake")
            fake_gfx = bd / "gfx.mp4"
            fake_gfx.write_bytes(b"fake-mp4")

            def spy_render_gfx(shot, duration, build_dir, scene_id, *, style=None, vertical=False):
                calls["style_theme"] = (style or {}).get("theme_id")
                calls["vertical"] = vertical
                calls["visual_type"] = shot.get("visual_type")
                return fake_gfx

            # Stop right after visual acquisition to verify the exact wiring without
            # invoking unrelated upload/subtitle/ffmpeg steps.
            with mock.patch.object(pipeline, "update_video"), \
                 mock.patch.object(pipeline, "_voice_stage", return_value=(fake_voice, [])), \
                 mock.patch.object(pipeline, "_bind_voice_inputs", return_value={}), \
                 mock.patch.object(pipeline, "_media_seconds", return_value=4.0), \
                 mock.patch("core.graphic_scenes.render_graphic_scene", side_effect=spy_render_gfx), \
                 mock.patch("core.animation_integration.render_animation", return_value=None), \
                 mock.patch.object(pipeline, "_plan_short_edit", side_effect=RuntimeError("STOP_AFTER_VISUALS")):
                with self.assertRaisesRegex(RuntimeError, "STOP_AFTER_VISUALS"):
                    pipeline.build_shorts(script, 9999, build_dir=bd, language="english")

            bible_path = bd / "visual_style_bible.json"
            self.assertTrue(bible_path.is_file())
            bible = json.loads(bible_path.read_text(encoding="utf-8"))
            self.assertEqual(bible["theme_id"], "editorial_newsroom")
            self.assertEqual(calls, {
                "style_theme": "editorial_newsroom",
                "vertical": True,
                "visual_type": "comparison",
            })
            # Packaging waits for a rendered video: no package may exist before render.
            # The style-bible digest reaches the manifest after render (see test_final_package_gate).
            self.assertFalse((bd / "reproducibility_manifest.json").exists())
            self.assertFalse((bd / "package_audit.json").exists())


if __name__ == "__main__":
    unittest.main()
