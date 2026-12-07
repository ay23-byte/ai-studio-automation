"""A captured provider record is evidence only inside one exact, hashed policy.

Decision (owner, 2026-12): an unattended release may accept licence evidence the build
captured and hashed, for providers whose licence pages refuse CI runners. These tests pin
how narrow that is, because widening it silently would weaken the rights gate.
"""
import unittest

from core import licence_evidence as evidence
from core.review_packaging import describe_asset


def pixabay_metadata(**overrides):
    metadata = {
        "provider": "Pixabay",
        "asset_type": "stock_image",
        "page_url": "https://pixabay.com/photos/engineer-broadcast-4922416/",
        "licence": "Pixabay Content License",
        "licence_url": "https://pixabay.com/service/license-summary/",
        "creator": "ann",
        "date_accessed": "2026-12-07",
        "attribution_text": "Engineer by ann — Pixabay Content License",
    }
    metadata.update(overrides)
    return metadata


class CaptureTests(unittest.TestCase):
    def test_a_matching_provider_record_is_captured_and_verifies(self):
        record = evidence.capture(pixabay_metadata())
        self.assertEqual(record["policy"], evidence.POLICY_VERSION)
        self.assertEqual(record["page_url"], pixabay_metadata()["page_url"])
        usable, reason = evidence.verify(record, url=pixabay_metadata()["page_url"])
        self.assertTrue(usable, reason)

    def test_no_record_for_providers_without_a_policy(self):
        self.assertIsNone(evidence.capture(pixabay_metadata(provider="Unsplash")))

    def test_no_record_when_the_licence_page_is_not_the_policy_page(self):
        self.assertIsNone(evidence.capture(pixabay_metadata(licence_url="https://example.org/licence")))

    def test_no_record_for_a_search_results_page(self):
        self.assertIsNone(evidence.capture(
            pixabay_metadata(page_url="https://pixabay.com/images/search/engineer/")))

    def test_no_record_without_an_access_date(self):
        self.assertIsNone(evidence.capture(pixabay_metadata(date_accessed="")))

    def test_the_package_captures_the_record_from_the_build_metadata(self):
        provenance, rights = describe_asset(pixabay_metadata())
        self.assertEqual(provenance["origin"], "source")
        record = rights.get("captured_evidence")
        self.assertIsNotNone(record)
        self.assertTrue(evidence.verify(record, url=provenance["source_url"])[0])

    def test_an_ai_asset_has_no_captured_rights_record(self):
        _, rights = describe_asset({"provider": "Pollinations", "ai_generated": True, "prompt": "a hill"})
        self.assertNotIn("captured_evidence", rights)


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.record = evidence.capture(pixabay_metadata())

    def test_an_edited_record_is_rejected(self):
        tampered = {**self.record, "page_url": "https://pixabay.com/photos/somewhere-else/"}
        usable, reason = evidence.verify(tampered)
        self.assertFalse(usable)
        self.assertIn("digest", reason)

    def test_a_record_for_another_page_is_rejected(self):
        usable, reason = evidence.verify(self.record, url="https://pixabay.com/photos/other-1/")
        self.assertFalse(usable)
        self.assertIn("does not cover", reason)

    def test_a_record_with_another_licence_page_is_rejected(self):
        tampered = dict(self.record, terms_url="https://pixabay.com/service/terms/")
        self.assertFalse(evidence.verify(tampered)[0])

    def test_an_unknown_policy_is_rejected(self):
        self.assertFalse(evidence.verify(dict(self.record, policy="anything/9"))[0])

    def test_missing_or_foreign_records_are_rejected(self):
        self.assertFalse(evidence.verify(None)[0])
        self.assertFalse(evidence.verify({})[0])
        self.assertFalse(evidence.verify({"policy": evidence.POLICY_VERSION})[0])

    def test_summary_text_names_the_provider_and_dates_the_record(self):
        text = evidence.summary_text(self.record)
        self.assertIn("Pixabay", text)
        self.assertIn("2026-12-07", text)


if __name__ == "__main__":
    unittest.main()
