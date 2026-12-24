"""Approved service registry: validation rules and the shipped seed file."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from core import service_registry as sr
from core import seo_signals

SEED = sr.REGISTRY_PATH
KNOWN = {s.provider_id for s in seo_signals.build_seo_registry().all()} | {"higgsfield-image", "higgsfield-video"}


def _entry(**overrides):
    entry = {
        "service_id": "example-svc", "display_name": "Example", "provider_ids": ["higgsfield-image"],
        "base_url": "https://api.example.com", "auth_env": ["EXAMPLE_API_KEY"], "cost_class": "free",
        "terms_url": "https://example.com/terms", "terms_reviewed_on": "2026-12-01",
        "permitted_use": "documented_public_api", "enabled_by_default": False,
    }
    entry.update(overrides)
    return entry


class ValidateEntryTests(unittest.TestCase):
    def test_well_formed_entry_has_no_problems(self):
        self.assertEqual(sr.validate_entry(_entry(), KNOWN), [])

    def test_missing_field_is_reported(self):
        entry = _entry()
        del entry["terms_url"]
        self.assertTrue(sr.validate_entry(entry))

    def test_unknown_provider_is_rejected(self):
        self.assertTrue(sr.validate_entry(_entry(provider_ids=["ghost"]), KNOWN))

    def test_credential_value_in_auth_env_is_rejected(self):
        self.assertTrue(sr.validate_entry(_entry(auth_env=["sk-live-abc123"])))

    def test_plain_http_endpoint_is_rejected(self):
        self.assertTrue(sr.validate_entry(_entry(base_url="http://api.example.com")))

    def test_bad_permitted_use_and_date_are_rejected(self):
        self.assertTrue(sr.validate_entry(_entry(permitted_use="scrape_everything")))
        self.assertTrue(sr.validate_entry(_entry(terms_reviewed_on="yesterday")))

    def test_paid_service_cannot_be_enabled_by_default(self):
        problems = sr.validate_entry(_entry(cost_class="paid_metered", enabled_by_default=True))
        self.assertTrue(problems)

    def test_unverified_terms_or_endpoint_cannot_be_enabled_by_default(self):
        self.assertTrue(sr.validate_entry(_entry(enabled_by_default=True, terms_url=None)))
        self.assertTrue(sr.validate_entry(_entry(enabled_by_default=True, base_url=None)))

    def test_verified_free_service_may_be_enabled(self):
        self.assertEqual(sr.validate_entry(_entry(enabled_by_default=True)), [])


class BlockerTests(unittest.TestCase):
    def test_paid_unverified_service_lists_every_blocker(self):
        blockers = sr.enablement_blockers(_entry(cost_class="paid_metered", terms_url=None, base_url=None))
        self.assertEqual(len(blockers), 3)

    def test_verified_free_service_has_no_blockers(self):
        self.assertEqual(sr.enablement_blockers(_entry()), [])


class SeedFileTests(unittest.TestCase):
    def test_seed_file_loads_and_validates(self):
        services = sr.load_registry(SEED, known_provider_ids=KNOWN)
        self.assertEqual({s["service_id"] for s in services}, {"dataforseo", "openhiggsfield"})

    def test_no_seed_service_is_enabled_by_default(self):
        for entry in sr.load_registry(SEED, known_provider_ids=KNOWN):
            self.assertFalse(entry["enabled_by_default"], entry["service_id"])

    def test_seed_paid_services_report_authorization_blocker(self):
        for entry in sr.load_registry(SEED, known_provider_ids=KNOWN):
            self.assertIn("paid service: requires explicit authorization", sr.enablement_blockers(entry))

    def test_seed_file_contains_no_credential_values(self):
        text = Path(SEED).read_text(encoding="utf-8")
        for marker in ("sk-", "Key ", "Bearer "):
            self.assertNotIn(marker, text)
        self.assertIsNone(re.search(r"://[^/\s\"]+@", text))

    def test_loader_reports_duplicates_and_bad_entries_together(self):
        data = {"services": [_entry(), _entry(), _entry(service_id="BAD ID")]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                sr.load_registry(path)
        self.assertIn("duplicate", str(ctx.exception))
        self.assertIn("service_id must be", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
