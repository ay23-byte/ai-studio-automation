"""Regression tests for the documentary dossier root causes (audit 01).

Two defects kept ``2. Build a Documentary`` from ever completing (0 successes in
32 runs, e.g. run 51954556764: "only 5 complete source records; need at least
8"). Both are reproduced here without network access.
"""
import unittest

from core import script_engine


class RegistrableHostTests(unittest.TestCase):
    """Publisher identity comes from the URL, so it must be derived consistently."""

    def test_www_prefix_and_case_are_removed(self):
        self.assertEqual(script_engine.registrable_host("https://WWW.BBC.co.uk/article"),
                         "bbc.co.uk")

    def test_two_level_public_suffixes_stay_attached(self):
        # Collapsing bbc.co.uk to "co.uk" would merge unrelated publishers.
        for url, expected in (
            ("https://www.nic.in/home", "nic.in"),
            ("https://news.google.com.au/x", "google.com.au"),
            ("https://www.timesofindia.co.in/home", "timesofindia.co.in"),
            ("https://arxiv.org/abs/1234", "arxiv.org"),
        ):
            self.assertEqual(script_engine.registrable_host(url), expected)

    def test_subdomains_collapse_to_the_same_publisher(self):
        self.assertEqual(
            script_engine.registrable_host("https://en.wikipedia.org/wiki/X"),
            script_engine.registrable_host("https://de.wikipedia.org/wiki/Y"),
        )

    def test_ip_literals_are_not_truncated(self):
        self.assertEqual(script_engine.registrable_host("http://192.168.1.10/report"),
                         "192.168.1.10")

    def test_unusable_urls_return_empty(self):
        for url in ("", "https:///nope", "not a url", "javascript:alert(1)"):
            self.assertEqual(script_engine.registrable_host(url), "", url)


class DerivedPublisherTests(unittest.TestCase):
    def test_sources_without_a_publisher_string_still_count_as_complete(self):
        """Root cause: an omitted decorative field discarded a traceable source.

        The publisher-domain minimum was already computed from the hostname, so
        requiring a separate ``publisher`` string added no verification — it
        only rejected dossiers over a model formatting omission.
        """
        script = {"sources": [
            {"source_id": f"S{i}", "title": f"Report {i}",
             "url": f"https://www.site{i}.example/report"} for i in range(1, 9)
        ], "claims": [
            {"claim_id": f"C{i}", "text": f"Claim {i}",
             "source_ids": [f"S{(i % 8) + 1}"], "evidence": f"Evidence {i}"}
            for i in range(1, 16)
        ]}
        result = script_engine.validate_longform_research_quality(script)
        self.assertEqual(result["research_quality"]["source_count"], 8)
        self.assertEqual(result["research_quality"]["publisher_domain_count"], 8)
        self.assertTrue(result["research_quality"]["passed"])
        # The derivation is recorded, never silently applied.
        self.assertEqual(result["publisher_derivation"]["policy"], "url_host_v1")
        self.assertEqual(result["publisher_derivation"]["count"], 8)

    def test_derived_publisher_reaches_the_stored_record(self):
        """Credits must attribute the source rather than show a blank field."""
        script = {"sources": [
            {"source_id": "S1", "title": "Report", "url": "https://www.reuters.com/world/x"}
        ], "claims": []}
        with self.assertRaises(ValueError):
            script_engine.validate_longform_research_quality(script)
        self.assertEqual(script["sources"][0]["publisher"], "reuters.com")

    def test_an_explicit_publisher_is_never_overwritten(self):
        script = {"sources": [
            {"source_id": "S1", "title": "Report", "publisher": "Reuters News Agency",
             "url": "https://www.reuters.com/world/x"}
        ], "claims": []}
        with self.assertRaises(ValueError):
            script_engine.validate_longform_research_quality(script)
        self.assertEqual(script["sources"][0]["publisher"], "Reuters News Agency")
        self.assertNotIn("publisher_derivation", script)

    def test_url_host_reaches_credits_without_inventing_a_name(self):
        script = {"sources": [
            {"source_id": f"S{i}", "title": f"T{i}",
             "url": f"https://www.bbc.co.uk/{i}"} for i in range(1, 9)
        ], "claims": [
            {"claim_id": f"C{i}", "text": f"c{i}", "source_ids": ["S1"], "evidence": "e"}
            for i in range(1, 16)
        ]}
        # All eight share one domain, so the source count passes but the
        # diversity minimum still fails: deriving a publisher must not buy a
        # dossier a domain it does not have.
        with self.assertRaises(ValueError) as caught:
            script_engine.validate_longform_research_quality(script)
        self.assertIn("distinct publisher domains", str(caught.exception))

    def test_an_untraceable_url_still_yields_no_publisher(self):
        """Fail closed: a source with no usable URL is never rescued."""
        script = {"sources": [
            {"source_id": f"S{i}", "title": f"T{i}", "url": url}
            for i, url in enumerate(
                ["javascript:alert(1)", "https://", "http://ok.example/a", "file:///etc/passwd",
                 "https://real.example/b", "not-a-url", "https://x.example/c", "https://y.example/d"],
                start=1)
        ], "claims": []}
        with self.assertRaises(ValueError) as caught:
            script_engine.validate_longform_research_quality(script)
        self.assertIn("only 4 complete source records", str(caught.exception))

    def test_missing_title_or_id_is_still_rejected(self):
        script = {"sources": [
            {"source_id": f"S{i}", "title": "", "url": f"https://a{i}.example/x"} for i in range(1, 9)
        ] + [
            {"source_id": "", "title": "T", "url": "https://b.example/x"}
        ], "claims": []}
        with self.assertRaises(ValueError) as caught:
            script_engine.validate_longform_research_quality(script)
        self.assertIn("only 0 complete source records", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
