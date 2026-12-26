"""Tests for the upstream-repository capability report (health + routing contract)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import local_capabilities
from core.provider_runtime import KINDS, PAID_COST_CLASSES


class LocalCapabilityReportTests(unittest.TestCase):
    def test_all_four_selected_repositories_are_reported(self):
        with patch.dict(os.environ, {}, clear=True):
            items = local_capabilities.capabilities()
        self.assertEqual(
            set(items),
            {"docuframe", "sadtalker", "openvino-ltx", "openhiggsfield"})
        for name, entry in items.items():
            self.assertIn(entry["spec"].kind, KINDS, name)
            self.assertTrue(entry["repository"].startswith("https://github.com/"), name)
            self.assertIn("reason", entry)
            self.assertTrue(entry["config_env_names"], name)

    def test_paid_capability_is_never_enabled_by_default(self):
        with patch.dict(os.environ, {"HF_API_BASE_URL": "https://api.example.org",
                                     "HIGGSFIELD_API_KEY": "id:secret"}, clear=True):
            items = local_capabilities.capabilities()
        entry = items["openhiggsfield"]
        self.assertEqual(entry["spec"].cost_class, "paid_metered")
        self.assertIn(entry["spec"].cost_class, PAID_COST_CLASSES)
        self.assertTrue(entry["available"], "configured credentials make it routable")
        self.assertFalse(entry["enabled"], "paid generation stays disabled without explicit authorization")

    def test_sadtalker_reports_each_provisioning_gap_separately(self):
        with patch.dict(os.environ, {"SADTALKER_DIR": "/nonexistent/sadtalker"}, clear=True):
            missing_repo = local_capabilities.capabilities()["sadtalker"]
        self.assertFalse(missing_repo["available"])
        self.assertIn("SADTALKER_DIR", missing_repo["reason"])
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SADTALKER_DIR": tmp}, clear=True):
            (Path(tmp) / "inference.py").write_text("# stub\n")
            missing_weights = local_capabilities.capabilities()["sadtalker"]
        self.assertFalse(missing_weights["available"])
        self.assertIn("checkpoints missing", missing_weights["reason"])
        self.assertIn("SadTalker_V0.0.2_256.safetensors", missing_weights["reason"])

    def test_openvino_requires_model_dir_and_runtime(self):
        with patch.dict(os.environ, {}, clear=True):
            unconfigured = local_capabilities.capabilities()["openvino-ltx"]
        self.assertFalse(unconfigured["available"])
        self.assertIn("OPENVINO_LTX_MODEL_DIR", unconfigured["reason"])

    def test_report_is_json_serializable_with_spec_fields(self):
        with patch.dict(os.environ, {}, clear=True):
            payload = local_capabilities.report()
        self.assertEqual(payload["schema"], "studio.local_capabilities.v1")
        docuframe = payload["capabilities"]["docuframe"]
        for field in ("provider_id", "kind", "version", "cost_class", "hardware",
                      "available", "enabled", "reason", "config_env_names"):
            self.assertIn(field, docuframe)
        self.assertEqual(docuframe["cost_class"], "local")
        self.assertEqual(docuframe["provider_id"], "docuframe")


if __name__ == "__main__":
    unittest.main()
