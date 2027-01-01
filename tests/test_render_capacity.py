"""Mission 04: capacity planning must be honest about what a host can actually run."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.render_capacity import (LOW_CORES, MODERATE_CORES, TIERS, _binary_version,
                                 _python_engine_ready, blender_python_block, detect,
                                 quality_plan, tier_for)


class TierDecisionTests(unittest.TestCase):
    def test_plan_shape_is_complete_json_safe_and_deterministic(self):
        first = quality_plan()
        second = quality_plan()
        self.assertEqual(first["tier"], second["tier"])
        for key in ("tier", "x264_preset", "blender_cycles_samples", "manim_quality_flag",
                    "parallel_workers", "render_scale", "reasons", "facts"):
            self.assertIn(key, first)
        json.dumps(first, allow_nan=False)

    def test_small_hosts_get_the_low_tier(self):
        tier, reasons = tier_for({"cores": 2, "memory_available_gb": 3.5, "hardware_encoder": "libx264"})
        self.assertEqual(tier, "low")
        self.assertTrue(any("2 usable core" in row for row in reasons))

    def test_tier_rises_monotonically_with_capacity(self):
        small = tier_for({"cores": 2, "memory_available_gb": 2.0, "hardware_encoder": "libx264"})[0]
        middle = tier_for({"cores": 6, "memory_available_gb": 20.0, "hardware_encoder": "libx264"})[0]
        big = tier_for({"cores": 32, "memory_available_gb": 64.0, "hardware_encoder": "libx264"})[0]
        self.assertLess(TIERS[small]["blender_cycles_samples"],
                        TIERS[middle]["blender_cycles_samples"])
        self.assertLess(TIERS[middle]["blender_cycles_samples"],
                        TIERS[big]["blender_cycles_samples"])
        self.assertEqual(big, "high")

    def test_unknown_facts_never_claim_headroom(self):
        # Missing data must not become permission: a host whose memory cannot be read is not
        # therefore a big host, which is precisely how a long-form render gets OOM-killed.
        tier, reasons = tier_for({"cores": None, "memory_available_gb": None, "hardware_encoder": "libx264"})
        self.assertEqual(tier, "low")
        self.assertTrue(any("could not be determined" in row for row in reasons))
        tier, reasons = tier_for({"cores": 32, "memory_available_gb": None, "hardware_encoder": "libx264"})
        self.assertNotEqual(tier, "high")
        self.assertTrue(any("available memory could not be read" in row for row in reasons))


class GeometryProtectionTests(unittest.TestCase):
    """Capacity may change cost, never the delivered picture, without an explicit opt-in."""

    def test_resolution_is_held_even_on_a_two_core_host(self):
        plan = quality_plan()
        self.assertEqual(plan["render_scale"], 1.0)
        if plan["tier"] == "low":
            self.assertTrue(any("STUDIO_ALLOW_QUALITY_SCALING" in row for row in plan["reasons"]))

    def test_scaling_requires_the_opt_in_and_says_so(self):
        with mock.patch.dict(os.environ, {"STUDIO_ALLOW_QUALITY_SCALING": "1"}):
            with mock.patch("src.render_capacity._usable_cores", return_value=2):
                plan = quality_plan()
        self.assertEqual(plan["quality_scaling_allowed"], True)
        self.assertEqual(plan["render_scale"], 0.75)
        self.assertFalse(any("resolution is held" in row for row in plan["reasons"]))

    def test_a_forced_tier_is_reported_and_a_bad_one_is_ignored(self):
        with mock.patch.dict(os.environ, {"STUDIO_RENDER_TIER": "high"}):
            plan = quality_plan()
        self.assertEqual(plan["tier"], "high")
        self.assertEqual(plan["blender_cycles_samples"], TIERS["high"]["blender_cycles_samples"])
        self.assertTrue(any("forced" in row for row in plan["reasons"]))
        with mock.patch.dict(os.environ, {"STUDIO_RENDER_TIER": "ludicrous"}):
            plan = quality_plan()
        self.assertNotEqual(plan["tier"], "ludicrous")
        self.assertTrue(any("not a known tier" in row for row in plan["reasons"]))


class EngineExecutionTests(unittest.TestCase):
    def test_importable_is_not_the_same_as_usable(self):
        # The sandbox case that motivated this: the cairosvg *package* resolves through
        # find_spec and then dies on import because libcairo is a system library a wheel
        # cannot supply. An installation-based report would promise SVG rasterisation here.
        self.assertTrue(_python_engine_ready("json"))
        self.assertFalse(_python_engine_ready("definitely_not_a_real_module_xyz"))
        with mock.patch.dict("sys.modules", {"fake_engine": None}):
            with mock.patch("builtins.__import__", side_effect=ImportError("libcairo-2 missing")):
                self.assertFalse(_python_engine_ready("fake_engine"))

    def test_binary_probe_returns_none_instead_of_raising_when_absent(self):
        self.assertIsNone(_binary_version(["definitely-not-a-binary-xyz", "--version"]))
        self.assertIsNone(_binary_version(["false"]))          # exit code != 0

    def test_detect_reports_gpu_absence_without_guessing(self):
        facts = detect()
        self.assertIsInstance(facts["gpu"]["dri_nodes"], list)
        self.assertIn(facts["blender_device"], {"CPU", "GPU", "unavailable"})
        self.assertEqual(facts["blender_device"], "unavailable") if not facts["engines"]["blender"] else None

    def test_probing_engines_when_nothing_is_installed_still_succeeds(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(
                os.environ, BLENDER_BINARY=str(Path(root) / "absent-blender")):
            facts = detect(probe_engines=True)
        self.assertIn("blender_version", facts["engines"])
        self.assertIsNone(facts["engines"]["blender_version"])
        self.assertFalse(facts["engines"]["blender"])
        self.assertEqual(facts["blender_device"], "unavailable")

    def test_configured_blender_probe_matches_actual_cli(self):
        command = [os.getenv("BLENDER_BINARY", "blender"), "--background", "--version"]
        expected = _binary_version(command)
        facts = detect(probe_engines=True)
        self.assertEqual(facts["engines"]["blender_version"], expected)

    def test_encoder_resolution_failure_does_not_break_the_plan(self):
        with mock.patch.dict("sys.modules", {"core.ffmpeg_utils": None}), \
             mock.patch("src.render_capacity._binary_version", return_value=None):
            plan = quality_plan()
        self.assertIn(plan["hardware_encoder"], {"libx264", "h264_qsv", "h264_vaapi"})


class BlenderEmbeddingTests(unittest.TestCase):
    def test_generated_block_never_asks_blender_for_an_unavailable_device(self):
        plan = dict(quality_plan(), blender_device="unavailable")
        block = blender_python_block(plan)
        self.assertIn("scene.cycles.device = 'CPU'", block)
        self.assertNotIn("unavailable", block)
        self.assertIn(f"scene.cycles.samples = {plan['blender_cycles_samples']}", block)

    def test_resolution_percentage_combines_capacity_and_scaling(self):
        plan = dict(quality_plan(), render_scale=0.75, blender_resolution_percentage=100)
        self.assertIn("scene.render.resolution_percentage = 75", blender_python_block(plan))


if __name__ == "__main__":
    unittest.main()
