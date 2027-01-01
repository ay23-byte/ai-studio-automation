from unittest import TestCase
from unittest.mock import patch

from core.health import run_health_check


class DoctorServices(TestCase):
    def check_row(self):
        return next(c for c in run_health_check()["checks"] if c["check"] == "service policy")

    @patch.dict("os.environ", STUDIO_EXECUTION_PROFILES="invalid-sensitive-value")
    def test_invalid_profile_redacted(self):
        row = self.check_row()
        self.assertEqual(row["status"], "FAIL")
        self.assertNotIn("sensitive", str(row))

    @patch("core.service_registry.load_registry", side_effect=ValueError("private detail"))
    def test_malformed_registry(self, load):
        row = self.check_row()
        load.assert_called_once()
        self.assertEqual(row["status"], "FAIL")
        self.assertNotIn("private detail", str(row))

    @patch.dict("os.environ", STUDIO_EXECUTION_PROFILES="LOCAL_CPU")
    def test_valid_profile(self):
        row = self.check_row()
        self.assertEqual(row["status"], "PASS")
        self.assertIn("LOCAL_CPU", row["detail"])
