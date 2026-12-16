import tempfile
import unittest
from pathlib import Path

from core.source_evidence import (allocate_evidence_beat_durations, cited_source_records, research_source_records, normalize_known_source_urls, preflight_source_evidence, format_failed_sources)


class SourceEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.sources = [
            {"source_id": "S1", "title": "Official report", "publisher": "Agency",
             "published_at": "2026-01-02", "url": "https://agency.example/report"},
            {"source_id": "S2", "title": "News article", "publisher": "News",
             "url": "https://news.example/story"},
            {"source_id": "S3", "title": "Bad URL", "publisher": "Bad",
             "url": "javascript:alert(1)"},
        ]

    def test_failed_source_details_name_the_url_and_capture_reason(self):
        """The preflight failure message must identify the uncapturable page
        itself: logs and artifacts are unreadable from some environments
        (dispatch16 could only see "Failed source IDs: ['S6']")."""
        script = {"sources": [
            {"source_id": "S6", "url": "https://blocked.example/story"},
            {"source_id": "S7", "url": "https://ok.example/story"},
        ]}
        records = [{"source_id": "S6", "status": "FAILED",
                    "reason": "headless capture timed out after 55s"}]
        message = format_failed_sources(script, records, ["S6"])
        self.assertIn("S6", message)
        self.assertIn("https://blocked.example/story", message)
        self.assertIn("headless capture timed out", message)
        # Unknown refs still appear with their id rather than vanishing.
        self.assertIn("S9", format_failed_sources(script, records, ["S9"]))

    def test_evidence_screenshot_time_is_rebalanced_without_changing_chapter_length(self):
        beats = [
            {"visual_type": "stock"},
            {"visual_type": "chart", "source_refs": ["S1"]},
            {"visual_type": "stock"},
        ]
        durations = allocate_evidence_beat_durations(beats, [12.0, 0.5, 8.0])
        self.assertAlmostEqual(sum(durations), 20.5)
        self.assertGreaterEqual(durations[1], 4.2)
        self.assertTrue(all(value >= 1.0 for value in (durations[0], durations[2])))

    def test_multiple_evidence_beats_borrow_only_from_non_evidence_shots(self):
        beats = [{"visual_type": "document"}, {"visual_type": "timeline"}, {"visual_type": "stock"}]
        durations = allocate_evidence_beat_durations(beats, [0.5, 0.5, 12.0])
        self.assertGreaterEqual(durations[0], 4.2)
        self.assertGreaterEqual(durations[1], 4.2)
        self.assertGreaterEqual(durations[2], 1.0)

    def test_duration_rebalancing_rejects_mismatched_inputs(self):
        with self.assertRaises(ValueError):
            allocate_evidence_beat_durations([{"visual_type": "chart"}], [])

    def test_script_source_compatibility_uses_legacy_sources_when_new_field_empty(self):
        script = {"research_sources": [], "sources": self.sources}
        self.assertEqual(research_source_records(script), self.sources)

    def test_script_source_compatibility_prefers_populated_research_sources(self):
        preferred = [self.sources[0]]
        script = {"research_sources": preferred, "sources": self.sources}
        self.assertEqual(research_source_records(script), preferred)

    def test_script_source_compatibility_handles_missing_and_malformed_fields(self):
        self.assertEqual(research_source_records({}), [])
        self.assertEqual(research_source_records({"sources": "not-a-list"}), [])

    def test_only_explicitly_cited_valid_sources_are_selected(self):
        beat = {"visual_type": "chart", "source_refs": ["S1"],
                "chart_spec": {"source_refs": ["S2", "S3", "UNKNOWN"]}}
        rows = cited_source_records(beat, self.sources)
        self.assertEqual([row["source_id"] for row in rows], ["S1", "S2"])
        self.assertEqual(rows[0]["publisher"], "Agency")

    def test_timeline_source_references_are_included(self):
        beat = {"visual_type": "timeline",
                "timeline_events": [{"date": "2025", "source_refs": ["S2"]}]}
        rows = cited_source_records(beat, self.sources)
        self.assertEqual([row["source_id"] for row in rows], ["S2"])

    def test_missing_or_invalid_references_do_not_create_fake_sources(self):
        rows = cited_source_records({"source_refs": ["MISSING", "S3"]}, self.sources)
        self.assertEqual(rows, [])



    def test_known_legacy_publisher_urls_migrate_to_current_real_pages(self):
        script = {"sources": [
            {"source_id": "S1", "url": "https://www.nasa.gov/missions/planck/cosmic-microwave-background/", "title": "Old NASA title", "publisher": "NASA", "published_at": "2023-05-10"},
            {"source_id": "S5", "url": "https://www.ast.cam.ac.uk/research/areas/cosmology/nucleosynthesis", "title": "Old Cambridge title", "publisher": "Cambridge", "published_at": "2019-09-12"},
            {"source_id": "S9", "url": "https://unknown.example/article", "title": "Unknown"}
        ]}
        self.assertEqual(normalize_known_source_urls(script), 2)
        self.assertEqual(script["sources"][0]["url"], "https://www.nasa.gov/science-research/astrophysics/origin-evolution-of-the-universe/cosmic-microwave-background/")
        self.assertEqual(script["sources"][0]["publisher"], "NASA Science")
        self.assertEqual(script["sources"][0]["published_at"], "Date not stated")
        self.assertEqual(script["sources"][1]["url"], "https://www.damtp.cam.ac.uk/user/tong/cosmo/cosmohtml/S2.html")
        self.assertEqual(script["sources"][2]["url"], "https://unknown.example/article")

    def test_known_url_migration_updates_both_source_fields(self):
        url = "https://www.aei.mpg.de/en/research/gravitational-waves/cosmology"
        script = {"sources": [{"source_id": "S8", "url": url}], "research_sources": [{"source_id": "S8", "url": url}]}
        self.assertEqual(normalize_known_source_urls(script), 2)
        self.assertEqual(script["sources"][0]["url"], script["research_sources"][0]["url"])
        self.assertEqual(script["sources"][0]["publisher"], "Max Planck Institute for Gravitational Physics (Albert Einstein Institute)")


    def test_big_bang_broken_source_urls_migrate_to_verified_publisher_pages(self):
        script = {"sources": [
            {"source_id": "S1", "url": "https://www.cosmos.esa.int/web/planck/planck-results-2018"},
            {"source_id": "S4", "url": "https://www.cfa.harvard.edu/hubble-law"},
            {"source_id": "S5", "url": "https://www.astro.uchicago.edu/~gizis/nucleosynthesis.html"},
            {"source_id": "S3", "url": "https://arxiv.org/abs:1704.03165"},
        ]}
        self.assertEqual(normalize_known_source_urls(script), 4)
        urls = [row["url"] for row in script["sources"]]
        self.assertEqual(urls[0], "https://authors.library.caltech.edu/records/74pef-jas67")
        self.assertEqual(urls[1], "https://science.nasa.gov/mission/hubble/science/science-behind-the-discoveries/hubble-cosmological-redshift/")
        self.assertEqual(urls[2], "https://www.damtp.cam.ac.uk/user/tong/cosmo/cosmohtml/S2.html")
        self.assertEqual(urls[3], "https://journals.aps.org/prd/abstract/10.1103/PhysRevD.23.347")

    def test_source_evidence_preflight_captures_each_source_once_and_writes_report(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            script = {"sources": [
                {"source_id": "S1", "title": "NASA report", "publisher": "NASA",
                 "url": "https://science.nasa.gov/report"}
            ]}
            calls = []
            def capture(source, output_dir):
                calls.append(source["source_id"])
                return {"status": "CAPTURED", "source_id": source["source_id"]}
            beats = [
                {"visual_type": "document", "source_refs": ["S1"]},
                {"visual_type": "chart", "source_refs": ["S1"]},
            ]
            cache, records, failures = preflight_source_evidence(script, beats, Path(tmp) / "source_evidence_screenshots", capture=capture)
            self.assertEqual(calls, ["S1"])
            self.assertEqual(cache["S1"]["status"], "CAPTURED")
            self.assertEqual(len(records), 1)
            self.assertEqual(failures, [])
            report = json.loads((Path(tmp) / "source_evidence_capture_report.json").read_text())
            self.assertTrue(report["preflight"])
            self.assertEqual(report["capture_count"], 1)

    def test_source_evidence_preflight_reports_missing_screenshot_before_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = {"sources": [
                {"source_id": "S4", "title": "Hubble law", "publisher": "NASA",
                 "url": "https://science.nasa.gov/report"}
            ]}
            def capture(source, output_dir):
                return {"status": "FAILED", "source_id": source["source_id"], "reason": "HTTP 404"}
            cache, records, failures = preflight_source_evidence(
                script, [{"visual_type": "document", "source_refs": ["S4"]}], Path(tmp) / "source_evidence_screenshots", capture=capture
            )
            self.assertEqual(cache["S4"]["status"], "FAILED")
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0]["source_refs"], ["S4"])

if __name__ == "__main__":
    unittest.main()
