"""The unattended release must not confuse "awaiting human review" with "broken".

Run 47821316516 failed red every day only because the automated review refused to
certify a package. ``scripts/release_blocked.py`` separates that legitimate refusal
from a real release failure so the workflow can report each truthfully.
"""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import release_blocked


def _report(**overrides):
    report = {
        "schema_version": 1,
        "allowed": False,
        "outcome": "blocked",
        "checks": [
            {"name": "package", "status": "PASS", "detail": "ok"},
            {"name": "artifact identity", "status": "PASS", "detail": "ok"},
            {"name": "automated review", "status": "BLOCKED",
             "detail": "qa/semantic.json is REVIEW. Automated release requires a definitive PASS."},
        ],
    }
    report.update(overrides)
    return report


class ReviewRefusalClassificationTests(unittest.TestCase):
    def test_a_review_refusal_is_not_a_failed_release(self):
        self.assertTrue(release_blocked.review_refused(_report()))

    def test_a_hard_failure_stays_a_failure(self):
        self.assertFalse(release_blocked.review_refused(_report(checks=[
            {"name": "package", "status": "BLOCKED",
             "detail": "Expected exactly one review package in the source artifacts, found 0."},
        ])))
        self.assertFalse(release_blocked.review_refused(_report(allowed=True, outcome="allowed")))
        self.assertFalse(release_blocked.review_refused({}))
        self.assertFalse(release_blocked.review_refused(None))

    def test_main_returns_zero_only_for_a_review_refusal(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            refused = Path(tmp) / "refused.json"
            refused.write_text(json.dumps(_report()), encoding="utf-8")
            broken = Path(tmp) / "broken.json"
            broken.write_text(json.dumps(_report(checks=[{
                "name": "package", "status": "BLOCKED", "detail": "no package"}])), encoding="utf-8")
            self.assertEqual(release_blocked.main(["--report", str(refused)]), 0)
            self.assertEqual(release_blocked.main(["--report", str(broken)]), 1)
            self.assertEqual(release_blocked.main(["--report", str(Path(tmp) / "missing.json")]), 2)


if __name__ == "__main__":
    unittest.main()
