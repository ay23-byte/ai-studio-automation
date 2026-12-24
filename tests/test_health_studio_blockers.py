"""Regression tests for studio blocker taxonomy diagnostics in core/health.py (§22)."""
import unittest
from unittest.mock import patch

from core import health


class HealthStudioBlockersTests(unittest.TestCase):
    def test_reports_optional_animation_engines_encoder_and_registry(self):
        report = health.run_health_check()
        by_name = {c["check"]: c for c in report["checks"]}
        for required in (
            "video encoder",
            "animation:manim",
            "animation:blender",
            "animation:docuframe",
            "animation:remotion",
            "animation:cairosvg",
            "animation registry",
        ):
            self.assertIn(required, by_name, f"missing doctor check: {required}")
        self.assertIn("36 capabilities", by_name["animation registry"]["detail"])

    def test_blocker_class_present_when_optional_engine_missing_and_clears_when_found(self):
        def fake_which(name):
            if name == "manim":
                return "/usr/local/bin/manim"
            if name in ("blender", "docuframe"):
                return None
            return f"/usr/bin/{name}"

        with patch("core.health.shutil.which", side_effect=fake_which):
            report = health.run_health_check()
        by_name = {c["check"]: c for c in report["checks"]}
        self.assertEqual(by_name["animation:manim"]["status"], "PASS")
        self.assertEqual(by_name["animation:blender"]["status"], "WARN")
        self.assertEqual(by_name["animation:blender"]["blocker_class"], "infrastructure_limitation")
        self.assertEqual(by_name["animation:docuframe"]["status"], "WARN")
        self.assertEqual(by_name["animation:docuframe"]["blocker_class"], "dependency_defect")


if __name__ == "__main__":
    unittest.main()
