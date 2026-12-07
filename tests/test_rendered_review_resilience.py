"""A publisher that refuses the release runner must not abort the whole rendered review.

Run 47821316516 (automatic private release, build 47817243073) was blocked with
"Source returned HTTP 403": one source page could not be fetched, so
``review_render`` raised before reviewing anything and the receipt carried only an
error. These tests pin the resilient behaviour: unreadable pages are recorded as
unverifiable, the remaining dimensions are still reviewed, and the dimensions that
depend on those pages (facts for a source, assets for a rights page) stay unpassed so
an unattended release is still refused.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import rendered_release_review as reviewer
from core import review_contract as contract
from core import review_packaging as packaging
from tests.review_package_fixture import fake_media, make_package


QUOTE = "The port opened its first railway terminal in 1975."
NOTE = "Reviewed the rendered clip, including the words spoken over it."


def _ask(clip, data):
    return {
        "scenes": {scene["scene_id"]: {**{name: {"status": "PASS", "observation": NOTE}
                                         for name in reviewer.CHECKS}}
                   for scene in data["scenes"]},
        "claims": {},
    }


def _render(command, **kwargs):
    Path(command[-1]).write_bytes(b"review clip")


def pixabay_asset():
    """A source asset as the build records a Pixabay still, with its captured record."""
    provenance, rights = packaging.describe_asset({
        "provider": "Pixabay", "asset_type": "stock_image",
        "page_url": "https://pixabay.com/photos/engineer-broadcast-4922416/",
        "licence": "Pixabay Content License",
        "licence_url": "https://pixabay.com/service/license-summary/",
        "creator": "ann", "date_accessed": "2026-12-07",
        "attribution_text": "Engineer by ann — Pixabay Content License",
    })
    return {"asset_type": "image", "provenance": provenance, "rights": rights}


class _Base(unittest.TestCase):
    mode = "shortform"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.package = self.root / "package"
        self.research = {
            "sources": [
                {"source_id": "S1", "url": "https://example.org/one",
                 "published_at": "2026-12-07T00:00:00Z"},
                {"source_id": "S2", "url": "https://example.org/two",
                 "published_at": "2026-12-07T00:00:00Z"},
            ],
            "claims": [],
        }
        make_package(self.package, mode=self.mode, research=self.research)

    def review(self, fetch):
        with (patch.object(reviewer.contract, "probe_video", return_value={"duration_seconds": 4}),
              patch.object(reviewer.subprocess, "run", side_effect=_render)):
            return reviewer.review_render(self.package, self.root / "receipt.json",
                                          ask=_ask, fetch=fetch)


class RenderedReviewResilienceTests(_Base):
    def test_a_refused_source_is_recorded_and_the_rest_is_still_reviewed(self):
        def fetch(url):
            if url.endswith("/one"):
                raise OSError("Source returned HTTP 403")
            return {"text": QUOTE}

        receipt = self.review(fetch)

        self.assertNotIn("error", receipt)
        self.assertEqual(receipt["unverifiable_sources"], {"S1": "Source returned HTTP 403"})
        self.assertNotIn("facts", receipt["passed"])
        # The dimensions that do not depend on the unreadable page were still reviewed.
        for name in ("audio", "captions", "assets"):
            self.assertIn(name, receipt["passed"])
        # facts never passes without a verified quote, so semantic is withheld with it.
        self.assertNotIn("semantic", receipt["passed"])

    def test_a_refused_rights_page_withholds_only_the_asset_review(self):
        def fetch(url):
            if "nasa.gov" in url:
                raise OSError("Source returned HTTP 403")
            return {"text": QUOTE}

        receipt = self.review(fetch)

        self.assertNotIn("error", receipt)
        self.assertTrue(receipt["unverifiable_rights_pages"])
        self.assertNotIn("assets", receipt["passed"])
        self.assertIn("audio", receipt["passed"])
        self.assertIn("captions", receipt["passed"])

    def test_a_readable_package_still_reviews_every_dimension(self):
        receipt = self.review(lambda url: {"text": QUOTE})

        self.assertNotIn("error", receipt)
        self.assertNotIn("unverifiable_sources", receipt)
        self.assertIn("audio", receipt["passed"])
        self.assertIn("captions", receipt["passed"])


class CapturedProviderEvidenceTests(_Base):
    """Decision (owner): a hashed build-time provider record may stand in for a refused page."""

    def setUp(self):
        super().setUp()
        self.package = self.root / "pixabay"
        make_package(self.package, mode=self.mode, research=self.research,
                     assets=[pixabay_asset(), pixabay_asset()])

    def test_a_refused_page_settles_from_the_hashed_provider_record(self):
        receipt = self.review(lambda url: (_ for _ in ()).throw(OSError("Source returned HTTP 403")))

        self.assertNotIn("error", receipt)
        self.assertNotIn("unverifiable_rights_pages", receipt)
        self.assertIn("assets", receipt["passed"])
        captured = receipt["captured_rights_pages"]
        self.assertEqual(set(captured), {"https://pixabay.com/photos/engineer-broadcast-4922416/",
                                         "https://pixabay.com/service/license-summary/"})
        self.assertEqual({item["provider"] for item in captured.values()}, {"Pixabay"})
        self.assertTrue(all(len(item["record_sha256"]) == 64 for item in captured.values()))

    def test_the_release_report_names_the_pages_settled_from_captured_records(self):
        receipt = self.review(lambda url: (_ for _ in ()).throw(OSError("Source returned HTTP 403")))

        with fake_media("shortform"):
            report = contract.evaluate_release(self.package, automated=True, rendered_review=receipt)

        check = next(item for item in report["checks"] if item["name"] == "automated review")
        self.assertIn("hashed build-time provider records", check["detail"])
        self.assertIn("Pixabay", check["detail"])
        self.assertEqual(len(check["captured_rights_pages"]), 2)

    def test_a_live_page_still_wins_and_nothing_is_captured(self):
        receipt = self.review(lambda url: {"text": QUOTE})

        self.assertIn("assets", receipt["passed"])
        self.assertNotIn("captured_rights_pages", receipt)
        self.assertNotIn("unverifiable_rights_pages", receipt)

    def _tampered_manifest(self):
        manifest_path = self.package / "production_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for scene in manifest["scenes"]:
            for asset in scene["assets"]:
                asset["rights"]["captured_evidence"]["page_url"] = "https://pixabay.com/photos/elsewhere/"
        return manifest

    def test_an_edited_record_cannot_even_be_read_as_a_package(self):
        manifest_path = self.package / "production_manifest.json"
        manifest_path.write_text(json.dumps(self._tampered_manifest()), encoding="utf-8")

        receipt = self.review(lambda url: {"text": QUOTE})

        # The fingerprint no longer matches, so the package is rejected before review.
        self.assertIn("identity", receipt["error"])
        self.assertEqual(receipt.get("passed", []), [])

    def test_a_tampered_record_keeps_the_asset_open_even_when_the_page_is_refused(self):
        tampered = self._tampered_manifest()
        # Simulate a reader that did not re-check the fingerprint: the record is still refused,
        # because it no longer matches its own digest.
        with patch.object(reviewer.contract, "read_manifest", return_value=tampered), \
                patch.object(reviewer.contract, "manifest_structure_problems", return_value=[]):
            receipt = self.review(lambda url: (_ for _ in ()).throw(OSError("Source returned HTTP 403")))

        self.assertNotIn("assets", receipt["passed"])
        self.assertTrue(receipt["unverifiable_rights_pages"])
        self.assertIn("digest", " ".join(receipt["unverifiable_rights_pages"].values()))
        self.assertNotIn("captured_rights_pages", receipt)


class DailyNewsEligibilityIsAResultNotACrashTests(_Base):
    mode = "daily_news"

    def test_ineligible_sources_are_recorded_without_aborting_the_review(self):
        # Sources without publication dates cannot satisfy the freshness rules, so the
        # tier verification reports "ok": false. That must be a recorded refusal, not an
        # exception that wipes out the whole review.
        receipt = self.review(lambda url: {"text": QUOTE})

        self.assertNotIn("error", receipt)
        self.assertFalse(receipt["source_tier_verification"]["ok"])
        self.assertNotIn("facts", receipt["passed"])
        self.assertIn("captions", receipt["passed"])


if __name__ == "__main__":
    unittest.main()
