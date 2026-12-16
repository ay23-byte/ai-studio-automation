import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.documentary_research_engine import (
    _best_passage, _validate_public_url, audit_documentary_sources,
)


class DocumentaryResearchEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.page_text = (
            "The Hubble Space Telescope observations measured the expansion rate of the universe. "
            "The research team reported a value of 70 kilometers per second per megaparsec in the "
            "published analysis. Independent observations continue to refine the cosmological model."
        )

    def fake_fetch(self, url):
        return {
            "final_url": url, "title_from_page": "Research result",
            "content_type": "text/html", "http_status": 200,
            "text": self.page_text, "text_chars": len(self.page_text),
            "content_sha256": "a" * 64, "fetch_seconds": 0.01,
        }

    def test_source_text_match_records_supporting_passage(self):
        script = {
            "research_sources": [{
                "source_id": "S1", "title": "Hubble observations",
                "publisher": "Example Observatory", "url": "https://example.org/hubble",
            }],
            "claims": [{
                "claim_id": "C1",
                "text": "Hubble Space Telescope observations measured the expansion rate of the universe.",
                "source_ids": ["S1"],
            }],
        }
        report = audit_documentary_sources(script, self.root, fetcher=self.fake_fetch)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["claims"][0]["status"], "source_text_supported")
        self.assertIn("Hubble Space Telescope", report["claims"][0]["supporting_passage"])
        saved = json.loads((self.root / "research_source_text_audit.json").read_text())
        self.assertEqual(saved["source_count"], 1)

    def test_numeric_claim_must_match_source(self):
        claim = "The expansion rate is 73 kilometers per second per megaparsec."
        match = _best_passage(claim, self.page_text)
        self.assertIn("73", match["missing_numbers"])
        self.assertLess(match["score"], 0.60)

    def test_numeric_evidence_must_be_in_the_matching_passage(self):
        page = (self.page_text + " This paragraph concerns unrelated material and an independent calendar. " * 4
                + "An unrelated distant catalogue lists item 73 for administrative purposes.")
        match = _best_passage("The expansion rate is 73 kilometers per second per megaparsec.", page)
        self.assertIn("73", match["missing_numbers"])
        self.assertLess(match["score"], 0.60)

    def test_cited_sources_take_priority_over_discovery_leads(self):
        script = {
            "sources": [{"source_id": "S1", "url": "https://example.org/cited"}],
            "research_sources": [{"url": "https://example.org/discovery-only"}],
            "claims": [{"claim_id": "C1", "source_ids": ["S1"],
                        "text": "Hubble Space Telescope observations measured the expansion rate of the universe."}],
        }
        with patch.object(self, "fake_fetch", wraps=self.fake_fetch) as fetch:
            report = audit_documentary_sources(script, self.root, fetcher=fetch)
        fetch.assert_called_once_with("https://example.org/cited")
        self.assertEqual(report["status"], "PASS")

    def test_unlinked_or_unsupported_claim_blocks(self):
        script = {
            "sources": [{"source_id": "S1", "url": "https://example.org"}],
            "claims": [{"claim_id": "C1", "text": "Mars has oceans of liquid water today.",
                       "source_ids": ["S1"]}],
        }
        report = audit_documentary_sources(script, self.root, fetcher=self.fake_fetch)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["unsupported_claim_count"], 1)

    def test_failed_source_blocks(self):
        def failed(url):
            raise ValueError("HTTP 404")
        script = {
            "sources": [{"source_id": "S1", "url": "https://example.org"}],
            "claims": [{"claim_id": "C1", "text": "A sufficiently long factual claim with several terms.",
                       "source_ids": ["S1"]}],
        }
        report = audit_documentary_sources(script, self.root, fetcher=failed)
        self.assertEqual(report["failed_source_count"], 1)
        self.assertEqual(report["status"], "BLOCKED")

    def test_private_and_non_http_urls_are_rejected(self):
        for url in ("file:///etc/passwd", "http://127.0.0.1/admin", "http://localhost/test",
                    "http://192.168.1.5/report", "https://user:pass@example.org/page"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _validate_public_url(url)

    def test_page_fetcher_never_accepts_non_html_payload(self):
        # URL validation is tested independently; response content handling is
        # exercised by a mocked opener without making external network requests.
        # (PDF is supported — see the PDF tests — so this uses a binary type
        # the extractor can never read.)
        from core import documentary_research_engine as engine
        class Headers:
            def get_content_type(self):
                return "application/zip"
        class Response:
            headers = Headers()
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://example.org/file.zip"
        with patch.object(engine, "build_opener") as opener:
            opener.return_value.open.return_value = Response()
            with patch.object(engine, "_validate_public_url", side_effect=lambda x: x):
                with self.assertRaisesRegex(ValueError, "Unsupported source content type"):
                    engine.fetch_source_page("https://example.org/file.zip")

    def test_pdf_sources_are_extracted_when_pypdf_is_available(self):
        from core import documentary_research_engine as engine

        class Headers:
            def get_content_type(self):
                return "application/pdf"
            def get_content_charset(self):
                return None

        class Response:
            headers = Headers()
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://example.org/paper.pdf"
            def read(self, n): return b"%PDF-1.7 fake-payload"

        with patch.object(engine, "build_opener") as opener, \
                patch.object(engine, "_validate_public_url", side_effect=lambda x: x), \
                patch.object(engine, "_extract_pdf_text",
                             return_value=("Orbital Repair",
                                           "The Hubble Space Telescope was repaired in orbit. " * 10)):
            opener.return_value.open.return_value = Response()
            result = engine.fetch_source_page("https://example.org/paper.pdf")
        self.assertEqual(result["status"], "retrieved")
        self.assertEqual(result["content_type"], "application/pdf")
        self.assertIn("Hubble Space Telescope", result["text"])

    def test_cached_pages_reenter_the_packet_while_hosts_are_banned(self):
        """Successful fetches from earlier runs re-enter the packet as topic-
        relevant rows; expired and irrelevant records are skipped (49733276997:
        live fetches were down to 4/12 under host bans)."""
        import json
        import tempfile
        from datetime import datetime, timedelta, timezone
        from pathlib import Path
        from core import documentary_research_engine as engine
        topic = "How the Hubble Space Telescope was repaired in orbit"
        relevant = ("The Hubble Space Telescope servicing mission repaired the "
                    "gyroscope systems in orbit. ") * 6
        irrelevant = ("A culinary guide to simmering stock and roasting spices "
                      "for several hours. ") * 6

        def write(name, url, text, fetched_at, title):
            record = {"status": "retrieved", "url": url, "final_url": url,
                      "title": title, "text": text, "license": "CC",
                      "retrieved_at": "2026-12-10", "fetched_at": fetched_at}
            (Path(directory) / f"{name}.json").write_text(
                json.dumps(record), encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {"AI_STUDIO_SOURCE_CACHE_DIR": directory}):
            now = datetime.now(timezone.utc)
            write("fresh", "https://esahubble.org/repair", relevant,
                  now.isoformat(), "Hubble servicing")
            write("expired", "https://stsci.org/old", relevant,
                  (now - timedelta(days=15)).isoformat(), "Hubble servicing")
            write("offtopic", "https://cooking.example/stock", irrelevant,
                  now.isoformat(), "Stock recipes")
            rows = engine.load_cached_source_rows(topic)
        self.assertEqual([row["url"] for row in rows],
                         ["https://esahubble.org/repair"])
        self.assertEqual(rows[0]["publisher"], "esahubble.org")
        self.assertTrue(rows[0]["from_cache"])
        self.assertTrue(rows[0]["passages"])

    def test_hubble_production_topic_has_curated_multi_domain_leads(self):
        """The active production topic needs curated leads across 5+ domains:
        host-bounded live discovery starved the dossier at 4 domains
        (49774855202: [discovery: domains=4, ... seeds=12])."""
        from urllib.parse import urlsplit
        from core.documentary_research_engine import documentary_reference_leads
        topic = ("How the Hubble Space Telescope was designed, launched "
                 "and repaired in orbit")
        leads = documentary_reference_leads(topic)
        self.assertGreaterEqual(len(leads), 8)
        domains = {urlsplit(lead["url"]).hostname.lower().removeprefix("www.")
                   for lead in leads}
        self.assertGreaterEqual(len(domains), 5, domains)

    def test_unparseable_pdf_fails_as_a_normal_source_error(self):
        from core import documentary_research_engine as engine
        with self.assertRaisesRegex(ValueError, "PDF could not be parsed|too little readable text|pypdf"):
            engine._extract_pdf_text(b"definitely not a pdf")

    def test_transient_http_refusals_are_retried_with_bounded_backoff(self):
        """A shared-runner 429 must not permanently drop a source: retry, then
        fail only when the refusal persists."""
        from urllib.error import HTTPError
        from core import documentary_research_engine as engine

        class Headers:
            def get_content_type(self):
                return "text/html"
            def get_content_charset(self):
                return "utf-8"

        class Response:
            headers = Headers()
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://example.org/story"
            def read(self, n): return b"<html><title>Hubble</title><body>" + b"Useful research text. " * 20 + b"</body></html>"

        def http_error(code):
            return HTTPError("https://example.org/story", code, "rate limited", {}, None)

        sleeps = []
        with patch.object(engine, "build_opener") as opener, \
                patch.object(engine, "_validate_public_url", side_effect=lambda x: x), \
                patch.object(engine.time, "sleep", side_effect=sleeps.append):
            opener.return_value.open.side_effect = [http_error(429), http_error(503), Response()]
            result = engine.fetch_source_page("https://example.org/story")
        self.assertEqual(result["status"], "retrieved")
        self.assertEqual(opener.return_value.open.call_count, 3)
        self.assertEqual(sleeps, [4.0, 10.0])

        with patch.object(engine, "build_opener") as opener, \
                patch.object(engine, "_validate_public_url", side_effect=lambda x: x), \
                patch.object(engine.time, "sleep", side_effect=lambda s: None):
            opener.return_value.open.side_effect = http_error(429)
            with self.assertRaisesRegex(ValueError, "HTTP 429"):
                engine.fetch_source_page("https://example.org/story", attempts=3)
        self.assertEqual(opener.return_value.open.call_count, 3)

        # Permanent refusals are never retried.
        with patch.object(engine, "build_opener") as opener, \
                patch.object(engine, "_validate_public_url", side_effect=lambda x: x), \
                patch.object(engine.time, "sleep", side_effect=lambda s: None):
            opener.return_value.open.side_effect = http_error(403)
            with self.assertRaisesRegex(ValueError, "HTTP 403"):
                engine.fetch_source_page("https://example.org/story")
        self.assertEqual(opener.return_value.open.call_count, 1)

    def test_source_passage_cache_skips_the_network_until_ttl_expires(self):
        """AI_STUDIO_SOURCE_CACHE_DIR makes repeated dispatches reuse fetched
        passages instead of re-hitting rate-limited publisher hosts."""
        import tempfile as _tempfile
        from urllib.error import HTTPError
        from core import documentary_research_engine as engine

        class Headers:
            def get_content_type(self):
                return "text/html"
            def get_content_charset(self):
                return "utf-8"

        class Response:
            headers = Headers()
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://example.org/cached-story"
            def read(self, n): return b"<html><title>Hubble</title><body>" + b"Useful research text. " * 20 + b"</body></html>"

        with _tempfile.TemporaryDirectory() as cache_dir, \
                patch.object(engine, "build_opener") as opener, \
                patch.object(engine, "_validate_public_url", side_effect=lambda x: x), \
                patch.dict(engine.os.environ, {"AI_STUDIO_SOURCE_CACHE_DIR": cache_dir}):
            opener.return_value.open.return_value = Response()
            first = engine.fetch_source_page("https://example.org/cached-story")
            self.assertEqual(first["status"], "retrieved")
            self.assertEqual(opener.return_value.open.call_count, 1)
            # Second call is served from the cache: no network at all.
            second = engine.fetch_source_page("https://example.org/cached-story")
            self.assertEqual(second["status"], "retrieved")
            self.assertTrue(second.get("from_cache"))
            self.assertEqual(opener.return_value.open.call_count, 1)
            # Permanent failures are never cached: a 403 still hits the wire.
            def http_error(code):
                return HTTPError("https://example.org/blocked", code, "no", {}, None)
            opener.return_value.open.side_effect = http_error(403)
            with self.assertRaisesRegex(ValueError, "HTTP 403"):
                engine.fetch_source_page("https://example.org/blocked")

    def test_expired_source_passage_cache_refetches(self):
        import json as _json
        import tempfile as _tempfile
        from datetime import datetime, timedelta, timezone
        from core import documentary_research_engine as engine
        with _tempfile.TemporaryDirectory() as cache_dir, \
                patch.dict(engine.os.environ, {"AI_STUDIO_SOURCE_CACHE_DIR": cache_dir}):
            path = engine._source_cache_path("https://example.org/old")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_json.dumps({
                "status": "retrieved", "text": "x" * 200,
                "fetched_at": (datetime.now(timezone.utc) - timedelta(days=15)).isoformat(),
            }), encoding="utf-8")
            self.assertIsNone(engine._cached_source_page("https://example.org/old"))

    def test_html_parser_removes_script_and_style_content(self):
        from core.documentary_research_engine import _TextExtractor
        parser = _TextExtractor()
        parser.feed("<html><title>Science</title><body><p>Useful research text.</p><script>secret()</script><style>bad</style></body></html>")
        self.assertIn("Useful research text", " ".join(parser.parts))
        self.assertNotIn("secret", " ".join(parser.parts))
        self.assertEqual(" ".join(parser.title_parts), "Science")

    def test_inline_elements_do_not_fragment_a_supporting_sentence(self):
        from core.documentary_research_engine import _TextExtractor
        parser = _TextExtractor()
        parser.feed("<p>The <a>Hubble</a> Space <strong>Telescope</strong> measured the expansion "
                    "rate of the universe.</p><p>Another paragraph follows.</p>")
        self.assertEqual(_best_passage(
            "The Hubble Space Telescope measured the expansion rate of the universe.",
            parser.readable_text())["score"], 1.0)

    def test_curated_leads_are_limited_to_the_matching_topic(self):
        from urllib.parse import urlparse
        from core.documentary_research_engine import documentary_reference_leads
        leads = documentary_reference_leads("Japan's Miracle: From Postwar Recovery to Growth")
        self.assertGreaterEqual(len({urlparse(item["url"]).hostname for item in leads}), 5)
        self.assertEqual(documentary_reference_leads("Japan's lunar lander"), [])

    def test_source_packet_includes_passages_and_omits_unavailable_links(self):
        from core.documentary_research_engine import documentary_source_packet
        leads = [
            {"title": "Japan economic recovery", "url": "https://example.org/available"},
            {"title": "Postwar archives", "url": "https://example.org/blocked"},
        ]
        passage = "Postwar Japan joined the World Bank and received financing for infrastructure projects."

        def fetch(url):
            if url.endswith("/blocked"):
                raise ValueError("HTTP 403")
            return {"text": "Menu items\n" + passage}

        packet = documentary_source_packet(leads, fetch)
        self.assertEqual(len(packet), 1)
        self.assertEqual(packet[0]["title"], leads[0]["title"])
        self.assertEqual(packet[0]["passages"], [passage])
        # Provenance (7.2): retrieval is stamped when it happens; the license
        # key is retained (empty when the page does not expose one).
        self.assertRegex(packet[0]["retrieved_at"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(packet[0]["license"], "")


if __name__ == "__main__":
    unittest.main()
