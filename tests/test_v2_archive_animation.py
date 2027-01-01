"""Offline tests: reviewed archive selection and optional Manim path."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.production_v2.archive import download_commons
from src.production_v2.config import V2Config
from src.production_v2.editor import _segment_command
from src.production_v2.licenses import AssetLibrary
from src.production_v2.models import Scene, VisualSpec
from src.production_v2.visuals import plan_visuals


def metadata(license_url="https://creativecommons.org/licenses/by/4.0/", url="https://upload.wikimedia.org/example.webm"):
    return {"query": {"pages": {"1": {"title": "File:Example.webm", "imageinfo": [{
        "url": url, "mime": "video/webm", "size": 5, "width": 1920, "height": 1080,
        "extmetadata": {"Artist": {"value": "<b>Alice</b>"}, "LicenseUrl": {"value": license_url}}
    }]}}}}


def fetcher(data):
    def fetch(url, limit, timeout):
        return json.dumps(data).encode() if "w/api.php" in url else b"video"
    return fetch


class ArchiveAnimationTests(unittest.TestCase):
    def test_commons_download_records_attribution_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, record = download_commons("File:Example.webm", Path(tmp) / "asset", "scene_01", fetch=fetcher(metadata()))
            self.assertEqual(path.read_bytes(), b"video")
            self.assertEqual(record.media_type, "video")
            self.assertEqual(record.creator, "Alice")
            self.assertIn("CC BY 4.0", record.attribution_text)
            self.assertEqual(record.license_url, "https://creativecommons.org/licenses/by/4.0/")
            self.assertEqual(len(record.sha256), 64)
            self.assertTrue(AssetLibrary().add(record).eligible)

    def test_bad_license_and_host_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for data in (metadata("https://creativecommons.org/licenses/by-nc/4.0/"), metadata(url="https://evil.example/file")):
                with self.assertRaises(ValueError):
                    download_commons("File:Example.webm", Path(tmp) / "asset", "s", fetch=fetcher(data))

    def test_manifest_requires_explicit_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "visuals.json"
            manifest.write_text(json.dumps({"s": {"type": "commons", "title": "File:a", "reviewed": False}}))
            config = V2Config.from_env({"PV2_VISUAL_MANIFEST": str(manifest)})
            with self.assertRaisesRegex(ValueError, "review"):
                plan_visuals([Scene("s", "n", VisualSpec("test"))], root, AssetLibrary(), config, "documentary")

    def test_manim_manifest_invokes_renderer_and_registers_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "visuals.json"
            manifest.write_text(json.dumps({"s": {"type": "manim_wave", "reviewed": True}}))
            config = V2Config.from_env({"PV2_VISUAL_MANIFEST": str(manifest)})
            def render(cmd, timeout, env):
                self.assertEqual(env["PV2_TARGET_FRAMES"], "180")
                self.assertIn("manim", cmd)
                output = Path(cmd[cmd.index("--media_dir") + 1]) / "videos" / "WaveIllustration.mp4"
                output.parent.mkdir(parents=True)
                output.write_bytes(b"video")
            with patch("src.production_v2.ffmpeg_io.run", side_effect=render):
                assets = plan_visuals([Scene("s", "n", VisualSpec("wave", "animation"))], root, AssetLibrary(), config, "physics_short")
            self.assertEqual(assets[0].record.media_type, "video")
            self.assertTrue(assets[0].record.synthetic)

    def test_blender_orbit_renders_frames_and_registers_video(self):
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "visuals.json"
            manifest.write_text(json.dumps({"s": {"type": "blender_orbit", "reviewed": True}}))
            config = V2Config.from_env({"PV2_VISUAL_MANIFEST": str(manifest)})
            config.rules["physics_short"] = replace(config.rules["physics_short"], fps=1)
            def render(cmd, timeout):
                if "--background" in cmd:
                    prefix = Path(cmd[cmd.index("--output") + 1])
                    self.assertEqual(cmd[cmd.index("--frames") + 1], "6")
                    for i in range(1, 7):
                        prefix.with_name(prefix.name + f"{i:04d}.png").write_bytes(b"frame")
                else:
                    Path(cmd[-1]).write_bytes(b"video")
            with patch("src.production_v2.ffmpeg_io.run", side_effect=render) as run_mock, \
                 patch("src.production_v2.ffmpeg_io.resolve_ffmpeg", return_value="ffmpeg"):
                assets = plan_visuals([Scene("s", "n", VisualSpec("orbit", "animation"))], root, AssetLibrary(), config, "physics_short")
            blender_command = run_mock.call_args_list[0].args[0]
            self.assertIn("--scene-kind", blender_command)
            self.assertIn("blender_orbit", blender_command)
            self.assertEqual(assets[0].record.media_type, "video")
            self.assertIn("not to scale", assets[0].record.restrictions)
            self.assertFalse(list(assets[0].image_path.parent.glob("frame_*.png")))

    def test_blender_missing_frames_fails_closed(self):
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "visuals.json"
            manifest.write_text(json.dumps({"s": {"type": "blender_orbit", "reviewed": True}}))
            config = V2Config.from_env({"PV2_VISUAL_MANIFEST": str(manifest)})
            config.rules["physics_short"] = replace(config.rules["physics_short"], fps=1)
            with patch("src.production_v2.ffmpeg_io.run"), \
                 patch("src.production_v2.ffmpeg_io.resolve_ffmpeg", return_value="ffmpeg"):
                with self.assertRaisesRegex(ValueError, "every expected"):
                    plan_visuals([Scene("s", "n", VisualSpec("orbit", "diagram"))], root, AssetLibrary(), config, "physics_short")

    def test_blender_cannot_be_selected_for_unrelated_scene_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "visuals.json"
            manifest.write_text(json.dumps({"s": {"type": "blender_orbit", "reviewed": True}}))
            config = V2Config.from_env({"PV2_VISUAL_MANIFEST": str(manifest)})
            with self.assertRaisesRegex(ValueError, "only allowed"):
                plan_visuals([Scene("s", "n", VisualSpec("title", "illustrative"))], root, AssetLibrary(), config, "documentary")

    def test_video_uses_looping_video_input_not_image_loop(self):
        cmd = _segment_command("ffmpeg", Path("asset.webm"), Path("speech.wav"), Path("out.mp4"), 3, 1080, 1920, 30, is_video=True)
        self.assertIn("-stream_loop", cmd)
        self.assertNotIn("-loop", cmd)


if __name__ == "__main__":
    unittest.main()

class AutomaticSelectionTests(unittest.TestCase):
    def test_auto_selects_only_explicit_supported_concepts(self):
        from src.production_v2.visuals import choose_visuals
        config = V2Config.from_env({"PV2_ANIMATION_MODE": "auto_strict"})
        scenes = [
            Scene("s1", "A sinusoidal wave illustrates oscillation.", VisualSpec("x", "animation")),
            Scene("s2", "A circular orbit is an idealization.", VisualSpec("y", "map")),
            Scene("s3", "Projectile motion follows a parabolic path.", VisualSpec("z", "diagram")),
            Scene("s4", "Vector addition combines two forces.", VisualSpec("v", "diagram")),
            Scene("s5", "The solar system has planets orbiting the Sun.", VisualSpec("solar", "animation")),
            Scene("s6", "An atom contains electrons orbiting the nucleus.", VisualSpec("atom", "diagram")),
            Scene("s7", "The Earth-Moon system has a stable orbital relationship.", VisualSpec("moon", "animation")),
            Scene("s8", "The rotating Earth globe illustrates global geography.", VisualSpec("globe", "map")),
            Scene("s9", "A volcanic eruption releases magma from the magma chamber.", VisualSpec("volcano", "animation")),
            Scene("s10", "The satellite orbit carries a spacecraft around Earth.", VisualSpec("satellite", "diagram")),
            Scene("s11", "Wind turbine blades rotate as the rotor turns.", VisualSpec("turbine", "animation")),
            Scene("s12", "Calculus uses the derivative of a function and the integral of its area.", VisualSpec("calculus", "diagram")),
            Scene("s13", "Electric field lines show the direction of the force.", VisualSpec("field", "diagram")),
            Scene("s14", "A Fourier series reconstructs a signal from harmonic components.", VisualSpec("fourier", "animation")),
            Scene("s15", "A neural network has input, hidden and output layers.", VisualSpec("network", "diagram")),
            Scene("intro", "An opening", VisualSpec("title", "illustrative")),
        ]
        choices = choose_visuals(scenes, config)
        expected = ["manim_wave", "blender_orbit", "manim_projectile", "manim_vectors",
                    "blender_solar_system", "blender_atom", "blender_earth_moon",
                    "blender_earth_globe", "blender_volcano", "blender_satellite", "blender_turbine",
                    "manim_calculus", "manim_field_lines", "manim_fourier", "manim_neural_network"]
        self.assertEqual([choices[f"s{i}"]["type"] for i in range(1, 16)], expected)
        self.assertTrue(all(choices[f"s{i}"]["automatic"] for i in range(1, 16)))
        self.assertNotIn("intro", choices)

    def test_unsupported_negated_and_ambiguous_claims_fail_closed(self):
        from src.production_v2.visuals import choose_visuals
        config = V2Config.from_env({"PV2_ANIMATION_MODE": "auto_strict"})
        for text in ["A force is a vector.", "This is not a sinusoidal wave.",
                     "A sinusoidal wave and a circular orbit are different."]:
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "unsupported or ambiguous"):
                choose_visuals([Scene("s", text, VisualSpec("x", "animation"))], config)

    def test_manifest_cannot_forge_automatic_selection(self):
        from src.production_v2.visuals import choose_visuals
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps({"s": {"type": "manim_wave", "reviewed": True, "automatic": True}}))
            config = V2Config.from_env({"PV2_VISUAL_MANIFEST": str(path)})
            with self.assertRaisesRegex(ValueError, "review"):
                choose_visuals([Scene("s", "n", VisualSpec("x", "diagram"))], config)

    def test_default_mode_never_auto_selects(self):
        from src.production_v2.visuals import choose_visuals
        config = V2Config.from_env({})
        self.assertEqual(choose_visuals([Scene("s", "A sinusoidal wave", VisualSpec("x", "animation"))], config), {})
