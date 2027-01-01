"""Unit tests for source credibility, deduplication, contradiction, and freshness checks."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from core.research_verification import (
    assess_source_credibility,
    build_research_verification_report,
    check_news_freshness,
    deduplicate_sources,
    detect_numeric_contradictions,
)


class ResearchQualitySignalsTests(unittest.TestCase):
    def test_credibility_tiers(self):
        self.assertEqual(assess_source_credibility("https://www.nasa.gov/missions")["tier"], "primary_institutional")
        self.assertEqual(assess_source_credibility("https://arxiv.org/abs/2501.00001")["tier"], "primary_institutional")
        self.assertEqual(assess_source_credibility("https://www.reuters.com/world/item")["tier"], "established_reference")
        self.assertEqual(assess_source_credibility("https://randomblog.example/post")["tier"], "secondary_media")
        self.assertEqual(assess_source_credibility("not-a-url")["tier"], "unverified")

    def test_deduplicate_sources_keeps_highest_tier(self):
        sources = [
            {"source_id": "S1", "url": "https://nasa.gov/page/", "publisher": "Blog mirror"},
            {"source_id": "S2", "url": "https://nasa.gov/page", "publisher": "NASA"},
            {"source_id": "S3", "url": "https://reuters.com/story", "publisher": "Reuters"},
        ]
        deduped, dups = deduplicate_sources(sources)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(dups, ["https://nasa.gov/page"])

    def test_detect_numeric_contradictions_same_subject_and_year(self):
        claims = [
            {"claim_id": "C1", "text": "National industrial output grew 4.2% in 2023."},
            {"claim_id": "C2", "text": "National industrial output grew 7.8% in 2023."},
            {"claim_id": "C3", "text": "National industrial output grew 9.1% in 2021."},
        ]
        cands = detect_numeric_contradictions(claims)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["claim_ids"], ["C1", "C2"])

    def test_news_freshness_classifies_fresh_stale_and_undated(self):
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        res = check_news_freshness([
            {"source_id": "S1", "published_at": "2026-12-22"},
            {"source_id": "S2", "published_at": "2026-11-01"},
            {"source_id": "S3", "published_at": "unknown"},
        ], max_age_days=7, now=now)
        self.assertEqual(res["fresh_source_ids"], ["S1"])
        self.assertEqual(res["stale_source_ids"], ["S2"])
        self.assertEqual(res["undated_source_ids"], ["S3"])

    def test_report_surfaces_credibility_duplicates_and_contradictions(self):
        script = {
            "sources": [
                {"source_id": "S1", "title": "A", "publisher": "World Bank", "url": "https://worldbank.org/report", "published_at": "2026-12-20"},
                {"source_id": "S2", "title": "A dup", "publisher": "World Bank", "url": "https://worldbank.org/report/", "published_at": "2026-12-20"},
            ],
            "claims": [
                {"claim_id": "C1", "text": "Solar capacity reached 42 GW in 2025.", "source_ids": ["S1"], "evidence": "Table 1"},
                {"claim_id": "C2", "text": "Solar capacity reached 65 GW in 2025.", "source_ids": ["S2"], "evidence": "Table 2"},
            ],
        }
        report = build_research_verification_report(script, [])
        self.assertEqual(report["sources"][0]["credibility_tier"], "primary_institutional")
        self.assertEqual(report["duplicate_urls"], ["https://worldbank.org/report"])
        self.assertEqual(len(report["contradiction_candidates"]), 1)
        self.assertFalse(report["fact_check_complete"])


if __name__ == "__main__":
    unittest.main()
