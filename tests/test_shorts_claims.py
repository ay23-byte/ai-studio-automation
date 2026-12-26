"""Shorts claim-contract tests: structural traceability, fail-closed."""
import json
import tempfile
import unittest
from pathlib import Path

from core.shorts_claims import (
    MAX_CLAIMS,
    ShortsClaimError,
    claim_report,
    validate_shorts_claims,
    write_claim_report,
)


def _script(claims=None, sources=None, scenes=None):
    return {
        "sources": sources if sources is not None else [
            {"source_id": "S1", "title": "ISRO mission page", "publisher": "ISRO",
             "url": "https://www.isro.gov.in/mission", "supports": "landing"}],
        "claims": claims if claims is not None else [
            {"claim_id": "C1", "claim_type": "fact",
             "text": "India landed a spacecraft near the lunar south pole in 2023",
             "source_ids": ["S1"], "evidence": "ISRO mission page title"},
            {"claim_id": "C2", "claim_type": "analysis",
             "text": "This changes the economics of lunar missions",
             "source_ids": [], "evidence": "unverified"}],
        "scenes": scenes if scenes is not None else [
            {"say": "India landed near the south pole in 2023", "claim_refs": ["C1"]},
            {"say": "It changes the economics", "claim_refs": ["C2"]}],
    }


class ShortsClaimsValidationTests(unittest.TestCase):
    def test_valid_script_passes_and_normalizes(self):
        normalized = validate_shorts_claims(_script())
        self.assertEqual(len(normalized), 2)
        self.assertEqual(normalized[0]["verification"], "cited_traceable")
        self.assertEqual(normalized[1]["verification"], "explicitly_unverified")

    def test_dangling_scene_claim_ref_fails_closed(self):
        script = _script(scenes=[{"say": "x", "claim_refs": ["C9"]}])
        with self.assertRaises(ShortsClaimError):
            validate_shorts_claims(script)

    def test_unknown_source_id_fails_closed(self):
        claims = [{"claim_id": "C1", "claim_type": "fact", "text": "A factual narration line",
                   "source_ids": ["S7"], "evidence": "quote"}]
        with self.assertRaises(ShortsClaimError):
            validate_shorts_claims(_script(claims=claims))

    def test_cited_claim_without_evidence_fails_closed(self):
        claims = [{"claim_id": "C1", "claim_type": "fact", "text": "A factual narration line",
                   "source_ids": ["S1"]}]
        with self.assertRaises(ShortsClaimError):
            validate_shorts_claims(_script(claims=claims))

    def test_claim_type_whitelist(self):
        claims = [{"claim_id": "C1", "claim_type": "vibes", "text": "A factual narration line",
                   "source_ids": [], "evidence": "unverified"}]
        with self.assertRaises(ShortsClaimError):
            validate_shorts_claims(_script(claims=claims))

    def test_duplicate_claim_id_fails_closed(self):
        claims = [
            {"claim_id": "C1", "claim_type": "fact", "text": "One factual narration line",
             "source_ids": [], "evidence": "unverified"},
            {"claim_id": "C1", "claim_type": "fact", "text": "Another narration claim here",
             "source_ids": [], "evidence": "unverified"},
        ]
        with self.assertRaises(ShortsClaimError):
            validate_shorts_claims(_script(claims=claims))

    def test_claim_cap_enforced(self):
        claims = [{"claim_id": f"C{i}", "claim_type": "analysis", "text": f"Claim number {i} text",
                   "source_ids": [], "evidence": "unverified"} for i in range(1, MAX_CLAIMS + 2)]
        with self.assertRaises(ShortsClaimError):
            validate_shorts_claims(_script(claims=claims))

    def test_script_without_claims_is_allowed(self):
        normalized = validate_shorts_claims(_script(claims=[], scenes=[{"say": "hello there"}]))
        self.assertEqual(normalized, [])


class ShortsClaimReportTests(unittest.TestCase):
    def test_report_schema_and_honest_counts(self):
        report = claim_report(_script())
        self.assertEqual(report["schema"], "studio.shorts_claim_report.v1")
        self.assertEqual(report["method"], "structural_traceability_v1")
        self.assertEqual(report["claim_count"], 2)
        self.assertEqual(report["linked_claim_count"], 2)
        self.assertEqual(report["explicitly_unverified_claim_count"], 1)
        self.assertIn("Passage-level corroboration", report.get("notice", ""))

    def test_report_counts_scene_linked_claims_only(self):
        report = claim_report(_script(scenes=[{"say": "one", "claim_refs": ["C1"]},
                                              {"say": "two"}]))
        self.assertEqual(report["claim_count"], 2)
        self.assertEqual(report["linked_claim_count"], 1)

    def test_write_claim_report_persists_json(self):
        with tempfile.TemporaryDirectory() as td:
            report = write_claim_report(td, _script())
            self.assertEqual(report["schema"], "studio.shorts_claim_report.v1")
            written = Path(td) / "claim_report.json"
            self.assertTrue(written.is_file())
            data = json.loads(written.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], "studio.shorts_claim_report.v1")


if __name__ == "__main__":
    unittest.main()
