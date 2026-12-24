"""Regression tests for the 36-capability Animation Registry (§12 & §13)."""
from pathlib import Path
import unittest

from core.animation_registry import (
    ANIMATION_CAPABILITIES,
    CAPABILITIES_BY_ID,
    capability_summary,
    validate_animation_spec,
)

ROOT = Path(__file__).resolve().parents[1]


class AnimationRegistryTests(unittest.TestCase):
    def test_exactly_36_unique_capabilities_with_existing_renderers(self):
        self.assertEqual(len(ANIMATION_CAPABILITIES), 36)
        self.assertEqual(len(CAPABILITIES_BY_ID), 36)
        for row in ANIMATION_CAPABILITIES:
            renderer_path = ROOT / row["renderer"]
            self.assertTrue(renderer_path.is_file(), f"missing renderer for {row['id']}: {row['renderer']}")
            self.assertIn(row["status"], {"INTEGRATED", "IMPLEMENTED", "PARTIAL", "BLOCKED"})
            if row["status"] == "BLOCKED":
                self.assertTrue(row["blocker"], f"blocked capability {row['id']} must explain blocker")

    def test_valid_declarative_spec_passes(self):
        res = validate_animation_spec({
            "capability_id": "ANIM-07",
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "duration_seconds": 6.0,
            "payload": {"chart_spec": {"type": "bar", "series": []}, "source_label": "Example"},
            "elements": [{"id": "bar1", "keyframes": [{"t": 0.0, "easing": "ease_out"}]}],
        })
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["renderer"], "core/graphic_scenes.py")
        self.assertEqual(res["status"], "INTEGRATED")

    def test_rejects_executable_code_injection_and_out_of_bounds_specs(self):
        bad = validate_animation_spec({
            "capability_id": "ANIM-20",
            "width": 99999,
            "height": 1080,
            "fps": 30,
            "duration_seconds": 5.0,
            "payload": {"kind": "wave", "python_code": "import os; os.system('id')"},
        })
        self.assertFalse(bad["valid"])
        joined = " ".join(bad["errors"])
        self.assertIn("forbidden executable key", joined)
        self.assertIn("width", joined)

    def test_missing_required_payload_key_fails(self):
        res = validate_animation_spec({
            "capability_id": "ANIM-07",
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "duration_seconds": 5.0,
            "payload": {"chart_spec": {"type": "bar"}},
        })
        self.assertFalse(res["valid"])
        self.assertIn("source_label", " ".join(res["errors"]))

    def test_summary_counts_sum_to_36(self):
        summary = capability_summary()
        self.assertEqual(summary["total"], 36)
        self.assertEqual(sum(summary["by_status"].values()), 36)
        self.assertEqual(sum(summary["by_group"].values()), 36)


if __name__ == "__main__":
    unittest.main()
