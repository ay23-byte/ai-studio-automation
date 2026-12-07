"""A publisher that refuses the release runner must not abort the whole rendered review.

Run 47821316516 (automatic private release, build 47817243073) was blocked with
"Source returned HTTP 403": one source page could not be fetched, so
``review_render`` raised before reviewing anything and the receipt carried only an
error. These tests pin the resilient behaviour: unreadable pages are recorded as
unverifiable, the remaining dimensions are still reviewed, and the dimensions that
depend on those pages (facts for a source, assets for a rights page) stay unpassed so
an unattended release is still refused.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import rendered_release_review as reviewer
from tests.review_package_fixture import make_package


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
