from core.documentary_claim_ledger import propose_claim_ledger
from core.documentary_research_engine import audit_documentary_sources


def test_claim_selection_discards_unsupported_numbers_and_untrusted_ids():
    first = "The Tokaido Shinkansen links Tokyo, Nagoya and Osaka and opened in 1964."
    second = "Japan joined the World Bank in August 1952 and later received infrastructure loans."
    packet = [
        {"url": "https://example.org/rail", "publisher": "Railway", "title": "Rail history", "passages": [first]},
        {"url": "https://example.com/bank", "publisher": "Bank", "title": "Bank history", "passages": [second]},
    ]
    pages = {entry["url"]: {"text": entry["passages"][0]} for entry in packet}

    def ask(_prompt):
        return {"claims": [
            {"source_id": "S1", "passage_index": 0, "text": first.replace("1964", "1950")},
            {"source_id": "S1", "passage_index": 0, "text": first},
            {"source_id": "S2", "passage_index": 0, "text": second},
            {"source_id": "S2", "passage_index": 0, "text": second},
            {"source_id": "S9", "passage_index": 0, "text": second},
            {"source_id": "S2", "passage_index": -1, "text": second},
        ]}

    def audit(ledger):
        return audit_documentary_sources(ledger, fetcher=pages.__getitem__)

    ledger = propose_claim_ledger(packet, "Japan's recovery", ask, audit, min_sources=2, min_claims=2)
    assert [claim["text"] for claim in ledger["claims"]] == [first, second]
    assert [source["url"] for source in ledger["sources"]] == list(pages)
    assert all("passages" not in source for source in ledger["sources"])
    assert propose_claim_ledger(packet, "Japan's recovery", ask, audit, min_sources=2, min_claims=3) is None
    assert propose_claim_ledger(packet, "Japan's recovery", ask, lambda _: {"status": "BLOCKED"},
                                min_sources=2, min_claims=2) is None


def test_coverage_pass_spreads_claims_across_every_required_source():
    """Run49859574321: proposals built enough claims but concentrated them
    on 6-7 of 15 sources. One bounded coverage pass must be able to add each
    still-unrepresented source's own fact under the same quality bar."""
    texts = {
        f"S{i}": (f"Source {i} records the plant refit near {40 + i} units "
                  f"completed during the {1950 + i} survey season for the ledger.")
        for i in range(1, 5)
    }
    packet = [
        {"url": f"https://example.org/{i}", "publisher": f"Pub{i}",
         "title": f"Report {i}", "passages": [texts[f"S{i}"]]}
        for i in range(1, 5)
    ]
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        if "still needs at least one checkable claim" in prompt:
            # Coverage pass: only the two sources pass 1 ignored.
            return {"claims": [
                {"source_id": "S3", "passage_index": 0, "text": texts["S3"]},
                {"source_id": "S4", "passage_index": 0, "text": texts["S4"]},
            ]}
        return {"claims": [
            {"source_id": "S1", "passage_index": 0, "text": texts["S1"]},
            {"source_id": "S2", "passage_index": 0, "text": texts["S2"]},
        ]}

    stats = {}
    ledger = propose_claim_ledger(packet, "Plant refits", ask,
                                  lambda _: {"status": "PASS"},
                                  min_sources=4, min_claims=4, stats=stats)
    assert ledger is not None
    assert sorted(source["url"] for source in ledger["sources"]) == [
        "https://example.org/1", "https://example.org/2",
        "https://example.org/3", "https://example.org/4"]
    assert len(ledger["claims"]) == 4
    assert stats["stage"] == "audit" and stats["status"] == "PASS"
    assert len(prompts) == 2


def test_coverage_pass_failure_still_reports_final_counts():
    """When even the coverage pass cannot represent every source, the stats
    must say so instead of only 'filtered'."""
    text = ("The Tokaido Shinkansen links Tokyo, Nagoya and Osaka and "
            "opened in 1964.")
    packet = [
        {"url": "https://example.org/rail", "publisher": "Railway",
         "title": "Rail history", "passages": [text]},
        {"url": "https://example.com/bank", "publisher": "Bank",
         "title": "Bank history", "passages": [text]},
    ]

    def ask(prompt):
        if "still needs at least one checkable claim" in prompt:
            return {"claims": []}
        return {"claims": [{"source_id": "S1", "passage_index": 0, "text": text}]}

    stats = {}
    assert propose_claim_ledger(packet, "Japan's recovery", ask,
                                lambda _: {"status": "PASS"},
                                min_sources=2, min_claims=1,
                                stats=stats) is None
    assert stats["stage"] == "coverage"
    assert stats["sources"] == 1


def test_proposal_stats_record_the_starving_stage():
    """A rejected proposal must say WHY in the caller's stats dict so thin-
    dossier failure annotations name the stage that starved (run49845916491)."""
    first = "The Tokaido Shinkansen links Tokyo, Nagoya and Osaka and opened in 1964."
    second = "Japan joined the World Bank in August 1952 and later received infrastructure loans."
    packet = [
        {"url": "https://example.org/rail", "publisher": "Railway", "title": "Rail history", "passages": [first]},
        {"url": "https://example.com/bank", "publisher": "Bank", "title": "Bank history", "passages": [second]},
    ]

    def ask(_prompt):
        return {"claims": [
            {"source_id": "S1", "passage_index": 0, "text": first},
            {"source_id": "S2", "passage_index": 0, "text": second},
        ]}

    short_stats = {}
    assert propose_claim_ledger(packet, "Japan's recovery", ask,
                                lambda _: {"status": "PASS"},
                                min_sources=2, min_claims=3,
                                stats=short_stats) is None
    assert short_stats["stage"] == "filtered"
    assert short_stats["claims"] == 2 and short_stats["sources"] == 2

    audit_stats = {}
    assert propose_claim_ledger(packet, "Japan's recovery", ask,
                                lambda _: {"status": "BLOCKED"},
                                min_sources=2, min_claims=2,
                                stats=audit_stats) is None
    assert audit_stats["stage"] == "audit"
    assert audit_stats["status"] == "BLOCKED"


def test_off_catalogue_topic_discovers_source_leads_without_replacing_known_urls():
    from core.documentary_claim_ledger import collect_documentary_leads
    known = {"title": "Ship engines", "publisher": "Institute", "url": "https://example.org/engines"}
    extra = {**known, "url": "https://example.com/ships"}
    calls = []
    def ask(prompt):
        calls.append(prompt)
        return {"sources": [extra, {**known, "title": "duplicate"}, {}, {"url": "invalid"}]}
    assert collect_documentary_leads("cargo ships", [], [known], 8, ask) == [known, extra]
    assert collect_documentary_leads("cargo ships", [known], [], 1, ask) == [known]
    assert len(calls) == 1


def test_replacement_discovery_excludes_failed_and_previously_read_pages():
    from core.documentary_claim_ledger import collect_documentary_leads
    failed = {"title": "Missing", "publisher": "A", "url": "https://example.org/missing"}
    usable = {**failed, "url": "https://example.com/engine"}
    def ask(prompt):
        assert failed["url"] in prompt
        return {"sources": [failed, usable, usable]}
    assert collect_documentary_leads("ship power", [], [], 8, ask, exclude=[failed["url"]]) == [usable]


def test_replacement_discovery_diverts_away_from_attempted_domains():
    """A host that rate-limited every fetch keeps failing as new URLs; domain
    exclusion forces discovery onto different publishers (49720260104)."""
    from core.documentary_claim_ledger import collect_documentary_leads
    banned = {"title": "Old", "publisher": "A", "url": "https://news.example.org/a"}
    other = {"title": "New", "publisher": "B", "url": "https://press.example.com/b"}
    prompts = []
    def ask(prompt):
        prompts.append(prompt)
        return {"sources": [banned, other]}
    leads = collect_documentary_leads("telescope repair", [], [], 8, ask,
                                      exclude_domains=["example.org"])
    assert leads == [other], leads
    # The prompt tells the model which domains are unavailable and to diversify.
    assert "example.org" in prompts[0]
    assert "different publisher domains" in prompts[0]


def test_scheduled_cargo_topic_has_diverse_curated_article_urls():
    from urllib.parse import urlparse
    from core.documentary_research_engine import documentary_reference_leads
    leads = documentary_reference_leads("How the world's largest cargo ships are powered")
    assert len({row["url"] for row in leads}) >= 8
    assert len({urlparse(row["url"]).hostname for row in leads}) >= 5
    assert not documentary_reference_leads("Cargo ships carrying ancient artifacts")
